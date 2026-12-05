"""Environment-driven default configuration for Gemini Brief."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


@dataclass(frozen=True)
class EnvConfig:
    data_dir: Path
    db_path: Path
    timezone: str
    gemini_api_key: str
    gemini_model: str
    smtp_host: str
    smtp_port: int
    smtp_username: str
    smtp_password: str
    smtp_from: str
    smtp_to: str
    smtp_use_tls: bool
    smtp_use_ssl: bool
    auth_username: str = ""
    auth_password: str = ""
    auth_secret: str = ""
    backup_enabled: bool = True
    backup_dir: Path | None = None
    backup_cron: str = "0 3 * * *"
    backup_retention_count: int = 7
    inbox_enabled: bool = True
    inbox_dir: Path | None = None

    @property
    def effective_backup_dir(self) -> Path:
        return self.backup_dir if self.backup_dir is not None else (self.data_dir / "backups")

    @property
    def effective_inbox_dir(self) -> Path | None:
        if not self.inbox_enabled:
            return None
        return self.inbox_dir

    @property
    def auth_enabled(self) -> bool:
        return bool(self.auth_password)

    @property
    def effective_auth_username(self) -> str:
        return self.auth_username or "admin"

    @classmethod
    def from_env(cls) -> "EnvConfig":
        data_dir = Path(os.getenv("DATA_DIR", "./data")).expanduser()
        raw_backup_dir = os.getenv("BACKUP_DIR", "").strip()
        backup_dir = Path(raw_backup_dir).expanduser() if raw_backup_dir else (data_dir / "backups")
        raw_inbox_dir = os.getenv("INBOX_DIR")
        if raw_inbox_dir is None:
            inbox_dir: Path | None = Path("/inbox")
        else:
            cleaned_inbox = raw_inbox_dir.strip()
            inbox_dir = Path(cleaned_inbox).expanduser() if cleaned_inbox else None

        return cls(
            data_dir=data_dir,
            db_path=data_dir / "gemini_brief.db",
            timezone=os.getenv("TZ", "UTC").strip() or "UTC",
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
            smtp_host=os.getenv("SMTP_HOST", "").strip(),
            smtp_port=_env_int("SMTP_PORT", 587),
            smtp_username=os.getenv("SMTP_USERNAME", "").strip(),
            smtp_password=os.getenv("SMTP_PASSWORD", ""),
            smtp_from=os.getenv("SMTP_FROM", "").strip(),
            smtp_to=os.getenv("SMTP_TO", "").strip(),
            smtp_use_tls=_env_bool("SMTP_USE_TLS", True),
            smtp_use_ssl=_env_bool("SMTP_USE_SSL", False),
            auth_username=os.getenv("AUTH_USERNAME", "").strip(),
            auth_password=os.getenv("AUTH_PASSWORD", ""),
            auth_secret=os.getenv("AUTH_SECRET", "").strip(),
            backup_enabled=_env_bool("BACKUP_ENABLED", True),
            backup_dir=backup_dir,
            backup_cron=os.getenv("BACKUP_CRON", "0 3 * * *").strip() or "0 3 * * *",
            backup_retention_count=max(0, _env_int("BACKUP_RETENTION_COUNT", 7)),
            inbox_enabled=_env_bool("INBOX_EXPORT_ENABLED", True),
            inbox_dir=inbox_dir,
        )
