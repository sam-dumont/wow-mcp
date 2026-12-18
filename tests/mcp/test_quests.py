"""The quests tool (wowstats.mcp.questtools) on the bundled quest places and
the fake stores (tests/mcp/fakes.py). The character's inputs for `near` and
`open` are a stand-in: the fakes record no position."""

import json

import pytest

from tests.mcp import fakes
from wowstats import forever
from wowstats import questplaces as QP
from wowstats.mcp import questtools, tools, wowhead
from wowstats.mcp.store import Store


@pytest.fixture(scope="module")
def ctx():
    f = fakes.FakeStores()
    yield tools.Ctx(store=Store(vl_url=f.url))
    f.close()


def _quest_with_kill_points() -> tuple[int, dict]:
    """A quest of either side with a guide-placed giver and a kill objective placed on a zone map."""
    for k, q in QP.data()["quests"].items():
        if q.get("s") == 0 and (forever.quest(k) or {}).get("name") and any(
                c[2] and c[2].get("p") for c in q["g"]) and any(
                o[0] == "kill" and len(o) > 3 and o[3] and o[3].get("p") for o in q["o"]):
            return int(k), q
    raise AssertionError("no quest with a placed giver and kill objective")


def test_a_quest_by_id_carries_its_places_and_links(ctx):
    qid, q = _quest_with_kill_points()
    out = wowhead.annotate(tools.call(ctx, "quests", {"quest": str(qid)}))  # as the server sends it
    (row,) = out["quests"]
    assert row["quest_id"] == qid and row["name"] == forever.quest(qid)["name"]
    assert row["wowhead"].endswith(f"/quest={qid}")
    giver = row["giver"][0]
    at = giver["at"][0]
    assert at["zone"] and 0 <= at["xy"][0][0] <= 100 and 0 <= at["xy"][0][1] <= 100
    kill = next(o for o in row["objectives"] if o["kind"] == "kill")
    assert kill["npc_id"] and kill["wowhead"].endswith(f"/npc={kill['npc_id']}")
    assert 1 <= sum(len(a["xy"]) for a in kill["at"]) <= 8
    assert "char" not in out  # reference data alone: no character read


def test_a_name_search_is_capped_and_pages(ctx):
    out = tools.call(ctx, "quests", {"quest": "the", "limit": 50})
    assert out["returned"] == 20 and out["total"] > 20 and out["next_offset"] == 20
    nxt = tools.call(ctx, "quests", {"quest": "the", "offset": 20})
    assert {r["quest_id"] for r in out["quests"]}.isdisjoint(r["quest_id"] for r in nxt["quests"])


def test_zone_and_level_range_filter(ctx):
    qid, _ = _quest_with_kill_points()
    zone = forever.quest_zone(qid)
    lvl = forever.quest(qid)["level"]
    out = tools.call(ctx, "quests", {"zone": zone, "from_level": lvl, "to_level": lvl})
    assert qid in [r["quest_id"] for r in out["quests"]] or out["total"] > 20
    assert all(r["level"] == lvl for r in out["quests"])


def test_no_filter_is_the_quest_log(ctx, monkeypatch):
    qid, q = _quest_with_kill_points()
    _stand_in(monkeypatch, qid, q, log=[qid])
    assert [r["quest_id"] for r in tools.call(ctx, "quests", {})["quests"]] == [qid]


def _stand_in(monkeypatch, qid: int, q: dict, *, log=(), done=()):
    """The character standing on the quest's giver, at the quest's level, of its side."""
    u, x, y = next(c[2]["p"][0] for c in q["g"] if c[2] and c[2].get("p"))
    inp = {"who": {"faction": "Horde"}, "level": (forever.quest(qid) or {}).get("level") or 10,
           "last_position": {"map_id": u, "x": x, "y": y}, "quests_done": list(done),
           "open_quests": [{"quest_id": i, "complete": False} for i in log]}
    monkeypatch.setattr(questtools, "_char_inputs", lambda ctx, args: inp)
    # The answer's footnotes build the character's prep (seconds): not this tool's work.
    monkeypatch.setattr(tools, "coverage_for", lambda ctx, char: None)
    monkeypatch.setattr(tools, "missing_for", lambda ctx, tool, args, out: None)
    return inp


