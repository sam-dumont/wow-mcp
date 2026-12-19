"""An alt on an account that has data (tests/mcp/fakes.py with the account's own house scans): a level-60
main's Alliance house on the realm, and a level-1 alt described with `alt`. The alt is priced at the
account's house, the tools a new character asks about take `alt`, and a low level's answers leave out what
it can't reach. Plus the defects a real level-1 alt showed: one answer for whether the bag counts are known,
the riding discount against the character's own standing, a row's age in chars: all."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.mcp import fakes
from wowstats import balance, holdings
from wowstats.gear import sheets as gearsheets
from wowstats.mcp import markettools, tools
from wowstats.mcp.store import Store
from wowstats.plan import dungeonview as D
from wowstats.plan import estimate as E

DWARF = {"class": "Hunter", "race": "Dwarf", "level": 1, "name": "Fixturealt"}
ORC = {"class": "Hunter", "race": "Orc", "level": 1}
ROUGH_STONE, LINEN = 2835, 2589
YESTERDAY = datetime.now(UTC) - timedelta(days=1)
# The account's scans of its main's house (realm Fixture, Alliance), as the price read gets them.
SCANS = [{"item_key": str(k), "scan_day": YESTERDAY.date().isoformat(), "realm": "Fixture", "faction": "Alliance",
          "lo": str(c), "hi": str(c), "av": "400", "t": YESTERDAY.strftime("%Y-%m-%dT%H:%M:%SZ")}
         for k, c in ((ROUGH_STONE, 12), (LINEN, 20))]


@pytest.fixture(scope="module")
def ctx():
    f = fakes.FakeStores(logs=[("stats by (item_key, scan_day, realm, faction", SCANS)] + fakes.LOGS)
    yield tools.Ctx(store=Store(vl_url=f.url))
    f.close()


def test_an_alt_is_priced_at_the_accounts_house_for_its_side(ctx):
    out = tools.call(ctx, "professions", {"alt": DWARF, "profession": "Blacksmithing"})
    (p,) = out["professions"]
    stone = next(m for m in p["mats"] if m["item_id"] == ROUGH_STONE)
    assert (stone["unit_copper"], stone["price_from"]) == (12, "ah")
    assert out["auction_house"]["prices_known"] and out["auction_house"]["house"] == "Fixture Alliance"
    assert "Rough Stone" not in (p["gold"]["unpriced"] or [])
    # The other side has no house on the account: unpriced, and the answer says it's the missing scan.
    horde = tools.call(ctx, "professions", {"alt": ORC, "profession": "Blacksmithing"})
    assert "Rough Stone" in horde["professions"][0]["gold"]["unpriced"]
    assert "no auction house scan on the account" in horde["professions"][0]["gold"]["why_unpriced"]
    assert horde["auction_house"]["prices_known"] is False


def test_the_tools_a_new_character_asks_about_take_alt(ctx):
    d = tools.call(ctx, "dungeons", {"alt": DWARF, "options": True})
    assert d["dungeons"] == [] and d["first_opens"] == D.first_opens(1, "Alliance")
    assert {x["dungeon"] for x in d["first_opens"]} and all(x["opens_at"] > 1 for x in d["first_opens"])
    n = tools.call(ctx, "next_step", {"alt": DWARF})
    assert n["start_level"] == 1 and n["blocks"][0]["guide"].startswith("forever/alliance/dwarf")
    inv = tools.call(ctx, "inventory", {"alt": DWARF})
    assert inv["items"] == [] and inv["counts_known"] is False and "unknown" in inv["note"]
    m = tools.call(ctx, "mount_goal", {"alt": DWARF})
    assert m["gold"] is None and m["discount"]["applies"] is None
    assert [t["levels_to_go"] for t in m["tiers"]] == [t["level"] - 1 for t in m["tiers"]]
    for out in (d, n, inv, m):
        assert out["alt"]["alt"] is True and out["state"]["for"]["level"] == 1


def test_a_level_one_answer_leaves_out_what_it_cant_reach(ctx):
    low = tools.call(ctx, "character_summary", {"alt": DWARF})["rules_in_force"]
    top = tools.call(ctx, "character_summary", {"alt": {**DWARF, "level": 60}})["rules_in_force"]
    assert len(low["rules"]) < len(top["rules"]) and low["beyond_level"]["n"] > 0
    far = {r["effect"] for r in balance.records() if (balance.reach(r) or {}).get("level", 1) > 1}
    assert far and not far & {r["effect"] for r in low["rules"]}
    # The rules_in_force tool's list stays whole at any level.
    assert len(balance.listing("HUNTER", None, 1)["rules"]) >= len(top["rules"])


def test_the_first_dungeon_is_said_for_a_level_with_none_open():
    rows = D.first_opens(1, "Horde")
    assert rows and len({r["opens_at"] for r in rows}) == 1
    assert all(r["opens_from"] in ("door", "group_finder") and r["levels"] for r in rows)
    assert D.first_opens(60, "Horde") == []


@pytest.mark.parametrize("held, known", [
    # An empty bank read without counts: nothing to count, so known everywhere.
    ({"bags": [6948], "bank": [], "counts": {"bags": {6948: 1}, "bank": None}, "at": {}}, True),
    ({"bags": [6948], "bank": [117], "counts": {"bags": {6948: 1}, "bank": None}, "at": {}}, False),
    ({"bags": [6948], "bank": None, "counts": {"bags": {6948: 1}, "bank": None}, "at": {}}, True),
    ({"bags": [6948], "bank": None, "counts": {"bags": None, "bank": None}, "at": {}}, False),
])
def test_inventory_and_holdings_agree_on_whether_the_counts_are_known(held, known):
    assert gearsheets.counts_known(held) is known
    assert markettools.inventory_answer(held)["counts_known"] is known
    from wowstats import craftdata

    assert holdings.held_value(held, craftdata.Who())["counts_known"] is known


def test_the_riding_discount_needs_the_characters_own_standing():
    rule = {"pct": 10, "reputation": "Honored", "source": {}}
    friendly = E.city_discount({"discount": rule, "home_standing": {"faction": "Ironforge", "reaction": 5,
                                                                    "standing": "Friendly"}})
    assert friendly["applies"] is False and friendly["standing_now"] == "Friendly"
    assert E.city_discount({"discount": rule, "home_standing": {"faction": "Ironforge", "reaction": 6,
                                                               "standing": "Honored"}})["applies"] is True
    assert E.city_discount({"discount": rule})["applies"] is None
