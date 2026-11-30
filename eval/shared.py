"""What the measurement scripts share: grounded's labelled questions, the recorded streams, and
writing results.

The questions are grounded's own labelled set (``eval/questions.jsonl`` in grounded, copied here as
``grounded-questions.jsonl``): 47 questions about its demo handbook, 28 answerable and 19 not.
The recorded streams are grounded's raw ``POST /api/ask`` responses, chunk by chunk with the time
each chunk arrived, so they can be replayed with their original timing.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

EVAL = Path(__file__).resolve().parent
QUESTIONS = EVAL / "grounded-questions.jsonl"
RECORDED = EVAL / "recorded" / "grounded-extractive.jsonl"
RESULTS = EVAL / "results"


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    answerable: bool
    kind: str | None  # for the unanswerable ones: "near" the shop's topics, or "far" from them


def load_questions(path: Path = QUESTIONS) -> list[Question]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    return [Question(r["id"], r["question"], r["answerable"], r.get("kind")) for r in rows]


@dataclass(frozen=True)
class Recording:
    id: str
    question: str
    status: int
    content_type: str
    # (milliseconds after the request was sent, the text that arrived then)
    chunks: tuple[tuple[float, str], ...]

    @property
    def body(self) -> str:
        return "".join(text for _, text in self.chunks)

    @property
    def total_ms(self) -> float:
        return self.chunks[-1][0] if self.chunks else 0.0


def load_recordings(path: Path = RECORDED) -> dict[str, Recording]:
    recordings: dict[str, Recording] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if "id" not in row:  # the header line
            continue
        recordings[row["question"]] = Recording(
            id=row["id"],
            question=row["question"],
            status=row["status"],
            content_type=row["content_type"],
            chunks=tuple((float(t), str(text)) for t, text in row["chunks"]),
        )
    return recordings


def recording_header(path: Path = RECORDED) -> dict[str, Any]:
    first = path.read_text(encoding="utf-8").splitlines()[0]
    header: dict[str, Any] = json.loads(first)
    return header


class ReplayTransport(httpx.AsyncBaseTransport):
    """Answers ``POST /api/ask`` from the recordings, keyed by the question.

    With ``timed``, each chunk arrives when it did in the recording; without, all at once.
    """

    def __init__(self, recordings: dict[str, Recording], *, timed: bool = False) -> None:
        self.recordings = recordings
        self.timed = timed

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        import asyncio

        question = json.loads(request.content)["question"]
        recording = self.recordings[question]

        async def stream() -> AsyncIterator[bytes]:
            started = asyncio.get_running_loop().time()
            for at_ms, text in recording.chunks:
                if self.timed:
                    wait = at_ms / 1000 - (asyncio.get_running_loop().time() - started)
                    if wait > 0:
                        await asyncio.sleep(wait)
                yield text.encode("utf-8")

        return httpx.Response(
            recording.status,
            headers={"content-type": recording.content_type},
            stream=_Stream(stream()),
        )


class _Stream(httpx.AsyncByteStream):
    def __init__(self, source: AsyncIterator[bytes]) -> None:
        self._source = source

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._source:
            yield chunk


def percentiles(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)

    def at(share: float) -> float:
        index = min(len(ordered) - 1, max(0, round(share * (len(ordered) - 1))))
        return round(ordered[index], 2)

    return {
        "n": len(ordered),
        "p50": at(0.50),
        "p90": at(0.90),
        "p99": at(0.99),
        "mean": round(statistics.fmean(ordered), 2),
        "max": round(ordered[-1], 2),
    }


def write_json(name: str, data: object) -> Path:
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / name
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def chunks_of(text: str, size: int) -> Iterator[str]:
    for start in range(0, len(text), size):
        yield text[start : start + size]
