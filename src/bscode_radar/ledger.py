"""SQLite ledger enforcing the YouTube daily quota and vidIQ credit budgets."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS youtube_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    method TEXT NOT NULL,
    units INTEGER NOT NULL,
    at TEXT NOT NULL,
    pt_day TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_youtube_usage_day ON youtube_usage (pt_day);
CREATE TABLE IF NOT EXISTS vidiq_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_key TEXT NOT NULL,
    tool TEXT NOT NULL,
    credits INTEGER NOT NULL,
    balance_before INTEGER,
    balance_after INTEGER,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_vidiq_usage_at ON vidiq_usage (at);
"""


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(UTC)


def _iso(value: datetime) -> str:
    """Fixed-width UTC string so lexicographic order equals chronological order."""
    return _utc(value).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def _pt_day(value: datetime) -> str:
    return _utc(value).astimezone(PT).date().isoformat()


def cycle_start(at: datetime, reset_day: int = 14) -> datetime:
    """Latest `reset_day` 00:00 UTC that is <= `at`."""
    moment = _utc(at)
    year, month = moment.year, moment.month
    start = datetime(year, month, reset_day, tzinfo=UTC)
    if start > moment:
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        start = datetime(year, month, reset_day, tzinfo=UTC)
    return start


class Ledger:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            with conn:
                conn.executescript(_SCHEMA)
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _run(self, sql: str, params: tuple = ()) -> list[tuple]:
        conn = self._connect()
        try:
            with conn:
                return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def record_youtube(self, method: str, units: int, at: datetime) -> None:
        self._run(
            "INSERT INTO youtube_usage (method, units, at, pt_day) VALUES (?, ?, ?, ?)",
            (method, units, _iso(at), _pt_day(at)),
        )

    def youtube_units_on(self, at: datetime) -> int:
        rows = self._run(
            "SELECT COALESCE(SUM(units), 0) FROM youtube_usage WHERE pt_day = ?",
            (_pt_day(at),),
        )
        return int(rows[0][0])

    def record_vidiq(
        self,
        call_key: str,
        tool: str,
        credits: int,
        balance_before: int | None,
        balance_after: int | None,
        at: datetime,
    ) -> None:
        self._run(
            "INSERT INTO vidiq_usage (call_key, tool, credits, balance_before, balance_after, at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (call_key, tool, credits, balance_before, balance_after, _iso(at)),
        )

    def vidiq_credits_in_cycle(self, at: datetime, reset_day: int = 14) -> int:
        rows = self._run(
            "SELECT COALESCE(SUM(credits), 0) FROM vidiq_usage WHERE at >= ? AND at <= ?",
            (_iso(cycle_start(at, reset_day)), _iso(at)),
        )
        return int(rows[0][0])

    def vidiq_last_call(self, call_key: str) -> str | None:
        """When this exact call was last booked (sortable UTC string), or None if never."""
        rows = self._run("SELECT MAX(at) FROM vidiq_usage WHERE call_key = ?", (call_key,))
        return rows[0][0]

    def vidiq_used_since(self, since: datetime) -> bool:
        rows = self._run("SELECT 1 FROM vidiq_usage WHERE at >= ? LIMIT 1", (_iso(since),))
        return bool(rows)

    def vidiq_called_since(self, call_key: str, since: datetime) -> bool:
        rows = self._run(
            "SELECT 1 FROM vidiq_usage WHERE call_key = ? AND at >= ? LIMIT 1",
            (call_key, _iso(since)),
        )
        return bool(rows)
