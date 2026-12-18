# Connect your AI

**For:** anyone with a wow-forever-coach page and an AI assistant.

You add one address to your assistant (an MCP server), log in once, and it reads your
characters' history when you ask. The thinking runs in your own AI account, at no extra cost.

## In three steps

1. **Copy your address**: the server's address plus `/mcp`, like `https://wow.example.org/mcp`.
   Your start page shows it.
2. **Add it to your assistant** as a custom connector ([every client below](#pick-your-client))
   and log in with the account your page uses. Battle.net page: press **Sign in with Battle.net**.
3. **Ask**: "With wow-forever-coach, plan my next 2 hours, no dungeons." More in
   [Ask about your character](asking.md).

What your assistant reads goes to your AI provider, like anything in your chat. wow-forever-coach never
sees the conversation: [What the assistant can see](asking.md#what-the-assistant-can-see).

## Pick your client

Hosting it yourself: claude.ai and ChatGPT need a public HTTPS address and a login provider
first ([Your AI](../install.md#your-ai)). Replace `https://wow.example.org/mcp` with yours.

<!-- generated:ai-clients -->
<!-- From wow_forever_coach/mcp/helppage.py (CLIENTS): edit it there, then run tools/manual/generate.py. -->

### Claude (claude.ai, desktop, phone)

1. Settings → Connectors → Add custom connector.
2. Paste the URL, leave the client id and secret empty.
3. Connect, then log in when your browser asks. The phone app uses connectors added on the web.

```text
https://wow.example.org/mcp
```

**It worked when:** The connector shows Connected, and a chat's tools menu lists wow.

### Other clients

<details>
<summary>Claude Code</summary>

1. Run this in a terminal.
2. In Claude Code, /mcp → wow → Authenticate, and log in in your browser.

```sh
claude mcp add --transport http wow https://wow.example.org/mcp
```

**It worked when:** /mcp shows wow as connected with its tools.

</details>

<details>
<summary>ChatGPT</summary>

1. Settings → Connectors, turn on developer mode, then Create.
2. Paste the URL, pick OAuth, and log in when asked.

```text
https://wow.example.org/mcp
```

**It worked when:** The connector shows as connected. Pick it for a chat.

</details>

<details>
<summary>Codex (CLI and IDE)</summary>

1. Add the server, then log in: Codex opens your browser.

```sh
codex mcp add wow --url https://wow.example.org/mcp && codex mcp login wow
```

**It worked when:** codex mcp list shows wow.

</details>

<details>
<summary>opencode</summary>

1. Add this to opencode.json (next to anything already under "mcp").
2. opencode opens your browser to log in the first time it uses the server.

```json
{"mcp": {"wow": {"type": "remote", "url": "https://wow.example.org/mcp"}}}
```

**It worked when:** Ask "use wow-forever-coach: what's my character doing?": the answer names your character and its level.

</details>

<details>
<summary>VS Code (Copilot Chat)</summary>

1. Add this to .vscode/mcp.json, or to your user mcp.json for every workspace.
2. Start the server from the file; VS Code opens your browser to log in.

```json
{"servers": {"wow": {"type": "http", "url": "https://wow.example.org/mcp"}}}
```

**It worked when:** The server shows Running in mcp.json. Use agent mode.

</details>

<details>
<summary>Copilot CLI</summary>

1. In the CLI, /mcp add, pick HTTP and paste the URL.
2. Log in when your browser opens.

```text
https://wow.example.org/mcp
```

> Not checked end to end yet: the exact path Copilot CLI's login comes back on. If it's refused, tell the owner.

**It worked when:** Ask "use wow-forever-coach: what's my character doing?": the answer names your character and its level.

</details>

<details>
<summary>Cursor</summary>

1. Add this to `~/.cursor/mcp.json` (or .cursor/mcp.json in a project).
2. Cursor shows a Login button next to the server: click it and log in.

```json
{"mcpServers": {"wow": {"url": "https://wow.example.org/mcp"}}}
```

**It worked when:** Ask "use wow-forever-coach: what's my character doing?": the answer names your character and its level.

</details>

<details>
<summary>Gemini CLI</summary>

1. Add this to settings.json (`~/.gemini/settings.json`).
2. Keep scopes set to openid: without it Gemini asks for every scope the server advertises.
3. Log in when your browser opens.

```json
{"mcpServers": {"wow": {"httpUrl": "https://wow.example.org/mcp", "oauth": {"enabled": true, "scopes": ["openid"]}}}}
```

**It worked when:** /mcp lists wow with its tools.

</details>

<details>
<summary>Zed</summary>

1. Add this to your Zed settings, under context_servers.
2. Log in when Zed opens your browser.

```json
{"context_servers": {"wow": {"url": "https://wow.example.org/mcp"}}}
```

**It worked when:** Ask "use wow-forever-coach: what's my character doing?": the answer names your character and its level.

</details>

<details>
<summary>Goose</summary>

1. Extensions → Add → Remote (Streamable HTTP).
2. Paste the URL, then log in when asked.

```text
https://wow.example.org/mcp
```

**It worked when:** Ask "use wow-forever-coach: what's my character doing?": the answer names your character and its level.

</details>

<details>
<summary>pi</summary>

1. pi has no MCP of its own: install the pi-mcp-adapter extension (7.0.1 was checked).
2. Add the URL as a server in the adapter, then log in when your browser opens.

```text
https://wow.example.org/mcp
```

**It worked when:** Ask "use wow-forever-coach: what's my character doing?": the answer names your character and its level.

</details>

<details>
<summary>LM Studio</summary>

1. Add this to LM Studio's mcp.json (Program → Install → Edit mcp.json).
2. Log in when your browser opens.

```json
{"mcpServers": {"wow": {"url": "https://wow.example.org/mcp"}}}
```

**It worked when:** Ask "use wow-forever-coach: what's my character doing?": the answer names your character and its level.

</details>

<details>
<summary>Windsurf (Devin)</summary>

1. Add this to mcp_config.json.
2. Log in when your browser opens.

```json
{"mcpServers": {"wow": {"serverUrl": "https://wow.example.org/mcp"}}}
```

> Not checked yet: where Windsurf sends your browser back after the login. If it's refused, tell the owner.

**It worked when:** Ask "use wow-forever-coach: what's my character doing?": the answer names your character and its level.

</details>

<!-- /generated:ai-clients -->

## On the server's own computer

Claude Code next to the compose kit needs no port and no login. From `deploy/compose`:

```sh
claude mcp add wow-forever-coach -- docker compose -f "$PWD/compose.yaml" exec -T ui wow-forever-coach mcp-stdio
```

Other clients: command `docker`, arguments
`compose -f /path/to/deploy/compose/compose.yaml exec -T ui wow-forever-coach mcp-stdio`. One person only:
a shared install needs the HTTPS address so it knows who's asking.

## When it doesn't work

<!-- generated:ai-trouble -->
<!-- From docs/videos/steps.json: edit it there, then run tools/manual/generate.py. -->

### "Client Not Registered" in Claude

<details>
<summary>Why, and the fix</summary>

Claude kept a login from before the server changed.

**Fix:** Remove the wow-forever-coach connector in Claude, add it again with the same address, and connect once more.

</details>

### The AI login keeps coming back

<details>
<summary>Why, and the fix</summary>

A login request is good for a few minutes and once. A login tab left open, or a second login started in another tab, sends you round again. A sign-in page that keeps returning means you're signed in there with an account that has no wow-forever-coach access.

**Fix:** Close every login tab, start the connection again from the client and sign in straight away. Sign-in page loop: sign out there (or use a private window) and sign in with the account your page uses.

</details>

### My AI doesn't see the tools

<details>
<summary>Why, and the fix</summary>

Added is not enabled: most clients connect a server but leave it off for a chat, or wait for you to log in.

**Fix:** claude.ai: turn the connector on for the chat (the tools menu under the message box). Claude Code: `/mcp` must show wow as connected, not "needs authentication". ChatGPT: developer mode on and the connector picked for the chat. VS Code: start the server from mcp.json and use agent mode. Then name it: "use wow-forever-coach to plan my next 2 hours".

</details>

### Logged out after a server update

<details>
<summary>Why, and the fix</summary>

An update can change the server's signing key or its tool list, and a login unused for 30 days expires. Calls then fail with 401 or "invalid token", and new tools stay hidden: clients keep the tool list for the session.

**Fix:** Log in again. claude.ai: Settings, Connectors, wow, Disconnect, then Connect. Claude Code: `/mcp`, wow, Re-authenticate. Then start a new chat to get the new tools.

</details>

<!-- /generated:ai-trouble -->
