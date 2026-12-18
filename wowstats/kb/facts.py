"""How the knowledge base states a fact: what holds on a given day, and how
sure it is from its sources together (owner, 2026-12-06).

Dated values. A rule or statement whose truth changes on a known day
carries `dated`, a list of periods: `{"until": "2026-12-09", "value": false}`
holds before that day, `{"from": "2026-12-09", "value": true}` from it on.
A period may also carry `statement` or `text` (the wording for that
period) and `event` / `event_past` ("raids open" / "raids opened"), how the
answer names the change. `in_force(rec, day)` gives the record as it stands
on `day` (the server's clock by default, so a stack started with `--now`
sees its own day): the period's value and wording, `as_of`, and
`next_change` or `since` with the day said in words ("raids open 9 Dec
2026, in 3 days"). The answer flips on its own; nobody edits a flag.

Corroboration. A fact's label and confidence come from its sources, never
from a hand-set field:

- each source's type is its URL's (data/kb/sources.json via
  kbschema.source_type): client (Forever's own client tables), official,
  datamined, guide, press, community, commercial, in that order of
  authority (AUTHORITY);
- a source is a URL, or an object `{url, date, quote}`: `quote` is words
  copied from the page (15 at most); a client-table source carries `query`
  and `result` instead (what was read from which table). `covers` (value
  keys) says it backs only part of the value; `stance: "disagree"` with
  `says` that it says otherwise;
- sources on one site (or one site relaying another, `relays`) are one
  origin: `agree` counts origins, not URLs;
- a lower source never overturns a higher one: a disagreeing source below
  the best agreeing one is listed under `outranked` with its quote; at the
  same rank or above, the fact is disputed;
- the label says it: "client data", "official", "3 guides agree",
  "single guide", "disputed: official vs 2 guides". An official or client
  source with no quote is said to be ("official, unquoted");
- a source checked and found wanting says why instead of a quote:
  `unquoted: "page no longer says this"` (it no longer backs the fact, so
  it is not counted) or `unquoted: "page unreachable"` (counted, labelled
  unquoted). Never a made-up or paraphrased quote.

`serve(rec, allow, day)` is both: what kb_rule, kb_search, kb_get and
static_rule hand out.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from . import schema as kbschema

AUTHORITY = ("client", "official", "datamined", "guide", "press", "community", "commercial")
PLURAL = {"client": "client tables", "official": "official pages", "datamined": "datamined sources",
          "guide": "guides", "press": "press articles", "community": "community sources",
          "commercial": "commercial sites"}
SINGULAR = {"client": "client table", "official": "official page", "datamined": "datamined source", "guide": "guide",
            "press": "press article", "community": "community source", "commercial": "commercial site"}
TOP = ("client", "official")  # a label that names the authority alone
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
PERIOD_KEYS = ("value", "statement", "text")
SOURCE_KEYS = ("url", "date", "quote", "query", "result", "covers", "stance", "says", "unquoted")
NO_LONGER = "page no longer says this"  # checked: the page doesn't back the fact, not counted
UNREACHABLE = "page unreachable"  # couldn't be read: counted, labelled unquoted
UNQUOTED = (NO_LONGER, UNREACHABLE)


def today() -> date:
    """The server's day (UTC), the clock every other dated answer reads."""
    return datetime.now(UTC).date()


def _day(v) -> date | None:
    try:
        return date.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None


def say_day(d: date) -> str:
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def _in_days(n: int) -> str:
    return "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days"


def _ago(n: int) -> str:
    return "today" if n == 0 else "yesterday" if n == 1 else f"{n} days ago"


def _within(p: dict, day: date) -> bool:
    lo, hi = _day(p.get("from")), _day(p.get("until"))
    return (lo is None or lo <= day) and (hi is None or day < hi)


def in_force(rec: dict, day: date | None = None) -> dict:
    """The record as it stands on `day` (today by default); a record
    without `dated` comes back as it is."""
    periods = rec.get("dated")
    if not isinstance(periods, list) or not periods:
        return rec
    day = day or today()
    out = dict(rec)
    cur = next((p for p in periods if isinstance(p, dict) and _within(p, day)), None)
    for k in PERIOD_KEYS:
        if cur is not None and k in cur:
            out[k] = cur[k]
    out["as_of"] = day.isoformat()
    ahead = sorted((d, p) for p in periods if isinstance(p, dict) and (d := _day(p.get("from"))) and d > day)
    if ahead:
        d, p = ahead[0]
        out["next_change"] = {"on": d.isoformat(), "value": p.get("value"),
                              "say": f"{p.get('event') or 'changes'} {say_day(d)}, {_in_days((d - day).days)}"}
    if cur is not None and (d := _day(cur.get("from"))):
        out["since"] = {"on": d.isoformat(),
                        "say": f"{cur.get('event_past') or 'changed'} {say_day(d)}, {_ago((day - d).days)}"}
    return out


