"""What the channel adapters share: sending a reply (or saying why it wasn't), and a few limits."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

import httpx

from chatbridge.core import Bridge, Reply

logger = logging.getLogger("chatbridge.channels")

TIMEOUT = httpx.Timeout(10.0, connect=5.0)
SIGNATURE_WINDOW_SECONDS = 300  # Slack's documented five minutes; Discord's is chatbridge's choice


class SendError(RuntimeError):
    """The platform didn't take the message. The text never includes a token or a URL."""


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def unsupported_note(count: int) -> str | None:
    if count <= 0:
        return None
    if count == 1:
        return "1 sentence in this answer couldn't be checked against the sources."
    return f"{count} sentences in this answer couldn't be checked against the sources."


async def deliver(
    bridge: Bridge,
    channel: str,
    reply: Reply,
    send: Callable[[], Awaitable[None]],
    *,
    held: str | None,
) -> bool:
    """Send a reply with ``send``, unless ``held`` says why not; record what happened."""
    if reply.silent:
        return False
    if held is not None:
        logger.info("%s: reply %s not sent: %s", channel, reply.message_id, held)
        bridge.mark_sent(reply, False, held)
        return False
    try:
        await send()
    except (SendError, httpx.HTTPError) as error:
        message = str(error) if isinstance(error, SendError) else type(error).__name__
        logger.warning("%s: couldn't send reply %s: %s", channel, reply.message_id, message)
        bridge.mark_sent(reply, False, message)
        return False
    bridge.mark_sent(reply, True)
    return True


def refused(channel: str, reason: str) -> None:
    logger.info("%s: refused a request: %s", channel, reason)
