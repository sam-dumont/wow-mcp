"""The people met. One person is one row whatever named them, and a day
counts whichever source saw them (owner, 2026-11-30, on a People section
that said "382 players crossed your path, none of them twice yet" after
three weeks of play: "shows nothing ???").

The list read Polestar's version probe (a player once a week) and
ForeverDB_Helper's groupmates, and left the combat log's sightings out: on
the owner's rows 381 names and nobody on two days, while the log named 1,706
players a day. Now the log counts.

What a shipper up to 0.13.5 stored of the log does not: it cut every name
at its first hyphen and filed the rows under the character's first name
(sam-dumont/wow-mcp#393 reads them as the character's). On Forever a first name is shared, so
those rows are nobody's day. Read as "the one surnamed player with that
first name", 11 of 37 on the owner's data were somebody else, and they made
11 of 30 regulars. A session's own list (the journal) keeps to the people
met: a busy zone is hundreds of names in the log."""

from __future__ import annotations

from datetime import timedelta

import pytest

from tests import degraded as D
from wow_forever_coach import ui, views
from wow_forever_coach.mcp import tools
from wow_forever_coach.stores import parse_t

pytestmark = pytest.mark.usefixtures("demo_clock")
FIRST = D.CHAR.split("-")[0]


def app(tmp, rows):
    stores, vl = D.store_env("sqlite", rows, tmp)
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", **stores, "MODEL3D": "off", "HOME": str(tmp),
           "ANALYSIS_STATE_DIR": str(tmp), "WOW_ITEMS": "off"}
    return ui.App(env), vl


def seen(tmp, rows):
    a, vl = app(tmp, rows)
    try:
        a.views.chars()  # the page lists the characters first: that read learns the short keys
        people = a.people(D.CHAR)["players"]
        newest = [p["player"] for p in a.journal(D.CHAR)["sessions"][0]["players"]]
        return people["total"], sorted(newest)
    finally:
        vl.close()


