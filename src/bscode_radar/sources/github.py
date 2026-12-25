"""GitHub REST connector: new repos by seed plus daily star snapshots (official API only)."""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx

from bscode_radar.bronze import bronze_path, write_bronze
from bscode_radar.seeds import Seeds
from bscode_radar.settings import Settings
from bscode_radar.sources import IngestResult

log = logging.getLogger(__name__)

SOURCE = "github"
BASE_URL = "https://api.github.com"
API_VERSION = "2022-11-28"
SEARCH_WINDOW_DAYS = 30
SNAPSHOT_LOOKBACK_DAYS = 14
MIN_STARS = 10
PER_PAGE = 50


class RateLimited(Exception):
    """The GitHub rate limit is exhausted; stop all remaining calls."""


class GitHubAPIError(Exception):
    """API or transport failure. Carries only the status, never the URL or token."""

    def __init__(self, status: int, reason: str):
        super().__init__(f"github request failed: status={status} reason={reason}")
        self.status = status
        self.reason = reason


class GitHubClient:
    def __init__(self, token: str | None, http: httpx.Client):
        self._token = token
        self.http = http

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def get(self, path: str, params: dict | None = None) -> dict:
        try:
            response = self.http.get(BASE_URL + path, params=params, headers=self._headers())
        except httpx.HTTPError as exc:
            # str(exc) may embed request details: keep only the class name.
            raise GitHubAPIError(0, type(exc).__name__) from None
        if (
            response.status_code in (403, 429)
            and response.headers.get("X-RateLimit-Remaining") == "0"
        ):
            raise RateLimited("GitHub rate limit exhausted")
        if response.status_code >= 400:
            raise GitHubAPIError(response.status_code, "http_error")
        try:
            return response.json()
        except ValueError:
            raise GitHubAPIError(response.status_code, "invalid_json") from None


class _Ingest:
    def __init__(self, settings: Settings, client: GitHubClient, now: datetime):
        self.settings = settings
        self.client = client
        self.now = now
        self.day = now.astimezone(UTC).date()
        self.result = IngestResult()

    def fetch(
        self, endpoint: str, path: str, envelope_params: dict, call_params: dict | None = None
    ) -> dict | None:
        """Return the payload (from today's bronze file or the API); None if the call failed."""
        file = bronze_path(self.settings.bronze_dir, SOURCE, endpoint, envelope_params, self.day)
        if file.exists():
            return json.loads(file.read_text(encoding="utf-8"))["payload"]
        try:
            payload = self.client.get(path, call_params)
        except GitHubAPIError as exc:
            target = envelope_params.get("full_name") or envelope_params.get("q")  # public names
            log.warning(
                "github %s failed: status=%s reason=%s target=%s",
                endpoint,
                exc.status,
                exc.reason,
                target,
            )
            return None
        write_bronze(self.settings.bronze_dir, SOURCE, endpoint, envelope_params, payload, self.now)
        self.result.files_written += 1
        return payload


def _recent_day_dirs(github_dir: Path, today: date) -> list[Path]:
    cutoff = today - timedelta(days=SNAPSHOT_LOOKBACK_DAYS)
    dirs = []
    if not github_dir.is_dir():
        return dirs
    for entry in github_dir.iterdir():
        try:
            day = date.fromisoformat(entry.name)
        except ValueError:
            continue  # _sentinel and anything that is not a date
        if entry.is_dir() and day >= cutoff:
            dirs.append(entry)
    return sorted(dirs)


def _envelope_repos(envelope: dict) -> list[dict]:
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        return []
    if envelope.get("endpoint") == "search_repositories":
        items = payload.get("items")
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    if envelope.get("endpoint") == "repo":
        return [payload]
    return []


def _top_repos(settings: Settings, today: date, limit: int) -> list[str]:
    """full_names found in the last 14 days of bronze, by max stars seen, top `limit`."""
    stars: dict[str, int] = {}
    for day_dir in _recent_day_dirs(settings.bronze_dir / SOURCE, today):
        for file in sorted(day_dir.glob("*.json")):
            try:
                envelope = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(envelope, dict):
                continue
            for item in _envelope_repos(envelope):
                name = item.get("full_name")
                count = item.get("stargazers_count")
                if not isinstance(name, str) or not isinstance(count, int):
                    continue
                stars[name] = max(stars.get(name, count), count)
    ranked = sorted(stars, key=lambda name: (-stars[name], name))
    return ranked[:limit]


def ingest_github(
    settings: Settings,
    client: GitHubClient,
    seeds: Seeds,
    now: datetime,
    snapshot_limit: int = 100,
) -> IngestResult:
    run = _Ingest(settings, client, now)
    skipped = run.result.skipped
    created_after = (run.day - timedelta(days=SEARCH_WINDOW_DAYS)).strftime("%Y-%m-%d")
    try:
        for seed in seeds.github:
            params = {
                "q": f"{seed} created:>{created_after} stars:>={MIN_STARS}",
                "sort": "stars",
                "order": "desc",
                "per_page": PER_PAGE,
            }
            if run.fetch("search_repositories", "/search/repositories", params, params) is None:
                skipped.append(f"search:{seed}")
        for full_name in _top_repos(settings, run.day, snapshot_limit):
            if run.fetch("repo", f"/repos/{full_name}", {"full_name": full_name}) is None:
                skipped.append(f"repo:{full_name}")
    except RateLimited:
        skipped.append("rate_limit")
    return run.result
