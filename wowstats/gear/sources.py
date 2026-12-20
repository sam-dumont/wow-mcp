"""Where an item comes from, for one character (Who): each source in
words with its effort, its gates (level, reputation, PvP rank, closed
content), its odds, and the build-wide memo of those answers.
"""

from __future__ import annotations

import contextlib
import contextvars
import copy
import dataclasses
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime

from wowstats import (
    crafting,
    endgame,
    forever,
    itemdata,
    questwork,
)
from wowstats.gear.refdata import _SIDE, Reference, _rule_value, _seen_words
from wowstats.gear.tables import (
    DROP_EASY,
    DROP_HARD,
    DROP_SOME,
    EASY,
    EFFORT,
    EFFORT_PENALTY,
    ENDGAME_LEVEL,
    HARD,
    HELD,
    LABEL_ORDER,
    LONG_SHOT,
    PVP_RULE,
    QUEST_AHEAD,
    REP_FLOOR,
    SOME,
    STANDING_IDS,
    STANDING_NAMES,
)
from wowstats.gear.weights import available_level, usability
from wowstats.gear.worn import _FIXED, item_for, suffix_base, with_likely_suffix

# --- sources -----------------------------------------------------------------


@dataclass
class Who:
    cls: str
    level: int
    side: int | None
    race_id: int | None
    professions: dict  # name (lower) -> rank
    done: set  # quest IDs handed in
    zone: str | None
    # Recipe spell IDs known per profession (lower-case name), from
    # DataStore_Crafts through the shipper's `recipes`; a profession missing
    # here is unknown, never "not learned".
    recipes: dict = field(default_factory=dict)
    skill_ranks: dict = field(default_factory=dict)  # SkillLine ID -> observed rank for equip requirements
    bags: set = field(default_factory=set)  # item IDs in the bags (wow-bags)
    # {faction id: (reaction 1-8, points from the start of Neutral)}, from
    # the Recorder's rep records and Altoholic's (reputations); None when
    # neither has sent any (unknown, never "not met").
    reps: dict | None = None
    # The PvP rank held (0-14): ForeverDB's armory snapshot, else 0 when
    # Altoholic's lifetime honorable kills are 0; None when unknown.
    pvp_rank: int | None = None
    # PvP rewards (is_pvp) count as sources: the player's toggle, default
    # off (owner, 2026-11-25: "PvP should be toggable too when leveling"),
    # always on in the PvP mode, where they are easy (pvp_mode).
    pvp: bool = False
    pvp_mode: bool = False
    today: str = ""  # YYYY-MM-DD, for closed_content
    # Where the character stands for a quest's work (wowstats.questwork):
    # its level, side, guide step, quests done and in the log.
    pos: questwork.Position | None = None


def _wing_area(area: dict, npc_id) -> dict | None:
    """The wing of a dungeon run in wings a creature stands in (its first, by
    the wings' order), as wowstats.plan.wings.split gives it; None for a
    dungeon run whole or a creature placed in none."""
    from wowstats.plan import wings

    if not npc_id or not wings.dungeon(area.get("name") or ""):
        return None
    # Static data (forever-db's area, the wings' file): once per creature and
    # process, not once per gear answer (26 a character a build, #0161).
    key = (area["name"], npc_id)
    if key not in _WINGS:
        at = wings.npc(area["name"], npc_id)
        aid = forever.area_id(area["name"])
        _WINGS[key] = next((w for _, w in wings.split(str(aid), area) if w["wing"] in at[:1]), None)
    got = _WINGS[key]
    return dict(got) if got is not None else None


_WINGS: dict[tuple, dict | None] = {}


def _source(ref: Reference, s: dict, who: Who, info: dict, item_id: int | None = None) -> dict | None:
    """One source of an item in the answer's shape, or None when this
    character can't take it (the other side's quest, another race's or
    class's, a quest already handed in), from content Forever hasn't opened
    (closed_content), or a PvP reward while PvP rewards don't count. Item-level equip requirements are checked
    by usability before any acquisition route is considered."""
    # A quest's zone as forever-db gives it: where it is done (a raid's
    # tier quest is handed in outside, its zone is the raid's).
    qz = (forever.quest(s["quest"]) or {}).get("zone") if s["kind"] == "quest" else None
    if closed_content(s, who.today or _today(), qz):
        return None
    pvp = is_pvp(s)
    if pvp and not (who.pvp or who.pvp_mode):
        return None
    if s["kind"] == "quest":
        return _quest_source(ref, s, who)
    if s["kind"] == "drop":
        return _drop_source(s, who)
    if s["kind"] == "craft":
        return _craft_source(ref, s, who, item_id)
    # ForeverDB's other kinds: a vendor, a reputation's quartermaster, a PvP
    # rank's, a container. The other side's are left out.
    if s.get("side") and who.side and _SIDE.get(s["side"]) not in (None, who.side):
        return None
    line = _OTHER_SOURCES.get(s["kind"])
    if line is None:
        return None
    return line(s, who, {"pvp": True, **({"by_playing": True} if who.pvp_mode else {})} if pvp else {})


