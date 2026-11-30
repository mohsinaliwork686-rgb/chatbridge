"""Finding email addresses for a handoff, and taking them out of everything else."""

from __future__ import annotations

import pytest

from chatbridge.privacy import find_email, is_email, scrub


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("jo@example.com", "jo@example.com"),
        ("it's Jo.Smith+bikes@example.co.uk thanks", "Jo.Smith+bikes@example.co.uk"),
        ("email me at jo@example.com.", "jo@example.com"),
        ("(sam_rider@mail.example.org)", "sam_rider@mail.example.org"),
        ("no address here", None),
        ("jo@localhost", None),
        ("@example.com", None),
        ("jo@example.c", None),
    ],
)
def test_find_email(text: str, found: str | None) -> None:
    assert find_email(text) == found


def test_is_email_needs_the_whole_value() -> None:
    assert is_email(" jo@example.com ")
    assert not is_email("jo@example.com please")
    assert not is_email("x" * 250 + "@example.com")


def test_scrub_replaces_every_address() -> None:
    assert scrub("jo@example.com or sam@example.org?") == "[email] or [email]?"
    assert scrub("nothing to hide") == "nothing to hide"
