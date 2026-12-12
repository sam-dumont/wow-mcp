"""The class guide: how to level each class on Forever, for any character
of that class at its level.

Two inputs, both in data/:

- `kb/research/classes.json`, the knowledge base's `classes` lane: sourced
  statements per class and topic (spec, talents, stats, spells, solo,
  dungeon, quests, mistakes, respec, habit), each with its `levels`, its
  source, type, date, confidence and scope (wowstats.analysis.kbschema), the
  contradictions between sources, and one talent path per class (`paths`:
  a pick per level from 10 to 60, checked against Forever's current trees by
  tests/test_classguide.py);
- `class-reference.json` (tools/class_reference/export.py): the class
  trainers, what they teach at each level and Forever's talent names.

`guide()` is the MCP's answer (everything, with citations); `block()` is the
character page's short "your class at level N" (actions only: what to
train and where, the next talent points, a habit or two). Neither says
where the character is: trainers come race capital first, then the other
capitals of its side, in the data's order.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from . import kbcache
from .ahsource import price_text
from .kb import api
from .links import wowhead_url

_HERE = Path(__file__).resolve().parent
DATA_DIRS = (_HERE / "data", _HERE.parent / "data")
CLASSES = ("WARRIOR", "PALADIN", "HUNTER", "ROGUE", "PRIEST", "SHAMAN", "MAGE", "WARLOCK", "DRUID")
TOPICS = ("spec", "talents", "stats", "spells", "solo", "dungeon", "quests", "mistakes", "respec", "habit")
BRACKETS = ((1, 9), (10, 19), (20, 29), (30, 39), (40, 49), (50, 60))
MAX_LEVEL = 60
REFERENCE_LABEL = ("reference: a median over the guides, no single guide's order (a guide can take a talent "
                   "earlier, later or never: reference_guides; a guide's own level order is on its page, not "
                   "kept here). Not the points this character can or should spend: the rules of the trees are "
                   "the client's, see wowstats.talentgen.legal_space")
# The capitals (uiMap ids) and the side each belongs to; Zephras Isle is the
# Skyborne's home and trains both sides.
CAPITALS = {1453: "A", 1455: "A", 1457: "A", 1454: "H", 1456: "H", 1458: "H"}
SKYBORNE_HOME = 2521
RACE_HOME = {"human": 1453, "dwarf": 1455, "gnome": 1455, "nightelf": 1457, "orc": 1454, "troll": 1454,
             "tauren": 1456, "undead": 1458, "scourge": 1458, "forsaken": 1458, "skyborne": SKYBORNE_HOME}
# The race masks of the training lists: bit 2^(ChrRaces id - 1).
RACE_BIT = {"human": 1, "orc": 2, "dwarf": 4, "nightelf": 8, "undead": 16, "scourge": 16, "forsaken": 16,
            "tauren": 32, "gnome": 64, "troll": 128}
SKYBORNE_BITS = {"alliance": 2 ** 32, "horde": 2 ** 33}  # PlayableRaceBit 32 and 33 (ChrRaces 95, 96)
SIDES = {"alliance": "A", "horde": "H"}

_lock = threading.Lock()
_cache: dict = {}


def _data_file(name: str) -> Path | None:
    for d in DATA_DIRS:
        p = d / name
        if p.exists():
            return p
    return None


kbcache.register(_cache.clear)


def _load(key: str, name: str) -> dict:
    with _lock:
        if key not in _cache:
            p = _data_file(name)
            try:
                _cache[key] = json.loads(p.read_text(encoding="utf-8")) if p else {}
            except (OSError, ValueError):
                _cache[key] = {}
        return _cache[key]


def reference() -> dict:
    """data/class-reference.json with Forever's prices laid over it. Its own
    prices are Classic's (Polestar's training lists); the server's changed
    on 3 Nov 2026. Where data/class-prices-forever.json has the spell,
    `cost_copper` is that price, before a reputation discount (`cost_from`
    "forever"), and `classic_copper` keeps the old one; else `cost_from` is
    "classic": an upper bound in practice, said as such where it is shown.
    A rank in the file's `unverified` keeps Method's price with `unverified`
    saying why: players measured another price and no client or ForeverDB
    data has one (Dire Bear Form)."""
    ref = _load("ref", "class-reference.json")
    pfile = _load("prices", "class-prices-forever.json")
    prices = pfile.get("classes") or {}
    doubts = pfile.get("unverified") or {}
    with _lock:
        if not ref.get("_priced"):
            for cls, c in (ref.get("classes") or {}).items():
                mine, doubt = prices.get(cls) or {}, doubts.get(cls) or {}
                for rows in (c.get("spells") or {}).values():
                    for s in rows:
                        if s.get("cost_copper") is not None:
                            s["classic_copper"] = s["cost_copper"]
                            s["cost_from"] = "classic"
                        if str(s.get("id")) in mine:
                            s["cost_copper"], s["cost_from"] = mine[str(s["id"])], "forever"
                            if str(s["id"]) in doubt:
                                s["unverified"] = doubt[str(s["id"])]
            ref["_priced"] = True
    return ref


def prices_source() -> dict:
    """Where Forever's prices come from ({site, url, read, ...}); {} without the file."""
    return _load("prices", "class-prices-forever.json").get("_source") or {}


