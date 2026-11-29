import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from bscode_radar.bronze import ensure_sentinels, write_bronze
from bscode_radar.contract import connect_contract
from bscode_radar.purge import YT_VIDIQ_TOOLS, PurgeResult, purge
from bscode_radar.settings import Settings

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


def make_settings(tmp_path: Path) -> Settings:
    return Settings(bscode_data_dir=tmp_path / "data", radar_data_dir=tmp_path / "radar")


def ago(days: int) -> datetime:
    return NOW - timedelta(days=days)


def day_dir(s: Settings, source: str, days: int) -> Path:
    return s.bronze_dir / source / ago(days).date().isoformat()


def test_deletes_old_youtube_bronze_only(tmp_path):
    s = make_settings(tmp_path)
    write_bronze(s.bronze_dir, "youtube", "search.list", {"q": "a"}, {}, ago(31))
    write_bronze(s.bronze_dir, "youtube", "search.list", {"q": "b"}, {}, ago(31))
    write_bronze(s.bronze_dir, "youtube", "search.list", {"q": "c"}, {}, ago(29))
    write_bronze(s.bronze_dir, "youtube", "search.list", {"q": "d"}, {}, ago(30))
    write_bronze(s.bronze_dir, "github", "search", {"q": "a"}, {}, ago(60))
    ensure_sentinels(s.bronze_dir, tmp_path / "manual")
    res = purge(s, NOW)
    assert res == PurgeResult(bronze_files=2, reports=0, ideas_scrubbed=0)
    assert not day_dir(s, "youtube", 31).exists()
    assert day_dir(s, "youtube", 29).exists()
    assert day_dir(s, "youtube", 30).exists()  # exactly 30 days old is kept
    assert day_dir(s, "github", 60).exists()
    assert (s.bronze_dir / "youtube" / "_sentinel" / "sentinel.json").exists()


def test_ignores_non_date_dirs(tmp_path):
    s = make_settings(tmp_path)
    odd = s.bronze_dir / "youtube" / "notes"
    odd.mkdir(parents=True)
    (odd / "x.json").write_text("{}")
    purge(s, NOW)
    assert (odd / "x.json").exists()


def test_vidiq_youtube_tools_only(tmp_path):
    s = make_settings(tmp_path)
    for tool in sorted(YT_VIDIQ_TOOLS):
        write_bronze(s.bronze_dir, "vidiq", tool, {"tool": tool}, {}, ago(40))
    kept = write_bronze(
        s.bronze_dir,
        "vidiq",
        "vidiq_keyword_research",
        {"tool": "vidiq_keyword_research"},
        {},
        ago(40),
    )
    recent = write_bronze(s.bronze_dir, "vidiq", "o", {"tool": "vidiq_outliers"}, {}, ago(5))
    bad = kept.parent / "broken.json"
    bad.write_text("{not json")
    res = purge(s, NOW)
    assert res.bronze_files == 3
    assert kept.exists() and bad.exists() and recent.exists()
    assert len(list(kept.parent.iterdir())) == 2


def test_vidiq_empty_dir_removed(tmp_path):
    s = make_settings(tmp_path)
    write_bronze(s.bronze_dir, "vidiq", "o", {"tool": "vidiq_outliers"}, {}, ago(40))
    purge(s, NOW)
    assert not day_dir(s, "vidiq", 40).exists()


def test_reports_by_iso_week(tmp_path):
    s = make_settings(tmp_path)
    s.reports_dir.mkdir(parents=True)
    # cutoff 2026-10-27 (Tue). Retention counts from the week's Monday (its oldest data):
    # W43 Mon 10-19 and W44 Mon 10-26 are older than the cutoff -> deleted; W45 Mon 11-02 kept.
    names = (
        "2026-W43.md",
        "2026-W43.html",
        "2026-W44.md",
        "2026-W45.md",
        "notes.txt",
        "2026-Wxx.md",
    )
    for name in names:
        (s.reports_dir / name).write_text("x")
    res = purge(s, NOW)
    assert res.reports == 3
    left = sorted(p.name for p in s.reports_dir.iterdir())
    assert left == ["2026-W45.md", "2026-Wxx.md", "notes.txt"]


def seed_ideas(s: Settings, rows: list[tuple[str, str, str, str]]) -> None:
    conn = connect_contract(s.contract_db)
    for iid, created, evidence, status in rows:
        conn.execute(
            "INSERT INTO ideas (id, created_at, platform, content_line, language, title_hint,"
            " keywords, evidence, score, status) VALUES (?, ?, 'youtube', 'repos', 'es', 't',"
            " '[]', ?, 1.0, ?)",
            [iid, created, evidence, status],
        )
    conn.commit()
    conn.close()


