import json
from datetime import UTC, datetime, timedelta

import pytest
from typer.testing import CliRunner

from bscode_radar import cli
from bscode_radar.runlock import STALE_AFTER, RunLocked, acquire, release
from test_cli import calls  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def test_second_acquire_is_refused_until_release(tmp_path):
    lock = tmp_path / "radar.lock"
    acquire(lock, "run", NOW)
    with pytest.raises(RunLocked, match="run since"):
        acquire(lock, "transform", NOW + timedelta(minutes=5))
    release(lock)
    acquire(lock, "transform", NOW + timedelta(minutes=6))
    assert json.loads(lock.read_text())["command"] == "transform"


def test_stale_lock_is_taken_over(tmp_path):
    lock = tmp_path / "radar.lock"
    acquire(lock, "run", NOW)
    acquire(lock, "run", NOW + STALE_AFTER + timedelta(minutes=1))  # crashed run: no raise


def test_cli_refuses_a_concurrent_run(calls, tmp_path):  # noqa: F811
    settings = calls["settings"]
    acquire(settings.lock_path, "run")
    result = CliRunner().invoke(cli.app, ["run"])
    assert result.exit_code == 1
    assert "another radar run is in progress" in result.output
    assert calls["log"] == []


def test_cli_releases_the_lock_after_a_run(calls):  # noqa: F811
    result = CliRunner().invoke(cli.app, ["run"])
    assert result.exit_code == 0, result.output
    assert not calls["settings"].lock_path.exists()


def test_quota_does_not_take_the_lock(calls, monkeypatch):  # noqa: F811
    acquire(calls["settings"].lock_path, "run")
    monkeypatch.setattr(
        cli,
        "Ledger",
        lambda path: type(
            "L",
            (),
            {
                "youtube_units_on": lambda self, at: 0,
                "vidiq_credits_in_cycle": lambda self, at, reset_day=14: 0,
            },
        )(),
    )
    assert CliRunner().invoke(cli.app, ["quota"]).exit_code == 0
