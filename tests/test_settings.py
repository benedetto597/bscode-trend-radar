import shutil
from pathlib import Path

from bscode_radar.settings import load_settings


def test_defaults_derive_from_bscode_dir(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    s = load_settings({"BSCODE_DATA_DIR": str(tmp_path)})
    assert s.radar_data_dir == tmp_path / "radar"
    assert s.contract_db == tmp_path / "bscode.db"
    assert s.warehouse_path == tmp_path / "radar" / "warehouse.duckdb"
    assert s.ledger_path == tmp_path / "radar" / "ledgers" / "ledger.db"
    assert s.vidiq_plan_path == tmp_path / "radar" / "vidiq_plan.json"
    assert s.youtube_daily_unit_cap == 5000
    assert s.vidiq_cycle_credit_cap == 130


def test_overrides(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    s = load_settings(
        {
            "BSCODE_DATA_DIR": str(tmp_path),
            "RADAR_DATA_DIR": str(tmp_path / "custom"),
            "RADAR_YT_DAILY_UNITS": "100",
            "RADAR_VIDIQ_CYCLE_CAP": "50",
            "YOUTUBE_API_KEY": "yt-test",
            "GITHUB_TOKEN": "gh-test",
        }
    )
    assert s.youtube_daily_unit_cap == 100
    assert s.vidiq_cycle_credit_cap == 50
    assert s.radar_data_dir == tmp_path / "custom"
    assert s.youtube_api_key == "yt-test"
    assert s.github_token == "gh-test"


def test_missing_keys_are_none(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    s = load_settings({"BSCODE_DATA_DIR": str(tmp_path)})
    assert s.youtube_api_key is None
    assert s.github_token is None


def test_github_token_falls_back_to_gh(tmp_path: Path, monkeypatch):
    import subprocess

    monkeypatch.setattr(shutil, "which", lambda _name: "gh")

    def fake_run(*args, **kwargs):
        assert kwargs.get("check") is False
        return subprocess.CompletedProcess(args, 0, stdout="gh-fallback\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    s = load_settings({"BSCODE_DATA_DIR": str(tmp_path)})
    assert s.github_token == "gh-fallback"
