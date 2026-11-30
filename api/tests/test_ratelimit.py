"""The token buckets: a burst, a refill, per person and per channel, told once."""

from __future__ import annotations

import pytest

from chatbridge.ratelimit import Limiter, Rate


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.mark.parametrize(
    ("text", "rate"),
    [
        ("6/minute", Rate(6, 60.0)),
        ("60 / hour", Rate(60, 3600.0)),
        ("10/30s", Rate(10, 30.0)),
        ("1/second", Rate(1, 1.0)),
        ("3/minutes", Rate(3, 60.0)),
    ],
)
def test_rates_parse(text: str, rate: Rate) -> None:
    assert Rate.parse(text) == rate


@pytest.mark.parametrize("text", ["6", "six/minute", "0/minute", "5/fortnight", ""])
def test_bad_rates_are_refused(text: str) -> None:
    with pytest.raises(ValueError):
        Rate.parse(text)


def test_a_burst_then_one_every_interval() -> None:
    clock = Clock()
    limiter = Limiter(Rate(3, 60.0), Rate(100, 60.0), clock=clock)
    assert [limiter.check("web", "a").allowed for _ in range(4)] == [True, True, True, False]
    clock.now += 19
    assert not limiter.check("web", "a").allowed
    clock.now += 1.5  # 20.5 s refill one token at 3 a minute
    assert limiter.check("web", "a").allowed


def test_retry_after_and_telling_once() -> None:
    clock = Clock()
    limiter = Limiter(Rate(1, 60.0), Rate(100, 60.0), clock=clock)
    assert limiter.check("slack", "u").allowed
    first = limiter.check("slack", "u")
    second = limiter.check("slack", "u")
    assert (first.allowed, first.notify, first.retry_after) == (False, True, 60)
    assert (second.allowed, second.notify) == (False, False)
    clock.now += 60
    assert limiter.check("slack", "u").allowed
    clock.now += 1
    assert limiter.check("slack", "u").notify  # a new episode is told again


def test_people_are_limited_separately_and_the_channel_caps_them_all() -> None:
    clock = Clock()
    limiter = Limiter(Rate(2, 60.0), Rate(3, 60.0), clock=clock)
    assert [limiter.check("telegram", user).allowed for user in "abcd"] == [True, True, True, False]
    assert limiter.check("discord", "a").allowed  # another channel has its own bucket


def test_a_refused_message_takes_no_token_from_the_other_bucket() -> None:
    clock = Clock()
    limiter = Limiter(Rate(1, 60.0), Rate(2, 60.0), clock=clock)
    assert limiter.check("web", "a").allowed
    assert not limiter.check("web", "a").allowed  # a's bucket is empty: the channel keeps its token
    assert limiter.check("web", "b").allowed


def test_a_channel_of_its_own() -> None:
    limiter = Limiter(Rate(100, 60.0), Rate(100, 60.0), channels={"web": Rate(1, 60.0)})
    assert limiter.check("web", "a").allowed
    assert not limiter.check("web", "b").allowed
    assert limiter.channel_rate("slack") == Rate(100, 60.0)
