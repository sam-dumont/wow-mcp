"""What the gear advice and the planner may claim, checked on made-up
characters shaped like the one whose plan went wrong (owner, 2026-11-19): a
level 33 caster wearing a two-handed staff, an off hand in the bags and no
one-hander, Tailoring 119 without the patterns, Enchanting 150.

1. An off hand is never "equip it now" against a worn two-hander: a setup is
   two hands, and the row leads with the part still to get.
2. A craft is "make it now" only with the recipe known and the skill; a
   pattern in the bags is "learn it first", an unknown one a find.
3. Each weapon setup's best comes on its own (as a levelling BiS list ranks
   them), with where the stat weights come from.
4. The logout follows the route, the mount price is the training's, and a
   profession trainer is no class training."""

from __future__ import annotations

import pytest

from tests.test_gear import sheet as priest_sheet
from wowstats import insights, trainers
from wowstats.gear import advice as gearadvice
from wowstats.gear import refdata as gearrefdata
from wowstats.gear import rows as gearrows
from wowstats.gear import sheets as gearsheets
from wowstats.gear import sources as gearsources
from wowstats.gear import tables as geartables
from wowstats.gear import weights as gearweights
from wowstats.plan import estimate as E
from wowstats.plan import facts

STAFF = 1317  # Hardened Root Staff, the fixture's two-hander (tests/test_gear.py WORN)
ORB = 273052  # Ponderous Orb: a held-in-off-hand piece (inventory type 23)
SHADOW_CIRCLET = 253955  # Tailoring 100 (spell 1257403)
SHADOW_CIRCLET_SPELL = 1257403
SHADOW_CIRCLET_PATTERN = 253956  # "Pattern: Shadow Circlet"
MYSTIC_ORB = 249394  # Orb of Mystic Insight: Enchanting 140 (spell 1248745)
MYSTIC_ORB_SPELL = 1248745


def caster(**kw) -> dict:
    s = priest_sheet(professions=[{"name": "Tailoring", "rank": 119}, {"name": "Enchanting", "rank": 150}])
    return {**s, **kw}


def advise(sheet: dict, bags=(), level=33) -> dict:
    return gearadvice.advise(gearrefdata.reference(), sheet, level=level, every=True,
                             held={"bags": list(bags), "bank": []})


def craft_src(a: dict, item_id: int) -> tuple[dict, dict]:
    u = next(u for u in a["upgrades_all"] if u["item_id"] == item_id)
    return u, next(s for s in u["sources"] if s["kind"] == "craft")


# ---------------------------------------------------------------- 1. weapon setups


def test_an_off_hand_in_the_bags_is_never_equipped_alone_against_a_two_hander():
    a = advise(caster(), bags=[ORB])
    assert ref_inv(next(s for s in a["slots"] if s["slot"] == 16)["current"]["item_id"]) == 17
    for u in a["upgrades_all"]:
        if u["item_id"] == ORB:
            # The orb alone against the staff is no upgrade; with a one-hander
            # the row is the one-hander's, the orb its partner.
            pytest.fail(f"the off hand leads a row: {u['name']} with {u.get('with')}")
    rows = [u for u in a["upgrades_all"] if (u.get("with") or {}).get("item_id") == ORB]
    assert rows, "the orb never shows as the partner of a one-hander"
    for u in rows:
        assert ref_inv(u["item_id"]) in (13, 21) and u["slot"] == 16
        assert u["with"]["kind"] == "get" and [s["kind"] for s in u["with"]["sources"]] == ["bags"]
        assert all(s["kind"] not in geartables.HELD for s in u["sources"])  # the one-hander is the errand
        assert not gearrows.is_held(u)


def test_both_halves_held_is_an_equip_and_says_so():
    """With the one-hander in the bags too, the setup is held: an equip
    away, whichever part leads."""
    a = advise(caster(), bags=[ORB])
    shank = next(u for u in a["upgrades_all"] if (u.get("with") or {}).get("item_id") == ORB)["item_id"]
    b = advise(caster(), bags=[ORB, shank])
    pair = next(u for u in b["upgrades_all"]
                if {u["item_id"], (u.get("with") or {}).get("item_id")} == {ORB, shank})
    assert gearrows.is_held(pair)


