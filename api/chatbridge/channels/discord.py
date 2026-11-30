"""Discord: an interactions endpoint for the ``/ask`` and ``/handoff`` slash commands.

**Every request's signature is checked before anything else is read**, as Discord requires
("Security and Authorization", docs.discord.com/developers/interactions/overview): each
interaction carries ``X-Signature-Ed25519`` and ``X-Signature-Timestamp``, and the signature is
Ed25519 over the timestamp followed by the raw body, verified with the application's public key
(both in hex). A failed check is a 401; Discord sends invalid signatures on purpose to make sure.
Discord documents no freshness window for the timestamp; chatbridge refuses one more than five
minutes from now, the same window as Slack's, as its own guard against replays.

- ``PING`` (type 1) is answered with ``PONG`` (type 1), only after the signature checks out.
- ``/ask question:...`` is answered within Discord's three seconds with a deferred response
  (type 5), and the answer then replaces it by editing the original response through the
  interaction webhook (``PATCH /webhooks/{application_id}/{token}/messages/@original``). The token
  in that URL is valid for 15 minutes and is the only credential the edit needs.
- ``/handoff email:...`` is answered at once (type 4) as an ephemeral message (flag 64), so the
  address is seen only by the person who typed it.

Every message sets ``allowed_mentions`` to parse nothing, so an answer that contains
``@everyone`` or a user mention never pings anyone.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, BackgroundTasks, Request, Response
from fastapi.responses import JSONResponse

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

CHANNEL = "discord"
SIGNATURE_HEADER = "X-Signature-Ed25519"
TIMESTAMP_HEADER = "X-Signature-Timestamp"

PING, APPLICATION_COMMAND = 1, 2
PONG, CHANNEL_MESSAGE, DEFERRED_CHANNEL_MESSAGE = 1, 4, 5
EPHEMERAL = 1 << 6
STRING_OPTION = 3
# Message content is up to 2000 characters; an embed description up to 4096.
CONTENT_LIMIT = 2000
DESCRIPTION_LIMIT = 4096
EMBED_COLOUR = 0x2F6F4E
NO_MENTIONS: dict[str, list[str]] = {"parse": []}


def public_key(hex_key: str) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(hex_key))


def check(
    key: Ed25519PublicKey | None,
    timestamp: str | None,
    body: bytes,
    received: str | None,
    *,
    now: float,
) -> str | None:
    """Why a request isn't from Discord, or None when it is."""
    if key is None:
        return "no public key is configured"
    if not timestamp or not received:
        return "the signature or timestamp header is missing"
    try:
        signature = bytes.fromhex(received)
    except ValueError:
        return "the signature isn't hex"
    try:
        sent_at = int(timestamp)
    except ValueError:
        return "the timestamp isn't a number"
    if abs(now - sent_at) > SIGNATURE_WINDOW_SECONDS:
        return "the timestamp is more than five minutes from now"
    try:
        key.verify(signature, timestamp.encode() + body)
    except InvalidSignature:
        return "the signature doesn't match"
    return None


_MARKDOWN = re.compile(r"([\\*_~`|])")
_LINE_START = re.compile(r"^([#>-])", re.MULTILINE)


def escape(text: str) -> str:
    """Discord's markdown characters, escaped, so an answer shows as it was written."""
    return _LINE_START.sub(r"\\\1", _MARKDOWN.sub(r"\\\1", text))


HANDOFF_HINT = (
    "If you'd like someone from the team to follow up, use `/handoff` with your email address. "
    "Only you will see it."
)


def message(reply: Reply) -> dict[str, Any]:
    """The reply as a Discord message: the answer as content, the sources as an embed."""
    lines = [escape(reply.text)]
    note = unsupported_note(reply.unsupported)
    if note:
        lines.append(f"*{escape(note)}*")
    if reply.offer:
        lines.append(HANDOFF_HINT)
    data: dict[str, Any] = {
        "content": cut("\n\n".join(lines), CONTENT_LIMIT),
        "allowed_mentions": NO_MENTIONS,
    }
    if reply.sources:
        description = "\n".join(
            f"• **{escape(s.title)}**" + (f" › {escape(s.section)}" if s.section else "")
            for s in reply.sources
        )
        data["embeds"] = [
            {
                "title": "Sources",
                "description": cut(description, DESCRIPTION_LIMIT),
                "color": EMBED_COLOUR,
            }
        ]
    return data


def option(data: dict[str, Any], name: str) -> str | None:
    for item in data.get("options") or []:
        if (
            isinstance(item, dict)
            and item.get("name") == name
            and item.get("type") == STRING_OPTION
            and isinstance(item.get("value"), str)
        ):
            value: str = item["value"]
            return value
    return None


