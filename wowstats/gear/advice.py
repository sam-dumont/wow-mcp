"""The gear advice for one character (advise): a short run of named steps
over the candidates, the slots' picks and BiS, the weapon setups and the
upgrades.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from wowstats import (
    ahsource,
    classguide,
    craftdata,
    crafting,
    forever,
    quests,
    questwork,
)
from wowstats.gear.bis import (
    NO_BADGE,
    _paired_slots,
    _unknown_bis,
    _unknown_hands,
    ah_cost,
    alternatives,
    bis_badge,
    bis_by_slot,
    bis_gain,
    bis_order,
    left_out,
    pair_why,
    reach_words,
    standing_out,
    standings,
)
from wowstats.gear.refdata import Reference, reference
from wowstats.gear.rows import _item_out, _r, acquisition, is_held, label_acquisition, needs_partner, on_sale
from wowstats.gear.sheets import _num, held_where, newest_bags, newest_sheet
from wowstats.gear.sources import (
    _SOURCE_MEMO,
    Who,
    _dedupe,
    _digest,
    _item_for_shared,
    _listing,
    _plan_shared,
    _source_level,
    _source_shared,
    _today,
    _usability_shared,
    _who_key,
    action_source,
    buyable,
    by_effort,
    effort_penalty,
    gates,
    in_zone,
    is_pvp,
    item_effort,
    item_effort_basis,
    ranking_value,
    tradeable,
    unsourced,
)
from wowstats.gear.tables import (
    BADGE_LEGEND,
    DEFAULT_MODE,
    EASY,
    EFFORT,
    ENDGAME_LEVEL,
    EPS,
    EQUIPPED_SLOTS,
    HELD,
    LONG_SHOT,
    MAIN,
    MIN_UPGRADE,
    OFF,
    PAIRED,
    PAIRS,
    PER_SLOT,
    SIDES,
    SLOT_NAMES,
    SOON_LEVELS,
    GearError,
)
from wowstats.gear.weapons import WEAPON_INV, WeaponSetups, _held_part, spec_why
from wowstats.gear.weights import (
    _bank_mode,
    _export,
    available_level,
    bank_scoring,
    can_dual_wield,
    class_token,
    mode_at_level,
    mode_key,
    modes_out,
    resolve_spec,
    score_source,
    score_with,
    specs_of,
    weights_for,
)
from wowstats.gear.worn import Worn, compare, is_upgrade, options, worn_from


@dataclass
class _Ctx:
    cls: str
    level: int
    key: str
    how: str
    w: dict
    scoring: dict | None
    dual: bool
    who: Who
    worn: Worn
    worn_names: dict
    points: int | None = None  # talent points in the spec's tree (gearfit.capstone)
    mode: str = DEFAULT_MODE
    style: str = "any"  # ForeverDB's weapon style for the spec (WeaponSetups)


def _context(ref: Reference, sheet: dict, level, zone: str | None, done, spec: str | None,
             weights: str | None, mode: str | None = None, pvp: bool = False, log=None,
             route: dict | None = None, fights: dict | None = None, bank: bool = False) -> _Ctx:
    """What advise() and instance_loot() score with: the class, the spec's
    weights in the mode, what is worn. bank: PvE asked before 60 scores with
    the spec's level-60 PvE weights (bank_scoring), the items still the ones
    the character can use now and soon."""
    if not ref.available:
        raise GearError(ref.why)
    cls = class_token(sheet.get("class"))
    if not cls or cls not in (ref.gear.get("CLASSES") or {}):
        raise GearError("no class on the character sheet yet" if not cls else f"no stat weights for {cls}")
    if not level:
        raise GearError("no level for this character yet")
    level = int(level)
    key, how = resolve_spec(ref, cls, sheet, spec, weights)
    asked = mode_key(mode)
    mode = mode_at_level(mode, level)
    w, scoring = (bank_scoring(ref, cls, key) if bank and asked == "pve" and level < ENDGAME_LEVEL
                  else weights_for(ref, cls, key, mode, level))
    if w is None:
        raise GearError(f"no stat weights for {cls} {key}")
    # The character's own fights (wowstats.itemeffects.measures), for the
    # effects whose worth depends on the hits it takes; None: not counted.
    w["_fights"] = fights
    w["_level"] = level
    from wowstats import gearfit

    points = gearfit.spec_points(ref, cls, key, sheet)
    race_id = classguide.race_bit(sheet.get("race"), sheet.get("faction")).bit_length() or None
    prof = (ref.gear.get("PROFICIENCY") or {}).get(cls)
    dual = can_dual_wield(prof, level)
    who = Who(cls=cls, level=level, side=SIDES.get(str(sheet.get("faction") or "").lower()), race_id=race_id,
              professions={str(p.get("name") or "").lower(): p.get("rank") for p in sheet.get("professions") or []
                           if p.get("name") and isinstance(p.get("rank"), (int, float))},
              skill_ranks={int(sid): int(p["rank"]) for p in sheet.get("professions") or []
                          if (sid := _num(p.get("skill_id")) or craftdata.line_of(p.get("name")))
                          and isinstance(p.get("rank"), (int, float))},
              done=set(done or ()), zone=zone, recipes=recipe_lists(sheet.get("recipes")),
              reps=sheet.get("reps"), pvp_rank=sheet.get("pvp_rank"), pvp=bool(pvp), pvp_mode=mode == "pvp",
              today=_today())
    side = next((k.title() for k, v in SIDES.items() if v == who.side), None)
    who.pos = questwork.Position(level=level, side=side, guide=(route or {}).get("guide"),
                                 step=(route or {}).get("step"), done=who.done, log=set(log or ()))

    items = [i for i in sheet.get("items") or [] if isinstance(i, dict)]
    worn = worn_from(ref, items, w, sheet.get("worn_stats"))
    worn_names = {i.get("slot"): (worn.infos.get(i.get("slot")) or {}).get("name") or i.get("name") for i in items}
    return _Ctx(cls, level, key, how, w, scoring, dual, who, worn, worn_names, points, mode,
                (scoring or {}).get("style") or "any")


def recipe_lists(rows) -> dict[str, set]:
    """The shipper's `recipes` ([{profession, known: [spell IDs]}], from
    DataStore_Crafts) -> {profession (lower case): known spell IDs}. Only a
    profession whose recipe window was scanned is listed."""
    out: dict[str, set] = {}
    for r in rows or []:
        if isinstance(r, dict) and r.get("profession") and isinstance(r.get("known"), list):
            out[str(r["profession"]).lower()] = {int(n) for x in r["known"] if isinstance(n := _num(x), int)}
    return out


def advise(ref: Reference, sheet: dict, *, level: int, zone: str | None = None, done: set | None = None,
           spec: str | None = None, limit: int = 25, weights: str | None = None, every: bool = False,
           held: dict | None = None, market: dict | None = None, mode: str | None = None,
           pvp: bool = False, log=None, route: dict | None = None, fights: dict | None = None,
           bank: bool = False, craft_until: int | None = None, writ_turnins: dict | None = None,
           rows_from: int | None = None) -> dict:
    """The gear advice for one character.

    sheet: the newest wow-gear event (items, class, race, faction, spec,
    professions). every: also
    return `upgrades_all`, every upgrade before the per-slot cap (the
    analysis' upgrade_candidates and the planner's dungeon ranking need the
    drops a capped list leaves out). held: the newest wow-bags lists
    ({bags, bank}); an item held there has one source, {"kind": "bags"} or
    {"kind": "bank"}: equip it, or take it out of the bank first. market:
    wowstats.ahsource.market(): an item on sale now gets an "ah" source (one
    with no other source the character can use becomes a candidate too),
    with its price against his gold; the answer gets `ah`. mode: the
    weights' mode, Leveling (the default), PvP or PvE (mode_key). pvp: PvP
    rewards (a rank's or a battleground reputation's gear) count as sources;
    off by default, always on in the PvP mode (Who.pvp). log: the quests in
    the character's log; route: its guide position ({guide, step}, the
    Recorder's newest step): a quest source's work reads both
    (wowstats.questwork). fights: wowstats.itemeffects.measures(), what
    the effects that depend on hits taken are priced with. craft_until: a
    craft is also looked at up to this level (past SOON_LEVELS), for the
    professions view's target skill: such an item (`late`, its `level` the one
    to wear it) is only in `upgrades_all`, never a slot's pick or the capped
    list (Blackfury, Blacksmithing 300, left out at 53, 2026-12-08). writ_turnins: Views.writ_turnins, the
    writs handed in since the one-time rule (crafting.crafter_of). rows_from: the upgrade rows are written out
    only for items worn from this level on (a pre-alt's bracket, wowstats.prealt: the rows below it were each
    written again by every higher bracket and thrown away, 2026-12-20); the ranking still sees every candidate.

    The steps, in order: the run's inputs (_start), every item the character
    can get (_candidates), each slot's options and picks (_slot_options,
    _unknown_options, _picks), where the worn items stand, the BiS rows
    (_bis_rows), the weapon setups, the slots (_slot_rows), the upgrades
    (_upgrades, _capped) and the answer (_answer)."""
    run = _start(ref, sheet, level, zone, done, spec, weights, mode, pvp, log, route, fights, bank, held, market,
                 writ_turnins)
    cands, gated, pvp_left = _candidates(run, craft_until)
    worn = run.cx.worn
    gear_score = sum(worn.scores.values()) + worn.bonus(tuple(worn.ids), *worn.ids.values())
    rows = _Rows(run, gear_score)
    # Weapons are set against weapons: a two-hander against main hand + off
    # hand; a one-hand piece with what the other hand wears, and against a
    # worn two-hander with the best other hand the character holds or can
    # get and wear now (Gear.lua pairs it with the best piece in the bags).
    setups = WeaponSetups(cands, worn, run.cx.w, run.cx.dual, run.level, run.cx.worn_names, run.cx.style)
    per_slot = _slot_options(run, cands)
    unknown_hands = _unknown_options(run, gated, per_slot)
    picks = _picks(per_slot, worn, run.level, rows.fit_of)
    # Where each worn item stands against the best the slot can hold now
    # (owner, 2026-11-21: "show bis or second or a percentage of bis").
    rows.stand.update(standings(per_slot, worn, setups, run.level, gear_score))
    # The weapons' best possible (unsourced, a long shot), shown apart: the
    # standing measures against what can be got (owner, 2026-11-24).
    hands_unknown = _unknown_hands(run.ref, unknown_hands, setups, run.level)
    weapon_rows = {"now": setups.row("now", rows.out), "soon": setups.row("soon", rows.out)}
    bis_rows = _bis_rows(run, rows, per_slot, picks, setups, hands_unknown)
    weapon_setups = _weapon_setups(run, setups)
    slots_out = _slot_rows(run, rows, per_slot, picks, weapon_rows, bis_rows, pvp_left, hands_unknown)
    upgrades = _upgrades(run, rows, cands, setups, rows_from)
    return _answer(run, sheet, upgrades, _capped(upgrades), limit=limit, every=every, gear_score=gear_score,
                   stand=rows.stand, weapon_setups=weapon_setups, slots_out=slots_out)


@dataclass
class _Run:
    """What every step of one advise() call reads: the context (_Ctx), the
    reference with the character's own crafts in it, the bags and bank, the
    auction house, the crafter, and the build-wide memo's keys (source_memo)."""
    ref: Reference
    cx: _Ctx
    zone: str | None
    held: dict | None
    market: dict | None
    holding: dict[int, str]
    sale: dict
    money: int | None
    crafter: object
    bind_on_pickup: set
    who_pvp: Who
    pvp_off: bool
    memo: dict | None
    wk: str
    wkey: str
    uk: tuple
    ck: str
    wk_pvp: str

    @property
    def level(self) -> int:
        return self.cx.level

    def usability(self, info: dict, who: Who | None = None) -> tuple[bool, str | None, int]:
        return _usability_shared(self.memo, self.uk, self.ref, info, self.cx.cls, self.cx.level, who or self.cx.who)