def test_the_plan_and_the_coach_name_the_other_hand():
    a = advise(caster(), bags=[ORB])
    ups = [{k: u.get(k) for k in ("item_id", "name", "slot_name", "gain", "level", "now", "sources")}
           | ({"with": facts._partner(u["with"])} if u.get("with") else {}) for u in a["upgrades_all"]]
    inp = {"upgrades": ups, "level": 33}
    # A one-hander names the other hand; a two-hander has none to name (the
    # same inv filter as the options below). Staff of the Shade is the first
    # two-hander here with a source (ForeverDB: a Razorfen Warden drop seen in
    # Forever, no rate measured: "hard", still an upgrade, 2026-11-24).
    one_hand = (13, 21, 14, 22, 23)
    for g in E.gear_now(inp):
        if g["slot"] in ("Main hand", "Off hand") and gearrefdata.reference().item(
                next(u["item_id"] for u in ups if u["name"] == g["item"]))["inv"] in one_hand:
            assert g["worn_with"], g
    rows = [o for s in E.gear_options(inp, {"level_factor": {}}, [], {}) for o in s["options"]]
    assert not any(o["item_id"] == ORB for o in rows)  # never "in your bags: equip it"
    assert all(o.get("worn_with") for o in rows if o["kind"] != "setup" and gearrefdata.reference().item(
        o["item_id"])["inv"] in one_hand)
    # The coach's "what to do now" says the pair, never "equip the orb".
    reach = insights.in_reach({"upgrades": a["upgrades_all"]}, 33)
    texts = [insights._pick_text(u, s) for u, s in reach]
    assert not any(t.startswith("Equip Ponderous Orb") for t in texts)
    assert any("worn with Ponderous Orb" in t for t in texts)
    # The overview's move carries the other hand, and where it is.
    u = next(u for u, _ in reach if (u.get("with") or {}).get("item_id") == ORB)
    assert insights.item_ref(u)["with"] == {"item_id": ORB, "name": "Ponderous Orb", "slot_name": "Off hand",
                                            "kind": "bags", "url": insights.wowhead_url("item", ORB)}


def ref_inv(item_id: int) -> int:
    return gearrefdata.reference().item(item_id)["inv"]


BUZZER_BLADE = 2169  # a one-handed dagger with spell power, worn in the main hand below


def one_hander() -> dict:
    """The caster with a one-hander instead of the staff, nothing in the
    off hand (the blind review's shape: a level 33 character whose ~30 off
    hands were all scored with one unworn weapon)."""
    s = caster()
    items = [i for i in s["items"] if i["slot"] != 16] + [{"slot": 16, "item_id": BUZZER_BLADE, "name": "Buzzer Blade"}]
    return {**s, "items": items}


def test_an_off_hand_is_scored_with_the_main_hand_worn():
    a = advise(one_hander())
    worn = next(s for s in a["slots"] if s["slot"] == 16)["current"]
    assert worn["item_id"] == BUZZER_BLADE
    offs = [u for u in a["upgrades_all"] if u["slot"] == 17]
    assert len(offs) >= 10
    for u in offs:
        assert u["with"] == {"kind": "worn", "item_id": BUZZER_BLADE, "name": "Buzzer Blade",
                             "slot_name": "Main hand"}, u
        # Nothing in the off hand: the gain is the off hand's own score.
        assert u["gain"] == pytest.approx(u["score"], abs=0.02), u
    # A better main hand the list knows of (Swinetusk Shank) never rides along:
    # every off hand's score is the item alone at the page's weights (a fixed-stat one; a random
    # suffix scores on its likely suffix).
    ref = gearrefdata.reference()
    w, _ = gearweights.weights_for(ref, "PRIEST", "shadow", "lvl", 33)
    for u in [u for u in offs if ref.item(u["item_id"])["stats"]]:
        assert u["score"] == pytest.approx(gearweights.score_with(ref.item(u["item_id"]), w, True), abs=0.02), u
    # The Overview's move names the worn main hand, not one to get.
    reach = insights.in_reach({"upgrades": offs}, 33)
    assert reach
    ref = insights.item_ref(reach[0][0])
    assert ref["with"]["kind"] == "worn" and ref["with"]["name"] == "Buzzer Blade"
    assert "worn with" not in insights._pick_text(*reach[0])


