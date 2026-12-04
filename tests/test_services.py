"""Unit tests for Gemini prompt/grounding compilation and email delivery."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from gemini_brief.email_service import EmailService, parse_recipients, render_markdown_email_html
from gemini_brief.gemini_service import (
    GeminiService,
    append_sources_section,
    build_brief_prompt,
    extract_grounding_info,
)
from gemini_brief.models import BriefCreate, RuntimeSettings, SourceLink


def test_brief_validation_normalizes_tags_and_rejects_empty_scope():
    brief = BriefCreate(
        title="  Denver Weekend  ",
        places=["Denver, CO", "denver, co", " Boulder "],
        topics=["Live Music", ""],
        areas=["RiNo"],
        cron_expression="0   8  * * 5",
        timezone="America/Denver",
    )
    assert brief.title == "Denver Weekend"
    assert brief.places == ["Denver, CO", "Boulder"]
    assert brief.topics == ["Live Music"]
    assert brief.cron_expression == "0 8 * * 5"

    with pytest.raises(ValueError, match="Add at least one topic"):
        BriefCreate(title="Empty Scope")

    with pytest.raises(ValueError, match="5 fields"):
        BriefCreate(title="Bad Cron", topics=["news"], cron_expression="0 8 * *")

    with pytest.raises(ValueError, match="Unknown timezone"):
        BriefCreate(title="Bad TZ", topics=["news"], timezone="Mars/Olympus")


def test_build_brief_prompt_includes_places_topics_areas_and_instructions():
    prompt = build_brief_prompt(
        {
            "title": "Front Range Digest",
            "places": ["Denver, CO", "Boulder"],
            "topics": ["concerts", "restaurants"],
            "areas": ["RiNo", "Downtown"],
            "instructions": "Include ticket prices.",
            "timezone": "America/Denver",
        },
        now=datetime(2026, 6, 15, 15, 0, tzinfo=timezone.utc),
    )
    assert "Front Range Digest" in prompt
    assert "Denver, CO, Boulder" in prompt
    assert "concerts, restaurants" in prompt
    assert "RiNo, Downtown" in prompt
    assert "Include ticket prices." in prompt


def test_extract_grounding_info_and_append_sources():
    fake_response = SimpleNamespace(
        candidates=[
            SimpleNamespace(
                grounding_metadata=SimpleNamespace(
                    web_search_queries=["denver concerts june 2026", "denver concerts june 2026"],
                    grounding_chunks=[
                        SimpleNamespace(web=SimpleNamespace(title="Westword", uri="https://westword.com/events")),
                        SimpleNamespace(web=SimpleNamespace(title="Duplicate", uri="https://westword.com/events")),
                        SimpleNamespace(web=SimpleNamespace(title="303 Magazine", uri="https://303magazine.com")),
                    ],
                )
            )
        ]
    )

    sources, queries = extract_grounding_info(fake_response)
    assert queries == ["denver concerts june 2026"]
    assert len(sources) == 2
    assert sources[0] == SourceLink(title="Westword", url="https://westword.com/events")

    md = append_sources_section("# Briefing\n\n- **Event A**: Details", sources)
    assert "## Sources" in md
    assert "- [Westword](https://westword.com/events)" in md

    # Does not duplicate when Sources section already exists
    md_again = append_sources_section(md, sources)
    assert md_again.count("## Sources") == 1


def test_gemini_service_requires_api_key():
    service = GeminiService()
    with pytest.raises(ValueError, match="Gemini API key"):
        service.generate_brief({"title": "Test", "topics": ["AI"]}, RuntimeSettings())


def test_email_helpers_and_smtp_send():
    assert parse_recipients("a@example.com, b@example.com; A@example.com\nc@example.com") == [
        "a@example.com",
        "b@example.com",
        "c@example.com",
    ]

    html_doc = render_markdown_email_html("My <Brief>", "# Heading\n\n- **Item 1**: Hello")
    assert "My &lt;Brief&gt;" in html_doc
    assert "<h1>Heading</h1>" in html_doc
    assert "<strong>Item 1</strong>" in html_doc

    settings = RuntimeSettings(
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_username="bot@example.com",
        smtp_password="secret",
        smtp_from="Gemini Brief <bot@example.com>",
        smtp_to="reader@example.com",
        smtp_use_tls=True,
        smtp_use_ssl=False,
    )

    mock_server = MagicMock()
    mock_smtp_cls = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = mock_server

    with patch("gemini_brief.email_service.smtplib.SMTP", mock_smtp_cls):
        sent = EmailService().send_markdown_email(
            settings=settings,
            recipients_raw="",
            subject="Daily Brief",
            markdown_content="# Daily Brief\n\n- News item",
        )

    assert sent == ["reader@example.com"]
    mock_server.starttls.assert_called_once()
    mock_server.login.assert_called_once_with("bot@example.com", "secret")
    mock_server.sendmail.assert_called_once()


def test_entrypoint_helpers_and_unraid_xml_template():
    import xml.etree.ElementTree as ET
    from pathlib import Path

    from gemini_brief.entrypoint import _parse_int, _parse_umask

    assert _parse_umask("022") == 0o022
    assert _parse_umask("002") == 0o002
    assert _parse_umask("invalid") == 0o022
    assert _parse_int("NON_EXISTENT_VAR_FOR_TEST", 99) == 99

    xml_path = Path(__file__).resolve().parent.parent / "unraid" / "gemini-brief.xml"
    tree = ET.parse(xml_path)
    root = tree.getroot()
    assert root.tag == "Container"
    assert root.findtext("Name") == "gemini-brief"
    assert root.findtext("Repository") == "ghcr.io/bigwebstas/gemini-brief:latest"
    assert root.findtext("WebUI") == "http://[IP]:[PORT:8000]/"
