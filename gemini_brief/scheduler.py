"""APScheduler coordination and brief execution lifecycle."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from gemini_brief.config import EnvConfig
from gemini_brief.db import Database
from gemini_brief.email_service import EmailService
from gemini_brief.gemini_service import GeminiService
from gemini_brief.storage_service import create_database_backup, export_brief_to_inbox

logger = logging.getLogger(__name__)
BACKUP_JOB_ID = "system:backup"


class BriefNotFoundError(Exception):
    pass


class BriefAlreadyRunningError(Exception):
    pass


class BriefScheduler:
    """Manages cron schedules and executes Gemini search + email runs."""

    def __init__(
        self,
        db: Database,
        env: EnvConfig,
        gemini_service: GeminiService | None = None,
        email_service: EmailService | None = None,
    ) -> None:
        self.db = db
        self.env = env
        self.gemini_service = gemini_service or GeminiService()
        self.email_service = email_service or EmailService()
        self.scheduler = AsyncIOScheduler(timezone=ZoneInfo(env.timezone))
        self._running_briefs: set[int] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._started = False

    @staticmethod
    def _job_id(brief_id: int) -> str:
        return f"brief:{brief_id}"

    def start(self) -> None:
        if self._started:
            return
        stale = self.db.mark_stale_runs_failed()
        if stale:
            logger.info("Marked %d interrupted run(s) as failed on startup", stale)
        self.scheduler.start()
        self._started = True
        self.sync_all_briefs()
        self.sync_backup_job()

    def shutdown(self) -> None:
        if self._started:
            self.scheduler.shutdown(wait=False)
            self._started = False

    def scheduled_job_count(self) -> int:
        if not self._started:
            return 0
        return sum(1 for job in self.scheduler.get_jobs() if job.id.startswith("brief:"))

    def sync_backup_job(self) -> None:
        if not self._started:
            return
        settings = self.db.get_runtime_settings(self.env)
        if not settings.backup_enabled:
            if self.scheduler.get_job(BACKUP_JOB_ID) is not None:
                self.scheduler.remove_job(BACKUP_JOB_ID)
            return

        tz = ZoneInfo(self.env.timezone)
        try:
            trigger = CronTrigger.from_crontab(settings.backup_cron, timezone=tz)
        except Exception as exc:
            logger.warning(
                "Invalid backup cron '%s' (%s); falling back to '0 3 * * *'",
                settings.backup_cron,
                exc,
            )
            trigger = CronTrigger.from_crontab("0 3 * * *", timezone=tz)

        self.scheduler.add_job(
            self._scheduled_backup_callback,
            trigger=trigger,
            id=BACKUP_JOB_ID,
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=3600,
        )

    def get_next_backup_at(self) -> str | None:
        if not self._started:
            return None
        job = self.scheduler.get_job(BACKUP_JOB_ID)
        if not job or not job.next_run_time:
            return None
        return job.next_run_time.isoformat()

    async def _scheduled_backup_callback(self) -> None:
        try:
            info = await self.run_backup_now()
            logger.info("Scheduled SQLite backup created: %s (%d bytes)", info["path"], info["size_bytes"])
        except Exception:
            logger.exception("Scheduled SQLite backup failed")

    async def run_backup_now(self) -> dict[str, Any]:
        settings = self.db.get_runtime_settings(self.env)
        backup_dir = Path(settings.backup_dir).expanduser() if settings.backup_dir else self.env.effective_backup_dir
        return await asyncio.to_thread(
            create_database_backup,
            self.db.db_path,
            backup_dir,
            settings.backup_retention_count,
        )

    def sync_all_briefs(self) -> None:
        for brief in self.db.list_briefs():
            self.sync_brief_job(brief)

    def sync_brief_job(self, brief: dict[str, Any]) -> None:
        if not self._started:
            return
        job_id = self._job_id(int(brief["id"]))
        if not brief.get("enabled"):
            self.remove_brief_job(int(brief["id"]))
            return

        tz = ZoneInfo(brief.get("timezone") or "UTC")
        trigger = CronTrigger.from_crontab(brief["cron_expression"], timezone=tz)
        self.scheduler.add_job(
            self._scheduled_callback,
            trigger=trigger,
            id=job_id,
            args=[int(brief["id"])],
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=300,
        )

    def remove_brief_job(self, brief_id: int) -> None:
        if not self._started:
            return
        job_id = self._job_id(brief_id)
        if self.scheduler.get_job(job_id) is not None:
            self.scheduler.remove_job(job_id)

    def get_next_run_at(self, brief_id: int) -> str | None:
        if not self._started:
            return None
        job = self.scheduler.get_job(self._job_id(brief_id))
        if not job or not job.next_run_time:
            return None
        return job.next_run_time.isoformat()

    async def _scheduled_callback(self, brief_id: int) -> None:
        try:
            await self.run_brief_now(brief_id, trigger_type="scheduled")
        except BriefAlreadyRunningError:
            logger.info("Skipping scheduled run for brief %d because a run is already active", brief_id)
        except BriefNotFoundError:
            logger.info("Removing schedule for deleted brief %d", brief_id)
            self.remove_brief_job(brief_id)
        except Exception:
            logger.exception("Unhandled error in scheduled run for brief %d", brief_id)

    def start_brief_background(self, brief_id: int, trigger_type: str = "manual") -> dict[str, Any]:
        brief = self.db.get_brief(brief_id)
        if not brief:
            raise BriefNotFoundError(f"Brief {brief_id} not found")
        if brief_id in self._running_briefs:
            raise BriefAlreadyRunningError(f"Brief '{brief['title']}' is already running")

        settings = self.db.get_runtime_settings(self.env)
        run = self.db.create_run(
            brief_id=brief_id,
            trigger_type=trigger_type,
            model_used=settings.gemini_model,
        )
        self._running_briefs.add(brief_id)

        task = asyncio.create_task(self._execute_run(brief, int(run["id"])))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return run

    async def run_brief_now(self, brief_id: int, trigger_type: str = "manual") -> dict[str, Any]:
        brief = self.db.get_brief(brief_id)
        if not brief:
            raise BriefNotFoundError(f"Brief {brief_id} not found")
        if brief_id in self._running_briefs:
            raise BriefAlreadyRunningError(f"Brief '{brief['title']}' is already running")

        settings = self.db.get_runtime_settings(self.env)
        run = self.db.create_run(
            brief_id=brief_id,
            trigger_type=trigger_type,
            model_used=settings.gemini_model,
        )
        self._running_briefs.add(brief_id)
        return await self._execute_run(brief, int(run["id"]))

    async def _execute_run(self, brief: dict[str, Any], run_id: int) -> dict[str, Any]:
        brief_id = int(brief["id"])
        try:
            settings = self.db.get_runtime_settings(self.env)
            result = await asyncio.to_thread(
                self.gemini_service.generate_brief, brief, settings
            )

            inbox_path = ""
            inbox_error = ""
            inbox_dir = (
                Path(settings.inbox_dir).expanduser()
                if (settings.inbox_enabled and settings.inbox_dir.strip())
                else None
            )
            if inbox_dir is not None:
                try:
                    exported = await asyncio.to_thread(
                        export_brief_to_inbox,
                        inbox_dir,
                        brief,
                        run_id,
                        result.markdown_content,
                        result.model_used,
                    )
                    inbox_path = str(exported)
                except Exception as inbox_exc:
                    logger.warning(
                        "Inbox Markdown export failed for brief %d run %d: %s",
                        brief_id,
                        run_id,
                        inbox_exc,
                    )
                    inbox_error = str(inbox_exc)

            email_status = "skipped"
            email_error = ""
            if brief.get("send_email"):
                try:
                    await asyncio.to_thread(
                        self.email_service.send_markdown_email,
                        settings,
                        brief.get("email_recipients", ""),
                        f"Gemini Brief: {brief['title']}",
                        result.markdown_content,
                    )
                    email_status = "sent"
                except Exception as email_exc:
                    logger.warning("Email delivery failed for brief %d run %d: %s", brief_id, run_id, email_exc)
                    email_status = "failed"
                    email_error = str(email_exc)

            updated = self.db.complete_run(
                run_id=run_id,
                markdown_content=result.markdown_content,
                sources=result.sources,
                search_queries=result.search_queries,
                model_used=result.model_used,
                email_status=email_status,
                email_error=email_error,
                inbox_path=inbox_path,
                inbox_error=inbox_error,
            )
            assert updated is not None
            return updated
        except Exception as exc:
            logger.exception("Brief %d run %d failed", brief_id, run_id)
            failed = self.db.fail_run(run_id=run_id, error_message=str(exc))
            assert failed is not None
            return failed
        finally:
            self._running_briefs.discard(brief_id)

    async def resend_run_email(self, run_id: int, recipients_override: str = "") -> dict[str, Any]:
        run = self.db.get_run(run_id)
        if not run:
            raise BriefNotFoundError(f"Run {run_id} not found")
        if run["status"] != "completed" or not run["markdown_content"]:
            raise ValueError("Only completed runs with Markdown content can be emailed.")

        brief = self.db.get_brief(int(run["brief_id"]))
        recipients = recipients_override.strip() or (brief.get("email_recipients", "") if brief else "")
        subject = f"Gemini Brief: {run['brief_title'] or 'Brief'}"
        settings = self.db.get_runtime_settings(self.env)

        try:
            await asyncio.to_thread(
                self.email_service.send_markdown_email,
                settings,
                recipients,
                subject,
                run["markdown_content"],
            )
            updated = self.db.update_run_email_status(run_id, "sent", "")
            assert updated is not None
            return updated
        except Exception as exc:
            self.db.update_run_email_status(run_id, "failed", str(exc))
            raise
