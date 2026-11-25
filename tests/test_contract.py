import sqlite3
from pathlib import Path

import pytest

from bscode_radar.contract import IDEAS_COLUMNS, connect_contract

EXPECTED = [
    ("id", "TEXT"),
    ("created_at", "TEXT"),
    ("platform", "TEXT"),
    ("content_line", "TEXT"),
    ("language", "TEXT"),
    ("title_hint", "TEXT"),
    ("keywords", "TEXT"),
    ("evidence", "TEXT"),
    ("score", "REAL"),
    ("status", "TEXT"),
]


def _row(**overrides):
    row = {
        "id": "i1",
        "created_at": "2026-11-24T00:00:00Z",
        "platform": "youtube",
        "content_line": "educacion",
        "language": "es",
        "title_hint": "t",
        "keywords": "[]",
        "evidence": "[]",
        "score": 1.0,
        "status": "new",
    }
    row.update(overrides)
    return row


def _insert(conn, row):
    cols = ", ".join(row)
    marks = ", ".join(f":{c}" for c in row)
    conn.execute(f"INSERT INTO ideas ({cols}) VALUES ({marks})", row)


def test_schema_matches_contract(tmp_path: Path):
    conn = connect_contract(tmp_path / "sub" / "bscode.db")
    info = conn.execute("PRAGMA table_info(ideas)").fetchall()
    assert [(r["name"], r["type"]) for r in info] == EXPECTED
    assert tuple(n for n, _ in EXPECTED) == IDEAS_COLUMNS
    assert [r["name"] for r in info if r["pk"]] == ["id"]


def test_wal_and_timeout(tmp_path: Path):
    conn = connect_contract(tmp_path / "bscode.db")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_idempotent_and_preserves_rows(tmp_path: Path):
    path = tmp_path / "bscode.db"
    first = connect_contract(path)
    _insert(first, _row())
    first.commit()
    first.close()
    second = connect_contract(path)
    assert second.execute("SELECT id FROM ideas").fetchall()[0]["id"] == "i1"


@pytest.mark.parametrize(
    "field,value",
    [
        ("platform", "x"),
        ("content_line", "x"),
        ("language", "fr"),
        ("status", "done"),
    ],
)
def test_rejects_bad_enum(tmp_path: Path, field, value):
    conn = connect_contract(tmp_path / "bscode.db")
    with pytest.raises(sqlite3.IntegrityError):
        _insert(conn, _row(**{field: value}))
