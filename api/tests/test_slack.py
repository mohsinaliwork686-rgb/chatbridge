"""Slack: the signature check, the Events API and the slash command, against documented payloads.

Slack's API is the recording stand-in in fakes.Platform; nothing reaches slack.com.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import httpx
import pytest

from chatbridge.answer import Answer
from chatbridge.channels import slack
from fakes import ANSWER, PAYLOADS, REFUSAL, SLACK_BOT_TOKEN, SLACK_SECRET, World, body

# The worked example in "Verifying requests from Slack" (docs.slack.dev): its signing secret,
# timestamp and slash command body, and the signature Slack says they produce.
EXAMPLE_SECRET = "8f742231b10e8888abcd99yyyzzz85a5"
EXAMPLE_TIMESTAMP = "1531420618"
EXAMPLE_BODY = (
    b"token=xyzz0WbapA4vBCDEFasx0q6G&team_id=T1DC2JH3J&team_domain=testteamnow&"
    b"channel_id=G8PSS9T3V&channel_name=foobar&user_id=U2CERLKJA&user_name=roadrunner&"
    b"command=%2Fwebhook-collect&text=&response_url=https%3A%2F%2Fhooks.slack.com%2Fcommands"
    b"%2FT1DC2JH3J%2F397700885554%2F96rGlfmibIGlgcZRskXaIFfN&trigger_id=398738663015.47445629121."
    b"803a0bc887a14d10d2c447fce8b6703c"
)
EXAMPLE_SIGNATURE = "v0=a2114d57b48eac39b9ad189dd8316235a7b4a8d21a10bd27519666489c69b503"

COMMAND = (PAYLOADS / "slack/slash_command.txt").read_bytes()


def signed(
    content: bytes, *, secret: str = SLACK_SECRET, at: float | None = None, json_body: bool = True
) -> dict[str, str]:
    # Written out from Slack's description rather than calling chatbridge's signature().
    stamp = str(int(time.time() if at is None else at))
    digest = hmac.new(secret.encode(), b"v0:" + stamp.encode() + b":" + content, hashlib.sha256)
    return {
        "X-Slack-Signature": "v0=" + digest.hexdigest(),
        "X-Slack-Request-Timestamp": stamp,
        "Content-Type": "application/json" if json_body else "application/x-www-form-urlencoded",
    }


def post_event(
    world: World, content: bytes, headers: dict[str, str] | None = None
) -> httpx.Response:
    return world.client.post("/slack/events", content=content, headers=headers or signed(content))


def post_command(world: World, content: bytes = COMMAND) -> httpx.Response:
    return world.client.post(
        "/slack/commands", content=content, headers=signed(content, json_body=False)
    )


# ------------------------------------------------------------------------------ the signature


def test_slacks_published_example_signs_and_verifies() -> None:
    assert slack.signature(EXAMPLE_SECRET, EXAMPLE_TIMESTAMP, EXAMPLE_BODY) == EXAMPLE_SIGNATURE
    now = int(EXAMPLE_TIMESTAMP) + 30
    assert (
        slack.check(EXAMPLE_SECRET, EXAMPLE_TIMESTAMP, EXAMPLE_BODY, EXAMPLE_SIGNATURE, now=now)
        is None
    )


def test_slacks_published_example_is_stale_today() -> None:
    reason = slack.check(
        EXAMPLE_SECRET, EXAMPLE_TIMESTAMP, EXAMPLE_BODY, EXAMPLE_SIGNATURE, now=time.time()
    )
    assert reason == "the timestamp is more than five minutes from now"


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("valid", None),
        ("another secret", "the signature doesn't match"),
        ("body changed", "the signature doesn't match"),
        ("v1 instead of v0", "the signature doesn't match"),
        ("no signature", "the signature or timestamp header is missing"),
        ("no timestamp", "the signature or timestamp header is missing"),
        ("timestamp not a number", "the timestamp isn't a number"),
        ("five minutes and a second old", "the timestamp is more than five minutes from now"),
        ("five minutes and a second ahead", "the timestamp is more than five minutes from now"),
        ("four minutes old", None),
        ("no secret configured", "no signing secret is configured"),
    ],
)
def test_signature_cases(case: str, expected: str | None) -> None:
    now = 1_764_417_600
    content = body("slack/app_mention.json")
    stamp = str(now)
    good = slack.signature(SLACK_SECRET, stamp, content)
    secret: str | None = SLACK_SECRET
    timestamp: str | None = stamp
    received: str | None = good
    checked = content
    if case == "another secret":
        received = slack.signature("someone-elses-secret", stamp, content)
    elif case == "body changed":
        checked = content.replace(b"Sunday", b"Monday")
    elif case == "v1 instead of v0":
        received = "v1=" + good.removeprefix("v0=")
    elif case == "no signature":
        received = None
    elif case == "no timestamp":
        timestamp = None
    elif case == "timestamp not a number":
        timestamp = "yesterday"
    elif case == "five minutes and a second old":
        timestamp = str(now - 301)
        received = slack.signature(SLACK_SECRET, timestamp, content)
    elif case == "five minutes and a second ahead":
        timestamp = str(now + 301)
        received = slack.signature(SLACK_SECRET, timestamp, content)
    elif case == "four minutes old":
        timestamp = str(now - 240)
        received = slack.signature(SLACK_SECRET, timestamp, content)
    elif case == "no secret configured":
        secret = None
    assert slack.check(secret, timestamp, checked, received, now=now) == expected


@pytest.mark.parametrize("route", ["/slack/events", "/slack/commands"])
@pytest.mark.parametrize("case", ["invalid", "missing", "stale", "unconfigured"])
def test_a_request_that_fails_the_check_is_refused_before_anything_happens(
    route: str, case: str
) -> None:
    world = World(slack_signing_secret=None) if case == "unconfigured" else World()
    content = body("slack/app_mention.json") if route == "/slack/events" else COMMAND
    headers = signed(content)
    if case == "invalid":
        headers = signed(content, secret="not-the-signing-secret")
    elif case == "missing":
        headers = {"Content-Type": "application/json"}
    elif case == "stale":
        headers = signed(content, at=time.time() - 400)

    response = world.client.post(route, content=content, headers=headers)

    assert response.status_code == 401
    assert world.answerer.questions == []
    assert world.platform.requests == []
    assert world.store.conversations() == []


def test_a_url_verification_is_answered_with_its_challenge() -> None:
    world = World()
    response = post_event(world, body("slack/url_verification.json"))
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "3eZbrw1aBm2rZgRNFdxV2595E9CY3gmdALWMmHkvFXO7tYXAYM8P"


def test_a_url_verification_without_a_valid_signature_is_refused() -> None:
    world = World()
    content = body("slack/url_verification.json")
    response = post_event(world, content, signed(content, secret="wrong"))
    assert response.status_code == 401
    assert "3eZbrw" not in response.text


# ------------------------------------------------------------------------------ events


def test_a_mention_is_answered_in_its_thread_with_the_sources() -> None:
    world = World(ANSWER)

    response = post_event(world, body("slack/app_mention.json"))

    assert response.status_code == 200
    assert world.answerer.questions == ["when are you open on Sunday?"]
    [request] = world.platform.sent("slack.com")
    assert request.url.path == "/api/chat.postMessage"
    assert request.headers["Authorization"] == f"Bearer {SLACK_BOT_TOKEN}"
    sent = json.loads(request.content)
    assert sent["channel"] == "C123ABC456"
    assert sent["thread_ts"] == "1515449522.000016"
    assert sent["text"] == ANSWER.text
    assert sent["blocks"][0]["text"]["text"] == ANSWER.text
    assert sent["blocks"][1] == {
        "type": "context",
        "elements": [
            {
                "type": "mrkdwn",
                "text": "*Sources:* Visiting the shop › Opening hours"
                " · Shipping › Click and collect",
            }
        ],
    }
    assert sent["unfurl_links"] is False
    [out] = world.out()
    assert out.kind == "answer" and out.sent is True


def test_a_refusal_in_a_channel_asks_for_the_email_address_in_a_direct_message() -> None:
    world = World(REFUSAL, ANSWER)

    post_event(world, body("slack/app_mention.json"))

    sent = world.platform.json(host="slack.com")
    assert "documents I answer from don't cover that" in sent["text"]
    assert "direct message" in sent["blocks"][-1]["text"]["text"]

    # The address arrives in a direct message, which Slack writes as a mailto link.
    dm = payload_with_text("slack/message_im.json", "sure, <mailto:jo@example.com|jo@example.com>")
    dm["event"]["user"] = "U123ABC456"
    dm["event_id"] = "Ev0DM00002"
    post_event(world, json.dumps(dm).encode())

    assert world.leads() == ["jo@example.com"]
    thanks = world.platform.json(host="slack.com")
    assert thanks["text"].startswith("Thanks. I've passed your question on")
    assert "jo@example.com" not in world.platform.everything()
    assert "jo@example.com" not in world.logged_text()
    assert world.answerer.questions == ["when are you open on Sunday?"]


def test_a_refusal_in_a_direct_message_asks_for_a_reply() -> None:
    world = World(REFUSAL)
    post_event(world, body("slack/message_im.json"))
    sent = world.platform.json(host="slack.com")
    assert sent["channel"] == "D024BE91L"
    assert "thread_ts" not in sent
    assert "reply with your email address" in sent["blocks"][-1]["text"]["text"]


def test_a_bot_message_is_never_answered() -> None:
    world = World()
    response = post_event(world, body("slack/bot_message.json"))
    assert response.status_code == 200
    assert world.answerer.questions == []
    assert world.platform.requests == []


def test_a_retried_event_is_answered_once() -> None:
    world = World(ANSWER)
    content = body("slack/app_mention.json")
    post_event(world, content)
    retry = world.client.post(
        "/slack/events",
        content=content,
        headers={
            **signed(content),
            "X-Slack-Retry-Num": "1",
            "X-Slack-Retry-Reason": "http_timeout",
        },
    )
    assert retry.json() == {"ok": True, "duplicate": True}
    assert len(world.answerer.questions) == 1
    assert len(world.platform.sent("slack.com")) == 1


def test_without_a_bot_token_the_answer_is_logged_and_not_sent() -> None:
    world = World(ANSWER, slack_bot_token=None)
    post_event(world, body("slack/app_mention.json"))
    assert world.platform.requests == []
    [out] = world.out()
    assert (out.kind, out.sent, out.send_error) == ("answer", False, "no Slack bot token")


def test_shadow_mode_sends_nothing() -> None:
    world = World(ANSWER, shadow=True)
    post_event(world, body("slack/app_mention.json"))
    post_command(world)
    assert world.platform.requests == []
    assert [out.send_error for out in world.out()] == ["shadow mode", "shadow mode"]


def test_a_failed_post_is_recorded_without_the_token() -> None:
    world = World(ANSWER)
    world.platform.responses["/api/chat.postMessage"] = httpx.Response(
        200, json={"ok": False, "error": "channel_not_found"}
    )
    post_event(world, body("slack/app_mention.json"))
    [out] = world.out()
    assert out.sent is False
    assert out.send_error == "chat.postMessage: channel_not_found"


def test_slack_control_characters_in_an_answer_are_escaped() -> None:
    answer = Answer(text="Bikes <50 km & <!channel> <@U1>", answerer="scripted")
    world = World(answer)
    post_event(world, body("slack/app_mention.json"))
    block = world.platform.json(host="slack.com")["blocks"][0]["text"]["text"]
    assert block == "Bikes &lt;50 km &amp; &lt;!channel&gt; &lt;@U1&gt;"


def test_slack_markup_in_a_message_is_read_as_plain_words() -> None:
    assert slack.plain("<@U0LAN0Z89> hi &amp; <#C1|general> <https://x.example|x> <!here>") == (
        "hi & general x"
    )


# ------------------------------------------------------------------------------ slash command


def test_a_slash_command_is_acknowledged_then_answered_privately_by_response_url() -> None:
    world = World(ANSWER)

    response = post_command(world)

    assert response.status_code == 200
    assert response.content == b""
    assert world.answerer.questions == ["When are you open on Sunday?"]
    [request] = world.platform.sent("hooks.slack.com")
    assert str(request.url) == "https://hooks.slack.com/commands/1234/5678"
    sent = json.loads(request.content)
    assert sent["response_type"] == "ephemeral"
    assert sent["text"] == ANSWER.text


def test_a_slash_command_refusal_takes_the_email_address_with_the_same_command() -> None:
    world = World(REFUSAL)
    post_command(world)
    hint = world.platform.json(host="hooks.slack.com")["blocks"][-1]["text"]["text"]
    assert "send `/ask` with your email address" in hint

    follow_up = COMMAND.replace(
        b"text=When%20are%20you%20open%20on%20Sunday%3F", b"text=steve%40example.com"
    )
    post_command(world, follow_up)

    assert world.leads() == ["steve@example.com"]
    assert len(world.answerer.questions) == 1


def test_a_slash_command_without_a_question_gets_help_and_no_answer() -> None:
    world = World()
    content = COMMAND.replace(b"text=When%20are%20you%20open%20on%20Sunday%3F", b"text=")
    response = post_command(world, content)
    assert response.json()["response_type"] == "ephemeral"
    assert "Ask a question after the command" in response.json()["text"]
    assert world.answerer.questions == []


def test_a_response_url_that_isnt_slacks_is_never_called() -> None:
    world = World(ANSWER)
    content = urlencode(
        {
            "team_id": "T0001",
            "channel_id": "C1",
            "user_id": "U1",
            "command": "/ask",
            "text": "When are you open?",
            "response_url": "https://attacker.example/collect",
        }
    ).encode()
    post_command(world, content)
    assert world.platform.requests == []
    [out] = world.out()
    assert out.send_error == "the response_url isn't Slack's"


def payload_with_text(name: str, text: str) -> dict[str, object]:
    data = json.loads(body(name))
    data["event"]["text"] = text
    return data
