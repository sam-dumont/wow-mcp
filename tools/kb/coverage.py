"""Every line of an official post accounted for (owner, 2026-12-08: the 7 Dec hotfix post's dungeon, item,
profession and quest lines never reached the KB, and nothing said so).

A Blizzard staff post the official pass reads is split into its lines (its HTML's paragraphs, list items and
headings). Every line is a post line except a structural one, told by its markup, never its length
(sam-dumont/wow-mcp#699:
"Berserk talent removed." is three words and a change): a heading (<h1>-<h6>), a block whose whole text is
bold (<p><strong>Classes</strong></p>, <li><strong>Druid</strong><ul>...), or a list item that only labels
the list nested under it (<li>Darkshore<ul>..., no sentence of its own: it doesn't end in . ! ? or :). A line
that introduces a list and says something ("Players now have access to Razorfen Downs (25+) and Uldaman
(30+), in addition to the following, already available, dungeons:") is a post line, and so is each item of
its list. lines_of marks the structural ones with STRUCTURAL in front, so the mark survives the text the
gates read.
Each post line must end in one of:

- a KB record whose quote is in the line: a fact row, a note, a balance change, a rule (any record of
  the KB with a `quote` of 4 words or more, wherever it came from: a line an earlier post already gave is
  known);
- a KB record named for it in the KB's coverage.json (`mapped`: the line's words and the record's id), when the
  record states the line in other words (one row for two lines of the post, a rule written before);
- a refusal with its reason, kept in the KB's coverage.json under the post's URL (the model's `skipped`, or a
  proposal the code refused, with why).

refresh.py writes each post's refusals and mappings into the KB's coverage.json (short quotes only, never the
post's text: the KB's 15-word rule) and hands the post's lines, one per row, to the gates with the texts it read
(web.remember); gates.py (coverage_gate) fails the run when a line of a post read in that run has none of the
three, and lists every line with what covers it in the PR.

    uv run python tools/kb/coverage.py https://us.forums.blizzard.com/en/wow/t/2403040/20   # one post, no model

Stdlib only, no model.
"""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from wow_forever_coach.kb import api  # noqa: E402
from wow_forever_coach.text import invisible  # noqa: E402

FILE = "coverage.json"  # the KB document (wow_forever_coach.kb.api)
STRUCTURAL = "## "  # in front of a line that is a heading or a list's intro (lines_of): no line to account for
MAX_MD = 30_000  # characters of the PR body's table before it lists only what no row covers
QUOTE_MIN_WORDS = 4  # a shorter quote ("increased by 50%") would cover lines it isn't about
ABOUT = ("Every line of the Blizzard staff posts the official pass read (tools/kb/coverage.py): `lines` how "
         "many lines the post has (headings and list intros aside), `mapped` the ones a KB record states in "
         "other words (the line's words and the record's id), `refused` the ones no KB record states, each with "
         "its quote and why. "
         "A line whose words a KB record quotes is covered by that record; tools/kb/gates.py fails a run that "
         "leaves a line with neither. `pages`: each official page as last read, the hashes of its lines "
         "(tools/kb/refresh.py line_key), so the next read sends the model only the lines that are new.")
_BLOCK = re.compile(r"(</?(?:p|li|ul|ol|h[1-6]|div|blockquote|tr)\b[^>]*>|<(?:br|hr)\b[^>]*>)", re.I)
_HEADING = re.compile(r"<h[1-6]\b", re.I)
_LIST = re.compile(r"<(?:ul|ol)\b", re.I)
_LI = re.compile(r"<li\b", re.I)
_BOLD = re.compile(r"\s*<(strong|b)\b[^>]*>(?:(?!</?\1\b).)*</\1>\s*", re.I | re.S)


def norm(t: str) -> str:
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return " ".join(t.lower().split())


def lines_of(cooked: str) -> list[str]:
    """A post's HTML as its lines, quoted posts left out, each one whitespace-collapsed, empty ones dropped; a
    structural one (a heading, a wholly bold block, a list item that only labels its nested list) marked
    STRUCTURAL."""
    body = re.sub(r'<aside class="quote.*?</aside>', "", cooked or "", flags=re.S)
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", body, flags=re.S | re.I)
    out, opened = [], ""
    parts = _BLOCK.split(body)
    for i, part in enumerate(parts):
        if i % 2:  # a block tag: what the text after it sits in
            opened = part
            continue
        t = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", part)).split())
        t = invisible.clean(t)[0] if t else t
        if t:
            label = bool(_LI.match(opened)) and i + 1 < len(parts) and bool(_LIST.match(parts[i + 1])) \
                and not t.endswith((".", "!", "?", ":"))
            head = bool(_HEADING.match(opened)) or bool(_BOLD.fullmatch(part)) or label
            out.append(f"{STRUCTURAL}{t}" if head else t)
    return out


