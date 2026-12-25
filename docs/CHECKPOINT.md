# Checkpoint — bscode-trend-radar (phases 1–2)

Updated: 2026-12-25 · `main` = `6d27d40` (published, CI green). Audit work sits in local branches `worktree-auditoria-radar` and `gemini/T-0215`, not merged, not pushed.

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
1. With Edgar's OK: in `worktree-auditoria-radar`, `git merge --squash gemini/T-0215`, `ruff format tests/test_results.py`, full suite, commit; then merge into `main` and push. Before Sunday 2026-12-27 so that vidIQ batch uses the rotation fix. Then drop `gemini/T-0214` and `gemini/T-0215`.
2. First expiry on real data (needs his OK): `radar expire` shows the count, `radar expire --apply` expires and turns the daily expiry on. `new` ideas past 30 days: 0 on 12-25, 8 on 12-30, 45 on 01-06, all 181 by 01-26 if nobody touches them.
3. Idea triage: a shortlist and a suggested discard group were handed to Edgar (kept outside the repo).

## Done 2026-12-25 (audit)
- GitHub warnings name the failing repo or query. The recurring 404s were `NinjaStation/phonebox-pro` and `flint63-code/gitdesk-windows` (both gone from GitHub); none since 12-17.
- `.wrangler/` ignored.
- vidIQ rotation: with a weekly run and `ttl_days: 7` the first value won every time (5 of 6 queries identical on 11-29, 12-06 and 12-20), so lyrics and gift queries were never asked. Now never-used values go first, then the oldest.
- Lyrics/productos re-check on the 3 saved batches: no vidIQ item matches their keywords, so both lines still rest on YouTube (plus GitHub noise). Re-measure a month after the rotation fix.
- In `gemini/T-0215`: reversible 30-day expiry (`radar expire`, off until `--apply`) and a bounded adjustment (±5 points) by (content line, source platform) from published radar Shorts, read-only from `studio.db`. Sample on 12-25: 8 Shorts, all `educacion`; tiktok +0.57, multi -0.51. Studio already adds its own bonus per theme.
- Combined snapshot: 279 tests passed, ruff clean.
- GitHub bronze retention: not needed now (56 MB, 2,893 files).

## Open decisions / actions for Edgar
- Ideas pile up mainly because the radar exports up to 80 a week over four lines while Studio only picks `educacion` on its own. Lower `per_bucket` (10) for the other lines?
- Optional: review `config/seeds.yaml` and `transform/seeds/line_keywords.csv`.
- Phases 3–5 have no plan yet.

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
