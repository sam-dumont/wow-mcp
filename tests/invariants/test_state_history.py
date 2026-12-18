"""The state history's invariants (wow_forever_coach.analysis.state, design C9),
through prep.build on events shaped as the shipper sends them and /ingest
stores them (nested values as JSON strings):

- A, B, A is three spans, and the second A doesn't erase the first;
- a resent batch and any arrival order give the same tables (guarantees 3, 4);
- an approximate read never splits exact ones (14);
- two reads on one second are deterministic, whatever the arrival order (15);
- a partial snapshot ends no span (16);
- what no read says stays NULL: no row, never 0 or empty (17);
- each change's lower bound is the previous stored read of the same source
  and part, and `basis` says which kind of bound it is.

Made-up character and ids only.
"""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime

from wow_forever_coach import wowsims
from wow_forever_coach.analysis import prep, state

CHAR = "Hero-Alpha"
T0 = 1794900000  # 2026-11-17
H = 3600


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def gear(t: float, items: dict[int, int] | None, sid: str | None = None, **kw) -> dict:
    ev = {"_time": iso(t), "feed": "wow-gear", "char": CHAR, "class": "PRIEST",
          "source_id": sid or f"gear:{CHAR}:{sorted((items or {}).items())}:{int(t)}", **kw}
    if items is not None:
        ev["items"] = json.dumps([{"slot": s, "slot_name": f"Slot {s}", "item_id": i, "name": f"Item {i}"}
                                  for s, i in sorted(items.items())])
    return ev


def bags(t: float, held: dict[int, int] | None, bank: dict[int, int] | None = None, **kw) -> dict:
    ev = {"_time": iso(t), "feed": "wow-bags", "char": CHAR, "source_id": f"bags:{CHAR}:{held}{bank}", **kw}
    if held is not None:
        ev["bags"], ev["bags_n"] = json.dumps(sorted(held)), json.dumps(sorted(map(list, held.items())))
    if bank is not None:
        ev["bank"], ev["bank_n"] = json.dumps(sorted(bank)), json.dumps(sorted(map(list, bank.items())))
    return ev


def sheet(t: float, **f) -> dict:
    return {"_time": iso(t), "feed": "wow-character", "char": CHAR, "source_id": f"character:{CHAR}:{int(t)}", **f}


def book(t: float, known: list[int], **kw) -> dict:
    return {"_time": iso(t), "feed": "wow-altoholic", "kind": "spells", "char": CHAR, "source": "altoholic",
            "source_id": f"altoholic:spells:{CHAR}:{sorted(known)}", "spells": json.dumps([[s, 0] for s in known]),
            **kw}


def rec(t: float, kind: str, seq: int, idx: int, **f) -> dict:
    return {"_time": iso(t), "feed": "wow-recorder", "char": CHAR, "kind": kind,
            "source_id": f"rec:abc:{seq}:{idx}", **f}


def talents(t: float, text: str) -> dict:
    return {"_time": iso(t), "feed": "wow-talents", "char": CHAR, "class": "PRIEST", "source": "wowsims",
            "source_id": f"talents:{CHAR}:{text}:{int(t)}", "talents": text, "level": 30}


def build(rows: list[dict]):
    return prep.build([dict(r) for r in rows], CHAR, None)


def table(db, name: str, where: str = "", *a) -> list[dict]:
    cur = db.execute(f"SELECT * FROM {name} {where}", a)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def tables(db) -> dict[str, list[tuple]]:
    return {t: sorted(db.execute(f"SELECT * FROM {t}").fetchall(), key=repr) for t in state.TABLES}


def priest_string(ranks: dict[tuple[int, int], int]) -> str:
    """A WoWSims string for the priest: {(tree, digit): rank}."""
    trees = wowsims.table()["PRIEST"]
    out = []
    for i, tree in enumerate(trees):
        digits = [str(ranks.get((i, j), 0)) for j in range(len(tree))]
        out.append("".join(digits).rstrip("0"))
    return "-".join(out).rstrip("-") or "0"


