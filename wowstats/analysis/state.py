"""The state history: every piece of a character's state the stored events
show, one span per value held, and the changes read from those spans.

Owner, 2026-11-28: "the data should show it, we should expose some kind of
history so it's easy to analyze, for everything", and "keep it cheap: upsert
when possible, ignore if duplicate, keep the first event only"
(docs/north-star.md, "One history, and changes read from it").

A *read* is one source saying what one kind of state was at one time: a gear
sheet's equipped items, Altoholic's spellbook, a WoWSims save, a logout
sheet's money. A Recorder record (a spell learned, a skill-up, a ding, a
group change, a hearthstone bound) is a read with no window: the change
itself, to the second (`basis = event`). The only per-kind code is a reader
(READERS: one event to its reads, pure); diffing, windows, play time inside
them and disagreement between sources are written once, below.

Rules (tests/analysis/test_state.py, tests/invariants/test_state_history.py):

- A span is one value of one (kind, key) by one source: held for certain on
  [from_t, to_after_t] (its first and last stored read), changed into within
  (from_after_t, from_t]. Sources are never merged: two sources are two sets
  of spans, and state_now says where they disagree.
- The shipper stores a read only when its feed changed, and sends no `after`
  yet: every lower bound here is the previous stored read of the same
  source and part, never a later unstored one. `basis` says how a span's
  lower bound is known: event (no window), reads (the previous stored read
  of the part, which showed the old value again after it first appeared),
  first_seen (that previous read is the only one that showed the old value:
  the old value may have been read again, unstored, any time after it),
  open_start (the source's first read: "since before"), approx (a read dated
  only by an archive commit or the run's clock, `at_basis`).
- A read that lists a whole set (the equipped items, the spellbook, the
  bags, a talent build) ends the span of a member it no longer lists with a
  NULL-value span (absent). A read that lists part of a kind ends nothing
  (guarantee 16), and what no read says stays NULL (guarantee 17).
- Equal adjacent values of one (kind, key, source) are one span, the
  earliest read first: a resend, a replay or any arrival order gives the
  same table (guarantees 3, 4). Two reads of one source on one second keep
  the one with the greater source_id (stores.snapshot_rank's order,
  guarantee 15), a bag read with its counts before one with the ids only.
  An approximate read between two exact ones of the same part is left out
  (guarantee 14).

Every source but Polestar and its Recorder is optional (docs/reference/
addons.md): no kind needs one to exist, and state_sources says, from stored
events alone, which never sent anything for the character (`reads = 0`,
never "nothing changed").
"""

from __future__ import annotations

import bisect
import functools
import json
from array import array
from pathlib import Path

from wowstats import forever, wowsims
from wowstats.analysis import prep

# How often a source reads, best first: state_one breaks a tie of two
# sources whose spans started on the same second by it.
CADENCE = ("event", "logout", "login", "on_demand")

# source -> (cadence, what it is). Polestar and its Recorder are the
# required addons; every other is optional.
SOURCES = {
    "recorder": ("event", "Polestar Recorder's records, to the second (required addon)"),
    "polestar": ("logout", "Polestar's logout sheet and its professions on the gear sheet (required addon)"),
    "syndicator": ("logout", "Syndicator's equipped items and bags, saved at logout and /reload (optional addon)"),
    "altoholic": ("login", "Altoholic's DataStore modules (worn items and bags too), rescanned at login and "
                           "loading screens, saved at logout (optional addon)"),
    "wowsims": ("on_demand", "WoWSims Exporter's saved build. It saves by itself on a talent or gear change only "
                             "at the level cap (its SavedDataManager); below it only when the player exports by "
                             "hand (optional addon)"),
    "foreverdb": ("login", "ForeverDB's talent capture (each read of the build, saved at logout) and its armory "
                           "snapshot's worn items (login, level-up and logout) (optional addon)"),
    "pvp": ("logout", "the PvP rank as the shipper merges it from ForeverDB, Altoholic and Syndicator (optional "
                      "addons): sent only when the rank changes, from whichever saved last; the label names it"),
}

# (kind, source) -> (covers, caveat): every pair a reader below can give,
# listed in state_sources even when the source sent nothing.
KINDS = {
    ("spell", "recorder"): ("spells learned while the Recorder ran, to the second",
                            "No unlearning: a respec or a forgotten spell never ends a span. Talents that are "
                            "passive write no learn record."),
    ("skill", "recorder"): ("each skill-up of a profession or weapon skill, to the second", ""),
    ("skill_cap", "recorder"): ("the skill's cap on each skill-up", "A training seen only at the next skill-up."),
    ("level", "recorder"): ("each ding, to the second", "Levels before the Recorder's first record are unknown."),
    ("group", "recorder"): ("each change of group size (0 solo; raid flagged)", ""),
    ("bind_zone", "recorder"): ("each hearthstone bind: the zone it was set in, to the second",
                                "The zone, not the inn: bind (the sheets) names the inn."),
    ("level", "polestar"): ("the level at each logout", ""),
    ("money", "polestar"): ("money carried at each logout, copper", ""),
    ("zone", "polestar"): ("the zone at each logout", ""),
    ("bind", "polestar"): ("the inn the hearthstone is bound to, at each logout", ""),
    ("skill", "polestar"): ("profession ranks on each gear sheet", "Professions only, no weapon skills. With "
                            "Altoholic installed the shipper takes the higher of the two ranks."),
    ("gear", "syndicator"): ("the equipped item per inventory slot 1-19 at each sheet", ""),
    ("bag", "syndicator"): ("item counts in the bags at each save", ""),
    ("bank", "syndicator"): ("item counts in the bank", "As of the last time the bank was opened: the save gives "
                                                       "no date for the visit."),
    ("gear", "altoholic"): ("the equipped item per inventory slot 1-19 at each scan", "No ammo slot."),
    ("bag", "altoholic"): ("item counts in the bags and the keyring at each scan", ""),
    ("bank", "altoholic"): ("item counts in the bank", "As of the last time the bank was opened."),
    ("spell", "altoholic"): ("the whole spellbook (known spells) at each scan", "Adds and removals, a respec's "
                                                                                 "spells included."),
    ("rep", "altoholic"): ("every normal faction's points", ""),
    ("stat", "altoholic"): ("the character sheet's stats", "No resistances, no spirit (DataStore saves none)."),
    ("recipe", "altoholic"): ("the recipes known per profession", "Only professions whose window was opened."),
    ("skill_cap", "altoholic"): ("each profession's cap from the game's skill list", ""),
    ("level", "altoholic"): ("the level at each save", ""),
    ("money", "altoholic"): ("money at each save, copper", ""),
    ("zone", "altoholic"): ("the zone at each save", ""),
    ("subzone", "altoholic"): ("the subzone at each save", ""),
    ("bind", "altoholic"): ("the hearthstone bind at each save", ""),
    ("rested_xp", "altoholic"): ("the rested XP pool at each save", ""),
    ("talent", "wowsims"): ("the talents the sim models, with their ranks", "Not the talents the sim lacks "
                                                                            "(wowstats.wowsims.unrecorded)."),
    ("talent_tree", "wowsims"): ("points spent per tree", ""),
    ("talent_spec", "wowsims"): ("the tree with the most points", ""),
    ("talent", "foreverdb"): ("the talents and their ranks at each capture", "A change shows at its next capture: "
                                                                        "between the two captures around it."),
    ("talent_tree", "foreverdb"): ("points spent per tree", ""),
    ("talent_spec", "foreverdb"): ("the tree with the most points", ""),
    ("gear", "foreverdb"): ("the equipped item per inventory slot 1-19 at each snapshot", ""),
    ("pvp_rank", "pvp"): ("the PvP rank, on each change", "One merged read: the same rank saved again by "
                                                          "another addon is not sent."),
}

