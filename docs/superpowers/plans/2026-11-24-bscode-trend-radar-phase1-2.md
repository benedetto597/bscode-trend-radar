# bscode-trend-radar (Phases 1–2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a free, ToS-compliant trend radar that ingests YouTube + GitHub (phase 1) and TikTok/Instagram via a budgeted weekly vidIQ batch (phase 2), scores ideas in a DuckDB/dbt medallion warehouse, and writes them weekly into the shared SQLite `ideas` table plus a local Markdown/HTML report.

**Architecture:** Python connectors write immutable JSON envelopes to `bronze/<source>/<YYYY-MM-DD>/`. dbt-duckdb rebuilds the warehouse fully from bronze on each run (staging → silver → gold), so the purge only has to delete bronze. A Python exporter turns `gold.idea_candidates`/`gold.idea_evidence` into contract rows; Jinja2 renders the report. Typer CLI `radar` orchestrates; Windows Task Scheduler runs daily, a local Claude Code scheduled task runs the weekly vidIQ batch.

**Tech Stack:** Python 3.13, dbt-core 1.12 + dbt-duckdb 1.11, duckdb, httpx (+respx for tests), Typer, Jinja2, PyYAML, python-dotenv, tzdata, pytest, ruff. venv + pip (no uv on the machine).

**Spec:** `docs/superpowers/specs/2026-11-23-bscode-trend-radar-design.md` (+ contract: §7 of `C:\Users\bened\Documents\Emprendimiento\BSCode\docs\superpowers\specs\2026-11-23-bscode-relaunch-design.md`).

**Out of scope (separate plans later):** Phase 3 IG Graph Hashtag Search (after Meta App Review), phase 4 FB Page Insights, phase 5 TikTok Display API + YouTube Analytics.

