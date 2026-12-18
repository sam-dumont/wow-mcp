import pytest

from wow_forever_coach.analysis import prep, routeadvice, semantic, served, statefiles
from wow_forever_coach.plan import facts
from wow_forever_coach.route import Reference


@pytest.mark.parametrize("old_zone,old_subzone,new_zone,step,title,old_direction", [
    ("Stranglethorn Vale", "Wild Shore", "Searing Gorge", 19, "Golems and elementals",
     "Solo questing on the Wild Shore and the following route."),
    ("Riverglades", "Powderfuse Port", "Riverglades", 76, "Gronok's Key",
     "Open the Riverglades guide at step 61."),
])
def test_saved_route_yields_to_the_current_pointer(monkeypatch, old_zone, old_subzone, new_zone, step, title,
                                                   old_direction):
    guide = "forever/alliance/current"
    old_guide = guide if old_zone == new_zone else "forever/alliance/old"
    guides = {old_guide: {"title": old_zone, "steps": [[61, 20, f"{old_subzone}: quest here"]]}}
    latest = guides.setdefault(guide, {"steps": []})
    latest["title"] = new_zone
    latest["steps"].append([step, 20, title])
    ref = Reference(available=True, guides=guides)
    db = prep.build([], "Example", ref)
    db.executemany("INSERT INTO records(t,rec_id,zone,subzone,kind,guide,step) VALUES (?,?,?,?,?,?,?)", [
        (1, 1, old_zone, None, "step", old_guide, 61),
        (2, 2, old_zone, "Inn", "step", "forever/lookup/pickup", 1),
        (4, 3, new_zone, "Camp", "step", guide, step),
        (5, 4, new_zone, "Camp", "step", "forever/professions/tailoring", 2),
        (6, 5, new_zone, "Camp", "step", "forever/lookup/handin", 3)])
    prep._route_steps(db, ref)
    prep._route_position(db)
    sem = semantic.local(db)
    position = facts.position(db, sem)
    assert (position["guide"], position["anchor_step"]) == (guide, step)
    state = {"as_of": "1970-01-01T00:00:04Z", "runs": [{"kind": "client", "at": "1970-01-01T00:00:03Z"}],
             "findings": {"old": {"key": "old", "text": "Recorded evidence",
                                  "action": {"next_step" if old_zone == new_zone else "where": old_direction}},
                          "train": {"key": "train", "action": {"where": "Visit a trainer in Ironforge."}}},
             "nudges": [{"text": "Follow this route", "where": old_direction, "findings": ["old"]},
                        {"text": "Train in town", "findings": ["train"]}]}
    monkeypatch.setattr(statefiles, "load_state", lambda *a: state)
    out = served.answer({}, "Example", route_for=lambda s: routeadvice.context(sem, ref, position, s))
    assert out["route_changed"] is True
    assert out["current_route"] == f"{new_zone}, step {step} ({title})"
    assert [n["text"] for n in out["nudges"]] == ["Train in town"]
    old = next(f for f in out["findings"] if f["key"] == "old")
    assert old["action"] is None and old["text"] == "Recorded evidence" and out["current_route"] in old["past"]
    assert out["on_hold"][0]["reason"] == "earlier route"
    assert state["findings"]["old"]["action"]  # reading did not change a saved finding
    db.close()
