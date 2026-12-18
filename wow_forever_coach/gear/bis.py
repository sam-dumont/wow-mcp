"""BiS and the pick: what each slot's best item scores, where the worn one
stands against it (standings, badges), the rows' words and the order the
upgrades are listed in.
"""

from __future__ import annotations

import re

from wow_forever_coach import (
    ahsource,
)
from wow_forever_coach.gear.refdata import Reference
from wow_forever_coach.gear.rows import _item_out, _r, needs_partner
from wow_forever_coach.gear.sources import basis_words, chance_words, craft_status, pvp_words, rep_words
from wow_forever_coach.gear.tables import (
    DROP_HARD,
    DROP_SOME,
    EFFORT,
    ENDGAME_LEVEL,
    EPS,
    EQUIPPED_SLOTS,
    LONG_SHOT,
    MAIN,
    NEGLIGIBLE_SHARE,
    OFF,
    PAIRED,
    PAIRS,
    SLOT_NAMES,
    SLOT_NOUNS,
    TIER_BIS,
    TIER_EPIC,
    TIER_RARE,
)
from wow_forever_coach.gear.weapons import WeaponSetups, _pid
from wow_forever_coach.gear.weights import behind_pct, share_pct
from wow_forever_coach.gear.worn import Worn
from wow_forever_coach.links import wowhead_url
from wow_forever_coach.money import price_text

# --- BiS and the pick -----------------------------------------------------------


def _setup_score(u: dict) -> float:
    """What a pair row scores in its slot: a weapon row its whole setup."""
    return u.get("setup_score") if u.get("setup_score") is not None else (u.get("score") or 0.0)


def _same_item(u: dict | None, v: dict | None) -> bool:
    if not u or not v or u.get("item_id") != v.get("item_id"):
        return False
    return ((u.get("with") or {}).get("item_id") or 0) == ((v.get("with") or {}).get("item_id") or 0)


def odds(u: dict) -> dict | None:
    """The easiest drop of an item: its chance and the runs it takes."""
    s = (u.get("sources") or [None])[0]  # easiest first (by_effort)
    return {"chance_pct": s.get("chance_pct"), "runs": s["expected_runs"]} if s and s.get("expected_runs") else None


def ah_cost(srcs: list[dict] | None, market: dict | None, *, mate: str | None = None) -> dict | None:
    """An auction house listing against the character's gold and the next
    gold goal (the riding training, ahsource.mount_left): the facts and one
    action, the same words on the page and in the MCP. None without a listing."""
    ah = next((x for x in srcs or [] if x.get("kind") == "ah" and x.get("price_copper")), None)
    if ah is None:
        return None
    price = ah["price_copper"]
    money = (market or {}).get("money_copper")
    goal = (market or {}).get("mount") or None
    short = None if money is None else max(0, price - money)
    says = f"{price_text(price)} on the auction house"
    if money is not None:
        says += f": you have {price_text(money)}"
    if goal and goal.get("need_copper"):
        says += f"; riding at {goal['level']} needs {price_text(goal['need_copper'])}"
    if mate:
        action = f"The listed price covers this item. You also need {mate} for the displayed gain."
    elif short is None:
        action = "Check your gold and the current listing."
    elif not short:
        action = "Buy it at the auction house."
    else:
        action = f"Save {price_text(short)} more, then buy it at the auction house."
    return {"price_copper": price, "money_copper": money, "short_copper": short,
            "goal": {"what": "riding", "level": goal["level"], "need_copper": goal["need_copper"],
                     "left_copper": goal.get("left_copper")} if goal and goal.get("need_copper") else None,
            "says": says + ".", "action": action}


def effort_detail(u: dict) -> str:
    """An item's effort with what makes it so: the runs of a drop, the gold
    of a listing, an unknown source."""
    e = u.get("effort") or ""
    o = odds(u)
    if o and e in ("hard", "long shot"):
        return f"{'a ' if e == 'long shot' else ''}{e} (about {o['runs']:,} runs)"
    cost = u.get("cost")
    if cost and cost.get("short_copper"):
        price, short = price_text(cost["price_copper"]), price_text(cost["short_copper"])
        return f"{e} ({price}, {short} more than you have)"
    return f"{'a ' if e == 'long shot' else ''}{e}"


