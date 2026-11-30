"""The chatbridge command: one question, the leads, a conversation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chatbridge.cli import main
from chatbridge.store import Store


def test_ask_prints_the_answer_and_its_sources(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["ask", "When are you open on Sunday?"]) == 0
    out = capsys.readouterr().out
    assert "Sunday from 10am to 4pm" in out
    assert "  - Visiting the shop › Opening hours" in out


def test_ask_says_when_a_channel_would_offer_a_handoff(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["ask", "Do you sell gift cards?"]) == 0
    assert "would offer a handoff" in capsys.readouterr().out


def test_leads_and_a_conversation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    database = tmp_path / "chatbridge.db"
    with Store(database) as store:
        conversation = store.conversation("telegram", "1111111")
        question = store.add_message(conversation, "in", "question", "Do you sell gift cards?")
        offer = store.open_offer(
            "telegram", "1111111", conversation, question, "Do you sell gift cards?"
        )
        store.add_lead(offer, "jo@example.com")

    assert main(["leads", "--database", str(database), "--format", "json"]) == 0
    [row] = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert (row["email"], row["question"], row["channel"]) == (
        "jo@example.com",
        "Do you sell gift cards?",
        "telegram",
    )

    assert main(["conversation", str(row["conversation_id"]), "--database", str(database)]) == 0
    assert "[question] Do you sell gift cards?" in capsys.readouterr().out
