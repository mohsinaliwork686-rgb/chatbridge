"""The built-in FAQ answerer: it answers what its entries anticipate and refuses the rest."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chatbridge.builtin import REFUSAL, BuiltinAnswerer, load_entries, words

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("question", "section"),
    [
        ("How long do I have to return something?", "Returning something you bought"),
        ("Can I return a bike I've ridden 30 km?", "Bikes"),
        ("When are you open on Sunday?", "Opening hours"),
        ("How much is next-day delivery?", "Delivery options and costs"),
        ("Do you deliver to Ireland?", "Where we deliver"),
        ("How much does a puncture repair cost?", "Services and prices"),
        ("How long are e-bike batteries covered?", "E-bike batteries, page 1"),
    ],
)
async def test_questions_its_entries_cover_are_answered_with_their_source(
    question: str, section: str
) -> None:
    answer = await BuiltinAnswerer().ask(question)
    assert not answer.refused
    assert [s.section for s in answer.sources] == [section]


@pytest.mark.parametrize(
    "question",
    ["Do you sell gift cards?", "What is the capital of Australia?", "Explain photosynthesis."],
)
async def test_questions_it_doesnt_cover_are_refused(question: str) -> None:
    answer = await BuiltinAnswerer().ask(question)
    assert answer.refused
    assert answer.text == REFUSAL
    assert answer.sources == ()


def test_words_are_trimmed_the_same_way_on_both_sides() -> None:
    assert words("Returns, refunds & deliveries") == ["return", "refund", "delivery"]
    assert words("e-bike batteries") == ["e-bike", "battery"]


def test_a_faq_file_of_your_own(tmp_path: Path) -> None:
    faq = tmp_path / "faq.json"
    faq.write_text(
        json.dumps(
            {
                "entries": [
                    {
                        "keywords": ["parking"],
                        "answer": "Park behind the shop.",
                        "source": {"title": "Visiting"},
                    }
                ]
            }
        )
    )
    [entry] = load_entries(faq)
    assert entry.source.title == "Visiting"
    faq.write_text(json.dumps({"entries": [{"keywords": [], "answer": ""}]}))
    with pytest.raises(ValueError, match="FAQ entry 0"):
        load_entries(faq)
