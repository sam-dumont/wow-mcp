"""Rules in force (wowstats.balance, data/kb/balance.json): a balance change is a
dated fact row, every advice answer carries the ones that are its character's own, the weekly
passes add them only when the source states the numbers, and the weights'
ruleset can't disagree with them (D-369). PvP for every ruleset
(wowstats.pvpguide). Records here are fixtures: no KB value is pinned (#547)."""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pytest

from tests import kbtest
from tests.mcp import fakes
from wowstats import balance, kbcheck, pvpguide
from wowstats.kb import api
from wowstats.kb import rules as kbrules
from wowstats.kb import schema as kbschema
from wowstats.mcp import tools
from wowstats.mcp.store import Store

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "kb"))

import balancechange  # noqa: E402
import lifecycle  # noqa: E402

ALLOW = kbschema.load_allow()
SOURCE = "https://us.forums.blizzard.com/en/wow/t/2403040/1"


def rec(key, classes=(), specs=(), modes=("pve", "pvp"), levels=None, day="2026-12-01", subject=None, **kw):
    """A fact row counted in force from `day` (a window's first day: live_from). Its subject is its class
    (every spell of it) or a system unless the test names one."""
    live_from = kw.pop("live_from", None)
    base = {"mechanic": "health", "old": None, "new": None, "effect": f"Effect of {key}.", **kw}
    return {"id": f"balance:{day}:{key}",
            "subject": subject or (f"class:{classes[0]}" if classes else "game:realm_rules"),
            "attribute": balance.attribute_of(base["mechanic"], base["old"], base["new"]),
            "applies_to": {"classes": list(classes), "specs": list(specs), "levels": levels, "modes": list(modes)},
            "valid_from": live_from or day, **({"counted_from": day} if live_from else {}), "valid_until": None,
            "patch": "Hotfixes", **base, "quote": "Stamina now provides 15 health per point",
            "source_url": SOURCE, "source_type": "official", "confidence": "high", "scope": "forever",
            "last_verified": "2026-12-02"}


@pytest.fixture
def records(tmp_path):
    """The real KB with a fixture balance.json, in use for the test; returns a writer."""
    with kbtest.over_real(tmp_path, {"balance.json": {"records": []}}):
        def write(*rows):
            api.put_document("balance.json", {"records": list(rows)})

        yield write


def effects(block):
    """The effects a rules block says: character_summary's full rows, or the effects by day every other answer
    carries (tools.short_rules)."""
    rows = (block or {}).get("rules") or []
    return [e for r in rows for e in ([r["effect"]] if "effect" in r else
                                      [x for k in ("effects", "pve_only", "pvp_only") for x in r.get(k, [])])]


def test_the_shipped_records_pass_the_schema_and_agree_with_the_weights():
    doc = api.document("balance.json")
    assert kbcheck.check_file(doc, ALLOW) == []
    assert len(balance.records()) == len(doc["records"])  # none refused at load
    judgments = json.loads((ROOT / "data" / "level-weights-judgments.json").read_text(encoding="utf-8"))
    assert balance.ruleset_disagreements(judgments["ruleset"], doc["records"]) == []


def test_a_record_reaches_the_matching_character_only(records):
    records(rec("priest", ["PRIEST"]), rec("warrior", ["WARRIOR"]), rec("everyone"),
            rec("priest-at-50", ["PRIEST"], levels=[50, 60]), rec("pvp-only", modes=("pvp",)),
            rec("tomorrow", day="2999-01-01"))
    fake = fakes.FakeStores(logs=fakes.PREP + fakes.LOGS)
    try:
        ctx = tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url))
        summary = tools.call(ctx, "character_summary", {"char": fakes.CHAR})  # a level 14 priest
        said = effects(summary["rules_in_force"])
        assert "Effect of priest." in said and "Effect of everyone." in said and "Effect of pvp-only." in said
        assert not {"Effect of warrior.", "Effect of priest-at-50.", "Effect of tomorrow."} & set(said)
        assert [r["effect"] for r in summary["rules_in_force"]["coming"]] == ["Effect of tomorrow."]
        assert summary["rules_in_force"]["for"]["class"] == "PRIEST"
        # News is where "what is coming" is asked: it carries the same block, coming included.
        said_news = tools.call(ctx, "news", {"char": fakes.CHAR})["rules_in_force"]
        assert "Effect of priest." in effects(said_news) and "Effect of warrior." not in effects(said_news)
        assert [r["effect"] for r in said_news["coming"]] == ["Effect of tomorrow."]
        # Filtered by class, news names no character: the rules are the class asked's (exam q8).
        # Under the KB cap it is the short form (each effect by day), the coming ones included.
        by_class = tools.call(ctx, "news", {"class": "WARRIOR"})
        assert by_class["char"] is None and by_class["rules_in_force"]["for"]["class"] == "WARRIOR"
        said = [e for d in by_class["rules_in_force"]["rules"] for k in ("effects", "pvp_only") for e in d.get(k, [])]
        assert "Effect of warrior." in said and "Effect of pvp-only." in said and "Effect of priest." not in said
        assert by_class["rules_in_force"]["coming"][0]["effects"] == ["Effect of tomorrow."]
        # Filtered by level only: the default character's.
        dctx = tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url), default_char=fakes.CHAR)
        by_level = tools.call(dctx, "news", {"level": 30})
        assert by_level["rules_in_force"]["for"]["class"] == "PRIEST"
        # A levelling gear answer is about PvE: the PvP-only change stays out.
        gear = effects(tools.call(ctx, "gear", {"char": fakes.CHAR})["rules_in_force"])
        assert "Effect of priest." in gear and "Effect of pvp-only." not in gear
        # The full list, for another class.
        listed = tools.call(ctx, "rules_in_force", {"class": "Warrior"})
        assert {r["effect"] for r in listed["rules"]} == {"Effect of warrior.", "Effect of everyone.",
                                                          "Effect of pvp-only."}
    finally:
        fake.close()


