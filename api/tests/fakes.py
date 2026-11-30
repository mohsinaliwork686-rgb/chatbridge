"""Stand-ins for everything around chatbridge: the answerer, the platforms' APIs, and the app."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from chatbridge.answer import Answer, AnswerError, Source
from chatbridge.app import Services, build_services, create_app
from chatbridge.config import Settings
from chatbridge.ratelimit import Rate
from chatbridge.store import Store

PAYLOADS = Path(__file__).parent / "payloads"

# Slack's own example signing secret from "Verifying requests from Slack": documentation, not a
# credential. The other secrets are made up for the tests.
SLACK_SECRET = "8f742231b10e8888abcd99yyyzzz85a5"
SLACK_BOT_TOKEN = "xoxb-test-bot-token"
TELEGRAM_SECRET = "chatbridge-test_secret-token"
TELEGRAM_BOT_TOKEN = "123456789:TEST-bot-token"
DISCORD_KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
DISCORD_PUBLIC_KEY = DISCORD_KEY.public_key().public_bytes_raw().hex()

ANSWER = Answer(
    text="The shop is open on Sunday from 10am to 4pm.",
    sources=(
        Source("Visiting the shop", "Opening hours", "Sunday, 10am to 4pm."),
        Source("Shipping", "Click and collect", "We hold orders for 14 days."),
    ),
    checked=1,
    answerer="scripted",
)
REFUSAL = Answer(
    text="Your documents don't cover this.",
    refused=True,
    detail="retrieval: The best passage scored 0.41, below the threshold of 0.55.",
    answerer="scripted",
)


def payload(name: str) -> dict[str, Any]:
    """A fixture from payloads/, without its ``_fixture`` note."""
    data: dict[str, Any] = json.loads((PAYLOADS / name).read_text(encoding="utf-8"))
    data.pop("_fixture", None)
    return data


def body(name: str, **changes: Any) -> bytes:
    return json.dumps({**payload(name), **changes}).encode()


class ScriptedAnswerer:
    """Plays back answers (or errors) in order, then repeats the last; records the questions."""

    def __init__(self, *script: Answer | Exception) -> None:
        self.script = list(script) or [ANSWER]
        self.questions: list[str] = []

    @property
    def name(self) -> str:
        return "scripted"

    async def ask(self, question: str) -> Answer:
        self.questions.append(question)
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, Exception):
            raise item
        return item


def failing(message: str = "grounded answered HTTP 502") -> AnswerError:
    return AnswerError(message)


@dataclass
class Platform:
    """Every platform's API, recording what chatbridge sends and answering as documented."""

    requests: list[httpx.Request] = field(default_factory=list)
    # Override a response by URL path prefix, such as {"/api/chat.postMessage": Response(...)}.
    responses: dict[str, httpx.Response] = field(default_factory=dict)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for prefix, response in self.responses.items():
            if request.url.path.startswith(prefix):
                return response
        host, path = request.url.host, request.url.path
        if host == "slack.com" and path == "/api/chat.postMessage":
            return httpx.Response(200, json=payload("slack/chat_postMessage_ok.json"))
        if host == "hooks.slack.com":
            return httpx.Response(200, text="ok")
        if host == "api.telegram.org" and path.endswith("/sendMessage"):
            return httpx.Response(200, json=payload("telegram/sendMessage_ok.json"))
        if host == "discord.com" and request.method == "PATCH":
            return httpx.Response(200, json={"id": "1311000000000000777", "content": "..."})
        return httpx.Response(404, json={"error": f"no stand-in for {request.method} {path}"})

    def sent(self, host: str | None = None) -> list[httpx.Request]:
        return [r for r in self.requests if host is None or r.url.host == host]

    def json(self, index: int = -1, host: str | None = None) -> Any:
        return json.loads(self.sent(host)[index].content)

    def everything(self) -> str:
        """Every byte chatbridge sent anywhere, as text, for checking what never leaves."""
        return "\n".join(f"{r.url} {r.content.decode()}" for r in self.requests)


TEST_SETTINGS = Settings(
    database=":memory:",
    user_rate=Rate(1000, 60.0),
    channel_rate=Rate(10_000, 60.0),
    slack_signing_secret=SLACK_SECRET,
    slack_bot_token=SLACK_BOT_TOKEN,
    telegram_secret_token=TELEGRAM_SECRET,
    telegram_bot_token=TELEGRAM_BOT_TOKEN,
    discord_public_key=DISCORD_PUBLIC_KEY,
)


class World:
    """The app with everything around it replaced, and a way to see what happened."""

    def __init__(self, *script: Answer | Exception, **settings: Any) -> None:
        self.settings = replace(TEST_SETTINGS, **settings)
        self.answerer = ScriptedAnswerer(*script)
        self.platform = Platform()
        self.store = Store()
        self.services: Services = build_services(
            self.settings,
            store=self.store,
            answerer=self.answerer,
            transport=httpx.MockTransport(self.platform),
        )
        self.client = TestClient(create_app(self.services))

    def leads(self) -> list[str]:
        return [lead.email for lead in self.store.leads()]

    def logged_text(self) -> str:
        """Every logged message's text, for checking what is never logged."""
        return "\n".join(
            m.text + (m.detail or "")
            for c in self.store.conversations(limit=1000)
            for m in self.store.messages(c.id)
        )

    def out(self) -> list[Any]:
        return [
            m
            for c in self.store.conversations(limit=1000)
            for m in self.store.messages(c.id)
            if m.direction == "out"
        ]