def _quest_open(ref: Reference, s: dict, who: Who, q: dict) -> bool:
    """Whether the character can take the quest: its side, race and class, and not handed in yet."""
    if who.side and q.get("side") in (1, 2) and q["side"] != who.side:
        return False
    if q.get("race") and who.race_id and not (q["race"] >> (who.race_id - 1)) & 1:
        return False
    bit = ((ref.gear.get("CLASSES") or {}).get(who.cls) or {}).get("bit")
    if q.get("class") and bit and not (q["class"] // bit) % 2:
        return False
    return s["quest"] not in who.done


def _quest_source(ref: Reference, s: dict, who: Who) -> dict | None:
    q = (ref.data.get("quests") or {}).get(str(s["quest"]))
    if not q or not _quest_open(ref, s, who, q):
        return None
    fq = forever.quest(s["quest"]) or {}
    # What the quest really takes (wowstats.questwork): where the route
    # does it, its chain, its foe, its dungeon; its effort is that work's.
    dungeon = (forever.area(forever.quest_dungeon(s["quest"])) or {}).get("name") if q.get("dungeon") else None
    work = questwork.facts(s["quest"], who.pos or questwork.Position(level=who.level, done=who.done),
                           level=q.get("level") or fq.get("level"),
                           dungeon=dungeon or ("a dungeon" if q.get("dungeon") else None))
    work_effort = work.pop("effort")
    return {"kind": "quest", "quest_id": s["quest"], "name": q.get("name") or fq.get("name"),
            "zone": q.get("zone_name") or forever.quest_zone(s["quest"]), "part": fq.get("part"),
            "level": q.get("level"), "req_level": q.get("req"), "dungeon": bool(q.get("dungeon")),
            "choices": len(q.get("choices") or []), "work": work,
            "work_says": questwork.says(work, who.level), "work_effort": work_effort, **_basis(s)}


def _drop_source(s: dict, who: Who) -> dict | None:
    summon = (forever.data().get("summons") or {}).get(str(s.get("npc")))
    if summon and not who.bags.issuperset(summon["items"]):
        return None
    # Whether the zone is a dungeon or a raid, and its level range as the
    # game's Group Finder gives it (data/forever-reference.json): Forever's
    # own instances (City of Dalaran) included.
    a = forever.area(s.get("zone")) or {}
    out = {"kind": "drop", "boss": s.get("npc_name") if s.get("npc") or s.get("via") else None,
           "npc_id": s.get("npc") or None, "zone": s.get("zone_name") or a.get("name"),
           "chance_pct": s.get("pct"), "dungeon": a.get("instance") == "dungeon", **_basis(s)}
    if s.get("world"):  # a random world drop: no creature, maybe a level range
        out.update(world=True, levels_drop=[s["level_min"], s["level_max"]] if s.get("level_max") else None)
    elif s.get("npc") and not a.get("instance"):
        _open_world_foe(out, s["npc"])
    if not out["boss"] and (seen := [o for o in s.get("observed") or [] if o.get("boss")]):
        # A creature id no database names (forever-db has no row for it): the boss Polestar's recordings saw drop
        # it most, said as theirs.
        top = max(seen, key=lambda o: o.get("kills") or 0)
        out.update(boss=top["boss"], boss_from="Polestar's recorded kills")
    if summon:
        out["basis"] = ", ".join(filter(None, (out.get("basis"), summon["note"])))
    if s.get("rare"):
        out["rare"] = True
    if a.get("instance"):
        _instance_drop(out, a, s.get("npc"))
    return out


def _open_world_foe(out: dict, npc: int) -> None:
    """A creature in the open world: its name, levels and rank from forever-db (questwork.creature);
    ForeverDB.net names a creature it has no name for "NPC 268423", which is no name."""
    foe = questwork.creature(npc)
    if not out["boss"] or re.fullmatch(r"NPC \d+", str(out["boss"])):
        out["boss"] = foe.get("name")
    out["zone"] = out["zone"] or foe.get("zone")
    if foe.get("name"):
        out["foe"] = {k: foe[k] for k in ("levels", "rank", "elite") if k in foe}
    # No zone and no level in the data: it spawns nowhere yet
    # (forever-db 2026.11.2 names Zalfan Moonshadow, places it nowhere).
    out["unplaced"] = not (out["zone"] or foe.get("level"))


def _instance_drop(out: dict, a: dict, npc) -> None:
    """A dungeon or raid drop: the instance, its levels and when players go."""
    out["instance"] = a["instance"]
    if a.get("levels"):
        out["levels"] = a["levels"]
    if a.get("ideal"):  # when players go: Polestar's "For your level" starts there (wowstats.plan.vsguide)
        out["ideal"] = a["ideal"]
    # A dungeon run in wings: the wing the boss stands in, with its
    # own range (wowstats.plan.wings), so the Overview's move names
    # the Dungeons panel's line.
    w = _wing_area(a, npc)
    if w:
        out.update(zone=w["name"], levels=w["levels"], **({"ideal": w["ideal"]} if "ideal" in w else {}))


def _craft_source(ref: Reference, s: dict, who: Who, item_id: int | None) -> dict:
    prof = s.get("profession")
    rank = who.professions.get(str(prof).lower()) if prof else None
    known = recipe_known(who, prof, s.get("spell"))
    name = (ref.data.get("names") or {}).get(str(item_id)) or forever.item_name(item_id) if item_id else None
    pattern = pattern_in_bags(who, name) if known is not True else None
    # "Make it now" needs the recipe as well as the skill: a pattern in
    # the bags is learnt first, an unknown one is a find, and with no
    # recipe list (no DataStore_Crafts) it is never claimed.
    return {"kind": "craft", "profession": prof, "skill": None, "spell_id": s.get("spell"),
            "your_rank": rank, "skill_ok": True if rank is not None and known else None,
            "known": known, "pattern_item_id": pattern,
            "can_make": rank is not None and known is True, **_basis(s)}


def _vendor_source(s: dict, who: Who, tag: dict) -> dict:
    return {"kind": "vendor", "npc_id": s.get("npc"), "name": s.get("npc_name"), "zone": s.get("zone_name"),
            "map": s.get("map"), "x": s.get("x"), "y": s.get("y"), "price_copper": s.get("price") or None,
            **({"reputation_id": s["reputation"]} if s.get("reputation") else {}), **_basis(s), **tag}


def _reputation_source(s: dict, who: Who, tag: dict) -> dict:
    return {"kind": "reputation", "faction_id": s.get("faction"), "name": s.get("faction_name"),
            "standing": s.get("standing"), **rep_check(who, s.get("faction"), s.get("standing")), **_basis(s),
            **tag}


def _pvp_source(s: dict, who: Who, tag: dict) -> dict:
    rank = s.get("rank")
    have = who.pvp_rank
    return {"kind": "pvp", "rank": rank, "your_rank": have,
            "met": None if have is None or rank is None else have >= rank, **_basis(s), **tag}


def _container_source(s: dict, who: Who, tag: dict) -> dict:
    return {"kind": "container", "name": s.get("name"), "container_item_id": s.get("item"),
            **({"object_id": s["object_id"]} if s.get("object_id") else {}),
            **({"zone": (forever.area(s["zone"]) or {}).get("name")} if s.get("zone") else {}),
            "object": bool(s.get("object")), "chance_pct": s.get("pct"), **_basis(s)}


# ForeverDB's kinds past quests, drops and crafts, each its line (a PvP reward's carries the PvP tag).
_OTHER_SOURCES = {"vendor": _vendor_source, "reputation": _reputation_source, "pvp": _pvp_source,
                  "container": _container_source}


# One build's _source answers (source_memo): the page builds ~26 gear
# answers a character (every spec, mode and PvP toggle), and each asked
# _source again for every source of every item, though a source's line
# depends on the character, not on the weights (0.16.0 rebuild profile: the
# gear answers were 8 of a fixture build's 11.5 s). None: outside a build.
_SOURCE_MEMO: contextvars.ContextVar[dict | None] = contextvars.ContextVar("gear_source_memo", default=None)


@contextlib.contextmanager
def source_memo():
    """Share _source's answers between the gear answers of one build
    (wowstats.views.Views.build_scope); dropped when it ends."""
    if _SOURCE_MEMO.get() is not None:
        yield
        return
    tok = _SOURCE_MEMO.set({})
    try:
        yield
    finally:
        _SOURCE_MEMO.reset(tok)


def _plain(v):
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        return {f.name: _plain(getattr(v, f.name)) for f in dataclasses.fields(v)}
    if isinstance(v, (set, frozenset)):
        return sorted(map(str, v))
    if isinstance(v, dict):
        return sorted((str(k), _plain(x)) for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


def _who_key(ref: Reference, who: Who) -> str:
    """Everything _source reads of the character (all of Who) and the
    reference's quests, as one digest."""
    return hashlib.sha1(json.dumps([_plain(who), id(ref.data.get("quests")), id(ref.gear)],
                                   default=str).encode()).hexdigest()


def _copy(x: dict | None) -> dict | None:
    """A served line the caller may change (advise adds a craft's plan): its
    own top level and nested containers."""
    if x is None:
        return None
    return {k: dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v for k, v in x.items()}


def _source_shared(memo: dict | None, wk: str, ref: Reference, s: dict, who: Who, info: dict,
                   item_id: int | None) -> dict | None:
    """_source, once per character state and source within a build. A
    character's own craft sources are new dicts each answer: worked out."""
    if memo is None or s.get("kind") == "craft":
        return _source(ref, s, who, info, item_id)
    key = (wk, id(s), item_id)
    got = memo.get(key)
    if got is None or got[0] is not s:
        got = memo[key] = (s, _source(ref, s, who, info, item_id))
    return _copy(got[1])


def _digest(v) -> str:
    return hashlib.sha1(json.dumps(_plain(v), default=str).encode()).hexdigest()


def _item_for_shared(memo: dict | None, wk: str, ref: Reference, item_id: int, w: dict) -> dict | None:
    """item_for, once per item and weights within a build: the likely suffix is the costly part."""
    if memo is None:
        return item_for(ref, item_id, w)
    info = ref.item(item_id)
    if not suffix_base(ref, item_id, info):
        return info
    key = ("item", wk, id(ref.data.get("items")), item_id)
    got = memo.get(key)
    if got is None or got[0] is not info:
        got = memo[key] = (info, with_likely_suffix(ref, info, w))
    return got[1]


def _usability_shared(memo: dict | None, uk: tuple, ref: Reference, info: dict, cls: str, level: int,
                      who: Who) -> tuple[bool, str | None, int]:
    """usability, once per item and character state (class, level, side, skill ranks) within a build."""
    if memo is None or not info:
        return usability(ref, info, cls, level, who)
    key = ("use", uk, id(ref.gear), id(info))
    got = memo.get(key)
    if got is None or got[0] is not info:
        got = memo[key] = (info, usability(ref, info, cls, level, who))
    return got[1]


def _plan_shared(memo: dict | None, ck: str, x: dict, item_id: int, crafter) -> dict | None:
    """crafting.brief(crafting.plan(...)), once per craft source and crafter state within a build."""
    if memo is None:
        return crafting.brief(crafting.plan(x, item_id, crafter))
    key = ("plan", ck, item_id, json.dumps(x, sort_keys=True, default=str))
    if key not in memo:
        memo[key] = crafting.brief(crafting.plan(x, item_id, crafter))
    return copy.deepcopy(memo[key])


def rep_check(who: Who, faction, standing) -> dict:
    """A reputation source against the character's standing: `met`,
    `your_standing` and the points still to go; `met` None when no
    reputation was ever sent (Altoholic or the Recorder), False with
    `your_standing` None for a faction the character hasn't met."""
    need = STANDING_IDS.get(str(standing or ""))
    if who.reps is None or need is None:
        return {"met": None}
    have = who.reps.get(faction) or who.reps.get(str(faction))
    if not have:
        return {"met": False, "your_standing": None}
    reaction, points = have
    out = {"met": reaction >= need, "your_standing": STANDING_NAMES.get(reaction)}
    if reaction < need and points is not None:
        out["rep_to_go"] = max(0, REP_FLOOR[need] - points)
    return out


def runs_for(pct) -> int | None:
    """Expected kills (or runs) for a drop at `pct` percent: 1 / p."""
    return max(1, round(100 / pct)) if pct else None


def closed_content(s: dict, today: str, quest_zone=None) -> str | None:
    """What shut content a raw source belongs to, None when it counts
    (wowstats.endgame.closed: endgame is shut unless the meta's endgame
    section opens it, or ForeverDB.net saw the source in Forever).
    `quest_zone` is forever-db's zone name for a quest, `today` YYYY-MM-DD."""
    return endgame.closed(s, today, quest_zone)


def is_pvp(s: dict) -> bool:
    """A raw source that is a PvP reward: a PvP rank's, a battleground
    reputation's or its quartermaster's, or a PvP vendor's (PVP_RULE)."""
    k, v = s.get("kind"), _rule_value(PVP_RULE)
    if k == "pvp":
        return True
    if k == "reputation":
        return str(s.get("faction")) in (v.get("reputations") or {})
    # A vendor next to a battleground reputation is its quartermaster.
    return k == "vendor" and (str(s.get("npc")) in (v.get("vendors") or {})
                              or str(s.get("reputation")) in (v.get("reputations") or {}))


def _today() -> str:
    from datetime import UTC

    return datetime.now(UTC).date().isoformat()


def _drop_effort(pct, label, harder: bool = False) -> int:
    if pct is None:
        # No rate anyone measured: seen dropping in Forever is hard; only in
        # Classic's data (never seen in Forever, a world drop's Augural
        # Shroud) a long shot.
        e = LONG_SHOT if label in ("k", "c") else HARD
    else:
        e = EASY if pct >= DROP_EASY else SOME if pct >= DROP_SOME else HARD if pct >= DROP_HARD else LONG_SHOT
        if label == "k":  # Classic's rate, never seen in Forever: one bucket harder
            e = min(LONG_SHOT, e + 1)
    return max(e, HARD) if harder else e


def effort_basis(s: dict) -> str | None:
    """Why a source's effort is what it is when no measurement says it: a
    drop with no rate (none known, or one counted over too few kills,
    wowstats.rates.drop_rate) is put at "hard" or "long shot" by
    _drop_effort, an assumption, not a measured rate. "drop rate unknown"
    (with the kills counted, when some were); None when the effort comes
    from a rate or isn't a drop's."""
    if s.get("kind") not in ("drop", "container") or s.get("chance_pct") is not None:
        return None
    n = s.get("kills")
    return "drop rate unknown" + (f" ({n} kill{'s' if n != 1 else ''} counted)" if n else "")


def source_effort(s: dict) -> int:
    """How hard one source is (EFFORT): something to buy, hand in or make,
    or already held, is easy; a drop by its chance (the rate players saw in
    Forever over Classic's); a reputation or a PvP rank by what the
    character holds."""
    k = s.get("kind")
    if k == "vendor" and s.get("pvp") and not s.get("by_playing") and not s.get("reputation_id"):
        # A PvP vendor's gear outside the PvP weights: the honor and the rank
        # it asks aren't in the data, like a rank nothing recorded. A
        # battleground reputation's quartermaster is its reputation's effort
        # (by_effort, item_effort).
        return LONG_SHOT
    if k == "ah" and s.get("affordable") is False:
        # A listing the character can't pay for yet (owner, 2026-11-25:
        # Staff of Jordan at 84g with 16g 72s in the bags): saving the gold
        # first is some effort, never "easy". Gold not known: easy.
        return SOME
    if k == "quest":
        # The quest's work (wowstats.questwork): the route's, else its
        # chain, foe, dungeon and items to bring. Without it (a source built
        # by hand), a hand-in.
        return s.get("work_effort", EASY)
    if k in ("bags", "bank", "ah", "vendor") or s.get("by_playing"):
        # by_playing: a PvP reward while the gear is scored for PvP (owner,
        # 2026-11-25: "for pvp specific gear at 60 it'll automatically come
        # from PvP so it's easy").
        return EASY
    if k == "craft":
        # The plan weighs the real state: recipe held or not, gold, the
        # auction house the other way (wowstats.crafting.effort).
        if (s.get("plan") or {}).get("effort") is not None:
            return s["plan"].get("craft_effort", s["plan"]["effort"])
        return EASY if s.get("can_make") else SOME
    if k == "drop":
        if s.get("npc_id") and (not s.get("boss") or s.get("unplaced")) and not s.get("instance"):
            # A creature nobody names or places: nothing to go and kill.
            return LONG_SHOT
        return _drop_effort(s.get("chance_pct"), s.get("label"),
                            harder=bool(s.get("world") or s.get("instance") == "raid"))
    if k == "container":
        return _drop_effort(s.get("chance_pct"), s.get("label"))
    if k == "reputation":
        if s.get("met"):
            return EASY
        need = STANDING_IDS.get(str(s.get("standing") or ""), 8)
        return SOME if s.get("met") is False and need <= STANDING_IDS["Honored"] else HARD
    if k == "pvp":
        # A rank held is some effort (the quartermaster's price); one not
        # held, or not recorded (no ForeverDB snapshot), is never an
        # errand: the best possible, said with what is missing.
        return SOME if s.get("met") else LONG_SHOT
    return SOME


def effort_penalty(effort: int, level: int) -> float:
    """The share of an item's score its effort costs it in the ranking:
    EFFORT_PENALTY while levelling, nothing at ENDGAME_LEVEL."""
    return 0.0 if level >= ENDGAME_LEVEL else EFFORT_PENALTY[effort]


def ranking_value(gain: float, score: float, effort: int, factor: float, level: int) -> float:
    """What the upgrades sort on: the gain less the effort's share of the
    item's whole score (effort_penalty), times how it fits the spec
    (gearfit's factor)."""
    return (gain - score * effort_penalty(effort, level)) * factor


def item_effort(srcs: list[dict]) -> int:
    """An item's effort: its easiest source's (an auction house listing
    makes anything easy: buy it). No source: a long shot. A vendor next to
    a reputation or a PvP rank is that gate's quartermaster (ForeverDB lists
    both: Master Sergeant's Insignia, Officer Areyn and rank 3): the gate's
    effort, not a vendor's."""
    gated = any(x["kind"] in ("reputation", "pvp") for x in srcs)
    return min((source_effort(x) for x in srcs if not (gated and x["kind"] == "vendor")), default=LONG_SHOT)


def item_effort_basis(srcs: list[dict], effort: int) -> str | None:
    """effort_basis of the item's effort: set when every source at that
    effort is a drop with no rate, so the effort is an assumption."""
    at = [x for x in srcs if source_effort(x) == effort]
    bases = [effort_basis(x) for x in at]
    return bases[0] if at and all(bases) else None


def _listing(sale: dict, money: int | None, item_id: int | None = None) -> dict:
    """An auction house source as the effort reads it: whether the
    character's gold covers it (None: the gold isn't known). `item_id`: the
    page opens the item's price history from it."""
    return {"kind": "ah", **sale, **({"item_id": item_id} if item_id is not None else {}),
            "affordable": None if money is None else (sale.get("price_copper") or 0) <= money}


def action_source(sources: list[dict], level: int | None) -> dict | None:
    """First easy or moderate acquisition the character can take at this level."""
    gated = any(s.get("kind") in ("pvp", "reputation") and s.get("met") is not True for s in sources)
    for s in sources:
        kind = s.get("kind")
        if s.get("effort") in EFFORT[HARD:] or source_effort(s) > SOME:
            continue
        if kind == "ah" and (not s.get("price_copper") or s.get("affordable") is False
                             or s.get("seen_days_ago") not in (0, 1)):
            continue
        starters = (s.get("work") or {}).get("starters") or []
        if starters and not any(w["state"] in HELD for w in starters):
            continue
        if kind == "craft" and not s.get("can_make"):
            continue
        if kind in ("reputation", "pvp") and s.get("met") is not True or kind == "vendor" and gated:
            continue
        if level is not None:
            if kind == "quest" and ((s.get("req_level") or 0) > level or (s.get("level") or 0) > level + 3):
                continue
            if kind == "drop" and s.get("levels") and s["levels"][0] > level + 3:
                continue
        return s
    return None


def by_effort(srcs: list[dict]) -> list[dict]:
    """The sources easiest first (each tagged with its `effort`, a drop
    with its expected `runs`), ForeverDB's label order among equals."""
    out = []
    gated = [source_effort(x) for x in srcs if x["kind"] in ("reputation", "pvp")]
    for x in srcs:
        e = max(source_effort(x), min(gated)) if gated and x["kind"] == "vendor" else source_effort(x)
        x = {**x, "effort": EFFORT[e]}
        if effort_basis(x):
            x["effort_basis"] = effort_basis(x)
        if x["kind"] in ("drop", "container") and x.get("chance_pct"):
            x["expected_runs"] = runs_for(x["chance_pct"])
        out.append(x)
    return sorted(out, key=lambda x: (EFFORT.index(x["effort"]), LABEL_ORDER.get(x.get("label") or "", 0)))


def _basis(s: dict) -> dict:
    """A ForeverDB source's credit and how sure it is (its label), in the
    answer: `via`, `label`, `basis` (words), and a drop's looted kills."""
    placement = {"placement": s["placement"]} if s.get("placement") else {}
    if s.get("via") in ("eg-link", "reviewed-loot"):
        basis = "seen in EG Link loot windows" if s["via"] == "eg-link" else "corroborated Forever drop"
        return {"via": s["via"], "basis": basis}
    if s.get("via") == "forever-db":
        return {"via": "forever-db", "basis": "forever-db loot table", **placement}
    if s.get("via") == "client-recipe":
        return {"via": "client-recipe", "basis": "Forever client recipe"}
    if s.get("via") == "client":
        return {"via": "client", "basis": "Forever client item data"}
    if s.get("via") == "polestar-guide":
        return {"via": s["via"], "basis": "Polestar's Library Books guide"}
    if s.get("via") == "polestar-recording":
        return {"via": s["via"], "basis": "seen in Polestar recordings", "voters": s["voters"], **placement}
    if s.get("via") != "foreverdb":
        return {}
    codex = s.get("codex")
    if codex and s.get("observed"):
        # The Codex's creature over ForeverDB's sightings of another boss
        # (codex_over): uncertain, both sources said, the sample size too.
        o = s["observed"]
        return {"via": "polestar-codex", "uncertain": True,
                "basis": f"uncertain: Polestar's Codex names {codex['boss']} ({codex['from']}); "
                         "ForeverDB.net saw it from " + "; ".join(_seen_words({**x, "npc_name": x["boss"]}) for x in o),
                "observed": o, **({"kills": s["kills"]} if s.get("kills") else {})}
    out = {"via": "foreverdb", "label": s.get("label"), "basis": itemdata.BASIS.get(s.get("label") or "")}
    if s.get("reviewed"):
        out["basis"] = "earlier ForeverDB.net sighting, independently corroborated"
    if s.get("kills"):
        out["kills"] = s["kills"]
    if codex:
        # The Codex names the same boss (codex_over): its rate beside
        # ForeverDB's, or in place of a sighting without one.
        rate = f"{codex['pct']}%" if codex.get("pct") is not None else ""
        if s.get("rate_from") == "codex":
            out["basis"] += f", rate from Polestar's Codex ({codex['from']})"
            out["rate_from"] = "Polestar's Codex"
        elif s.get("uncertain"):
            out["basis"] = (f"uncertain: seen {_seen_words(s)} on ForeverDB.net, Polestar's Codex says "
                            f"{rate or 'no rate'} ({codex['from']})")
            out["uncertain"] = True
        else:
            out["basis"] += ", Polestar's Codex agrees" + (f" at {rate}" if rate else "")
    return out


def basis_words(s: dict) -> str:
    """How sure a source is, for a line: "seen in Forever", "Classic data,
    may differ in Forever"; "" for a source without a label."""
    return s.get("basis") or ""


def chance_words(s: dict) -> str:
    """A drop's chance, with the looted kills it was measured over when
    players saw it in Forever: "43.75% over 16 kills"; "" when unknown."""
    if s.get("chance_pct") is None:
        return ""
    out = f"{s['chance_pct']}%" + (f" over {s['kills']} kills" if s.get("kills") else "")
    runs = runs_for(s["chance_pct"])
    if runs and runs > 1:
        # What 1 / p means at the keyboard (owner, 2026-11-24): "about 3,333 runs".
        out += f", about {runs:,} {'runs' if s.get('instance') else 'kills'}"
    return out


def craft_status(s: dict) -> str:
    """What stands between the character and making a craft source, in
    words, for every reader (MCP, planner, coach): the skill, then the recipe.
    The reagents aren't in the data, so "make it" always says to check them."""
    if (s.get("plan") or {}).get("line"):
        return s["plan"]["line"]
    prof, need, rank = s.get("profession") or "the profession", s.get("skill"), s.get("your_rank")
    if rank is None:
        return f"a {prof} crafter makes it: buy it or ask one"
    steps = []
    if need is not None and rank < need:
        steps.append(f"reach {prof} {need} (you have {rank})")
    pattern = s.get("pattern_item_id")
    if s.get("known") is False:
        steps.append(f"learn {forever.item_name(pattern) or 'the pattern'}, in your bags" if pattern
                     else "find and learn its recipe (you don't know it)")
    elif s.get("known") is None:
        steps.append(f"learn {forever.item_name(pattern) or 'the pattern'} in your bags if you haven't" if pattern
                     else "check you know the recipe (no recipe list: Altoholic saves it)")
    if steps:
        return "first " + ", then ".join(steps)
    return f"you know the recipe and have {prof} {rank}: make it once you have the materials (not checked)"


# Recipe items are named after what they teach: "Pattern: Shadow Circlet".
RECIPE_PREFIX = re.compile(r"^(Pattern|Formula|Plans|Recipe|Schematic|Manual|Design|Technique|Tome): ")


def recipe_known(who: Who, profession, spell) -> bool | None:
    """Whether the character knows the recipe: True or False from its
    profession's recipe list, None when there is no list for it."""
    got = who.recipes.get(str(profession or "").lower())
    if got is None or not spell:
        return None
    return int(spell) in got


def pattern_in_bags(who: Who, item_name: str | None) -> int | None:
    """The ID of a recipe item in the bags that teaches `item_name`."""
    if not item_name:
        return None
    for i in sorted(who.bags):
        n = forever.item_name(i) or ""
        if RECIPE_PREFIX.match(n) and RECIPE_PREFIX.sub("", n) == item_name:
            return i
    return None


def _says(q: dict) -> tuple:
    return bool(q.get("zone")), bool(q.get("boss")), -(q.get("req_level") or 0)


def _same(x: dict):
    """What makes two sources the same line for a player: a quest by its
    name (the data has some quests twice, a copy with no zone under another
    ID), a drop by its boss and zone, a craft by its recipe."""
    if x["kind"] == "quest":
        return ("quest", x.get("name") or x.get("quest_id"))
    if x["kind"] == "drop":
        return ("drop", x.get("boss") or "", x.get("zone") or "")
    if x["kind"] == "craft":
        return ("craft", x.get("profession"), x.get("spell_id") or x.get("skill"))
    return (x["kind"], x.get("npc_id") or x.get("faction_id") or x.get("rank") or x.get("name"))


def _dedupe(srcs: list[dict]) -> list[dict]:
    """One line per source as the player reads it; of two copies, the one
    that says the most (a zone, a boss)."""
    best: dict = {}
    out: list[dict] = []
    for x in srcs:
        k = _same(x)
        if k not in best:
            best[k] = x
            out.append(x)
        elif _says(x) > _says(best[k]):
            out[out.index(best[k])] = x
            best[k] = x
    return out


def tradeable(info: dict) -> bool:
    """Whether a drop of this item can reach the auction house: it binds when
    equipped or used (the client's ItemSparse Bonding, data/game-items.json
    `bind`). An item that never binds isn't claimed: no `bind` is also what
    a file from before the column says."""
    return info.get("bind") in ("equip", "use")


def buyable(info: dict, level: int) -> bool:
    """Whether an auction house listing of this item's ID is an upgrade to
    buy at this level. Not an uncommon or better item whose only stats are
    armor or weapon damage: a random-suffix base ("of the Owl" lives in the
    link, and the ID's price is the cheapest suffix listed). Not an item
    with no required level in the item table (Forever's own items, many
    endgame ones) before the level it counts from (available_level)."""
    if (info.get("quality") or 0) >= 2 and not (set(info.get("stats") or {}) - _FIXED):
        return False
    return bool(info.get("req")) or available_level(info) <= level


def _source_level(src: dict) -> int:
    """ForeverDB's quest rule: a reward counts once its quest is at most
    QUEST_AHEAD levels above (the game lets some be taken ten levels early,
    nobody does them there), and never before the quest can be taken."""
    if src["kind"] != "quest":
        return 0
    return max(src.get("req_level") or 0, (src.get("level") or 0) - QUEST_AHEAD)


def gates(at: int, level: int, sources: list[dict]) -> list[dict]:
    """What stands between the character and the item, each with what it
    needs and what he has: the level to wear it (or to take its quest), and
    for an item only a craft gives, the profession's skill when he has the
    profession ("skill", Icy Cloak: Tailoring 200, he has 119) or a crafter
    or the auction house when he hasn't ("buy", not a wait). A vendor's price
    is no gate; an item only a reputation or a PvP rank gives never gets
    here (a long shot: item_effort)."""
    out = []
    if at > level:
        out.append({"kind": "level", "need": at, "have": level})
    crafts = [s for s in sources if s["kind"] == "craft"]
    if crafts and len(crafts) == len(sources) and not any(s.get("can_make") for s in crafts):
        s = min(crafts, key=lambda s: (s.get("skill") or 0) - (s.get("your_rank") or 0))
        if s.get("your_rank") is None:
            kind = "skill" if (s.get("plan") or {}).get("bind_on_pickup") else "buy"
            out.append({"kind": kind, "profession": s.get("profession"), "need": s.get("skill"), "have": None})
            return out
        if s.get("skill") is not None and s["your_rank"] < s["skill"]:
            out.append({"kind": "skill", "profession": s.get("profession"), "need": s.get("skill"),
                        "have": s["your_rank"]})
        # The recipe: learnt from the pattern in the bags, or still to find.
        # Without a recipe list or a verified rank, ask the player to check.
        if s.get("known") is False:
            learn = (s.get("plan") or {}).get("learn") or {}
            kind = "learn" if s.get("pattern_item_id") else "recipe"
            if learn.get("kind") == "trainer":
                kind = "trainer_recipe"
            out.append({"kind": kind,
                        "profession": s.get("profession"), "need": s.get("pattern_item_id"), "have": None})
        elif s.get("known") is None and (s.get("skill") is None or s["your_rank"] >= s["skill"]):
            out.append({"kind": "check_recipe", "profession": s.get("profession"), "need": None, "have": None})
    return out


def in_zone(src: dict, zone: str | None) -> bool:
    """A source in the zone the character is in now: the advice's `here`,
    gear_options' `in_current_zone`, one rule."""
    return bool(zone and src.get("zone") and src["zone"].lower() == zone.lower())


# Names of items that were never meant to be worn (test, placeholder and
# creature-only rows the client's tables keep).
_NOT_LOOT = re.compile(r"^\(?OLD|^(?i:monster|deprecated|qa ?test|\[ph|placeholder|unused|test(?!ament))"
                       r"|(?i:\b(test|debug)\b)")


def unsourced(ref: Reference) -> list[tuple[int, dict]]:
    """Gear with stats and no source we know (owner, 2026-11-24: shown in the
    BiS like ForeverDB does, "where: unknown", never as an upgrade to go and
    get): uncommon or better, not a random-suffix base (its stats are a
    guess), not a placeholder, and in Forever's own client (an item only
    Classic Era describes may not exist there)."""
    if ref.nowhere is None:
        sources = ref.data.get("sources") or {}
        era = set(ref.data.get("era_only") or ())
        names = ref.data.get("names") or {}
        out = []
        for sid, info in (ref.data.get("items") or {}).items():
            if (sid in sources or sid in era or not 2 <= (info.get("quality") or 0) <= 5 or not info.get("stats")
                    or _NOT_LOOT.search(names.get(sid) or "") or suffix_base(ref, int(sid), info)):
                continue
            out.append((int(sid), info))
        ref.nowhere = out
    return ref.nowhere


def rep_words(s: dict) -> str:
    """What the character holds against a reputation source, in words."""
    if s.get("met"):
        return f" (you're {s.get('your_standing')})"
    if s.get("met") is None:
        return " (your standing isn't recorded: Altoholic saves it)"
    if not s.get("your_standing"):
        return " (not met yet)"
    to_go = f": {s['rep_to_go']:,} rep to go" if s.get("rep_to_go") else ""
    return f" (you're {s['your_standing']}{to_go})"


def pvp_words(s: dict) -> str:
    """What the character holds against a PvP rank source, in words."""
    if s.get("your_rank") is None:
        return " (your PvP rank isn't recorded yet)"
    if s.get("met"):
        return f" (you hold rank {s['your_rank']})"
    you = "you have no PvP rank" if s["your_rank"] == 0 else f"you're rank {s['your_rank']}"
    return f" (rank {s.get('rank')} needed, {you})"
