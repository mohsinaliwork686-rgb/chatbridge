# chatbridge: implementation plan

Written on Sunday 29 November 2026, before any code. Built on 29 November.

> One assistant, every chat channel: the same answers, with their sources, on a website, in Slack,
> in Telegram and in Discord, and a person to follow up when the documents don't cover the question.

## 1. Problem

A business that puts a document assistant in front of its customers or staff rarely wants it in
one place. The website needs a chat bubble, the team lives in Slack, some customers write on
Telegram, a community runs on Discord. Each platform has its own way of delivering a message, its
own way of proving the message came from it, its own message format and its own deadline for an
answer. The usual result is one bot per platform, each a little different, and the signature
checks are the part that gets skipped ("it works without it").

The second problem is what happens when the assistant can't answer. grounded (last week's project)
refuses when the documents don't cover a question, which is the right answer and a dead end: the
customer leaves with nothing, and the business never hears what it was asked.

chatbridge puts one answer core behind every channel. Each adapter checks its platform's signature
before reading anything, turns the platform's payload into a question, and formats the answer and
its sources the way that platform shows messages. When the answerer says the documents don't cover
the question, chatbridge offers to pass it on, collects an email address, and keeps it with the
conversation for a person to follow up.

## 2. What version one does not have

- **No Microsoft Teams unless it can be done properly.** Teams delivers messages only to a bot
  registered in Azure Bot Service, and replying needs a token from the bot's own Microsoft Entra
  ID tenant. With no tenant for the build, Teams is checked against Microsoft's documentation on
  Sunday and either built against it or written up as not built, with the reason. No stub that
  pretends.
- **No WhatsApp.** Meta's business verification is out of reach for a weekend build.
- **No conversation memory in the answers.** Each question is answered on its own, as grounded
  answers it. The conversation is logged, and the handoff remembers the question it is about.
- **No admin page.** Leads and conversations are read with the `chatbridge` command, from the
  SQLite file.
- **No live accounts and no live hosted demo.** No test talks to a real platform; `docker compose
  up` runs the widget on a demo page.

## 3. What it does

```
  website widget     Slack events      Telegram webhook     Discord interactions
  (one script tag)   + /ask command    (bot)                (/ask, /handoff)
        |                  |                  |                     |
        |          signature check:   secret-token header   Ed25519 signature
        |          HMAC-SHA256, v0,   (X-Telegram-Bot-Api-  over timestamp + body
        |          5-minute window    Secret-Token)         (X-Signature-Ed25519)
        v                  v                  v                     v
  ---------------------------- the core -------------------------------------
   dedupe platform retries -> rate limits (per user, per channel)
   -> open handoff offer?  email in the message: save the lead  |  "no": close it
   -> otherwise a question: email addresses taken out, sent to the answerer
        |                                      |
        v                                      v
   answered: text + sources            refused ("your documents don't cover this"):
                                       offer to pass it on, and wait for an email
        |
   conversation log in SQLite: every message in and out, with timings
  ---------------------------------------------------------------------------
        |                  |                  |                     |
   JSON for the       Block Kit via      sendMessage, HTML     edit the deferred
   widget             chat.postMessage   parse mode            response (webhook)
                      or response_url
```

**Answerers.** The core asks an answerer and gets back text, sources and whether it refused:

- **grounded**: `POST /api/ask` at a configurable URL. chatbridge reads the Server-Sent Events
  (`retrieval`, `text`, `verdict`, `refused`, `error`, `done`), keeps the passages the answer cites
  as its sources, and counts the sentences grounded's checker couldn't support.
- **built-in**: a small keyword-matched FAQ about Quillbrook Cycles, the made-up bike shop the
  series uses. It needs nothing else running, answers in microseconds, and refuses below a match
  score, so the demo and the tests can show every path. It is not retrieval and isn't measured as
  if it were.

**Channels.**

- **Website widget**: one `<script>` tag, plain JavaScript with no build step, in a shadow root so
  the host page's styles can't break it. Keyboard and screen-reader friendly (a labelled dialog, a
  polite live region for new messages, visible focus), full screen on a phone, sources listed
  under each answer with the passage behind a disclosure. The handoff is a button and an email
  field. Cross-origin embedding only from the origins configured.
- **Slack**: the Events API (`app_mention` in channels, answered in a thread; `message.im` in
  direct messages) and an `/ask` slash command, answered privately through its `response_url`.
  Every request's signature is checked first; events are acknowledged at once and answered in the
  background, because Slack wants a reply within three seconds.
- **Telegram**: a bot through the webhook, with the secret-token header checked on every update.
  Private chats take plain messages; groups take `/ask`. Replies use `sendMessage` with HTML
  formatting.
- **Discord**: an interactions endpoint for `/ask` and `/handoff`. PING is answered with PONG only
  after the signature checks out; `/ask` gets a deferred response within the three-second window,
  then the answer replaces it. `/handoff` is private (ephemeral), so the email address isn't shown
  to the channel.

**Handoff.** A refusal opens an offer for that person on that channel. Their next message closes
it: an email address saves a lead (the question, the address, the conversation), "no" declines,
anything else is a new question. Offers expire after 30 minutes. In a Slack channel or a Telegram
group, the offer asks for the address in a direct message, because a channel is public. The email
address is stored once, in the leads table: it is taken out of the logged message text, never sent
to the answerer, never posted to any channel, and not echoed back.

