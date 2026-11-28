"""Answer review: re-check every judge quote against its URL or result file (whitespace-normalised substring).

  tools/answer_review/py tools/answer_review/quotes.py RUN_DIR JUDGE.json [JUDGE.json ...] > quotes.json

A quote that is not found downgrades its verdict to could_not_verify (quote not found). A refused page (403, 429,
network error) says nothing: the claim is marked `unreachable` and keeps the judge's verdict, shown apart.
"""
from __future__ import annotations

import html
import json
import re
import sys
import urllib.request
from pathlib import Path

UA = "Mozilla/5.0 (compatible; review-check/0.1)"
_cache: dict[str, tuple[int, str]] = {}


def norm(s: str) -> str:
    s = html.unescape(s)
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("\\/", "/").replace('\\"', '"')
    return " ".join(s.split()).lower()


def page(url: str) -> tuple[int, str]:
    if url not in _cache:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=20) as r:
                body = r.read(3_000_000).decode("utf-8", "replace")
                _cache[url] = (r.status, body)
        except urllib.error.HTTPError as e:
            _cache[url] = (e.code, "")
        except Exception:  # noqa: BLE001
            _cache[url] = (0, "")
    return _cache[url]


def text_of(body: str) -> str:
    body = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", body) if "<html" in body[:2000].lower() else body
    return norm(re.sub(r"<[^>]+>", " ", body)) + " " + norm(body)


def check(run: Path, c: dict) -> dict:
    url, quote = (c.get("url") or "").strip(), (c.get("quote") or "").strip()
    if c.get("verdict") not in ("supported", "contradicted"):
        return {"recheck": "n/a"}
    if not url or not quote:
        return {"recheck": "no url or quote", "final": "could_not_verify"}
    local = run / url if not url.startswith("http") else None
    if local is not None:
        if not local.resolve().is_file():
            return {"recheck": "file missing", "final": "could_not_verify"}
        body = text_of(local.resolve().read_text(encoding="utf-8"))
        status = 200
    else:
        status, raw = page(url)
        if status != 200:
            return {"recheck": f"unreachable ({status})", "final": c["verdict"]}
        body = text_of(raw)
    q = norm(quote).strip(" .\"'")
    found = q in body or all(part in body for part in re.split(r"\s*(?:\.\.\.|…)\s*", q) if part)
    return {"recheck": "quote found" if found else "quote not found",
            "final": c["verdict"] if found else "could_not_verify"}


def main(argv: list[str]) -> int:
    run = Path(argv[0])
    out = []
    for f in argv[1:]:
        j = json.loads(Path(f).read_text(encoding="utf-8"))
        for c in j.get("claims") or []:
            out.append({"file": f, "qid": j.get("qid"), "n": c.get("n"), "verdict": c.get("verdict"),
                        "url": c.get("url"), **check(run, c)})
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
