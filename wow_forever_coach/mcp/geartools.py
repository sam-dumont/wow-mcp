"""The gear tool: wow_forever_coach.gear's advice for the MCP, each slot's BiS and
pick, the upgrades with their facts, the weights' export.
"""

from __future__ import annotations

import contextlib

import wow_forever_coach.mcp.reads as R
from wow_forever_coach import (
    gearexport,
)
from wow_forever_coach.analysis import copies, prep, semantic
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import bis as gearbis
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import rows as gearrows
from wow_forever_coach.gear import sheets as gearsheets
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.gear import weights as gearweights
from wow_forever_coach.gear import worn as gearworn
from wow_forever_coach.gear.dungeons import gear_args
from wow_forever_coach.mcp.common import Ctx, ToolError, limit_arg, truthy
from wow_forever_coach.mcp.reads import copy_of
from wow_forever_coach.money import price_text
from wow_forever_coach.plan.facts import upgrade_facts, upgrade_key

from .. import ahsource, gearfit

# One source in words and its Wowhead page: the gear advice's own (wow_forever_coach.gear),
# shared with the analysis' upgrade_candidates so the brief says it the same way.
_src_text = gearbis.source_text
_src_link = gearbis.source_link


def _with_text(w: dict | None) -> str | None:
    if not w:
        return None
    if w.get("kind") == "empty":
        return "nothing in the other hand"
    if w.get("kind") == "worn":
        if w.get("name"):
            return f"{w['name']} ({(w.get('slot_name') or '').lower()}), which you wear"
        return "the item worn in the other hand"
    return (f"{w.get('name') or 'item ' + str(w.get('item_id'))} ({(w.get('slot_name') or '').lower()}): "
            + "; ".join(_src_text(s) for s in w.get("sources") or []))


def gear_facts(advice: dict, char: str, items: list[dict], cp=None) -> tuple[dict, dict]:
    """The gear answer's numbers read through the semantic layer's `worn`
    and `upgrades` models, over this advice as a prep build holds it
    scored into the character's copy `cp` (copies.Copy.scored: the gear is
    scored live, with this answer's level, zone, quests, bags and auction
    house; a copy of the advice alone when the character has no events): per worn (slot_id, item_id) its
    fit and who it's built for, per upgrade (item_id, slot_id) its gain,
    share of the gear and the two BiS percents. `items`: every upgrade the answer
    shows."""
    ups = list({upgrade_key(u): u for u in items if u and u.get("item_id")}.values())
    with contextlib.ExitStack() as stack:
        if cp is None:  # no events: a copy of the advice alone, for this answer
            cp = stack.enter_context(copies.temporary(prep.advice_db({}, char, advice.get("class"), [])))
        sem = stack.enter_context(cp.scored(advice, char, ups, worn="advice"))
        worn = {(r[0], r[1]): {"fit": r[2], "built_for": r[3]} for r in semantic.run(*sem, {
            "metrics": ["worn_items"], "group_by": ["slot_id", "item_id", "fit", "built_for"]},
            semantic.EVERY_ROW)["rows"]}
        return worn, upgrade_facts(sem)