def _start(ref: Reference, sheet: dict, level, zone, done, spec, weights, mode, pvp, log, route, fights, bank,
           held, market, writ_turnins) -> _Run:
    """advise()'s inputs: the context, what the bags and bank hold, the
    auction house, the crafter, and the keys the build-wide memo shares on."""
    cx = _context(ref, sheet, level, zone, done, spec, weights, mode, pvp, log, route, fights, bank)
    who = cx.who
    holding = held_where(held)
    who.bags = {i for i, where in holding.items() if where == "bags"}
    who.pos.inventory = held
    # What each craft takes, priced (wowstats.crafting): the recipe, the
    # skill-up on Polestar's route, the mats against the bags and bank, the
    # auction house the other way. Once per recipe and item.
    crafter = crafting.crafter_of(sheet, held, market, done=who.done, writ_turnins=writ_turnins, level=cx.level)
    sources = ref.data.get("sources") or {}
    personal = {i: c for i, c in crafting.gear_sources(crafter).items() if i not in sources and ref.item(i)}
    if personal:
        ref = replace(ref, data={**ref.data, "sources": sources | personal}, nowhere=None)
    pvp_off = not (who.pvp or who.pvp_mode)
    who_pvp = replace(who, pvp=True)
    memo = _SOURCE_MEMO.get()
    on = memo is not None
    # The keys the build-wide memo shares answers on (source_memo): the weights, what usability reads of the
    # character, and the crafter's whole state.
    return _Run(ref=ref, cx=cx, zone=zone, held=held, market=market, holding=holding,
                sale=(market or {}).get("items") or {}, money=(market or {}).get("money_copper"), crafter=crafter,
                bind_on_pickup=craftdata.reference().get("_bop", set()), who_pvp=who_pvp, pvp_off=pvp_off, memo=memo,
                wk=_who_key(ref, who) if on else "", wkey=_digest(cx.w) if on else "",
                uk=(cx.cls, cx.level, who.side, tuple(sorted((who.skill_ranks or {}).items()))) if on else (),
                ck=_digest(crafter) if on else "", wk_pvp=_who_key(ref, who_pvp) if on and pvp_off else "")