# The entry of the answer's coverage block (wowstats.coverage, on every
# answer: tools.coverage_for) that speaks for each source. The prep holds no
# copy of it: it is built from rows alone, without the store's setup report.
# Coverage's other sources hold no state of the character: quest history
# (events), prices (the market), the combat log's fights (events) and
# Battle.net (out of this history); none has a row in state_sources.
# ForeverDB's entry speaks for its own shared records (kills, drops, quest
# positions: events); its armory snapshot (talents, worn gear), which has
# its own row here, has its own entry, foreverdb_armory.
NO_STATE = ("quests", "prices", "combatlog", "battlenet", "foreverdb")
COVERAGE_OF = {"recorder": "recorder", "polestar": "polestar", "syndicator": "gear", "foreverdb": "foreverdb_armory"}

REACTIONS = {1: "Hated", 2: "Hostile", 3: "Unfriendly", 4: "Neutral", 5: "Friendly", 6: "Honored", 7: "Revered",
             8: "Exalted"}
# Far enough for `held_until_t > t` to hold for a span still in force.
IN_FORCE_UNTIL = 4102444800.0  # 2100-01-01


# ---------------------------------------------------------------- reference names

@functools.cache
def _reference() -> dict:
    for p in (Path(__file__).resolve().parents[1] / "data" / "class-reference.json",
              Path(__file__).resolve().parents[2] / "data" / "class-reference.json"):
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return {}


@functools.cache
def spell_names(token: str | None = None) -> dict[int, str]:
    """Spell id -> name: the class's trainer ranks and talents (all classes if unspecified)
    (data/class-reference.json, bundled: prep never fetches)."""
    out: dict[int, str] = {}
    classes = _reference().get("classes") or {}
    for c in (classes.values() if token is None else [classes.get(token, {})]):
        for ranks in (c.get("spells") or {}).values():
            for s in ranks:
                if s.get("id") and s.get("name"):
                    out.setdefault(int(s["id"]), s["name"])
        for name, t in (c.get("talents") or {}).items():
            if t.get("spell"):
                out.setdefault(int(t["spell"]), name)
    return out


@functools.cache
def _talent_defs(token: str) -> dict[int, tuple[str, str, int, int]]:
    """TraitDefinition id -> (talent name, tree, its spell id, max rank) for a class."""
    out = {}
    for name, t in (((_reference().get("classes") or {}).get(token) or {}).get("talents") or {}).items():
        for d in t.get("defs") or []:
            out[int(d)] = (name, t.get("tree"), int(t.get("spell") or 0), int(t.get("max") or 0))
    return out


def _gold(c: int) -> str:
    sign, c = ("-", -c) if c < 0 else ("", c)
    return f"{sign}{c // 10000}g {c // 100 % 100:02d}s {c % 100:02d}c"


# ---------------------------------------------------------------- readers
# One event -> its reads: (kind, source, part, complete, atoms), atoms
# {key: (key_label, value, value_label, num)}. `complete`: the read lists the
# whole of its part, so a key it doesn't list is absent.

def _atom(label, value, value_label=None, num=None) -> tuple:
    v = None if value is None else str(value)
    return (label, v, v if value_label is None else str(value_label), num)


def _num_atom(label, n, value_label=None) -> tuple:
    n = int(n) if float(n).is_integer() else float(n)
    return _atom(label, n, value_label if value_label is not None else n, n)


def _gear(r: dict) -> list:
    out = []
    items = prep._items(r)
    if items:  # a sheet without items says nothing about them (guarantee 17)
        # Syndicator's sheet carries no `source`; Altoholic's worn items do.
        src = "altoholic" if r.get("source") == "altoholic" else "syndicator"
        out.append(("gear", src, "items", True, {
            str(s): _atom(it.get("slot_name") or f"Slot {s}", iid, it.get("name") or f"item {iid}")
            for it in items if (s := prep._int(it.get("slot"))) is not None
            and (iid := prep._int(it.get("item_id"))) is not None}))
    profs = [p for p in prep._json_list(r.get("professions")) if isinstance(p, dict)]
    ranks = {str(s): _num_atom(p.get("name") or f"skill {s}", rk) for p in profs
             if (s := prep._int(p.get("skill_id"))) is not None and (rk := prep._int(p.get("rank"))) is not None}
    if ranks:
        out.append(("skill", "polestar", "professions", True, ranks))
    caps = {str(s): _num_atom(p.get("name") or f"skill {s}", cap) for p in profs
            if (s := prep._int(p.get("skill_id"))) is not None and (cap := prep._int(p.get("cap"))) is not None}
    if caps:
        out.append(("skill_cap", "altoholic", "caps", False, caps))
    for rc in prep._json_list(r.get("recipes")):
        if isinstance(rc, dict) and rc.get("profession") and isinstance(rc.get("known"), list):
            prof = str(rc["profession"])
            out.append(("recipe", "altoholic", f"recipes:{prof}", True, {
                str(sp): _atom(f"{prof} recipe {sp}", "known") for x in rc["known"]
                if (sp := prep._int(x)) is not None}))
    return out


SHEET = (("level", "level"), ("money_copper", "money"), ("zone", "zone"), ("subzone", "subzone"),
         ("bind", "bind"), ("rested_xp", "rested_xp"))
LABELS = {"level": "Level", "money": "Money", "zone": "Zone", "subzone": "Subzone", "bind": "Hearthstone",
          "bind_zone": "Hearthstone zone",
          "rested_xp": "Rested XP", "group": "Group", "talent_spec": "Spec", "pvp_rank": "PvP rank"}