def _gear_item(u: dict | None, up: dict | None = None) -> dict | None:
    """One upgrade as the gear answer shows it; its numbers (gain, share of
    the gear, BiS percents) from `up`, the upgrades model (gear_facts)."""
    if not u:
        return None
    if up is not None:
        from wow_forever_coach.plan.facts import upgrade_key

        # The model has no `negligible`: the slot's flag stays the advice's.
        u = {**u, **up.get(upgrade_key(u), dict.fromkeys(
            ("gain", "gain_share_pct", *gearbis.BADGE))), "negligible": u.get("negligible")}
    out = {"item": u.get("name") or f"item {u['item_id']}", "item_id": u["item_id"], "quality": u.get("quality"),
           # The client's weapon or armour type ("dagger", "plate"), gearrows.item_type.
           **({"type": u["type"]} if u.get("type") else {}),
           "slot": u.get("slot_name"), "level": u.get("level"), "gain_points": u.get("gain"),
           "gain_share_of_gear_pct": u.get("gain_share_pct"), "gain_pct_over_replaced": u.get("gain_pct"),
           "fills_empty_slot": u.get("fills_empty") or None, "in_current_zone": u.get("here"),
           "where": [_src_text(s) for s in u.get("sources") or []]}
    if u.get("set_changes"):
        out["set_changes"] = u["set_changes"]
    if u.get("bis_pct") is not None:
        # The page's badge (gearbis.bis_badge): this item's share of the best
        # the slot can hold now (100 = BiS), the worn one's (null: the slot
        # is empty) and the difference. Absent when there's no BiS to measure.
        out["bis_pct"] = u["bis_pct"]
        out["bis_pct_worn"] = u.get("bis_pct_worn")
        out["delta_pct"] = u["delta_pct"]
    if u.get("negligible"):
        # Nothing for this slot matters much at this level (gearbis.mark_negligible):
        # no BiS percents; say `line`, the points stay in gain_points.
        out["negligible"] = True
    # The page's item line (gearbis.gain_words): "70% → 91% on your chest", or
    # the points without a badge. Say it as is.
    out["line"] = gearbis.gain_words(u)
    links = [_src_link(s) for s in u.get("sources") or []]
    if any(links):
        out["where_wowhead"] = links  # one per `where` entry, null where the source has no page
    if u.get("acquisition"):
        out["acquisition"] = u["acquisition"]
    craft = next((s for s in u.get("sources") or [] if s.get("kind") == "craft" and s.get("plan")), None)
    if craft:
        plan = craft["plan"]
        out["craft_or_buy"] = {k: plan.get(k) for k in ("can_make", "skill", "recipe", "materials", "cost_complete",
                                                        "craft_copper", "buy_copper", "unpriced", "action")}
    if u.get("with"):
        out["together_with"] = _with_text(u["with"])
    f = u.get("fit")
    if f:
        alt = f.get("alternative")
        out["fit"] = {"for_you": f["for_you"], "says": gearfit.text(f), "built_for": f.get("built_for"),
                      "wasted_stats_pct": f.get("wasted_pct") or None, "wasted_stats": f.get("wasted_stats") or None,
                      "lower_armor": f.get("armor"), "group_loot_tip": f.get("tip"), "kb": f.get("kb") or None,
                      "on_spec_alternative": None if not alt else {
                          "item": alt.get("name"), "item_id": alt.get("item_id"), "gain_points": alt.get("gain"),
                          "level": alt.get("level"), "where": [_src_text(s) for s in alt.get("sources") or []]}}
        out["rank_points"] = u.get("value")
    ah = next((s for s in u.get("sources") or [] if s.get("kind") == "ah"), None)
    if ah:
        out["auction_house"] = {
            "price": price_text(ah["price_copper"]), "price_copper": ah["price_copper"],
            "on_sale": ahsource.seen_text(ah.get("seen_days_ago")), "seen_day": ah.get("seen_day"),
            "listed": ah.get("listed"), "gain_per_gold": ah.get("gain_per_gold"),
            "share_of_your_gold_pct": ah.get("gold_share_pct"), "affordable": ah.get("affordable"),
            "share_of_next_riding_left_pct": ah.get("mount_share_pct"), "cheap": ah.get("cheap")}
    return out


# A slot row past the gear answer's `limit`: what it stands at, how the worn item fits (an off-spec item is a
# slot to fix) and its best item now, in a line. The 17
# slots in full were 50 KB of a 73 KB answer at limit 5 (2026-12-08), each item a whole record.
SLIM_ITEM = ("item", "item_id", "gain_points", "gain_share_of_gear_pct", "line", "negligible")
SLOT_COMPACT = ("slot", "worn", "worn_type", "worn_standing", "worn_tier", "worn_fit", "negligible", "negligible_why")
SLOT_ITEMS = ("best_now", "next_within_3_levels", "bis")
# Of an upgrade on sale that next_upgrades lists whole: what it is, its line and the auction house's price.
BUY_KEEP = ("item", "item_id", "slot", "level", "gain_points", "gain_share_of_gear_pct", "line", "bis_pct",
            "auction_house")
