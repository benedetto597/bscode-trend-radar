"""Weekly report: top ideas per content line plus budgets and data freshness (MD + HTML)."""

import base64
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from functools import cache
from importlib.resources import files
from pathlib import Path

import duckdb
from jinja2 import Environment, PackageLoader

from bscode_radar.contract import connect_contract
from bscode_radar.export import iso_week
from bscode_radar.ledger import Ledger
from bscode_radar.results import load_adjustments
from bscode_radar.settings import Settings

LINES: tuple[tuple[str, str], ...] = (
    ("educacion", "Educación"),
    ("lyrics", "Lyrics"),
    ("productos", "Productos"),
    ("repos", "Repos"),
)
SOURCES: tuple[str, ...] = ("youtube", "github", "vidiq", "manual")
TOP_N = 10
COMPONENTS = ("velocity", "outlier", "fit", "competition", "freshness")


@dataclass
class IdeaView:
    title: str
    language: str
    platform: str
    status: str
    score: float
    components: list[tuple[str, float]]
    links: list[str]
    metrics: list[str]
    metric_pairs: list[tuple[str, str]]


def _env(autoescape: bool) -> Environment:
    return Environment(
        loader=PackageLoader("bscode_radar", "templates"),
        autoescape=autoescape,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


def _to_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        return value
    else:
        try:
            dt = datetime.fromisoformat(str(value))
        except ValueError:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC)
    return dt.date()


def _fmt_value(value) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, float):
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    return f"{value:,}" if isinstance(value, int) else str(value)


_FONT_REF = 'url("fonts/instrument-sans-latin.woff2")'


@cache
def _kit_css() -> str:
    """Shared demo-kit CSS with its font inlined, so the report stays one self-contained file."""
    kit = files("bscode_radar") / "templates" / "kit"
    font = base64.b64encode((kit / "fonts" / "instrument-sans-latin.woff2").read_bytes()).decode()
    css = (kit / "demo-kit.css").read_text(encoding="utf-8")
    return css.replace(_FONT_REF, f"url(data:font/woff2;base64,{font})")


def _view(row) -> IdeaView:
    try:
        evidence = json.loads(row["evidence"] or "[]")
    except json.JSONDecodeError:
        evidence = []
    components: list[tuple[str, float]] = []
    links: list[str] = []
    metrics: list[str] = []
    metric_pairs: list[tuple[str, str]] = []
    for el in evidence:
        kind = el.get("type")
        if kind == "score":
            comps = el.get("components") or {}
            components = [(k, float(comps[k])) for k in COMPONENTS if k in comps]
        elif kind == "url" and el.get("url"):
            links.append(el["url"])
        elif kind == "metric":
            metrics.append(f"{el.get('name')}: {_fmt_value(el.get('value'))}")
            metric_pairs.append((str(el.get("name")), _fmt_value(el.get("value"))))
    return IdeaView(
        title=row["title_hint"] or "",
        language=(row["language"] or "").upper(),
        platform=row["platform"] or "",
        status=row["status"] or "",
        score=float(row["score"] or 0.0),
        components=components,
        links=links,
        metrics=metrics,
        metric_pairs=metric_pairs,
    )


ITEMS_TABLE = "silver.items"


def _week_ideas(settings: Settings, week: str) -> dict[str, list[IdeaView]]:
    conn = connect_contract(settings.contract_db)
    try:
        rows = conn.execute(
            "SELECT created_at, platform, content_line, language, title_hint, evidence, score,"
            " status FROM ideas ORDER BY score DESC, id"
        ).fetchall()
    finally:
        conn.close()
    by_line: dict[str, list[IdeaView]] = {key: [] for key, _ in LINES}
    for row in rows:
        created = _to_date(row["created_at"])
        if created is None or iso_week(created) != week or row["content_line"] not in by_line:
            continue
        if len(by_line[row["content_line"]]) < TOP_N:
            by_line[row["content_line"]].append(_view(row))
    return by_line


def _last_data(settings: Settings, week: str) -> tuple[dict[str, str] | None, list[str]]:
    """Latest observed_at per source (None when no data) and sources silent this week."""
    last: dict[str, str] = {}
    observed: dict[str, date | None] = {}
    if settings.warehouse_path.exists():
        try:
            con = duckdb.connect(str(settings.warehouse_path), read_only=True)
            try:
                rows = con.execute(
                    f"SELECT source, max(observed_at) FROM {ITEMS_TABLE}"
                    " GROUP BY source ORDER BY source"
                ).fetchall()
            finally:
                con.close()
            last = {str(s): str(m) for s, m in rows if m is not None}
            observed = {str(s): _to_date(m) for s, m in rows}
        except duckdb.Error:
            last, observed = {}, {}
    silent = [s for s in SOURCES if observed.get(s) is None or iso_week(observed[s]) != week]
    return (last or None), silent


def render_report(
    settings: Settings,
    ledger: Ledger,
    now: datetime,
    *,
    demo_banner: dict[str, str] | None = None,
) -> tuple[Path, Path]:
    now = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    week = iso_week(now.date())
    last_data, silent = _last_data(settings, week)
    ideas = _week_ideas(settings, week)
    adjustments = load_adjustments(settings.studio_db, settings.contract_db, now)
    context = {
        "week": week,
        "generated_at": now.isoformat(timespec="seconds"),
        "lines": [(title, ideas[key]) for key, title in LINES],
        "vidiq_used": ledger.vidiq_credits_in_cycle(now, settings.vidiq_cycle_reset_day),
        "vidiq_cap": settings.vidiq_cycle_credit_cap,
        "yt_units": ledger.youtube_units_on(now),
        "yt_cap": settings.youtube_daily_unit_cap,
        "last_data": last_data,
        "silent_sources": silent,
        "adjustments": adjustments,
        "demo_banner": demo_banner,
        "kit_css": _kit_css(),
    }
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    md_path = settings.reports_dir / f"{week}.md"
    html_path = settings.reports_dir / f"{week}.html"
    md_path.write_text(_env(False).get_template("report.md.j2").render(**context), encoding="utf-8")
    html_path.write_text(
        _env(True).get_template("report.html.j2").render(**context), encoding="utf-8"
    )
    return md_path, html_path
