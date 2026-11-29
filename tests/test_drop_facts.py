"""The drop facts and dungeon links the tools hand a model, held to the
classes an outside-judged review (2026-11-29) found wrong, without the
network:

- a chance counted over fewer than MIN_DROP_KILLS kills is never served as
  a rate, on any path, and every chance served says what it stands on
  (wowstats.rates.drop_chance: Forever's count, the player's, Classic's
  table), so "unknown" means no source has one;
- a chance Classic's table holds is not dropped as unknown when Forever's
  count is missing (Loot.lua's "else Classic's", tools/foreverdb_sources);
- a boss named for a dungeon drop is one of that dungeon's encounters in
  the client's own list, and the source named first is the one players saw
  drop it most (gear.drop_order);
- no dungeon links to another place's page, and no dungeon is ranked twice
  under two names."""

from __future__ import annotations

import re

import pytest

from tests import degraded as D
from wowstats import forever, gear
from wowstats import plan as planmod
from wowstats.links import dungeon_guides, dungeon_url
from wowstats.mcp import tools as T
from wowstats.mcp.store import Store as MStore
from wowstats.plan import dungeonview as V
from wowstats.rates import MIN_DROP_KILLS, RATE_BASES, drop_chance, interval_95

pytestmark = pytest.mark.usefixtures("demo_clock")

ZONE = re.compile(r"/zone=(\d+)")


# --- the rule, one function


def test_a_chance_says_what_it_stands_on():
    assert drop_chance(66.67, 6) == (66.67, "forever_kills")
    assert drop_chance(33.33, 3) == (None, "too_few_kills")
    assert drop_chance(None, None, 25) == (25, "classic_table")
    assert drop_chance(0.48, None, label="k") == (0.48, "classic_table")
    assert drop_chance(40.0, 9, counted="own_kills") == (40.0, "own_kills")
    assert drop_chance(None, None) == (None, None)
    # A count and a table for one drop: the table, unless the count rules it out.
    assert drop_chance(57.14, 7, 40) == (40, "classic_table")  # 4 of 7: 25% to 84% holds 40%
    assert drop_chance(5.0, 200, 40) == (5.0, "forever_kills")  # 10 of 200 can't be 40%
    # 4 drops in 6 kills is 66.67%, and anywhere from 30% to 90%.
    assert interval_95(4, 6) == [30.0, 90.3]
    assert interval_95(None, 6) is None and interval_95(7, 6) is None


# --- the reference every reader shares


@pytest.fixture(scope="module")
def ref():
    return gear.reference()


def _drops(ref):
    for iid, ss in ref.data["sources"].items():
        for s in ss:
            if s.get("kind") == "drop":
                yield iid, s


def test_no_thin_count_is_a_rate_in_the_reference(ref):
    thin = [(i, s.get("npc_name")) for i, s in _drops(ref)
            if s.get("kills") and s["kills"] < MIN_DROP_KILLS and s.get("pct") is not None
            and s.get("rate_basis") != "classic_table"]
    assert not thin, thin[:5]
    unlabelled = [(i, s.get("npc_name")) for i, s in _drops(ref)
                  if s.get("via") == "foreverdb" and s.get("pct") is not None and s.get("rate_basis") not in RATE_BASES]
    assert not unlabelled, unlabelled[:5]


def test_classics_table_fills_a_rate_forever_did_not_count(ref):
    """Rotgrip Mantle: Loot.lua has Classic's 40% (seen 9 times in Forever),
    GearSources.lua none. It reads 40%, Classic's table, not unknown."""
    rot = [s for i, s in _drops(ref) if i == "17732" and s.get("npc_name") == "Rotgrip"]
    assert rot and rot[0]["pct"] == 40 and rot[0]["rate_basis"] == "classic_table"


def test_a_named_dungeon_boss_is_one_of_its_encounters(ref):
    """ForeverDB's loot table names a boss by the instance and the boss's
    creature: each must be an encounter of that dungeon in the client's
    DungeonEncounter list (data/forever-reference.json `bosses`)."""
    wrong = []
    for iid, s in _drops(ref):
        a = forever.area(s.get("zone")) or {}
        if s.get("via") == "foreverdb" and s.get("instance_map") is not None and s.get("npc") \
                and a.get("instance") == "dungeon" and s["npc_name"] not in (a.get("bosses") or []):
            wrong.append((iid, s["npc_name"], a.get("name")))
    assert not wrong, wrong[:5]


def test_the_boss_players_saw_drop_it_most_comes_first(ref):
    """Bad Mojo Mask: 16 drops seen from Shadowpriest Sezz'ziz, 2 in 8 Nekrum
    Gutchewer kills. Wowhead Forever: Sezz'ziz."""
    first = next(s for i, s in _drops(ref) if i == "9470")
    assert first["npc_name"] == "Shadowpriest Sezz'ziz"



def test_each_mask_boss_keeps_its_own_rate_and_basis(ref):
    """Bad Mojo Mask's two bosses each read their own Loot.lua row: Nekrum
    Gutchewer (npc 7796) ForeverDB.net's 2 drops in 8 kills, Shadowpriest
    Sezz'ziz (npc 7275) no kill count, so Classic's table. Both say 25,
    neither copied from the other."""
    by = {s["npc_name"]: s for i, s in _drops(ref) if i == "9470"}
    nek, sez = by["Nekrum Gutchewer"], by["Shadowpriest Sezz'ziz"]
    assert (nek["pct"], nek["rate_basis"], nek["kills"], nek["drops"]) == (25, "forever_kills", 8, 2)
    assert (sez["pct"], sez["rate_basis"], sez.get("kills"), sez["seen"]) == (25, "classic_table", None, 16)
    assert gear.chance_words({"chance_pct": 25, **gear.rate_facts(sez)}).startswith("25% (Classic's loot table)")


