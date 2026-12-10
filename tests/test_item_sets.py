"""Set bonuses from the client's own tables (tools/game_items/sets.py,
data/item-sets.json, #677): ItemSet, ItemSetSpell and SpellEffect with the
hotfix cache's rows over them, ForeverDB only for an item the client has no
row for."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from wowstats import gear

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("game_items_sets", ROOT / "tools" / "game_items" / "sets.py")
sets = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sets)


@pytest.fixture(scope="module")
def ref():
    r = gear.reference()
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
    w, _ = gear.weights_for(ref, "WARRIOR", "arms", "lvl", 60)
    info = ref.item(273946)
    assert w.get("haste") and w.get("ap")
    gain = gear.score_with(info, w) - gear.score_with({**info, "set": None}, w)
    assert gain == pytest.approx(w["haste"] * 1.6667 + w["ap"] * 4.0)


def test_foreverdb_fills_only_items_the_client_has_no_row_for(ref):
    game = gear.game_items()["items"]
    client = gear.item_sets()["items"]
    fdb = ref.weights["sets"]
    for iid, e in ref.data["items"].items():
        if iid in client:
            assert e.get("set") == client[iid]
        elif e.get("set"):
            assert game[iid].get("from") == "era" and e["set"] == gear.fdb_share(fdb[iid])
    # Defiler's Lamellar Girdle: in ForeverDB's sets, in none in the client.
    assert "20177" in fdb and not ref.data["items"]["20177"].get("set")