def pair_why(bis: dict | None, pick: dict | None, level: int) -> dict | None:
    """The slot's pick against its BiS (owner, 2026-11-25): the same item
    ("BiS, and within reach" when nothing blocks it), or the pick, how far
    behind BiS it scores and the facts that make it win: an easier source,
    BiS's odds or price, who BiS is built for. None when nothing beats what
    is worn (the BiS row then says what it would take)."""
    if not bis or bis.get("worn") or pick is None:
        return None
    # A craft whose pattern sits behind a reputation (crafting.pattern_gate, a
    # Favor camp's) is no reach until that standing is had (Plans: Blackfury,
    # 2026-12-07); a standing held (wow_forever_coach.favor.check) is no block.
    def gated_pattern(s: dict) -> bool:
        rs = (s.get("plan") or {}).get("recipe")
        sel = (rs.get("selected") or {}) if isinstance(rs, dict) else {}
        return bool(sel.get("reputation")) and (sel.get("standing") or {}).get("met") is not True

    srcs = bis.get("sources") or ()
    craft_plan = bool(srcs) and all(s.get("kind") == "craft" and not s.get("can_make") and gated_pattern(s)
                                    for s in srcs)
    blocked = bool((bis.get("cost") or {}).get("short_copper")) or bis.get("effort") in ("hard", "long shot") \
        or craft_plan
    if needs_partner(pick):
        mate = pick["with"].get("name") or f"item {pick['with'].get('item_id')}"
        return {"item_id": pick["item_id"], "name": pick.get("name"), "same": _same_item(bis, pick),
                "behind_bis_pct": behind_pct(_setup_score(bis), _setup_score(pick)), "within_reach": False,
                "reasons": [f"also needs {mate}"], "says": f"The full gain also needs {mate}."}
    if _same_item(bis, pick):
        return {"item_id": pick["item_id"], "name": pick.get("name"), "same": True, "behind_bis_pct": 0,
                "within_reach": not blocked,
                "reasons": [], "says": "BiS, and within reach." if not blocked else "BiS, and your pick."}
    behind = behind_pct(_setup_score(bis), _setup_score(pick))
    reasons = []
    pe, be = pick.get("effort"), bis.get("effort")
    if be and pe and EFFORT.index(pe) < EFFORT.index(be):
        reasons.append(f"{pe} where BiS is {effort_detail(bis)}")
    elif (bis.get("cost") or {}).get("short_copper"):
        reasons.append(f"BiS costs {price_text(bis['cost']['short_copper'])} more than you have")
    bf, pf = bis.get("fit") or {}, pick.get("fit") or {}
    if bf.get("for_you") in ("spec", "class") and pf.get("for_you") in ("yes", "any"):
        reasons.append(f"BiS is built for {bf.get('built_for') or 'another role'}")
    elif bf.get("tip") and not pf.get("tip") and (bf.get("factor") or 1) < (pf.get("factor") or 1):
        reasons.append("others usually roll first on BiS")
    if not reasons and level >= ENDGAME_LEVEL:
        reasons.append("the score decides at level 60")
    says = f"{behind}% behind BiS" + (f": {'; '.join(reasons)}." if reasons else ".")
    return {"item_id": pick["item_id"], "name": pick.get("name"), "same": False, "behind_bis_pct": behind,
            "within_reach": True, "reasons": reasons, "says": says[0].upper() + says[1:]}


def long_shot_why(s: dict) -> str:
    """Why a source is a long shot: the item's own reason ("a 0.02% drop"),
    never the rule, which the badges' caption says once (reach_words)."""
    pct, k = s.get("chance_pct"), s.get("kind")
    if k in ("drop", "container") and pct is not None:
        if pct < DROP_HARD:
            return f"a {pct:g}% drop"
        if s.get("label") == "k" and pct < DROP_SOME:
            return f"a {pct:g}% drop, rate known only from Classic"
    if k in ("drop", "container") and s.get("label") in ("k", "c"):
        return "only in Classic's data"
    if k == "drop" and s.get("unplaced"):
        return "a drop from a creature nobody places yet"
    return f"a long shot: {source_text(s, short=True)}"


def left_out(ref: Reference, st: dict | None, bis: dict | None, pvp: list[tuple]) -> dict | None:
    """The better item a reach rule kept out of the slot's badge (owner,
    2026-12-01: say the rule where the addons disagree): the slot's BiS line
    when it is a long shot, or the best PvP reward while those are off,
    whichever scores more, when it beats the best you can get (the
    standing's target). None when nothing better was left out."""
    target = (st or {}).get("target")
    if not target:
        return None
    best = None
    if bis and not bis.get("worn") and bis.get("effort") == EFFORT[LONG_SHOT] and bis.get("sources"):
        score = _setup_score(bis)
        if score > target + EPS:
            best = (score, bis["item_id"], bis["name"], "long_shot", long_shot_why(bis["sources"][0]))
    for c, o in pvp:
        if o["new"] > target + EPS and (best is None or o["new"] > best[0] + EPS):
            best = (o["new"], c["id"], _item_out(ref, c["id"], c["info"])["name"], "pvp", "a PvP reward")
    if best is None:
        return None
    score, iid, name, rule, why = best
    # `says`: the short line (the upgrade table); `detail`: with the points,
    # for the slot's own detail (its tooltip or comparison).
    return {"item_id": iid, "name": name, "score": _r(score, 2), "rule": rule, "why": why,
            "says": f"Left out: {name}, {why}", "detail": f"Left out: {name} ({_r(score, 2)} points), {why}."}


