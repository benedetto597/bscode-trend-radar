from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

from bscode_radar import cli
from bscode_radar.contract import connect_contract
from bscode_radar.expiry import TTL_DAYS, expire_ideas, undo_expiry
from bscode_radar.export import export_ideas, idea_id, iso_week

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
OLD = NOW - timedelta(days=31)
RECENT = NOW - timedelta(days=29)


def add(db: Path, iid: str, created: datetime, status: str = "new", line="educacion", lang="es"):
    conn = connect_contract(db)
    conn.execute(
        "INSERT INTO ideas (id, created_at, platform, content_line, language, title_hint,"
        " keywords, evidence, score, status) VALUES (?, ?, 'tiktok', ?, ?, 't', '[]', '[]', 1, ?)",
        [iid, created.isoformat(timespec="seconds"), line, lang, status],
    )
    conn.commit()
    conn.close()


def statuses(db: Path) -> dict[str, str]:
    conn = connect_contract(db)
    try:
        return {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM ideas")}
    finally:
        conn.close()


def has_table(db: Path) -> bool:
    conn = connect_contract(db)
    try:
        sql = "SELECT 1 FROM sqlite_master WHERE name = 'idea_expiry'"
        return conn.execute(sql).fetchone() is not None
    finally:
        conn.close()


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "bscode.db"
    add(path, "old-es", OLD)
    add(path, "old-en", OLD, line="repos", lang="en")
    add(path, "recent", RECENT)
    add(path, "edge", NOW - timedelta(days=30))
    add(path, "sel", OLD, status="selected")
    add(path, "used", OLD, status="used")
    add(path, "disc", OLD, status="discarded")
    return path


def test_dry_run_counts_and_changes_nothing(db):
    before = statuses(db)
    result = expire_ideas(db, NOW)
    assert TTL_DAYS == 30
    assert (result.eligible, result.expired) == (2, 0)
    assert result.by_bucket == {("educacion", "es"): 1, ("repos", "en"): 1}
    assert statuses(db) == before
    assert not has_table(db)


def test_apply_discards_only_old_new_ideas_and_deletes_nothing(db):
    result = expire_ideas(db, NOW, apply=True)
    assert (result.eligible, result.expired) == (2, 2)
    assert statuses(db) == {
        "old-es": "discarded",
        "old-en": "discarded",
        "recent": "new",
        "edge": "new",
        "sel": "selected",
        "used": "used",
        "disc": "discarded",
    }
    assert expire_ideas(db, NOW, apply=True).expired == 0


def test_undo_restores_and_never_expires_them_again(db):
    expire_ideas(db, NOW, apply=True)
    assert undo_expiry(db, NOW) == 2
    now_statuses = statuses(db)
    assert now_statuses["old-es"] == now_statuses["old-en"] == "new"
    assert now_statuses["disc"] == "discarded"
    assert expire_ideas(db, NOW + timedelta(days=60)).by_bucket == {("educacion", "es"): 2}


def test_undo_by_id_ignores_ideas_it_did_not_expire(db):
    expire_ideas(db, NOW, apply=True)
    assert undo_expiry(db, NOW, ["old-es", "disc"]) == 1
    assert statuses(db)["old-es"] == "new"
    assert statuses(db)["old-en"] == "discarded"
    assert statuses(db)["disc"] == "discarded"


def test_undo_without_table_is_a_noop(db):
    assert undo_expiry(db, NOW) == 0


def make_warehouse(path: Path, week: str, topic: str) -> Path:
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
    con.execute(
        "INSERT INTO gold.idea_candidates VALUES"
        " ('educacion','es',?,?,'tiktok',0.5,0.4,0.3,0.2,0.1,50,[?])",
        [topic, week, topic],
    )
    con.close()
    return path


@pytest.mark.parametrize(("expired", "suppressed"), [(True, 0), (False, 1)])
def test_expired_ideas_do_not_suppress_their_topic(tmp_path, expired, suppressed):
    db = tmp_path / "bscode.db"
    last_week = iso_week((NOW - timedelta(days=35)).date())
    old = idea_id("educacion", "es", "grafos", last_week)
    add(db, old, NOW - timedelta(days=35), status="new" if expired else "discarded")
    if expired:
        assert expire_ideas(db, NOW, apply=True).expired == 1
    wh = make_warehouse(tmp_path / "wh.duckdb", iso_week(NOW.date()), "grafos")
    result = export_ideas(wh, db, NOW)
    assert (result.suppressed, result.inserted) == (suppressed, 1 - suppressed)


@pytest.fixture
def env(tmp_path):
    return {
        "BSCODE_DATA_DIR": str(tmp_path),
        "RADAR_DATA_DIR": str(tmp_path / "radar"),
        "GITHUB_TOKEN": "x",
    }


@pytest.fixture
def cli_db(tmp_path):
    path = tmp_path / "bscode.db"
    add(path, "old", datetime.now(UTC) - timedelta(days=40))
    return path


def invoke(env, *args):
    return CliRunner().invoke(cli.app, list(args), env=env)


def test_cli_expire_dry_run_apply_undo_off(tmp_path, env, cli_db):
    flag = tmp_path / "radar" / "expiry.enabled"
    out = invoke(env, "expire")
    assert out.exit_code == 0, out.output
    assert "1 ideas would expire" in out.output and "educacion/es: 1" in out.output
    assert statuses(cli_db) == {"old": "new"} and not flag.exists()

    out = invoke(env, "expire", "--apply")
    assert "1 ideas expired" in out.output and flag.exists()
    assert statuses(cli_db) == {"old": "discarded"}

    out = invoke(env, "expire", "--undo", "--id", "old")
    assert "1 ideas restored" in out.output and statuses(cli_db) == {"old": "new"}

    out = invoke(env, "expire", "--off")
    assert out.exit_code == 0 and not flag.exists()


@pytest.mark.parametrize("args", [["--apply", "--undo"], ["--apply", "--off"], ["--id", "old"]])
def test_cli_expire_rejects_bad_option_mixes(env, cli_db, args):
    out = invoke(env, "expire", *args)
    assert out.exit_code != 0
    assert statuses(cli_db) == {"old": "new"}


def test_run_expires_only_once_enabled(tmp_path, env, cli_db, monkeypatch):
    for name in ("_purge", "_ingest", "_transform"):
        monkeypatch.setattr(cli, name, lambda *a, **k: True)
    out = invoke(env, "run")
    assert out.exit_code == 0, out.output
    assert "expire: off (1 ideas would expire" in out.output
    assert statuses(cli_db) == {"old": "new"}

    flag = tmp_path / "radar" / "expiry.enabled"
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.touch()
    out = invoke(env, "run")
    assert "expire: 1 ideas expired" in out.output
    assert statuses(cli_db) == {"old": "discarded"}
