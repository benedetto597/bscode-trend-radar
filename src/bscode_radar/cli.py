"""Typer CLI: wires purge -> ingest -> transform (-> export + report weekly)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated

import httpx
import typer

from bscode_radar.expiry import expire_ideas, undo_expiry
from bscode_radar.export import export_ideas
from bscode_radar.ledger import Ledger
from bscode_radar.purge import purge
from bscode_radar.report import render_report
from bscode_radar.results import MAX_POINTS, load_adjustments
from bscode_radar.runlock import RunLocked, acquire, release
from bscode_radar.seeds import load_seeds
from bscode_radar.settings import Settings, configure_logging, load_settings
from bscode_radar.sources import IngestResult
from bscode_radar.sources.github import GitHubClient, ingest_github
from bscode_radar.sources.vidiq import (
    ingest_vidiq,
    load_mix,
    plan_blocker,
    plan_week,
    write_plan,
)
from bscode_radar.sources.youtube import YouTubeClient, ingest_youtube
from bscode_radar.topic_filter import load_filters
from bscode_radar.warehouse import run_dbt

log = logging.getLogger(__name__)

app = typer.Typer(help="BSCode trend radar.", no_args_is_help=True, add_completion=False)
vidiq_app = typer.Typer(help="Weekly vidIQ batch.", no_args_is_help=True, add_completion=False)
app.add_typer(vidiq_app, name="vidiq")


class Source(StrEnum):
    youtube = "youtube"
    github = "github"
    vidiq = "vidiq"
    all = "all"


def _now() -> datetime:
    return datetime.now(UTC)


def _fail(step: str, exc: Exception) -> None:
    """Log only the exception class (messages/URLs could carry secrets)."""
    log.error("%s failed: %s", step, type(exc).__name__)
    typer.echo(f"{step}: FAILED ({type(exc).__name__})")


def _summary(name: str, result: IngestResult) -> None:
    skipped = ",".join(result.skipped) if result.skipped else "none"
    typer.echo(
        f"{name}: {result.files_written} files, {result.units_used} units, skipped: {skipped}"
    )


def _purge(settings: Settings, now: datetime) -> bool:
    try:
        res = purge(settings, now)
    except Exception as exc:
        _fail("purge", exc)
        return False
    typer.echo(
        f"purge: {res.bronze_files} bronze files, {res.reports} reports, "
        f"{res.ideas_scrubbed} ideas scrubbed"
    )
    return True


def _expire(settings: Settings, now: datetime) -> bool:
    enabled = settings.expiry_flag_path.exists()
    try:
        res = expire_ideas(settings.contract_db, now, apply=enabled)
    except Exception as exc:
        _fail("expire", exc)
        return False
    if enabled:
        typer.echo(f"expire: {res.expired} ideas expired")
    else:
        typer.echo(
            f"expire: off ({res.eligible} ideas would expire; enable with: radar expire --apply)"
        )
    return True


def _ingest(settings: Settings, source: Source, now: datetime) -> bool:
    """Run the selected connectors; return False if any raised an unhandled error."""
    ok = True
    if source is Source.vidiq:
        return _ingest_vidiq(settings, now)
    seeds = load_seeds()
    ledger = Ledger(settings.ledger_path)
    with httpx.Client(timeout=30) as http:
        if source in (Source.youtube, Source.all):
            if not settings.youtube_api_key:
                log.warning("YOUTUBE_API_KEY not set; skipping YouTube")
                typer.echo("youtube: skipped (no API key)")
            else:
                try:
                    client = YouTubeClient(
                        settings.youtube_api_key, ledger, settings.youtube_daily_unit_cap, http
                    )
                    _summary("youtube", ingest_youtube(settings, client, seeds, now))
                except Exception as exc:
                    _fail("youtube", exc)
                    ok = False
        if source in (Source.github, Source.all):
            try:
                client = GitHubClient(settings.github_token, http)
                _summary("github", ingest_github(settings, client, seeds, now))
            except Exception as exc:
                _fail("github", exc)
                ok = False
    return ok


def _ingest_vidiq(settings: Settings, now: datetime) -> bool:
    try:
        _summary("vidiq", ingest_vidiq(settings, Ledger(settings.ledger_path), now))
    except Exception as exc:
        _fail("vidiq", exc)
        return False
    return True


def _transform(settings: Settings) -> bool:
    try:
        run_dbt(settings, ["build"])
    except Exception as exc:
        _fail("transform", exc)
        return False
    typer.echo("transform: ok")
    return True


def _export(settings: Settings, now: datetime) -> bool:
    try:
        adj = load_adjustments(settings.studio_db, settings.contract_db, now)
        filters = load_filters()
        res = export_ideas(
            settings.warehouse_path,
            settings.contract_db,
            now,
            adjustments=adj,
            filters=filters,
        )
    except Exception as exc:
        _fail("export-ideas", exc)
        return False
    typer.echo(
        f"export-ideas: {res.inserted} inserted, {res.updated} updated, "
        f"{res.suppressed} suppressed, {res.repeated} repeated, {res.filtered} filtered, "
        f"{res.locked} locked, {res.removed_stale} removed"
    )
    note = f" (small sample, max ±{int(MAX_POINTS)} points)" if adj.small_sample else ""
    typer.echo(f"results: {adj.shorts} published Shorts, {len(adj.points)} groups adjusted{note}")
    return True


def _report(settings: Settings, now: datetime) -> bool:
    try:
        md, html = render_report(settings, Ledger(settings.ledger_path), now)
    except Exception as exc:
        _fail("report", exc)
        return False
    typer.echo(f"report: {md} {html}")
    return True


def _exit(ok: bool) -> None:
    if not ok:
        raise typer.Exit(1)


# Commands that write bronze, the warehouse, the contract DB or the vidIQ inbox.
LOCKED_COMMANDS = frozenset(
    {"ingest", "transform", "export-ideas", "report", "purge", "expire", "run", "vidiq"}
)


@app.callback()
def main(ctx: typer.Context) -> None:
    settings = load_settings()
    configure_logging(settings.logs_dir)
    ctx.obj = settings
    command = ctx.invoked_subcommand or ""
    if command in LOCKED_COMMANDS:
        try:
            acquire(settings.lock_path, command)
        except RunLocked as exc:
            log.warning("%s", exc)
            typer.echo(str(exc))
            raise typer.Exit(1) from None
        ctx.call_on_close(lambda: release(settings.lock_path))


@app.command()
def ingest(
    ctx: typer.Context,
    source: Annotated[
        Source, typer.Option("--source", help="youtube, github, vidiq or all (all excludes vidiq)")
    ] = Source.all,
) -> None:
    """Fetch raw data into bronze."""
    _exit(_ingest(ctx.obj, source, _now()))


@app.command()
def transform(ctx: typer.Context) -> None:
    """Run dbt build."""
    _exit(_transform(ctx.obj))


@app.command("export-ideas")
def export_ideas_cmd(ctx: typer.Context) -> None:
    """Write this week's ideas to the shared contract DB."""
    _exit(_export(ctx.obj, _now()))


