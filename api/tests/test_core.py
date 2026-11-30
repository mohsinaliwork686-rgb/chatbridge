"""The answer core: answers, refusals and the handoff, rate limits, and where email addresses go."""

from __future__ import annotations

from datetime import timedelta

import pytest

from chatbridge.core import MAX_QUESTION, Bridge, Incoming
from chatbridge.ratelimit import Limiter, Rate
from chatbridge.store import Store, now
from fakes import ANSWER, REFUSAL, ScriptedAnswerer, failing

pytestmark = pytest.mark.anyio


PLENTY = Rate(100, 60.0)


def bridge(*script: object, user_rate: Rate = PLENTY) -> tuple[Bridge, ScriptedAnswerer]:
    answerer = ScriptedAnswerer(*script)  # type: ignore[arg-type]
    return Bridge(answerer, Store(), Limiter(user_rate, Rate(1000, 60.0))), answerer


def said(text: str, user: str = "u1", **extra: object) -> Incoming:
    return Incoming(channel="web", user=user, conversation=f"c-{user}", text=text, **extra)  # type: ignore[arg-type]


async def test_an_answer_carries_its_sources_and_timings() -> None:
    core, answerer = bridge(ANSWER)
    reply = await core.handle(said("When are you open on Sunday?"))
    assert reply.kind == "answer"
    assert reply.sources == ANSWER.sources
    assert reply.offer is False
    assert reply.answer_ms is not None and reply.total_ms is not None
    assert reply.total_ms >= reply.answer_ms
    assert answerer.questions == ["When are you open on Sunday?"]


async def test_a_refusal_opens_an_offer_and_an_email_address_saves_the_lead() -> None:
    core, answerer = bridge(REFUSAL)
    first = await core.handle(said("Do you sell gift cards?"))
    assert (first.kind, first.offer) == ("refused", True)

    second = await core.handle(said("Yes please, it's Jo.Smith+bikes@example.co.uk thanks"))

    assert second.kind == "lead"
    [lead] = core.store.leads()
    assert lead.email == "Jo.Smith+bikes@example.co.uk"
    assert lead.question == "Do you sell gift cards?"
    assert answerer.questions == ["Do you sell gift cards?"]
    [offer] = core.store.offers()
    assert offer.outcome == "lead"


async def test_the_lead_keeps_the_conversation_the_question_was_asked_in() -> None:
    core, _ = bridge(REFUSAL)
    await core.handle(Incoming("slack", "T1:U1", "T1:C1:123.4", "gift cards?", private=False))
    await core.handle(Incoming("slack", "T1:U1", "T1:D9", "jo@example.com"))
    [lead] = core.store.leads()
    asked_in = core.store.conversations(channel="slack")
    assert {c.external_id for c in asked_in} == {"T1:C1:123.4", "T1:D9"}
    channel_conversation = next(c for c in asked_in if c.external_id == "T1:C1:123.4")
    assert lead.conversation_id == channel_conversation.id


async def test_an_email_address_never_reaches_the_answerer_or_the_message_log() -> None:
    core, answerer = bridge(ANSWER)
    await core.handle(said("I'm jo@example.com, when do you open on Sunday?"))
    assert answerer.questions == ["I'm [email], when do you open on Sunday?"]
    logged = [m.text for m in core.store.messages(core.store.conversations()[0].id)]
    assert all("jo@example.com" not in text for text in logged)
    assert core.store.leads() == []


async def test_no_thanks_declines_and_a_new_question_replaces_the_offer() -> None:
    core, _ = bridge(REFUSAL)
    await core.handle(said("gift cards?"))
    declined = await core.handle(said("No thanks."))
    assert declined.kind == "declined"

    await core.handle(said("gift cards?"))
    await core.handle(said("what about student discounts?"))
    outcomes = sorted(o.outcome or "open" for o in core.store.offers())
    assert outcomes == ["declined", "open", "replaced"]


async def test_an_offer_expires() -> None:
    core, _ = bridge(ANSWER)
    store = core.store
    conversation = store.conversation("web", "c-u1")
    question = store.add_message(conversation, "in", "question", "gift cards?")
    store.open_offer(
        "web", "u1", conversation, question, "gift cards?", at=now() - timedelta(minutes=31)
    )

    reply = await core.handle(said("jo@example.com"))

    assert reply.kind == "answer"  # no offer is open any more, so it's read as a question
    assert store.leads() == []
    assert store.offers()[0].outcome == "expired"


async def test_contact_and_decline_without_an_offer() -> None:
    core, answerer = bridge()
    assert (await core.handle(said("", contact="jo@example.com"))).kind == "no_offer"
    assert (await core.handle(said("", decline=True))).kind == "no_offer"
    assert answerer.questions == []


async def test_a_contact_that_isnt_an_email_address_keeps_the_offer_open() -> None:
    core, _ = bridge(REFUSAL)
    await core.handle(said("gift cards?"))
    assert (await core.handle(said("", contact="jo at example"))).kind == "invalid_email"
    assert (await core.handle(said("", contact="jo@example.com"))).kind == "lead"


async def test_over_the_limit_the_person_is_told_once_then_ignored() -> None:
    core, answerer = bridge(ANSWER, user_rate=Rate(2, 60.0))
    kinds = [(await core.handle(said(f"question {n}?"))) for n in range(5)]
    assert [r.kind for r in kinds] == ["answer", "answer", "limited", "limited", "limited"]
    assert [r.silent for r in kinds] == [False, False, False, True, True]
    assert kinds[2].retry_after is not None and kinds[2].retry_after > 0
    assert len(answerer.questions) == 2
    other = await core.handle(said("someone else?", user="u2"))
    assert other.kind == "answer"


async def test_greetings_and_long_messages_never_reach_the_answerer() -> None:
    core, answerer = bridge(ANSWER)
    assert (await core.handle(said("Hi!"))).kind == "greeting"
    assert (await core.handle(said("  "))).kind == "greeting"
    assert (await core.handle(said("?!"))).kind == "greeting"
    assert (await core.handle(said("x" * (MAX_QUESTION + 1)))).kind == "too_long"
    assert answerer.questions == []


async def test_an_answerer_failure_is_an_error_reply_with_the_reason_logged() -> None:
    core, _ = bridge(failing("grounded answered HTTP 502"))
    reply = await core.handle(said("When are you open?"))
    assert reply.kind == "error"
    assert reply.offer is False
    out = [m for m in core.store.messages(core.store.conversations()[0].id) if m.direction == "out"]
    assert out[0].detail == "grounded answered HTTP 502"
    assert core.store.offers() == []


async def test_every_message_in_and_out_is_logged_with_its_kind() -> None:
    core, _ = bridge(REFUSAL)
    await core.handle(said("gift cards?"))
    await core.handle(said("jo@example.com"))
    messages = core.store.messages(core.store.conversations()[0].id)
    assert [(m.direction, m.kind) for m in messages] == [
        ("in", "question"),
        ("out", "refused"),
        ("in", "contact"),
        ("out", "lead"),
    ]
    assert messages[2].text == "[email]"
    assert messages[1].detail == REFUSAL.detail
    assert messages[1].answerer == "scripted"
