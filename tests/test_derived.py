import json
from datetime import UTC, datetime
from pathlib import Path

from bscode_radar.bronze import ensure_sentinels, write_bronze
from bscode_radar.derived import build_vidiq_derived
from bscode_radar.settings import Settings

FIXTURES = Path(__file__).parent / "fixtures" / "vidiq"
NOW = datetime(2026, 11, 29, 1, 56, tzinfo=UTC)


def _settings(root: Path) -> Settings:
    return Settings(bscode_data_dir=root, radar_data_dir=root / "radar")


def _land(settings: Settings, tool: str, args: dict, payload) -> None:
    write_bronze(settings.bronze_dir, "vidiq", tool, {"tool": tool, "args": args}, payload, NOW)


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_empty_bronze_writes_empty_files(tmp_path):
    settings = _settings(tmp_path)
    ensure_sentinels(settings.bronze_dir, settings.manual_dir)
    assert build_vidiq_derived(settings) == (0, 0)
    assert (settings.derived_dir / "vidiq_items.jsonl").read_text() == ""
    assert (settings.derived_dir / "vidiq_keywords.jsonl").read_text() == ""


def test_build_from_envelopes(tmp_path):
    settings = _settings(tmp_path)
    ensure_sentinels(settings.bronze_dir, settings.manual_dir)
    search = (FIXTURES / "vidiq_instagram_tiktok_outlier_search.txt").read_text(encoding="utf-8")
    _land(
        settings, "vidiq_instagram_tiktok_outlier_search", {"descriptionLanguage": ["es"]}, search
    )
    kw = (FIXTURES / "vidiq_keyword_research.txt").read_text(encoding="utf-8")
    _land(settings, "vidiq_keyword_research", {"language": "es"}, kw)
    trending = json.loads((FIXTURES / "vidiq_trending_videos.txt").read_text(encoding="utf-8"))
    _land(settings, "vidiq_trending_videos", {"videoTitleLanguage": "es"}, trending)
    # unreadable envelope and an unknown tool must not break the build
    broken = settings.bronze_dir / "vidiq" / "2026-11-29" / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    _land(settings, "vidiq_unknown", {}, "whatever")

    assert build_vidiq_derived(settings) == (6, 4)
    items = _rows(settings.derived_dir / "vidiq_items.jsonl")
    keywords = _rows(settings.derived_dir / "vidiq_keywords.jsonl")
    assert {i["platform"] for i in items} == {"instagram", "tiktok", "youtube"}
    tiktok = next(i for i in items if i["owner"] == "creator_c")
    assert tiktok["item_id"].startswith("vidiq:tiktok:") and len(tiktok["item_id"]) == 13 + 32
    assert tiktok["tool"] == "vidiq_instagram_tiktok_outlier_search"
    assert tiktok["observed_at"] == NOW.isoformat()
    assert tiktok["language"] == "es"
    assert (
        keywords[0]["keyword"] == "gta capitulo 2" and keywords[0]["observed_at"] == NOW.isoformat()
    )
    # rebuilt from scratch, not appended
    assert build_vidiq_derived(settings) == (6, 4)
    assert len(_rows(settings.derived_dir / "vidiq_items.jsonl")) == 6
    assert not list(settings.derived_dir.glob(".*.tmp"))
