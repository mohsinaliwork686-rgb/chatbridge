"""Record grounded's answers to its own labelled questions, so they can be replayed.

Asks a running grounded (``--url``, default ``http://127.0.0.1:8000``) each question in
``grounded-questions.jsonl`` and saves the raw Server-Sent Events, chunk by chunk with the
millisecond each chunk arrived, to ``recorded/grounded-extractive.jsonl``. The first line says
when, against which grounded, and in which answer mode.

    cd ~/src/grounded && docker compose up -d db api    # no ANTHROPIC_API_KEY: extractive mode
    cd - && python eval/record_grounded.py --grounded-commit "$(git -C ~/src/grounded rev-parse \
        --short HEAD)"
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import UTC, datetime

import httpx
from shared import RECORDED, load_questions


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--grounded-commit", default=None, help="grounded's git commit, for the record"
    )
    parser.add_argument("--how", default="grounded's docker compose (db and api), no API key")
    args = parser.parse_args()

    questions = load_questions()
    lines: list[str] = []
    with httpx.Client(timeout=httpx.Timeout(120.0, connect=5.0)) as client:
        health = client.get(f"{args.url}/health")
        health.raise_for_status()
        models: set[str] = set()
        for question in questions:
            chunks: list[list[object]] = []
            started = time.perf_counter()
            with client.stream(
                "POST", f"{args.url}/api/ask", json={"question": question.question}
            ) as response:
                for text in response.iter_text():
                    chunks.append([round((time.perf_counter() - started) * 1000, 2), text])
                status, content_type = response.status_code, response.headers["content-type"]
            body = "".join(str(text) for _, text in chunks)
            for block in body.split("\n\n"):
                if block.startswith("event: done"):
                    done = json.loads(block.split("data: ", 1)[1])
                    if done.get("model"):
                        models.add(done["model"])
            lines.append(
                json.dumps(
                    {
                        "id": question.id,
                        "question": question.question,
                        "status": status,
                        "content_type": content_type,
                        "chunks": chunks,
                    },
                    ensure_ascii=False,
                )
            )
            print(f"{question.id}  {chunks[-1][0] if chunks else 0:8.1f} ms  {question.question}")

    header = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "grounded_url": args.url,
        "grounded_commit": args.grounded_commit,
        "how": args.how,
        "answer_models": sorted(models),
        "questions": len(questions),
    }
    RECORDED.parent.mkdir(exist_ok=True)
    RECORDED.write_text("\n".join([json.dumps(header), *lines]) + "\n", encoding="utf-8")
    print(f"wrote {RECORDED} ({len(lines)} streams, answered by {', '.join(models) or 'nobody'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
