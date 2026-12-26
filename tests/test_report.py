import json
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

from bscode_radar.contract import connect_contract
from bscode_radar.ledger import Ledger
from bscode_radar.report import _fmt_value, render_report
from bscode_radar.settings import Settings

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)  # 2026-W48


@pytest.fixture
def settings(tmp_path):
    return Settings(bscode_data_dir=tmp_path / "data", radar_data_dir=tmp_path / "data" / "radar")


@pytest.fixture
def ledger(settings):
    return Ledger(settings.ledger_path)


def add_idea(settings, n, line, lang, title, score, created="2026-11-24T08:00:00+00:00"):
    evidence = [
        {"type": "url", "platform": "youtube", "url": f"https://example.com/watch/{n}"},
        {
            "type": "metric",
            "platform": "youtube",
            "name": "views",
            "value": 1234.0,
            "observed_at": created,
        },
        {
            "type": "score",
            "components": {
                "velocity": 0.5,
                "outlier": 0.4,
                "fit": 0.3,
                "competition": 0.2,
                "freshness": 0.1,
            },
        },
    ]
    conn = connect_contract(settings.contract_db)
    conn.execute(
        "INSERT INTO ideas (id, created_at, platform, content_line, language, title_hint,"
        " keywords, evidence, score, status) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [f"id{n}", created, "youtube", line, lang, title, "[]", json.dumps(evidence), score, "new"],
    )
    conn.commit()
    conn.close()


def make_items(path: Path, rows: list[tuple[str, str]]):
    con = duckdb.connect(str(path))
    con.execute("CREATE SCHEMA silver")
    con.execute("CREATE TABLE silver.items (source VARCHAR, observed_at TIMESTAMP)")
    for source, at in rows:
        con.execute("INSERT INTO silver.items VALUES (?, ?)", [source, at])
    con.close()


def test_report_sections(settings, ledger):
    for n in range(12):
        add_idea(settings, n, "educacion", "es" if n % 2 else "en", f"Idea {n}", 90 - n)
    add_idea(settings, 100, "repos", "en", "Old week idea", 99, created="2026-11-10T08:00:00+00:00")
    md_path, html_path = render_report(settings, ledger, NOW)
    assert md_path == settings.reports_dir / "2026-W48.md"
    assert html_path == settings.reports_dir / "2026-W48.html"
    md = md_path.read_text(encoding="utf-8")
    for heading in ("## Educación", "## Lyrics", "## Productos", "## Repos"):
        assert heading in md
    assert md.count("Sin ideas esta semana") == 3
    assert "Idea 0" in md and "Idea 9" in md and "Idea 10" not in md
    assert "Old week idea" not in md
    assert md.count("Evidencia: <https://example.com/watch/") == 10
    assert "[ES]" in md and "[EN]" in md
    assert "velocity 0.50" in md and "views: 1,234" in md
    html = html_path.read_text(encoding="utf-8")
    assert 'href="https://example.com/watch/0" rel="noopener noreferrer"' in html
    assert "http" not in html.replace("https://example.com/watch/", "")


def test_report_shows_budgets(settings, ledger):
    ledger.record_vidiq("k1", "outliers", 30, 100, 70, NOW)
    ledger.record_youtube("search.list", 100, NOW)
    md = render_report(settings, ledger, NOW)[0].read_text(encoding="utf-8")
    assert "vidIQ: 30/130" in md
    assert "YouTube: 100/5000 units today" in md


def test_html_escapes_titles(settings, ledger):
    add_idea(settings, 1, "lyrics", "en", "<script>alert(1)</script>", 50)
    md_path, html_path = render_report(settings, ledger, NOW)
    html = html_path.read_text(encoding="utf-8")
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)</script>" in md_path.read_text(encoding="utf-8")


def test_missing_warehouse_prints_no_data(settings, ledger):
    md = render_report(settings, ledger, NOW)[0].read_text(encoding="utf-8")
    assert "no data" in md
    assert "Sources with no data this week: youtube, github, vidiq, manual" in md


def test_last_data_and_silent_sources(settings, ledger):
    settings.radar_data_dir.mkdir(parents=True, exist_ok=True)
    make_items(
        settings.warehouse_path,
        [
            ("youtube", "2026-11-25 10:00:00"),
            ("youtube", "2026-11-26 06:00:00"),
            ("github", "2026-11-10 06:00:00"),
        ],
    )
    md = render_report(settings, ledger, NOW)[0].read_text(encoding="utf-8")
    assert "- youtube: 2026-11-26 06:00:00" in md
    assert "- github: 2026-11-10 06:00:00" in md
    assert "Sources with no data this week: github, vidiq, manual" in md


def test_rerun_overwrites_and_creates_dir(settings, ledger):
    first = render_report(settings, ledger, NOW)
    add_idea(settings, 1, "repos", "en", "Fresh idea", 70)
    second = render_report(settings, ledger, NOW)
    assert first == second
    assert "Fresh idea" in second[0].read_text(encoding="utf-8")


def test_fmt_value_rounds_floats():
    assert _fmt_value(12.916666666666666) == "12.92"
    assert _fmt_value(3020.8333333333335) == "3,020.83"
    assert _fmt_value(0.5) == "0.5"
    assert _fmt_value(1234.0) == "1,234"
    assert _fmt_value(310000) == "310,000"
    assert _fmt_value("n/a") == "n/a"


def test_html_inlines_kit(settings, ledger):
    add_idea(settings, 1, "educacion", "es", "Idea", 77.2)
    html = render_report(settings, ledger, NOW)[1].read_text(encoding="utf-8")
    assert "data:font/woff2;base64," in html
    assert 'class="dk-plate"' in html
    assert "fonts/instrument-sans-latin.woff2" not in html
    assert "fonts.googleapis" not in html


def test_html_shows_score_meters(settings, ledger):
    add_idea(settings, 1, "educacion", "es", "Idea", 77.2)
    html = render_report(settings, ledger, NOW)[1].read_text(encoding="utf-8")
    assert 'style="--v:0.50"' in html  # velocity component as a meter
    assert 'style="--v:0.772"' in html  # score / 100 as the main bar
    assert "<details" in html


def test_report_results_footer_visibility(settings, ledger, monkeypatch):
    from bscode_radar import report as report_mod
    from bscode_radar.results import Adjustments

    md_path, html_path = render_report(settings, ledger, NOW)
    assert "Ajuste por resultados publicados" not in md_path.read_text(encoding="utf-8")
    assert "Ajuste por resultados publicados" not in html_path.read_text(encoding="utf-8")

    monkeypatch.setattr(report_mod, "load_adjustments", lambda *a: Adjustments(shorts=20))
    md_path, html_path = render_report(settings, ledger, NOW)
    expected = "Ajuste por resultados publicados: 20 Shorts, máximo ±5 puntos."
    assert expected in md_path.read_text(encoding="utf-8")
    assert f'<p class="dk-wrap">{expected}</p>' in html_path.read_text(encoding="utf-8")
