"""FastAPI REST API and static Web UI serving for Gemini Brief."""

from __future__ import annotations

import asyncio
import inspect
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from gemini_brief import __version__
from gemini_brief.auth import SESSION_COOKIE_NAME, SESSION_TTL_SECONDS, AuthManager
from gemini_brief.config import EnvConfig
from gemini_brief.db import Database
from gemini_brief.email_service import EmailService
from gemini_brief.gemini_service import GeminiService
from gemini_brief.models import (
    AuthStatusOut,
    BackupInfo,
    BriefCreate,
    BriefOut,
    BriefUpdate,
    LoginRequest,
    RunOut,
    RunSummary,
    SendEmailRequest,
    SettingsOut,
    SettingsUpdate,
    TestEmailRequest,
)
from gemini_brief.scheduler import (
    BriefAlreadyRunningError,
    BriefNotFoundError,
    BriefScheduler,
)
from gemini_brief.storage_service import list_database_backups

STATIC_DIR = Path(__file__).parent / "static"


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return slug[:64] or "gemini-brief"


def _to_run_summary(run: dict[str, Any] | None) -> RunSummary | None:
    if not run:
        return None
    return RunSummary(
        id=run["id"],
        brief_id=run["brief_id"],
        trigger_type=run["trigger_type"],
        status=run["status"],
        model_used=run["model_used"],
        email_status=run["email_status"],
        email_error=run["email_error"],
        inbox_path=run.get("inbox_path", ""),
        inbox_error=run.get("inbox_error", ""),
        error_message=run["error_message"],
        started_at=run["started_at"],
        finished_at=run["finished_at"],
    )