def _candidates(run: _Run, craft_until: int | None) -> tuple[list[dict], list[tuple], list[dict]]:
    """Every item this character can get, with its sources best first:
    what the bags and bank hold, what a source gives (_sourced), what is
    on sale and in no source. Also the long shots kept for the BiS
    (`gated`) and what the PvP rewards switch alone left out (`pvp_left`)."""
    cands = _held_candidates(run)
    gated: list[tuple[int, dict, list]] = []
    pvp_left: list[dict] = []
    plans: dict[tuple, dict | None] = {}
    for sid, srcs in (run.ref.data.get("sources") or {}).items():
        if c := _sourced(run, int(sid), srcs, craft_until, plans, gated, pvp_left):
            cands.append(c)
    cands.extend(_sale_candidates(run))
    return cands, gated, pvp_left


def _held_candidates(run: _Run) -> list[dict]:
    """What the bags and the bank hold that the character can wear now or soon: its one source is where it is."""
    out = []
    for item_id, where in run.holding.items():
        info = _item_for_shared(run.memo, run.wkey, run.ref, item_id, run.cx.w)
        if not info:  # not gear, or gear the advice doesn't score
            continue
        usable, _, min_level = run.usability(info)
        if usable and min_level <= run.level + SOON_LEVELS:
            out.append({"id": item_id, "info": info, "at": min_level, "sources": [{"kind": where}],
                        "effort": EASY, "here": False})
    return out


def _sourced(run: _Run, item_id: int, srcs: list, craft_until: int | None, plans: dict, gated: list,
             pvp_left: list) -> dict | None:
    """One item a source gives, as a candidate: its sources for this
    character best first, a craft's plan, the auction house beside them.
    None when the character can't use it, has no source of its own for it,
    or it comes later than the look-ahead; a long shot while levelling goes
    to `gated` instead."""
    ref, level, memo = run.ref, run.level, run.memo
    base = ref.item(item_id)
    # Even a long-shot BiS must be wearable now. Only profession planning
    # asks for crafts beyond the usual look-ahead.
    if not base or item_id in run.holding or available_level(base) > max(level + SOON_LEVELS, craft_until or 0):
        return None
    info = _item_for_shared(memo, run.wkey, ref, item_id, run.cx.w)
    usable, _, min_level = run.usability(info)
    if not usable:
        return None
    here_srcs = _with_auction(run, item_id, base, _here_sources(run, item_id, srcs, info, min_level, plans,
                                                                  pvp_left))
    if not here_srcs:
        return None
    here_srcs = by_effort(here_srcs)
    selected = action_source(here_srcs, level)
    if selected and selected is not here_srcs[0]:
        here_srcs = [selected, *(s for s in here_srcs if s is not selected)]
    effort = item_effort(here_srcs)
    if effort == LONG_SHOT and level < ENDGAME_LEVEL:
        # A pipe dream (a 0.03% Classic drop, a PvP rank out of reach)
        # with no auction house listing: while levelling, the slot's
        # best possible, shown with its odds, never an upgrade to chase
        # (owner, 2026-11-24). At ENDGAME_LEVEL it competes on its score.
        gated.append((item_id, info, here_srcs))
        return None
    at = max(min_level, min(_source_level(x) for x in here_srcs))
    late = at > level + SOON_LEVELS
    if late and not (craft_until and at <= craft_until and any(x["kind"] == "craft" for x in here_srcs)):
        return None
    return {"id": item_id, "info": info, "at": at, "sources": here_srcs, "effort": effort,
            "here": any(in_zone(x, run.zone) for x in here_srcs), **({"late": True} if late else {})}


def _here_sources(run: _Run, item_id: int, srcs: list, info: dict, min_level: int, plans: dict,
                  pvp_left: list) -> list[dict]:
    """An item's sources as this character can use them, a craft's with its
    plan. What the PvP rewards switch alone left out goes to `pvp_left`."""
    ref, level, who, memo = run.ref, run.level, run.cx.who, run.memo
    # The other side's reputation and its quartermaster, and PvP rewards
    # while they don't count, are left out source by source (_source:
    # foreverdb_sources gives a reputation's vendor its side and its
    # reputation, so Talisman of Arathor isn't an "easy" 72s buy for a
    # character who never queued).
    here_srcs = _dedupe([x for x in (_source_shared(memo, run.wk, ref, s, who, info, item_id) for s in srcs) if x])
    if not here_srcs and run.pvp_off and info["inv"] not in WEAPON_INV and any(is_pvp(s) for s in srcs):
        # Left out by the PvP rewards switch alone: kept aside so a slot
        # can say which better item that rule left out (left_out).
        got = _dedupe([x for x in (_source_shared(memo, run.wk_pvp, ref, s, run.who_pvp, info, item_id)
                                   for s in srcs) if x])
        # Only what the switch alone keeps out: wearable now, and no long
        # shot with it on (a PvP rank far off stays one).
        if got and max(min_level, min(_source_level(x) for x in got)) <= level \
                and item_effort(by_effort(got)) != LONG_SHOT:
            pvp_left.append({"id": item_id, "info": info, "sources": got})
    for x in here_srcs:
        if x["kind"] == "craft":
            _with_plan(run, x, item_id, plans)
    if not (who.pvp or who.pvp_mode) and any(is_pvp(s) for s in srcs):
        # A PvP rank's quartermaster goes with its rank (ForeverDB lists
        # both: Master Sergeant's Insignia, Officer Areyn and rank 3).
        here_srcs = [x for x in here_srcs if x["kind"] != "vendor"]
    return here_srcs


