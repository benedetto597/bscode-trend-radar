"""Run the dbt project in `transform/` in-process against the DuckDB warehouse."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from dbt.adapters.duckdb.connections import DuckDBConnectionManager
from dbt.cli.main import dbtRunner, dbtRunnerResult

from bscode_radar.bronze import ensure_sentinels
from bscode_radar.settings import Settings

# Resolved from the package location, not the CWD: <repo>/src/bscode_radar/warehouse.py.
PROJECT_DIR = Path(__file__).resolve().parents[2] / "transform"
WAREHOUSE_ENV = "RADAR_WAREHOUSE"


@contextmanager
def _env(name: str, value: str) -> Iterator[None]:
    """Set an environment variable for the duration of the block, then restore it."""
    previous = os.environ.get(name)
    os.environ[name] = value
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = previous


def _release_warehouse() -> None:
    """Close the DuckDB instance dbt-duckdb keeps open in-process after an invoke.

    Left open, it holds the warehouse file, and any later connection from this process with
    a different configuration (e.g. read_only=True) fails.
    """
    env = DuckDBConnectionManager._ENV
    if env is not None:
        env.close()
    DuckDBConnectionManager.close_all_connections()


def _failure(args: list[str], result: dbtRunnerResult) -> str:
    command = args[0] if args else "dbt"
    if result.exception is not None:
        return f"dbt {command} failed: {result.exception}"
    failed = [
        f"{r.node.unique_id} ({r.status}): {r.message}"
        for r in getattr(result.result, "results", [])
        if str(r.status) in {"error", "fail", "runtime error"}
    ]
    return f"dbt {command} failed: " + ("; ".join(failed) or "unknown error")


def run_dbt(settings: Settings, args: list[str], extra_vars: dict | None = None) -> None:
    """Invoke dbt with `args` (e.g. ["build"]); raise RuntimeError if dbt does not succeed."""
    ensure_sentinels(settings.bronze_dir, settings.manual_dir)
    settings.warehouse_path.parent.mkdir(parents=True, exist_ok=True)
    dbt_vars = {
        "bronze_dir": settings.bronze_dir.as_posix(),
        "manual_dir": settings.manual_dir.as_posix(),
        **(extra_vars or {}),
    }
    cli_args = [
        *args,
        "--project-dir",
        str(PROJECT_DIR),
        "--profiles-dir",
        str(PROJECT_DIR),
        "--vars",
        json.dumps(dbt_vars),
    ]
    with _env(WAREHOUSE_ENV, settings.warehouse_path.as_posix()):
        try:
            result = dbtRunner().invoke(cli_args)
        finally:
            _release_warehouse()
    if not result.success:
        raise RuntimeError(_failure(args, result))
