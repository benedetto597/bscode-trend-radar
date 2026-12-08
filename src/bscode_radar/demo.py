"""Build a static demo HTML report by running the real pipeline on synthetic data."""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from bscode_radar.bronze import MANUAL_HEADER, write_bronze
from bscode_radar.contract import connect_contract
from bscode_radar.export import export_ideas
from bscode_radar.ledger import Ledger
from bscode_radar.report import render_report
from bscode_radar.settings import Settings
from bscode_radar.warehouse import run_dbt

REPO_URL = "https://github.com/benedetto597/bscode-trend-radar"
EXAMPLE_BASE = "https://example.com/"
_YT_WATCH_PREFIX = "https://www.youtube.com/watch?v="

DEMO_BANNER: dict[str, str] = {
    "title": "Datos sintéticos",
    "es": (
        "Este reporte de demostración ejecuta el pipeline real (bronze → dbt/DuckDB → SQLite → "
        "HTML) sobre datos ficticios, sin claves de API ni llamadas de red."
    ),
    "en": (
        "Static demo built by running the real pipeline on fictional sample data with no API keys "
        "or network calls."
    ),
    "repo_url": REPO_URL,
}

# Fictional sample tables: invented channel IDs, handles, repositories, and example.com URLs.

_YOUTUBE_CHANNELS: tuple[tuple[str, int], ...] = (
    ("UCdemoEduLab0000000001", 18_000),
    ("UCdemoEduLab0000000002", 42_000),
    ("UCdemoEduLab0000000003", 25_000),
    ("UCdemoEduLab0000000004", 64_000),
    ("UCdemoByteCanvas000001", 31_000),
    ("UCdemoByteCanvas000002", 85_000),
    ("UCdemoByteCanvas000003", 14_000),
    ("UCdemoByteCanvas000004", 50_000),
    ("UCdemoLyricCraft000001", 12_000),
    ("UCdemoLyricCraft000002", 29_000),
    ("UCdemoOpenLab000000001", 22_000),
    ("UCdemoOpenLab000000002", 47_000),
)

_YOUTUBE_VIDEOS: tuple[dict, ...] = (
    # educacion (es)
    {
        "id": "demoVidEduEs01",
        "channel_id": "UCdemoEduLab0000000001",
        "title": "Red neuronal explicada con bloques luminosos",
        "language": "es",
        "tags": ["red neuronal", "python"],
        "days_ago": 2,
        "views": 145_000,
        "likes": 9_400,
        "comments": 310,
    },
    {
        "id": "demoVidEduEs02",
        "channel_id": "UCdemoEduLab0000000002",
        "title": "Visualizando una red neuronal paso a paso",
        "language": "es",
        "tags": ["red neuronal", "algoritmos"],
        "days_ago": 3,
        "views": 98_000,
        "likes": 5_800,
        "comments": 185,
    },
    {
        "id": "demoVidEduEs03",
        "channel_id": "UCdemoEduLab0000000003",
        "title": "Estructura de datos arborea en sesenta segundos",
        "language": "es",
        "tags": ["estructura de datos", "programacion"],
        "days_ago": 1,
        "views": 76_000,
        "likes": 4_200,
        "comments": 140,
    },
    {
        "id": "demoVidEduEs04",
        "channel_id": "UCdemoEduLab0000000004",
        "title": "Comparativa de estructura de datos para mapas",
        "language": "es",
        "tags": ["estructura de datos", "sql"],
        "days_ago": 4,
        "views": 52_000,
        "likes": 2_900,
        "comments": 95,
    },
    # educacion (en)
    {
        "id": "demoVidEduEn01",
        "channel_id": "UCdemoByteCanvas000001",
        "title": "Neural network intuition drawn on a chalkboard",
        "language": "en",
        "tags": ["neural network", "machine learning"],
        "days_ago": 1,
        "views": 210_000,
        "likes": 14_200,
        "comments": 480,
    },
    {
        "id": "demoVidEduEn02",
        "channel_id": "UCdemoByteCanvas000002",
        "title": "Tiny neural network running inside a browser",
        "language": "en",
        "tags": ["neural network", "python"],
        "days_ago": 2,
        "views": 115_000,
        "likes": 7_100,
        "comments": 230,
    },
    {
        "id": "demoVidEduEn03",
        "channel_id": "UCdemoByteCanvas000003",
        "title": "Every spatial data structure compared visually",
        "language": "en",
        "tags": ["data structure", "algorithms"],
        "days_ago": 2,
        "views": 68_000,
        "likes": 4_100,
        "comments": 120,
    },
    {
        "id": "demoVidEduEn04",
        "channel_id": "UCdemoByteCanvas000004",
        "title": "Picking the right data structure under pressure",
        "language": "en",
        "tags": ["data structure", "programming"],
        "days_ago": 3,
        "views": 44_000,
        "likes": 2_300,
        "comments": 82,
    },
    # lyrics (en)
    {
        "id": "demoVidLyrEn01",
        "channel_id": "UCdemoLyricCraft000001",
        "title": "Starlight Loop lyric video in terminal style",
        "language": "en",
        "tags": ["lyric video", "terminal"],
        "days_ago": 1,
        "views": 132_000,
        "likes": 11_500,
        "comments": 390,
    },
    {
        "id": "demoVidLyrEn02",
        "channel_id": "UCdemoLyricCraft000002",
        "title": "Starlight Loop song lyrics with kinetic type",
        "language": "en",
        "tags": ["song lyrics", "karaoke"],
        "days_ago": 2,
        "views": 88_000,
        "likes": 6_700,
        "comments": 215,
    },
    # repos (es)
    {
        "id": "demoVidRepEs01",
        "channel_id": "UCdemoOpenLab000000001",
        "title": "Lumina Notes: alternativa open source para notas locales",
        "language": "es",
        "tags": ["alternativa open source", "self-hosted"],
        "days_ago": 1,
        "views": 118_000,
        "likes": 8_300,
        "comments": 265,
    },
    {
        "id": "demoVidRepEs02",
        "channel_id": "UCdemoOpenLab000000002",
        "title": "Lumina Notes sin suscripcion mensual en servidor casero",
        "language": "es",
        "tags": ["sin suscripcion", "autoalojado"],
        "days_ago": 2,
        "views": 84_000,
        "likes": 5_400,
        "comments": 170,
    },
)

