import sqlite3

import pytest

from wowstats import analysis
from wowstats.analysis import routeadvice


@pytest.mark.parametrize("old_zone,old_subzone,new_zone,step,title,old_direction", [
    ("Stranglethorn Vale", "Wild Shore", "Searing Gorge", 19, "Golems and elementals",
     "Solo questing on the Wild Shore and the following route."),
    ("Riverglades", "Powderfuse Port", "Riverglades", 76, "Gronok's Key",
     "Open the Riverglades guide at step 61."),
])
def test_saved_route_yields_to_the_current_pointer(monkeypatch, old_zone, old_subzone, new_zone, step, title,
                                                   old_direction):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE records(t REAL, rec_id INT, zone TEXT, subzone TEXT, kind TEXT, guide TEXT, step INT)")
    db.execute("CREATE TABLE route_steps(guide TEXT, step INT, title TEXT)")
    guide = "forever/alliance/current"
    old_guide = guide if old_zone == new_zone else "forever/alliance/old"
    db.execute("INSERT INTO route_steps VALUES (?,?,?)", (old_guide, 61, f"{old_subzone}: quest here"))
    db.executemany("INSERT INTO records VALUES (?,?,?,?,?,?,?)", [
        (1, 1, old_zone, None, "step", old_guide, 61),
        (2, 2, old_zone, "Inn", "zone", None, None), (4, 3, new_zone, "Camp", "zone", None, None)])
    position = {"guide": guide, "guide_title": new_zone, "anchor_step": step, "anchor_title": title,
                "zone": new_zone, "subzone": "Camp"}
    state = {"as_of": "1970-01-01T00:00:04Z", "runs": [{"kind": "client", "at": "1970-01-01T00:00:03Z"}],
             "findings": {"old": {"key": "old", "text": "Recorded evidence",
                                  "action": {"next_step" if old_zone == new_zone else "where": old_direction}},
                          "train": {"key": "train", "action": {"where": "Visit a trainer in Ironforge."}}},
             "nudges": [{"text": "Follow this route", "where": old_direction, "findings": ["old"]},
                        {"text": "Train in town", "findings": ["train"]}]}
    monkeypatch.setattr(analysis, "load_state", lambda *a: state)
    out = analysis.answer({}, "Example", route_for=lambda s: routeadvice.context(db, position, s))
    assert out["route_changed"] is True
    assert out["current_route"] == f"{new_zone}, step {step} ({title})"
    assert [n["text"] for n in out["nudges"]] == ["Train in town"]
    old = next(f for f in out["findings"] if f["key"] == "old")
    assert old["action"] is None and old["text"] == "Recorded evidence" and out["current_route"] in old["past"]
    assert out["on_hold"][0]["reason"] == "earlier route"
    assert state["findings"]["old"]["action"]  # reading did not change a saved finding
    db.close()