# What a full slot row keeps of an item next_upgrades doesn't list: where it comes from, what the BiS takes.
SLOT_ITEM_WAYS = ("level", "where", "where_wowhead", "effort", "odds", "setup_score", "cost")
# Of the item within 3 levels: when it comes and its link; its ways when it is best_now (or gear with options).
SLOT_ITEM_LATER = ("level", "where_wowhead")


def _slim_item(v: dict | None) -> dict | None:
    return {k: v[k] for k in SLIM_ITEM if k in v} if isinstance(v, dict) and "item" in v else v


def _slot_gain(row: dict) -> float:
    return max([(row.get(k) or {}).get("gain_points") or 0 for k in ("best_now", "next_within_3_levels")])


def _slot_rows(rows: list[dict], limit: int, listed: list[dict], full: bool = False) -> list[dict]:
    """The gear answer's slots: the `limit` with the most to gain in full, the others compact (SLOT_COMPACT
    and best_now's SLIM_ITEM, `detail` says so). In a full row an item next_upgrades lists whole is its
    SLIM_ITEM with `detail_in`, and a BiS that is best_now says `same_as_best_now`. `full`: every slot
    whole (gear with options joins them, the PvP plan reads best_now's ways)."""
    if full:
        return rows
    top = {id(r) for r in sorted(rows, key=_slot_gain, reverse=True)[:limit] if _slot_gain(r) > 0}
    whole = {u["item_id"] for u in listed}
    out = []
    for r in rows:
        if id(r) not in top:
            out.append({**{k: r[k] for k in SLOT_COMPACT if k in r}, "best_now": _slim_item(r.get("best_now")),
                        "detail": "compact"})
            continue
        r = dict(r)
        best, bis = r.get("best_now") or {}, r.get("bis") or {}
        if bis.get("item_id") is not None and bis.get("item_id") == best.get("item_id") and not bis.get("worn"):
            r["bis"] = {"item": bis["item"], "item_id": bis["item_id"], "same_as_best_now": True,
                        **{k: bis[k] for k in ("effort", "odds", "setup_score", "cost") if bis.get(k) is not None}}
        for k in SLOT_ITEMS:
            v = r.get(k)
            if not isinstance(v, dict) or "item" not in v or v.get("same_as_best_now") or v.get("worn"):
                continue
            # the item's whole record once, in next_upgrades; here what it is, its gain and its ways
            ways = SLOT_ITEM_WAYS if k != "next_within_3_levels" else SLOT_ITEM_LATER
            r[k] = {**_slim_item(v), "detail_in": "next_upgrades"} if v.get("item_id") in whole else {
                **_slim_item(v), **{f: v[f] for f in ways if v.get(f) is not None}}
        if (r.get("pick") or {}).get("same_as_bis"):
            r["pick"] = {"same_as_bis": True, "says": r["pick"]["says"]}
        out.append(r)
    return out


# The gear answer's own part at most (tools.call's footnotes left out: state, rules in force, coverage...):
# 67 KB before the slots past the limit went compact (2026-12-08), 27 KB on the test fixture then, held to
# 31,000 since the Wowhead links came in (2026-12-09). fit_own keeps it there whatever the data adds.
GEAR_OWN_CHARS = 31_000
COMPACT_CUT = "slots.detail"  # the trimmed.cut entry counting the full slots fit_own made compact


def _compact(r: dict) -> dict:
    return {**{k: r[k] for k in SLOT_COMPACT if k in r}, "best_now": _slim_item(r.get("best_now")),
            "detail": "compact"}


