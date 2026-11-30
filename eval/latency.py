"""End-to-end latency per channel, over real HTTP on one machine.

Three local servers run in one process: chatbridge itself (under uvicorn, with a SQLite file, as
it runs in production), a stand-in for the platforms' APIs that records when each reply arrives,
and, for the grounded runs, a stand-in for grounded that replays its recorded streams with their
original timing. A client sends each channel the request its platform would send, signed the way
the platform signs it, and measures two things:

- **ack**: until chatbridge answers the platform's request. Slack and Discord want this within
  three seconds.
- **reply**: until the answer reaches the platform's API (``chat.postMessage``, the slash command's
  ``response_url``, ``sendMessage``, the Discord webhook edit), or for the widget, until its JSON
  answer arrives.

Every channel is asked grounded's 47 labelled questions in order, after 5 warm-up requests, one at
a time. With the built-in answerer (microseconds) the reply time is chatbridge's own overhead;
with the replayed grounded stream it is what a person would wait with grounded's extractive mode
behind it.

    python eval/latency.py                    # the built-in answerer and the replayed grounded
    python eval/latency.py --answerer builtin
    python eval/latency.py --live http://127.0.0.1:8000   # and a running grounded too

Results go to ``results/latency.json``.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import platform
import socket
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
import uvicorn
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from shared import load_questions, load_recordings, percentiles, recording_header, write_json

from chatbridge import __version__
from chatbridge.app import build_services, create_app
from chatbridge.config import Settings
from chatbridge.ratelimit import Rate
from chatbridge.store import Store

WARM_UP = 5
SLACK_SECRET = "latency-run-signing-secret"
TELEGRAM_SECRET = "latency-run-secret_token"
DISCORD_KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
DISCORD_PUBLIC = DISCORD_KEY.public_key().public_bytes_raw().hex()
CHANNELS = ("web", "slack-event", "slack-command", "telegram", "discord")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


class Arrivals:
    """When each reply reached the platform stand-in, by the key the request carried."""

    def __init__(self) -> None:
        self.waiting: dict[str, asyncio.Future[float]] = {}

    def expect(self, key: str) -> asyncio.Future[float]:
        future: asyncio.Future[float] = asyncio.get_running_loop().create_future()
        self.waiting[key] = future
        return future

    def arrived(self, key: str) -> None:
        future = self.waiting.pop(key, None)
        if future is not None and not future.done():
            future.set_result(time.perf_counter())


def platforms_app(arrivals: Arrivals) -> FastAPI:
    app = FastAPI()

    @app.post("/slack/api/chat.postMessage")
    async def post_message(request: Request) -> Response:
        arrivals.arrived("slack-event:" + (await request.json())["thread_ts"])
        return JSONResponse({"ok": True, "channel": "C1", "ts": "1.1"})

    @app.post("/slack/hooks/commands/{key}")
    async def response_url(key: str) -> Response:
        arrivals.arrived("slack-command:" + key)
        return Response("ok")

    @app.post("/telegram/bot{token}/sendMessage")
    async def send_message(token: str, request: Request) -> Response:
        payload = await request.json()
        arrivals.arrived(f"telegram:{payload['reply_parameters']['message_id']}")
        return JSONResponse({"ok": True, "result": {"message_id": 1}})

    @app.patch("/discord/webhooks/{application}/{token}/messages/@original")
    async def edit_original(application: str, token: str) -> Response:
        arrivals.arrived("discord:" + token)
        return JSONResponse({"id": "1"})

    return app


def grounded_replay_app() -> FastAPI:
    recordings = load_recordings()
    app = FastAPI()

    @app.post("/api/ask")
    async def ask(request: Request) -> Response:
        recording = recordings[(await request.json())["question"]]

        async def chunks() -> AsyncIterator[bytes]:
            started = time.perf_counter()
            for at_ms, text in recording.chunks:
                wait = at_ms / 1000 - (time.perf_counter() - started)
                if wait > 0:
                    await asyncio.sleep(wait)
                yield text.encode("utf-8")

        return StreamingResponse(chunks(), media_type="text/event-stream")

    return app


async def serve(app: FastAPI, port: int) -> uvicorn.Server:
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    server = uvicorn.Server(config)
    asyncio.get_running_loop().create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    return server


Sender = Callable[[httpx.AsyncClient, int, str], Awaitable[tuple[float, float]]]


def senders(base: str, stand_in: str, arrivals: Arrivals) -> dict[str, Sender]:
    async def web(client: httpx.AsyncClient, n: int, question: str) -> tuple[float, float]:
        started = time.perf_counter()
        response = await client.post(
            f"{base}/widget/ask", json={"session": f"latency-session-{n:05d}", "text": question}
        )
        response.raise_for_status()
        done = time.perf_counter()
        return done - started, done - started

    def slack_headers(body: bytes) -> dict[str, str]:
        stamp = str(int(time.time()))
        digest = hmac.new(SLACK_SECRET.encode(), f"v0:{stamp}:".encode() + body, hashlib.sha256)
        return {"X-Slack-Request-Timestamp": stamp, "X-Slack-Signature": "v0=" + digest.hexdigest()}

    async def slack_event(client: httpx.AsyncClient, n: int, question: str) -> tuple[float, float]:
        ts = f"1764417600.{n:06d}"
        body = json.dumps(
            {
                "type": "event_callback",
                "team_id": "T1",
                "event_id": f"Ev{n:08d}",
                "event": {
                    "type": "app_mention",
                    "user": f"U{n:06d}",
                    "text": f"<@U0BOT> {question}",
                    "ts": ts,
                    "channel": "C1",
                },
            }
        ).encode()
        arrival = arrivals.expect(f"slack-event:{ts}")
        started = time.perf_counter()
        response = await client.post(
            f"{base}/slack/events",
            content=body,
            headers={**slack_headers(body), "Content-Type": "application/json"},
        )
        response.raise_for_status()
        acked = time.perf_counter()
        return acked - started, await asyncio.wait_for(arrival, 30) - started

    async def slack_command(
        client: httpx.AsyncClient, n: int, question: str
    ) -> tuple[float, float]:
        key = f"c{n:06d}"
        body = urlencode(
            {
                "team_id": "T1",
                "channel_id": "C1",
                "user_id": f"U{n:06d}",
                "command": "/ask",
                "text": question,
                "response_url": f"{stand_in}/slack/hooks/commands/{key}",
            }
        ).encode()
        arrival = arrivals.expect(f"slack-command:{key}")
        started = time.perf_counter()
        response = await client.post(
            f"{base}/slack/commands",
            content=body,
            headers={**slack_headers(body), "Content-Type": "application/x-www-form-urlencoded"},
        )
        response.raise_for_status()
        acked = time.perf_counter()
        return acked - started, await asyncio.wait_for(arrival, 30) - started

    async def telegram(client: httpx.AsyncClient, n: int, question: str) -> tuple[float, float]:
        update = {
            "update_id": 900000 + n,
            "message": {
                "message_id": 10000 + n,
                "from": {"id": 5000 + n, "is_bot": False, "first_name": "Jo"},
                "chat": {"id": 5000 + n, "type": "private"},
                "date": int(time.time()),
                "text": question,
            },
        }
        arrival = arrivals.expect(f"telegram:{10000 + n}")
        started = time.perf_counter()
        response = await client.post(
            f"{base}/telegram/webhook",
            json=update,
            headers={"X-Telegram-Bot-Api-Secret-Token": TELEGRAM_SECRET},
        )
        response.raise_for_status()
        acked = time.perf_counter()
        return acked - started, await asyncio.wait_for(arrival, 30) - started

    async def discord(client: httpx.AsyncClient, n: int, question: str) -> tuple[float, float]:
        token = f"token-{n:06d}"
        body = json.dumps(
            {
                "type": 2,
                "id": f"{n:018d}",
                "application_id": "1310000000000000000",
                "token": token,
                "guild_id": "290926798626357999",
                "channel_id": "645027906669510667",
                "member": {"user": {"id": f"{n:017d}", "username": "Mason"}},
                "data": {
                    "type": 1,
                    "name": "ask",
                    "options": [{"type": 3, "name": "question", "value": question}],
                },
                "version": 1,
            }
        ).encode()
        stamp = str(int(time.time()))
        signature = DISCORD_KEY.sign(stamp.encode() + body).hex()
        arrival = arrivals.expect(f"discord:{token}")
        started = time.perf_counter()
        response = await client.post(
            f"{base}/discord/interactions",
            content=body,
            headers={
                "X-Signature-Ed25519": signature,
                "X-Signature-Timestamp": stamp,
                "Content-Type": "application/json",
            },
        )
        response.raise_for_status()
        acked = time.perf_counter()
        return acked - started, await asyncio.wait_for(arrival, 30) - started

    return {
        "web": web,
        "slack-event": slack_event,
        "slack-command": slack_command,
        "telegram": telegram,
        "discord": discord,
    }


async def measure(answerer: str, database: Path, live: str | None = None) -> dict[str, Any]:
    arrivals = Arrivals()
    stand_in_port, chatbridge_port, grounded_port = free_port(), free_port(), free_port()
    stand_in = f"http://127.0.0.1:{stand_in_port}"
    servers = [await serve(platforms_app(arrivals), stand_in_port)]
    if answerer == "grounded-replay":
        servers.append(await serve(grounded_replay_app(), grounded_port))
    unlimited = Rate(100_000, 1.0)
    settings = Settings(
        database=str(database),
        grounded_url=(
            live
            if answerer == "grounded-live"
            else f"http://127.0.0.1:{grounded_port}"
            if answerer == "grounded-replay"
            else None
        ),
        user_rate=unlimited,
        channel_rate=unlimited,
        slack_signing_secret=SLACK_SECRET,
        slack_bot_token="xoxb-latency-run",
        slack_api_url=f"{stand_in}/slack/api",
        slack_hooks_url=f"{stand_in}/slack/hooks/",
        telegram_secret_token=TELEGRAM_SECRET,
        telegram_bot_token="123456:latency-run",
        telegram_api_url=f"{stand_in}/telegram",
        discord_public_key=DISCORD_PUBLIC,
        discord_api_url=f"{stand_in}/discord",
    )
    services = build_services(settings, store=Store(database))
    servers.append(await serve(create_app(services), chatbridge_port))
    base = f"http://127.0.0.1:{chatbridge_port}"

    questions = [q.question for q in load_questions()]
    results: dict[str, Any] = {}
    n = 0
    async with httpx.AsyncClient(timeout=60) as client:
        for channel, send in senders(base, stand_in, arrivals).items():
            acks: list[float] = []
            replies: list[float] = []
            for index, question in enumerate(questions[:WARM_UP] + questions):
                n += 1
                ack, reply = await send(client, n, question)
                if index >= WARM_UP:
                    acks.append(ack * 1000)
                    replies.append(reply * 1000)
            results[channel] = {"ack_ms": percentiles(acks), "reply_ms": percentiles(replies)}
            print(
                f"  {answerer:16} {channel:14} ack p50 {results[channel]['ack_ms']['p50']:7.1f} ms"
                f"  reply p50 {results[channel]['reply_ms']['p50']:7.1f} ms"
                f"  p90 {results[channel]['reply_ms']['p90']:7.1f} ms"
            )
    for server in reversed(servers):
        server.should_exit = True
    await asyncio.sleep(0.3)
    await services.close()
    return results


async def run(answerers: list[str], live: str | None) -> dict[str, Any]:
    recorded = [r.total_ms for r in load_recordings().values()]
    out: dict[str, Any] = {
        "chatbridge": __version__,
        "python": sys.version.split()[0],
        "machine": f"{platform.system()} {platform.release()} {platform.machine()}",
        "questions_per_channel": len(load_questions()),
        "warm_up_per_channel": WARM_UP,
        "recording": recording_header(),
        # How long grounded itself took to stream each recorded answer: the floor for the
        # grounded-replay run, so its reply time minus this is chatbridge's share.
        "grounded_recorded_ms": percentiles(recorded),
        "live_grounded": live,
        "runs": {},
    }
    for answerer in answerers:
        with tempfile.TemporaryDirectory() as folder:
            out["runs"][answerer] = await measure(answerer, Path(folder) / "chatbridge.db", live)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--answerer", choices=("builtin", "grounded-replay", "both"), default="both"
    )
    parser.add_argument(
        "--live", metavar="URL", help="also measure against a running grounded at this URL"
    )
    args = parser.parse_args()
    answerers = ["builtin", "grounded-replay"] if args.answerer == "both" else [args.answerer]
    if args.live:
        answerers.append("grounded-live")
    result = asyncio.run(run(answerers, args.live))
    print(f"wrote {write_json('latency.json', result)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
