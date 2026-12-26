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

    def fake_vidiq(settings, ledger, now):
        log.append("ingest_vidiq")
        return IngestResult(files_written=6, units_used=30)

    monkeypatch.setattr(cli, "ingest_vidiq", fake_vidiq)
    monkeypatch.setattr(cli, "Ledger", lambda path: SimpleNamespace())
    monkeypatch.setattr(cli, "run_dbt", lambda s, args, extra_vars=None: log.append("transform"))
    monkeypatch.setattr(
        cli,
        "export_ideas",
        lambda wh, db, now, **kw: (
            log.append("export")
            or SimpleNamespace(
                inserted=4,
                updated=1,
                suppressed=2,
                repeated=0,
                filtered=0,
                locked=0,
                removed_stale=0,
            )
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
        "ingest_vidiq",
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
    res = runner.invoke(cli.app, ["export-ideas"])
    assert res.exit_code == 0, res.output
    assert "results: 0 published Shorts, 0 groups adjusted (small sample, max ±5 points)" in (
        res.output
    )
    assert runner.invoke(cli.app, ["report"]).exit_code == 0
    assert runner.invoke(cli.app, ["purge"]).exit_code == 0
    assert calls["log"] == ["export", "report", "purge"]


def test_export_ideas_large_sample_omits_small_sample_note(calls, monkeypatch):
    from bscode_radar.results import Adjustments

    adj = Adjustments(shorts=25, points={("educacion", "tiktok"): 1.5})
    monkeypatch.setattr(cli, "load_adjustments", lambda *a: adj)
    res = runner.invoke(cli.app, ["export-ideas"])
    assert res.exit_code == 0, res.output
    assert "results: 25 published Shorts, 1 groups adjusted\n" in res.output
    assert "small sample" not in res.output


def test_now_is_tz_aware(calls, monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "purge", lambda s, now: seen.update(now=now) or _purge_result())
    runner.invoke(cli.app, ["purge"])
    assert seen["now"].tzinfo is not None
    assert seen["now"].utcoffset() == UTC.utcoffset(datetime.now(UTC))


def test_ingest_source_vidiq_only(calls):
    result = runner.invoke(cli.app, ["ingest", "--source", "vidiq"])
    assert result.exit_code == 0, result.output
    assert calls["log"] == ["ingest_vidiq"]
    assert "vidiq: 6 files, 30 units" in result.output


def test_vidiq_ingest_command_failure_exits_1(calls, monkeypatch):
    def boom(settings, ledger, now):
        raise RuntimeError("secret")

    monkeypatch.setattr(cli, "ingest_vidiq", boom)
    result = runner.invoke(cli.app, ["vidiq", "ingest"])
    assert result.exit_code == 1
    assert "secret" not in result.output


def test_vidiq_plan_writes_plan_and_prints_path(calls, monkeypatch, tmp_path):
    class FakeLedger:
        def __init__(self, path):
            pass

        def vidiq_credits_in_cycle(self, at, reset_day=14):
            return 100

    seen = {}
    monkeypatch.setattr(cli, "plan_blocker", lambda *a: None)

    def fake_plan(mix, ledger, now, cap, target, reset, *, inbox_dir):
        seen["args"] = (cap, target, reset, inbox_dir)
        return [SimpleNamespace(cost=5)]

    def fake_write(plan, path, *, now, budget, reset_day):
        seen.setdefault("writes", []).append((len(plan), path, budget))

    monkeypatch.setattr(cli, "Ledger", FakeLedger)
    monkeypatch.setattr(cli, "load_mix", lambda: [])
    monkeypatch.setattr(cli, "plan_week", fake_plan)
    monkeypatch.setattr(cli, "write_plan", fake_write)
    monkeypatch.setattr(cli, "_now", lambda: datetime(2026, 11, 24, 9, tzinfo=UTC))
    result = runner.invoke(cli.app, ["vidiq", "plan"])
    assert result.exit_code == 0, result.output
    settings = calls["settings"]
    dated = settings.vidiq_inbox_dir / "2026-11-24" / "plan.json"
    assert f"plan: {dated}" in result.output
    assert "1 calls, 5 credits (budget 30)" in result.output
    assert seen["args"] == (130, 30, 14, settings.vidiq_inbox_dir)
    assert seen["writes"] == [(1, settings.vidiq_plan_path, 30), (1, dated, 30)]


def test_vidiq_plan_blocked_is_noop_exit_0(calls, monkeypatch, tmp_path):
    existing = tmp_path / "plan.json"
    monkeypatch.setattr(cli, "Ledger", lambda path: SimpleNamespace())
    monkeypatch.setattr(cli, "plan_blocker", lambda *a: existing)

    def boom(*a, **k):
        raise AssertionError("must not plan or write")

    monkeypatch.setattr(cli, "plan_week", boom)
    monkeypatch.setattr(cli, "write_plan", boom)
    result = runner.invoke(cli.app, ["vidiq", "plan"])
    assert result.exit_code == 0, result.output
    assert f"plan: {existing}" in result.output


def test_vidiq_plan_blocked_by_pending_plan_prints_recovery_hint(calls, monkeypatch, tmp_path):
    pending = tmp_path / "2026-11-24" / "plan.json"
    pending.parent.mkdir()
    pending.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cli, "Ledger", lambda path: SimpleNamespace())
    monkeypatch.setattr(cli, "plan_blocker", lambda *a: pending)
    result = runner.invoke(cli.app, ["vidiq", "plan"])
    assert result.exit_code == 0, result.output
    assert "If that plan was abandoned (the task never ran), delete" in result.output
    assert str(pending) in result.output.split("delete", 1)[1]
    assert "re-run." in result.output