def lane() -> dict:
    """The classes lane, its statements the groups of its fact rows and notes (wowstats.kbrows)."""
    from . import kbrows

    with _lock:
        view = _cache.get("lane_view")
    if view is None:
        doc = api.document("research/classes.json")
        view = kbrows.with_statements(doc if isinstance(doc, dict) else {})
        with _lock:
            _cache["lane_view"] = view
    return view


def _letters(v) -> str:
    return "".join(c for c in str(v or "").lower() if c.isalpha())


def token(cls) -> str | None:
    t = _letters(cls).upper()
    return t if t in CLASSES else None


def bracket(level: int) -> tuple[int, int]:
    lv = max(1, min(MAX_LEVEL, int(level or 1)))
    return next(b for b in BRACKETS if b[0] <= lv <= b[1])


def _covers(rec: dict, lo: int, hi: int) -> bool:
    lv = rec.get("levels") or [1, MAX_LEVEL]
    return lv[0] <= hi and lv[1] >= lo


def statements(cls: str, topic: str | None = None, level: int | None = None) -> list[dict]:
    """The lane's statements of a class (and topic), those covering `level`
    when given; Forever's first, then by confidence."""
    order = {"high": 0, "medium": 1, "low": 2}
    out = [s for s in lane().get("statements") or [] if s.get("class") == cls
           and (topic is None or s.get("topic") == topic) and (level is None or _covers(s, level, level))]
    return sorted(out, key=lambda s: (s.get("scope") != "forever", order.get(s.get("confidence"), 3)))


def path(cls: str) -> dict:
    return (lane().get("paths") or {}).get(cls) or {}


# ------------------------------------------------------------------ trainers


def _side(faction) -> str | None:
    return SIDES.get(str(faction or "").lower())


def place(t: dict) -> dict:
    from . import forever

    z = t.get("zone")
    zid = forever.area_id(z) if z else None
    return {"npc": t["npc"], "name": t["name"], "url": wowhead_url("npc", t["npc"]), "x": t.get("x"),
            "y": t.get("y"), "zone": {"name": z, "id": zid, "url": wowhead_url("zone", zid) if zid else None}}


def trainers(cls: str, race=None, faction=None) -> list[dict]:
    """The class's trainers in the capitals of the character's side (and on
    Zephras Isle for a Skyborne), its race's capital first, then the data's
    order. Never by distance: the static pages must not say where the
    character is."""
    ts = ((reference().get("classes") or {}).get(cls) or {}).get("trainers") or []
    side = _side(faction)
    home = RACE_HOME.get(_letters(race))
    maps = dict(CAPITALS)
    if home == SKYBORNE_HOME:
        maps[SKYBORNE_HOME] = "AH"
    keep = [t for t in ts if t.get("map") in maps and (not side or side in t.get("side", "AH"))]
    keep.sort(key=lambda t: t.get("map") != home)
    return [place(t) for t in keep]


# ------------------------------------------------------------------ spells


def race_bit(race, faction) -> int:
    r = _letters(race)
    if r == "skyborne":
        return SKYBORNE_BITS.get(str(faction or "").lower(), 0)
    return RACE_BIT.get(r, 0)


def _race_ok(mask: int, race, faction) -> bool:
    bit = race_bit(race, faction)
    return not mask or not bit or bool(mask & bit)