def test_the_mcp_gear_tool_scores_off_hands_with_the_main_hand_worn():
    import json

    from tests.mcp import fakes
    from wowstats.mcp import tools
    from wowstats.mcp.store import Store

    s = one_hander()
    level = [{"_time": fakes._t(17, 21, 40), "level": 33, "zone": "Arathi Highlands", "money_copper": 123456}]
    sheet = {**fakes.GEAR[0], "feed": "wow-gear", "class": s["class"], "race": s["race"], "faction": s["faction"],
             "items": json.dumps(s["items"]), "professions": json.dumps(s["professions"])}
    raw = fakes.raw_but("wow-gear", "wow-character", "wow-bags", add=(
        sheet, {**level[0], "feed": "wow-character"}, {**level[0], "feed": "wow-recorder", "kind": "level"}))
    fake = fakes.FakeStores(raw=raw)
    try:
        out = tools.call(tools.Ctx(store=Store(vl_url=fake.url)), "gear", {"char": fakes.CHAR, "limit": 40})
    finally:
        fake.close()
    assert out["level"] == 33
    w, _ = gearweights.weights_for(gearrefdata.reference(), "PRIEST", "shadow", "lvl", 33)
    offs = [u for u in out["next_upgrades"] + out.get("buy_now", []) if u["slot"] == "Off hand"]
    assert offs
    for u in offs:
        assert u["together_with"] == "Buzzer Blade (main hand), which you wear", u
        it = gearrefdata.reference().item(u["item_id"])
        if it["stats"]:
            assert u["gain_points"] == pytest.approx(gearweights.score_with(it, w, True), abs=0.02), u


# ---------------------------------------------------------------- 2. crafts


def test_no_recipe_list_never_says_make_it_now():
    u, s = craft_src(advise(caster()), SHADOW_CIRCLET)
    assert s["skill"] == 100 and s["skill_ok"] and s["known"] is None and not s["can_make"]
    assert any(g["kind"] == "check_recipe" for g in u["gates"])
    assert "check you know the recipe (no recipe list" in gearsources.craft_status(s).lower()
    assert "make it" not in gearsources.craft_status(s).lower()


def test_a_pattern_in_the_bags_is_learnt_first():
    sh = caster(recipes=[{"profession": "Tailoring", "known": [], "seen": 40}])
    u, s = craft_src(advise(sh, bags=[SHADOW_CIRCLET_PATTERN]), SHADOW_CIRCLET)
    assert s["known"] is False and s["pattern_item_id"] == SHADOW_CIRCLET_PATTERN and not s["can_make"]
    assert {"kind": "learn", "profession": "Tailoring", "need": SHADOW_CIRCLET_PATTERN, "have": None} in u["gates"]
    assert gearsources.craft_status(s).startswith("You have Pattern: Shadow Circlet.")
    assert s["plan"]["action"] == "Learn Pattern: Shadow Circlet from your bags."


def test_a_missing_pattern_names_its_vendor_and_verified_skill_route():
    sh = caster(recipes=[{"profession": "Enchanting", "known": [], "seen": 30}])
    u, s = craft_src(advise(sh), MYSTIC_ORB)
    assert s["known"] is False and s["pattern_item_id"] is None and not s["can_make"]
    assert any(g["kind"] == "recipe" for g in u["gates"])
    low = caster(professions=[{"name": "Tailoring", "rank": 90}],
                 recipes=[{"profession": "Tailoring", "known": [], "seen": 40}])
    _, s = craft_src(advise(low), SHADOW_CIRCLET)
    line = gearsources.craft_status(s)
    assert line.startswith("You don't have Pattern: Shadow Circlet.")
    assert "Mivin Shadowweave has sold the plans for 30 Merchant's Favor" in line
    assert "10 Tailoring points to go" in line
    assert s["skill"] == 100 and s["plan"]["steps"] and not s["can_make"]


def test_known_recipe_and_skill_is_make_it_with_the_materials_priced():
    sh = caster(recipes=[{"profession": "Tailoring", "known": [SHADOW_CIRCLET_SPELL], "seen": 40}])
    u, s = craft_src(advise(sh), SHADOW_CIRCLET)
    assert s["can_make"] and not u["gates"]
    assert gearsources.craft_status(s).startswith("You know the recipe.")
    assert "incomplete estimate" in gearsources.craft_status(s)
    assert not s["plan"]["cost_complete"] and "prices or counts" in s["plan"]["action"]


def test_the_town_stop_crafts_only_what_can_be_made():
    def errands(sh):
        a = advise(sh)
        ups = [{k: u.get(k) for k in ("name", "gain", "now", "sources")} for u in a["upgrades_all"]]
        inp = {"upgrades": ups, "level": 33, "trainer": {}, "professions": []}
        ts = E.town_stop(inp, {}, [{"id": "b1", "level_to": 33, "town": True, "title": "town"}], {})
        return [e["what"] for e in (ts or {}).get("errands") or []]

    assert not any(w.startswith("craft") for w in errands(caster()))
    assert not any(w.startswith("craft") for w in errands(caster(recipes=[
        {"profession": "Tailoring", "known": [], "seen": 40}, {"profession": "Enchanting", "known": [], "seen": 30}])))
    known = errands(caster(recipes=[{"profession": "Tailoring", "known": [SHADOW_CIRCLET_SPELL], "seen": 40}]))
    assert "craft Shadow Circlet" in known