**Safe by default.** A platform endpoint refuses every request until that platform's secret is
configured, and nothing is sent to a platform without its credentials. `CHATBRIDGE_SHADOW=true`
logs every answer without sending any of them, for reading what the bot would have said on real
traffic before it says it.

## 4. Decisions made on Sunday

### 4a. Signatures are checked against the platforms' own documents and examples

Before any signature code, each scheme is read from the platform's documentation, and the tests
use payloads in the documented shapes, labelled as such. Every adapter is tested with a valid
request, an invalid signature, a changed body, missing headers, and a stale request: Slack's
five-minute window, Discord's timestamp (chatbridge enforces the same five minutes; Discord
documents the signature but no window, so this is chatbridge's choice and is written down as one),
and for Telegram, whose secret token has no timestamp at all, a replayed update. Where a platform
publishes a worked example, the test checks against it.

### 4b. Acknowledge first, answer second

Slack and Discord want an answer within three seconds, and grounded with Claude can take longer.
Every platform request is checked, deduplicated and acknowledged at once, and the answer is sent
from a background task. Platform retries of the same event (Slack's `event_id`, Telegram's
`update_id`, Discord's interaction id) are answered once.

### 4c. What is measured

- **Signature checks**: the valid, invalid, missing and stale cases above, per adapter.
- **Latency per channel**: from the signed request leaving the client to the reply reaching the
  platform's API (a local stand-in that records arrival times), over real HTTP on one machine.
  Against the built-in answerer, which shows chatbridge's own overhead, and against a recorded
  grounded stream replayed with its original timing.
- **Handoff rate**: grounded's 47 labelled questions (28 answerable, 19 not) through chatbridge in
  front of grounded's no-key extractive mode, run live with grounded's `docker compose` if it can
  be run here, otherwise on recorded SSE, and the README says which. Reported with how many of the
  handoffs were for questions the documents really don't cover, and how many answerable questions
  were handed off.

### 4d. Rate limits

A token bucket per user and per channel, in memory: 6 questions a minute per person, 60 a minute
per channel by default, both configurable, with a per-channel override. A person over the limit is
told once when to try again, then ignored until the window passes, so a flood doesn't turn into a
flood of replies. Limits are per process, which is said in the README.

## 5. Data model (SQLite)

| Table | What it holds |
|---|---|
| `conversations` | channel, the platform's conversation key (web session, Slack channel and thread, Telegram chat, Discord channel), first and last message times |
| `messages` | conversation, direction (in or out), sender, kind (question, answer, refused, offer, lead, declined, limited, error, greeting), text with email addresses taken out, sources (JSON), answerer, answerer time, total time, whether it was sent and any send error |
| `offers` | channel and user, conversation, the question, when offered and closed, and how it ended (lead, declined, expired, replaced) |
| `leads` | the offer, conversation, channel and user, email address, question, when |
| `seen_events` | platform event ids already handled, so a retry is answered once |

## 6. Test payloads

There are no Slack, Telegram or Discord accounts for the build. The payloads in the tests are
written by hand in the documented shapes, each file saying which documented payload it stands for,
and the outgoing calls (`chat.postMessage`, `response_url`, `sendMessage`, the Discord webhook
edit) go to recording stand-ins. The grounded streams are recorded from a real grounded run.

## 7. Test plan

| Area | Must work | Must not happen |
|---|---|---|
| Slack | URL verification, mentions in threads, direct messages, `/ask` through `response_url`, Slack's published signature example | acting on an unsigned, re-signed, changed or stale request; answering the bot's own messages |
| Telegram | private messages, `/ask` in groups, replies with HTML escaped | acting without the secret token; answering a replayed update twice |
| Discord | PING/PONG, deferred `/ask` then the edit, ephemeral `/handoff` | acting on a bad or stale signature; mentions that ping anyone |
| Widget | ask, sources, the handoff form, the script served with the right type, cross-origin only from allowed origins | answer text inserted as HTML |
| Core | answer, refuse and offer, lead, decline, expiry, rate limits, the log | an email address sent to the answerer, logged in message text or posted anywhere |
| grounded | the SSE stream parsed into text, sources, refusals, errors and checker counts | a stream that fails half way read as an answer |
| Measurement | the eval scripts reproduce the README numbers from the recorded streams | numbers that need a live platform |

## 8. Build order

All on Sunday: this plan; the repo and CI; the answer core, the store and the rate limits; the
grounded client and the recorded streams; the Slack, Telegram and Discord adapters with their
signature tests; the widget and the demo page; Teams, or the write-up of why not; the latency and
handoff measurements; `docker compose up`; screenshots and previews; the README.

## 9. Risks

| Risk | What I'll do |
|---|---|
| One day for four channels | Each adapter is small and shares the core; formatting is one function per channel; the widget is one file |
| No platform accounts | Payloads in the documented shapes, labelled; recording stand-ins for every outgoing call; a live run is left to whoever has the accounts |
| A documented shape I've misread | Cite the documentation page beside each fixture, check against published examples where they exist, and say in the README that nothing was tested against a live platform |
| grounded's compose needs a 3 GB image | Run it if it builds here, record the streams so the measurement can be re-run without it |
| Emails are personal data | Stored once, in one table, never sent to the answerer or posted; said in the README |
