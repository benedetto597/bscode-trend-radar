"""Runtime settings loaded from the environment / .env."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

# Resolved from the package location, not the CWD: <repo>/src/bscode_radar/settings.py.
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BSCODE_DATA_DIR = Path.home() / "Documents" / "Repositorios" / "bscode-data"


@dataclass(frozen=True)
class Settings:
    bscode_data_dir: Path
    radar_data_dir: Path
    youtube_api_key: str | None = field(default=None, repr=False)
    github_token: str | None = field(default=None, repr=False)
    youtube_daily_unit_cap: int = 5000
    vidiq_cycle_credit_cap: int = 130
    vidiq_weekly_target: int = 30
    vidiq_cycle_reset_day: int = 14

    @property
    def contract_db(self) -> Path:
        return self.bscode_data_dir / "bscode.db"

    @property
    def studio_db(self) -> Path:
        return self.bscode_data_dir / "studio.db"

    @property
    def bronze_dir(self) -> Path:
        return self.radar_data_dir / "bronze"

    @property
    def warehouse_path(self) -> Path:
        return self.radar_data_dir / "warehouse.duckdb"

    @property
    def derived_dir(self) -> Path:
        return self.radar_data_dir / "derived"

    @property
    def ledger_path(self) -> Path:
        return self.radar_data_dir / "ledgers" / "ledger.db"

    @property
    def reports_dir(self) -> Path:
        return self.radar_data_dir / "reports"

    @property
    def manual_dir(self) -> Path:
        return self.radar_data_dir / "manual"

    @property
    def logs_dir(self) -> Path:
        return self.radar_data_dir / "logs"

    @property
    def vidiq_inbox_dir(self) -> Path:
        return self.radar_data_dir / "vidiq_inbox"

    @property
    def dbt_target_dir(self) -> Path:
        """dbt artifacts (manifest, compiled SQL) live with the data, not in the repo."""
        return self.radar_data_dir / "dbt" / "target"

    @property
    def dbt_log_dir(self) -> Path:
        return self.radar_data_dir / "dbt" / "logs"

    @property
    def lock_path(self) -> Path:
        return self.radar_data_dir / "radar.lock"

    @property
    def vidiq_plan_path(self) -> Path:
        return self.radar_data_dir / "vidiq_plan.json"

    @property
    def expiry_flag_path(self) -> Path:
        return self.radar_data_dir / "expiry.enabled"


def _gh_auth_token() -> str | None:
    """Best-effort token from the GitHub CLI. The value is never logged."""
    if shutil.which("gh") is None:
        return None
    try:
        result = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    token = result.stdout.strip()
    return token if result.returncode == 0 and token else None


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a positive integer, got {raw!r}") from None
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer, got {raw!r}")
    return value


def _text(env: Mapping[str, str], name: str) -> str | None:
    return (env.get(name) or "").strip() or None


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    if env is None:
        env = {
            **{k: v for k, v in dotenv_values(REPO_ROOT / ".env").items() if v is not None},
            **os.environ,
        }
    bscode_dir = Path(_text(env, "BSCODE_DATA_DIR") or DEFAULT_BSCODE_DATA_DIR)
    radar_dir = Path(_text(env, "RADAR_DATA_DIR") or bscode_dir / "radar")
    return Settings(
        bscode_data_dir=bscode_dir,
        radar_data_dir=radar_dir,
        youtube_api_key=_text(env, "YOUTUBE_API_KEY"),
        github_token=_text(env, "GITHUB_TOKEN") or _gh_auth_token(),
        youtube_daily_unit_cap=_int(env, "RADAR_YT_DAILY_UNITS", 5000),
        vidiq_cycle_credit_cap=_int(env, "RADAR_VIDIQ_CYCLE_CAP", 130),
    )


def configure_logging(logs_dir: Path) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(logs_dir / "radar.log", encoding="utf-8"),
            logging.StreamHandler(),
        ],
        force=True,
    )
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
