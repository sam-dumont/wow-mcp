# The MCP endpoint

**For:** hosts and contributors.

The full view serves MCP tools at `/mcp`. Most tools compute their answer in code from the character's events; the client's model picks the tools and writes the reply. The `analyse` prompt has the client's model run the play analysis, and the server judges every number it proposes. The server runs an analysis itself only when the host sets up an AI provider ([Server-side analysis](install.md#server-side-analysis)).

`/mcp` is off in `VIEW=public` (404) and in the full view until `MCP_PUBLIC_URL` is set.

- Connect a client: [Connect your AI](ai/connect.md).
- Every tool and prompt: [Tools and prompts](reference/mcp-tools.md).

## Settings

| Variable | Default | What |
| --- | --- | --- |
| `MCP_PUBLIC_URL` | required | The URL clients use, `https://wow.example.com/mcp` |
| `MCP_PORT` | `8090` | The endpoint's port, beside the page's 8080 |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET_FILE` | | Your identity provider's app |
| `OIDC_ALLOWED_SUBS` | | Account ids allowed, one person per install |
| `MCP_SIGNING_KEY_FILE` | random per start | Signs tokens. Without it a restart logs every client out |
| `MCP_STATE_DIR` | | Logins across restarts |
| `MCP_AUTH` | `oauth` | `none` works only on a loopback `BIND` |

Full list: [Environment variables](reference/environment.md#the-mcp-endpoint-and-its-login). Make the signing key with `head -c 48 /dev/urandom > signing.key`.

## The login

The only login is OIDC (`MCP_LOGIN=oidc`); the server refuses to start with `MCP_LOGIN=password`. MCP clients speak OAuth: a 401 on `/mcp` sends them to this server's own authorization endpoints, you log in once at your identity provider, and the client refreshes its token itself. Who gets in is checked at login and at every refresh: the owner or a friend on a shared install, `OIDC_ALLOWED_SUBS` (plus `OIDC_REQUIRED_ROLE`, `OIDC_ALLOWED_ORGS`) on a one-person install.

Make an app at your provider with the code flow, a client secret, refresh tokens and the callback `https://<your host>/oauth/callback`.

### Proxy routes

Send these paths to `MCP_PORT`, without the page login in front (the tokens protect them):

- `/mcp`
- `/authorize`, `/token`, `/register`, `/revoke`, `/consent`
- `/oauth/callback`
- `/.well-known/oauth-authorization-server`, `/.well-known/oauth-protected-resource/mcp`

Let cookies through on `/authorize`, `/consent` and `/oauth/callback`. A proxy that drops the `Cookie` header there stops every login at Approve with "Authorization session mismatch".

## On your own machine, no login

`wow-stats mcp-stdio` serves the same tools over stdin/stdout: no port, no login. It refuses `VIEW=public` and shared installs.

```sh
claude mcp add wow-stats -- docker compose -f /path/to/deploy/compose/compose.yaml exec -T ui wow-stats mcp-stdio
```

## Battle.net data

The `market` tool (WoW Token price, ruleset status) is off by default. Blizzard's terms keep API data 30 days at most, and a chat keeps a tool's answer for as long as the chat exists. On a shared install a person can turn on "Battle.net data to my AI" in Settings; then only their MCP lists `market`. A one-person install never serves it. `prices` reads your own auction house scans (Auctionator, ForeverDB, Forever Profiteer) either way.

## What the logs show

`ui` writes one JSON line per MCP call and per analysis step, each with `ts`, `level`, `event`, `msg`. The call log is always on.

| `event` | When | Fields |
|---|---|---|
| `mcp_call` | every tool call | `tool`, `result` (`ok`, `tool_error`, `error`), `caller`, `seconds`, `bytes`; on error `error` (class) and `message` (cut at 200 characters); `stages` when the call waited on shared work |
| `analysis_run` | a run changes state (`what`) | `run opened` (`run`, `char`, `by`, `pass`, `lanes`, `caller`), `finding accepted` / `finding refused` (`lane`, `key`, refusal `message`), `pass handed in`, `run finished` (`queries`, `proposed`, `accepted`, `refused`, `seconds`), `run left`, `run resumed` |
| `analysis_workspace` | an analysis database opens or closes | `char`, `seconds`, `tables`; on close `why` (`idle`, `cap`, `replaced`) |

`caller` is 10 hex characters per client, re-keyed at each start; `local` without a login. Never logged: arguments, answers, SQL, finding text, tokens, cookies, headers.

```sh
docker compose logs ui | grep -E '"event":"(mcp_call|analysis_run|analysis_workspace)"'
```

`/healthz` holds the same counts without names: `mcp_calls`, `mcp_call_seconds`, `analysis_findings_accepted`, `analysis_findings_refused`.
