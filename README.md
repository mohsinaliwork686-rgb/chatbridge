# chatbridge

[![ci](https://github.com/mohsinaliwork686-rgb/chatbridge/actions/workflows/ci.yml/badge.svg)](https://github.com/mohsinaliwork686-rgb/chatbridge/actions/workflows/ci.yml)
[![MIT licence](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

**One assistant, every chat channel.** The same answers, with the sources under them, in a chat
widget on your website, in Slack, in Telegram and in Discord. When your documents don't cover a
question, it offers to pass the question to a person and keeps the email address for them,
instead of leaving the customer at a dead end.

FastAPI and SQLite behind one answer core, an adapter per platform that checks the platform's
signature before reading anything, and a widget that is one plain-JavaScript file. It answers
from [grounded](https://github.com/mohsinaliwork686-rgb/grounded) (cited, checked answers from
your documents) or from a small built-in FAQ for the demo. Signature checks, latency per channel
and the handoff rate were measured, and the results are below.

**Result:** 54 signature cases (valid, invalid, missing and stale requests from Slack, Telegram
and Discord) all pass; in front of grounded, chatbridge adds roughly 10 to 30 ms to grounded's
own time, and it handed off 21 of 47 labelled questions, including all 19 the documents don't
cover. [How it was measured](#what-the-measurements-found)

![The chat widget on a made-up bike shop's page. Asked "Can I return a bike I've ridden 30 km?",
it answers that a bike can be returned within 30 days if ridden less than 50 km, and lists two
sources under the answer, Returns and refunds › Bikes and › Faulty items, the first opened to show
the passage it came from](docs/images/widget-answer.png)

*The widget in front of grounded running in its no-key extractive mode, so the answer is the
passages' own sentences. With an API key, Claude writes the answer and the sources work the same.*

## The problem

A business that puts a document assistant in front of customers rarely wants it in one place: the
website needs a chat bubble, the team lives in Slack, some customers write on Telegram, a
community runs on Discord. Each platform delivers messages its own way, proves the message came
from it its own way, formats messages its own way and wants an answer by its own deadline. The
usual result is a bot per platform, each a little different, and the signature check is the part
that gets skipped because everything works without it. Until someone else sends the requests.

The second problem is the honest answer. An assistant that refuses when the documents don't cover
the question is doing the right thing, and it's still a dead end: the customer leaves with
nothing, and the business never hears what it was asked.

chatbridge puts one answer core behind every channel. Each adapter verifies its platform's
signature first, turns the payload into a question, and formats the answer and its sources the way
that platform shows messages. A refusal becomes an offer to pass the question on.

## What it does

- **Website widget.** One `<script>` tag, no build step, in a shadow root so the page's styles
  can't break it. A labelled dialog with a polite live region, visible focus and Escape to close;
  full screen on a phone; sources under each answer, with the passage behind a disclosure. Only
  the origins you list can embed it.
- **Slack.** Mentions are answered in their thread, direct messages in the DM, and `/ask` privately
  through its `response_url`. Every request's `X-Slack-Signature` is checked (HMAC-SHA256 over
  `v0:timestamp:body`, a five-minute window), retries of the same event are answered once, and
  chatbridge never answers a bot, itself included.
- **Telegram.** A bot through the webhook, with `X-Telegram-Bot-Api-Secret-Token` checked on every
  update. Any message in a private chat, `/ask` in groups; replies in HTML with the sources listed.
- **Discord.** An interactions endpoint for `/ask` and `/handoff`, with the Ed25519 signature over
  timestamp and body checked on every request. `/ask` is acknowledged within Discord's three
  seconds and the answer replaces the acknowledgement; no answer can ping anyone.
- **The handoff.** A refusal opens an offer for that person. Their next message closes it: an email
  address saves a lead with the question and the conversation, "no thanks" declines, anything else
  is a new question. In a public channel the offer asks for the address in a direct message, and
  on Discord `/handoff` is private. The address is stored in one place, the leads table: it's
  taken out of the logged messages, never sent to the answerer, never posted anywhere, and not
  echoed back. `chatbridge leads` lists them for whoever follows up.
- **Rate limits** per person and per channel, a **conversation log** in SQLite with timings, and
  **safe defaults**: each platform's endpoint refuses every request until its secret is set,
  nothing is sent without its credentials, and `CHATBRIDGE_SHADOW=true` logs answers without
  sending any.

A question the documents don't cover, and the handoff:

![The widget answers "Do you sell gift cards?" with "The documents I answer from don't cover
that." and asks whether to pass the question to the team; the visitor chose to, and an email field
labelled "Your email address" holds jo@example.com above a Send my email address
button](docs/images/widget-handoff.png)

| After the address is sent | On a phone, in dark mode |
|---|---|
| ![The widget thanks the visitor: "I've passed your question on, and someone from the team will reply by email." The address isn't repeated](docs/images/widget-lead.png) | ![The widget filling a phone screen in dark mode, answering "When are you open on Sunday?" with two sources listed under the answer](docs/images/widget-phone.png) |

The same answer and refusal as Slack, Telegram and Discord would get them. There were no platform
accounts for the build, so **these are previews, not screenshots**: HTML mock-ups drawn from the
exact payloads chatbridge sends, built by [docs/previews/build.py](docs/previews/build.py), each
with a banner saying so and the payload printed under it in the [HTML](docs/previews/).

| Slack (preview) | Telegram (preview) | Discord (preview) |
|---|---|---|
| ![Preview of a Slack thread: the bot's answer with a Sources line under it, then a refusal asking for the email address in a direct message](docs/images/preview-slack.png) | ![Preview of a Telegram chat: the answer with a bold Sources heading and two sources, then a refusal asking for a reply with the email address](docs/images/preview-telegram.png) | ![Preview of Discord: the answer with a Sources embed, then a refusal pointing to /handoff](docs/images/preview-discord.png) |

Microsoft Teams isn't built: it needs an Azure Bot in a Microsoft Entra ID tenant to receive or
send anything, and there wasn't one. [docs/teams.md](docs/teams.md) has the details and what
building it would take. WhatsApp is out (Meta's business verification).

## Try it

Needs Docker.

```sh
git clone https://github.com/mohsinaliwork686-rgb/chatbridge
cd chatbridge
docker compose up --build
```

Open http://localhost:8031: a made-up bike shop's page, served from a different origin from
chatbridge (http://localhost:8030), with the widget's script tag on it. Out of the box the built-in
FAQ answers; ask about returns, delivery, opening hours or servicing, and something it doesn't
cover to see the handoff. Then list the leads it kept:

```sh
docker compose exec chatbridge chatbridge leads
```

With grounded behind it instead (start grounded first, then pass its address from the shell):

```sh
GROUNDED_URL=http://host.docker.internal:8000 docker compose up --build
```

With your own platform credentials, export the variables in the table under
[Configuration](#configuration) before `docker compose up`, put chatbridge behind HTTPS, and point
each platform at it:

- **Slack**: Event Subscriptions to `https://your-host/slack/events` with the bot events
  `app_mention` and `message.im`; a slash command such as `/ask` to
  `https://your-host/slack/commands`; bot scopes `app_mentions:read`, `im:history`, `chat:write`
  and `commands`.
- **Telegram**: `setWebhook` with `url=https://your-host/telegram/webhook` and
  `secret_token` set to the same value as `CHATBRIDGE_TELEGRAM_SECRET_TOKEN`.
- **Discord**: the Interactions Endpoint URL to `https://your-host/discord/interactions` (Discord
  sends a signed PING, which chatbridge answers), and the two commands in
  [docs/discord-commands.json](docs/discord-commands.json) registered with
  `PUT /applications/{application_id}/commands`.

## What the measurements found

Three things were measured: that every signature check holds, how long each channel takes to
answer, and how often chatbridge hands a question off when it sits in front of grounded. The method
and the full results are in [eval/README.md](eval/README.md); the scripts reproduce them.

**Signature checks: 54 cases, all passing.** Every adapter is tested with valid, invalid, missing
and stale requests, and each refused request is also sent to the real endpoint to check that the
answerer was never asked, nothing was posted and nothing was logged.

| Adapter | Valid | Invalid (refused) | Missing (refused) | Stale or replayed | Not configured |
|---|---|---|---|---|---|
| Slack | accepted, including Slack's own published signing example | another secret, a changed body, `v1=` instead of `v0=` | the signature or the timestamp | more than five minutes old or ahead: refused; four minutes old: accepted; a retried `event_id`: answered once | every request refused |
| Telegram | accepted | a different, shorter, longer or empty token | the header | the scheme has no timestamp, so a replayed `update_id` is acknowledged and not answered again | every request refused |
| Discord | accepted, and PING gets PONG; Ed25519 checked against RFC 8032's vectors | another key, a changed body, a changed timestamp, not hex, too short | either header | more than five minutes old or ahead: refused (Discord documents no window; five minutes is chatbridge's choice); a replayed interaction: answered once | every request refused |

**Latency per channel: about 5 ms of chatbridge, then whatever the answerer takes.** Over real
HTTP on one machine, from the signed request leaving the client to the reply reaching the
platform's API (a local stand-in that records the arrival), grounded's 47 questions on each
channel, one at a time:

| Channel | Built-in answerer, p50 / p90 (ms) | Recorded grounded stream, p50 / p90 (ms) | Acknowledged, p50 / p90 (ms) |
|---|---:|---:|---:|
| Widget | 4.6 / 5.7 | 1,028 / 1,997 | the reply is the response |
| Slack mention | 6.3 / 7.3 | 1,029 / 1,998 | 5.9 / 10.0 |
| Slack /ask | 5.1 / 6.4 | 1,030 / 2,002 | 6.8 / 9.8 |
| Telegram | 5.3 / 6.0 | 1,052 / 2,002 | 8.1 / 12.7 |
| Discord | 4.9 / 5.4 | 1,033 / 1,998 | 6.6 / 9.5 |

grounded itself took 1,020 / 1,989 ms to stream those answers (most of it its sentence checker on
the CPU), so chatbridge adds roughly 10 to 30 ms on top. The slowest acknowledgement of a platform
request in this run was 67 ms (298 ms in an earlier run on a busier machine), far inside Slack's
and Discord's three seconds, because the answer is sent after the acknowledgement. Against grounded
running live the medians were 0.97 to 1.35 s, moving with grounded's checker on a busy CPU.

**Handoff rate: 21 of grounded's 47 labelled questions (45%), and all 19 that its documents don't
cover.** Run live against grounded's own `docker compose` in its no-key extractive mode, and again
on the streams recorded from it, with the same result:

| Questions | Handed off |
|---|---:|
| Not covered by the documents, close to the shop's topics | 13 of 13 |
| Not covered, far from them ("What is the capital of Australia?") | 6 of 6 |
| Answerable | 2 of 28 |
| All | 21 of 47 |

So 19 of the 21 handoffs (90%) were for questions the documents really don't cover, and no
uncovered question got an answer. The 2 answerable ones ("What does a full service include?" and
"Can I return a wheel that was built to order for me?") are exactly the two grounded refuses in its
own measurement: chatbridge hands off when grounded refuses, so its handoff rate is grounded's
refusal rate, and grounded's threshold is where to tune it. With an API key, grounded can also
refuse after Claude reads the passages, which would add handoffs; that wasn't measured.

## What broke

- **Teams couldn't be built properly.** There was no Microsoft tenant for the build, and the plan
  said Teams would be built only if it could be done properly without one. Microsoft's own pages
  settled it: creating multi-tenant bots was deprecated after 31 July 2025, a new single-tenant
  bot gets its token from its own tenant, and the Bot Framework Emulator works only with
  multi-tenant bots, which can no longer be created. A route that passes its own tests but has
  never been reachable by Teams would be a stub, so there is no Teams route, and
  [docs/teams.md](docs/teams.md) says what building it would take.
- **Telegram's documentation wouldn't load.** `core.telegram.org` refused the connection from the
  machine chatbridge was built on. The Bot API page was read through a text-only reader proxy
  instead, and the object fields were checked against a machine-readable copy of the same page
  (Bot API 10.5). The [test payloads' README](api/tests/payloads/README.md) says so.
- **Earlier latency runs measured the machine too.** Two earlier runs of the whole script gave
  built-in medians from 4 to 17 ms; the slower one overlapped a type-check of the whole project,
  and its slowest acknowledgement was 298 ms. Live grounded moved between runs as well, because
  its sentence checker competes for the CPU. The replayed recording is the stable comparison: its
  medians stayed within 25 ms across the runs, and the 10 to 30 ms above comes from it.

## What it doesn't promise

- **No live platform tested it.** Every payload in the tests is written in the shape the platform
  documents, labelled with the page it came from, and Slack's published signing example and RFC
  8032's Ed25519 vectors pass. But a documented shape I've misread would pass its own tests. Run it
  against a real workspace in shadow mode before trusting it.
- **Teams isn't there**, for the reasons in [docs/teams.md](docs/teams.md).
- **Rate limits live in one process.** With several workers or replicas, each counts on its own.
  Behind a proxy, run uvicorn with `--forwarded-allow-ips` set to the proxy, or every widget
  visitor shares the proxy's address and its limit.
- **Leads wait to be read.** chatbridge keeps them and lists them with `chatbridge leads`; it
  doesn't email or post them anywhere, on purpose. Nothing deletes them either, so say in your
  privacy notice how long you keep them and delete them when you're done.
- **Each question stands alone.** The conversation is logged, but the answerer doesn't see earlier
  messages, so "and for e-bikes?" isn't understood.
- **The built-in FAQ is keyword matching** for the demo and the tests, not retrieval. Behind a real
  site, use grounded or your own answerer.

## How it works

```
  website widget    Slack events + /ask    Telegram webhook    Discord interactions
        |                   |                     |                     |
        |           HMAC-SHA256, v0,       secret-token header   Ed25519 over
        |           five-minute window                           timestamp + body
        v                   v                     v                     v
  ---------------------------------- the core ----------------------------------
   retries answered once -> rate limits (per person, per channel)
   -> an open handoff offer?   an email address: save the lead   "no thanks": close it
   -> otherwise a question, email addresses taken out -> the answerer
        |                                          |
   answered: text + sources                refused: offer to pass it on
   every message in and out logged in SQLite, with the answerer's time and the total
  ------------------------------------------------------------------------------
        |                   |                     |                     |
   JSON for the       Block Kit through      sendMessage,         the deferred response
   widget             chat.postMessage or    HTML parse mode      edited through the
                      the response_url                            interaction webhook
```

Platform requests are checked, deduplicated and acknowledged at once, and the answer is sent from a
background task, because Slack and Discord want a reply within three seconds and an answer can take
longer. grounded's answer arrives as Server-Sent Events (`retrieval`, `text`, `verdict`, `refused`,
`done`); chatbridge keeps the passages the answer cites as its sources, counts the sentences
grounded's checker couldn't support and says so under the answer, and treats a stream that breaks
off before `done` as an error, never as an answer.

## Configuration

All optional, read from the environment:

| Variable | Default | |
|---|---|---|
| `CHATBRIDGE_GROUNDED_URL` | unset | grounded's base URL; unset, the built-in FAQ answers |
| `CHATBRIDGE_FAQ` | the demo FAQ | the built-in answerer's FAQ file |
| `CHATBRIDGE_DATABASE` | `chatbridge.db` | the SQLite file for the log, offers and leads |
| `CHATBRIDGE_USER_RATE` | `6/minute` | per person, on each channel |
| `CHATBRIDGE_CHANNEL_RATE` | `60/minute` | per channel; `CHATBRIDGE_CHANNEL_RATE_WEB` and so on for one channel's own |
| `CHATBRIDGE_HANDOFF_MINUTES` | `30` | how long a handoff offer stays open |
| `CHATBRIDGE_SHADOW` | `false` | answer and log, send nothing to any platform |
| `CHATBRIDGE_WIDGET_ORIGINS` | unset | origins allowed to embed the widget, comma separated |
| `CHATBRIDGE_SLACK_SIGNING_SECRET`, `CHATBRIDGE_SLACK_BOT_TOKEN` | unset | Slack; without the secret, `/slack/*` refuses everything |
| `CHATBRIDGE_TELEGRAM_SECRET_TOKEN`, `CHATBRIDGE_TELEGRAM_BOT_TOKEN` | unset | Telegram; without the secret token, the webhook refuses everything |
| `CHATBRIDGE_DISCORD_PUBLIC_KEY` | unset | Discord, in hex; without it, the interactions endpoint refuses everything |

`GROUNDED_URL` and the platform variables are passed through by `compose.yaml` from your shell.

## Development

```sh
cd api && pip install -e ".[dev]"
ruff check . && ruff format --check . && mypy && pytest
CHATBRIDGE_WIDGET_ORIGINS=http://localhost:8031 uvicorn chatbridge.app:app --port 8030
python -m http.server 8031 --directory ../demo      # the demo page, in another terminal
chatbridge ask "When are you open on Sunday?"
```

**Tests (191)**, none of which can reach the network: every platform API is a recording stand-in,
and a test that opens a connection to anything but this machine fails. They cover each adapter's
signature check with valid, invalid, missing and stale requests (the 54 cases above); the
documented payloads for mentions, direct messages, slash commands, group commands, PING and
deferred responses; escaping in Block Kit, Telegram HTML and Discord markdown; the core's handoff,
expiry, rate limits and where email addresses can and can't go; grounded's event stream (chunks
split anywhere, CRLF, broken and empty streams) over its recorded answers; the store, the
settings, the command; and that the recorded streams still give the handoff numbers above.

CI runs lint, types and a syntax check of the widget, and the tests on Python 3.12, 3.13 and 3.14.

| Path | What it holds |
|---|---|
| `api/chatbridge` | The core, the answerers, the store, the rate limits and the app |
| `api/chatbridge/channels` | One adapter per channel: `web`, `slack`, `telegram`, `discord` |
| `api/chatbridge/static/widget.js` | The widget |
| `api/tests/payloads` | The platform payloads the tests send, in the documented shapes |
| `eval/` | grounded's labelled questions, its recorded answers, and the measurement scripts |
| `demo/` | The demo page |
| `docs/previews` | The Slack, Telegram and Discord previews and the script that draws them |

The plan, written before the code, is in [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).
Built on 29 November 2026.

## Licence

MIT