def _talent_spells(cls: str) -> dict[int, str]:
    tal = ((reference().get("classes") or {}).get(cls) or {}).get("talents") or {}
    return {v["spell"]: k for k, v in tal.items()}


def _needs(cls: str) -> dict[int, str]:
    """Spell id -> the talent its first rank comes from (Mind Flay's higher
    ranks need the Mind Flay talent): a rank chain whose start is a talent."""
    spells = (reference().get("classes") or {}).get(cls, {}).get("spells") or {}
    prev = {r["id"]: r.get("prev") for rows in spells.values() for r in rows}
    tal = _talent_spells(cls)
    out = {}
    for sid in prev:
        cur, seen = sid, set()
        while prev.get(cur) and cur not in seen:
            seen.add(cur)
            cur = prev[cur]
        if cur in tal:
            out[sid] = tal[cur]
    return out


def path_talents(cls: str, level: int) -> set[str]:
    """The talents the class path has taken by `level`."""
    return {p["talent"] for p in path(cls).get("picks") or [] if p.get("level", 99) <= level}


def taught(cls: str, level: int, race=None, faction=None, have: set[str] | None = None) -> list[dict]:
    """What the class trainer teaches at exactly `level` for this race; a
    rank that needs a talent only when the character has it (`have`, else
    the class path's talents by then)."""
    spells = ((reference().get("classes") or {}).get(cls) or {}).get("spells") or {}
    needs = _needs(cls)
    got = have if have is not None else path_talents(cls, level)
    out = []
    for r in spells.get(str(level)) or []:
        if not _race_ok(r.get("races") or 0, race, faction):
            continue
        need = needs.get(r["id"])
        if need and need not in got:
            continue
        out.append({"id": r["id"], "name": r["name"], "rank": r.get("rank") or None, "level": level,
                    "cost_copper": r.get("cost_copper"), "url": wowhead_url("spell", r["id"]),
                    "needs_talent": need,
                    # Method's price only, players measured another (reference()).
                    **({"unverified": r["unverified"]} if r.get("unverified") else {})})
    return out


# The unlearned ranks the MCP lists one by one; the rest are counted and priced (train).
TRAIN_ROWS = 10


def _priced(rows: list[dict]) -> list[dict]:
    """The tool's rows: the price as a player reads it (2g 20s) beside the
    copper, and no key that holds nothing."""
    return [{k: v for k, v in {**r, "cost": price_text(r["cost_copper"]) if r.get("cost_copper") is not None
                               else None}.items() if v is not None} for r in rows]


# The sources of spells_known (prep), as an answer names them.
SPELL_SOURCES = {"altoholic": "Altoholic's spellbook", "learn": "the Recorder's learn records",
                 "combatlog": "the combat log's casts"}


def _asked(cls: str, prices: dict[int, tuple] | None):
    """A pricer of training rows. `prices` {spell: (copper, basis_kind,
    table_copper)} is the character's, prepared (class_rank_prices, read
    through the semantic layer's class_spells); without one, every rank is
    priced by the same chain with nothing of a character's
    (wowstats.spending.rank_prices: Forever's list price, else nothing but
    Classic's upper bound). Returns (price(rows), counts {basis: ranks}, the
    share of the list the character's own window asked and its ranks, or
    None)."""
    from wowstats import spending

    prices = prices or spending.rank_prices(cls, {}, None)
    off = spending.list_share(cls, {s: v[0] for s, v in prices.items() if v[1] == spending.GAME})
    counts: dict[str, int] = {}

    def price(rows: list[dict]) -> list[dict]:
        for r in rows:
            copper, how, table = prices.get(r["id"], (None, spending.NONE, None))
            if how == spending.BOUND:
                r["upper_bound_copper"] = table or r.get("cost_copper")  # the bundled table's, Classic's
            r["cost_copper"] = copper
            if how == spending.NONE:
                continue
            counts[how] = counts.get(how, 0) + 1
            r["cost_from"] = how
        return rows

    return price, counts, off


