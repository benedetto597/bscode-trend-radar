"""Source connectors that land raw API responses in bronze."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class IngestResult:
    files_written: int = 0
    units_used: int = 0
    skipped: list[str] = field(default_factory=list)
