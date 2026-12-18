"""The player's own ForeverDB records (owner, 2026-11-28): kills and drops
from the addon's outbox (ForeverDB_DB.obs, Observations.lua) and the spots of
a quest's objectives (ForeverDB_DB.quests[..].gs and .obs).

Everything here is made up: game ids only, no names, realm, guild or GUID.
The outbox id is a made-up 12 character token.
"""

import contextlib
import io
import json
from pathlib import Path

import pytest

from wow_forever_coach import forever, ingest, ownobs, rates
from wow_forever_coach.plan import dungeonview as V

NPC, ITEM, OTHER = 3000, 4000, 4001


def lua(outbox: dict[int, str], quests: dict | None = None, oid: str = "AbCdEf012345") -> str:
    out = "".join(f'[{s}] = "{b}",\n' for s, b in outbox.items())
    qs = ""
    for qid, e in (quests or {}).items():
        spots = ""
        for key in ("gs", "obs"):
            spots += f'["{key}"] = {{' + "".join(
                f'{{["i"] = {i}, ["m"] = {m}, ["x"] = {x}, ["y"] = {y}}},' for i, m, x, y in e.get(key, [])) + "},\n"
        qs += f'[{qid}] = {{["id"] = {qid}, {spots}}},\n'
    return (f'ForeverDB_DB = {{\n["obs"] = {{["cap"] = 400, ["id"] = "{oid}", ["seq"] = {max(outbox, default=0)}, '
            f'["v"] = 1, ["out"] = {{\n{out}}}}},\n["quests"] = {{\n{qs}}},\n}}\n')


def account(tmp_path, outbox, quests=None):
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True, exist_ok=True)
    (acct / "SavedVariables" / "ForeverDB.lua").write_text(lua(outbox, quests), encoding="utf-8")
    return acct


def run(shipper, acct, state) -> list[dict]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_foreverdb_own(acct, {}, state, shipper.Out(dry=True))
    return [json.loads(x) for x in buf.getvalue().splitlines()]


def test_decode_reads_k_k_and_d_and_nothing_else(shipper):
    kills, looted, drops = shipper.decode_obs(
        f"K:{NPC}:2^k:{NPC}:3^d:{NPC}:{ITEM}:1^K:{NPC}:1^d:{NPC}:{ITEM}:2"
        "^x:739:900:12^M:3000:enUS:Name^I:4000:0:1:C3000.1^Q:739:C:1:1418:496:662:0:0:0:0:0:30^K:abc:1^d:1:2^k:5:0")
    assert kills == {NPC: 3} and looted == {NPC: 3} and drops == {(NPC, ITEM): 3}


def test_events_sum_the_new_batches_and_say_what_they_cover(shipper, tmp_path):
    acct = account(tmp_path, {1: f"K:{NPC}:2^d:{NPC}:{ITEM}:1", 2: f"k:{NPC}:2^K:{NPC}:1", 3: f"d:{NPC}:{OTHER}:1"})
    [ev] = run(shipper, acct, {})
    assert ev["feed"] == "wow-foreverdb" and ev["kind"] == "obs" and "char" not in ev
    assert ev["obs_from"] == 1 and ev["obs_to"] == 3
    assert ev["obs_kills"] == [[NPC, 3]] and ev["obs_looted"] == [[NPC, 2]]
    assert ev["obs_drops"] == [[NPC, ITEM, 1], [NPC, OTHER, 1]]
    assert set(ev) <= shipper.EVENT_BASE | shipper.FDB_KEYS
    assert "AbCdEf012345" not in json.dumps(ev)  # the outbox id never leaves, only a hash of it
    assert ingest.screen(ev)["kind"] == "obs"


def test_a_batch_goes_once_across_overlapping_syncs(shipper, tmp_path):
    state: dict = {}
    first = account(tmp_path, {1: f"K:{NPC}:2", 2: f"d:{NPC}:{ITEM}:1"})
    assert len(run(shipper, first, state)) == 1
    assert run(shipper, first, state) == []  # nothing new
    # The outbox as the next save holds it: batch 2 again (the addon keeps it
    # until the uploader acks), batch 3 new, batch 1 rolled out.
    second = account(tmp_path, {2: f"d:{NPC}:{ITEM}:1", 3: f"K:{NPC}:4"})
    [ev] = run(shipper, second, state)
    assert (ev["obs_from"], ev["obs_to"]) == (3, 3) and ev["obs_kills"] == [[NPC, 4]] and "obs_drops" not in ev
    assert state["foreverdb_obs"] == {"AbCdEf012345": 3}