def test_the_shipper_reads_known_recipes_from_datastore(shipper, tmp_path):
    """DataStore_Crafts saves each recipe as one number: bit 2 learned,
    bits 7 and up the spell; DataStore.lua maps the character key."""
    acct = tmp_path / "acct"
    sv = acct / "SavedVariables"
    sv.mkdir(parents=True)
    learned = (SHADOW_CIRCLET_SPELL << 7) | 4 | 1
    unlearned = (1257402 << 7) | 2
    (sv / "DataStore.lua").write_text(
        'DataStore_CharacterIDs = {\n["Set"] = {\n["Default.Test Realm.Caster Fixture"] = 1,\n},\n}\n')
    (sv / "DataStore_Crafts.lua").write_text(
        "DataStore_Crafts_Characters = {\n{\n[\"Professions\"] = {\n"
        f'{{\n["Name"] = "Tailoring",\n["Crafts"] = {{\n[2581] = {{\n{learned},\n{unlearned},\n}},\n}},\n}},\n'
        '{\n["Name"] = "Cooking",\n},\n},\n},\n}\n')
    assert shipper.recipes_of(acct, "Caster-Fixture") == [
        {"profession": "Tailoring", "known": [SHADOW_CIRCLET_SPELL], "seen": 2}]
    assert shipper.recipes_of(acct, "Someone-Else") == []
    s = gearsheets.sheet({"recipes": '[{"profession": "Tailoring", "known": [1257403], "seen": 2}]'})
    assert gearadvice.recipe_lists(s["recipes"]) == {"tailoring": {SHADOW_CIRCLET_SPELL}}


def test_a_recipe_learned_since_the_window_last_opened_is_known(shipper, tmp_path):
    """DataStore rescans a profession only when its window opens: a pattern learned since still reads unlearned
    there. ForeverDB_Helper's journal logs the learned spell (k = "recipe") at once, so it counts as known, for
    the profession whose list holds it; a spell no scanned list holds stays out (its profession is unknown)."""
    acct = tmp_path / "acct"
    sv = acct / "SavedVariables"
    sv.mkdir(parents=True)
    unlearned = (1257402 << 7) | 2
    (sv / "DataStore.lua").write_text(
        'DataStore_CharacterIDs = {\n["Set"] = {\n["Default.Test Realm.Caster Fixture"] = 1,\n},\n}\n')
    (sv / "DataStore_Crafts.lua").write_text(
        "DataStore_Crafts_Characters = {\n{\n[\"Professions\"] = {\n"
        f'{{\n["Name"] = "Tailoring",\n["Crafts"] = {{\n[2581] = {{\n{unlearned},\n}},\n}},\n}},\n}},\n}},\n}}\n')
    assert shipper.recipes_of(acct, "Caster-Fixture")[0]["known"] == []
    (sv / "ForeverDB_Helper.lua").write_text(
        'ForeverDBHelperDB = {\n["schema"] = 1,\n["journal"] = {\n["Caster-Test Realm"] = {\n["entries"] = {\n'
        '{\n["k"] = "recipe",\n["spell"] = 1257402,\n["t"] = 1796897596,\n},\n'
        '{\n["k"] = "recipe",\n["spell"] = 99999,\n["t"] = 1796897600,\n},\n'
        '{\n["k"] = "session",\n["t"] = 1796897000,\n},\n},\n},\n},\n}\n')
    assert shipper.recipes_of(acct, "Caster-Fixture") == [{"profession": "Tailoring", "known": [1257402], "seen": 1}]


