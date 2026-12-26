"""Weekly export of gold idea candidates into the shared contract `ideas` table."""

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb

from bscode_radar.contract import connect_contract
from bscode_radar.expiry import expired_ids
from bscode_radar.results import Adjustments
from bscode_radar.topic_filter import Filters, is_weak, normalize, normalize_topic, same_idea

NS = uuid.uuid5(uuid.NAMESPACE_DNS, "bscode-trend-radar")

_TITLES: dict[tuple[str, str], str] = {
    ("educacion", "es"): "¿Cómo funciona {topic}? Explicado en 60 segundos",
    ("educacion", "en"): "How {topic} works, explained in 60 seconds",
    ("lyrics", "es"): "{topic} — la letra escrita como código",
    ("lyrics", "en"): "{topic}, but the lyrics are code",
    ("productos", "es"): "Hice una web de regalo: {topic}",
    ("productos", "en"): "I built a gift website: {topic}",
    ("repos", "es"): "{topic}: el repo gratis que reemplaza una suscripción",
    ("repos", "en"): "{topic}: the free repo that replaces a subscription",
}
CANDIDATES_TABLE = "gold.idea_candidates"
EVIDENCE_TABLE = "gold.idea_evidence"
_COMPONENTS = ("velocity", "outlier", "fit", "competition", "freshness")
_LOCKED_STATUSES = ("selected", "used", "discarded")
SAME_VIDEOS = 0.5  # Jaccard of the evidence URLs from which two topics are the same idea


@dataclass
class ExportResult:
    inserted: int = 0
    updated: int = 0
    suppressed: int = 0
    repeated: int = 0
    filtered: int = 0
    locked: int = 0
    removed_stale: int = 0


def iso_week(d: date) -> str:
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"


def idea_id(content_line: str, language: str, topic_key: str, week: str) -> str:
    return str(uuid.uuid5(NS, f"{content_line}|{language}|{topic_key}|{week}"))


def title_hint(content_line: str, language: str, topic_key: str) -> str:
    topic = topic_key.removeprefix("repo:")
    return _TITLES[(content_line, language)].format(topic=topic)


def _iso_utc(value: datetime | str) -> str:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="seconds")


def build_evidence(evidence_rows: list[dict], components: dict) -> list[dict]:
    """URL elements (deduped by url), metric elements, and one score element."""
    rows = sorted(evidence_rows, key=lambda r: r["rank"])
    elements: list[dict] = []
    seen: set[str] = set()
    for r in rows:
        if r["url"] not in seen:
            seen.add(r["url"])
            elements.append({"type": "url", "platform": r["platform"], "url": r["url"]})
    for r in rows:
        if r["metric_value"] is None:  # kept in gold so the url survives; no null metrics exported
            continue
        elements.append(
            {
                "type": "metric",
                "platform": r["platform"],
                "name": r["metric_name"],
                "value": r["metric_value"],
                "observed_at": _iso_utc(r["observed_at"]),
            }
        )
    elements.append({"type": "score", "components": {k: components[k] for k in _COMPONENTS}})
    return elements