# ---------------------------------------------------------------- A, B, A

def test_a_b_a_is_three_spans():
    rows = [gear(T0, {16: 101}), gear(T0 + H, {16: 202}), gear(T0 + 2 * H, {16: 101})]
    got = table(build(rows), "state", "WHERE kind = 'gear' ORDER BY from_t")
    assert [(r["value"], r["from_t"], r["to_t"]) for r in got] == [
        ("101", T0, T0 + H), ("202", T0 + H, T0 + 2 * H), ("101", T0 + 2 * H, None)]
    assert [r["basis"] for r in got] == ["open_start", "first_seen", "first_seen"]
    ch = table(build(rows), "state_changes", "WHERE kind = 'gear' ORDER BY seen_t")
    assert [(c["old"], c["new"], c["op"], c["after_t"], c["seen_t"]) for c in ch] == [
        ("101", "202", "set", T0, T0 + H), ("202", "101", "set", T0 + H, T0 + 2 * H)]


def test_a_content_id_seen_again_keeps_its_first_sighting():
    """The PvP rank's id is its content: rank 3, rank 4, rank 3 again reuse
    the first id. Three spans, the first from its own time (stores S1)."""
    def pvp(t, n):
        return {"_time": iso(t), "feed": "wow-foreverdb", "kind": "pvp", "char": CHAR, "source": "foreverdb",
                "source_id": f"foreverdb:pvp:{CHAR}:{n}", "pvp_rank": n, "rank_from": "renown"}
    got = table(build([pvp(T0, 3), pvp(T0 + H, 4), pvp(T0 + 2 * H, 3)]), "state",
                "WHERE kind = 'pvp_rank' ORDER BY from_t")
    assert [(r["num"], r["from_t"]) for r in got] == [(3, T0), (4, T0 + H), (3, T0 + 2 * H)]


# ---------------------------------------------------------------- arrival

def _story() -> list[dict]:
    return [gear(T0, {16: 101, 18: 301}), sheet(T0 + 10, level=30, money_copper=500, zone="Duskwood"),
            book(T0 + 20, [585, 589]), bags(T0 + 30, {4306: 5}, {2589: 20}),
            rec(T0 + 600, "session", 1, 1, level=30), rec(T0 + 700, "learn", 1, 2, spell_id=15473),
            rec(T0 + 800, "group", 1, 3, size=2, raid=False), rec(T0 + 900, "skill", 1, 4, skill_id=197, rank=101,
                                                                  max_rank=150),
            gear(T0 + H, {16: 202, 18: 301}), book(T0 + H + 5, [585, 15473]), bags(T0 + H + 6, {4306: 7}),
            sheet(T0 + H + 10, level=31, money_copper=900, zone="Duskwood"),
            talents(T0 + 2 * H, priest_string({(0, 0): 2})), talents(T0 + 3 * H, priest_string({(2, 0): 2}))]


def test_any_arrival_order_and_a_resent_batch_give_the_same_tables():
    rows = _story()
    want = tables(build(rows))
    assert want["state"] and want["state_changes"]
    for seed in range(5):
        mixed = [dict(r) for r in rows] + [dict(r) for r in rows[:7]]  # a batch sent twice
        random.Random(seed).shuffle(mixed)
        assert tables(build(mixed)) == want, seed


# ---------------------------------------------------------------- approximate reads

def test_an_approximate_read_never_splits_exact_ones():
    exact = [gear(T0, {16: 101}), gear(T0 + 2 * H, {16: 101, 1: 7})]
    approx = gear(T0 + H, {16: 999}, at_basis="commit")
    db = build([*exact, approx])
    assert [r["value"] for r in table(db, "state", "WHERE kind = 'gear' AND key = '16'")] == ["101"]
    later = gear(T0 + 3 * H, {16: 555}, at_basis="commit")  # after the last exact one: it counts, said approx
    got = table(build([*exact, later]), "state", "WHERE kind = 'gear' AND key = '16' ORDER BY from_t")
    assert [(r["value"], r["basis"]) for r in got] == [("101", "open_start"), ("555", "approx")]


