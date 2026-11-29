"""Parse the raw vidIQ tool outputs (Markdown or JSON) into flat item and keyword rows.

Pure functions, tolerant by design: a malformed block is skipped, never raised, and an
unknown tool yields empty lists. See `derived.build_vidiq_derived` for how rows reach dbt.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

TITLE_MAX = 300
_MULTIPLIERS = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}
_NUM = r"\d[\d.,]*[KMB]?"
_HASHTAG = re.compile(r"#(\w+)")
_URL = re.compile(r"https?://\S+")
_DASH = r"[—–-]"
_SUPPORTED_LANGUAGES = ("es", "en")


def _number(text: str | None) -> float | None:
    """'14.5K' -> 14500.0, '1,234' -> 1234.0; None when it is not a number."""
    if not text:
        return None
    match = re.fullmatch(r"([\d.]+)([KMB]?)", text.strip().replace(",", "").upper())
    if not match:
        return None
    try:
        return float(match.group(1)) * _MULTIPLIERS.get(match.group(2), 1)
    except ValueError:
        return None


def _count(text: str | None) -> int | None:
    value = _number(text)
    return None if value is None else round(value)


def _iso(value: object) -> str | None:
    """Date or datetime string -> naive UTC `YYYY-MM-DDTHH:MM:SS`; None when unparseable."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed.isoformat(timespec="seconds")


def _clean(text: str) -> str:
    return " ".join(text.split())


def _title(text: str) -> str:
    return _clean(text).strip('"').strip()[:TITLE_MAX]


