"""The conversation log, the handoff offers and the leads, in SQLite.

Tables (plan, section 5):

- ``conversations``: one per channel and platform conversation key.
- ``messages``: every message in and out. Text is stored with email addresses taken out; the
  store does that itself as well, so no caller can log one by mistake.
- ``offers``: a handoff offered after a refusal, for one person on one channel, and how it ended.
- ``leads``: an email address left for an offer, with the question and the conversation. This is
  the only place an email address is kept.
- ``seen_events``: the platform event ids already handled, so a retried delivery is answered once.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from chatbridge.answer import Source
from chatbridge.privacy import is_email, scrub

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    channel TEXT NOT NULL,
    external_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    last_at TEXT NOT NULL,
    UNIQUE (channel, external_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations (id),
    at TEXT NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    user_id TEXT,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    sources TEXT,
    answerer TEXT,
    detail TEXT,
    answer_ms REAL,
    total_ms REAL,
    sent INTEGER CHECK (sent IN (0, 1)),
    send_error TEXT
);
CREATE INDEX IF NOT EXISTS messages_by_conversation ON messages (conversation_id, id);

CREATE TABLE IF NOT EXISTS offers (
    id INTEGER PRIMARY KEY,
    channel TEXT NOT NULL,
    user_id TEXT NOT NULL,
    conversation_id INTEGER NOT NULL REFERENCES conversations (id),
    question_message_id INTEGER NOT NULL REFERENCES messages (id),
    question TEXT NOT NULL,
    offered_at TEXT NOT NULL,
    closed_at TEXT,
    outcome TEXT CHECK (outcome IN ('lead', 'declined', 'expired', 'replaced'))
);
CREATE INDEX IF NOT EXISTS open_offers ON offers (channel, user_id) WHERE closed_at IS NULL;

CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY,
    offer_id INTEGER NOT NULL UNIQUE REFERENCES offers (id),
    conversation_id INTEGER NOT NULL REFERENCES conversations (id),
    channel TEXT NOT NULL,
    user_id TEXT NOT NULL,
    email TEXT NOT NULL,
    question TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS seen_events (
    channel TEXT NOT NULL,
    event_id TEXT NOT NULL,
    at TEXT NOT NULL,
    PRIMARY KEY (channel, event_id)
);
"""

Direction = Literal["in", "out"]
Outcome = Literal["lead", "declined", "expired", "replaced"]
SEEN_KEPT = timedelta(days=2)


class StoreError(ValueError):
    """Something the store won't record, such as a lead without an open offer."""


@dataclass(frozen=True)
class Message:
    id: int
    conversation_id: int
    at: datetime
    direction: Direction
    user_id: str | None
    kind: str
    text: str
    sources: tuple[Source, ...]
    answerer: str | None
    detail: str | None
    answer_ms: float | None
    total_ms: float | None
    sent: bool | None
    send_error: str | None


@dataclass(frozen=True)
class Offer:
    id: int
    channel: str
    user_id: str
    conversation_id: int
    question_message_id: int
    question: str
    offered_at: datetime
    closed_at: datetime | None
    outcome: Outcome | None


@dataclass(frozen=True)
class Lead:
    id: int
    offer_id: int
    conversation_id: int
    channel: str
    user_id: str
    email: str
    question: str
    created_at: datetime


@dataclass(frozen=True)
class Conversation:
    id: int
    channel: str
    external_id: str
    started_at: datetime
    last_at: datetime


