"""The built-in answerer: a small FAQ, matched by keywords, for the demo and the tests.

It needs nothing else running and answers in microseconds, so it shows chatbridge's own overhead
when latency is measured, and it refuses when no entry matches, so every path (answer, refusal,
handoff) can be shown without grounded. It is keyword matching, not retrieval: it answers only
what its entries anticipate, and it isn't measured as if it were a real answerer.

An entry matches when one of its keywords appears in the question (words, or phrases of several
words, compared after a crude plural and suffix trim). An entry with ``requires`` matches only when
one of those appears too. The entry with the most matching keywords answers; a tie goes to the
earlier entry.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from chatbridge.answer import Answer, Source

REFUSAL = "The documents I answer from don't cover that."

_WORD = re.compile(r"[a-z0-9£%]+(?:-[a-z0-9]+)*")


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    if len(word) > 4 and word.endswith("ed"):
        word = word[:-2]
    elif len(word) > 5 and word.endswith("ing"):
        word = word[:-3]
    return word


def words(text: str) -> list[str]:
    return [_stem(w) for w in _WORD.findall(text.lower().replace("’", "'"))]


@dataclass(frozen=True)
class Entry:
    keywords: tuple[str, ...]
    answer: str
    source: Source
    requires: tuple[str, ...] = ()

    def score(self, question: Sequence[str]) -> int:
        if self.requires and not any(_has(question, k) for k in self.requires):
            return 0
        return sum(1 for keyword in self.keywords if _has(question, keyword))


def _has(question: Sequence[str], keyword: str) -> bool:
    wanted = words(keyword)
    if not wanted:
        return False
    if len(wanted) == 1:
        return wanted[0] in question
    padded = f" {' '.join(question)} "
    return f" {' '.join(wanted)} " in padded


def load_entries(path: str | Path | None = None) -> list[Entry]:
    """The entries in a FAQ file, or in the bundled demo FAQ when no path is given."""
    if path is None:
        raw = resources.files("chatbridge").joinpath("demo_faq.json").read_text(encoding="utf-8")
    else:
        raw = Path(path).read_text(encoding="utf-8")
    data = json.loads(raw)
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ValueError("a FAQ file needs a non-empty list under 'entries'")
    return [_entry(item, index) for index, item in enumerate(entries)]


def _entry(item: Any, index: int) -> Entry:
    if not isinstance(item, dict):
        raise ValueError(f"FAQ entry {index} isn't an object")
    keywords = item.get("keywords")
    answer = item.get("answer")
    source = item.get("source")
    if not isinstance(keywords, list) or not all(isinstance(k, str) and k for k in keywords):
        raise ValueError(f"FAQ entry {index} needs a list of keywords")
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError(f"FAQ entry {index} needs an answer")
    if not isinstance(source, dict) or not isinstance(source.get("title"), str):
        raise ValueError(f"FAQ entry {index} needs a source with a title")
    requires = item.get("requires", [])
    if not isinstance(requires, list) or not all(isinstance(k, str) for k in requires):
        raise ValueError(f"FAQ entry {index}: requires should be a list of words")
    return Entry(
        keywords=tuple(keywords),
        answer=answer.strip(),
        source=Source(
            title=source["title"],
            section=source.get("section"),
            snippet=source.get("snippet"),
            url=source.get("url"),
        ),
        requires=tuple(requires),
    )


class BuiltinAnswerer:
    def __init__(self, entries: Sequence[Entry] | None = None) -> None:
        self._entries = list(entries) if entries is not None else load_entries()

    @property
    def name(self) -> str:
        return "built-in"

    def match(self, question: str) -> Entry | None:
        tokens = words(question)
        best: Entry | None = None
        best_score = 0
        for entry in self._entries:
            score = entry.score(tokens)
            if score > best_score:
                best, best_score = entry, score
        return best

    async def ask(self, question: str) -> Answer:
        entry = self.match(question)
        if entry is None:
            return Answer(
                text=REFUSAL,
                refused=True,
                detail="no FAQ entry matched the question",
                answerer=self.name,
            )
        return Answer(text=entry.answer, sources=(entry.source,), answerer=self.name)
