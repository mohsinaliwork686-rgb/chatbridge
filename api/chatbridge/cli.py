"""The ``chatbridge`` command.

- ``chatbridge ask "When are you open on Sunday?"``: one question through the answer core, with the
  answerer the environment configures (or ``--grounded URL``), printed with its sources.
- ``chatbridge leads``: the handoff leads, newest first, each with its question and conversation,
  as text, CSV or JSON lines. This is how the team reads them; chatbridge posts them nowhere.
- ``chatbridge conversation ID``: one conversation's messages, in order.

The database is ``CHATBRIDGE_DATABASE`` (``chatbridge.db``) unless ``--database`` says otherwise.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
from collections.abc import Sequence
from dataclasses import replace

import httpx

from chatbridge.app import build_answerer
from chatbridge.config import ConfigError, Settings
from chatbridge.core import Bridge, Incoming
from chatbridge.ratelimit import Limiter, Rate
from chatbridge.store import Store


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="chatbridge", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    ask = commands.add_parser("ask", help="ask one question through the answer core")
    ask.add_argument("question")
    ask.add_argument("--grounded", metavar="URL", help="ask grounded at this URL")

    leads = commands.add_parser("leads", help="list the handoff leads")
    leads.add_argument("--database", help="the SQLite file (default: CHATBRIDGE_DATABASE)")
    leads.add_argument("--format", choices=("text", "csv", "json"), default="text")
    leads.add_argument("--limit", type=int, default=100)

    conversation = commands.add_parser("conversation", help="show one conversation")
    conversation.add_argument("id", type=int)
    conversation.add_argument("--database", help="the SQLite file (default: CHATBRIDGE_DATABASE)")

    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
    except ConfigError as error:
        print(f"chatbridge: {error}", file=sys.stderr)
        return 2

    if args.command == "ask":
        if args.grounded:
            settings = replace(settings, grounded_url=args.grounded)
        return asyncio.run(_ask(settings, args.question))
    with Store(args.database or settings.database) as store:
        if args.command == "leads":
            return _leads(store, args.format, args.limit)
        return _conversation(store, args.id)


async def _ask(settings: Settings, question: str) -> int:
    async with httpx.AsyncClient() as client:
        answerer = build_answerer(settings, client)
        unlimited = Limiter(Rate(1000, 1.0), Rate(1000, 1.0))
        with Store() as store:
            bridge = Bridge(answerer, store, unlimited)
            reply = await bridge.handle(
                Incoming(channel="cli", user="cli", conversation="cli", text=question)
            )
    print(reply.text)
    for source in reply.sources:
        print(f"  - {source.label}")
    if reply.offer:
        print("  (the documents don't cover this: a channel would offer a handoff)")
    print(f"[{reply.kind}, {answerer.name}, {reply.total_ms or 0:.0f} ms]", file=sys.stderr)
    return 1 if reply.kind == "error" else 0


def _leads(store: Store, fmt: str, limit: int) -> int:
    leads = store.leads(limit=limit)
    rows = [
        {
            "id": lead.id,
            "created_at": lead.created_at.isoformat(),
            "channel": lead.channel,
            "email": lead.email,
            "question": lead.question,
            "conversation_id": lead.conversation_id,
        }
        for lead in leads
    ]
    if fmt == "json":
        for row in rows:
            print(json.dumps(row, ensure_ascii=False))
    elif fmt == "csv":
        writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]) if rows else ["id"])
        writer.writeheader()
        writer.writerows(rows)
    elif not rows:
        print("No leads yet.")
    else:
        for row in rows:
            print(
                f"#{row['id']}  {row['created_at']}  {row['channel']}  {row['email']}\n"
                f"    {row['question']}\n"
                f"    chatbridge conversation {row['conversation_id']}"
            )
    return 0


def _conversation(store: Store, conversation_id: int) -> int:
    messages = store.messages(conversation_id)
    if not messages:
        print(f"No conversation {conversation_id}.", file=sys.stderr)
        return 1
    for item in messages:
        who = "->" if item.direction == "in" else "<-"
        timing = f"  ({item.total_ms:.0f} ms)" if item.total_ms is not None else ""
        print(f"{item.at.isoformat()}  {who} [{item.kind}] {item.text}{timing}")
        for source in item.sources:
            print(f"      - {source.label}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