def dated_problems(rec: dict) -> list[str]:
    """Why a record's `dated` is malformed ([] when fine or absent)."""
    periods = rec.get("dated")
    if periods is None:
        return []
    if not isinstance(periods, list) or not periods:
        return ["dated is not a list of periods"]
    errs, spans = [], []
    for i, p in enumerate(periods):
        if not isinstance(p, dict):
            errs.append(f"dated[{i}] is not an object")
            continue
        if not any(k in p for k in PERIOD_KEYS):
            errs.append(f"dated[{i}] has no value, statement or text")
        for k in ("from", "until"):
            if k in p and not (kbschema.DAY.match(str(p[k])) and _day(p[k])):
                errs.append(f"dated[{i}].{k} {p[k]!r} is not YYYY-MM-DD")
        if "from" not in p and "until" not in p:
            errs.append(f"dated[{i}] has neither from nor until")
        spans.append((_day(p.get("from")) or date.min, _day(p.get("until")) or date.max))
    if not errs:
        spans.sort()
        for (_, a_hi), (b_lo, _) in zip(spans, spans[1:], strict=False):
            if b_lo < a_hi:
                errs.append("dated periods overlap")
                break
    return errs


# ---------------------------------------------------------------- corroboration


def rank(t: str | None) -> int:
    return AUTHORITY.index(t) if t in AUTHORITY else len(AUTHORITY)


def entries(rec: dict, allow: dict) -> list[dict]:
    """Every cited source as {type, url, date, quote, ...}: the type from
    sources.json (never the record's word), the date and quote the record
    gives for that URL."""
    given = {s["url"]: s for s in rec.get("sources") or [] if isinstance(s, dict) and isinstance(s.get("url"), str)}
    out = []
    for u in kbschema.urls(rec):
        g = given.get(u) or {}
        e = {"type": kbschema.source_type(u, allow) or "unknown", "url": u,
             "date": g.get("date") or (rec.get("date") if u == rec.get("source_url") else None),
             "quote": g.get("quote")}
        for k in ("query", "result", "covers", "stance", "says", "unquoted"):
            if g.get(k):
                e[k] = g[k]
        if kbschema.corroboration_only(kbschema.domain(u), allow):
            e["counted"] = False
        out.append(e)
    return out


def origin(url: str, relays: dict) -> str:
    """One site, whatever its subdomain (news.blizzard.com and
    worldofwarcraft.blizzard.com carry the same article); a numbered forum
    post is its author's own; a relay is the site it relays."""
    post = kbschema.forum_post(url)
    if post:
        return f"{post[0]}/t/{post[1]}/{post[2]}"
    host = relays.get(kbschema.domain(url), kbschema.domain(url))
    return ".".join(host.split(".")[-2:])


def _side(es: list[dict], relays: dict) -> dict[str, str]:
    """{origin: its best type} of a group of sources."""
    by: dict[str, str] = {}
    for e in es:
        o = origin(e["url"], relays)
        if o not in by or rank(e["type"]) < rank(by[o]):
            by[o] = e["type"]
    return by


def _words(side: dict[str, str], alone: bool) -> str:
    """"official", "client data", "single guide", "3 guides agree",
    "3 sources agree (2 guides, 1 community)"; with alone=False the short
    form for a dispute ("2 guides", "1 commercial site")."""
    top = min(side.values(), key=rank)
    if top == "client":
        return "client data"
    if top == "official":
        return "official"
    n = len(side)
    counts: dict[str, int] = {}
    for t in sorted(side.values(), key=rank):
        counts[t] = counts.get(t, 0) + 1

    def one(t: str, k: int) -> str:
        return f"{k} {PLURAL.get(t, t + 's')}" if k > 1 else f"1 {SINGULAR.get(t, t)}"

    if not alone:
        return one(top, n) if len(counts) == 1 else f"{n} sources ({', '.join(one(t, k) for t, k in counts.items())})"
    if n == 1:
        return f"single {SINGULAR.get(top, top)}"
    if len(counts) == 1:
        return f"{n} {PLURAL.get(top, top + 's')} agree"
    return f"{n} sources agree ({', '.join(one(t, k) for t, k in counts.items())})"


