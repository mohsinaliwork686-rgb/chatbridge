# Measurements

Everything here runs on one machine with no platform accounts and no API key. The numbers below
were measured on 29 November 2026 on an Intel Mac (8 threads, 16 GB, macOS 12) with Python 3.12.

- `grounded-questions.jsonl`: grounded's own labelled questions (`eval/questions.jsonl` in
  grounded), copied unchanged: 47 questions about its demo handbook for Quillbrook Cycles, 28
  answerable and 19 not (13 close to the shop's topics, 6 far from them). Labelled by grounded's
  author before grounded's retrieval code ran, and not touched for chatbridge.
- `recorded/grounded-extractive.jsonl`: grounded's raw `POST /api/ask` response to each of those
  questions, chunk by chunk, with the millisecond each chunk arrived. Recorded by
  `record_grounded.py` from grounded run **live with its own `docker compose`** (the `db` and
  `api` services, built from grounded commit `0acb6e7`, no `ANTHROPIC_API_KEY`, so grounded
  answers in its extractive mode: the top passages' own sentences). The first line says when.

## Running them

From the repository root, with chatbridge installed (`pip install -e api`):

```sh
python eval/handoff.py                      # the handoff rate, on the recorded streams
python eval/latency.py                      # latency per channel: built-in and replayed grounded
python eval/handoff.py --live http://127.0.0.1:8000    # the same against a running grounded
python eval/latency.py --live http://127.0.0.1:8000    # adds a run against a running grounded
python eval/record_grounded.py --grounded-commit <sha> # record the streams again
```

Results go to `results/`. `api/tests/test_eval.py` checks in CI that the recorded streams still
give the handoff numbers below.

## Results (29 November 2026)

### Signature checks

Not a script: they are tests, run in CI. 54 cases across the three adapters (23 Slack, 10
Telegram, 21 Discord), in `api/tests/test_slack.py`, `test_telegram.py` and `test_discord.py`,
listed by kind in the main README. Each kind of refusal is also sent to the real endpoint, which
must answer 401 without asking the answerer, posting or logging anything. Slack's published signing
example and RFC 8032's Ed25519 test vectors are among them; the payloads are in
`api/tests/payloads/`, each labelled with the documentation page it follows.

### Latency per channel (`latency.py`, `results/latency.json`)

Three servers in one process, all on 127.0.0.1: chatbridge under uvicorn with a SQLite file, a
stand-in for the platforms' APIs that records when each reply arrives, and (for the recorded run) a
stand-in for grounded that replays each recorded stream with its original chunk timing. The client
sends what each platform would send, signed the way it signs: a widget request, a Slack
`app_mention` event, a Slack slash command, a Telegram update and a Discord `/ask` interaction.
**ack** is until chatbridge answers that request; **reply** is until the answer reaches the
platform stand-in (`chat.postMessage`, the `response_url`, `sendMessage`, the webhook edit), or for
the widget, until the JSON answer arrives. 47 questions per channel after 5 warm-up requests, one
at a time. Milliseconds:

| Channel | Built-in: reply p50 / p90 / max | Recorded grounded: ack p50 / p90 | Recorded grounded: reply p50 / p90 / max | Live grounded: reply p50 / p90 / max |
|---|---:|---:|---:|---:|
| Widget | 4.6 / 5.7 / 11.2 | the reply is the response | 1,028 / 1,997 / 5,487 | 1,124 / 2,539 / 5,263 |
| Slack mention | 6.3 / 7.3 / 9.3 | 5.9 / 10.0 | 1,029 / 1,998 / 5,486 | 1,109 / 3,012 / 4,739 |
| Slack /ask | 5.1 / 6.4 / 8.8 | 6.8 / 9.8 | 1,030 / 2,002 / 5,490 | 1,346 / 2,506 / 10,680 |
| Telegram | 5.3 / 6.0 / 7.3 | 8.1 / 12.7 | 1,052 / 2,002 / 5,493 | 1,224 / 4,327 / 18,254 |
| Discord | 4.9 / 5.4 / 8.9 | 6.6 / 9.5 | 1,033 / 1,998 / 5,491 | 969 / 2,485 / 3,625 |

- **Built-in** answers in microseconds, so its column is chatbridge's own cost: signature check,
  deduplication, rate limits, the SQLite log, formatting and the outgoing HTTP call.
- **Recorded grounded**: grounded took 1,020 / 1,989 / 5,474 ms (p50 / p90 /
  max) to stream these answers when they were recorded, so chatbridge's share is the difference,
  10 to 30 ms. The 5.5 s maximum is the first question after grounded started, slow in the
  recording too.
- **Live grounded** is the same against grounded's `docker compose`, running on the same machine.
  Its numbers move between runs because grounded's sentence checker competes for the CPU with
  everything else (a local Kubernetes cluster was also running); the replayed column is the stable
  comparison. Two earlier runs of the whole script gave built-in medians of 4 to 17 ms (the slower
  one overlapped a type-check of the whole project, and its slowest acknowledgement was 298 ms) and
  the same recorded-grounded medians within 25 ms.

### Handoff rate (`handoff.py`, `results/handoff.json`, `results/handoff-live.json`)

Each labelled question goes through chatbridge's answer core as a new conversation, with grounded
as the answerer. A handoff is a reply that offers to pass the question on, which happens exactly
when grounded refuses. Run live against grounded's `docker compose` and on the recorded streams;
both gave the same result:

| Questions | Handed off |
|---|---:|
| Not covered by the documents, close to the shop's topics | 13 of 13 |
| Not covered, far from them | 6 of 6 |
| Answerable | 2 of 28 |
| All | 21 of 47 (44.7%) |

19 of the 21 handoffs (90%) were for questions the documents don't cover. The two
answerable questions handed off, "What does a full service include?" and "Can I return a wheel
that was built to order for me?", are the two grounded's own refusal measurement refuses (its
`eval/README.md`): retrieval scores them 0.457 and 0.459, under its 0.55 threshold. chatbridge
adds no handoffs of its own, so the threshold to tune is grounded's.

What this doesn't cover: grounded's extractive mode refuses only on retrieval. With an API key,
Claude can also say the passages don't answer the question, and grounded passes that on as a
refusal, so the handoff rate with Claude would be at least this one. That needs a key and wasn't
measured. And the questions were written for grounded's handbook by one person; a real site's
questions will hand off at their own rate.