def _sheet(r: dict) -> list:
    if r.get("kind") == "played":
        return []
    src = r.get("source") or "polestar"
    if src not in ("polestar", "altoholic"):
        return []  # the roster's folder and Syndicator sheet: another character's, never this one's history
    out = []
    for field, kind in SHEET:
        if (kind, src) not in KINDS:
            continue
        v = r.get(field)
        if v in (None, ""):
            continue  # not in this sheet: unknown, ends nothing
        if kind in ("level", "money", "rested_xp"):
            n = prep._int(v)
            if n is None:
                continue
            atom = _num_atom(LABELS[kind], n, _gold(n) if kind == "money" else None)
        else:
            atom = _atom(LABELS[kind], v)
        out.append((kind, src, kind, False, {"": atom}))
    return out


def _talents(r: dict, source: str = "wowsims") -> list:
    """A WoWSims save, read with the addon's own table (data/wowsims-talents.
    json) and the client's talent list (data/class-reference.json): a talent
    keyed by its spell id, as the Recorder and the spellbook key it. A save
    that can't be read with them is skipped, never guessed. ForeverDB's
    talent capture holds the same digits in the same order (shipper
    extract_foreverdb_armory): `source` foreverdb."""
    from wowstats import talents

    token = talents.class_token(r.get("class")) or ""
    trees, defs = wowsims.table().get(token), _talent_defs(token)
    text = r.get("talents")
    if not trees or not defs or not isinstance(text, str) or not wowsims.STRING.match(text):
        return []
    names = sorted({t[1] for t in defs.values() if t[1]})
    points = dict.fromkeys(names, 0)
    ranks = {}
    for i, digits in enumerate(text.split("-")):
        if i >= len(trees) or len(digits) > len(trees[i]):
            return []
        for j, ch in enumerate(digits):
            if ch == "0":
                continue
            got = defs.get(trees[i][j])
            if got is None or int(ch) > got[3] or not got[2]:
                return []
            name, tree, spell, mx = got
            ranks[str(spell)] = _num_atom(name, int(ch), f"{ch}/{mx}")
            points[tree] = points.get(tree, 0) + int(ch)
    out = [("talent", source, "talents", True, ranks),
           ("talent_tree", source, "trees", True, {t: _num_atom(t, n, f"{n} points") for t, n in points.items()})]
    if any(points.values()):
        top = max(points.items(), key=lambda kv: (kv[1], kv[0]))[0]
        out.append(("talent_spec", source, "spec", False, {"": _atom(LABELS["talent_spec"], top)}))
    return out


# Inventory slots as the shipper names them on Syndicator's sheet (gear_of),
# so the two gear sources label a slot alike.
SLOT_NAMES = {1: "Head", 2: "Neck", 3: "Shoulder", 4: "Shirt", 5: "Chest", 6: "Waist", 7: "Legs", 8: "Feet",
              9: "Wrist", 10: "Hands", 11: "Finger", 12: "Finger", 13: "Trinket", 14: "Trinket", 15: "Back",
              16: "Main hand", 17: "Off hand", 18: "Ranged", 19: "Tabard"}


def _foreverdb(r: dict) -> list:
    """ForeverDB's events: the PvP rank (merged with two other addons), its
    talent capture (kind talents) and the armory snapshot's worn items (kind
    gear: [[slot, item, enchant, ilvl]], every worn slot, so a slot left out
    is empty). A kind this reader doesn't know, and the shipper's format
    notes (talents_format, gear_format: coverage reads those), hold no state."""
    kind = r.get("kind")
    if kind == "pvp":
        return _pvp(r)
    if kind == "talents":
        return _talents(r, "foreverdb")
    if kind == "gear":
        items = [x for x in prep._json_list(r.get("items")) if isinstance(x, list) and len(x) >= 2]
        worn = {str(s): _atom(SLOT_NAMES.get(s, f"Slot {s}"), iid, forever.item_name(iid) or f"item {iid}")
                for x in items if (s := prep._int(x[0])) is not None and (iid := prep._int(x[1])) is not None}
        return [("gear", "foreverdb", "items", True, worn)] if worn else []
    return []


def _altoholic(r: dict) -> list:
    kind = r.get("kind")
    if kind == "spells":
        names = spell_names()
        known = {str(sp): _atom(names.get(sp) or f"spell {sp}", "known") for p in prep._json_list(r.get("spells"))
                 if isinstance(p, list) and len(p) == 2 and (sp := prep._int(p[0])) is not None
                 and prep._int(p[1]) == 0}
        return [("spell", "altoholic", "spells", True, known)]
    if kind == "reps":
        out = {}
        for f in prep._json_list(r.get("factions")):
            if isinstance(f, list) and len(f) == 3 and None not in (fid := prep._int(f[0]), rc := prep._int(f[1]),
                                                                     pts := prep._int(f[2])):
                name = (forever.faction(fid) or {}).get("name") or f"faction {fid}"
                out[str(fid)] = _num_atom(name, pts, f"{REACTIONS.get(rc, rc)}, {pts} points")
        return [("rep", "altoholic", "reps", True, out)] if out else []
    if kind == "stats":
        out = {k: _num_atom(k, n) for k in prep.CHAR_STATS if (n := prep._flt(r.get(k))) is not None}
        return [("stat", "altoholic", "stats", False, out)] if out else []
    return []


PVP_ADDONS = {"foreverdb": "ForeverDB", "altoholic": "Altoholic", "syndicator": "Syndicator"}


def _pvp(r: dict) -> list:
    if r.get("kind") != "pvp" or (n := prep._int(r.get("pvp_rank"))) is None:
        return []
    # The shipper already merged the three addons (extract_foreverdb: one
    # event per change of rank, from whichever saved last): one source.
    by = PVP_ADDONS.get(str(r.get("source") or "foreverdb"), str(r.get("source")))
    return [("pvp_rank", "pvp", "pvp", False, {"": _num_atom(LABELS["pvp_rank"], n, f"rank {n} ({by})")})]


# The value of a bag item an older shipper listed without its count.
UNCOUNTED = "held"


def _bags(r: dict) -> list:
    out = []
    for part, kind in (("bags", "bag"), ("bank", "bank")):
        counted, ids = r.get(f"{part}_n"), r.get(part)
        if counted is not None:
            atoms = {str(i): _num_atom(forever.item_name(i) or f"item {i}", n)
                     for p in prep._json_list(counted) if isinstance(p, list) and len(p) == 2
                     and (i := prep._int(p[0])) is not None and (n := prep._int(p[1])) is not None}
        elif ids is not None:  # an older shipper: the ids, no counts (unknown, never 0)
            atoms = {str(i): _atom(forever.item_name(i) or f"item {i}", UNCOUNTED, "held, count unknown")
                     for x in prep._json_list(ids) if (i := prep._int(x)) is not None}
        else:
            continue  # this part not in the event: the bank never opened, or another container's save
        out.append((kind, "altoholic" if r.get("source") == "altoholic" else "syndicator", part, True, atoms))
    return out


