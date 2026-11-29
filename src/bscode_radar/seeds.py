"""Discovery seeds (YouTube queries, GitHub qualifiers) and their daily rotation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

from bscode_radar.settings import REPO_ROOT


@dataclass(frozen=True)
class Seeds:
    youtube: dict[str, list[str]]
    github: list[str]


def load_seeds(path: Path = Path("config/seeds.yaml")) -> Seeds:
    """Read discovery seeds; a relative path is resolved from the repo root."""
    path = Path(path)
    if not path.is_absolute():
        path = REPO_ROOT / path
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    youtube = data.get("youtube") or {}
    return Seeds(
        youtube={lang: list(youtube.get(lang) or []) for lang in ("es", "en")},
        github=list(data.get("github") or []),
    )


def rotate(items: list[str], day: date, n: int) -> list[str]:
    """Deterministic window of `n` items starting at `day.toordinal() * n % len(items)`."""
    if not items or n <= 0:
        return []
    n = min(n, len(items))
    start = day.toordinal() * n % len(items)
    return [items[(start + i) % len(items)] for i in range(n)]