def _unknown_bis(ref: Reference, slot_pool: dict | None, slot: int, worn: Worn, now: tuple | None) -> dict | None:
    """The best unsourced item for the slot (or one only a reputation or a
    PvP rank gives out of reach: a long shot, item_effort), when it beats both what is worn and the best item
    with a source: {item, score, "where": "unknown" or its source's words,
    sources}."""
    other = {worn.ids.get(x) for pair in PAIRS if slot in pair for x in pair if x != slot}
    rows = [t for t in (slot_pool or {}).get("unknown") or () if t[2]["id"] not in other]
    if not rows:
        return None
    top = max(rows, key=lambda t: (t[3]["new"], t[2]["info"].get("ilvl") or 0, t[1]))
    known = max(worn.score(slot) if slot in worn.ids else 0.0, now[3]["new"] if now else 0.0)
    if top[3]["new"] <= known + EPS:
        return None
    srcs = top[2]["sources"]
    return {**_item_out(ref, top[2]["id"], top[2]["info"]), "score": _r(top[3]["new"], 2), "level": top[2]["at"],
            "where": source_text(srcs[0]) if srcs else "unknown", "sources": srcs,
            "effort": EFFORT[LONG_SHOT] if srcs else None}


def _unknown_hands(ref: Reference, hands: list, setups: WeaponSetups, level: int) -> dict | None:
    """The weapons' unsourced BiS: a two-hander, or a main hand with the
    best off hand the character can get, when it beats both the worn setup
    and the best setup with a source. Its score is the whole setup's."""
    kinds = setups.by_kind(level)
    pair = kinds.get("pair")
    off = pair[2] if pair else None
    best = None
    for sc, item_id, info, at, srcs in hands:
        part = {"id": item_id, "score": sc}
        total = sc
        if info["inv"] != 17:
            total = setups._pair_score(part, off if not off or _pid(off) != item_id else None)
            for mate in setups._mates(part, "off", level):
                total = max(total, setups._pair_score(part, mate))
        if best is None or (total, info.get("ilvl") or 0, -item_id) > (best[0], best[2].get("ilvl") or 0, -best[1]):
            best = (total, item_id, info, at, srcs)
    known = max([setups.current, *(k[0] for k in kinds.values())])
    if best is None or best[0] <= known + EPS:
        return None
    total, item_id, info, at, srcs = best
    return {**_item_out(ref, item_id, info), "score": _r(total, 2), "level": at,
            "where": source_text(srcs[0]) if srcs else "unknown", "sources": srcs,
            "effort": EFFORT[LONG_SHOT] if srcs else None,
            "setup": "two-hander" if info["inv"] == 17 else "main hand + off hand"}


def _bis_pool(slot: dict | None) -> list:
    """What a slot's BiS is measured against: everything wearable now that
    can be got (owner, 2026-11-24: "percent of BiS and standings use the
    achievable pick"). Gear with no known source and long shots (advise's
    "unknown" bucket) are the slot's best possible, shown apart
    (bis_unknown)."""
    return list((slot or {}).get("now") or ())


def _single(pool: dict[int, float], cur: float | None) -> dict | None:
    """One slot: BiS is the best score among what is worn and every item
    the character can wear now; the rank counts the items above the worn one."""
    if not pool:
        return None
    top = max([*pool.values(), cur or 0.0])
    if top <= 0:
        return None
    if cur is None:
        return {"rank": None, "pct": 0, "target": top}
    above = sum(1 for v in pool.values() if v > cur + EPS)
    return _rank(above, cur, top)


def _rank(above: int, cur: float, target: float) -> dict:
    if above == 0 or cur >= target - EPS:
        return {"rank": 1, "pct": 100, "target": target, "share": 100.0}
    # The addon's floor (share_pct): never "100%" for something that isn't BiS.
    pct = share_pct(target, cur)
    # `share`, unrounded, decides the badge's colour (bis_tier).
    return {"rank": 2 if above == 1 else None, "pct": pct, "target": target,
            "share": cur / target * 100 if target > 0 else 0.0}


def bis_tier(share: float | None, top: bool = False) -> str | None:
    """The badge's colour for a share of the best (TIER_*, the addon's own
    comparisons: at least 97, over 85, over 50): "bis", "epic", "rare" or
    None. `top`: the best itself."""
    if top:
        return "bis"
    if share is None:
        return None
    share = round(share, 6)  # 97% of the best is 97, not 96.99999999999999
    return "bis" if share >= TIER_BIS else "epic" if share > TIER_EPIC else "rare" if share > TIER_RARE else None


