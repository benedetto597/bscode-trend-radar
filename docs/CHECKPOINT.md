# Checkpoint — bscode-trend-radar (phases 1–2)

Updated: 2026-11-27 · Branch: `feat/phase1-2` · HEAD: `732b2a0` · Waiting on Edgar's approvals for Task 12b.

Plan: `docs/superpowers/plans/2026-11-24-bscode-trend-radar-phase1-2.md` (14 tasks), executed subagent-driven.
Spec: `docs/superpowers/specs/2026-11-23-bscode-trend-radar-design.md`.
Detailed ledger (local, git-ignored): `.superpowers/sdd/2026-11-24-bscode-trend-radar-phase1-2/progress.md`, with task briefs, reports and deferred minors.

## Done (implemented and reviewed)
| Task | Commits | Status |
|---|---|---|
| 1 Scaffold, settings, CI | df1219a..9790569 | review clean (1 fix round) |
| 2 Contract DB (`ideas`, WAL) | 9790569..58f09df | review clean |
| 3 Bronze store + ledger | 58f09df..d5a82b6 | review clean (atomic writes fix) |
| 4 YouTube connector | d5a82b6..2d357de | review clean |
| 5 GitHub connector | 2d357de..c8b4fbe | review clean |
| 6 dbt staging + silver | c8b4fbe..361eae9 | review clean (scoped, minors folded into 7) |
| 7 Gold scoring | 4fe9e73..bea1163 | review clean (run_dbt now subprocess; hidden-subs outlier NULL) |
| 8 Export to `ideas` | 9dcfe20..22fbe61 | review clean (BEGIN IMMEDIATE) |
| 9 Purge 30 days | 22fbe61..e958fda | review clean |
| 10 Weekly report | e958fda..609b509 | done (no task review) |
| 11 CLI + daily task scripts | 609b509..b88c96e | done (no task review; scripts not installed) |
| 12a vidIQ planner + ingest | 4165424..ac236c8 | review clean (1 fix round: one plan per ISO week, per-dir dedupe, credits always booked) |
| 13 Manual CSV | e9c8187..af738e2 | done (no task review) |
| 14 docs/sources.md + README | ac236c8..732b2a0 | done (not published) |

Test suite at 732b2a0: `pytest -q` 150 passed; ruff clean; gitleaks clean.

## Pending — exact next step
1. Edgar approves (one batch): YouTube API key in `.env`; install daily Windows task; first real vidIQ batch ≤30 credits; weekly Claude scheduled task; public repo `benedetto597/bscode-trend-radar`; review `config/seeds.yaml`, `config/vidiq_mix.yaml`, `transform/seeds/line_keywords.csv`.
2. Task 12b: before the batch, make weekly-task.md write a manifest marker BEFORE each paid call and make the blocked-plan CLI message explain recovery (delete `<inbox>/<date>/plan.json`). Then run the batch per weekly-task.md → copy trimmed samples to `tests/fixtures/vidiq/` → `stg_vidiq__items` + vidIQ competition in the `vidiq_competition` CTE → `radar run --weekly` → ideas with tiktok/instagram evidence.
3. Final whole-branch review (most capable model) + one fix wave; then finishing-a-development-branch (merge/PR).

## Rulings already taken (see the ledger for the rest)
- vidIQ raw outputs + manifest go to `RADAR_DATA_DIR/vidiq_inbox/<date>/`, and `ingest_vidiq` wraps them into bronze envelopes.
- CLI `--source youtube|github|all`; Task 12 adds `vidiq`. Manual CSVs need no ingest because dbt reads them directly.
- Task 6:
  - n-grams are dropped if they start or end with a stopword;
  - `observed_at` is read as TIMESTAMPTZ and converted to UTC;
  - `fit` = mean of each item's strongest keyword weight for the topic's line;
  - GitHub title = repo name + description.
- CI exercises dbt via pytest, which copies the fixtures to tmp.

## Open decisions / actions for Edgar
- Provide `YOUTUBE_API_KEY` in `.env` before Task 11's live check. GitHub uses `gh auth token` at runtime.
- Review `config/seeds.yaml` and `transform/seeds/line_keywords.csv`.
- Approve, in one batch near the end:
  - installing the daily Windows task;
  - creating the weekly Claude Code scheduled task for vidIQ;
  - the first real vidIQ batch (≤30 credits; balance 150, resets 2026-12-14);
  - `gh repo create benedetto597/bscode-trend-radar --public`.
- Create the Instagram BSCode (Creator) and TikTok BSCode accounts; Meta App Review for phase 3.

## Token-saving mode (requested by Edgar)
- Resume from this file + `git log`, not by re-reading the spec/plan.
- Subagent models:
  - Sonnet for mechanical implementers;
  - Haiku for trivial ones;
  - Opus only for delicate tasks (scoring SQL, vidIQ parsing, final review).
- Independent reviews only on risky tasks (7 scoring, 8 export, 9 purge, 12 vidIQ, final).
- Testing: targeted tests and `dbt build --select` while iterating; full suite once per task.
- Use grep or ranges instead of full-file reads; keep reports short.
