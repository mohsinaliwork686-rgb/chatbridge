"""The answer core every channel shares.

A channel adapter turns a platform's payload into an :class:`Incoming` and hands it to
:meth:`Bridge.handle`, which returns a :class:`Reply` for the adapter to format and send. In order:

1. **Rate limits**, per person and per channel. Over the limit, the person is told once when to
   try again and then ignored until the window passes.
2. **An open handoff offer** for this person on this channel: an email address (in the message,
   or given in a form or a command) saves a lead; "no thanks" declines; anything else is a new
   question, and the offer is replaced.
3. **A question**: email addresses are taken out before the answerer sees it. An answer comes back
   with its sources; a refusal opens a handoff offer.

Every message in and out is logged, with the answerer's time and the total time. The reply's
``kind`` says which path was taken; channels word the handoff to suit where they are (a public
channel asks for the address in a direct message).
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Literal

from chatbridge.answer import Answerer, AnswerError, Source
from chatbridge.privacy import find_email, is_email, scrub
from chatbridge.ratelimit import Limiter
from chatbridge.store import Offer, Store, StoreError

logger = logging.getLogger(__name__)

Kind = Literal[
    "answer",  # answered, with sources
    "refused",  # the documents don't cover it; a handoff is offered
    "lead",  # an email address was left and the question passed on
    "declined",  # the person said no to the handoff
    "no_offer",  # an email address given, but there is nothing to pass on
    "invalid_email",  # given as an email address, but isn't one
    "limited",  # over the rate limit
    "error",  # the answerer failed
    "greeting",  # hello, thanks, an empty message
    "too_long",  # longer than the answerer takes
]

MAX_QUESTION = 2000
DEFAULT_HANDOFF_MINUTES = 30

TEXT = {
    "refused": "The documents I answer from don't cover that.",
    "lead": (
        "Thanks. I've passed your question on, and someone from the team will reply by email."
    ),
    "declined": "No problem. Ask me something else any time.",
    "no_offer": "There's no question waiting to be passed on. Ask me one first.",
    "invalid_email": "That doesn't look like an email address. Could you check it?",
    "error": "Sorry, I couldn't get an answer just now. Please try again in a minute.",
    "greeting": "Hello! Ask me a question and I'll answer from the documents I have.",
    "too_long": f"That's a long message. Could you ask it in under {MAX_QUESTION} characters?",
}

_DECLINE = re.compile(
    r"^\s*(no|nope|nah|no thanks?|no thank you|not now|don'?t|do not|cancel|never ?mind)"
    r"[\s.!,]*$",
    re.IGNORECASE,
)
_GREETING = re.compile(
    r"^\s*(hi|hello|hey|hiya|good (morning|afternoon|evening)|thanks?|thank you|cheers|ok|okay|"
    r"/start|/help)[\s.!,]*$",
    re.IGNORECASE,
)


def limited_text(seconds: int) -> str:
    unit = "second" if seconds == 1 else "seconds"
    return f"You're sending messages quickly. Please try again in {seconds} {unit}."


@dataclass(frozen=True)
class Incoming:
    channel: str
    user: str  # the platform's id for the person, unique within the channel
    conversation: str  # the platform's key for where the conversation is happening
    text: str
    # Only the person sees the reply: a direct message, the widget, an ephemeral response.
    private: bool = True
    # What rate limits count against; the person, unless the channel knows better (the widget
    # uses the client address, since anyone can make up a session id).
    rate_key: str | None = None
    # An email address given in a form or a command, for a handoff.
    contact: str | None = None
    # The person pressed "no thanks" on a handoff offer.
    decline: bool = False
    received: float = field(default_factory=time.perf_counter)


@dataclass(frozen=True)
class Reply:
    kind: Kind
    text: str
    sources: tuple[Source, ...] = ()
    # A handoff is open: the channel tells the person how to leave an email address.
    offer: bool = False
    # Sentences the answerer's checker couldn't support.
    unsupported: int = 0
    retry_after: int | None = None
    # Over the rate limit again: send nothing.
    silent: bool = False
    # The logged outgoing message, so the channel can record whether it was sent.
    message_id: int | None = None
    answer_ms: float | None = None
    total_ms: float | None = None


class _Turn:
    """One incoming message being handled: logs it and the reply, and times them."""

    def __init__(self, store: Store, answerer: str, incoming: Incoming) -> None:
        self.store = store
        self.answerer = answerer
        self.incoming = incoming
        self.text = incoming.text.strip()
        self.conversation = store.conversation(incoming.channel, incoming.conversation)

    def log_in(self, kind: str) -> int:
        return self.store.add_message(
            self.conversation, "in", kind, self.text, user_id=self.incoming.user
        )

    def reply(
        self,
        kind: Kind,
        text: str | None = None,
        *,
        sources: tuple[Source, ...] = (),
        offer: bool = False,
        unsupported: int = 0,
        retry_after: int | None = None,
        silent: bool = False,
        answer_ms: float | None = None,
        detail: str | None = None,
    ) -> Reply:
        body = TEXT[kind] if text is None else text
        total_ms = (time.perf_counter() - self.incoming.received) * 1000
        message_id = None
        if not silent:
            message_id = self.store.add_message(
                self.conversation,
                "out",
                kind,
                body,
                sources=sources,
                answerer=self.answerer if kind in ("answer", "refused", "error") else None,
                detail=detail,
                answer_ms=answer_ms,
                total_ms=total_ms,
            )
        return Reply(
            kind=kind,
            text=body,
            sources=sources,
            offer=offer,
            unsupported=unsupported,
            retry_after=retry_after,
            silent=silent,
            message_id=message_id,
            answer_ms=answer_ms,
            total_ms=total_ms,
        )


class Bridge:
    def __init__(
        self,
        answerer: Answerer,
        store: Store,
        limiter: Limiter,
        *,
        handoff_minutes: int = DEFAULT_HANDOFF_MINUTES,
    ) -> None:
        self.answerer = answerer
        self.store = store
        self.limiter = limiter
        self.handoff_window = timedelta(minutes=handoff_minutes)

    async def handle(self, incoming: Incoming) -> Reply:
        store = self.store
        turn = _Turn(store, self.answerer.name, incoming)
        text = turn.text

        verdict = self.limiter.check(incoming.channel, incoming.rate_key or incoming.user)
        if not verdict.allowed:
            turn.log_in("limited")
            return turn.reply(
                "limited",
                limited_text(verdict.retry_after),
                retry_after=verdict.retry_after,
                silent=not verdict.notify,
            )

        offer = store.current_offer(incoming.channel, incoming.user, window=self.handoff_window)

        if incoming.contact is not None or incoming.decline:
            turn.log_in("decline" if incoming.decline else "contact")
            if offer is None:
                return turn.reply("no_offer")
            if incoming.decline:
                store.close_offer(offer.id, "declined")
                return turn.reply("declined")
            assert incoming.contact is not None
            return self._lead(turn, offer, incoming.contact)

        email = find_email(text)
        if offer is not None and email is not None:
            turn.log_in("contact")
            return self._lead(turn, offer, email)
        if offer is not None and _DECLINE.match(text):
            turn.log_in("decline")
            store.close_offer(offer.id, "declined")
            return turn.reply("declined")

        if not any(ch.isalnum() for ch in text) or _GREETING.match(text):
            turn.log_in("greeting")
            return turn.reply("greeting")
        if len(text) > MAX_QUESTION:
            turn.log_in("question")
            return turn.reply("too_long")

        question_id = turn.log_in("question")
        if offer is not None:
            store.close_offer(offer.id, "replaced")
        question = scrub(text)
        started = time.perf_counter()
        try:
            answer = await self.answerer.ask(question)
        except AnswerError as error:
            logger.warning("%s couldn't answer: %s", self.answerer.name, error)
            elapsed = (time.perf_counter() - started) * 1000
            return turn.reply("error", answer_ms=elapsed, detail=str(error))
        answer_ms = (time.perf_counter() - started) * 1000

        if answer.refused:
            store.open_offer(
                incoming.channel, incoming.user, turn.conversation, question_id, question
            )
            return turn.reply("refused", offer=True, answer_ms=answer_ms, detail=answer.detail)
        return turn.reply(
            "answer",
            answer.text,
            sources=answer.sources,
            unsupported=answer.unsupported,
            answer_ms=answer_ms,
        )

    def _lead(self, turn: _Turn, offer: Offer, email: str) -> Reply:
        if not is_email(email):
            return turn.reply("invalid_email")
        try:
            self.store.add_lead(offer, email)
        except StoreError:
            return turn.reply("no_offer")
        return turn.reply("lead")

    def mark_sent(self, reply: Reply, sent: bool, error: str | None = None) -> None:
        if reply.message_id is not None:
            self.store.mark_sent(reply.message_id, sent, error)