def _judge(group: list[dict], relays: dict) -> dict:
    agree = [e for e in group if e.get("stance") != "disagree" and e.get("unquoted") != NO_LONGER]
    dis = [e for e in group if e.get("stance") == "disagree"]
    if not agree:
        return {"label": "no source agrees", "agree": 0, "disputed": bool(dis), "top": None, "confidence": "low"}
    a, d = _side(agree, relays), _side(dis, relays)
    top = min(a.values(), key=rank)
    disputed = bool(d) and rank(min(d.values(), key=rank)) <= rank(top)
    label = _words(a, True)
    if top in TOP and not any(e.get("quote") or e.get("result") for e in agree if e["type"] == top):
        label += ", unquoted"
    if disputed:
        label = f"disputed: {_words(a, False)} vs {_words(d, False)}"
    n = len(a)
    conf = ("low" if disputed else "high" if rank(top) <= rank("datamined") or n >= 3
            else "medium" if n == 2 else "low")
    return {"label": label, "agree": n, "disputed": disputed, "top": top, "confidence": conf}


def corroborate(rec: dict, allow: dict) -> dict:
    """{sources, agree, disagree, outranked, label, confidence}, and
    `labels` per value key when a source covers only part of the value.
    The confidence is the lower of what the sources give and what the
    record states (a writer may know a reason to doubt)."""
    es = entries(rec, allow)
    relays = rec.get("relays") if isinstance(rec.get("relays"), dict) else {}
    counted = [e for e in es if e.get("counted", True)]
    covered = {k for e in counted for k in e.get("covers") or []}
    if covered:
        # Per part of the value: the sources that back the whole, and those that back that part.
        value = rec.get("value")
        keys = sorted(set(value) | covered) if isinstance(value, dict) else sorted(covered) + ["the rest"]
        per = {k: _judge([e for e in counted if not e.get("covers") or k in e["covers"]], relays) for k in keys}
        worst = max(per.values(), key=lambda j: (j["disputed"], rank(j["top"]), -j["agree"]))
    else:
        per, worst = {}, _judge(counted, relays)
    dis = [e for e in counted if e.get("stance") == "disagree"]
    conf = worst["confidence"]
    if rec.get("confidence") in kbschema.CONFIDENCE:
        conf = kbschema.cap(conf, rec["confidence"])
    if (top := kbschema.best_cap(rec, allow)) and conf in kbschema.CONFIDENCE:
        conf = kbschema.cap(conf, top)
    out = {"sources": [e for e in es if e.get("stance") != "disagree"], "agree": worst["agree"],
           "disagree": dis if worst["disputed"] else [], "outranked": [] if worst["disputed"] else dis,
           "label": worst["label"], "confidence": conf}
    if per:
        out["labels"] = {k: j["label"] for k, j in per.items()}
    return out


def serve(rec: dict, allow: dict, day: date | None = None, facts: dict | None = None) -> dict:
    """The record as served: in force on `day`, with its corroboration
    (pass `facts`, corroborate()'s answer, when it is already worked out)."""
    return {**in_force(rec, day), **(facts if facts is not None else corroborate(rec, allow))}


def _day_text(rec: dict) -> str:
    d = _day(str(rec.get("date") or "")[:10])
    return d.isoformat() if d else ""


def _said(rec: dict) -> object:
    """What a version of a fact says: its statement, else its value, its text or its note."""
    return next((rec[k] for k in ("statement", "value", "text", "note", "notes")
                 if rec.get(k) not in (None, "", [], {})), None)


def _first_quote(rec: dict, facts: dict) -> dict:
    """The version's best source with its quote (or a client table's query and result)."""
    es = sorted(facts.get("sources") or [],
                key=lambda e: (rank(e.get("type")), not (e.get("quote") or e.get("result"))))
    e = es[0] if es else {"url": rec.get("source_url"), "type": rec.get("source_type")}
    return {k: e[k] for k in ("type", "url", "quote", "query", "result") if e.get(k)}