def test_a_big_outbox_goes_in_bounded_events(shipper, tmp_path, monkeypatch):
    monkeypatch.setattr(shipper, "OBS_CHUNK", 3)
    acct = account(tmp_path, {1: "^".join(f"K:{n}:1" for n in range(1, 8))})
    sent = run(shipper, acct, {})
    assert len(sent) == 3 and len({e["source_id"] for e in sent}) == 3
    assert sum(len(e["obs_kills"]) for e in sent) == 7
    assert all(len(json.dumps(e)) < shipper.POST_MAX_BYTES for e in sent)


def test_quest_spots_go_when_they_change(shipper, tmp_path):
    state: dict = {}
    quests = {739: {"gs": [(1, 1418, 49.6, 66.2), (0, 1418, 40.0, 40.0)], "obs": [(2, 1418, 50.1, 60.0)]}}
    acct = account(tmp_path, {}, quests)
    [ev] = run(shipper, acct, state)
    assert ev["kind"] == "quest_pos" and ev["quest_id"] == 739
    assert ev["spots"] == [["g", 1, 1418, 49.6, 66.2], ["g", 0, 1418, 40.0, 40.0], ["o", 2, 1418, 50.1, 60.0]]
    assert set(ev) <= shipper.EVENT_BASE | shipper.FDB_KEYS
    assert run(shipper, acct, state) == []
    quests[739]["gs"].append((1, 1418, 51.0, 67.0))
    [again] = run(shipper, account(tmp_path, {}, quests), state)
    assert again["source_id"] != ev["source_id"] and len(again["spots"]) == 4


def test_a_quest_with_no_usable_spot_sends_nothing(shipper, tmp_path):
    quests = {5: {"gs": [(1, 1418, 149.0, 66.2)]}, 6: {}}
    assert run(shipper, account(tmp_path, {}, quests), {}) == []


def test_no_file_no_event(shipper, tmp_path):
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True)
    assert run(shipper, acct, {}) == []


# ---- the server's side

def obs_event(sid, kills=(), looted=(), drops=()):
    # As the store hands them back: nested values are one JSON string each.
    return {"_time": "2026-11-28T10:00:00Z", "source_id": sid, "obs_kills": json.dumps(list(kills)),
            "obs_looted": json.dumps(list(looted)), "obs_drops": json.dumps(list(drops))}


def test_totals_add_up_across_syncs_and_count_a_replay_once():
    rows = [obs_event("a", kills=[[NPC, 3]], drops=[[NPC, ITEM, 1]]),
            obs_event("a", kills=[[NPC, 3]], drops=[[NPC, ITEM, 1]]),  # the same event read twice
            obs_event("b", kills=[[NPC, 2]], looted=[[NPC, 1]], drops=[[NPC, ITEM, 1]]),
            {"source_id": "c", "obs_kills": "not json"}]
    got = ownobs.totals(rows)
    assert got == {"kills": {NPC: 5}, "looted": {NPC: 1}, "drops": {(NPC, ITEM): 2}}


def test_a_rate_is_drops_over_kills_and_thin_under_five():
    four = ownobs.rates(ownobs.totals([obs_event("a", kills=[[NPC, 4]], drops=[[NPC, ITEM, 1]])]))
    five = ownobs.rates(ownobs.totals([obs_event("a", kills=[[NPC, 5]], drops=[[NPC, ITEM, 1]])]))
    # Under five kills the rate is unknown; the kills and drops stay to be said.
    assert four[NPC, ITEM] == {"pct": None, "kills": 4, "drops": 1}
    assert five[NPC, ITEM]["pct"] == 20.0
    # Looted corpses stand in where no solo kill was counted (a dungeon boss),
    # and the larger of the two is the kill count.
    group = ownobs.rates(ownobs.totals([obs_event("a", kills=[[NPC, 1]], looted=[[NPC, 8]],
                                                  drops=[[NPC, ITEM, 2]])]))
    assert group[NPC, ITEM]["kills"] == 8 and group[NPC, ITEM]["pct"] == 25.0
    # No kill counted: no rate. A stack is never over 100.
    assert ownobs.rates(ownobs.totals([obs_event("a", drops=[[NPC, ITEM, 1]])])) == {}
    stack = ownobs.totals([obs_event("a", kills=[[NPC, 5]], drops=[[NPC, ITEM, 30]])])
    assert ownobs.rates(stack)[NPC, ITEM]["pct"] == 100.0


