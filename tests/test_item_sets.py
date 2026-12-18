"""Set bonuses from the client's own tables (tools/game_items/sets.py,
data/item-sets.json, sam-dumont/wow-mcp#677): ItemSet, ItemSetSpell and SpellEffect with the
hotfix cache's rows over them, ForeverDB only for an item the client has no
row for."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from wow_forever_coach import itemdata
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.gear import weapons as gearweapons
from wow_forever_coach.gear import weights as gearweights
from wow_forever_coach.gear import worn as gearworn

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("game_items_sets", ROOT / "tools" / "game_items" / "sets.py")
sets = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sets)


@pytest.fixture(scope="module")
def ref():
    r = gearrefdata.reference()
    assert r.available, r.why
    return r


def test_committed_file_passes_its_check():
    assert sets.problems(json.loads((ROOT / "data" / "item-sets.json").read_text(encoding="utf-8"))) == []


def aura(a: int, misc: int, v: float, effect: str = "6") -> dict:
    return {"Effect": effect, "EffectAura": str(a), "EffectMiscValue_0": str(misc), "EffectBasePointsF": str(v)}


def test_bonus_reads_percents_as_ratings_and_leaves_out_what_the_addon_does():
    # Deathbone's 5 pieces before and after Forever's hotfix: 2% either way, 20 expertise rating.
    assert sets.bonus([aura(593, 2, -2), aura(593, 4, -2)]) == ({"expertise": 20}, [])
    assert sets.bonus([aura(240, 0, 2)]) == ({"expertise": 20}, [])
    # Glory's 2 pieces: one 1% on attack and casting speed.
    assert sets.bonus([aura(342, 0, 1), aura(65, 0, 1)]) == ({"haste": 10}, [])
    # Crit with spells and attacks is one 2%.
    assert sets.bonus([aura(52, 0, 2), aura(57, 126, 2)]) == ({"critRating": 28}, [])
    st, left = sets.bonus([aura(102, 64, 36)])
    assert st == {} and left == ["attack power against Humanoids (as the Forever Leveling BiS addon)"]


@pytest.mark.parametrize("iid, share", [
    ("14624", {"defense": 0.6, "expertise": 4.0}),  # Deathbone Chestplate: +3 defense, the hotfix's 2% expertise
    # Shoulders of Glory: ForeverDB had no Glory set; 1.60.1.71346's hotfix cache adds a 4-piece +24 attack power.
    ("273946", {"haste": 1.6667, "ap": 4.0}),
])
def test_the_pieces_of_issue_677_carry_the_clients_share(ref, iid, share):
    assert ref.data["items"][iid]["set"] == share


def test_the_share_is_scored_with_the_weights(ref):
    w, _ = gearweights.weights_for(ref, "WARRIOR", "arms", "lvl", 60)
    info = ref.item(273946)
    assert w.get("haste") and w.get("ap")
    gain = gearweights.score_with(info, w) - gearweights.score_with({**info, "set": None}, w)
    assert gain == pytest.approx(w["haste"] * 1.6667 + w["ap"] * 4.0)


def test_foreverdb_fills_only_items_the_client_has_no_row_for(ref):
    game = itemdata.game_items()["items"]
    client = gearrefdata.item_sets()["items"]
    fdb = ref.weights["sets"]
    for iid, e in ref.data["items"].items():
        if iid in client:
            assert e.get("set") == client[iid]
        elif e.get("set"):
            assert game[iid].get("from") == "era" and e["set"] == gearrefdata.fdb_share(fdb[iid])
    # Defiler's Lamellar Girdle: in ForeverDB's sets, in none in the client.
    assert "20177" in fdb and not ref.data["items"]["20177"].get("set")


def test_dreadmist_third_piece_gained_kept_and_lost(ref):
    from wow_forever_coach.mcp.tools import _gear_item

    w = {"dmgheal": 1.0}
    belt, bracers, wraps, dreamweave = 16702, 16703, 16705, 10019

    def wearing(*items):
        return gearworn.worn_from(ref, [{"slot": geartables.SLOTS_OF[ref.item(i)["inv"]][0], "item_id": i} for i in items], w)

    two = wearing(belt, bracers, dreamweave)
    three = wearing(belt, bracers, wraps)
    before = gearworn.compare(ref.item(wraps), wraps, two, w, False)
    after = gearworn.compare(ref.item(dreamweave), dreamweave, three, w, False)
    assert before["delta"] == after["delta"] == 0  # Dreamweave's own +18, Wraps' third-piece +18
    gain, = before["set_changes"]
    loss, = after["set_changes"]
    assert (gain["set"], gain["from_pieces"], gain["to_pieces"], gain["stats"]) == (
        "Dreadmist Raiment", 2, 3, {"dmgheal": 18})
    assert gain["change"] == "gained" and loss["change"] == "lost"
    assert _gear_item({"item_id": wraps, **before})["set_changes"] == [gain]
    for slot in (6, 9, 10):
        lost, = three.changes((slot,))["set_changes"]
        assert (lost["change"], lost["stats"]) == ("lost", {"dmgheal": 18})
    assert three.sets.value(tuple(three.ids), *three.ids.values()) == 18
    assert not gearworn.compare(ref.item(wraps), wraps, three, w, False).get("set_changes")
    assert not gearworn.compare(ref.item(wraps), wraps, wearing(belt), w, False)["new"]
    # Two distinct rings can complete a set; moving the same piece to the other slot cannot.
    rings = wearing(19893)
    assert not rings.bonus((12,), 19893)
    assert rings.changes((12,), 19905)["set_changes"][0]["to_pieces"] == 2


def test_weapon_set_pair_compares_the_whole_setup(ref):
    w = {"ap": 1.0}
    cands = [{"id": i, "info": ref.item(i), "at": 1} for i in (12939, 12940)]
    worn = gearworn.worn_from(ref, [], w)
    setups = gearweapons.WeaponSetups(cands, worn, w, True, 60)
    best = setups.best_setup(60, raw=True)
    stats = next(b["stats"] for b in gearrefdata.item_sets()["sets"]["41"]["bonuses"] if b.get("stats"))
    assert best["total"] == sum(p["score"] for p in (best["main"], best["off"])) + stats["ap"]
    equipped = gearworn.worn_from(ref, [{"slot": 16, "item_id": 12940}, {"slot": 17, "item_id": 12939}], w)
    assert equipped.hands() == best["total"]
    assert equipped.changes((16, 17), 1317)["set_changes"][0]["change"] == "lost"



def test_upcoming_wraps_in_the_shadow_priests_advice(ref):
    from wow_forever_coach.mcp.tools import _gear_item

    sheet = {"class": "PRIEST", "spec": "Shadow", "race": "Gnome", "faction": "Alliance",
             "items": [{"slot": 6, "item_id": 16702}, {"slot": 9, "item_id": 16703}, {"slot": 10, "item_id": 10019}]}
    advice = gearadvice.advise(ref, sheet, level=53, every=True, held={"bags": {16705: 1}})
    group, = advice["equipped_sets"]
    assert group["equipped_count"] == 2
    assert {b["pieces"] for b in group["bonuses"] if b["active"]} == {2}
    wraps = _gear_item(next(u for u in advice["upgrades_all"] if u["item_id"] == 16705))
    assert wraps["level"] == 54 and wraps["gain_points"] > 0
    assert wraps["set_changes"][0]["stats"] == {"dmgheal": 18}