def test_the_shipper_reads_profession_caps_from_datastore(shipper, tmp_path):
    """DataStore_Crafts keeps each profession's rank and cap as one number
    (rank + cap << 16, Ranks[slot], Indices = {name: slot}), rescanned at
    each login: the cap the Recorder can miss. A character saved under two
    keys: the row updated last wins. The case of 2026-11-24: Enchanting
    150/225 in game while the Recorder's last record said 150/150."""
    acct = tmp_path / "acct"
    sv = acct / "SavedVariables"
    sv.mkdir(parents=True)
    (sv / "DataStore.lua").write_text(
        'DataStore_CharacterIDs = {\n["Set"] = {\n["Default.Test Realm.Caster Fixture"] = 1,\n'
        '["Default..Caster Fixture"] = 2,\n},\n}\n')
    old = f"{{\n[\"lastUpdate\"] = 1700000000,\n[\"Indices\"] = {{\n[\"Enchanting\"] = 2,\n}},\n" \
          f"[\"Ranks\"] = {{\n{140 + (150 << 16)},\n{140 + (150 << 16)},\n}},\n}}"
    new = f"{{\n[\"lastUpdate\"] = 1700050000,\n[\"Indices\"] = {{\n[\"Tailoring\"] = 1,\n[\"Enchanting\"] = 2,\n" \
          f"[\"Cooking\"] = 3,\n}},\n[\"Ranks\"] = {{\n{119 + (150 << 16)},\n{150 + (225 << 16)},\n" \
          f"{130 + (225 << 16)},\n}},\n}}"
    (sv / "DataStore_Crafts.lua").write_text(f"DataStore_Crafts_Characters = {{\n{old},\n{new},\n}}\n")
    assert shipper.profession_caps(acct, "Caster-Fixture") == {
        197: {"rank": 119, "cap": 150, "cap_at": 1700050000},
        333: {"rank": 150, "cap": 225, "cap_at": 1700050000},
        185: {"rank": 130, "cap": 225, "cap_at": 1700050000}}
    assert shipper.profession_caps(acct, "Someone-Else") == {}


# ---------------------------------------------------------------- 3. the BiS cross-check


def test_each_weapon_setup_comes_on_its_own():
    a = advise(caster(), bags=[ORB])
    kinds = {x["setup"]: x for x in a["weapon_setups"]}
    two, pair = kinds["two-hander"], kinds["main hand + off hand"]
    assert two["worn"] and not pair["worn"]
    assert len(pair["parts"]) == 2 and {p["have"] for p in pair["parts"]} <= {"get", "bags", "bank", "worn"}
    assert two["parts"][0]["score"] >= next(s for s in a["slots"] if s["slot"] == 16)["current"]["score"]
    # Whichever setup the upgrades put first, its score is the gain over both hands worn.
    best = max(two["score"], pair["score"])
    worn = sum((s["current"] or {}).get("score") or 0 for s in a["slots"] if s["slot"] in (16, 17))
    weapon_ups = [u for u in a["upgrades_all"] if u["slot"] in (16, 17) and u["now"]]
    assert max(u["gain"] for u in weapon_ups) == pytest.approx(best - worn, abs=0.05)
    assert a["source"]["url"] == "https://github.com/sam-dumont/wow-mcp/blob/main/docs/level-weights.md"  # where the weights come from travels with the advice


# ---------------------------------------------------------------- 4. the rest of the plan


def _route(*titles_kinds):
    return [{"guide": "forever/alliance/30-40/01-hillsbrad-foothills", "step": n, "title": t, "kind": k,
             "planned_s": 60} for n, (t, k) in enumerate(titles_kinds, 1)]


def test_logout_follows_the_route_not_a_far_hearth():
    route = _route(("Kill boars", "questing"), ("Southshore: hand-ins", "town"), ("Kill bears", "questing"))
    block = [{"id": "b1", "kind": "questing", "title": "Hillsbrad: step 1", "guide": route[0]["guide"],
              "step_from": 1, "step_to": 1}]
    base = {"level": 33, "xp_table": {"33": 58600}, "route_ahead": route, "rules": {}}
    off = E.logout({**base, "bind": "Theramore Isle"}, block)
    assert not off["bind_on_route"] and "Southshore" in off["where"] and "Theramore Isle" in off["how"]
    on = E.logout({**base, "bind": "Southshore"}, block)
    assert on["bind_on_route"] and on["where"] == "the inn at Southshore"


def test_the_riding_price_is_the_trainings_with_the_mount_in_it():
    inp = {"level": 33, "xp": 0, "xp_table": {"33": 58600}, "gold_copper": 0, "route_levels": {},
           "mount": {"tiers": [{"name": "riding.apprentice", "level": 40, "skill": 75,
                                "training_copper": 1000000, "comes_with_mount": True,
                                "vendor_mount_copper": 200000}]}}
    t = E.mounts(inp, {"level_factor": {"factor": 1.0}, "overall": {"factor": 1.0}})["tiers"][0]
    assert t["need_copper"] == 1000000 and t["mount_copper"] is None and t["extra_mount_copper"] == 200000


