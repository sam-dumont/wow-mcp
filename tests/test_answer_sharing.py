"""A prepared set holds each equal part once (prebuilt.deduplicated): the
gear page's modes, PvP toggles and specs are whole answers, most alike."""

from __future__ import annotations

import copy
import json
import time

from wow_forever_coach import prebuilt


def gear(pvp: bool) -> dict:
    slots = [{"slot": i, "name": f"Item {i}", "ilvl": 40 + i, "score": 1.5 * i, "seen_t": None} for i in range(18)]
    return {"char": "X", "pvp": pvp, "slots": slots, "ah": {"price": 12345678, "seen": "scan"}}


def test_equal_parts_are_one_object_and_the_json_is_unchanged():
    answers = {"gear:a::lvl:False": gear(False), "gear:a::pve:False": gear(False), "gear:a::lvl:True": gear(True),
               "neg": {"zero": -0.0, "nan_like": "NaN", "big": 10**30}}
    before = json.dumps(answers)
    got = prebuilt.deduplicated(copy.deepcopy(answers))
    assert json.dumps(got) == before
    assert got["gear:a::lvl:False"] is got["gear:a::pve:False"]  # a whole answer alike
    assert got["gear:a::lvl:True"]["slots"] is got["gear:a::lvl:False"]["slots"]  # a part alike
    assert got["gear:a::lvl:True"] is not got["gear:a::lvl:False"]
    assert json.dumps(got["neg"]["zero"]) == "-0.0"


def test_a_request_s_clock_never_reaches_another_answer():
    """on_top copies what it changes: an answer that shares parts with
    another, read with a later clock, leaves the other as it was."""
    a = {"slots": [{"seen_t": time.time() - 3 * 86400, "days_ago": 0, "text": "x"}], "ah": None}
    got = prebuilt.deduplicated({"gear:a::lvl:False": copy.deepcopy(a), "gear:a::pve:False": copy.deepcopy(a)})
    kept = json.dumps(got)
    prebuilt.on_top("gear:a::lvl:False", got["gear:a::lvl:False"])
    assert json.dumps(got) == kept


def test_a_second_pass_copies_nothing():
    """The market and retry passes keep the set in hand: its parts, already
    shared, are kept as they are."""
    once = prebuilt.deduplicated({"a": gear(False), "b": gear(True)})
    again = prebuilt.deduplicated(dict(once))
    assert all(again[k] is once[k] for k in once)
