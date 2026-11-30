"""The website widget's endpoints, its script, and who may embed it."""

from __future__ import annotations

from chatbridge.ratelimit import Rate
from fakes import ANSWER, REFUSAL, World

SESSION = "b7c1f0e2-5d0a-4a57-9e7e-3f1a2b9c8d70"


def ask(world: World, text: str, session: str = SESSION, **headers: str) -> dict[str, object]:
    response = world.client.post(
        "/widget/ask", json={"session": session, "text": text}, headers=headers
    )
    data: dict[str, object] = response.json()
    data["status"] = response.status_code
    return data


def test_the_script_is_served_as_javascript() -> None:
    response = World().client.get("/widget.js")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/javascript; charset=utf-8"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "attachShadow" in response.text


def test_an_answer_comes_back_with_its_sources() -> None:
    world = World(ANSWER)
    data = ask(world, "When are you open on Sunday?")
    assert data["status"] == 200
    assert data["kind"] == "answer"
    assert data["text"] == ANSWER.text
    assert data["sources"] == [
        {
            "title": "Visiting the shop",
            "section": "Opening hours",
            "snippet": "Sunday, 10am to 4pm.",
        },
        {
            "title": "Shipping",
            "section": "Click and collect",
            "snippet": "We hold orders for 14 days.",
        },
    ]
    assert data["offer"] is False
    [out] = world.out()
    assert out.sent is True


def test_a_refusal_offers_a_handoff_and_the_form_saves_the_lead() -> None:
    world = World(REFUSAL)
    data = ask(world, "Do you sell gift cards?")
    assert (data["kind"], data["offer"]) == ("refused", True)

    response = world.client.post(
        "/widget/handoff", json={"session": SESSION, "email": " jo@example.com "}
    )

    assert response.json()["kind"] == "lead"
    [lead] = world.store.leads()
    assert (lead.email, lead.question, lead.channel) == (
        "jo@example.com",
        "Do you sell gift cards?",
        "web",
    )
    assert "jo@example.com" not in world.logged_text()


def test_no_thanks_closes_the_offer() -> None:
    world = World(REFUSAL)
    ask(world, "Do you sell gift cards?")
    response = world.client.post("/widget/handoff", json={"session": SESSION, "decline": True})
    assert response.json()["kind"] == "declined"
    assert world.store.offers()[0].outcome == "declined"


def test_another_session_cant_use_someone_elses_offer() -> None:
    world = World(REFUSAL)
    ask(world, "Do you sell gift cards?")
    response = world.client.post(
        "/widget/handoff", json={"session": "another-session-1234", "email": "x@example.com"}
    )
    assert response.json()["kind"] == "no_offer"
    assert world.leads() == []


def test_a_session_id_that_isnt_one_is_refused() -> None:
    world = World()
    assert ask(world, "hello", session="not a session!")["status"] == 422
    assert ask(world, "hello", session="short")["status"] == 422
    assert world.answerer.questions == []


def test_over_the_limit_the_widget_gets_429_with_retry_after() -> None:
    world = World(ANSWER, user_rate=Rate(2, 60.0))
    assert ask(world, "one?")["status"] == 200
    assert ask(world, "two?")["status"] == 200
    response = world.client.post("/widget/ask", json={"session": SESSION, "text": "three?"})
    assert response.status_code == 429
    assert response.json()["kind"] == "limited"
    assert int(response.headers["retry-after"]) > 0
    assert len(world.answerer.questions) == 2


def test_the_limit_counts_the_client_not_the_session() -> None:
    world = World(ANSWER, user_rate=Rate(1, 60.0))
    assert ask(world, "one?", session="session-aaaaaaaa")["status"] == 200
    assert ask(world, "two?", session="session-bbbbbbbb")["status"] == 429


def test_cross_origin_use_only_from_the_configured_origins() -> None:
    world = World(widget_origins=("https://shop.example",))
    allowed = world.client.options(
        "/widget/ask",
        headers={
            "Origin": "https://shop.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert allowed.headers["access-control-allow-origin"] == "https://shop.example"
    other = world.client.post(
        "/widget/ask",
        json={"session": SESSION, "text": "hi"},
        headers={"Origin": "https://elsewhere.example"},
    )
    assert "access-control-allow-origin" not in other.headers


def test_without_configured_origins_no_cross_origin_header_is_sent() -> None:
    world = World()
    response = world.client.post(
        "/widget/ask",
        json={"session": SESSION, "text": "hi"},
        headers={"Origin": "https://shop.example"},
    )
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
