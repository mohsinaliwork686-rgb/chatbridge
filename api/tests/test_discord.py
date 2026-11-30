"""Discord: the Ed25519 check, PING, /ask and /handoff, against documented interaction shapes.

Discord publishes no signed example, so requests are signed with a key made for the tests, and the
Ed25519 primitive with chatbridge's hex handling is checked against RFC 8032's test vectors.
Discord's API is the recording stand-in in fakes.Platform; nothing reaches discord.com.
"""

from __future__ import annotations

import json
import time

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from chatbridge.answer import Answer
from chatbridge.channels import discord
from fakes import ANSWER, DISCORD_KEY, DISCORD_PUBLIC_KEY, REFUSAL, World, body, payload

# RFC 8032, section 7.1: TEST 1, 2 and 3 (public key, message, signature), all hex.
RFC_8032 = [
    (
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e3970"
        "1cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613"
        "d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
    (
        "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        "af82",
        "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760"
        "984dc6594a7c15e9716ed28dc027beceea1ec40a",
    ),
]


def signed(
    content: bytes, *, key: Ed25519PrivateKey = DISCORD_KEY, at: float | None = None
) -> dict[str, str]:
    stamp = str(int(time.time() if at is None else at))
    return {
        "X-Signature-Ed25519": key.sign(stamp.encode() + content).hex(),
        "X-Signature-Timestamp": stamp,
        "Content-Type": "application/json",
    }


def post(world: World, content: bytes, headers: dict[str, str] | None = None) -> httpx.Response:
    return world.client.post(
        "/discord/interactions", content=content, headers=headers or signed(content)
    )


# ------------------------------------------------------------------------------ the signature


@pytest.mark.parametrize(("key", "message", "signature"), RFC_8032)
def test_ed25519_matches_rfc_8032(key: str, message: str, signature: str) -> None:
    discord.public_key(key).verify(bytes.fromhex(signature), bytes.fromhex(message))


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("valid", None),
        ("another key", "the signature doesn't match"),
        ("body changed", "the signature doesn't match"),
        ("timestamp changed", "the signature doesn't match"),
        ("no signature", "the signature or timestamp header is missing"),
        ("no timestamp", "the signature or timestamp header is missing"),
        ("signature not hex", "the signature isn't hex"),
        ("signature too short", "the signature doesn't match"),
        ("timestamp not a number", "the timestamp isn't a number"),
        ("five minutes and a second old", "the timestamp is more than five minutes from now"),
        ("five minutes and a second ahead", "the timestamp is more than five minutes from now"),
        ("no public key configured", "no public key is configured"),
    ],
)
def test_signature_cases(case: str, expected: str | None) -> None:
    now = 1_764_417_600
    content = body("discord/ask_guild.json")
    stamp = str(now)
    key = discord.public_key(DISCORD_PUBLIC_KEY)
    signature: str | None = DISCORD_KEY.sign(stamp.encode() + content).hex()
    timestamp: str | None = stamp
    checked = content
    configured: Ed25519PublicKey | None = key
    if case == "another key":
        other = Ed25519PrivateKey.from_private_bytes(bytes(range(1, 33)))
        signature = other.sign(stamp.encode() + content).hex()
    elif case == "body changed":
        checked = content.replace(b"Sunday", b"Monday")
    elif case == "timestamp changed":
        timestamp = str(now + 1)
    elif case == "no signature":
        signature = None
    elif case == "no timestamp":
        timestamp = None
    elif case == "signature not hex":
        signature = "not-hex-at-all"
    elif case == "signature too short":
        assert signature is not None
        signature = signature[:64]
    elif case == "timestamp not a number":
        timestamp = "soon"
    elif case in ("five minutes and a second old", "five minutes and a second ahead"):
        timestamp = str(now - 301 if case.endswith("old") else now + 301)
        signature = DISCORD_KEY.sign(timestamp.encode() + content).hex()
    elif case == "no public key configured":
        configured = None
    assert discord.check(configured, timestamp, checked, signature, now=now) == expected


@pytest.mark.parametrize("case", ["invalid", "missing", "stale", "unconfigured"])
def test_a_request_that_fails_the_check_is_refused_with_401(case: str) -> None:
    world = World(discord_public_key=None) if case == "unconfigured" else World()
    content = body("discord/ask_guild.json")
    headers = signed(content)
    if case == "invalid":
        headers = signed(content, key=Ed25519PrivateKey.generate())
    elif case == "missing":
        headers = {"Content-Type": "application/json"}
    elif case == "stale":
        headers = signed(content, at=time.time() - 400)

    response = post(world, content, headers)

    assert response.status_code == 401
    assert world.answerer.questions == []
    assert world.platform.requests == []
    assert world.store.conversations() == []


