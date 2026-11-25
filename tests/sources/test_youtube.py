import json
import logging
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
import respx

from bscode_radar.ledger import Ledger
from bscode_radar.seeds import Seeds, rotate
from bscode_radar.settings import configure_logging, load_settings
from bscode_radar.sources.youtube import (
    CATEGORIES,
    COSTS,
    REGIONS,
    QuotaExceeded,
    YouTubeClient,
    ingest_youtube,
)

KEY = "TEST_KEY_123"
BASE = "https://www.googleapis.com/youtube/v3/"
FIXTURES = Path(__file__).parent.parent / "fixtures" / "youtube"
NOW = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)
SEEDS = Seeds(youtube={"es": ["semilla es"], "en": ["seed en"]}, github=[])
ONE = {"regions": {"MX": "es"}, "categories": ("10",)}


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def error_body(reason: str) -> dict:
    return {"error": {"errors": [{"reason": reason}]}}


@pytest.fixture
def settings(tmp_path):
    return load_settings({"BSCODE_DATA_DIR": str(tmp_path), "YOUTUBE_API_KEY": KEY})


@pytest.fixture
def ledger(settings):
    return Ledger(settings.ledger_path)


@pytest.fixture
def http():
    with httpx.Client() as client:
        yield client


def make_client(settings, ledger, http, cap=None):
    return YouTubeClient(KEY, ledger, cap or settings.youtube_daily_unit_cap, http)


def run(settings, ledger, http, *, cap=None, now=NOW, searches=1, **kwargs):
    return ingest_youtube(
        settings,
        make_client(settings, ledger, http, cap),
        SEEDS,
        now,
        searches_per_day=searches,
        **kwargs,
    )


