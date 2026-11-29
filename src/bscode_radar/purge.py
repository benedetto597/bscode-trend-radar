"""30-day retention for YouTube public data (bronze, vidIQ inbox/bronze, reports, ideas)."""

from __future__ import annotations

import json
import logging
import re
import shutil
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from bscode_radar.contract import connect_contract
from bscode_radar.settings import Settings

log = logging.getLogger(__name__)

YT_VIDIQ_TOOLS = {"vidiq_outliers", "vidiq_trending_videos", "vidiq_youtube_search"}

_DATE_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REPORT = re.compile(r"^(\d{4})-W(\d{2})$")


@dataclass
class PurgeResult:
    bronze_files: int
    reports: int
    ideas_scrubbed: int


def _old_date_dirs(source_dir: Path, cutoff: date) -> list[Path]:
    if not source_dir.is_dir():
        return []
    found = []
    for d in sorted(source_dir.iterdir()):
        if not d.is_dir() or not _DATE_DIR.match(d.name):
            continue
        try:
            day = date.fromisoformat(d.name)
        except ValueError:
            continue
        if day < cutoff:
            found.append(d)
    return found


def _count_files(path: Path) -> int:
    return sum(1 for p in path.rglob("*") if p.is_file())


def _purge_youtube_bronze(bronze_dir: Path, cutoff: date) -> int:
    deleted = 0
    for d in _old_date_dirs(bronze_dir / "youtube", cutoff):
        deleted += _count_files(d)
        shutil.rmtree(d)
    return deleted


def _is_youtube_vidiq(path: Path) -> bool:
    try:
        envelope = json.loads(path.read_text(encoding="utf-8"))
        return envelope["params"]["tool"] in YT_VIDIQ_TOOLS
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _purge_vidiq_bronze(bronze_dir: Path, cutoff: date) -> int:
    deleted = 0
    for d in _old_date_dirs(bronze_dir / "vidiq", cutoff):
        for f in sorted(d.iterdir()):
            if f.is_file() and _is_youtube_vidiq(f):
                f.unlink()
                deleted += 1
        if not any(d.iterdir()):
            d.rmdir()
    return deleted


def _inbox_tool(path: Path) -> str:
    """Tool name of an inbox response file named `<tool>-<key16>.txt`."""
    return path.stem.rsplit("-", 1)[0]


def _purge_vidiq_inbox(inbox_dir: Path, cutoff: date) -> int:
    """Delete raw YouTube-derived vidIQ responses; plan/manifest/ingested files are kept."""
    deleted = 0
    for d in _old_date_dirs(inbox_dir, cutoff):
        for f in sorted(d.iterdir()):
            if f.is_file() and f.suffix == ".txt" and _inbox_tool(f) in YT_VIDIQ_TOOLS:
                f.unlink()
                deleted += 1
    return deleted


def _purge_reports(reports_dir: Path, cutoff: date) -> int:
    if not reports_dir.is_dir():
        return 0
    deleted = 0
    for f in sorted(reports_dir.iterdir()):
        m = _REPORT.match(f.stem)
        if not f.is_file() or not m:
            continue
        try:
            monday = date.fromisocalendar(int(m[1]), int(m[2]), 1)
        except ValueError:
            continue
        if monday < cutoff:  # a report holds data observed from the week's Monday on
            f.unlink()
            deleted += 1
    return deleted


def _parse_ts(value: object) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def _is_yt_metric(e: object) -> bool:
    return isinstance(e, dict) and e.get("type") == "metric" and e.get("platform") == "youtube"


def _scrub_ideas(contract_db: Path, threshold: datetime) -> int:
    if not contract_db.exists():
        return 0
    scrubbed = 0
    conn = connect_contract(contract_db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for row in conn.execute("SELECT id, created_at, evidence FROM ideas").fetchall():
            try:
                created = datetime.fromisoformat(row["created_at"])
                if created.tzinfo is None:
                    created = created.replace(tzinfo=UTC)
                evidence = json.loads(row["evidence"])
                if not isinstance(evidence, list):
                    raise ValueError("evidence is not a list")
            except (TypeError, ValueError):
                log.warning("purge: skipping idea %s with malformed created_at/evidence", row["id"])
                continue
            idea_old = created < threshold

            def expired(e: object, idea_old: bool = idea_old) -> bool:
                if not _is_yt_metric(e):
                    return False
                observed = _parse_ts(e.get("observed_at"))  # type: ignore[union-attr]
                return idea_old or (observed is not None and observed < threshold)

            kept = [e for e in evidence if not expired(e)]
            if len(kept) == len(evidence):
                continue
            conn.execute(
                "UPDATE ideas SET evidence = ? WHERE id = ?",
                [json.dumps(kept, ensure_ascii=False), row["id"]],
            )
            scrubbed += 1
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return scrubbed


def purge(settings: Settings, now: datetime, days: int = 30) -> PurgeResult:
    now_utc = now.astimezone(UTC)
    cutoff = now_utc.date() - timedelta(days=days)
    bronze_files = _purge_youtube_bronze(settings.bronze_dir, cutoff)
    bronze_files += _purge_vidiq_bronze(settings.bronze_dir, cutoff)
    bronze_files += _purge_vidiq_inbox(settings.vidiq_inbox_dir, cutoff)
    reports = _purge_reports(settings.reports_dir, cutoff)
    ideas = _scrub_ideas(settings.contract_db, now_utc - timedelta(days=days))
    return PurgeResult(bronze_files=bronze_files, reports=reports, ideas_scrubbed=ideas)