def test_the_block_is_newest_first_and_skips_a_refused_record(records):
    records(rec("old", day="2026-11-10"), rec("new", day="2026-12-03"), rec("bad", modes=("raid",)))
    assert effects(balance.block("Mage", None, 30)) == ["Effect of new.", "Effect of old."]
    before = balance.block("Mage", None, 30, ("pve",), today=date(2026, 11, 1))
    assert before["rules"] == [] and [r["effect"] for r in before["coming"]] == ["Effect of old.", "Effect of new."]
    records()
    assert balance.block("Mage", None, 30) is None


def test_an_announced_change_is_coming_until_its_day_then_in_force(records):
    records(rec("now", ["PRIEST"], day="2026-12-01"), rec("shadow", ["PRIEST"], ["Shadow"], day="2026-12-07",
                                                          old="2%", new="3%"),
            rec("far", ["PRIEST"], day="2027-03-01"), rec("warrior", ["WARRIOR"], day="2026-12-07"),
            rec("holy", ["PRIEST"], ["Holy"], day="2026-12-07"))
    eve = balance.block("Priest", "Shadow", 49, today=date(2026, 12, 6))
    assert effects(eve) == ["Effect of now."]
    ahead = eve["coming"]
    # The same filter as in force (class, spec), every announced one however far, soonest first.
    assert [r["effect"] for r in ahead] == ["Effect of shadow.", "Effect of far."]
    assert ahead[0]["when"] == "from 7 Dec, tomorrow" and ahead[0]["change"] == "2% -> 3%"
    assert ahead[0]["source"] == SOURCE and ahead[1]["when"] == "from 1 Mar 2027, in 85 days"
    assert "when" not in eve["rules"][0]
    # The day comes: in force, no edit to the data.
    day = balance.block("Priest", "Shadow", 49, today=date(2026, 12, 7))
    assert effects(day) == ["Effect of shadow.", "Effect of now."] and [r["effect"] for r in day["coming"]] == [
        "Effect of far."]
    # The tool's full list and each analysis lane's short form carry them too.
    full = balance.listing("Priest", "Shadow", 49, today=date(2026, 12, 6))
    assert [r["id"] for r in full["coming"]] == ["balance:2026-12-07:shadow", "balance:2027-03-01:far"]
    assert full["coming"][0]["old"] == "2%" and full["coming"][0]["when"] == "from 7 Dec, tomorrow"
    from wowstats.analysis import drive
    lane = drive.lane_rules(eve)
    assert lane["coming"] == [{"when": "from 7 Dec, tomorrow", "effects": ["Effect of shadow."]},
                              {"when": "from 1 Mar 2027, in 85 days", "effects": ["Effect of far."]}]
    assert lane["rules"] == [{"date": "2026-12-01", "effects": ["Effect of now."]}] and "how" not in lane
    assert "coming" not in drive.lane_rules(day | {"coming": []})


def test_the_rules_follow_the_server_clock(records):
    import time_machine

    records(rec("monday", day="2026-12-07"))
    with time_machine.travel("2026-12-06T09:00Z", tick=False):
        assert balance.block("Mage")["coming"][0]["when"] == "from 7 Dec, tomorrow"
    with time_machine.travel("2026-12-07T00:01Z", tick=False):
        assert effects(balance.block("Mage")) == ["Effect of monday."] and "coming" not in balance.block("Mage")


def test_a_ruleset_value_the_weights_dont_have_is_a_disagreement():
    ruleset = {"health_per_stamina": {"value": 15}, "enemy_damage": {"open_world": 1.2}}
    ok = [rec("a", ruleset="health_per_stamina", value=15), rec("b", ruleset="enemy_damage.open_world", value=1.2)]
    assert balance.ruleset_disagreements(ruleset, ok) == []
    bad = balance.ruleset_disagreements(ruleset, [rec("c", ruleset="health_per_stamina", value=20)])
    assert len(bad) == 1 and "health_per_stamina" in bad[0] and "20" in bad[0]


NOTES = "Stamina now provides 15 health per point (was 10 health per point) of Stamina above 20 points of Stamina."


def proposal(**b):
    return {"balance": {"mechanic": "health", "modes": ["pve", "pvp"], "level_min": 0, "level_max": 0,
                        "old": "10 health per point", "new": "15 health per point", "effective": "2026-12-01",
                        "effect": "Stamina gives more health each point.", **b}}


def statement(**kw):
    return {"id": "refresh-2026-12-02:hotfixes-1", "topic": "classes", "text": "Stamina gives 15 health a point.",
            "source_url": SOURCE, "source_type": "official", "date": "2026-12-01", "confidence": "high",
            "scope": "forever", "last_verified": "2026-12-02",
            "sources": [{"url": SOURCE, "date": "2026-12-01", "quote": "Stamina now provides 15 health per point"}],
            **kw}


def test_the_refresh_keeps_a_balance_change_only_when_the_source_states_it():
    s = statement()
    assert balancechange.attach(s, proposal(), NOTES) == "" and s["balance"]["new"] == "15 health per point"
    for why, p, rec_kw in (("number", proposal(new="25 health per point"), {}),
                           ("official", proposal(), {"source_type": "press"}),
                           ("after", proposal(effective="2026-12-09"), {}),
                           ("copies", proposal(effect=NOTES), {})):
        s = statement(**rec_kw)
        assert why in balancechange.attach(s, p, NOTES) and "balance" not in s
    s = statement()
    assert balancechange.attach(s, proposal(mechanic=""), NOTES) == "" and "balance" not in s


def test_an_announced_change_is_kept_for_the_day_the_source_names(records):
    # Class tuning announced on 4 December for "today and Monday, December 7", read on the 5th: the
    # record waits for its day instead of being refused (it was, and the page was marked read).
    notes = "These go live today and on Monday, December 7. " + NOTES
    s = statement(last_verified="2026-12-05")
    assert balancechange.attach(s, proposal(effective="2026-12-07"), notes) == ""
    records(balancechange.record(dict(s, id="tuning-1")))
    assert balance.block("Mage", None, 30, today=date(2026, 12, 5))["rules"] == []
    assert balance.block("Mage", None, 30, today=date(2026, 12, 7))["rules"][0]["date"] == "2026-12-07"
    assert "doesn't name" in balancechange.attach(statement(last_verified="2026-12-05"),
                                                  proposal(effective="2026-12-08"), notes)


