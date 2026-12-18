"""Slots where nothing matters much at the character's level (owner,
2026-11-25): ForeverDB's formula counts on-use and procs as zero, so a
levelling trinket scores 0-1 points and the best of almost nothing read
"BiS", "empty → 100%" and "BiS, and within reach" (Lookie's Spyglass, a
healer trinket, on a level 37 Shadow priest). Under geartables.NEGLIGIBLE_SHARE of
the worn gear's score a slot shows one plain line instead, the same on every
view, decided in one place (gearbis.mark_negligible). Real items at the real 1%:
the test priest at 15 wears Lookie's Spyglass (1 spirit) and no helm, and
the best helm in reach is Red Winter Hat (0.05 points). Our levelling
weights price spirit, so the 6-spirit trinkets of the 20s and 30s matter
(Roogug's Severed Head: 2.5% of the gear at 33) and are no longer the
example."""

from __future__ import annotations

from unittest import mock

import pytest

from tests import degraded as D
from tests.test_gear import sheet
from wow_forever_coach import redact
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import bis as gearbis
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.mcp import tools

LOOKIES_SPYGLASS = 273298  # healer trinket, worn in slot 13 by tests/test_gear.py's priest
RED_WINTER_HAT = 21524  # the best helm a level 15 priest can get: 0.05 points
WORGENBANE = 273643  # 2 mp5, from 21: a trinket that matters (1.3%)
HELM = "No helm matters much at your level: +0.1 points at best."
TRINKET = "No trinket matters much at your level: +0.5 points at best."


@pytest.fixture(scope="module")
def ref():
    r = gearrefdata.reference()
    assert r.available, r.why
    return r


def advise(ref, level: int) -> dict:
    return gearadvice.advise(ref, sheet(), level=level, every=True, held={"bags": [], "bank": []})


def trinkets(a: dict) -> tuple[dict, dict]:
    t = [s for s in a["slots"] if s["slot"] in (13, 14)]
    return t[0], t[1]


def slot(a: dict, n: int) -> dict:
    return next(s for s in a["slots"] if s["slot"] == n)


def test_level_15_slots_say_one_plain_line(ref):
    a = advise(ref, 15)
    helm, worn, empty = slot(a, 1), slot(a, 13), slot(a, 14)
    assert helm["current"] is None and worn["current"]["item_id"] == LOOKIES_SPYGLASS
    assert (helm["negligible"], worn["negligible"]) == (HELM, TRINKET)
    for s in (helm, worn):
        # No BiS, no pick against it, no "best possible" either.
        assert s["bis"] is None and s["pick"] is None and s["bis_unknown"] is None
    # The worn one keeps its numbers, without the "BiS" label (no doll badge).
    assert worn["standing"] == {"rank": None, "pct": None, "label": None, "negligible": TRINKET}
    best = helm["best"]
    assert best["item_id"] == RED_WINTER_HAT and best["gain"] == 0.05
    assert (best["bis_pct"], best["bis_pct_worn"], best["delta_pct"], best["bis"]) == (None, None, None, None)
    assert best["negligible"] == HELM
    assert gearbis.gain_words(best) == "+0.1 points, no helm matters much at your level"
    # Nothing in reach for the other trinket slot: nothing to say there.
    assert empty["negligible"] is None and empty["best"] is None
    # Rows scored elsewhere (dungeon loot) read the same flag.
    assert a["bis_by_slot"]["1"]["negligible"] == HELM and a["bis_by_slot"]["13"]["negligible"] == TRINKET
    # Every other slot keeps its badges.
    # Every other slot keeps its badges unless its own best is under the share too (the second ring at 15
    # since 2026-12-15: its worn 4 intellect and 4 stamina are the most in reach, 1.58 of 163.49 points).
    flagged = {s["slot"] for s in a["slots"] if s["negligible"]}
    assert {1, 13} <= flagged and flagged <= {1, 11, 12, 13, 14}


def test_the_share_decides(ref):
    """Best helm 0.05 (0.03% of scored gear): under 1%. With a lower
    share the same slot reads "empty → 100%" and BiS again."""
    a = advise(ref, 15)
    # The fixture has no roll for Elder's Cloak. Its base armour contributes nothing to this total: the
    # total is the other worn slots' scores (read, not pinned: they move with the levelling weights).
    assert slot(a, 15)["current"]["score"] is None
    worn = [s["current"]["score"] for s in a["slots"] if s.get("current") and s["current"].get("score")]
    assert a["gear_score"] == pytest.approx(sum(worn), abs=0.02)
    with mock.patch.object(gearbis, "NEGLIGIBLE_SHARE", 0.0001):
        b = advise(ref, 15)
    helm = slot(b, 1)
    assert not helm["negligible"]
    assert gearbis.gain_words(helm["best"]) == "empty → 100% on your head"
    assert helm["pick"]["says"] == "BiS, and within reach."


