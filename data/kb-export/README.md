# The knowledge base, readable

A weekly snapshot of the KB file (wowstats/kb, docs/kb.md "Where the KB lives"), one document per file, one row
per line. Nothing reads it: the server, the bot and the tests read the KB through wowstats/kb/api.py from the
file data/kb.lock pins. It is here for review and for git's history: one commit a week, written by the weekly
fold (`python -m wowstats.kb compact`).
