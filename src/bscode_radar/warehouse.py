"""Run the dbt project in `transform/` against the DuckDB warehouse, in a subprocess."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from numbers import Real
from pathlib import Path

import yaml

from bscode_radar.bronze import ensure_sentinels
from bscode_radar.derived import build_vidiq_derived
from bscode_radar.settings import Settings

# Resolved from the package location, not the CWD: <repo>/src/bscode_radar/warehouse.py.
REPO_ROOT = Path(__file__).resolve().parents[2]
PROJECT_DIR = REPO_ROOT / "transform"
WAREHOUSE_ENV = "RADAR_WAREHOUSE"
WEIGHT_KEYS = ("velocity", "outlier", "fit", "competition", "freshness", "multi_bonus")
OUTPUT_TAIL_LINES = 40

# A fresh interpreter per run: dbt-duckdb keeps the DuckDB file open in-process after an
# invoke, which would block later connections from this process (e.g. read_only=True).
_DBT_ENTRYPOINT = (
    "import sys; from dbt.cli.main import dbtRunner; "
    "sys.exit(0 if dbtRunner().invoke(sys.argv[1:]).success else 1)"
)


def load_weights(path: Path = Path("config/scoring.yaml")) -> dict:
    """Read the gold scoring weights; a relative path is resolved from the repo root."""
    path = Path(path)
    if not path.is_absolute():
        path = REPO_ROOT / path
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or set(data) != set(WEIGHT_KEYS):
        raise ValueError(f"scoring weights in {path} must have exactly the keys {WEIGHT_KEYS}")
    bad = [k for k, v in data.items() if not isinstance(v, Real) or isinstance(v, bool)]
    if bad:
        raise ValueError(f"scoring weights in {path} must be numbers: {bad}")
    return {key: data[key] for key in WEIGHT_KEYS}


def run_dbt(settings: Settings, args: list[str], extra_vars: dict | None = None) -> None:
    """Run dbt with `args` (e.g. ["build"]); raise RuntimeError if dbt does not succeed.

    Vars: bronze/manual/derived dirs and `weights` from config/scoring.yaml; `extra_vars` override.
    """
    ensure_sentinels(settings.bronze_dir, settings.manual_dir)
    settings.warehouse_path.parent.mkdir(parents=True, exist_ok=True)
    build_vidiq_derived(settings)
    dbt_vars = {
        "bronze_dir": settings.bronze_dir.as_posix(),
        "manual_dir": settings.manual_dir.as_posix(),
        "derived_dir": settings.derived_dir.as_posix(),
        "weights": load_weights(),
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
    completed = subprocess.run(
        [sys.executable, "-c", _DBT_ENTRYPOINT, *cli_args],
        # UTF-8 pipes: dbt prints non-ASCII (e.g. unit-test diffs, titles) and the Windows
        # default code page would make its logger fail on them.
        env={
            **os.environ,
            WAREHOUSE_ENV: settings.warehouse_path.as_posix(),
            "PYTHONIOENCODING": "utf-8",
        },
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=PROJECT_DIR,
    )
    if completed.returncode != 0:
        command = args[0] if args else "dbt"
        lines = (completed.stdout or "").splitlines() + (completed.stderr or "").splitlines()
        tail = "\n".join(lines[-OUTPUT_TAIL_LINES:])
        raise RuntimeError(f"dbt {command} failed (exit {completed.returncode}):\n{tail}")
