# Checkpoint — bscode-trend-radar (phases 1–2)

Updated: 2026-11-30 · Branch: `main` (published) · HEAD 5f998bb · CI green.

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
1. Done 2026-11-30: YouTube key verified (1-unit call) + one YouTube ingest (65 files, 3040 units); mostPopular category 27 removed (404 in all regions); educacion fixes: tag_blocklist seed (word-level), GitHub min 50 stars outside `repos` (0f164d4, 5f998bb, CI green).
2. W48 triage done by Edgar (2026-11-30, before the 02:00 studio batch): 13 discarded; 4 KEEP + 9 REVIEW left `new`.
3. Done 2026-12-11: VN/CapCut/short-form spam words (vncode, avn, trending, reels, shorts, foryou, satisfying, …) added to `transform/seeds/tag_blocklist.csv`.
   Done 2026-12-24 (branch `feat/temas-con-varios-canales`, not merged): a topic needs two channels and topics backed by the same videos export one idea; `ytshorts` and `shortsfeed` blocklisted. On a copy of the real data the 34 topics of one channel (W51, educacion/es) are gone.
4. Next: after the 2026-12-06 vidIQ batch, re-check lyrics/productos; hardening done 2026-12-11 (manifest field validation → `bad_entry:<key>`, run lock `RADAR_DATA_DIR/radar.lock` with 3 h stale takeover, dbt target/logs under `RADAR_DATA_DIR/dbt/`); still open: GitHub bronze retention; phases 3–5 plans.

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
