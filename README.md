# bscode-trend-radar

[![CI](https://github.com/benedetto597/bscode-trend-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/benedetto597/bscode-trend-radar/actions/workflows/ci.yml)

A free, terms-compliant trend radar. It ingests YouTube, GitHub, vidIQ and hand-collected CSV data into a medallion warehouse (DuckDB + dbt), scores topics, and writes ranked content ideas to a shared SQLite `ideas` table plus a weekly Markdown/HTML report. Built as a Data Engineering portfolio piece: multi-source ingestion, bronze/silver/gold modeling, tested SQL, quota and retention controls, CI.

## Why

- **Replaces a paid tool.** It does the trend discovery a vidIQ subscription would, using free official APIs and the vidIQ free plan within its credit budget.
- **Feeds a content factory.** Each week it produces scored ideas for four content lines (education, lyrics, products, repos) in Spanish and English, consumed by a separate app through a stable SQLite contract.
- **Compliant by design.** No scraping, 30-day retention for public YouTube data, quota ledgers, and no credentials in code. See [Compliance](#compliance).

## Pipeline

```mermaid
flowchart LR
    YT[YouTube Data API] --> B
    GH[GitHub REST API] --> B
    VQ[vidIQ via Claude Code<br/>scheduled task] --> IN[(vidIQ inbox<br/>raw responses)]
    IN --> B
    B[(Bronze<br/>JSON envelopes)] --> D[Derived JSONL<br/>vidIQ items, keywords]
    D --> ST[dbt staging]
    CSV[Manual CSV<br/>manual/ dir] --> ST
    B --> ST
    ST --> S[Silver<br/>items, item_terms,<br/>topics, topic_items]
    S --> G[Gold<br/>item_features,<br/>idea_candidates,<br/>idea_evidence]
    G --> DB[(SQLite ideas<br/>contract)]
    G --> R[Weekly report<br/>MD + HTML]
    P[purge<br/>30-day YouTube retention] -.-> IN
    P -.-> B
    P -.-> R
    P -.-> S
    P -.-> DB
```

## Tech stack

Python 3.13, Typer (CLI), httpx, DuckDB, dbt-core + dbt-duckdb, SQLite (WAL), Jinja2, PyYAML, pytest + respx, ruff, GitHub Actions, gitleaks.

## Repository layout

```
src/bscode_radar/   CLI, connectors (sources/), bronze writer, ledger, purge, export, report
transform/          dbt project: models/{staging,silver,gold}, macros, seeds, tests
config/             seeds.yaml (discovery seeds), scoring.yaml (weights), vidiq_mix.yaml (weekly batch)
scripts/schedule/   Windows Task Scheduler install/uninstall scripts
scripts/vidiq/      weekly-task.md, the prompt for the Claude Code scheduled task
docs/               sources.md, manual-input.md, design spec
tests/              pytest suite (no network: respx and local fixtures)
```

## Quickstart (Windows PowerShell)

```powershell
git clone https://github.com/benedetto597/bscode-trend-radar.git
cd bscode-trend-radar
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env   # then fill in YOUTUBE_API_KEY and, optionally, GITHUB_TOKEN

radar run            # daily: purge -> ingest (YouTube, GitHub) -> dbt build
radar run --weekly   # also ingests the vidIQ manifest, exports ideas and renders the report
radar quota          # YouTube units used today, vidIQ credits used this cycle
```

Other commands: `radar ingest --source youtube|github|vidiq|all`, `radar transform`, `radar export-ideas`, `radar report`, `radar purge`, `radar vidiq plan`, `radar vidiq ingest`.

Data lives outside the repo: `BSCODE_DATA_DIR` (holds the shared `bscode.db`, default `<home>/Documents/Repositorios/bscode-data`) and `RADAR_DATA_DIR` (bronze, warehouse, ledgers, reports, `manual/`; default `<BSCODE_DATA_DIR>/radar`). See `.env.example`. To add data by hand, see [docs/manual-input.md](docs/manual-input.md).

## Scheduling

- **Daily (Windows Task Scheduler):** `scripts/schedule/install-daily-task.ps1` registers `bscode-trend-radar-daily`, running `radar run` at 08:00 and appending to `daily.log`. It ingests and transforms but does not write `ideas`. Remove it with `uninstall-daily-task.ps1`.
- **Weekly (Claude Code scheduled task):** `scripts/vidiq/weekly-task.md` is the unattended prompt. It runs `radar vidiq plan`, makes only the planned vidIQ MCP calls (budget-checked against `vidiq_balance`), saves raw responses, then runs `radar run --weekly`. Python never calls vidIQ.

## The `ideas` contract

The radar writes a SQLite table `ideas` in `bscode.db`, read by the downstream app.

| Column | Type | Values / meaning |
|---|---|---|
| `id` | TEXT PK | `uuid5(NS, "content_line|language|topic_key|iso_week")` with `NS = uuid5(NAMESPACE_DNS, "bscode-trend-radar")`; re-running never duplicates |
| `created_at` | TEXT | ISO-8601 UTC; preserved on upsert |
| `platform` | TEXT | `youtube`, `tiktok`, `instagram`, `facebook`, `github`, `multi` |
| `content_line` | TEXT | `educacion`, `lyrics`, `productos`, `repos` |
| `language` | TEXT | `es`, `en`: language of the audience where the signal originated (GitHub counts as `en`) |
| `title_hint` | TEXT | deterministic template per line and language; the final title is written downstream |
| `keywords` | TEXT | JSON array of topic keywords |
| `evidence` | TEXT | JSON array, see below |
| `score` | REAL | 0-100 |
| `status` | TEXT | `new`, `selected`, `used`, `discarded` |

- **Concurrency:** the database is opened with `journal_mode=WAL` and `busy_timeout=5000`. The consumer only reads and updates `status`.
- **Write rules:** an existing row with `status='new'` gets `score`, `evidence`, `keywords` and `title_hint` refreshed; `selected`, `used` and `discarded` rows are never touched. Top 10 per line x language x week. `ideas` is written once a week (`--weekly`), not by the daily run.
- **Status transitions (studio-owned):** `new` becomes `selected` when the studio drafts the idea, `used` when it is published, and goes back to `new` on reject. The radar never touches rows that are not `new`, except for the 30-day evidence purge.
- **Suppression:** a `topic_key` that was `selected`, `used` or `discarded` in the last 8 weeks is not proposed again.
- **Evidence shape:** typed objects: `{"type":"url","platform","url"}`, `{"type":"metric","platform","name","value","observed_at"}`, `{"type":"score","components":{...}}`. Metrics of public YouTube data are stripped after 30 days; URLs and the score stay.

## Scoring

Per topic: `score = min(100, 100 * (0.30*velocity + 0.25*outlier + 0.20*fit + 0.15*competition + 0.10*freshness) + 5 * is_multi)`, each component in [0, 1]. Velocity, outlier and freshness are percentiles within source, language and ISO week (per item, then aggregated per topic); fit and competition are computed per topic.

| Component | Weight | Meaning |
|---|---|---|
| velocity | 0.30 | views per hour (YouTube, vidIQ) or stars per day (GitHub) |
| outlier | 0.25 | views / owner followers (vidIQ items use vidIQ's breakout multiple instead); 0.5 when followers are unknown |
| fit | 0.20 | match with the content line's keyword taxonomy |
| competition | 0.15 | `1 - percent_rank(n_channels)` per content line, language and week; when a vidIQ keyword matches, `1 - competition/100` instead |
| freshness | 0.10 | decays with item age |
| multi bonus | +5 | topic seen on 2 or more platforms (score capped at 100) |

Weights live in `config/scoring.yaml`. Each idea stores the component breakdown in `evidence`.

## Compliance

- **30-day YouTube retention.** `radar purge` runs on every `run`: public YouTube bronze, the YouTube-derived vidIQ responses (raw inbox files and bronze) and weekly reports older than 30 days (reports counted from the report week's Monday) are deleted; YouTube metric entries are removed from `ideas.evidence` when the idea or the metric's `observed_at` is older than 30 days. Plans, manifests, own data and non-YouTube data are kept.
- **No scraping.** Only official APIs, the vidIQ connector within its plan, and data a human typed into CSV. Excluded sources and reasons are in [docs/sources.md](docs/sources.md).
- **Private derived score.** The score is an internal number used for personal ranking; it is not published as a YouTube metric.
- **Quotas.** A local ledger caps YouTube units per day (default 5,000 of 10,000) and vidIQ credits per cycle (130 of 150).
- **Credentials.** Only via `.env` (git-ignored); gitleaks runs in CI.
- Terms: [YouTube Terms of Service](https://www.youtube.com/t/terms) and [Google Privacy Policy](https://policies.google.com/privacy).
- This project is not affiliated with, endorsed by, or sponsored by YouTube, Google, TikTok, Meta, GitHub or vidIQ. All trademarks belong to their owners.

## Testing

```powershell
ruff check .
ruff format --check .
pytest -q
```

pytest covers connectors (mocked HTTP with respx), ledger, purge, export, report and the contract schema; the dbt project carries unit and data tests (`unique`, `not_null`, `accepted_values`, custom singular tests), run as part of the transform step. CI (GitHub Actions) runs ruff and pytest on every push and a gitleaks scan over the full history.

## Roadmap

- **Phase 3:** Instagram Graph API hashtag search (after App Review; ledger capped at 25 of 30 hashtags per 7 days).
- **Phase 4:** Facebook Page Insights as a feedback signal on own performance.
- **Phase 5:** TikTok Display API and YouTube Analytics for the own account.

## En español

Radar de tendencias gratuito y conforme a los términos de cada plataforma. Ingiere YouTube, GitHub, vidIQ (plan gratis, mediante una tarea programada de Claude Code) y CSV manuales; los modela en capas bronze, silver y gold con dbt y DuckDB, y escribe ideas puntuadas en la tabla SQLite `ideas`, que consume una app aparte, además de un reporte semanal. Los datos públicos de YouTube se borran a los 30 días y no se hace scraping. Más detalle de fuentes en [docs/sources.md](docs/sources.md).

## License

MIT, see [LICENSE](LICENSE).
