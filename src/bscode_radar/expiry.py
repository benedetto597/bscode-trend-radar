"""Reversible 30-day expiry for untouched `new` ideas in the shared contract DB."""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from bscode_radar.contract import connect_contract

log = logging.getLogger(__name__)

TTL_DAYS = 30

_EXPIRY_SCHEMA = """
CREATE TABLE IF NOT EXISTS idea_expiry (
    idea_id TEXT PRIMARY KEY,
    expired_at TEXT NOT NULL,
    restored_at TEXT
)
"""


@dataclass
class ExpiryResult:
    eligible: int = 0
    expired: int = 0
    by_bucket: dict[tuple[str, str], int] = field(default_factory=dict)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        ts = datetime.fromisoformat(value)
    except ValueError:
        return None
    return _utc(ts)


def _has_expiry_table(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'idea_expiry'"
    ).fetchone()
    return row is not None


def expired_ids(conn: sqlite3.Connection) -> set[str]:
    """Return idea IDs currently expired (restored_at IS NULL)."""
    if not _has_expiry_table(conn):
        return set()
    rows = conn.execute("SELECT idea_id FROM idea_expiry WHERE restored_at IS NULL").fetchall()
    return {row[0] for row in rows}


def _find_eligible(
    conn: sqlite3.Connection, threshold: datetime
) -> tuple[list[str], dict[tuple[str, str], int]]:
    tracked: set[str] = set()
    if _has_expiry_table(conn):
        tracked = {row[0] for row in conn.execute("SELECT idea_id FROM idea_expiry").fetchall()}

    eligible_ids: list[str] = []
    by_bucket: dict[tuple[str, str], int] = {}
    rows = conn.execute(
        "SELECT id, created_at, content_line, language FROM ideas WHERE status = 'new'"
    ).fetchall()
    for row in rows:
        if row["id"] in tracked:
            continue
        created = _parse_ts(row["created_at"])
        if created is None:
            log.warning("expiry: skipping idea %s with unparsable created_at", row["id"])
            continue
        if created < threshold:
            eligible_ids.append(row["id"])
            key = (row["content_line"], row["language"])
            by_bucket[key] = by_bucket.get(key, 0) + 1
    return eligible_ids, by_bucket


def expire_ideas(
    contract_db: Path,
    now: datetime,
    apply: bool = False,
    days: int = TTL_DAYS,
) -> ExpiryResult:
    """Find (and optionally discard) untouched `new` ideas older than `days`."""
    if not contract_db.exists():
        return ExpiryResult()

    now_utc = _utc(now)
    threshold = now_utc - timedelta(days=days)
    conn = connect_contract(contract_db)
    try:
        if not apply:
            eligible_ids, by_bucket = _find_eligible(conn, threshold)
            return ExpiryResult(eligible=len(eligible_ids), expired=0, by_bucket=by_bucket)

        conn.execute("BEGIN IMMEDIATE")
        conn.execute(_EXPIRY_SCHEMA)
        eligible_ids, by_bucket = _find_eligible(conn, threshold)
        expired_at = now_utc.isoformat(timespec="seconds")
        expired = 0
        for iid in eligible_ids:
            cur = conn.execute(
                "UPDATE ideas SET status = 'discarded' WHERE id = ? AND status = 'new'",
                [iid],
            )
            if cur.rowcount:
                conn.execute(
                    "INSERT INTO idea_expiry (idea_id, expired_at, restored_at)"
                    " VALUES (?, ?, NULL)",
                    [iid, expired_at],
                )
                expired += 1
        conn.commit()
        return ExpiryResult(eligible=len(eligible_ids), expired=expired, by_bucket=by_bucket)
    except BaseException:
        if apply:
            conn.rollback()
        raise
    finally:
        conn.close()


def undo_expiry(contract_db: Path, now: datetime, ids: list[str] | None = None) -> int:
    """Restore expired ideas back to `new` (if still `discarded`) and mark them restored."""
    if not contract_db.exists():
        return 0

    now_utc = _utc(now)
    restored_at = now_utc.isoformat(timespec="seconds")
    conn = connect_contract(contract_db)
    try:
        if not _has_expiry_table(conn):
            return 0
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("SELECT idea_id FROM idea_expiry WHERE restored_at IS NULL").fetchall()
        target_ids = [row[0] for row in rows]
        if ids is not None:
            wanted = set(ids)
            target_ids = [iid for iid in target_ids if iid in wanted]

        restored = 0
        for iid in target_ids:
            cur = conn.execute(
                "UPDATE ideas SET status = 'new' WHERE id = ? AND status = 'discarded'",
                [iid],
            )
            conn.execute(
                "UPDATE idea_expiry SET restored_at = ? WHERE idea_id = ? AND restored_at IS NULL",
                [restored_at, iid],
            )
            if cur.rowcount:
                restored += 1
        conn.commit()
        return restored
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