def _with_auction(run: _Run, item_id: int, base: dict, here_srcs: list[dict]) -> list[dict]:
    """The auction house beside an item's other sources: a listing on sale
    now, else the unpriced route for an item that can be traded."""
    level = run.level
    if item_id in run.sale and item_id not in run.bind_on_pickup and buyable(base, level):
        here_srcs.append(_listing(run.sale[item_id], run.money, item_id))
    elif tradeable(base):
        # Binds when equipped and no scan priced it: the auction house is
        # still a route, said beside the drop, with no price and no effort
        # of its own (Bow of Searing Arrows read "luck", 2026-12-08).
        # Not buyable()'s rule: that one keeps a random-suffix base's
        # cheapest-suffix price out, and here there is no price (the bow's
        # only stat is its damage, which buyable() reads as such a base).
        here_srcs = [{**x, "auction": "unpriced"} if x["kind"] in ("drop", "container") else x
                     for x in here_srcs]
    return here_srcs


def _with_plan(run: _Run, x: dict, item_id: int, plans: dict) -> None:
    """A craft source with its plan (wowstats.crafting): the skill it
    needs, whether the character can make it, the pattern held."""
    k = (x.get("spell_id"), item_id)
    if k not in plans:
        plans[k] = _plan_shared(run.memo, run.ck, x, item_id, run.crafter)
    if plans[k]:
        plan = plans[k]
        need = plan["skill"]["need"]
        x["pattern_item_id"] = plan["learn"]["pattern_id"] if plan["learn"]["kind"] == "held" else None
        rank = x.get("your_rank")
        x.update(plan=plan, skill=need, can_make=plan["can_make"],
                 skill_ok=(rank >= need if rank is not None and need is not None else
                           True if plan["can_make"] else None))


def _sale_candidates(run: _Run) -> list[dict]:
    """On sale, and in no source Polestar knows (most world-drop greens)."""
    ref, level = run.ref, run.level
    out = []
    for item_id, s in run.sale.items():
        info = ref.item(item_id)
        if (not info or item_id in run.holding or str(item_id) in (ref.data.get("sources") or {})
                or item_id in run.bind_on_pickup or not buyable(info, level)):
            continue
        usable, _, min_level = run.usability(info)
        if usable and min_level <= level + SOON_LEVELS:
            srcs = by_effort([_listing(s, run.money, item_id)])
            out.append({"id": item_id, "info": info, "at": min_level, "sources": srcs,
                        "effort": item_effort(srcs), "here": False})
    return out


class _Rows:
    """An upgrade row as the answer shows it (out), and the fit it ranks
    with (fit_of), once per item. `stand`: where each worn item stands,
    filled in once the picks are known (the rows' BiS badge reads it)."""

    def __init__(self, run: _Run, gear_score: float):
        self.run = run
        self.gear_score = gear_score
        self.fits: dict[int, dict] = {}
        self.stand: dict[int, dict] = {}

    def fit_of(self, c: dict) -> dict:
        # Who the item is built for and how it fits this spec (wowstats.gearfit):
        # a label on every row, and the factor the ranking applies.
        from wowstats import gearfit

        cx = self.run.cx
        if c["id"] not in self.fits:
            self.fits[c["id"]] = gearfit.fit(self.run.ref, c["info"], cx.cls, cx.key, cx.how, cx.level, cx.w,
                                             c["sources"], cx.points, cx.mode)
        return self.fits[c["id"]]

    def priced(self, srcs: list[dict], gain) -> list[dict]:
        return [ahsource.source(s, gain, self.run.market or {}) if s["kind"] == "ah" else s for s in srcs]

    def out(self, c: dict, r: dict) -> dict:
        # Against a random-suffix item without Battle.net's stats the gain is
        # against its likely suffix: no percent for a guess.
        run, stand, gear_score = self.run, self.stand, self.gear_score
        worn, w, level = run.cx.worn, run.cx.w, run.level
        vs = {r["slot"]} | ({OFF} if c["info"]["inv"] == 17 else set())
        unknown = bool(vs & worn.unknown)
        return {**_item_out(run.ref, c["id"], c["info"], w=w, as_offhand=r["slot"] == OFF), "level": c["at"],
                "slot": r["slot"], **({"set_changes": r["set_changes"]} if r.get("set_changes") else {}),
                "bis": None if unknown else bis_gain(stand.get(r["slot"]), r),
                **(dict(NO_BADGE) if unknown else bis_badge(stand.get(r["slot"]), r)),
                "slot_name": SLOT_NAMES.get(r["slot"]), "score": _r(r["new"], 2), "gain": _r(r["delta"], 2),
                # The gain as a share of everything worn: "+13.6, 4% of your
                # gear". Against a weak item the percent alone reads +427%.
                "gain_share_pct": _r(r["delta"] / gear_score * 100) if gear_score > 0 else None,
                "gain_pct": None if unknown else _r(r["pct"]), "fills_empty": r["empty"], "vs_unknown": unknown,
                "here": c["here"], "sources": self.priced(c["sources"], _r(r["delta"], 2)),
                "gates": gates(c["at"], level, c["sources"]), "fit": self.fit_of(c),
                "effort": EFFORT[c.get("effort", EASY)],
                # An effort no rate measured (effort_basis): said beside it.
                **({"effort_basis": b} if (b := item_effort_basis(c["sources"], c.get("effort", EASY))) else {}),
                # What the ranking sorts on: the gain, a little less for an item
                # built for someone else, less again when a group usually hands
                # it to them, less again the harder it is to get while levelling
                # (effort_penalty, on its whole score). The gain shown stays the gain.
                "value": _r(ranking_value(r["delta"], r["new"], c.get("effort", EASY), self.fit_of(c)["factor"],
                                          level), 2)}

    def worn_bis(self, slot: int) -> dict:
        """The worn item as its slot's BiS row."""
        run = self.run
        worn = run.cx.worn
        return {**_item_out(run.ref, worn.ids[slot], worn.infos.get(slot), run.cx.worn_names.get(slot), w=run.cx.w,
                            as_offhand=slot == OFF),
                "slot": slot, "slot_name": SLOT_NAMES.get(slot), "score": _r(worn.score(slot), 2), "worn": True}

    def bis_item(self, c: dict, r: dict) -> dict:
        """An item the character doesn't wear as its slot's BiS row."""
        row = self.out(c, r)
        row["effort"] = EFFORT[c.get("effort", LONG_SHOT)]  # the unknown bucket's are long shots
        return row


def _slot_options(run: _Run, cands: list[dict]) -> dict[int, dict]:
    """Per slot: the options now and the ones coming within SOON_LEVELS
    ({slot: {"now": [...], "soon": [...]}}, each (gain, -id, candidate,
    option)). Weapons go as setups (WeaponSetups), never here."""
    worn, w, dual = run.cx.worn, run.cx.w, run.cx.dual
    per_slot: dict[int, dict] = {}
    for c in cands:
        if c["info"]["inv"] in WEAPON_INV or c.get("late"):
            continue
        for o in options(c["info"], c["id"], worn, w, dual, every_slot=True):
            if o["slot"] in worn.unknown or worn.ids.get(o["slot"]) == c["id"]:
                continue
            bucket = "now" if c["at"] <= run.level else "soon"
            slot = per_slot.setdefault(o["slot"], {"now": [], "soon": []})
            slot[bucket].append((o["delta"], -c["id"], c, o))
    return per_slot