def test_the_same_change_from_two_pages_is_one_record():
    # A record written by hand from the hotfix post, then the pass reading the announcement in its own words.
    hand = rec("hand", ["HUNTER"], mechanic="damage", old="143 ranged attack power at max rank",
               new="90 ranged attack power at max rank", day="2026-12-04")
    doc = {"records": [hand]}
    s = statement(id="meta-2026-12-07:tracker-3", **{"class": "HUNTER"},
                  source_url="https://us.forums.blizzard.com/en/wow/t/2438971/1")
    s["balance"] = {"mechanic": "damage", "modes": ["pve", "pvp"], "levels": None, "old": "143 RAP",
                    "new": "90 RAP at rank max", "effective": "2026-12-04", "effect": "Hunter's Mark is weaker."}
    assert not balancechange.promote(doc, s) and len(doc["records"]) == 1
    # Another change of the same day and class is its own record.
    s["balance"] = dict(s["balance"], old="20%", new="15%")
    assert balancechange.promote(doc, s) and len(doc["records"]) == 2


def test_a_hotfix_line_is_its_class_change_whatever_its_topic_says():
    """The review run of 7 Dec 2026 (#638): hotfix lines under the topic "classes:hunter" went in as everyone's
    (`classes` []), so a druid's brief carried Arcane Shot, and the hand hunter rows were written again. The
    class comes from the topic's parts, else the class of the spells its facts are about (the class reference,
    from the client's SkillLineAbility); a class spell the text only mentions doesn't count."""
    def line(sid, topic, text, quote):
        return statement(id=f"refresh-2026-12-07:{sid}", topic=topic, text=text,
                         sources=[{"url": SOURCE, "date": "2026-12-04", "quote": quote}])

    siphon = line("hotfixes-15", "game-rules:realm-rules", "Soul Siphon raises Drain Life, Drain Soul and Wrack "
                  "by 4/8/12% for each of three DoTs.", "by 4/8/12% per each of your Corruption, Siphon Life, "
                  "and Bane of Agony")
    siphon["facts"] = [{"subject_type": "talent", "subject_name": "Soul Siphon", "attribute": "effect"}]
    racial = line("hotfixes-22", "races", "Undead Touch of the Grave no longer procs on targets under breakable "
                  "crowd control.", "activate on targets affected by breakable crowd control or roots, such as "
                  "Frost Nova")
    real = {
        "hotfixes-1": (line("hotfixes-1", "classes:hunter", "Arcane Shot damage was cut by about 30% on every "
                            "rank on 4 Dec 2026.", "Damage on all ranks of Arcane Shot reduced by approximately 30%."),
                       "HUNTER"),
        "hotfixes-15": (siphon, "WARLOCK"),
        "hotfixes-22": (racial, None),
        "hotfixes-12": (line("hotfixes-12", "economy-professions:enchanting", "The Revelation weapon enchant now "
                             "rolls its proc once per wave of an area spell instead of once per target hit.",
                             "The Revelation weapon enchant no longer rolls its proc chance for every target"),
                        None),
        "hotfixes-forum-8": (line("hotfixes-forum-8", "Blackmaw Hold: Elder Bloodmane Purge", "Elder Bloodmane's "
                                  "Purge in Blackmaw Hold no longer strips player buffs.",
                                  "Purge spell can no longer remove player buffs."), None),
    }
    for sid, (s, cls) in real.items():
        assert balancechange.statement_class(s) == cls, sid
    # And the hawk line, now the hunter's, is the hand hunter record it repeats.
    hawk = rec("hawk", ["HUNTER"], specs=["Beast Mastery"], mechanic="pets", day="2026-12-04",
               new="about -25% damage", effect="Summoned Hawks deal about 25% less damage.")
    doc = {"records": [hawk]}
    s = line("hotfixes-6", "classes:hunter", "Summon Hawk damage was cut by about 25%.",
             "Summon Hawk damage reduced by approximately 25%.")
    s["balance"] = {"mechanic": "pets", "modes": ["pve", "pvp"], "levels": None, "old": None,
                    "new": "about -25%", "effective": "2026-12-04", "effect": "Summoned Hawks deal less damage"}
    assert not balancechange.promote(doc, s) and doc["records"] == [hawk]


def test_a_class_change_the_topic_words_or_the_model_name_is_that_class():
    """11 Dec 2026: "Instant Poison hits harder" (topic "Rogue poisons", fact subject "spell:Instant Poison",
    which didn't resolve: the client lists Instant Poison II) and "Revelation now lets Holy Shock and Light's
    Vigil crit" (topic "items:revelation", no spell fact) went into every class's rules in force."""
    def line(sid, topic, text, quote):
        return statement(id=f"refresh-2026-12-08:{sid}", topic=topic, text=text,
                         sources=[{"url": SOURCE, "date": "2026-12-08", "quote": quote}])

    poison = line("hotfixes-forum-18", "Rogue poisons", "Instant Poison deals 20% more damage.",
                  "Instant Poison damage increased by 20%.")
    assert balancechange.statement_class(poison) == "ROGUE"
    poison["topic"] = "game-rules:realm-rules"  # the fact alone: the spell's base name resolves now
    poison["facts"] = [{"subject_type": "spell", "subject_name": "Instant Poison", "attribute": "damage"}]
    assert balancechange.statement_class(poison) == "ROGUE"
    from wowstats import kbrows

    assert kbrows.subject_info(kbrows.resolve("spell", "Instant Poison"))["class"] == "ROGUE"
    revelation = line("hotfixes-forum-13", "items:revelation", "Holy Shock and Light's Vigil can now crit from "
                      "Revelation.", "no longer incorrectly consumed by the initial cast of Holy Shock")
    assert balancechange.statement_class(revelation) is None
    # The model names the class with the balance change; code keeps only a class the game has.
    rec_ = {"source_type": "official", "confidence": "high", "last_verified": "2026-12-09"}
    b = {"mechanic": "crit", "modes": ["pve"], "level_min": 0, "level_max": 0, "old": "", "new": "",
         "effective": "2026-12-08", "effect": "Holy Shock and Light's Vigil can crit from the enchant"}
    assert balancechange.attach(rec_, {"balance": {**b, "class": "Paladin"}}, "Revelation crit text") == ""
    assert balancechange.statement_class({**revelation, "balance": rec_["balance"]}) == "PALADIN"
    assert balancechange.attach(rec_, {"balance": {**b, "class": "Elf"}}, "Revelation crit text") == ""
    assert "class" not in rec_["balance"]
    # The rows the 8-9 Dec passes wrote are corrected in the data.
    rows = {r["id"]: r for r in api.document("balance.json")["records"]}
    assert rows["balance:2026-12-07:refresh-2026-12-08-hotfixes-forum-18"]["applies_to"]["classes"] == ["ROGUE"]
    assert rows["balance:2026-12-08:refresh-2026-12-09-hotfixes-forum-13"]["applies_to"]["classes"] == ["PALADIN"]