def _hashtags(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for tag in _HASHTAG.findall(text):
        seen.setdefault(tag.lower())
    return list(seen)


def _normalize_language(value: object) -> str | None:
    """'es-419' -> 'es'; None when `value` is not a usable string."""
    if isinstance(value, list):
        value = value[0] if value else None
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip().lower().replace("_", "-").split("-")[0]


def _language(args: dict, own: object = None) -> str | None:
    """Language of the query (args), else the item's own, else 'en'.

    A declared language other than es/en yields None: the item is kept but left out of the
    language-scoped models downstream.
    """
    for candidate in (
        args.get("descriptionLanguage"),
        args.get("language"),
        args.get("videoTitleLanguage"),
        own,
    ):
        lang = _normalize_language(candidate)
        if lang:
            return lang if lang in _SUPPORTED_LANGUAGES else None
    return "en"


def _item(**fields) -> dict:
    row = {
        "platform": None,
        "url": None,
        "title": None,
        "owner": None,
        "views": None,
        "followers": None,
        "outlier_score": None,
        "views_per_hour": None,
        "published_at": None,
        "language": "en",
        "tags": [],
    }
    row.update(fields)
    return row


def _as_text(payload: object, key: str = "answer") -> str:
    """Raw string, or the `key` field of a JSON object / JSON string."""
    if isinstance(payload, str):
        if not payload.lstrip().startswith("{"):
            return payload
        try:
            payload = json.loads(payload)
        except ValueError:
            return payload
    if isinstance(payload, dict) and isinstance(payload.get(key), str):
        return payload[key]
    return ""


# -- Instagram / TikTok outlier search ---------------------------------------------------

_SECTION = re.compile(r"(?m)^##\s+(Instagram|TikTok)\s*$")
_BLOCK_START = re.compile(r"(?m)^(?=\*\*@)")
_HANDLE = re.compile(r"\*\*@([^*\s]+)\*\*\s*" + _DASH + r"\s*", re.S)
_STATS = re.compile(rf"(?m)^[ \t]+({_NUM})\s+views\b.*$")


def _parse_outlier_block(block: str, platform: str, language: str | None) -> dict | None:
    head = _HANDLE.match(block)
    stats = _STATS.search(block)
    if not (head and stats) or stats.start() < head.end():
        return None
    url = _URL.search(block, stats.end())
    views = _count(stats.group(1))
    if not url or views is None:
        return None
    line = stats.group(0)
    caption = block[head.end() : stats.start()]
    outlier = re.search(rf"\(({_NUM})x\s+their\s+median", line)
    followers = re.search(rf"({_NUM})\s+followers", line)
    posted = re.search(r"posted\s+(\d{4}-\d{2}-\d{2})", line)
    return _item(
        platform=platform,
        url=url.group(0).rstrip(".,)"),
        title=_title(caption),
        owner=head.group(1),
        views=views,
        followers=_count(followers.group(1)) if followers else None,
        outlier_score=_number(outlier.group(1)) if outlier else None,
        published_at=_iso(posted.group(1)) if posted else None,
        language=language,
        tags=_hashtags(caption),
    )


def _parse_outlier_search(payload: object, args: dict) -> list[dict]:
    text = payload if isinstance(payload, str) else _as_text(payload)
    language = _language(args)
    parts = _SECTION.split(text)
    items = []
    # split() with one capture group: [preamble, platform, body, platform, body, ...]
    for platform, body in zip(parts[1::2], parts[2::2], strict=False):
        for block in _BLOCK_START.split(body):
            if not block.startswith("**@"):
                continue
            item = _parse_outlier_block(block, platform.lower(), language)
            if item:
                items.append(item)
    return items


# -- TikTok trending sounds --------------------------------------------------------------

_SOUND_START = re.compile(r"(?m)^(?=\d+\.\s+\*\*\[)")
_SOUND_HEAD = re.compile(
    r"^\d+\.\s+\*\*\[(?P<name>.+?)\]\((?P<url>https?://[^)\s]+)\)\*\*\s+by\s+"
    r"(?P<artist>.*?)(?:\s+\([^()]*\))?\s*$",
    re.M,
)
_SOUND_STATS = re.compile(rf"({_NUM})\s+videos/day\s*\|\s*({_NUM})\s+views/hr")


def _parse_sounds(payload: object, args: dict) -> list[dict]:
    text = payload if isinstance(payload, str) else _as_text(payload)
    language = _language(args)
    items = []
    for block in _SOUND_START.split(text):
        head = _SOUND_HEAD.match(block)
        if not head:
            continue
        stats = _SOUND_STATS.search(block)
        artist = head.group("artist").strip()
        items.append(
            _item(
                platform="tiktok",
                url=head.group("url"),
                title=_title(f"sound: {head.group('name')} by {artist}"),
                owner=artist or None,
                views_per_hour=_number(stats.group(2)) if stats else None,
                language=language,
            )
        )
    return items


# -- Keyword research --------------------------------------------------------------------


def _percent(text: str | None) -> float | None:
    match = re.fullmatch(r"([+-]?[\d.,]+)\s*%", (text or "").strip())
    if not match:
        return None
    try:
        return float(match.group(1).replace(",", ""))
    except ValueError:
        return None


def _int_cell(text: str | None) -> int | None:
    try:
        return int(float((text or "").replace(",", "").strip()))
    except ValueError:
        return None


def _parse_keywords(payload: object, args: dict) -> list[dict]:
    text = payload if isinstance(payload, str) else _as_text(payload)
    fallback = _language(args)
    rows: list[dict] = []
    columns: list[str] | None = None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            columns = None
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if columns is None:
            lowered = [c.split("(")[0].strip().lower() for c in cells]
            columns = lowered if "keyword" in lowered else []
            continue
        if not columns or set("".join(cells)) <= set("-: "):
            continue
        row = dict(zip(columns, cells, strict=False))
        keyword = row.get("keyword", "").strip()
        if not keyword:
            continue
        rows.append(
            {
                "keyword": keyword,
                "language": _normalize_language(row.get("language")) or fallback,
                "volume": _int_cell(row.get("volume")),
                "competition": _int_cell(row.get("competition")),
                "growth_pct": _percent(row.get("periodpercentchange")),
            }
        )
    return rows


# -- vidIQ outliers (YouTube) ------------------------------------------------------------

_OUTLIER_START = re.compile(r"(?m)^(?=###\s+\d+\.\s)")


def _field(block: str, label: str) -> str:
    match = re.search(rf"(?m)^\s*-\s+\*\*{label}:\*\*\s*(.*)$", block)
    return match.group(1) if match else ""


def _parse_outliers(payload: object, args: dict) -> list[dict]:
    text = _as_text(payload)
    language = _language(args)
    items = []
    for block in _OUTLIER_START.split(text):
        title = re.match(r"###\s+\d+\.\s+(.*)", block)
        video = re.search(r"videoId\s+`([^`\s]+)`", _field(block, "Video"))
        if not title or not video:
            continue
        channel = _field(block, "Channel")
        perf = _field(block, "Performance")
        owner = re.search(r"channelId\s+`([^`\s]+)`", channel)
        subs = re.search(rf"({_NUM})\s+subscribers", channel)
        views = re.search(rf"({_NUM})\s+views\b(?!/)", perf)
        score = re.search(rf"({_NUM})x\s+breakout", perf)
        vph = re.search(rf"({_NUM})\s+views/hour", perf)
        published = re.search(r"published\s+(\d{4}-\d{2}-\d{2})", _field(block, "Details"))
        items.append(
            _item(
                platform="youtube",
                url=f"https://www.youtube.com/watch?v={video.group(1)}",
                title=_title(title.group(1)),
                owner=owner.group(1) if owner else None,
                views=_count(views.group(1)) if views else None,
                followers=_count(subs.group(1)) if subs else None,
                outlier_score=_number(score.group(1)) if score else None,
                views_per_hour=_number(vph.group(1)) if vph else None,
                published_at=_iso(published.group(1)) if published else None,
                language=language,
                tags=_hashtags(title.group(1)),
            )
        )
    return items


# -- vidIQ trending videos (YouTube) -----------------------------------------------------


def _int_value(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(value)


def _parse_trending(payload: object, args: dict) -> list[dict]:
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return []
    videos = payload.get("videos") if isinstance(payload, dict) else None
    if not isinstance(videos, list):
        return []
    items = []
    for video in videos:
        try:
            video_id = video["videoId"]
            if not isinstance(video_id, str) or not video_id:
                continue
            vph = video.get("vph")
            tags = video.get("videoTags")
            items.append(
                _item(
                    platform="youtube",
                    url=f"https://www.youtube.com/watch?v={video_id}",
                    title=_title(str(video.get("videoTitle") or "")),
                    owner=video.get("channelId"),
                    views=_int_value(video.get("viewCount")),
                    followers=_int_value(video.get("subscriberCount")),
                    views_per_hour=float(vph) if isinstance(vph, (int, float)) else None,
                    published_at=_iso(video.get("videoPublishedAt")),
                    language=_language(args, video.get("videoTitleLanguage")),
                    tags=[t for t in tags if isinstance(t, str)] if isinstance(tags, list) else [],
                )
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return items


# -- Entry point -------------------------------------------------------------------------

_ITEM_PARSERS = {
    "vidiq_instagram_tiktok_outlier_search": _parse_outlier_search,
    "vidiq_tiktok_trending_sound_search": _parse_sounds,
    "vidiq_outliers": _parse_outliers,
    "vidiq_trending_videos": _parse_trending,
}


def parse_vidiq(tool: str, payload: object, args: dict | None) -> dict:
    """Parse one raw vidIQ response: `{"items": [...], "keywords": [...]}`; never raises."""
    args = args if isinstance(args, dict) else {}
    try:
        if tool == "vidiq_keyword_research":
            return {"items": [], "keywords": _parse_keywords(payload, args)}
        if tool in _ITEM_PARSERS:
            return {"items": _ITEM_PARSERS[tool](payload, args), "keywords": []}
    except Exception:  # noqa: BLE001 - tolerant by contract: bad input yields no rows
        pass
    return {"items": [], "keywords": []}