EVID = [
    {"type": "url", "platform": "youtube", "url": "https://example.com/v"},
    {"type": "score", "platform": "youtube", "value": 1},
    {"type": "metric", "platform": "youtube", "name": "views", "value": 10},
    {"type": "metric", "platform": "github", "name": "stars", "value": 5},
]


def read_ideas(s: Settings) -> dict:
    conn = connect_contract(s.contract_db)
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM ideas")}
    conn.close()
    return rows


def test_scrubs_old_idea_metrics(tmp_path):
    s = make_settings(tmp_path)
    old = ago(31).isoformat(timespec="seconds")
    new = ago(5).isoformat(timespec="seconds")
    seed_ideas(
        s,
        [
            ("old", old, json.dumps(EVID), "used"),
            ("new", new, json.dumps(EVID), "new"),
            ("nometric", old, json.dumps(EVID[:2]), "new"),
        ],
    )
    res = purge(s, NOW)
    assert res.ideas_scrubbed == 1
    rows = read_ideas(s)
    assert json.loads(rows["old"]["evidence"]) == [EVID[0], EVID[1], EVID[3]]
    assert json.loads(rows["new"]["evidence"]) == EVID
    assert rows["old"]["status"] == "used" and rows["old"]["created_at"] == old
    assert rows["nometric"]["evidence"] == json.dumps(EVID[:2])


def test_malformed_ideas_skipped_with_warning(tmp_path, caplog):
    s = make_settings(tmp_path)
    old = ago(31).isoformat(timespec="seconds")
    seed_ideas(
        s,
        [
            ("badjson", old, "{secret-not-json", "new"),
            ("baddate", "garbage", json.dumps(EVID), "new"),
            ("good", old, json.dumps(EVID), "new"),
        ],
    )
    with caplog.at_level(logging.WARNING):
        res = purge(s, NOW)
    assert res.ideas_scrubbed == 1
    assert "secret-not-json" not in caplog.text
    rows = read_ideas(s)
    assert rows["badjson"]["evidence"] == "{secret-not-json"
    assert json.loads(rows["baddate"]["evidence"]) == EVID


def test_missing_contract_db_not_created(tmp_path):
    s = make_settings(tmp_path)
    purge(s, NOW)
    assert not s.contract_db.exists()


def test_idempotent(tmp_path):
    s = make_settings(tmp_path)
    write_bronze(s.bronze_dir, "youtube", "search.list", {"q": "a"}, {}, ago(31))
    s.reports_dir.mkdir(parents=True)
    (s.reports_dir / "2026-W40.md").write_text("x")
    seed_ideas(s, [("old", ago(31).isoformat(), json.dumps(EVID), "new")])
    first = purge(s, NOW)
    assert first == PurgeResult(bronze_files=1, reports=1, ideas_scrubbed=1)
    assert purge(s, NOW) == PurgeResult(0, 0, 0)


def test_purges_old_youtube_vidiq_inbox_files_only(tmp_path):
    s = make_settings(tmp_path)
    old = s.vidiq_inbox_dir / ago(40).date().isoformat()
    recent = s.vidiq_inbox_dir / ago(5).date().isoformat()
    for d in (old, recent):
        d.mkdir(parents=True)
        for tool in sorted(YT_VIDIQ_TOOLS) + ["vidiq_keyword_research"]:
            (d / f"{tool}-0123456789abcdef.txt").write_text("{}")
        for name in ("plan.json", "manifest.json", "ingested.json"):
            (d / name).write_text("[]")
    res = purge(s, NOW)
    assert res.bronze_files == 3
    assert sorted(p.name for p in old.iterdir()) == [
        "ingested.json",
        "manifest.json",
        "plan.json",
        "vidiq_keyword_research-0123456789abcdef.txt",
    ]
    assert len(list(recent.iterdir())) == 7
    assert purge(s, NOW).bronze_files == 0


def test_scrubs_stale_metric_in_recent_idea_by_observed_at(tmp_path):
    s = make_settings(tmp_path)
    evidence = [
        EVID[0],
        {**EVID[2], "observed_at": ago(35).isoformat()},  # observed 35d ago, idea only 5d old
        {**EVID[2], "name": "likes", "observed_at": ago(2).isoformat()},
        {**EVID[2], "name": "noobs"},  # no observed_at: kept while the idea is young
        EVID[3],
    ]
    seed_ideas(s, [("young", ago(5).isoformat(timespec="seconds"), json.dumps(evidence), "new")])
    assert purge(s, NOW).ideas_scrubbed == 1
    kept = json.loads(read_ideas(s)["young"]["evidence"])
    assert kept == [evidence[0], evidence[2], evidence[3], evidence[4]]