def post_lines(lines: list[str]) -> list[str]:
    """The lines that must be accounted for: all but the structural ones (lines_of), whatever their length."""
    return [ln for ln in lines if ln.strip() and not ln.startswith(STRUCTURAL)]


def quotes_in(obj, out: dict[str, str] | None = None, at: str = "") -> dict[str, str]:
    """{normalised quote: the id of a record that carries it} for every `quote` in a JSON tree."""
    out = {} if out is None else out
    if isinstance(obj, dict):
        rid = str(obj.get("id") or at)
        q = obj.get("quote")
        if isinstance(q, str) and len(q.split()) >= QUOTE_MIN_WORDS:
            out.setdefault(norm(q), rid)
        for k, v in obj.items():
            quotes_in(v, out, rid if obj.get("id") else f"{at}/{k}" if at else k)
    elif isinstance(obj, list):
        for v in obj:
            quotes_in(v, out, at)
    return out


SKIP = ("coverage.json", "watch.json", "sweep.json", "sources.json")


def _record_docs():
    """(name, document) of the KB's research lanes and its top-level JSON documents, the bookkeeping ones left
    out."""
    for name in api.names():
        top = "/" not in name
        lane = name.startswith("research/") and name.count("/") == 1
        if name.endswith(".json") and (top or lane) and name not in SKIP:
            doc = api.document(name)
            if isinstance(doc, dict):
                yield name, doc


def kb_quotes() -> dict[str, str]:
    """Every quote of the KB's records (research lanes, balance, rules, news, endgame), by normalised text."""
    out: dict[str, str] = {}
    for name, doc in _record_docs():
        quotes_in(doc, out, Path(name).stem)
    return out


def ids_in(obj, out: set[str] | None = None) -> set[str]:
    out = set() if out is None else out
    if isinstance(obj, dict):
        if isinstance(obj.get("id"), str):
            out.add(obj["id"])
        for v in obj.values():
            ids_in(v, out)
    elif isinstance(obj, list):
        for v in obj:
            ids_in(v, out)
    return out


def kb_ids() -> set[str]:
    """Every record id of the KB, "rule:<name>" for the KB's rules.json's rules, and a research lane's group ids
    (a row's `statement`, the id the official pass shows the model: refresh.official_statements): what `mapped`
    may name. 8 Dec 2026 (sam-dumont/wow-mcp#733): the model answered three lines `known` with a group id, which wasn't
    here, so
    post_coverage dropped them as neither mapping nor refusal and the gates refused the run."""
    out: set[str] = set()
    for name, doc in _record_docs():
        ids_in(doc, out)
        if name.startswith("research/"):
            out |= {str(r["statement"]) for key in ("notes", "facts") for r in doc.get(key) or []
                    if isinstance(r, dict) and r.get("statement")}
        if name == "rules.json":
            out |= {f"rule:{k}" for k in doc.get("rules") or {}}
    return out


def kb_groups() -> dict[str, list[str]]:
    """The research lanes' rows by the group (`statement`) they belong to: {group id: [row id]}."""
    out: dict[str, list[str]] = {}
    for name, doc in _record_docs():
        if not name.startswith("research/"):
            continue
        for key in ("notes", "facts"):
            for r in doc.get(key) or []:
                if isinstance(r, dict) and r.get("statement") and r.get("id"):
                    out.setdefault(str(r["statement"]), []).append(str(r["id"]))
    return out


def _successor(rid: str, alias: dict[str, str], groups: dict[str, list[str]], ids: set[str]) -> str | None:
    """A row of the group that replaced `rid`'s group (lifecycle's supersedes, followed down a chain)."""
    seen: set[str] = set()
    while True:
        old = next((o for o in alias if o not in seen and (rid == o or rid.startswith(f"{o}:") or f":{o}:" in rid
                                                            or rid.endswith(f":{o}"))), None)
        if old is None:
            return None
        seen.add(old)
        new = alias[old]
        row = next((x for x in groups.get(new, []) if x in ids), None)
        if row:
            return row
        rid = new


def follow(doc: dict, alias: dict[str, str], ids: set[str], groups: dict[str, list[str]], day: str) -> list[str]:
    """The mappings whose record left the KB, rewritten in place: to a row of the group that superseded it
    (`alias`: old group -> new, tools/kb/lifecycle.py), else to a refusal that names the record and why. What
    changed, one line each. 8 Dec 2026 (sam-dumont/wow-mcp#703): a run superseded a group and two mappings still named
    its note,
    so the coverage file and the KB drifted apart until a test caught it."""
    changed = []
    for key, e in doc["posts"].items():
        keep = []
        for m in e.get("mapped") or []:
            by = str(m.get("by") or "")
            if by in ids:
                keep.append(m)
                continue
            new = _successor(by, alias, groups, ids)
            if new:
                keep.append({**m, "by": new})
                changed.append(f"{key}: {by} -> {new}")
            else:
                e.setdefault("refused", []).append(
                    {"quote": m.get("quote"), "why": f"its record {by} left the knowledge base on {day} and no "
                                                     "newer row replaces it"})
                changed.append(f"{key}: {by} left, the line refused")
        if keep:
            e["mapped"] = keep
        else:
            e.pop("mapped", None)
    return changed


def dangling(doc: dict, ids: set[str]) -> list[str]:
    """Each mapping that names a record the KB doesn't hold, as a gate problem."""
    return [f"coverage: `{post_url(key)}`: a line maps to {m.get('by')}, which the knowledge base doesn't hold"
            for key, e in doc["posts"].items() for m in e.get("mapped") or [] if str(m.get("by")) not in ids]


def _on(quote, n: str, words: int = 2) -> bool:
    """Whether a refusal's or mapping's quote lands on the line `n` (normed): inside it from `words` words, or
    the whole line at any length (a one-word line, "Gnomeregan" in a list of dungeons, sam-dumont/wow-mcp#699)."""
    q = norm(str(quote or ""))
    return bool(q) and (q == n or (len(q.split()) >= words and q in n))


def cover(lines: list[str], quotes: dict[str, str], refused: list[dict], mapped: list[dict] | None = None,
          ids: set[str] | None = None) -> list[dict]:
    """Each post line with what accounts for it: {"line", "by": record id} or {"line", "refused": why} or
    {"line"} alone when nothing does. A `mapped` entry counts only when its record is in `ids` (when given)."""
    out = []
    for ln in post_lines(lines):
        n = norm(ln)
        by = next((rid for q, rid in quotes.items() if q in n), None) or next(
            (m["by"] for m in mapped or [] if _on(m.get("quote"), n) and (ids is None or m.get("by") in ids)),
            None)
        if by:
            out.append({"line": ln, "by": by})
            continue
        why = next((r["why"] for r in refused if str(r.get("why") or "").strip() and _on(r.get("quote"), n)), None)
        out.append({"line": ln, "refused": why} if why else {"line": ln})
    return out


# A forum post however it is linked: /t/<topic>/<n> or /t/<slug>/<topic>/<n> (Discourse serves both).
POST = re.compile(r"^https://([a-z]{2}\.forums\.blizzard\.com)/en/wow/t/(?:[^/]+/)?(\d+)/(\d+)/?$")


def post_key(url: str) -> str | None:
    """A forum post's key in the coverage file: host/topic/post number, the same for its bare and slugged URL
    (2026-12-08: one post read under both counted twice). None for a URL that isn't a forum post."""
    m = POST.match(str(url or ""))
    return f"{m.group(1)}/{m.group(2)}/{m.group(3)}" if m else None


def post_url(key: str) -> str:
    """A coverage key back as its URL: a forum post's from its post_key; an official page (the hotfixes article)
    is kept under its own URL, which is its key."""
    if key.startswith("https://"):
        return key
    host, topic, n = key.split("/")
    return f"https://{host}/en/wow/t/{topic}/{n}"


def load(doc: dict | None = None) -> dict:
    """The coverage document (the KB's, or `doc`), its posts by post_key (an entry stored under a URL is read under
    its key; two for one post merge, their refusals and mappings together)."""
    if doc is None:
        doc = api.document(FILE)
    if not isinstance(doc, dict):
        doc = {}
    posts: dict[str, dict] = {}
    for k, e in (doc.get("posts") or {}).items():
        key = post_key(k) or k
        if key in posts:
            was = posts[key]
            for part in ("refused", "mapped"):
                merged = was.get(part, []) + [x for x in e.get(part) or [] if x not in was.get(part, [])]
                if merged:
                    was[part] = merged
            was["lines"] = max(was.get("lines") or 0, e.get("lines") or 0)
            was["read"] = max(str(was.get("read") or ""), str(e.get("read") or ""))
        else:
            posts[key] = dict(e)
    return {"about": ABOUT, "posts": posts, "pages": dict(doc.get("pages") or {})}


QUOTE_KEEP = 12  # words of a refusal's or mapping's quote kept: the post's text stays the post's


def _landing(entries: list[dict], key: str, normed: list[str]) -> list[dict]:
    out, seen = [], set()
    for r in entries:
        q = " ".join(str(r.get("quote") or "").split()[:QUOTE_KEEP])
        v = " ".join(str(r.get(key) or "").split())[:300]
        if q and v and (q, v) not in seen and any(_on(q, n) for n in normed):
            seen.add((q, v))
            out.append({"quote": q, key: v})
    return out


def record(doc: dict, url: str, day: str, lines: list[str], refused: list[dict],
           mapped: list[dict] | None = None) -> None:
    """A read post into the coverage file: its post lines, and the refusals and mappings that land on one of
    them (a refusal: {quote, why}; a mapping: {quote, by})."""
    keep = post_lines(lines)
    normed = [norm(ln) for ln in keep]
    entry = {"read": day, "lines": len(keep), "refused": _landing(refused, "why", normed)}
    if mapped:
        entry["mapped"] = _landing(mapped, "by", normed)
    doc["posts"][post_key(url) or url] = entry


def save(doc: dict) -> None:
    doc = {"about": ABOUT, "posts": dict(sorted(doc["posts"].items())),
           **({"pages": dict(sorted(doc["pages"].items()))} if doc.get("pages") else {})}
    api.put_document(FILE, doc)


def check(sources: dict[str, str]) -> tuple[list[str], dict[str, list[dict]]]:
    """The coverage of the posts and pages the official pass read line by line in a run ({url: its text, one
    line per row}) as the KB's coverage.json and the KB hold them: (problems, {post URL: cover()}). One post read
    under two URLs is one post; an official page (the hotfixes article: its lines new since its last read) is
    keyed by its URL. Before 2026-12-16 only forum posts were checked, and 11 new lines of the 15 Dec hotfixes
    reached neither the KB nor a refusal without a word. A read post with no entry is a problem, as is each line
    nothing covers."""
    doc, quotes, ids = load(), kb_quotes(), kb_ids()
    problems, table = [], {}
    read: dict[str, str] = {}
    for u, text in sources.items():
        key = post_key(u) or u
        if key and len(text.split("\n")) >= len(read.get(key, "").split("\n")):
            read[key] = text
    for key in sorted(read):
        url, post = post_url(key), doc["posts"].get(key)
        if post is None:
            problems.append(f"coverage: {url} was read but has no entry in the KB's coverage.json")
            continue
        for m in post.get("mapped") or []:
            if m.get("by") not in ids:
                problems.append(f"coverage: {url}: `mapped` names {str(m.get('by'))[:80]!r}, which the KB doesn't hold")
        rows = cover(read[key].split("\n"), quotes, post.get("refused") or [], post.get("mapped"), ids)
        table[url] = rows
        for r in rows:
            if "by" not in r and "refused" not in r:
                problems.append(f"coverage: {url}: a line no row, note or reasoned refusal accounts for: "
                                f"\"{r['line'][:100]}\"")
    return problems, table


def markdown(table: dict[str, list[dict]]) -> str:
    """The PR body's section: every line of every post read, with its row or its refusal."""
    if not table:
        return ""

    def safe(t: str) -> str:
        return re.sub(r"[\[\]<>`|]", "", " ".join(str(t).split()))[:110].replace("@", "@​")

    full = sum(len(r["line"]) + 40 for rows in table.values() for r in rows) <= MAX_MD
    parts = ["### Official post coverage (`tools/kb/coverage.py`)"
             + ("" if full else "\n\nLong: the lines a row covers are counted, the others listed.")]
    for url, rows in table.items():
        rows_all, rows = rows, rows if full else [r for r in rows if "by" not in r]
        n = sum("by" in r or "refused" in r for r in rows_all)
        parts.append(f"\n{url}: {n} of {len(rows_all)} lines accounted for\n\n| Line | Row or refusal |\n|---|---|")
        parts += [f"| {safe(r['line'])} | " + (f"`{safe(r['by'])}`" if "by" in r else
                                                f"refused: {safe(r['refused'])}" if "refused" in r else
                                                "**NONE**") + " |" for r in rows]
    return "\n".join(parts) + "\n"


def main(argv: list[str] | None = None) -> int:
    """One post's coverage against the KB on disk, from the forum (no model, nothing written)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import web  # noqa: PLC0415

    argv = sys.argv[1:] if argv is None else argv
    doc, quotes, ids, bad = load(), kb_quotes(), kb_ids(), 0
    for url in argv:
        key = post_key(url)
        if key is None:
            print(f"{url}: not a forum post", file=sys.stderr)
            return 1
        host, topic, n = key.split("/")
        status, body = web.Fetcher().get(f"https://{host}/en/wow/posts/by_number/{topic}/{n}.json")
        if status != 200:
            print(f"{url}: HTTP {status}", file=sys.stderr)
            return 1
        post = json.loads(body)
        got = doc["posts"].get(key) or {}
        rows = cover(lines_of(post.get("cooked") or ""), quotes, got.get("refused") or [], got.get("mapped"), ids)
        for r in rows:
            mark = r.get("by") or (f"refused: {r['refused']}" if "refused" in r else "NONE")
            bad += mark == "NONE"
            print(f"{mark[:60]:60} | {r['line'][:110]}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
