"""Build the Slack, Telegram and Discord previews: HTML mock-ups of chatbridge's real payloads.

There were no platform accounts for the build, so these are not screenshots of Slack, Telegram or
Discord. Each page takes the payload chatbridge would send (the same functions the adapters call,
on grounded's recorded answers), draws it roughly the way that app shows a message, says so in a
banner, and prints the payload underneath.

    python docs/previews/build.py      # writes docs/previews/{slack,telegram,discord}.html
"""

from __future__ import annotations

import asyncio
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "eval"))

from shared import ReplayTransport, load_recordings  # noqa: E402

from chatbridge.channels import discord, slack, telegram  # noqa: E402
from chatbridge.core import Bridge, Incoming, Reply  # noqa: E402
from chatbridge.grounded import GroundedAnswerer  # noqa: E402
from chatbridge.ratelimit import Limiter, Rate  # noqa: E402
from chatbridge.store import Store  # noqa: E402

ANSWERED = "Can I return a bike I've ridden 30 km?"
REFUSED = "Do you sell gift cards?"
BANNER = (
    "Preview, not a screenshot. Drawn from the {what} chatbridge sends, on grounded's recorded "
    "answers. No {app} account was used."
)


async def replies() -> tuple[Reply, Reply]:
    async with httpx.AsyncClient(transport=ReplayTransport(load_recordings())) as client:
        unlimited = Limiter(Rate(1000, 1.0), Rate(1000, 1.0))
        with Store() as store:
            bridge = Bridge(GroundedAnswerer("http://grounded.recorded", client), store, unlimited)
            answered = await bridge.handle(Incoming("preview", "a", "a", ANSWERED))
            refused = await bridge.handle(Incoming("preview", "b", "b", REFUSED))
    return answered, refused


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
* {{ box-sizing: border-box; }}
body {{ margin: 0; font: 15px/1.46 {font}; background: {page}; color: {ink}; }}
.banner {{ margin: 0; padding: 10px 18px; background: #fff3c4; color: #4a3b00;
  font: 600 13px/1.4 system-ui, sans-serif; border-bottom: 1px solid #e8d48a; }}
.frame {{ max-width: 760px; margin: 0 auto; padding: 22px 18px 8px; }}
details {{ max-width: 760px; margin: 0 auto 24px; padding: 0 18px; font: 12px/1.4 ui-monospace,
  SFMono-Regular, Menlo, monospace; color: {muted}; }}
pre {{ white-space: pre-wrap; overflow-wrap: anywhere; background: rgba(127,127,127,.08);
  padding: 10px; border-radius: 6px; }}
{css}
</style></head>
<body><p class="banner">{banner}</p><div class="frame">{body}</div>
<details open><summary>The payloads, as chatbridge sends them</summary>
<pre>{payloads}</pre></details>
</body></html>
"""


def page(
    *,
    title: str,
    banner: str,
    body: str,
    payloads: list[Any],
    css: str,
    page_bg: str,
    ink: str,
    muted: str,
    font: str,
) -> str:
    dumped = "\n\n".join(json.dumps(p, indent=2, ensure_ascii=False) for p in payloads)
    return PAGE.format(
        title=title,
        banner=html.escape(banner),
        body=body,
        payloads=html.escape(dumped),
        css=css,
        page=page_bg,
        ink=ink,
        muted=muted,
        font=font,
    )


# ------------------------------------------------------------------------------ Slack


def slack_mrkdwn(text: str) -> str:
    """Slack's mrkdwn (already escaped by chatbridge) as HTML: *bold*, `code`."""
    text = re.sub(r"\*([^*\n]+)\*", r"<strong>\1</strong>", text)
    text = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", text)
    return text.replace("\n", "<br>")


def slack_message(payload: dict[str, Any], time: str) -> str:
    blocks = []
    for block in payload["blocks"]:
        if block["type"] == "section":
            blocks.append(f'<div class="section">{slack_mrkdwn(block["text"]["text"])}</div>')
        elif block["type"] == "context":
            items = "".join(slack_mrkdwn(e["text"]) for e in block["elements"])
            blocks.append(f'<div class="context">{items}</div>')
    return (
        '<div class="msg"><div class="avatar">Q</div><div>'
        f'<div class="who"><b>Quillbrook help</b> <span class="app">APP</span> '
        f'<span class="time">{time}</span></div>{"".join(blocks)}</div></div>'
    )


def build_slack(answered: Reply, refused: Reply) -> str:
    first = {
        "channel": "C123ABC456",
        "thread_ts": "1764417600.000100",
        **slack.message(answered, "thread"),
    }
    second = {
        "channel": "C123ABC456",
        "thread_ts": "1764417660.000200",
        **slack.message(refused, "thread"),
    }
    body = (
        '<div class="channel"># help-desk <span>thread replies</span></div>'
        + user_line("Sam", f"@Quillbrook help {ANSWERED}", "10:40")
        + slack_message(first, "10:40")
        + user_line("Sam", f"@Quillbrook help {REFUSED}", "10:41")
        + slack_message(second, "10:41")
    )
    css = """
.channel { font-weight: 800; font-size: 17px; padding-bottom: 12px; border-bottom: 1px solid #ddd;
  margin-bottom: 8px; }
.channel span { font-weight: 400; font-size: 13px; color: #616061; margin-left: 6px; }
.msg { display: flex; gap: 10px; padding: 8px 0; }
.avatar { flex: none; width: 36px; height: 36px; border-radius: 6px; background: #2f6f4e;
  color: #fff; display: grid; place-items: center; font-weight: 800; }
.avatar.user { background: #9a5cb4; }
.who { margin-bottom: 2px; } .time { color: #616061; font-size: 12px; margin-left: 4px; }
.app { background: #e8e8e8; color: #616061; font-size: 10px; font-weight: 700; padding: 1px 4px;
  border-radius: 3px; }
.section { margin: 2px 0 6px; } .context { color: #616061; font-size: 12.5px; margin: 4px 0; }
code { background: #f6f6f6; border: 1px solid #e1e1e1; border-radius: 3px; padding: 0 3px;
  color: #c01343; font-size: 12px; }
"""
    return page(
        title="Slack preview",
        banner=BANNER.format(what="Block Kit payload (chat.postMessage, threaded)", app="Slack"),
        body=body,
        payloads=[first, second],
        css=css,
        page_bg="#ffffff",
        ink="#1d1c1d",
        muted="#616061",
        font="Lato, 'Helvetica Neue', Arial, sans-serif",
    )


def user_line(name: str, text: str, time: str) -> str:
    return (
        f'<div class="msg"><div class="avatar user">{name[0]}</div><div>'
        f'<div class="who"><b>{name}</b> <span class="time">{time}</span></div>'
        f'<div class="section">{html.escape(text)}</div></div></div>'
    )


# ------------------------------------------------------------------------------ Telegram


def build_telegram(answered: Reply, refused: Reply) -> str:
    first = {
        "chat_id": 1111111,
        "text": telegram.html(answered, private=True),
        "parse_mode": "HTML",
        "reply_parameters": {"message_id": 1365, "allow_sending_without_reply": True},
        "link_preview_options": {"is_disabled": True},
    }
    second = {**first, "text": telegram.html(refused, private=True)}
    second["reply_parameters"] = {"message_id": 1367, "allow_sending_without_reply": True}

    def bot(payload: dict[str, Any], time: str, quoted: str) -> str:
        # Telegram's HTML parse mode is a subset of HTML, so chatbridge's text renders as is.
        text = payload["text"].replace("\n", "<br>")
        return (
            f'<div class="bubble bot"><div class="quote">{html.escape(quoted)}</div>{text}'
            f'<span class="time">{time}</span></div>'
        )

    def me(text: str, time: str) -> str:
        return (
            f'<div class="bubble me">{html.escape(text)}<span class="time">{time} ✓✓</span></div>'
        )

    body = (
        '<div class="top"><div class="pic">Q</div><div><b>Quillbrook help</b><br>'
        "<span>bot</span></div></div>"
        + me(ANSWERED, "10:40")
        + bot(first, "10:40", ANSWERED)
        + me(REFUSED, "10:41")
        + bot(second, "10:41", REFUSED)
    )
    css = """
.frame { background: #b7c9a8 linear-gradient(160deg, #c8d8b0, #9fbf9a); border-radius: 12px;
  padding-bottom: 18px; }
.top { display: flex; gap: 10px; align-items: center; background: #fff; margin: -22px -18px 14px;
  padding: 10px 16px; border-radius: 12px 12px 0 0; }
.top span { color: #8a8a8a; font-size: 13px; }
.pic { width: 40px; height: 40px; border-radius: 50%; background: #2f6f4e; color: #fff;
  display: grid; place-items: center; font-weight: 700; }
.bubble { max-width: 78%; padding: 7px 10px 18px; border-radius: 12px; margin: 6px 0;
  position: relative; box-shadow: 0 1px 1px rgba(0,0,0,.12); }
.bubble.me { margin-left: auto; background: #e1fec6; border-bottom-right-radius: 4px; }
.bubble.bot { background: #fff; border-bottom-left-radius: 4px; }
.quote { border-left: 3px solid #3d8fd1; padding-left: 7px; margin-bottom: 6px; color: #3d8fd1;
  font-size: 13px; }
.time { position: absolute; right: 9px; bottom: 3px; font-size: 11px; color: #8a9a8a; }
"""
    return page(
        title="Telegram preview",
        banner=BANNER.format(what="sendMessage payload (HTML parse mode)", app="Telegram"),
        body=body,
        payloads=[first, second],
        css=css,
        page_bg="#f0f2f5",
        ink="#000000",
        muted="#555",
        font="-apple-system, 'Segoe UI', Roboto, sans-serif",
    )


# ------------------------------------------------------------------------------ Discord


def discord_markdown(text: str) -> str:
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\\*])\*([^*\n]+)\*", r"<em>\1</em>", text)
    text = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\\([\\*_~`|>#-])", r"\1", text)
    return text.replace("\n", "<br>")


def build_discord(answered: Reply, refused: Reply) -> str:
    first = discord.message(answered)
    second = discord.message(refused)

    def bot(payload: dict[str, Any], command: str, question: str, time: str) -> str:
        embeds = "".join(
            f'<div class="embed"><div class="etitle">{html.escape(e["title"])}</div>'
            f"<div>{discord_markdown(e['description'])}</div></div>"
            for e in payload.get("embeds", [])
        )
        return (
            f'<div class="used"><span class="avatar small">M</span><b>Mason</b> used '
            f'<span class="cmd">/{command}</span> '
            f'<span class="opt">question: {html.escape(question)}</span></div>'
            '<div class="msg"><div class="avatar">Q</div><div>'
            f'<div class="who"><b>Quillbrook help</b> <span class="app">APP</span> '
            f'<span class="time">Today at {time}</span></div>'
            f"<div>{discord_markdown(payload['content'])}</div>{embeds}</div></div>"
        )

    body = (
        '<div class="channel"># help</div>'
        + bot(first, "ask", ANSWERED, "10:40")
        + bot(second, "ask", REFUSED, "10:41")
    )
    css = """
.channel { font-weight: 700; color: #f2f3f5; padding-bottom: 12px; border-bottom: 1px solid #3f4147;
  margin-bottom: 10px; }
.used { color: #b5bac1; font-size: 13px; margin: 14px 0 0 50px; display: flex; gap: 6px;
  align-items: center; }
.cmd { color: #c9cdfb; background: rgba(88,101,242,.3); border-radius: 3px; padding: 0 3px; }
.opt { color: #949ba4; }
.msg { display: flex; gap: 14px; padding: 4px 0 8px; }
.avatar { flex: none; width: 40px; height: 40px; border-radius: 50%; background: #2f6f4e;
  color: #fff; display: grid; place-items: center; font-weight: 700; }
.avatar.small { width: 16px; height: 16px; font-size: 9px; background: #9a5cb4; }
.who b { color: #f2f3f5; } .time { color: #949ba4; font-size: 12px; margin-left: 4px; }
.app { background: #5865f2; color: #fff; font-size: 10px; font-weight: 600; padding: 1px 4px;
  border-radius: 3px; }
.embed { margin-top: 8px; max-width: 520px; background: #2b2d31; border-left: 4px solid #2f6f4e;
  border-radius: 4px; padding: 10px 14px; font-size: 14px; }
.etitle { font-weight: 700; color: #f2f3f5; margin-bottom: 4px; }
code { background: #1e1f22; border-radius: 3px; padding: 0 3px; font-size: 13px; }
"""
    return page(
        title="Discord preview",
        banner=BANNER.format(
            what="interaction response edit (PATCH .../messages/@original)", app="Discord"
        ),
        body=body,
        payloads=[first, second],
        css=css,
        page_bg="#313338",
        ink="#dbdee1",
        muted="#b5bac1",
        font="'gg sans', 'Noto Sans', 'Helvetica Neue', Arial, sans-serif",
    )


def main() -> int:
    answered, refused = asyncio.run(replies())
    assert answered.kind == "answer" and refused.kind == "refused", (answered.kind, refused.kind)
    for name, build in (
        ("slack", build_slack),
        ("telegram", build_telegram),
        ("discord", build_discord),
    ):
        path = HERE / f"{name}.html"
        path.write_text(build(answered, refused), encoding="utf-8")
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
