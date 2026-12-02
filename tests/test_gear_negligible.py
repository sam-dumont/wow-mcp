"""Slots where nothing matters much at the character's level (owner,
2026-11-25): ForeverDB's formula counts on-use and procs as zero, so a
levelling trinket scores 0-1 points and the best of almost nothing read
"BiS", "empty → 100%" and "BiS, and within reach" (Lookie's Spyglass, a
healer trinket, on a level 37 Shadow priest). Under gear.NEGLIGIBLE_SHARE of
the worn gear's score a slot shows one plain line instead, the same on every
view, decided in one place (gear.mark_negligible). Real items: the test
priest wears Lookie's Spyglass and has a trinket slot free.

The 1% line was measured on ForeverDB's levelling weights, where Roogug's
Severed Head (6 spirit) scored 0.72. Our levelling weights price a level 33
shadow priest's spirit at 0.83, so it scores 4.95 of 201.73 (2.5%) and the
slot is no longer negligible at 1%. These tests check the mechanism on the
same real items with the line moved where a test says so (`line_at`); the
tests at 20, 45 and 60 and the demo keep the real 1%."""

from __future__ import annotations

from unittest import mock

import pytest

from tests import degraded as D
from tests.test_gear import sheet
from wowstats import gear, redact
from wowstats.mcp import tools

LOOKIES_SPYGLASS = 273298  # healer trinket, worn in slot 13 by tests/test_gear.py's priest
ROOGUGS_HEAD = 274152  # the best trinket a level 33 priest can get: 4.95 points
WORGENBANE = 273643  # 2 mp5: the best trinket next to Roogug's Severed Head
LINE = "No trinket matters much at your level: +5.0 points at best."


def line_at(share: float):
    return mock.patch.object(gear, "NEGLIGIBLE_SHARE", share)


@pytest.fixture(scope="module")
def ref():
    r = gear.reference()
    assert r.available, r.why
    return r


def advise(ref, level: int) -> dict:
    return gear.advise(ref, sheet(), level=level, every=True, held={"bags": [], "bank": []})


def trinkets(a: dict) -> tuple[dict, dict]:
    t = [s for s in a["slots"] if s["slot"] in (13, 14)]
    return t[0], t[1]


def test_level_33_trinkets_say_one_plain_line(ref):
    with line_at(0.03):
        a = advise(ref, 33)
    worn, empty = trinkets(a)
    assert worn["current"]["item_id"] == LOOKIES_SPYGLASS and empty["current"] is None
    for s in (worn, empty):
        assert s["negligible"] == LINE
        # No BiS, no pick against it, no "best possible" either.
        assert s["bis"] is None and s["pick"] is None and s["bis_unknown"] is None
    # The worn one keeps its numbers, without the label (no doll badge): its
    # 1 spirit is 27% of Worgenbane Talisman's 2 mp5.
    assert worn["standing"] == {"rank": None, "pct": 27, "label": None, "negligible": LINE}
    best = empty["best"]
    assert best["item_id"] == ROOGUGS_HEAD and best["gain"] == 4.95
    assert (best["bis_pct"], best["bis_pct_worn"], best["delta_pct"], best["bis"]) == (None, None, None, None)
    assert best["negligible"] == LINE
    assert gear.gain_words(best) == "+5.0 points, no trinket matters much at your level"
    # Rows scored elsewhere (dungeon loot) read the same flag.
    assert a["bis_by_slot"]["13"]["negligible"] == LINE == a["bis_by_slot"]["14"]["negligible"]
    assert gear.bis_badge(a["bis_by_slot"]["14"], {"slot": 14, "new": 0.72, "empty": True})["bis_pct"] is None
    # Every other slot keeps its badges.
    assert [s["slot_name"] for s in a["slots"] if s["negligible"]] == ["Trinket", "Trinket"]


def test_the_share_decides(ref):
    """Gear score 201.73, best trinket 4.95 (2.45%): under a 3% line. With a
    lower line the same slots read BiS and "empty → 100%" again."""
    with line_at(0.03):
        a = advise(ref, 33)
    assert a["gear_score"] == 201.73 and all(s["negligible"] for s in trinkets(a))
    with mock.patch.object(gear, "NEGLIGIBLE_SHARE", 0.001):
        b = advise(ref, 33)
    worn, empty = trinkets(b)
    assert not worn["negligible"] and worn["standing"]["label"] == "27% of BiS"
    assert gear.gain_words(empty["best"]) == "empty → 100% on your trinket"
    assert empty["pick"]["says"] == "BiS, and within reach."


