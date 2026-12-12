"""The knowledge base's schema: what every sourced record must carry, and
the domains it may cite (data/kb/sources.json).

A record is a rule (data/kb/rules.json, data/kb/research/*.json `rules`), a
statement or a contradiction (research files' `statements` and
`contradictions`). Each carries `source_url`, `source_type`, `date`,
`confidence` (high | medium | low), `scope` (forever | classic_fallback) and
`last_verified` (YYYY-MM-DD). Every URL it cites (`source_url` and the
`sources` list) must be on a listed domain, and its confidence can't be above
the best of its sources' `max_confidence`: a booster site alone never makes a
statement more than low.

Two optional fields give a statement a lifetime (tools/kb/lifecycle.py, the
weekly job): `expires` (YYYY-MM-DD, the last day it holds; it leaves the
tree a week later) and `superseded_by` (the id of the statement that
replaces it; it leaves the tree once that one is there). A statement naming
another in `supersedes` does the same from the other side.

Lists and builds (a class-meta statement whose `aspect` is enchants,
consumables or stats; a level-60 build; a class's levelling path) are an
aggregate: two sources or more, or `single_source` set with low confidence
(owner, 2026-11-20). An official Blizzard page counts alone. multi_source()
says why one isn't; tests/test_kb_schema.py checks the shipped files and the
refresh job's gates (tools/kb/gates.py) every change.

Two ways a citation counts for less than a source:

- A domain flagged `corroboration_only` in sources.json (JudgeHype: it
  mostly relays others in French; owner, 2026-11-20) may be cited next to
  another source, never as a record's `source_url`, and it never counts
  toward the two-source rule or the confidence cap.
- `relays` ({cited domain: domain it relays}) says one cited site only
  passes on another's work (JudgeHype's raid tier list is Wowhead's,
  translated): the two are one origin, and a record resting on one origin
  this way is `single_source` at low confidence unless another site backs it.

The loader (wowstats.analysis.kb) leaves out a record that fails, and says
so; tests/test_kb_schema.py fails the build on any; the refresh job
(tools/kb/refresh.py) refuses a model's proposal that fails.
"""

from __future__ import annotations

import json
import re
import urllib.parse

FIELDS = ("source_url", "source_type", "date", "confidence", "scope", "last_verified")
SCOPES = ("forever", "classic_fallback")
CONFIDENCE = ("low", "medium", "high")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Days a statement stays past its `expires` before the weekly job drops it.
GRACE_DAYS = 7
# A class-meta statement with one of these aspects is a list item (docs/kb.md, "Sources and licensing").
LIST_ASPECTS = ("enchants", "consumables", "stats")


def load_allow(sources: dict | None = None, staff: dict | None = None) -> dict:
    """{domain: {type, max_confidence}} from the KB's sources.json (or the `sources` document given, with
    its `staff` posts), each forum's Blizzard posts (forum-staff.json) under `staff_posts`."""
    from wowstats.kb import api

    if sources is None:
        sources = api.document("sources.json")
        staff = api.document("forum-staff.json") if staff is None else staff
    if not isinstance(sources, dict):
        return {}
    allow = json.loads(json.dumps(sources.get("domains") or {}))
    for host, topics in (staff or {}).items():
        if host in allow:
            allow[host]["staff_posts"] = topics
    return allow


def domain(url: str) -> str:
    return (urllib.parse.urlsplit(url or "").hostname or "").lower()


FORUMS = {"us.forums.blizzard.com", "eu.forums.blizzard.com"}


def forum_post(url: str) -> tuple[str, str, int] | None:
    """Only a numbered reply identifies which author and text the record cites."""
    parts = urllib.parse.urlsplit(url)
    if parts.hostname in FORUMS and (m := re.fullmatch(r"/en/wow/t/(?:[^/]+/)?(\d+)/(\d+)/?", parts.path)):
        return parts.hostname, m[1], int(m[2])
    return None


def add_staff_posts(allow: dict, urls) -> None:
    """Only call with post URLs whose Discourse record had staff=true."""
    for url in urls:
        if post := forum_post(url):
            host, topic, n = post
            numbers = allow[host].setdefault("staff_posts", {}).setdefault(topic, [])
            if n not in numbers:
                numbers.append(n)
                numbers.sort()


def save_staff_posts(urls) -> None:
    """The Blizzard posts among `urls` added to the KB's forum-staff.json."""
    from wowstats.kb import api

    allow = load_allow()
    add_staff_posts(allow, urls)
    entries = {h: allow[h]["staff_posts"] for h in FORUMS if allow.get(h, {}).get("staff_posts")}
    api.put_document("forum-staff.json", json.loads(json.dumps(entries, sort_keys=True)))


def source_type(url: str, allow: dict) -> str | None:
    """A cited page's type, from sources.json: the first of its domain's
    `paths` ({match: regex on the path and query, type}) that matches, else
    the domain's type. None for a domain off the list. The KB's writers set a
    record's source_type with it and check() holds every research record to
    it (owner, 2026-11-23: the model wrote it, and Wowhead's guide pages came
    out "datamined" like its item pages)."""
    d = allow.get(domain(url))
    if d is None:
        return None
    post = forum_post(url)
    if post and post[2] in d.get("staff_posts", {}).get(post[1], ()):
        return "official"
    parts = urllib.parse.urlsplit(url)
    where = parts.path + (f"?{parts.query}" if parts.query else "")
    return next((p["type"] for p in d.get("paths") or [] if re.search(p["match"], where)), d["type"])


def urls(rec: dict) -> list[str]:
    """Every URL a record cites: its source_url, then its `sources`, each a
    URL or an object with `url` (wowstats.analysis.kbfacts)."""
    out = [rec.get("source_url")] + [s.get("url") if isinstance(s, dict) else s for s in rec.get("sources") or []]
    seen, keep = set(), []
    for u in out:
        if isinstance(u, str) and u and u not in seen:
            seen.add(u)
            keep.append(u)
    return keep


def corroboration_only(d: str, allow: dict) -> bool:
    return bool((allow.get(d) or {}).get("corroboration_only"))


def counted(rec: dict, allow: dict) -> list[str]:
    """The URLs that count as sources: every cited one but a corroboration-only domain's."""
    return [u for u in urls(rec) if not corroboration_only(domain(u), allow)]


def origins(rec: dict, allow: dict | None = None) -> set[str]:
    """The distinct sites a record rests on: its counted domains, a domain it
    `relays` counted as the site it relays."""
    relays = rec.get("relays") if isinstance(rec.get("relays"), dict) else {}
    us = counted(rec, allow) if allow is not None else urls(rec)
    return {relays.get(domain(u), domain(u)) for u in us}


def cap(conf: str, allowed: str) -> str:
    """The lower of two confidences."""
    return CONFIDENCE[min(CONFIDENCE.index(conf), CONFIDENCE.index(allowed))]


def source_cap(url: str, allow: dict) -> str:
    if domain(url) in FORUMS and source_type(url, allow) == "official":
        return "high"
    return (allow.get(domain(url)) or {}).get("max_confidence", "low")


def best_cap(rec: dict, allow: dict) -> str | None:
    caps = [source_cap(u, allow) for u in counted(rec, allow) if domain(u) in allow]
    return max(caps, key=CONFIDENCE.index) if caps else None


def check(rec: dict, allow: dict, strict_type: bool = True) -> list[str]:
    """Why a record is refused ([] when it is fine). strict_type: the
    source_type must be one of sources.json's types and the one its
    source_url gives (source_type: the research files);
    rules.json's older rules describe theirs in words."""
    errs = [f"no {k}" for k in FIELDS if not rec.get(k)]
    if rec.get("scope") and rec["scope"] not in SCOPES:
        errs.append(f"scope {rec['scope']!r} is not {' or '.join(SCOPES)}")
    if rec.get("confidence") and rec["confidence"] not in CONFIDENCE:
        errs.append(f"confidence {rec['confidence']!r} is not one of {', '.join(CONFIDENCE)}")
    if rec.get("last_verified") and not DAY.match(str(rec["last_verified"])):
        errs.append(f"last_verified {rec['last_verified']!r} is not YYYY-MM-DD")
    for u in urls(rec):
        if not u.startswith("https://"):
            errs.append(f"{u} is not an https URL")
        elif re.search(r'[\s"<>“”]', u):
            errs.append(f"{u!r} contains invalid characters in a citation URL")
        elif domain(u) not in allow:
            errs.append(f"{domain(u)} is not on the source allow-list (data/kb/sources.json)")
    if strict_type and rec.get("source_type"):
        types = {v["type"] for v in allow.values()} | {p["type"] for v in allow.values() for p in v.get("paths") or []}
        want = source_type(rec.get("source_url") or "", allow)
        if rec["source_type"] not in types:
            errs.append(f"source_type {rec['source_type']!r} is not one of {', '.join(sorted(types))}")
        elif want and rec["source_type"] != want:
            errs.append(f"source_type {rec['source_type']!r} is not its source_url's: sources.json types "
                        f"{domain(rec['source_url'])} at that path {want!r}")
    if rec.get("expires") and not DAY.match(str(rec["expires"])):
        errs.append(f"expires {rec['expires']!r} is not YYYY-MM-DD")
    if rec.get("source_url") and corroboration_only(domain(rec["source_url"]), allow):
        errs.append(f"{domain(rec['source_url'])} only corroborates: cite it next to a source, not as source_url")
    if "relays" in rec:
        rel = rec["relays"]
        cited = {domain(u) for u in urls(rec)}
        if not (isinstance(rel, dict) and rel and all(k in cited and v in allow for k, v in rel.items())):
            errs.append(f"relays {rel!r} is not {{cited domain: allow-listed domain}}")
        elif (len(origins(rec, allow)) < 2 and not (rec.get("single_source") and rec.get("confidence") == "low")
              and not any((allow.get(domain(u)) or {}).get("type") == "official" for u in urls(rec))):
            errs.append("its sources relay one another, so it rests on one origin: single_source at low confidence")
    for k in ("superseded_by", "supersedes"):
        if k in rec and not (isinstance(rec[k], str) and rec[k].strip()):
            errs.append(f"{k} is not a statement id")
    errs += source_objects(rec)
    errs += hunt_problems(rec)
    from .kbfacts import dated_problems

    errs += dated_problems(rec)
    top = best_cap(rec, allow)
    if top and rec.get("confidence") in CONFIDENCE and CONFIDENCE.index(rec["confidence"]) > CONFIDENCE.index(top):
        errs.append(f"confidence {rec['confidence']} is above what its sources allow ({top})")
    return errs


QUOTE_WORDS = 15  # the licence rule's longest quote (wowstats.analysis.verbatim.QUOTE_MAX)


HUNT_KEYS = ("date", "build", "searched", "found")


def hunt_problems(rec: dict) -> list[str]:
    """Why a record's `hunt` (tools/kb/hunt.py: when another source was last looked for, at which
    client build, what was searched, what kinds were found) is malformed."""
    h = rec.get("hunt")
    if h is None:
        return []
    if not isinstance(h, dict) or set(h) != set(HUNT_KEYS):
        return [f"hunt is not {{{', '.join(HUNT_KEYS)}}}"]
    errs = []
    if not DAY.match(str(h["date"])):
        errs.append(f"hunt.date {h['date']!r} is not YYYY-MM-DD")
    if not isinstance(h["build"], str):
        errs.append("hunt.build is not text")
    for k in ("searched", "found"):
        if not (isinstance(h[k], list) and all(isinstance(x, str) for x in h[k])):
            errs.append(f"hunt.{k} is not a list of text")
    return errs


def source_objects(rec: dict) -> list[str]:
    """Why a record's source objects are malformed: each is {url, date?,
    quote?, query?, result?, covers?, stance?, says?, unquoted?} (wowstats.analysis.kbfacts)."""
    from .kbfacts import SOURCE_KEYS, UNQUOTED

    errs = []
    for i, s in enumerate(rec.get("sources") or []):
        if isinstance(s, str):
            continue
        if not isinstance(s, dict) or not isinstance(s.get("url"), str):
            errs.append(f"sources[{i}] is neither a URL nor an object with a url")
            continue
        if extra := sorted(set(s) - set(SOURCE_KEYS)):
            errs.append(f"sources[{i}] has unknown keys {extra} (type comes from the URL, never written)")
        for k in ("quote", "says", "query", "result", "date"):
            if k in s and not isinstance(s[k], str):
                errs.append(f"sources[{i}].{k} is not text")
        if isinstance(s.get("quote"), str) and len(s["quote"].split()) > QUOTE_WORDS:
            errs.append(f"sources[{i}].quote is {len(s['quote'].split())} words ({QUOTE_WORDS} at most)")
        if "covers" in s and not (isinstance(s["covers"], list) and s["covers"]
                                  and all(isinstance(k, str) for k in s["covers"])):
            errs.append(f"sources[{i}].covers is not a list of value keys")
        if "unquoted" in s and s["unquoted"] not in UNQUOTED:
            errs.append(f"sources[{i}].unquoted {s['unquoted']!r} is not one of {list(UNQUOTED)}")
        if s.get("stance", "agree") not in ("agree", "disagree"):
            errs.append(f"sources[{i}].stance {s['stance']!r} is not agree or disagree")
        if s.get("stance") == "disagree" and not (s.get("says") and (s.get("quote") or s.get("result"))):
            errs.append(f"sources[{i}] disagrees without saying what (says) and quoting it (quote, or a client "
                        "table's result)")
    return errs


def check_file(doc: dict, allow: dict, strict_type: bool = True) -> list[str]:
    """Every refusal in a rules or research file, as "<where>: <why>"."""
    out = []
    for name, r in ((doc.get("rules") or {}) if isinstance(doc, dict) else {}).items():
        errs = check(r, allow, strict_type) if isinstance(r, dict) else ["not an object"]
        out += [f"rule {name}: {e}" for e in errs]
    ends = doc.get("entries") if isinstance(doc, dict) else None
    for key, r in (ends.items() if isinstance(ends, dict) else []):
        # data/kb/endgame.json, the meta's endgame section (wowstats.endgame)
        errs = check(r, allow) if isinstance(r, dict) else ["not an object"]
        if isinstance(r, dict):
            if r.get("status") not in ("open", "announced", "not-open"):
                errs.append(f"status {r.get('status')!r} is not open, announced or not-open")
            if r.get("opens") is not None and not DAY.match(str(r["opens"])):
                errs.append(f"opens {r['opens']!r} is not YYYY-MM-DD")
            if not (r.get("statement") or "").strip():
                errs.append("no statement")
        out += [f"endgame {key}: {e}" for e in errs]
    # data/kb/balance.json, the rules in force as fact rows (wowstats.balance), and
    # data/kb/balance-history.json, the closed ones: sourced like a statement,
    # with their own fields, and one open row per key.
    if isinstance(doc, dict) and isinstance(doc.get("records"), list):
        from wowstats import balance

        for i, r in enumerate(doc["records"]):
            where = f"balance {r.get('id') or i}" if isinstance(r, dict) else f"balance {i}"
            out += [f"{where}: {e}" for e in (balance.problems(r, allow) if isinstance(r, dict)
                                              else ["not an object"])]
        out += balance.file_problems(doc)
    shape = class_guide_shape if isinstance(doc, dict) and doc.get("lane") == "classes" else None
    # A research lane's fact rows, notes and the groups they came from (wowstats.kbrows), and
    # data/kb/research-history.json, the closed rows.
    if isinstance(doc, dict) and any(k in doc for k in ("facts", "notes", "groups")):
        from wowstats import kbrows

        out += kbrows.file_problems(doc, allow)
        for gid, g in (doc.get("groups") or {}).items() if isinstance(doc.get("groups"), dict) else ():
            if shape and isinstance(g, dict):
                out += [f"group {gid}: {e}" for e in shape(g, "statements")]
            if isinstance(g, dict) and g.get("expires") and not DAY.match(str(g["expires"])):
                out.append(f"group {gid}: expires {g['expires']!r} is not YYYY-MM-DD")
    for key in ("statements", "contradictions"):
        for i, r in enumerate(doc.get(key) or []):
            where = f"{key[:-1]} {r.get('id') or i}" if isinstance(r, dict) else f"{key[:-1]} {i}"
            out += [f"{where}: {e}" for e in (check(r, allow) if isinstance(r, dict) else ["not an object"])]
            if isinstance(r, dict) and not (r.get("text") or "").strip():
                out.append(f"{where}: no text")
            if shape and isinstance(r, dict):
                out += [f"{where}: {e}" for e in shape(r, key)]
    # The weekly digests (wowstats.news; `digest` in a pass's own file,
    # `digests` in data/kb/news.json): each line sourced like a statement;
    # an event's day, when it has one, a real day.
    weeks = ([doc.get("digest")] + list(doc.get("digests") or [])) if isinstance(doc, dict) else []
    items = [it for w in weeks if isinstance(w, dict) for it in w.get("items") or []]
    for i, it in enumerate(items):
        where = f"digest {it.get('id') or i}" if isinstance(it, dict) else f"digest {i}"
        if not isinstance(it, dict):
            out.append(f"{where}: not an object")
            continue
        out += [f"{where}: {e}" for e in check(it, allow)]
        if not (it.get("text") or "").strip():
            out.append(f"{where}: no text")
        ev = it.get("event") or {}
        if ev and (not ev.get("key") or not ev.get("name")):
            out.append(f"{where}: an event needs a key and a name")
        if ev.get("starts") and not DAY.match(str(ev["starts"])):
            out.append(f"{where}: starts {ev['starts']!r} is not YYYY-MM-DD")
    # A sourced role build (class-meta: a tank or healer spec's level-60 talents).
    for i, b in enumerate((doc.get("builds") or []) if isinstance(doc, dict) else []):
        where = f"build {i}"
        out += [f"{where}: {e}" for e in (check(b, allow) if isinstance(b, dict) else ["not an object"])]
    for i, q in enumerate(doc.get("open_questions") or []):
        if not isinstance(q, dict) or not (q.get("text") or "").strip():
            out.append(f"open question {i}: no text")
    return out