# ---------------------------------------------------------------- one second

def test_two_reads_on_one_second_give_one_answer_in_either_order():
    a = gear(T0 + H, {16: 202}, sid=f"gear:{CHAR}:aaa:{T0 + H}")
    b = gear(T0 + H, {16: 303}, sid=f"gear:{CHAR}:bbb:{T0 + H}")
    first = gear(T0, {16: 101})
    one, two = tables(build([first, a, b])), tables(build([b, first, a]))
    assert one == two
    assert [r[3] for r in one["state"] if r[0] == "gear"] == ["101", "303"]  # the greater source_id stands


def test_two_sources_on_one_second_keep_both_and_say_they_disagree():
    rows = [sheet(T0, level=30, money_copper=500), sheet(T0 + H, level=31, money_copper=600),
            {**sheet(T0 + H, level=30, money_copper=600, source="altoholic"),
             "source_id": f"altoholic:sheet:{CHAR}:x"}]
    for order in (rows, rows[::-1]):
        db = build(order)
        now = {(r["source"], r["value"], r["agrees"]) for r in table(db, "state_now", "WHERE kind = 'level'")}
        assert now == {("polestar", "31", 0), ("altoholic", "30", 0)}
        assert table(db, "state_one", "WHERE kind = 'level' AND to_t IS NULL")[0]["disagree"] == 1


# ---------------------------------------------------------------- partial and unknown

def test_a_partial_snapshot_ends_no_span():
    """A bags save without the bank, a sheet without items, a logout sheet
    without the zone: what they lack keeps its span."""
    rows = [bags(T0, {4306: 5}, {2589: 20}), bags(T0 + H, {4306: 6}),
            gear(T0, {16: 101}), gear(T0 + H, None, professions=json.dumps([{"skill_id": 197, "rank": 50}])),
            sheet(T0, level=30, money_copper=1, zone="Duskwood"), sheet(T0 + H, level=30, money_copper=2)]
    db = build(rows)
    for kind, key in (("bank", "2589"), ("gear", "16"), ("zone", "")):
        got = table(db, "state", "WHERE kind = ? AND key = ?", kind, key)
        assert len(got) == 1 and got[0]["to_t"] is None and got[0]["value"] is not None, kind


def test_a_whole_set_that_drops_a_member_ends_it_with_absent():
    db = build([book(T0, [585, 589]), book(T0 + H, [585]), book(T0 + 2 * H, [585]), bags(T0, {4306: 5}),
                bags(T0 + H, {})])
    got = table(db, "state_changes", "WHERE kind IN ('spell', 'bag') ORDER BY kind")
    assert [(c["kind"], c["key"], c["old"], c["new"], c["op"]) for c in got] == [
        ("bag", "4306", "5", None, "remove"), ("spell", "589", "known", None, "remove")]


def test_what_no_read_says_stays_null():
    """No bank ever opened, no money read, no Altoholic: no row, never a 0
    or an empty value; state_sources says the source sent nothing."""
    db = build([bags(T0, {4306: 5}), sheet(T0, level=30), gear(T0, {16: 101})])
    assert not table(db, "state", "WHERE kind IN ('bank', 'money', 'spell', 'talent')")
    src = {(r["kind"], r["source"]): r for r in table(db, "state_sources")}
    assert src[("bank", "syndicator")]["reads"] == 0 and src[("bank", "syndicator")]["status"] == "no_events"
    assert src[("spell", "altoholic")]["status"] == "no_events" and src[("spell", "altoholic")]["first_t"] is None
    assert src[("bag", "syndicator")]["reads"] == 1


# ---------------------------------------------------------------- bounds