def loot_with(drops):
    return {"1": [{"item_id": ITEM, "name": "Item", "drops": drops}]}


def test_the_rate_sits_beside_foreverdbnet_and_is_labelled():
    net = {"boss": "Boss", "npc_id": NPC, "chance_pct": 12.0, "wing": "Wing"}
    own = {"rates": {(NPC, ITEM): {"pct": 40.0, "kills": 5, "drops": 2}, (NPC, OTHER): {"pct": 1.0, "kills": 9, "drops": 1}}}
    merged = ownobs.merge_loot(loot_with([net]), own)["1"][0]["drops"]
    assert merged[0] == {"boss": "Boss", "npc_id": NPC, "wing": "Wing", "chance_pct": 40.0, "kills": 5,
                         "source": "your kills"}
    assert merged[1] == net
    # A creature the dungeon's loot doesn't list for the item gets nothing; the input is not touched.
    other = {"boss": "Other", "npc_id": 1, "chance_pct": 3.0}
    src = loot_with([other])
    assert ownobs.merge_loot(src, own) == src and src["1"][0]["drops"] == [other]


def missing(*sources):
    return {"item_id": ITEM, "name": "Item", "slot_name": "Chest", "value": 10, "level": 30, "now": True,
            "state": "missing", "drops": list(sources), "quests": [], "gain": 10}


def test_a_rate_under_five_kills_is_no_rate_over_five_it_is():
    net = {"boss": "Boss", "npc_id": NPC, "chance_pct": None}

    def own(kills, drops):
        rates = ownobs.rates(ownobs.totals([obs_event("a", kills=[[NPC, kills]], drops=[[NPC, ITEM, drops]])]))
        return ownobs.merge_loot(loot_with([net]), {"rates": rates})["1"][0]

    assert V.drop_items([{**missing(), **own(4, 1)}])[0]["chance"] is None
    got = V.drop_items([{**missing(), **own(5, 1)}])[0]
    assert got["chance"] == 20.0 and got["unknown_rate"] is True  # the net row has none: not every source counted


# ---- the quest spot (Murdaloc, quest 739: Badlands)

def test_positions_keep_the_newest_event_of_each_quest():
    rows = [{"_time": "2026-11-27T10:00:00Z", "source_id": "q:1", "quest_id": "739",
             "spots": json.dumps([["g", 1, 1418, 10.0, 10.0]])},
            {"_time": "2026-11-28T10:00:00Z", "source_id": "q:2", "quest_id": "739",
             "spots": json.dumps([["g", 0, 1418, 40.0, 40.0], ["g", 1, 1418, 49.6, 66.2]])}]
    assert ownobs.positions(rows) == {739: [["g", 0, 1418, 40.0, 40.0], ["g", 1, 1418, 49.6, 66.2]]}


def test_the_objective_spot_skips_the_hand_in_and_names_the_zone():
    assert forever.ui_map(1418) == "Badlands"
    pos = {739: [["g", 0, 1418, 40.0, 40.0], ["o", 1, 1418, 1.0, 2.0], ["g", 1, 1418, 49.6, 66.2]]}
    assert ownobs.objective_spot(pos, 739) == {"zone": "Badlands", "x": 49.6, "y": 66.2, "objective": 1,
                                               "source": "the quest map"}
    assert ownobs.objective_spot({739: [["g", 0, 1418, 40.0, 40.0]]}, 739) is None  # a hand-in is no objective
    assert ownobs.objective_spot(pos, 1) is None


