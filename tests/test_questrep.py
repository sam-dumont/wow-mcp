"""wowstats.questrep: the reputation a hand-in paid, from the Recorder's
turnin and rep records. The rows mirror the stored shapes (strings, as the
store returns them); characters and times are made up."""

from wowstats import questrep
from wowstats.mcp.store import parse_t

BARKSKIN, HYJAL, ACA = 2747, 2765, 2586  # independent reputations
BOOTY_BAY, EVERLOOK, POWDERFUSE = 21, 577, 2827  # Steamwheedle towns: a parent faction, never kept
KEPT = {BARKSKIN, HYJAL, ACA}
PINESPEAKER, MISTPAW = 256650, 256627
DEADWOOD, MEET_ELDERS, SCROLL, WRIT = 93826, 91697, 95385, 94223


def _t(r):
    return parse_t(r["_time"]).timestamp()


def turnin(char, at, quest, npc):
    return {"_time": f"2026-12-10T10:{at}Z", "char": char, "kind": "turnin", "quest_id": str(quest),
            "npc_id": str(npc)}


def rep(char, at, faction, gained):
    row = {"_time": f"2026-12-10T10:{at}Z", "char": char, "kind": "rep", "faction_id": str(faction)}
    return {**row, "rep_gained": str(gained)} if gained is not None else row


def links(rows, skip=frozenset()):
    return questrep.links(rows, KEPT, set(skip), _t)


def test_a_giver_and_its_quest_link_after_two_hand_ins():
    rows = [turnin("A-R", "00:00.0", DEADWOOD, PINESPEAKER), rep("A-R", "00:00.0", BARKSKIN, 325),
            turnin("B-R", "05:00.0", DEADWOOD, PINESPEAKER), rep("B-R", "05:00.1", BARKSKIN, 325)]
    assert links(rows) == {"quest": {DEADWOOD: [BARKSKIN, 2]}, "npc": {PINESPEAKER: [BARKSKIN, 2]}}
    assert links(rows[:2]) == {"quest": {}, "npc": {}}  # one hand-in isn't enough


def test_a_gain_just_before_the_hand_in_counts():
    rows = [rep("A-R", "00:59.9", BARKSKIN, 150), turnin("A-R", "01:00.0", MEET_ELDERS, MISTPAW),
            rep("B-R", "01:59.9", BARKSKIN, 150), turnin("B-R", "02:00.0", MEET_ELDERS, MISTPAW)]
    assert links(rows)["quest"] == {MEET_ELDERS: [BARKSKIN, 2]}


def test_town_gains_beside_a_hand_in_say_nothing():
    """Torn Mystical Scroll pays Steamwheedle towns (a parent faction): none is kept, so no link."""
    rows = [turnin(c, at, SCROLL, 260873) for c, at in (("A-R", "00:00.0"), ("B-R", "01:00.0"))]
    rows += [rep(c, at, f, 25) for c, at in (("A-R", "00:00.0"), ("B-R", "01:00.0"))
             for f in (BOOTY_BAY, EVERLOOK, POWDERFUSE)]
    assert links(rows) == {"quest": {}, "npc": {}}


def test_a_town_gain_beside_an_independent_one_leaves_the_independent_one():
    rows = []
    for c, at in (("A-R", "00:00.0"), ("B-R", "01:00.0")):
        rows += [turnin(c, at, DEADWOOD, PINESPEAKER), rep(c, at, BARKSKIN, 325), rep(c, at, BOOTY_BAY, 25)]
    assert links(rows)["quest"] == {DEADWOOD: [BARKSKIN, 2]}


def test_two_independent_gains_on_one_hand_in_say_nothing():
    rows = []
    for c, at in (("A-R", "00:00.0"), ("B-R", "01:00.0")):
        rows += [turnin(c, at, DEADWOOD, PINESPEAKER), rep(c, at, BARKSKIN, 325), rep(c, at, HYJAL, 100)]
    assert links(rows) == {"quest": {}, "npc": {}}


def test_a_gain_3_s_later_is_the_next_hand_ins():
    """Open Season at :00, Beads for Brerufa at :03 with Barkskin +150 at 2.9 s: the gain is the second's."""
    rows = []
    for c, m in (("A-R", "00"), ("B-R", "01")):
        rows += [turnin(c, f"{m}:00.0", 91696, 256978), turnin(c, f"{m}:02.95", 93925, 256979),
                 rep(c, f"{m}:02.9", BARKSKIN, 150)]
    got = links(rows)
    assert got["quest"] == {93925: [BARKSKIN, 2]} and 256978 not in got["npc"]


def test_gains_out_of_the_window_losses_and_unknown_gains_say_nothing():
    rows = []
    for c, m in (("A-R", "00"), ("B-R", "01")):
        rows += [turnin(c, f"{m}:00.0", DEADWOOD, PINESPEAKER), rep(c, f"{m}:02.0", BARKSKIN, 325),
                 rep(c, f"{m}:00.0", HYJAL, -50), rep(c, f"{m}:00.0", ACA, None)]
    assert links(rows) == {"quest": {}, "npc": {}}


def test_another_characters_gain_is_not_this_hand_ins():
    rows = [turnin("A-R", "00:00.0", DEADWOOD, PINESPEAKER), rep("B-R", "00:00.0", BARKSKIN, 325),
            turnin("A-R", "01:00.0", DEADWOOD, PINESPEAKER), rep("B-R", "01:00.0", BARKSKIN, 325)]
    assert links(rows) == {"quest": {}, "npc": {}}


def test_writs_are_left_out_by_quest():
    rows = []
    for c, at in (("A-R", "00:00.0"), ("B-R", "01:00.0")):
        rows += [turnin(c, at, WRIT, 642320), rep(c, at, ACA, 175)]
    assert links(rows, skip={WRIT}) == {"quest": {}, "npc": {}}
    assert links(rows)["npc"] == {642320: [ACA, 2]}


def test_two_factions_seen_for_one_npc_keep_none():
    rows = [turnin("A-R", "00:00.0", DEADWOOD, PINESPEAKER), rep("A-R", "00:00.0", BARKSKIN, 325),
            turnin("A-R", "01:00.0", 1, PINESPEAKER), rep("A-R", "01:00.0", HYJAL, 100),
            turnin("B-R", "02:00.0", DEADWOOD, PINESPEAKER), rep("B-R", "02:00.0", BARKSKIN, 325)]
    got = links(rows)
    assert got["quest"] == {DEADWOOD: [BARKSKIN, 2]} and got["npc"] == {}
