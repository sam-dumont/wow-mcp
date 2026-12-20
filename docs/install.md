# Host it

**For:** people who run their own wow-stats server.

One Docker Compose kit on one machine. Hobby project: GPL-3.0, no warranty. Demo first:
[Quick start](quickstart.md). Every setting: [Environment variables](reference/environment.md).
Every path: [HTTP endpoints](reference/http-endpoints.md).

## What you need

- Docker with Compose v2.
- The [v{{app_version}} kit](https://github.com/sam-dumont/wow-mcp/archive/refs/tags/v{{app_version}}.zip), extracted. Commands run in `deploy/compose`.
- A machine that stays on: [Sizing](#sizing).
- Beyond your own computer: a domain and a reverse proxy.

## Start it

```sh
cd deploy/compose
cp .env.example .env
chmod 600 .env
```

In `.env`:

```sh
INGEST_PASSWORD=12 characters or more
WOW_STATS_IMAGE={{release_image}}
```

```sh
docker compose pull
docker compose up -d
```

Open <http://127.0.0.1:8080>. Port taken: `UI_PUBLISH=127.0.0.1:18080`.

On the computer you play on: the addons ([Join a friend's server](players/getting-started.md)
lists them) and the shipper, from the kit's folder:

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
shipper/install-mac.sh
```

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
powershell -ExecutionPolicy Bypass -File .\shipper\install-windows.ps1
```

Then its config (`~/.config/wow-stats/config.toml`, `%APPDATA%\wow-stats\config.toml`):

```toml
# Only when WoW isn't in /Applications or C:\Program Files (x86):
# wow_dir = 'D:\Games\World of Warcraft\_forever_'
[ship]
url = "http://127.0.0.1:8080/ingest"  # another computer: the server's address
user = "wow"
password = "the INGEST_PASSWORD from .env"
```

It runs every 5 minutes; the first run sends your whole history. `MODEL3D=off` and
`WOW_ITEMS=off` skip the 3D view and item icons.

## Where your events live

VictoriaLogs (default), volume `wow-stats_vl-data`, kept 100 years. Or one SQLite file per
person in `wow-stats_events`: one container fewer, no archive. They don't convert: pick before
the first event.

```sh
COMPOSE_FILE=compose.yaml:compose.sqlite.yaml
```

Overlays go in `.env` (`;` on Windows): a `-f` replaces them. `VL_MAX_DISK=20GiB` drops the
oldest days past that size.

To back up, stop the store and copy the volume:

```sh
docker compose stop victorialogs
docker run --rm -v wow-stats_vl-data:/data:ro -v "$PWD":/backup alpine:3.22 \
  tar czf /backup/wow-stats-$(date +%F).tgz -C /data .
docker compose start victorialogs
```

SQLite: stop `ui publish ui-public`, copy `wow-stats_events`. Keep `wow-stats_ui-state`, `.env`
and `secrets/` too. Never `wow-stats_vm-data`: Battle.net data lives 30 days at most.

## Memory

`ui` and VictoriaLogs get 1 GiB each (`UI_MEM_LIMIT`, `VL_MEM_LIMIT`). 1 GiB is the floor; a
long history wants `UI_MEM_LIMIT=2g`.

```sh
docker stats --no-stream
docker compose logs ui | grep '"event":"memory"' | tail -1
```

## Sizing

Two CPUs, no swap, nine characters (184,000 events):

| Host | Result |
|---|---|
| 4 GiB, SQLite, `compose.small-host.yaml` | Publish in 5 min under load, peak 2.9 GiB |
| 4 GiB, VictoriaLogs, renderer | Publish 634 s; `ui` needs 2 GiB |
| 2 GiB, VictoriaLogs, renderer | Out of memory |
| 2 GiB, SQLite, 3D off | Publish alone (386 s), `ui` stopped |
| 1 GiB caps, three players, 89,000 events | Publish 70-87 s |

```sh
COMPOSE_FILE=compose.yaml:compose.sqlite.yaml:compose.small-host.yaml
```

On 2 GiB:

```sh
docker compose stop publish ui
docker compose run --rm --no-deps -e ANALYSIS_SHARE_URL= publish publish --force
docker compose up -d --no-deps ui site
```

## Logins

Ports bind `127.0.0.1`. `UI_AUTH` picks the login (`AUTH`): `none` | `basic` | `proxy` | `open`.
`basic` (`BASIC_AUTH_USER`, `BASIC_AUTH_PASSWORD`) for you alone, `proxy` for
[friends](#friends). `AUTH=open` is only for 127.0.0.1: it refuses any wider port. Reaching it
as `nas.local`? Add it to `UI_ALLOWED_HOSTS`, or it answers 421.

## Reverse proxy

`wow.example.org` serves the static sites, no login; `wow-full.example.org` your page,
`/ingest` and the MCP. In `.env`:

```sh
WOW_SITE_HOST=wow.example.org
WOW_FULL_HOST=wow-full.example.org
BASIC_AUTH_USER=me
BASIC_AUTH_PASSWORD=a long random password
SITE_URL=https://wow.example.org
COMPOSE_FILE=compose.yaml:compose.caddy.yaml
```

Caddy gets its certificates itself. Or `compose.traefik.yaml` (`ACME_EMAIL`), or `compose.nginx.yaml` (certificates in
`nginx/certs/`). Point the shipper at `https://wow-full.example.org/ingest`. Your own proxy:
pass `Host`, no login on `/ingest`, `/install/*`, `/healthz` or the MCP (port 8090). Friends:
[Invite friends](#invite-friends).

## Your AI

On the server's computer:

```sh
claude mcp add wow-stats -- docker compose -f "$PWD/compose.yaml" exec -T ui wow-stats mcp-stdio
```

claude.ai and ChatGPT need HTTPS and your OIDC provider: a confidential app, redirect
`https://wow-full.example.org/oauth/callback`, refresh tokens on.

```sh
printf '%s' 'the client secret' > secrets/oidc_client_secret
head -c 48 /dev/urandom > secrets/mcp_signing_key
chmod 644 secrets/oidc_client_secret secrets/mcp_signing_key
```

```sh
MCP_PUBLIC_URL=https://wow-full.example.org/mcp
OIDC_ISSUER=https://id.example.org/realms/wow
OIDC_CLIENT_ID=wow-mcp
OIDC_ALLOWED_SUBS=your sub
MCP_SIGNING_KEY_FILE=/run/wow-secrets/mcp_signing_key
```

More: [MCP](mcp.md), [Connect your AI](ai/connect.md).

## Friends

Each friend gets a page, an upload password, a sealed link and an AI login.

### Invite friends

The kit's proxy files force one basic login: that's you alone. Friends need `AUTH=proxy` behind a
login proxy you run (oauth2-proxy here, started with `--set-xauthrequest --user-id-claim=sub`) that
replaces `X-Forwarded-User` with each person's `sub`. Put a 32-character secret in
`secrets/proxy`, the same value in your proxy's `WOW_PROXY_SECRET`, then add this file to
`COMPOSE_FILE`:

```yaml
# compose.friends.yaml
services:
  ui:
    environment:
      AUTH: proxy
      PROXY_SECRET_FILE: /run/wow-secrets/proxy
      WOW_STATE_DIR: /data/people
      WOW_OWNER_SUB: <your sub at the provider>
      WOW_FRIENDS_FILE: /run/wow-friends/friends.json
    volumes:
      - ./friends:/run/wow-friends:ro
```

Your Caddy, on the kit's network, instead of `compose.caddy.yaml`:

```
{$WOW_FULL_HOST} {
	request_header -X-Forwarded-User
	@mcp path /mcp /mcp/* /authorize /token /register /revoke /consent /oauth/callback /.well-known/oauth-authorization-server /.well-known/oauth-authorization-server/* /.well-known/oauth-protected-resource /.well-known/oauth-protected-resource/*
	handle @mcp {
		reverse_proxy ui:8090
	}
	@open path /ingest /install/* /privacy /privacy/* /healthz
	handle @open {
		reverse_proxy ui:8080 {
			header_up X-Proxy-Auth {env.WOW_PROXY_SECRET}
		}
	}
	handle /oauth2/* {
		reverse_proxy oauth2-proxy:4180
	}
	handle {
		forward_auth oauth2-proxy:4180 {
			uri /oauth2/auth
			copy_headers X-Auth-Request-User>X-Forwarded-User
			@login status 401
			handle_response @login {
				redir * /oauth2/sign_in?rd={scheme}://{host}{uri}
			}
		}
		reverse_proxy ui:8080 {
			header_up X-Proxy-Auth {env.WOW_PROXY_SECRET}
		}
	}
}
```

`friends/friends.json` lists who gets in, `sub` to name:

```json
{"3f2c9a10-5b7e-4c1d-9a8f-2e6b4d0c7a11": "frostbolt"}
```

Run oauth2-proxy as a container named `oauth2-proxy` on the same network, with a client from your
OIDC provider (the one [Your AI](#your-ai) uses works). The secret is what stops anyone else from
sending the header: in proxy mode the server won't start without it (or `PROXY_TRUSTED_CIDRS`).
Each friend signs in with their own account, then gets their install command from the start page.
The rest (their events store, their sites): [the settings](reference/environment.md#several-people-on-one-install).

### Remove a friend

Take them off the list: access goes within 10 seconds, their data 7 days later (`FRIENDS_PURGE_DAYS`).
Send new friends [Install](players/getting-started.md).

```sh
docker compose exec ui wow-stats users list
docker compose exec ui wow-stats users delete <name> --yes
```

`users delete --yes` deletes now: take them off the list first, or the next pass makes them a new account.

## Share your page

`publish` rebuilds two sites on 8081 after each session: public at `/`, sealed at `/zogzog/`
(encrypted, key after the `#`). What each shows: [Privacy](explanation/privacy.md).

```sh
docker compose run --rm publish zogzog-key link
docker compose run --rm publish zogzog-key rotate
```

`rotate` breaks every old link. `ZOGZOG_PATH=` (empty) turns the sealed site off.

## Battle.net data

Optional: the WoW Token, your 3D look. Make a client at [develop.battle.net](https://develop.battle.net/access/clients), then in `.env`:

```sh
VM_URL=http://victoriametrics:8428
BNET_REGION=eu
PROFILE_CHARACTERS=Nibbet-Gearholt
```

```sh
printf '%s' 'your client id' > secrets/bnet_client_id
printf '%s' 'your client secret' > secrets/bnet_client_secret
head -c 24 /dev/urandom | base64 > secrets/vm_merge_key
chmod 644 secrets/*
docker compose --profile exporter up -d
```

It keeps 23 days: Blizzard's terms allow 30.

## Server-side analysis

The server writes "How you play" after {{analysis_hours}} hours of play, under
`ANALYSIS_MONTHLY_BUDGET` (USD, default 10). Tell friends: their events go to
your provider.

```sh
printf '%s' 'sk-ant-...' > secrets/analysis-key && chmod 644 secrets/analysis-key
```

```yaml
# compose.analysis.yaml: COMPOSE_FILE=compose.yaml:compose.analysis.yaml
services:
  ui:
    environment:
      ANALYSIS_API_KEY_FILE: /run/wow-secrets/analysis-key
```

## Back up, upgrade, uninstall

Back up: [above](#where-your-events-live).

### Restore

```sh
docker compose down && docker volume rm wow-stats_vl-data
docker compose up -d victorialogs && docker compose stop victorialogs
docker run --rm -v wow-stats_vl-data:/data -v "$PWD":/backup alpine:3.22 \
  tar xzf /backup/wow-stats-<date>.tgz -C /data
docker compose up -d
```

No backup? Each player resends from their own computer:

```sh
uv run --script ~/.local/share/wow-stats/wow_stats.py --replay
```

Upgrade: read the [release notes](https://github.com/sam-dumont/wow-mcp/releases), take the new
kit and image line, `pull`, `up -d`. Going back is the old line. Shippers update themselves. Uninstall (`-v` deletes the data):

```sh
docker compose --profile exporter --profile public down -v
```

## Hardening

On you: HTTPS, a login, 24-character secrets. Never route VictoriaLogs (9428) or the share
port (8082). VictoriaLogs needs `-search.maxQueryDuration`,
`-search.maxConcurrentRequests` and a memory limit: the kit sets them, your own deployment must.
Set `PRIVACY_BACKUP_DAYS` and `PRIVACY_LOG_DAYS` to what you really keep. Vulnerabilities: [SECURITY.md](../SECURITY.md).

## When it stops

```sh
docker compose ps
docker compose logs --tail 50 ui
curl -s http://127.0.0.1:8080/healthz
```

A service that won't start says why in its last log line. Alert on `"semantic": "failing"` and `"store": "failing"`. Shipper log:
`~/Library/Logs/wow-stats.log`. `HTTP 401` is a wrong password, `unreachable` a wrong `url`.
Players: [Something's wrong](players/troubleshooting.md).
