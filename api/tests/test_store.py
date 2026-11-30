"""The SQLite store: conversations, messages, offers, leads and seen events."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from chatbridge.answer import Source
from chatbridge.store import Store, StoreError, now


def test_a_conversation_is_found_again_by_its_channel_and_key() -> None:
    with Store() as store:
        first = store.conversation("slack", "T1:C1:1.0")
        assert store.conversation("slack", "T1:C1:1.0") == first
        assert store.conversation("telegram", "T1:C1:1.0") != first


def test_messages_keep_their_sources_and_lose_email_addresses() -> None:
    with Store() as store:
        conversation = store.conversation("web", "s1")
        store.add_message(conversation, "in", "question", "I'm jo@example.com, open Sunday?")
        store.add_message(
            conversation,
            "out",
            "answer",
            "10am to 4pm.",
            sources=[Source("Visiting the shop", "Opening hours", "Sunday, 10am to 4pm.")],
            answer_ms=12.345,
            detail="sent to ops@example.com",
        )
        question, answer = store.messages(conversation)
        assert question.text == "I'm [email], open Sunday?"
        assert answer.sources == (
            Source("Visiting the shop", "Opening hours", "Sunday, 10am to 4pm."),
        )
        assert answer.answer_ms == 12.35
        assert answer.detail == "sent to [email]"
        assert answer.sent is None
        store.mark_sent(answer.id, False, "no Slack bot token")
        marked = store.message(answer.id)
        assert marked is not None and (marked.sent, marked.send_error) == (
            False,
            "no Slack bot token",
        )


def test_a_lead_needs_an_open_offer_and_closes_it() -> None:
    with Store() as store:
        conversation = store.conversation("web", "s1")
        question = store.add_message(conversation, "in", "question", "gift cards?")
        offer = store.open_offer("web", "s1", conversation, question, "gift cards?")
        lead = store.add_lead(offer, "jo@example.com")
        assert (lead.email, lead.question, lead.conversation_id) == (
            "jo@example.com",
            "gift cards?",
            conversation,
        )
        with pytest.raises(StoreError, match="isn't open"):
            store.add_lead(offer, "again@example.com")
        with pytest.raises(StoreError, match="isn't an email address"):
            store.add_lead(offer, "not an address")
        assert [o.outcome for o in store.offers()] == ["lead"]


def test_a_new_offer_replaces_the_open_one_and_old_ones_expire() -> None:
    with Store() as store:
        conversation = store.conversation("web", "s1")
        question = store.add_message(conversation, "in", "question", "q?")
        old = store.open_offer(
            "web", "s1", conversation, question, "q?", at=now() - timedelta(hours=1)
        )
        new = store.open_offer("web", "s1", conversation, question, "q2?")
        assert store.offer(old.id).outcome == "replaced"  # type: ignore[union-attr]
        assert store.current_offer("web", "s1", window=timedelta(minutes=30)) == new
        later = now() + timedelta(minutes=31)
        assert store.current_offer("web", "s1", window=timedelta(minutes=30), at=later) is None
        assert store.offer(new.id).outcome == "expired"  # type: ignore[union-attr]


def test_an_event_is_new_once() -> None:
    with Store() as store:
        assert store.first_time("slack", "Ev1")
        assert not store.first_time("slack", "Ev1")
        assert store.first_time("telegram", "Ev1")


def test_the_log_survives_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "chatbridge.db"
    with Store(path) as store:
        store.add_message(store.conversation("web", "s1"), "in", "question", "hello?")
    with Store(path) as store:
        [conversation] = store.conversations()
        assert store.messages(conversation.id)[0].text == "hello?"
