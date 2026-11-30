"""What an answerer returns, and the interface every answerer has.

An answerer takes a question and returns an :class:`Answer`: the text, the sources it came from,
and whether it refused because the documents don't cover the question. A refusal is an answer,
not an error; :class:`AnswerError` is for an answerer that couldn't answer at all (down, timed out,
or a stream that broke off half way).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

SECTION_SEPARATOR = " › "


@dataclass(frozen=True)
class Source:
    """Where part of an answer came from: a document, the section or page in it, and the text."""

    title: str
    section: str | None = None
    snippet: str | None = None
    url: str | None = None

    @property
    def label(self) -> str:
        return f"{self.title}{SECTION_SEPARATOR}{self.section}" if self.section else self.title


@dataclass(frozen=True)
class Answer:
    text: str
    sources: tuple[Source, ...] = ()
    refused: bool = False
    # Why it refused, in the answerer's words, for the log. Never shown to the person asking.
    detail: str | None = None
    # How many sentences the answerer's own checker read, and how many it couldn't support.
    checked: int = 0
    unsupported: int = 0
    answerer: str = ""
    model: str | None = None


class AnswerError(RuntimeError):
    """The answerer couldn't answer: unreachable, an HTTP error, a broken or empty stream."""


class Answerer(Protocol):
    @property
    def name(self) -> str: ...

    async def ask(self, question: str) -> Answer: ...