def test_a_worn_trinket_with_nothing_to_measure_against_is_not_bis(ref):
    """At 20 no trinket is in reach: the BiS row named the worn Spyglass BiS."""
    worn, empty = trinkets(advise(ref, 20))
    assert worn["negligible"] == "No trinket matters much at your level: +0.7 points at best."
    assert worn["bis"] is None and worn["standing"]["label"] is None
    # Nothing in reach for the empty one: nothing to say there.
    assert empty["negligible"] is None and empty["bis"] is None and empty["best"] is None


def test_a_real_trinket_keeps_its_badge_next_to_a_negligible_slot(ref):
    """A trinket with stats worn (Roogug's Severed Head, 4.95 points, 2.45%)
    and the other slot's best a 3.02-point one (1.5%), the line at 2%: the
    worn one stays BiS, the empty one says no OTHER trinket matters (the
    demo between 35 and 44)."""
    s = sheet()
    s["items"] = [{**i, "item_id": ROOGUGS_HEAD} if i["slot"] == 13 else i for i in s["items"]]
    with line_at(0.02):
        a = gear.advise(ref, s, level=33, every=True, held={"bags": [], "bank": []})
    worn, empty = trinkets(a)
    assert not worn["negligible"] and worn["standing"]["label"] == "BiS"
    assert empty["negligible"] == "No other trinket matters much at your level: +3.0 points at best."
    assert empty["best"]["item_id"] == WORGENBANE and empty["bis"] is None and empty["pick"] is None
    assert gear.gain_words(empty["best"]) == "+3.0 points, no other trinket matters much at your level"


@pytest.mark.parametrize("level", [45, 60])
def test_trinkets_that_score_keep_their_badges(ref, level):
    a = advise(ref, level)
    assert not [s for s in a["slots"] if s["negligible"]]
    worn, empty = trinkets(a)
    assert worn["standing"]["label"].endswith("% of BiS") and empty["bis"] is not None


def test_the_demo_has_nothing_negligible():
    a = gear.advise_rows(D.rows_for("full", short=True))
    assert not [s["slot_name"] for s in a["slots"] if s["negligible"]]
    assert all(st.get("negligible") is None for st in a["bis_by_slot"].values())


def test_the_mcp_marks_the_slot(ref):
    real = gear.advise
    with line_at(0.03), mock.patch.object(gear, "advise",
                                          lambda r, _s, level, **kw: real(r, sheet(), level=33, **kw)):
        from tests.mcp import fakes
        from wowstats.mcp.store import Store

        fake = fakes.FakeStores()
        try:
            out = tools.call(tools.Ctx(store=Store(vl_url=fake.url)), "gear", {"char": fakes.CHAR, "limit": 40})
        finally:
            fake.close()
    worn, empty = (s for s in out["slots"] if s["slot"] == "Trinket")
    for s in (worn, empty):
        assert s["negligible"] is True and s["negligible_why"] == LINE
        assert s["bis"] is None and s["pick"] is None
    assert worn["worn"] == f"worn {LOOKIES_SPYGLASS}" and worn["worn_standing"] is None
    best = empty["best_now"]
    assert best["item_id"] == ROOGUGS_HEAD and best["negligible"] is True and best["gain_points"] == 4.95
    assert "bis_pct" not in best and best["line"] == "+5.0 points, no trinket matters much at your level"
    assert "negligible_why" in out["how"]
    # The other slots carry no flag.
    assert all("negligible" not in s for s in out["slots"] if s["slot"] != "Trinket")


def test_zogzog_says_it_and_the_public_doll_shows_no_badge(ref):
    with line_at(0.03):
        a = advise(ref, 33)
    z = redact.zogzog("gear", {"char": "Priest-Fixture", "available": True, **a})
    worn, empty = (s for s in z["slots"] if s["slot"] in (13, 14))
    assert worn["negligible"] == LINE and worn["standing"]["negligible"] == LINE and worn["standing"]["label"] is None
    assert empty["best"]["negligible"] == LINE
    pub = {x["slot"]: x for x in redact.worn_standing(a)}
    assert pub[13] == {"slot": 13, "rank": None, "pct": 27, "label": None, "badge": None, "tier": None}


def test_the_page_says_the_same_item_line():
    """web/app.js upShort/upText (under node) against gear.gain_words."""
    from tests.test_bis_words_node import NODE, words

    if NODE is None:
        pytest.skip("node is not installed")
    u = {"slot_name": "Trinket", "slot": 14, "gain": 4.95, "bis_pct": None, "bis_pct_worn": None,
         "delta_pct": None, "negligible": LINE}
    assert words([u]) == [("+5.0", gear.gain_words(u))]
