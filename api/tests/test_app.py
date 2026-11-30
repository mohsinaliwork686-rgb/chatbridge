"""The app as a whole: health, and that an unconfigured platform can't be used at all."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from chatbridge.app import create_app
from chatbridge.config import Settings
from fakes import World


def test_health_says_which_channels_can_take_requests() -> None:
    world = World(telegram_secret_token=None)
    assert world.client.get("/health").json() == {
        "status": "ok",
        "answerer": "scripted",
        "channels": {"web": True, "slack": True, "telegram": False, "discord": True},
        "shadow": False,
    }


@pytest.mark.parametrize(
    "route",
    ["/slack/events", "/slack/commands", "/telegram/webhook", "/discord/interactions"],
)
def test_out_of_the_box_every_platform_route_refuses_everything(route: str) -> None:
    app = create_app(settings=Settings(database=":memory:"))
    with TestClient(app) as client:
        response = client.post(route, content=b"{}", headers={"Content-Type": "application/json"})
        assert response.status_code == 401
        assert client.get("/health").json()["answerer"] == "built-in"


def test_out_of_the_box_the_widget_answers_from_the_demo_faq() -> None:
    app = create_app(settings=Settings(database=":memory:"))
    with TestClient(app) as client:
        reply = client.post(
            "/widget/ask",
            json={"session": "session-12345678", "text": "When are you open on Sunday?"},
        ).json()
    assert reply["kind"] == "answer"
    assert reply["sources"][0]["section"] == "Opening hours"