def reach_words(pvp_on: bool, forced: bool = False) -> dict:
    """What the badges measure against, in a player's words, with the rules'
    own values (owner, 2026-12-01: the addons rank everything; we measure
    against what you can get). `title`: the badge's; `caption`: the gear
    block's, with where to switch PvP rewards on."""
    drops = f"drops under {DROP_HARD:g}% (under {DROP_SOME:g}% when only Classic's rate is known)"
    if pvp_on:
        head = "Best you can get at your level, PvP rewards included" + (" (PvP mode)" if forced else "")
        return {"title": f"{head}. Left out: {drops}.", "caption": f"{head}. Left out: {drops}."}
    head = "Best you can get at your level"
    return {"title": f"{head}. Left out: {drops}, PvP rewards.",
            "caption": f"{head}. Left out: {drops}, PvP rewards (the PvP rewards switch adds them)."}


def _paired_slots(a: int, b: int, scores: dict, groups: dict, worn: Worn) -> dict[int, int]:
    """Place the highest-scoring legal pair. A category upgrade replaces the worn item in that group."""
    current = {worn.ids[s]: worn.scores.get(s, 0) for s in (a, b) if s in worn.ids}
    worn_groups = {s: (worn.infos.get(s) or {}).get("unique_group") for s in (a, b)}
    groups = {**groups, **{worn.ids[s]: g for s, g in worn_groups.items() if g}}
    scores = {**current, **scores}
    slots = (a, b)
    solo = {i: base + worn.bonus(slots, i) for i, base in scores.items()}
    ranked = sorted(scores, key=solo.get, reverse=True)
    chosen, taken = [], set()
    for iid in ranked:
        group = groups.get(iid)
        if group and group in taken:
            continue
        chosen.append(iid)
        taken.add(group)
        if len(chosen) == 2:
            break
    if len(chosen) == 2 and worn.sets:
        members = worn.sets.by_item
        def total(i, j):
            return scores[i] + scores[j] + worn.bonus(slots, i, j)
        best = total(*chosen)
        # Only a shared set changes a pair's value beyond the two solo
        # scores. For each set piece check its mates and its best outsider.
        for i in ranked:
            if i not in members:
                continue
            outsider = False
            for j in ranked:
                if i == j or (groups.get(i) and groups[i] == groups.get(j)):
                    continue
                if not any(g in members.get(j, ()) for g in members[i]):
                    if outsider:
                        continue
                    outsider = True
                points = total(i, j)
                if points > best:
                    chosen, best = [i, j], points
    result = {}
    free = chosen.copy()
    for s in (a, b):
        for iid in free:
            if iid == worn.ids.get(s) or (worn_groups[s] and groups.get(iid) == worn_groups[s]):
                result[s] = iid
                free.remove(iid)
                break
    slots = sorted((s for s in (a, b) if s not in result), key=lambda s: worn.score(s) if s in worn.ids else -1)
    return {**result, **dict(zip(slots, free, strict=False))}


def _pair(a: int, b: int, per_slot: dict, worn: Worn) -> dict[int, dict | None]:
    """Rings or trinkets: BiS is the best two different items. A worn one
    among those two is BiS; the rest measure against the BiS item they'd
    make room for. The best item left goes where compare() and advise()'s
    picks put it: an empty slot, else the weaker worn one; the stronger
    measures against the next. The other way round (until rc.7) the weaker
    ring could read the higher share (40% next to 34%), and every ring line
    started from it while the doll said the replaced ring was the 40% one."""
    pool: dict[int, float] = {}
    groups = {}
    for slot in (a, b):
        for _d, _i, c, o in _bis_pool(per_slot.get(slot)):
            pool[c["id"]] = o["new"] - worn.bonus((slot,), c["id"])
            groups[c["id"]] = (c.get("info") or {}).get("unique_group")
    pool = {i: v for i, v in pool.items() if i not in (worn.ids.get(a), worn.ids.get(b))}
    if not pool:
        return {a: None, b: None}
    out: dict[int, dict | None] = {a: None, b: None}
    for slot, iid in _paired_slots(a, b, pool, groups, worn).items():
        if iid == worn.ids.get(slot):
            out[slot] = {"rank": 1, "pct": 100, "target": worn.score(slot)}
            continue
        target = pool[iid] + worn.bonus((slot,), iid)
        if target <= 0:
            out[slot] = None
        elif slot not in worn.ids:
            out[slot] = {"rank": None, "pct": 0, "target": target}
        else:
            cur = worn.score(slot)
            above = sum(1 for i, v in pool.items() if i != worn.ids[slot] and v + worn.bonus((slot,), i) > cur + EPS)
            # No "2nd" for a pair: the runner-up to the best two reads "2nd"
            # next to a low percent (17% of BiS, 2nd), so a pair says the percent.
            out[slot] = _rank(max(above, 2), cur, target)
    return out