def test_each_lower_bound_is_the_previous_stored_read_of_the_part():
    """The sheet resent for another part (professions) is a later read of
    the items: basis reads, window from that read. A value seen in one read
    only bounds the next change by its first sighting: first_seen. A
    Recorder record is the change itself: event, window 0."""
    profs = [json.dumps([{"skill_id": 197, "rank": r}]) for r in (50, 51, 52)]
    rows = [gear(T0, {16: 101}, professions=profs[0]), gear(T0 + H, {16: 101}, professions=profs[1]),
            gear(T0 + 5 * H, {16: 202}, professions=profs[2]),
            rec(T0 + 600, "learn", 1, 1, spell_id=15473), rec(T0 + 601, "session", 1, 2, level=30)]
    db = build(rows)
    g = table(db, "state_changes", "WHERE kind = 'gear'")[0]
    assert (g["after_t"], g["seen_t"], g["window_s"], g["basis"]) == (T0 + H, T0 + 5 * H, 4 * H, "reads")
    s = table(db, "state_changes", "WHERE kind = 'skill' ORDER BY seen_t")
    assert [(c["basis"], c["after_t"]) for c in s] == [("first_seen", T0), ("first_seen", T0 + H)]
    ev = table(db, "state_changes", "WHERE kind = 'spell'")[0]
    assert (ev["basis"], ev["window_s"], ev["op"], ev["key_label"]) == ("event", 0, "first", "Shadowform")


def test_a_source_that_stops_saving_shows_from_stored_events():
    """WoWSims Exporter saves below the level cap only when the player
    exports by hand (its SavedDataManager). Its last save says Discipline;
    the spellbook then changes to the Shadow spells and the gear moves. Its
    rows stay in force, but state_sources marks it outpaced, with the
    talent changes other sources stored since its newest read: Shadowform
    learned is one, the gear move is none (parked 134)."""
    disc = priest_string({(0, 0): 2})
    rows = [talents(T0, disc), book(T0 + 10, [585]), book(T0 + 5 * H, [585, 15473]),
            gear(T0, {16: 101}), gear(T0 + 6 * H, {16: 202})]
    db = build(rows)
    src = {(r["kind"], r["source"]): r for r in table(db, "state_sources")}
    w = src[("talent_spec", "wowsims")]
    assert (w["cadence"], w["status"], w["last_read_t"]) == ("on_demand", "outpaced", T0)
    assert w["changes_since"] == 1 and "level cap" in w["caveat"]
    now = table(db, "state_now", "WHERE kind = 'talent_spec'")[0]
    assert now["value"] == "Discipline" and now["last_read_t"] == T0


def test_saves_of_the_same_logout_do_not_outpace_each_other():
    """Polestar's sheet and another source's save land at one logout, seconds
    apart (real history, 28 Nov: 19:19:06 and 19:19:07): neither is outpaced
    by the other; a change of the level a session later is. A gear move
    says nothing of the level (parked 134)."""
    rows = [sheet(T0, level=20), rec(T0 + 1, "level", 1, 0, level=21), gear(T0 + 2, {16: 202}),
            gear(T0 + H, {16: 303})]
    src = {(r["kind"], r["source"]): r for r in table(build(rows), "state_sources")}
    assert (src[("level", "polestar")]["status"], src[("level", "polestar")]["changes_since"]) == ("current", 0)
    rows.append(rec(T0 + 2 * H, "level", 1, 1, level=22))
    src = {(r["kind"], r["source"]): r for r in table(build(rows), "state_sources")}
    assert (src[("level", "polestar")]["status"], src[("level", "polestar")]["changes_since"]) == ("outpaced", 1)


# ---------------------------------------------------------------- review of sam-dumont/wow-mcp#391

def _session(t0: float, seq: int, n: int = 5) -> list[dict]:
    """A Recorder session: a record every 200 s from t0 (one chunk header)."""
    return [rec(t0 + 200 * i, "session" if i == 0 else "zone", seq, i, zone="Darkshore") for i in range(n)]


