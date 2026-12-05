"""Pydantic models and validation helpers for Gemini Brief."""

from __future__ import annotations

from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apscheduler.triggers.cron import CronTrigger
from pydantic import BaseModel, Field, field_validator, model_validator


def normalize_tags(values: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in values:
        item = raw.strip()
        if not item:
            continue
        key = item.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(item)
    return cleaned


def validate_timezone_name(tz_name: str) -> str:
    value = tz_name.strip() or "UTC"
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown timezone: {value}") from exc
    return value


def validate_cron_expression(expr: str, tz_name: str = "UTC") -> str:
    value = " ".join(expr.strip().split())
    parts = value.split(" ")
    if len(parts) != 5:
        raise ValueError("Cron expression must have exactly 5 fields: minute hour day month weekday")
    try:
        CronTrigger.from_crontab(value, timezone=ZoneInfo(tz_name))
    except Exception as exc:
        raise ValueError(f"Invalid cron expression '{value}': {exc}") from exc
    return value


class SourceLink(BaseModel):
    title: str
    url: str


class BriefBase(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    topics: list[str] = Field(default_factory=list)
    places: list[str] = Field(default_factory=list)
    areas: list[str] = Field(default_factory=list)
    instructions: str = Field(default="", max_length=4000)
    cron_expression: str = Field(default="0 8 * * *")
    timezone: str = Field(default="UTC")
    enabled: bool = Field(default=True)
    send_email: bool = Field(default=False)
    email_recipients: str = Field(default="", max_length=1000)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Title cannot be blank")
        return cleaned

    @field_validator("topics", "places", "areas")
    @classmethod
    def _clean_lists(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)

    @field_validator("instructions", "email_recipients")
    @classmethod
    def _clean_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, value: str) -> str:
        return validate_timezone_name(value)

    @model_validator(mode="after")
    def _check_brief_integrity(self) -> "BriefBase":
        self.cron_expression = validate_cron_expression(self.cron_expression, self.timezone)
        if not (self.topics or self.places or self.areas or self.instructions):
            raise ValueError(
                "Add at least one topic, place, area, or custom instruction so Gemini knows what to search."
            )
        return self


class BriefCreate(BriefBase):
    pass


class BriefUpdate(BriefBase):
    pass


class RunSummary(BaseModel):
    id: int
    brief_id: int
    trigger_type: Literal["manual", "scheduled"]
    status: Literal["running", "completed", "failed"]
    model_used: str = ""
    email_status: Literal["skipped", "sent", "failed"] = "skipped"
    email_error: str = ""
    inbox_path: str = ""
    inbox_error: str = ""
    error_message: str = ""
    started_at: str
    finished_at: str | None = None


class RunOut(RunSummary):
    brief_title: str = ""
    markdown_content: str = ""
    sources: list[SourceLink] = Field(default_factory=list)
    search_queries: list[str] = Field(default_factory=list)


class BriefOut(BriefBase):
    id: int
    created_at: str
    updated_at: str
    next_run_at: str | None = None
    latest_run: RunSummary | None = None


class RuntimeSettings(BaseModel):
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: str = ""
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    backup_enabled: bool = True
    backup_dir: str = "/data/backups"
    backup_cron: str = "0 3 * * *"
    backup_retention_count: int = 7
    inbox_enabled: bool = True
    inbox_dir: str = "/inbox"


class SettingsOut(BaseModel):
    has_gemini_api_key: bool
    gemini_api_key_source: Literal["ui", "env", "none"]
    gemini_model: str
    smtp_host: str
    smtp_port: int
    smtp_username: str
    has_smtp_password: bool
    smtp_password_source: Literal["ui", "env", "none"]
    smtp_from: str
    smtp_to: str
    smtp_use_tls: bool
    smtp_use_ssl: bool
    smtp_configured: bool
    default_timezone: str
    backup_enabled: bool = True
    backup_dir: str = ""
    backup_cron: str = "0 3 * * *"
    backup_retention_count: int = 7
    next_backup_at: str | None = None
    inbox_enabled: bool = True
    inbox_dir: str = ""


class BackupInfo(BaseModel):
    filename: str
    path: str
    size_bytes: int
    created_at: str


class SettingsUpdate(BaseModel):
    gemini_api_key: str | None = None
    clear_gemini_api_key: bool = False
    gemini_model: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: str | None = None
    clear_smtp_password: bool = False
    smtp_from: str | None = None
    smtp_to: str | None = None
    smtp_use_tls: bool | None = None
    smtp_use_ssl: bool | None = None
    backup_enabled: bool | None = None
    backup_dir: str | None = Field(default=None, max_length=1000)
    backup_cron: str | None = Field(default=None, max_length=100)
    backup_retention_count: int | None = Field(default=None, ge=0, le=3650)
    inbox_enabled: bool | None = None
    inbox_dir: str | None = Field(default=None, max_length=1000)

    @field_validator("backup_cron")
    @classmethod
    def _validate_backup_cron(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return ""
        return validate_cron_expression(cleaned, "UTC")


class SendEmailRequest(BaseModel):
    recipients: str = Field(default="", max_length=1000)


class TestEmailRequest(BaseModel):
    recipients: str = Field(default="", max_length=1000)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=160)
    password: str = Field(..., min_length=1, max_length=512)


class AuthStatusOut(BaseModel):
    auth_enabled: bool
    authenticated: bool
    username: str | None = None
