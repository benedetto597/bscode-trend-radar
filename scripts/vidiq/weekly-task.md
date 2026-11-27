# Weekly vidIQ batch for the BSCode trend radar

You are running unattended as a scheduled Claude Code task. Execute the steps below exactly. Python never calls vidIQ; you do, but only the calls in the plan.

## Steps

1. Change directory to the repo: `C:\Users\bened\Documents\Repositorios\bscode-trend-radar`.
2. Run `.venv\Scripts\radar.exe vidiq plan`. It prints the path of the plan JSON and the number of planned calls. If it plans 0 calls, skip to step 6.
3. Read the plan JSON at the printed path. It has `created_at`, `cycle_start`, `budget` and `calls`, each call with `tool`, `args`, `key`, `cost`, `ttl_days`, `target_file`.
4. Call the MCP tool `vidiq_balance` (it costs 0 credits) and remember the number as `balance_start`.
5. For each planned call, in plan order:
   1. Call exactly `tool` with exactly `args` (no added, removed or changed arguments).
   2. Write the raw tool output verbatim, UTF-8, to `target_file` (create parent directories). Do not summarize, trim or reformat it.
   3. Call `vidiq_balance` again; the previous balance is `balance_before`, this one is `balance_after`.
   4. Append `{"key": ..., "tool": ..., "file": <target_file>, "balance_before": ..., "balance_after": ...}` to the JSON array in `manifest.json`, located in the same directory as `target_file` (create it as `[]` if missing). Write it after every call, not at the end.
   5. If `balance_before - balance_after` is greater than the call's `cost`, stop the batch immediately and go to step 6.
6. Run `.venv\Scripts\radar.exe run --weekly` (it ingests the manifest, transforms, exports ideas and renders the report).
7. Finish with a 3-line summary: credits used (balance_start minus the last balance), ideas exported (from the `export-ideas` output line), report path (from the `report:` output line).

## Hard rules

- Never call any credit-costing vidIQ tool that is not in the plan. Only `vidiq_balance` may be called outside the plan.
- Stop if the balance drops by more than the planned cost of a call.
- Never retry a failed call; record nothing for it and continue with the next one.
- Never put credentials, tokens or account details in any file.
- Do not edit the plan, the config or any source code.