def test_a_prerequisite_without_a_place_gets_one_from_his_own_records():
    # Quest 704 needs Murdaloc (739) first; forever-db names no place for it.
    need = {"quest_id": 739, "name": "Murdaloc", "state": "new"}
    inp = {"own": {"quest_pos": {739: [["g", 1, 1418, 49.6, 66.2]]}}}
    assert V._objective_at(inp, need)["objective_at"]["zone"] == "Badlands"
    assert V._objective_at({}, need) == {}
    assert V._objective_at(inp, {**need, "state": "done"}) == {}


@pytest.mark.parametrize("what", ["objective_at", "kills"])
def test_the_mcp_answer_keeps_what_the_page_shows(what):
    from wow_forever_coach import redact

    blob = json.dumps(redact.DUNGEON) + json.dumps(redact.QREF)
    assert what in blob



# ---- which rate stands, and the rate the data carries

def test_a_drop_seen_in_too_few_kills_is_no_rate_in_the_data():
    """ForeverDB.net saw some items drop in one kill: 100% of one. The loot
    rows keep the kill count and carry no rate (wow_forever_coach.rates.drop_rate):
    unknown, not a sure thing. Which items those are moves with every data
    refresh (the White Obsidian Wand reached 8 kills on 2026-11-30, sam-dumont/wow-mcp#430), so
    every such row of the shipped data is checked, and there must be one."""
    from wow_forever_coach.gear import dungeons as geardungeons
    from wow_forever_coach.gear import refdata as gearrefdata

    ref = gearrefdata.reference()
    sheet = {"items": [], "class": "PRIEST", "race": "Gnome", "faction": "Alliance", "spec": "Shadow",
             "professions": []}
    rows = [r for items in geardungeons.instance_loot(ref, sheet, level=60).values() for r in items
            if r["drops"] and all(d.get("kills") and d["kills"] < rates.MIN_DROP_KILLS for d in r["drops"])]
    assert rows
    for r in rows:
        data = {s.get("kills") for s in ref.data["sources"][str(r["item_id"])] if s.get("kind") == "drop"}
        assert {d["kills"] for d in r["drops"]} <= data, r  # the data's own kill counts, all under the rule's N
        assert all(d["chance_pct"] is None for d in r["drops"]), r
        assert V.drop_items([{**missing(*r["drops"]), "item_id": r["item_id"]}])[0]["chance"] is None


def test_the_rate_over_more_kills_stands_and_says_whose_it_is():
    net = {"boss": "B", "npc_id": NPC, "chance_pct": 12.0, "kills": 80}
    mine = {"boss": "B", "npc_id": NPC, "chance_pct": 40.0, "kills": 6, "source": ownobs.LABEL}
    got = V.drop_items([missing(net, mine)])[0]
    assert got["chance"] == 12.0 and got["rate_source"] == "ForeverDB.net"
    got = V.drop_items([missing(net, {**mine, "kills": 200})])[0]
    assert got["chance"] == 40.0 and got["rate_source"] == "your kills"
    # No kill count loses to one with at least 5.
    nocount = {"boss": "B", "npc_id": NPC, "chance_pct": 90.0}
    assert V.drop_items([missing(nocount, mine)])[0]["chance"] == 40.0
    assert V.drop_items([missing(nocount)])[0]["chance"] == 90.0


def test_each_run_says_its_outboxs_running_totals(shipper, tmp_path):
    """The server's ForeverDB coverage counts the batches that left the
    outbox before a save (numbered after the cursor, never read): each run
    carries the outbox's totals so far."""
    state: dict = {}
    first = account(tmp_path, {1: f"K:{NPC}:2", 2: f"d:{NPC}:{ITEM}:1", 5: f"K:{NPC}:1"})
    [ev] = run(shipper, first, state)
    assert (ev["obs_to"], ev["obs_numbered"], ev["obs_read"]) == (5, 5, 3)  # 3 and 4 never saved
    second = account(tmp_path, {5: f"K:{NPC}:1", 6: f"K:{NPC}:1", 7: f"K:{NPC}:1"})
    [ev] = run(shipper, second, state)
    assert (ev["obs_to"], ev["obs_numbered"], ev["obs_read"]) == (7, 7, 5)
    assert set(ev) <= shipper.EVENT_BASE | shipper.FDB_KEYS and ingest.screen(ev)["obs_read"] == 5
    ((numbered, read, since),) = state["foreverdb_obs_count"].values()
    assert (numbered, read) == (7, 5) and since > 0 and ev["obs_since"] == since


