"""The measurement data holds together, and the recorded streams give the README's handoff numbers.

The labelled questions are grounded's own; the streams were recorded from grounded's docker
compose in its no-key extractive mode (eval/README.md).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from chatbridge.grounded import EventStreamParser, answer_from


def rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_every_labelled_question_has_one_recorded_stream(eval_dir: Path) -> None:
    questions = rows(eval_dir / "grounded-questions.jsonl")
    header, *streams = rows(eval_dir / "recorded" / "grounded-extractive.jsonl")
    assert header["answer_models"] == ["extractive"]
    assert len(questions) == 47
    assert [q["question"] for q in questions] == [s["question"] for s in streams]
    assert all(s["status"] == 200 for s in streams)


def test_the_recorded_streams_reproduce_the_handoff_results(eval_dir: Path) -> None:
    questions = {q["question"]: q for q in rows(eval_dir / "grounded-questions.jsonl")}
    _, *streams = rows(eval_dir / "recorded" / "grounded-extractive.jsonl")
    refused = {
        s["question"]
        for s in streams
        if answer_from(EventStreamParser().feed("".join(t for _, t in s["chunks"]))).refused
    }
    answerable_refused = sorted(q for q in refused if questions[q]["answerable"])
    uncovered = {q for q, row in questions.items() if not row["answerable"]}

    assert len(refused) == 21
    assert uncovered <= refused
    assert answerable_refused == [
        "Can I return a wheel that was built to order for me?",
        "What does a full service include?",
    ]
    saved = json.loads((eval_dir / "results" / "handoff.json").read_text())
    assert saved["all"]["handed_off"] == len(refused)
    assert sorted(saved["answerable_handed_off"]) == answerable_refused
