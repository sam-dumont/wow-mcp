# Quick start

**For:** anyone trying wow-forever-coach before hosting it.

Ten minutes, no game install, no Battle.net account. You end up asking an AI how long Nibbet,
a made-up Gnome priest, spent in Blackfathom Deeps. A friend already hosts wow-forever-coach?
[Join their server](players/getting-started.md).

## 1. Start the demo

Start [Docker](https://docs.docker.com/get-docker/) and extract the
[release v{{app_version}} kit](https://github.com/sam-dumont/wow-forever-coach-mcp/archive/refs/tags/v{{app_version}}.zip).
In its folder, on Mac, Linux or Git Bash:

```sh
cd deploy/compose
files=compose.yaml
if [ -f compose.demo.yaml ]; then files=compose.yaml,compose.demo.yaml; fi
printf '%s\n' COMPOSE_PROJECT_NAME=wow-forever-coach-demo COMPOSE_PATH_SEPARATOR=, "COMPOSE_FILE=$files" \
  INGEST_PASSWORD=demo-password-only 'WOW_FOREVER_COACH_IMAGE={{release_image}}' > .env.demo
docker compose --env-file .env.demo pull ui
docker compose --env-file .env.demo up -d --no-build --wait ui
docker compose --env-file .env.demo run --rm demo
```

<details>
<summary>PowerShell</summary>

```powershell
cd deploy/compose
$files = if (Test-Path compose.demo.yaml) { 'compose.yaml,compose.demo.yaml' } else { 'compose.yaml' }
@(
  'COMPOSE_PROJECT_NAME=wow-forever-coach-demo'
  'COMPOSE_PATH_SEPARATOR=,'
  "COMPOSE_FILE=$files"
  'INGEST_PASSWORD=demo-password-only'
  'WOW_FOREVER_COACH_IMAGE={{release_image}}'
) | Set-Content -Encoding ascii .env.demo
docker compose --env-file .env.demo pull ui
docker compose --env-file .env.demo up -d --no-build --wait ui
docker compose --env-file .env.demo run --rm demo
```

</details>

Open <http://127.0.0.1:8080/>. Nibbet climbs from 22 to 46 over four weeks of evenings, under a
DEMO DATA banner, with eight more characters from level 10 to 60. Pick **Hesta** or **Brakka**
and open **View in 3D**. The tabs: [Your page at a glance](players/your-page.md). Port 8080
taken? Add `UI_PUBLISH=127.0.0.1:18080` to `.env.demo` and rerun the `up` line.

![The Overview of the demo character Nibbet, a level 46 Gnome priest under the DEMO DATA banner](images/local-demo.webp)

The sites your friends would get, rebuilt after each session:

```sh
docker compose --env-file .env.demo up -d --no-build publish site
docker compose --env-file .env.demo run --rm publish zogzog-key link
```

After a minute, <http://127.0.0.1:8081/> is the public site; the printed link opens the sealed one.

## 2. Ask your AI

With [Claude Code](https://docs.anthropic.com/en/docs/claude-code), still in `deploy/compose`:

```sh
claude mcp add wow-forever-coach -- docker compose --env-file "$PWD/.env.demo" -f "$PWD/compose.yaml" exec -T ui wow-forever-coach mcp-stdio
```

Ask: "With wow-forever-coach, which level took Nibbet-Gearholt longest, and how long was Nibbet's
Blackfathom Deeps run?" It calls `levels` and `dungeons`: level 32, about 9 hours, and 83
minutes in Blackfathom Deeps. The tools computed those; the model wrote the sentence. Other
clients: [Connect your AI](ai/connect.md). Every tool: [Tools and prompts](reference/mcp-tools.md).

Clean up:

```sh
docker compose --env-file .env.demo --profile demo down -v
claude mcp remove wow-forever-coach
```

## 3. Your own character

Same kit, without the demo, plus the addons and the shipper on the computer you play on:
[Host it](install.md).
