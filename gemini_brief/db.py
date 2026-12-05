"""SQLite persistence layer for briefs, runs, and settings."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from gemini_brief.config import EnvConfig
from gemini_brief.models import (
    BriefCreate,
    BriefUpdate,
    RuntimeSettings,
    SettingsOut,
    SettingsUpdate,
    SourceLink,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS briefs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    topics_json TEXT NOT NULL DEFAULT '[]',
    places_json TEXT NOT NULL DEFAULT '[]',
    areas_json TEXT NOT NULL DEFAULT '[]',
    instructions TEXT NOT NULL DEFAULT '',
    cron_expression TEXT NOT NULL DEFAULT '0 8 * * *',
    timezone TEXT NOT NULL DEFAULT 'UTC',
    enabled INTEGER NOT NULL DEFAULT 1,
    send_email INTEGER NOT NULL DEFAULT 0,
    email_recipients TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brief_id INTEGER NOT NULL REFERENCES briefs(id) ON DELETE CASCADE,
    trigger_type TEXT NOT NULL,
    status TEXT NOT NULL,
    markdown_content TEXT NOT NULL DEFAULT '',
    sources_json TEXT NOT NULL DEFAULT '[]',
    search_queries_json TEXT NOT NULL DEFAULT '[]',
    model_used TEXT NOT NULL DEFAULT '',
    email_status TEXT NOT NULL DEFAULT 'skipped',
    email_error TEXT NOT NULL DEFAULT '',
    inbox_path TEXT NOT NULL DEFAULT '',
    inbox_error TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_runs_brief_started
    ON runs (brief_id, started_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Database:
    """Thin SQLite repository with WAL mode and foreign keys enabled."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            existing_cols = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(runs)").fetchall()
            }
            if "inbox_path" not in existing_cols:
                conn.execute("ALTER TABLE runs ADD COLUMN inbox_path TEXT NOT NULL DEFAULT ''")
            if "inbox_error" not in existing_cols:
                conn.execute("ALTER TABLE runs ADD COLUMN inbox_error TEXT NOT NULL DEFAULT ''")

    def mark_stale_runs_failed(self) -> int:
        now = utc_now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE runs
                SET status = 'failed',
                    error_message = CASE
                        WHEN error_message = '' THEN 'Interrupted by server restart'
                        ELSE error_message
                    END,
                    finished_at = COALESCE(finished_at, ?)
                WHERE status = 'running'
                """,
                (now,),
            )
            return cursor.rowcount

    # --- Briefs ---

    @staticmethod
    def _row_to_brief_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "topics": json.loads(row["topics_json"] or "[]"),
            "places": json.loads(row["places_json"] or "[]"),
            "areas": json.loads(row["areas_json"] or "[]"),
            "instructions": row["instructions"],
            "cron_expression": row["cron_expression"],
            "timezone": row["timezone"],
            "enabled": bool(row["enabled"]),
            "send_email": bool(row["send_email"]),
            "email_recipients": row["email_recipients"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_briefs(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM briefs ORDER BY enabled DESC, updated_at DESC, id DESC"
            ).fetchall()
            return [self._row_to_brief_dict(row) for row in rows]

    def get_brief(self, brief_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM briefs WHERE id = ?", (brief_id,)).fetchone()
            return self._row_to_brief_dict(row) if row else None

    def create_brief(self, data: BriefCreate) -> dict[str, Any]:
        now = utc_now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO briefs (
                    title, topics_json, places_json, areas_json, instructions,
                    cron_expression, timezone, enabled, send_email, email_recipients,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data.title,
                    json.dumps(data.topics),
                    json.dumps(data.places),
                    json.dumps(data.areas),
                    data.instructions,
                    data.cron_expression,
                    data.timezone,
                    1 if data.enabled else 0,
                    1 if data.send_email else 0,
                    data.email_recipients,
                    now,
                    now,
                ),
            )
            brief_id = int(cursor.lastrowid)
            row = conn.execute("SELECT * FROM briefs WHERE id = ?", (brief_id,)).fetchone()
            assert row is not None
            return self._row_to_brief_dict(row)

    def update_brief(self, brief_id: int, data: BriefUpdate) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE briefs
                SET title = ?,
                    topics_json = ?,
                    places_json = ?,
                    areas_json = ?,
                    instructions = ?,
                    cron_expression = ?,
                    timezone = ?,
                    enabled = ?,
                    send_email = ?,
                    email_recipients = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    data.title,
                    json.dumps(data.topics),
                    json.dumps(data.places),
                    json.dumps(data.areas),
                    data.instructions,
                    data.cron_expression,
                    data.timezone,
                    1 if data.enabled else 0,
                    1 if data.send_email else 0,
                    data.email_recipients,
                    now,
                    brief_id,
                ),
            )
            if cursor.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM briefs WHERE id = ?", (brief_id,)).fetchone()
            return self._row_to_brief_dict(row) if row else None

    def delete_brief(self, brief_id: int) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM briefs WHERE id = ?", (brief_id,))
            return cursor.rowcount > 0

    # --- Runs ---

    @staticmethod
    def _row_to_run_dict(row: sqlite3.Row) -> dict[str, Any]:
        brief_title = row["brief_title"] if "brief_title" in row.keys() else ""
        return {
            "id": row["id"],
            "brief_id": row["brief_id"],
            "brief_title": brief_title or "",
            "trigger_type": row["trigger_type"],
            "status": row["status"],
            "markdown_content": row["markdown_content"],
            "sources": json.loads(row["sources_json"] or "[]"),
            "search_queries": json.loads(row["search_queries_json"] or "[]"),
            "model_used": row["model_used"],
            "email_status": row["email_status"],
            "email_error": row["email_error"],
            "inbox_path": row["inbox_path"] if "inbox_path" in row.keys() else "",
            "inbox_error": row["inbox_error"] if "inbox_error" in row.keys() else "",
            "error_message": row["error_message"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }

    def create_run(self, brief_id: int, trigger_type: str, model_used: str = "") -> dict[str, Any]:
        now = utc_now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO runs (
                    brief_id, trigger_type, status, model_used, started_at
                ) VALUES (?, ?, 'running', ?, ?)
                """,
                (brief_id, trigger_type, model_used, now),
            )
            run_id = int(cursor.lastrowid)
            row = conn.execute(
                """
                SELECT r.*, b.title AS brief_title
                FROM runs r
                JOIN briefs b ON b.id = r.brief_id
                WHERE r.id = ?
                """,
                (run_id,),
            ).fetchone()
            assert row is not None
            return self._row_to_run_dict(row)

    def complete_run(
        self,
        run_id: int,
        markdown_content: str,
        sources: list[SourceLink],
        search_queries: list[str],
        model_used: str,
        email_status: str = "skipped",
        email_error: str = "",
        inbox_path: str = "",
        inbox_error: str = "",
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        sources_payload = [s.model_dump() for s in sources]
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE runs
                SET status = 'completed',
                    markdown_content = ?,
                    sources_json = ?,
                    search_queries_json = ?,
                    model_used = ?,
                    email_status = ?,
                    email_error = ?,
                    inbox_path = ?,
                    inbox_error = ?,
                    error_message = '',
                    finished_at = ?
                WHERE id = ?
                """,
                (
                    markdown_content,
                    json.dumps(sources_payload),
                    json.dumps(search_queries),
                    model_used,
                    email_status,
                    email_error,
                    inbox_path,
                    inbox_error,
                    now,
                    run_id,
                ),
            )
            row = conn.execute(
                """
                SELECT r.*, b.title AS brief_title
                FROM runs r
                JOIN briefs b ON b.id = r.brief_id
                WHERE r.id = ?
                """,
                (run_id,),
            ).fetchone()
            return self._row_to_run_dict(row) if row else None

    def fail_run(self, run_id: int, error_message: str) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE runs
                SET status = 'failed',
                    error_message = ?,
                    finished_at = ?
                WHERE id = ?
                """,
                (error_message, now, run_id),
            )
            row = conn.execute(
                """
                SELECT r.*, b.title AS brief_title
                FROM runs r
                JOIN briefs b ON b.id = r.brief_id
                WHERE r.id = ?
                """,
                (run_id,),
            ).fetchone()
            return self._row_to_run_dict(row) if row else None

    def update_run_email_status(
        self, run_id: int, email_status: str, email_error: str = ""
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE runs
                SET email_status = ?, email_error = ?
                WHERE id = ?
                """,
                (email_status, email_error, run_id),
            )
            row = conn.execute(
                """
                SELECT r.*, b.title AS brief_title
                FROM runs r
                JOIN briefs b ON b.id = r.brief_id
                WHERE r.id = ?
                """,
                (run_id,),
            ).fetchone()
            return self._row_to_run_dict(row) if row else None

    def get_run(self, run_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT r.*, b.title AS brief_title
                FROM runs r
                JOIN briefs b ON b.id = r.brief_id
                WHERE r.id = ?
                """,
                (run_id,),
            ).fetchone()
            return self._row_to_run_dict(row) if row else None

    def list_runs_for_brief(self, brief_id: int, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT r.*, b.title AS brief_title
                FROM runs r
                JOIN briefs b ON b.id = r.brief_id
                WHERE r.brief_id = ?
                ORDER BY r.started_at DESC, r.id DESC
                LIMIT ?
                """,
                (brief_id, limit),
            ).fetchall()
            return [self._row_to_run_dict(row) for row in rows]

    def list_recent_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT r.*, b.title AS brief_title
                FROM runs r
                JOIN briefs b ON b.id = r.brief_id
                ORDER BY r.started_at DESC, r.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._row_to_run_dict(row) for row in rows]

    def get_latest_runs_by_brief(self) -> dict[int, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT r.*, b.title AS brief_title
                FROM runs r
                JOIN briefs b ON b.id = r.brief_id
                WHERE r.id IN (
                    SELECT MAX(id) FROM runs GROUP BY brief_id
                )
                """
            ).fetchall()
            return {int(row["brief_id"]): self._row_to_run_dict(row) for row in rows}

    def delete_run(self, run_id: int) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
            return cursor.rowcount > 0

    # --- Settings ---

    def get_or_create_internal_value(self, key: str, factory: Any) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
            if row and row["value"]:
                return str(row["value"])
            generated = str(factory())
            conn.execute(
                """
                INSERT INTO app_settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, generated),
            )
            return generated

    def _raw_settings(self) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
            return {str(row["key"]): str(row["value"]) for row in rows}

    def get_runtime_settings(self, env: EnvConfig) -> RuntimeSettings:
        stored = self._raw_settings()

        def pick_str(key: str, fallback: str) -> str:
            val = stored.get(key)
            if val is not None and val != "":
                return val
            return fallback

        def pick_int(key: str, fallback: int) -> int:
            val = stored.get(key)
            if val is not None and val != "":
                try:
                    return int(val)
                except ValueError:
                    return fallback
            return fallback

        def pick_bool(key: str, fallback: bool) -> bool:
            val = stored.get(key)
            if val is not None and val != "":
                return val.lower() in {"1", "true", "yes", "on"}
            return fallback

        return RuntimeSettings(
            gemini_api_key=pick_str("gemini_api_key", env.gemini_api_key),
            gemini_model=pick_str("gemini_model", env.gemini_model),
            smtp_host=pick_str("smtp_host", env.smtp_host),
            smtp_port=pick_int("smtp_port", env.smtp_port),
            smtp_username=pick_str("smtp_username", env.smtp_username),
            smtp_password=pick_str("smtp_password", env.smtp_password),
            smtp_from=pick_str("smtp_from", env.smtp_from),
            smtp_to=pick_str("smtp_to", env.smtp_to),
            smtp_use_tls=pick_bool("smtp_use_tls", env.smtp_use_tls),
            smtp_use_ssl=pick_bool("smtp_use_ssl", env.smtp_use_ssl),
            backup_enabled=pick_bool("backup_enabled", env.backup_enabled),
            backup_dir=pick_str("backup_dir", str(env.effective_backup_dir)),
            backup_cron=pick_str("backup_cron", env.backup_cron),
            backup_retention_count=max(0, pick_int("backup_retention_count", env.backup_retention_count)),
            inbox_enabled=pick_bool("inbox_enabled", env.inbox_enabled),
            inbox_dir=pick_str("inbox_dir", str(env.inbox_dir) if env.inbox_dir else ""),
        )

    def get_public_settings(self, env: EnvConfig) -> SettingsOut:
        stored = self._raw_settings()
        eff = self.get_runtime_settings(env)

        if stored.get("gemini_api_key"):
            gemini_source = "ui"
        elif env.gemini_api_key:
            gemini_source = "env"
        else:
            gemini_source = "none"

        if stored.get("smtp_password"):
            smtp_pw_source = "ui"
        elif env.smtp_password:
            smtp_pw_source = "env"
        else:
            smtp_pw_source = "none"

        smtp_configured = bool(eff.smtp_host and (eff.smtp_from or eff.smtp_username))

        return SettingsOut(
            has_gemini_api_key=bool(eff.gemini_api_key),
            gemini_api_key_source=gemini_source,
            gemini_model=eff.gemini_model,
            smtp_host=eff.smtp_host,
            smtp_port=eff.smtp_port,
            smtp_username=eff.smtp_username,
            has_smtp_password=bool(eff.smtp_password),
            smtp_password_source=smtp_pw_source,
            smtp_from=eff.smtp_from,
            smtp_to=eff.smtp_to,
            smtp_use_tls=eff.smtp_use_tls,
            smtp_use_ssl=eff.smtp_use_ssl,
            smtp_configured=smtp_configured,
            default_timezone=env.timezone,
            backup_enabled=eff.backup_enabled,
            backup_dir=eff.backup_dir,
            backup_cron=eff.backup_cron,
            backup_retention_count=eff.backup_retention_count,
            inbox_enabled=eff.inbox_enabled,
            inbox_dir=eff.inbox_dir,
        )

    def update_settings(self, patch: SettingsUpdate, env: EnvConfig) -> SettingsOut:
        updates: dict[str, str | None] = {}

        if patch.clear_gemini_api_key:
            updates["gemini_api_key"] = None
        elif patch.gemini_api_key is not None and patch.gemini_api_key.strip() != "":
            updates["gemini_api_key"] = patch.gemini_api_key.strip()

        if patch.clear_smtp_password:
            updates["smtp_password"] = None
        elif patch.smtp_password is not None and patch.smtp_password != "":
            updates["smtp_password"] = patch.smtp_password

        string_fields = [
            "gemini_model",
            "smtp_host",
            "smtp_username",
            "smtp_from",
            "smtp_to",
            "backup_dir",
            "backup_cron",
            "inbox_dir",
        ]
        for field in string_fields:
            val = getattr(patch, field)
            if val is not None:
                cleaned = val.strip()
                updates[field] = cleaned if cleaned else None

        if patch.smtp_port is not None:
            updates["smtp_port"] = str(patch.smtp_port)
        if patch.smtp_use_tls is not None:
            updates["smtp_use_tls"] = "true" if patch.smtp_use_tls else "false"
        if patch.smtp_use_ssl is not None:
            updates["smtp_use_ssl"] = "true" if patch.smtp_use_ssl else "false"
        if patch.backup_enabled is not None:
            updates["backup_enabled"] = "true" if patch.backup_enabled else "false"
        if patch.backup_retention_count is not None:
            updates["backup_retention_count"] = str(patch.backup_retention_count)
        if patch.inbox_enabled is not None:
            updates["inbox_enabled"] = "true" if patch.inbox_enabled else "false"

        with self._connect() as conn:
            for key, val in updates.items():
                if val is None:
                    conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))
                else:
                    conn.execute(
                        """
                        INSERT INTO app_settings (key, value) VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value
                        """,
                        (key, val),
                    )

        return self.get_public_settings(env)