def _time(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise StoreError(f"a time without a timezone: {moment.isoformat()}")
    return moment.astimezone(UTC).isoformat(timespec="milliseconds")


def now() -> datetime:
    return datetime.now(UTC)


class Store:
    """One SQLite file, or memory with ``":memory:"`` (the default, for tests).

    One connection behind a lock, shared by the request handlers and the background tasks.
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._db.execute("PRAGMA foreign_keys = ON")
        if str(path) != ":memory:":
            self._db.execute("PRAGMA journal_mode = WAL")
        with self._write() as db:
            db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._lock, self._db:
            yield self._db

    def _rows(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, params).fetchall()

    # -------------------------------------------------------------------- conversations

    def conversation(self, channel: str, external_id: str, at: datetime | None = None) -> int:
        """The id of this channel's conversation, started now if it's new."""
        stamp = _time(at or now())
        with self._write() as db:
            db.execute(
                "INSERT INTO conversations (channel, external_id, started_at, last_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT (channel, external_id) DO UPDATE SET last_at = excluded.last_at",
                (channel, external_id, stamp, stamp),
            )
            row = db.execute(
                "SELECT id FROM conversations WHERE channel = ? AND external_id = ?",
                (channel, external_id),
            ).fetchone()
        return int(row["id"])

    def conversations(self, *, channel: str | None = None, limit: int = 50) -> list[Conversation]:
        where, params = ("WHERE channel = ?", [channel]) if channel else ("", [])
        rows = self._rows(
            f"SELECT * FROM conversations {where} ORDER BY last_at DESC, id DESC LIMIT ?",
            [*params, limit],
        )
        return [
            Conversation(
                id=row["id"],
                channel=row["channel"],
                external_id=row["external_id"],
                started_at=datetime.fromisoformat(row["started_at"]),
                last_at=datetime.fromisoformat(row["last_at"]),
            )
            for row in rows
        ]

    # ------------------------------------------------------------------------- messages

    def add_message(
        self,
        conversation_id: int,
        direction: Direction,
        kind: str,
        text: str,
        *,
        user_id: str | None = None,
        sources: Sequence[Source] = (),
        answerer: str | None = None,
        detail: str | None = None,
        answer_ms: float | None = None,
        total_ms: float | None = None,
        at: datetime | None = None,
    ) -> int:
        row = {
            "conversation_id": conversation_id,
            "at": _time(at or now()),
            "direction": direction,
            "user_id": user_id,
            "kind": kind,
            "text": scrub(text),
            "sources": json.dumps([_source_dict(s) for s in sources]) if sources else None,
            "answerer": answerer,
            "detail": scrub(detail) if detail else None,
            "answer_ms": None if answer_ms is None else round(answer_ms, 2),
            "total_ms": None if total_ms is None else round(total_ms, 2),
        }
        columns = ", ".join(row)
        values = ", ".join(f":{name}" for name in row)
        with self._write() as db:
            cursor = db.execute(f"INSERT INTO messages ({columns}) VALUES ({values})", row)
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    def mark_sent(self, message_id: int, sent: bool, error: str | None = None) -> None:
        with self._write() as db:
            db.execute(
                "UPDATE messages SET sent = ?, send_error = ? WHERE id = ?",
                (int(sent), scrub(error) if error else None, message_id),
            )

    def messages(self, conversation_id: int) -> list[Message]:
        rows = self._rows(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id", [conversation_id]
        )
        return [_message(row) for row in rows]

    def message(self, message_id: int) -> Message | None:
        rows = self._rows("SELECT * FROM messages WHERE id = ?", [message_id])
        return _message(rows[0]) if rows else None

    # --------------------------------------------------------------------------- offers

    def open_offer(
        self,
        channel: str,
        user_id: str,
        conversation_id: int,
        question_message_id: int,
        question: str,
        at: datetime | None = None,
    ) -> Offer:
        """Offer a handoff for this question. An offer already open for the person is replaced."""
        stamp = _time(at or now())
        with self._write() as db:
            db.execute(
                "UPDATE offers SET closed_at = ?, outcome = 'replaced' "
                "WHERE channel = ? AND user_id = ? AND closed_at IS NULL",
                (stamp, channel, user_id),
            )
            cursor = db.execute(
                "INSERT INTO offers (channel, user_id, conversation_id, question_message_id, "
                "question, offered_at) VALUES (?, ?, ?, ?, ?, ?)",
                (channel, user_id, conversation_id, question_message_id, scrub(question), stamp),
            )
            offer_id = cursor.lastrowid
        assert offer_id is not None
        found = self.offer(offer_id)
        assert found is not None
        return found

    def offer(self, offer_id: int) -> Offer | None:
        rows = self._rows("SELECT * FROM offers WHERE id = ?", [offer_id])
        return _offer(rows[0]) if rows else None

    def current_offer(
        self, channel: str, user_id: str, *, window: timedelta, at: datetime | None = None
    ) -> Offer | None:
        """The person's open offer, if there is one and it hasn't expired. Expired ones close."""
        moment = at or now()
        with self._write() as db:
            rows = db.execute(
                "SELECT * FROM offers WHERE channel = ? AND user_id = ? AND closed_at IS NULL "
                "ORDER BY id DESC",
                (channel, user_id),
            ).fetchall()
            for row in rows:
                offer = _offer(row)
                if moment - offer.offered_at <= window:
                    return offer
                db.execute(
                    "UPDATE offers SET closed_at = ?, outcome = 'expired' WHERE id = ?",
                    (_time(moment), offer.id),
                )
        return None

    def close_offer(self, offer_id: int, outcome: Outcome, at: datetime | None = None) -> None:
        with self._write() as db:
            db.execute(
                "UPDATE offers SET closed_at = ?, outcome = ? WHERE id = ? AND closed_at IS NULL",
                (_time(at or now()), outcome, offer_id),
            )

    def offers(self, *, limit: int = 1000) -> list[Offer]:
        rows = self._rows("SELECT * FROM offers ORDER BY id DESC LIMIT ?", [limit])
        return [_offer(row) for row in rows]

    # ---------------------------------------------------------------------------- leads

    def add_lead(self, offer: Offer, email: str, at: datetime | None = None) -> Lead:
        """Save the email address for an open offer, and close the offer, in one transaction."""
        email = email.strip()
        if not is_email(email):
            raise StoreError("that isn't an email address")
        stamp = _time(at or now())
        with self._write() as db:
            closed = db.execute(
                "UPDATE offers SET closed_at = ?, outcome = 'lead' "
                "WHERE id = ? AND closed_at IS NULL",
                (stamp, offer.id),
            )
            if closed.rowcount != 1:
                raise StoreError(f"offer {offer.id} isn't open")
            cursor = db.execute(
                "INSERT INTO leads (offer_id, conversation_id, channel, user_id, email, question, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    offer.id,
                    offer.conversation_id,
                    offer.channel,
                    offer.user_id,
                    email,
                    offer.question,
                    stamp,
                ),
            )
            lead_id = cursor.lastrowid
        rows = self._rows("SELECT * FROM leads WHERE id = ?", [lead_id])
        return _lead(rows[0])

    def leads(self, *, limit: int = 100) -> list[Lead]:
        rows = self._rows("SELECT * FROM leads ORDER BY id DESC LIMIT ?", [limit])
        return [_lead(row) for row in rows]

    # ---------------------------------------------------------------------- seen events

    def first_time(self, channel: str, event_id: str, at: datetime | None = None) -> bool:
        """Record a platform event id. False when it was recorded before: a retry."""
        moment = at or now()
        with self._write() as db:
            cursor = db.execute(
                "INSERT INTO seen_events (channel, event_id, at) VALUES (?, ?, ?) "
                "ON CONFLICT DO NOTHING",
                (channel, event_id, _time(moment)),
            )
            if cursor.lastrowid is not None and cursor.lastrowid % 500 == 0:
                db.execute("DELETE FROM seen_events WHERE at < ?", (_time(moment - SEEN_KEPT),))
        return cursor.rowcount == 1


def _source_dict(source: Source) -> dict[str, str]:
    data = {"title": source.title}
    for name in ("section", "snippet", "url"):
        value = getattr(source, name)
        if value:
            data[name] = value
    return data


def _message(row: sqlite3.Row) -> Message:
    raw = json.loads(row["sources"]) if row["sources"] else []
    return Message(
        id=row["id"],
        conversation_id=row["conversation_id"],
        at=datetime.fromisoformat(row["at"]),
        direction=row["direction"],
        user_id=row["user_id"],
        kind=row["kind"],
        text=row["text"],
        sources=tuple(Source(**item) for item in raw),
        answerer=row["answerer"],
        detail=row["detail"],
        answer_ms=row["answer_ms"],
        total_ms=row["total_ms"],
        sent=None if row["sent"] is None else bool(row["sent"]),
        send_error=row["send_error"],
    )


def _offer(row: sqlite3.Row) -> Offer:
    return Offer(
        id=row["id"],
        channel=row["channel"],
        user_id=row["user_id"],
        conversation_id=row["conversation_id"],
        question_message_id=row["question_message_id"],
        question=row["question"],
        offered_at=datetime.fromisoformat(row["offered_at"]),
        closed_at=datetime.fromisoformat(row["closed_at"]) if row["closed_at"] else None,
        outcome=row["outcome"],
    )


def _lead(row: sqlite3.Row) -> Lead:
    return Lead(
        id=row["id"],
        offer_id=row["offer_id"],
        conversation_id=row["conversation_id"],
        channel=row["channel"],
        user_id=row["user_id"],
        email=row["email"],
        question=row["question"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )
