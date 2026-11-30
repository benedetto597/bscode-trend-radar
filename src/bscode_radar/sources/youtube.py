"""YouTube Data API v3 connector: quota-guarded calls landing raw responses in bronze."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta

import httpx

from bscode_radar.bronze import bronze_path, write_bronze
from bscode_radar.ledger import Ledger
from bscode_radar.seeds import Seeds, rotate
from bscode_radar.settings import Settings
from bscode_radar.sources import IngestResult

log = logging.getLogger(__name__)

SOURCE = "youtube"
BASE_URL = "https://www.googleapis.com/youtube/v3/"
REGIONS = {"MX": "es", "CO": "es", "AR": "es", "ES": "es", "US": "en"}
# 27 (Education) is omitted: mostPopular answers 404 for it in every configured region.
CATEGORIES = ("28", "10")
COSTS = {"videos.list": 1, "channels.list": 1, "search.list": 100}
QUOTA_REASONS = frozenset({"quotaExceeded", "dailyLimitExceeded"})
VIDEO_PARTS = "snippet,statistics,contentDetails"
BATCH = 50


class QuotaExceeded(Exception):
    """The local daily unit cap would be exceeded by this call."""


class YouTubeAPIError(Exception):
    """API or transport failure. Carries no URL (the request URL contains the API key)."""

    def __init__(self, method: str, status: int, reason: str):
        super().__init__(f"{method} failed: status={status} reason={reason}")
        self.method = method
        self.status = status
        self.reason = reason

    @property
    def is_quota(self) -> bool:
        return self.status == 403 and self.reason in QUOTA_REASONS


def _error_reason(response: httpx.Response) -> str:
    try:
        errors = response.json()["error"]["errors"]
        return str(errors[0]["reason"])
    except (ValueError, KeyError, IndexError, TypeError):
        return "unknown"


class YouTubeClient:
    def __init__(self, api_key: str, ledger: Ledger, daily_cap: int, http: httpx.Client):
        self._api_key = api_key
        self.ledger = ledger
        self.daily_cap = daily_cap
        self.http = http

    def call(self, method: str, params: dict, now: datetime) -> dict:
        cost = COSTS[method]
        if self.ledger.youtube_units_on(now) + cost > self.daily_cap:
            raise QuotaExceeded(f"{method} would exceed the daily cap of {self.daily_cap} units")
        url = BASE_URL + method.split(".")[0]
        try:
            response = self.http.get(url, params={**params, "key": self._api_key})
        except httpx.HTTPError as exc:
            # str(exc) may embed the request URL (and so the key): keep only the class name.
            raise YouTubeAPIError(method, 0, type(exc).__name__) from None
        self.ledger.record_youtube(method, cost, now)  # errors still cost quota
        if response.status_code >= 400:
            raise YouTubeAPIError(method, response.status_code, _error_reason(response))
        try:
            return response.json()
        except ValueError:
            raise YouTubeAPIError(method, response.status_code, "invalid_json") from None


class _Quota(Exception):
    """Internal: stop every remaining call."""


class _Ingest:
    def __init__(self, settings: Settings, client: YouTubeClient, now: datetime):
        self.settings = settings
        self.client = client
        self.now = now
        self.day = now.astimezone(UTC).date()
        self.result = IngestResult()

    def fetch(self, method: str, params: dict, context_language: str | None = None) -> dict | None:
        """Return the payload (from today's bronze file or the API); None if the call failed."""
        envelope_params = dict(params)
        if context_language is not None:
            envelope_params["context_language"] = context_language
        path = bronze_path(self.settings.bronze_dir, SOURCE, method, envelope_params, self.day)
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["payload"]
        try:
            payload = self.client.call(method, params, self.now)
        except QuotaExceeded:
            raise _Quota from None
        except YouTubeAPIError as exc:
            if exc.status:
                self.result.units_used += COSTS[method]
            log.warning("%s failed: status=%s reason=%s", method, exc.status, exc.reason)
            if exc.is_quota:
                raise _Quota from None
            return None
        self.result.units_used += COSTS[method]
        write_bronze(self.settings.bronze_dir, SOURCE, method, envelope_params, payload, self.now)
        self.result.files_written += 1
        return payload


def _batches(ids: list[str]) -> Iterable[tuple[int, list[str]]]:
    for i in range(0, len(ids), BATCH):
        yield i // BATCH, ids[i : i + BATCH]


def _unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _video_ids(search_payload: dict) -> list[str]:
    return [
        item["id"]["videoId"]
        for item in search_payload.get("items", [])
        if isinstance(item.get("id"), dict) and item["id"].get("videoId")
    ]


def _channel_ids(videos_payload: dict) -> list[str]:
    return [
        item["snippet"]["channelId"]
        for item in videos_payload.get("items", [])
        if item.get("snippet", {}).get("channelId")
    ]


def ingest_youtube(
    settings: Settings,
    client: YouTubeClient,
    seeds: Seeds,
    now: datetime,
    searches_per_day: int = 30,
    regions: Mapping[str, str] = REGIONS,
    categories: Iterable[str] = CATEGORIES,
) -> IngestResult:
    run = _Ingest(settings, client, now)
    try:
        _run(run, seeds, searches_per_day, regions, tuple(categories))
    except _Quota:
        run.result.skipped.append("quota")
    return run.result


def _run(
    run: _Ingest,
    seeds: Seeds,
    searches_per_day: int,
    regions: Mapping[str, str],
    categories: tuple[str, ...],
) -> None:
    skipped = run.result.skipped
    channel_ids: list[str] = []

    # 1. most popular charts per region x category
    for region, lang in regions.items():
        for cat in categories:
            params = {
                "part": VIDEO_PARTS,
                "chart": "mostPopular",
                "maxResults": BATCH,
                "regionCode": region,
                "videoCategoryId": cat,
            }
            payload = run.fetch("videos.list", params, context_language=lang)
            if payload is None:
                skipped.append(f"mostPopular:{region}:{cat}")
                continue
            channel_ids += _channel_ids(payload)

    # 2. searches, split evenly between es and en
    published_after = (run.day - timedelta(days=7)).isoformat() + "T00:00:00Z"
    n_es = searches_per_day // 2
    plan = [("es", n_es), ("en", searches_per_day - n_es)]
    video_ids: list[str] = []
    for lang, n in plan:
        for seed in rotate(seeds.youtube.get(lang, []), run.day, n):
            params = {
                "part": "id",
                "type": "video",
                "order": "viewCount",
                "maxResults": BATCH,
                "publishedAfter": published_after,
                "relevanceLanguage": lang,
                "q": seed,
            }
            payload = run.fetch("search.list", params, context_language=lang)
            if payload is None:
                skipped.append(f"search:{lang}:{seed}")
                continue
            video_ids += _video_ids(payload)

    # 3. statistics for search hits
    for i, batch in _batches(_unique(video_ids)):
        params = {"part": VIDEO_PARTS, "id": ",".join(batch)}
        payload = run.fetch("videos.list", params)
        if payload is None:
            skipped.append(f"videos:{i}")
            continue
        channel_ids += _channel_ids(payload)

    # 4. channel statistics for every channel seen today
    for i, batch in _batches(sorted(set(channel_ids))):
        params = {"part": "statistics", "id": ",".join(batch)}
        if run.fetch("channels.list", params) is None:
            skipped.append(f"channels:{i}")
