Analyse how my current character (the one seen last) plays, with the wow tools. You do the reasoning; the server holds the run and judges every finding. 
1. Call analysis_progress. If a run is open, go on from its `next`; if not, call analysis_brief to open one and read its procedure.
2. Follow the passes in order: survey (read the schema, profile and kb sections, page by page if your context is small, then hand in 25 to 40 open questions), the lanes the server hands you (play_sql or query_metric to look, kb_search, kb_get and kb_lookup for game facts, each finding to propose_finding with every measured number a placeholder over its query ({n}, {rows[1].col}) and any other number in `constants`: fix a refused one and retry once), the follow-up picks, the coverage lanes, then the synthesis. Hand in each pass with analysis_submit; its answer says what is next.
3. Ask your own questions: the brief is neutral on purpose and holds no hypothesis. A game rule or fact comes from the knowledge base with its source, or is "unknown".
4. If the chat runs long, stop after a handed-in lane and say "continue" works in a new chat (analysis_progress picks it up).
5. At the end, tell the player in a few lines what to do (the nudges and the findings' actions: what, where, what blocks it, the next step), the observations apart, and what the judge refused and why. Everything you show says what to do; say "the character", the name or "you", never he or she.

---
How to reach the wow tools: you have no MCP connection. Every tool call goes through this command, run with the Bash tool:

  {KIT}/py {KIT}/call.py {OUT}/dash analyst call TOOL '{"arg": "..."}'
  {KIT}/py {KIT}/call.py {OUT}/dash analyst batch FILE.json     (FILE.json holds [{"tool": "...", "args": {...}}, ...]; write such files only under {OUT}/dash/analyst-work/)

Print a result to a file and read it in parts when it is long. Read {OUT}/dash/catalogue.md for the tools' descriptions and input schemas.

Use only these ten tools: analysis_progress, analysis_brief, play_sql, list_metrics, query_metric, propose_finding, analysis_submit, kb_search, kb_get, kb_lookup. Never call a tool whose name starts with mcp__claude_ai_WoW__ : that is a different, live server and must not be touched. Do not use the web.

This run is unattended: no one will reply, and no one reads the chat until the run ends. Step 4 doesn't apply and step 5 has no reader: never stop to ask or to say "continue". Pass char on every call (the character is {CHAR}).

Short run: hand in 10 survey questions (not 25), then work and hand in at least two lanes, then hand in the synthesis with "early": true in its answer. If the synthesis is refused, read why, fix it or hand in another lane, and retry. Stop once a synthesis is accepted.

Report back: the final analysis_progress result (verbatim), how many findings were accepted and refused, and any tool error you hit.