def fit_own(out: dict, cap: int = GEAR_OWN_CHARS) -> dict:
    """The gear answer under `cap` characters: the full slot with the least to gain goes compact first (the
    order _slot_rows ranks them in), then tools.fit cuts the longest lists, each entry's own before whole
    entries. `trimmed` counts what went, inside the budget."""
    from wow_forever_coach.mcp import tools as T

    if T._size(out) <= cap:
        return out
    out = {**out, "slots": list(out.get("slots") or [])}
    note = {"cut": {COMPACT_CUT: 0}, "max_chars": cap,
            "note": "The answer was cut to stay small: ask for one slot, or gear with options, for what was left "
                    "out."}
    out["trimmed"] = note
    while T._size(out) > cap:
        full = [i for i, r in enumerate(out["slots"]) if r.get("detail") != "compact"]
        if not full:
            break
        i = min(full, key=lambda j: (_slot_gain(out["slots"][j]), -j))
        out["slots"][i] = _compact(out["slots"][i])
        note["cut"][COMPACT_CUT] += 1
    if T._size(out) <= cap:
        return out
    made = note["cut"][COMPACT_CUT]
    rest = {k: v for k, v in out.items() if k != "trimmed"}
    budget = cap
    while True:
        got = T.fit(rest, budget, inner_first=True)
        got.setdefault("trimmed", {"cut": {}, "max_chars": cap, "note": note["note"]})
        got["trimmed"]["cut"] = {COMPACT_CUT: made, **got["trimmed"]["cut"]}
        got["trimmed"]["max_chars"] = cap
        if T._size(got) <= cap or budget < cap // 2:
            return got
        budget -= T._size(got) - cap


def _bis_out(b: dict | None) -> dict | None:
    """A slot's BiS as the gear answer shows it (gearadvice.advise's `bis`): the
    item that scores most at this level whatever it takes, with how hard it
    is, its odds and, on the auction house, its price against the gold."""
    if not b:
        return None
    if b.get("worn"):
        return {"item": b.get("name"), "item_id": b["item_id"], "worn": True}
    out = {**_gear_item(b), "effort": b.get("effort"), "odds": gearbis.odds(b)}
    if b.get("setup_score") is not None:
        out["setup_score"] = b["setup_score"]
    if b.get("cost"):
        c = b["cost"]
        out["cost"] = {"says": c["says"], "action": c["action"], "price": price_text(c["price_copper"]),
                       "short": price_text(c["short_copper"]) if c.get("short_copper") else None}
    return out


def _pick_out(p: dict | None) -> dict | None:
    """The slot's pick against its BiS (gearbis.pair_why)."""
    if not p:
        return None
    return {"item": p.get("name"), "item_id": p["item_id"], "same_as_bis": p["same"],
            "within_reach": p["within_reach"], "behind_bis_pct": p["behind_bis_pct"], "why": p["reasons"],
            "says": p["says"]}


def _gear_export(a: dict, char: str, fmt: str, setup: str | None, mode_from: str) -> dict:
    """gear with `export`: the scored spec and mode's weights as one string
    for Forever Leveling BiS (wow_forever_coach.gearexport), and where to paste it."""
    try:
        e = gearexport.export(a["class"], a["spec"]["key"], a["mode"]["key"], fmt, setup, level=a.get("level"))
    except gearexport.ExportError as err:
        raise ToolError(str(err)) from None
    return {"char": char, "class": e["class"], "spec": a["spec"]["label"], "mode": a["mode"]["label"],
            "mode_from": mode_from, "format": fmt, "text": e[fmt],
            **({"setup": e["setup_label"]} if fmt == "flb" else {}),
            "how": e["how"] + " Weights only: the addon keeps its own item list.",
            "notes": e["notes"] + (e.get("pawn_notes") or []),
            # Give the addon export the same scoring provenance as the page.
            "source": a["source"], "score_source": a["source"],
            "say": "Give `text` in a code block, as is, with `how`, and credit `source` with its link."}


def _gear_inputs(ctx: Ctx, char: str) -> dict:
    """What the gear advice reads for one character: the page's own inputs
    (Views.gear_inputs, the doll's, the planner's and the Dungeons panel's),
    so an item has one gain wherever it shows. {"early": answer} when there
    is nothing to advise on yet. Shared by gear and professions."""
    gi = R._views(ctx).gear_inputs(char)
    if not gi.get("available"):
        # Not even the class (only level splits arrived): nothing to score
        # items for. Say so with what unlocks it, never an error.
        return {"early": {"char": char, "answer": None, "why": "no character sheet yet: the class isn't known",
                          "unlock": "Log in once with Polestar on, then log out. " + gearworn.SHEET_UNLOCK}}
    return {"early": None, **gi}


