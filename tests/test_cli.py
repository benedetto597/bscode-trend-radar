from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from bscode_radar import cli
from bscode_radar.settings import Settings
from bscode_radar.sources import IngestResult

runner = CliRunner()


def _settings(tmp_path: Path, youtube_key: str | None = "fake-key") -> Settings:
    return Settings(
        bscode_data_dir=tmp_path,
        radar_data_dir=tmp_path / "radar",
        youtube_api_key=youtube_key,
        github_token=None,
    )


@pytest.fixture
def calls(monkeypatch, tmp_path):
    """Patch every pipeline step in the cli namespace and record the call order."""
    log: list[str] = []
    state = {"settings": _settings(tmp_path)}

    monkeypatch.setattr(cli, "load_settings", lambda: state["settings"])
    monkeypatch.setattr(cli, "configure_logging", lambda logs_dir: None)
    monkeypatch.setattr(cli, "load_seeds", lambda: SimpleNamespace())
    monkeypatch.setattr(cli, "purge", lambda s, now: log.append("purge") or _purge_result())

    def fake_youtube(settings, client, seeds, now, **kw):
        log.append("ingest_youtube")
        return IngestResult(files_written=3, units_used=120, skipped=["quota"])

    def fake_github(settings, client, seeds, now, **kw):
        log.append("ingest_github")
        return IngestResult(files_written=2)

    monkeypatch.setattr(cli, "ingest_youtube", fake_youtube)
    monkeypatch.setattr(cli, "ingest_github", fake_github)
    monkeypatch.setattr(cli, "run_dbt", lambda s, args, extra_vars=None: log.append("transform"))
    monkeypatch.setattr(
        cli,
        "export_ideas",
        lambda wh, db, now, **kw: (
            log.append("export")
            or SimpleNamespace(inserted=4, updated=1, suppressed=2, locked=0, removed_stale=0)
        ),
    )
    monkeypatch.setattr(
        cli,
        "render_report",
        lambda s, ledger, now: log.append("report") or (Path("a.md"), Path("a.html")),
    )
    state["log"] = log
    return state


def _purge_result():
    return SimpleNamespace(bronze_files=5, reports=1, ideas_scrubbed=2)


def test_run_order(calls):
    result = runner.invoke(cli.app, ["run"])
    assert result.exit_code == 0, result.output
    assert calls["log"] == ["purge", "ingest_youtube", "ingest_github", "transform"]


def test_run_weekly_exports_and_reports(calls):
    result = runner.invoke(cli.app, ["run", "--weekly"])
    assert result.exit_code == 0, result.output
    assert calls["log"] == [
        "purge",
        "ingest_youtube",
        "ingest_github",
        "transform",
        "export",
        "report",
    ]


def test_missing_youtube_key_skips_source(calls, tmp_path):
    calls["settings"] = _settings(tmp_path, youtube_key=None)
    result = runner.invoke(cli.app, ["run"])
    assert result.exit_code == 0, result.output
    assert "youtube" in result.output.lower() and "skip" in result.output.lower()
    assert calls["log"] == ["purge", "ingest_github", "transform"]


def test_quota_output(calls, monkeypatch):
    class FakeLedger:
        def __init__(self, path):
            pass

        def youtube_units_on(self, at):
            return 321

        def vidiq_credits_in_cycle(self, at, reset_day=14):
            return 45

    monkeypatch.setattr(cli, "Ledger", FakeLedger)
    result = runner.invoke(cli.app, ["quota"])
    assert result.exit_code == 0, result.output
    assert "YouTube: 321/5000 units today" in result.output
    assert "vidIQ: 45/130 credits this cycle" in result.output


def test_transform_failure_exits_1(calls, monkeypatch):
    def boom(s, args, extra_vars=None):
        raise RuntimeError("dbt build failed")

    monkeypatch.setattr(cli, "run_dbt", boom)
    result = runner.invoke(cli.app, ["transform"])
    assert result.exit_code == 1


def test_connector_error_exits_1_and_hides_details(calls, monkeypatch):
    def boom(settings, client, seeds, now, **kw):
        raise ValueError("secret-url?key=SHOULD-NOT-PRINT")

    monkeypatch.setattr(cli, "ingest_github", boom)
    result = runner.invoke(cli.app, ["ingest", "--source", "github"])
    assert result.exit_code == 1
    assert "SHOULD-NOT-PRINT" not in result.output
    assert "ValueError" in result.output


def test_export_ideas_and_report_commands(calls):
    assert runner.invoke(cli.app, ["export-ideas"]).exit_code == 0
    assert runner.invoke(cli.app, ["report"]).exit_code == 0
    assert runner.invoke(cli.app, ["purge"]).exit_code == 0
    assert calls["log"] == ["export", "report", "purge"]


def test_now_is_tz_aware(calls, monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "purge", lambda s, now: seen.update(now=now) or _purge_result())
    runner.invoke(cli.app, ["purge"])
    assert seen["now"].tzinfo is not None
    assert seen["now"].utcoffset() == UTC.utcoffset(datetime.now(UTC))