# ---------------------------------------------------------------- lost batches, counted once
#
# Coverage counts the batches that left the outbox before a save: numbered
# after the first cursor, never read. A run longer than OBS_CHUNK is several
# events and the store can hold a line twice, so the count can't be one per
# event: each event carries its outbox's running totals, and the server takes
# the newest (the largest) per outbox.


@pytest.fixture
def fdb_coverage(tmp_path):
    """ForeverDB's coverage as every answer carries it (T.coverage_for), the
    shipper's events stored as the server stores them (ingest.screen)."""
    from tests import degraded as D
    from wow_forever_coach.mcp import tools as T
    from wow_forever_coach.mcp.store import Store as MStore

    def of(events: list[dict]) -> dict:
        vl = D.VL([ingest.screen(e) for e in events])
        env = {"VL_URL": vl.url, "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp_path), "ANALYSIS_STATE_DIR": str(tmp_path),
               "WOW_ITEMS": "off", "KB_GAME_TABLES": "off"}
        T._MISSING.clear()
        try:
            return T.coverage_for(T.Ctx(store=MStore(vl_url=vl.url), default_char=D.CHAR, env=env), D.CHAR)["foreverdb"]
        finally:
            vl.close()
            T._MISSING.clear()

    return of


def lossy(first: int, last: int, lost: int) -> dict[int, str]:
    """Batches `first` to `last`, the `lost` after the first gone before a
    save; each batch kills a creature of its own, so a run has many entries."""
    return {s: f"K:{NPC + s}:1^d:{NPC + s}:{ITEM}:1" for s in range(first, last + 1)
            if not first < s <= first + lost}


def test_a_run_in_several_parts_counts_its_batches_once(shipper, tmp_path, monkeypatch, fdb_coverage):
    """The review's case on sam-dumont/wow-mcp#396: a first run, 100 batches numbered and 60
    present, sent in parts. Summed per part it read n = 180 and coverage
    said complete."""
    monkeypatch.setattr(shipper, "OBS_CHUNK", 50)
    sent = run(shipper, account(tmp_path, lossy(1, 100, 40)), {})
    assert len(sent) == 3  # 120 entries in parts of 50
    assert {(e["obs_numbered"], e["obs_read"]) for e in sent} == {(100, 60)}
    assert len({e["obs_box"] for e in sent}) == 1 and "AbCdEf012345" not in json.dumps(sent)
    assert all(set(e) <= shipper.EVENT_BASE | shipper.FDB_KEYS for e in sent)
    got = fdb_coverage(sent)
    assert got["state"] == "partial" and got["gaps"] == [{"batches_lost": 40, "batches": 100}]


def test_a_line_stored_twice_counts_once(shipper, tmp_path, monkeypatch, fdb_coverage):
    monkeypatch.setattr(shipper, "OBS_CHUNK", 50)
    sent = run(shipper, account(tmp_path, lossy(1, 100, 40)), {})
    got = fdb_coverage(sent + [dict(sent[0]), dict(sent[-1])])
    assert got["gaps"] == [{"batches_lost": 40, "batches": 100}]


def test_two_runs_add_up(shipper, tmp_path, monkeypatch, fdb_coverage):
    """The second run starts at the first's last seq: 100 numbered and 60
    read, then 50 more numbered and 45 read: 45 lost of 150, whichever of
    the runs' events arrived first."""
    monkeypatch.setattr(shipper, "OBS_CHUNK", 50)
    state: dict = {}
    one = run(shipper, account(tmp_path, lossy(1, 100, 40)), state)
    two = run(shipper, account(tmp_path, lossy(101, 150, 5)), state)
    assert {(e["obs_numbered"], e["obs_read"]) for e in two} == {(150, 105)}
    for events in (one + two, two + one):
        assert fdb_coverage(events)["gaps"] == [{"batches_lost": 45, "batches": 150}]
    whole = run(shipper, account(tmp_path, lossy(151, 160, 0)), state)
    assert fdb_coverage(one + two + whole)["gaps"] == [{"batches_lost": 45, "batches": 160}]


