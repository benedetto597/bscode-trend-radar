import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

from bscode_radar import cli
from bscode_radar.contract import connect_contract
from bscode_radar.export import export_ideas, iso_week
from bscode_radar.results import Adjustments, load_adjustments

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def make_studio(path: Path, shorts: list[dict]) -> None:
    con = sqlite3.connect(path)
    con.executescript(
        "CREATE TABLE publications (id TEXT, draft_id TEXT, platform TEXT, status TEXT,"
        " external_id TEXT, published_at TEXT);"
        "CREATE TABLE drafts (id TEXT, idea_id TEXT, idea_source TEXT);"
        "CREATE TABLE short_results (external_id TEXT, feed_views INTEGER,"
        " feed_engaged_views INTEGER, feed_watched_pct REAL);"
    )
    for i, s in enumerate(shorts):
        published = s.get("published", NOW - timedelta(days=10))
        con.execute(
            "INSERT INTO publications VALUES (?,?,?,?,?,?)",
            [
                f"p{i}",
                f"d{i}",
                s.get("platform", "youtube"),
                s.get("status", "published"),
                f"v{i}",
                published.strftime("%Y-%m-%d %H:%M:%S.%f"),
            ],
        )
        con.execute(
            "INSERT INTO drafts VALUES (?,?,?)", [f"d{i}", s["idea"], s.get("source", "radar")]
        )
        con.execute(
            "INSERT INTO short_results VALUES (?,?,?,?)",
            [f"v{i}", s.get("views", 100), s.get("engaged", 40), s.get("pct", 100.0)],
        )
    con.commit()
    con.close()


def make_contract(path: Path, ideas: dict[str, str]) -> None:
    conn = connect_contract(path)
    for iid, platform in ideas.items():
        conn.execute(
            "INSERT INTO ideas (id, created_at, platform, content_line, language, title_hint,"
            " keywords, evidence, score, status)"
            " VALUES (?, '2026-12-01T00:00:00+00:00', ?, 'educacion', 'es', 't', '[]', '[]', 1,"
            " 'used')",
            [iid, platform],
        )
    conn.commit()
    conn.close()


def setup(tmp_path: Path, shorts: list[dict]) -> tuple[Path, Path]:
    studio, contract = tmp_path / "studio.db", tmp_path / "bscode.db"
    make_studio(studio, shorts)
    make_contract(contract, {"tt": "tiktok", "multi": "multi"})
    return studio, contract


SHORTS = [{"idea": "tt", "engaged": 40}] * 3 + [{"idea": "multi", "engaged": 20}] * 3


def test_points_are_shrunk_relative_to_the_overall_mean(tmp_path):
    adj = load_adjustments(*setup(tmp_path, SHORTS), NOW)
    assert adj.shorts == 6 and adj.small_sample
    assert adj.points == {("educacion", "tiktok"): 1.818, ("educacion", "multi"): -1.818}


def test_watched_share_above_100_counts_as_100(tmp_path):
    looped = [{**s, "pct": 250.0} for s in SHORTS]
    assert load_adjustments(*setup(tmp_path, looped), NOW).points[("educacion", "tiktok")] == 1.818


def test_too_few_shorts_or_small_group_change_nothing(tmp_path):
    adj = load_adjustments(*setup(tmp_path, SHORTS[:4]), NOW)
    assert (adj.shorts, adj.points) == (4, {})
    other = tmp_path / "b"
    other.mkdir()
    adj = load_adjustments(*setup(other, SHORTS[:5]), NOW)
    assert adj.shorts == 5 and set(adj.points) == {("educacion", "tiktok")}


@pytest.mark.parametrize(
    "extra",
    [
        {"views": 19, "engaged": 19},
        {"pct": None},
        {"published": NOW - timedelta(hours=47)},
        {"status": "rejected"},
        {"source": "manual"},
        {"platform": "instagram"},
    ],
)
def test_ignored_observations(tmp_path, extra):
    adj = load_adjustments(*setup(tmp_path, SHORTS + [{"idea": "tt", **extra}]), NOW)
    assert adj.shorts == 6


def test_points_are_capped(tmp_path):
    shorts = [{"idea": "tt", "engaged": 90}] * 20 + [{"idea": "multi", "engaged": 1}] * 20
    adj = load_adjustments(*setup(tmp_path, shorts), NOW)
    assert adj.points == {("educacion", "tiktok"): 5.0, ("educacion", "multi"): -5.0}
    assert not adj.small_sample


def test_missing_studio_db_is_not_created(tmp_path):
    make_contract(tmp_path / "bscode.db", {})
    adj = load_adjustments(tmp_path / "studio.db", tmp_path / "bscode.db", NOW)
    assert adj == Adjustments() and not (tmp_path / "studio.db").exists()


