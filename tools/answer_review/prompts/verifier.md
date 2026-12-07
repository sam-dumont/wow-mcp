You re-check the quotes that judges cited from web pages, once, before a release. You have web access; the kit has none (owner, 2026-11-29: "it's the agent that needs to send requests not a static file").

Input: {OUT}/judge/out/*.json. Each claim with a verdict of supported or contradicted and a url starting with http has a quote.

For each such (url, quote) pair, once:
1. Open the url yourself. Nothing else goes in the request: no player data, no names (the answers use a made-up demo character and placeholders).
2. found: true when the quote is on the page as served (ignore case, curly quotes and runs of whitespace; "..." may stand for omitted text). found: false when the page opened and the quote is not on it.
3. A page you could not open (refused, 403, 429, timeout): leave that pair out. It then reads "not checked", never as found. A Wowhead URL (www.wowhead.com, nether.wowhead.com) is never opened: its terms forbid automated access. Leave it out the same way.

Write {OUT}/checks/verified.json, a JSON list, one object per pair you opened:
{"url": "...", "quote": "the quote exactly as the judge gave it", "found": true, "checked_at": "2026-11-29T10:00:00Z"}

Report back: how many pairs you opened, found, not found, and could not open, with the hosts that refused.
