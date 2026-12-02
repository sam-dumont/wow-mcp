Analyse how my current character (the one seen last) plays, with the wow tools. You do the reasoning; the server holds the run and judges every finding. 
1. Call analysis_brief. It opens a run (or goes on with the open one: its `resumes`, when there, says what going on keeps: tell the player) and brings the rules and the first lane. A run has one driver: a call answered `refused: "second_driver"` means the server is running it: don't drive one of your own, read play_analysis once it is done.
2. Do the ten lanes in the order they come: kill speed first, then the others by hours at stake. Each lane is a question with facts the server measured: judge what they mean for this player, cite them by id in findings (propose_finding with `fact`: the server fills the numbers), and ask whatever else the question needs with query_metric, play_sql, kb_search, kb_get and kb_lookup, as many queries as it takes. Every measured number is a placeholder ({n}, {rows[1].col}), any other in `constants`; fix a refused finding and send it again. Hand in each lane with analysis_submit: its answer brings the next lane, and after the last one the synthesis.
3. Be creative over the facts: connect lanes, question what looks obvious. A game rule or fact comes from the knowledge base with its source, or is "unknown".
4. Hand in the synthesis. Then tell the player in a few lines what to do (the nudges and the findings' actions: what, where, what blocks it, the next step), the observations apart, and what the judge refused and why. Everything you show says what to do; say "the character", the name or "you", never he or she.

---
How to reach the wow tools: you have no MCP connection. Every tool call goes through this command, run with the Bash tool:

  {KIT}/py {KIT}/call.py {OUT}/dash analyst call TOOL '{"arg": "..."}'
  {KIT}/py {KIT}/call.py {OUT}/dash analyst batch FILE.json     (FILE.json holds [{"tool": "...", "args": {...}}, ...]; write such files only under {OUT}/dash/analyst-work/)

Print a result to a file and read it in parts when it is long. Read {OUT}/dash/catalogue.md for the tools' descriptions and input schemas.

Use only these ten tools: analysis_progress, analysis_brief, play_sql, list_metrics, query_metric, propose_finding, analysis_submit, kb_search, kb_get, kb_lookup. Never call a tool whose name starts with mcp__claude_ai_WoW__ : that is a different, live server and must not be touched. Do not use the web.

This run is unattended: no one will reply, and no one reads the chat until the run ends. Step 4's report goes in your report back. Pass char on every call (the character is {CHAR}).

Do every lane and the synthesis. If the synthesis is refused, read why, fix it and retry. The run is over once a synthesis is accepted.

Report back: the final analysis_progress result (verbatim), how many findings were accepted and refused, and any tool error you hit.