## Global Constraints
- Contract DB: `$BSCODE_DATA_DIR/bscode.db`, `BSCODE_DATA_DIR` default `C:\Users\bened\Documents\Repositorios\bscode-data`; radar data in `RADAR_DATA_DIR` default `%BSCODE_DATA_DIR%\radar`. No data inside the repo.
- `ideas` columns exactly: `id TEXT PK, created_at TEXT, platform TEXT, content_line TEXT, language TEXT, title_hint TEXT, keywords TEXT, evidence TEXT, score REAL, status TEXT`. platform ∈ youtube/tiktok/instagram/facebook/github/multi; content_line ∈ educacion/lyrics/productos/repos; language ∈ es/en; status ∈ new/selected/used/discarded. Open with `journal_mode=WAL`, `busy_timeout=5000`.
- Radar writes `ideas` only in the weekly run; only touches rows with `status='new'`; ≤10 per content_line × language × ISO week; suppress topics with selected/used/discarded in last 8 weeks.
- `id = uuid5(NS, f"{content_line}|{language}|{topic_key}|{iso_week}")`, `NS = uuid5(NAMESPACE_DNS, "bscode-trend-radar")`, iso_week like `2026-W48`.
- `evidence` = JSON array of `{"type":"url","platform","url"}`, `{"type":"metric","platform","name","value","observed_at"}`, `{"type":"score","components":{velocity,outlier,fit,competition,freshness}}`.
- Retention: YouTube public data (bronze youtube/*, vidIQ `outliers`/`trending_videos`/`youtube_search` responses, reports) deleted after 30 days; ideas older than 30 days lose `metric` elements with `platform="youtube"`.
- YouTube quota: own ledger, PT day (`America/Los_Angeles`), cap default 5000 units/day; costs videos.list=1, channels.list=1, search.list=100.
- vidIQ: 130 credits/cycle hard cap (cycle resets on day 14), weekly target 30 (6 calls × 5); cache TTL 7 days trend tools, 90 days `keyword_research`; never call a tool not in the plan.
- Scoring weights default: velocity 0.30, outlier 0.25, fit 0.20, competition 0.15, freshness 0.10; `multi` bonus +5; cap 100. Item metrics aggregate per topic as mean of top-3 items.
- Secrets only in `.env` (gitignored) / GitHub Secrets. API keys never in bronze params, logs, fixtures or commits. Commit identity: `Edgar Benedetto <54255731+benedetto597@users.noreply.github.com>` (already configured locally). Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Code, comments, README in English. MIT license.
- No scraping; only official APIs + vidIQ MCP + human-made CSVs in `manual/`.

## Review Focus
1. **First run / a source with no bronze files yet** (e.g. no vidIQ yet) → `dbt build` must still succeed with zero rows for that source. Test in Task 6.
2. **Secrets leaking via URLs** (YouTube key is a query param) → bronze `params` never contain `key`, httpx/httpcore loggers set to WARNING, errors re-raised without URL. Test in Task 4.
3. **Daily run fired twice the same day** (missed-run catch-up + manual) → second run spends 0 YouTube units for calls whose bronze file already exists today. Test in Task 4.
4. **Region/category not served by `chart=mostPopular`** (HTTP 400/404) → skipped and listed in `IngestResult.skipped`, run continues. Test in Task 4.
5. **Weekly export re-run in the same week after Edgar changed statuses** → no duplicates, locked rows untouched, still ≤10 `new` per bucket, stale `new` rows of this week removed. Test in Task 8.

---

### Task 1: Scaffold, settings, CI

**Files:**
- Create: `pyproject.toml`, `LICENSE` (MIT, "Copyright (c) 2026 Edgar Benedetto"), `.gitignore` (`.env`, `.venv/`, `__pycache__/`, `transform/target/`, `transform/logs/`, `transform/dbt_packages/`, `*.duckdb`, `*.db`), `.env.example`, `src/bscode_radar/__init__.py`, `src/bscode_radar/settings.py`, `.github/workflows/ci.yml`
- Test: `tests/test_settings.py`

**Interfaces:**
- Produces:
  - `Settings` (frozen dataclass): `bscode_data_dir: Path, radar_data_dir: Path, youtube_api_key: str|None, github_token: str|None, youtube_daily_unit_cap: int = 5000, vidiq_cycle_credit_cap: int = 130, vidiq_weekly_target: int = 30, vidiq_cycle_reset_day: int = 14`; properties `contract_db` (=`bscode_data_dir/"bscode.db"`), `bronze_dir`, `warehouse_path` (`warehouse.duckdb`), `ledger_path` (`ledgers/ledger.db`), `reports_dir`, `manual_dir`, `logs_dir`, `vidiq_plan_path` (`vidiq_plan.json`), all under `radar_data_dir`.
  - `load_settings(env: Mapping[str, str] | None = None) -> Settings` — reads `.env` via python-dotenv when `env is None`; env names `BSCODE_DATA_DIR, RADAR_DATA_DIR, YOUTUBE_API_KEY, GITHUB_TOKEN, RADAR_YT_DAILY_UNITS, RADAR_VIDIQ_CYCLE_CAP`. If `GITHUB_TOKEN` missing, fall back to `gh auth token` output (subprocess, `check=False`, never logged); `None` if that fails.
  - `configure_logging(logs_dir: Path) -> None` — file + console, httpx/httpcore at WARNING.

- [ ] **Step 1:** `pyproject.toml`: project `bscode-trend-radar`, `requires-python = ">=3.13"`, deps `dbt-core>=1.12,<1.13`, `dbt-duckdb>=1.11,<1.12`, `duckdb`, `httpx`, `typer`, `jinja2`, `pyyaml`, `python-dotenv`, `tzdata`; dev extra `pytest`, `respx`, `ruff`; script `radar = "bscode_radar.cli:app"`; src layout; ruff line-length 100, pytest `testpaths=["tests"]`. `.env.example` lists every env var with empty/placeholder values and comments on where to get each key.
- [ ] **Step 2: Failing tests** `test_defaults_derive_from_bscode_dir` (env `{"BSCODE_DATA_DIR": str(tmp)}` → `radar_data_dir == tmp/"radar"`, `contract_db == tmp/"bscode.db"`), `test_overrides` (`RADAR_YT_DAILY_UNITS="100"` → 100), `test_missing_keys_are_none` (env without keys and `gh` unavailable via monkeypatched `shutil.which` → `youtube_api_key is None`).
- [ ] **Step 3:** `python -m venv .venv; .venv\Scripts\pip install -e .[dev]`; run `pytest tests/test_settings.py -v` → FAIL (import error).
- [ ] **Step 4:** Implement `settings.py`. Run → PASS.
- [ ] **Step 5:** `ci.yml`: ubuntu-latest, Python 3.13, `pip install -e .[dev]`, `ruff check .`, `ruff format --check .`, `pytest -q`; job `secrets-scan` downloading pinned gitleaks 8.30.1 binary and running `gitleaks detect --no-banner` (not gitleaks-action). Run `ruff check . && ruff format --check .` locally → clean.
- [ ] **Step 6:** Commit `chore: scaffold package, settings and CI`.

### Task 2: Contract database

**Files:** Create `src/bscode_radar/contract.py`; Test `tests/test_contract.py`

**Interfaces:**
- Produces: `IDEAS_COLUMNS: tuple[str, ...]` (order as Global Constraints); `connect_contract(path: Path) -> sqlite3.Connection` (creates parent dir, sets WAL + busy_timeout 5000, `CREATE TABLE IF NOT EXISTS ideas(...)` with CHECK constraints on platform/content_line/language/status, `row_factory=sqlite3.Row`).

- [ ] **Step 1: Failing tests:** `test_schema_matches_contract` (`PRAGMA table_info(ideas)` names/types == contract, `id` is pk), `test_wal_and_timeout` (`PRAGMA journal_mode` == `"wal"`, `PRAGMA busy_timeout` == 5000), `test_idempotent_and_preserves_rows` (connect twice, row inserted in first survives), `test_rejects_bad_enum` (insert `platform="x"` → `sqlite3.IntegrityError`).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: shared ideas contract database`.

### Task 3: Bronze store and ledger

**Files:** Create `src/bscode_radar/bronze.py`, `src/bscode_radar/ledger.py`; Test `tests/test_bronze.py`, `tests/test_ledger.py`

**Interfaces:**
- Produces (bronze):
  - `SOURCES = ("youtube", "github", "vidiq", "manual")`, `SENTINEL_SOURCE = "__sentinel__"`.
  - `bronze_key(source: str, endpoint: str, params: dict) -> str` — first 16 hex of sha256 of `json.dumps([source, endpoint, params], sort_keys=True, separators=(",", ":"))`.
  - `bronze_path(bronze_dir: Path, source: str, endpoint: str, params: dict, day: date) -> Path` → `bronze_dir/source/YYYY-MM-DD/{endpoint_slug}-{key}.json` (endpoint `.`/`/` → `_`).
  - `write_bronze(bronze_dir, source, endpoint, params, payload, observed_at: datetime) -> Path` — envelope `{"source","endpoint","params","observed_at" (ISO UTC),"payload"}`; raises `ValueError` if any params key in `{"key","access_token","token"}`; no-op if file exists.
  - `ensure_sentinels(bronze_dir: Path, manual_dir: Path) -> None` — writes `bronze_dir/<source>/_sentinel/sentinel.json` with `source="__sentinel__"`, `payload={}` for every source, and `manual_dir/_sentinel.csv` (header row + one row with `platform="__sentinel__"`).
- Produces (ledger, SQLite at `ledger_path`):
  - `Ledger(path: Path)`; `record_youtube(method: str, units: int, at: datetime) -> None`; `youtube_units_on(at: datetime) -> int` (sum for the PT calendar day of `at`).
  - `record_vidiq(call_key: str, tool: str, credits: int, balance_before: int|None, balance_after: int|None, at: datetime) -> None`; `cycle_start(at: datetime, reset_day: int = 14) -> datetime` (UTC, latest day-`reset_day` 00:00 UTC ≤ `at`); `vidiq_credits_in_cycle(at, reset_day=14) -> int`; `vidiq_called_since(call_key: str, since: datetime) -> bool`.

- [ ] **Step 1: Failing tests:** `test_write_is_idempotent` (second write returns same path, content unchanged), `test_rejects_secret_params` (`params={"key": "x"}` → ValueError), `test_sentinels_created` (all 4 dirs + csv exist), `test_youtube_units_pt_day` (records at `2026-11-24T07:30Z` and `2026-11-24T08:30Z` fall on different PT days → `youtube_units_on(08:30Z)` counts only the second), `test_cycle_start_boundary` (`at=2026-12-14T00:00Z` → cycle start 2026-12-14; `at=2026-12-13T23:59Z` → 2026-11-14), `test_called_since`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement (zoneinfo `America/Los_Angeles`; tzdata dependency makes it work on Windows). **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: bronze envelope store and quota ledger`.

### Task 4: YouTube connector

**Files:** Create `src/bscode_radar/seeds.py`, `src/bscode_radar/sources/__init__.py`, `src/bscode_radar/sources/youtube.py`, `config/seeds.yaml`; Test `tests/sources/test_youtube.py`, fixtures `tests/fixtures/youtube/{most_popular,search,videos,channels}.json` (hand-trimmed real-shaped responses, fake ids, no personal data).

**Interfaces:**
- Consumes: `write_bronze`, `bronze_path`, `Ledger`, `Settings`.
- Produces:
  - `Seeds` dataclass `youtube: dict[str, list[str]]` (keys `es`,`en`), `github: list[str]`; `load_seeds(path: Path = Path("config/seeds.yaml")) -> Seeds`; `rotate(items: list[str], day: date, n: int) -> list[str]` (deterministic window starting at `day.toordinal() * n % len(items)`, wraps).
  - `REGIONS = {"MX": "es", "CO": "es", "AR": "es", "ES": "es", "US": "en"}`, `CATEGORIES = ("27", "28", "10")`, `COSTS = {"videos.list": 1, "channels.list": 1, "search.list": 100}`.
  - `class QuotaExceeded(Exception)`; `class YouTubeClient(api_key: str, ledger: Ledger, daily_cap: int, http: httpx.Client)` with `call(method: str, params: dict, now: datetime) -> dict` — raises `QuotaExceeded` before the request if `ledger.youtube_units_on(now) + cost > cap`; records units after any HTTP response (errors still cost); base URL `https://www.googleapis.com/youtube/v3/`; key added only to the outgoing request.
  - `@dataclass IngestResult: files_written: int = 0; units_used: int = 0; skipped: list[str]`.
  - `ingest_youtube(settings: Settings, client: YouTubeClient, seeds: Seeds, now: datetime, searches_per_day: int = 30) -> IngestResult` — order: (1) `videos.list chart=mostPopular part=snippet,statistics,contentDetails maxResults=50 regionCode videoCategoryId` for REGIONS×CATEGORIES, params carry `context_language`; (2) `search.list part=id type=video order=viewCount maxResults=50 publishedAfter=now-7d relevanceLanguage=<lang> q=<seed>` for `rotate` of seeds split evenly es/en; (3) `videos.list id=<≤50 ids>` for search hits; (4) `channels.list part=statistics id=<≤50>` for all channel ids seen today. Before each call, skip if `bronze_path(...)` for today exists. HTTP 400/403-`quotaExceeded`/404 on mostPopular → append `"mostPopular:{region}:{cat}"` to `skipped`; `QuotaExceeded` → stop remaining calls, append `"quota"`.
- `config/seeds.yaml`: ≥15 es and ≥15 en YouTube seeds spread over the 4 lines (e.g. "explicación algoritmos animados", "how transformers work", "letra en código", "lyrics as code", "regalo web san valentín", "open source alternative to"), ≥10 GitHub seeds (e.g. `topic:self-hosted`, `topic:open-source-alternative`, `topic:manim`). Edgar reviews.

- [ ] **Step 1: Failing tests (respx):** `test_most_popular_writes_envelopes_with_context_language`, `test_search_then_stats_and_channels` (search ids → one `videos.list` with comma-joined ids, one `channels.list`), `test_units_recorded` (1 search + 1 videos + 1 channels with 1 region/1 cat → 103 units today), `test_quota_cap_stops_before_request` (cap 50 → no search request sent, `"quota" in skipped`), `test_unavailable_chart_skipped` (mostPopular 404 → skipped contains `"mostPopular:MX:10"`, other calls proceed), `test_second_run_same_day_spends_nothing` (Review Focus 3), `test_api_key_never_persisted` (Review Focus 2: grep all bronze files and the log file for the key string → absent; `logging.getLogger("httpx").level >= WARNING`), `test_rotate_deterministic_and_wraps`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: YouTube Data API connector with quota guard`.

### Task 5: GitHub connector

**Files:** Create `src/bscode_radar/sources/github.py`; Test `tests/sources/test_github.py`, fixtures `tests/fixtures/github/{search,repo}.json`.

**Interfaces:**
- Consumes: `write_bronze`, `bronze_path`, `Seeds`, `IngestResult`.
- Produces: `class RateLimited(Exception)`; `class GitHubClient(token: str|None, http: httpx.Client)` with `get(path: str, params: dict | None = None) -> dict` (headers `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`, bearer token if present; 403/429 with `X-RateLimit-Remaining: 0` → `RateLimited`); `ingest_github(settings, client, seeds, now, snapshot_limit: int = 100) -> IngestResult` — (1) per seed `GET /search/repositories q="{seed} created:>{now-30d:%Y-%m-%d} stars:>=10" sort=stars order=desc per_page=50` → endpoint `search_repositories`; (2) snapshot `GET /repos/{full_name}` → endpoint `repo` for the top `snapshot_limit` repos by stars found in bronze github files of the last 14 days. Skip-if-exists per call as in Task 4. `RateLimited` → stop, `"rate_limit"` in skipped.

- [ ] **Step 1: Failing tests:** `test_search_query_shape` (q contains `created:>2026-10-25` for now=2026-11-24), `test_snapshots_from_recent_bronze` (two search files 3 and 20 days old → only the 3-day one's repos snapshotted), `test_rate_limited_stops`, `test_no_token_sends_no_auth_header`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat: GitHub search and star snapshot connector`.

### Task 6: dbt project — staging and silver

**Files:**
- Create: `transform/dbt_project.yml` (name `radar`, vars `bronze_dir`, `manual_dir`, weights), `transform/profiles.yml` (duckdb, `path: "{{ env_var('RADAR_WAREHOUSE') }}"`), `transform/macros/bronze.sql`, `transform/seeds/stopwords.csv` (`word,language`; ES+EN common words), `transform/seeds/line_keywords.csv` (`content_line,language,keyword,weight`; ≥8 keywords per line×language, Edgar reviews), `transform/models/staging/{stg_youtube__videos,stg_youtube__channels,stg_github__repos}.sql` + `_staging.yml`, `transform/models/silver/{items,item_terms,topics}.sql` + `_silver.yml`, `src/bscode_radar/warehouse.py`
- Test: `tests/test_warehouse.py`, fixture tree `tests/fixtures/bronze/` (envelopes built from Task 4/5 fixtures), dbt unit tests in `_silver.yml`.

**Interfaces:**
- Produces:
  - macro `bronze(source)` → `select * from read_json('{{ var("bronze_dir") }}/{{ source }}/*/*.json', columns={source:'VARCHAR', endpoint:'VARCHAR', params:'JSON', observed_at:'TIMESTAMP', payload:'JSON'}) where source <> '__sentinel__'` (the sentinel guarantees the glob always matches).
  - `items` (one row per item, latest observation): `item_id, source, platform, url, title, language ('es'|'en'), published_at, observed_at, iso_week, views, likes, comments, owner_id, owner_followers, stars, velocity (views/hour since publish, or GitHub stars/day = delta between last two snapshots ≥20h apart, else stars/age_days), outlier_raw (views / greatest(owner_followers,1); NULL for GitHub)`. YouTube language: `defaultAudioLanguage`→`defaultLanguage` prefix es/en, else `params.context_language`. GitHub language `en`.
  - `item_terms`: `item_id, term, term_kind ('ngram'|'tag')` — normalized `lower(strip_accents(...))`, non-alnum → space; 2–3-grams from title, plus YouTube tags and GitHub topics as `tag`; drop terms all of whose words are stopwords.
  - `topics`: `topic_key, content_line, language, iso_week, fit (0–1), n_items, n_channels, platforms (list)` — item line = best `line_keywords` match (term contains keyword, weight max); candidates = `tag` or `ngram` with support ≥2 items in the same language+week, plus for GitHub `topic_key = 'repo:' || full_name` (support 1, line `repos`); collapse a candidate when a longer candidate containing it covers ≥80% of its items; topic `content_line` = majority line of its items; unmatched topics dropped.
  - `run_dbt(settings: Settings, args: list[str], extra_vars: dict | None = None) -> None` — in-process `dbtRunner().invoke(["--project-dir","transform","--profiles-dir","transform", *args, "--vars", json])` with env `RADAR_WAREHOUSE`; calls `ensure_sentinels` first; raises `RuntimeError` on failure.

- [ ] **Step 1: Failing tests:** dbt unit tests `test_items_language_fallback`, `test_item_terms_strip_accents_and_stopwords` ("¿Cómo funciona la Red Neuronal?" → contains `red neuronal`, not `la red`), `test_topics_collapse_subsumed`, `test_github_repo_topic`; pytest `test_build_on_fixtures` (run_dbt `build` on `tests/fixtures/bronze` into tmp warehouse → `items` > 0), `test_build_with_empty_bronze` (Review Focus 1: empty tmp bronze dir → build succeeds, `items` count 0).
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** `pytest tests/test_warehouse.py -v` and `dbt test` → PASS.
- [ ] **Step 5:** Add `dbt build` on fixtures to CI. Commit `feat: dbt staging and silver models over bronze`.

### Task 7: Gold scoring

**Files:** Create `transform/models/gold/{item_features,idea_candidates,idea_evidence}.sql` + `_gold.yml`, `config/scoring.yaml`; Modify `src/bscode_radar/warehouse.py` (`load_weights(path=Path("config/scoring.yaml")) -> dict` passed as vars).

**Interfaces:**
- Produces:
  - `item_features`: `item_id, velocity_pct, outlier_pct, freshness` — `percent_rank()` over (source, language, iso_week); `outlier_pct` 0.5 when NULL; `freshness = exp(-age_days/7)`.
  - `idea_candidates`: `content_line, language, topic_key, iso_week, platform ('multi' if >1 platform else that platform), velocity, outlier, freshness (each mean of top-3 items), fit, competition (1 - percent_rank(n_channels) over line+language+week; if a vidIQ competition value for the topic exists, 1 - competition/100), score = least(100, 100*Σw·f + 5*is_multi), keywords (list: topic_key words + top tags)`.
  - `idea_evidence`: `topic_key, content_line, language, iso_week, rank (1–5 by item velocity), platform, url, metric_name, metric_value, observed_at` (metrics: `views_per_hour`, `views`, `outlier_ratio`, `stars`, `stars_per_day`; vidIQ: its own fields).
- dbt tests: `accepted_values` for platform/content_line/language, `score` between 0 and 100, unique (content_line, language, topic_key, iso_week).

- [ ] **Step 1: Failing dbt unit tests:** `test_top3_mean` (4 items velocity_pct 1, .8, .6, .1 → velocity .8), `test_multi_bonus_capped` (all components 1, multi → 100), `test_score_weights` (components .5 each, single platform → 50.0), `test_competition_inverse`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** `dbt build` on fixtures → PASS.
- [ ] **Step 5:** Commit `feat: gold idea scoring with configurable weights`.

### Task 8: Export ideas to the contract

**Files:** Create `src/bscode_radar/export.py`; Test `tests/test_export.py`

**Interfaces:**
- Consumes: `connect_contract`, `idea_candidates`, `idea_evidence`.
- Produces:
  - `NS = uuid.uuid5(uuid.NAMESPACE_DNS, "bscode-trend-radar")`; `iso_week(d: date) -> str` (`f"{y}-W{w:02d}"`); `idea_id(content_line, language, topic_key, week) -> str`.
  - `title_hint(content_line: str, language: str, topic_key: str) -> str` with exact templates (topic display: strip `repo:` prefix):
    - educacion es `¿Cómo funciona {topic}? Explicado en 60 segundos` / en `How {topic} works, explained in 60 seconds`
    - lyrics es `{topic} — la letra escrita como código` / en `{topic}, but the lyrics are code`
    - productos es `Hice una web de regalo: {topic}` / en `I built a gift website: {topic}`
    - repos es `{topic}: el repo gratis que reemplaza una suscripción` / en `{topic}: the free repo that replaces a subscription`
  - `build_evidence(evidence_rows: list[dict], components: dict) -> list[dict]` (url elements deduped, metric elements, one score element).
  - `@dataclass ExportResult: inserted: int; updated: int; suppressed: int; locked: int; removed_stale: int`.
  - `export_ideas(warehouse_path: Path, contract_db: Path, now: datetime, per_bucket: int = 10, suppress_weeks: int = 8) -> ExportResult` — for current week: suppression = any of `idea_id(line, lang, topic, week_k)` for the previous 8 weeks having status in (selected, used, discarded); rank remaining by score desc, keep `per_bucket` per (line, language); upsert (insert with `status='new'`, `created_at=now` ISO UTC; update score/evidence/keywords/title_hint only where `status='new'`); delete this week's `status='new'` rows (created_at in this ISO week) whose id is not in the kept set.

- [ ] **Step 1: Failing tests** (warehouse built from small DuckDB tables created in the test): `test_ids_deterministic`, `test_title_templates_exact` (all 8), `test_cap_per_bucket` (15 candidates → 10), `test_suppression_8_weeks` (status `used` 3 weeks ago → suppressed; 9 weeks ago → kept), `test_rerun_same_week` (Review Focus 5: run, set one row `selected`, change scores, rerun → that row untouched, no duplicates, `new` rows ≤10 and stale ones removed), `test_evidence_shape` (types ⊆ {url, metric, score}, exactly one score element with 5 components).
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat: weekly export of scored ideas to shared contract`.

### Task 9: Purge (YouTube 30-day policy)

**Files:** Create `src/bscode_radar/purge.py`; Test `tests/test_purge.py`

**Interfaces:**
- Produces: `YT_VIDIQ_TOOLS = {"vidiq_outliers", "vidiq_trending_videos", "vidiq_youtube_search"}`; `@dataclass PurgeResult: bronze_files: int; reports: int; ideas_scrubbed: int`; `purge(settings: Settings, now: datetime, days: int = 30) -> PurgeResult` — deletes `bronze/youtube/<date>/` dirs with date < now-30d; `bronze/vidiq/<date>/` files whose envelope `params.tool` ∈ `YT_VIDIQ_TOOLS` and date < now-30d; report files in `reports_dir` older than 30 days (by ISO week in filename); for ideas with `created_at < now-30d`, removes evidence elements `type=="metric" and platform=="youtube"`. Never touches github/manual/sentinel dirs.

- [ ] **Step 1: Failing tests:** `test_deletes_old_youtube_bronze_only` (31-day youtube dir gone, 29-day kept, 60-day github kept), `test_vidiq_youtube_tools_only` (old `vidiq_keyword_research` kept), `test_scrubs_old_idea_metrics` (url + score elements kept, youtube metric gone, github metric kept), `test_idempotent`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat: 30-day purge for YouTube public data`.

### Task 10: Weekly report

**Files:** Create `src/bscode_radar/report.py`, `src/bscode_radar/templates/report.md.j2`, `src/bscode_radar/templates/report.html.j2`; Test `tests/test_report.py`

**Interfaces:**
- Produces: `render_report(settings: Settings, ledger: Ledger, now: datetime) -> tuple[Path, Path]` → `reports/{iso_week}.md` and `.html`. Content: per content_line, top 10 ideas of the current week (both languages, language badge), score + 5 components, evidence links; footer: vidIQ credits used this cycle / cap, YouTube units today / cap, latest `observed_at` per source, sources with no data this week. HTML self-contained (inline CSS, no external requests), autoescaped.

- [ ] **Step 1: Failing tests:** `test_report_sections` (4 line headings, ≤10 ideas each, links present), `test_report_shows_budgets` (`vidIQ: 30/130`), `test_html_escapes_titles` (`<script>` in a title appears escaped).
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat: weekly Markdown and HTML report`.

### Task 11: CLI, orchestration, daily schedule

**Files:** Create `src/bscode_radar/cli.py`, `scripts/schedule/install-daily-task.ps1`, `scripts/schedule/uninstall-daily-task.ps1`; Test `tests/test_cli.py`

**Interfaces:**
- Consumes: everything above.
- Produces Typer `app` commands: `ingest [--source youtube|github|all]` (Task 12 adds `vidiq`; manual CSVs need no ingest — dbt reads `manual_dir` directly), `transform`, `export-ideas`, `report`, `purge`, `quota`, `run [--weekly]`; sub-app `vidiq plan|ingest` is added by Task 12. `run` = `purge` → `ingest youtube, github` (a source missing credentials is skipped with a warning, not an error) → `transform`; `--weekly` additionally runs `export-ideas` + `report` after `transform` (Task 12 inserts `ingest vidiq` before `transform` in the weekly path). Exit code 0 when only some sources were skipped, 1 on transform/export failure. `quota` prints YouTube units today and vidIQ credits this cycle.
- `install-daily-task.ps1`: `Register-ScheduledTask` name `bscode-trend-radar-daily`, daily 08:00, `StartWhenAvailable`, runs `<repo>\.venv\Scripts\radar.exe run` from the repo dir, stdout/stderr appended to `%RADAR_DATA_DIR%\logs\daily.log`; uninstall script removes it.

- [ ] **Step 1: Failing tests (Typer CliRunner, sources monkeypatched):** `test_run_order` (purge, ingest, transform called in order; export not called), `test_run_weekly_exports_and_reports`, `test_missing_youtube_key_skips_source` (exit 0, warning printed), `test_quota_output`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS.
- [ ] **Step 5:** Manual check: `radar run` with real `.env` (Edgar provides `YOUTUBE_API_KEY`; GitHub falls back to `gh auth token`) → bronze files written, `radar quota` ≤ 3100 units. Run install script; `Get-ScheduledTask bscode-trend-radar-daily` shows it.
- [ ] **Step 6:** Commit `feat: radar CLI and daily Windows scheduled task`.

### Task 12: vidIQ weekly batch (phase 2)

**Files:** Create `src/bscode_radar/sources/vidiq.py`, `config/vidiq_mix.yaml`, `scripts/vidiq/weekly-task.md` (prompt for the Claude Code scheduled task), `transform/models/staging/stg_vidiq__items.sql`; Modify `transform/models/silver/items.sql` (union vidIQ items, platform tiktok/instagram/youtube from the response), `gold/idea_candidates.sql` (vidIQ competition); Test `tests/sources/test_vidiq.py`, fixtures `tests/fixtures/vidiq/*.json`.

**Interfaces:**
- Consumes: `Ledger`, `write_bronze`, `Settings`.
- Produces:
  - `MixEntry` (tool, cost=5, ttl_days, args: dict, rotate: dict[str, list]) loaded by `load_mix(path=Path("config/vidiq_mix.yaml")) -> list[MixEntry]`.
  - `PlannedCall` (frozen): `tool, args, key, cost, ttl_days, target_file` (absolute path `<vidiq_inbox_dir>/<YYYY-MM-DD>/<tool>-<key>.txt`; the inbox is NOT under bronze, so the bronze glob only ever sees envelopes; add property `Settings.vidiq_inbox_dir` = `radar_data_dir/"vidiq_inbox"` in `settings.py`); `call_key(tool: str, args: dict) -> str` (sha256 of canonical JSON).
  - `plan_week(mix: list[MixEntry], ledger: Ledger, now: datetime, cycle_cap: int = 130, weekly_target: int = 30, reset_day: int = 14) -> list[PlannedCall]` — budget = `min(weekly_target, cycle_cap - credits_in_cycle)`; for each entry, take the first rotation value whose key was not called within `ttl_days`; stop when budget < cost; exhausted entries skipped.
  - `write_plan(calls, path)`, `read_plan(path) -> list[PlannedCall]`.
  - `ingest_vidiq(settings, ledger, now) -> IngestResult` — reads `<vidiq_inbox_dir>/<date>/manifest.json` (`[{key, tool, file, balance_before, balance_after}]`) written by the Claude task; each raw file is parsed as JSON when possible (else kept as a string) and stored via `write_bronze(source="vidiq", endpoint=tool, ...)`; already-ingested keys are skipped; rejects entries whose key is not in the plan; records each in the ledger with `credits = balance_before - balance_after` (falls back to plan cost when balances are missing); raw response files are wrapped in an envelope with `params={"tool", "args"}`; `skipped` contains `"credit_mismatch:<key>"` when a delta ≠ cost.
- `config/vidiq_mix.yaml` (6 entries/week): 2× `vidiq_instagram_tiktok_outlier_search` (es with `descriptionLanguage:[es]` and LatAm/Spain `audienceQuery`; en with Global audience; `query` rotates over line concepts, `resultsPerPlatform: 10`), 1× `vidiq_tiktok_trending_sound_search` (`query` rotates lyrics niches, `limit: 25`), 1× `vidiq_keyword_research mode=rising` (`niche` rotates, ttl 90), 1× `vidiq_outliers contentType=short` (`keyword` rotates edu/repos), 1× rotating (`vidiq_trending_videos videoFormat=short titleQuery` rotates).
- `weekly-task.md` instructions for Claude: run `radar vidiq plan`; call `vidiq_balance`; for each planned call in order, call exactly that tool with exactly those args, write the raw tool output verbatim to `target_file`, call `vidiq_balance` again, append to manifest; never call any credit-costing vidIQ tool not in the plan; then `radar run --weekly`; finish by reporting credits used. Register via the scheduled-tasks MCP (`create_scheduled_task`, Sundays 09:00 local, run-if-missed).

- [ ] **Step 1: Failing tests:** `test_budget_respects_cycle_cap` (125 used in cycle → 1 call planned), `test_weekly_target` (0 used → 6 calls, 30 credits), `test_no_repeat_within_ttl` (key called 3 days ago with ttl 7 → next rotation value chosen), `test_cycle_reset_frees_budget` (130 used before 2026-12-14; now 2026-12-14 → 6 calls), `test_ingest_rejects_unplanned_call`, `test_ingest_records_balance_delta_and_flags_mismatch`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement planning/ingest. **Step 4:** PASS.
- [ ] **Step 5:** First real batch, run manually in this session following `weekly-task.md` (≤30 credits; check `vidiq_balance` before/after = 150 → ≥120). Copy one response per tool to `tests/fixtures/vidiq/`, trimmed and with creator handles replaced by `creator_a`, `creator_b`. If a tool returns non-JSON text, stop and bring the sample to Edgar before parsing it.
- [ ] **Step 6:** Write `stg_vidiq__items` against those fixtures (fields: platform, url, title/caption, views, followers, outlier score, published_at, language; keyword_research → competition/volume rows keyed by keyword) + dbt unit test `test_vidiq_outlier_item_parsed`; `dbt build` on fixtures → PASS; `radar run --weekly` → `ideas` contains rows with tiktok or instagram evidence.
- [ ] **Step 7:** Create the scheduled task; confirm it appears in `list_scheduled_tasks`. Commit `feat: budgeted weekly vidIQ batch for TikTok and Instagram`.

### Task 13: Manual CSV source

**Files:** Create `transform/models/staging/stg_manual__items.sql`, `docs/manual-input.md`; Modify `silver/items.sql`; Test dbt unit test `test_manual_row_to_item`.

**Interfaces:** CSV columns `platform,url,title,language,views,followers,published_at,notes`, read via `read_csv('{{ var("manual_dir") }}/*.csv', header=true, all_varchar=true)` excluding `platform='__sentinel__'`; invalid platform/language rows dropped (dbt test warns).

- [ ] **Step 1:** Failing unit test. **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS. **Step 5:** Commit `feat: manual CSV input for human-collected trends`.

### Task 14: Docs, README, publish, end-to-end verification

**Files:** Create `docs/sources.md`, `README.md`; Modify `.github/workflows/ci.yml` if needed.

- [ ] **Step 1:** `docs/sources.md`: per platform (YouTube Data/Analytics, suggestions, GitHub, TikTok Research/Display/Creative Center, Instagram Graph Hashtag/insights, Facebook Page Insights, Google Trends, vidIQ): what's possible, limits, ToS points, status (used / phase N / excluded) and official links. Content from spec §4 plus the links in the brainstorming research.
- [ ] **Step 2:** `README.md` (English): pitch, Mermaid pipeline diagram (sources → bronze → dbt staging/silver/gold → ideas SQLite + report; vidIQ via Claude Code scheduled task), contract section (copy of the §7 schema + "Precisiones"), quickstart (venv, `.env`, `radar run`), scheduling, compliance section (30-day YouTube purge, no scraping, not affiliated with YouTube/TikTok/Meta/vidIQ, links to YouTube ToS and Google Privacy Policy), testing, roadmap (phases 3–5), short Spanish section, license.
- [ ] **Step 3:** Run `ruff check . && ruff format --check . && pytest -q` and `gitleaks detect` (`C:\Users\bened\tools\gitleaks\gitleaks.exe`), plus `git grep -nIE "AIza|ghp_|gho_|github_pat_"` → nothing. `git log --format='%an <%ae>' | sort -u` → only noreply identity.
- [ ] **Step 4:** Ask Edgar before publishing; on yes: `gh repo create benedetto597/bscode-trend-radar --public --source . --push`, then confirm CI is green.
- [ ] **Step 5:** Commit `docs: sources matrix and portfolio README`.
