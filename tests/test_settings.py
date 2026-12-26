import shutil
import subprocess
from pathlib import Path

import pytest

from bscode_radar import settings as settings_module
from bscode_radar.settings import load_settings


def test_defaults_derive_from_bscode_dir(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    s = load_settings({"BSCODE_DATA_DIR": str(tmp_path)})
    assert s.radar_data_dir == tmp_path / "radar"
    assert s.contract_db == tmp_path / "bscode.db"
    assert s.studio_db == tmp_path / "studio.db"
    assert s.warehouse_path == tmp_path / "radar" / "warehouse.duckdb"
    assert s.ledger_path == tmp_path / "radar" / "ledgers" / "ledger.db"
    assert s.vidiq_plan_path == tmp_path / "radar" / "vidiq_plan.json"
    assert s.vidiq_inbox_dir == tmp_path / "radar" / "vidiq_inbox"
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


def _fake_gh(monkeypatch, result=None, exc=None, calls=None):
    monkeypatch.setattr(shutil, "which", lambda _name: "gh")

    def fake_run(args, **kwargs):
        if calls is not None:
            calls.append(args)
        assert kwargs.get("check") is False
        if exc is not None:
            raise exc
        return result

    monkeypatch.setattr(settings_module.subprocess, "run", fake_run)


def _done(returncode=0, stdout=""):
    return subprocess.CompletedProcess(["gh"], returncode, stdout=stdout, stderr="")


def test_github_token_falls_back_to_gh(tmp_path: Path, monkeypatch):
    calls: list = []
    _fake_gh(monkeypatch, result=_done(0, "gh-fallback\n"), calls=calls)
    s = load_settings({"BSCODE_DATA_DIR": str(tmp_path)})
    assert s.github_token == "gh-fallback"
    assert calls == [["gh", "auth", "token"]]


@pytest.mark.parametrize(
    ("result", "exc"),
    [
        (_done(1, "tok"), None),
        (_done(0, "  \n"), None),
        (None, subprocess.TimeoutExpired(["gh"], 10)),
        (None, OSError("boom")),
    ],
)
def test_github_token_gh_failures_give_none(tmp_path: Path, monkeypatch, result, exc):
    _fake_gh(monkeypatch, result=result, exc=exc)
    s = load_settings({"BSCODE_DATA_DIR": str(tmp_path)})
    assert s.github_token is None


@pytest.mark.parametrize("bad", ["abc", "0", "-5", "1.5"])
def test_invalid_int_env_rejected(tmp_path: Path, monkeypatch, bad):
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(ValueError, match="RADAR_YT_DAILY_UNITS must be a positive integer"):
        load_settings({"BSCODE_DATA_DIR": str(tmp_path), "RADAR_YT_DAILY_UNITS": bad})


def test_env_none_reads_repo_root_dotenv_not_cwd(tmp_path: Path, monkeypatch):
    import bscode_radar.settings as settings_mod

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setattr(settings_mod, "REPO_ROOT", tmp_path)
    (tmp_path / ".env").write_text(
        f"BSCODE_DATA_DIR={tmp_path}\nYOUTUBE_API_KEY=from-file\nRADAR_YT_DAILY_UNITS=10\n"
    )
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / ".env").write_text("YOUTUBE_API_KEY=from-cwd\n")
    monkeypatch.chdir(other)
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    monkeypatch.delenv("BSCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("RADAR_DATA_DIR", raising=False)
    monkeypatch.setenv("RADAR_YT_DAILY_UNITS", "99")
    s = load_settings()
    assert s.bscode_data_dir == tmp_path
    assert s.youtube_api_key == "from-file"
    assert s.youtube_daily_unit_cap == 99


def test_default_config_paths_do_not_depend_on_cwd(tmp_path: Path, monkeypatch):
    from bscode_radar.seeds import load_seeds
    from bscode_radar.sources.vidiq import load_mix

    monkeypatch.chdir(tmp_path)
    assert load_seeds().github
    assert load_mix()


def test_printing_the_settings_never_shows_secrets(tmp_path: Path):
    settings = load_settings(
        {"BSCODE_DATA_DIR": str(tmp_path), "YOUTUBE_API_KEY": "yt-x1", "GITHUB_TOKEN": "gh-x2"}
    )
    assert "yt-x1" not in repr(settings)
    assert "gh-x2" not in repr(settings)
