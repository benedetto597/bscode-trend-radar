"""vidIQ weekly batch: plan calls within the credit budget, then ingest the fetched responses.

vidIQ is only reachable as an MCP connector from Claude Code, so Python never calls it. `plan_week`
writes a plan; a scheduled Claude task executes exactly that plan and drops raw responses plus a
manifest into the inbox; `ingest_vidiq` validates them against the plan, books the credits in the
ledger and lands the responses in bronze.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

from bscode_radar.bronze import write_bronze
from bscode_radar.ledger import Ledger, cycle_start
from bscode_radar.settings import REPO_ROOT, Settings
from bscode_radar.sources import IngestResult

log = logging.getLogger(__name__)

DEFAULT_COST = 5


@dataclass(frozen=True)
class MixEntry:
    tool: str
    ttl_days: int
    args: dict = field(default_factory=dict)
    rotate: dict[str, list] = field(default_factory=dict)
    cost: int = DEFAULT_COST

    def candidates(self) -> list[dict]:
        """Concrete arg dicts; rotate lists advance together (index i sets every rotated arg)."""
        if not self.rotate:
            return [dict(self.args)]
        size = {len(values) for values in self.rotate.values()}
        if len(size) != 1:
            raise ValueError(f"{self.tool}: rotate lists must have equal length")
        return [
            {**self.args, **{name: values[i] for name, values in self.rotate.items()}}
            for i in range(size.pop())
        ]


@dataclass(frozen=True)
class PlannedCall:
    tool: str
    args: dict
    key: str
    cost: int
    ttl_days: int
    target_file: str


def load_mix(path: Path = Path("config/vidiq_mix.yaml")) -> list[MixEntry]:
    path = Path(path)
    if not path.is_absolute():
        path = REPO_ROOT / path
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return [
        MixEntry(
            tool=item["tool"],
            ttl_days=int(item["ttl_days"]),
            args=dict(item.get("args") or {}),
            rotate={k: list(v) for k, v in (item.get("rotate") or {}).items()},
            cost=int(item.get("cost", DEFAULT_COST)),
        )
        for item in data.get("calls", [])
    ]


def call_key(tool: str, args: dict) -> str:
    raw = json.dumps({"tool": tool, "args": args}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def plan_week(
    mix: list[MixEntry],
    ledger: Ledger,
    now: datetime,
    cycle_cap: int = 130,
    weekly_target: int = 30,
    reset_day: int = 14,
    *,
    inbox_dir: Path,
) -> list[PlannedCall]:
    used = ledger.vidiq_credits_in_cycle(now, reset_day)
    budget = min(weekly_target, cycle_cap - used)
    day_dir = Path(inbox_dir) / now.astimezone(UTC).date().isoformat()
    calls: list[PlannedCall] = []
    for entry in mix:
        if budget < entry.cost:
            break
        since = now - timedelta(days=entry.ttl_days)
        # Never-called values first (list order), then the one used longest ago: with a weekly
        # run and a one-week ttl, list order alone would pick the first value forever.
        for args in sorted(
            entry.candidates(),
            key=lambda a: ledger.vidiq_last_call(call_key(entry.tool, a)) or "",
        ):
            key = call_key(entry.tool, args)
            if ledger.vidiq_called_since(key, since) or any(c.key == key for c in calls):
                continue
            target = (day_dir / f"{entry.tool}-{key[:16]}.txt").resolve()
            calls.append(
                PlannedCall(entry.tool, args, key, entry.cost, entry.ttl_days, str(target))
            )
            budget -= entry.cost
            break
    return calls


def write_plan(
    calls: list[PlannedCall],
    path: Path,
    *,
    now: datetime,
    budget: int,
    reset_day: int = 14,
) -> None:
    plan = {
        "created_at": now.astimezone(UTC).isoformat(),
        "cycle_start": cycle_start(now, reset_day).isoformat(),
        "budget": budget,
        "calls": [asdict(c) for c in calls],
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")


def read_plan(path: Path) -> list[PlannedCall]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [PlannedCall(**c) for c in data["calls"]]


def week_start(now: datetime) -> datetime:
    """Monday 00:00 UTC of the ISO week containing `now`."""
    moment = now.astimezone(UTC)
    monday = moment.date() - timedelta(days=moment.weekday())
    return datetime(monday.year, monday.month, monday.day, tzinfo=UTC)


def plan_blocker(ledger: Ledger, now: datetime, inbox_dir: Path, latest: Path) -> Path | None:
    """Path of the plan that makes a new one forbidden, or None when planning is allowed.

    At most one plan per ISO week: refuse while a retained plan has no manifest yet (pending,
    unexecuted) or while the ledger already holds vidIQ usage this ISO week.
    """
    inbox = Path(inbox_dir)
    for plan_file in sorted(inbox.glob("*/plan.json")) if inbox.is_dir() else []:
        if not (plan_file.parent / "manifest.json").is_file():
            return plan_file
    for manifest in sorted(inbox.glob("*/manifest.json")) if inbox.is_dir() else []:
        # Spend may be unbooked (or unknowable): the ledger alone can't enforce the cap.
        if _manifest_unresolved(manifest):
            return manifest
    if ledger.vidiq_used_since(week_start(now)):
        retained = sorted(inbox.glob("*/plan.json")) if inbox.is_dir() else []
        return retained[-1] if retained else Path(latest)
    return None


def _read_manifest(path: Path) -> list[dict]:
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise ValueError("manifest must be a list of objects")
    return entries


_STATUSES = (None, "started", "done")


def _entry_problem(entry: dict) -> str | None:
    """Field-level check of a manifest entry written by the scheduled task."""
    for name in ("key", "tool", "file"):
        value = entry.get(name)
        if not isinstance(value, str) or not value.strip():
            return f"missing {name}"
    if entry.get("status") not in _STATUSES:
        return "bad status"
    for name in ("balance_before", "balance_after"):
        value = entry.get(name)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            return f"{name} is not an integer"
        if isinstance(value, int) and value < 0:
            return f"{name} is negative"
    return None


def _manifest_unresolved(manifest: Path) -> bool:
    """True when the manifest is unreadable or lists entries missing from ingested.json."""
    try:
        entries = _read_manifest(manifest)
        done = _read_keys(manifest.parent / "ingested.json")
    except (OSError, ValueError, TypeError):
        return True
    return any(e.get("key", "") not in done for e in entries)


def _read_keys(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    return set(json.loads(path.read_text(encoding="utf-8")))


def ingest_vidiq(settings: Settings, ledger: Ledger, now: datetime) -> IngestResult:
    result = IngestResult()
    inbox = settings.vidiq_inbox_dir
    manifests = sorted(inbox.glob("*/manifest.json")) if inbox.is_dir() else []
    for manifest in manifests:
        day_dir = manifest.parent
        plan_file = day_dir / "plan.json"
        if not plan_file.is_file():
            result.skipped.append("no_plan")
            continue
        done_file = day_dir / "ingested.json"
        try:
            planned = {c.key: c for c in read_plan(plan_file)}
            done = _read_keys(done_file)
            entries = _read_manifest(manifest)
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("vidiq: unreadable manifest/plan in %s", day_dir.name)
            result.skipped.append(f"bad_manifest:{day_dir.name}")
            continue
        for entry in entries:
            key = entry.get("key", "")
            if isinstance(key, str) and key in done:
                continue
            bad = _entry_problem(entry)
            if bad is not None:
                # never book or land an entry we cannot trust; it keeps the plan blocked
                log.warning("vidiq: invalid manifest entry in %s (%s)", day_dir.name, bad)
                result.skipped.append(f"bad_entry:{key if isinstance(key, str) and key else '?'}")
                continue
            call = planned.get(key)
            if call is None:
                result.skipped.append(f"unplanned:{key}")
                continue
            raw_path = Path(entry.get("file") or "")
            target = Path(call.target_file)
            started = entry.get("status") == "started"
            before, after = entry.get("balance_before"), entry.get("balance_after")
            problem = None
            if entry.get("tool") != call.tool:
                problem = f"tool_mismatch:{key}"
            elif raw_path.resolve() != target.resolve():
                problem = f"missing_file:{key}"
            has_output = problem is None and target.is_file()
            has_output = has_output and (target.stat().st_size > 0 or not started)
            if problem is None and not has_output and not started:
                problem = f"missing_file:{key}"
            if problem:
                result.skipped.append(problem)
                if started or before is None or after is None:
                    continue
                # The spend is real (both balances known): book it, but land no bronze.
                has_output = False
            if started:
                # Crashed after (maybe) spending: book the planned cost conservatively.
                after = None
                credits = call.cost
                result.skipped.append(f"incomplete:{key}")
            elif before is not None and after is not None:
                credits = max(0, before - after)
            else:
                credits = call.cost
            if credits > call.cost:
                result.skipped.append(f"credit_overrun:{key}")
            elif credits != call.cost:
                result.skipped.append(f"credit_mismatch:{key}")
            if has_output:
                raw = target.read_text(encoding="utf-8")
                try:
                    payload: object = json.loads(raw)
                except ValueError:
                    payload = raw
                write_bronze(
                    settings.bronze_dir,
                    "vidiq",
                    call.tool,
                    {"tool": call.tool, "args": call.args},
                    payload,
                    now,
                )
                result.files_written += 1
            ledger.record_vidiq(key, call.tool, credits, before, after, now)
            done.add(key)
            done_file.write_text(json.dumps(sorted(done)), encoding="utf-8")
            result.units_used += credits
    return result