def _unknown_options(run: _Run, gated: list[tuple], per_slot: dict[int, dict]) -> list[tuple]:
    """The BiS also counts gear nobody says where to get (unsourced) and
    the long shots: a slot's own `unknown` bucket, so it never becomes an
    upgrade or a pick. Weapons stay out of it (a setup needs both hands'
    sources to mean anything): the two-handers and main hands come back,
    scored, for _unknown_hands."""
    ref, worn, w, dual = run.ref, run.cx.worn, run.cx.w, run.cx.dual
    unknown_hands: list[tuple[float, int, dict, int, list]] = []
    for item_id, info, srcs in [(i, x, []) for i, x in unsourced(ref)] + gated:
        if item_id in run.holding:
            continue
        usable, _, at = run.usability(info)
        if not usable or at > run.level:
            continue
        if info["inv"] in WEAPON_INV:
            if info["inv"] in (13, 17, 21):  # a two-hander, or a main hand with the best off hand there is
                unknown_hands.append((score_with(info, w, standalone=False) + worn.bonus((MAIN, OFF), item_id),
                                      item_id, info, at, srcs))
            continue
        c = {"id": item_id, "info": info, "at": at, "sources": srcs, "here": False}
        for o in options(info, item_id, worn, w, dual, every_slot=True):
            if o["slot"] not in worn.unknown and worn.ids.get(o["slot"]) != item_id:
                per_slot.setdefault(o["slot"], {"now": [], "soon": []}).setdefault("unknown", []).append(
                    (o["delta"], -item_id, c, o))
    return unknown_hands


def _pick(per_slot: dict[int, dict], slot: int, bucket: str, level: int, fit_of, exclude: frozenset = frozenset(),
          exclude_group: int | None = None) -> tuple | None:
    """A slot's pick in one bucket. ForeverDB's order: the score, then the
    higher item level, then the lower ID; each score less its effort's
    penalty (effort_penalty): while levelling an easier item wins unless the
    harder one is clearly better; at ENDGAME_LEVEL the score alone."""
    from wowstats import gearfit

    def adj(t) -> float:
        return t[3]["new"] * (1 - effort_penalty(t[2].get("effort", EASY), level))

    ranked = [t for t in sorted((per_slot.get(slot) or {}).get(bucket) or [],
                                key=lambda t: (adj(t), t[2]["info"].get("ilvl") or 0, t[1]), reverse=True)
              if t[2]["id"] not in exclude
              and not (exclude_group and t[2]["info"].get("unique_group") == exclude_group)]
    better = [t for t in ranked if t[0] > 0]
    if not better:
        return max(ranked, key=lambda t: (t[0], t[2]["info"].get("ilvl") or 0, t[1])) if ranked else None
    # Among the close ones, the one the upgrade list ranks first: its
    # value (ranking_value: the gain less the effort's share, times
    # gearfit's factor). Only those within the largest factor can change
    # places. The factor once multiplied the whole score here, so a 43%
    # dungeon drop (group loot, x0.85) lost 15% of its whole score and a
    # craft the character can't make yet beat it on a smaller gain (MCP
    # eval pve_shoulder, 2026-11-24: Green Silken Shoulders over Bloodmage Mantle).
    close = [t for t in better if adj(t) >= adj(better[0]) * gearfit.CLASS * gearfit.GROUP]
    return max(close, key=lambda t: (ranking_value(t[0], t[3]["new"], t[2].get("effort", EASY),
                                                   fit_of(t[2])["factor"], level),
                                     t[0], t[2]["info"].get("ilvl") or 0, t[1]))


def _picks(per_slot: dict[int, dict], worn: Worn, level: int, fit_of) -> dict[tuple, tuple | None]:
    """Each slot's pick now and soon ({(slot, bucket): option}); a pair of
    ring or trinket slots shares its items (Gear.lua compare)."""
    picks: dict[tuple, tuple | None] = {}
    for bucket in ("now", "soon"):
        for slot in EQUIPPED_SLOTS:
            if slot not in PAIRED:
                picks[(slot, bucket)] = _pick(per_slot, slot, bucket, level, fit_of)
        for a, b in PAIRS:
            # Gear.lua compare: an empty slot first, else the weaker of the two
            # takes the best item; the other gets the best one left (a quest
            # reward is one item, worn once).
            # Never the ring the other hand already wears: compare() calls it
            # equipped, and _pair's BiS leaves it out (the doll offered the
            # worn trinket again for an empty trinket slot).
            weak = min((a, b), key=lambda s: (s in worn.ids, s in worn.unknown, worn.score(s)))
            strong = b if weak == a else a
            on = frozenset(worn.ids[x] for x in (a, b) if x in worn.ids)
            pw = picks[(weak, bucket)] = _pick(per_slot, weak, bucket, level, fit_of, on)
            picks[(strong, bucket)] = _pick(per_slot, strong, bucket, level, fit_of,
                                            on | ({pw[2]["id"]} if pw else set()),
                                            pw[2]["info"].get("unique_group") if pw else None)
    return picks


def _top_of(per_slot: dict[int, dict], slot: int) -> tuple | None:
    """The option that scores most in a slot, now or unknown. Gear nobody
    says where to get stays out: no action to give, and unknown is not open
    (endgame content, owner 2026-11-25)."""
    rows = [t for b in ("now", "unknown") for t in (per_slot.get(slot) or {}).get(b) or ()
            if t[2]["sources"]]
    return max(rows, key=lambda t: (t[3]["new"], t[2]["info"].get("ilvl") or 0, t[1]), default=None)


