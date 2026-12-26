from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from bscode_radar.contract import connect_contract
from bscode_radar.expiry import expire_ideas
from bscode_radar.export import export_ideas, iso_week, title_hint
from bscode_radar.topic_filter import load_filters

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
LAST_WEEK = NOW - timedelta(days=7)


def warehouse(path: Path, now: datetime, cands: list[tuple], videos: dict | None = None) -> Path:
    """cands: (line, lang, topic_key, score). videos: {(line, lang, topic_key): [url]}."""
    week = iso_week(now.date())
    path.unlink(missing_ok=True)
    con = duckdb.connect(str(path))
    con.execute("CREATE SCHEMA gold")
    con.execute(
        "CREATE TABLE gold.idea_candidates (content_line VARCHAR, language VARCHAR,"
        " topic_key VARCHAR, iso_week VARCHAR, platform VARCHAR, velocity DOUBLE,"
        " outlier DOUBLE, fit DOUBLE, competition DOUBLE, freshness DOUBLE, score DOUBLE,"
        " keywords VARCHAR[])"
    )
    con.execute(
        "CREATE TABLE gold.idea_evidence (topic_key VARCHAR, content_line VARCHAR,"
        " language VARCHAR, iso_week VARCHAR, rank INTEGER, platform VARCHAR, url VARCHAR,"
        " metric_name VARCHAR, metric_value DOUBLE, observed_at TIMESTAMP)"
    )
    for line, lang, topic, score in cands:
        con.execute(
            "INSERT INTO gold.idea_candidates VALUES (?,?,?,?,'youtube',0.5,0.4,0.3,0.2,0.1,?,?)",
            [line, lang, topic, week, score, [topic]],
        )
    for (line, lang, topic), urls in (videos or {}).items():
        for rank, url in enumerate(urls, 1):
            con.execute(
                "INSERT INTO gold.idea_evidence VALUES (?,?,?,?,?,'youtube',?,'views',1.0,?)",
                [topic, line, lang, week, rank, url, datetime(2026, 11, 25)],
            )
    con.close()
    return path


def export(tmp_path, cands, videos=None, now=NOW, filters=True):
    wh = warehouse(tmp_path / "wh.duckdb", now, cands, videos)
    return export_ideas(wh, tmp_path / "c.db", now, filters=load_filters() if filters else None)


def titles(tmp_path, status: str | None = None) -> set[str]:
    conn = connect_contract(tmp_path / "c.db")
    try:
        rows = conn.execute("SELECT title_hint, status FROM ideas").fetchall()
    finally:
        conn.close()
    return {r["title_hint"] for r in rows if status is None or r["status"] == status}


def hint(line: str, lang: str, topic: str) -> str:
    return title_hint(line, lang, topic)


def test_repos_line_only_takes_repositories(tmp_path):
    res = export(
        tmp_path,
        [
            ("repos", "en", "repo:owner/tool", 50.0),
            ("repos", "en", "openai skydive", 90.0),
            ("educacion", "en", "red black tree", 90.0),
        ],
    )
    assert titles(tmp_path) == {
        hint("repos", "en", "repo:owner/tool"),
        hint("repos", "es", "repo:owner/tool"),
        hint("educacion", "en", "red black tree"),
    }
    assert (res.inserted, res.filtered) == (3, 1)


def test_a_spanish_repository_is_not_doubled(tmp_path):
    cands = [("repos", "en", "repo:owner/tool", 90.0), ("repos", "es", "repo:owner/tool", 50.0)]
    assert export(tmp_path, cands).inserted == 2


def test_mirrored_repositories_never_push_out_ideas_already_exported(tmp_path):
    old = [("repos", "es", f"topic {i}", 10.0) for i in range(10)]
    export(tmp_path, old, filters=False)
    before = titles(tmp_path, "new")
    new = ("repos", "en", "repo:owner/tool", 99.0)
    res = export(tmp_path, [*old, new], now=NOW + timedelta(hours=1))
    assert res.removed_stale == 0
    # the Spanish list is already full: only the English idea is added
    assert titles(tmp_path, "new") - before == {hint("repos", "en", "repo:owner/tool")}


