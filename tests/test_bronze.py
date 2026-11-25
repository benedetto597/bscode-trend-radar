import json
from datetime import UTC, date, datetime

import pytest

from bscode_radar.bronze import (
    SENTINEL_SOURCE,
    SOURCES,
    bronze_key,
    bronze_path,
    ensure_sentinels,
    write_bronze,
)

OBSERVED = datetime(2026, 11, 24, 8, 30, tzinfo=UTC)


def test_write_is_idempotent(tmp_path):
    first = write_bronze(tmp_path, "youtube", "videos.list", {"id": "abc"}, {"v": 1}, OBSERVED)
    content = first.read_text(encoding="utf-8")
    second = write_bronze(tmp_path, "youtube", "videos.list", {"id": "abc"}, {"v": 2}, OBSERVED)
    assert second == first
    assert second.read_text(encoding="utf-8") == content


def test_envelope_and_path(tmp_path):
    path = write_bronze(tmp_path, "youtube", "videos.list", {"id": "abc"}, {"v": 1}, OBSERVED)
    expected = bronze_path(tmp_path, "youtube", "videos.list", {"id": "abc"}, date(2026, 11, 24))
    assert path == expected
    assert path.parent == tmp_path / "youtube" / "2026-11-24"
    assert path.name == f"videos_list-{bronze_key('youtube', 'videos.list', {'id': 'abc'})}.json"
    envelope = json.loads(path.read_text(encoding="utf-8"))
    assert envelope == {
        "source": "youtube",
        "endpoint": "videos.list",
        "params": {"id": "abc"},
        "observed_at": "2026-11-24T08:30:00+00:00",
        "payload": {"v": 1},
    }


def test_bronze_key_is_stable_and_order_independent():
    a = bronze_key("github", "search/repos", {"q": "x", "page": 1})
    b = bronze_key("github", "search/repos", {"page": 1, "q": "x"})
    assert a == b and len(a) == 16
    assert a != bronze_key("github", "search/repos", {"q": "y", "page": 1})


def test_day_is_utc_date_of_observed_at(tmp_path):
    from datetime import timedelta, timezone

    local = datetime(2026, 11, 23, 22, 0, tzinfo=timezone(timedelta(hours=-8)))  # 06:00Z next day
    path = write_bronze(tmp_path, "github", "search/repos", {}, {}, local)
    assert path.parent.name == "2026-11-24"
    assert json.loads(path.read_text())["observed_at"] == "2026-11-24T06:00:00+00:00"


@pytest.mark.parametrize("secret", ["key", "access_token", "token"])
def test_rejects_secret_params(tmp_path, secret):
    with pytest.raises(ValueError):
        write_bronze(tmp_path, "youtube", "videos.list", {secret: "x"}, {}, OBSERVED)
    assert not list(tmp_path.rglob("*.json"))


def test_rejects_naive_datetime(tmp_path):
    with pytest.raises(ValueError):
        write_bronze(tmp_path, "youtube", "videos.list", {}, {}, datetime(2026, 11, 24, 8, 30))


def test_sentinels_created(tmp_path):
    bronze, manual = tmp_path / "bronze", tmp_path / "manual"
    ensure_sentinels(bronze, manual)
    for source in SOURCES:
        sentinel = bronze / source / "_sentinel" / "sentinel.json"
        assert sentinel.is_file()
        data = json.loads(sentinel.read_text(encoding="utf-8"))
        assert data["source"] == SENTINEL_SOURCE and data["payload"] == {}
    lines = (manual / "_sentinel.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "platform,url,title,language,views,followers,published_at,notes"
    assert lines[1].startswith("__sentinel__,")
    assert len(lines) == 2
    before = (manual / "_sentinel.csv").read_text(encoding="utf-8")
    ensure_sentinels(bronze, manual)
    assert (manual / "_sentinel.csv").read_text(encoding="utf-8") == before


def test_no_temp_file_left_after_write(tmp_path):
    path = write_bronze(tmp_path, "youtube", "videos.list", {"id": "abc"}, {"v": 1}, OBSERVED)
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name]


def test_failed_write_leaves_nothing_and_retry_succeeds(tmp_path, monkeypatch):
    import bscode_radar.bronze as bronze

    def boom(fd):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(bronze.os, "fsync", boom)
        with pytest.raises(OSError):
            write_bronze(tmp_path, "youtube", "videos.list", {"id": "abc"}, {"v": 1}, OBSERVED)
    day_dir = tmp_path / "youtube" / "2026-11-24"
    assert list(day_dir.iterdir()) == []
    path = write_bronze(tmp_path, "youtube", "videos.list", {"id": "abc"}, {"v": 1}, OBSERVED)
    assert json.loads(path.read_text(encoding="utf-8"))["payload"] == {"v": 1}


def test_publish_never_clobbers_existing_file(tmp_path):
    from bscode_radar.bronze import _write_envelope

    target = tmp_path / "x.json"
    target.write_text("original", encoding="utf-8")
    _write_envelope(target, {"a": 1})
    assert target.read_text(encoding="utf-8") == "original"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["x.json"]