def _weapons(setups: WeaponSetups, worn: Worn, level: int) -> dict | None:
    """Both hands as one setup: BiS is the best two-hander or main hand +
    off hand pair wearable now; the rank counts the setups above the worn one."""
    if not any(p["c"]["at"] <= level for p in setups.parts):
        return None
    best = setups.best_setup(level)
    if not best or best["total"] <= 0:
        return None
    cur = setups.current
    if not worn.ids.get(MAIN) and not worn.ids.get(OFF):
        return {"rank": None, "pct": 0, "target": best["total"]}
    above = 0
    for t in setups._pool("two", level):
        if t["score"] > cur + EPS:
            above += 1
    for m in setups._pool("main", level):
        if above >= 2:
            break
        for o in [None, *setups._pool("off", level, exclude=_pid(m))]:
            if setups._pair_score(m, o) > cur + EPS:
                above += 1
                if above >= 2:
                    break
    return _rank(above, cur, best["total"])


def negligible_says(slot: int, points: float, other: bool = False) -> str:
    """The one line a negligible slot shows in place of BiS and percents;
    `other` when the paired slot (a ring or trinket) does matter."""
    noun = SLOT_NOUNS.get(slot, "item here")
    return f"No {'other ' if other else ''}{noun} matters much at your level: +{points:.1f} points at best."


def mark_negligible(out: dict[int, dict | None], worn: Worn, gear_score: float) -> None:
    """Flag the standings of slots whose best item is worth almost nothing
    next to the worn gear (NEGLIGIBLE_SHARE): `negligible` holds the line to
    show. A slot's best is its standing's target (BiS), or what is worn when
    nothing can be got: a worn slot with nothing to measure against gets a
    standing here, or its BiS row would call the worn trinket BiS. Rings and
    trinkets go slot by slot: a real trinket next to an empty slot whose
    best is a 0.7-point one keeps its badge, and the empty one says "No
    other trinket..."; when both are negligible both say the pair's best.
    The one place that decides it: the badges (bis_badge), the slot's BiS
    and pick, the doll and the MCP read the flag."""
    if gear_score <= 0:
        return

    def best(s: int) -> float | None:
        if s in worn.unknown:
            return None
        if out.get(s):
            return out[s]["target"]
        if s in worn.ids and worn.infos.get(s) is not None:
            return worn.score(s)
        return None

    tops = {s: best(s) for s in EQUIPPED_SLOTS}
    low = {s for s, v in tops.items() if v is not None and v < NEGLIGIBLE_SHARE * gear_score}
    partner = {a: b for x, y in PAIRS for a, b in ((x, y), (y, x))}
    for s in low:
        p = partner.get(s)
        other = p is not None and p not in low and tops.get(p) is not None
        points = max(tops[x] for x in (s, p) if x in low) if p is not None else tops[s]
        says = negligible_says(s, points, other)
        out[s] = {**out[s], "negligible": says} if out.get(s) else {
            "rank": None, "pct": None, "target": tops[s], "negligible": says}


def standings(per_slot: dict, worn: Worn, setups: WeaponSetups, level: int,
              gear_score: float = 0.0) -> dict[int, dict | None]:
    """Each slot's standing against BiS (the best it can hold at this level,
    scored like the upgrades): {"rank": 1 (BiS), 2 (runner-up) or None,
    "pct": the worn score over BiS's, "target": BiS's score}. None where
    there is nothing to measure against (no item for the slot, a
    random-suffix item scored on a guess) or nothing worn is known at all
    (no sheet: every slot would read 0%)."""
    out: dict[int, dict | None] = {}
    if not worn.ids:
        return out
    for slot in EQUIPPED_SLOTS:
        if slot in PAIRED or slot in (MAIN, OFF):
            continue
        cur = worn.score(slot) if slot in worn.ids else None
        if slot in worn.unknown or (slot in worn.ids and worn.infos.get(slot) is None):
            out[slot] = None
            continue
        pool: dict[int, float] = {}
        for _d, _i, c, o in _bis_pool(per_slot.get(slot)):
            pool[c["id"]] = max(pool.get(c["id"], 0.0), o["new"])
        out[slot] = _single(pool, cur)
    for a, b in PAIRS:
        got = _pair(a, b, per_slot, worn)
        for slot in (a, b):
            bad = slot in worn.unknown or (slot in worn.ids and worn.infos.get(slot) is None)
            out[slot] = None if bad else got[slot]
    hands = {MAIN, OFF}
    if hands & worn.unknown or any(s in worn.ids and worn.infos.get(s) is None for s in hands):
        w = None
    else:
        w = _weapons(setups, worn, level)
    out[MAIN] = w
    out[OFF] = w
    mark_negligible(out, worn, gear_score)
    return out


def standing_out(st: dict | None) -> dict | None:
    """The slot's standing as the page and the MCP show it."""
    if not st:
        return None
    if st.get("negligible"):
        # No label (no doll badge, no "BiS"): the line says why; the numbers stay.
        return {"rank": st["rank"], "pct": st["pct"], "label": None, "negligible": st["negligible"]}
    # The colour follows the share (bis_tier), never the rank: a 99% item
    # is BiS-coloured, a 72% one rare, "2nd" or not. "2nd" stays beside
    # the percent, where it still says something.
    top = st["rank"] == 1
    label = "BiS" if top else f"{st['pct']}% of BiS" + (", 2nd best" if st["rank"] == 2 else "")
    return {"rank": st["rank"], "pct": st["pct"], "label": label, "badge": "BiS" if top else f"{st['pct']}%",
            "tier": bis_tier(st.get("share"), top)}


