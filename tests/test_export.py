import json
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from bscode_radar.contract import connect_contract
from bscode_radar.export import (
    NS,
    build_evidence,
    export_ideas,
    idea_id,
    iso_week,
    title_hint,
)

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)  # 2026-W48
WEEK = iso_week(NOW.date())


def make_warehouse(path: Path, cands: list[tuple], evidence: list[tuple] | None = None) -> Path:
    """cands: (line, lang, topic, week, platform, score)."""
    con = duckdb.connect(str(path))
    con.execute("CREATE SCHEMA gold")
    con.execute(
        "CREATE TABLE gold.idea_candidates (content_line VARCHAR, language VARCHAR,"
        " topic_key VARCHAR, iso_week VARCHAR, platform VARCHAR, velocity DOUBLE,"
        " outlier DOUBLE, fit DOUBLE,"
        " competition DOUBLE, freshness DOUBLE, score DOUBLE, keywords VARCHAR[])"
    )
    con.execute(
        "CREATE TABLE gold.idea_evidence (topic_key VARCHAR, content_line VARCHAR,"
        " language VARCHAR, iso_week VARCHAR, rank INTEGER, platform VARCHAR, url VARCHAR,"
        " metric_name VARCHAR,"
        " metric_value DOUBLE, observed_at TIMESTAMP)"
    )
    for line, lang, topic, week, platform, score in cands:
        con.execute(
            "INSERT INTO gold.idea_candidates VALUES (?,?,?,?,?,0.5,0.4,0.3,0.2,0.1,?,?)",
            [line, lang, topic, week, platform, score, [topic, "ñandú"]],
        )
    for row in evidence or []:
        con.execute("INSERT INTO gold.idea_evidence VALUES (?,?,?,?,?,?,?,?,?,?)", list(row))
    con.close()
    return path


def ideas(db: Path) -> list[sqlite3.Row]:
    conn = connect_contract(db)
    try:
        return conn.execute("SELECT * FROM ideas ORDER BY id").fetchall()
    finally:
        conn.close()


def test_ids_deterministic():
    a = idea_id("educacion", "es", "red neuronal", "2026-W48")
    assert a == idea_id("educacion", "es", "red neuronal", "2026-W48")
    assert a != idea_id("educacion", "es", "red neuronal", "2026-W47")
    assert NS is not None
    assert iso_week(datetime(2026, 11, 26).date()) == "2026-W48"


def test_title_templates_exact():
    assert title_hint("educacion", "es", "x") == "¿Cómo funciona x? Explicado en 60 segundos"
    assert title_hint("educacion", "en", "x") == "How x works, explained in 60 seconds"
    assert title_hint("lyrics", "es", "x") == "x — la letra escrita como código"
    assert title_hint("lyrics", "en", "x") == "x, but the lyrics are code"
    assert title_hint("productos", "es", "x") == "Hice una web de regalo: x"
    assert title_hint("productos", "en", "x") == "I built a gift website: x"
    assert (
        title_hint("repos", "es", "repo:o/n") == "o/n: el repo gratis que reemplaza una suscripción"
    )
    assert (
        title_hint("repos", "en", "repo:o/n") == "o/n: the free repo that replaces a subscription"
    )


def test_cap_per_bucket(tmp_path):
    cands = [("educacion", "es", f"t{i:02d}", WEEK, "youtube", float(i)) for i in range(15)]
    wh = make_warehouse(tmp_path / "wh.duckdb", cands)
    res = export_ideas(wh, tmp_path / "c.db", NOW)
    assert res.inserted == 10
    rows = ideas(tmp_path / "c.db")
    assert len(rows) == 10
    assert min(r["score"] for r in rows) == 5.0


def test_suppression_8_weeks(tmp_path):
    wh = make_warehouse(
        tmp_path / "wh.duckdb",
        [
            ("educacion", "es", "reciente", WEEK, "youtube", 50.0),
            ("educacion", "es", "antiguo", WEEK, "youtube", 40.0),
        ],
    )
    db = tmp_path / "c.db"
    conn = connect_contract(db)
    for topic, weeks_ago in (("reciente", 3), ("antiguo", 9)):
        w = iso_week(NOW.date() - timedelta(days=7 * weeks_ago))
        conn.execute(
            "INSERT INTO ideas (id, created_at, platform, content_line, language, status)"
            " VALUES (?, ?, 'youtube', 'educacion', 'es', 'used')",
            [idea_id("educacion", "es", topic, w), NOW.isoformat()],
        )
    conn.commit()
    conn.close()
    res = export_ideas(wh, db, NOW)
    assert res.suppressed == 1 and res.inserted == 1
    ids = {r["id"] for r in ideas(db) if r["status"] == "new"}
    assert ids == {idea_id("educacion", "es", "antiguo", WEEK)}


