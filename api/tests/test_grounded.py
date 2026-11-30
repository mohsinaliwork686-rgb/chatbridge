"""grounded as an answerer: the event-stream parser and its streams read into answers.

The streams come from eval/recorded/grounded-extractive.jsonl, recorded from a real grounded run
(its docker compose, no API key), plus hand-made broken ones.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from chatbridge.answer import AnswerError
from chatbridge.grounded import Event, EventStreamParser, GroundedAnswerer, answer_from, source_of

pytestmark = pytest.mark.anyio


def recorded(eval_dir: Path) -> dict[str, str]:
    lines = (eval_dir / "recorded" / "grounded-extractive.jsonl").read_text().splitlines()
    rows = [json.loads(line) for line in lines[1:]]
    return {row["question"]: "".join(text for _, text in row["chunks"]) for row in rows}


def events(text: str) -> list[Event]:
    parser = EventStreamParser()
    return parser.feed(text)


def sse(name: str, data: Any) -> str:
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


# ------------------------------------------------------------------------------ the parser


def test_events_split_anywhere_across_chunks_come_out_whole() -> None:
    stream = sse("text", {"text": "a"}) + sse("done", {"model": None})
    for size in (1, 2, 3, 7, 64):
        parser = EventStreamParser()
        found: list[Event] = []
        for start in range(0, len(stream), size):
            found.extend(parser.feed(stream[start : start + size]))
        assert [e.name for e in found] == ["text", "done"], size


def test_crlf_cr_comments_and_multiline_data() -> None:
    stream = ": keep-alive\r\nevent: text\r\ndata: one\r\ndata: two\r\n\r\nevent: x\rdata: y\r\r"
    parser = EventStreamParser()
    found = parser.feed(stream[:30]) + parser.feed(stream[30:])
    assert found == [Event("text", "one\ntwo"), Event("x", "y")]


def test_a_crlf_split_between_chunks_is_one_line_end() -> None:
    parser = EventStreamParser()
    found = parser.feed("data: a\r") + parser.feed("\n\r\n")
    assert found == [Event("message", "a")]


def test_an_unfinished_event_at_the_end_is_dropped() -> None:
    assert events("event: done\ndata: {}") == []


# ------------------------------------------------------------------------------ answers


def test_a_recorded_answer_has_its_cited_sources_and_checker_counts(eval_dir: Path) -> None:
    stream = recorded(eval_dir)["How long do I have to return something?"]
    answer = answer_from(events(stream))
    assert not answer.refused
    assert answer.text.startswith("You can return most items within 30 days of purchase")
    assert [s.label for s in answer.sources] == [
        "Returns and refunds › Returning something you bought",
        "Returns and refunds › Faulty items",
    ]
    assert answer.sources[0].snippet is not None
    assert answer.checked == 4 and answer.unsupported == 0
    assert answer.model == "extractive"


def test_a_recorded_refusal_is_a_refused_answer(eval_dir: Path) -> None:
    answer = answer_from(events(recorded(eval_dir)["Do you sell gift cards?"]))
    assert answer.refused
    assert answer.text == "Your documents don't cover this."
    assert answer.detail is not None and answer.detail.startswith("retrieval: The best passage")
    assert answer.sources == ()


def test_a_pdf_passage_is_named_by_its_heading_and_page(eval_dir: Path) -> None:
    answer = answer_from(events(recorded(eval_dir)["How long are carbon frames covered for?"]))
    assert answer.sources[0].label == "Quillbrook Cycles warranty booklet › Frames, page 1"


@pytest.mark.parametrize(
    ("stream", "message"),
    [
        (
            sse("retrieval", {"passages": []})
            + sse("error", {"message": "The answer model failed."})
            + sse("done", {}),
            "grounded: The answer model failed.",
        ),
        (
            sse("retrieval", {"passages": []}) + sse("text", {"text": "Half an ans"}),
            "grounded's stream ended before its done event",
        ),
        (sse("retrieval", {"passages": []}) + sse("done", {}), "grounded's answer was empty"),
        ("event: text\ndata: not json\n\n", "grounded sent a text event that isn't JSON"),
    ],
)
def test_a_broken_stream_is_an_error_not_a_partial_answer(stream: str, message: str) -> None:
    with pytest.raises(AnswerError, match="^" + message.replace("(", r"\(").replace(".", r"\.")):
        answer_from(events(stream))


def test_unchecked_sentences_are_counted() -> None:
    passage = {"id": 3, "title": "Shipping", "heading_path": ["Shipping", "Bikes"], "text": "Free."}
    stream = (
        sse("retrieval", {"passages": [passage]})
        + sse("text", {"text": "Bike delivery is free.", "citations": [{"passage_id": 3}]})
        + sse("verdict", {"verdict": "supported"})
        + sse("verdict", {"verdict": "not_supported"})
        + sse("verdict", {"verdict": "no_citation"})
        + sse("verdict", {"verdict": "connective"})
        + sse("done", {"model": "claude-opus-5-5"})
    )
    answer = answer_from(events(stream))
    assert (answer.checked, answer.unsupported) == (3, 2)
    assert answer.model == "claude-opus-5-5"


def test_a_source_without_headings_or_page_is_its_title() -> None:
    assert source_of({"title": "Store", "heading_path": ["Store"], "text": "x"}).label == "Store"


# ------------------------------------------------------------------------------ over HTTP


async def test_the_answerer_reads_a_recorded_stream_over_http(eval_dir: Path) -> None:
    stream = recorded(eval_dir)["What are your opening hours on Sunday?"].encode()
    seen: list[httpx.Request] = []

    def grounded(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        async def chunks() -> AsyncIterator[bytes]:
            for start in range(0, len(stream), 50):  # bytes, so a character can be split too
                yield stream[start : start + 50]

        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=chunks())

    async with httpx.AsyncClient(transport=httpx.MockTransport(grounded)) as client:
        answer = await GroundedAnswerer("http://grounded:8000/", client).ask(
            "What are your opening hours on Sunday?"
        )
    assert str(seen[0].url) == "http://grounded:8000/api/ask"
    assert json.loads(seen[0].content) == {"question": "What are your opening hours on Sunday?"}
    assert "Sunday, 10am to 4pm" in answer.text


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(502, text="bad gateway"), "grounded answered HTTP 502"),
        (httpx.Response(200, json={"detail": "no"}), "grounded answered application/json"),
    ],
)
async def test_an_http_failure_is_an_answer_error(response: httpx.Response, message: str) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as client:
        with pytest.raises(AnswerError, match=message):
            await GroundedAnswerer("http://grounded:8000", client).ask("hello?")


async def test_an_unreachable_grounded_is_an_answer_error() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(down)) as client:
        with pytest.raises(AnswerError, match=r"couldn't reach grounded \(ConnectError\)"):
            await GroundedAnswerer("http://grounded:8000", client).ask("hello?")