def test_a_recorder_span_is_whole_across_a_session_with_no_record_of_a_change():
    """The end of an event source's span is the next record, to the second:
    a level dinged in session 0 and again in session 2 is held whole in
    session 1, changed inside in sessions 0 and 2 (it read maybe_changed)."""
    rows = [*_session(T0, 1), rec(T0 + 300, "level", 1, 50, level=10),
            *_session(T0 + 2 * H, 2),
            *_session(T0 + 4 * H, 3), rec(T0 + 4 * H + 300, "level", 3, 50, level=11)]
    db = build(rows)
    got = {(r["session_id"], r["value"]): r["held"] for r in table(db, "state_by_session", "WHERE kind = 'level'")}
    sids = sorted({s for s, _ in got})
    assert len(sids) == 3, got
    assert got == {(sids[0], "10"): "changed_inside", (sids[1], "10"): "whole", (sids[2], "10"): "changed_inside",
                   (sids[2], "11"): "changed_inside"}


def test_the_hearthstone_zone_and_the_inn_are_two_kinds():
    """The Recorder's bind record names the zone the hearthstone was set in
    (Darkshore), Polestar's sheet the inn (Auberdine): two quantities, so
    two kinds, and the required addons alone never read as disagreeing."""
    rows = [*_session(T0, 1), rec(T0 + 300, "bind", 1, 50, zone="Darkshore"), sheet(T0 + 900, bind="Auberdine")]
    db = build(rows)
    now = {r["kind"]: r for r in table(db, "state_now", "WHERE kind LIKE 'bind%'")}
    assert (now["bind_zone"]["source"], now["bind_zone"]["value"]) == ("recorder", "Darkshore")
    assert (now["bind"]["source"], now["bind"]["value"]) == ("polestar", "Auberdine")
    assert all(r["agrees"] == 1 for r in now.values())
    assert not table(db, "state_one", "WHERE kind LIKE 'bind%' AND disagree = 1")


def test_the_level_before_the_first_record_is_unknown():
    """A sheet from before the Recorder's first record has no level: the
    first record's level would be a default posing as a measurement."""
    rows = [sheet(T0 - 3 * 24 * H, money_copper=100), *_session(T0, 1), rec(T0 + 300, "level", 1, 50, level=20)]
    db = build(rows)
    money = table(db, "state", "WHERE kind = 'money'")[0]
    assert money["level"] is None
    lv = table(db, "state", "WHERE kind = 'level' AND source = 'recorder'")[0]
    assert lv["level"] == 20


def pvp(t: float, rank: int, source: str) -> dict:
    return {"_time": iso(t), "feed": "wow-foreverdb", "kind": "pvp", "char": CHAR, "source": source,
            "pvp_rank": rank, "source_id": f"{source}:pvp:{CHAR}:{rank}"}


def test_the_pvp_rank_is_one_merged_source():
    """The shipper sends the rank only when it changes, from whichever addon
    saved last: one observation with its addon named, never three sources
    (ForeverDB's 3 then Altoholic's 4 read as a disagreement)."""
    db = build([pvp(T0, 3, "foreverdb"), pvp(T0 + 5 * H, 4, "altoholic")])
    now = table(db, "state_now", "WHERE kind = 'pvp_rank'")
    assert [(r["source"], r["value"], r["agrees"]) for r in now] == [("pvp", "4", 1)]
    sp = table(db, "state", "WHERE kind = 'pvp_rank' ORDER BY from_t")
    assert [(s["value"], s["value_label"]) for s in sp] == [("3", "rank 3 (ForeverDB)"), ("4", "rank 4 (Altoholic)")]
    assert not table(db, "state_one", "WHERE kind = 'pvp_rank' AND disagree = 1")


def test_a_build_with_no_events_still_has_the_state_tables():
    """The gear answer of a character with no events reads a copy of the
    advice alone (prep.advice_db): the state models' views bind on it, as on
    every prep build, the state tables empty."""
    from wow_forever_coach.analysis import copies

    db = prep.advice_db({}, "Hero-Alpha", "PRIEST", [])
    for t in state.TABLES:
        assert db.execute(f"SELECT COUNT(*) FROM {t}").fetchone() == (0,)
    with copies.temporary(db) as cp:
        assert cp is not None
