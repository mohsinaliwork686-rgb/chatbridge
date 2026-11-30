"""Settings, read from the environment so the same code runs on a laptop, in CI and in production.

The answer core:

- ``CHATBRIDGE_GROUNDED_URL``: grounded's base URL, such as ``http://127.0.0.1:8000``. Unset, the
  built-in FAQ answers.
- ``CHATBRIDGE_GROUNDED_TIMEOUT`` (``60``): seconds to wait for grounded's whole answer.
- ``CHATBRIDGE_FAQ``: the built-in answerer's FAQ file. Unset, the bundled Quillbrook demo.
- ``CHATBRIDGE_DATABASE`` (``chatbridge.db``): the SQLite file for the log, offers and leads.
- ``CHATBRIDGE_USER_RATE`` (``6/minute``) and ``CHATBRIDGE_CHANNEL_RATE`` (``60/minute``): the
  rate limits, and ``CHATBRIDGE_CHANNEL_RATE_<CHANNEL>`` one channel's own, such as ``..._WEB``.
- ``CHATBRIDGE_HANDOFF_MINUTES`` (``30``): how long a handoff offer stays open.
- ``CHATBRIDGE_SHADOW`` (``false``): answer and log everything, send nothing to any platform.

The channels. Each platform's endpoint refuses every request until its secret is set, and nothing
is sent to a platform without its credentials:

- ``CHATBRIDGE_WIDGET_ORIGINS``: the origins allowed to embed the widget, comma separated, such as
  ``https://www.example.com``. Unset, only pages served from chatbridge's own origin can use it.
- ``CHATBRIDGE_SLACK_SIGNING_SECRET`` and ``CHATBRIDGE_SLACK_BOT_TOKEN`` (``xoxb-...``).
- ``CHATBRIDGE_TELEGRAM_SECRET_TOKEN`` (the ``secret_token`` given to ``setWebhook``) and
  ``CHATBRIDGE_TELEGRAM_BOT_TOKEN``.
- ``CHATBRIDGE_DISCORD_PUBLIC_KEY``: the application's public key, in hex.

The platforms' API addresses can be changed, for a local stand-in when measuring, or GovSlack:
``CHATBRIDGE_SLACK_API_URL`` (``https://slack.com/api``), ``CHATBRIDGE_SLACK_HOOKS_URL`` (the
prefix a slash command's ``response_url`` must have, ``https://hooks.slack.com/``),
``CHATBRIDGE_TELEGRAM_API_URL`` (``https://api.telegram.org``) and ``CHATBRIDGE_DISCORD_API_URL``
(``https://discord.com/api/v10``).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from chatbridge.core import DEFAULT_HANDOFF_MINUTES
from chatbridge.ratelimit import Rate

PREFIX = "CHATBRIDGE_"
CHANNELS = ("web", "slack", "telegram", "discord")
DEFAULT_DATABASE = "chatbridge.db"
DEFAULT_USER_RATE = Rate(6, 60.0)
DEFAULT_CHANNEL_RATE = Rate(60, 60.0)
# setWebhook's secret_token: "1-256 characters. Only characters A-Z, a-z, 0-9, _ and - are allowed."
_TELEGRAM_SECRET = re.compile(r"^[A-Za-z0-9_-]{1,256}$")
_HEX_KEY = re.compile(r"^[0-9a-fA-F]{64}$")


class ConfigError(ValueError):
    """A setting in the environment that chatbridge can't use."""


