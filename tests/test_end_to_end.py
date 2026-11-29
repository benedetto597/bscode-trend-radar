"""Regression: export + report must read the real dbt schemas (gold/silver), not `main`."""

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb

from bscode_radar.contract import connect_contract
from bscode_radar.export import export_ideas
from bscode_radar.ledger import Ledger
from bscode_radar.report import render_report
from bscode_radar.settings import Settings
from bscode_radar.warehouse import run_dbt

FIXTURES = Path(__file__).parent / "fixtures" / "bronze"


def _wednesday_noon(iso_week: str) -> datetime:
    year, week = iso_week.split("-W")
    monday = datetime.fromisocalendar(int(year), int(week), 1)
    return (monday + timedelta(days=2, hours=12)).replace(tzinfo=UTC)


def test_dbt_build_then_export_and_report(tmp_path):
    settings = Settings(bscode_data_dir=tmp_path, radar_data_dir=tmp_path / "radar")
    shutil.copytree(FIXTURES, settings.bronze_dir)
    run_dbt(settings, ["build", "--quiet"])

    with duckdb.connect(str(settings.warehouse_path), read_only=True) as con:
        week = con.execute("SELECT max(iso_week) FROM gold.idea_candidates").fetchone()[0]
    assert week is not None
    now = _wednesday_noon(week)

    result = export_ideas(settings.warehouse_path, settings.contract_db, now)
    assert result.inserted >= 1
    conn = connect_contract(settings.contract_db)
    try:
        count = conn.execute("SELECT count(*) FROM ideas").fetchone()[0]
        evidences = [json.loads(r[0]) for r in conn.execute("SELECT evidence FROM ideas")]
    finally:
        conn.close()
    assert count >= 1
    for evidence in evidences:
        assert any(e["type"] == "url" for e in evidence)
        assert all(e["value"] is not None for e in evidence if e["type"] == "metric")

    ledger = Ledger(settings.ledger_path)
    md_path, _ = render_report(settings, ledger, now)
    md = md_path.read_text(encoding="utf-8")
    assert "## Educación" in md
    assert "- youtube: " in md  # silver.items was read, not the no-data fallback
