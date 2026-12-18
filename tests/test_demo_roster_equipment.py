"""Each demo character can acquire the gear shown on its saved armory sheets."""
import json
import sys
from pathlib import Path

import pytest

from wow_forever_coach import craftdata, forever
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import sources as gearsources
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.gear import weights as gearweights
from wow_forever_coach.plan import tripcost

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "fixtures"))
import demo3d  # noqa: E402
import generate  # noqa: E402
import roster  # noqa: E402
import roster_history  # noqa: E402


@pytest.mark.parametrize("c", roster.CHARACTERS, ids=lambda c: c.cls.lower())
def test_every_saved_outfit_is_wearable_and_its_sources_are_open(c):
    ref = gearrefdata.reference()
    index = roster.CHARACTERS.index(c) + 1
    start = roster_history.ZONES[c.cls][0][0]
    # The starter outfit only fills slots the first sheet leaves bare: a piece the demo's client
    # tables don't draw is left off it (generate.liveness), and the first sheet is checked whole below.
    assert {5, 7, 8, 16} <= {row["slot"] for row in roster.starter_gear(c)}
    side = tripcost.SIDE_BIT[c.faction]
    bits = side, tripcost.race_bit(c.race, c.faction), tripcost.CLASS_BIT[c.cls]
    rep, first, level = {}, True, start
    for session in roster_history.story(c, index):
        for event in session:
            if event.get("kind") == "level":
                level = int(event["level"])
            if event.get("kind") == "rep":
                rep[int(event["faction_id"])] = int(event["reaction"])
            if event["feed"] != "wow-gear":
                continue
            prof = {p["name"]: p["rank"] for p in json.loads(event["professions"])}
            who = gearsources.Who(c.cls, level, side, c.race_id, {}, set(), c.zone)
            items = json.loads(event["items"])
            if first:
                assert {5, 7, 8, 16} <= {it["slot"] for it in items}
                if start >= 20:
                    assert len(items) >= 8
                first = False
            for it in items:
                iid = it["item_id"]
                info = ref.item(iid)
                # For a level-free quest reward the planner approximates an advice level
                # from item level. The game enforces the quest and its actual equip gate.
                usable, why, _ = gearweights.usability(ref, info, c.cls, level, who)
                assert usable and (info["req"] or 1) <= level, (c.name, level, it, why)
                sources = ref.data["sources"].get(str(iid), [])
                if (c.race, c.cls) == ("Troll", "MAGE") and iid in roster.TROLL_MAGE_LOADOUT:
                    continue  # the four visible items in the client's Troll Mage starting loadout
                assert sources, (c.name, it)
                assert any(s.get("side") in (None, c.faction) for s in sources), (c.name, it)
                quests = [s["quest"] for s in sources if s["kind"] == "quest"]
                if len(quests) == len(sources):
                    assert any(tripcost.eligible(*forever.quest_gates(qid), *bits)
                               and ((forever.quest(qid) or {}).get("min_level") or 0) <= level
                               for qid in quests), (c.name, level, it)
                for s in sources:
                    if s["kind"] == "craft" and iid in craftdata.reference()["_bop"]:
                        assert prof.get(s["profession"], 0) >= s["skill"], (c.name, level, it, s)
                    if s["kind"] == "reputation":
                        assert rep.get(s["faction"], 0) >= geartables.STANDING_IDS[s["standing"]], (c.name, level, it)
    assert not first


def test_only_the_troll_mage_creation_loadout_is_a_source_for_starting_gear():
    from_client = [6140, 1395, 55, 35]  # CharacterLoadoutItem where CharacterLoadoutID = 2494
    assert list(roster.TROLL_MAGE_LOADOUT) == from_client
    row = {"feed": "wow-gear", "class": "MAGE", "race": "Troll", "items": [
        {"slot": slot, "item_id": iid} for slot, iid in zip([5, 7, 8, 16], from_client, strict=True)]}
    generate.in_forever([row])
    for cls, race in (("MAGE", "Human"), ("WARLOCK", "Troll")):
        with pytest.raises(ValueError, match="nothing live"):
            generate.in_forever([{**row, "class": cls, "race": race}])