def class_guide_shape(rec: dict, key: str) -> list[str]:
    """What the class guide (wowstats.classguide, data/kb/research/classes.json)
    needs of a record: its class; a statement also its topic and level range.
    A model statement that replaced one without them (2026-11-22, #99) dropped
    the class's 10-19 talent order from the guide."""
    from wowstats import classguide  # the guide reads the KB, not the other way round

    errs = []
    if rec.get("class") not in classguide.CLASSES:
        errs.append(f"class {rec.get('class')!r} is not one of the guide's classes")
    if key == "statements":
        if rec.get("topic") not in classguide.TOPICS:
            errs.append(f"topic {rec.get('topic')!r} is not one of the guide's topics")
        lv = rec.get("levels")
        if not (isinstance(lv, list) and len(lv) == 2 and all(isinstance(x, int) for x in lv)
                and 1 <= lv[0] <= lv[1] <= classguide.MAX_LEVEL):
            errs.append(f"levels {lv!r} is not [from, to] within 1-{classguide.MAX_LEVEL}")
    return errs


def expired(rec: dict, today) -> bool:
    """Past its `expires` by more than GRACE_DAYS: the loader leaves it out
    and the weekly job (tools/kb/lifecycle.py) drops it."""
    from datetime import date, timedelta

    v = str(rec.get("expires") or "")
    if not DAY.match(v):
        return False
    try:
        return date.fromisoformat(v) + timedelta(days=GRACE_DAYS) < today
    except ValueError:
        return False


def retired_ids(statements: list[dict], today) -> set:
    """The ids the loader leaves out until the weekly job removes them: named
    by another's `supersedes`, naming a present replacement in
    `superseded_by`, or expired."""
    ids = {r.get("id") for r in statements}
    gone = {r["supersedes"] for r in statements if r.get("supersedes")}
    return gone | {r.get("id") for r in statements if (r.get("superseded_by") in ids) or expired(r, today)}


def multi_source(rec: dict, allow: dict) -> str:
    """Why a list item or a build breaks the multi-source rule ("" when it
    holds): two distinct sources, or `single_source` with low confidence, or
    an official page."""
    us = counted(rec, allow)
    if any(source_type(u, allow) == "official" for u in us):
        return ""
    if rec.get("single_source"):
        return "" if rec.get("confidence") == "low" else "single_source but its confidence isn't low"
    if len(us) >= 2 and rec.get("relays") and len(origins(rec, allow)) < 2:
        return "its sources are one origin (one relays the other) and no single_source"
    return "" if len(us) >= 2 else "a list item or build with one source (corroboration excluded) and no single_source"


def is_list_or_build(rec: dict, key: str) -> bool:
    """Whether the multi-source rule applies: `key` is the record's list in
    its file (statements, builds, paths)."""
    return key in ("builds", "paths") or (key == "statements" and rec.get("aspect") in LIST_ASPECTS)