@app.command("report")
def report_cmd(ctx: typer.Context) -> None:
    """Render the weekly report."""
    _exit(_report(ctx.obj, _now()))


@app.command("purge")
def purge_cmd(ctx: typer.Context) -> None:
    """Apply the 30-day retention policy."""
    _exit(_purge(ctx.obj, _now()))


@app.command("expire")
def expire_cmd(
    ctx: typer.Context,
    apply: Annotated[
        bool,
        typer.Option("--apply", help="Expire eligible ideas and enable automatic expiry"),
    ] = False,
    undo: Annotated[
        bool,
        typer.Option("--undo", help="Restore expired ideas back to new"),
    ] = False,
    off: Annotated[
        bool,
        typer.Option("--off", help="Disable automatic expiry during radar run"),
    ] = False,
    ids: Annotated[
        list[str] | None,
        typer.Option("--id", help="Idea ID to restore (repeatable, requires --undo)"),
    ] = None,
) -> None:
    """Dry-run, apply, undo, or disable 30-day expiry of untouched ideas."""
    if sum((apply, undo, off)) > 1:
        typer.echo("expire: --apply, --undo, and --off are mutually exclusive")
        raise typer.Exit(1)
    if ids and not undo:
        typer.echo("expire: --id requires --undo")
        raise typer.Exit(1)

    settings: Settings = ctx.obj
    if off:
        try:
            settings.expiry_flag_path.unlink(missing_ok=True)
        except Exception as exc:
            _fail("expire", exc)
            raise typer.Exit(1) from None
        typer.echo("expire: automatic expiry off")
        return

    if undo:
        try:
            restored = undo_expiry(settings.contract_db, _now(), ids or None)
        except Exception as exc:
            _fail("expire", exc)
            raise typer.Exit(1) from None
        typer.echo(f"expire: {restored} ideas restored")
        return

    try:
        res = expire_ideas(settings.contract_db, _now(), apply=apply)
        if apply:
            settings.expiry_flag_path.parent.mkdir(parents=True, exist_ok=True)
            settings.expiry_flag_path.touch()
    except Exception as exc:
        _fail("expire", exc)
        raise typer.Exit(1) from None

    if apply:
        typer.echo(f"expire: {res.expired} ideas expired")
    else:
        typer.echo(f"expire: {res.eligible} ideas would expire (dry run)")
    for (line, language), count in sorted(res.by_bucket.items()):
        typer.echo(f"  {line}/{language}: {count}")


