"""Telegram: the secret-token check, updates in the documented shapes, and sendMessage.

The Bot API is the recording stand-in in fakes.Platform; nothing reaches api.telegram.org.
"""

from __future__ import annotations

import json

import httpx
import pytest

from chatbridge.answer import Answer, Source
from chatbridge.channels import telegram
from fakes import ANSWER, REFUSAL, TELEGRAM_BOT_TOKEN, TELEGRAM_SECRET, World, body, payload


def post(world: World, content: bytes, secret: str | None = TELEGRAM_SECRET) -> httpx.Response:
    headers = {"Content-Type": "application/json"}
    if secret is not None:
        headers[telegram.SECRET_HEADER] = secret
    return world.client.post("/telegram/webhook", content=content, headers=headers)


# ------------------------------------------------------------------------------ the secret token


@pytest.mark.parametrize(
    ("configured", "received", "expected"),
    [
        (TELEGRAM_SECRET, TELEGRAM_SECRET, None),
        (TELEGRAM_SECRET, TELEGRAM_SECRET + "x", "the secret token doesn't match"),
        (TELEGRAM_SECRET, TELEGRAM_SECRET[:-1], "the secret token doesn't match"),
        (TELEGRAM_SECRET, "", "the secret token doesn't match"),
        (TELEGRAM_SECRET, None, "the secret token header is missing"),
        (None, TELEGRAM_SECRET, "no secret token is configured"),
    ],
)
def test_secret_token_cases(
    configured: str | None, received: str | None, expected: str | None
) -> None:
    assert telegram.check(configured, received) == expected


@pytest.mark.parametrize("case", ["invalid", "missing", "unconfigured"])
def test_a_request_without_the_secret_token_is_refused_before_anything_happens(case: str) -> None:
    world = World(telegram_secret_token=None) if case == "unconfigured" else World()
    secret = {"invalid": "not-the-token", "missing": None, "unconfigured": TELEGRAM_SECRET}[case]

    response = post(world, body("telegram/private_text.json"), secret)

    assert response.status_code == 401
    assert world.answerer.questions == []
    assert world.platform.requests == []
    assert world.store.conversations() == []


def test_a_replayed_update_is_acknowledged_and_not_answered_again() -> None:
    # The token has no timestamp, so a replay can't be refused as stale; it's refused as seen.
    world = World(ANSWER)
    content = body("telegram/private_text.json")
    assert post(world, content).json() == {"ok": True}
    assert post(world, content).json() == {"ok": True, "duplicate": True}
    assert len(world.answerer.questions) == 1
    assert len(world.platform.sent("api.telegram.org")) == 1


# ------------------------------------------------------------------------------ updates


def test_a_private_message_is_answered_with_html_and_its_sources() -> None:
    world = World(ANSWER)

    response = post(world, body("telegram/private_text.json"))

    assert response.status_code == 200
    assert world.answerer.questions == ["When are you open on Sunday?"]
    [request] = world.platform.sent("api.telegram.org")
    assert request.url.path == f"/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    sent = json.loads(request.content)
    assert sent["chat_id"] == 1111111
    assert sent["parse_mode"] == "HTML"
    assert sent["reply_parameters"] == {"message_id": 1365, "allow_sending_without_reply": True}
    assert sent["link_preview_options"] == {"is_disabled": True}
    assert sent["text"] == (
        "The shop is open on Sunday from 10am to 4pm.\n\n"
        "<b>Sources</b>\n"
        "• <i>Visiting the shop</i> › Opening hours\n"
        "• <i>Shipping</i> › Click and collect"
    )
    [out] = world.out()
    assert out.sent is True


def test_a_group_ask_command_is_answered_and_the_handoff_moves_to_a_private_chat() -> None:
    world = World(REFUSAL)

    post(world, body("telegram/group_command.json"))

    assert world.answerer.questions == ["do you sell gift cards?"]
    sent = world.platform.json(host="api.telegram.org")
    assert sent["chat_id"] == -1001234567890
    assert "private chat" in sent["text"]

    private = payload("telegram/private_text.json")
    private["update_id"] = 731450010
    private["message"]["from"]["id"] = 2222222
    private["message"]["chat"] = {"id": 2222222, "type": "private"}
    private["message"]["text"] = "it's sam.rider@example.co.uk"
    post(world, json.dumps(private).encode())

    assert world.leads() == ["sam.rider@example.co.uk"]
    assert world.platform.json(host="api.telegram.org")["text"].startswith("Thanks.")
    assert "sam.rider@example.co.uk" not in world.platform.everything()


def test_a_private_refusal_takes_the_address_in_a_reply() -> None:
    world = World(REFUSAL)
    post(world, body("telegram/private_text.json"))
    assert "reply with your email address" in world.platform.json(host="api.telegram.org")["text"]

    reply = payload("telegram/private_text.json")
    reply["update_id"] = 731450011
    reply["message"]["text"] = "no thanks"
    post(world, json.dumps(reply).encode())

    assert world.leads() == []
    assert world.platform.json(host="api.telegram.org")["text"].startswith("No problem.")
    [offer] = world.store.offers()
    assert offer.outcome == "declined"


@pytest.mark.parametrize(
    "name",
    ["telegram/group_chatter.json", "telegram/edited_message.json", "telegram/from_bot.json"],
)
def test_updates_that_arent_questions_are_acknowledged_and_ignored(name: str) -> None:
    world = World()
    response = post(world, body(name))
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert world.answerer.questions == []
    assert world.platform.requests == []


def test_start_gets_the_greeting_without_asking_the_answerer() -> None:
    world = World()
    start = payload("telegram/private_text.json")
    start["message"]["text"] = "/start"
    post(world, json.dumps(start).encode())
    assert world.answerer.questions == []
    assert world.platform.json(host="api.telegram.org")["text"].startswith("Hello!")


def test_html_in_an_answer_is_escaped() -> None:
    answer = Answer(
        text="Bikes ridden <50 km & <b>unused</b>",
        sources=(Source("Returns & refunds", "Bikes <new>"),),
        answerer="scripted",
    )
    world = World(answer)
    post(world, body("telegram/private_text.json"))
    text = world.platform.json(host="api.telegram.org")["text"]
    assert text.startswith("Bikes ridden &lt;50 km &amp; &lt;b&gt;unused&lt;/b&gt;")
    assert "<i>Returns &amp; refunds</i> › Bikes &lt;new&gt;" in text


def test_without_a_bot_token_nothing_is_sent() -> None:
    world = World(ANSWER, telegram_bot_token=None)
    post(world, body("telegram/private_text.json"))
    assert world.platform.requests == []
    [out] = world.out()
    assert (out.sent, out.send_error) == (False, "no Telegram bot token")


def test_a_failed_send_is_recorded_without_the_token() -> None:
    world = World(ANSWER)
    world.platform.responses[f"/bot{TELEGRAM_BOT_TOKEN}/sendMessage"] = httpx.Response(
        400, json={"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}
    )
    post(world, body("telegram/private_text.json"))
    [out] = world.out()
    assert out.send_error == "sendMessage: Bad Request: chat not found"
    assert TELEGRAM_BOT_TOKEN not in (out.send_error or "")


def test_commands_are_read_with_or_without_the_bot_name() -> None:
    assert telegram.command_of("/ask@QuillbrookBot when do you open") == (
        "/ask",
        "when do you open",
    )
    assert telegram.command_of("/ASK when") == ("/ask", "when")
    assert telegram.command_of("when do you open") == (None, "when do you open")