def test_rerun_same_week(tmp_path):
    cands = [("educacion", "es", f"t{i:02d}", WEEK, "youtube", float(i)) for i in range(12)]
    wh = tmp_path / "wh.duckdb"
    make_warehouse(wh, cands)
    db = tmp_path / "c.db"
    export_ideas(wh, db, NOW)
    top = idea_id("educacion", "es", "t11", WEEK)
    conn = connect_contract(db)
    conn.execute("UPDATE ideas SET status='selected' WHERE id=?", [top])
    conn.commit()
    before = dict(conn.execute("SELECT * FROM ideas WHERE id=?", [top]).fetchone())
    conn.close()

    wh.unlink()
    # scores reversed: t00..t09 now rank highest, t10 falls out, t11 is locked
    new = [("educacion", "es", f"t{i:02d}", WEEK, "youtube", 100.0 - i) for i in range(12)]
    make_warehouse(wh, new)
    res = export_ideas(wh, db, NOW + timedelta(hours=1))
    rows = ideas(db)
    assert len({r["id"] for r in rows}) == len(rows)
    assert dict(next(r for r in rows if r["id"] == top)) == before
    assert sum(r["status"] == "new" for r in rows) <= 10
    assert res.removed_stale >= 1
    assert res.updated >= 1
    kept_new = {r["id"] for r in rows if r["status"] == "new"}
    assert idea_id("educacion", "es", "t00", WEEK) in kept_new
    created = {r["created_at"] for r in rows if r["status"] == "new"}
    assert created == {NOW.isoformat(timespec="seconds"), "2026-11-26T13:00:00+00:00"}


def test_evidence_shape(tmp_path):
    obs = datetime(2026, 11, 25, 8, 30)
    ev = [
        ("t", "educacion", "es", WEEK, 1, "youtube", "https://y/1", "views", 100.0, obs),
        ("t", "educacion", "es", WEEK, 1, "youtube", "https://y/1", "views_per_hour", 5.0, obs),
        ("t", "educacion", "es", WEEK, 2, "youtube", "https://y/2", "views", 50.0, obs),
    ]
    wh = make_warehouse(
        tmp_path / "wh.duckdb", [("educacion", "es", "t", WEEK, "youtube", 10.0)], ev
    )
    export_ideas(wh, tmp_path / "c.db", NOW)
    (row,) = ideas(tmp_path / "c.db")
    evidence = json.loads(row["evidence"])
    assert {e["type"] for e in evidence} <= {"url", "metric", "score"}
    assert [e["url"] for e in evidence if e["type"] == "url"] == ["https://y/1", "https://y/2"]
    scores = [e for e in evidence if e["type"] == "score"]
    assert len(scores) == 1
    assert set(scores[0]["components"]) == {
        "velocity",
        "outlier",
        "fit",
        "competition",
        "freshness",
    }
    metric = next(e for e in evidence if e["type"] == "metric")
    assert metric["observed_at"] == "2026-11-25T08:30:00+00:00"
    assert json.loads(row["keywords"]) == ["t", "ñandú"]
    assert "ñandú" in row["keywords"]


def test_build_evidence_standalone():
    comps = {"velocity": 1, "outlier": 2, "fit": 3, "competition": 4, "freshness": 5}
    assert build_evidence([], comps) == [{"type": "score", "components": comps}]


def test_build_evidence_keeps_url_but_skips_null_metrics():
    comps = {"velocity": 1, "outlier": 2, "fit": 3, "competition": 4, "freshness": 5}
    base = {"rank": 1, "platform": "instagram", "url": "u", "observed_at": "2026-11-25T08:30:00"}
    rows = [
        {**base, "metric_name": "views_per_hour", "metric_value": None},
        {**base, "metric_name": "views", "metric_value": 500.0},
    ]
    out = build_evidence(rows, comps)
    assert [e["type"] for e in out] == ["url", "metric", "score"]
    assert out[1]["name"] == "views"


def _videos(topic: str, *urls: str, line: str = "educacion", lang: str = "es") -> list[tuple]:
    obs = datetime(2026, 11, 25, 8, 30)
    return [
        (topic, line, lang, WEEK, rank, "youtube", url, "views", 100.0, obs)
        for rank, url in enumerate(urls, 1)
    ]


def _titles(db: Path) -> set[str]:
    return {r["title_hint"] for r in ideas(db) if r["status"] == "new"}