_GITHUB_REPOS: tuple[dict, ...] = (
    {
        "id": 910_001,
        "full_name": "fictional-labs/lumina-notes",
        "html_url": "https://example.com/repos/fictional-labs/lumina-notes",
        "language": "TypeScript",
        "topics": ["self-hosted", "markdown", "notebook"],
        "description": "Local-first self-hosted notebook replacing cloud wikis",
        "stars_prev": 1_120,
        "stars_now": 1_380,
        "created_days_ago": 18,
    },
    {
        "id": 910_002,
        "full_name": "acme-open/pocket-ledger",
        "html_url": "https://example.com/repos/acme-open/pocket-ledger",
        "language": "Python",
        "topics": ["open-source", "finance", "ledger"],
        "description": "Minimal expense tracker with no subscription required",
        "stars_prev": 640,
        "stars_now": 795,
        "created_days_ago": 24,
    },
    {
        "id": 910_003,
        "full_name": "nordic-demo/canvas-vault",
        "html_url": "https://example.com/repos/nordic-demo/canvas-vault",
        "language": "Go",
        "topics": ["free-alternative", "photos", "gallery"],
        "description": "Fast photo gallery and free alternative to cloud drives",
        "stars_prev": 410,
        "stars_now": 490,
        "created_days_ago": 30,
    },
)