def _bis_rows(run: _Run, rows: _Rows, per_slot: dict[int, dict], picks: dict[tuple, tuple | None],
              setups: WeaponSetups, hands_unknown: dict | None) -> dict[int, dict | None]:
    """Per slot, the pair the page leads with (owner, 2026-11-25: "this is
    what is the BiS, here is the realistic pick"): the item that scores
    most at this level whatever it takes (a long shot, gear nobody says
    where to get, an auction listing out of the gold), the worn one when
    nothing beats it; the weapons as one setup on the main hand."""
    worn, level, money = run.cx.worn, run.level, run.money
    bis_rows: dict[int, dict | None] = {}
    for slot in EQUIPPED_SLOTS:
        if slot in PAIRED or slot in (MAIN, OFF):
            continue
        t = _top_of(per_slot, slot)
        if slot in worn.ids and (t is None or t[3]["new"] <= worn.score(slot) + EPS):
            bis_rows[slot] = rows.worn_bis(slot)
        else:
            bis_rows[slot] = rows.bis_item(t[2], t[3]) if t else None
    for a, b in PAIRS:
        _bis_pair(run, rows, per_slot, picks, a, b, bis_rows)
    raw_weapons = setups.row("now", rows.out, raw=True)
    raw_total = (raw_weapons or {}).get("setup_score") or setups.current
    if hands_unknown and hands_unknown["sources"] and hands_unknown["score"] > raw_total + EPS:
        bis_rows[MAIN] = {**hands_unknown, "slot": MAIN, "slot_name": SLOT_NAMES[MAIN],
                          "setup_score": hands_unknown["score"]}
    elif raw_weapons is not None:
        bis_rows[MAIN] = raw_weapons
    elif worn.ids.get(MAIN) or worn.ids.get(OFF):
        hand = MAIN if worn.ids.get(MAIN) else OFF
        bis_rows[MAIN] = {**rows.worn_bis(hand), "setup_score": _r(setups.current, 2)}
    else:
        bis_rows[MAIN] = None
    bis_rows[OFF] = None
    for row in bis_rows.values():
        if row and not row.get("worn"):
            label_acquisition(row, level, money)
            row["cost"] = ah_cost(row.get("sources"), run.market,
                                  mate=(row.get("with") or {}).get("name") if needs_partner(row) else None)
    return bis_rows


def _bis_pair(run: _Run, rows: _Rows, per_slot: dict[int, dict], picks: dict[tuple, tuple | None], a: int, b: int,
              bis_rows: dict[int, dict | None]) -> None:
    """A pair of ring or trinket slots' BiS: the best two different items,
    as _pair: a worn one among them is its slot's BiS; the others go
    weakest slot first, as the picks."""
    worn = run.cx.worn
    on = {worn.ids[x] for x in (a, b) if x in worn.ids}
    found = {x: {t[2]["id"]: t for bucket in ("now", "unknown") for t in (per_slot.get(x) or {}).get(bucket) or ()
                 if t[2]["sources"] and t[2]["id"] not in on} for x in (a, b)}
    candidates = {**found[a], **found[b]}
    scores = {iid: t[3]["new"] - worn.bonus((t[3]["slot"],), iid) for iid, t in candidates.items()}
    groups = {iid: t[2]["info"].get("unique_group") for iid, t in candidates.items()}
    # The raw BiS breaks equal scores by item level and ID, as _top_of does for a single slot.
    ranked = sorted(candidates, key=lambda i: (scores[i], candidates[i][2]["info"].get("ilvl") or 0, -i),
                    reverse=True)
    chosen = _paired_slots(a, b, {i: scores[i] for i in ranked}, groups, worn)
    # Follow the picks' slot order when both raw BiS items can make that swap.
    pa, pb = (picks.get((x, "now")) for x in (a, b))
    ida, idb = ((p[2]["id"] if p and p[3]["delta"] > 0 else None) for p in (pa, pb))
    ga, gb = chosen.get(a), chosen.get(b)
    if ((ida and ida == gb) or (idb and idb == ga)) \
            and (ga is None or ga in found[b]) and (gb is None or gb in found[a]):
        chosen = {a: gb, b: ga}
    for x in (a, b):
        iid = chosen.get(x)
        if iid and iid == worn.ids.get(x):
            bis_rows[x] = rows.worn_bis(x)
        else:
            t = found[x].get(iid)
            bis_rows[x] = rows.bis_item(t[2], t[3]) if t else None


def _weapon_setups(run: _Run, setups: WeaponSetups) -> list[dict]:
    """Each setup's best on its own, wearable now (a two-hander; main hand +
    off hand), with its parts and where each is."""
    worn, w = run.cx.worn, run.cx.w

    def part_out(p: dict | None) -> dict | None:
        if p is None:
            return None
        if p["c"] is None:
            return {"item_id": p["id"], "name": run.cx.worn_names.get(MAIN if p["role"] != "off" else OFF)
                    or forever.item_name(p["id"]), "score": _r(p["score"], 2), "have": "worn"}
        srcs = p["c"]["sources"]
        held_in = srcs[0]["kind"] if srcs and all(x["kind"] in HELD for x in srcs) else None
        return {**_item_out(run.ref, p["c"]["id"], p["c"]["info"], w=w, as_offhand=p["role"] == "off"),
                "score": _r(p["score"], 2),
                "have": held_in or "get", "level": p["c"]["at"], "sources": [] if held_in else srcs[:2]}

    kinds = {} if worn.unranked(MAIN) else setups.by_kind(run.level)
    weapon_setups = []
    if "two" in kinds:
        weapon_setups.append({"setup": "two-hander", "score": _r(kinds["two"][0], 2), "worn": setups.worn_two,
                              "parts": [part_out(kinds["two"][1])]})
    if "pair" in kinds:
        weapon_setups.append({"setup": "main hand + off hand", "score": _r(kinds["pair"][0], 2),
                              "worn": not setups.worn_two and bool(worn.ids.get(MAIN)),
                              "parts": [x for x in (part_out(kinds["pair"][1]), part_out(kinds["pair"][2])) if x]})
    return weapon_setups