def test_broken_studio_db_is_ignored(tmp_path):
    (tmp_path / "studio.db").write_bytes(b"not a database" * 100)
    make_contract(tmp_path / "bscode.db", {})
    assert load_adjustments(tmp_path / "studio.db", tmp_path / "bscode.db", NOW) == Adjustments()


def test_studio_db_is_not_modified(tmp_path):
    studio, contract = setup(tmp_path, SHORTS)
    before = studio.read_bytes()
    load_adjustments(studio, contract, NOW)
    assert studio.read_bytes() == before


def make_warehouse(path: Path, cands: list[tuple[str, str, float]], now: datetime = NOW) -> Path:
    con = duckdb.connect(str(path))
    con.execute("CREATE SCHEMA gold")
    con.execute(
        "CREATE TABLE gold.idea_candidates (content_line VARCHAR, language VARCHAR,"
        " topic_key VARCHAR, iso_week VARCHAR, platform VARCHAR, velocity DOUBLE,"
        " outlier DOUBLE, fit DOUBLE, competition DOUBLE, freshness DOUBLE, score DOUBLE,"
        " keywords VARCHAR[])"
    )
    con.execute(
        "CREATE TABLE gold.idea_evidence (topic_key VARCHAR, content_line VARCHAR,"
        " language VARCHAR, iso_week VARCHAR, rank INTEGER, platform VARCHAR, url VARCHAR,"
        " metric_name VARCHAR, metric_value DOUBLE, observed_at TIMESTAMP)"
    )
    for topic, platform, score in cands:
        con.execute(
            "INSERT INTO gold.idea_candidates VALUES"
            " ('educacion','es',?,?,?,0.5,0.4,0.3,0.2,0.1,?,[?])",
            [topic, iso_week(now.date()), platform, score, topic],
        )
    con.close()
    return path


def rows(db: Path) -> dict[str, tuple[float, list]]:
    conn = connect_contract(db)
    try:
        return {
            json.loads(r["keywords"])[0]: (r["score"], json.loads(r["evidence"]))
            for r in conn.execute("SELECT keywords, score, evidence FROM ideas")
        }
    finally:
        conn.close()


def test_export_applies_points_before_ranking_and_does_not_accumulate(tmp_path):
    wh = make_warehouse(
        tmp_path / "wh.duckdb", [("a", "multi", 50.0), ("b", "tiktok", 49.0), ("c", "youtube", 99)]
    )
    adj = Adjustments(shorts=8, points={("educacion", "tiktok"): 2.0})
    db = tmp_path / "out.db"
    export_ideas(wh, db, NOW, per_bucket=2, adjustments=adj)
    export_ideas(wh, db, NOW, per_bucket=2, adjustments=adj)
    got = rows(db)
    assert set(got) == {"b", "c"}
    assert got["b"][0] == 51.0
    assert got["b"][1][-1] == {"type": "results", "points": 2.0, "shorts": 8}
    assert all(e["type"] != "results" for e in got["c"][1])


def test_export_keeps_score_within_0_and_100(tmp_path):
    wh = make_warehouse(tmp_path / "wh.duckdb", [("a", "tiktok", 99.0), ("b", "multi", 1.0)])
    points = {("educacion", "tiktok"): 5.0, ("educacion", "multi"): -5.0}
    export_ideas(wh, tmp_path / "o.db", NOW, adjustments=Adjustments(shorts=8, points=points))
    got = rows(tmp_path / "o.db")
    assert (got["a"][0], got["b"][0]) == (100.0, 0.0)


def test_cli_export_and_report_say_the_sample_is_small(tmp_path):
    now = datetime.now(UTC)
    make_studio(
        tmp_path / "studio.db", [{**s, "published": now - timedelta(days=10)} for s in SHORTS]
    )
    make_contract(tmp_path / "bscode.db", {"tt": "tiktok", "multi": "multi"})
    radar = tmp_path / "radar"
    radar.mkdir()
    make_warehouse(radar / "warehouse.duckdb", [("a", "tiktok", 50.0)], now)
    env = {
        "BSCODE_DATA_DIR": str(tmp_path),
        "RADAR_DATA_DIR": str(radar),
        "GITHUB_TOKEN": "x",
    }
    out = CliRunner().invoke(cli.app, ["export-ideas"], env=env)
    assert out.exit_code == 0, out.output
    assert "results: 6 published Shorts, 2 groups adjusted (small sample" in out.output
    out = CliRunner().invoke(cli.app, ["report"], env=env)
    assert out.exit_code == 0, out.output
    for suffix in ("md", "html"):
        (report,) = (radar / "reports").glob(f"*.{suffix}")
        text = report.read_text(encoding="utf-8")
        assert "Ajuste por resultados publicados: 6 Shorts (muestra pequeña)" in text