def create_app(
    env: EnvConfig | None = None,
    gemini_service: GeminiService | None = None,
    email_service: EmailService | None = None,
) -> FastAPI:
    config = env or EnvConfig.from_env()
    db = Database(config.db_path)
    mail = email_service or EmailService()
    coordinator = BriefScheduler(
        db=db,
        env=config,
        gemini_service=gemini_service or GeminiService(),
        email_service=mail,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        coordinator.start()
        try:
            yield
        finally:
            coordinator.shutdown()

    fastapi_kwargs: dict[str, Any] = {
        "title": "Gemini Brief",
        "version": __version__,
        "lifespan": lifespan,
    }
    if "telemetry" in inspect.signature(FastAPI.__init__).parameters:
        fastapi_kwargs["telemetry"] = {"tracing": False, "metrics": False, "logs": False}

    app = FastAPI(**fastapi_kwargs)
    auth = AuthManager(env=config, db=db)
    app.state.db = db
    app.state.env = config
    app.state.scheduler = coordinator
    app.state.auth = auth

    _PUBLIC_API_PATHS = {
        "/api/health",
        "/api/auth/status",
        "/api/auth/login",
        "/api/auth/logout",
    }

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        path = request.url.path
        if auth.enabled and path.startswith("/api/") and path not in _PUBLIC_API_PATHS:
            if not auth.is_request_authenticated(request):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Authentication required"},
                )
        return await call_next(request)

    def _hydrate_brief(brief: dict[str, Any], latest_run: dict[str, Any] | None = None) -> BriefOut:
        return BriefOut(
            **brief,
            next_run_at=coordinator.get_next_run_at(int(brief["id"])),
            latest_run=_to_run_summary(latest_run),
        )

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "scheduled_jobs": coordinator.scheduled_job_count(),
        }

    # --- Authentication ---

    @app.get("/api/auth/status", response_model=AuthStatusOut)
    async def auth_status(request: Request) -> AuthStatusOut:
        if not auth.enabled:
            return AuthStatusOut(auth_enabled=False, authenticated=True, username=None)
        authenticated = auth.is_request_authenticated(request)
        return AuthStatusOut(
            auth_enabled=True,
            authenticated=authenticated,
            username=auth.username if authenticated else None,
        )

    @app.post("/api/auth/login", response_model=AuthStatusOut)
    async def auth_login(payload: LoginRequest, request: Request, response: Response) -> AuthStatusOut:
        if not auth.enabled:
            return AuthStatusOut(auth_enabled=False, authenticated=True, username=None)
        if not auth.verify_credentials(payload.username, payload.password):
            raise HTTPException(status_code=401, detail="Invalid username or password")

        token = auth.create_session_token()
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=auth.should_use_secure_cookie(request),
            path="/",
        )
        return AuthStatusOut(auth_enabled=True, authenticated=True, username=auth.username)

    @app.post("/api/auth/logout", response_model=AuthStatusOut)
    async def auth_logout(response: Response) -> AuthStatusOut:
        response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
        return AuthStatusOut(
            auth_enabled=auth.enabled,
            authenticated=not auth.enabled,
            username=None,
        )

    # --- Briefs CRUD ---

    @app.get("/api/briefs", response_model=list[BriefOut])
    async def list_briefs() -> list[BriefOut]:
        briefs = db.list_briefs()
        latest_by_brief = db.get_latest_runs_by_brief()
        return [_hydrate_brief(b, latest_by_brief.get(int(b["id"]))) for b in briefs]

    @app.post("/api/briefs", response_model=BriefOut, status_code=201)
    async def create_brief(payload: BriefCreate) -> BriefOut:
        created = db.create_brief(payload)
        coordinator.sync_brief_job(created)
        return _hydrate_brief(created, None)

    @app.get("/api/briefs/{brief_id}", response_model=BriefOut)
    async def get_brief(brief_id: int) -> BriefOut:
        brief = db.get_brief(brief_id)
        if not brief:
            raise HTTPException(status_code=404, detail="Brief not found")
        runs = db.list_runs_for_brief(brief_id, limit=1)
        return _hydrate_brief(brief, runs[0] if runs else None)

    @app.put("/api/briefs/{brief_id}", response_model=BriefOut)
    async def update_brief(brief_id: int, payload: BriefUpdate) -> BriefOut:
        updated = db.update_brief(brief_id, payload)
        if not updated:
            raise HTTPException(status_code=404, detail="Brief not found")
        coordinator.sync_brief_job(updated)
        runs = db.list_runs_for_brief(brief_id, limit=1)
        return _hydrate_brief(updated, runs[0] if runs else None)

    @app.delete("/api/briefs/{brief_id}", status_code=204)
    async def delete_brief(brief_id: int) -> Response:
        coordinator.remove_brief_job(brief_id)
        deleted = db.delete_brief(brief_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Brief not found")
        return Response(status_code=204)

    # --- Execution & Runs ---

    @app.post("/api/briefs/{brief_id}/run", response_model=RunOut)
    async def run_brief(
        brief_id: int,
        wait: bool = Query(default=False, description="Wait for completion instead of running in the background"),
    ) -> RunOut:
        try:
            if wait:
                run = await coordinator.run_brief_now(brief_id, trigger_type="manual")
            else:
                run = coordinator.start_brief_background(brief_id, trigger_type="manual")
            return RunOut(**run)
        except BriefNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except BriefAlreadyRunningError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/briefs/{brief_id}/runs", response_model=list[RunOut])
    async def list_brief_runs(
        brief_id: int,
        limit: int = Query(default=30, ge=1, le=200),
    ) -> list[RunOut]:
        if not db.get_brief(brief_id):
            raise HTTPException(status_code=404, detail="Brief not found")
        return [RunOut(**r) for r in db.list_runs_for_brief(brief_id, limit=limit)]

    @app.get("/api/runs", response_model=list[RunOut])
    async def list_recent_runs(
        limit: int = Query(default=30, ge=1, le=200),
    ) -> list[RunOut]:
        return [RunOut(**r) for r in db.list_recent_runs(limit=limit)]

    @app.get("/api/runs/{run_id}", response_model=RunOut)
    async def get_run(run_id: int) -> RunOut:
        run = db.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        return RunOut(**run)

    @app.get("/api/runs/{run_id}/markdown")
    async def download_run_markdown(run_id: int) -> PlainTextResponse:
        run = db.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        filename = f"{_slugify(run['brief_title'])}-run-{run_id}.md"
        return PlainTextResponse(
            content=run["markdown_content"] or "",
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.post("/api/runs/{run_id}/email", response_model=RunOut)
    async def email_run(run_id: int, payload: SendEmailRequest | None = None) -> RunOut:
        recipients = payload.recipients if payload else ""
        try:
            updated = await coordinator.resend_run_email(run_id, recipients_override=recipients)
            return RunOut(**updated)
        except BriefNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Email delivery failed: {exc}") from exc

    @app.delete("/api/runs/{run_id}", status_code=204)
    async def delete_run(run_id: int) -> Response:
        if not db.delete_run(run_id):
            raise HTTPException(status_code=404, detail="Run not found")
        return Response(status_code=204)

    # --- Settings & Backups ---

    @app.get("/api/settings", response_model=SettingsOut)
    async def get_settings() -> SettingsOut:
        settings = db.get_public_settings(config)
        settings.next_backup_at = coordinator.get_next_backup_at()
        return settings

    @app.put("/api/settings", response_model=SettingsOut)
    async def update_settings(payload: SettingsUpdate) -> SettingsOut:
        settings = db.update_settings(payload, config)
        coordinator.sync_backup_job()
        settings.next_backup_at = coordinator.get_next_backup_at()
        return settings

    @app.get("/api/backups", response_model=list[BackupInfo])
    async def list_backups() -> list[BackupInfo]:
        runtime = db.get_runtime_settings(config)
        backup_dir = Path(runtime.backup_dir).expanduser() if runtime.backup_dir else config.effective_backup_dir
        backups = await asyncio.to_thread(list_database_backups, backup_dir)
        return [BackupInfo(**b) for b in backups]

    @app.post("/api/backups/run", response_model=BackupInfo)
    async def trigger_backup() -> BackupInfo:
        try:
            created = await coordinator.run_backup_now()
            return BackupInfo(**created)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Backup failed: {exc}") from exc

    @app.post("/api/settings/test-email")
    async def test_email(payload: TestEmailRequest | None = None) -> dict[str, Any]:
        settings = db.get_runtime_settings(config)
        recipients_override = payload.recipients if payload else ""
        try:
            sent_to = await asyncio.to_thread(mail.send_test_email, settings, recipients_override)
            return {"status": "sent", "recipients": sent_to}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Failed to send test email: {exc}") from exc

    # --- Static Web UI ---

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    async def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
