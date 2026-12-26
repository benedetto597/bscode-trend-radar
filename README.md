# bscode-trend-radar

[![CI](https://github.com/benedetto597/bscode-trend-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/benedetto597/bscode-trend-radar/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.13%2B-blue)
![DuckDB](https://img.shields.io/badge/DuckDB-warehouse-yellow)
![dbt](https://img.shields.io/badge/dbt-core%20%2B%20duckdb-orange)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Live demo](https://img.shields.io/badge/live-demo-2ea44f)](https://bscode-trend-radar.pages.dev)

🔗 **Live demo:** https://bscode-trend-radar.pages.dev

![Weekly radar report built from synthetic data](docs/assets/demo.jpg)

A free, terms-compliant data engineering pipeline that turns multi-platform trend signals from **YouTube**, **GitHub**, **TikTok**, **Instagram**, and manual CSVs into ranked weekly content ideas. It lands immutable raw JSON envelopes in a bronze layer, builds a tested medallion warehouse (**staging → silver → gold**) in **DuckDB + dbt**, and publishes idempotent outputs to a shared **SQLite** `ideas` contract table alongside Markdown/HTML weekly reports.

## Overview

Discovering high-velocity topics across platforms typically requires paid creator subscriptions or fragile scrapers that violate platform Terms of Service. `bscode-trend-radar` replaces paid trend-discovery tools with a reproducible, local-first warehouse built strictly on official APIs, the vidIQ free-plan MCP connector within its credit budget, and human-collected CSVs.

Each week it discovers, normalizes, deduplicates, and scores topics across four content lines (`educacion`, `lyrics`, `productos`, `repos`) in Spanish (`es`) and English (`en`), writing the top candidates to a shared SQLite database (`bscode.db`) consumed by a separate content studio application—while automatically enforcing YouTube's 30-day public-data retention policy and hard local quota caps.

## Features

- **Multi-source, ToS-compliant ingestion** — official YouTube Data API v3 (`mostPopular` charts, rotated search seeds, batched video/channel stats), GitHub REST Search API plus daily repository star snapshots, vidIQ MCP free-plan batches (TikTok/Instagram outliers, TikTok trending sounds, YouTube rising keywords, YouTube outliers/trending shorts), and optional human-collected CSV drops.
- **Immutable bronze landing zone** — atomic hard-link envelope writes (`one file per source × endpoint × params × day`), secret-parameter guards that reject credential keys before disk writes, and derived JSONL extraction for parsed vidIQ payloads.
- **Tested medallion warehouse (DuckDB + dbt)** — full table rebuilds from bronze on every run across `staging`, `silver`, and `gold` schemas, backed by dbt schema tests (`unique`, `not_null`, `accepted_values`, `relationships`, custom `between`), singular assertions, and dbt SQL unit tests.
- **Topic discovery & weighted scoring** — accent-stripped n-gram/tag extraction, shared ES/EN stopword filtering, word-level devops/spam blocklist filtering, 80% substring topic collapsing, a two-channel minimum per topic (one channel repeating its tags is not a trend), and a configurable 0–100 weighted score (`velocity`, `outlier`, `fit`, `competition`, `freshness`, plus a cross-platform bonus).
- **Published-Shorts score adjustment** — reads published YouTube Shorts performance from `studio.db` (read-only) to apply a bounded ±5 point adjustment per `(content_line, platform)` group, skipped when fewer than 5 qualifying Shorts exist.
- **Idempotent SQLite contract (`ideas`)** — deterministic UUIDv5 primary keys, WAL mode with 5-second busy timeout, studio-owned status preservation (`selected`, `used`, `discarded` rows are never overwritten), one idea per group of source videos, and 8-week repeat-topic suppression.
- **Reversible 30-day idea expiry** — untouched `new` ideas older than 30 days can be expired to `discarded` (without suppressing their topics) and restored with `radar expire --undo`; automatic expiry during `radar run` stays off until enabled with `radar expire --apply`.
- **Automated compliance & budget controls** — daily `radar purge` removes expired YouTube public data (>30 days) across bronze, vidIQ inbox, weekly reports, and `ideas.evidence`; a local SQLite ledger caps YouTube daily units (Pacific Time reset) and vidIQ monthly credits.
- **Weekly executive reports** — Jinja2-rendered Markdown and HTML digests (`YYYY-Www.md` / `.html`) summarizing top ideas per content line, score breakdowns, quota usage, and silent-source alerts.

## Architecture

### Medallion pipeline

Every `dbt build` performs a full rebuild from the bronze landing zone and manual CSV directory, so deleting expired YouTube bronze files during `radar purge` automatically clears stale rows from staging, silver, and gold on the next run.

```mermaid
flowchart LR
    subgraph SRC["Sources (ToS-compliant)"]
        YT["YouTube Data API v3<br/>sources/youtube.py"]
        GH["GitHub REST API<br/>sources/github.py"]
        VQ["vidIQ MCP via Claude Code<br/>TikTok, Instagram, YouTube"]
        CSV["Manual CSVs<br/>manual/*.csv"]
    end

    subgraph LAND["Landing & Bronze"]
        IN[("vidiq_inbox/<br/>plan + manifest + raw txt")]
        B[("Bronze JSON envelopes<br/>bronze/{youtube,github,vidiq}/")]
        DER["Derived JSONL<br/>derived/vidiq_{items,keywords}.jsonl"]
    end

    subgraph WH["DuckDB + dbt Medallion Warehouse"]
        ST["Staging<br/>stg_youtube__videos, stg_youtube__channels<br/>stg_github__repos, stg_vidiq__items<br/>stg_vidiq__keywords, stg_manual__items<br/>stg_manual__rejected"]
        SD["dbt Seeds<br/>stopwords, tag_blocklist,<br/>line_keywords"]
        SI["Silver<br/>items, item_terms,<br/>topics, topic_items"]
        GO["Gold (Scoring)<br/>item_features,<br/>idea_candidates, idea_evidence"]
    end

    subgraph OUT["Outputs"]
        DB[("SQLite Contract DB<br/>bscode.db (ideas, WAL)")]
        REP["Weekly Report<br/>reports/YYYY-Www.{md,html}"]
    end

    LED[("SQLite Quota Ledger<br/>ledgers/ledger.db")]
    PUR["radar purge<br/>30-day YouTube retention"]

    YT --> B
    GH --> B
    VQ --> IN
    IN -->|"radar vidiq ingest"| B
    B --> DER
    B --> ST
    DER --> ST
    CSV --> ST
    ST --> SI
    SD --> SI
    SI --> GO
    GO -->|"radar export-ideas"| DB
    DB -->|"radar report"| REP
    SI -.->|"source freshness"| REP
    LED -.->|"quota usage"| REP

    YT -.->|"unit cap"| LED
    IN -.->|"credit cap"| LED
    PUR -.-> IN
    PUR -.-> B
    PUR -.-> REP
    PUR -.->|"strip YT metrics"| DB
```

### Gold layer & contract schema

The gold models in `transform/models/gold/` compute item percentiles, aggregate topic-level scores, and extract ranked metric evidence before `src/bscode_radar/export.py` writes the weekly top 10 per content line and language into the downstream SQLite `ideas` table.

```mermaid
erDiagram
    item_features {
        string item_id PK
        double velocity_pct
        double outlier_pct
        double freshness
    }
    idea_candidates {
        string content_line PK
        string language PK
        string topic_key PK
        string iso_week PK
        string platform
        double velocity
        double outlier
        double freshness
        double fit
        double competition
        double score
        string[] keywords
    }
    idea_evidence {
        string content_line PK
        string language PK
        string topic_key PK
        string iso_week PK
        int rank PK
        string metric_name PK
        string platform
        string url
        double metric_value
        timestamp observed_at
    }
    ideas {
        text id PK
        text created_at
        text platform
        text content_line
        text language
        text title_hint
        text keywords
        text evidence
        real score
        text status
    }

    item_features }o--o{ idea_candidates : "top-3 mean via topic_items"
    idea_candidates ||--o{ idea_evidence : "top-5 items x metrics"
    idea_candidates ||--o| ideas : "weekly upsert (top 10/bucket)"
```

### Pipeline stages

| Stage | Module / folder | Responsibility |
|---|---|---|
| **Ingestion** | `src/bscode_radar/sources/` | Fetches YouTube Data API v3, GitHub REST Search + star snapshots, and validates/ingests vidIQ inbox responses into bronze. |
| **Bronze & derived** | `bronze.py`, `derived.py` | Writes immutable JSON envelopes atomically, maintains empty-source sentinels, and parses vidIQ text responses into typed JSONL. |
| **Quota & retention** | `ledger.py`, `purge.py` | Tracks daily YouTube units (Pacific Time) and monthly vidIQ credits; deletes >30-day YouTube data and scrubs old metrics from `ideas`. |
| **Warehouse (dbt)** | `transform/models/{staging,silver,gold}/` | Rebuilds DuckDB tables via a fresh Python subprocess (`warehouse.py`) so file locks close cleanly before downstream reads. |
| **Export & reporting** | `export.py`, `contract.py`, `report.py` | Upserts weekly ideas into SQLite `bscode.db` with 8-week suppression and renders Markdown + HTML reports with Jinja2. |

## Scoring

Each candidate topic is scored on a **0–100** scale using weights configured in [`config/scoring.yaml`](config/scoring.yaml):

```text
score = min(100, 100 * (0.30*velocity + 0.25*outlier + 0.20*fit + 0.15*competition + 0.10*freshness) + 5 * is_multi)
```

Every component lives in `[0, 1]`. `velocity`, `outlier`, and `freshness` are calculated per item in `gold.item_features` and aggregated as the mean of the topic's top 3 item values; `fit` and `competition` are calculated at the topic level.

| Component | Weight | How it is computed |
|---|---|---|
| `velocity` | `0.30` | `percent_rank()` within `(source, language, iso_week)` of views/hour (YouTube, vidIQ, manual) or stars/day between snapshots >=20 h apart (GitHub). |
| `outlier` | `0.25` | `percent_rank()` of `views / followers` (or vidIQ's breakout multiple); defaults to `0.5` when follower counts are unavailable (e.g., GitHub or hidden subscribers). |
| `fit` | `0.20` | Mean strongest keyword weight from `transform/seeds/line_keywords.csv` across the topic's items for its assigned content line. |
| `competition` | `0.15` | `1 - percent_rank(n_channels)` within `(content_line, language, iso_week)`; overridden by `1 - competition / 100` when a vidIQ keyword matches the normalized `topic_key`. |
| `freshness` | `0.10` | Exponential decay `exp(-age_days / 7)` from `published_at` to `observed_at` (deterministic across rebuilds); `0.5` when `published_at` is missing. |
| `multi_bonus` | `+5` | Added when the topic appears across two or more platforms (final score capped at `100`). |

Each exported idea preserves its exact component breakdown inside `ideas.evidence`.

## The `ideas` contract

Weekly runs (`radar run --weekly` or `radar export-ideas`) publish to the `ideas` table in `bscode.db`, read by the downstream studio app.

| Column | Type | Values / semantics |
|---|---|---|
| `id` | `TEXT PK` | `uuid5(NS, "content_line\|language\|topic_key\|iso_week")` with `NS = uuid5(NAMESPACE_DNS, "bscode-trend-radar")`; re-runs never create duplicates. |
| `created_at` | `TEXT` | ISO-8601 UTC timestamp; preserved on upsert. |
| `platform` | `TEXT` | `youtube`, `tiktok`, `instagram`, `facebook`, `github`, or `multi`. |
| `content_line` | `TEXT` | `educacion`, `lyrics`, `productos`, or `repos`. |
| `language` | `TEXT` | `es` or `en` (GitHub repositories count as `en`). |
| `title_hint` | `TEXT` | Deterministic starter template per content line and language; final copy is written downstream. |
| `keywords` | `TEXT` | JSON array of topic words plus up to 3 top item tags. |
| `evidence` | `TEXT` | JSON array of typed objects: `url`, `metric`, and `score`. |
| `score` | `REAL` | `0`–`100`. |
| `status` | `TEXT` | `new`, `selected`, `used`, or `discarded`. |

- **Concurrency:** opened with `PRAGMA journal_mode=WAL` and `PRAGMA busy_timeout=5000`; the downstream consumer only reads rows and updates `status`.
- **Upsert & ownership rules:** top 10 candidates per `content_line × language × iso_week` are exported (`--weekly` only, never during daily runs). Existing `status='new'` rows refresh `score`, `evidence`, `keywords`, and `title_hint`; rows with `selected`, `used`, or `discarded` status are never modified (aside from 30-day YouTube metric scrubbing). Stale `new` rows from the current week that drop out of the top 10 are pruned. Lines listed under `per_bucket` in `config/filters.yaml` take fewer new ideas; that lower cap never removes an exported one.
- **Status transitions (studio-owned):** `new` becomes `selected` when the studio drafts an idea, `used` when published, and returns to `new` on reject.
- **8-week suppression:** any `topic_key` marked `selected`, `used`, or `discarded` in the prior 8 ISO weeks is suppressed so the studio is not pitched repeats.
- **Evidence shape:** typed entries — `{"type":"url","platform","url"}`, `{"type":"metric","platform","name","value","observed_at"}`, and `{"type":"score","components":{...}}`.

## Compliance & quotas

- **No scraping:** only official APIs (YouTube Data API v3, GitHub REST API), the vidIQ MCP connector within its free plan, and human-entered CSV files. Excluded platforms (e.g., TikTok Creative Center, `pytrends`, YouTube `suggestqueries`) and their rationales are documented in [`docs/sources.md`](docs/sources.md).
- **30-day YouTube retention:** `radar purge` runs at the start of every `radar run`. It deletes public YouTube bronze folders, YouTube-derived vidIQ raw inbox/bronze files (`vidiq_outliers`, `vidiq_trending_videos`, `vidiq_youtube_search`), and weekly reports older than 30 days (counted from the report week's Monday), and strips `platform="youtube"` metric entries from `ideas.evidence` once the idea or metric `observed_at` exceeds 30 days (URLs and scores remain). Non-YouTube data, plans, and manifests are retained.
- **Hard local quota ledgers:** `ledgers/ledger.db` caps YouTube consumption at 5,000 units/day by default (out of 10,000, tracking midnight Pacific Time resets) and vidIQ at 130 credits/monthly cycle (out of 150, reset day 14, 30 credits/week target).
- **Isolated vidIQ execution:** Python never calls vidIQ directly. `radar vidiq plan` generates a TTL-checked JSON plan; a scheduled Claude Code task ([`scripts/vidiq/weekly-task.md`](scripts/vidiq/weekly-task.md)) verifies `vidiq_balance` before and after each call, writes a crash-safe manifest before spending credits, and hands raw responses to `radar vidiq ingest`.
- **Private derived score:** the composite 0–100 score is used strictly for private personal ranking and is not republished as an official YouTube metric.
- **Secrets hygiene:** credentials live only in `.env` (git-ignored), bronze writers refuse forbidden credential parameters, error handlers omit request URLs from logs, and CI runs `gitleaks` across full git history.
- **Terms & attribution:** governed by the [YouTube Terms of Service](https://www.youtube.com/t/terms) and [Google Privacy Policy](https://policies.google.com/privacy). This project is not affiliated with, endorsed by, or sponsored by YouTube, Google, TikTok, Meta, GitHub, or vidIQ. All trademarks belong to their respective owners.

## Tech stack

| Layer | Technology |
|---|---|
| Language & CLI | Python 3.13+, Typer, PyYAML, python-dotenv |
| HTTP & ingestion | httpx, GitHub REST API, YouTube Data API v3, vidIQ MCP (via Claude Code task) |
| Warehouse & transforms | DuckDB, dbt-core (`1.12.x`), dbt-duckdb (`1.11.x`) |
| Operational storage | SQLite (WAL mode) for contract DB (`bscode.db`) and quota ledger (`ledger.db`) |
| Reporting | Jinja2 (Markdown + HTML templates) |
| Quality & CI | pytest, respx, Ruff, GitHub Actions, gitleaks |
| Local automation | Windows Task Scheduler PowerShell scripts, Claude Code scheduled task |

## Getting started

### Prerequisites

- Python 3.13 or newer
- A YouTube Data API v3 key (optional — YouTube ingestion is skipped cleanly if omitted)
- Optional: a read-only GitHub token (or authenticated `gh` CLI for higher search rate limits)

### Install and run

```bash
git clone https://github.com/benedetto597/bscode-trend-radar.git
cd bscode-trend-radar
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

cp .env.example .env               # Windows PowerShell: Copy-Item .env.example .env
# Edit .env and add YOUTUBE_API_KEY (and optionally GITHUB_TOKEN)
```

Run the pipeline:

```bash
radar run              # daily: purge -> ingest (YouTube, GitHub) -> dbt build
radar run --weekly     # weekly: also ingests vidIQ manifest, exports ideas, renders report
radar quota            # inspect YouTube units used today and vidIQ credits this cycle
```

Individual subcommands are available for targeted runs:

```bash
radar ingest --source youtube      # youtube | github | vidiq | all (all excludes vidiq)
radar transform                    # rebuild derived vidIQ JSONL + run dbt build
radar export-ideas                 # upsert this week's top ideas into bscode.db
radar report                       # render YYYY-Www.md and YYYY-Www.html
radar purge                        # enforce 30-day YouTube retention
radar vidiq plan                   # write the weekly vidIQ MCP call plan
radar vidiq ingest                 # validate and land vidIQ inbox responses into bronze
```

### Demo report

Generate a standalone HTML report by running the full pipeline (bronze → `dbt build` → `export_ideas` → `render_report`) on deterministic synthetic data, with no API keys or network calls:

```bash
python -m bscode_radar.demo --out site
```

The generated report is written to `site/index.html` (git-ignored).

### Scheduling

- **Daily (Windows Task Scheduler):** run [`scripts/schedule/install-daily-task.ps1`](scripts/schedule/install-daily-task.ps1) to register `bscode-trend-radar-daily` at 08:00 local time (logs to `logs/daily.log`; ingests and rebuilds DuckDB without writing `ideas`). Remove it with [`scripts/schedule/uninstall-daily-task.ps1`](scripts/schedule/uninstall-daily-task.ps1).
- **Weekly (Claude Code scheduled task):** [`scripts/vidiq/weekly-task.md`](scripts/vidiq/weekly-task.md) runs `radar vidiq plan`, executes only the planned MCP calls with balance guards, and finishes with `radar run --weekly`.

## Configuration

Copy [`.env.example`](.env.example) to `.env` (loaded automatically from the repo root; environment variables override `.env`):

| Variable | Default | Purpose |
|---|---|---|
| `BSCODE_DATA_DIR` | `<home>/Documents/Repositorios/bscode-data` | Shared directory holding the contract database `bscode.db`. |
| `RADAR_DATA_DIR` | `<BSCODE_DATA_DIR>/radar` | Working data root (`bronze/`, `derived/`, `warehouse.duckdb`, `ledgers/`, `reports/`, `manual/`, `logs/`, `vidiq_inbox/`). |
| `YOUTUBE_API_KEY` | *(unset)* | YouTube Data API v3 key; if unset, YouTube ingestion is skipped. |
| `GITHUB_TOKEN` | *(fallback: `gh auth token`)* | Read-only GitHub token for higher REST Search rate limits. |
| `RADAR_YT_DAILY_UNITS` | `5000` | Local hard cap on YouTube API units per Pacific Time day. |
| `RADAR_VIDIQ_CYCLE_CAP` | `130` | Local hard cap on vidIQ credits per monthly billing cycle. |

Additional YAML configuration files live in `config/`:
- [`config/seeds.yaml`](config/seeds.yaml) — YouTube ES/EN discovery queries and GitHub search qualifiers.
- [`config/scoring.yaml`](config/scoring.yaml) — gold scoring weights and cross-platform bonus.
- [`config/filters.yaml`](config/filters.yaml) — blocked weak topics, non-identifying lyrics words and lower per-line caps applied during weekly export. With it, `repos` ideas in Spanish come from the English repositories when there is room.
- [`config/vidiq_mix.yaml`](config/vidiq_mix.yaml) — rotating weekly vidIQ MCP tool mix and per-call TTLs.

To add human-collected trend rows by hand (e.g., TikTok Creative Center or Google Trends exports), drop CSVs into `<RADAR_DATA_DIR>/manual/` following [`docs/manual-input.md`](docs/manual-input.md).

## Testing

```bash
ruff check .
ruff format --check .
pytest -q
```

- **Python suite (`pytest`):** runs completely offline using `respx` HTTP mocks and local fixtures under `tests/fixtures/`, covering connectors, bronze atomicity, ledger/quota windows, 30-day purge logic, export/suppression rules, reporting, CLI orchestration, and end-to-end runs.
- **dbt tests:** schema tests (`unique`, `not_null`, `accepted_values`, `relationships`, custom `between`), singular assertions (`assert_no_rejected_manual_rows`, `assert_topic_items_match_topics`), and SQL unit tests across silver and gold models run automatically during `radar transform` (`dbt build`).
- **CI (`.github/workflows/ci.yml`):** runs `ruff check`, `ruff format --check`, and `pytest -q` on Python 3.13, plus a full-history `gitleaks` secret scan on every push and pull request.

## Project structure

```text
bscode-trend-radar/
├── config/
│   ├── scoring.yaml           # Gold scoring weights and multi-platform bonus
│   ├── seeds.yaml             # YouTube (es/en) and GitHub discovery queries
│   └── vidiq_mix.yaml         # Rotating weekly vidIQ MCP batch plan & TTLs
├── docs/
│   ├── sources.md             # Platform ToS, rate-limit, and exclusion matrix
│   └── manual-input.md        # CSV schema and rules for hand-collected trends
├── scripts/
│   ├── schedule/              # Windows Task Scheduler install/uninstall scripts
│   └── vidiq/weekly-task.md   # Unattended Claude Code prompt for weekly vidIQ runs
├── src/bscode_radar/
│   ├── cli.py                 # Typer CLI entry point (`radar`)
│   ├── settings.py            # Environment / .env configuration and data paths
│   ├── bronze.py              # Atomic JSON envelope writer & empty-source sentinels
│   ├── derived.py             # Builds derived JSONL tables from vidIQ bronze
│   ├── ledger.py              # SQLite quota ledger (YouTube PT day, vidIQ cycle)
│   ├── purge.py               # 30-day YouTube retention cleanup across all stores
│   ├── warehouse.py           # Subprocess wrapper for `dbt build` on DuckDB
│   ├── contract.py            # Shared SQLite `ideas` schema & WAL connection
│   ├── export.py              # Weekly idempotent upsert & 8-week suppression
│   ├── report.py              # Weekly Markdown + HTML report renderer
│   ├── demo.py                # Static HTML demo report builder on synthetic data
│   ├── sources/               # YouTube, GitHub, and vidIQ plan/ingest/parse modules
│   └── templates/             # Jinja2 templates for weekly MD/HTML reports
├── transform/
│   ├── dbt_project.yml        # DuckDB dbt project configuration & defaults
│   ├── macros/                # Bronze reader and text normalization SQL macros
│   ├── seeds/                 # Stopwords, tag blocklist, and content-line keywords
│   ├── models/
│   │   ├── staging/           # Source-aligned staging models (YouTube, GitHub, vidIQ, manual)
│   │   ├── silver/            # Unified items, item_terms, topics, topic_items
│   │   └── gold/              # item_features, idea_candidates, idea_evidence
│   └── tests/                 # Custom generic (`between`) and singular dbt tests
├── tests/                     # Offline pytest suite + HTTP/bronze fixtures
├── .env.example               # Documented environment variable template
└── pyproject.toml             # Package metadata, dependencies, Ruff & pytest config
```

## Roadmap

- **Phase 3:** Instagram Graph API Hashtag Search connector (after App Review, ledger-capped at 25 of 30 unique hashtags per rolling 7 days).
- **Phase 4:** Facebook Page Insights integration as a feedback signal on own-content performance.
- **Phase 5:** TikTok Display API and YouTube Analytics API for own-channel performance metrics.

## License

[MIT](LICENSE) © 2026 Edgar Benedetto