def _gear_mode_from(requested: str, selected: str, source: str) -> str:
    if gearweights.mode_key(requested) == selected or source == "the default":
        return source
    return "levelling until 60" if selected == "lvl" else "level 60 default"


def t_gear(ctx: Ctx, args: dict) -> dict:
    if truthy(args.get("options")) and args.get("spec"):
        raise ToolError("spec works without options: options score the spec set in the player's settings")
    mode = args.get("mode") or None
    if mode is not None and str(mode).strip().lower() not in geartables.MODE_NAMES:
        raise ToolError("mode is lvl (Leveling, the default), pvp or pve")
    char = R.resolve_char(ctx, args)
    # No `mode`: the one the player picked on the gear page (wow_forever_coach.gearmode), Leveling when none.
    mode_from = "asked" if mode is not None else "the player's pick on the gear page"
    if mode is None:
        from wow_forever_coach import gearmode

        mode = gearmode.saved(ctx.environ(), char)
        if mode == geartables.DEFAULT_MODE:
            mode_from = "the default"
    # PvP rewards (a rank's or a battleground reputation's gear): asked, else
    # the player's toggle on the gear page (wow_forever_coach.gearmode), off when none.
    if args.get("pvp") is not None and str(args["pvp"]).strip().lower() not in ("true", "false", "1", "0", "yes",
                                                                                 "no"):
        raise ToolError("pvp is true or false")
    if args.get("pvp") is not None:
        pvp, pvp_from = truthy(args["pvp"]), "asked"
    else:
        from wow_forever_coach import gearmode

        pvp = gearmode.pvp(ctx.environ(), char)
        pvp_from = "the player's toggle on the gear page" if pvp else "the default (off)"
    if args.get("export") is not None and str(args["export"]).strip().lower() not in ("pawn", "flb"):
        raise ToolError("export is pawn or flb")
    if args.get("setup") is not None and args["setup"] not in ("twohand", "dualwield", "shield", "held"):
        raise ToolError("setup is twohand, dualwield, shield or held")
    if truthy(args.get("options")):
        # Every way to an upgrade per slot (what gear_options answered until
        # 2026-11-23). It scores the player's own spec setting, like the
        # planner, in the same mode as gear without options.
        from .plantools import t_gear_options

        # The answer without options, joined in per slot (standing, BiS, best items) with what
        # is on
        # sale ("which upgrade is on sale" asked with options found none: MCP eval ah_upgrade, 2026-11-24).
        base = {k: v for k, v in args.items() if k not in ("options", "export", "setup", "slot", "item")}
        try:
            plain = t_gear(ctx, {**base, "mode": mode, "pvp": pvp, "limit": 1, "_full_slots": True})
            # The standings in the mode the options score in: levelling weights below 60 whatever was asked.
            if (sel := gearweights.mode_at_level(mode, plain.get("level"))) != gearweights.mode_key(mode):
                plain = t_gear(ctx, {**base, "mode": sel, "pvp": pvp, "limit": 1, "_full_slots": True})
        except ToolError:
            plain = {}
        return t_gear_options(ctx, {**args, "mode": mode, "mode_from": mode_from, "pvp": pvp, "pvp_from": pvp_from},
                              plain=plain)
    g = _gear_inputs(ctx, char)
    if g["early"]:
        return g["early"]
    worn_from = g["worn_from"]
    try:
        # The page's call on the page's inputs (Views.gear): the player's
        # WEIGHTS, the level, zone, quests done, bags, market, log and step.
        # PvE asked before 60: scored with the spec's level-60 PvE weights, what to keep for that set
        # (gearweights.bank_scoring); the gear page's saved mode stays levelling below 60.
        a = gearadvice.advise(gearrefdata.reference(), g["sheet"], spec=(args.get("spec") or None),
                              limit=(lim := limit_arg(args, 10, 40)), mode=mode, **{**gear_args(g), "pvp": pvp},
                              bank=(mode_from == "asked" and gearweights.mode_key(mode) == "pve"
                                    and not args.get("export")))
    except geartables.GearError as e:
        raise ToolError(str(e)) from None
    mode_from = _gear_mode_from(mode, a["mode"]["key"], mode_from)
    if args.get("export"):
        return _gear_export(a, char, str(args["export"]).strip().lower(), args.get("setup"), mode_from)
    # advise() adds the current zone's upgrades and the held ones past the
    # limit, for the page's order; here those held go first (an equip away),
    # then the zone, and the limit holds.
    ups = sorted(a["upgrades"], key=lambda u: (gearrows.action_order(u), not u["here"]))[:lim]
    sp = a["spec"]
    buy = sorted((u for u in a["upgrades"] if u.get("now") and not gearrows.needs_partner(u)
                  and gearrows.affordable_listing(u)),
                 key=lambda u: -(next(s for s in u["sources"] if s["kind"] == "ah").get("gain_per_gold") or 0))[:5]
    worn, up = gear_facts(a, char, ups + buy + [x.get(k) for x in a["slots"] for k in ("best", "next")],
                          copy_of(ctx, char))
    listed = [_gear_item(u, up) for u in ups]
    buy_rows = [_gear_item(u, up) for u in buy]

    def worn_fit(x: dict) -> dict | None:
        """The worn item's fit: for_you and built_for from the worn model, the words from the advice."""
        cur = x["current"] or {}
        f = _worn_fit(cur.get("fit"))
        if f is None:
            return None
        w = worn.get((x["slot"], cur.get("item_id"))) or {}
        return {**f, "for_you": w.get("fit"), "built_for": w.get("built_for")}

    out = {
        **({} if worn_from == "sheet" else {
            **gearworn.unknown_worn(worn_from),
            "note": "What the character wears isn't known (no addon saved the worn items): " + (
                "the worn items are Battle.net's." if worn_from else
                "every slot counts as empty, so these are the best items for the level, not gains over the "
                "worn ones; gain_points then means the item's whole score.") + " Say so, and give `unlock`."}),
        "char": char, "level": a["level"], "zone": a["zone"], "class": a["class"],
        # The addon whose read the worn items are (the newest of Syndicator,
        # Altoholic and ForeverDB), and the slots where their newest reads
        # differ, each with both: say both, never pick one.
        **({"worn_items_from": gearsheets.WORN_NAMES.get(g["items_from"], g["items_from"])}
           if g.get("items_from") else {}),
        **({"worn_sources_differ": [{"slot": d["slot_name"] or d["slot"], "values": [
            {"addon": v["name"], "item_id": v["item_id"]} for v in d["values"]]} for d in g["items_differ"]]}
           if g.get("items_differ") else {}),
        "spec": sp["label"], "spec_from": sp.get("why"),
        # No source of the worn items: every slot counted empty, so the score is unknown, never 0.
        "gear_score": a.get("gear_score") if worn_from is not None else None,
        **({"equipped_sets": a["equipped_sets"]} if a.get("equipped_sets") else {}),
        # Whether Battle.net's read of the worn items' real stats stood behind
        # the scores (wow_forever_coach.coverage states): without it a worn
        # random-suffix item can lack the stats needed to rank it.
        "worn_stats": g["worn_stats"],
        "slots": _slot_rows([{"slot": x["slot_name"],
                   "worn": (x["current"] or {}).get("name") if x["current"] else None,
                   **({"worn_type": x["current"]["type"]} if (x["current"] or {}).get("type") else {}),
                   **({"stats": "unknown", "random_suffix": True} if (x["current"] or {}).get("random_suffix") else {}),
                   # "BiS" or "N% of BiS" (", 2nd best" beside it when so); null when
                   # nothing to measure against or when the slot is negligible.
                   "worn_standing": (x.get("standing") or {}).get("label"),
                   # The badge's colour on the page: bis (97%+ of the best), epic, rare or null.
                   "worn_tier": (x.get("standing") or {}).get("tier"),
                   # The better item a reach rule left out of the standing, and which rule.
                   **({"left_out": x["left_out"]["says"]} if x.get("left_out") else {}),
                   # Nothing for this slot matters much at this level (gearbis.mark_negligible):
                   # no BiS, no pick, no percents; say negligible_why instead.
                   **({"negligible": True, "negligible_why": x["negligible"]} if x.get("negligible") else {}),
                   # How the worn item fits the scored spec: a Shadow circlet on a Holy priest
                   # says so here, not only in the analysis brief.
                   "worn_fit": worn_fit(x) if x["current"] else None,
                   "best_now": _gear_item(x["best"], up), "next_within_3_levels": _gear_item(x["next"], up),
                   # The pair the page leads with: BiS whatever it takes, and the pick with why it wins.
                   "bis": _bis_out(x.get("bis")), "pick": _pick_out(x.get("pick"))}
                  for x in a["slots"]], lim, listed, full=bool(args.get("_full_slots"))),
        "next_upgrades": listed,
        "weapon_setups": [{"setup": x["setup"], "score": x["score"], "worn_now": x["worn"],
                           "parts": [{"item": p.get("name"), "item_id": p.get("item_id"), "score": p.get("score"),
                                      "have": p["have"], "level": p.get("level"),
                                      "where": [_src_text(s) for s in p.get("sources") or []] or None}
                                     for p in x["parts"]]} for x in a.get("weapon_setups") or []],
        # What every standing measures against: say it with any standing.
        "standing_against": a["badges"]["title"],
        "mode": a["mode"]["label"], "mode_from": mode_from,
        **({"mode_bank": a["mode"]["bank"]} if a["mode"].get("bank") else {}),
        # Whether PvP rewards were sources, and why: always in the PvP mode.
        "pvp_rewards": {"counted": a["pvp_rewards"]["on"],
                        "from": "the PvP mode" if a["pvp_rewards"]["forced"] else pvp_from},
        "weights_from": {k: (a.get("scoring") or {}).get(k) for k in ("label", "note", "source")},
        # Carry the scorer's credit with every score.
        "source": a["source"],
        "score_source": a["source"],
        # On the auction house now: the most gain for the gold first. An item next_upgrades holds whole is
        # its name, line and price here (the two lists were the same 6.8 KB each, 2026-12-08).
        "buy_now": buy_rows if args.get("_full_slots") else [
            {**{k: u[k] for k in BUY_KEEP if k in u}, "detail_in": "next_upgrades"}
            if u["item_id"] in {x["item_id"] for x in listed} else u for u in buy_rows],
        "auction_house": _ah_summary(a.get("ah")),
        "role": sp.get("role") or "unknown: ask the player to pick a spec in settings",
        "how": "Each spec uses its levelling profile through 59, then PvE or PvP at 60 (PvE by default). "
               "Each stat times its weight, % hit and "
               "crit lines as ratings (10 and 14 a percent), school "
               "damage on top of spell power, weapon DPS (ranged for hunters), a wand's DPS in Leveling for "
               "priests, mages and warlocks, armour, set bonuses gained or lost by equipping the proposed swap; "
               "a proc or on-use effect at its stat value (WoWSims Forever's level-60 value "
               "at every level, or arithmetic on the game's facts and the character's own fights), its item's "
               "`effect` line saying what it counts as or why it is not counted. "
               f"So a slot whose best item is worth under {geartables.NEGLIGIBLE_SHARE:.0%} of the worn "
               "gear (most levelling trinkets) carries negligible: true and negligible_why, and no BiS, pick or "
               "percents: say negligible_why, never call such an item BiS. "
               "Credit `source` (name and link) whenever you show a score or a standing. "
               "fit on each item: for_you is yes, any, spec (built for another spec "
               "of the class: fine while levelling, don't roll Need against who it's made for) or class (made "
               "for another class); who it is built for, the share of its stats wasted on "
               "it, a lower armour type, the group-loot tip (who usually gets first pick) and the best upgrade "
               "for the same slot built for this spec (on_spec_alternative). Use it to answer 'should I roll "
               "on this?': an upgrade is an upgrade, but say when it is built for someone else and name the "
               "alternative. worn_fit on each slot says the same of the worn item: a worn item built for another "
               "spec is a slot to fix first. The spec is the player's WEIGHTS setting when there is one. "
               "kb lists the knowledge-base statements behind the label (kb_rule / kb_search). "
               "The list is ranked by rank_points: the gain, 10% less for an item built for another spec of the "
               "class, 25% less for one made for another class, and 15% less again when only a group drops it "
               "and others roll first. gain_points is the score gain, "
               "gain_share_of_gear_pct its share of everything worn (lead with these); gain_pct_over_replaced "
               "misleads against a weak item. Weapons are whole setups: a one-hander always comes with the off "
               "hand it is worn with (together_with), and the item to go and get leads the row (the other "
               "hand, e.g. an off hand already in the bags, is in together_with). weapon_setups: the best "
               "two-hander and the best main hand + off hand pair wearable now, each on its own, as levelling BiS "
               "lists rank them apart; say which setup is worn and that switching is the gain. weights_from: "
               "which weights scored it. Another list (Forever Leveling BiS, its own weights) can "
               "rank a piece differently: say so when the player compares. A craft's line says what "
               "making one takes (the recipe and where it comes from, the skill-ups on Polestar's route, the mats "
               "against the bags and bank, the gold) or its auction house price; professions has the detail. "
               "Quests the Recorder "
               "saw handed in are left out. An item "
               "already in the bags or the bank has that as its only `where` (equip it; the bank: take it out "
               "first), as of the shipper's last wow-bags. Worn random-suffix items need known stats to rank. "
               "Other random-suffix candidates use the median of fixed items of their slot and level. "
               "bis on each slot: the item that scores most at this level whatever it takes (effort, odds as "
               "expected runs, cost: its auction house price against the gold and the riding goal, with one "
               "action); worn true when the character wears it. pick: the slot's best_now against it, same_as_bis "
               "or how far behind BiS it scores and why it wins (why: facts, say them as given). Lead with the "
               "action that realizes the gain. A setup with acquisition.kind=pair needs both items first. "
               "auction_house on an upgrade: "
               "a scan (Auctionator, ForeverDB or Profiteer: `source`) observed the item for this ruleset and faction. "
               "Shared installs pool scans of the same "
               "house. price_copper is the lowest unit buyout seen that day. listed is the largest quantity seen.  "
               "Check current listings before buying. cheap uses average net gold per level over the last 30 days. "
               "buy_now: the "
               "affordable listings with a positive gain using gear already owned, most gain per gold first. "
               "slots: the `limit` slots with the most to gain in full; the others are a line (`detail` compact: "
               "the worn item, its standing and best_now's line; gear with options or a higher limit has the "
               "rest). An item next_upgrades lists whole is named in a slot or buy_now with its line and "
               "`detail_in`: its ways are there. bis same_as_best_now: the BiS is the best item now.",
    }
    # gear with options (and the PvP plan) read every slot whole and fit the joined answer themselves.
    return out if args.get("_full_slots") else fit_own(out)


def _worn_fit(f: dict | None) -> dict | None:
    if not f:
        return None
    return {"for_you": f["for_you"], "says": gearfit.text(f), "built_for": f.get("built_for")}


def _ah_summary(ah: dict | None) -> dict | None:
    if not ah or not ah.get("available"):
        return None
    mount = ah.get("mount") or {}
    out = {"last_scan_day": ah.get("scan_day"), "last_scan_days_ago": ah.get("scan_days_ago"),
           "upgrades_on_sale": ah.get("upgrades_on_sale"), "gold": price_text(ah.get("money_copper"), "exact"),
           "cheap_up_to": price_text(ah["cheap_under_copper"]) if ah.get("cheap_under_copper") else None,
           "next_riding_left": price_text(mount.get("left_copper"), "exact") if mount else None}
    if ah.get("notice"):
        out["to_do"] = ah["notice"]
    return out