def _cost_basis(counts: dict[str, int], off: tuple | None) -> str:
    from wowstats import spending

    listed = ("{n} at Forever's list price times " + f"{off[0]:.2f}, what the window asked of the list on "
              f"{off[1]} rank{'' if off[1] == 1 else 's'} (the character's discount)") if off else (
        "{n} at Forever's list price, before a reputation discount (no trainer window of this character seen)")
    said = {spending.GAME: "{n} at the price the trainer's window asked this character, its reputation discount "
                           "included",
            spending.FOREVER: listed,
            spending.ESTIMATED: "{n} at Classic's table price times what this character's measured trainer visits "
                                "paid of Classic's (Forever's list lacks them)",
            spending.BOUND: "{n} not counted: only Classic's table prices them, an upper bound (upper_bound_copper; "
                            "Forever's list lacks them and no measured trainer visit scales it)"}
    return "; ".join(said[k].format(n=counts[k]) for k in said if counts.get(k)) or "no priced rank"


def train(cls: str, level: int, race=None, faction=None, have: set[str] | None = None,
          book: dict | None = None, tool: bool = False, prices: dict[int, tuple] | None = None) -> dict:
    """{now, next}: the newest training level at or below `level` and the
    next one above it, each {level, spells}; None where there is none. For
    the MCP (`tool`, or a spellbook) a rank's price is also `cost` as a
    player reads it (2g 20s); the page's block keeps the rows as they were.

    With the character's spellbook (`book`: {"status": {spell id: learned,
    missing, talent or unknown}, "basis": altoholic or recorder, "sources":
    the spells_known sources that showed a rank known}, the
    semantic layer's class_spells), `now` is what it has not learned: the
    ranks at or below its level still missing, newest level first, how many
    (`ranks`), their total cost, the basis, and how many ranks the Recorder
    can't tell (unknown: learned before it, or not); no spells when all is
    learned. A character that skips ranks (a Shadow priest's healing
    spells) has dozens: the list shows the newest TRAIN_ROWS and `older`
    counts and prices the rest, so the answer keeps its room for the guide.
    `how` says which of the two lists `now` is.

    For the MCP a rank's price and its basis (`cost_from`) come from
    wowstats.spending's chain: `prices`, the character's (class_rank_prices:
    its own window's price, else Forever's list at its discount, else
    Classic's scaled by its measured visits), else the chain with nothing
    of a character's; `cost_basis` counts the ranks on each basis. A rank
    only Classic's table prices, with nothing to scale it, counts no cost
    and carries `upper_bound_copper`. The page's block keeps the bundled
    list's price."""
    spells = ((reference().get("classes") or {}).get(cls) or {}).get("spells") or {}
    price, counts, off = _asked(cls, prices) if (tool or book is not None) else (lambda rows: rows, {}, None)
    levels = sorted(int(k) for k in spells)
    now = nxt = None
    if book is not None:
        st = book.get("status") or {}
        mine = [r for lv in levels if lv <= level for r in taught(cls, lv, race, faction, have)]
        rows = price(sorted((r for r in mine if st.get(r["id"]) == "missing"),
                            key=lambda r: (-r["level"], r["name"], r["rank"] or 0)))
        cost = sum(r["cost_copper"] or 0 for r in rows)
        rest = rows[TRAIN_ROWS:]
        now = {"spells": _priced(rows[:TRAIN_ROWS]), "ranks": len(rows), "basis": book.get("basis"),
               "sources": [SPELL_SOURCES[s] for s in book.get("sources") or [] if s in SPELL_SOURCES],
               "cost": price_text(cost), "cost_copper": cost,
               "unknown_ranks": sum(st.get(r["id"]) == "unknown" for r in mine),
               "how": "Only the trainer ranks the character has not learned, newest level first, from every "
                      "source that shows a rank known (sources: Altoholic's spellbook, the Recorder's learn "
                      "records, the player's own casts in the combat log, where a rank cast is a rank learned). "
                      "basis altoholic: exact; recorder: an estimate, a rank learned with the Recorder off reads "
                      "still to buy until a logged fight shows it cast. No spells: nothing to buy. cost: all of "
                      "them. unknown_ranks: from before the Recorder ran and in no source, learned or not, can't "
                      "be told."}
        if rest:
            more = sum(r["cost_copper"] or 0 for r in rest)
            now["older"] = {"ranks": len(rest), "cost": price_text(more), "cost_copper": more,
                            "levels": [min(r["level"] for r in rest), max(r["level"] for r in rest)],
                            "list": "query_metric spells_trainable_now by spell, rank and spell_level"}
    for lv in [] if book is not None else reversed([x for x in levels if x <= level]):
        rows = taught(cls, lv, race, faction, have)
        if rows:
            now = {"level": lv, "spells": _priced(price(rows)) if tool else rows}
            if tool:
                now["how"] = ("Every rank the trainer teaches at this level, learned or not: no spellbook is "
                              "recorded for this class and level.")
            break
    for lv in [x for x in levels if x > level]:
        rows = taught(cls, lv, race, faction, have)
        if rows:
            nxt = {"level": lv, "spells": _priced(price(rows)) if tool else rows}
            break
    if not (tool or book is not None):
        return {"now": now, "next": nxt}
    return {"now": now, "next": nxt, "cost_basis": _cost_basis(counts, off)}


