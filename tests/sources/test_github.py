import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx

from bscode_radar.bronze import bronze_path, write_bronze
from bscode_radar.seeds import Seeds
from bscode_radar.settings import load_settings
from bscode_radar.sources.github import GitHubClient, RateLimited, ingest_github

TOKEN = "TEST_GH_TOKEN_123"
BASE = "https://api.github.com"
FIXTURES = Path(__file__).parent.parent / "fixtures" / "github"
NOW = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)
SEEDS = Seeds(youtube={"es": [], "en": []}, github=["topic:self-hosted"])


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def repo(full_name: str, stars: int) -> dict:
    return {"full_name": full_name, "stargazers_count": stars}


@pytest.fixture
def settings(tmp_path):
    return load_settings({"BSCODE_DATA_DIR": str(tmp_path), "GITHUB_TOKEN": TOKEN})


@pytest.fixture
def http():
    with httpx.Client() as client:
        yield client


@pytest.fixture
def client(http):
    return GitHubClient(TOKEN, http)


def seed_search(settings, days_ago: int, items: list[dict], q: str) -> None:
    when = NOW - timedelta(days=days_ago)
    params = {"q": q, "sort": "stars", "order": "desc", "per_page": 50}
    payload = {"items": items}
    write_bronze(settings.bronze_dir, "github", "search_repositories", params, payload, when)


@respx.mock
def test_search_query_shape(settings, client):
    search = respx.get(f"{BASE}/search/repositories").respond(200, json=fixture("search"))
    respx.get(url__regex=rf"{BASE}/repos/.*").respond(200, json=fixture("repo"))
    result = ingest_github(settings, client, SEEDS, NOW)
    request = search.calls[0].request
    q = request.url.params["q"]
    assert q == "topic:self-hosted created:>2026-10-25 stars:>=10"
    assert request.url.params["sort"] == "stars"
    assert request.url.params["order"] == "desc"
    assert request.url.params["per_page"] == "50"
    assert request.headers["Accept"] == "application/vnd.github+json"
    assert request.headers["X-GitHub-Api-Version"] == "2022-11-28"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    # 1 search + 2 repo snapshots, all landed in bronze with token-free params
    assert result.files_written == 3
    path = bronze_path(
        settings.bronze_dir,
        "github",
        "search_repositories",
        {"q": q, "sort": "stars", "order": "desc", "per_page": 50},
        NOW.date(),
    )
    envelope = json.loads(path.read_text(encoding="utf-8"))
    assert envelope["endpoint"] == "search_repositories"
    assert TOKEN not in path.read_text(encoding="utf-8")


@respx.mock
def test_snapshots_from_recent_bronze(settings, client):
    seed_search(settings, 3, [repo("fake/recent-a", 900), repo("fake/recent-b", 100)], q="r")
    seed_search(settings, 20, [repo("fake/stale", 5000)], q="s")
    seed_search(settings, 14, [repo("fake/edge", 50)], q="e")
    respx.get(f"{BASE}/search/repositories").respond(200, json={"items": []})
    repos = respx.get(url__regex=rf"{BASE}/repos/.*").respond(200, json=fixture("repo"))
    result = ingest_github(settings, client, SEEDS, NOW)
    paths = sorted(call.request.url.path for call in repos.calls)
    assert paths == ["/repos/fake/edge", "/repos/fake/recent-a", "/repos/fake/recent-b"]
    assert result.files_written == 4  # search + 3 snapshots
    snap = bronze_path(
        settings.bronze_dir, "github", "repo", {"full_name": "fake/recent-a"}, NOW.date()
    )
    assert json.loads(snap.read_text(encoding="utf-8"))["params"] == {"full_name": "fake/recent-a"}


@respx.mock
def test_snapshot_limit_dedupe_and_sentinel(settings, client):
    seed_search(settings, 1, [repo("fake/a", 10), repo("fake/b", 300), repo("fake/c", 20)], q="1")
    seed_search(settings, 2, [repo("fake/a", 500)], q="2")  # duplicate keeps max stars
    sentinel = settings.bronze_dir / "github" / "_sentinel"
    sentinel.mkdir(parents=True)
    (sentinel / "sentinel.json").write_text("{}", encoding="utf-8")
    respx.get(f"{BASE}/search/repositories").respond(200, json={"items": []})
    repos = respx.get(url__regex=rf"{BASE}/repos/.*").respond(200, json=fixture("repo"))
    ingest_github(settings, client, SEEDS, NOW, snapshot_limit=2)
    assert sorted(c.request.url.path for c in repos.calls) == ["/repos/fake/a", "/repos/fake/b"]


