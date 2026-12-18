"""What's up on Forever, week by week: the weekly knowledge-base pass's
digest (tools/kb/meta.py), and what is coming.

The weekly pass reads the news and announcement feeds (Wowhead's Forever
news, Blizzard's blue posts, the guides the KB cites) and writes
data/kb/research/meta-<date>.json: the statements it proposes and, under
`digest`, that week's news, one line per item in our own words with its
category, the day it was said, its source and who it concerns (classes,
levels, roles). An item that announces something to come carries an
`event`: its name, the day it starts when one was announced (`starts`, else
null: "announced, no date"), the window when only that was given ("winter
2026"), what it changes, and the preparation the knowledge base can source
(`prep`: statement ids, a quest to start with). One pipeline: the digests
are the history, the upcoming events and the prep gaps derive from them, and
the class statements of the same lane feed the class meta (wow_forever_coach.classmeta).

The weekly job (tools/kb/lifecycle.py) then folds that file: its statements
into their lanes, its digest into data/kb/news.json (`digests`), which keeps
the newest 8 weeks; an older week keeps only its items announcing an event
still to come (live_event), the rest goes to one line in
data/kb/digest-history.json. Git keeps every week in full. An event
drops off by itself: a dated one once its day is past, an undated one once
its window ends, or UNDATED_DAYS after it was last mentioned. Mentions of the
same event (its `key`) merge (merged): a newer one moves the day, but only
one that brings prep or effects restates what the event is.

Nothing here is ours but the wording: no date is guessed (the weekly pass
keeps a `starts` only when the item names that day), and the pages show
actions and dates only; sources stay in the data and the MCP.

Apart from the news, `community`: what players are saying that week
(data/kb/community.json, tools/kb/community.py): the official forums' and
r/wowforever's busiest threads, each a title, a link, a day, counts and one
line in our own words. Opinions only: they never feed the events, their
dates, the prep or the class meta.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

from wow_forever_coach import favor, forever
from wow_forever_coach.kb import statements as kbstatements

from . import classguide, kbcache, kbrows
from .kb import api
from .links import wowhead_url

CATEGORIES = ("opening", "phase", "event", "patch", "hotfix", "class", "meta", "known-issue", "pvp", "economy",
              "announcement")
ROLES = ("tank", "healer", "dps")
PREP_KINDS = ("attunement", "resistance", "consumables", "gear", "reputation", "other")
# Prep gaps (the full view's "What to change", the MCP) for events this
# close; the card's one line (also on /zogzog/) for events closer still.
NEAR_DAYS = 28
SOON_DAYS = 14
# How far below an event's level a character still gets its prep: an
# attunement chain starts in the 50s for a level-60 raid.
PREP_LEVELS = 10
UNDATED_DAYS = 120
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# When an announced window ends, to drop an undated event once it is past
# (never shown as a date).
WINDOW_END = {"winter": (3, 20), "spring": (6, 20), "summer": (9, 22), "autumn": (12, 20), "fall": (12, 20),
              "early": (6, 30), "late": (12, 31)}
CITE = ("source_url", "sources", "source_type", "author", "date", "confidence", "last_verified", "statements")


def _today(today: date | None) -> date:
    return today or datetime.now(UTC).date()


def _day(v) -> date | None:
    v = str(v or "")[:10]
    try:
        return date.fromisoformat(v) if DAY.match(v) else None
    except ValueError:
        return None


def window_end(window: str | None) -> date | None:
    """The last day of an announced window ("winter 2026": the next March),
    None when it names none we can read."""
    m = re.search(r"\b(winter|spring|summer|autumn|fall|early|late)\b\D*(\d{4})", str(window or ""), re.I)
    if m:
        word, year = m.group(1).lower(), int(m.group(2))
        mo, d = WINDOW_END[word]
        return date(year + (1 if word == "winter" else 0), mo, d)
    m = re.fullmatch(r"\s*(\d{4})\s*", str(window or ""))
    return date(int(m.group(1)), 12, 31) if m else None


# ------------------------------------------------------------------ the digests


def weeks(today: date | None = None) -> list[dict]:
    """Every week's digest, newest first: {week, from, items}; ahead of them the official statements dated after
    the newest digest (official_since), when there are any."""
    from . import classmeta

    out = {}
    for lane in classmeta.lanes()["weekly"]:
        for d in [lane.get("digest") or {}] + list(lane.get("digests") or []):
            if d.get("items") and _day(d.get("week")):
                out[d["week"]] = {"week": d["week"], "from": d.get("from"), "items": list(d["items"])}
    ws = sorted(out.values(), key=lambda w: w["week"], reverse=True)
    newest = _day(ws[0]["week"]) if ws else None
    late = official_since(newest, today) if newest else None
    return [late, *ws] if late else ws


OFFICIAL_WEEK_NOTE = ("Blizzard's own statements dated after the newest weekly digest, from the knowledge base's "
                      "daily official pass: one item per post, day and class, in the statements' words.")


# An official item on the page names its first few changes, then how many more: a post of 30 changes was one
# 900-character line (the card's screenshots, 2026-12-09). The whole list rides in `changes` (MCP).
OFFICIAL_SHOWN = 4
CRAFTS = ("Alchemy", "Blacksmithing", "Enchanting", "Engineering", "Leatherworking", "Tailoring", "Jewelcrafting",
          "Cooking", "First Aid", "Fishing", "Mining", "Herbalism", "Skinning")
GATHERING = {"Fishing", "Mining", "Herbalism", "Skinning", "Cooking", "First Aid"}


def _day_name(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d.day} {d:%b}"


def official_since(after: date, today: date | None = None) -> dict | None:
    """The news the weekly digest hasn't folded yet (the eval of 2026-12-09: `news since=2026-12-05` gave 0
    items while the 7 and 8 Dec hotfixes were in the knowledge base): the official fact rows (kbrows.facts,
    source_type official) and the dated profession rules (favor-rules.json `since`) after `after`, up to today,
    as one week of digest items: one item per day (its posts' urls in `source_urls`), its changes kept by class
    (`by_class`: the row's classes, else its spell's or talent's; a spell or talent no table places under ""),
    the crafting rules apart (`craft`: writs and patterns concern any
    crafter) and the rest (`general`). digest() says it for a character (official_view). None when none."""
    day, upto = after.isoformat(), _today(today).isoformat()
    posts: dict[tuple, dict] = {}

    def post(when: str, url: str) -> dict:
        p = posts.setdefault(when, {"by_class": {}, "craft": [], "general": [], "urls": []})
        if url not in p["urls"]:
            p["urls"].append(url)
        return p

    for r in kbrows.facts():
        when = str(r.get("valid_from") or "")[:10]
        if r.get("source_type") != "official" or not (day < when <= upto) or not r.get("effect") \
                or not r.get("source_url"):
            continue
        info = kbrows.subject_info(r["subject"]) or {}
        # A class's spell or talent the client tables don't place (Judgement of Fury) is some class's, never
        # the viewer's for sure: counted with the other classes', under "".
        own = info.get("class") or ("" if info.get("kind") in ("spell", "talent") else None)
        classes = ((r.get("applies_to") or {}).get("classes")) or ([own] if own is not None else [])
        line = f"{kbrows.subject_name(r['subject'])}: {str(r['effect']).strip().rstrip('.')}"
        p = post(when, r["source_url"])
        for c in classes:
            p["by_class"].setdefault(classguide.token(c) or str(c).upper() if c else "", []).append(line)
        if not classes:
            p["general"].append(line)
    for _key, rule in sorted((favor.rules() or {}).items()):
        when = str((rule or {}).get("since") or "")[:10] if isinstance(rule, dict) else ""
        if not (day < when <= upto):
            continue
        src = next(iter(rule.get("sources") or []), {})
        if not src.get("url"):
            continue  # a news item names its source
        says = [x.get("says") or x.get("quote") for x in rule.get("sources") or [] if x.get("says") or x.get("quote")]
        p = post(when, src["url"])
        p["craft"] += [str(x).strip().rstrip(".") for x in says] or [str(rule.get("what") or "").strip().rstrip(".")]
    items = []
    for when, p in sorted(posts.items(), reverse=True):
        by_class = {c: list(dict.fromkeys(v)) for c, v in sorted(p["by_class"].items())}
        craft, general = list(dict.fromkeys(x for x in p["craft"] if x)), list(dict.fromkeys(p["general"]))
        changes = [*craft, *general, *(f"{c.title() or 'Class'}: {x}" for c, v in by_class.items() for x in v)]
        item = {"id": f"official-{when}", "category": "hotfix", "title": f"Hotfixes of {_day_name(when)}",
                "changes": changes, "by_class": by_class, "craft": craft, "general": general, "date": when,
                "source_url": p["urls"][0], "source_urls": p["urls"],
                "source_type": "official", "confidence": "high", "scope": "forever",
                "last_verified": upto, "classes": [], "roles": [], "author": "Blizzard staff", "official": True}
        items.append({**item, **official_view(item, None)})
    if not items:
        return None
    items.sort(key=lambda it: it["date"], reverse=True)
    return {"week": items[0]["date"], "from": (after + timedelta(days=1)).isoformat(), "items": items,
            "official_only": OFFICIAL_WEEK_NOTE}


def official_view(it: dict, w: dict | None) -> dict:
    """An official post's text and `for_you` for a character (w: who()): its class's changes, then the ones
    naming its professions (the crafting rules for any crafter), then the rest, OFFICIAL_SHOWN of them, the
    other classes' changes counted at the end. It concerns the character only when one of them is its class's
    or names its profession: a PvP or another class's change is no badge (owner, 2026-12-09)."""
    cls = (w or {}).get("class")
    mine = list(it["by_class"].get(cls, [])) if cls else []
    profs = {p for p in (w or {}).get("professions") or ()}
    crafter = bool(profs - GATHERING)
    general = it["general"]

    def names_mine(line: str) -> bool:
        return any(p in line for p in profs)

    tied = [*(it["craft"] if crafter else []), *(x for x in general if names_mine(x))]
    rest = [*([] if crafter else it["craft"]), *(x for x in general if not names_mine(x))]
    shown = [*mine, *tied, *rest]
    others = sorted(c for c in it["by_class"] if not cls or c != cls)
    n_other = sum(len(it["by_class"][c]) for c in others)
    text = "; ".join(shown[:OFFICIAL_SHOWN])
    more = len(shown) - OFFICIAL_SHOWN
    named = [c.title() for c in others if c]
    tail = [f"{more} more change{'s' if more > 1 else ''}" if more > 0 else None,
            f"{n_other} for other classes" + (f" ({', '.join(named)})" if named else "") if n_other else None]
    tail = [x for x in tail if x]
    if tail:
        text = (text + "; " if text else "") + ", and ".join(tail)
    title = it["title"] + (f": {cls.title()}" if mine else "")
    return {"text": (text[:1].upper() + text[1:] + ".") if text else "", "title": title,
            "for_you": bool(mine or tied) if w else None}


def who(char: dict | None) -> dict | None:
    """{class, level, role, faction} from a character header-like dict
    (class, level, spec, faction), or None."""
    if not char:
        return None
    cls = classguide.token(char.get("class"))
    lv = char.get("level")
    lv = int(lv) if isinstance(lv, int | float) else None
    from . import classmeta

    spec = classmeta.spec_name(cls, char.get("spec")) if cls else None
    role = (classmeta.role(cls, spec) or "dps") if spec else None
    profs = {str(p.get("name") if isinstance(p, dict) else p).title() for p in char.get("professions") or []
             if (p.get("name") if isinstance(p, dict) else p)}
    return {"class": cls, "level": lv, "spec": spec, "role": role,
            "faction": str(char.get("faction") or "").title() or None, "professions": profs & set(CRAFTS)}


def relevance(item: dict, w: dict | None) -> int:
    """How much an item (or an event) concerns a character: 0 when it doesn't,
    else higher for its class, its level range, its role. An item for
    everyone counts 1."""
    if not w:
        return 0
    classes = [classguide.token(c) for c in item.get("classes") or [] if classguide.token(c)]
    roles = [r for r in item.get("roles") or [] if r in ROLES]
    lv = item.get("levels")
    score = 1
    if classes and w.get("class"):
        if w.get("class") not in classes:
            return 0
        score += 3
    if roles and w.get("role"):
        if w["role"] not in roles:
            return 0
        score += 2
    if lv and w.get("level") is not None:
        lo, hi = lv[0], lv[1]
        if not lo - (PREP_LEVELS if item.get("event") else 0) <= w["level"] <= hi:
            return 0
        score += 2
    faction = str(item.get("faction") or "").title()
    if faction and w.get("faction") and faction != w["faction"]:
        return 0
    return score + (1 if item.get("event") else 0)


def _public(it: dict, cite: bool) -> dict:
    keep = ("id", "category", "title", "text", "changes", "classes", "levels", "roles", "faction")
    out = {k: it[k] for k in keep if it.get(k) not in (None, "", [])}
    out["date"] = (_day(it.get("date")) or None) and str(it["date"])[:10]
    if it.get("event"):
        out["event"] = {k: it["event"].get(k) for k in ("key", "name", "starts", "window")}
    if cite:
        out.update({k: it[k] for k in CITE if it.get(k) not in (None, "", [])})
    return out


def digest(chars: list[dict] | None = None, since: str | None = None, week: str | None = None,
           cls=None, level: int | None = None, role: str | None = None, cite: bool = False,
           today: date | None = None, category: str | None = None, only_mine: bool = False) -> dict:
    """One week's news (the newest, or `week`), or every item said since a
    day: the items concerning the given characters first (class, level, role),
    then the rest, each newest first; and the earlier weeks there are.
    `community`: what players said that week, apart (never news).

    chars: header-like dicts (class, level, spec, faction); cls/level/role
    filter instead, keeping only what concerns them. category: only that
    category ("community": only what players said; "pvp": the PvP items and
    every class change, the class filter ranking them, never dropping one). only_mine: keep only what
    concerns the first of `chars` (the one the page is for; the others rank
    what is left); an item another class or level range is the subject of goes.
    An item another one `supersedes` (names by its id) is never
    shown: the later item is the news now."""
    if category and category not in (*CATEGORIES, "community"):
        raise ValueError(f"unknown category {category!r}")
    ws = weeks(today)
    if not ws:
        said = community(since=since, week=week, chars=chars, cls=cls, today=today) \
            if category in (None, "community") else []
        return {"available": bool(said), "why": "No weekly news yet: the knowledge base's weekly pass hasn't run.",
                "weeks": [], "items": said if category == "community" else [],
                "community": [] if category == "community" else said, "upcoming": []}
    if since and _day(since):
        pick = [w for w in ws if w["week"] >= since]
        items = [it for w in pick for it in w["items"] if (str(it.get("date") or "")[:10] >= since)]
        shown = {"week": None, "since": since}
    else:
        w = next((x for x in ws if x["week"] == week), ws[0])
        items = list(w["items"])
        shown = {"week": w["week"], "from": w.get("from")}
    whos = [x for x in (who(c) for c in chars or []) if x]
    if cls or level or role:
        f = {"class": classguide.token(cls), "level": level, "role": role, "faction": None}
        if cls and not f["class"]:
            raise ValueError(f"unknown class {cls!r}")
        # PvP is fought against every class: the class asked ranks the changes, it doesn't drop the others'.
        keep = {**f, "class": None} if category == "pvp" else f
        if any(v is not None for v in keep.values()):
            items = [it for it in items if _filter(it, keep)]
        whos = whos or [f]
    # `supersedes`: the id of the item replaced (the key the KB's statements use).
    replaced = {it["supersedes"] for w in ws for it in w["items"] if it.get("supersedes")}
    if only_mine and whos:
        items = [it for it in items if (official_view(it, whos[0])["for_you"] if it.get("official")
                                        else relevance(it, whos[0]) > 0)]
    seen, uniq = set(), []
    for it in items:
        k = it.get("id") or it.get("text")
        if k not in seen and k not in replaced:
            seen.add(k)
            uniq.append(it)
    ranked = sorted(uniq, key=lambda it: str(it.get("date") or ""), reverse=True)
    ranked.sort(key=lambda it: -max([relevance(it, x) for x in whos] or [0]))
    def score(it: dict) -> int:
        if it.get("official"):  # a post's changes for this character (official_view): its own, else none
            return max([5 if official_view(it, x)["for_you"] else 0 for x in whos] or [0])
        return max([relevance(it, x) for x in whos] or [0])

    ranked.sort(key=lambda it: -score(it))
    rows = []
    for it in ranked:
        if it.get("official"):
            view = official_view(it, whos[0] if whos else None)
            rows.append({**_public({**it, **view}, cite), "for_you": view["for_you"]})
            continue
        r = max([relevance(it, x) for x in whos] or [0])
        # It concerns the character when nothing in it rules the character out: an item for every class
        # (the 1 Dec outdoor damage hotfix) concerns a priest as much as a priest's change does; the
        # score still puts the ones aimed at the character first.
        rows.append({**_public(it, cite), "for_you": r > 0 if whos else None})
    said = community(since=since, week=shown.get("week") if week else None, chars=chars, cls=cls, today=today) \
        if category in (None, "community") else []
    if category == "community":
        rows, said = said, []
    elif category == "pvp":
        rows = [r for r in rows if pvp_relevant(r)]
    elif category:
        rows = [r for r in rows if r.get("category") == category]
    return {"available": True, **shown, "weeks": [{"week": x["week"], "from": x.get("from"), "n": len(x["items"])}
                                                  for x in ws],
            "items": rows, "community": said, "upcoming": upcoming(today=today, chars=chars, cite=cite)}


# ------------------------------------------------------------------ what players say

COMMUNITY_SOURCES = {"forums-us": "Blizzard forums (US)", "forums-eu": "Blizzard forums (EU)",
                     "reddit": "r/wowforever"}
COMMUNITY_MAX = 5
# A community week shown with the newest digest when it is this recent.
COMMUNITY_FRESH_DAYS = 14


def community_weeks() -> list[dict]:
    """Every stored week of what players said, newest first: {week, from, items}."""
    from . import classmeta

    doc = classmeta._read("community.json")
    out = [w for w in doc.get("weeks") or [] if _day(w.get("week")) and w.get("items")]
    return sorted(out, key=lambda w: w["week"], reverse=True)


def community(week: str | None = None, since: str | None = None, chars: list[dict] | None = None,
              cls=None, today: date | None = None) -> list[dict]:
    """What players are saying: the week's threads (the newest week when it is
    under COMMUNITY_FRESH_DAYS old, else `week`'s), or every one since a day;
    the most discussed first, those naming the characters' class marked
    for_you. At most COMMUNITY_MAX. Never a fact: no event, no date of one."""
    ws = community_weeks()
    if since:
        rows = [it for w in ws for it in w["items"] if str(it.get("date") or "") >= since]
    elif week:
        rows = next((list(w["items"]) for w in ws if w["week"] == week), [])
    else:
        newest = ws[0] if ws else None
        fresh = newest and _day(newest["week"]) >= _today(today) - timedelta(days=COMMUNITY_FRESH_DAYS)
        rows = list(newest["items"]) if fresh else []
    whos = [x for x in (who(c) for c in chars or []) if x and x.get("class")]
    want = classguide.token(cls) if cls else None
    out = []
    for it in rows:
        classes = [classguide.token(c) for c in it.get("classes") or [] if classguide.token(c)]
        if want and classes and want not in classes:
            continue
        mine = bool(classes) and any(w["class"] in classes for w in whos)
        row = {k: it[k] for k in ("id", "title", "text", "url", "date", "replies", "likes") if it.get(k) is not None}
        row.update(category="community", where=COMMUNITY_SOURCES.get(it.get("source"), "players"),
                   classes=classes, for_you=mine if whos else None)
        out.append(row)
    out.sort(key=lambda r: -int(bool(r.get("for_you"))))
    return out[:COMMUNITY_MAX]


# The categories that carry class changes: in PvP each is a change to a class the player fights or plays.
CLASS_CHANGES = ("class", "hotfix", "patch")


def pvp_relevant(it: dict) -> bool:
    """An item a PvP question needs: a PvP item, or a change to a class (the player's own or one it fights;
    exam q7 lost the rogue buffs and the hunter cut to a pvp-only filter)."""
    return it.get("category") == "pvp" or (it.get("category") in CLASS_CHANGES and bool(it.get("classes")))


def _filter(it: dict, f: dict) -> bool:
    """A filter keeps what concerns it, and the items for everyone."""
    return relevance(it, {k: v for k, v in f.items() if v is not None}) > 0


# ------------------------------------------------------------------ what's coming


# When an event happens (a newer mention may move it) and what it is (only a
# mention with something to prepare or an effect may restate it).
WHEN = ("starts", "window", "levels", "status")
WHAT = ("name", "changes", "prep", "effects")


def _rich(ev: dict) -> bool:
    return bool(ev.get("prep") or ev.get("effects"))


def merged() -> dict[str, tuple[str, dict, dict]]:
    """{key: (last said, source item, event)}: every mention of an event,
    oldest first, folded into one. A mention's non-empty `starts`, `window`,
    `levels` and `status` win; its name, changes, prep and effects only when
    it carries prep or effects itself, or the event has none yet. An empty
    field never erases. On 2026-11-23 a one-line re-mention of the raid
    opening ("First raid tier opens", no prep) replaced the curated record
    and every level-60 character lost the Onyxia attunement move. The
    source item (its text, category, who it concerns, its citation) is the
    mention the description came from; `said` is the latest day it was
    mentioned (UNDATED_DAYS counts from there)."""
    out: dict[str, tuple[str, dict, dict]] = {}
    for w in sorted(weeks(), key=lambda w: w["week"]):
        for it in w["items"]:
            ev = it.get("event")
            if not ev or not ev.get("key") or not ev.get("name"):
                continue
            day = str(_day(it.get("date")) or _day(w["week"]))
            if ev["key"] not in out:
                out[ev["key"]] = (day, it, dict(ev))
                continue
            said, src, cur = out[ev["key"]]
            restates = _rich(ev) or not _rich(cur)
            cur.update({k: ev[k] for k in WHEN + (WHAT if restates else ()) if ev.get(k) not in (None, "", [])})
            out[ev["key"]] = (max(said, day), it if restates else src, cur)
    return out


def events(today: date | None = None) -> list[dict]:
    """Every event still to come, soonest first (undated ones last), its
    mentions merged by `merged`: {key, name, starts, window, when, in_days,
    changes, effects, prep, levels, roles, classes, category} plus its
    source fields."""
    today = _today(today)
    out = []
    for key, (wk, it, ev) in merged().items():
        if ev.get("status") in ("cancelled", "done"):
            continue
        starts = _day(ev.get("starts"))
        if starts:
            if starts < today:
                continue
            n = (starts - today).days
            when = _short(starts)
        else:
            end = window_end(ev.get("window"))
            said = _day(wk) or today
            if (end and end < today) or (not end and said + timedelta(days=UNDATED_DAYS) < today):
                continue
            n = None
            when = f"announced for {ev['window']}, no date" if ev.get("window") else "announced, no date"
        out.append({"key": key, "name": ev["name"], "starts": starts.isoformat() if starts else None,
                    "window": ev.get("window") or None, "when": when, "in_days": n,
                    "changes": ev.get("changes") or it.get("text"), "effects": ev.get("effects") or [],
                    "prep": ev.get("prep") or [], "category": it.get("category"),
                    "levels": ev.get("levels") or it.get("levels"), "roles": it.get("roles") or [],
                    "classes": it.get("classes") or [], "faction": it.get("faction"), "event": True,
                    **{k: it[k] for k in CITE if it.get(k) not in (None, "", [])}})
    return sorted(out, key=lambda e: (e["in_days"] is None, e["in_days"] or 0, e["name"]))


def live_event(item: dict, week, today: date | None = None) -> bool:
    """A digest item announcing an event still to come, by events()'s rules:
    a dated one until its day, an undated one until its window ends or
    UNDATED_DAYS after it was said. The weekly job keeps these past the
    digest window (tools/kb/lifecycle.py)."""
    ev = item.get("event") or {}
    if not ev.get("key") or not ev.get("name") or ev.get("status") in ("cancelled", "done"):
        return False
    today = _today(today)
    starts = _day(ev.get("starts"))
    if starts:
        return starts >= today
    end = window_end(ev.get("window"))
    said = _day(item.get("date")) or _day(week) or today
    return (end >= today) if end else said + timedelta(days=UNDATED_DAYS) >= today


def _short(d: date) -> str:
    return f"{d.day} {d.strftime('%b')}"


def upcoming(today: date | None = None, chars: list[dict] | None = None, char: dict | None = None,
             spec=None, cite: bool = False) -> list[dict]:
    """The events to come, those concerning the character(s) first, each with
    what it changes for the character's class (`for_you`, the effects naming
    it). Sources only with cite."""
    whos = [x for x in (who(c) for c in ([char] if char else []) + list(chars or [])) if x]
    rows = []
    for e in events(today):
        audience = [w for w in whos if relevance(e, w)]
        fx = [f["text"] for f in e["effects"] if any(_effect_for(f, w) for w in audience)]
        row = {k: e[k] for k in ("key", "name", "starts", "window", "when", "in_days", "changes", "category",
                                 "levels")}
        row["for_you"] = fx
        row["concerns_you"] = bool(audience) if whos else None
        if cite:
            row.update({k: e[k] for k in CITE if e.get(k) not in (None, "", [])})
            row["effects"] = e["effects"]
        rows.append(row)
    return sorted(rows, key=lambda row: not row["concerns_you"])


def _effect_for(f: dict, w: dict) -> bool:
    classes = [classguide.token(c) for c in f.get("classes") or []]
    roles = f.get("roles") or []
    faction = f.get("faction")
    return ((not classes or w.get("class") in classes) and (not roles or not w.get("role") or w["role"] in roles)
            and (not faction or w.get("faction") == faction.title()))


def soon_line(cls, spec, level, today: date | None = None) -> str | None:
    """One line for the card (and /zogzog/): the nearest event within
    SOON_DAYS that concerns this class at this level. From the class, spec
    and level only."""
    w = who({"class": cls, "spec": spec, "level": level})
    for e in events(today):
        if e["in_days"] is None or e["in_days"] > SOON_DAYS:
            continue
        if relevance(e, w) > 0:
            return f"Coming {e['when']}: {e['name']}."
    return None


# ------------------------------------------------------------------ prep gaps


def prep_gaps(char: dict, spec=None, today: date | None = None, n: int = 3) -> list[dict]:
    """What to get ready for the events within NEAR_DAYS that concern the
    character: each a move (what, where, what blocks it, the next step).
    Advice: never part of a score.

    char: header-like (class, level, spec, faction)."""
    from . import classmeta

    w = who({**char, **({"spec": spec} if spec else {})})
    if not w or w.get("level") is None:
        return []
    out = []
    for e in events(today):
        if e["in_days"] is None or e["in_days"] > NEAR_DAYS or relevance(e, w) <= 0:
            continue
        need = (e.get("levels") or [None])[0]
        for p in e["prep"]:
            if p.get("faction") and w.get("faction") and p["faction"].title() != w["faction"]:
                continue
            if not _effect_for(p, w):
                continue
            gap = {"kind": "prep", "link": "#meta", "weight": 2, "advice": True, "event": e["key"],
                   "in_days": e["in_days"], "when": e["when"],
                   "title": f"Before {e['name']} ({e['when']}): {p.get('what') or p.get('kind')}"}
            texts = [t for t in (statement_text(sid) for sid in p.get("statements") or []) if t]
            blockers = []
            q = forever.quest(p["quest_id"]) if p.get("quest_id") else None
            # A quest's own minimum is the level that blocks it, never the
            # event's (sam-dumont/wow-mcp#662: the Onyxia chain starts in the 40s, not at 60).
            if not q and need and w["level"] < need:
                blockers.append(f"level {need} (you are {w['level']})")
            if q:
                gap["quest"] = {"name": q["name"], "url": wowhead_url("quest", int(p["quest_id"])),
                                "zone": q.get("zone")}
                if q.get("min_level") and w["level"] < q["min_level"]:
                    blockers.append(f"level {q['min_level']} for its first quest (you are {w['level']})")
                # The giver's place when the KB names it: a quest's zone is
                # where the game files it (Blood and Thunder: Blackrock
                # Spire), not where it is picked up (Kargath, Badlands).
                at = p.get("where") or q.get("zone")
                gap["where"] = f"{q['name']}" + (f" from {at}" if p.get("where") else f" in {at}" if at else "")
                gap["action"] = p.get("next") or f"Pick up {gap['where']}."
            else:
                gap["where"] = p.get("where")
                gap["action"] = p.get("next")
            if p.get("kind") == "consumables" and not texts:
                rows = classmeta.statements(w["class"], "consumables", classmeta.meta_spec(w["class"], w.get("spec")),
                                            max(w["level"], need or w["level"]))
                texts = [r["text"] for r in rows[:3]]
                if not texts:
                    continue
            if p.get("blocker"):
                blockers.append(p["blocker"])
            gap["detail"] = " ".join(texts[:3]) or None
            gap["blocker"] = "; ".join(blockers) or None
            out.append(gap)
    return out[:n]


_index: dict[str, dict] = {}
kbcache.register(_index.clear)


def statement(sid: str) -> dict | None:
    """A research statement by id (data/kb/research/*.json)."""
    from . import classmeta

    if not _index:
        for n in api.names("research/"):
            if not n.endswith(".json"):
                continue
            for s in kbstatements.with_statements(classmeta._read(n)).get("statements") or []:
                if s.get("id"):
                    _index[s["id"]] = s
    return _index.get(sid)


def statement_text(sid: str) -> str | None:
    return (statement(sid) or {}).get("text")