def _slot_rows(run: _Run, rows: _Rows, per_slot: dict[int, dict], picks: dict[tuple, tuple | None],
               weapon_rows: dict, bis_rows: dict[int, dict | None], pvp_left: list[dict],
               hands_unknown: dict | None) -> list[dict]:
    """One row per equipped slot: what is worn and where it stands, the
    best now and next, the BiS and the pick against it, what a reach rule
    left out."""
    from wowstats import gearfit

    cx, worn, level, money, ref = run.cx, run.cx.worn, run.level, run.money, run.ref
    stand, out = rows.stand, rows.out
    slots_out = []
    for slot in EQUIPPED_SLOTS:
        cur_id = worn.ids.get(slot)
        cur_info = worn.infos.get(slot)
        if worn.unranked(slot):
            best = nxt = None
        elif slot in (MAIN, OFF):
            now, soon = weapon_rows["now"], weapon_rows["soon"]
            best = now if now and now["slot"] == slot else None
            nxt = soon if soon and soon["slot"] == slot and (
                not now or soon["setup_score"] > now["setup_score"]) else None
        else:
            now, soon = picks[(slot, "now")], picks[(slot, "soon")]
            best = out(now[2], now[3]) if now and now[3]["delta"] > 0 else None
            # The next one counts when it beats both what is worn and the best now.
            nxt = soon if soon and soon[3]["delta"] > 0 and (not now or soon[3]["new"] > now[3]["new"]) else None
            nxt = out(nxt[2], nxt[3]) if nxt else None
        for row in (best, nxt):
            if row is not None:
                label_acquisition(row, level, money)
        bis = None if worn.unranked(slot) else bis_rows.get(slot)
        # Nothing for the slot matters much (mark_negligible): no BiS and no
        # pick against it, the slot's line instead; best/next keep their points.
        negligible = (stand.get(slot) or {}).get("negligible")
        if negligible:
            bis = None
        pick_row = (weapon_rows["now"] if slot == MAIN else None) if slot in (MAIN, OFF) else best
        if pick_row is not None and not pick_row.get("cost"):
            mate = (pick_row.get("with") or {}).get("name") if needs_partner(pick_row) else None
            pick_row["cost"] = ah_cost(pick_row.get("sources"), run.market, mate=mate)
        slots_out.append({
            # The slot's BiS (the most points at this level, whatever it
            # takes) and the pick against it (pair_why); weapons on the main
            # hand, as one setup.
            "bis": bis, "pick": pair_why(bis, pick_row, level) if bis else None,
            # The better item one of the two reach rules left out of the badge.
            "left_out": None if negligible or slot == OFF else left_out(
                ref, stand.get(slot), bis, [(c, o) for c in pvp_left
                                            for o in options(c["info"], c["id"], worn, cx.w, cx.dual, every_slot=True)
                                            if o["slot"] == slot]),
            # The slot's BiS when it is gear nobody says where to get: shown
            # with "where": "unknown", never as an upgrade (unsourced).
            "bis_unknown": (None if negligible or worn.unranked(slot) else hands_unknown if slot == MAIN
                            else None if slot == OFF
                            else _unknown_bis(ref, per_slot.get(slot), slot, worn, picks.get((slot, "now")))),
            "slot": slot, "slot_name": SLOT_NAMES[slot], "negligible": negligible,
            "standing": standing_out(stand.get(slot)) if cur_id else None,
            "current": ({**_item_out(ref, cur_id, cur_info, cx.worn_names.get(slot), w=cx.w, as_offhand=slot == OFF),
                         "score": _r(worn.scores.get(slot), 2),
                         "known": slot not in worn.unknown and cur_info is not None,
                         "random_suffix": slot in worn.unknown,
                         **({"stats": "unknown"} if slot in worn.unknown else {}),
                         # How the worn item fits the spec it's scored for, the
                         # same label an upgrade carries: a Shadow circlet on a
                         # Holy priest says so (seeded evaluation, wrong_spec_gear).
                         "fit": gearfit.fit(ref, cur_info, cx.cls, cx.key, cx.how, level, cx.w, [], cx.points, cx.mode)
                         if cur_info and slot not in worn.unknown else None} if cur_id else None),
            "best": best, "next": nxt})
    return slots_out


def _upgrades(run: _Run, rows: _Rows, cands: list[dict], setups: WeaponSetups,
              rows_from: int | None = None) -> list[dict]:
    """Next upgrades: Polestar's compare per item, one pick per quest's
    reward choices (Rewards.lua RankChoices: an upgrade first, then the
    larger gain, the higher score, the lower item ID). Weapons come as
    setups. Sorted as the answer lists them (alternatives marked)."""
    ups = _upgrade_options(run, cands, setups)
    best_of_quest: dict[int, tuple] = {}
    for c, r in ups:
        for s in c["sources"]:
            if s["kind"] == "quest" and s["choices"] > 1:
                cur = best_of_quest.get(s["quest_id"])
                rank = (r["delta"], r["score"], -c["id"])
                if cur is None or rank > cur[0]:
                    best_of_quest[s["quest_id"]] = (rank, c["id"])
    upgrades = []
    shown_setups: set = set()
    for c, r in ups:
        if rows_from and max(c["at"], (r.get("lead") or c)["at"]) < rows_from:
            continue
        if (u := _upgrade_row(run, rows, setups, c, r, best_of_quest, shown_setups)) is not None:
            upgrades.append(u)
    # By the share of BiS (owner, 2026-11-21): the slot furthest from its
    # best first (bis_order); in a slot, and for slots with no BiS to measure
    # against, the biggest gain in points (a percent says little against a
    # weak item), gains against a random-suffix item (scored on its base
    # only) after those.
    # Two values equal once rounded (a near tie whose effort penalty is under the rounding) go easier first,
    # never by item id: the penalty that made them equal is what tells them apart.
    upgrades.sort(key=lambda u: (not u["now"], bis_order(u), 1 if u["vs_unknown"] else 0, -(u["value"] or 0),
                                 EFFORT.index(u["effort"]) if u.get("effort") in EFFORT else len(EFFORT),
                                 u["item_id"]))
    alternatives(upgrades)
    return upgrades


def _upgrade_options(run: _Run, cands: list[dict], setups: WeaponSetups) -> list[tuple[dict, dict]]:
    """Each candidate against what is worn: (candidate, comparison) for
    every one that is an upgrade worth listing (MIN_UPGRADE)."""
    worn, w, dual, level, min_upgrade = run.cx.worn, run.cx.w, run.cx.dual, run.level, MIN_UPGRADE
    ups = []
    for c in cands:
        if c["info"]["inv"] in WEAPON_INV:
            r = setups.compare(c)
            found = [r]
            if (r and setups.worn_two and (r["lead"] is not c or not _held_part(r.get("with_part")))
                    and acquisition(c, level, run.money)["immediate"]):
                # What this purchase actually adds with items already owned. Keep the two-piece
                # project as a separate setup, with its own partner and score.
                found.append(setups.compare(c, owned_partner=True))
        else:
            found = [compare(c["info"], c["id"], worn, w, dual)]
        for r in found:
            if r is None or worn.unranked(r["slot"]) or r.get("equipped") or r["delta"] <= 0:
                continue
            if c["at"] <= level and not is_upgrade(r, c["at"], level, min_upgrade):
                continue
            if c["at"] > level and r.get("pct") is not None and r["pct"] < min_upgrade:
                continue
            ups.append((c, r))
    return ups