def _recorder(r: dict) -> list:
    k = r.get("kind")
    if k == "learn" and (sp := prep._int(r.get("spell_id"))) is not None:
        return [("spell", "recorder", "learn", False, {str(sp): _atom(spell_names().get(sp) or f"spell {sp}",
                                                                      "known")})]
    if k == "skill" and (s := prep._int(r.get("skill_id"))) is not None:
        out = []
        if (rk := prep._int(r.get("rank"))) is not None:
            out.append(("skill", "recorder", "skill", False, {str(s): _num_atom(f"skill {s}", rk)}))
        if (cap := prep._int(r.get("max_rank"))) is not None:
            out.append(("skill_cap", "recorder", "skill_cap", False, {str(s): _num_atom(f"skill {s}", cap)}))
        return out
    if k == "level" and (lv := prep._int(r.get("level"))) is not None:
        return [("level", "recorder", "level", False, {"": _num_atom(LABELS["level"], lv)})]
    if k == "group" and (n := prep._int(r.get("size"))) is not None:
        raid = prep._on(r.get("raid")) == 1
        label = "solo" if n == 0 else f"{'raid' if raid else 'party'} of {n}"
        return [("group", "recorder", "group", False, {"": _num_atom(LABELS["group"], n, label)})]
    if k == "bind" and r.get("zone"):
        return [("bind_zone", "recorder", "bind", False, {"": _atom(LABELS["bind_zone"], r["zone"])})]
    return []


# (feed) -> reader. Only feeds the shipper already sends.
READERS = {"wow-gear": _gear, "wow-character": _sheet, "wow-talents": _talents, "wow-altoholic": _altoholic,
           "wow-foreverdb": _foreverdb, "wow-bags": _bags, "wow-recorder": _recorder}

# What Polestar and its Recorder alone send (the required addons): a
# history built from these must still answer what they know.
# ---------------------------------------------------------------- spans

def reads(rows: list[dict]) -> list[dict]:
    """Every read of the character's events (prep's rows: one per record,
    each with `_t`), approximate ones between two exact ones of the same
    part left out (guarantee 14)."""
    out = []
    for r in rows:
        fn = READERS.get(r.get("feed"))
        if fn is None:
            continue
        for kind, source, part, complete, atoms in fn(r):
            out.append({"kind": kind, "source": source, "part": part, "complete": complete, "atoms": atoms,
                        "t": prep.event_seconds(r), "exact": not r.get("at_basis"),
                        "sid": str(r.get("source_id") or ""),
                        "counted": not any(a[1] == UNCOUNTED for a in atoms.values())})
    exact: dict[tuple, list[float]] = {}
    for x in out:
        if x["exact"]:
            exact.setdefault((x["kind"], x["source"], x["part"]), []).append(x["t"])
    bounds = {k: (min(v), max(v)) for k, v in exact.items()}
    keep = []
    for x in out:
        b = bounds.get((x["kind"], x["source"], x["part"]))
        if not x["exact"] and b and b[0] <= x["t"] <= b[1]:
            continue
        keep.append(x)
    # On one time the greater source_id stands (spans), but never a bag read
    # that lists the ids only over one that counts them: the same saved file
    # sent by an older and a newer shipper, and "held, count unknown" stood
    # at 10 read times where the count is stored (ETL check 2026-11-29, B3).
    keep.sort(key=lambda x: (x["t"], x["counted"], x["sid"]))
    return keep


def spans(rd: list[dict]) -> list[dict]:
    """The spans of every (kind, key, source), oldest first, with each one's
    predecessor's value (`old`) for state_changes."""
    keys: dict[tuple, set[str]] = {}
    for x in rd:
        if x["complete"]:
            keys.setdefault((x["kind"], x["source"], x["part"]), set()).update(x["atoms"])
    obs: dict[tuple, dict[float, tuple]] = {}
    for x in rd:  # in (t, sid) order: on one second the greater source_id stands
        listed = keys.get((x["kind"], x["source"], x["part"]), set()) if x["complete"] else x["atoms"].keys()
        for key in listed:
            obs.setdefault((x["kind"], key, x["source"]), {})[x["t"]] = (x["atoms"].get(key), x)
    out = []
    for (kind, key, source), by_t in obs.items():
        runs: list[dict] = []
        for t in sorted(by_t):
            atom, x = by_t[t]
            value = atom[1] if atom else None
            if runs and runs[-1]["value"] == value:
                runs[-1].update(last_t=t, n=runs[-1]["n"] + 1, last_exact=x["exact"])
                continue
            runs.append({"value": value, "atom": atom, "first_t": t, "last_t": t, "n": 1, "exact": x["exact"],
                         "last_exact": x["exact"]})
        event = SOURCES.get(source, ("",))[0] == "event"
        for i, run in enumerate(runs):
            prev = runs[i - 1] if i else None
            if run["value"] is None and (prev is None or prev["value"] is None):
                continue  # absent before it was ever held: no span (the next one says add)
            if event:
                basis, after = "event", run["first_t"]
            elif prev is None:
                basis, after = "open_start", None
            elif not run["exact"] or not prev["last_exact"]:
                basis, after = "approx", prev["last_t"]
            else:
                basis, after = ("first_seen" if prev["n"] == 1 else "reads"), prev["last_t"]
            label, _, vlabel, num = run["atom"] or (None, None, None, None)
            nxt = runs[i + 1] if i + 1 < len(runs) else None
            old = (prev["atom"] or (None, None, None, None)) if prev else None
            out.append({"kind": kind, "key": key, "key_label": label, "value": run["value"], "value_label": vlabel,
                        "num": num, "source": source, "from_t": run["first_t"], "from_after_t": after,
                        "to_t": nxt["first_t"] if nxt else None, "to_after_t": run["last_t"], "basis": basis,
                        "read_id": f"{source}@{run['first_t']:.0f}",
                        "old": None if old is None else old[1], "old_label": None if old is None else old[2],
                        "old_num": None if old is None else old[3], "has_prev": prev is not None})
    out.sort(key=lambda s: (s["kind"], s["key"], s["source"], s["from_t"]))
    return out


# ---------------------------------------------------------------- context

