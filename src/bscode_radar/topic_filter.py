"""Weak-topic filter and duplicate-idea matching for weekly export."""

from __future__ import annotations

import csv
import unicodedata
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from bscode_radar.settings import REPO_ROOT

_FILTER_KEYS = ("blocked_topics", "song_words")
_LINES = frozenset({"educacion", "lyrics", "productos", "repos"})
_BLOCKED_KEYS = _LINES | {"all"}
_STOPWORDS_PATH = REPO_ROOT / "transform" / "seeds" / "stopwords.csv"


@dataclass(frozen=True)
class Filters:
    blocked: dict[str, frozenset[str]]
    song_words: frozenset[str]
    per_bucket: dict[str, int] = field(default_factory=dict)


def normalize(text: str) -> str:
    """Strip accents via NFKD, casefold, and strip surrounding whitespace."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.casefold().strip()


def normalize_topic(topic_key: str) -> str:
    """Normalize a topic key after removing any `repo:` prefix."""
    return normalize(topic_key.removeprefix("repo:"))


def load_filters(path: Path = Path("config/filters.yaml")) -> Filters:
    """Load weak-topic filters; relative paths resolve from the repo root."""
    path = Path(path)
    if not path.is_absolute():
        path = REPO_ROOT / path
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(data, dict) or set(data) - {"per_bucket"} != set(_FILTER_KEYS):
        raise ValueError(f"filters in {path} must have exactly the keys {_FILTER_KEYS}")

    caps = data.get("per_bucket", {})
    if not isinstance(caps, dict) or not all(
        line in _LINES and type(n) is int and n >= 0 for line, n in caps.items()
    ):
        raise ValueError(f"per_bucket in {path} must map content lines to numbers from 0 up")

    raw_blocked = data["blocked_topics"]
    if not isinstance(raw_blocked, dict):
        raise ValueError(f"blocked_topics in {path} must be a mapping")
    bad_keys = [k for k in raw_blocked if not isinstance(k, str) or k not in _BLOCKED_KEYS]
    if bad_keys:
        raise ValueError(f"blocked_topics in {path} has unknown keys: {bad_keys}")

    blocked: dict[str, frozenset[str]] = {}
    for key, items in raw_blocked.items():
        if not isinstance(items, list) or not all(isinstance(x, str) for x in items):
            raise ValueError(f"blocked_topics.{key} in {path} must be a list of strings")
        blocked[key] = frozenset(norm for item in items if (norm := normalize(item)))

    raw_song_words = data["song_words"]
    if not isinstance(raw_song_words, list) or not all(isinstance(x, str) for x in raw_song_words):
        raise ValueError(f"song_words in {path} must be a list of strings")
    song_words = {norm for word in raw_song_words if (norm := normalize(word))}

    with _STOPWORDS_PATH.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or "word" not in reader.fieldnames:
            raise ValueError(f"stopwords in {_STOPWORDS_PATH} must have a 'word' column")
        for row in reader:
            if word := normalize(row.get("word") or ""):
                song_words.add(word)

    return Filters(blocked=blocked, song_words=frozenset(song_words), per_bucket=caps)


def is_weak(content_line: str, topic_key: str, filters: Filters) -> bool:
    """Return True if a candidate is too weak to export as a new idea."""
    if content_line == "repos" and not topic_key.startswith("repo:"):
        return True
    topic = normalize_topic(topic_key)
    # a lyrics topic made only of filler ("official video", "ay ay ay") names no song or artist
    if content_line == "lyrics" and not significant_words(topic, filters.song_words):
        return True
    return topic in filters.blocked.get("all", ()) or topic in filters.blocked.get(content_line, ())


def significant_words(topic: str, song_words: frozenset[str]) -> frozenset[str]:
    """Whitespace tokens of a normalized topic with len >= 3, not all digits, not in song_words."""
    return frozenset(
        word
        for word in topic.split()
        if len(word) >= 3 and not word.isdigit() and word not in song_words
    )


def same_idea(
    content_line: str,
    a: tuple[str, AbstractSet[str]],
    b: tuple[str, AbstractSet[str]],
    filters: Filters,
    same_videos_threshold: float = 0.5,
) -> bool:
    """Return True if two ideas of the same line and language represent the same idea."""
    topic_a, urls_a = a
    topic_b, urls_b = b
    if topic_a and topic_a == topic_b:
        return True
    if urls_a and urls_b and len(urls_a & urls_b) / len(urls_a | urls_b) >= same_videos_threshold:
        return True
    if content_line == "lyrics":
        if urls_a & urls_b:
            return True
        if significant_words(topic_a, filters.song_words) & significant_words(
            topic_b, filters.song_words
        ):
            return True
    return False
