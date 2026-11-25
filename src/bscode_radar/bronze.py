"""Immutable JSON landing zone: one envelope file per (source, endpoint, params, day)."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, date, datetime
from pathlib import Path

SOURCES = ("youtube", "github", "vidiq", "manual")
SENTINEL_SOURCE = "__sentinel__"
FORBIDDEN_PARAMS = frozenset({"key", "access_token", "token"})
MANUAL_HEADER = "platform,url,title,language,views,followers,published_at,notes"


def bronze_key(source: str, endpoint: str, params: dict) -> str:
    raw = json.dumps([source, endpoint, params], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def bronze_path(bronze_dir: Path, source: str, endpoint: str, params: dict, day: date) -> Path:
    slug = endpoint.replace(".", "_").replace("/", "_")
    key = bronze_key(source, endpoint, params)
    return bronze_dir / source / day.isoformat() / f"{slug}-{key}.json"


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("observed_at must be timezone-aware")
    return value.astimezone(UTC)


def _write_envelope(path: Path, envelope: dict) -> None:
    """Atomically publish `path` without clobbering an existing file.

    Serialize first, write a same-directory temp file (never `*.json`, so globs ignore it),
    fsync, then hard-link it to the final name; the link fails if the final file exists.
    """
    data = json.dumps(envelope, ensure_ascii=False, indent=2).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            pass  # another writer won the race; the existing file is complete
    finally:
        tmp.unlink(missing_ok=True)


def write_bronze(
    bronze_dir: Path,
    source: str,
    endpoint: str,
    params: dict,
    payload: object,
    observed_at: datetime,
) -> Path:
    leaked = FORBIDDEN_PARAMS & set(params)
    if leaked:
        raise ValueError(f"secret-bearing params are not allowed in bronze: {sorted(leaked)}")
    observed = _utc(observed_at)
    path = bronze_path(bronze_dir, source, endpoint, params, observed.date())
    if path.exists():
        return path
    envelope = {
        "source": source,
        "endpoint": endpoint,
        "params": params,
        "observed_at": observed.isoformat(),
        "payload": payload,
    }
    _write_envelope(path, envelope)
    return path


def ensure_sentinels(bronze_dir: Path, manual_dir: Path) -> None:
    """Make every source glob match at least one file so the first dbt build has zero rows."""
    for source in SOURCES:
        path = bronze_dir / source / "_sentinel" / "sentinel.json"
        if path.exists():
            continue
        envelope = {
            "source": SENTINEL_SOURCE,
            "endpoint": "sentinel",
            "params": {},
            "observed_at": "1970-01-01T00:00:00+00:00",
            "payload": {},
        }
        _write_envelope(path, envelope)
    csv_path = manual_dir / "_sentinel.csv"
    if not csv_path.exists():
        manual_dir.mkdir(parents=True, exist_ok=True)
        row = f"{SENTINEL_SOURCE},,,,,,,"
        csv_path.write_text(f"{MANUAL_HEADER}\n{row}\n", encoding="utf-8", newline="\n")