class _Context:
    """The level, session and zone at a time, and play time inside a window,
    from the prep's own tables (records, sessions, timeline)."""

    def __init__(self, db):
        # Most consecutive records have the same level and zone. Keep only the
        # instants at which each answer changes, including session boundaries.
        self.lv_t, self.lv = [], []
        self.zn_t, self.zn = [], []
        for t, level, zone, sid in db.execute("SELECT t, level, zone, session_id FROM records ORDER BY t, rowid"):
            if level is not None and (not self.lv or level != self.lv[-1]):
                self.lv_t.append(t)
                self.lv.append(level)
            if zone is not None and (not self.zn or (zone, sid) != self.zn[-1]):
                self.zn_t.append(t)
                self.zn.append((zone, sid))
        self.ss = db.execute("SELECT session_id, start_t, end_t FROM sessions ORDER BY start_t").fetchall()
        self.ss_t = [r[1] for r in self.ss]
        self._tl_t0, self._tl_t1, self._tl_end = array("d"), array("d"), array("d")
        latest = float("-inf")
        for t0, t1 in db.execute("SELECT t0, t1 FROM timeline ORDER BY t0, rowid"):
            self._tl_t0.append(t0)
            self._tl_t1.append(t1)
            latest = max(latest, t1)
            self._tl_end.append(latest)

    def level(self, t):
        i = bisect.bisect_right(self.lv_t, t)
        return self.lv[i - 1] if i else None

    def session(self, t):
        i = bisect.bisect_right(self.ss_t, t)
        if not i:
            return None
        sid, _t0, t1 = self.ss[i - 1]
        return sid if t <= t1 + prep.OFFLINE_S else None

    def zone(self, t, sid):
        i = bisect.bisect_right(self.zn_t, t)
        return self.zn[i - 1][0] if i and sid is not None and self.zn[i - 1][1] == sid else None

    def online(self, a, b) -> float:
        """Play time inside [a, b]: the timeline's spans cut to the window.
        Only the spans that can touch it are walked, in the timeline's
        order, so the sum is the one a walk of every span gives, to the
        last bit. Walking them all for each change was 1.95 million turns
        and 0.9 s of a 3.4 s build on 58,000 events (2026-11-29)."""
        if b <= a:
            return 0.0
        lo = bisect.bisect_right(self._tl_end, a)
        hi = bisect.bisect_left(self._tl_t0, b)
        return float(sum(min(self._tl_t1[i], b) - max(self._tl_t0[i], a)
                         for i in range(lo, hi) if self._tl_t1[i] > a))

    def sessions_in(self, a, b) -> int:
        return sum(1 for _sid, t0, t1 in self.ss if t0 <= b and t1 >= a)


# ---------------------------------------------------------------- the tables

SCHEMA = """
CREATE TABLE state (kind TEXT, key TEXT, key_label TEXT, value TEXT, value_label TEXT, num REAL, source TEXT,
    from_t REAL, from_after_t REAL, to_t REAL, to_after_t REAL, basis TEXT, read_id TEXT, level INTEGER,
    session_id INTEGER, zone TEXT, from_local TEXT, to_local TEXT);
CREATE TABLE state_changes (kind TEXT, key TEXT, key_label TEXT, old TEXT, old_label TEXT, new TEXT,
    new_label TEXT, delta REAL, op TEXT, source TEXT, after_t REAL, seen_t REAL, window_start_t REAL,
    window_s REAL, online_s REAL, sessions_in_window INTEGER, basis TEXT, read_id TEXT, level INTEGER,
    session_id INTEGER, zone TEXT, seen_local TEXT, after_local TEXT);
CREATE TABLE state_now (kind TEXT, key TEXT, key_label TEXT, value TEXT, value_label TEXT, source TEXT,
    from_t REAL, last_read_t REAL, agrees INTEGER, newest INTEGER);
CREATE TABLE state_one (kind TEXT, key TEXT, key_label TEXT, value TEXT, value_label TEXT, num REAL, source TEXT,
    from_t REAL, from_after_t REAL, to_t REAL, to_after_t REAL, basis TEXT, read_id TEXT, level INTEGER,
    session_id INTEGER, zone TEXT, from_local TEXT, to_local TEXT, sources TEXT, disagree INTEGER);
CREATE TABLE state_sources (kind TEXT, source TEXT, cadence TEXT, reads INTEGER, first_t REAL, last_read_t REAL,
    spans INTEGER, changes_since INTEGER, status TEXT, coverage_source TEXT, covers TEXT, caveat TEXT);
CREATE TABLE state_by_session (session_id INTEGER, kind TEXT, key TEXT, key_label TEXT, value TEXT,
    value_label TEXT, source TEXT, held TEXT, from_t REAL);
CREATE TABLE spec_now (source TEXT, spec_read TEXT, read_t REAL, read_local TEXT, source_status TEXT,
    talent_spells_since INTEGER, spells_since TEXT, trees_since TEXT, spell_last_t REAL, aura_fights INTEGER,
    fights_read INTEGER, auras_up TEXT, spec TEXT);
CREATE INDEX state_kind ON state(kind, key, from_t);
CREATE INDEX state_changes_kind ON state_changes(kind, seen_t);
"""

TABLES = ("state", "state_changes", "state_now", "state_one", "state_sources", "state_by_session", "spec_now")


def _loc(t):
    return None if t is None else prep._iso(t, prep.TZ)


def build(db, rows: list[dict], char: str) -> None:
    """The six tables, from prep's rows (one per record, `_t` set) and the
    tables prep already built (records, sessions, timeline), into the
    empty tables prep's schema made (SCHEMA)."""
    rd = reads(rows)
    sp = spans(rd)
    names = {}
    for s in sp:
        if s["value"] is not None and s["key_label"]:
            names.setdefault((s["kind"], s["key"]), s["key_label"])
    ctx = _Context(db)
    # Items from the same two bag or gear snapshots share a play-time window.
    online = functools.cache(ctx.online)
    state_rows, change_rows = [], []
    for s in sp:
        if s["value"] is None:
            s["key_label"] = names.get((s["kind"], s["key"]), s["key"])
        sid = ctx.session(s["from_t"])
        s.update(level=ctx.level(s["from_t"]), session_id=sid, zone=ctx.zone(s["from_t"], sid))
        state_rows.append((s["kind"], s["key"], s["key_label"], s["value"], s["value_label"], s["num"], s["source"],
                           s["from_t"], s["from_after_t"], s["to_t"], s["to_after_t"], s["basis"], s["read_id"],
                           s["level"], sid, s["zone"], _loc(s["from_t"]), _loc(s["to_t"])))
        if s["basis"] == "open_start":
            continue  # the source's first read: "since before", not a change
        if s["has_prev"] and s["old"] is not None:
            op = "remove" if s["value"] is None else "set"
        else:
            op = "add" if s["has_prev"] else "first"
        after = s["from_after_t"]
        start = after if after is not None else s["from_t"]
        delta = (s["num"] - s["old_num"]) if s["num"] is not None and s["old_num"] is not None else None
        change_rows.append((s["kind"], s["key"], s["key_label"], s["old"], s["old_label"], s["value"],
                            s["value_label"], delta, op, s["source"], after, s["from_t"], start,
                            s["from_t"] - start, online(start, s["from_t"]), ctx.sessions_in(start, s["from_t"]),
                            s["basis"], s["read_id"], s["level"], sid, s["zone"], _loc(s["from_t"]), _loc(after)))
    db.executemany(f"INSERT INTO state VALUES ({','.join('?' * 18)})", state_rows)
    db.executemany(f"INSERT INTO state_changes VALUES ({','.join('?' * 23)})", change_rows)
    _now(db, sp)
    _one(db, sp, ctx)
    _sources(db, rd, sp, change_rows)
    _by_session(db, sp, ctx)
    _spec_now(db)