# ------------------------------------------------------------------ talents


def _talent(cls: str, name: str) -> dict:
    return ((reference().get("classes") or {}).get(cls) or {}).get("talents", {}).get(name) or {}


def picks(cls: str) -> list[dict]:
    """The class path's picks, each with the rank it reaches."""
    seen: dict[str, int] = {}
    out = []
    for p in sorted(path(cls).get("picks") or [], key=lambda p: p["level"]):
        seen[p["talent"]] = seen.get(p["talent"], 0) + 1
        t = _talent(cls, p["talent"])
        out.append({"level": p["level"], "talent": p["talent"], "tree": p.get("tree") or t.get("tree"),
                    "rank": seen[p["talent"]], "max": t.get("max"),
                    "url": wowhead_url("spell", t["spell"]) if t.get("spell") else None})
    return out


def talent_path(cls: str, lo: int, hi: int, ranks: dict[str, int] | None = None) -> list[dict]:
    """The class path's picks from level `lo` to `hi`, one a point (#715: the
    path to a target level in one answer). With the character's ranks known,
    each says whether it has that rank already (`have`)."""
    out = [p for p in picks(cls) if lo <= p["level"] <= hi]
    return out if ranks is None else [{**p, "have": ranks.get(p["talent"], 0) >= p["rank"]} for p in out]


def next_talents(cls: str, level: int, ranks: dict[str, int] | None = None, n: int = 3) -> list[dict]:
    """The next points to spend: with the character's ranks known, the path's
    picks it hasn't taken yet that its level allows ("now") and then the
    coming ones; without them, the picks from this level on."""
    all_picks = picks(cls)
    if ranks is not None:
        todo = [p for p in all_picks if ranks.get(p["talent"], 0) < p["rank"]]
        spent = sum(ranks.values())
        free = max(0, (level - 9) - spent) if level >= 10 else 0
        out = [{**p, "now": i < free} for i, p in enumerate(todo)]
    else:
        out = [{**p, "now": p["level"] <= level} for p in all_picks if p["level"] >= level]
    return out[:n]


def reference_guides(cls: str) -> dict:
    """What the class's reference path was made from, so a reader can judge
    it instead of taking a verdict: each guide ({site, url, build, differs:
    what it takes that the path doesn't, and the other way}). The path's own
    build and the talents the guides split on are in talent_path_source's
    based_on, beside it in the answer. A guide's level-by-level order isn't
    kept (the label says so). Kept short: the answer is capped
    (tools.KB_CHARS) and every character here takes one from a statement.
    {} for a class with no path."""
    p = path(cls)
    if not p:
        return {}
    alts = p.get("alternatives") or []
    guides = []
    for b in p.get("source_builds") or []:
        name = str(b.get("site") or "")
        diff = next((a for a in alts if name and a.startswith(name.split(" (")[0])), None)
        # "Method (16/0/35) adds ..." -> "adds ...": the site and the build are beside it.
        guides.append({"site": name, "url": b.get("url"), "build": b.get("split"),
                       "differs": diff.split(") ", 1)[-1] if diff else None})
    return {"build": p.get("split"), "guides": guides}