def test_blocked_topics_ignore_case_and_accents(tmp_path):
    res = export(
        tmp_path,
        [
            ("educacion", "es", "Tecnología", 90.0),
            ("educacion", "es", "noticias", 90.0),
            ("educacion", "es", "noticias de redes neuronales", 50.0),
        ],
    )
    assert titles(tmp_path) == {hint("educacion", "es", "noticias de redes neuronales")}
    assert res.filtered == 2


def test_blocked_topics_of_one_line_only(tmp_path):
    config = tmp_path / "filters.yaml"
    config.write_text(
        "blocked_topics:\n  all: []\n  productos: [bad bunny]\nsong_words: []\n",
        encoding="utf-8",
    )
    wh = warehouse(
        tmp_path / "wh.duckdb",
        NOW,
        [("productos", "es", "bad bunny", 90.0), ("lyrics", "es", "bad bunny", 90.0)],
    )
    res = export_ideas(wh, tmp_path / "c.db", NOW, filters=load_filters(config))
    assert titles(tmp_path) == {hint("lyrics", "es", "bad bunny")}
    assert res.filtered == 1


def test_one_lyrics_idea_per_shared_video(tmp_path):
    res = export(
        tmp_path,
        [("lyrics", "es", "dame hombro", 90.0), ("lyrics", "es", "kevin wai", 80.0)],
        {
            ("lyrics", "es", "dame hombro"): ["https://y/1", "https://y/2", "https://y/3"],
            ("lyrics", "es", "kevin wai"): ["https://y/3", "https://y/4", "https://y/5"],
        },
    )
    assert titles(tmp_path) == {hint("lyrics", "es", "dame hombro")}
    assert (res.inserted, res.repeated) == (1, 1)


def test_one_lyrics_idea_per_artist_word(tmp_path):
    res = export(
        tmp_path,
        [
            ("lyrics", "en", "jungkook codekunst", 90.0),
            ("lyrics", "en", "jungkook new song", 80.0),
            ("lyrics", "en", "living tombstone", 70.0),
            # stopwords, short words, numbers and song words do not identify anybody
            ("lyrics", "en", "the new song despacito", 60.0),
            ("lyrics", "en", "the new song macarena", 50.0),
            # nothing but filler: names no song or artist at all
            ("lyrics", "en", "the r b song 2026", 40.0),
        ],
    )
    assert titles(tmp_path) == {
        hint("lyrics", "en", t)
        for t in (
            "jungkook codekunst",
            "living tombstone",
            "the new song despacito",
            "the new song macarena",
        )
    }
    assert (res.repeated, res.filtered) == (1, 1)


def test_other_lines_keep_topics_that_share_a_word(tmp_path):
    res = export(
        tmp_path,
        [
            ("educacion", "en", "kruskal algorithm", 90.0),
            ("educacion", "en", "sort algorithm", 80.0),
        ],
    )
    assert res.inserted == 2


def test_a_topic_still_pending_from_last_week_is_not_exported_again(tmp_path):
    cands = [("repos", "en", "repo:owner/tool", 90.0), ("educacion", "es", "compilador", 90.0)]
    export(tmp_path, cands, now=LAST_WEEK)
    res = export(tmp_path, [*cands, ("educacion", "en", "compilador", 90.0)])
    assert (res.inserted, res.repeated) == (1, 3)


def test_a_lyrics_variant_of_a_pending_idea_is_not_exported(tmp_path):
    export(tmp_path, [("lyrics", "es", "finjo demencia", 90.0)], now=LAST_WEEK)
    res = export(tmp_path, [("lyrics", "es", "demencia letra", 95.0)])
    assert titles(tmp_path) == {hint("lyrics", "es", "finjo demencia")}
    assert (res.inserted, res.repeated) == (0, 1)