def _now(db, sp: list[dict]) -> None:
    live = [s for s in sp if s["to_t"] is None]
    by: dict[tuple, list[dict]] = {}
    for s in live:
        by.setdefault((s["kind"], s["key"]), []).append(s)
    out = []
    for group in by.values():
        agrees = int(len({s["value"] for s in group}) == 1)
        top = max(s["to_after_t"] for s in group)
        for s in group:
            out.append((s["kind"], s["key"], s["key_label"], s["value"], s["value_label"], s["source"], s["from_t"],
                        s["to_after_t"], agrees, int(s["to_after_t"] == top)))
    db.executemany("INSERT INTO state_now VALUES (?,?,?,?,?,?,?,?,?,?)", out)


def _rank(s: dict) -> tuple:
    """state_one's pick among the spans in force: the one that started last
    (the newest information), then the better cadence, then the source."""
    cad = SOURCES.get(s["source"], ("on_demand",))[0]
    return (s["from_t"], -CADENCE.index(cad), s["source"])


def _one(db, sp: list[dict], ctx: _Context) -> None:
    by: dict[tuple, list[dict]] = {}
    for s in sp:
        by.setdefault((s["kind"], s["key"]), []).append(s)
    out = []
    for group in by.values():
        cuts = sorted({s["from_t"] for s in group} | {s["to_t"] for s in group if s["to_t"] is not None})
        pieces: list[list] = []
        for i, a in enumerate(cuts):
            b = cuts[i + 1] if i + 1 < len(cuts) else None
            live = [s for s in group if s["from_t"] <= a and (s["to_t"] is None or s["to_t"] > a)]
            if not live:
                continue
            best = max(live, key=_rank)
            srcs = sorted({s["source"] for s in live})
            dis = int(len({s["value"] for s in live}) > 1)
            if pieces and pieces[-1][0] is best and pieces[-1][2] == a:
                p = pieces[-1]
                p[2], p[3], p[4] = b, sorted(set(p[3]) | set(srcs)), max(p[4], dis)
                continue
            pieces.append([best, a, b, srcs, dis])
        for best, a, b, srcs, dis in pieces:
            sid = ctx.session(a)
            out.append((best["kind"], best["key"], best["key_label"], best["value"], best["value_label"], best["num"],
                        best["source"], a, best["from_after_t"], b, best["to_after_t"], best["basis"],
                        best["read_id"], ctx.level(a), sid, ctx.zone(a, sid), _loc(a), _loc(b), ",".join(srcs), dis))
    db.executemany(f"INSERT INTO state_one VALUES ({','.join('?' * 20)})", out)


def _talent_spells(db) -> set[str]:
    """The class's talent spells (data/class-reference.json), as state keys."""
    from wowstats import talents as talentsmod

    row = db.execute("SELECT value FROM meta WHERE key = 'class'").fetchone()
    token = talentsmod.class_token(row[0] if row else None) or ""
    return {str(spell) for _name, _tree, spell, _ in _talent_defs(token).values() if spell}


def _same_fact(kind: str, c: tuple, talent_spells: set[str]) -> bool:
    """Whether a stored change `c` (a state_changes row) is news about what
    a source's `kind` reads: a change of the same kind, and for the talents
    (talent, talent_tree, talent_spec) any talent change, a talent spell
    learned included: the changes storemodels.build_at ends a build in
    force on. A weapon skill-up says nothing of the talents."""
    if kind.startswith("talent"):
        return str(c[0]).startswith("talent") or (c[0] == "spell" and str(c[1]) in talent_spells)
    return c[0] == kind


def _sources(db, rd, sp, change_rows) -> None:
    pairs = dict.fromkeys(KINDS)
    talent_spells = _talent_spells(db)
    for x in rd:
        pairs.setdefault((x["kind"], x["source"]), None)
    out = []
    for kind, source in pairs:
        mine = [x["t"] for x in rd if x["kind"] == kind and x["source"] == source]
        n_spans = sum(1 for s in sp if s["kind"] == kind and s["source"] == source)
        last = max(mine) if mine else None
        # Sources saving at the same logout land seconds apart: a change
        # stored within one session gap of this source's newest read is the
        # same save, not one it missed. Only a change of what this kind
        # reads counts (_same_fact).
        since = 0 if last is None else sum(1 for c in change_rows
                                           if c[9] != source and c[11] > last + prep.OFFLINE_S
                                           and _same_fact(kind, c, talent_spells))
        cad, what = SOURCES.get(source, ("on_demand", source))
        # An event source records each change as it happens while it runs
        # (its coverage says when it didn't): quiet is no change. Any other
        # source stores a read only when it saves something new.
        status = "no_events" if not mine else ("outpaced" if since and cad != "event" else "current")
        covers, caveat = KINDS.get((kind, source), ("", ""))
        out.append((kind, source, cad, len(mine), min(mine) if mine else None, last, n_spans, since, status,
                    COVERAGE_OF.get(source), covers, " ".join(x for x in (what + ".", caveat) if x).strip()))
    db.executemany("INSERT INTO state_sources VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", out)


def held(s: dict, a: float, b: float) -> str:
    """How a span stands over [a, b]: whole (held for the whole of it),
    changed_inside (a change into or out of it fell inside), maybe_changed
    (a change window straddles an edge: it can't be placed)."""
    if s["from_t"] <= a:
        start = "whole"
    elif s["from_after_t"] is not None and s["from_after_t"] >= a:
        start = "inside"
    else:
        start = "maybe"
    # The change that ended it happened in (end_after, to_t]: for an event
    # source the next record is that change, to the second.
    end_after = s["to_t"] if s["basis"] == "event" and s["to_t"] is not None else s["to_after_t"]
    if s["to_t"] is None or end_after >= b:
        end = "whole"
    elif s["to_t"] <= b and end_after >= a:
        end = "inside"
    else:
        end = "maybe"
    return "maybe_changed" if "maybe" in (start, end) else "changed_inside" if "inside" in (start, end) else "whole"


