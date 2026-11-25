from datetime import UTC, datetime

import pytest

from bscode_radar.ledger import Ledger, cycle_start


def z(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@pytest.fixture
def ledger(tmp_path):
    return Ledger(tmp_path / "ledgers" / "ledger.db")


def test_youtube_units_pt_day(ledger):
    ledger.record_youtube("search.list", 100, z("2026-11-24T07:30Z"))  # PT 11-23 23:30
    ledger.record_youtube("videos.list", 1, z("2026-11-24T08:30Z"))  # PT 11-24 00:30
    ledger.record_youtube("videos.list", 1, z("2026-11-25T07:59Z"))  # PT 11-24 23:59
    assert ledger.youtube_units_on(z("2026-11-24T08:30Z")) == 2
    assert ledger.youtube_units_on(z("2026-11-24T07:30Z")) == 100
    assert ledger.youtube_units_on(z("2026-11-30T12:00Z")) == 0


def test_naive_datetimes_rejected(ledger):
    naive = datetime(2026, 11, 24, 8, 30)
    with pytest.raises(ValueError):
        ledger.record_youtube("videos.list", 1, naive)
    with pytest.raises(ValueError):
        ledger.youtube_units_on(naive)
    with pytest.raises(ValueError):
        ledger.record_vidiq("k", "t", 5, None, None, naive)
    with pytest.raises(ValueError):
        ledger.vidiq_credits_in_cycle(naive)
    with pytest.raises(ValueError):
        ledger.vidiq_called_since("k", naive)
    with pytest.raises(ValueError):
        cycle_start(naive)


def test_cycle_start_boundary():
    assert cycle_start(z("2026-12-14T00:00Z")) == datetime(2026, 12, 14, tzinfo=UTC)
    assert cycle_start(z("2026-12-13T23:59Z")) == datetime(2026, 11, 14, tzinfo=UTC)
    assert cycle_start(z("2027-01-02T10:00Z")) == datetime(2026, 12, 14, tzinfo=UTC)
    assert cycle_start(z("2026-12-20T10:00Z"), reset_day=1) == datetime(2026, 12, 1, tzinfo=UTC)


def test_cycle_start_converts_to_utc():
    from datetime import timedelta, timezone

    at = datetime(2026, 12, 13, 17, 0, tzinfo=timezone(timedelta(hours=-8)))  # 01:00Z on 14th
    assert cycle_start(at) == datetime(2026, 12, 14, tzinfo=UTC)


def test_vidiq_credits_in_cycle(ledger):
    ledger.record_vidiq("a", "outliers", 5, 130, 125, z("2026-11-13T12:00Z"))  # previous cycle
    ledger.record_vidiq("b", "outliers", 5, 125, 120, z("2026-11-14T00:00Z"))
    ledger.record_vidiq("c", "trending_videos", 5, None, None, z("2026-11-20T00:00Z"))
    ledger.record_vidiq("d", "outliers", 5, None, None, z("2026-11-25T00:00Z"))  # after `at`
    assert ledger.vidiq_credits_in_cycle(z("2026-11-20T00:00Z")) == 10
    assert ledger.vidiq_credits_in_cycle(z("2026-11-25T00:00Z")) == 15
    assert ledger.vidiq_credits_in_cycle(z("2026-11-13T12:00Z")) == 5


def test_called_since(ledger):
    ledger.record_vidiq("outliers:es", "outliers", 5, None, None, z("2026-11-20T00:00Z"))
    assert ledger.vidiq_called_since("outliers:es", z("2026-11-19T00:00Z"))
    assert ledger.vidiq_called_since("outliers:es", z("2026-11-20T00:00Z"))
    assert not ledger.vidiq_called_since("outliers:es", z("2026-11-20T00:00:01Z"))
    assert not ledger.vidiq_called_since("other", z("2026-11-19T00:00Z"))


def test_persists_across_instances(tmp_path):
    path = tmp_path / "l.db"
    Ledger(path).record_youtube("videos.list", 3, z("2026-11-24T12:00Z"))
    assert Ledger(path).youtube_units_on(z("2026-11-24T12:00Z")) == 3
