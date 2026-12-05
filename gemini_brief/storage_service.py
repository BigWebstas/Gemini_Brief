"""Automatic SQLite online backups and Markdown inbox export."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BACKUP_PREFIX = "gemini_brief_backup_"


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return slug[:64] or "gemini-brief"


def create_database_backup(
    db_path: Path,
    backup_dir: Path,
    retention_count: int = 7,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Create a crash-safe SQLite snapshot using the online backup API and prune old backups."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    base_name = f"{BACKUP_PREFIX}{ts.strftime('%Y%m%d_%H%M%S')}"
    target_path = backup_dir / f"{base_name}.db"

    counter = 1
    while target_path.exists():
        target_path = backup_dir / f"{base_name}_{counter}.db"
        counter += 1

    tmp_path = backup_dir / f".{target_path.name}.tmp"
    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    try:
        src_conn = sqlite3.connect(db_path, timeout=30.0)
        dst_conn = sqlite3.connect(tmp_path)
        src_conn.backup(dst_conn)
        dst_conn.commit()
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()

    os.replace(tmp_path, target_path)
    prune_old_backups(backup_dir, retention_count)

    stat = target_path.stat()
    return {
        "filename": target_path.name,
        "path": str(target_path),
        "size_bytes": stat.st_size,
        "created_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
    }


def prune_old_backups(backup_dir: Path, retention_count: int) -> int:
    if retention_count <= 0 or not backup_dir.exists():
        return 0
    backups = sorted(
        backup_dir.glob(f"{BACKUP_PREFIX}*.db"),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    removed = 0
    for old_path in backups[retention_count:]:
        try:
            old_path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def list_database_backups(backup_dir: Path) -> list[dict[str, Any]]:
    if not backup_dir.exists():
        return []
    files = sorted(
        backup_dir.glob(f"{BACKUP_PREFIX}*.db"),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    results: list[dict[str, Any]] = []
    for path in files:
        try:
            stat = path.stat()
        except OSError:
            continue
        results.append(
            {
                "filename": path.name,
                "path": str(path),
                "size_bytes": stat.st_size,
                "created_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            }
        )
    return results


def _format_inbox_markdown(
    brief: dict[str, Any],
    run_id: int,
    markdown_content: str,
    model_used: str,
    created_dt: datetime,
) -> str:
    frontmatter_lines = [
        "---",
        f"title: {json.dumps(brief.get('title', 'Gemini Brief'))}",
        f"created: {json.dumps(created_dt.isoformat())}",
        f"brief_id: {int(brief['id'])}",
        f"run_id: {int(run_id)}",
        f"model: {json.dumps(model_used or '')}",
    ]
    if brief.get("places"):
        frontmatter_lines.append(f"places: {json.dumps(brief['places'])}")
    if brief.get("topics"):
        frontmatter_lines.append(f"topics: {json.dumps(brief['topics'])}")
    if brief.get("areas"):
        frontmatter_lines.append(f"areas: {json.dumps(brief['areas'])}")
    frontmatter_lines.append('tags: ["gemini-brief"]')
    frontmatter_lines.append("---")
    return "\n".join(frontmatter_lines) + "\n\n" + markdown_content.lstrip()


def export_brief_to_inbox(
    inbox_dir: Path,
    brief: dict[str, Any],
    run_id: int,
    markdown_content: str,
    model_used: str = "",
    now: datetime | None = None,
) -> Path:
    """Write a newly generated brief as a Markdown file into the configured inbox directory."""
    inbox_dir.mkdir(parents=True, exist_ok=True)
    tz_name = brief.get("timezone") or "UTC"
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("UTC")

    local_now = (now or datetime.now(timezone.utc)).astimezone(tz)
    slug = _slugify(brief.get("title", "brief"))
    base_name = f"{local_now.strftime('%Y-%m-%d_%H%M')}_{slug}"
    target_path = inbox_dir / f"{base_name}.md"
    if target_path.exists():
        target_path = inbox_dir / f"{base_name}-run-{run_id}.md"

    payload = _format_inbox_markdown(
        brief=brief,
        run_id=run_id,
        markdown_content=markdown_content,
        model_used=model_used,
        created_dt=local_now,
    )

    tmp_path = inbox_dir / f".{target_path.name}.tmp"
    try:
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise

    return target_path
