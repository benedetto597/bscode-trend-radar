import json
import os
import shutil
from datetime import datetime
from pathlib import Path

import duckdb
import pytest

from bscode_radar.settings import Settings
from bscode_radar.warehouse import WAREHOUSE_ENV, run_dbt

FIXTURES = Path(__file__).parent / "fixtures" / "bronze"
QUIET = ["--quiet"]


def _settings(root: Path) -> Settings:
    return Settings(bscode_data_dir=root, radar_data_dir=root / "radar")


def _query(settings: Settings, sql: str) -> list[tuple]:
    with duckdb.connect(str(settings.warehouse_path), read_only=True) as con:
        return con.sql(sql).fetchall()


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Settings:
    """Build the whole project once on a copy of the bronze fixtures (sentinels land in tmp)."""
    settings = _settings(tmp_path_factory.mktemp("warehouse"))
    shutil.copytree(FIXTURES, settings.bronze_dir)
    run_dbt(settings, ["build", *QUIET])
    return settings


def test_build_on_fixtures(built):
    (n_items,) = _query(built, "select count(*) from silver.items")[0]
    assert n_items == 6
    sources = _query(built, "select source, count(*) from silver.items group by 1 order by 1")
    assert sources == [("github", 2), ("youtube", 4)]


def test_build_does_not_touch_fixture_tree(built):
    assert not (FIXTURES / "youtube" / "_sentinel").exists()


def test_youtube_language_resolution(built):
    rows = _query(
        built,
        "select item_id, language from silver.items where source = 'youtube' order by item_id",
    )
    assert rows == [
        ("youtube:mpVid0000001", "es"),  # defaultAudioLanguage es-419
        ("youtube:mpVid0000002", "es"),  # mostPopular envelope context_language
        ("youtube:srVid0000001", "en"),  # defaultLanguage
        ("youtube:srVid0000002", "en"),  # id batch: language of the search that found it
    ]


def test_youtube_item_metrics(built):
    row = _query(
        built,
        """
        select url, views, likes, comments, owner_followers, observed_at, iso_week,
               velocity, outlier_raw
        from silver.items where item_id = 'youtube:mpVid0000001'
        """,
    )[0]
    url, views, likes, comments, followers, observed_at, iso_week, velocity, outlier = row
    assert url == "https://www.youtube.com/watch?v=mpVid0000001"
    assert (views, likes, comments, followers) == (120000, 5000, 300, 52000)
    assert observed_at == datetime(2026, 11, 24, 8, 30)
    assert iso_week == "2026-W48"
    assert velocity == pytest.approx(120000 / 46.5)  # 46.5 h since publish
    assert outlier == pytest.approx(120000 / 52000)


def test_hidden_subscriber_count_is_null(built):
    followers, outlier = _query(
        built,
        "select owner_followers, outlier_raw from silver.items "
        "where item_id = 'youtube:srVid0000002'",
    )[0]
    assert followers is None
    assert outlier == pytest.approx(30000.0)  # views / greatest(NULL, 1)


def test_github_star_velocity(built):
    rows = _query(
        built,
        """
        select item_id, url, stars, velocity, outlier_raw, language
        from silver.items where source = 'github' order by item_id
        """,
    )
    alpha, beta = rows
    # alpha: 400 stars on 11-23 08:00, 431 on 11-24 08:30 (repo snapshot beats search 420)
    assert alpha[:2] == ("github:acme-demo/alpha-box", "https://github.com/acme-demo/alpha-box")
    assert alpha[2] == 431
    assert alpha[3] == pytest.approx((431 - 400) / (24.5 / 24))
    # beta: a single snapshot, so stars / age in days (created 11-10 10:00)
    assert beta[2] == 150
    assert beta[3] == pytest.approx(150 / (13 + 22.5 / 24))
    assert alpha[4] is None and alpha[5] == "en"


def test_topics_on_fixtures(built):
    rows = _query(
        built,
        """
        select topic_key, content_line, language, iso_week, n_items, n_channels, platforms
        from silver.topics order by language, topic_key
        """,
    )
    assert rows == [
        ("lyric video", "lyrics", "en", "2026-W48", 2, 2, ["youtube"]),
        ("repo:acme-demo/alpha-box", "repos", "en", "2026-W48", 1, 1, ["github"]),
        ("repo:acme-demo/beta-tool", "repos", "en", "2026-W48", 1, 1, ["github"]),
        ("self hosted", "repos", "en", "2026-W48", 2, 1, ["github"]),
        ("red neuronal", "educacion", "es", "2026-W48", 2, 2, ["youtube"]),
    ]
    fits = _query(built, "select min(fit), max(fit) from silver.topics")[0]
    assert 0 <= fits[0] <= fits[1] <= 1


def test_build_with_empty_bronze(tmp_path):
    """Review Focus 1: first run, no bronze at all -> build succeeds with zero rows."""
    settings = _settings(tmp_path)
    run_dbt(settings, ["build", *QUIET])
    counts = _query(
        settings,
        "select (select count(*) from silver.items), (select count(*) from silver.item_terms), "
        "(select count(*) from silver.topics)",
    )
    assert counts == [(0, 0, 0)]


def _envelope(path: Path, observed_at: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    envelope = {
        "source": "youtube",
        "endpoint": "videos.list",
        "params": {"chart": "mostPopular", "context_language": "en"},
        "observed_at": observed_at,
        "payload": {
            "items": [
                {
                    "id": path.stem,
                    "snippet": {"publishedAt": "2026-11-24T06:00:00Z", "channelId": "UCx"},
                    "statistics": {"viewCount": "10"},
                }
            ]
        },
    }
    path.write_text(json.dumps(envelope), encoding="utf-8")


def test_observed_at_is_parsed_as_utc(tmp_path):
    settings = _settings(tmp_path)
    day = settings.bronze_dir / "youtube" / "2026-11-24"
    _envelope(day / "utc.json", "2026-11-24T08:30:00+00:00")
    _envelope(day / "offset.json", "2026-11-24T02:30:00-06:00")
    run_dbt(settings, ["run", "--select", "stg_youtube__videos", *QUIET])
    rows = _query(
        settings,
        "select video_id, observed_at, published_at from staging.stg_youtube__videos order by 1",
    )
    assert rows == [
        ("offset", datetime(2026, 11, 24, 8, 30), datetime(2026, 11, 24, 6, 0)),
        ("utc", datetime(2026, 11, 24, 8, 30), datetime(2026, 11, 24, 6, 0)),
    ]


def test_run_dbt_raises_on_failure_and_restores_env(tmp_path, monkeypatch):
    monkeypatch.setenv(WAREHOUSE_ENV, "previous-value")
    settings = _settings(tmp_path)
    broken = settings.bronze_dir / "youtube" / "2026-11-24" / "broken.json"
    broken.parent.mkdir(parents=True)
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(RuntimeError, match="stg_youtube__videos"):
        run_dbt(settings, ["run", "--select", "stg_youtube__videos", *QUIET])
    assert os.environ[WAREHOUSE_ENV] == "previous-value"
