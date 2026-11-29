# Checkpoint — bscode-trend-radar (phases 1–2)

Updated: 2026-11-28 · Branch: `feat/phase1-2` · HEAD: `4e61a6a` · Final review clean; ready to merge.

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
| 12b vidIQ batch + parsing | 128e787..b3448e9 | first real batch 30 credits (150→120); 28 ideas exported with GitHub/TikTok/Instagram/YouTube evidence |

Test suite at 4e61a6a: `pytest -q` 223 passed; ruff clean.

## Pending — exact next step
1. Final whole-branch review done (opus) + one fix wave (purge of vidIQ inbox, retention by observed_at, bad-manifest isolation, README/sources aligned, CI least privilege) → re-review clean. Parked: manifest entry-field type validation (fails closed).
2. Edgar decides: merge feat/phase1-2 into main locally, or publish repo + PR.
3. Edgar's pending approvals/inputs: YouTube API key; install daily task; weekly Claude scheduled task (vidIQ); public repo; review seeds/line_keywords/vidiq_mix (lyrics topics noisy, rising keywords off-niche).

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