# --- the links


def test_no_dungeon_links_to_another_place():
    """Every dungeon and wing the panel can show: its zone link is an area
    of its own instance map, and its guide is one of its own guides."""
    for wid, a in V.known_areas().items():
        name = a["name"]
        aid = forever.area_id(name)
        own = (forever.area(str(wid).split(":")[0]) or {}).get("map")
        url = dungeon_url(name, aid) or ""
        m = ZONE.search(url)
        if m:
            assert (forever.area(m.group(1)) or {}).get("map") == own, (name, url)
        elif url:
            assert url in {g["url"] for g in dungeon_guides(name)}, (name, url)


# --- what the tools serve on the demo


@pytest.fixture(scope="module")
def served(tmp_path_factory, demo_clock):
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    vl = D.VL(D.rows_for("full"))
    tmp = tmp_path_factory.mktemp("drops")
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "VM_URL": vl.url,
           "MODEL3D": "off", "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp),
           "WOW_ITEMS": "off"}
    planmod._CACHE.clear()
    from wowstats import ui

    c = T.Ctx(store=MStore(vl_url=vl.url, vm_url=vl.url), default_char=D.CHAR, env=env)
    out = {"dungeons": T.call(c, "dungeons", {"char": D.CHAR, "options": True}),
           "gear": T.call(c, "gear", {"char": D.CHAR, "limit": 40}),
           "gear_options": T.call(c, "gear", {"char": D.CHAR, "options": True, "limit": 40}),
           "panel": ui.App(env).dungeons(D.CHAR)}
    yield out
    vl.close()
    planmod._CACHE.clear()
    mp.undo()


def _walk(x, path=""):
    if isinstance(x, dict):
        yield path, x
        for k, v in x.items():
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from _walk(v, f"{path}[{i}]")


def test_no_tool_serves_a_thin_count_as_a_rate(served):
    """The dungeons options, the gear advice and its options, the Dungeons
    panel: no chance stands on fewer than MIN_DROP_KILLS counted kills."""
    seen = 0
    for path, d in _walk(served):
        chance = d.get("chance_pct", d.get("chance"))
        if not isinstance(chance, int | float) or isinstance(chance, bool):
            continue
        seen += 1
        kills = d.get("kills")
        assert not (kills and kills < MIN_DROP_KILLS) or d.get("rate_basis") == "classic_table", (path, d)
        assert d.get("rate_basis") != "too_few_kills", (path, d)
    assert seen > 50


def test_every_mcp_dungeon_drop_says_its_basis(served):
    rows = [t for d in served["dungeons"]["dungeons"] for t in d["top_items"]]
    assert len(rows) > 20
    for t in rows:
        if t["chance"] is not None:
            assert t["rate_basis"] in RATE_BASES and t["rate_basis"] != "too_few_kills", t
            if t["rate_basis"] in ("forever_kills", "own_kills"):
                assert t["kills"] >= MIN_DROP_KILLS and t["interval_95"][0] <= t["chance"] <= t["interval_95"][1], t
        else:
            # Unknown: either no source has a rate, or the count it has is too thin, said with the count.
            assert t["rate_basis"] in (None, "too_few_kills"), t
            if t["rate_basis"] == "too_few_kills":
                assert 0 < t["kills"] < MIN_DROP_KILLS and t["drops"] is not None, t
        area = forever.area(forever.area_id(next(d["name"] for d in served["dungeons"]["dungeons"]
                                                 if t in d["top_items"]))) or {}
        assert t["boss"] == "trash" or t["boss"] in (area.get("bosses") or []), t


def test_each_dungeon_row_links_its_own_place_once(served):
    maps = {}
    for d in served["dungeons"]["dungeons"]:
        aid = forever.area_id(d["name"])
        own = (forever.area(aid) or {}).get("map")
        for u in [d.get("url"), d.get("wowhead"), *[g["url"] for g in d.get("guides") or []]]:
            m = ZONE.search(u or "")
            if m:
                assert (forever.area(m.group(1)) or {}).get("map") == own, (d["name"], u)
        assert d.get("wowhead") == f"https://www.wowhead.com/forever/zone={aid}", d["name"]
        wing = d["name"].split(":", 1)[1].strip() if ":" in d["name"] else ""
        assert (own, wing) not in maps, f"{d['name']} and {maps.get((own, wing))}: one dungeon ranked twice"
        maps[own, wing] = d["name"]
    for b in served["panel"]["dungeons"]:
        m = ZONE.search(b.get("zone_url") or "")
        if m:
            assert (forever.area(m.group(1)) or {}).get("map") == (forever.area(str(b["area_id"]).split(":")[0])
                                                                    or {}).get("map"), b["name"]


# --- where a dungeon's quests are handed in (R10)


def test_a_dungeon_trips_hand_ins_say_where_they_are_handed_in():
    """Answer review 29 Nov (R10): Uldaman's hand-ins carried no place, so an
    answer said the necklace chain "turns in here". Each hand-in names who
    takes it and where they stand from the trip's own route; one no source
    places reads `where: unknown`, never the dungeon."""
    from wowstats.plan import dungeonview as D

    inp = {"level": 42, "who": {"faction": "Alliance", "race": "Dwarf", "class": "Warrior"}}
    hands = {h["quest_id"]: h["hand_in"] for h in D.route_trip(inp, "Uldaman", [])["handins"]}
    assert {k: v for k, v in hands[2198].items() if v is not None} == {
        "npc": 6826, "name": "Talvash del Kissel", "where": "unknown"}
    assert hands[1360]["zone"] == "Ironforge"
