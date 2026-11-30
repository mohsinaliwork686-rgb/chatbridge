# Microsoft Teams: not built, and why

The plan (section 2) said Teams would be built only if it could be done properly without a
Microsoft tenant, and written up here if not. It can't, so it isn't built, and chatbridge has no
Teams route rather than one that only looks like it works.

## What Teams needs

Read on 29 November 2026, before deciding:

- **The bot must be registered in Azure.** Teams delivers messages to a bot through Azure AI Bot
  Service, which needs an Azure Bot resource, which needs an Azure subscription and a Microsoft
  Entra ID app registration
  ([Create an Azure Bot resource](https://learn.microsoft.com/en-us/azure/bot-service/abs-quickstart)).
- **New bots are single-tenant.** The same page says multi-tenant bot creation was deprecated after
  31 July 2025; new bots are single-tenant or user-assigned managed identity. A single-tenant bot
  gets its token from its own tenant
  (`POST https://login.microsoftonline.com/{tenant-id}/oauth2/v2.0/token`, scope
  `https://api.botframework.com/.default`), so without a tenant the reply path can't even be
  written down with real values, let alone run.
- **No offline stand-in for new bots.** The Bot Framework Emulator, the usual way to test a bot
  locally, supports only multi-tenant bots (same page), which can no longer be created.
- **Incoming requests carry a JWT to verify**
  ([Authenticate requests with the Bot Connector API](https://learn.microsoft.com/en-us/azure/bot-service/rest-api/bot-framework-rest-connector-authentication)):
  a Bearer token from the `Authorization` header, signed with a key from the keys document named in
  `https://login.botframework.com/v1/.well-known/openidconfiguration`, with issuer
  `https://api.botframework.com`, audience equal to the bot's app ID, inside its validity period
  (five minutes of clock skew), a `serviceUrl` claim equal to the activity's `serviceUrl`, and the
  channel's endorsement on the signing key (a 403 without it).

## Why not build half of it

The JWT checks above could be written and tested with a key made for the tests, the way the
Discord tests sign with their own Ed25519 key. But for Discord that is the whole contract: the
platform's public key verifies the request, and the reply goes back through the interaction token
in the same request. For Teams it would be half of one. The reply needs a token chatbridge can't
get, the app ID the audience check compares against doesn't exist, and the Teams-specific parts
(the `msteams` endorsement, the regional `serviceUrl`, the tenant in the activity, the shape of a
mention in a channel) would be checked only against my reading of the documents, with no published
example to compare with and no emulator for new bots. A route that passes its own tests and has
never been reachable by Teams is the stub the plan said not to ship.

## What building it would take

With a tenant (a work account, or a Microsoft 365 developer tenant if one is available to you):

1. Register a single-tenant Azure Bot, note its app ID, tenant ID and a client secret, and turn on
   the Microsoft Teams channel.
2. Add `POST /teams/messages` to chatbridge: verify the JWT as listed above (PyJWT with the
   `cryptography` backend, the keys document cached and refreshed at least daily, as Microsoft
   asks), turn a `message` activity into an `Incoming` (strip the `<at>` mention in channels),
   acknowledge with 200, and answer from a background task.
3. Reply with `POST {serviceUrl}/v3/conversations/{conversation.id}/activities/{activity.id}` and
   a bearer token from the tenant's token endpoint, cached until it expires. The sources fit an
   Adaptive Card or a plain-text list, like the other channels.
4. Test it the way the other adapters are tested, then once against the real Teams channel before
   calling it supported.

It fits the same core: the handoff, the rate limits and the log would need no changes.
