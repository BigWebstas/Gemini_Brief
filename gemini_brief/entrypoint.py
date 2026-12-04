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


def main() -> None:
    umask_val = _parse_umask(os.getenv("UMASK", "022"))
    os.umask(umask_val)

    data_dir = Path(os.getenv("DATA_DIR", "/data")).expanduser()

    if os.geteuid() == 0:
        puid = _parse_int("PUID", 99)
        pgid = _parse_int("PGID", 100)
        _ensure_data_dir(data_dir, puid, pgid)
        if pgid != 0:
            os.setgroups([pgid])
            os.setgid(pgid)
        if puid != 0:
            os.setuid(puid)
    else:
        _ensure_data_dir(data_dir, None, None)

    cmd = sys.argv[1:] or [sys.executable, "-m", "gemini_brief.main"]
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    main()
