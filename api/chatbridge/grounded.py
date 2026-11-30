"""grounded as an answerer: ``POST /api/ask`` and its Server-Sent Events, read into an Answer.

grounded's stream, as its ``api/grounded/app.py`` sends it:

- ``retrieval``: the passages found (id, document, title, page, heading path, text, score);
- ``refused``: the documents don't cover the question (``reason`` is ``retrieval``, ``answer`` or
  ``model``), then ``done``;
- ``text``: the next piece of the answer, with the passages it cites;
- ``verdict``: one per sentence: ``supported``, ``not_supported``, ``no_citation`` or
  ``connective``;
- ``error``: the answer model failed, then ``done``;
- ``done``: timings and the model.

The answer's sources are the passages its text cites, in the order they are first cited, one per
document section. A stream that ends without ``done``, or carries ``error``, is an
:class:`AnswerError`, never a partial answer.
"""

from __future__ import annotations

import codecs
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import httpx

from chatbridge.answer import Answer, AnswerError, Source

MAX_QUESTION = 2000  # grounded's AskRequest limit
MAX_SOURCES = 3
SNIPPET_LIMIT = 280
# grounded's checker verdicts that count as a sentence it read, and as one it couldn't support.
CHECKED = frozenset({"supported", "not_supported", "no_citation"})
UNSUPPORTED = frozenset({"not_supported", "no_citation"})


@dataclass(frozen=True)
class Event:
    name: str
    data: str


class EventStreamParser:
    """An incremental ``text/event-stream`` parser, after the WHATWG rules.

    Lines end with LF, CRLF or CR; ``event:`` names the event, ``data:`` lines are joined with
    newlines, a blank line dispatches, lines starting with ``:`` are comments, ``id`` and ``retry``
    are ignored. An event still being built when the stream ends is dropped, as the spec says.
    """

    def __init__(self) -> None:
        self._buffer = ""
        self._name = ""
        self._data: list[str] = []
        self._pending_cr = False

    def feed(self, text: str) -> list[Event]:
        if self._pending_cr and text.startswith("\n"):
            text = text[1:]
        self._pending_cr = False
        self._buffer += text
        events: list[Event] = []
        while True:
            cut = _line_end(self._buffer)
            if cut is None:
                break
            line, end = cut
            if self._buffer[line] == "\r" and line + 1 == len(self._buffer):
                self._pending_cr = True  # a CR at the end of a chunk may be half of a CRLF
            current, self._buffer = self._buffer[:line], self._buffer[end:]
            event = self._line(current)
            if event is not None:
                events.append(event)
        return events

    def _line(self, line: str) -> Event | None:
        if line == "":
            if not self._data:
                self._name = ""
                return None
            event = Event(self._name or "message", "\n".join(self._data))
            self._name, self._data = "", []
            return event
        if line.startswith(":"):
            return None
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "event":
            self._name = value
        elif name == "data":
            self._data.append(value)
        return None


def _line_end(buffer: str) -> tuple[int, int] | None:
    """Where the first line ends, and where the next one starts."""
    for index, char in enumerate(buffer):
        if char == "\n":
            return index, index + 1
        if char == "\r":
            if index + 1 < len(buffer) and buffer[index + 1] == "\n":
                return index, index + 2
            return index, index + 1
    return None


@dataclass
class _Collected:
    passages: dict[int, dict[str, Any]] = field(default_factory=dict)
    text: list[str] = field(default_factory=list)
    cited: list[int] = field(default_factory=list)
    verdicts: list[str] = field(default_factory=list)
    refused: dict[str, Any] | None = None
    error: str | None = None
    done: dict[str, Any] | None = None


def _collect(state: _Collected, event: Event) -> None:
    try:
        data = json.loads(event.data)
    except ValueError as error:
        raise AnswerError(f"grounded sent a {event.name} event that isn't JSON") from error
    if not isinstance(data, dict):
        raise AnswerError(f"grounded sent a {event.name} event that isn't an object")
    if event.name == "retrieval":
        for passage in data.get("passages") or []:
            if isinstance(passage, dict) and isinstance(passage.get("id"), int):
                state.passages[passage["id"]] = passage
    elif event.name == "text":
        piece = data.get("text")
        if isinstance(piece, str):
            state.text.append(piece)
        for citation in data.get("citations") or []:
            passage_id = citation.get("passage_id") if isinstance(citation, dict) else None
            if isinstance(passage_id, int) and passage_id not in state.cited:
                state.cited.append(passage_id)
    elif event.name == "verdict":
        verdict = data.get("verdict")
        if isinstance(verdict, str):
            state.verdicts.append(verdict)
    elif event.name == "refused":
        state.refused = data
    elif event.name == "error":
        message = data.get("message")
        state.error = message if isinstance(message, str) else "grounded reported an error"
    elif event.name == "done":
        state.done = data