def _upgrade_row(run: _Run, rows: _Rows, setups: WeaponSetups, c: dict, r: dict, best_of_quest: dict,
                 shown_setups: set) -> dict | None:
    """One upgrade as the answer lists it; None when a better reward of the
    same quest leaves it no source, or its weapon setup is already listed."""
    level = run.level
    lead = r.get("lead") or c
    at = max(c["at"], lead["at"])
    c = lead
    srcs = [s for s in c["sources"]
            if not (s["kind"] == "quest" and s["choices"] > 1 and best_of_quest.get(s["quest_id"], (0, c["id"]))[1]
                    != c["id"])]
    if not srcs:
        return None
    u = {**rows.out({**c, "at": at, "sources": srcs}, r), "now": at <= level,
         **({"late": True} if c.get("late") else {})}
    if "with_part" in r:
        u["with"] = setups.partner(r, rows.out)
        mate = u["with"] or {}
        if (level < ENDGAME_LEVEL and mate.get("kind") == "get" and mate.get("effort")
                and EFFORT.index(mate["effort"]) > EFFORT.index(u["effort"])):
            # Half a weapon setup is as hard as the other half to get
            # (Orb of the Forgotten Seer needs a one-hander first): the
            # setup takes the harder effort, and ranks on it while
            # levelling (at ENDGAME_LEVEL the score decides).
            e = EFFORT.index(mate["effort"])
            u["effort"] = EFFORT[e]
            u["value"] = _r(ranking_value(r["delta"], r["new"], e, (u.get("fit") or {}).get("factor", 1.0),
                                          level), 2)
        # A main hand and its off hand are one setup: listed once.
        pair = frozenset((c["id"], (u["with"] or {}).get("item_id")))
        if pair in shown_setups:
            return None
        shown_setups.add(pair)
    label_acquisition(u, level, run.money)
    return u


def _capped(upgrades: list[dict]) -> list[dict]:
    """At most PER_SLOT a slot (a pair of ring or trinket slots counts as
    one): the list is for going out and getting things, twenty hats aren't.
    One already in the bags or the bank stays whatever the cap: it is the
    quickest way to that gain. So does the best one on sale a slot: a
    purchase away, often below the drops in points."""
    seen: dict[str, int] = {}
    capped = []
    bought: set[str] = set()
    immediate_slots: set[str] = set()
    for u in upgrades:
        if u.get("late"):  # craft_until's: the professions view's alone
            continue
        k = SLOT_NAMES.get(u["slot"], "")
        sale_here = on_sale(u) and k not in bought
        immediate = u["acquisition"]["immediate"] and k not in immediate_slots
        if is_held(u) or seen.get(k, 0) < PER_SLOT or sale_here or immediate:
            seen[k] = seen.get(k, 0) + 1
            capped.append(u)
            if immediate:
                immediate_slots.add(k)
            if on_sale(u):
                bought.add(k)
    return capped


def _answer(run: _Run, sheet: dict, upgrades: list[dict], capped: list[dict], *, limit: int, every: bool,
            gear_score: float, stand: dict, weapon_setups: list[dict], slots_out: list[dict]) -> dict:
    """advise()'s answer from its steps' parts."""
    from wowstats import favorplan, gearfit

    cx, ref, market = run.cx, run.ref, run.market
    cls, key, how, level, w, scoring, who, worn = cx.cls, cx.key, cx.how, cx.level, cx.w, cx.scoring, cx.who, cx.worn
    label = next((s["label"] for s in specs_of(ref, cls) if s["key"] == key), key)
    extra = {"upgrades_all": upgrades} if every else {}
    # The Favor gear plan (wowstats.favorplan): the Merchant's Favor patterns to buy for gear, from every upgrade
    # before the per-slot cap; absent when no Favor pattern makes one the character can craft and wear now.
    if fp := favorplan.plan(upgrades, run.crafter):
        extra["favor_plan"] = fp
    if market is not None:
        extra["ah"] = ahsource.summary(market, capped)
    return {**extra,
        "class": cls, "level": level, "zone": run.zone,
        "spec": {"key": key, "label": label, "source": how, "choices": specs_of(ref, cls),
                 # None: no spec picked and no talents, for a class whose specs
                 # differ in role (the fit labels then ask to pick one).
                 "role": gearfit.known_role(ref, cls, key, how),
                 "why": spec_why(ref, cls, key, label, how, sheet)},
        "weights": {k: _r(v, 4) for k, v in sorted(w.items()) if v and not k.startswith("_")},
        # The same weights as text for the Forever Leveling BiS addon
        # (wowstats.gearexport): the page's copy buttons, MCP gear `export`.
        "export": _export(cls, key, cx.mode, level),
        # Leveling, PvP or PvE (owner, 2026-11-23), and whose weights they are:
        # every score shown credits ForeverDB.net.
        "mode": _bank_mode(scoring) or modes_out(cx.mode, level), "scoring": scoring, "source": score_source(scoring),
        # The model and bracket that supplied this score.
        "score_source": score_source(scoring),
        # Whether PvP rewards count (the gear page's toggle, the MCP's `pvp`):
        # `forced` in the PvP mode, where they always do.
        "pvp_rewards": {"on": who.pvp or who.pvp_mode, "forced": who.pvp_mode},
        # What the badges measure against, and their colours (reach_words,
        # BADGE_LEGEND): the page and the MCP say these, nothing decided there.
        "badges": {**reach_words(who.pvp or who.pvp_mode, who.pvp_mode), "legend": [dict(x) for x in BADGE_LEGEND]},
        "min_upgrade_pct": MIN_UPGRADE, "soon_levels": SOON_LEVELS,
        # Each setup's best on its own, wearable now: what a BiS list per
        # setup shows next to the one best setup the upgrades rank.
        "weapon_setups": weapon_setups,
        **({"equipped_sets": worn.sets.summary()} if worn.sets and worn.sets.equipped else {}),
        "gear_score": None if worn.unknown and not worn.scores else _r(gear_score, 2),
        # What each slot's BiS scores, for rows scored elsewhere
        # (instance_loot): the same badge as the advice's.
        "bis_by_slot": bis_by_slot(stand),
        "slots": slots_out,
        # The top `limit`, plus whatever is in the current zone, already in
        # the bags or bank, or on sale below that: the page can put those first.
        "upgrades": capped[:limit] + [u for u in capped[limit:]
                                      if u["here"] or u["acquisition"]["immediate"] or on_sale(u)],
        "upgrades_total": len(capped),
        "data": ref.meta(),
    }


def advise_rows(rows: list[dict], weights: str | None = None, battlenet=None, mode: str | None = None,
                pvp: bool = False) -> dict | None:
    """advise() from one character's stored events as the analysis' prep
    reads them (wowstats.analysis.prep.query): the newest sheet, the level
    and zone of the newest record, the quests seen handed in, the newest
    bags and bank. Every upgrade
    is kept (`upgrades_all`). None without a sheet or a level; a GearError
    passes through. `battlenet`: the item ids Battle.net says it wears now
    (wowstats.quests.with_battlenet), read live by the caller."""
    got = newest_sheet(rows, battlenet)
    if got is None:
        return None
    sh, level, zone, done = got
    return advise(reference(), sh, level=level, zone=zone, done=done, weights=weights, every=True,
                  held=newest_bags(rows), mode=mode, pvp=pvp, log=quests.in_log(rows, done),
                  route=quests.position(r for r in rows if r.get("kind") == "step"))