@vidiq_app.command("plan")
def vidiq_plan(ctx: typer.Context) -> None:
    """Write this week's vidIQ call plan (executed by the scheduled Claude task)."""
    settings: Settings = ctx.obj
    now = _now()
    try:
        ledger = Ledger(settings.ledger_path)
        blocker = plan_blocker(ledger, now, settings.vidiq_inbox_dir, settings.vidiq_plan_path)
        if blocker is not None:
            typer.echo(f"plan: {blocker}")
            typer.echo("no new plan: one plan per ISO week and none may be pending")
            if blocker.name == "manifest.json":
                typer.echo(
                    f"{blocker.parent.name}: manifest is unreadable or has entries that were never "
                    "booked, so the credit cap can't be trusted. Fix it (or book the spend by "
                    "hand and list its keys in ingested.json), then run `radar vidiq ingest`."
                )
            elif not (blocker.parent / "manifest.json").is_file():
                typer.echo(
                    f"If that plan was abandoned (the task never ran), delete {blocker} and re-run."
                )
            return
        used = ledger.vidiq_credits_in_cycle(now, settings.vidiq_cycle_reset_day)
        budget = max(0, min(settings.vidiq_weekly_target, settings.vidiq_cycle_credit_cap - used))
        calls = plan_week(
            load_mix(),
            ledger,
            now,
            settings.vidiq_cycle_credit_cap,
            settings.vidiq_weekly_target,
            settings.vidiq_cycle_reset_day,
            inbox_dir=settings.vidiq_inbox_dir,
        )
        plan_kwargs = {"now": now, "budget": budget, "reset_day": settings.vidiq_cycle_reset_day}
        write_plan(calls, settings.vidiq_plan_path, **plan_kwargs)
        if calls:  # retained history: pending/executed state is judged per date dir
            day = settings.vidiq_inbox_dir / now.date().isoformat()
            write_plan(calls, day / "plan.json", **plan_kwargs)
            typer.echo(f"plan: {day / 'plan.json'}")
        else:
            typer.echo(f"plan: {settings.vidiq_plan_path}")
    except Exception as exc:
        _fail("vidiq plan", exc)
        raise typer.Exit(1) from None
    typer.echo(f"{len(calls)} calls, {sum(c.cost for c in calls)} credits (budget {budget})")


@vidiq_app.command("ingest")
def vidiq_ingest(ctx: typer.Context) -> None:
    """Ingest responses fetched by the scheduled Claude task."""
    _exit(_ingest_vidiq(ctx.obj, _now()))


@app.command()
def quota(ctx: typer.Context) -> None:
    """Show YouTube units used today and vidIQ credits used this cycle."""
    settings: Settings = ctx.obj
    now = _now()
    ledger = Ledger(settings.ledger_path)
    typer.echo(
        f"YouTube: {ledger.youtube_units_on(now)}/{settings.youtube_daily_unit_cap} units today"
    )
    used = ledger.vidiq_credits_in_cycle(now, settings.vidiq_cycle_reset_day)
    typer.echo(f"vidIQ: {used}/{settings.vidiq_cycle_credit_cap} credits this cycle")


@app.command()
def run(
    ctx: typer.Context,
    weekly: Annotated[bool, typer.Option("--weekly", help="Also export ideas and report")] = False,
) -> None:
    """purge -> expire -> ingest -> transform (+ export-ideas and report with --weekly)."""
    settings: Settings = ctx.obj
    now = _now()
    ok = _purge(settings, now)
    ok = _expire(settings, now) and ok
    ok = _ingest(settings, Source.all, now) and ok
    if weekly:
        ok = _ingest_vidiq(settings, now) and ok
    if not _transform(settings):
        raise typer.Exit(1)
    if weekly:
        if not _export(settings, now):
            raise typer.Exit(1)
        ok = _report(settings, now) and ok
    _exit(ok)
