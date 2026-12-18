"""price_options with a source missing (tests/degraded.py): an answer in
every scenario, never an exception; each number on the rung its sources
allow; and a basis on a fallback names the missing source with the state
and fix the answer's own coverage block gives (session-slice design C.7)."""

from __future__ import annotations

import pytest

from tests import degraded as D
from tests.plan.test_price import bare, numbers
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore
from wow_forever_coach.plan import planner
from wow_forever_coach.plan import price as P

pytestmark = pytest.mark.usefixtures("demo_clock")

NO_RECORDER = ("recorder-off", "only-level-splits")
# One set-up per rung a number can stand on: the Recorder's pace (everything
# installed, and the two required addons alone, where the quests' source is
# the one missing); Polestar's splits without the Recorder (from the dungeon's
# entrance); the splits with no character sheet (no side: no trip rules); and
# the quests' own source missing. The price was asked twice on each of the
# 24 scenarios of tests/degraded.py (247 s of CI) for these rungs. On the
# whole demo: the short history has too few trips for the measured rung.
SERVED = ("full", "required-only", "no-quests-addon", *NO_RECORDER)
OPTIONS = [{"label": "Uldaman pickups, then the route", "parts": [
    {"do": "dungeon", "name": "Uldaman", "legs": ["pickup"]}, {"do": "route"}]}]


@pytest.fixture(scope="module", params=SERVED)
def answered(request, tmp_path_factory):
    sc = request.param
    vl = D.VL(D.rows_for(sc))
    env = {"VL_URL": vl.url, "VM_URL": vl.url, "ANALYSIS_STATE_DIR": str(tmp_path_factory.mktemp(sc)),
           "DEFAULT_CHAR": D.CHAR}
    ctx = T.Ctx(store=MStore(vl_url=env["VL_URL"], vm_url=env["VM_URL"]), default_char=D.CHAR, env=env)
    planner._CACHE.clear()
    T._MISSING.clear()
    plain = T.call(ctx, "price_options", {"char": D.CHAR, "hours": 2})
    asked = T.call(ctx, "price_options", {"char": D.CHAR, "hours": 2, "options": OPTIONS})
    yield sc, plain, asked
    vl.close()
    planner._CACHE.clear()


def missing(out: dict) -> list[dict]:
    """Every `missing` in the bases, the stops and rested riders included."""
    got = []
    for b in out["bases"].values():
        for x in (b, b.get("stops"), b.get("rested")):
            if isinstance(x, dict) and x.get("missing"):
                got.append(x["missing"])
    return got


def test_an_answer_whatever_is_missing(answered):
    sc, plain, asked = answered
    for out in (plain, asked):
        o0 = out["options"][0]
        assert o0["id"] == "o0" and o0["total"]["s"]["v"] == 7200
        assert o0["priced"][0]["xp"]["v"] > 0, sc  # Polestar's splits alone still price the route
        for path, n in numbers(out):
            assert n["b"] in out["bases"], (sc, path)
        assert list(bare(out)) == [], sc
        assert all(b["kind"] in P.KINDS for b in out["bases"].values())
    assert asked["options"][1]["label"] == OPTIONS[0]["label"]


def test_each_number_on_the_rung_its_sources_allow(answered):
    sc, plain, asked = answered
    route = plain["options"][0]["priced"][0]
    pickup = asked["options"][1]["priced"][0]
    if sc in NO_RECORDER:
        # No step of his: the route by level, from Polestar's splits.
        assert route["played_s"]["b"] == "route.levels"
        assert plain["bases"]["route.levels"]["source"] == "polestar"
    else:
        assert route["played_s"]["b"] == "route.pace" and plain["bases"]["route.pace"]["kind"] == "measured"
    leg = (pickup.get("legs") or {}).get("pickup", {}).get("s", {})
    if sc == "only-level-splits":
        assert leg.get("v") is None or pickup.get("s", {}).get("v") is None  # no side known: no trip rules
    elif sc in NO_RECORDER:
        assert leg["b"] == "legs.rules.entrance"  # no position of his: from the entrance, the straight run
    else:
        assert leg["b"] in ("legs.pace", "legs.trips") or leg["b"].startswith("runs.")


def test_a_fallback_names_the_missing_source(answered):
    sc, plain, asked = answered
    for out in (plain, asked):
        cov = out["coverage"]
        named = missing(out)
        for m in named:
            # The state and the fix are the coverage block's, never a second list.
            assert m["state"] == cov[m["source"]]["state"] != "complete", (sc, m)
            assert m.get("fix") == cov[m["source"]].get("fix"), (sc, m)
            assert m["source"] in ("recorder", "quests"), (sc, m)  # nothing priced here reads gear or prices
        sources = {m["source"] for m in named}
        assert ("recorder" in sources) == (sc in NO_RECORDER), (sc, sources)
    quest = [b for b in asked["bases"].values() if b.get("what", "").startswith("forever-db's quest XP")]
    if quest and asked["coverage"]["quests"]["state"] != "complete":
        assert quest[0]["missing"]["source"] == "quests"


def test_required_only_is_polestar_and_the_recorder(answered):
    sc, plain, asked = answered
    if sc != "required-only":
        pytest.skip("one scenario")
    cov = asked["coverage"]
    assert cov["recorder"]["state"] == cov["polestar"]["state"] == "complete"
    assert all(cov[s]["state"] == "unavailable" for s in ("gear", "quests", "prices"))
    assert {m["source"] for m in missing(asked)} == {"quests"}
    rows = D.rows_for(sc)
    assert not {r["feed"] for r in rows} & {"wow-bags", "wow-prices", "wow-quests", "wow-foreverdb"}
    # Polestar's own sheet (tests/degraded.py _polestar_sheet): no items.
    assert all(r.get("items") is None for r in rows if r["feed"] == "wow-gear")