def _bis_new(r: dict) -> float | None:
    """The score a compare result (compare(), WeaponSetups.compare) puts in
    its slot, on BiS's scale: a weapon counts as its whole setup, so a lone
    one-hander or off hand has none (a two-hander is a setup on its own)."""
    if r["slot"] in (MAIN, OFF):
        return r.get("setup_score")
    return r["new"]


def _share(new: float, target: float) -> int:
    # The addon's floor, as _rank (share_pct).
    return share_pct(target, new)


def bis_gain(st: dict | None, r: dict) -> dict | None:
    """An upgrade in BiS terms: the worn item's share of BiS and the
    candidate's ("62% -> 100% of BiS"). Weapons count as whole setups."""
    b = bis_badge(st, r)
    if b["bis_pct"] is None:
        return None
    return {"from_pct": st["pct"], "to_pct": max(b["bis_pct"], st["pct"])}


# `negligible`: the slot's plain line when nothing for it matters much at
# this level (mark_negligible), shown in place of the percents; only on the
# rows of such a slot.
# `bis_tier` and `bis_tier_worn`: the colours of the two (bis_tier).
BADGE = ("bis_pct", "bis_pct_worn", "delta_pct", "bis_tier", "bis_tier_worn", "negligible")
NO_BADGE = {"bis_pct": None, "bis_pct_worn": None, "delta_pct": None, "bis_tier": None, "bis_tier_worn": None}


def bis_badge(st: dict | None, r: dict) -> dict:
    """The badge every item carries wherever it is shown (owner, 2026-11-21):
    `bis_pct`, the item's score as a share of the best its slot can hold at
    this level (the paperdoll's number: 100 is BiS); `bis_pct_worn`, the
    same share for what is worn there now (None for an empty slot); and
    `delta_pct`, the difference. The page says "70% → 91% on your chest"
    (gain_words), never "+21%", which read as 21% more stats. Rings and
    trinkets measure in the slot compare() picks, the weaker of the two
    worn (Gear.lua). st: the slot's standing (standings(); `pct` and
    `target`), r: the item's compare result. All None without a BiS to
    measure against (no candidate, a random-suffix item worn, a lone
    one-hander): no badge, never a guess. A negligible slot
    (mark_negligible): no percents either, its line in `negligible`."""
    if st and st.get("negligible"):
        return {**NO_BADGE, "negligible": st["negligible"]}
    if not st or not st.get("target"):
        return dict(NO_BADGE)
    new = _bis_new(r)
    if new is None:
        return dict(NO_BADGE)
    pct = _share(new, st["target"])
    worn = None if r.get("empty") else st["pct"]
    worn_share = st.get("share", st["pct"])
    return {"bis_pct": pct, "bis_pct_worn": worn, "delta_pct": pct - (worn or 0),
            "bis_tier": bis_tier(new / st["target"] * 100, pct >= 100),
            "bis_tier_worn": None if worn is None else bis_tier(worn_share, st.get("rank") == 1 or worn >= 100)}


def badge_of(u: dict | None) -> dict:
    """The badge fields of a row, for the answers that copy a few keys."""
    return {k: (u or {}).get(k) for k in BADGE}


# A bind-on-equip drop no scan priced (tradeable()): the other route.
AUCTION_WORDS = "; or the auction house: it binds when equipped, no scan of yours priced it"


