# Weekly vidIQ batch for the BSCode trend radar

You are running unattended as a scheduled Claude Code task. Execute the steps below exactly. Python never calls vidIQ; you do, but only the calls in the plan.

## Steps

1. All commands run in PowerShell on Windows. `<repo>` is the repo root: the folder two levels above this file (the one containing this file's `../..`). Change directory to `<repo>`.
2. Run `.venv\Scripts\radar.exe vidiq plan`. It prints the path of the plan JSON and the number of planned calls. If it plans 0 calls, skip to step 6.
3. Read the plan JSON at the printed path. It has `created_at`, `cycle_start`, `budget` and `calls`, each call with `tool`, `args`, `key`, `cost`, `ttl_days`, `target_file`. Before spending anything verify BOTH: `created_at` is today's date in UTC, and the plan's directory (the date folder holding `plan.json`) contains no `manifest.json` yet (a leftover manifest, even from a crashed run, means: stop, no paid calls). If either check fails (the command refused to make a new plan, or the plan is old or already executed), do NOT call any paid tool: skip to step 6.
4. Call the MCP tool `vidiq_balance` (it costs 0 credits) and remember the number as `balance_start`. If `balance_start` is lower than the sum of the planned `cost` values, stop and skip to step 6.
5. Create `manifest.json` as `[]` in the plan's date directory (same directory as `plan.json` and the `target_file`s) before the first paid call. For each planned call, in plan order:
   1. Call `vidiq_balance`; the number is `balance_before`.
   2. BEFORE the paid call, append `{"key": ..., "tool": ..., "file": <target_file>, "balance_before": ..., "balance_after": null, "status": "started"}` to the JSON array in `manifest.json` and save it.
   3. Call exactly `tool` with exactly `args` (no added, removed or changed arguments).
   4. Write the raw tool output verbatim, UTF-8, to `target_file` (create parent directories). Do not summarize, trim or reformat it.
   5. Call `vidiq_balance` again; this is `balance_after`. Update that same manifest entry: set `balance_after` and `"status": "done"`.
   6. If `balance_before - balance_after` is greater than the call's `cost`, stop the batch immediately and go to step 6.
   If a call fails, leave its entry as `started` (never delete it, it may have spent credits) and continue with the next call.
6. Run `.venv\Scripts\radar.exe run --weekly` (it ingests the manifest, transforms, exports ideas and renders the report).
7. Finish with a 3-line summary: credits used (balance_start minus the last balance), ideas exported (from the `export-ideas` output line), report path (from the `report:` output line).

## Hard rules

- Never call any credit-costing vidIQ tool that is not in the plan. `vidiq_balance` (0 credits) is the only tool allowed outside the plan.
- Stop if the balance drops by more than the planned cost of a call.
- Never retry a failed call; leave its manifest entry as `started` and continue with the next one.
- Never put credentials, tokens or account details in any file.
- Do not edit the plan, the config or any source code.
