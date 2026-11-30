# Platform payloads for the tests

Written by hand in the shapes the platforms document, not recorded from real accounts: there were
no Slack, Telegram or Discord accounts for the build (plan, section 6). Each JSON file has a
`_fixture` key saying which documented payload it stands for; the tests remove it before sending.
The people, servers and IDs are made up or copied from the documentation's own examples.

The signature schemes were read from the platforms' pages on 29 November 2026, before the code:

| Platform | Scheme | Page |
|---|---|---|
| Slack | `X-Slack-Signature: v0=` + hex HMAC-SHA256 of `v0:{X-Slack-Request-Timestamp}:{raw body}` with the signing secret; refuse timestamps more than five minutes away | [Verifying requests from Slack](https://docs.slack.dev/authentication/verifying-requests-from-slack) |
| Telegram | `setWebhook`'s `secret_token` (1-256 of `A-Z a-z 0-9 _ -`) comes back in `X-Telegram-Bot-Api-Secret-Token` on every webhook request | [Bot API, setWebhook](https://core.telegram.org/bots/api#setwebhook) |
| Discord | `X-Signature-Ed25519` (hex) over `X-Signature-Timestamp` + raw body, checked with the application's public key (hex); a failure is a 401 | [Interactions overview, security and authorization](https://docs.discord.com/developers/interactions/overview) |

`core.telegram.org` doesn't load from the machine this was built on (the connection is refused),
so the Bot API page was read through a text-only reader proxy, and the object fields were checked
against [a machine-readable copy of the same page](https://github.com/PaulSonOfLars/telegram-bot-api-spec)
(Bot API 10.5, 22 November 2026).

Where a platform publishes a worked example, the tests check against it: Slack's signing example
(secret, timestamp, body and the expected signature) is in `test_slack.py`, and Ed25519 itself is
checked against [RFC 8032](https://www.rfc-editor.org/rfc/rfc8032)'s test vectors in
`test_discord.py`. Discord publishes no signed example, so its tests sign with a key made for the
test.

| File | Stands for |
|---|---|
| `slack/url_verification.json` | the [url_verification](https://docs.slack.dev/reference/events/url_verification) event, verbatim |
| `slack/app_mention.json` | an [app_mention](https://docs.slack.dev/reference/events/app_mention) event callback, with the question changed |
| `slack/message_im.json` | a [message.im](https://docs.slack.dev/reference/events/message.im) event callback, with the question changed |
| `slack/bot_message.json` | a [bot_message](https://docs.slack.dev/reference/events/message/bot_message) in a direct message: what chatbridge's own reply looks like, which it must ignore |
| `slack/slash_command.txt` | a [slash command](https://docs.slack.dev/interactivity/implementing-slash-commands) body (form encoded), the documented example with `/ask` and a question |
| `slack/chat_postMessage_ok.json` | [chat.postMessage](https://docs.slack.dev/reference/methods/chat.postMessage)'s success response |
| `telegram/private_text.json` | an [Update](https://core.telegram.org/bots/api#update) with a text message in a private chat |
| `telegram/group_command.json` | `/ask@QuillbrookBot ...` in a supergroup, with its `bot_command` entity |
| `telegram/group_chatter.json` | an ordinary group message, which a bot in a group ignores |
| `telegram/edited_message.json` | an `edited_message` update, ignored |
| `telegram/from_bot.json` | a message from another bot (`is_bot: true`), ignored |
| `telegram/sendMessage_ok.json` | [sendMessage](https://core.telegram.org/bots/api#sendmessage)'s success response |
| `discord/ping.json` | a PING [interaction](https://docs.discord.com/developers/interactions/receiving-and-responding#interaction-object) |
| `discord/ask_guild.json` | `/ask` in a server, shaped like the [slash command example](https://docs.discord.com/developers/interactions/application-commands) (`member.user`) |
| `discord/handoff_guild.json` | `/handoff email:...` in a server |
| `discord/ask_dm.json` | `/ask` in a direct message (`user`, no `guild_id`) |