def test_a_profession_trainer_is_no_class_training():
    others = trainers.not_class_trainers()
    assert 1300 in others and 11068 in others  # Stormwind's Tailoring and Enchanting trainers
    rows = [{"feed": "wow-gear", "_time": "2026-11-18T12:00:00Z", "class_train_level": "32"},
            {"feed": "wow-gear", "_time": "2026-11-17T12:00:00Z", "class_train_level": "30"}]
    assert facts.class_train_level(rows) == 32
    assert facts.class_train_level([{"feed": "wow-gear", "_time": "2026-11-18T12:00:00Z"}]) is None


def test_affordable_headband_beats_a_quest_reward_requiring_a_dungeon_weapon():
    from tests.test_ahsource import market, sale
    from wowstats.mcp.tools import _gear_item

    sheet = {"class": "MAGE", "race": "Gnome", "faction": "Alliance", "spec": "Frost",
             "items": [{"slot": 16, "item_id": 273040}]}  # Spine of the Devourer
    a = gearadvice.advise(gearrefdata.reference(), sheet, level=45, held={"bags": [], "bank": []},
                          market=market({10033: sale(8574)}), every=True)
    head = next(u for u in a["upgrades_all"] if u["item_id"] == 10033)
    orb = next(u for u in a["upgrades_all"] if u["item_id"] == 7515)
    # The orb's gain is a pair's: it needs a main hand this mage doesn't have, from a dungeon. Which dagger that
    # is follows the drop data (Farraki Kris, then Shadowlight Athame once its boss had a rate, 2026-12-24).
    dagger = orb["with"]
    assert dagger["kind"] == "get" and dagger["slot"] == 16 and orb["gain"] > head["gain"]
    assert dagger["sources"] and all(s["kind"] == "drop" and s["dungeon"] for s in dagger["sources"])
    assert orb["acquisition"] == {"kind": "pair", "immediate": False,
                                  "requires_item": dagger["name"], "requires_item_id": dagger["item_id"]}
    assert head["acquisition"] == {"kind": "ah", "immediate": True, "cost_copper": 8574}
    assert insights.in_reach(a, 45)[0][0]["item_id"] == 10033
    got = _gear_item(head)
    assert got["auction_house"]["price_copper"] == got["craft_or_buy"]["buy_copper"] == 8574
    assert "recipe" in got["craft_or_buy"] and "cost_complete" in got["craft_or_buy"]
    targets = {"upgrades": [orb, head], "level": 45}
    assert [u["item"] for u in E.gear_now(targets)] == ["Red Mageweave Headband"]
    options = [r for s in E.gear_options(targets, {}, [], {}) for r in s["options"]]
    assert all(not r["now"] and dagger["name"] in r["available"] for r in options if r["item_id"] == 7515)


def test_an_affordable_orb_is_a_shopping_upgrade_only_with_an_owned_compatible_weapon():
    from tests.test_ahsource import market, sale

    sheet = {"class": "PRIEST", "spec": "Shadow", "race": "Gnome", "faction": "Alliance",
             "items": [{"slot": 16, "item_id": 10826}]}  # Staff of Lore
    def replay(bank):
        a = gearadvice.advise(gearrefdata.reference(), sheet, level=47, held={"bags": [], "bank": bank},
                              market=market({287016: sale(17999)}), every=True)
        return [u for u in a["upgrades_all"] if u["item_id"] == 287016]

    missing, = replay([])
    # The partner is the setup's own pick (score less effort): which one-hander it is follows the drop
    # data, not pinned (#547). Not owned, so the orb waits on it.
    mate = missing["acquisition"]["requires_item_id"]
    assert missing["gain"] > 0 and mate == missing["with"]["item_id"] and missing["with"]["kind"] == "get"
    assert gearrows.affordable_listing(missing)["gain_per_gold"] is None and gearrows.needs_partner(missing)
    # Even if the other half was seen for sale, a one-item purchase cannot realize both items' gain.
    both_listed = {**missing, "with": {**missing["with"], "sources": missing["sources"]}}
    assert gearrows.acquisition(both_listed, 47, 100000)["kind"] == "pair"
    held = next(u for u in replay([mate]) if (u.get("with") or {}).get("item_id") == mate)
    assert not gearrows.needs_partner(held)
    assert held["acquisition"] == {"kind": "ah", "immediate": True, "cost_copper": 17999}
    assert held["gain"] == missing["gain"]