_VIDIQ_OUTLIERS: dict[str, tuple[dict, ...]] = {
    "es": (
        {
            "platform": "TikTok",
            "handle": "sintesis_demo",
            "caption": "Estribillo Solar: letra en codigo con terminal retro #terminal #cancion",
            "views": "420K",
            "multiple": "9.5",
            "median": "44K",
            "followers": "19K",
            "days_ago": 1,
            "url": "https://example.com/tiktok/sintesis-demo/estribillo-solar",
        },
        {
            "platform": "Instagram",
            "handle": "coro_binario",
            "caption": "Estribillo Solar en karaoke minimalista retro #sintetizador #karaoke",
            "views": "185K",
            "multiple": "6.2",
            "median": "30K",
            "followers": "28K",
            "days_ago": 2,
            "url": "https://example.com/instagram/coro-binario/estribillo-solar",
        },
        {
            "platform": "TikTok",
            "handle": "taller_postal_demo",
            "caption": (
                "Carta digital interactiva de aniversario con constelaciones "
                "#constelaciones #aniversario"
            ),
            "views": "540K",
            "multiple": "11.4",
            "median": "47K",
            "followers": "32K",
            "days_ago": 1,
            "url": "https://example.com/tiktok/taller-postal-demo/carta-01",
        },
        {
            "platform": "Instagram",
            "handle": "papel_pixel_demo",
            "caption": "Arme una carta digital secreta para cumpleanos #postal #cumpleanos",
            "views": "260K",
            "multiple": "7.8",
            "median": "33K",
            "followers": "21K",
            "days_ago": 2,
            "url": "https://example.com/instagram/papel-pixel-demo/carta-02",
        },
    ),
    "en": (
        {
            "platform": "TikTok",
            "handle": "atelier_fictional",
            "caption": (
                "Interactive digital love letter as a gift website #pixelgarden #valentine"
            ),
            "views": "610K",
            "multiple": "12.1",
            "median": "50K",
            "followers": "26K",
            "days_ago": 1,
            "url": "https://example.com/tiktok/atelier-fictional/love-letter-01",
        },
        {
            "platform": "Instagram",
            "handle": "storybook_mock",
            "caption": "Custom digital love letter built as an anniversary surprise #storybook",
            "views": "230K",
            "multiple": "5.9",
            "median": "39K",
            "followers": "34K",
            "days_ago": 2,
            "url": "https://example.com/instagram/storybook-mock/love-letter-02",
        },
    ),
}

_VIDIQ_KEYWORDS: dict[str, tuple[tuple[str, int, int, str], ...]] = {
    "es": (
        ("red neuronal", 79, 28, "+64.0%"),
        ("carta digital", 74, 22, "+88.5%"),
        ("estribillo solar", 68, 31, "+52.0%"),
    ),
    "en": (
        ("neural network", 84, 41, "+45.2%"),
        ("digital love letter", 76, 19, "+92.4%"),
        ("starlight loop", 80, 35, "+51.0%"),
    ),
}

_MANUAL_ROWS: tuple[dict, ...] = (
    # Cross-platform match for `red neuronal` (educacion, es -> multi)
    {
        "platform": "tiktok",
        "url": "https://example.com/tiktok/taller-ficticio/red-neuronal-01",
        "title": "Mini guia de red neuronal para principiantes",
        "language": "es",
        "views": 310_000,
        "followers": 24_000,
        "notes": "synthetic cross-platform sample",
    },
    # lyrics (es)
    {
        "platform": "instagram",
        "url": "https://example.com/instagram/verso-ficticio/brisa-01",
        "title": "Brisa Orbital letra de cancion en consola verde",
        "language": "es",
        "views": 165_000,
        "followers": 15_000,
        "notes": "synthetic sample",
    },
    {
        "platform": "tiktok",
        "url": "https://example.com/tiktok/verso-ficticio/brisa-02",
        "title": "Brisa Orbital karaoke interactivo estilo editor",
        "language": "es",
        "views": 240_000,
        "followers": 21_000,
        "notes": "synthetic sample",
    },
    # productos (es)
    {
        "platform": "tiktok",
        "url": "https://example.com/tiktok/regalos-ficticios/mapa-aniversario-01",
        "title": "Mapa de aniversario como regalo personalizado interactivo",
        "language": "es",
        "views": 390_000,
        "followers": 18_000,
        "notes": "synthetic sample",
    },
    {
        "platform": "instagram",
        "url": "https://example.com/instagram/regalos-ficticios/mapa-aniversario-02",
        "title": "Mapa de aniversario con sorpresa fotografica en web",
        "language": "es",
        "views": 145_000,
        "followers": 12_000,
        "notes": "synthetic sample",
    },
    # productos (en)
    {
        "platform": "tiktok",
        "url": "https://example.com/tiktok/mock-studio/birthday-countdown-01",
        "title": "Birthday countdown personalized gift built in HTML",
        "language": "en",
        "views": 275_000,
        "followers": 22_000,
        "notes": "synthetic sample",
    },
    {
        "platform": "instagram",
        "url": "https://example.com/instagram/mock-studio/birthday-countdown-02",
        "title": "Birthday countdown surprise page with pixel confetti",
        "language": "en",
        "views": 160_000,
        "followers": 19_000,
        "notes": "synthetic sample",
    },
)


