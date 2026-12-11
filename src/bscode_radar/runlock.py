"""One radar run at a time: an exclusive lock file under RADAR_DATA_DIR.

Created with O_EXCL (atomic on Windows and POSIX). A lock older than ``STALE_AFTER`` is taken
over: a crashed run must not block the scheduled ones forever, and a healthy run takes minutes.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

STALE_AFTER = timedelta(hours=3)


class RunLocked(RuntimeError):
    """Another radar command holds the lock."""


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def acquire(path: Path, command: str, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"pid": os.getpid(), "command": command, "at": now.isoformat()})
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            held = _read(path)
            try:
                since = datetime.fromisoformat(str(held.get("at")))
            except ValueError:
                since = datetime.fromtimestamp(path.stat().st_mtime, UTC)
            if now - since < STALE_AFTER:
                raise RunLocked(
                    f"another radar run is in progress ({held.get('command', '?')} since "
                    f"{since:%Y-%m-%d %H:%M} UTC); lock: {path}"
                ) from None
            path.unlink(missing_ok=True)  # stale: take it over
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        return
    raise RunLocked(f"could not take the radar lock: {path}")


def release(path: Path) -> None:
    held = _read(path)
    if held.get("pid") in (None, os.getpid()):
        path.unlink(missing_ok=True)