@respx.mock
def test_rate_limited_stops(settings, client):
    seeds = Seeds(youtube={"es": [], "en": []}, github=["topic:a", "topic:b"])
    search = respx.get(f"{BASE}/search/repositories").respond(
        403, headers={"X-RateLimit-Remaining": "0"}, json={"message": "rate limit"}
    )
    repos = respx.get(url__regex=rf"{BASE}/repos/.*").respond(200, json=fixture("repo"))
    result = ingest_github(settings, client, seeds, NOW)
    assert search.call_count == 1
    assert repos.call_count == 0
    assert "rate_limit" in result.skipped
    assert result.files_written == 0


@respx.mock
def test_429_rate_limited_in_client(client):
    respx.get(f"{BASE}/rate").respond(429, headers={"X-RateLimit-Remaining": "0"})
    with pytest.raises(RateLimited):
        client.get("/rate")


@respx.mock
def test_plain_403_is_not_rate_limit(settings, client):
    respx.get(f"{BASE}/search/repositories").respond(
        403, headers={"X-RateLimit-Remaining": "12"}, json={}
    )
    result = ingest_github(settings, client, SEEDS, NOW)
    assert result.skipped == ["search:topic:self-hosted"]


@respx.mock
def test_failed_repo_is_skipped_and_run_continues(settings, client):
    respx.get(f"{BASE}/search/repositories").respond(200, json=fixture("search"))
    respx.get(f"{BASE}/repos/acme-demo/alpha-box").respond(404, json={})
    ok = respx.get(f"{BASE}/repos/acme-demo/beta-tool").respond(200, json=fixture("repo"))
    result = ingest_github(settings, client, SEEDS, NOW)
    assert result.skipped == ["repo:acme-demo/alpha-box"]
    assert ok.call_count == 1
    assert result.files_written == 2


@respx.mock
def test_failure_warning_names_the_target(settings, client, caplog):
    respx.get(f"{BASE}/search/repositories").respond(200, json=fixture("search"))
    respx.get(f"{BASE}/repos/acme-demo/alpha-box").respond(404, json={})
    respx.get(f"{BASE}/repos/acme-demo/beta-tool").respond(200, json=fixture("repo"))
    with caplog.at_level("WARNING"):
        ingest_github(settings, client, SEEDS, NOW)
    assert "status=404" in caplog.text
    assert "target=acme-demo/alpha-box" in caplog.text
    assert TOKEN not in caplog.text


@respx.mock
def test_no_token_sends_no_auth_header(settings, http):
    anon = GitHubClient(None, http)
    search = respx.get(f"{BASE}/search/repositories").respond(200, json=fixture("search"))
    respx.get(url__regex=rf"{BASE}/repos/.*").respond(200, json=fixture("repo"))
    ingest_github(settings, anon, SEEDS, NOW)
    assert "Authorization" not in search.calls[0].request.headers


@respx.mock
def test_second_run_same_day_makes_no_calls(settings, client):
    search = respx.get(f"{BASE}/search/repositories").respond(200, json=fixture("search"))
    repos = respx.get(url__regex=rf"{BASE}/repos/.*").respond(200, json=fixture("repo"))
    ingest_github(settings, client, SEEDS, NOW)
    calls = search.call_count + repos.call_count
    again = ingest_github(settings, client, SEEDS, NOW + timedelta(hours=2))
    assert search.call_count + repos.call_count == calls
    assert again.files_written == 0
    assert again.skipped == []


@respx.mock
def test_transport_error_skips_without_leaking(settings, client, caplog):
    respx.get(f"{BASE}/search/repositories").mock(side_effect=httpx.ConnectError("boom " + TOKEN))
    with caplog.at_level("DEBUG"):
        result = ingest_github(settings, client, SEEDS, NOW)
    assert result.skipped == ["search:topic:self-hosted"]
    assert TOKEN not in caplog.text
