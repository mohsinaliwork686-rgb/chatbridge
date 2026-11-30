"""Telegram: a bot that receives updates through a webhook.

**The secret token is checked before anything else is read.** ``setWebhook`` takes a
``secret_token`` (1 to 256 of ``A-Z a-z 0-9 _ -``), and Telegram then sends it in the
``X-Telegram-Bot-Api-Secret-Token`` header of every webhook request (core.telegram.org/bots/api,
setWebhook). A missing or different token is refused, in constant time, and so is every request
when no token is configured. The scheme has no timestamp, so a replay can't be told apart by time;
instead, an ``update_id`` that has been handled before is acknowledged and not answered again.

Private chats take any message; ``/start`` and ``/help`` get the greeting. Groups take ``/ask``
(the only messages a bot in privacy mode sees anyway, besides replies and mentions). Messages from
bots, edits and channel posts are ignored.

Telegram repeats a webhook request that doesn't get a 2xx, so the update is acknowledged at once
and the answer is sent from a background task with ``sendMessage``, which needs the bot token. It
uses the HTML parse mode, where ``<``, ``>`` and ``&`` outside tags must be written as entities.
"""

from __future__ import annotations

import hmac
import json
from dataclasses import dataclass, field
from html import escape as _html_escape
from typing import Any

import httpx
from fastapi import APIRouter, BackgroundTasks, Request, Response
from fastapi.responses import JSONResponse

from chatbridge.channels.base import TIMEOUT, SendError, cut, deliver, refused, unsupported_note
from chatbridge.core import Bridge, Incoming, Reply

CHANNEL = "telegram"
SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"
# sendMessage: "Text of the message to be sent, 1-4096 characters after entities parsing".
TEXT_LIMIT = 4096
ANSWER_LIMIT = 3500  # leaves room for the sources and the handoff line


def check(configured: str | None, received: str | None) -> str | None:
    """Why a request isn't from the webhook chatbridge set, or None when it is."""
    if not configured:
        return "no secret token is configured"
    if received is None:
        return "the secret token header is missing"
    if not hmac.compare_digest(configured.encode(), received.encode()):
        return "the secret token doesn't match"
    return None


def escape(text: str) -> str:
    return _html_escape(text, quote=False)


def handoff_hint(private: bool) -> str:
    if private:
        return (
            "If you'd like someone from the team to follow up, reply with your email address and "
            "I'll pass your question on. Or say <i>no thanks</i>."
        )
    return (
        "If you'd like someone from the team to follow up, send me your email address in a "
        "private chat and I'll pass your question on."
    )


def html(reply: Reply, *, private: bool) -> str:
    """The reply as Telegram HTML: the answer, then its sources, then any handoff line."""
    parts = [escape(cut(reply.text, ANSWER_LIMIT))]
    if reply.sources:
        lines = ["<b>Sources</b>"]
        for source in reply.sources:
            label = f"<i>{escape(source.title)}</i>"
            if source.section:
                label += f" › {escape(source.section)}"
            lines.append(f"• {label}")
        parts.append("\n".join(lines))
    note = unsupported_note(reply.unsupported)
    if note:
        parts.append(f"<i>{escape(note)}</i>")
    if reply.offer:
        parts.append(handoff_hint(private))
    text = "\n\n".join(parts)
    return text if len(text) <= TEXT_LIMIT else escape(cut(reply.text, TEXT_LIMIT))


def command_of(text: str) -> tuple[str | None, str]:
    """``/ask@QuillbrookBot when do you open`` -> ``("/ask", "when do you open")``."""
    if not text.startswith("/"):
        return None, text
    head, _, rest = text.partition(" ")
    return head.split("@", 1)[0].lower(), rest.strip()


@dataclass(frozen=True)
class Target:
    chat_id: int
    message_id: int
    private: bool


