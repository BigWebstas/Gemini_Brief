"""SMTP email delivery with plain Markdown and styled HTML rendering."""

from __future__ import annotations

import html
import re
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import markdown as md_lib

from gemini_brief.models import RuntimeSettings


def parse_recipients(raw: str) -> list[str]:
    parts = re.split(r"[,;\n]+", raw or "")
    seen: set[str] = set()
    recipients: list[str] = []
    for part in parts:
        addr = part.strip()
        if not addr:
            continue
        key = addr.lower()
        if key not in seen:
            seen.add(key)
            recipients.append(addr)
    return recipients


def render_markdown_email_html(title: str, markdown_content: str) -> str:
    body_html = md_lib.markdown(
        markdown_content,
        extensions=["extra", "sane_lists", "nl2br"],
    )
    safe_title = html.escape(title)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{safe_title}</title>
</head>
<body style="margin:0;padding:24px;background-color:#f4f6f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#1a202c;line-height:1.6;">
  <div style="max-width:720px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;">
    <div style="background:#0f172a;color:#f8fafc;padding:20px 28px;">
      <div style="font-size:12px;letter-spacing:0.08em;text-transform:uppercase;color:#94a3b8;margin-bottom:4px;">Gemini Brief</div>
      <div style="font-size:20px;font-weight:600;">{safe_title}</div>
    </div>
    <div style="padding:24px 28px;font-size:15px;">
      {body_html}
    </div>
    <div style="padding:14px 28px;background:#f8fafc;border-top:1px solid #e2e8f0;font-size:12px;color:#64748b;">
      Generated automatically by Gemini Brief with Google Search grounding.
    </div>
  </div>
</body>
</html>"""


class EmailService:
    """Sends compiled Markdown briefs via standard SMTP."""

    def send_markdown_email(
        self,
        settings: RuntimeSettings,
        recipients_raw: str,
        subject: str,
        markdown_content: str,
    ) -> list[str]:
        if not settings.smtp_host:
            raise ValueError("SMTP host is not configured. Configure SMTP in Settings or environment variables.")

        sender = settings.smtp_from or settings.smtp_username
        if not sender:
            raise ValueError("SMTP From address (or SMTP username) is required to send email.")

        recipients = parse_recipients(recipients_raw or settings.smtp_to)
        if not recipients:
            raise ValueError("No email recipients configured for this brief or in global default recipients.")

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = ", ".join(recipients)

        plain_part = MIMEText(markdown_content, "plain", "utf-8")
        html_part = MIMEText(render_markdown_email_html(subject, markdown_content), "html", "utf-8")
        msg.attach(plain_part)
        msg.attach(html_part)

        if settings.smtp_use_ssl:
            with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=30) as server:
                if settings.smtp_username:
                    server.login(settings.smtp_username, settings.smtp_password)
                server.sendmail(sender, recipients, msg.as_string())
        else:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as server:
                server.ehlo()
                if settings.smtp_use_tls:
                    server.starttls()
                    server.ehlo()
                if settings.smtp_username:
                    server.login(settings.smtp_username, settings.smtp_password)
                server.sendmail(sender, recipients, msg.as_string())

        return recipients

    def send_test_email(self, settings: RuntimeSettings, recipients_override: str = "") -> list[str]:
        sample_md = (
            "# Gemini Brief SMTP Test\n\n"
            "Your SMTP settings are working properly.\n\n"
            "## What happens next\n"
            "- Scheduled briefs with **Email Delivery** enabled will arrive in this format.\n"
            "- Both clean HTML and plain-text Markdown parts are included in every message.\n"
        )
        return self.send_markdown_email(
            settings=settings,
            recipients_raw=recipients_override or settings.smtp_to,
            subject="Gemini Brief — Test Email",
            markdown_content=sample_md,
        )
