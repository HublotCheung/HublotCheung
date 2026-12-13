# Profile event service

Cloudflare Worker receives signed events from a private GitHub App installed on
**All repositories**. Existing public and private repositories, and future new
repositories, trigger the profile workflow automatically.

The Worker verifies HMAC-SHA256 signatures, checks the owner and discards the full
event payload. Cloudflare Queues stores only installation and delivery identifiers.
The consumer requests a short-lived installation token restricted to the profile
repository's Actions permission and dispatches `update-profile.yml`.

Profile pushes are ignored to prevent a refresh loop. Failed dispatches retry;
exhausted messages move to the dead-letter queue. The scheduled profile workflow
remains a fallback. GitHub Actions queuing and statistics indexing can delay the
visible update.

A five-minute Worker schedule checks GitHub's authenticated delivery history,
recovers failed events using only their identifiers and requests redelivery.
This covers initial workers.dev TLS certificate activation as well. Immediate
webhook delivery requires that certificate to be active.

## Provision

```sh
npm ci
npm test
export XDG_CONFIG_HOME="$PWD/.wrangler/config-home"
export WRANGLER_LOG_PATH="$PWD/.wrangler/logs"
export WRANGLER_SEND_METRICS=false
npx wrangler login
npx wrangler kv namespace create CONFIG
npx wrangler queues create hublot-profile-events
npx wrangler queues create hublot-profile-events-failed
```

Replace the namespace ID in `wrangler.jsonc`. Generate a random 32-byte base64url
value and pipe it directly into `wrangler secret put CONFIG_KEY`, without printing
or saving it. Deploy, open `/setup`, register the app under `HublotCheung`, and
install it on **All repositories**.

When workers.dev is temporarily unreachable from the local browser, use
`node connect-local.mjs` and open `http://localhost:8989`. This initial bootstrap
keeps credentials in memory and uploads only the encrypted app configuration.
Stop the local server after installation; Cloudflare runs the service.

The manifest callback converts GitHub's one-use code server-side, verifies the app
owner and encrypts its private key and webhook secret with AES-GCM before writing
them to KV. Never commit keys, personal access tokens or `.dev.vars`.

`GET /health` shows whether the app is configured, the most recent dispatch
time and event recovery status. It does not expose repository names, tokens or event contents. Monitor the
dead-letter queue if updates stop arriving.

The profile workflow's separate `PROFILE_READ_TOKEN` reads aggregate statistics.
Renew that expiring GitHub credential when required. The GitHub App installation
tokens used by this service are issued automatically and expire after one hour.

© Hublot Cheung. For learning and exchange only; no commercial use.