def test_two_outboxes_add_up(shipper, tmp_path, fdb_coverage):
    """A reinstalled addon starts a new outbox (a new id, seqs from 1): its
    totals are its own, added to the old one's."""
    state: dict = {}
    old = run(shipper, account(tmp_path, lossy(1, 10, 4)), state)
    acct = tmp_path / "WTF" / "Account" / "ACCT" / "SavedVariables" / "ForeverDB.lua"
    acct.write_text(lua(lossy(1, 20, 2), oid="ZyXwVu987654"), encoding="utf-8")
    new = run(shipper, acct.parents[1], state)
    assert old[0]["obs_box"] != new[0]["obs_box"]
    assert fdb_coverage(old + new)["gaps"] == [{"batches_lost": 6, "batches": 30}]


def test_nothing_lost_reads_complete(shipper, tmp_path, fdb_coverage):
    sent = run(shipper, account(tmp_path, lossy(1, 30, 0)), {})
    assert fdb_coverage(sent) == {"state": "complete", "as_of": sent[0]["_time"], "loss": "none"}


def test_runs_without_a_count_read_unknown(shipper, tmp_path, fdb_coverage):
    """A shipper that sends no count (0.13.5 and before): its records
    arrived, but whether batches were lost was never measured: unknown,
    never complete (owner, 2026-11-29), and nothing asks to untick the
    relay. The page draws no ForeverDB coverage line at all. Beside counted
    runs they add nothing to the count."""
    sent = run(shipper, account(tmp_path, lossy(1, 100, 40)), {})
    old = [{k: v for k, v in e.items() if k not in ("obs_box", "obs_numbered", "obs_read")} for e in sent]
    got = fdb_coverage(old)
    assert got == {"state": "unknown", "as_of": sent[0]["_time"], "loss": "unknown"}
    assert "gaps" not in got and "fix" not in got and got["loss"] != "none"
    page = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    assert "coverage.foreverdb" not in page and ".foreverdb.loss" not in page and "batches" not in page
    new = run(shipper, account(tmp_path, lossy(101, 110, 2)), {"foreverdb_obs": {"AbCdEf012345": 100}})
    assert fdb_coverage(old + new)["gaps"] == [{"batches_lost": 2, "batches": 10}]


def test_batches_numbered_before_the_shipper_are_no_loss(shipper, tmp_path, fdb_coverage):
    """The first run sees batches 41 to 100: 1 to 40 left before this
    shipper was there (passed on, or past the outbox's cap). They were never
    ours to read, so no loss (V402n). Counted, a new install read 40 lost."""
    state: dict = {}
    sent = run(shipper, account(tmp_path, {s: f"K:{NPC}:1" for s in range(41, 101)}), state)
    assert {(e["obs_numbered"], e["obs_read"]) for e in sent} == {(60, 60)}
    assert fdb_coverage(sent)["state"] == "complete"
    # A gap after the first batch seen is a loss again.
    more = run(shipper, account(tmp_path, {s: f"K:{NPC}:1" for s in (101, 105)}), state)
    assert fdb_coverage(sent + more)["gaps"] == [{"batches_lost": 3, "batches": 65}]


def test_a_lost_state_file_starts_a_count_that_adds(shipper, tmp_path, monkeypatch, fdb_coverage):
    """The state file is lost after a first count of 100 numbered and 60
    read. The next run starts a new count (its own obs_since) at the first
    batch it sees. Before, the server's largest per outbox took 100 from
    one count and the read from either (V402n)."""
    real, earlier = shipper.time.time, shipper.time.time() - 3600
    monkeypatch.setattr(shipper.time, "time", lambda: earlier)
    one = run(shipper, account(tmp_path, lossy(1, 100, 40)), {})
    monkeypatch.setattr(shipper.time, "time", real)
    two = run(shipper, account(tmp_path, lossy(201, 250, 5)), {})
    assert {(e["obs_numbered"], e["obs_read"]) for e in two} == {(50, 45)}
    assert {e["obs_since"] for e in one}.isdisjoint({e["obs_since"] for e in two})
    assert fdb_coverage(one + two)["gaps"] == [{"batches_lost": 45, "batches": 150}]
