"""The HTTP app: the widget, the three platform endpoints and ``GET /health``.

| Route | Channel |
|---|---|
| ``GET /widget.js``, ``POST /widget/ask``, ``POST /widget/handoff`` | the website widget |
| ``POST /slack/events``, ``POST /slack/commands`` | Slack |
| ``POST /telegram/webhook`` | Telegram |
| ``POST /discord/interactions`` | Discord |

Every route is always there. A platform's route refuses every request until that platform's
secret is configured, so an unconfigured channel can't be used, and a configured one can't send
anything without its credentials (see ``config.py``).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from chatbridge import __version__
from chatbridge.answer import Answerer
from chatbridge.builtin import BuiltinAnswerer, load_entries
from chatbridge.channels import discord, slack, telegram, web
from chatbridge.config import Settings
from chatbridge.core import Bridge
from chatbridge.grounded import GroundedAnswerer
from chatbridge.ratelimit import Limiter
from chatbridge.store import Store

logger = logging.getLogger(__name__)


@dataclass
class Services:
    settings: Settings
    bridge: Bridge
    client: httpx.AsyncClient
    web: web.WebChannel
    slack: slack.SlackChannel
    telegram: telegram.TelegramChannel
    discord: discord.DiscordChannel

    async def close(self) -> None:
        await self.client.aclose()
        self.bridge.store.close()


def build_answerer(settings: Settings, client: httpx.AsyncClient) -> Answerer:
    if settings.grounded_url:
        return GroundedAnswerer(settings.grounded_url, client, timeout=settings.grounded_timeout)
    return BuiltinAnswerer(load_entries(settings.faq))


def build_services(
    settings: Settings,
    *,
    store: Store | None = None,
    answerer: Answerer | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Services:
    """Everything the app needs. Tests pass an in-memory store, an answerer and a transport."""
    client = httpx.AsyncClient(transport=transport, follow_redirects=False)
    limiter = Limiter(settings.user_rate, settings.channel_rate, channels=settings.channel_rates)
    bridge = Bridge(
        answerer or build_answerer(settings, client),
        store or Store(settings.database),
        limiter,
        handoff_minutes=settings.handoff_minutes,
    )
    return Services(
        settings=settings,
        bridge=bridge,
        client=client,
        web=web.WebChannel(bridge),
        slack=slack.SlackChannel(
            bridge,
            client,
            signing_secret=settings.slack_signing_secret,
            bot_token=settings.slack_bot_token,
            api_url=settings.slack_api_url,
            hooks_url=settings.slack_hooks_url,
            shadow=settings.shadow,
        ),
        telegram=telegram.TelegramChannel(
            bridge,
            client,
            secret_token=settings.telegram_secret_token,
            bot_token=settings.telegram_bot_token,
            api_url=settings.telegram_api_url,
            shadow=settings.shadow,
        ),
        discord=discord.DiscordChannel(
            bridge,
            client,
            public_key_hex=settings.discord_public_key,
            api_url=settings.discord_api_url,
            shadow=settings.shadow,
        ),
    )


def log_to_stderr() -> None:
    """Show chatbridge's own log lines beside uvicorn's, which only sets up its own loggers."""
    package = logging.getLogger("chatbridge")
    if not package.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        package.addHandler(handler)
        package.setLevel(logging.INFO)


def create_app(services: Services | None = None, settings: Settings | None = None) -> FastAPI:
    """With ``services`` (tests), use them; without, build them from the environment."""
    settings = services.settings if services else (settings or Settings.from_env())
    parts = services or build_services(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if services is None:
            log_to_stderr()
            configured = [name for name, on in settings.configured().items() if on]
            logger.info(
                "chatbridge up: answering with %s; channels %s%s",
                parts.bridge.answerer.name,
                ", ".join(configured),
                "; shadow mode" if settings.shadow else "",
            )
        yield
        if services is None:
            await parts.close()

    app = FastAPI(title="chatbridge", version=__version__, lifespan=lifespan)
    app.state.services = parts
    if settings.widget_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.widget_origins),
            allow_methods=["POST"],
            allow_headers=["Content-Type"],
            max_age=600,
        )

    @app.get("/health")
    def health() -> dict[str, object]:
        return {
            "status": "ok",
            "answerer": parts.bridge.answerer.name,
            "channels": settings.configured(),
            "shadow": settings.shadow,
        }

    app.include_router(web.routes(parts.web))
    app.include_router(slack.routes(parts.slack))
    app.include_router(telegram.routes(parts.telegram))
    app.include_router(discord.routes(parts.discord))
    return app


def __getattr__(name: str) -> FastAPI:
    # ``uvicorn chatbridge.app:app`` builds the app from the environment when it's first asked for,
    # so importing this module (in tests, say) doesn't read the environment or open a database.
    if name == "app":
        built = create_app()
        globals()["app"] = built
        return built
    raise AttributeError(name)
