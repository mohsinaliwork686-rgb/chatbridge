"""How often chatbridge hands a question off when it sits in front of grounded.

Each of grounded's 47 labelled questions goes through chatbridge's answer core, with grounded as
the answerer, as a fresh conversation. A handoff is a reply that offers to pass the question on,
which chatbridge does exactly when grounded refuses. Reported: the handoff rate overall, for the
28 answerable questions (each one a handoff that shouldn't have happened) and for the 19 the
documents don't cover (each one that isn't handed off is an answer the documents don't support).

    python eval/handoff.py                               # grounded's recorded streams
    python eval/handoff.py --live http://127.0.0.1:8000  # a running grounded

Results go to ``results/handoff.json`` (recorded) or ``results/handoff-live.json`` (live).
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from typing import Any

import httpx
from shared import ReplayTransport, load_questions, load_recordings, recording_header, write_json

from chatbridge.core import Bridge, Incoming
from chatbridge.grounded import GroundedAnswerer
from chatbridge.ratelimit import Limiter, Rate
from chatbridge.store import Store


async def run(live: str | None) -> dict[str, Any]:
    questions = load_questions()
    transport = None if live else ReplayTransport(load_recordings())
    rows: list[dict[str, Any]] = []
    async with httpx.AsyncClient(transport=transport) as client:
        answerer = GroundedAnswerer(live or "http://grounded.recorded", client)
        unlimited = Limiter(Rate(10_000, 1.0), Rate(10_000, 1.0))
        with Store() as store:
            bridge = Bridge(answerer, store, unlimited)
            for question in questions:
                reply = await bridge.handle(
                    Incoming(
                        channel="eval",
                        user=question.id,
                        conversation=question.id,
                        text=question.question,
                    )
                )
                rows.append(
                    {
                        "id": question.id,
                        "question": question.question,
                        "answerable": question.answerable,
                        "kind": question.kind,
                        "reply": reply.kind,
                        "handed_off": reply.offer,
                        "sources": [s.label for s in reply.sources],
                    }
                )
            offers = Counter(o.outcome or "open" for o in store.offers())

    def share(selected: list[dict[str, Any]]) -> dict[str, Any]:
        handed = sum(1 for r in selected if r["handed_off"])
        return {
            "questions": len(selected),
            "handed_off": handed,
            "rate": round(handed / len(selected), 3) if selected else None,
        }

    answerable = [r for r in rows if r["answerable"]]
    uncovered = [r for r in rows if not r["answerable"]]
    handed = [r for r in rows if r["handed_off"]]
    return {
        "source": f"live grounded at {live}" if live else "recorded grounded streams",
        "recording": None if live else recording_header(),
        "replies": dict(Counter(r["reply"] for r in rows)),
        "offers_open_after_run": offers.get("open", 0),
        "all": share(rows),
        "answerable": share(answerable),
        "not_covered": share(uncovered),
        "not_covered_near": share([r for r in uncovered if r["kind"] == "near"]),
        "not_covered_far": share([r for r in uncovered if r["kind"] == "far"]),
        "handoffs_that_were_uncovered": (
            round(sum(1 for r in handed if not r["answerable"]) / len(handed), 3)
            if handed
            else None
        ),
        "answerable_handed_off": [r["question"] for r in answerable if r["handed_off"]],
        "uncovered_answered": [r["question"] for r in uncovered if not r["handed_off"]],
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", metavar="URL", help="a running grounded instead of the recording")
    args = parser.parse_args()
    result = asyncio.run(run(args.live))
    path = write_json("handoff-live.json" if args.live else "handoff.json", result)
    print(result["source"])
    for name in ("all", "answerable", "not_covered", "not_covered_near", "not_covered_far"):
        part = result[name]
        counts = f"{part['handed_off']:>2} of {part['questions']:>2}"
        print(f"  {name:17} {counts} handed off ({part['rate']:.1%})")
    share = result["handoffs_that_were_uncovered"]
    print(f"  handoffs for questions the documents don't cover: {share:.1%}")
    for question in result["answerable_handed_off"]:
        print(f"  answerable, handed off: {question}")
    for question in result["uncovered_answered"]:
        print(f"  not covered, answered:  {question}")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
