"""Settings from the environment, and the ones chatbridge refuses."""

from __future__ import annotations

import pytest

from chatbridge.config import ConfigError, Settings
from chatbridge.ratelimit import Rate


def test_the_defaults_answer_with_the_builtin_faq_and_configure_no_platform() -> None:
    settings = Settings.from_env({})
    assert settings.grounded_url is None
    assert settings.shadow is False
    assert settings.user_rate == Rate(6, 60.0)
    assert settings.channel_rate == Rate(60, 60.0)
    assert settings.widget_origins == ()
    assert settings.configured() == {
        "web": True,
        "slack": False,
        "telegram": False,
        "discord": False,
    }


def test_everything_can_be_set() -> None:
    settings = Settings.from_env(
        {
            "CHATBRIDGE_GROUNDED_URL": "http://grounded:8000",
            "CHATBRIDGE_SHADOW": "yes",
            "CHATBRIDGE_USER_RATE": "3/minute",
            "CHATBRIDGE_CHANNEL_RATE_TELEGRAM": "20/minute",
            "CHATBRIDGE_HANDOFF_MINUTES": "10",
            "CHATBRIDGE_WIDGET_ORIGINS": "https://shop.example/, http://localhost:8031",
            "CHATBRIDGE_SLACK_SIGNING_SECRET": "s",
            "CHATBRIDGE_TELEGRAM_SECRET_TOKEN": "abc_DEF-123",
            "CHATBRIDGE_DISCORD_PUBLIC_KEY": "ab" * 32,
        }
    )
    assert settings.grounded_url == "http://grounded:8000"
    assert settings.shadow is True
    assert settings.user_rate == Rate(3, 60.0)
    assert settings.channel_rates == {"telegram": Rate(20, 60.0)}
    assert settings.handoff_minutes == 10
    assert settings.widget_origins == ("https://shop.example", "http://localhost:8031")
    assert all(settings.configured().values())


def test_secrets_are_kept_out_of_the_repr() -> None:
    settings = Settings.from_env(
        {"CHATBRIDGE_SLACK_SIGNING_SECRET": "very-secret", "CHATBRIDGE_SLACK_BOT_TOKEN": "xoxb-1"}
    )
    assert "very-secret" not in repr(settings)
    assert "xoxb-1" not in repr(settings)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CHATBRIDGE_TELEGRAM_SECRET_TOKEN", "has spaces in it"),
        ("CHATBRIDGE_TELEGRAM_SECRET_TOKEN", "x" * 257),
        ("CHATBRIDGE_DISCORD_PUBLIC_KEY", "not-hex"),
        ("CHATBRIDGE_SHADOW", "maybe"),
        ("CHATBRIDGE_USER_RATE", "lots"),
        ("CHATBRIDGE_GROUNDED_URL", "grounded:8000"),
        ("CHATBRIDGE_WIDGET_ORIGINS", "shop.example"),
        ("CHATBRIDGE_HANDOFF_MINUTES", "-5"),
    ],
)
def test_settings_chatbridge_cant_use_are_refused(name: str, value: str) -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({name: value})