def _by_session(db, sp, ctx: _Context) -> None:
    out = []
    for sid, a, b in ctx.ss:
        for s in sp:
            if s["from_t"] <= b and (s["to_t"] is None or s["to_t"] > a):
                # from_t: one row per span, and two spans of one value in a session
                # (solo, a party, solo again) were equal in every column without it.
                out.append((sid, s["kind"], s["key"], s["key_label"], s["value"], s["value_label"], s["source"],
                            held(s, a, b), s["from_t"]))
    db.executemany("INSERT INTO state_by_session VALUES (?,?,?,?,?,?,?,?,?)", out)


def spec_verdict(spec_read, status, talent_spells_since) -> str | None:
    """The spec a read stands for now: the build's own (the tree with the
    most points), or None, unknown, when its source is outpaced and the
    Recorder saw talent spells learned after the read. The owner's build
    read Discipline two days after Shadowform was learned (semantic check
    2026-11-29); which tree the new talents make is the reader's call, the
    evidence beside it."""
    return None if status == "outpaced" and talent_spells_since else spec_read


def _spec_now(db) -> None:
    """One row per source that read a build: its spec with what speaks for
    or against it now. Talent spells are the class's talents with a spell of
    their own (data/class-reference.json): the Recorder's learn records date
    them to the second, and a fight's auras show the ones that are up."""
    from wowstats import talents as talentsmod

    row = db.execute("SELECT value FROM meta WHERE key = 'class'").fetchone()
    token = talentsmod.class_token(row[0] if row else None) or ""
    of = {spell: (name, tree) for name, tree, spell, _ in _talent_defs(token).values() if spell}
    learned = [(prep._int(k), t) for k, t in db.execute(
        "SELECT key, seen_t FROM state_changes WHERE kind = 'spell' AND source = 'recorder' AND new IS NOT NULL "
        "ORDER BY seen_t, key")]
    learned = [(k, t) for k, t in learned if k in of]
    out = []
    for source, spec, read_t, status in db.execute(
            "SELECT n.source, n.value_label, s.last_read_t, s.status FROM state_now n JOIN state_sources s "
            "ON s.kind = n.kind AND s.source = n.source WHERE n.kind = 'talent_spec' ORDER BY n.source").fetchall():
        since = [(k, t) for k, t in learned if read_t is None or t > read_t]
        # Fights after the read whose auras are whole, and those with a talent's aura up on the player.
        fights = {t for (t,) in db.execute("SELECT t FROM fights WHERE COALESCE(auras_partial, 0) = 0 AND t > ?",
                                           (read_t or 0,))}
        up: dict[int, set] = {}
        for t, spell in db.execute("SELECT fight_t, spell_id FROM fight_auras WHERE on_unit = 'self' AND up_s > 0 "
                                   "AND fight_t > ?", (read_t or 0,)):
            if spell in of and t in fights:
                up.setdefault(spell, set()).add(t)
        names = sorted({of[k][0] for k, _ in since})
        trees = sorted({of[k][1] for k, _ in since if of[k][1]})
        auras = sorted(f"{of[k][0]} ({of[k][1]}) {len(v)}/{len(fights)}" for k, v in up.items())
        out.append((source, spec, read_t, _loc(read_t), status, len(since), ", ".join(names) or None,
                    ", ".join(trees) or None, max((t for _, t in since), default=None),
                    len(set().union(*up.values())) if up else (0 if fights else None), len(fights) or None,
                    ", ".join(auras) or None, spec_verdict(spec, status, len(since))))
    db.executemany(f"INSERT INTO spec_now VALUES ({','.join('?' * 13)})", out)


# ---------------------------------------------------------------- the dictionary