def resolve(versions: list[dict], allow: dict, day: date | None = None) -> dict | None:
    """One answer from versions of a fact that may disagree (a rule and its
    other lanes' versions, a tool's own data beside the KB's): the winner by
    authority (AUTHORITY: client tables, official, datamined, guide, press,
    community, commercial), then by how many origins agree, then by date.
    Each version is a record (corroborate() works out its label), or one
    already served. The winner comes back served, with:

    - `outranked`: every version below the winner's authority that says
      otherwise, as a disagreeing source: its type, URL, quote and `says`
      (what it says), plus `lane` / `name`;
    - `conflicts`: versions at the winner's authority that say otherwise
      (a real dispute, the label says so); absent when there is none;
    - `also`: the other versions that say the same (their labels).

    None when there is no version."""
    vs = [v for v in versions if isinstance(v, dict)]
    if not vs:
        return None
    judged = []
    for v in vs:
        f = {k: v[k] for k in ("sources", "agree", "label", "confidence", "disagree", "outranked") if k in v} \
            if "label" in v and "agree" in v else corroborate(v, allow)
        top = min((e.get("type") for e in f.get("sources") or [] if e.get("counted", True)), key=rank, default=None)
        top = top or v.get("source_type")
        judged.append((v, f, top))

    def strength(t):  # a version that says something, undisputed, then authority, then origins agreeing
        return _said(t[0]) is None, bool(t[1].get("disagree")), rank(t[2]), -(t[1].get("agree") or 0)

    best = min(strength(t) for t in judged)
    # Among equals, the newest day (a day is ISO text; an undated version comes last).
    rec, facts, top = max((t for t in judged if strength(t) == best), key=lambda t: _day_text(t[0]))
    out = serve(rec, allow, day, facts)
    said = _said(in_force(rec, day))
    lower, same_rank, also = [], [], []
    for v, f, t in judged:
        if v is rec:
            continue
        theirs = _said(in_force(v, day))
        who = {k: v[k] for k in ("lane", "name") if v.get(k)}
        if theirs is None:  # says nothing: neither for nor against
            continue
        if theirs == said:
            also.append({**who, "label": f.get("label")})
        elif rank(t) > rank(top):
            lower.append({**_first_quote(v, f), "stance": "disagree", "says": theirs, "label": f.get("label"), **who})
        else:
            same_rank.append({**in_force(v, day), **f})
    out["outranked"] = list(out.get("outranked") or []) + lower
    if same_rank:
        out["conflicts"] = same_rank
        out["label"] = f"disputed: {out.get('label')} vs " + ", ".join(str(c.get("label")) for c in same_rank)
    if also:
        out["also"] = also
    return out


def label_problems(rec: dict, allow: dict) -> list[str]:
    """What the refresh's gates refuse in a new or changed record: a source
    object without its quote (or a client source without query and result),
    a record resting on an official or client page that quotes none of them,
    a stored `label` (labels are derived), a stored `agree` that isn't the
    sources' count. A source that says why it has no quote (`unquoted`, one
    of UNQUOTED) passes: its label says so, nothing is claimed unbacked."""
    errs = []
    if "label" in rec:
        errs.append("label is derived from the sources, never stored")
    es = entries(rec, allow)
    for e in es:
        if e["type"] == "client":
            if not (e.get("query") and e.get("result")):
                errs.append(f"{e['url']}: a client-table source needs query and result")
        elif e.get("unquoted") and e.get("quote"):
            errs.append(f"{e['url']}: both a quote and why it has none")
        elif not e.get("quote") and e.get("unquoted") not in UNQUOTED:
            errs.append(f"{e['url']}: no quote from the page")
    t = kbschema.source_type(rec.get("source_url") or "", allow)
    if t in TOP and not any(e["type"] == t and (e.get("quote") or e.get("result") or e.get("unquoted")) for e in es):
        errs.append(f"rests on a {t} source but quotes none: the {t} label would be unbacked")
    if "agree" in rec and rec["agree"] != corroborate(rec, allow)["agree"]:
        errs.append(f"agree {rec['agree']!r} is not its sources' count ({corroborate(rec, allow)['agree']})")
    return errs


def merged_sources(a: dict, b: dict) -> list:
    """The two records' sources as one list, one entry per URL, the richer
    entry (an object with its quote) kept over a bare URL."""
    out: dict[str, object] = {}
    for rec in (a, b):
        for u in kbschema.urls(rec):
            obj = next((s for s in rec.get("sources") or [] if isinstance(s, dict) and s.get("url") == u), None)
            if u not in out or (obj is not None and not isinstance(out[u], dict)):
                out[u] = obj if obj is not None else u
    return list(out.values())