def mock_api(router, popular_status=200):
    """Route the three endpoints; /videos distinguishes chart vs id lookups."""

    def videos(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("chart") == "mostPopular":
            if popular_status != 200:
                return httpx.Response(popular_status, json=error_body("x"))
            return httpx.Response(200, json=fixture("most_popular"))
        return httpx.Response(200, json=fixture("videos"))

    r_videos = router.get(BASE + "videos").mock(side_effect=videos)
    r_search = router.get(BASE + "search").mock(
        return_value=httpx.Response(200, json=fixture("search"))
    )
    r_channels = router.get(BASE + "channels").mock(
        return_value=httpx.Response(200, json=fixture("channels"))
    )
    return r_videos, r_search, r_channels


def envelopes(settings):
    return [
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted((settings.bronze_dir / "youtube").rglob("*.json"))
    ]


def test_most_popular_writes_envelopes_with_context_language(settings, ledger, http):
    with respx.mock(assert_all_called=False) as router:
        r_videos, _, _ = mock_api(router)
        result = run(
            settings,
            ledger,
            http,
            searches=0,
            regions={"MX": "es", "US": "en"},
            categories=("27",),
        )
    popular = [e for e in envelopes(settings) if e["params"].get("chart") == "mostPopular"]
    assert {(e["params"]["regionCode"], e["params"]["context_language"]) for e in popular} == {
        ("MX", "es"),
        ("US", "en"),
    }
    for e in popular:
        assert e["source"] == "youtube" and e["endpoint"] == "videos.list"
        assert e["params"]["videoCategoryId"] == "27"
        assert e["params"]["maxResults"] == 50
        assert "key" not in e["params"]
        assert e["payload"] == fixture("most_popular")
    sent = r_videos.calls[0].request.url.params
    assert "context_language" not in sent  # never sent to the API
    assert sent["key"] == KEY  # only on the outgoing request
    assert result.skipped == []


def test_search_then_stats_and_channels(settings, ledger, http):
    with respx.mock(assert_all_called=False) as router:
        r_videos, r_search, r_channels = mock_api(router)
        result = run(settings, ledger, http, **ONE)
    assert r_search.call_count == 1
    search_params = r_search.calls[0].request.url.params
    assert search_params["q"] == "seed en"
    assert search_params["relevanceLanguage"] == "en"
    assert search_params["publishedAfter"] == "2026-11-17T00:00:00Z"
    assert "context_language" not in search_params
    id_calls = [c for c in r_videos.calls if "id" in c.request.url.params]
    assert len(id_calls) == 1
    assert id_calls[0].request.url.params["id"] == "srVid0000001,srVid0000002"
    assert r_channels.call_count == 1
    ids = set(r_channels.calls[0].request.url.params["id"].split(","))
    assert ids == {f"UCfake000000000000000{c}" for c in "ABCD"}
    assert result.files_written == 4
    assert sorted(e["endpoint"] for e in envelopes(settings)) == [
        "channels.list",
        "search.list",
        "videos.list",
        "videos.list",
    ]
    search_env = next(e for e in envelopes(settings) if e["endpoint"] == "search.list")
    assert search_env["params"]["context_language"] == "en"
    id_env = next(
        e
        for e in envelopes(settings)
        if "id" in e["params"] and "part" in e["params"] and e["endpoint"] == "videos.list"
    )
    assert "context_language" not in id_env["params"]


def test_units_recorded(settings, ledger, http):
    with respx.mock(assert_all_called=False) as router:
        mock_api(router)
        result = run(settings, ledger, http, **ONE)
    assert ledger.youtube_units_on(NOW) == 103
    assert result.units_used == 103


def test_quota_cap_stops_before_request(settings, ledger, http):
    with respx.mock(assert_all_called=False) as router:
        r_videos, r_search, r_channels = mock_api(router)
        result = run(settings, ledger, http, cap=50, **ONE)
    assert r_search.call_count == 0
    assert result.skipped == ["quota"]
    assert r_videos.call_count == 1  # the chart call happened before the guard tripped


def test_client_raises_quota_exceeded_before_request(settings, ledger, http):
    ledger.record_youtube("search.list", 100, NOW)
    client = make_client(settings, ledger, http, cap=150)
    with respx.mock(assert_all_called=False) as router:
        route = router.get(BASE + "search").mock(return_value=httpx.Response(200, json={}))
        with pytest.raises(QuotaExceeded):
            client.call("search.list", {"q": "x"}, NOW)
        assert route.call_count == 0
    assert COSTS["search.list"] == 100


def test_unavailable_chart_skipped(settings, ledger, http):
    with respx.mock(assert_all_called=False) as router:
        _, r_search, r_channels = mock_api(router, popular_status=404)
        result = run(settings, ledger, http, **ONE)
    assert result.skipped == ["mostPopular:MX:10"]
    assert r_search.call_count == 1 and r_channels.call_count == 1
    assert ledger.youtube_units_on(NOW) == 1 + 100 + 1 + 1  # errors still cost


def test_non_quota_403_on_chart_is_skipped(settings, ledger, http):
    with respx.mock(assert_all_called=False) as router:
        router.get(BASE + "videos").mock(
            return_value=httpx.Response(403, json=error_body("forbidden"))
        )
        r_search = router.get(BASE + "search").mock(return_value=httpx.Response(200, json={}))
        router.get(BASE + "channels").mock(return_value=httpx.Response(200, json={}))
        result = run(settings, ledger, http, **ONE)
    assert "mostPopular:MX:10" in result.skipped and "quota" not in result.skipped
    assert r_search.call_count == 1


@pytest.mark.parametrize("reason", ["quotaExceeded", "dailyLimitExceeded"])
def test_google_quota_403_stops_everything(settings, ledger, http, reason):
    with respx.mock(assert_all_called=False) as router:
        router.get(BASE + "videos").mock(return_value=httpx.Response(403, json=error_body(reason)))
        r_search = router.get(BASE + "search").mock(return_value=httpx.Response(200, json={}))
        result = run(settings, ledger, http, regions={"MX": "es", "US": "en"}, categories=("10",))
    assert result.skipped == ["quota"]
    assert r_search.call_count == 0


def test_failed_search_is_skipped_and_run_continues(settings, ledger, http):
    with respx.mock(assert_all_called=False) as router:
        _, _, r_channels = mock_api(router)
        router.get(BASE + "search").mock(return_value=httpx.Response(500, json={}))
        result = run(settings, ledger, http, **ONE)
    assert result.skipped == ["search:en:seed en"]
    assert r_channels.call_count == 1  # channels from mostPopular still fetched


def test_second_run_same_day_spends_nothing(settings, ledger, http):
    with respx.mock(assert_all_called=False) as router:
        r_videos, r_search, r_channels = mock_api(router)
        first = run(settings, ledger, http, **ONE)
        counts = (r_videos.call_count, r_search.call_count, r_channels.call_count)
        second = run(settings, ledger, http, now=NOW.replace(hour=20), **ONE)
        assert (r_videos.call_count, r_search.call_count, r_channels.call_count) == counts
    assert first.units_used == 103
    assert second.units_used == 0 and second.files_written == 0 and second.skipped == []
    assert ledger.youtube_units_on(NOW) == 103


def test_rerun_resumes_chain_from_existing_files(settings, ledger, http):
    """Search file exists but later batches are missing: the chain loads it from disk."""
    with respx.mock(assert_all_called=False) as router:
        mock_api(router)
        run(settings, ledger, http, **ONE)
    for path in settings.bronze_dir.rglob("channels_list-*.json"):
        path.unlink()
    for path in settings.bronze_dir.rglob("videos_list-*.json"):
        if "id" in json.loads(path.read_text(encoding="utf-8"))["params"]:
            path.unlink()
    with respx.mock(assert_all_called=False) as router:
        r_videos, r_search, r_channels = mock_api(router)
        run(settings, ledger, http, **ONE)
    assert r_search.call_count == 0
    assert r_videos.call_count == 1  # only the id lookup
    assert r_channels.call_count == 1


def test_api_key_never_persisted(settings, ledger, http, caplog):
    configure_logging(settings.logs_dir)
    leaky = httpx.ConnectError(f"boom {BASE}search?key={KEY}")
    with respx.mock(assert_all_called=False) as router:
        mock_api(router)
        router.get(BASE + "search").mock(side_effect=leaky)
        router.get(BASE + "channels").mock(
            return_value=httpx.Response(403, json=error_body("forbidden"))
        )
        result = run(settings, ledger, http, **ONE)
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert result.skipped == ["search:en:seed en", "channels:0"]
    assert logging.getLogger("httpx").level >= logging.WARNING
    assert logging.getLogger("httpcore").level >= logging.WARNING
    files = [p for p in settings.radar_data_dir.rglob("*") if p.is_file() and p.suffix != ".db"]
    assert any(p.name == "radar.log" for p in files)
    for path in files:
        assert KEY not in path.read_text(encoding="utf-8", errors="ignore"), path
    assert KEY not in caplog.text


def test_rotate_deterministic_and_wraps():
    items = ["a", "b", "c", "d", "e"]
    day = date(2026, 11, 24)
    start = day.toordinal() * 3 % 5
    assert rotate(items, day, 3) == [items[(start + i) % 5] for i in range(3)]
    assert rotate(items, day, 3) == rotate(items, day, 3)
    wrapping = next(
        d for d in (date(2026, 11, k) for k in range(1, 29)) if d.toordinal() * 3 % 5 + 3 > 5
    )
    out = rotate(items, wrapping, 3)
    assert len(set(out)) == 3 and out[0] == items[wrapping.toordinal() * 3 % 5]
    assert rotate([], day, 3) == []
    assert sorted(rotate(items, day, 10)) == items  # n is capped at len(items)


def test_defaults():
    assert REGIONS == {"MX": "es", "CO": "es", "AR": "es", "ES": "es", "US": "en"}
    assert CATEGORIES == ("27", "28", "10")
