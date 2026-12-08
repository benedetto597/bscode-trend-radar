"""Acceptance tests for the static demo report."""

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from bscode_radar.demo import build_demo

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
REPO = "https://github.com/benedetto597/bscode-trend-radar"


@pytest.fixture(scope="module")
def page(tmp_path_factory) -> str:
    root = tmp_path_factory.mktemp("demo")
    sentinel = root / "real-data"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("BSCODE_DATA_DIR", str(sentinel))
        mp.setenv("RADAR_DATA_DIR", str(sentinel / "radar"))
        mp.delenv("YOUTUBE_API_KEY", raising=False)
        mp.delenv("GITHUB_TOKEN", raising=False)
        path = build_demo(root / "site", now=NOW)
    assert path == root / "site" / "index.html"
    assert not sentinel.exists(), "demo touched the configured data dir"
    return path.read_text(encoding="utf-8")


def test_week_of_now(page):
    year, week, _ = NOW.isocalendar()
    assert f"{year}-W{week:02d}" in page


def test_every_content_line_has_ideas(page):
    for title in ("Educación", "Lyrics", "Productos", "Repos"):
        assert f"<h2>{title}</h2>" in page
    assert "Sin ideas esta semana" not in page
    assert page.count('<article class="idea">') >= 8
    assert '<span class="badge">ES</span>' in page
    assert '<span class="badge">EN</span>' in page


def test_only_fictional_links(page):
    links = re.findall(r'href="([^"]+)"', page)
    external = [u for u in links if not u.startswith(("data:", "#"))]
    assert any(u.startswith("https://example.com/") for u in external)
    assert all(u.startswith(("https://example.com/", REPO)) for u in external), external
    assert REPO in links


def test_banner_icon_and_no_local_paths(page):
    assert "Datos sintéticos" in page
    assert '<link rel="icon" href="data:,">' in page
    assert str(Path.home()) not in page
    assert "AppData" not in page


def test_normal_report_has_no_demo_banner():
    template = Path(__file__).parents[1] / "src" / "bscode_radar" / "templates" / "report.html.j2"
    from jinja2 import Environment

    html = (
        Environment(autoescape=True)
        .from_string(template.read_text(encoding="utf-8"))
        .render(
            week="2026-W50",
            generated_at="x",
            lines=[],
            vidiq_used=0,
            vidiq_cap=1,
            yt_units=0,
            yt_cap=1,
            last_data=None,
            silent_sources=[],
        )
    )
    assert "Datos sintéticos" not in html
