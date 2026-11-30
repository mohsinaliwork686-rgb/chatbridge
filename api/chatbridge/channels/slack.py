"""Slack: the Events API (mentions and direct messages) and a slash command.

**Every request's signature is checked before anything else is read**, as Slack describes in
"Verifying requests from Slack" (docs.slack.dev/authentication/verifying-requests-from-slack):
``X-Slack-Signature`` is ``v0=`` and the hex HMAC-SHA256, keyed with the app's signing secret, of
``v0:{X-Slack-Request-Timestamp}:{raw body}``. A timestamp more than five minutes from now is
refused, as Slack recommends against replays, and the comparison is constant time. With no signing
secret configured, every request is refused.

``POST /slack/events``:

- ``url_verification``: the challenge is answered in plain text, after the signature check.
- ``event_callback``: ``app_mention`` (answered in a thread) and ``message`` with
  ``channel_type: im`` (a direct message). Messages from bots (``bot_id``) and message subtypes
  (edits, joins, bot messages) are ignored, so chatbridge never answers itself. Slack retries an
  event it thinks failed, with the same ``event_id``; a retry is acknowledged and not answered
  again. Slack wants a 2xx within three seconds, so the answer is sent from a background task with
  ``chat.postMessage``, which needs the bot token.

``POST /slack/commands``: a slash command such as ``/ask`` (form encoded). It is acknowledged at
once with an empty 200, and the answer goes to the command's ``response_url`` as an ephemeral
message, seen only by the person who asked. A ``response_url`` that isn't Slack's is ignored.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import parse_qs

import httpx
from fastapi import APIRouter, BackgroundTasks, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse

from chatbridge.channels.base import (
    SIGNATURE_WINDOW_SECONDS,
    TIMEOUT,
    SendError,
    cut,
    deliver,
    refused,
    unsupported_note,
)
from chatbridge.core import Bridge, Incoming, Reply

CHANNEL = "slack"
SIGNATURE_HEADER = "X-Slack-Signature"
TIMESTAMP_HEADER = "X-Slack-Request-Timestamp"
VERSION = "v0"
# Block Kit: a section's text is at most 3000 characters (docs.slack.dev/reference/block-kit).
SECTION_LIMIT = 3000

Where = Literal["thread", "dm", "command"]


def signature(secret: str, timestamp: str, body: bytes) -> str:
    base = f"{VERSION}:{timestamp}:".encode() + body
    return f"{VERSION}=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()


def check(
    secret: str | None,
    timestamp: str | None,
    body: bytes,
    received: str | None,
    *,
    now: float,
) -> str | None:
    """Why a request isn't from Slack, or None when it is."""
    if not secret:
        return "no signing secret is configured"
    if not timestamp or not received:
        return "the signature or timestamp header is missing"
    try:
        sent_at = int(timestamp)
    except ValueError:
        return "the timestamp isn't a number"
    if abs(now - sent_at) > SIGNATURE_WINDOW_SECONDS:
        return "the timestamp is more than five minutes from now"
    if not hmac.compare_digest(signature(secret, timestamp, body), received):
        return "the signature doesn't match"
    return None


_MENTION = re.compile(r"<@[A-Z0-9]+(?:\|[^>]*)?>")
_SPECIAL = re.compile(r"<![^>]*>")
_LINK = re.compile(r"<(?:mailto:)?([^|>]+)(?:\|([^>]*))?>")


def plain(text: str) -> str:
    """Slack's message markup as the words a person typed: mentions removed, links unwrapped.

    Slack sends ``<@U123>`` for a mention, ``<mailto:jo@example.com|jo@example.com>`` for a typed
    email address and ``&amp;``, ``&lt;``, ``&gt;`` for its control characters.
    """
    text = _MENTION.sub("", text)
    text = _SPECIAL.sub("", text)
    text = _LINK.sub(lambda m: m.group(2) or m.group(1), text)
    text = text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    return " ".join(text.split())