def _rows(con: duckdb.DuckDBPyConnection, sql: str, params: list) -> list[dict]:
    cur = con.execute(sql, params)
    names = [c[0] for c in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def _load_week(warehouse_path: Path, week: str) -> tuple[list[dict], list[dict]]:
    con = duckdb.connect(str(warehouse_path), read_only=True)
    try:
        cands = _rows(con, f"SELECT * FROM {CANDIDATES_TABLE} WHERE iso_week = ?", [week])
        evid = _rows(con, f"SELECT * FROM {EVIDENCE_TABLE} WHERE iso_week = ?", [week])
    finally:
        con.close()
    return cands, evid


def _is_suppressed(
    conn: sqlite3.Connection,
    c: dict,
    prev_weeks: list[str],
    expired: set[str] | None = None,
) -> bool:
    ids = [idea_id(c["content_line"], c["language"], c["topic_key"], w) for w in prev_weeks]
    if not ids:
        return False
    if expired is None:
        expired = expired_ids(conn)
    id_marks = ",".join("?" * len(ids))
    status_marks = ",".join("?" * len(_LOCKED_STATUSES))
    rows = conn.execute(
        f"SELECT id, status FROM ideas WHERE id IN ({id_marks}) AND status IN ({status_marks})",
        [*ids, *_LOCKED_STATUSES],
    ).fetchall()
    return any(r["status"] != "discarded" or r["id"] not in expired for r in rows)


def _is_locked(conn: sqlite3.Connection, iid: str) -> bool:
    row = conn.execute("SELECT status FROM ideas WHERE id = ?", [iid]).fetchone()
    return row is not None and row["status"] in _LOCKED_STATUSES


def _same_videos(a: set[str], b: set[str]) -> bool:
    return bool(a and b) and len(a & b) / len(a | b) >= SAME_VIDEOS


def _created_week(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        created = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return iso_week(created.astimezone(UTC).date())


def _topic_from_title(content_line: str, language: str, title: str | None) -> str:
    if not title:
        return ""
    template = _TITLES.get((content_line, language))
    if template is not None:
        prefix, suffix = template.split("{topic}")
        if (
            title.startswith(prefix)
            and title.endswith(suffix)
            and len(title) >= len(prefix) + len(suffix)
        ):
            end = len(title) - len(suffix) if suffix else len(title)
            title = title[len(prefix) : end]
    return normalize(title)


def _evidence_urls(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    try:
        items = json.loads(raw)
    except (TypeError, ValueError):
        return frozenset()
    if not isinstance(items, list):
        return frozenset()
    return frozenset(
        el["url"]
        for el in items
        if isinstance(el, dict) and el.get("type") == "url" and isinstance(el.get("url"), str)
    )


def _load_live_ideas(
    conn: sqlite3.Connection,
    live_weeks: set[str],
    expired: set[str],
) -> dict[tuple[str, str], list[tuple[str, frozenset[str]]]]:
    rows = conn.execute(
        "SELECT id, content_line, language, title_hint, evidence, created_at, status FROM ideas"
    ).fetchall()
    live: dict[tuple[str, str], list[tuple[str, frozenset[str]]]] = {}
    for row in rows:
        if row["id"] in expired:
            continue
        if row["status"] != "new" and _created_week(row["created_at"]) not in live_weeks:
            continue
        key = (row["content_line"], row["language"])
        idea = (
            _topic_from_title(row["content_line"], row["language"], row["title_hint"]),
            _evidence_urls(row["evidence"]),
        )
        live.setdefault(key, []).append(idea)
    return live


def _mirror_repos(cands: list[dict], evid_by_key: dict[tuple, list[dict]]) -> list[dict]:
    """Repositories are rarely detected as Spanish: offer the English ones in Spanish too."""
    have = {(c["content_line"], c["language"], c["topic_key"]) for c in cands}
    copies = []
    for c in cands:
        line, language, topic = c["content_line"], c["language"], c["topic_key"]
        if (line, language) != ("repos", "en") or not topic.startswith("repo:"):
            continue
        if (line, "es", topic) in have:
            continue
        copies.append({**c, "language": "es", "mirrored": True})
        evid_by_key[(line, "es", topic)] = evid_by_key.get((line, language, topic), [])
    return copies


def _upsert(conn: sqlite3.Connection, c: dict, evid_rows: list[dict], iid: str, created_at: str):
    """Insert a new idea or refresh a `new` one. Returns 'inserted'/'updated'/'locked'."""
    existing = conn.execute("SELECT status FROM ideas WHERE id = ?", [iid]).fetchone()
    if existing is not None and existing["status"] != "new":
        return "locked"
    evidence_items = build_evidence(evid_rows, c)
    if "results_evidence" in c:
        evidence_items.append(c["results_evidence"])
    evidence = json.dumps(evidence_items, ensure_ascii=False)
    keywords = json.dumps(list(c["keywords"] or []), ensure_ascii=False)
    hint = title_hint(c["content_line"], c["language"], c["topic_key"])
    if existing is None:
        conn.execute(
            "INSERT INTO ideas (id, created_at, platform, content_line, language,"
            " title_hint, keywords, evidence, score, status)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'new')",
            [
                iid,
                created_at,
                c["platform"],
                c["content_line"],
                c["language"],
                hint,
                keywords,
                evidence,
                c["score"],
            ],
        )
        return "inserted"
    conn.execute(
        "UPDATE ideas SET score = ?, evidence = ?, keywords = ?, title_hint = ?"
        " WHERE id = ? AND status = 'new'",
        [c["score"], evidence, keywords, hint, iid],
    )
    return "updated"


def export_ideas(
    warehouse_path: Path,
    contract_db: Path,
    now: datetime,
    per_bucket: int = 10,
    suppress_weeks: int = 8,
    adjustments: Adjustments | None = None,
    filters: Filters | None = None,
) -> ExportResult:
    now_utc = now.astimezone(UTC)
    today = now_utc.date()
    week = iso_week(today)
    prev_weeks = [iso_week(today - timedelta(days=7 * k)) for k in range(1, suppress_weeks + 1)]
    created_at = now_utc.isoformat(timespec="seconds")

    cands, evid = _load_week(warehouse_path, week)
    evid_by_key: dict[tuple, list[dict]] = {}
    for e in evid:
        evid_by_key.setdefault((e["content_line"], e["language"], e["topic_key"]), []).append(e)

    result = ExportResult()
    conn = connect_contract(contract_db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        expired = expired_ids(conn)
        existing_ids: set[str] = set()
        live_by_bucket: dict[tuple[str, str], list[tuple[str, frozenset[str]]]] = {}
        if filters is not None:
            existing_ids = {row[0] for row in conn.execute("SELECT id FROM ideas").fetchall()}
            live_by_bucket = _load_live_ideas(conn, {week, *prev_weeks}, expired)
            cands = cands + _mirror_repos(cands, evid_by_key)

        buckets: dict[tuple[str, str], list[dict]] = {}
        for c in cands:
            if _is_suppressed(conn, c, prev_weeks, expired):
                result.suppressed += 1
            else:
                buckets.setdefault((c["content_line"], c["language"]), []).append(c)

        kept_ids: set[str] = set()
        for (line, language), bucket in buckets.items():
            for c in bucket:
                c["id"] = idea_id(line, language, c["topic_key"], week)
                c["locked"] = _is_locked(conn, c["id"])
                if adjustments is not None and (
                    pts := adjustments.points.get((line, c["platform"]))
                ):
                    c["score"] = round(min(100.0, max(0.0, c["score"] + pts)), 4)
                    c["results_evidence"] = {
                        "type": "results",
                        "points": pts,
                        "shorts": adjustments.shorts,
                    }
            # ideas already in use go first, so that their twins are the ones left out; new
            # mirrored repos go last, so they only fill room and never push out an exported idea
            line_cap = per_bucket
            if filters is not None:
                line_cap = min(per_bucket, filters.per_bucket.get(line, per_bucket))
            capped = line_cap < per_bucket
            bucket.sort(
                key=lambda c: (
                    not c["locked"],
                    capped and c["id"] not in existing_ids,
                    c.get("mirrored", False) and c["id"] not in existing_ids,
                    -c["score"],
                    c["topic_key"],
                )
            )
            taken: list[tuple[str, set[str]]] = []
            live = live_by_bucket.get((line, language), [])
            for c in bucket:
                if len(taken) == per_bucket:
                    break
                # a lower cap only limits new ideas: exported ones are never deleted by it
                if len(taken) >= line_cap and c["id"] not in existing_ids:
                    continue
                evidence = evid_by_key.get((line, language, c["topic_key"]), [])
                urls = {e["url"] for e in evidence}
                idea = (normalize_topic(c["topic_key"]), urls)
                if filters is not None and c["id"] not in existing_ids:
                    if is_weak(line, c["topic_key"], filters):
                        result.filtered += 1
                        continue
                    if any(same_idea(line, idea, t, filters, SAME_VIDEOS) for t in taken) or any(
                        same_idea(line, idea, prev, filters, SAME_VIDEOS) for prev in live
                    ):
                        result.repeated += 1
                        continue
                elif not c["locked"] and any(_same_videos(urls, t_urls) for _, t_urls in taken):
                    result.repeated += 1
                    continue
                taken.append(idea)
                kept_ids.add(c["id"])
                outcome = _upsert(conn, c, evidence, c["id"], created_at)
                setattr(result, outcome, getattr(result, outcome) + 1)

        for row in conn.execute("SELECT id, created_at FROM ideas WHERE status = 'new'").fetchall():
            created = datetime.fromisoformat(row["created_at"])
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            if iso_week(created.astimezone(UTC).date()) != week or row["id"] in kept_ids:
                continue
            conn.execute("DELETE FROM ideas WHERE id = ? AND status = 'new'", [row["id"]])
            result.removed_stale += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return result
