"""Unraid-compatible container entrypoint handling PUID, PGID, UMASK, and DATA_DIR ownership."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _parse_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
        return value if value >= 0 else default
    except ValueError:
        return default


def _parse_umask(raw: str) -> int:
    cleaned = (raw or "022").strip()
    try:
        return int(cleaned, 8)
    except ValueError:
        return 0o022


def _ensure_data_dir(data_dir: Path, puid: int | None, pgid: int | None) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    if puid is None or pgid is None:
        return
    try:
        os.chown(data_dir, puid, pgid)
    except OSError:
        pass
    for root, dirs, files in os.walk(data_dir):
        for name in dirs:
            try:
                os.chown(os.path.join(root, name), puid, pgid)
            except OSError:
                pass
        for name in files:
            try:
                os.chown(os.path.join(root, name), puid, pgid)
            except OSError:
                pass


def _ensure_dir_shallow(path: Path, puid: int | None, pgid: int | None) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    if puid is not None and pgid is not None:
        try:
            os.chown(path, puid, pgid)
        except OSError:
            pass


def main() -> None:
    umask_val = _parse_umask(os.getenv("UMASK", "022"))
    os.umask(umask_val)

    data_dir = Path(os.getenv("DATA_DIR", "/data")).expanduser()
    raw_backup_dir = os.getenv("BACKUP_DIR", "").strip()
    backup_dir = Path(raw_backup_dir).expanduser() if raw_backup_dir else (data_dir / "backups")
    raw_inbox_dir = os.getenv("INBOX_DIR", "/inbox").strip()
    inbox_dir = Path(raw_inbox_dir).expanduser() if raw_inbox_dir else None

    if os.geteuid() == 0:
        puid = _parse_int("PUID", 99)
        pgid = _parse_int("PGID", 100)
        _ensure_data_dir(data_dir, puid, pgid)
        _ensure_dir_shallow(backup_dir, puid, pgid)
        if inbox_dir is not None:
            _ensure_dir_shallow(inbox_dir, puid, pgid)
        if pgid != 0:
            os.setgroups([pgid])
            os.setgid(pgid)
        if puid != 0:
            os.setuid(puid)
    else:
        _ensure_data_dir(data_dir, None, None)
        _ensure_dir_shallow(backup_dir, None, None)
        if inbox_dir is not None:
            _ensure_dir_shallow(inbox_dir, None, None)

    cmd = sys.argv[1:] or [sys.executable, "-m", "gemini_brief.main"]
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    main()