def test_a_pass_repeating_hand_records_in_its_own_words_adds_nothing():
    # 7 Dec 2026: the passes re-read the tuning post and the hotfix list and added 29 records the hand ones
    # already said (another mechanic, a spec where the hand record has the class, one note of a grouped line,
    # a hunter hotfix with no class, so for every class); the briefs no longer fit their budget.
    threat = rec("threat", ["DRUID"], specs=["Feral Combat"], mechanic="other", day="2026-12-07",
                 old="threat x1.75 Maul, x3.33 Lacerate, x3 Primal Bite",
                 new="threat x1.2 Maul, x1.5/2.3 Lacerate, x2.1 Primal Bite")
    absorb = rec("absorb", ["PALADIN"], mechanic="other", old="50% of", new="100% of", day="2026-12-07")
    kick = rec("kick", ["HUNTER"], specs=["Survival"], mechanic="cooldowns", day="2026-12-04",
               effect="Strider Kick is on the same cooldown as Aimed Shot and Multi-Shot.")
    doc = {"records": [threat, absorb, kick]}

    def passed(cls, mechanic, old, new, day, effect="A change.", topic="class-balance", spec=None):
        s = statement(id=f"meta-2026-12-07:{mechanic}-{old}-{new}", topic=topic,
                      **({"class": cls} if cls else {}), **({"spec": spec} if spec else {}))
        s["balance"] = {"mechanic": mechanic, "modes": ["pve"], "levels": None, "old": old or None,
                        "new": new or None, "effective": day, "effect": effect}
        return balancechange.promote(doc, s)

    assert not passed("DRUID", "other", "3x threat", "2.1x threat", "2026-12-07", spec="Feral")
    assert not passed("PALADIN", "health", "50%", "100%", "2026-12-07", spec="Protection")
    assert not passed(None, "cooldowns", "", "shares cooldown with Aimed Shot", "2026-12-04",
                      effect="Using Strider Kick now locks out Aimed Shot.", topic="Hunter: Strider Kick")
    assert len(doc["records"]) == 3
    # A new number, another class or another day is its own change; a statement's topic gives its class.
    assert passed("DRUID", "other", "3x threat", "2x threat", "2026-12-07")
    assert passed("SHAMAN", "health", "50%", "100%", "2026-12-07")
    assert passed(None, "pets", "", "about 25% less damage", "2026-12-04", topic="Hunter: Summon Hawk")
    assert doc["records"][-1]["applies_to"]["classes"] == ["HUNTER"]
    assert passed(None, "enemy_damage", "", "+20%", "2026-12-07", topic="dungeons")
    assert next(r for r in doc["records"] if r["new"] == "+20%")["applies_to"]["classes"] == []
    # One dungeon's change is for the levels of that dungeon.
    assert passed(None, "enemy_damage", "", "-5%", "2026-12-01", topic="dungeon:excavation-site-wetlands")
    assert doc["records"][-1]["applies_to"]["levels"] == [26, 33] and doc["records"][-1]["applies_to"]["classes"] == []


def test_the_lifecycle_folds_a_balance_change_into_the_rules_in_force():
    s = statement(**{"class": "PRIEST"})
    balancechange.attach(s, proposal(), NOTES)
    tree = {"lanes": {}, "dated": {"refresh-2026-12-02": {"statements": [s, dict(s, id="again")]}},
            "news": {"digests": []}, "history": {"weeks": []}, "community": None, "endgame": None, "balance": None}
    report = lifecycle.new_report()
    lifecycle.fold(tree, "2026-12-02", report)
    rows = tree["balance"]["records"]
    assert len(rows) == 1 and report["balance"] == [s["id"]]  # the same change twice is one record
    assert rows[0]["applies_to"]["classes"] == ["PRIEST"] and balance.problems(rows[0], ALLOW) == []
    assert rows[0]["subject"] == "class:PRIEST" and rows[0]["quote"] == s["sources"][0]["quote"]
    assert all("balance" not in x for lane in tree["lanes"].values() for k in ("facts", "notes")
               for x in lane.get(k) or [])


# ------------------------------------------------------------------ PvP on every ruleset


def test_the_ruleset_comes_from_the_realm_name():
    assert pvpguide.ruleset("Name-CAMWOW EU5 Realm 3 PvE") == "Normal"
    assert pvpguide.ruleset("Name-CAMWOW EU5 Realm 1 PvP") == "PvP"
    assert pvpguide.ruleset("Name-Fixture") is None


