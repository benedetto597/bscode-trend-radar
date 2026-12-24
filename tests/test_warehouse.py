import hashlib
import json
import math
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest
import yaml

from bscode_radar import warehouse
from bscode_radar.bronze import write_bronze
from bscode_radar.settings import Settings
from bscode_radar.warehouse import WAREHOUSE_ENV, load_weights, run_dbt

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
    assert outlier is None  # unknown followers: no ratio (gold scores it 0.5)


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
    """ "self hosted" is not a topic: both repositories belong to the same owner."""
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
        "(select count(*) from silver.topics), (select count(*) from silver.topic_items), "
        "(select count(*) from gold.item_features), "
        "(select count(*) from gold.idea_candidates), (select count(*) from gold.idea_evidence)",
    )
    assert counts == [(0, 0, 0, 0, 0, 0, 0)]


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


DEFAULT_WEIGHTS = {
    "velocity": 0.30,
    "outlier": 0.25,
    "fit": 0.20,
    "competition": 0.15,
    "freshness": 0.10,
    "multi_bonus": 5,
}


def test_load_weights_defaults_resolve_from_repo_root(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # the relative default must not depend on the CWD
    assert load_weights() == DEFAULT_WEIGHTS


def test_dbt_project_weight_defaults_match_config():
    project = yaml.safe_load((warehouse.PROJECT_DIR / "dbt_project.yml").read_text("utf-8"))
    assert project["vars"]["weights"] == load_weights()


def test_load_weights_reads_given_file(tmp_path):
    path = tmp_path / "scoring.yaml"
    path.write_text(
        "velocity: 1\noutlier: 0\nfit: 0\ncompetition: 0\nfreshness: 0\nmulti_bonus: 0\n",
        encoding="utf-8",
    )
    assert load_weights(path)["velocity"] == 1


@pytest.mark.parametrize(
    "body",
    [
        "velocity: 0.3\n",  # missing keys
        "velocity: high\noutlier: 0\nfit: 0\ncompetition: 0\nfreshness: 0\nmulti_bonus: 0\n",
        "velocity: 0\noutlier: 0\nfit: 0\ncompetition: 0\nfreshness: 0\nmulti_bonus: 0\n"
        "speed: 1\n",  # unknown key (typo) would be silently ignored by dbt
    ],
)
def test_load_weights_rejects_invalid_files(tmp_path, body):
    path = tmp_path / "scoring.yaml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError, match="scoring"):
        load_weights(path)


def test_run_dbt_passes_weights_as_vars(tmp_path, monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return warehouse.subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(warehouse.subprocess, "run", fake_run)
    settings = _settings(tmp_path)
    run_dbt(settings, ["build"])
    run_dbt(settings, ["build"], extra_vars={"weights": {**DEFAULT_WEIGHTS, "velocity": 0.5}})

    for (cmd, kwargs), velocity in zip(calls, (0.30, 0.5), strict=True):
        dbt_vars = json.loads(cmd[cmd.index("--vars") + 1])
        assert dbt_vars["weights"]["velocity"] == velocity
        assert dbt_vars["bronze_dir"] == settings.bronze_dir.as_posix()
        assert kwargs["env"][WAREHOUSE_ENV] == settings.warehouse_path.as_posix()
        assert Path(kwargs["cwd"]) == warehouse.PROJECT_DIR
        # dbt artifacts live with the data, never in transform/target
        assert Path(cmd[cmd.index("--target-path") + 1]) == settings.dbt_target_dir
        assert Path(cmd[cmd.index("--log-path") + 1]) == settings.dbt_log_dir
        assert settings.radar_data_dir in settings.dbt_target_dir.parents


def test_run_dbt_failure_includes_output_tail(tmp_path, monkeypatch):
    output = "\n".join(f"line {i}" for i in range(100))
    monkeypatch.setattr(
        warehouse.subprocess,
        "run",
        lambda cmd, **kwargs: warehouse.subprocess.CompletedProcess(cmd, 1, output, "boom"),
    )
    with pytest.raises(RuntimeError) as excinfo:
        run_dbt(_settings(tmp_path), ["build"])
    message = str(excinfo.value)
    assert "dbt build failed" in message and "line 99\nboom" in message
    assert "line 10\n" not in message


def test_gold_on_fixtures(built):
    rows = _query(
        built,
        """
        select topic_key, content_line, language, platform, keywords
        from gold.idea_candidates order by language, topic_key
        """,
    )
    assert rows == [
        ("lyric video", "lyrics", "en", "youtube", ["lyric", "video"]),
        ("repo:acme-demo/alpha-box", "repos", "en", "github", ["alpha", "box", "self hosted"]),
        (
            "repo:acme-demo/beta-tool",
            "repos",
            "en",
            "github",
            ["beta", "tool", "notion alternative", "self hosted"],
        ),
        ("self hosted", "repos", "en", "github", ["self", "hosted", "notion alternative"]),
        (
            "red neuronal",
            "educacion",
            "es",
            "youtube",
            ["red", "neuronal", "inteligencia artificial", "python"],
        ),
    ]
    # alpha-box: fastest repo (velocity_pct 1), outlier 0.5 (GitHub), fit 0.9, competition 1
    (score,) = _query(
        built,
        "select score from gold.idea_candidates where topic_key = 'repo:acme-demo/alpha-box'",
    )[0]
    freshness = math.exp(-(22 + 22.5 / 24) / 7)  # created 11-01 10:00, observed 11-24 08:30
    assert score == pytest.approx(
        100 * (0.30 * 1 + 0.25 * 0.5 + 0.20 * 0.9 + 0.15 * 1 + 0.10 * freshness), abs=1e-3
    )
    (bad,) = _query(
        built,
        """
        select count(*) from gold.idea_candidates
        where not (score between 0 and 100)
           or not (velocity between 0 and 1) or not (outlier between 0 and 1)
           or not (freshness between 0 and 1) or not (competition between 0 and 1)
        """,
    )[0]
    assert bad == 0
    metrics = _query(
        built,
        "select platform, list(distinct metric_name order by metric_name) "
        "from gold.idea_evidence group by 1 order by 1",
    )
    assert metrics == [
        ("github", ["stars", "stars_per_day"]),
        ("youtube", ["outlier_ratio", "views", "views_per_hour"]),
    ]


MANUAL_HEADER = "platform,url,title,language,views,followers,published_at,notes\n"


def test_manual_csv_rows_become_items(tmp_path):
    """One valid manual row becomes an item; an invalid platform row is dropped (and listed)."""
    settings = _settings(tmp_path)
    settings.manual_dir.mkdir(parents=True)
    (settings.manual_dir / "week.csv").write_text(
        MANUAL_HEADER + "TikTok,https://example.com/v/1,Rutina de estudio con IA,ES,1000000,50000,"
        "2020-01-01,from creative center\n"
        + "myspace,https://example.com/v/2,Old trend,en,10,10,2020-01-01,bad platform\n",
        encoding="utf-8",
    )
    run_dbt(settings, ["build", *QUIET])
    rows = _query(
        settings,
        "select item_id, source, platform, language, views, owner_id, owner_followers, "
        "outlier_raw, velocity is not null, published_at, iso_week "
        "from silver.items where item_id like 'manual:%'",
    )
    assert rows == [
        (
            "manual:" + hashlib.md5(b"https://example.com/v/1").hexdigest(),
            "manual",
            "tiktok",
            "es",
            1_000_000,
            None,
            None,
            20.0,
            True,
            datetime(2020, 1, 1),
            "2020-W01",
        )
    ]
    assert _query(settings, "select url from staging.stg_manual__rejected") == [
        ("https://example.com/v/2",)
    ]
    assert (
        _query(settings, "select count(*) from silver.item_terms where item_id like 'manual:%'")[0][
            0
        ]
        > 0
    )


def test_manual_row_without_optional_fields(tmp_path):
    settings = _settings(tmp_path)
    settings.manual_dir.mkdir(parents=True)
    (settings.manual_dir / "a.csv").write_text(
        MANUAL_HEADER + "github,https://example.com/r,Cool repo thing,en,,0,,\n",
        encoding="utf-8",
    )
    run_dbt(settings, ["build", *QUIET])
    rows = _query(
        settings,
        "select views, velocity, outlier_raw, published_at, observed_at = cast(current_date as "
        "timestamp) from silver.items where source = 'manual'",
    )
    assert rows == [(None, None, None, None, True)]


def _search_block(handle: str, n: int) -> str:
    return (
        f'**@{handle}** \u2014 "Sorting algorithm visualized #algorithm"\n'
        f"   {n}.0K views (30.0x their median of 1K) \u00b7 2K followers \u00b7 20s "
        "\u00b7 posted 2026-11-27\n"
        f"   https://www.tiktok.com/@{handle}/video/{n}\n"
        "   **tiktok_concept**: demo\n\n"
    )


def test_vidiq_items_reach_topics_and_candidates(tmp_path):
    settings = _settings(tmp_path)
    observed = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    search = "## TikTok\n\n" + _search_block("creator_a", 100) + _search_block("creator_b", 200)
    keywords = (
        "| keyword | language | volume | competition | periodPercentChange |\n"
        "|---|---|---|---|---|\n| Sorting Algorithm Visualized | en | 80 | 20 | +10.0% |\n"
    )
    for tool, args, payload in (
        ("vidiq_instagram_tiktok_outlier_search", {"descriptionLanguage": ["en"]}, search),
        ("vidiq_keyword_research", {"language": "en"}, keywords),
    ):
        write_bronze(
            settings.bronze_dir, "vidiq", tool, {"tool": tool, "args": args}, payload, observed
        )
    run_dbt(settings, ["build", *QUIET])
    items = _query(
        settings,
        "select source, platform, language, views, owner_followers, outlier_raw "
        "from silver.items order by views",
    )
    assert items == [
        ("vidiq", "tiktok", "en", 100000, 2000, 30.0),
        ("vidiq", "tiktok", "en", 200000, 2000, 30.0),
    ]
    topic = _query(
        settings,
        "select content_line, platforms from silver.topics "
        "where topic_key = 'sorting algorithm visualized'",
    )
    assert topic == [("educacion", ["tiktok"])]
    cand = _query(
        settings,
        "select platform, competition from gold.idea_candidates "
        "where topic_key = 'sorting algorithm visualized'",
    )
    assert cand == [("tiktok", 0.8)]  # 1 - 20/100 from the vidIQ keyword row