def escape(text: str) -> str:
    """Slack's three control characters, escaped as its formatting guide says."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def handoff_hint(where: Where, command: str = "/ask") -> str:
    if where == "thread":
        return (
            "If you'd like someone from the team to follow up, send me your email address in a "
            "direct message and I'll pass your question on."
        )
    if where == "command":
        return (
            f"If you'd like someone from the team to follow up, send `{command}` with your email "
            "address and I'll pass your question on."
        )
    return (
        "If you'd like someone from the team to follow up, reply with your email address and "
        "I'll pass your question on. Or say *no thanks*."
    )


def message(reply: Reply, where: Where, *, command: str = "/ask") -> dict[str, Any]:
    """The reply as a Slack message: Block Kit, with a plain-text fallback for notifications."""
    blocks: list[dict[str, Any]] = [_section(reply.text)]
    fallback = [reply.text]
    if reply.sources:
        labels = " · ".join(escape(source.label) for source in reply.sources)
        blocks.append(_context(f"*Sources:* {labels}"))
    note = unsupported_note(reply.unsupported)
    if note:
        blocks.append(_context(escape(note)))
    if reply.offer:
        hint = handoff_hint(where, command)
        blocks.append(_section(hint, escaped=True))
        fallback.append(hint)
    return {"text": cut(" ".join(fallback), SECTION_LIMIT), "blocks": blocks}


def _section(text: str, *, escaped: bool = False) -> dict[str, Any]:
    body = text if escaped else escape(text)
    return {"type": "section", "text": {"type": "mrkdwn", "text": cut(body, SECTION_LIMIT)}}


def _context(text: str) -> dict[str, Any]:
    return {"type": "context", "elements": [{"type": "mrkdwn", "text": cut(text, SECTION_LIMIT)}]}


@dataclass
class SlackChannel:
    bridge: Bridge
    client: httpx.AsyncClient
    signing_secret: str | None = field(default=None, repr=False)
    bot_token: str | None = field(default=None, repr=False)
    api_url: str = "https://slack.com/api"
    hooks_url: str = "https://hooks.slack.com/"
    shadow: bool = False
    clock: Callable[[], float] = time.time

    def check(self, request: Request, body: bytes) -> str | None:
        return check(
            self.signing_secret,
            request.headers.get(TIMESTAMP_HEADER),
            body,
            request.headers.get(SIGNATURE_HEADER),
            now=self.clock(),
        )

    def _held(self, *, needs_token: bool) -> str | None:
        if self.shadow:
            return "shadow mode"
        if needs_token and not self.bot_token:
            return "no Slack bot token"
        return None

    async def answer_event(
        self, incoming: Incoming, channel_id: str, thread_ts: str | None, where: Where
    ) -> None:
        reply = await self.bridge.handle(incoming)
        payload: dict[str, Any] = {
            "channel": channel_id,
            **message(reply, where),
            "unfurl_links": False,
            "unfurl_media": False,
        }
        if thread_ts:
            payload["thread_ts"] = thread_ts

        async def send() -> None:
            await self.post_message(payload)

        await deliver(self.bridge, CHANNEL, reply, send, held=self._held(needs_token=True))

    async def answer_command(self, incoming: Incoming, response_url: str, command: str) -> None:
        reply = await self.bridge.handle(incoming)
        payload = {"response_type": "ephemeral", **message(reply, "command", command=command)}

        async def send() -> None:
            response = await self.client.post(response_url, json=payload, timeout=TIMEOUT)
            if response.status_code != 200:
                raise SendError(f"response_url answered HTTP {response.status_code}")

        held = self._held(needs_token=False)
        if held is None and not response_url.startswith(self.hooks_url):
            held = "the response_url isn't Slack's"
        await deliver(self.bridge, CHANNEL, reply, send, held=held)

    async def post_message(self, payload: dict[str, Any]) -> None:
        response = await self.client.post(
            f"{self.api_url.rstrip('/')}/chat.postMessage",
            json=payload,
            headers={"Authorization": f"Bearer {self.bot_token}"},
            timeout=TIMEOUT,
        )
        if response.status_code != 200:
            raise SendError(f"chat.postMessage answered HTTP {response.status_code}")
        try:
            result = response.json()
        except ValueError:
            raise SendError("chat.postMessage answered something that isn't JSON") from None
        if not isinstance(result, dict) or result.get("ok") is not True:
            error = result.get("error") if isinstance(result, dict) else None
            raise SendError(f"chat.postMessage: {error or 'not ok'}")


def event_incoming(payload: dict[str, Any]) -> tuple[Incoming, str, str | None, Where] | None:
    """The question in an event callback, where to answer it, or None for events to ignore."""
    event = payload.get("event")
    if not isinstance(event, dict):
        return None
    if event.get("bot_id") or event.get("subtype"):
        return None
    user, channel_id, text, ts = (event.get(k) for k in ("user", "channel", "text", "ts"))
    if not all(isinstance(v, str) and v for v in (user, channel_id, ts)) or not isinstance(
        text, str
    ):
        return None
    assert isinstance(user, str) and isinstance(channel_id, str) and isinstance(ts, str)
    team = str(payload.get("team_id") or event.get("team") or "")
    thread = event.get("thread_ts") if isinstance(event.get("thread_ts"), str) else None
    if event.get("type") == "app_mention":
        thread_ts = thread or ts
        incoming = Incoming(
            channel=CHANNEL,
            user=f"{team}:{user}",
            conversation=f"{team}:{channel_id}:{thread_ts}",
            text=plain(text),
            private=False,
        )
        return incoming, channel_id, thread_ts, "thread"
    if event.get("type") == "message" and event.get("channel_type") == "im":
        incoming = Incoming(
            channel=CHANNEL,
            user=f"{team}:{user}",
            conversation=f"{team}:{channel_id}",
            text=plain(text),
            private=True,
        )
        return incoming, channel_id, thread, "dm"
    return None


def routes(slack: SlackChannel) -> APIRouter:
    router = APIRouter()

    @router.post("/slack/events")
    async def events(request: Request, background: BackgroundTasks) -> Response:
        body = await request.body()
        reason = slack.check(request, body)
        if reason is not None:
            refused(CHANNEL, reason)
            return JSONResponse({"error": "invalid Slack signature"}, status_code=401)
        try:
            payload = json.loads(body)
        except ValueError:
            return JSONResponse({"error": "the body isn't JSON"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"error": "the body isn't a JSON object"}, status_code=400)
        kind = payload.get("type")
        if kind == "url_verification":
            challenge = payload.get("challenge")
            if not isinstance(challenge, str):
                return JSONResponse({"error": "no challenge"}, status_code=400)
            return PlainTextResponse(challenge)
        if kind != "event_callback":
            return JSONResponse({"ok": True, "ignored": kind})
        event_id = payload.get("event_id")
        if isinstance(event_id, str) and not slack.bridge.store.first_time(CHANNEL, event_id):
            return JSONResponse({"ok": True, "duplicate": True})
        found = event_incoming(payload)
        if found is None:
            return JSONResponse({"ok": True, "ignored": "event"})
        incoming, channel_id, thread_ts, where = found
        background.add_task(slack.answer_event, incoming, channel_id, thread_ts, where)
        return JSONResponse({"ok": True})

    @router.post("/slack/commands")
    async def commands(request: Request, background: BackgroundTasks) -> Response:
        body = await request.body()
        reason = slack.check(request, body)
        if reason is not None:
            refused(CHANNEL, reason)
            return JSONResponse({"error": "invalid Slack signature"}, status_code=401)
        form = {k: v[0] for k, v in parse_qs(body.decode("utf-8"), keep_blank_values=True).items()}
        command = form.get("command") or "/ask"
        text = plain(form.get("text", ""))
        user, team, channel_id = (
            form.get("user_id"),
            form.get("team_id", ""),
            form.get("channel_id"),
        )
        response_url = form.get("response_url", "")
        if not user or not channel_id or not response_url:
            return JSONResponse({"error": "not a slash command payload"}, status_code=400)
        if not text:
            return JSONResponse(
                {
                    "response_type": "ephemeral",
                    "text": f"Ask a question after the command, like `{command} how long do "
                    "refunds take?`",
                }
            )
        incoming = Incoming(
            channel=CHANNEL,
            user=f"{team}:{user}",
            conversation=f"{team}:{channel_id}:{command}:{user}",
            text=text,
            private=True,
        )
        background.add_task(slack.answer_command, incoming, response_url, command)
        return Response(status_code=200)

    return router
