# Checkpoint — bscode-trend-radar (phases 1–2)

Updated: 2026-12-26 · lower cap for the lines Studio does not pick on its own.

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

Test suite on 2026-12-26: `pytest -q` 297 passed; ruff clean.

## Pending — exact next step
1. Around late January: re-measure lyrics and productos with the rotated vidIQ batches.

Decided on 2026-12-25:
- Daily expiry is on (first apply: 0 ideas; `new` ideas past 30 days: 8 on 12-30, 45 on 01-06, all 181 by 01-26 if nobody touches them). `radar expire --off` stops it, `radar expire --undo` restores. Copy of the DB: `bscode.db.bak-2026-12-25-caducidad`.
- The suggested discard group (83 ideas) was not approved: no idea status was changed.
- 2026-12-26: `lyrics`, `productos` and `repos` take 5 new ideas per language a week (`per_bucket` in `config/filters.yaml`); `educacion` stays at 10. Exported ideas are never removed by the cap. Simulated on copied data: a new week gets 47 ideas instead of 72.

## Done 2026-12-25 (audit)
- GitHub warnings name the failing repo or query. The recurring 404s were `NinjaStation/phonebox-pro` and `flint63-code/gitdesk-windows` (both gone from GitHub); none since 12-17.
- `.wrangler/` ignored.
- vidIQ rotation: with a weekly run and `ttl_days: 7` the first value won every time (5 of 6 queries identical on 11-29, 12-06 and 12-20), so lyrics and gift queries were never asked. Now never-used values go first, then the oldest.
- Lyrics/productos re-check on the 3 saved batches: no vidIQ item matches their keywords, so both lines still rest on YouTube (plus GitHub noise). Re-measure a month after the rotation fix.
- Reversible 30-day expiry (`radar expire`, off until `--apply`) and a bounded adjustment (±5 points) by (content line, source platform) from published radar Shorts, read-only from `studio.db`. Sample on 12-25: 8 Shorts, all `educacion`; tiktok +0.57, multi -0.51. Studio already adds its own bonus per theme.
- GitHub bronze retention: not needed now (56 MB, 2,893 files).

## Weak-topic filter (approved 2026-12-25)
- New ideas only (exported ones are never touched): `repos` must be a repository; `config/filters.yaml` lists generic topics; a lyrics topic must name something, one idea per shared video or significant word; a topic with a live idea (pending, or from the last 8 weeks) is not exported again.
- Simulated next week on copied data: 62 new ideas instead of 76; `productos/es` 6 to 2, the other buckets stay at 10.
- Repositories are not detected as Spanish, so `repos/es` also offers the `repos/en` repositories with the Spanish title; they only fill free room.

## Open decisions / actions for Edgar
- Optional: review `config/seeds.yaml` and `transform/seeds/line_keywords.csv`.
- Phases 3–5 have no plan yet. Phase 3 needs the Instagram and TikTok BSCode accounts and Meta App Review.

## Rulings already taken (see the ledger for the rest)
- vidIQ raw outputs + manifest go to `RADAR_DATA_DIR/vidiq_inbox/<date>/`, and `ingest_vidiq` wraps them into bronze envelopes.
- CLI `--source youtube|github|all`; Task 12 adds `vidiq`. Manual CSVs need no ingest because dbt reads them directly.
- Task 6:
  - n-grams are dropped if they start or end with a stopword;
  - `observed_at` is read as TIMESTAMPTZ and converted to UTC;
  - `fit` = mean of each item's strongest keyword weight for the topic's line;
  - GitHub title = repo name + description.
- CI exercises dbt via pytest, which copies the fixtures to tmp.

## Token-saving mode (requested by Edgar)
- Resume from this file + `git log`, not by re-reading the spec/plan.
- Subagent models:
  - Sonnet for mechanical implementers;
  - Haiku for trivial ones;
  - Opus only for delicate tasks (scoring SQL, vidIQ parsing, final review).
- Independent reviews only on risky tasks (7 scoring, 8 export, 9 purge, 12 vidIQ, final).
- Testing: targeted tests and `dbt build --select` while iterating; full suite once per task.
- Use grep or ranges instead of full-file reads; keep reports short.