def test_combat_log_names_and_bare_names_are_not_more_people(tmp_path):
    rows = D.rows_for("full", short=True)
    met = sorted({r["player"] for r in rows if r.get("feed") == "wow-player"})
    last = max(parse_t(r["_time"]) for r in rows if r.get("char") == D.CHAR and r.get("feed") == "wow-recorder")
    at = (last - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    # An old shipper's combat log sightings: under the first name, the names cut, context "combat";
    # one of them is a player already met, by the first part of the name.
    old = [{"_time": at, "feed": "wow-player", "char": FIRST, "source_id": f"player:combatlog:{FIRST}:{p}:1",
            "player": p, "context": "combat", "source": "combatlog", "_msg": f"combat {p}"}
           for p in ("Strangerone", "Strangertwo", met[0].split("-")[0])]
    # The same bare name seen grouped (a groupmate is met): one person with its name and realm.
    old.append({**old[2], "context": "grouped", "source_id": f"player:combatlog:{FIRST}:{old[2]['player']}:2"})
    before = seen(tmp_path / "a", rows)
    total, newest = seen(tmp_path / "b", rows + old)
    # Nobody new: first names alone are nobody (the bare groupmate is the one the journal already has).
    assert total == before[0]
    assert newest == sorted({*before[1], met[0]})
    assert not {"Strangerone", "Strangertwo", met[0].split("-")[0]} & set(newest)


ME = "Testpriest-Fixture"
DAY = "2026-11-{:02d}T00:00:00Z".format


def day_row(player, context, source, day, n=1, char=ME):
    return {"char": char, "player": player, "context": context, "source": source, "_time": DAY(day), "n": str(n)}


# Three sources over three weeks. Wendra: probed on the 12th, in the log on the 29th and 30th.
# Fallowmere: in the log on two days, nothing else. Ostrik: a groupmate once. Jessamy: probed once.
SEEN = [
    day_row("Wendra-Highmoor", "seen", "polestar-probe", 12),
    day_row("Wendra-Highmoor", "combat", "combatlog", 29, 4),
    day_row("Wendra-Highmoor", "combat", "combatlog", 30, 2),
    day_row("Fallowmere-Pike", "combat", "combatlog", 29),
    day_row("Fallowmere-Pike", "combat", "combatlog", 30, 3),
    day_row("Ostrik-Fernhollow", "grouped", "foreverdb-helper", 24),
    day_row("Jessamy-Larkspur", "seen", "polestar-probe", 13),
    day_row(ME, "combat", "combatlog", 30),  # the character itself is not someone met
]
# An old shipper's rows, under the first name: "Wendra" on the 28th was another Wendra, "Thornby" has no namesake.
CUT = [day_row("Wendra", "combat", "combatlog", 28, 5, char="Testpriest"),
       day_row("Thornby", "combat", "combatlog", 28, 2, char="Testpriest"),
       day_row("Thornby", "combat", "combatlog", 29, 1, char="Testpriest")]
INFO = [{"player": p, "last_seen": DAY(d)} for p, d in (("Wendra-Highmoor", 30), ("Fallowmere-Pike", 30),
                                                         ("Ostrik-Fernhollow", 24), ("Jessamy-Larkspur", 13))]


def test_a_day_in_the_combat_log_is_a_day_seen_whatever_else_named_them():
    got = views.build_players(ME, INFO, SEEN)
    assert (got["total"], got["recurring_total"], got["once"]) == (4, 2, 2)
    wendra, fallow = got["recurring"]
    assert (wendra["player"], wendra["days"], wendra["day_list"]) == (
        "Wendra-Highmoor", 3, ["2026-11-12", "2026-11-29", "2026-11-30"])
    assert wendra["contexts"] == {"combat": 6, "seen": 1}  # one row, both sources in it
    assert (fallow["player"], fallow["days"], fallow["contexts"]) == ("Fallowmere-Pike", 2, {"combat": 4})
    # What named them, the one that sees a person day after day first, with what each can see.
    assert [(s["source"], s["players"], s["first_day"], s["last_day"]) for s in got["sources"]] == [
        ("combatlog", 2, "2026-11-29", "2026-11-30"), ("foreverdb-helper", 1, "2026-11-24", "2026-11-24"),
        ("polestar-probe", 2, "2026-11-12", "2026-11-13")]
    assert all(s["name"] and s["sees"] for s in got["sources"]) and "once a week" in got["sources"][2]["sees"]


def test_first_names_an_old_shipper_cut_are_nobodys_day():
    plain, got = views.build_players(ME, INFO, SEEN), views.build_players(ME, INFO, SEEN + CUT)
    # Nobody new and no day more: not for the namesake, not for a first name on two days.
    assert {k: got[k] for k in ("total", "recurring_total", "once", "recurring")} == {
        k: plain[k] for k in ("total", "recurring_total", "once", "recurring")}
    # Said, not dropped in silence: on the combat log's line.
    left = got["sources"][0]["uncounted"]
    assert (got["sources"][0]["source"], left["sightings"], left["first_day"], left["last_day"]) == (
        "combatlog", 8, "2026-11-28", "2026-11-29")
    assert "uncounted" not in plain["sources"][0]
    # With nothing else from the log, its line is there for them alone.
    only = views.build_players(ME, INFO, [r for r in SEEN if r["source"] != "combatlog"] + CUT)["sources"][0]
    assert (only["source"], only["players"], only["first_day"], only["uncounted"]["sightings"]) == (
        "combatlog", 0, None, 8)


def test_whole_names_from_a_log_read_again_replace_the_first_names():
    # The newer shipper read the log of the 28th again: its Wendra was another one, Thornby has a surname.
    # The log of the 29th is gone: that day's first name stays apart, and said.
    again = [day_row("Wendra-Other", "combat", "combatlog", 28, 5), day_row("Thornby-Mudfoot", "combat", "combatlog", 28, 2)]
    plain, got = views.build_players(ME, INFO, SEEN), views.build_players(ME, INFO, SEEN + CUT + again)
    assert (got["total"], got["recurring"]) == (plain["total"] + 2, plain["recurring"])  # two people more, nobody twice
    left = got["sources"][0]["uncounted"]
    assert (left["sightings"], left["first_day"], left["last_day"]) == (1, "2026-11-29", "2026-11-29")
    # Every cut day read again: nothing is left to say.
    all_again = [*again, day_row("Thornby-Mudfoot", "combat", "combatlog", 29)]
    done = views.build_players(ME, INFO, SEEN + CUT + all_again)
    assert "uncounted" not in done["sources"][0]
    assert [p["player"] for p in done["recurring"]] == ["Wendra-Highmoor", "Fallowmere-Pike", "Thornby-Mudfoot"]


class Rows:
    """A store that answers the players tool's two reads."""

    def __init__(self, days):
        self.days, self.asked = days, []

    def logs(self, query, start=None, end=None, limit=None):
        self.asked.append(query)
        return list(self.days) if "count_uniq(source_id) as n" in query else list(INFO)


def test_the_players_tool_and_the_page_count_the_same_people():
    store = Rows(SEEN + CUT)
    tool = tools.t_players(tools.Ctx(store=store), {"char": ME})
    page = views.build_players(ME, INFO, SEEN + CUT)
    assert (tool["total"], tool["met_once"]) == (page["total"], page["once"])
    assert [(p["player"], p["days"], p["contexts"]) for p in tool["players"][:2]] == [
        (p["player"], p["days"], p["contexts"]) for p in page["recurring"]]
    assert tool["sources"] == page["sources"]
    # It asks for every sighting, the combat log's too, and for the old shipper's rows to set them apart.
    asked = next(q for q in store.asked if "count_uniq(source_id) as n" in q)
    assert 'context:="combat"' not in asked and 'char:in("Testpriest-Fixture", "Testpriest")' in asked