def test_battleground_levels_come_from_the_client_table():
    """Alterac Valley from 51: the client's BattlemasterList, not the KB's
    disputed range (demo validation, 2026-12-07)."""
    from wowstats import forever

    client = forever.battlegrounds()
    g = pvpguide.guidance("Name-CAMWOW EU5 Realm 3 PvE", 40)["battlegrounds"]
    assert client and g["entry_levels"] == {k: f"from {v[0]}" for k, v in client.items()}
    assert "level range disputed" not in g["entry_levels"].values()
    assert g["entry_levels_source"]["label"] == "client data"
    assert set(g["open_now"]) == {k for k, v in client.items() if v[0] <= 40}


def test_a_normal_ruleset_character_gets_battleground_guidance():
    from wowstats import forever

    gates = {**kbrules.static_rule("bg.entry_levels")["value"], **{k: v[0] for k, v in forever.battlegrounds().items()}}
    world = kbrules.static_rule("world_pvp.by_ruleset")["value"]
    g = pvpguide.guidance("Name-CAMWOW EU5 Realm 3 PvE", 60)
    assert g["ruleset"] == "Normal"
    assert set(g["battlegrounds"]["open_now"]) == {k for k, v in gates.items() if isinstance(v, int)}
    assert g["battlegrounds"]["source"] == kbrules.static_rule("bg.queue_pool")["source_url"]
    assert g["progression"]["honor_from"] and g["progression"]["rank_points_from"]
    assert "pvp" in g["gear"]
    assert world["Normal"] in g["world_pvp"]["here"]
    pvp = pvpguide.guidance("Name-CAMWOW EU5 Realm 1 PvP", 60)
    assert pvp["battlegrounds"]["open_now"] == g["battlegrounds"]["open_now"]  # the same battlegrounds
    assert pvp["world_pvp"]["here"] != g["world_pvp"]["here"]  # only world PvP differs
    low = min(v for v in gates.values() if isinstance(v, int))
    assert pvpguide.guidance("Name-CAMWOW EU5 Realm 3 PvE", low - 1)["battlegrounds"]["open_now"] == []


def test_character_summary_shows_pvp_whatever_the_ruleset():
    fake = fakes.FakeStores(logs=fakes.PREP + fakes.LOGS)
    try:
        ctx = tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url))
        out = tools.call(ctx, "character_summary", {"char": fakes.CHAR})  # realm "Fixture": no ruleset named
        assert out["pvp"]["ruleset"] == "unknown" and out["pvp"]["battlegrounds"]["open_now"]
    finally:
        fake.close()


def test_a_pvp_session_is_planned_not_refused(records):
    records(rec("pvp-change", modes=("pvp",)), rec("pve-change", modes=("pve",)))
    fake = fakes.FakeStores(logs=fakes.PREP + fakes.LOGS)
    try:
        ctx = tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url))
        out = tools.call(ctx, "plan_session", {"char": fakes.CHAR, "context": "pvp"})  # a level 14 priest
        assert out["supported"] is True and "message" not in out
        assert out["battlegrounds"]["open_now"] == pvpguide.guidance(fakes.CHAR, out["level"])["battlegrounds"][
            "open_now"]
        said = effects(out["rules_in_force"])
        assert "Effect of pvp-change." in said and "Effect of pve-change." not in said
        assert out["gear_targets"]["slots"] and out["before_60"]
        assert out["rank"]["next"]["rank_points"] == kbrules.static_rule("rank.cumulative_rp_thresholds")["value"][
            str(out["rank"]["next"]["rank"])]
    finally:
        fake.close()


def build_answer(**ranks):
    """A talents answer (wowstats.talents.answer's shape) with these ranks of max 2, plus one unlearned."""
    nodes = [{"name": n.replace("_", " "), "rank": r, "max": 2} for n, r in ranks.items()]
    return {"available": True, "sections": [{"name": "Tree", "nodes": nodes}]}


def test_each_change_says_what_it_asks_of_the_build(records):
    # Exam q8: news said for_you yes/no and nothing about how to play. The line comes from the record's mechanic and
    # the talent it names, with the character's points in it; a talent the build lacks says so.
    records(rec("mine", ["PRIEST"], mechanic="damage", effect="Improved Mind Flay adds more per tick."),
            rec("lacked", ["PRIEST"], mechanic="cooldowns", effect="Silence has a shorter cooldown."),
            rec("everyone", mechanic="enemy_damage", effect="Outdoor enemies deal more damage."),
            rec("nothing", mechanic="other", effect="A fix to something else."))
    build = balance.build_of(build_answer(Mind_Flay=1, Improved_Mind_Flay=2, Silence=0))
    rows = {r["effect"]: r.get("do") for r in balance.block("PRIEST", "Shadow", 50, build=build)["rules"]}
    mine = rows["Improved Mind Flay adds more per tick."]
    assert mine.startswith("Improved Mind Flay is in your build (2/2)") and balance.DO["damage"] in mine
    assert rows["Silence has a shorter cooldown."].startswith("Silence is not in your build (0/2)")
    assert rows["Outdoor enemies deal more damage."] == balance.DO_ALL["enemy_damage"]
    assert rows["A fix to something else."] is None


def test_a_pvp_answer_carries_the_classes_it_fights(records):
    # Exam q7: the rules were the asking class's only, so a priest's PvP answer missed the rogue buffs.
    records(rec("rogue", ["ROGUE"], day="2026-12-07", effect="Poisons hit harder."),
            rec("hunter", ["HUNTER"], effect="Hunters hit softer."),
            rec("hunter-pve", ["HUNTER"], modes=["pve"], effect="A PvE-only hunter change."),
            rec("own", ["PRIEST"], effect="A priest change."))
    pvp = balance.block("PRIEST", None, 60, ("pvp",), today=date(2026, 12, 6))
    opp = pvp["opponents"]
    assert set(opp) == {"ROGUE", "HUNTER"} and [r["effect"] for r in opp["HUNTER"]] == ["Hunters hit softer."]
    assert "when" in opp["ROGUE"][0] and "date" not in opp["ROGUE"][0]
    assert "opponents" not in balance.block("PRIEST", None, 60, today=date(2026, 12, 6))


