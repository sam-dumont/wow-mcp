"""The gear fit model (wow_forever_coach.gearfit): per-spec value, who an item is
built for, the labels, and how the ranking uses them (owner, 2026-11-20:
an upgrade is an upgrade, but say who it's built for)."""

import json
from pathlib import Path

import pytest

from tests.test_gear import sheet
from wow_forever_coach import gearfit, insights
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import bis as gearbis
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import sources as gearsources
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.gear import weights as gearweights

REFS = json.loads((Path(__file__).parent / "data" / "gearfit-refs.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ref():
    r = gearrefdata.reference()
    assert r.available, r.why
    return r


def w(ref, cls, key, level, mode="lvl"):
    return gearfit.spec_weights(ref, cls, key, mode, level)


def score(ref, stats, cls, key, level, inv=7):
    return gearweights.score_with({"inv": inv, "class": 4, "subclass": 1, "stats": stats}, w(ref, cls, key, level), False)


def label(ref, item_id, cls, key, level, how="picked", sources=None, mode="lvl"):
    info = ref.item(item_id)
    return gearfit.fit(ref, info, cls, key, how, level, w(ref, cls, key, level, mode), sources, mode=mode)


# --- the stats each spec can use ----------------------------------------------
#
# Who an item is built for reads ForeverDB.net's weights in the mode the
# character scores in (Leveling unless picked otherwise): the same at every
# level, never Polestar's (owner, 2026-11-24).


@pytest.mark.parametrize("cls,key,stat", [
    ("WARRIOR", "fury", "int"), ("MAGE", "frost", "heal"), ("ROGUE", "combat", "heal"),
    ("PRIEST", "shadow", "heal"), ("DRUID", "restoration", "ap"),
])
def test_a_stat_the_spec_cant_use_is_worth_nothing(ref, cls, key, stat):
    assert w(ref, cls, key, 30).get(stat, 0) == 0


@pytest.mark.parametrize("cls,key,stat", [
    ("PRIEST", "holy", "heal"), ("HUNTER", "marksmanship", "rap"), ("PALADIN", "retribution", "ap"),
    ("HUNTER", "beastmastery", "agi"), ("SHAMAN", "enhancement", "str"), ("DRUID", "feral", "agi"),
])
def test_a_stat_the_spec_uses_keeps_its_weight(ref, cls, key, stat):
    assert w(ref, cls, key, 45)[stat] == gearweights.weights_for(ref, cls, key, "lvl", 45)[0][stat] > 0


def test_healing_power_counts_for_healers_only(ref):
    healing = {"heal": 22}
    # Healing power is the reference stat for dungeon healing.
    assert score(ref, healing, "PRIEST", "holy", 45) == pytest.approx(22)
    for cls, key in (("PRIEST", "shadow"), ("MAGE", "frost"), ("WARLOCK", "affliction"), ("WARRIOR", "fury")):
        assert score(ref, healing, cls, key, 30) == 0, (cls, key)


def test_damage_and_healing_is_one_stat(ref):
    """"+14 damage and healing" is one line, at the spec's dmgheal weight."""
    both = {"sp": 14, "heal": 14}
    assert score(ref, both, "MAGE", "frost", 38) == pytest.approx(14)
    assert score(ref, both, "PRIEST", "holy", 38) == pytest.approx(14)
    assert score(ref, both, "PALADIN", "retribution", 38) == pytest.approx(14 * w(ref, "PALADIN", "retribution", 38)["dmgheal"])


def test_school_damage_counts_for_the_schools_a_spec_casts(ref):
    frost = {"spFrost": 19}
    assert score(ref, frost, "MAGE", "frost", 50) == pytest.approx(19)
    for cls, key in (("MAGE", "fire"), ("WARLOCK", "affliction"), ("PRIEST", "holy")):
        assert score(ref, frost, cls, key, 50) == 0, (cls, key)


def test_the_advice_uses_one_score_in_each_mode(ref):
    a = gearadvice.advise(ref, sheet(), level=32)
    # Our levelling table at 31-40 (data/level-weights.json), read rather than typed: it moves with the model.
    assert a["mode"]["key"] == "lvl" and a["weights"]["sta"] == gearweights.weights_for(ref, "PRIEST", "shadow", "lvl", 32)[0]["sta"]
    pve = gearadvice.advise(ref, sheet(), level=32, mode="pve")
    assert pve["mode"]["key"] == "lvl" and pve["weights"] == a["weights"]
    assert pve["gear_score"] == a["gear_score"]


# --- who it's built for --------------------------------------------------------


def test_healer_cloth_for_a_mage_is_against_the_class(ref):
    f = label(ref, 9407, "MAGE", "frost", 37)  # Stoneweaver Leggings: healing 20, damage 7
    assert f["for_you"] == "class" and f["built_for"] == "healers"
    assert gearfit.text(f) == ("Made for healers, not for a mage. "
                               "Healer item: in a group, let the healer roll first.")
    assert label(ref, 9407, "PRIEST", "holy", 37)["for_you"] == "yes"


@pytest.mark.parametrize("iid", [4385, 4393])
def test_the_engineering_goggles_keep_their_spec_fit(ref, iid):
    from wow_forever_coach.plan import kbloot

    f = label(ref, iid, "MAGE", "frost", 60)
    assert f["factor"] == gearfit.CLASS
    assert label(ref, iid, "PRIEST", "holy", 60)["for_you"] == "yes"
    assert kbloot.stat_fit(ref.item(iid), "PRIEST", "holy", 60) is True
    assert kbloot.stat_fit(ref.item(iid), "MAGE", "frost", 60) is False


def test_the_horde_war_staff_is_for_damage_casters_too(ref):
    """Premier High Warlord's War Staff: "+94 damage and healing" in game
    (Wowhead Forever, 2026-12-01), which the item data now reads; it was
    a healer's staff while only its Intellect and Stamina were known."""
    f = label(ref, 272603, "MAGE", "frost", 60)
    assert f["built_for"] == "damage casters and healers" and f["factor"] == 1.0


def test_healer_cloth_for_a_shadow_priest_is_fine_while_levelling(ref):
    """Owner, 2026-11-20: a shadow priest heals himself until Shadowform."""
    at30 = label(ref, 9407, "PRIEST", "shadow", 30)
    assert at30["for_you"] == "spec"
    assert gearfit.text(at30) == ("Not made for your spec. Fine while levelling. "
                                  "In a group, don't roll Need if someone it's made for is there.")
    at50 = label(ref, 9407, "PRIEST", "shadow", 50)
    assert at50["for_you"] == "spec" and at50["label"] == "Not made for your spec: maybe not the best for you"
    # A warrior: against the class.
    war = label(ref, 9407, "WARRIOR", "fury", 37)
    assert war["for_you"] == "class" and war["factor"] < at30["factor"]


def test_equal_power_cloth_is_a_caster_piece(ref):
    for cls, key in (("MAGE", "frost"), ("PRIEST", "shadow"), ("WARLOCK", "destruction"), ("PRIEST", "holy")):
        assert label(ref, 10009, cls, key, 38)["for_you"] == "yes", (cls, key)  # Red Mageweave Pants


def test_school_damage_gloves_belong_to_that_school(ref):
    f = label(ref, 254097, "WARLOCK", "affliction", 50)  # Frothing Gloves: Frost damage
    assert f["for_you"] == "class" and f["built_for"] == "mages"
    assert "About half its stats do little for an Affliction warlock" in f["notes"]
    pve = label(ref, 254097, "WARLOCK", "affliction", 50, mode="pve")
    assert pve == f
    assert label(ref, 254097, "MAGE", "fire", 50)["for_you"] == "yes"


def test_lower_armour_is_said_and_the_wearers_roll_first(ref):
    f = label(ref, 15064, "HUNTER", "marksmanship", 50)  # Warbear Harness: leather Agility
    assert f["armor"] == {"item": "leather", "best": "mail"}
    assert "Leather: you can wear mail" in f["notes"]
    # Its Strength and Agility are the leather wearers' who use them: feral druids and rogues.
    assert f["tip"] == "In a group, Feral druids and rogues usually get first pick"
    rogue = label(ref, 15064, "ROGUE", "subtlety", 50)
    assert rogue["for_you"] == "yes" and rogue["tip"] is None and rogue["armor"] is None


def test_agility_mail_goes_to_hunters_before_a_warrior(ref):
    f = label(ref, 15076, "WARRIOR", "fury", 48)  # Heavy Scorpid Vest
    assert f["tip"] == "In a group, Enhancement shamans and hunters usually get first pick"
    assert "Mail: you can wear plate" in f["notes"]


def test_wasted_stats_on_a_fury_warrior(ref):
    f = label(ref, 250601, "WARRIOR", "fury", 56)  # Breastplate of Salvation
    assert f["for_you"] == "class" and f["label"] == "Made for Holy paladins, not for a warrior"
    assert "About half its stats do nothing for a Fury warrior" in f["notes"]
    assert "gear-fit:no-mana" in f["kb"] and "gear-fit:class-no-heals" in f["kb"]
    # The same plate for a Retribution paladin: his class's, not his spec's.
    assert label(ref, 250601, "PALADIN", "retribution", 56)["for_you"] == "spec"


def test_an_arms_warrior_wears_a_rogues_agility_piece(ref):
    """Role first: a melee Agility item is built for a warrior too, and the
    tip says who usually rolls first."""
    f = label(ref, 15064, "WARRIOR", "arms", 50)
    assert f["for_you"] == "yes" and f["tip"] == "In a group, Feral druids and rogues usually get first pick"


def test_stamina_alone_fits_anyone(ref):
    info = {"inv": 2, "class": 4, "subclass": 0, "stats": {"sta": 10}}
    f = gearfit.fit(ref, info, "MAGE", "frost", "picked", 30, w(ref, "MAGE", "frost", 30))
    assert f["for_you"] == "any" and f["label"] == "Fits any spec" and f["tip"] is None


def test_every_trap_is_flagged(ref):
    for t in REFS["traps"]:
        f = label(ref, t["item_id"], t["class"], t["spec"], t["level"])
        assert f["for_you"] in ("spec", "class") or f["wasted_pct"] >= 50 or (f["armor"] and f["tip"]), (t, f)


# --- degraded: no spec known ---------------------------------------------------


def test_role_unknown_asks_for_it(ref):
    f = label(ref, 9407, "PRIEST", "shadow", 37, how="default")
    assert f["for_you"] == "unknown" and f["label"] == "Role unknown: pick your role in settings"
    assert f["factor"] == 1.0
    # A mage's specs are all damage casters: the class says the role.
    assert label(ref, 9407, "MAGE", "frost", 37, how="default")["for_you"] == "class"
    a = gearadvice.advise(ref, sheet(spec=None), level=32)
    assert a["spec"]["source"] == "default" and a["spec"]["role"] is None
    assert {u["fit"]["for_you"] for u in a["upgrades"]} <= {"unknown", "any"}


# --- the ranking ---------------------------------------------------------------


def test_personal_quest_reward_has_no_group_loot_priority(ref):
    f = label(ref, 744, "MAGE", "frost", 45, sources=[{"kind": "quest"}])  # Thunderbrew's Boot Flask
    assert f["for_you"] == "yes" and ["MAGE", "frost"] in f["built_for_specs"]
    assert f["tip"] is None and "gear-fit:group-loot" not in f["kb"]


def test_group_drops_for_someone_else_come_after(ref):
    drop = label(ref, 9407, "MAGE", "frost", 37, sources=[{"kind": "drop", "dungeon": True}])
    quest = label(ref, 9407, "MAGE", "frost", 37, sources=[{"kind": "quest"}])
    assert drop["factor"] == pytest.approx(gearfit.CLASS * gearfit.GROUP, abs=1e-3) and quest["factor"] == gearfit.CLASS
    shadow = label(ref, 9407, "PRIEST", "shadow", 30, sources=[{"kind": "quest"}])
    assert shadow["factor"] == gearfit.OTHER
    mine = label(ref, 9407, "PRIEST", "holy", 37, sources=[{"kind": "drop", "dungeon": True}])
    assert mine["factor"] == 1.0


def test_close_options_rank_the_on_spec_one_first(ref):
    """A head piece built for healers ranks at 90% of its gain for a shadow
    priest and names the one built for him as the alternative, with where
    it comes from; a holy priest gets it at full value."""
    # Both finished circlets are in the bags, so acquisition effort is equal.
    shadow_id, pristine_id = 253981, 253975
    held = {"bags": [shadow_id, pristine_id], "bank": []}
    a = gearadvice.advise(ref, sheet(), level=32, held=held)
    shadow, healer = [u for u in a["upgrades"] if u["item_id"] in held["bags"]]
    assert (shadow["item_id"], healer["item_id"]) == (shadow_id, pristine_id)
    assert shadow["fit"]["for_you"] == "yes" and shadow["value"] == shadow["gain"]
    assert healer["fit"]["for_you"] == "spec" and healer["value"] == pytest.approx(0.9 * healer["gain"], abs=0.01)
    alt = healer["fit"]["alternative"]
    assert alt["item_id"] != pristine_id and alt["sources"]
    assert ref.item(alt["item_id"])["inv"] == ref.item(shadow_id)["inv"]
    holy = gearadvice.advise(ref, sheet(), level=32, spec="holy", held=held)
    hu = next(u for u in holy["upgrades"] if u["item_id"] == pristine_id)
    assert hu["fit"]["for_you"] == "yes" and hu["value"] == hu["gain"]


def test_same_gain_different_fit_different_order():
    ups = [{"name": "healer piece", "item_id": 1, "slot": 1, "slot_name": "Head", "gain": 20.0, "now": True,
            "vs_unknown": False, "fit": {"for_you": "spec", "factor": gearfit.OTHER * gearfit.GROUP}},
           {"name": "my piece", "item_id": 2, "slot": 1, "slot_name": "Head", "gain": 20.0, "now": True,
            "vs_unknown": False, "fit": {"for_you": "yes", "factor": 1.0, "label": "Built for your spec"}}]
    for u in ups:
        u["value"] = u["gain"] * u["fit"]["factor"]
    ups.sort(key=lambda u: (not u["now"], u["vs_unknown"], -u["value"], u["item_id"]))
    assert [u["name"] for u in ups] == ["my piece", "healer piece"]
    gearbis.alternatives(ups)
    assert ups[1]["fit"]["alternative"]["name"] == "my piece"


def test_the_suggested_dungeon_follows_the_spec(ref):
    """At 36 the same gear ranks the dungeons on each spec's own upgrades: the same drop is worth a different
    amount to Shadow and to Holy, and each list leads with the dungeon its spec gains most from per clear.
    Which dungeon that is moves with ForeverDB.net's drop rates (2026-12-05, sam-dumont/wow-mcp#533: Arcanist Doan's looted kills
    went from 15 to 19 and Razorfen Kraul passed the Library for Shadow), so it is read from the advice here."""
    def advice(spec):
        # Leave the cloak free so the healer's cloak drops can be compared.
        s = sheet()
        s["items"] = [i for i in s["items"] if i["slot"] != 15]
        a = gearadvice.advise(ref, s, level=36, spec=spec, every=True, mode="pve")
        reach = [(u, {}) for u in a["upgrades_all"] if u["now"]]
        return reach, insights.dungeon_claims(36, reach)

    def per_clear(reach, zone):
        # The sources the suggestion counts (insights.dungeon_claims): a dungeon's drops easy enough to farm
        # (gearsources.action_source), not a 7% Raincaller Cap or a 4% Sage's Sash (2026-12-07, sam-dumont/wow-mcp#594: those put Razorfen
        # Kraul over the Library in this sum only, never in the suggestion's).
        return insights._per_clear([(u, src.get("chance_pct")) for u, _ in reach for src in u.get("sources") or []
                                    if src.get("kind") == "drop" and src.get("zone") == zone and src.get("dungeon")
                                    and gearsources.action_source([src], 36)])

    values = {}
    for spec in ("shadow", "holy"):
        reach, claims = advice(spec)
        titles = [c["title"] for c in claims]
        assert len(titles) == 2, (spec, titles)
        if not any(c.get("text", "").count("from level") for c in claims):
            assert per_clear(reach, titles[0]) >= per_clear(reach, titles[1]), (spec, titles)
        values[spec] = {u["item_id"]: u["value"] for u, _ in reach}
    both = set(values["shadow"]) & set(values["holy"])
    assert both and any(values["shadow"][i] != values["holy"][i] for i in both)


def test_a_dungeon_of_someone_elses_drops_ranks_below_one_of_mine():
    def up(name, zone, factor):
        return ({"name": name, "item_id": hash(name) % 1000, "slot": 1, "gain": 20.0, "value": 20.0 * factor,
                 "sources": [{"kind": "drop", "dungeon": True, "zone": zone, "levels": [20, 30], "chance_pct": 20}]},
                {})
    reach = [up("healer robe", "Healer Hall", gearfit.OTHER * gearfit.GROUP), up("my robe", "My Hall", 1.0)]
    assert [c["title"] for c in insights.dungeon_claims(25, reach)] == ["My Hall", "Healer Hall"]


def test_fit_reuses_copied_items_and_honours_class_restrictions(ref):
    it = ref.item(10009)
    original = gearfit.built_for(ref, it, 38)
    assert gearfit.built_for(ref, dict(it), 38) is original
    mage = gearfit.built_for(ref, {**it, "allow": 128}, 38)
    assert mage and {row["cls"] for row in mage} == {"MAGE"}
    cache = gearfit._cache(ref)["built_for"]
    assert cache.cache_info().maxsize == 8192


# --- built for: the role-defining stats decide (owner, 2026-12-15) -------------------


def _rows(ref, stats, subclass=1, level=46):
    info = {"inv": 1, "class": 4, "subclass": subclass, "ilvl": level, "req": level - 5, "stats": stats}
    return gearfit.built_for(ref, info, level, armour=False)


def _credit(ref, r, part, level=46):
    w = gearfit.spec_weights(ref, r["cls"], r["key"], geartables.DEFAULT_MODE, level)
    return gearfit.credit(w, part)


def test_a_school_is_built_for_the_specs_that_cast_it(ref):
    rows = _rows(ref, {"spShadow": 20, "int": 21})
    assert ("PRIEST", "shadow") in {(r["cls"], r["key"]) for r in rows}
    assert all(r["role"] == "caster" and _credit(ref, r, "spShadow") >= gearfit.NEAR for r in rows)


def test_healing_is_built_for_healers(ref):
    rows = _rows(ref, {"heal": 30, "sp": 10, "int": 10, "spi": 10})
    assert rows and {r["role"] for r in rows} == {"healer"}


def test_strength_and_agility_are_built_for_the_fighters_that_use_them(ref):
    rows = _rows(ref, {"str": 10, "agi": 10}, subclass=2)  # leather
    assert rows and all(r["role"] in ("melee", "ranged", "tank") for r in rows)
    assert all(max(_credit(ref, r, "str"), _credit(ref, r, "agi")) >= gearfit.LITTLE for r in rows)


def test_defense_is_built_for_tanks(ref):
    rows = _rows(ref, {"defense": 10, "sta": 10, "str": 5}, subclass=4, level=50)  # plate
    assert rows and all(r["role"] in ("tank", "melee") for r in rows) and any(r["role"] == "tank" for r in rows)


def test_shared_stats_alone_fall_back_to_the_shares(ref):
    """Intellect and Spirit decide nothing on their own: the specs that get the most out of the item."""
    rows = _rows(ref, {"int": 10, "spi": 10})
    assert gearfit.role_defining(gearfit.parts({"int": 10, "spi": 10})) == []
    top = max(r["share"] for r in rows)
    assert rows and all(r["share"] >= top * gearfit.NEAR for r in rows)


@pytest.mark.parametrize("level", [35, 54, 58])
def test_a_cloth_piece_of_shared_stats_is_built_for_cloth_wearers(ref, level):
    """Dreadmist Wraps (Forever's 16705: Intellect, Spirit, hit, Stamina) has no stat that says whose it is, and
    the shares across every class that can wear cloth read it as a Protection and Retribution paladin's (their
    levelling weights value Spirit and hit). The armour type decides it: among the classes that wear cloth as
    their best, the shares pick, and a Shadow priest wearing it reads it as built for its spec."""
    info = ref.item(16705)
    assert gearfit.role_defining(gearfit.parts(info["stats"])) == []
    rows = gearfit.built_for(ref, info, level, armour=False)
    best = (ref.gear.get("PROFICIENCY") or {})
    assert rows and all(gearfit.best_armor(best.get(r["cls"]), level) == 1 for r in rows)
    assert "PALADIN" not in {r["cls"] for r in rows}
    if level == 58:
        f = label(ref, 16705, "PRIEST", "shadow", level)
        assert f["for_you"] == "yes" and "paladin" not in (f["built_for"] or "")
