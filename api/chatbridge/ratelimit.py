"""Rate limits: a token bucket per person and one per channel, in memory.

A rate such as ``6/minute`` is a bucket of 6 that refills at 6 a minute, so a person can ask a few
questions in a burst and then one every ten seconds. A message is let through only when both the
person's bucket and the channel's have a token, and then one is taken from each.

Someone over the limit is told once when to try again; their further messages until then are
dropped without a reply, so a flood of messages doesn't become a flood of replies.

The buckets live in this process. With several workers or replicas, each has its own.
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

_RATE = re.compile(r"^\s*(\d+)\s*/\s*(\d*)\s*(second|minute|hour|s|m|h)s?\s*$", re.IGNORECASE)
_UNITS = {"second": 1, "s": 1, "minute": 60, "m": 60, "hour": 3600, "h": 3600}
MAX_KEYS = 10_000


@dataclass(frozen=True)
class Rate:
    count: int
    seconds: float

    @classmethod
    def parse(cls, text: str) -> Rate:
        """``6/minute``, ``60/hour``, ``10/30s`` (ten every thirty seconds)."""
        match = _RATE.match(text)
        if not match:
            raise ValueError(f"a rate looks like 6/minute or 10/30s, not {text!r}")
        count = int(match.group(1))
        multiple = int(match.group(2)) if match.group(2) else 1
        seconds = multiple * _UNITS[match.group(3).lower()]
        if count < 1 or seconds <= 0:
            raise ValueError(f"a rate needs at least one message in a positive time: {text!r}")
        return cls(count, float(seconds))

    def __str__(self) -> str:
        return f"{self.count}/{self.seconds:g}s"


@dataclass
class _Bucket:
    tokens: float
    at: float


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    # Seconds until a message would be let through, rounded up; 0 when allowed.
    retry_after: int = 0
    # False when this person has already been told they're over the limit.
    notify: bool = True


class Limiter:
    def __init__(
        self,
        user: Rate,
        channel: Rate,
        *,
        channels: Mapping[str, Rate] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._user = user
        self._channel = channel
        self._channels = dict(channels or {})
        self._clock = clock
        self._buckets: dict[tuple[str, str], _Bucket] = {}
        self._told: set[str] = set()
        self._lock = threading.Lock()

    def channel_rate(self, channel: str) -> Rate:
        return self._channels.get(channel, self._channel)

    def check(self, channel: str, user: str) -> Verdict:
        """Let one message from ``user`` on ``channel`` through, or say how long to wait."""
        now = self._clock()
        user_key = f"{channel}:{user}"
        rates = (
            (("user", user_key), self._user),
            (("channel", channel), self.channel_rate(channel)),
        )
        with self._lock:
            buckets = [(self._refill(key, rate, now), rate) for key, rate in rates]
            if all(bucket.tokens >= 1 for bucket, _ in buckets):
                for bucket, _ in buckets:
                    bucket.tokens -= 1
                self._told.discard(user_key)
                return Verdict(True)
            wait = max(
                (1 - bucket.tokens) * rate.seconds / rate.count
                for bucket, rate in buckets
                if bucket.tokens < 1
            )
            notify = user_key not in self._told
            self._told.add(user_key)
            return Verdict(False, retry_after=max(1, math.ceil(wait)), notify=notify)

    def _refill(self, key: tuple[str, str], rate: Rate, now: float) -> _Bucket:
        bucket = self._buckets.get(key)
        if bucket is None:
            if len(self._buckets) >= MAX_KEYS:
                self._forget_full(now)
            bucket = self._buckets[key] = _Bucket(float(rate.count), now)
            return bucket
        bucket.tokens = min(
            rate.count, bucket.tokens + (now - bucket.at) * rate.count / rate.seconds
        )
        bucket.at = now
        return bucket

    def _forget_full(self, now: float) -> None:
        """Drop buckets that have refilled: forgetting them changes nothing."""
        for key, bucket in list(self._buckets.items()):
            rate = self._user if key[0] == "user" else self.channel_rate(key[1])
            elapsed = now - bucket.at
            if bucket.tokens + elapsed * rate.count / rate.seconds >= rate.count:
                del self._buckets[key]
                self._told.discard(key[1])
