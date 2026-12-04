"""Gemini Google Search grounding and Markdown brief compilation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types

from gemini_brief.models import RuntimeSettings, SourceLink

SYSTEM_INSTRUCTION = """You are Gemini Brief, a meticulous research assistant that uses Google Search
to gather up-to-date, factual information and compiles it into a clean, scannable Markdown briefing.

Formatting rules:
- Start with a clear `#` title and a short italicized date/scope subtitle.
- Add a brief `## Highlights` section with 2-4 high-signal bullet points.
- Organize findings into logical `##` sections with crisp bulleted Markdown lists.
- For each bullet item, lead with a **bold headline**, followed by concise factual details
  (dates, locations, prices/metrics, or why it matters) and inline `[source](url)` links when available.
- Keep information grounded strictly in search results. Do not invent facts, dates, or URLs.
- If a topic or place has no recent notable updates, briefly note that instead of padding.
- Output pure Markdown only (no wrapping ```markdown code fences)."""


@dataclass
class GeminiBriefResult:
    markdown_content: str
    sources: list[SourceLink]
    search_queries: list[str]
    model_used: str


def build_brief_prompt(brief: dict[str, Any], now: datetime | None = None) -> str:
    tz_name = brief.get("timezone") or "UTC"
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("UTC")
    current = (now or datetime.now(tz)).astimezone(tz)
    date_label = current.strftime("%A, %B %d, %Y (%I:%M %p %Z)")

    lines = [
        f"Compile an up-to-date Markdown briefing for: **{brief['title']}**",
        f"Current local date/time: {date_label}",
        "",
        "Search scope:",
    ]
    if brief.get("places"):
        lines.append(f"- **Places / Locations:** {', '.join(brief['places'])}")
    if brief.get("topics"):
        lines.append(f"- **Topics:** {', '.join(brief['topics'])}")
    if brief.get("areas"):
        lines.append(f"- **Areas / Focus Categories:** {', '.join(brief['areas'])}")
    if brief.get("instructions"):
        lines.extend(["", "Additional instructions from the user:", brief["instructions"]])

    lines.extend(
        [
            "",
            "Use Google Search to verify current, recent, or upcoming details across all requested items.",
            "Return a clean, well-structured Markdown list ready to read on the web or via email.",
        ]
    )
    return "\n".join(lines)


def _strip_outer_markdown_fence(text: str) -> str:
    cleaned = text.strip()
    match = re.match(r"^```(?:markdown|md)?\s*\n(.*)\n```\s*$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return cleaned


def extract_grounding_info(response: Any) -> tuple[list[SourceLink], list[str]]:
    sources: list[SourceLink] = []
    seen_urls: set[str] = set()
    queries: list[str] = []

    candidates = getattr(response, "candidates", None) or []
    for candidate in candidates:
        metadata = getattr(candidate, "grounding_metadata", None)
        if not metadata:
            continue

        raw_queries = getattr(metadata, "web_search_queries", None) or []
        for q in raw_queries:
            q_str = str(q).strip()
            if q_str and q_str not in queries:
                queries.append(q_str)

        chunks = getattr(metadata, "grounding_chunks", None) or []
        for chunk in chunks:
            web = getattr(chunk, "web", None)
            if not web:
                continue
            url = (getattr(web, "uri", None) or "").strip()
            title = (getattr(web, "title", None) or url).strip()
            if url and url not in seen_urls:
                seen_urls.add(url)
                sources.append(SourceLink(title=title, url=url))

    return sources, queries


def append_sources_section(markdown_text: str, sources: list[SourceLink]) -> str:
    if not sources:
        return markdown_text
    if re.search(r"^#{1,3}\s+sources\b", markdown_text, flags=re.IGNORECASE | re.MULTILINE):
        return markdown_text

    source_lines = ["", "---", "", "## Sources"]
    for src in sources:
        safe_title = src.title.replace("[", "\\[").replace("]", "\\]")
        source_lines.append(f"- [{safe_title}]({src.url})")
    return markdown_text.rstrip() + "\n" + "\n".join(source_lines) + "\n"


class GeminiService:
    """Executes grounded Google Search prompts against Gemini and compiles Markdown."""

    def generate_brief(self, brief: dict[str, Any], settings: RuntimeSettings) -> GeminiBriefResult:
        if not settings.gemini_api_key:
            raise ValueError(
                "Gemini API key is not configured. Set GEMINI_API_KEY in the environment or add it in Settings."
            )

        model = settings.gemini_model.strip() or "gemini-2.5-flash"
        prompt = build_brief_prompt(brief)

        client = genai.Client(api_key=settings.gemini_api_key)
        config = types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=0.3,
        )

        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=config,
        )

        raw_text = (getattr(response, "text", None) or "").strip()
        if not raw_text:
            raise RuntimeError("Gemini returned an empty response for this brief.")

        markdown_content = _strip_outer_markdown_fence(raw_text)
        sources, queries = extract_grounding_info(response)
        markdown_content = append_sources_section(markdown_content, sources)

        return GeminiBriefResult(
            markdown_content=markdown_content,
            sources=sources,
            search_queries=queries,
            model_used=model,
        )