def source_text(s: dict, short: bool = False) -> str:
    """One source in a few words: 'quest Tharil'zun (Redridge Mountains, req 18)'.
    A ForeverDB source says how sure it is: "seen in Forever, 16 kills",
    "Classic data, may differ in Forever" (basis_words). short: a craft says
    its next step and its gold, not its whole plan (the analysis' tables and
    brief, which have a size; the professions tool has the rest)."""
    basis = basis_words(s)
    if s["kind"] == "bags":
        return "in your bags: equip it"
    if s["kind"] == "bank":
        return "in your bank: take it out at a banker and equip it"
    if s["kind"] == "quest":
        where = ", ".join(x for x in (s.get("zone"), f"req {s['req_level']}" if s.get("req_level") else None,
                                      "dungeon quest" if s.get("dungeon") else None,
                                      f"one of {s['choices']} rewards" if (s.get("choices") or 0) > 1 else None,
                                      basis or None) if x)
        work = f": {s['work_says']}" if s.get("work_says") else ""
        return f"quest {s.get('name') or s.get('quest_id')} ({where}){work}"
    if s["kind"] == "drop":
        chance = f", {chance_words(s)}" if s.get("chance_pct") is not None else ""
        tail = f" ({basis})" if basis else ""
        tail += AUCTION_WORDS if s.get("auction") == "unpriced" else ""
        if s.get("world"):
            lv = s.get("levels_drop")
            seen = f", seen in {s['zone']}" if s.get("zone") else ""
            return f"world drop{f' from level {lv[0]}-{lv[1]} creatures' if lv else ''}{seen}{chance}{tail}"
        inst = ""
        if s.get("instance"):
            lv = s.get("levels")
            inst = f" ({s['instance']}{f', levels {lv[0]}-{lv[1]}' if lv else ''})"
        who = s.get("boss") or ("an unnamed creature, not placed yet" if s.get("npc_id") and not s.get("instance")
                                else "trash")
        foe = s.get("foe") or {}
        lv = foe.get("levels") or []
        if lv and lv[-1]:
            rank = f" {foe['rank']}" if foe.get("rank") not in (None, "normal") else ""
            who = f"{who} (level {lv[0]}{f'-{lv[1]}' if lv[1] != lv[0] else ''}{rank})"
        elif s.get("rare"):
            who = f"{who} (rare)"
        if s.get("boss") and s.get("unplaced"):
            who = f"{who}, not placed yet"
        where = f" in {s['zone']}" if s.get("zone") else ""
        if s.get("chance_pct") is None and s.get("npc_id"):
            # Under MIN_DROP_KILLS kills there is no rate: say the sample.
            n = s.get("kills")
            chance = ", no drop rate known" + (f" ({n} kill{'s' if n != 1 else ''} counted)" if n else "")
        return f"drop: {who}{where}{inst}{chance}{tail}"
    if s["kind"] == "ah":
        share = f", {s['gold_share_pct']:g}% of your gold" if s.get("gold_share_pct") is not None else ""
        return (f"auction house: {price_text(s['price_copper'])}{share}, "
                f"{ahsource.seen_text(s.get('seen_days_ago'))}"
                + (f" ({s['seen_day']})" if s.get("seen_day") else "") + (" (cheap)" if s.get("cheap") else ""))
    tail = f" ({basis})" if basis else ""
    if s["kind"] == "vendor":
        price = f", {price_text(s['price_copper'])}" if s.get("price_copper") else ""
        zone = f" in {s['zone']}" if s.get("zone") else ""
        return f"vendor: {s.get('name') or 'a vendor'}{zone}{price}{tail}"
    if s["kind"] == "reputation":
        return f"reputation: {s.get('name') or 'a faction'} {s.get('standing') or ''}".rstrip() + rep_words(s) + tail
    if s["kind"] == "pvp":
        if s.get("rank") is None:
            return f"PvP: a rank reward, the rank isn't in the data (Wowhead Forever's tooltip has it){tail}"
        return f"PvP: rank {s.get('rank')} reward{pvp_words(s)}{tail}"
    if s["kind"] == "container":
        what = "object" if s.get("object") else "container"
        chance = f", {s['chance_pct']}%" if s.get("chance_pct") is not None else ""
        zone = f" in {s['zone']}" if s.get("zone") else ""
        ah = AUCTION_WORDS if s.get("auction") == "unpriced" else ""
        return f"{what}: {s.get('name') or '?'}{zone}{chance}{tail}{ah}"
    if s["kind"] != "craft":  # a kind the gear data names that has no words here
        return f"{s['kind']}: {s.get('name') or s.get('zone') or '?'}"
    p = s.get("plan") or {}
    profession = s.get("profession") or "profession"
    if s.get("skill") is not None:
        profession += f" {s['skill']}"
    if short and p.get("action"):
        label = "Total" if p.get("cost_complete") else "Priced part"
        gold = f" {label} ~{price_text(p['craft_copper'])}." if p.get("craft_copper") else ""
        buy = f" Or buy it: {price_text(p['buy_copper'])}." if p.get("buy_copper") else ""
        return f"craft: {profession}; {p['action']}{gold}{buy}{tail}"
    return f"craft: {profession}; {craft_status(s)}{tail}"


def source_link(s: dict) -> str | None:
    """The Wowhead page of a source: the quest, the boss or vendor, the craft's
    spell, the container."""
    container = ("object", s["object_id"]) if s.get("object_id") else ("item", s.get("container_item_id"))
    kind, i = {"quest": ("quest", s.get("quest_id")), "drop": ("npc", s.get("npc_id")),
               "vendor": ("npc", s.get("npc_id")), "craft": ("spell", s.get("spell_id")),
               "container": container}.get(s.get("kind"), (None, None))
    return wowhead_url(kind, i) if kind and isinstance(i, int) and i > 0 else None


def sources_credited(tree) -> bool:
    """Whether an answer shows a source from ForeverDB's data anywhere (a
    `via: foreverdb` source): then it carries SOURCE_CREDIT (wow_forever_coach.mcp.tools.call)."""
    stack = [tree]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            if v.get("via") == "foreverdb" or v.get("placement") == "foreverdb":
                return True
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
    return False