def _talents_from(tal: dict) -> str:
    """Who read the talents the guide's "now" points stand on, and when an
    addon's read may be behind the character."""
    if (tal.get("source_key") or "battlenet") == "battlenet":
        return "Battle.net's talents now"
    late = (": outpaced, other sources stored talent changes after that read, so the build may be older than "
            "the character") if tal.get("status") == "outpaced" else ""
    since = tal.get("learned_since") or []
    more = f"; the Recorder saw {', '.join(since)} learned after it" if since else ""
    return f"{tal.get('source')}'s newest read of the whole build, {tal.get('at')}{late}{more}"


def ranks_of(tal: dict | None) -> dict[str, int] | None:
    """{talent name: rank} from the character page's talents answer, or None
    when Battle.net gave none."""
    if not tal or not tal.get("available"):
        return None
    out: dict[str, int] = {}
    for sec in tal.get("sections") or []:
        for nd in sec.get("nodes") or []:
            if nd.get("name") and nd.get("rank"):
                out[nd["name"]] = int(nd["rank"])
    return out


# ------------------------------------------------------------------ answers


def _action(s: dict) -> str:
    return s.get("action") or s.get("text") or ""


def habits(cls: str, level: int, n: int = 2) -> list[str]:
    out = [_action(s) for s in statements(cls, "habit", level) if s.get("scope") == "forever"]
    return [x for x in out if x][:n]


def respec(cls: str, level: int) -> dict | None:
    """The class's respec moment when it is within 5 levels: {level, action}."""
    for s in statements(cls, "respec"):
        at = (s.get("at_level") or (s.get("levels") or [None])[0])
        if at and at - 5 <= level <= at:
            return {"level": at, "action": _action(s)}
    return None


def block(header: dict, tal: dict | None = None) -> dict | None:
    """The character page's "your class at level N": what to train now and
    next, where, the next talent points, one or two habits. None for a class
    or level the guide doesn't know."""
    cls = token(header.get("class"))
    level = header.get("level")
    if not cls or not isinstance(level, int | float) or not path(cls):
        return None
    level = int(level)
    ranks = ranks_of(tal)
    have = set(ranks) if ranks is not None else None
    p = path(cls)
    return {
        "class": cls, "level": level, "spec": p.get("spec"),
        "train": train(cls, level, header.get("race"), header.get("faction"), have),
        "trainers": trainers(cls, header.get("race"), header.get("faction")),
        "talents": next_talents(cls, level, ranks) if level < MAX_LEVEL or ranks is not None else [],
        "habits": habits(cls, level),
        "respec": respec(cls, level),
    }


CITE = ("id", "title", "text", "action", "levels", "source_url", "source_type", "date", "confidence", "scope",
        "last_verified")


def _cite(s: dict) -> dict:
    return {k: s[k] for k in CITE if s.get(k) not in (None, "")}


