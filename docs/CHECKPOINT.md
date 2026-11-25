# Checkpoint — bscode-trend-radar (phases 1–2)

Updated: 2026-11-25 · Branch: `feat/phase1-2` · HEAD: `361eae9` · Working tree clean.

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
| 6 dbt staging + silver | c8b4fbe..361eae9 | **implemented, review interrupted** |

Test suite at 361eae9: `pytest -q` 74 passed; `dbt build` on fixtures PASS=43.

## Pending — exact next step
1. **Re-run the Task 6 review** (it was interrupted). Base `c8b4fbe`, head `361eae9`; diff package `.superpowers/sdd/.../review-c8b4fbe..361eae9.diff`. Scope it to three risks:
   - `run_dbt` closes dbt-duckdb's connection through the private `DuckDBConnectionManager._ENV`. Check how fragile that is and whether there is a public alternative (subprocess `dbt`, adapter cleanup).
   - Topic-discovery SQL matches the brief: support ≥2 per language+week, collapse at ≥80%, majority line, GitHub `repo:` topics with support 1. Unit tests must pin each rule.
   - An empty bronze dir builds cleanly with 0 rows.
2. Then Tasks 7–14 in order:
   - 7 gold scoring
   - 8 export to `ideas`
   - 9 purge at 30 days
   - 10 report
   - 11 CLI + daily schedule
   - 12 vidIQ batch
   - 13 manual CSV
   - 14 docs/README/publish
3. Final whole-branch review, then decide on merge/PR.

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
