"""The website widget: ``GET /widget.js`` and the two JSON endpoints it calls.

- ``POST /widget/ask`` ``{"session": "...", "text": "..."}``: a message from the widget.
- ``POST /widget/handoff`` ``{"session": "...", "email": "..."}`` or ``{"session": "...",
  "decline": true}``: the answer to a handoff offer, from the widget's form.

Both answer with the reply as JSON: its kind, text, sources and whether a handoff is on offer.
The session is a random id the widget makes and keeps in the browser; it names the conversation.
Rate limits count against the client's address instead, because anyone can make up a session.
Behind a proxy, run uvicorn with ``--proxy-headers --forwarded-allow-ips`` set to the proxy, or
every visitor shares the proxy's address.

There is no signature to check: the widget runs in visitors' browsers and has no secret to keep.
Cross-origin use is allowed only from ``CHATBRIDGE_WIDGET_ORIGINS`` (set in ``app.py``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import resources
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from chatbridge.core import Bridge, Incoming, Reply

CHANNEL = "web"
SESSION = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
MAX_TEXT = 4000  # the core asks for anything over 2000 characters to be shortened


class AskBody(BaseModel):
    session: str = Field(min_length=8, max_length=64)
    text: str = Field(max_length=MAX_TEXT)


class HandoffBody(BaseModel):
    session: str = Field(min_length=8, max_length=64)
    email: str | None = Field(default=None, max_length=320)
    decline: bool = False


def as_json(reply: Reply) -> dict[str, Any]:
    return {
        "kind": reply.kind,
        "text": reply.text,
        "sources": [
            {
                key: value
                for key, value in (
                    ("title", s.title),
                    ("section", s.section),
                    ("snippet", s.snippet),
                    ("url", s.url),
                )
                if value
            }
            for s in reply.sources
        ],
        "offer": reply.offer,
        "unsupported": reply.unsupported,
        "retry_after": reply.retry_after,
    }


@dataclass
class WebChannel:
    bridge: Bridge

    async def handle(self, request: Request, session: str, **fields: Any) -> Response:
        if not SESSION.match(session):
            return JSONResponse({"error": "the session id isn't valid"}, status_code=422)
        client = request.client.host if request.client else "unknown"
        incoming = Incoming(
            channel=CHANNEL,
            user=session,
            conversation=session,
            rate_key=client,
            private=True,
            **fields,
        )
        reply = await self.bridge.handle(incoming)
        if reply.silent:
            return JSONResponse(as_json(reply), status_code=429)
        self.bridge.mark_sent(reply, True)
        status = 429 if reply.kind == "limited" else 200
        headers = {"Retry-After": str(reply.retry_after)} if reply.retry_after else None
        return JSONResponse(as_json(reply), status_code=status, headers=headers)


def widget_script() -> bytes:
    return resources.files("chatbridge").joinpath("static/widget.js").read_bytes()


def routes(web: WebChannel) -> APIRouter:
    router = APIRouter()
    script = widget_script()

    @router.get("/widget.js")
    def widget() -> Response:
        return Response(
            script,
            media_type="text/javascript; charset=utf-8",
            headers={"Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff"},
        )

    @router.post("/widget/ask")
    async def ask(body: AskBody, request: Request) -> Response:
        return await web.handle(request, body.session, text=body.text)

    @router.post("/widget/handoff")
    async def handoff(body: HandoffBody, request: Request) -> Response:
        if body.decline:
            return await web.handle(request, body.session, text="", decline=True)
        return await web.handle(request, body.session, text="", contact=(body.email or "").strip())

    return router