def gain_words(u: dict) -> str:
    """An item's gain in the page's words (web/app.js upText): the slot's
    BiS share from what's worn to this item, "70% → 91% on your chest",
    "empty → 91% on your chest" when nothing is worn there. Weapons are one
    setup: "on your weapons". The points when it has no badge ("+4.3
    points"); with the reason on a negligible slot (mark_negligible): "+0.7
    points, no trinket matters much at your level" (no brackets: lines sit
    inside them, "Roogug's Severed Head (+0.7 points, ...)")."""
    if u.get("negligible"):
        why = u["negligible"].split(":")[0]
        return f"+{u.get('gain') or 0:.1f} points, {why[0].lower()}{why[1:]}"
    if u.get("bis_pct") is None:
        return f"+{u.get('gain') or 0:.1f} points"
    return f"{share_words(u)} on your {slot_words(u)}"


def share_words(u: dict) -> str:
    """The BiS share from what's worn to the item, "70% → 91%" or "empty →
    91%": the figure an Overview move leads with (insights.move_figure),
    the start of gain_words' line. Only for an item with a share (bis_pct)."""
    worn = u.get("bis_pct_worn")
    return f"{'empty' if worn is None else f'{worn}%'} → {u['bis_pct']}%"


def slot_words(u: dict) -> str:
    """The slot as the lines say it: "chest", and "weapons" for a hand (one setup)."""
    name = u.get("slot_name") or "gear"
    return "weapons" if name in ("Main hand", "Off hand") else name.lower()


# What marks an answer as carrying a gear score (scored): a badge or BiS
# field, or the words gain_words writes.
SCORE_KEYS = frozenset({"bis_pct", "bis_pct_worn", "gear_score", "bis_by_slot", "bis_unknown", "gain_points",
                        "upgrade_gain"})
_SCORE_WORDS = re.compile(r"\d+% → \d+% on your|empty → \d+% on your|\d+% of BiS|\+\d+(\.\d)? points")


def scored(tree) -> bool:
    """Whether an answer shows a gear score anywhere (a badge, a standing, a
    BiS, an upgrade's gain): then it credits ForeverDB.net (owner,
    2026-11-24: "Their link every time as we reverse engineered the
    tables"). wow_forever_coach.mcp.tools.call adds `score_source` to such answers."""
    stack = [tree]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            for k, x in v.items():
                if k in SCORE_KEYS or (k == "standing" and isinstance(x, dict) and "pct" in x):
                    return True
                stack.append(x)
        elif isinstance(v, list):
            stack.extend(v)
        elif isinstance(v, str) and _SCORE_WORDS.search(v):
            return True
    return False


def bis_by_slot(stand: dict[int, dict | None]) -> dict[str, dict]:
    """The standings as an answer carries them (string keys, JSON), for the
    rows scored outside advise(): instance_loot() reads them back."""
    return {str(k): {"pct": v["pct"], "target": v["target"],
                     **({"share": _r(v["share"], 4)} if v.get("share") is not None else {}),
                     **({"negligible": v["negligible"]} if v.get("negligible") else {})}
            for k, v in stand.items() if v}


def bis_order(u: dict | None) -> tuple:
    """The ranking by BiS (owner, 2026-11-21): the slot furthest from BiS
    first; anything without a BiS to measure against after, in its old
    order. Within a slot every candidate starts from the same item and
    measures against the same BiS, so the points that break the tie (the
    gain, less for an item built for someone else: wow_forever_coach.gearfit) rank
    the one closing most of the gap first, an on-spec item before a
    slightly bigger one made for a healer."""
    b = (u or {}).get("bis")
    if not b:
        return (1, 0)
    return (0, b["from_pct"])


def _slot_group(u: dict) -> str:
    return "Weapon" if u.get("slot") in (MAIN, OFF) else SLOT_NAMES.get(u.get("slot"), "")


def alternatives(upgrades: list[dict]) -> None:
    """On each upgrade built for someone else, the best upgrade for the
    same slot that is built for this spec (or fits any), wearable as soon:
    its name, gain, level and where it comes from. The list is in ranking
    order, so the first one found is the best."""
    for u in upgrades:
        f = u.get("fit") or {}
        if f.get("for_you") not in ("spec", "class"):
            continue
        alt = next((a for a in upgrades if a is not u and a["item_id"] != u["item_id"]
                    and _slot_group(a) == _slot_group(u) and (a.get("fit") or {}).get("for_you") in ("yes", "any")
                    and (a["now"] or not u["now"])), None)
        u["fit"] = {**f, "alternative": None if alt is None else {
            **{k: alt.get(k) for k in ("item_id", "name", "quality", "gain", "level", "now", "slot_name", *BADGE)},
            "label": alt["fit"]["label"], "sources": alt.get("sources", [])[:2]}}