def guide(cls, level: int, race=None, faction=None, tal: dict | None = None, book: dict | None = None,
          prices: dict[int, tuple] | None = None, to_level: int | None = None) -> dict:
    """The MCP's class guide: the class's plan at this level (bracket), the
    next bracket, what to train and where, the next talent points, and every
    statement of the class with its source; contradictions stay explicit.
    `to_level` adds the talent path from the level to it (talent_path)."""
    c = token(cls)
    if not c:
        raise ValueError(f"unknown class {cls!r}: one of {', '.join(x.title() for x in CLASSES)}")
    level = max(1, min(MAX_LEVEL, int(level or 1)))
    lo, hi = bracket(level)
    nxt = bracket(hi + 1) if hi < MAX_LEVEL else None
    ranks = ranks_of(tal)
    have = set(ranks) if ranks is not None else None
    p = path(c)

    def topic(t: str, a: int, b: int) -> list[dict]:
        return [_cite(s) for s in statements(c, t) if _covers(s, a, b)]

    def bracket_of(a: int, b: int, from_level: int | None = None) -> dict:
        # The bracket's picks from the level asked: the ones below it are spent, and a cut answer (fit
        # trims a list from its end) lost the asked level's pick when the state block grew (7 Dec 2026).
        first = max(a, from_level or a)
        return {"levels": [a, b], "talent_picks": [x for x in picks(c) if first <= x["level"] <= b],
                **{t: topic(t, a, b) for t in TOPICS if t not in ("talents", "spells")}}

    return {
        "class": c.title(), "level": level, "race": race, "faction": faction,
        "spec": p.get("spec"), "talent_path_source": {k: p.get(k) for k in (
            "source_url", "source_type", "date", "confidence", "scope", "last_verified", "based_on")},
        "now": bracket_of(lo, hi, level),
        "next": bracket_of(*nxt) if nxt else None,
        "train": train(c, level, race, faction, have, book, tool=True, prices=prices),
        "trainers": trainers(c, race, faction),
        # The KB's consensus path is a reference (what the guides take), not the
        # points to spend: the legal ones are wowstats.talentgen.legal_space's.
        "reference_talents": next_talents(c, level, ranks, 6),
        **({"talent_path": {"levels": [level, top], "picks": talent_path(c, level, top, ranks)}}
           if to_level and (top := max(level, min(MAX_LEVEL, int(to_level)))) else {}),
        "reference_label": REFERENCE_LABEL,
        "reference_guides": reference_guides(c),
        "talents_from": _talents_from(tal) if ranks is not None else "the class path (no talents from Battle.net "
                                                                      "or an addon that saves the build)",
        "respec": respec(c, level),
        "talents": topic("talents", 1, MAX_LEVEL),
        "spells": topic("spells", 1, MAX_LEVEL),
        "stats": topic("stats", 1, MAX_LEVEL),
        "contradictions": [_cite(x) for x in lane().get("contradictions") or [] if x.get("class") == c],
        "open_questions": [q.get("text") for q in lane().get("open_questions") or [] if q.get("class") == c],
        "kb": {"lane": "classes", "search": f"kb_search with '{c.lower()}' and a topic; kb_get the ids above for "
                                            f"the whole statement",
               "levelling_ids": [s["id"] for s in _levelling(c)]},
        "note": "Statements carry their source, date, confidence and scope; a classic_fallback is Classic Era "
                "advice used where Forever has no source. Trainer lists and talents are Forever's own data.",
    }


def _levelling(c: str) -> list[dict]:
    """The levelling lane's per-class documents (KB-C-<CLS>), for kb_get."""
    from . import kbrows

    doc = api.document("research/levelling.json")
    if not isinstance(doc, dict):
        return []
    st = kbrows.with_statements(doc).get("statements") or []
    code = {"WARRIOR": "WAR", "PALADIN": "PAL", "HUNTER": "HUN", "ROGUE": "ROG", "PRIEST": "PRI", "SHAMAN": "SHA",
            "MAGE": "MAG", "WARLOCK": "WLK", "DRUID": "DRU"}[c]
    return [s for s in st if re.match(rf"KB-C-{code}(-CF)?$", s.get("doc") or "")]


def check_path(cls: str, p: dict | None = None) -> list[str]:
    """Why a class's talent path can't be played on Forever's current trees
    ([] when it can): one pick per level from 10 to 60, each talent in that
    class's tree, and each pick legal when its level comes. What is legal is
    wowstats.talentgen.legal_space's: the client's row gates (points spent
    in the tree), an arrow's source maxed first, no rank past its max."""
    from . import talentgen

    p = path(cls) if p is None else p
    tal = ((reference().get("classes") or {}).get(cls) or {}).get("talents") or {}
    errs = []
    got = sorted(p.get("picks") or [], key=lambda x: x.get("level", 0))
    if [x.get("level") for x in got] != list(range(10, MAX_LEVEL + 1)):
        errs.append("not one pick per level from 10 to 60")
    ranks: dict[str, int] = {}
    for x in got:
        name, t = x.get("talent"), tal.get(x.get("talent") or "")
        lv = x.get("level")
        if not t:
            errs.append(f"level {lv}: {name} is not a {cls.title()} talent on Forever's trees")
            continue
        if x.get("tree") and x["tree"] != t["tree"]:
            errs.append(f"level {lv}: {name} is in {t['tree']}, not {x['tree']}")
        space = talentgen.legal_space(cls, lv if isinstance(lv, int) else 0, ranks)["talents"][name]
        for why in space["why_not"]:
            if why["code"] == "row_gate":
                errs.append(f"level {lv}: {name} (row {t['row'] + 1}) {why['text']}")
            elif why["code"] == "max_rank":
                errs.append(f"level {lv}: {name} past its {t['max']} ranks")
            else:
                errs.append(f"level {lv}: {name} {why['text']}")
        ranks[name] = ranks.get(name, 0) + 1
    return errs