def test_news_for_pvp_or_for_the_characters_own_class_carries_its_rules(records):
    records(rec("priest", ["PRIEST"], mechanic="damage"), rec("warrior", ["WARRIOR"]),
            rec("everyone", mechanic="enemy_damage", modes=("pve",)))
    fake = fakes.FakeStores(logs=fakes.PREP + fakes.LOGS)
    try:
        dctx = tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url), default_char=fakes.CHAR)
        # Exam q7: a PvP question carries the classes the priest fights, beside its own rules.
        pvp = tools.call(dctx, "news", {"category": "pvp"})["rules_in_force"]
        assert pvp["for"]["modes"] == ["pvp"] and set(pvp["opponents"]) == {"WARRIOR"}
        # Exam q8: news filtered by the character's own class is still that character's: each change says
        # what it asks of it (a change for everyone by its mechanic, no build needed).
        own = tools.call(dctx, "news", {"class": "PRIEST"})
        assert own["char"] is None and own["rules_in_force"]["for"]["class"] == "PRIEST"
        full = tools.call(dctx, "news", {"char": fakes.CHAR})["rules_in_force"]["rules"]
        assert next(r for r in full if r["effect"] == "Effect of everyone.")["do"] == balance.DO_ALL["enemy_damage"]
    finally:
        fake.close()


WINDOW = {"live_from": "2026-12-04", "live_quote": "These will separately go live today and on Monday, December 7.",
          "live_check": "The 4 Dec hotfix list names none of them."}


def test_a_change_announced_for_a_window_says_it_and_counts_from_its_date(records):
    # Blizzard's 4 Dec post gave "today and on Monday, December 7" for a set of changes; the 4 Dec hotfix list
    # confirmed none of them. The record keeps both days and the post's words; it counts from `date`.
    records(rec("window", ["ROGUE"], day="2026-12-07", **WINDOW))
    eve = balance.block("Rogue", None, 40, today=date(2026, 12, 6))
    ahead = eve["coming"][0]
    assert ahead["when"] == "from 7 Dec, tomorrow" and ahead["live"] == "announced for 4 Dec or 7 Dec, counted from 7 Dec"
    assert effects(balance.block("Rogue", None, 40, today=date(2026, 12, 7))) == ["Effect of window."]
    full = balance.listing("Rogue", None, 40, today=date(2026, 12, 6))["coming"][0]
    assert full["live_quote"] == WINDOW["live_quote"] and full["live_check"] == WINDOW["live_check"]
    assert balance.opponents("PRIEST", date(2026, 12, 6))["ROGUE"][0]["live"] == ahead["live"]
    # The window needs its first day before `date`, the post's words and what the hotfix list said.
    for bad in ({"live_from": "2026-12-07"}, {"live_from": "2026-12-04", "live_quote": ""},
                {"live_from": "4 Dec", "live_quote": "x", "live_check": "y"}, {**WINDOW, "live_check": None}):
        errs = balance.problems(rec("w", day="2026-12-07", **{**WINDOW, **bad}), ALLOW)
        assert any("counted_from" in e or "valid_from" in e for e in errs), bad
    assert balance.problems(rec("w", day="2026-12-07", **WINDOW), ALLOW) == []


@pytest.fixture
def trainer(monkeypatch):
    """The class trainer's spells by level, a fixture (classguide.taught's shape)."""
    from wowstats import classguide

    book = {4: [{"name": "Lightning Bolt"}], 10: [{"name": "Summon Spirit Wolf"}], 30: [{"name": "Chain Heal"}],
            20: [{"name": "Lava Lash", "needs_talent": "Lava Lash"}]}

    def taught(cls, level, race=None, faction=None, have=None):
        return [r for r in book.get(level, []) if not r.get("needs_talent") or r["needs_talent"] in (have or ())]

    monkeypatch.setattr(classguide, "taught", taught)


def test_the_changes_to_the_characters_own_talents_and_spells_come_first(records, trainer):
    # flintstep.talents: the Stormstrike change was in four results and not in the answer. The full list now
    # marks the changes naming a talent the build has points in, or a spell its class has by its level, `yours`.
    records(rec("other", ["SHAMAN"], mechanic="damage", day="2026-12-03", effect="Earth Shock hits harder."),
            rec("talent", ["SHAMAN"], mechanic="damage", day="2026-11-12", effect="Stormstrike hits softer."),
            rec("unlearned", ["SHAMAN"], mechanic="procs", day="2026-12-02", effect="Maelstrom procs more."),
            rec("spell", ["SHAMAN"], mechanic="mana", day="2026-11-20", effect="Lightning Bolt costs less."),
            rec("high", ["SHAMAN"], mechanic="healing", day="2026-11-21", effect="Chain Heal heals more."),
            rec("pet", ["SHAMAN"], mechanic="pets", day="2026-11-22", effect="Spirit Wolf has more health."),
            rec("everyone", mechanic="enemy_damage", effect="Enemies hit harder."),
            rec("soon", ["SHAMAN"], mechanic="damage", day="2026-12-09", effect="Lightning Bolt hits harder."))
    build = balance.build_of(build_answer(Stormstrike=1, Maelstrom=0))
    got = balance.listing("SHAMAN", "Enhancement", 20, today=date(2026, 12, 6), build=build)
    mine = [r["effect"] for r in got["rules"] if r.get("yours")]
    # Newest first within each part; level 20 has no Chain Heal yet; a talent with no points isn't the build's.
    assert mine == ["Spirit Wolf has more health.", "Lightning Bolt costs less.", "Stormstrike hits softer."]
    assert [r["effect"] for r in got["rules"]][:3] == mine and got["yours"] == 4
    by = {r["effect"]: r for r in got["rules"]}
    assert by["Stormstrike hits softer."]["do"].startswith("Stormstrike is in your build (1/2)")
    assert balance.DO["mana"] in by["Lightning Bolt costs less."]["do"]
    assert "yours" not in by["Maelstrom procs more."] and "yours" not in by["Enemies hit harder."]
    assert got["coming"][0]["yours"] is True
    # Without a build: no `yours`, the list as before.
    plain = balance.listing("SHAMAN", "Enhancement", 20, today=date(2026, 12, 6))
    assert "yours" not in plain and not any("yours" in r for r in plain["rules"])
    # A talent-gated rank only with the talent.
    assert "Lava Lash" not in balance.spells_of("SHAMAN", 20, build)
    assert "Lava Lash" in balance.spells_of("SHAMAN", 20, {"Lava Lash": (1, 1)})
    # The answers' footnote marks the build's talents too.
    rows = {r["effect"]: r for r in balance.block("SHAMAN", "Enhancement", 20, build=build,
                                                    today=date(2026, 12, 6))["rules"]}
    assert rows["Stormstrike hits softer."]["yours"] is True and "yours" not in rows["Maelstrom procs more."]