def person(interaction: dict[str, Any]) -> str | None:
    """``member.user`` in a server, ``user`` in a direct message."""
    member = interaction.get("member")
    user = member.get("user") if isinstance(member, dict) else interaction.get("user")
    found = user.get("id") if isinstance(user, dict) else None
    return found if isinstance(found, str) else None


def ephemeral(text: str) -> dict[str, Any]:
    return {
        "type": CHANNEL_MESSAGE,
        "data": {
            "content": cut(text, CONTENT_LIMIT),
            "flags": EPHEMERAL,
            "allowed_mentions": NO_MENTIONS,
        },
    }


@dataclass
class DiscordChannel:
    bridge: Bridge
    client: httpx.AsyncClient
    public_key_hex: str | None = None
    api_url: str = "https://discord.com/api/v10"
    shadow: bool = False
    clock: Callable[[], float] = time.time
    _key: Ed25519PublicKey | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self._key = public_key(self.public_key_hex) if self.public_key_hex else None

    def check(self, request: Request, body: bytes) -> str | None:
        return check(
            self._key,
            request.headers.get(TIMESTAMP_HEADER),
            body,
            request.headers.get(SIGNATURE_HEADER),
            now=self.clock(),
        )

    async def answer(self, incoming: Incoming, application_id: str, token: str) -> None:
        reply = await self.bridge.handle(incoming)
        payload = message(reply)

        async def send() -> None:
            url = f"{self.api_url.rstrip('/')}/webhooks/{application_id}/{token}/messages/@original"
            try:
                response = await self.client.patch(url, json=payload, timeout=TIMEOUT)
            except httpx.HTTPError as error:  # the URL holds the token: never log it
                raise SendError(f"editing the response failed ({type(error).__name__})") from None
            if response.status_code != 200:
                raise SendError(f"editing the response answered HTTP {response.status_code}")

        await deliver(
            self.bridge, CHANNEL, reply, send, held="shadow mode" if self.shadow else None
        )


SHADOW_NOTICE = "This assistant is in shadow mode here: your message was logged, not answered."


def routes(discord: DiscordChannel) -> APIRouter:
    router = APIRouter()

    @router.post("/discord/interactions")
    async def interactions(request: Request, background: BackgroundTasks) -> Response:
        body = await request.body()
        reason = discord.check(request, body)
        if reason is not None:
            refused(CHANNEL, reason)
            return JSONResponse({"error": "invalid request signature"}, status_code=401)
        try:
            interaction = json.loads(body)
        except ValueError:
            return JSONResponse({"error": "the body isn't JSON"}, status_code=400)
        if not isinstance(interaction, dict):
            return JSONResponse({"error": "not an interaction"}, status_code=400)
        kind = interaction.get("type")
        if kind == PING:
            return JSONResponse({"type": PONG})
        if kind != APPLICATION_COMMAND:
            return JSONResponse(ephemeral("I only answer the /ask and /handoff commands."))
        interaction_id = interaction.get("id")
        if isinstance(interaction_id, str) and not discord.bridge.store.first_time(
            CHANNEL, interaction_id
        ):
            return JSONResponse({"error": "already handled"}, status_code=409)
        data = interaction.get("data")
        user = person(interaction)
        application_id, token = interaction.get("application_id"), interaction.get("token")
        if (
            not isinstance(data, dict)
            or user is None
            or not isinstance(application_id, str)
            or not isinstance(token, str)
        ):
            return JSONResponse({"error": "not a command interaction"}, status_code=400)
        guild = interaction.get("guild_id")
        where = f"{guild}:{interaction.get('channel_id')}" if guild else f"dm:{user}"
        name = data.get("name")

        if name == "handoff":
            incoming = Incoming(
                channel=CHANNEL,
                user=user,
                conversation=where,
                text="",
                contact=(option(data, "email") or "").strip(),
            )
            reply = await discord.bridge.handle(incoming)
            discord.bridge.mark_sent(
                reply, not discord.shadow, "shadow mode" if discord.shadow else None
            )
            return JSONResponse(ephemeral(SHADOW_NOTICE if discord.shadow else reply.text))

        if name != "ask":
            return JSONResponse(ephemeral("I only answer the /ask and /handoff commands."))
        question = option(data, "question")
        if not question:
            return JSONResponse(ephemeral("Ask a question after the command: /ask question:..."))
        incoming = Incoming(
            channel=CHANNEL,
            user=user,
            conversation=where,
            text=question,
            private=not guild,
        )
        background.add_task(discord.answer, incoming, application_id, token)
        if discord.shadow:
            return JSONResponse(ephemeral(SHADOW_NOTICE))
        return JSONResponse({"type": DEFERRED_CHANNEL_MESSAGE})

    return router