def test_outfit_archive_covers_saved_and_reconstructed_gear():
    outfits = demo3d.roster_outfits()
    saved: dict[str, set[int]] = {}
    for r in generate.demo_roster("2026-01-31"):
        if r["feed"] == "wow-gear":
            saved.setdefault(r["char"], set()).update(it["item_id"] for it in json.loads(r["items"]))
    for cls in ("PRIEST", "MAGE", "ROGUE"):
        # The recorded acquisitions put items no saved sheet has into the replay between exact sheets:
        # each is worn in an outfit and on its own. Which items they are moves with Polestar's quest
        # rewards (on v0.4.5.2's data the priest's replay no longer wears 4113), so they are read, not pinned.
        profile, sheets = next((p, sheets) for p, sheets in outfits.items() if p.cls == cls)
        worn = {it["item_id"] for s in sheets if len(s) > 1 for it in s}
        alone = {s[0]["item_id"] for s in sheets if len(s) == 1}
        assert (worn & alone) - saved[profile.name], cls
    # Slot toggles can also isolate the very same weapon with another enchant.
    staff = {"slot": 16, "item_id": 35}
    ring = {"slot": 11, "item_id": 5001}
    enchanted = {**staff, "enchant_id": 256}
    sheets = demo3d.outfit_phases([[ring, staff], [ring, enchanted], [staff, ring]])
    assert len(sheets) == 5
    assert [staff] in sheets and [enchanted] in sheets


@pytest.fixture
def retired(monkeypatch):
    """Upstream retires items: ForeverDB keeps only Classic's labels for them (KB watch 2026-12-18 did this to
    Robust Helm, 15129, which the shaman wore), or drops the item (a later watch that day): already retired."""
    from wow_forever_coach import itemdata

    data = itemdata.sources_data()

    def retire(*ids):
        items = dict(data["items"])
        for iid in ids:
            if (got := items.get(str(iid))) is not None:
                items[str(iid)] = {**got, "sources": [{**s, "label": "k"} for s in got["sources"]]}
        monkeypatch.setattr(itemdata, "sources_data", lambda: {**data, "items": items})
        generate._today.cache_clear()
        generate.worn_live.cache_clear()

    yield retire
    generate.use_client_items(None)


def test_a_retired_item_is_worn_as_a_live_stand_in_of_the_same_kind(retired):
    shaman = next(c for c in roster.CHARACTERS if c.cls == "SHAMAN")
    retired(15129)
    # A client store that also draws Ringed Helm (the pinned one doesn't: see the next test).
    generate.use_client_items(generate.client_items() | {3392})
    head = next(it for it in roster.worn(shaman) if it["slot"] == 1)
    ref = gearrefdata.reference()
    was, now = ref.item(15129), ref.item(head["item_id"])
    assert head["item_id"] != 15129
    assert [now[k] for k in ("inv", "class", "subclass", "quality")] == [was[k] for k in
                                                                        ("inv", "class", "subclass", "quality")]
    assert was["req"] - generate.STAND_IN_BAND <= now["req"] <= was["req"]
    # The same choice every run, and the whole story still wears only live items.
    generate.worn_live.cache_clear()
    assert next(it for it in roster.worn(shaman) if it["slot"] == 1)["item_id"] == head["item_id"]
    generate.in_forever([e for s in roster_history.story(shaman, roster.CHARACTERS.index(shaman) + 1) for e in s])


def test_the_stand_in_is_one_the_demo_client_tables_draw(retired):
    """KB watch 2026-12-18: Robust Helm (15129) retired, the picker took Ringed Helm (3392), which ForeverDB
    has seen in Forever, and the demo's 3D answer refused it: not in Forever's item tables. One test of
    live (generate.liveness) now gives the picker and the checks the same answer."""
    from wow_forever_coach import itemdata

    shaman = next(c for c in roster.CHARACTERS if c.cls == "SHAMAN")
    retired(15129)
    seen = itemdata.sources_data()["items"]["3392"]["sources"]
    assert any(s["label"] in generate.LIVE_LABELS for s in seen) and 3392 not in generate.client_items()
    is_live = generate.liveness()
    assert not is_live(3392, shaman.name)
    # A test slice's character has no 3D store: what it wears isn't limited to the store's items.
    assert is_live(3392, "Tilly-Gearholt")
    assert 3392 not in {it["item_id"] for it in roster.worn(shaman)}
    with pytest.raises(ValueError, match="nothing live"):
        generate.in_forever([{"feed": "wow-gear", "char": shaman.name, "items": [{"slot": 1, "item_id": 3392}]}])
    # Where it doesn't show (a ring), the client tables don't matter.
    ring = next(int(i) for i, it in itemdata.game_items()["items"].items()
                if it["inv"] == 11 and int(i) not in generate.client_items() and any(
                    s.get("label") == "s" for s in (itemdata.sources_data()["items"].get(i) or {}).get("sources", [])))
    assert is_live(ring, shaman.name)


def test_a_retired_item_with_no_stand_in_leaves_its_slot_empty(retired, monkeypatch, capsys):
    shaman = next(c for c in roster.CHARACTERS if c.cls == "SHAMAN")
    monkeypatch.setattr(generate, "STAND_IN_BAND", -1)  # no equip level fits
    retired(15129)
    assert 1 not in {it["slot"] for it in roster.worn(shaman)}
    assert "Robust Helm (15129) is live nowhere in Forever and no stand-in fits" in capsys.readouterr().err
