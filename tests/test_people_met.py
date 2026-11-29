"""The people met, after #393 read an old shipper's short-key rows as the
character's (regression check against v0.13.5, 2026-11-29). Shipper 0.13.5
filed the combat log's sightings (wow-player, context "combat", the name
cut at its first hyphen) under the first name alone. Read as the
character's, they put every name the combat log saw nearby in the People
list (353 to 479 on the owner's data) and in the newest session (8 to
130). A name seen in a fight is not someone met, and a bare name that is
the same person as a name with a realm is one person."""

from __future__ import annotations

from datetime import timedelta

import pytest

from tests import degraded as D
from wowstats import ui
from wowstats.stores import parse_t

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
    # Nobody new: the fight names are not people met, the bare groupmate is the one already met.
    assert total == before[0]
    assert newest == sorted({*before[1], met[0]})
    assert not {"Strangerone", "Strangertwo", met[0].split("-")[0]} & set(newest)