def test_topics_from_the_same_videos_become_one_idea(tmp_path):
    """Two videos with the same tags must not fill the list with one idea per tag."""
    tags = [f"tag {c}" for c in "abcdefghijkl"]
    cands = [("educacion", "es", t, WEEK, "youtube", 79.6) for t in tags]
    cands += [
        ("educacion", "es", "red neuronal", WEEK, "youtube", 60.0),
        ("educacion", "en", "tag a", WEEK, "youtube", 79.6),
    ]
    evidence = [row for t in tags for row in _videos(t, "https://y/1", "https://y/2")]
    evidence += _videos("red neuronal", "https://y/2", "https://y/3", "https://y/4")
    evidence += _videos("tag a", "https://y/1", "https://y/2", lang="en")
    wh = make_warehouse(tmp_path / "wh.duckdb", cands, evidence)
    res = export_ideas(wh, tmp_path / "c.db", NOW)
    # sharing one of four videos is another idea; every line and language has its own list
    assert _titles(tmp_path / "c.db") == {
        title_hint("educacion", "es", "tag a"),
        title_hint("educacion", "es", "red neuronal"),
        title_hint("educacion", "en", "tag a"),
    }
    assert (res.inserted, res.repeated) == (3, 11)


def test_the_best_topic_of_the_same_videos_stays(tmp_path):
    wh = make_warehouse(
        tmp_path / "wh.duckdb",
        [
            ("educacion", "es", "a", WEEK, "youtube", 50.0),
            ("educacion", "es", "b", WEEK, "youtube", 70.0),
        ],
        _videos("a", "https://y/1", "https://y/2") + _videos("b", "https://y/1"),
    )
    export_ideas(wh, tmp_path / "c.db", NOW)
    assert _titles(tmp_path / "c.db") == {title_hint("educacion", "es", "b")}


def test_an_idea_already_chosen_keeps_its_twins_out(tmp_path):
    """Exporting the same week again must not bring back a twin of the idea in use."""
    cands = [("educacion", "es", t, WEEK, "youtube", 70.0) for t in ("a", "b")]
    evidence = _videos("a", "https://y/1") + _videos("b", "https://y/1")
    wh = make_warehouse(tmp_path / "wh.duckdb", cands, evidence)
    db = tmp_path / "c.db"
    export_ideas(wh, db, NOW)
    conn = connect_contract(db)
    conn.execute("UPDATE ideas SET status = 'selected'")
    conn.commit()
    conn.close()

    (tmp_path / "wh.duckdb").unlink()
    cands = [(*c[:5], 90.0 if c[2] == "b" else 70.0) for c in cands]  # the twin scores more now
    make_warehouse(tmp_path / "wh.duckdb", cands, evidence)
    res = export_ideas(wh, db, NOW + timedelta(hours=1))
    assert [(r["title_hint"], r["status"]) for r in ideas(db)] == [
        (title_hint("educacion", "es", "a"), "selected")
    ]
    assert (res.locked, res.repeated) == (1, 1)


def test_topics_without_known_videos_are_never_twins(tmp_path):
    cands = [("educacion", "es", t, WEEK, "youtube", 70.0) for t in ("a", "b")]
    res = export_ideas(make_warehouse(tmp_path / "wh.duckdb", cands), tmp_path / "c.db", NOW)
    assert (res.inserted, res.repeated) == (2, 0)


def test_error_rolls_back(tmp_path):
    wh = make_warehouse(
        tmp_path / "wh.duckdb",
        [
            ("educacion", "es", "a", WEEK, "youtube", 1.0),
            ("educacion", "es", "b", WEEK, "bad", 2.0),
        ],
    )
    with pytest.raises(sqlite3.IntegrityError):
        export_ideas(wh, tmp_path / "c.db", NOW)
    assert ideas(tmp_path / "c.db") == []


def test_waits_for_concurrent_writer(tmp_path):
    wh = make_warehouse(tmp_path / "wh.duckdb", [("educacion", "es", "a", WEEK, "youtube", 1.0)])
    db = tmp_path / "c.db"
    connect_contract(db).close()
    other = sqlite3.connect(db, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")

    def release():
        time.sleep(0.5)
        other.commit()

    t = threading.Thread(target=release)
    t.start()
    try:
        res = export_ideas(wh, db, NOW)
    finally:
        t.join()
        other.close()
    assert res.inserted == 1


def test_status_changed_by_other_connection_is_untouched(tmp_path):
    wh = make_warehouse(tmp_path / "wh.duckdb", [("educacion", "es", "a", WEEK, "youtube", 1.0)])
    db = tmp_path / "c.db"
    export_ideas(wh, db, NOW)
    other = connect_contract(db)
    other.execute("UPDATE ideas SET status='selected'")
    other.commit()
    other.close()
    before = [dict(r) for r in ideas(db)]
    res = export_ideas(wh, db, NOW + timedelta(hours=1))
    assert res.locked == 1 and res.updated == 0 and res.removed_stale == 0
    assert [dict(r) for r in ideas(db)] == before