def test_the_rules_tool_lists_the_characters_own_first(records, trainer, monkeypatch):
    records(rec("mine", ["PRIEST"], mechanic="damage", effect="Mind Blast hits harder."),
            rec("theirs", ["PRIEST"], mechanic="damage", day="2026-12-02", effect="Holy Fire hits harder."),
            rec("warrior", ["WARRIOR"], mechanic="damage", effect="Mind Blast is a warrior word here."))
    from wowstats import classguide

    monkeypatch.setattr(classguide, "taught",
                        lambda cls, level, race=None, faction=None, have=None: [{"name": "Mind Blast"}] if level == 10
                        else [])
    fake = fakes.FakeStores(logs=fakes.PREP + fakes.LOGS)
    try:
        dctx = tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url), default_char=fakes.CHAR)
        own = tools.call(dctx, "rules_in_force", {})  # the level 14 priest
        assert own["char"] == fakes.CHAR and own["rules"][0]["effect"] == "Mind Blast hits harder."
        assert own["rules"][0]["yours"] is True and "yours" not in own["rules"][1]
        # Its own class asked by name: the same build.
        assert tools.call(dctx, "rules_in_force", {"class": "Priest"})["rules"][0].get("yours") is True
        # Another class: that class's list, no character, no `yours`.
        other = tools.call(dctx, "rules_in_force", {"class": "Warrior"})
        assert "char" not in other and not any(r.get("yours") for r in other["rules"])
    finally:
        fake.close()


# ------------------------------------------------------------------ KB as facts (PR 1, owner 2026-12-07)


def test_a_change_gets_its_subject_from_its_own_fields():
    """Code, never a model: the talent or spell an effect names (a possessive too), else the spec or class; for
    every class a dungeon (a wing as the notes say it) or the system its mechanic says."""
    assert balance.resolve(["PRIEST"], [], "Shadow Weaving gives 3% a stack.", "damage") == ("talent:15257", [])
    assert balance.resolve(["PALADIN"], [], "Holy Shock's base heal is bigger.", "healing")[0].startswith("talent:")
    assert balance.resolve(["PRIEST"], [], "Mind Blast hits harder.", "damage")[0] == "spell:8092"
    assert balance.resolve(["PRIEST"], ["Shadow"], "Something new.", "other") == ("class:PRIEST/Shadow", [])
    assert balance.resolve([], [], "Upper Blackrock Spire enemies hit as intended.", "enemy_health")[0] == \
        "dungeon:1583:Upper"
    assert balance.resolve([], [], "Drinks restore 25% more mana.", "mana") == ("game:consumables", [])
    assert balance.attribute_of("cooldowns", "3 min", "2 min") == "cooldown"
    assert balance.attribute_of("cooldowns") == "effect"  # no value published: a behaviour line


def test_the_block_carries_only_the_characters_own_changes(records):
    """A talent with no points, or a spell the trainer hasn't taught by the level, stays out of the answers'
    block and the brief; the class's, the spec's and everyone's stay in. The rules_in_force tool lists all."""
    records(rec("weaving", ["PRIEST"], subject="talent:15257", effect="Shadow Weaving gives more."),
            rec("blast", ["PRIEST"], subject="spell:8092", effect="Mind Blast hits harder."),
            rec("fire", ["PRIEST"], subject="spell:14914", effect="Holy Fire hits harder."),
            rec("poisons", ["ROGUE"], subject="spell:2835", also=["spell:8687"], effect="Poisons hit harder."),
            rec("class", ["PRIEST"], effect="Priests are tougher."), rec("everyone", effect="Enemies hit harder."))
    def said(*a, **kw):
        return set(effects(balance.block(*a, **kw)))
    no_weaving = balance.build_of(build_answer(Shadow_Weaving=0))
    assert said("PRIEST", "Shadow", 12, build=no_weaving) == {"Mind Blast hits harder.", "Priests are tougher.",
                                                               "Enemies hit harder."}
    with_weaving = balance.build_of(build_answer(Shadow_Weaving=2))
    assert "Shadow Weaving gives more." in said("PRIEST", "Shadow", 12, build=with_weaving)
    assert "Holy Fire hits harder." in said("PRIEST", "Shadow", 20, build=no_weaving)
    # No build read: a talent of the spec's tree is kept from the level its tier opens (15), another tree's isn't;
    # no level: every spell.
    assert "Shadow Weaving gives more." in said("PRIEST", "Shadow", 15)
    assert "Shadow Weaving gives more." not in said("PRIEST", "Shadow", 12)
    assert "Shadow Weaving gives more." not in said("PRIEST", "Holy", 15)
    assert "Holy Fire hits harder." in said("PRIEST", None, None)
    # A spell change counts on any spell it names, a rank's numeral aside: Instant Poison II (28) before Deadly
    # Poison (30).
    assert balance.resolve(["ROGUE"], [], "Deadly Poison +35%, Instant Poison +20%.", "damage") == (
        "spell:2835", ["spell:8687"])
    assert "Poisons hit harder." in said("ROGUE", None, 28) and "Poisons hit harder." not in said("ROGUE", None, 26)
    assert len(balance.listing("PRIEST", "Shadow", 12)["rules"]) == 5  # the full list: every priest's and everyone's


