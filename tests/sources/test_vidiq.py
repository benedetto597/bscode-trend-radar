import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from bscode_radar.bronze import bronze_path
from bscode_radar.ledger import Ledger
from bscode_radar.settings import load_settings
from bscode_radar.sources.vidiq import (
    MixEntry,
    call_key,
    ingest_vidiq,
    load_mix,
    plan_week,
    read_plan,
    write_plan,
)

NOW = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)
ROOT = Path(__file__).parent.parent.parent


def entry(tool: str = "vidiq_outliers", ttl: int = 7, values=("a", "b", "c")) -> MixEntry:
    return MixEntry(tool=tool, ttl_days=ttl, args={"limit": 20}, rotate={"keyword": list(values)})


def six_entries() -> list[MixEntry]:
    return [entry(f"tool_{i}") for i in range(6)]


@pytest.fixture
def settings(tmp_path):
    return load_settings({"BSCODE_DATA_DIR": str(tmp_path)})


@pytest.fixture
def ledger(settings):
    return Ledger(settings.ledger_path)


def plan(settings, ledger, mix, now=NOW):
    return plan_week(mix, ledger, now, inbox_dir=settings.vidiq_inbox_dir)


def spend(ledger, credits: int, at: datetime) -> None:
    ledger.record_vidiq(f"k-{credits}-{at.isoformat()}", "t", credits, None, None, at)


def test_weekly_target(settings, ledger):
    calls = plan(settings, ledger, six_entries())
    assert len(calls) == 6
    assert sum(c.cost for c in calls) == 30


def test_budget_respects_cycle_cap(settings, ledger):
    spend(ledger, 125, NOW - timedelta(days=2))
    assert len(plan(settings, ledger, six_entries())) == 1


def test_cycle_reset_frees_budget(settings, ledger):
    spend(ledger, 130, datetime(2026, 12, 13, 12, tzinfo=UTC))
    now = datetime(2026, 12, 14, 9, tzinfo=UTC)
    assert len(plan(settings, ledger, six_entries(), now)) == 6


def test_no_repeat_within_ttl(settings, ledger):
    e = entry()
    first = call_key(e.tool, {"limit": 20, "keyword": "a"})
    ledger.record_vidiq(first, e.tool, 5, None, None, NOW - timedelta(days=3))
    (call,) = plan(settings, ledger, [e])
    assert call.args["keyword"] == "b"


def test_ttl_expired_allows_repeat(settings, ledger):
    e = entry()
    first = call_key(e.tool, {"limit": 20, "keyword": "a"})
    ledger.record_vidiq(first, e.tool, 5, None, None, NOW - timedelta(days=8))
    (call,) = plan(settings, ledger, [e])
    assert call.args["keyword"] == "a"


def test_exhausted_entry_skipped(settings, ledger):
    e = entry(values=("a",))
    ledger.record_vidiq(call_key(e.tool, e.candidates()[0]), e.tool, 5, None, None, NOW)
    calls = plan(settings, ledger, [e, entry("other")])
    assert [c.tool for c in calls] == ["other"]


def test_rotate_lists_advance_together():
    e = MixEntry("t", 7, {}, {"niche": ["x", "y"], "language": ["es", "en"]})
    assert e.candidates() == [{"niche": "x", "language": "es"}, {"niche": "y", "language": "en"}]
    with pytest.raises(ValueError):
        MixEntry("t", 7, {}, {"a": [1], "b": [1, 2]}).candidates()


def test_target_file_in_inbox_and_plan_roundtrip(settings, ledger):
    calls = plan(settings, ledger, [entry()])
    target = Path(calls[0].target_file)
    assert target.is_absolute()
    assert target.parent == (settings.vidiq_inbox_dir / "2026-11-24").resolve()
    assert target.name == f"vidiq_outliers-{calls[0].key[:16]}.txt"
    write_plan(calls, settings.vidiq_plan_path, now=NOW, budget=30)
    data = json.loads(settings.vidiq_plan_path.read_text(encoding="utf-8"))
    assert set(data) == {"created_at", "cycle_start", "budget", "calls"}
    assert data["cycle_start"].startswith("2026-11-14")
    assert read_plan(settings.vidiq_plan_path) == calls


def test_real_mix_plans_six_calls_with_valid_rotation(settings, ledger):
    mix_path = ROOT / "config" / "vidiq_mix.yaml"
    mix = load_mix(mix_path)
    assert len(mix) == 6
    for e in mix:
        assert len(e.candidates()) >= 6
    calls = plan(settings, ledger, mix)
    assert [c.tool for c in calls].count("vidiq_instagram_tiktok_outlier_search") == 2
    assert len({c.key for c in calls}) == 6
    raw = yaml.safe_load(mix_path.read_text(encoding="utf-8"))
    for item in raw["calls"]:
        if item["tool"] == "vidiq_instagram_tiktok_outlier_search":
            assert "Global:" in item["args"]["audienceQuery"]