def test_an_expired_idea_lets_its_topic_come_back(tmp_path):
    cands = [("educacion", "es", "compilador", 90.0)]
    export(tmp_path, cands, now=NOW - timedelta(days=35))
    assert expire_ideas(tmp_path / "c.db", NOW, apply=True).expired == 1
    res = export(tmp_path, cands)
    assert (res.inserted, res.repeated) == (1, 0)


def test_the_filter_never_removes_ideas_already_exported(tmp_path):
    """Turning the filter on in the middle of a week must not touch that week's ideas."""
    cands = [
        ("repos", "es", "ps5", 90.0),
        ("educacion", "es", "noticias", 90.0),
        ("lyrics", "en", "jungkook bts", 90.0),
        ("lyrics", "en", "feat jungkook", 80.0),
    ]
    export(tmp_path, cands, filters=False)
    before = titles(tmp_path, "new")
    res = export(tmp_path, cands, now=NOW + timedelta(hours=1))
    assert titles(tmp_path, "new") == before
    assert (res.updated, res.removed_stale, res.filtered) == (4, 0, 0)


def test_default_filters_include_the_stopwords():
    filters = load_filters()
    assert "the" in filters.song_words
    assert "lyrics" in filters.song_words
    assert "noticias" in filters.blocked["all"]


def test_lines_studio_does_not_pick_on_its_own_export_fewer_ideas(tmp_path):
    names = ["alpha", "bravo", "cobalt", "delta", "ember", "falcon", "garnet", "harbor"]
    cands = [
        (line, "en", name, 50.0 + i)
        for line in ("educacion", "lyrics", "productos")
        for i, name in enumerate(names)
    ] + [("repos", "en", f"repo:owner/tool{i}", 50.0 + i) for i in range(8)]
    export(tmp_path, cands)
    conn = connect_contract(tmp_path / "c.db")
    try:
        rows = conn.execute(
            "SELECT content_line, language, COUNT(*) AS n FROM ideas GROUP BY 1, 2"
        ).fetchall()
    finally:
        conn.close()
    assert {(r["content_line"], r["language"]): r["n"] for r in rows} == {
        ("educacion", "en"): 8,
        ("lyrics", "en"): 5,
        ("productos", "en"): 5,
        ("repos", "en"): 5,
        ("repos", "es"): 5,
    }


def test_a_lower_cap_never_deletes_ideas_of_the_week_already_open(tmp_path):
    cands = [("productos", "en", f"topic {i}", 50.0 + i) for i in range(8)]
    export(tmp_path, cands, filters=False)
    res = export(tmp_path, cands, now=NOW + timedelta(hours=1))
    assert res.removed_stale == 0
    assert len(titles(tmp_path, "new")) == 8


def test_per_bucket_must_be_a_number_per_known_line(tmp_path):
    path = tmp_path / "filters.yaml"
    for bad in ("{games: 3}", "{lyrics: many}", "{lyrics: -1}", "[5]"):
        path.write_text(f"blocked_topics: {{}}\nsong_words: []\nper_bucket: {bad}\n", "utf-8")
        with pytest.raises(ValueError, match=r"^per_bucket"):
            load_filters(path)


def test_a_lower_cap_never_pushes_out_an_exported_idea_for_a_better_new_one(tmp_path):
    old = [("productos", "en", f"old {i}", 10.0 + i) for i in range(8)]
    export(tmp_path, old, filters=False)
    better = [("productos", "en", f"new {i}", 90.0 + i) for i in range(3)]
    res = export(tmp_path, [*old, *better], now=NOW + timedelta(hours=1))
    assert (res.removed_stale, res.inserted) == (0, 0)
    assert len(titles(tmp_path, "new")) == 8
