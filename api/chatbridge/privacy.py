"""Email addresses: found when someone leaves one for a handoff, and taken out everywhere else.

An address is stored in exactly one place, the leads table. It is removed from the text of every
logged message and from every question before the answerer sees it, so it never reaches grounded
(or Claude behind it), and no channel ever posts it.
"""

from __future__ import annotations

import re

# Deliberately loose: a person typing "it's jo.smith+bikes@example.co.uk thanks" should be
# understood. The domain needs a dot and a top-level part of two letters or more.
_EMAIL = re.compile(
    r"(?<![\w.+-])[\w.+-]+"  # the local part
    r"@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9-]+)*"  # the domain
    r"\.[A-Za-z]{2,}(?![\w-])"  # and its top-level part
)
MAX_EMAIL = 254
PLACEHOLDER = "[email]"


def find_email(text: str) -> str | None:
    """The first email address in the text, if there is one."""
    for match in _EMAIL.finditer(text):
        address = match.group().strip(".")
        if len(address) <= MAX_EMAIL:
            return address
    return None


def is_email(value: str) -> bool:
    value = value.strip()
    return len(value) <= MAX_EMAIL and _EMAIL.fullmatch(value) is not None


def scrub(text: str) -> str:
    """The text with every email address replaced by ``[email]``."""
    return _EMAIL.sub(PLACEHOLDER, text)