def test_near_sorts_by_yards_and_leaves_done_quests_out(ctx, monkeypatch):
    qid, q = _quest_with_kill_points()
    _stand_in(monkeypatch, qid, q)
    out = tools.call(ctx, "quests", {"char": fakes.CHAR, "near": True})
    ds = [r["distance_yd"] for r in out["quests"]]
    assert ds == sorted(ds) and ds[0] == 0 and len(ds) == 20
    assert qid in [r["quest_id"] for r in out["quests"] if r["distance_yd"] == 0]
    assert all(r["side"] in ("both", "Horde") for r in out["quests"])
    assert out["from"]["ui_map"] and out["left_out"]
    _stand_in(monkeypatch, qid, q, done=[qid])
    again = tools.call(ctx, "quests", {"char": fakes.CHAR, "near": True})
    assert qid not in [r["quest_id"] for r in again["quests"]] and again["left_out"]["done"] >= 1


def test_open_lists_the_log(ctx, monkeypatch):
    qid, q = _quest_with_kill_points()
    _stand_in(monkeypatch, qid, q, log=[qid])
    out = tools.call(ctx, "quests", {"char": fakes.CHAR, "open": True})
    (row,) = out["quests"]
    assert row["quest_id"] == qid and row["in_log"] == "in the quest log" and row["done"] is False


