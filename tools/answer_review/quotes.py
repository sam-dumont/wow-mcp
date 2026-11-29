"""Answer review: re-check every judge quote, with no network.

  tools/answer_review/py tools/answer_review/quotes.py RUN_DIR VERIFIED.json JUDGE.json [JUDGE.json ...] > quotes.json

A quote from a result file (a path under RUN_DIR) is re-read here, a whitespace-normalised substring. A quote from a
web page is re-checked by the quote verifier, an agent with web access (prompts/verifier.md): it re-opens each cited
page once and writes VERIFIED.json, a list of {url, quote, found: true|false, checked_at}. This script only reads
that file (owner, 2026-11-29: "it's the agent that needs to send requests not a static file"). A quote found keeps
its verdict; one not found downgrades it to could_not_verify (quote not found); one nobody checked reads
"not checked" and could_not_verify too, never as found.
"""
from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path


def norm(s: str) -> str:
    s = html.unescape(s)
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("\\/", "/").replace('\\"', '"')
    return " ".join(s.split()).lower()


def text_of(body: str) -> str:
    body = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", body) if "<html" in body[:2000].lower() else body
    return norm(re.sub(r"<[^>]+>", " ", body)) + " " + norm(body)


def key(url: str, quote: str) -> tuple[str, str]:
    return (url or "").strip(), norm(quote or "").strip(" .\"'")


def verified(path: Path | None) -> dict[tuple[str, str], dict]:
    """The verifier's file by (url, quote); nothing when there is no file."""
    if path is None or not path.is_file():
        return {}
    return {key(v.get("url"), v.get("quote")): v for v in json.loads(path.read_text(encoding="utf-8"))
            if isinstance(v, dict) and isinstance(v.get("found"), bool)}


def check(run: Path, c: dict, seen: dict[tuple[str, str], dict]) -> dict:
    url, quote = (c.get("url") or "").strip(), (c.get("quote") or "").strip()
    if c.get("verdict") not in ("supported", "contradicted"):
        return {"recheck": "n/a"}
    if not url or not quote:
        return {"recheck": "no url or quote", "final": "could_not_verify"}
    if url.startswith("http"):
        v = seen.get(key(url, quote))
        if v is None:
            return {"recheck": "not checked", "final": "could_not_verify"}
        found = v["found"]
        at = {"checked_at": v["checked_at"]} if v.get("checked_at") else {}
    else:
        local = (run / url).resolve()
        if not local.is_file():
            return {"recheck": "file missing", "final": "could_not_verify"}
        body = text_of(local.read_text(encoding="utf-8"))
        q = key(url, quote)[1]
        found = q in body or all(part in body for part in re.split(r"\s*(?:\.\.\.|…)\s*", q) if part)
        at = {}
    return {"recheck": "quote found" if found else "quote not found",
            "final": c["verdict"] if found else "could_not_verify", **at}


def main(argv: list[str]) -> int:
    run, seen = Path(argv[0]), verified(Path(argv[1]))
    out = []
    for f in argv[2:]:
        j = json.loads(Path(f).read_text(encoding="utf-8"))
        for c in j.get("claims") or []:
            out.append({"file": f, "qid": j.get("qid"), "n": c.get("n"), "verdict": c.get("verdict"),
                        "url": c.get("url"), **check(run, c, seen)})
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