def update_incoming(update: dict[str, Any]) -> tuple[Incoming, Target] | None:
    """The question in an update and where to answer it, or None for updates to ignore."""
    message = update.get("message")
    if not isinstance(message, dict):
        return None
    sender, chat, text = message.get("from"), message.get("chat"), message.get("text")
    message_id = message.get("message_id")
    if not isinstance(sender, dict) or not isinstance(chat, dict) or not isinstance(text, str):
        return None
    if sender.get("is_bot") is True or not isinstance(message_id, int):
        return None
    chat_id, user_id, kind = chat.get("id"), sender.get("id"), chat.get("type")
    if not isinstance(chat_id, int) or not isinstance(user_id, int):
        return None
    private = kind == "private"
    command, rest = command_of(text.strip())
    if private:
        if command in ("/start", "/help"):
            question = "/start"
        elif command == "/ask":
            question = rest
        elif command is not None:
            question = "/help"
        else:
            question = text
    elif kind in ("group", "supergroup") and command == "/ask":
        question = rest
    else:
        return None
    incoming = Incoming(
        channel=CHANNEL,
        user=str(user_id),
        conversation=str(chat_id),
        text=question,
        private=private,
    )
    return incoming, Target(chat_id, message_id, private)


@dataclass
class TelegramChannel:
    bridge: Bridge
    client: httpx.AsyncClient
    secret_token: str | None = field(default=None, repr=False)
    bot_token: str | None = field(default=None, repr=False)
    api_url: str = "https://api.telegram.org"
    shadow: bool = False

    async def answer(self, incoming: Incoming, target: Target) -> None:
        reply = await self.bridge.handle(incoming)
        payload = {
            "chat_id": target.chat_id,
            "text": html(reply, private=target.private),
            "parse_mode": "HTML",
            "reply_parameters": {
                "message_id": target.message_id,
                "allow_sending_without_reply": True,
            },
            "link_preview_options": {"is_disabled": True},
        }

        async def send() -> None:
            await self.send_message(payload)

        held = "shadow mode" if self.shadow else None
        if held is None and not self.bot_token:
            held = "no Telegram bot token"
        await deliver(self.bridge, CHANNEL, reply, send, held=held)

    async def send_message(self, payload: dict[str, Any]) -> None:
        # The token is part of the URL, so neither the URL nor httpx's error text is ever logged.
        url = f"{self.api_url.rstrip('/')}/bot{self.bot_token}/sendMessage"
        try:
            response = await self.client.post(url, json=payload, timeout=TIMEOUT)
        except httpx.HTTPError as error:
            raise SendError(f"sendMessage failed ({type(error).__name__})") from None
        try:
            result = response.json()
        except ValueError:
            raise SendError(f"sendMessage answered HTTP {response.status_code}") from None
        if not isinstance(result, dict) or result.get("ok") is not True:
            description = result.get("description") if isinstance(result, dict) else None
            raise SendError(f"sendMessage: {description or f'HTTP {response.status_code}'}")


def routes(telegram: TelegramChannel) -> APIRouter:
    router = APIRouter()

    @router.post("/telegram/webhook")
    async def webhook(request: Request, background: BackgroundTasks) -> Response:
        reason = check(telegram.secret_token, request.headers.get(SECRET_HEADER))
        if reason is not None:
            refused(CHANNEL, reason)
            return JSONResponse({"error": "invalid secret token"}, status_code=401)
        try:
            update = json.loads(await request.body())
        except ValueError:
            return JSONResponse({"error": "the body isn't JSON"}, status_code=400)
        update_id = update.get("update_id") if isinstance(update, dict) else None
        if not isinstance(update_id, int):
            return JSONResponse({"error": "not an update"}, status_code=400)
        if not telegram.bridge.store.first_time(CHANNEL, str(update_id)):
            return JSONResponse({"ok": True, "duplicate": True})
        found = update_incoming(update)
        if found is None:
            return JSONResponse({"ok": True, "ignored": True})
        background.add_task(telegram.answer, *found)
        return JSONResponse({"ok": True})

    return router