def test_a_worn_trinket_with_nothing_to_measure_against_is_not_bis(ref):
    """At 20 no trinket is in reach: the BiS row named the worn Spyglass BiS."""
    worn, empty = trinkets(advise(ref, 20))
    assert worn["negligible"] == TRINKET
    assert worn["bis"] is None and worn["standing"]["label"] is None
    # Nothing in reach for the empty one: nothing to say there.
    assert empty["negligible"] is None and empty["bis"] is None and empty["best"] is None


def test_a_real_trinket_keeps_its_badge_next_to_a_negligible_slot(ref):
    """At 21 Worgenbane Talisman (2 mp5) comes in reach for the empty slot
    and matters (1.3%): it keeps its badge, and the worn Spyglass's slot
    says no OTHER trinket matters (the demo between 35 and 44)."""
    a = advise(ref, 21)
    worn, empty = trinkets(a)
    assert not empty["negligible"] and empty["best"]["item_id"] == WORGENBANE and empty["bis"] is not None
    assert worn["negligible"] == "No other trinket matters much at your level: +0.5 points at best."
    assert worn["bis"] is None and worn["pick"] is None


@pytest.mark.parametrize("level", [45, 60])
def test_trinkets_that_score_keep_their_badges(ref, level):
    a = advise(ref, level)
    assert not [s for s in a["slots"] if s["negligible"]]
    worn, empty = trinkets(a)
    assert worn["standing"]["label"].endswith("% of BiS") and empty["bis"] is not None


def test_the_demo_has_nothing_negligible():
    a = gearadvice.advise_rows(D.rows_for("full", short=True))
    assert not [s["slot_name"] for s in a["slots"] if s["negligible"]]
    assert all(st.get("negligible") is None for st in a["bis_by_slot"].values())


def test_the_mcp_marks_the_slot(ref):
    real = gearadvice.advise
    with mock.patch.object(gearadvice, "advise", lambda r, _s, level, **kw: real(r, sheet(), level=15, **kw)):
        from tests.mcp import fakes
        from wow_forever_coach.mcp.store import Store

        fake = fakes.FakeStores()
        try:
            out = tools.call(tools.Ctx(store=Store(vl_url=fake.url)), "gear", {"char": fakes.CHAR, "limit": 40})
        finally:
            fake.close()
    helm = next(s for s in out["slots"] if s["slot"] == "Head")
    worn = next(s for s in out["slots"] if s["slot"] == "Trinket" and s.get("negligible"))
    assert helm["negligible"] is True and helm["negligible_why"] == HELM
    assert worn["negligible"] is True and worn["negligible_why"] == TRINKET
    assert worn["worn"] == f"worn {LOOKIES_SPYGLASS}" and worn["worn_standing"] is None
    best = helm["best_now"]
    assert best["item_id"] == RED_WINTER_HAT and best["negligible"] is True and best["gain_points"] == 0.05
    assert "bis_pct" not in best and best["line"] == "+0.1 points, no helm matters much at your level"
    assert "negligible_why" in out["how"]
    # The other slots carry no flag (a ring may: its best can be under the share too).
    assert all("negligible" not in s for s in out["slots"] if s["slot"] not in ("Trinket", "Head", "Finger"))


def test_zogzog_says_it_and_the_public_doll_shows_no_badge(ref):
    a = advise(ref, 15)
    z = redact.zogzog("gear", {"char": "Priest-Fixture", "available": True, **a})
    helm, worn = (next(s for s in z["slots"] if s["slot"] == n) for n in (1, 13))
    assert worn["negligible"] == TRINKET and worn["standing"]["negligible"] == TRINKET
    assert worn["standing"]["label"] is None
    assert helm["best"]["negligible"] == HELM
    pub = {x["slot"]: x for x in redact.worn_standing(a)}
    assert pub[13] == {"slot": 13, "rank": None, "pct": None, "label": None, "badge": None, "tier": None}


def test_the_page_says_the_same_item_line():
    """web/app.js upShort/upText (under node) against gearbis.gain_words."""
    from tests.test_bis_words_node import NODE, words

    if NODE is None:
        pytest.skip("node is not installed")
    u = {"slot_name": "Head", "slot": 1, "gain": 0.05, "bis_pct": None, "bis_pct_worn": None,
         "delta_pct": None, "negligible": HELM}
    assert words([u]) == [("+0.1", gearbis.gain_words(u))]
