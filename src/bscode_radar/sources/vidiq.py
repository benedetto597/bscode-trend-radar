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
from bscode_radar.settings import Settings
from bscode_radar.sources import IngestResult

log = logging.getLogger(__name__)

DEFAULT_COST = 5
_EPOCH = datetime(2000, 1, 1, tzinfo=UTC)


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
        for args in entry.candidates():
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


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def ingest_vidiq(settings: Settings, ledger: Ledger, now: datetime) -> IngestResult:
    result = IngestResult()
    inbox = settings.vidiq_inbox_dir
    manifests = sorted(inbox.glob("*/manifest.json")) if inbox.is_dir() else []
    if not manifests:
        return result
    if not settings.vidiq_plan_path.is_file():
        result.skipped.append("no_plan")
        return result
    planned = {c.key: c for c in read_plan(settings.vidiq_plan_path)}
    for manifest in manifests:
        entries = json.loads(manifest.read_text(encoding="utf-8"))
        for entry in entries:
            key = entry.get("key", "")
            if ledger.vidiq_called_since(key, _EPOCH):
                continue
            call = planned.get(key)
            if call is None:
                result.skipped.append(f"unplanned:{key}")
                continue
            if entry.get("tool") != call.tool:
                result.skipped.append(f"tool_mismatch:{key}")
                continue
            raw_path = Path(entry.get("file", ""))
            if not raw_path.is_file() or not _within(raw_path, inbox):
                result.skipped.append(f"missing_file:{key}")
                continue
            raw = raw_path.read_text(encoding="utf-8")
            try:
                payload: object = json.loads(raw)
            except ValueError:
                payload = raw
            before, after = entry.get("balance_before"), entry.get("balance_after")
            credits = before - after if before is not None and after is not None else call.cost
            if credits != call.cost:
                result.skipped.append(f"credit_mismatch:{key}")
            write_bronze(
                settings.bronze_dir,
                "vidiq",
                call.tool,
                {"tool": call.tool, "args": call.args},
                payload,
                now,
            )
            ledger.record_vidiq(key, call.tool, credits, before, after, now)
            result.files_written += 1
            result.units_used += credits
    return result
