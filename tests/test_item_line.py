"""One item line everywhere (owner, 2026-11-21): every place an item shows
says the worn slot's doll % and the % with this item, "70% → 91% on your
chest"; the doll, under the slot, "70% → 91% with the best at hand".

The 0.7.0 tour showed three forms: "17% → 82% on your head" on the moves,
"▲ 17% → 82% at hand" on the doll, "HEAD 17% → 100%" on the Upgrades list
and "(0% → 100%)" in Back in time. One helper a side now: web/app.js upText
(its doll form included) and wow_forever_coach/gear gain_words, which the MCP's
item rows carry as `line`. This file checks nobody builds one by hand, the
pair rule behind the doll's "at hand" for rings and trinkets, and the MCP's
lines on the demo. The page's words are run under node in
test_bis_words_node, the pages in test_item_line_browser."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from tests import degraded as D
from tests.slices.harness import call_every_page
from tests.test_gear import WORN, sheet
from wow_forever_coach import rates, ui
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import bis as gearbis
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import sources as gearsources
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore
from wow_forever_coach.plan import planner

ROOT = Path(__file__).resolve().parent.parent
LINE = re.compile(r"^(empty|\d+%) → \d+% on your [a-z ]+$|^\+\d+\.\d points$")


# --- nobody builds a line by hand ----------------------------------------------

def _code(text: str, comment: str) -> list[tuple[int, str]]:
    return [(n, ln) for n, ln in enumerate(text.splitlines(), 1) if not ln.lstrip().startswith(comment)]


def _helper(src: str, name: str) -> range:
    m = re.search(rf"^function {name}\(.*?^}}\n", src, re.S | re.M)
    assert m, f"app.js lost {name}"
    first = src[:m.start()].count("\n") + 1
    return range(first, first + m.group(0).count("\n"))


def test_the_page_builds_item_lines_in_one_place():
    src = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    inside = set(_helper(src, "upShort")) | set(_helper(src, "upText"))
    # upShort is upText's half: no place shows it bare (the Upgrades list's
    # "HEAD 17% → 100%", Back in time's "(0% → 100%)").
    calls = [n for n, ln in _code(src, "//") if "upShort(" in ln and not ln.lstrip().startswith("function ")]
    assert calls and all(n in inside for n in calls), f"upShort called outside upText at lines {calls}"
    # No other "→" next to a "%" in the page code (talent ranks say "3→5", no "%").
    for f in sorted((ROOT / "web").glob("*.js")):
        text = f.read_text(encoding="utf-8")
        own = inside if f.name == "app.js" else set()
        bad = [(n, ln.strip()) for n, ln in _code(text, "//")
               if re.search(r"→|\\u2192|&rarr;", ln) and "%" in ln and n not in own]
        assert not bad, f"{f.name}: an item line built by hand: {bad}"


def test_the_doll_says_it_with_the_helper():
    src = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    iup = [ln for ln in src.splitlines() if "class: 'iup'" in ln]
    assert iup and all("upText(u, 'doll')" in ln for ln in iup), iup
    # rc.7's "▲ 17% → 82% at hand" and "▲ something to wear" are gone.
    code = "\n".join(ln for _n, ln in _code(src, "//"))
    assert "} at hand`" not in code and "something to wear" not in code


def test_the_server_builds_item_lines_in_one_place():
    found = []
    for f in sorted((ROOT / "wow_forever_coach").rglob("*.py")):
        for n, ln in _code(f.read_text(encoding="utf-8"), "#"):
            if re.search(r"f[\"'].*→", ln) and "%" in ln:
                found.append((str(f.relative_to(ROOT)), n))
    assert [p for p, _ in found] == ["wow_forever_coach/gear/bis.py"], found


# --- the doll's "at hand" for a pair (sam-dumont/wow-mcp#69's rule) ------------------------------

@pytest.fixture(scope="module")
def ref():
    r = gearrefdata.reference()
    assert r.available, r.why
    return r


def _pairs(a: dict) -> dict:
    by = {s["slot"]: s for s in a["slots"]}
    return {name: (by[x], by[y]) for name, (x, y) in (("finger", (11, 12)), ("trinket", (13, 14)))}


def _weak_first(x: dict, y: dict) -> tuple[dict, dict]:
    """An empty slot first, else the fewer points (gearworn.compare)."""
    if x["current"] is None:
        return x, y
    if y["current"] is None:
        return y, x
    return (y, x) if y["current"]["score"] < x["current"]["score"] else (x, y)


@pytest.mark.parametrize("level", [20, 32, 45])
def test_pair_at_hand_weaker_takes_the_best_stronger_the_next(ref, level):
    a = gearadvice.advise(ref, sheet(), level=level)
    for name, (x, y) in _pairs(a).items():
        weak, strong = _weak_first(x, y)
        worn = {s["current"]["item_id"] for s in (x, y) if s["current"]}
        bw, bs = weak["best"], strong["best"]
        for b in (bw, bs):
            # Never the one the other slot already wears (compare() calls it
            # equipped; the doll offered the worn trinket again at level 20).
            assert b is None or b["item_id"] not in worn, (name, level, b)
        if bw and bs:
            assert bw["item_id"] != bs["item_id"], (name, level)
            # Below 60 the effort weighs (gearsources.effort_penalty): a harder ring
            # scoring a bit more goes to the stronger slot.
            def worth(b):
                return b["score"] * (1 - gearsources.effort_penalty(geartables.EFFORT.index(b["effort"]), level))
            assert (worth(bw) >= worth(bs) or bw["fit"]["factor"] > bs["fit"]["factor"]), (name, level)
        if bs and not bw:
            raise AssertionError(f"{name} at {level}: the stronger slot has a pick, the weaker none")


def only_rings(ref, sources: dict, rings: set[str]) -> dict:
    """The gear data with these rings alone: the others leave the sources and
    the items too (an item with no source still counts in the BiS since
    2026-11-24, gear.unsourced), the worn ones stay."""
    worn = {str(i) for i in WORN.values()}
    items = {k: v for k, v in ref.data["items"].items() if v.get("inv") != 11 or k in rings | worn}
    return {**ref.data, "sources": sources, "items": items}


def test_pair_one_good_ring_reaches_100_once(ref):
    """One ring better than both worn: the weaker slot reads 100% with it,
    the stronger has nothing at hand (it is BiS beside that ring)."""
    src = ref.data["sources"]
    keep = {k: v for k, v in src.items() if (ref.item(int(k)) or {}).get("inv") != 11 or k == "281635"}
    one = dataclasses.replace(ref, data=only_rings(ref, keep, {"281635"}), peers=None, nowhere=None)
    a = gearadvice.advise(one, sheet(), level=32)
    weak, strong = _weak_first(*_pairs(a)["finger"])
    assert weak["best"]["item_id"] == 281635
    # The new ring is the 100%; the worn weaker ring is its share of it on the levelling weights (moves
    # with the weights, so not pinned), below 100.
    assert weak["best"]["bis_pct"] == 100 and 0 < weak["best"]["bis_pct_worn"] < 100
    assert strong["best"] is None and strong["standing"]["rank"] == 1


def test_pair_two_good_rings_reach_100_each(ref):
    """Two different rings at hand, both above the worn: the best two are the
    pair's BiS, so the weaker reads 100% with the best and the stronger 100%
    with the next."""
    src = ref.data["sources"]
    # The two: the best two rings in reach at 32 of one effort, so the effort penalty doesn't reorder them
    # (read, not pinned: Philanthropist's Ring and Seal of Wrynn until 2026-12-15 priced stamina from the kill).
    rows = sorted((u for u in gearadvice.advise(ref, sheet(), level=32, every=True)["upgrades_all"]
                   if u["slot"] in (11, 12) and u["now"]), key=lambda u: -u["score"])
    effort = next(e for e in (u["effort"] for u in rows) if sum(u["effort"] == e for u in rows) >= 2)
    ids = {str(u["item_id"]) for u in [u for u in rows if u["effort"] == effort][:2]}
    keep = {k: v for k, v in src.items() if (ref.item(int(k)) or {}).get("inv") != 11 or k in ids}
    two = dataclasses.replace(ref, data=only_rings(ref, keep, ids), peers=None, nowhere=None)
    a = gearadvice.advise(two, sheet(), level=32)
    weak, strong = _weak_first(*_pairs(a)["finger"])
    assert {weak["best"]["item_id"], strong["best"]["item_id"]} == {int(x) for x in ids}
    assert weak["best"]["bis_pct"] == 100 and strong["best"]["bis_pct"] == 100
    assert weak["best"]["bis_pct_worn"] == weak["standing"]["pct"]
    assert strong["best"]["bis_pct_worn"] == strong["standing"]["pct"]


# --- the MCP: every item row says the page's line -------------------------------


@pytest.fixture(scope="module")
def ctx(tmp_path_factory, demo_clock):
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    vl = D.VL(D.rows_for("full", short=True))
    tmp = tmp_path_factory.mktemp("line")
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "VM_URL": vl.url,
           "MODEL3D": "off", "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp),
           "WOW_ITEMS": "off"}
    planner._CACHE.clear()
    yield T.Ctx(store=MStore(vl_url=vl.url, vm_url=vl.url), default_char=D.CHAR, env=env), ui.App(env)
    vl.close()
    planner._CACHE.clear()
    mp.undo()


def _rows(x, out: list) -> list[dict]:
    if isinstance(x, dict):
        if "bis_pct" in x and "bis_pct_worn" in x:
            out.append(x)
        for v in x.values():
            _rows(v, out)
    elif isinstance(x, list):
        for v in x:
            _rows(v, out)
    return out


@pytest.mark.parametrize("tool, more", [("gear", {}), ("gear", {"options": True}), ("dungeons", {"options": True})])
def test_mcp_item_rows_carry_the_line(ctx, tool, more):
    c, _app = ctx
    rows = _rows(T.call(c, tool, {"char": D.CHAR, **more}), [])
    assert rows, f"{tool}: no item rows on the demo"
    for r in rows:
        assert LINE.match(r.get("line") or ""), (tool, r.get("item") or r.get("name"), r.get("line"))


def test_mcp_lines_are_the_pages(ctx):
    """The MCP's `gear` line for an item is gain_words of the advice row the
    page draws, so the model and the page say the same thing."""
    c, app = ctx
    page = {u["item_id"]: gearbis.gain_words(u) for u in app.gear(D.CHAR, None)["upgrades"]}
    out = T.call(c, "gear", {"char": D.CHAR, "limit": 40})
    # The upgrades: the doll's per-slot picks (slots[].best_now) measure a
    # pair's stronger slot against the next item, the lists against the weaker.
    rows = [r for r in _rows(out["next_upgrades"], []) if r.get("item_id") in page]
    assert rows
    for r in rows:
        assert r["line"] == page[r["item_id"]], (r["item"], r["line"], page[r["item_id"]])


def test_nibbet_gear_options_keep_both_bad_mojo_mask_bosses(ctx):
    c, app = ctx
    # Both Zul'Farrak bosses that drop the mask stay its sources, at the bundled data's rates. Since
    # 2026-12-15 intellect is what its pool saves (0.155 a point at 41-50, was 0.92), so the mask's 21
    # intellect no longer beats the worn head: the sources are read with the head slot empty, where the mask
    # is an upgrade whatever the weights.
    from wow_forever_coach.gear.dungeons import gear_args

    gi = app.views.gear_inputs(D.CHAR)
    sheet = {**gi["sheet"], "items": [x for x in gi["sheet"]["items"] if x.get("slot") != 1]}
    every = gearadvice.advise(gearrefdata.reference(), sheet, every=True, **gear_args(gi))["upgrades_all"]
    page = next(u for u in every if u["item_id"] == 9470)
    # Each boss's rate is the bundled data's, through the few-kills rule (under MIN_DROP_KILLS kills: unknown).
    # Both move with ForeverDB.net's kill counts (Nekrum 25% to 33.33% on 2026-11-30, sam-dumont/wow-mcp#430), so they are read.
    raw = {s.get("npc_name"): s for s in gearrefdata.reference().data["sources"]["9470"] if s.get("npc_name")}
    bosses = {f"{s['boss']} in {s['zone']}": s["chance_pct"] for s in page["sources"] if s["kind"] == "drop"}
    assert {"Nekrum Gutchewer in Zul'Farrak", "Shadowpriest Sezz'ziz in Zul'Farrak"} <= set(bosses)
    for name in ("Nekrum Gutchewer", "Shadowpriest Sezz'ziz"):
        r = raw[name]
        assert bosses[f"{name} in Zul'Farrak"] == rates.drop_rate(r.get("pct"), r.get("kills"))


def no_links(v):
    """An answer without the `wowhead` links tools.call adds (wow_forever_coach.mcp.wowhead.annotate)."""
    if isinstance(v, dict):
        return {k: no_links(x) for k, x in v.items() if not (k == "wowhead" or k.endswith("_wowhead"))}
    return [no_links(x) for x in v] if isinstance(v, list) else v


def test_nibbet_dungeon_handins_and_unfinished_armory_agree_across_tools(ctx):
    from wow_forever_coach import redact

    c, app = ctx
    # The MCP's answers carry the Wowhead links the panel adds itself: compared without them.
    options = no_links(call_every_page(c, "dungeons", {"char": D.CHAR, "options": True})["dungeons"])
    blocks = app.dungeons(D.CHAR)["dungeons"]
    overview = app.overview(D.CHAR)["next_moves"]["moves"]
    moves = no_links(T.call(c, "next_moves", {"char": D.CHAR})["answer"])
    shown = 0
    # The fixture's dungeons with hand-ins, whichever of them is worth a
    # move at its pace (the numbers are the data's, not pinned: sam-dumont/wow-mcp#547).
    for name in ("Zul'Farrak", "Razorfen Downs", "Uldaman"):
        b = next(b for b in blocks if b["name"] == name)
        option = next(d for d in options if d["name"] == name)
        # Only the dungeons worth running now have a move: with the pace of his own
        # levels as the yardstick Zul'Farrak (from level 47) has none at his level.
        move = next((m for m in moves if m["point"].startswith(f"If you like dungeons: {name}")), None)
        card = next((m for m in overview if m.get("kind") == "dungeon" and m["title"] == name), None)
        assert (move is None) == (card is None)
        handins = b["gain"]["handins"]
        assert handins, name
        saved = redact.zogzog("dungeons", {"dungeons": [b]})["dungeons"][0]["gain"]["handins"]
        assert saved == handins == option["gain"]["handins"]
        if card:
            assert handins == card["gain"]["handins"] == move["handins"]
            assert b["gain"]["xp_quests"] == move["xp_quests"]
        count, xp = len(handins), sum(q["xp"] or 0 for q in handins)
        unknown = sum(q["xp"] is None for q in handins)
        assert count == len({q["quest_id"] for q in handins}) and unknown == b["gain"]["unknown_handin_xp"]
        assert xp == b["gain"]["xp_quests"] == b["trip"]["quest_xp_left"]
        assert all(q["name"] and q["url"] for q in handins)
        assert b["why"] == option["why"]
        amount = "XP unknown" if unknown == count else f"{xp:,} known XP" if unknown else f"{xp:,} XP"
        why = f"{count} hand-in{'s' if count != 1 else ''} ({amount})"
        if card:
            assert why in b["why"] and why in card["detail"] and why in move["point"]
        shown += bool(card)
    assert shown, "none of these dungeons has a move"
    for rows in (blocks, options):
        armory = next(b for b in rows if b["name"] == "Scarlet Monastery: Armory")
        # The known multi-wing quest is the verdict, whatever the wing's drops
        # count for: a long-shot drop upgrade is never the verdict, and since
        # 2026-12-15 the levelling weights price the worn chest's 20 stamina
        # above Beguiler Robes (12 intellect, 9 spell power), so none counts.
        assert (armory["verdict"], armory["why"]) == (
            "part of a multi-wing quest", "finish Down the Scarlet Path first, then kill Herod for "
            "In the Name of the Light. The hand-in also needs Library and Cathedral")
        assert armory["gain"]["handins"] == armory["quest_rewards"] == []
        assert armory["gain"]["upgrades"] == armory["gain"]["xp_quests"] == 0
        # Counted, however many the drop data holds (not pinned: sam-dumont/wow-mcp#547).
        assert armory["gain"]["drop_upgrades"] >= 0 and armory["gain"]["unknown_drop_rates"] == 0
        # The multi-wing quest's reward waits with it, when it is an upgrade: Orb of Lorica (10 intellect,
        # 6 spell power) no longer is against the worn staff since intellect is what its pool saves.
        assert {r["name"] for r in armory["deferred_quest_rewards"]} <= {"Orb of Lorica"}


def test_one_current_zone_and_one_line_across_the_gear_tools(ctx):
    """eval-mcp 2026-11-22 (zone_quest_upgrade): gear_options had no current
    zone and no zone mark, so the model read the zone off sessions and
    picked one of three Arathi quest upgrades. Now character_summary, gear
    and gear_options say the same zone, both lists mark what is in it by the
    same rule, and an item in both says the same line."""
    c, _app = ctx
    summary = T.call(c, "character_summary", {"char": D.CHAR})
    g = T.call(c, "gear", {"char": D.CHAR, "limit": 40})
    o = T.call(c, "gear", {"char": D.CHAR, "options": True, "limit": 20})
    zone = summary["zone"]
    assert zone and g["zone"] == zone and o["zone"] == zone
    opts = [x for s in o["slots"] for x in s["options"]]
    assert all(isinstance(x["in_current_zone"], bool) for x in opts)
    quests = [x for x in opts if x["kind"] == "quest"]
    # The demo stands in Stormwind; since 11 Dec 2026 no quest upgrade is there (A Green Sample, given in
    # Stormwind, is City of Dalaran's), so the rule below is held on the quests elsewhere.
    assert quests and not all(x["in_current_zone"] for x in quests)
    for x in quests:
        assert x["in_current_zone"] == (x["zone"] == zone), (x["item"], x["zone"])
    lines = {x["item_id"]: x for x in opts}
    both = [u for u in g["next_upgrades"] if u["item_id"] in lines]
    assert both
    for u in both:
        assert u["line"] == lines[u["item_id"]]["line"], (u["item"], u["line"], lines[u["item_id"]]["line"])
        if lines[u["item_id"]]["in_current_zone"]:
            assert u["in_current_zone"], u["item"]


def test_plan_facts_name_items_by_their_line(ctx):
    c, _app = ctx
    planner._CACHE.clear()
    out = T.call(c, "plan_session", {"char": D.CHAR, "hours": 2})
    facts = out.get("facts") or {}
    items = {k: v for k, v in facts.items() if re.match(r"^(gear\d+|.+\.item\d+)$", k)}
    assert items, sorted(facts)[:40]
    for k, v in items.items():
        assert re.search(r"\((empty|\d+%) → \d+% on your [a-z ]+[,)]|\(\+\d+\.\d points[,)]", v), (k, v)
        assert not re.search(r", \+\d+(\.\d)?[,)]", v), (k, v)
