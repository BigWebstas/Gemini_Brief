"""End-to-end API, scheduler, and persistence tests for Gemini Brief."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from gemini_brief.api import create_app
from gemini_brief.config import EnvConfig
from gemini_brief.email_service import EmailService
from gemini_brief.gemini_service import GeminiBriefResult, GeminiService
from gemini_brief.models import RuntimeSettings, SourceLink


class FakeGeminiService(GeminiService):
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def generate_brief(self, brief: dict, settings: RuntimeSettings) -> GeminiBriefResult:
        self.calls.append({"brief": brief, "model": settings.gemini_model})
        return GeminiBriefResult(
            markdown_content=(
                f"# {brief['title']}\n\n"
                "## Highlights\n"
                "- **Top Pick**: Compiled from Google Search.\n\n"
                "## Sources\n"
                "- [Example News](https://example.com/news)\n"
            ),
            sources=[SourceLink(title="Example News", url="https://example.com/news")],
            search_queries=[f"{brief['title']} latest"],
            model_used=settings.gemini_model,
        )


class FakeEmailService(EmailService):
    def __init__(self, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.sent: list[dict] = []

    def send_markdown_email(
        self,
        settings: RuntimeSettings,
        recipients_raw: str,
        subject: str,
        markdown_content: str,
    ) -> list[str]:
        if self.should_fail:
            raise RuntimeError("SMTP refused connection")
        recipients = [r.strip() for r in (recipients_raw or settings.smtp_to).split(",") if r.strip()]
        if not recipients:
            raise ValueError("No recipients")
        self.sent.append({"recipients": recipients, "subject": subject, "markdown": markdown_content})
        return recipients


def _make_env(
    tmp_path: Path,
    auth_username: str = "",
    auth_password: str = "",
    auth_secret: str = "",
    backup_dir: Path | None = None,
    inbox_dir: Path | None = None,
    backup_retention_count: int = 7,
) -> EnvConfig:
    return EnvConfig(
        data_dir=tmp_path,
        db_path=tmp_path / "test.db",
        timezone="UTC",
        gemini_api_key="env-secret-key",
        gemini_model="gemini-2.5-flash",
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_username="sender@example.com",
        smtp_password="smtp-secret-password",
        smtp_from="sender@example.com",
        smtp_to="default@example.com",
        smtp_use_tls=True,
        smtp_use_ssl=False,
        auth_username=auth_username,
        auth_password=auth_password,
        auth_secret=auth_secret,
        backup_enabled=True,
        backup_dir=backup_dir if backup_dir is not None else (tmp_path / "backups"),
        backup_cron="0 3 * * *",
        backup_retention_count=backup_retention_count,
        inbox_enabled=True,
        inbox_dir=inbox_dir if inbox_dir is not None else (tmp_path / "inbox"),
    )


def test_full_brief_lifecycle_schedule_run_and_email(tmp_path: Path):
    fake_gemini = FakeGeminiService()
    fake_email = FakeEmailService()
    app = create_app(env=_make_env(tmp_path), gemini_service=fake_gemini, email_service=fake_email)

    with TestClient(app) as client:
        # Web UI root loads
        root = client.get("/")
        assert root.status_code == 200
        assert "Gemini Brief" in root.text

        # Health starts with 0 scheduled jobs
        health = client.get("/api/health").json()
        assert health["status"] == "ok"
        assert health["scheduled_jobs"] == 0

        # Create brief with places, topics, areas, cron, and email enabled
        create_res = client.post(
            "/api/briefs",
            json={
                "title": "Denver Food & Tech",
                "places": ["Denver, CO", "Boulder, CO"],
                "topics": ["new restaurants", "AI meetups"],
                "areas": ["RiNo", "Downtown"],
                "instructions": "Keep items concise.",
                "cron_expression": "0 8 * * 1-5",
                "timezone": "America/Denver",
                "enabled": True,
                "send_email": True,
                "email_recipients": "team@example.com",
            },
        )
        assert create_res.status_code == 201
        brief = create_res.json()
        assert brief["next_run_at"] is not None
        assert brief["places"] == ["Denver, CO", "Boulder, CO"]

        # Scheduler should now have 1 job
        assert client.get("/api/health").json()["scheduled_jobs"] == 1

        # Run synchronously via ?wait=true
        run_res = client.post(f"/api/briefs/{brief['id']}/run?wait=true")
        assert run_res.status_code == 200
        run = run_res.json()
        assert run["status"] == "completed"
        assert run["email_status"] == "sent"
        assert "# Denver Food & Tech" in run["markdown_content"]
        assert len(run["sources"]) == 1
        assert len(fake_email.sent) == 1
        assert fake_email.sent[0]["recipients"] == ["team@example.com"]

        # Download raw Markdown file
        md_res = client.get(f"/api/runs/{run['id']}/markdown")
        assert md_res.status_code == 200
        assert "text/markdown" in md_res.headers["content-type"]
        assert "# Denver Food & Tech" in md_res.text

        # Re-send email to custom recipient
        resend_res = client.post(
            f"/api/runs/{run['id']}/email",
            json={"recipients": "extra@example.com"},
        )
        assert resend_res.status_code == 200
        assert fake_email.sent[-1]["recipients"] == ["extra@example.com"]

        # Pause brief removes scheduled job
        pause_payload = {
            "title": brief["title"],
            "places": brief["places"],
            "topics": brief["topics"],
            "areas": brief["areas"],
            "instructions": brief["instructions"],
            "cron_expression": brief["cron_expression"],
            "timezone": brief["timezone"],
            "enabled": False,
            "send_email": False,
            "email_recipients": "",
        }
        updated = client.put(f"/api/briefs/{brief['id']}", json=pause_payload).json()
        assert updated["enabled"] is False
        assert updated["next_run_at"] is None
        assert client.get("/api/health").json()["scheduled_jobs"] == 0

        # Delete brief removes brief and cascaded runs
        del_res = client.delete(f"/api/briefs/{brief['id']}")
        assert del_res.status_code == 204
        assert client.get("/api/runs").json() == []


def test_email_failure_still_preserves_compiled_markdown(tmp_path: Path):
    fake_gemini = FakeGeminiService()
    failing_email = FakeEmailService(should_fail=True)
    app = create_app(env=_make_env(tmp_path), gemini_service=fake_gemini, email_service=failing_email)

    with TestClient(app) as client:
        brief = client.post(
            "/api/briefs",
            json={
                "title": "AI Weekly",
                "topics": ["Gemini"],
                "send_email": True,
            },
        ).json()

        run = client.post(f"/api/briefs/{brief['id']}/run?wait=true").json()
        assert run["status"] == "completed"
        assert "# AI Weekly" in run["markdown_content"]
        assert run["email_status"] == "failed"
        assert "SMTP refused connection" in run["email_error"]


def test_settings_mask_secrets_and_support_ui_overrides(tmp_path: Path):
    fake_email = FakeEmailService()
    app = create_app(env=_make_env(tmp_path), gemini_service=FakeGeminiService(), email_service=fake_email)

    with TestClient(app) as client:
        initial = client.get("/api/settings").json()
        assert initial["has_gemini_api_key"] is True
        assert initial["gemini_api_key_source"] == "env"
        assert "gemini_api_key" not in initial
        assert "smtp_password" not in initial

        updated = client.put(
            "/api/settings",
            json={
                "gemini_api_key": "ui-override-key",
                "gemini_model": "gemini-2.5-pro",
                "smtp_to": "alerts@example.com",
            },
        ).json()
        assert updated["gemini_api_key_source"] == "ui"
        assert updated["gemini_model"] == "gemini-2.5-pro"
        assert updated["smtp_to"] == "alerts@example.com"

        # Send test email works via API
        test_res = client.post("/api/settings/test-email", json={"recipients": ""})
        assert test_res.status_code == 200
        assert test_res.json()["recipients"] == ["alerts@example.com"]


def test_env_auth_protects_api_and_manages_sessions(tmp_path: Path):
    env = _make_env(tmp_path, auth_username="webstas", auth_password="super-secret-password")
    app = create_app(env=env, gemini_service=FakeGeminiService(), email_service=FakeEmailService())

    with TestClient(app) as client:
        # Healthcheck & auth status remain accessible while unauthenticated
        assert client.get("/api/health").status_code == 200
        status = client.get("/api/auth/status").json()
        assert status == {"auth_enabled": True, "authenticated": False, "username": None}

        # Protected API endpoints reject unauthenticated requests
        assert client.get("/api/briefs").status_code == 401
        assert client.get("/api/runs").status_code == 401
        assert client.get("/api/settings").status_code == 401

        # Wrong credentials fail
        bad = client.post("/api/auth/login", json={"username": "webstas", "password": "wrong"})
        assert bad.status_code == 401
        bad_user = client.post(
            "/api/auth/login", json={"username": "admin", "password": "super-secret-password"}
        )
        assert bad_user.status_code == 401

        # Tampered cookie is rejected
        client.cookies.set("gemini_brief_session", "ZmFrZQ==.9999999999.deadbeef")
        assert client.get("/api/briefs").status_code == 401
        client.cookies.clear()

        # Valid login sets HttpOnly session cookie and unlocks API
        ok = client.post(
            "/api/auth/login",
            json={"username": "webstas", "password": "super-secret-password"},
        )
        assert ok.status_code == 200
        assert ok.json() == {"auth_enabled": True, "authenticated": True, "username": "webstas"}
        assert "httponly" in ok.headers.get("set-cookie", "").lower()

        assert client.get("/api/auth/status").json()["authenticated"] is True
        assert client.get("/api/briefs").status_code == 200
        assert client.get("/api/settings").status_code == 200

        # Logout invalidates session
        saved_cookie = client.cookies.get("gemini_brief_session")
        assert saved_cookie
        out = client.post("/api/auth/logout")
        assert out.status_code == 200
        assert client.get("/api/briefs").status_code == 401

    # Rotating AUTH_PASSWORD invalidates previously issued cookies
    rotated_app = create_app(
        env=_make_env(tmp_path, auth_username="webstas", auth_password="new-rotated-password"),
        gemini_service=FakeGeminiService(),
        email_service=FakeEmailService(),
    )
    with TestClient(rotated_app) as client:
        client.cookies.set("gemini_brief_session", saved_cookie)
        assert client.get("/api/briefs").status_code == 401


def test_auto_backup_and_inbox_markdown_export(tmp_path: Path):
    import sqlite3

    custom_backups = tmp_path / "custom-backups"
    custom_inbox = tmp_path / "custom-inbox"
    env = _make_env(
        tmp_path,
        backup_dir=custom_backups,
        inbox_dir=custom_inbox,
        backup_retention_count=2,
    )
    app = create_app(env=env, gemini_service=FakeGeminiService(), email_service=FakeEmailService())

    with TestClient(app) as client:
        # Settings expose scheduled backup and inbox paths
        settings = client.get("/api/settings").json()
        assert settings["backup_enabled"] is True
        assert settings["backup_dir"] == str(custom_backups)
        assert settings["next_backup_at"] is not None
        assert settings["inbox_enabled"] is True
        assert settings["inbox_dir"] == str(custom_inbox)

        # Create and run a brief -> Markdown is automatically written into inbox_dir
        brief = client.post(
            "/api/briefs",
            json={
                "title": "Denver Events",
                "places": ["Denver, CO"],
                "topics": ["live music"],
                "areas": ["RiNo"],
            },
        ).json()

        run = client.post(f"/api/briefs/{brief['id']}/run?wait=true").json()
        assert run["status"] == "completed"
        assert run["inbox_error"] == ""
        assert run["inbox_path"]
        exported_file = Path(run["inbox_path"])
        assert exported_file.exists()
        assert exported_file.parent == custom_inbox
        content = exported_file.read_text(encoding="utf-8")
        assert 'title: "Denver Events"' in content
        assert 'places: ["Denver, CO"]' in content
        assert "# Denver Events" in content

        # Second run in the same minute gets a unique filename instead of overwriting
        run2 = client.post(f"/api/briefs/{brief['id']}/run?wait=true").json()
        exported_file2 = Path(run2["inbox_path"])
        assert exported_file2.exists()
        assert exported_file2 != exported_file

        # Trigger 3 backups -> retention=2 prunes the oldest automatically
        created_names = []
        for _ in range(3):
            res = client.post("/api/backups/run")
            assert res.status_code == 200
            created_names.append(res.json()["filename"])

        listed = client.get("/api/backups").json()
        assert len(listed) == 2

        # Verify the backup file is a valid readable SQLite database containing our brief
        latest_backup_path = Path(listed[0]["path"])
        assert latest_backup_path.exists()
        conn = sqlite3.connect(latest_backup_path)
        try:
            titles = [row[0] for row in conn.execute("SELECT title FROM briefs").fetchall()]
            assert titles == ["Denver Events"]
        finally:
            conn.close()

        # Override backup and inbox settings via Settings API (as the Settings page does)
        bad_cron = client.put("/api/settings", json={"backup_cron": "not a cron"})
        assert bad_cron.status_code == 422

        ui_backup_dir = tmp_path / "ui-backups"
        ui_inbox_dir = tmp_path / "ui-inbox"
        updated = client.put(
            "/api/settings",
            json={
                "backup_enabled": False,
                "backup_dir": str(ui_backup_dir),
                "backup_cron": "30 4 * * *",
                "backup_retention_count": 3,
                "inbox_enabled": True,
                "inbox_dir": str(ui_inbox_dir),
            },
        )
        assert updated.status_code == 200
        u = updated.json()
        assert u["backup_enabled"] is False
        assert u["next_backup_at"] is None
        assert u["backup_dir"] == str(ui_backup_dir)
        assert u["backup_cron"] == "30 4 * * *"
        assert u["backup_retention_count"] == 3
        assert u["inbox_dir"] == str(ui_inbox_dir)

        # New brief run exports to the UI-configured inbox directory
        run3 = client.post(f"/api/briefs/{brief['id']}/run?wait=true").json()
        assert Path(run3["inbox_path"]).parent == ui_inbox_dir
        assert Path(run3["inbox_path"]).exists()

        # Manual backup uses the UI-configured backup directory
        b_res = client.post("/api/backups/run")
        assert b_res.status_code == 200
        assert Path(b_res.json()["path"]).parent == ui_backup_dir

        # Re-enabling backups reschedules the cron job, and disabling inbox skips export
        re_enabled = client.put(
            "/api/settings",
            json={"backup_enabled": True, "inbox_enabled": False},
        ).json()
        assert re_enabled["next_backup_at"] is not None
        run4 = client.post(f"/api/briefs/{brief['id']}/run?wait=true").json()
        assert run4["inbox_path"] == ""
        assert run4["inbox_error"] == ""