@dataclass(frozen=True)
class Settings:
    database: str = DEFAULT_DATABASE
    grounded_url: str | None = None
    grounded_timeout: float = 60.0
    faq: str | None = None
    shadow: bool = False
    user_rate: Rate = DEFAULT_USER_RATE
    channel_rate: Rate = DEFAULT_CHANNEL_RATE
    channel_rates: Mapping[str, Rate] = field(default_factory=dict)
    handoff_minutes: int = DEFAULT_HANDOFF_MINUTES
    widget_origins: tuple[str, ...] = ()
    slack_signing_secret: str | None = field(default=None, repr=False)
    slack_bot_token: str | None = field(default=None, repr=False)
    slack_api_url: str = "https://slack.com/api"
    slack_hooks_url: str = "https://hooks.slack.com/"
    telegram_secret_token: str | None = field(default=None, repr=False)
    telegram_bot_token: str | None = field(default=None, repr=False)
    telegram_api_url: str = "https://api.telegram.org"
    discord_public_key: str | None = None
    discord_api_url: str = "https://discord.com/api/v10"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env

        def text(name: str) -> str | None:
            value = env.get(PREFIX + name, "").strip()
            return value or None

        telegram_secret = text("TELEGRAM_SECRET_TOKEN")
        if telegram_secret is not None and not _TELEGRAM_SECRET.match(telegram_secret):
            raise ConfigError(
                "CHATBRIDGE_TELEGRAM_SECRET_TOKEN should be 1 to 256 of A-Z, a-z, 0-9, _ and -, "
                "as Telegram's setWebhook requires"
            )
        discord_key = text("DISCORD_PUBLIC_KEY")
        if discord_key is not None and not _HEX_KEY.match(discord_key):
            raise ConfigError("CHATBRIDGE_DISCORD_PUBLIC_KEY should be 64 hex characters")

        return cls(
            database=text("DATABASE") or DEFAULT_DATABASE,
            grounded_url=_url("GROUNDED_URL", text("GROUNDED_URL")),
            grounded_timeout=_number("GROUNDED_TIMEOUT", text("GROUNDED_TIMEOUT"), 60.0),
            faq=text("FAQ"),
            shadow=_bool("SHADOW", text("SHADOW"), default=False),
            user_rate=_rate("USER_RATE", text("USER_RATE"), DEFAULT_USER_RATE),
            channel_rate=_rate("CHANNEL_RATE", text("CHANNEL_RATE"), DEFAULT_CHANNEL_RATE),
            channel_rates={
                channel: _rate(f"CHANNEL_RATE_{channel.upper()}", value, DEFAULT_CHANNEL_RATE)
                for channel in CHANNELS
                if (value := text(f"CHANNEL_RATE_{channel.upper()}")) is not None
            },
            handoff_minutes=int(
                _number("HANDOFF_MINUTES", text("HANDOFF_MINUTES"), DEFAULT_HANDOFF_MINUTES)
            ),
            widget_origins=_origins(text("WIDGET_ORIGINS")),
            slack_signing_secret=text("SLACK_SIGNING_SECRET"),
            slack_bot_token=text("SLACK_BOT_TOKEN"),
            slack_api_url=_url("SLACK_API_URL", text("SLACK_API_URL")) or cls.slack_api_url,
            slack_hooks_url=_url("SLACK_HOOKS_URL", text("SLACK_HOOKS_URL")) or cls.slack_hooks_url,
            telegram_secret_token=telegram_secret,
            telegram_bot_token=text("TELEGRAM_BOT_TOKEN"),
            telegram_api_url=_url("TELEGRAM_API_URL", text("TELEGRAM_API_URL"))
            or cls.telegram_api_url,
            discord_public_key=discord_key,
            discord_api_url=_url("DISCORD_API_URL", text("DISCORD_API_URL")) or cls.discord_api_url,
        )

    def configured(self) -> dict[str, bool]:
        """Which platform channels can take requests (their secret is set)."""
        return {
            "web": True,
            "slack": self.slack_signing_secret is not None,
            "telegram": self.telegram_secret_token is not None,
            "discord": self.discord_public_key is not None,
        }


def _bool(name: str, value: str | None, *, default: bool) -> bool:
    if value is None:
        return default
    if value.lower() in ("1", "true", "yes", "on"):
        return True
    if value.lower() in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{PREFIX}{name} should be true or false, not {value!r}")


def _number(name: str, value: str | None, default: float) -> float:
    if value is None:
        return default
    try:
        number = float(value)
    except ValueError:
        raise ConfigError(f"{PREFIX}{name} should be a number, not {value!r}") from None
    if number <= 0:
        raise ConfigError(f"{PREFIX}{name} should be more than 0")
    return number


def _rate(name: str, value: str | None, default: Rate) -> Rate:
    if value is None:
        return default
    try:
        return Rate.parse(value)
    except ValueError as error:
        raise ConfigError(f"{PREFIX}{name}: {error}") from None


def _url(name: str, value: str | None) -> str | None:
    """A URL. http is allowed, for grounded on a private network and for local stand-ins."""
    if value is None:
        return None
    if not value.startswith(("http://", "https://")):
        raise ConfigError(f"{PREFIX}{name} should be an http or https URL, not {value!r}")
    return value


def _origins(value: str | None) -> tuple[str, ...]:
    if value is None:
        return ()
    origins = tuple(part.strip().rstrip("/") for part in value.split(",") if part.strip())
    for origin in origins:
        if origin != "*" and not origin.startswith(("http://", "https://")):
            raise ConfigError(f"{PREFIX}WIDGET_ORIGINS: {origin!r} isn't an http or https origin")
    return origins