def test_a_signed_ping_gets_a_pong_and_an_unsigned_one_doesnt() -> None:
    world = World()
    content = body("discord/ping.json")
    assert post(world, content).json() == {"type": 1}
    unsigned = post(world, content, signed(content, key=Ed25519PrivateKey.generate()))
    assert unsigned.status_code == 401


# ------------------------------------------------------------------------------ /ask, /handoff


def test_ask_is_deferred_then_the_answer_replaces_it() -> None:
    world = World(ANSWER)

    response = post(world, body("discord/ask_guild.json"))

    assert response.json() == {"type": 5}
    assert world.answerer.questions == ["When are you open on Sunday?"]
    [request] = world.platform.sent("discord.com")
    assert request.method == "PATCH"
    assert request.url.path == (
        "/api/v10/webhooks/1310000000000000000/A_UNIQUE_TOKEN/messages/@original"
    )
    assert "Authorization" not in request.headers
    sent = json.loads(request.content)
    assert sent["content"] == ANSWER.text
    assert sent["allowed_mentions"] == {"parse": []}
    assert sent["embeds"] == [
        {
            "title": "Sources",
            "description": (
                "• **Visiting the shop** › Opening hours\n• **Shipping** › Click and collect"
            ),
            "color": discord.EMBED_COLOUR,
        }
    ]


def test_a_refusal_points_to_handoff_which_is_private() -> None:
    world = World(REFUSAL)
    post(world, body("discord/ask_guild.json"))
    assert "use `/handoff` with your email address" in world.platform.json()["content"]

    response = post(world, body("discord/handoff_guild.json"))

    assert response.json()["type"] == 4
    assert response.json()["data"]["flags"] == 64
    assert response.json()["data"]["content"].startswith("Thanks. I've passed your question on")
    assert world.leads() == ["mason@example.com"]
    assert "mason@example.com" not in world.platform.everything()
    assert "mason@example.com" not in world.logged_text()


def test_handoff_with_nothing_to_pass_on_says_so() -> None:
    world = World()
    response = post(world, body("discord/handoff_guild.json"))
    assert response.json()["data"]["content"].startswith("There's no question waiting")
    assert response.json()["data"]["flags"] == 64
    assert world.leads() == []


def test_handoff_with_something_that_isnt_an_email_address() -> None:
    world = World(REFUSAL)
    post(world, body("discord/ask_guild.json"))
    bad = payload("discord/handoff_guild.json")
    bad["id"] = "786008729715212341"
    bad["data"]["options"][0]["value"] = "mason at example"
    response = post(world, json.dumps(bad).encode())
    assert response.json()["data"]["content"].startswith("That doesn't look like an email")
    assert world.leads() == []


def test_a_direct_message_interaction_uses_the_user_not_the_member() -> None:
    world = World(ANSWER)
    post(world, body("discord/ask_dm.json"))
    [conversation] = world.store.conversations()
    assert conversation.external_id == "dm:80351110224678912"
    assert world.store.messages(conversation.id)[0].user_id == "80351110224678912"


def test_mentions_in_an_answer_never_ping_and_markdown_is_escaped() -> None:
    world = World(Answer(text="Ask @everyone *now* or <@80351110224678912>", answerer="scripted"))
    post(world, body("discord/ask_guild.json"))
    sent = world.platform.json()
    assert sent["allowed_mentions"] == {"parse": []}
    assert sent["content"] == r"Ask @everyone \*now\* or <@80351110224678912>"


def test_a_replayed_interaction_is_answered_once() -> None:
    world = World(ANSWER)
    content = body("discord/ask_guild.json")
    post(world, content)
    again = post(world, content)
    assert again.status_code == 409
    assert len(world.answerer.questions) == 1


def test_shadow_mode_answers_privately_that_nothing_was_sent() -> None:
    world = World(ANSWER, shadow=True)
    response = post(world, body("discord/ask_guild.json"))
    assert response.json()["data"]["flags"] == 64
    assert "shadow mode" in response.json()["data"]["content"]
    assert world.platform.requests == []
    [out] = world.out()
    assert (out.kind, out.sent) == ("answer", False)


def test_an_unknown_command_gets_a_private_note() -> None:
    world = World()
    other = payload("discord/ask_guild.json")
    other["data"]["name"] = "weather"
    response = post(world, json.dumps(other).encode())
    assert response.json()["data"]["flags"] == 64
    assert world.answerer.questions == []
