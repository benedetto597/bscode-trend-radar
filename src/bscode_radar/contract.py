"""Shared SQLite contract database (`ideas` table) read by the bscode-studio app."""

import sqlite3
from pathlib import Path

IDEAS_COLUMNS: tuple[str, ...] = (
    "id",
    "created_at",
    "platform",
    "content_line",
    "language",
    "title_hint",
    "keywords",
    "evidence",
    "score",
    "status",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ideas (
    id TEXT PRIMARY KEY,
    created_at TEXT,
    platform TEXT CHECK (platform IN
        ('youtube', 'tiktok', 'instagram', 'facebook', 'github', 'multi')),
    content_line TEXT CHECK (content_line IN
        ('educacion', 'lyrics', 'productos', 'repos')),
    language TEXT CHECK (language IN ('es', 'en')),
    title_hint TEXT,
    keywords TEXT,
    evidence TEXT,
    score REAL,
    status TEXT CHECK (status IN ('new', 'selected', 'used', 'discarded'))
)
"""


def connect_contract(path: Path) -> sqlite3.Connection:
    """Open (creating if needed) the contract DB with WAL and a 5s busy timeout."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(_SCHEMA)
    conn.commit()
    return conn