def _utc(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None or now.utcoffset() is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _iso_z(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_youtube_bronze(bronze_dir: Path, obs_at: datetime) -> None:
    channel_items = [
        {
            "kind": "youtube#channel",
            "id": channel_id,
            "statistics": {
                "viewCount": str(subs * 120),
                "subscriberCount": str(subs),
                "videoCount": "90",
            },
        }
        for channel_id, subs in _YOUTUBE_CHANNELS
    ]
    write_bronze(
        bronze_dir,
        "youtube",
        "channels.list",
        {"part": "statistics", "id": ",".join(cid for cid, _ in _YOUTUBE_CHANNELS)},
        {"kind": "youtube#channelListResponse", "items": channel_items},
        obs_at,
    )

    for lang in ("es", "en"):
        vids = [v for v in _YOUTUBE_VIDEOS if v["language"] == lang]
        items = [
            {
                "kind": "youtube#video",
                "id": v["id"],
                "snippet": {
                    "publishedAt": _iso_z(obs_at - timedelta(days=v["days_ago"])),
                    "channelId": v["channel_id"],
                    "title": v["title"],
                    "tags": list(v["tags"]),
                    "defaultAudioLanguage": lang,
                    "defaultLanguage": lang,
                },
                "contentDetails": {"duration": "PT58S"},
                "statistics": {
                    "viewCount": str(v["views"]),
                    "likeCount": str(v["likes"]),
                    "commentCount": str(v["comments"]),
                },
            }
            for v in vids
        ]
        write_bronze(
            bronze_dir,
            "youtube",
            "videos.list",
            {"part": "snippet,statistics,contentDetails", "context_language": lang},
            {"kind": "youtube#videoListResponse", "items": items},
            obs_at,
        )


def _repo_payload(repo: dict, obs_at: datetime, stars: int) -> dict:
    return {
        "id": repo["id"],
        "full_name": repo["full_name"],
        "html_url": repo["html_url"],
        "stargazers_count": stars,
        "forks_count": max(1, stars // 12),
        "open_issues_count": 4,
        "language": repo["language"],
        "topics": list(repo["topics"]),
        "created_at": _iso_z(obs_at - timedelta(days=repo["created_days_ago"])),
        "pushed_at": _iso_z(obs_at - timedelta(hours=6)),
        "description": repo["description"],
    }


def _write_github_bronze(bronze_dir: Path, obs_at: datetime) -> None:
    prev_obs = obs_at - timedelta(hours=26)
    write_bronze(
        bronze_dir,
        "github",
        "search_repositories",
        {"q": "self-hosted stars:>=100", "sort": "stars", "order": "desc", "per_page": 50},
        {
            "total_count": len(_GITHUB_REPOS),
            "incomplete_results": False,
            "items": [_repo_payload(r, prev_obs, r["stars_prev"]) for r in _GITHUB_REPOS],
        },
        prev_obs,
    )
    for repo in _GITHUB_REPOS:
        write_bronze(
            bronze_dir,
            "github",
            "repo",
            {"full_name": repo["full_name"]},
            _repo_payload(repo, obs_at, repo["stars_now"]),
            obs_at,
        )


def _format_vidiq_outliers(rows: tuple[dict, ...], obs_at: datetime) -> str:
    sections: list[str] = []
    for platform in ("Instagram", "TikTok"):
        group = [r for r in rows if r["platform"] == platform]
        if not group:
            continue
        blocks = [f"## {platform}"]
        for item in group:
            posted = (obs_at - timedelta(days=item["days_ago"])).date().isoformat()
            blocks.append(
                f'**@{item["handle"]}** — "{item["caption"]}"\n'
                f"   {item['views']} views ({item['multiple']}x their median of {item['median']})"
                f" · {item['followers']} followers · posted {posted}\n"
                f"   {item['url']}"
            )
        sections.append("\n\n".join(blocks))
    return "\n\n".join(sections) + "\n"


def _format_vidiq_keywords(lang: str, rows: tuple[tuple[str, int, int, str], ...]) -> str:
    lines = [
        f"## Keyword research — mode: rising · language: {lang}",
        "",
        "| keyword | language | volume | competition | periodPercentChange |",
        "|---|---|---|---|---|",
    ]
    for keyword, volume, competition, growth in rows:
        lines.append(f"| {keyword} | {lang} | {volume} | {competition} | {growth} |")
    return "\n".join(lines) + "\n"


def _write_vidiq_bronze(bronze_dir: Path, obs_at: datetime) -> None:
    for lang, rows in _VIDIQ_OUTLIERS.items():
        write_bronze(
            bronze_dir,
            "vidiq",
            "vidiq_instagram_tiktok_outlier_search",
            {
                "tool": "vidiq_instagram_tiktok_outlier_search",
                "args": {"language": lang, "query": f"demo-{lang}"},
            },
            _format_vidiq_outliers(rows, obs_at),
            obs_at,
        )
    for lang, rows in _VIDIQ_KEYWORDS.items():
        write_bronze(
            bronze_dir,
            "vidiq",
            "vidiq_keyword_research",
            {"tool": "vidiq_keyword_research", "args": {"language": lang, "query": f"demo-{lang}"}},
            _format_vidiq_keywords(lang, rows),
            obs_at,
        )


def _write_manual_csv(manual_dir: Path, obs_at: datetime) -> None:
    monday = obs_at.date() - timedelta(days=obs_at.weekday())
    manual_dir.mkdir(parents=True, exist_ok=True)
    path = manual_dir / "demo_samples.csv"
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(MANUAL_HEADER.split(","))
        for row in _MANUAL_ROWS:
            writer.writerow(
                [
                    row["platform"],
                    row["url"],
                    row["title"],
                    row["language"],
                    row["views"],
                    row["followers"],
                    monday.isoformat(),
                    row["notes"],
                ]
            )


def _fictional_url(url: str, fallback_idx: int) -> str:
    if url.startswith(EXAMPLE_BASE):
        return url
    if url.startswith(_YT_WATCH_PREFIX):
        video_id = url.removeprefix(_YT_WATCH_PREFIX)
        return f"{EXAMPLE_BASE}watch/{video_id}"
    return f"{EXAMPLE_BASE}item/{fallback_idx}"


def _rewrite_demo_urls(contract_db: Path) -> None:
    """Replace derived platform URLs (e.g. youtube.com) with fictional example.com URLs."""
    conn = connect_contract(contract_db)
    try:
        rows = conn.execute("SELECT id, evidence FROM ideas").fetchall()
        for row_idx, row in enumerate(rows, start=1):
            evidence = json.loads(row["evidence"] or "[]")
            changed = False
            for el_idx, el in enumerate(evidence, start=1):
                if el.get("type") == "url" and isinstance(el.get("url"), str):
                    new_url = _fictional_url(el["url"], row_idx * 100 + el_idx)
                    if new_url != el["url"]:
                        el["url"] = new_url
                        changed = True
            if changed:
                conn.execute(
                    "UPDATE ideas SET evidence = ? WHERE id = ?",
                    [json.dumps(evidence, ensure_ascii=False), row["id"]],
                )
        conn.commit()
    finally:
        conn.close()


def build_demo(out_dir: Path, now: datetime | None = None) -> Path:
    """Run the real pipeline on synthetic sample data and write `<out_dir>/index.html`."""
    now_utc = _utc(now)
    obs_at = now_utc.replace(minute=0, second=0, microsecond=0)
    out_path = Path(out_dir)

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        settings = Settings(bscode_data_dir=tmp, radar_data_dir=tmp / "radar")
        _write_youtube_bronze(settings.bronze_dir, obs_at)
        _write_github_bronze(settings.bronze_dir, obs_at)
        _write_vidiq_bronze(settings.bronze_dir, obs_at)
        _write_manual_csv(settings.manual_dir, obs_at)

        run_dbt(settings, ["build", "--quiet"])
        export_ideas(settings.warehouse_path, settings.contract_db, now_utc)
        _rewrite_demo_urls(settings.contract_db)

        ledger = Ledger(settings.ledger_path)
        _, html_path = render_report(settings, ledger, now_utc, demo_banner=DEMO_BANNER)

        out_path.mkdir(parents=True, exist_ok=True)
        dest = out_path / "index.html"
        shutil.copyfile(html_path, dest)

    return dest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bscode_radar.demo",
        description="Build a static demo HTML report from synthetic sample data.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("site"),
        help="Output directory where index.html will be written (default: site).",
    )
    args = parser.parse_args(argv)
    build_demo(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