def source_of(passage: dict[str, Any]) -> Source:
    title = str(passage.get("title") or passage.get("document") or "Untitled")
    headings = [str(h) for h in passage.get("heading_path") or [] if h]
    # grounded's heading path starts with the document's own title; the section is what follows.
    if headings and headings[0] == title:
        headings = headings[1:]
    page = passage.get("page")
    parts = [" › ".join(headings)] if headings else []
    if isinstance(page, int):
        parts.append(f"page {page}")
    section = ", ".join(parts) or None
    text = " ".join(str(passage.get("text") or "").split())
    if len(text) > SNIPPET_LIMIT:
        text = text[: SNIPPET_LIMIT - 1].rstrip() + "…"
    return Source(title=title, section=section, snippet=text or None)


def answer_from(events: Iterable[Event], *, max_sources: int = MAX_SOURCES) -> Answer:
    """The answer a complete grounded stream gives. Raises AnswerError for a broken one."""
    state = _Collected()
    for event in events:
        _collect(state, event)
    if state.error is not None:
        raise AnswerError(f"grounded: {state.error}")
    if state.done is None:
        raise AnswerError("grounded's stream ended before its done event")
    model = state.done.get("model")
    model = model if isinstance(model, str) else None
    if state.refused is not None:
        reason = state.refused.get("reason")
        detail = state.refused.get("detail")
        message = state.refused.get("message")
        return Answer(
            text=message if isinstance(message, str) else "Your documents don't cover this.",
            refused=True,
            detail=f"{reason}: {detail}" if reason or detail else None,
            answerer="grounded",
            model=model,
        )
    text = "".join(state.text).strip()
    if not text:
        raise AnswerError("grounded's answer was empty")
    sources: list[Source] = []
    for passage_id in state.cited:
        passage = state.passages.get(passage_id)
        if passage is None:
            continue
        source = source_of(passage)
        if all((s.title, s.section) != (source.title, source.section) for s in sources):
            sources.append(source)
        if len(sources) == max_sources:
            break
    return Answer(
        text=text,
        sources=tuple(sources),
        checked=sum(1 for v in state.verdicts if v in CHECKED),
        unsupported=sum(1 for v in state.verdicts if v in UNSUPPORTED),
        answerer="grounded",
        model=model,
    )


class GroundedAnswerer:
    """Asks a running grounded. ``url`` is its base, such as ``http://127.0.0.1:8000``."""

    def __init__(
        self,
        url: str,
        client: httpx.AsyncClient,
        *,
        timeout: float = 60.0,
        max_sources: int = MAX_SOURCES,
    ) -> None:
        self._url = url.rstrip("/") + "/api/ask"
        self._client = client
        self._timeout = httpx.Timeout(timeout, connect=5.0)
        self._max_sources = max_sources

    @property
    def name(self) -> str:
        return "grounded"

    async def ask(self, question: str) -> Answer:
        parser = EventStreamParser()
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        events: list[Event] = []
        try:
            async with self._client.stream(
                "POST",
                self._url,
                json={"question": question[:MAX_QUESTION]},
                headers={"Accept": "text/event-stream"},
                timeout=self._timeout,
            ) as response:
                if response.status_code != 200:
                    raise AnswerError(f"grounded answered HTTP {response.status_code}")
                content_type = response.headers.get("content-type", "")
                if not content_type.startswith("text/event-stream"):
                    raise AnswerError(f"grounded answered {content_type or 'no content type'}")
                async for chunk in response.aiter_bytes():
                    events.extend(parser.feed(decoder.decode(chunk)))
                events.extend(parser.feed(decoder.decode(b"", final=True)))
        except httpx.HTTPError as error:
            raise AnswerError(f"couldn't reach grounded ({type(error).__name__})") from error
        return answer_from(events, max_sources=self._max_sources)
