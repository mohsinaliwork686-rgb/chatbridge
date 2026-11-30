from __future__ import annotations

import os
import socket
from pathlib import Path
from typing import Any

import pytest

EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
LOCAL = ("127.0.0.1", "::1", "localhost")


@pytest.fixture
def eval_dir() -> Path:
    return EVAL_DIR


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def no_real_services(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reads the developer's settings, and no test can reach a real platform.

    Every platform API address points at a closed local port, and opening a connection to any
    host that isn't this machine fails the test. The platforms' outgoing calls in the tests go to
    recording stand-ins (``fakes.Platform``) through httpx's mock transport, which opens nothing.
    """
    for name in list(os.environ):
        if name.startswith("CHATBRIDGE_") or name == "GROUNDED_URL":
            monkeypatch.delenv(name)
    for name in ("SLACK_API_URL", "TELEGRAM_API_URL", "DISCORD_API_URL"):
        monkeypatch.setenv(f"CHATBRIDGE_{name}", "http://127.0.0.1:9")

    real_connect = socket.socket.connect

    def local_only(self: socket.socket, address: Any) -> None:
        host = address[0] if isinstance(address, tuple) else address
        if isinstance(host, str) and host not in LOCAL and not host.startswith("/"):
            raise RuntimeError(f"a test tried to connect to {host}")
        real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
