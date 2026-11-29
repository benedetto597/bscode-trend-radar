"""Derived JSONL tables built from bronze for dbt (vidIQ items and keywords)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path

from bscode_radar.settings import Settings
from bscode_radar.sources.vidiq_parse import parse_vidiq

log = logging.getLogger(__name__)

ITEMS_FILE = "vidiq_items.jsonl"
KEYWORDS_FILE = "vidiq_keywords.jsonl"


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    """Atomically replace `path` (an empty list leaves a valid, empty file)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def build_vidiq_derived(settings: Settings) -> tuple[int, int]:
    """Rewrite the vidIQ items/keywords JSONL from every vidIQ bronze envelope.

    Returns (n_items, n_keywords). Sentinels and unreadable envelopes are skipped.
    """
    items: list[dict] = []
    keywords: list[dict] = []
    for path in sorted((settings.bronze_dir / "vidiq").glob("*/*.json")):
        if path.parent.name == "_sentinel":
            continue
        try:
            envelope = json.loads(path.read_text(encoding="utf-8"))
            params = envelope.get("params") or {}
            tool = params.get("tool") or envelope.get("endpoint")
            observed_at = envelope["observed_at"]
            parsed = parse_vidiq(tool, envelope.get("payload"), params.get("args") or {})
        except (OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
            log.warning("skipping unreadable vidIQ envelope %s: %s", path.name, exc)
            continue
        for item in parsed["items"]:
            digest = hashlib.md5(item["url"].encode("utf-8"), usedforsecurity=False).hexdigest()
            items.append(
                {
                    **item,
                    "observed_at": observed_at,
                    "tool": tool,
                    "item_id": f"vidiq:{item['platform']}:{digest}",
                }
            )
        keywords.extend(
            {**kw, "observed_at": observed_at, "tool": tool} for kw in parsed["keywords"]
        )
    _write_jsonl(settings.derived_dir / ITEMS_FILE, items)
    _write_jsonl(settings.derived_dir / KEYWORDS_FILE, keywords)
    return len(items), len(keywords)