_SPAN_COLS = {
    "kind": "what kind of state: talent, talent_tree, talent_spec, spell, gear, skill, skill_cap, recipe, bag, "
            "bank, rep, stat, money, zone, subzone, bind (the inn), bind_zone (the zone the hearthstone was set in), "
            "rested_xp, level, group, pvp_rank",
    "key": "the stable id inside the kind: a talent's or spell's spell id, an inventory slot 1-19, a skill line "
           "id, an item id, a faction id, a stat or tree name; '' for a kind with one value (level, money...)",
    "key_label": "the key's name: Shadowform, Main hand, Tailoring",
    "value": "the value held: rank, item id, count, points, zone; NULL = absent (unlearned, slot empty, item gone) "
             "per a source that lists the whole set",
    "value_label": "the value in words: the item's name, 'Friendly, 4200 points', '3/5'",
    "num": "the value as a number when it is one, else NULL",
    "source": "who read it: recorder, polestar (required addons); syndicator, altoholic, wowsims, foreverdb, "
              "pvp (the PvP rank as the shipper merges three addons; optional). Two sources are two sets of "
              "spans, never merged",
}
DICTIONARY = {
    "state": ("Every piece of state the stored events show, one row per value held by one source (a span). "
              "Held for certain from from_t to to_after_t (to to_t for basis event: the next record is the "
              "change); changed into somewhere in (from_after_t, from_t]. "
              "State at time t: from_t <= t AND (to_t IS NULL OR t < to_t). Unchanged reads are not stored, so "
              "a value may have been read again after to_after_t without a row saying so.", {
        **_SPAN_COLS,
        "from_t": "the first stored read that shows this value, unix seconds",
        "from_after_t": "the last stored read of the same source and part before from_t (it showed the previous "
                        "value, or the key absent): the change happened after it; equals from_t for basis event; "
                        "NULL when unknown (open_start)",
        "to_t": "the first stored read that shows the next value; NULL = still in force",
        "to_after_t": "the last stored read that still shows this value",
        "basis": "how the lower bound is known: event (a Recorder record: the change itself, to the second), reads "
                 "(the previous stored read of the part, which had shown the old value more than once), first_seen "
                 "(that previous read is the only one that showed the old value: wide, the old value may have "
                 "been read again unstored any time after it), open_start (already there at the source's first "
                 "read: since before), approx (a read dated only by an archive commit or the shipper's clock)",
        "read_id": "source@from_t: the rows one read changed together (a respec's talents share one)",
        "level": "the character's level at from_t (newest record at or before it); NULL before the Recorder's "
                 "first record with a level: unknown",
        "session_id": "the session from_t falls in (or ends within 330 s of), NULL outside play",
        "zone": "the zone of the newest record at or before from_t in that session",
        "from_local": "from_t, local ISO time (meta.timezone)", "to_local": "to_t, local ISO time"}),
    "state_changes": ("One row per change the history saw: every span of state but a source's first read. A "
                      "change happened inside (window_start_t, seen_t]: it belongs to an hour or a session when "
                      "its window overlaps it, not only when it was seen in it.", {
        **{k: v for k, v in _SPAN_COLS.items() if k not in ("value", "value_label", "num")},
        "old": "the value before (NULL: absent, or unknown before an event source's first record: op first)",
        "old_label": "the value before, in words", "new": "the value after (NULL: removed)",
        "new_label": "the value after, in words", "delta": "new - old when both are numbers",
        "op": "first (an event source's first record of the key), add (absent before), remove (absent after), "
              "set (one value to another)",
        "after_t": "the last stored read that still showed the old state (state.from_after_t); equals seen_t for "
                   "basis event",
        "seen_t": "the first stored read that shows the new state", "window_start_t": "COALESCE(after_t, seen_t)",
        "window_s": "seen_t - window_start_t: 0 for an event; the wider, the less it can be placed",
        "online_s": "recorded play inside the window (timeline): not a bound, a session the Recorder missed is "
                    "not in it",
        "sessions_in_window": "sessions overlapping the window: more than one means the change can't be put in "
                              "one session",
        "basis": "as state.basis", "read_id": "as state.read_id", "level": "level at seen_t",
        "session_id": "session of seen_t", "zone": "zone at seen_t", "seen_local": "seen_t, local ISO time",
        "after_local": "after_t, local ISO time"}),
    "state_now": ("The spans in force now, one row per source, with what each source last stored. Two sources "
                  "of one key that differ show agrees = 0; neither is hidden.", {
        **{k: v for k, v in _SPAN_COLS.items() if k != "num"},
        "from_t": "since when this source shows it", "last_read_t": "the newest stored read of this source that "
        "shows the value. Not the last time the source looked: an unchanged read is not stored, so it may have "
        "read the same value since; and a source that stopped reading looks the same. Compare with other "
        "sources' newer rows and state_sources.status",
        "agrees": "1 when every source in force for this key holds the same value (or only one does), 0 when not",
        "newest": "1 on the source(s) whose last_read_t is the newest for this key"}),
    "state_one": ("One value per (kind, key) at each moment, for joins against fights, sessions or records: the "
                  "spans of state cut where any source changes, each piece the span of the source that changed "
                  "last (then event before logout before login before on-demand). Same columns as state.", {
        **_SPAN_COLS, "from_t": "piece start", "to_t": "piece end, NULL = in force",
        "from_after_t": "the chosen span's", "to_after_t": "the chosen span's", "basis": "the chosen span's",
        "read_id": "the chosen span's", "level": "level at from_t", "session_id": "session of from_t",
        "zone": "zone at from_t", "from_local": "from_t, local", "to_local": "to_t, local",
        "sources": "the sources in force over the piece, comma-separated",
        "disagree": "1 when the sources in force over the piece hold different values"}),
    "state_sources": ("One row per kind and source the history can read, installed or not: how often it reads, "
                      "what it covers and what it can't see. reads = 0 means no event of that feed arrived for "
                      "this character (addon not installed, turned off, or never saved): unknown, never 'nothing "
                      "changed'.", {
        "kind": "as state.kind", "source": "as state.source",
        "cadence": "event (the change itself), logout, login (when the source saves or rescans), on_demand "
                   "(only when the player acts: its newest read may be old whatever happened since)",
        "reads": "stored reads of this kind by this source (0: none ever)",
        "first_t": "its first stored read: nothing before it is known from this source",
        "last_read_t": "its newest stored read (an unchanged read is not stored: a floor, not the last look)",
        "spans": "rows in state",
        "changes_since": "changes of what this kind reads (the same kind; for the talent kinds any talent "
                         "change, a talent spell learned included) other sources stored more than one session "
                         "gap (prep.OFFLINE_S) after last_read_t: the same logout's other saves don't count",
        "status": "no_events (reads 0: not installed, off, or never saved for this character; unknown, never "
                  "'nothing changed'), outpaced (a source that saves snapshots, and changes_since > 0: it "
                  "may be unchanged or have stopped saving, the store can't tell, so "
                  "its newest value is no proof of now), current (an event source with records: it records each "
                  "change while it runs, see coverage; or a snapshot source no other source has changed since)",
        "coverage_source": "the entry of the answer's own `coverage` block (every play_sql and query_metric "
                           "answer carries it, tools.coverage_for) that says whether this source was on: "
                           "recorder, polestar, gear; NULL for a source coverage doesn't track",
        "covers": "what the source sees", "caveat": "what the source is, and what it can't see"}),
    "spec_now": ("The spec each build read stands for now, with its evidence: one row per source that read a "
                 "build. A build is a snapshot (WoWSims saves on demand, ForeverDB at logout): the Recorder's "
                 "learn records and the combat log's auras say whether it still holds.", {
        "source": "who read the build (state.source)",
        "spec_read": "the tree with the most points on that source's newest build",
        "read_t": "when that build was read, unix seconds (state_sources.last_read_t)",
        "read_local": "the same, ISO local time",
        "source_status": "state_sources.status for the build: current or outpaced",
        "talent_spells_since": "talent spells the Recorder saw learned after read_t (a respec, or points spent "
                               "since); 0: none",
        "spells_since": "their names, comma separated", "trees_since": "the trees they belong to",
        "spell_last_t": "when the newest of them was learned, unix seconds",
        "aura_fights": "fights after read_t with a talent's aura up on the player (NULL: no fight with whole "
                       "auras after the read)",
        "fights_read": "fights after read_t whose auras are whole (fights.auras_partial 0); NULL: none",
        "auras_up": "each talent aura seen, its tree and in how many of those fights",
        "spec": "the spec now: spec_read, or NULL (unknown) when the source is outpaced and talent spells were "
                "learned after its read. Never guessed from the evidence"}),
    "state_by_session": ("The spans of state overlapping each session (sessions): what was held during it. One "
                         "row per span and session: a value held twice in a session (solo, a party, solo again) "
                         "is two rows, told apart by from_t.", {
        "session_id": "the session", **{k: v for k, v in _SPAN_COLS.items() if k != "num"},
        "held": "whole (held for the whole session), changed_inside (a change into or out of it fell inside the "
                "session), maybe_changed (a change window straddles the session's edge: it can't be placed)",
        "from_t": "when the span began (state.from_t), unix seconds: with kind, key and source it names the span, "
                  "and may be before the session"}),
}
