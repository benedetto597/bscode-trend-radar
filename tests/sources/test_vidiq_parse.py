import json
from pathlib import Path

import pytest

from bscode_radar.sources.vidiq_parse import parse_vidiq

FIXTURES = Path(__file__).parent.parent / "fixtures" / "vidiq"
SEARCH = "vidiq_instagram_tiktok_outlier_search"
SOUNDS = "vidiq_tiktok_trending_sound_search"
KEYWORDS = "vidiq_keyword_research"
OUTLIERS = "vidiq_outliers"
TRENDING = "vidiq_trending_videos"


def raw(tool: str) -> str:
    return (FIXTURES / f"{tool}.txt").read_text(encoding="utf-8")


def payload(tool: str):
    """What bronze stores: parsed JSON when the raw output was JSON, else the string."""
    text = raw(tool)
    try:
        return json.loads(text)
    except ValueError:
        return text


def test_outlier_search_items_and_platforms():
    result = parse_vidiq(SEARCH, payload(SEARCH), {"descriptionLanguage": ["es"]})
    assert result["keywords"] == []
    items = result["items"]
    assert [(i["platform"], i["owner"]) for i in items] == [
        ("instagram", "creator_a"),
        ("instagram", "creator_b"),
        ("tiktok", "creator_c"),
        ("tiktok", "creator_d"),
    ]
    first = items[0]
    assert first["url"] == "https://www.instagram.com/reel/FakeReel01"
    assert first["views"] == 2_300_000  # 2.3M
    assert first["followers"] == 11_800  # 11.8K
    assert first["outlier_score"] == 1.1
    assert first["published_at"] == "2026-11-05T00:00:00"
    assert first["views_per_hour"] is None
    assert first["language"] == "es"
    assert first["tags"] == ["sorting", "satisfying", "simulation", "math"]
    assert first["title"].startswith("Which method is best?")


def test_outlier_search_multiline_caption_and_plain_counts():
    items = parse_vidiq(SEARCH, payload(SEARCH), {})["items"]
    second = items[1]
    assert second["views"] == 244_600
    assert second["outlier_score"] == 5.6
    assert second["tags"] == ["algorithms", "simulation", "satisfying"]
    assert "\n" not in second["title"] and second["title"].endswith("backtr...")
    tiktok = items[2]
    assert tiktok["followers"] == 7_000  # "7K"
    assert tiktok["outlier_score"] == 13.0
    assert tiktok["url"] == "https://www.tiktok.com/@creator_c/video/7700000000000000003"
    assert all(i["language"] == "en" for i in items)  # no language arg -> en


def test_outlier_search_skips_malformed_block():
    text = raw(SEARCH) + '\n**@broken** — "no stats here"\n   no url either\n'
    assert len(parse_vidiq(SEARCH, text, {})["items"]) == 4


def test_sounds_one_item_per_sound():
    items = parse_vidiq(SOUNDS, payload(SOUNDS), {"query": "lyrics video"})["items"]
    assert len(items) == 2
    first = items[0]
    assert first["platform"] == "tiktok"
    assert first["url"] == "https://www.tiktok.com/music/x-771000000000000001"
    assert first["title"] == "sound: original sound by artist_a"
    assert first["views_per_hour"] == 236_500.0
    assert first["views"] is None
    assert items[1]["views_per_hour"] == 15_700.0


def test_keywords_rows():
    result = parse_vidiq(KEYWORDS, payload(KEYWORDS), {"language": "es"})
    assert result["items"] == []
    rows = result["keywords"]
    assert len(rows) == 4
    assert rows[0] == {
        "keyword": "gta capitulo 2",
        "language": "es",
        "volume": 80,
        "competition": 50,
        "growth_pct": 3698.5,
    }
    assert rows[3]["keyword"] == "gta 6 policia" and rows[3]["growth_pct"] == 283.4


def test_outliers_youtube_items():
    items = parse_vidiq(OUTLIERS, payload(OUTLIERS), {"language": "es"})["items"]
    assert len(items) == 3
    first = items[0]
    assert first["platform"] == "youtube"
    assert first["url"] == "https://www.youtube.com/watch?v=fakeVid00001"
    assert first["owner"] == "UCfakechannel00000001"
    assert (first["views"], first["followers"]) == (14_500, 5_900)
    assert first["outlier_score"] == 116.0
    assert first["views_per_hour"] == 17.1
    assert first["published_at"] == "2026-10-23T00:00:00"
    assert first["language"] == "es"
    third = items[2]
    assert third["followers"] == 41_200  # "41.2K subscribers · PE · channelId"
    assert third["tags"] == ["sangrecubera", "cuborubik", "cubomágico"]


def test_trending_videos_json():
    items = parse_vidiq(TRENDING, payload(TRENDING), {"videoTitleLanguage": "es"})["items"]
    assert len(items) == 2
    first = items[0]
    assert first["url"] == "https://www.youtube.com/watch?v=fakeTrnd0001"
    assert first["owner"] == "UCfaketrend0000001"
    assert (first["views"], first["followers"]) == (280_618, 445_000)
    assert first["views_per_hour"] == pytest.approx(11446.0095, rel=1e-6)
    assert first["published_at"] == "2026-11-27T23:00:38"
    assert first["tags"] == ["roblox", "robloxrant", "rblx", "robloxhistorias", "historiasderoblox"]
    assert items[1]["tags"] == []


def test_language_falls_back_to_item_then_en():
    data = payload(TRENDING)
    assert {i["language"] for i in parse_vidiq(TRENDING, data, {})["items"]} == {"es"}
    data["videos"][0].pop("videoTitleLanguage")
    langs = [i["language"] for i in parse_vidiq(TRENDING, data, {})["items"]]
    assert langs == ["en", "es"]
    pt = {"videos": [{**data["videos"][1], "videoTitleLanguage": "pt"}]}
    assert parse_vidiq(TRENDING, pt, {})["items"][0]["language"] is None  # unsupported


@pytest.mark.parametrize("tool", [SEARCH, SOUNDS, KEYWORDS, OUTLIERS, TRENDING])
@pytest.mark.parametrize(
    "bad", [None, "", "garbage ### not markdown", {"x": 1}, {"answer": 5}, [], 42, "{broken"]
)
def test_malformed_input_yields_nothing(tool, bad):
    assert parse_vidiq(tool, bad, {}) == {"items": [], "keywords": []}


def test_malformed_trending_entries_are_skipped():
    data = {"videos": [{"videoTitle": "no id"}, "junk", {"videoId": "ok1", "videoTitle": "Fine"}]}
    items = parse_vidiq(TRENDING, data, {})["items"]
    assert [i["url"] for i in items] == ["https://www.youtube.com/watch?v=ok1"]
    assert items[0]["views"] is None and items[0]["tags"] == []


def test_unknown_tool_and_bad_args():
    assert parse_vidiq("vidiq_nope", "text", {}) == {"items": [], "keywords": []}
    assert parse_vidiq(SOUNDS, raw(SOUNDS), None)["items"][0]["language"] == "en"


def test_title_is_capped():
    long = (
        '**@creator_z** — "'
        + "word " * 200
        + '"\n   1K views (2.0x their median of 500) · 10 followers · posted 2026-11-01\n   https://www.tiktok.com/@creator_z/video/1\n'
    )
    text = "## TikTok\n\n" + long
    (item,) = parse_vidiq(SEARCH, text, {})["items"]
    assert len(item["title"]) == 300