# --- ingest ---------------------------------------------------------------------------------


def stage(settings, ledger, balances=(150, 145), tool_out='{"results": [1]}', *, plan_file=True):
    """Plan one call, write its inbox file and manifest; return (call, manifest_path)."""
    (call,) = plan(settings, ledger, [entry()])
    if plan_file:
        write_plan([call], settings.vidiq_plan_path, now=NOW, budget=30)
    target = Path(call.target_file)
    target.parent.mkdir(parents=True)
    target.write_text(tool_out, encoding="utf-8")
    manifest = target.parent / "manifest.json"
    row = {
        "key": call.key,
        "tool": call.tool,
        "file": call.target_file,
        "balance_before": balances[0],
        "balance_after": balances[1],
    }
    manifest.write_text(json.dumps([row]), encoding="utf-8")
    return call, manifest


def test_ingest_writes_bronze_with_tool_param_and_ledger(settings, ledger):
    call, _ = stage(settings, ledger)
    result = ingest_vidiq(settings, ledger, NOW)
    assert (result.files_written, result.units_used, result.skipped) == (1, 5, [])
    path = bronze_path(
        settings.bronze_dir,
        "vidiq",
        call.tool,
        {"tool": call.tool, "args": call.args},
        NOW.date(),
    )
    envelope = json.loads(path.read_text(encoding="utf-8"))
    assert envelope["params"] == {"tool": call.tool, "args": call.args}
    assert envelope["params"]["tool"] == "vidiq_outliers"
    assert "key" not in envelope["params"]
    assert envelope["payload"] == {"results": [1]}
    assert ledger.vidiq_credits_in_cycle(NOW) == 5
    assert ledger.vidiq_called_since(call.key, NOW - timedelta(days=1))


def test_ingest_keeps_non_json_as_string(settings, ledger):
    stage(settings, ledger, tool_out="plain text, not json")
    ingest_vidiq(settings, ledger, NOW)
    (path,) = (settings.bronze_dir / "vidiq").glob("*/*.json")
    assert json.loads(path.read_text(encoding="utf-8"))["payload"] == "plain text, not json"


def test_ingest_is_idempotent(settings, ledger):
    stage(settings, ledger)
    ingest_vidiq(settings, ledger, NOW)
    again = ingest_vidiq(settings, ledger, NOW)
    assert (again.files_written, again.units_used, again.skipped) == (0, 0, [])
    assert ledger.vidiq_credits_in_cycle(NOW) == 5


def test_ingest_rejects_unplanned_call(settings, ledger):
    _, manifest = stage(settings, ledger)
    row = json.loads(manifest.read_text(encoding="utf-8"))
    row[0]["key"] = "f" * 64
    manifest.write_text(json.dumps(row), encoding="utf-8")
    result = ingest_vidiq(settings, ledger, NOW)
    assert result.files_written == 0
    assert result.skipped == [f"unplanned:{'f' * 64}"]
    assert ledger.vidiq_credits_in_cycle(NOW) == 0
    assert not (settings.bronze_dir / "vidiq").exists()


def test_ingest_without_plan_rejects_all(settings, ledger):
    stage(settings, ledger, plan_file=False)
    result = ingest_vidiq(settings, ledger, NOW)
    assert result.skipped == ["no_plan"]
    assert result.files_written == 0


def test_ingest_records_balance_delta_and_flags_mismatch(settings, ledger):
    call, _ = stage(settings, ledger, balances=(150, 143))
    result = ingest_vidiq(settings, ledger, NOW)
    assert result.files_written == 1
    assert result.units_used == 7
    assert result.skipped == [f"credit_mismatch:{call.key}"]
    assert ledger.vidiq_credits_in_cycle(NOW) == 7


def test_ingest_falls_back_to_plan_cost_without_balances(settings, ledger):
    _, manifest = stage(settings, ledger)
    row = json.loads(manifest.read_text(encoding="utf-8"))
    row[0]["balance_before"] = row[0]["balance_after"] = None
    manifest.write_text(json.dumps(row), encoding="utf-8")
    assert ingest_vidiq(settings, ledger, NOW).units_used == 5


def test_ingest_rejects_file_outside_inbox(settings, ledger, tmp_path):
    _, manifest = stage(settings, ledger)
    outside = tmp_path / "outside.txt"
    outside.write_text("{}", encoding="utf-8")
    row = json.loads(manifest.read_text(encoding="utf-8"))
    row[0]["file"] = str(outside)
    manifest.write_text(json.dumps(row), encoding="utf-8")
    result = ingest_vidiq(settings, ledger, NOW)
    assert result.files_written == 0
    assert result.skipped[0].startswith("missing_file:")


def test_ingest_empty_inbox_is_noop(settings, ledger):
    result = ingest_vidiq(settings, ledger, NOW)
    assert (result.files_written, result.units_used, result.skipped) == (0, 0, [])
