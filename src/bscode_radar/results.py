"""Bounded score adjustments per (content_line, platform) from published YouTube Shorts.

Adjustments are keyed by (content line, source platform) rather than theme because the studio
app already adds its own bonus per theme, so the radar must not repeat it.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

log = logging.getLogger(__name__)

MIN_FEED_VIEWS = 20
MIN_AGE = timedelta(hours=48)
MIN_SHORTS = 5
MIN_GROUP = 3
PRIOR_SHORTS = 8
POINTS_PER_LIFT = 20.0
MAX_POINTS = 5.0
SMALL_SAMPLE = 20


@dataclass(frozen=True)
class Adjustments:
    shorts: int = 0
    points: dict[tuple[str, str], float] = field(default_factory=dict)

    @property
    def small_sample(self) -> bool:
        return self.shorts < SMALL_SAMPLE


def _connect_ro(path: Path) -> sqlite3.Connection:
    uri = f"{path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _parse_utc(value: object) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def load_adjustments(studio_db: Path, contract_db: Path, now: datetime) -> Adjustments:
    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    cutoff = now_utc - MIN_AGE

    studio: sqlite3.Connection | None = None
    contract: sqlite3.Connection | None = None
    try:
        studio = _connect_ro(studio_db)
        contract = _connect_ro(contract_db)
        rows = studio.execute(
            """
            SELECT d.idea_id, p.published_at,
                   sr.feed_views, sr.feed_engaged_views, sr.feed_watched_pct
            FROM publications p
            JOIN drafts d ON d.id = p.draft_id
            JOIN short_results sr ON sr.external_id = p.external_id
            WHERE p.platform = 'youtube'
              AND p.status = 'published'
              AND d.idea_source = 'radar'
              AND sr.feed_views >= ?
              AND sr.feed_engaged_views IS NOT NULL
              AND sr.feed_watched_pct IS NOT NULL
            """,
            [MIN_FEED_VIEWS],
        ).fetchall()
        ideas = {
            row["id"]: (row["content_line"], row["platform"])
            for row in contract.execute("SELECT id, content_line, platform FROM ideas").fetchall()
            if row["content_line"] and row["platform"]
        }
    except sqlite3.Error as exc:
        log.warning("results skipped: %s", type(exc).__name__)
        return Adjustments()
    finally:
        if studio is not None:
            studio.close()
        if contract is not None:
            contract.close()

    groups: dict[tuple[str, str], list[float]] = {}
    values: list[float] = []
    for row in rows:
        group = ideas.get(row["idea_id"])
        if group is None:
            continue
        published = _parse_utc(row["published_at"])
        if published is None or published > cutoff:
            continue
        value = (
            (row["feed_engaged_views"] / row["feed_views"])
            * min(row["feed_watched_pct"], 100.0)
            / 100.0
        )
        values.append(value)
        groups.setdefault(group, []).append(value)

    shorts = len(values)
    if shorts < MIN_SHORTS:
        return Adjustments(shorts=shorts)

    overall = sum(values) / shorts
    if overall == 0:
        return Adjustments(shorts=shorts)

    points: dict[tuple[str, str], float] = {}
    for group, group_values in groups.items():
        n = len(group_values)
        if n < MIN_GROUP:
            continue
        lift = (sum(group_values) / n) / overall - 1.0
        raw = lift * n / (n + PRIOR_SHORTS) * POINTS_PER_LIFT
        pts = round(max(-MAX_POINTS, min(MAX_POINTS, raw)), 3)
        if pts != 0:
            points[group] = pts
    return Adjustments(shorts=shorts, points=points)