def test_a_low_level_block_leaves_out_content_above_its_level(records):
    """A level-1 character's block holds no raid's or level-55 dungeon's change and no talent its tier doesn't
    open; its class's changes and the world's stay at every level, a dungeon beside a raid too. The count of
    what was left out rides along; the rules_in_force tool keeps every row."""
    records(rec("raidloot", effect="Late raid boss loot gets a modest item-level increase."),
            rec("spire", effect="Three Blackrock Spire bosses reclassified as Elite."),
            rec("bop", effect="Bind-on-Pickup loot from a dungeon or raid boss goes to those present."),
            rec("drinks", effect="Drinks restore 25% more mana."),
            rec("hunters", ["HUNTER"], effect="All Hunter specs deal less damage."),
            rec("bolt", ["HUNTER"], effect="Hunter pets resist Shadow Bolt."),
            rec("lonewolf", ["HUNTER"], subject="talent:415370", effect="Lone Wolf: 15% more damage."))
    low = set(effects(balance.block("HUNTER", None, 1)))
    assert low == {"Bind-on-Pickup loot from a dungeon or raid boss goes to those present.",
                   "Drinks restore 25% more mana.", "All Hunter specs deal less damage.",
                   "Hunter pets resist Shadow Bolt."}
    assert balance.block("HUNTER", None, 1)["beyond_level"]["n"] == 3
    top = balance.block("HUNTER", None, 60)
    assert len(effects(top)) == 7 and "beyond_level" not in top
    assert "Three Blackrock Spire bosses reclassified as Elite." in effects(balance.block("HUNTER", None, 55))
    assert len(balance.listing("HUNTER", None, 1)["rules"]) == 7


def test_a_row_closes_only_by_a_newer_rows_supersedes_and_moves_to_the_history():
    first = statement(id="refresh-2026-12-02:stamina", **{"class": "PRIEST"})
    first["balance"] = {"mechanic": "health", "modes": ["pve", "pvp"], "levels": None, "old": "10 health",
                        "new": "15 health", "effective": "2026-12-01", "effect": "Stamina gives more health."}
    doc, hist, closed, refused = {"records": []}, {"closed": True, "records": []}, [], []
    assert balancechange.promote(doc, first, hist, closed, refused)
    # The same subject and attribute with a new value, naming nothing: refused and listed, the open row stays.
    again = dict(first, id="refresh-2026-12-09:stamina", balance={**first["balance"], "old": "15 health",
                                                                  "new": "12 health", "effective": "2026-12-09"})
    assert not balancechange.promote(doc, again, hist, closed, refused)
    assert len(doc["records"]) == 1 and "supersedes" in refused[0] and not hist["records"]
    # Naming the statement the open row came from: that row closes on the new row's day and leaves the open file.
    assert balancechange.promote(doc, dict(again, supersedes=first["id"]), hist, closed, refused)
    assert [r["new"] for r in doc["records"]] == ["12 health"] and closed == [f"balance:2026-12-01:{'refresh-2026-12-02-stamina'}"]
    assert doc["records"][0]["supersedes"] == closed[0]
    assert hist["records"][0]["valid_until"] == "2026-12-09" and hist["records"][0]["id"] == closed[0]
    assert kbcheck.check_file(doc, ALLOW) == [] and kbcheck.check_file(hist, ALLOW) == []


def test_the_history_never_reaches_an_answer(records):
    old = {**rec("old", ["PRIEST"], effect="The old rule."), "valid_until": "2026-12-05"}
    api.put_document("balance-history.json", {"closed": True, "records": [old]})
    records(rec("new", ["PRIEST"], day="2026-12-05", effect="The new rule.", supersedes=old["id"]))
    assert effects(balance.block("PRIEST", None, 30)) == ["The new rule."]
    assert [r["effect"] for r in balance.listing("PRIEST")["rules"]] == ["The new rule."]
    assert [r["effect"] for r in balance.history()] == ["The old rule."]


def test_the_validator_refuses_what_a_fact_row_cannot_be():
    def errs(**kw):
        return " | ".join(balance.problems({**rec("x", ["PRIEST"]), **kw}, ALLOW))

    assert errs() == ""
    assert "doesn't resolve" in errs(subject="spell:999999999")
    assert "doesn't resolve" in errs(subject="game:weather")
    assert "not of the row's classes" in errs(subject="spell:2835")  # a rogue spell on a priest row
    assert "vocabulary" in errs(attribute="threat")
    assert "no quote" in errs(quote="")
    assert "words" in errs(quote=" ".join(["word"] * 16))
    # The file: one open row per (subject, attribute, applies_to), no closed row among the open ones.
    a, b = rec("a", ["PRIEST"], mechanic="damage", new="+10%"), rec("b", ["PRIEST"], mechanic="damage", new="+20%")
    assert any("second open row" in e for e in kbcheck.check_file({"records": [a, b]}, ALLOW))
    assert any("history" in e for e in kbcheck.check_file({"records": [{**a, "valid_until": "2026-12-09"}]}, ALLOW))
    assert any("without valid_until" in e for e in kbcheck.check_file({"closed": True, "records": [a]}, ALLOW))
    # Two behaviour lines on one subject are both in force (an `effect` row keys on its line).
    c, d = rec("c", ["PRIEST"], effect="One fix."), rec("d", ["PRIEST"], effect="Another fix.")
    assert kbcheck.check_file({"records": [c, d]}, ALLOW) == []


def test_the_brief_reads_the_spec_and_talents_the_data_has():
    """Through the semantic layer's state (no SQL of its own): the demo priest's WoWSims build."""
    from tests import degraded as D
    from wowstats import route
    from wowstats.analysis import lanes, prep, semantic

    db = prep.build(D.rows_for("full", short=True), D.CHAR, route.reference())
    layer, ro = semantic.local(db)
    spec, build = lanes.talent_build(layer, ro, "PRIEST")
    assert spec == "Shadow" and build["Shadow Weaving"] == (3, 3) and build["Silence"] == (1, 1)
    assert any(rank == 0 for rank, _ in build.values())  # every talent of the class, 0 where it has none
    assert lanes.talent_build(layer, ro, None) == (None, None)