def test_one_quest_is_small():
    """About 335 B a quest in the bundled file; the answer row with its links stays under 2 KB at the median."""
    quests = QP.data()["quests"]
    sizes = sorted(len(json.dumps(QP.row(int(k), q))) for k, q in list(quests.items())[:300])
    assert sizes[len(sizes) // 2] < 2000


def test_several_zones_in_one_call_zone_by_zone_and_pages(ctx):
    """#716: Westfall and Redridge in one call, the first zone's quests first, each zone counted, pages disjoint.
    A quest in both counts once, under the zone asked first."""
    one = tools.call(ctx, "quests", {"zone": "Westfall", "limit": 1})["total"]
    two = tools.call(ctx, "quests", {"zone": "Redridge", "limit": 1})["total"]
    out = tools.call(ctx, "quests", {"zones": ["Westfall", "Redridge"]})
    assert one and two and max(one, two) < out["total"] <= one + two
    assert out["by_zone"]["westfall"] == one and sum(out["by_zone"].values()) == out["total"]
    nxt = tools.call(ctx, "quests", {"zones": ["Westfall", "Redridge"], "offset": out["next_offset"]})
    assert {r["quest_id"] for r in out["quests"]}.isdisjoint(r["quest_id"] for r in nxt["quests"])
    last = tools.call(ctx, "quests", {"zones": ["Westfall", "Redridge"], "offset": out["total"] - 1})
    assert "Redridge" in (forever.quest_zone(last["quests"][0]["quest_id"]) or "") or any(
        "redridge" in n for n in QP.zone_names(last["quests"][0]["quest_id"]))


ROOT_OF_ALL_EVIL = 8481  # Timbermaw Hold's Grazle (npc 11555) in Felwood: a giver of an independent reputation


def test_a_reputation_giver_says_may_need_rep_without_a_character(ctx):
    (row,) = tools.call(ctx, "quests", {"quest": str(ROOT_OF_ALL_EVIL)})["quests"]
    assert row["may_need_rep"] == {"faction": "Timbermaw Hold",
                                   "why": "giver belongs to Timbermaw Hold; the requirement itself isn't in any "
                                          "source we have"}


@pytest.mark.parametrize(("standings", "hint"), [
    ([{"faction": "Timbermaw Hold", "standing": "Unfriendly"}], "Unfriendly"),
    ([{"faction": "Stormwind", "standing": "Friendly"}], "not met yet"),
    (None, "unknown: no reputation read for the character"),
    ([{"faction": "Timbermaw Hold", "standing": "Friendly"}], None),
])
def test_the_hint_carries_the_standing_and_goes_at_friendly(ctx, monkeypatch, standings, hint):
    q = QP.data()["quests"][str(ROOT_OF_ALL_EVIL)]
    _stand_in(monkeypatch, ROOT_OF_ALL_EVIL, q)
    monkeypatch.setattr(tools, "state_for", lambda ctx, char: {"reputations": {"standings": standings or []}})
    out = tools.call(ctx, "quests", {"char": fakes.CHAR, "quest": str(ROOT_OF_ALL_EVIL)})
    (row,) = out["quests"]
    assert (row.get("may_need_rep") or {}).get("standing_now") == hint
    assert ("may_need_rep:" in out["note"]) == (hint is not None)


def test_city_and_unplaced_givers_carry_no_hint():
    """A side's capital (Stormwind) is never hinted; Forever's Barkskin furbolgs in Mount Hyjal (Fennar Mossmane,
    Dala Fairmaw, Elder Mistpaw, Elder Pinespeaker) have no faction in forever-db, so no hint either."""
    rep = QP.data()["rep"]
    names = {(forever.faction(f) or {}).get("name") for f in rep.values()}
    assert "Timbermaw Hold" in names and "Cenarion Circle" in names
    assert not names & {"Stormwind", "Orgrimmar", "Darkspear Trolls", "Booty Bay", "Windshapers", "Stormpike Guard"}
    assert not {"256626", "256627", "256629", "256650"} & set(rep)


DEAL_DREAD = 93826  # Elder Mistpaw's (256627), a Barkskin Burrow quest forever-db gives no giver faction for


def test_an_observed_reputation_fills_the_gap_and_says_so(ctx, monkeypatch):
    monkeypatch.setattr(questtools, "_observed", lambda ctx: {"quest": {DEAL_DREAD: [2747, 3]}, "npc": {}})
    (row,) = tools.call(ctx, "quests", {"quest": str(DEAL_DREAD)})["quests"]
    assert row["may_need_rep"] == {
        "faction": "Barkskin Burrow", "source": "observed in game",
        "why": "observed in game: 3 hand-ins of this quest paid Barkskin Burrow; the requirement itself isn't in "
               "any source we have"}
    monkeypatch.setattr(questtools, "_observed", lambda ctx: {"quest": {}, "npc": {256627: [2747, 2]}})
    (row,) = tools.call(ctx, "quests", {"quest": str(DEAL_DREAD)})["quests"]
    assert row["may_need_rep"]["why"].startswith("observed in game: 2 hand-ins to this giver paid Barkskin Burrow")


def test_forever_db_comes_first_and_a_different_observation_is_said_beside_it(ctx, monkeypatch):
    monkeypatch.setattr(questtools, "_observed", lambda ctx: {"quest": {ROOT_OF_ALL_EVIL: [2765, 2]}, "npc": {}})
    (row,) = tools.call(ctx, "quests", {"quest": str(ROOT_OF_ALL_EVIL)})["quests"]
    hint = row["may_need_rep"]
    assert hint["faction"] == "Timbermaw Hold" and "source" not in hint
    assert hint["observed"]["faction"] == "Guardians of Hyjal" and hint["observed"]["source"] == "observed in game"
    monkeypatch.setattr(questtools, "_observed", lambda ctx: {"quest": {ROOT_OF_ALL_EVIL: [576, 2]}, "npc": {}})
    (row,) = tools.call(ctx, "quests", {"quest": str(ROOT_OF_ALL_EVIL)})["quests"]
    assert "observed" not in row["may_need_rep"]  # the same faction: forever-db's alone
