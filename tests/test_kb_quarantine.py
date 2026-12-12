"""The refresh lands what passes and holds back what fails (2026-12-10, #757/#758): a KB row whose subject an
upstream release dropped is held in data/kb/quarantine.json (tools/kb/quarantine.py), a ForeverDB field the
readers only fall back on may go, an unknown format keeps the previous data of that kind alone
(tools/kb/gates.py kind_run), and the bot stops only for a person's decision."""

from __future__ import annotations

import copy
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "kb"))

import gates  # noqa: E402
import quarantine  # noqa: E402
import watch  # noqa: E402

from wowstats import kbrows  # noqa: E402
from wowstats.analysis import kbschema  # noqa: E402

# What forever-db 2026.12.1 removed (its corrections/quests.json: `remove`), and the rows #758 named.
GONE = {"quest:7848", "quest:9008", "quest:8999", "quest:8905"}
NAMED = {"dungeons:KB-50:10:4", "dungeons:KB-50:11:3", "levelling:official-2403040-1:26:n1",
         "raids-endgame:KB-10:12:2", "raids-endgame:KB-12:11:4", "raids-endgame:KB-10:12:n1",
         "raids-endgame:KB-12:11:n1"}


def without(monkeypatch, gone: set[str]) -> None:
    """The resolver as it is on a release that dropped `gone`."""
    real = kbrows.subject_info
    monkeypatch.setattr(kbrows, "subject_info", lambda s: None if str(s) in gone else real(s))


def back(monkeypatch, gone: set[str]) -> None:
    """The resolver as it is once a release brings `gone` back."""
    monkeypatch.undo()
    real = kbrows.subject_info
    monkeypatch.setattr(kbrows, "subject_info", lambda s: {"kind": "quest", "name": s} if str(s) in gone else real(s))


# The rows the refresh held on 2026-12-10, as they were (data/kb/quarantine.json then). Since #797's fix
# the shipped quarantine is empty: the Valthalak rows were rewritten on Forever's own quests and the four
# on Attunement to the Core dropped, so the replay uses this copy.
HELD_758 = ROOT / "tests" / "data" / "kb-quarantine-758.json"


def kb_copy(tmp_path: Path) -> Path:
    """data/kb as it was before anything was held: the shipped lanes with #758's held rows put back as they
    were (a rewritten row of the same id leaves the lane first)."""
    kb = tmp_path / "kb"
    shutil.copytree(ROOT / "data" / "kb" / "research", kb / "research")
    for n in ("research-history.json", "balance.json", "balance-history.json", "sources.json"):
        shutil.copy(ROOT / "data" / "kb" / n, kb / n)
    for e in quarantine.load(ROOT / "data" / "kb")["rows"] + json.loads(
            HELD_758.read_text())["rows"]:
        p = kb / e["file"]
        doc = json.loads(p.read_text())
        doc[e["key"]] = [r for r in doc.get(e["key"]) or [] if r.get("id") != e["id"]] + [e["row"]]
        if e.get("group") and isinstance(doc.get("groups"), dict):
            doc["groups"].setdefault(e["row"].get("statement"), e["group"])
        p.write_text(quarantine.dumps(doc))
    return kb


def test_the_quests_forever_db_dropped_hold_their_rows_and_the_lanes_pass(tmp_path, monkeypatch):
    """#758 replayed on main's KB: the seven rows on Attunement to the Core and the Classic copies of Lord
    Valthalak's chain move out whole; every lane passes its schema again; nothing else moves."""
    kb = kb_copy(tmp_path)
    before = {p.name: json.loads(p.read_text()) for p in (kb / "research").glob("*.json")}
    without(monkeypatch, GONE)
    got = quarantine.run(kb, today="2026-12-10")
    assert {e["id"] for e in got["held"]} >= NAMED and got["restored"] == []
    allow = kbschema.load_allow(ROOT / "data" / "kb" / "sources.json")
    for p in (kb / "research").glob("*.json"):
        assert kbschema.check_file(json.loads(p.read_text()), allow) == [], p.name
    held = json.loads((kb / "quarantine.json").read_text())["rows"]
    assert {e["id"] for e in held} >= NAMED and all(e["since"] == "2026-12-10" and e["group"] for e in held)
    # Moved whole: the lane's rows minus the held ones, the held ones byte for byte.
    for e in held:
        lane = before[Path(e["file"]).name]
        assert e["row"] in lane[e["key"]]
    left = sum(len(json.loads(p.read_text()).get(k) or []) for p in (kb / "research").glob("*.json")
               for k in ("facts", "notes"))
    assert left == sum(len(d.get(k) or []) for d in before.values() for k in ("facts", "notes")) - len(
        [e for e in held if e["file"].startswith("research/") and e["file"] != "research/research-history.json"])
    # A second run on the same data moves nothing.
    again = quarantine.run(kb, today="2026-12-11")
    assert again["held"] == [] and len(again["kept"]) == len(held)
    assert {e["since"] for e in json.loads((kb / "quarantine.json").read_text())["rows"]} == {"2026-12-10"}


def test_a_held_row_goes_back_when_its_subject_resolves_again(tmp_path, monkeypatch):
    kb = kb_copy(tmp_path)
    lane = kb / "research" / "raids-endgame.json"
    was = lane.read_text()
    without(monkeypatch, GONE)
    held = quarantine.run(kb)["held"]
    back(monkeypatch, GONE)
    got = quarantine.run(kb)
    assert {e["id"] for e in got["restored"]} == NAMED
    assert {e["id"] for e in json.loads((kb / "quarantine.json").read_text())["rows"]} == {
        e["id"] for e in held if e["id"] not in NAMED}
    doc, old = json.loads(lane.read_text()), json.loads(was)
    for k in ("facts", "notes"):
        assert sorted(json.dumps(r, sort_keys=True) for r in doc[k]) == sorted(json.dumps(r, sort_keys=True)
                                                                              for r in old[k])


def files_of(kb: Path) -> dict:
    out = {f"research/{p.name}": json.loads(p.read_text()) for p in (kb / "research").glob("*.json")}
    if (kb / "quarantine.json").exists():
        out["quarantine.json"] = json.loads((kb / "quarantine.json").read_text())
    return out


def test_the_gates_take_a_held_row_as_known_and_refuse_one_written_there(tmp_path, monkeypatch):
    kb = kb_copy(tmp_path)
    base = files_of(kb)
    without(monkeypatch, GONE)
    quarantine.run(kb)
    head = files_of(kb)
    refused, n = gates.quarantine_gate(base, head)
    assert refused == [] and n >= len(NAMED)
    # A held row is its lane's on main: no new text for the licence or label gates.
    assert gates.licence_gate(base, head, {}) == ([], 0)
    allow = kbschema.load_allow(ROOT / "data" / "kb" / "sources.json")
    assert gates.label_gate(base, head, allow, {}) == [] and gates.schema_gate(head, allow) == []
    # Written there, not moved: refused (it would go back to its lane unchecked).
    forged = copy.deepcopy(head)
    forged["quarantine.json"]["rows"][0]["row"]["effect"] = "Something no source said."
    refused, _ = gates.quarantine_gate(base, forged)
    assert refused and "not a row of main as it is" in refused[0]
    # Its subject resolves again: back to the lane, refused until it is.
    back(monkeypatch, GONE)
    refused, _ = gates.quarantine_gate(base, head)
    assert len([r for r in refused if "resolves again" in r]) == len(NAMED)


def test_the_held_rows_keep_one_issue_that_closes_when_none_is_left(tmp_path, monkeypatch):
    class GH:
        def __init__(self):
            self.issues = {}

        def find_issue(self, marker, label):
            return next((n for n, i in self.issues.items() if i["open"] and marker in i["body"]), None)

        def create_issue(self, title, body, labels):
            self.issues[len(self.issues) + 1] = {"title": title, "body": body, "open": True}

        def edit_issue(self, n, title, body):
            self.issues[n].update(title=title, body=body)

        def close_issue(self, n, comment):
            self.issues[n]["open"] = False

    kb = kb_copy(tmp_path)
    gh = GH()
    monkeypatch.delenv("KB_ISSUES_OUT", raising=False)
    assert watch.quarantine_issue(gh, kb) == "none"
    without(monkeypatch, GONE)
    quarantine.run(kb)
    assert watch.quarantine_issue(gh, kb) == "opened"
    body = gh.issues[1]["body"]
    assert all(i in body for i in NAMED) and "What a person decides" in body
    back(monkeypatch, GONE)
    if quarantine.run(kb)["kept"]:
        pytest.skip("rows the shipped data still holds back")
    assert watch.quarantine_issue(gh, kb) == "closed" and not gh.issues[1]["open"]


# ---------------------------------------------------------------- ForeverDB.net's format


FDB = json.loads((ROOT / "data" / "foreverdb" / "item-sources.json").read_text(encoding="utf-8"))


def test_givers_dropped_upstream_are_said_not_refused():
    """ForeverDB.net 2026-12-10.98c919b9: quest sources with `giver` went from 1650 to 0 (GearSources.lua's
    quest source lost its four giver fields, its format comments unchanged). The giver only zones a quest
    forever-db lacks, as a last resort: the gate lands it and says so. A field the readers need (a drop's kill
    count, the 2026-11-29 empty Loot.lua) still refuses."""
    was = copy.deepcopy(FDB)
    if not gates.fdb_fields_gone(was, {}):  # the shipped data has no giver left: one as it was before
        q = next(x for e in was["items"].values() for x in e["sources"] if x["kind"] == "quest")
        q["giver"] = {"map": 1426, "x": 22.6, "y": 71.4, "label": "k"}
    gone = copy.deepcopy(was)
    for e in gone["items"].values():
        for x in e["sources"]:
            x.pop("giver", None)
    assert gates.fdb_emptied(was, gone) == []
    assert gates.fdb_fields_gone(was, gone) == ["quest.giver"]
    for e in gone["items"].values():
        for x in e["sources"]:
            x.pop("kills", None)
    assert any("`kills` went from" in r for r in gates.fdb_emptied(was, gone))


def test_a_quest_source_of_an_unknown_shape_is_refused_before_anything_is_written():
    fdb = watch.foreverdb()
    six = fdb.source_of(["q", "183", "The Boar Hunter", "1", "a", "s"], 1, {})
    assert six["quest"] == 183 and "giver" not in six
    ten = fdb.source_of(["q", "183", "The Boar Hunter", "1", "a", "s", "1426", "22.6", "71.4", "k"], 1, {})
    assert ten["giver"] == {"map": 1426, "x": 22.6, "y": 71.4, "label": "k"}
    with pytest.raises(fdb.Refused, match="7 fields"):
        fdb.source_of(["q", "183", "The Boar Hunter", "1", "a", "s", "1426"], 1, {})


# ---------------------------------------------------------------- one kind never stops the others


def test_a_kind_the_gates_refuse_gets_its_reason_and_the_others_keep_theirs(tmp_path):
    why = tmp_path / "why.json"
    why.write_text(json.dumps({"polestar": "its licence changed"}))
    gates.note_why(str(why), "foreverdb", ["foreverdb: quest sources with `kills` went from 729 to 0"])
    gates.note_why(str(why), "polestar", ["schema: x"])
    got = json.loads(why.read_text())
    assert got["polestar"] == "its licence changed"
    assert got["foreverdb"].startswith("A shrink guard") and "previous data stays pinned" in got["foreverdb"]
    assert watch.decision(got["foreverdb"]).startswith("Whether upstream")


def test_every_kind_is_held_and_gated_before_its_commit():
    """tools/kb/versions.sh: each kind's exports are followed by the hold (before its test data and golden
    characters are regenerated) and its own gates (before its commit), so one kind's refusal is that kind's."""
    sh = (ROOT / "tools" / "kb" / "versions.sh").read_text()
    for kind, subject in (("polestar", "Polestar $tag"), ("forever-db", "forever-db ${fdb_tag"),
                          ("client-build", "Client build"), ("foreverdb", "ForeverDB.net data"),
                          ("rebuild", "Data rebuild")):
        chain = sh[:sh.index(f'commit "{subject}')]
        chain = chain[chain.rindex("\nif ") if kind != "polestar" else chain.rindex("if checkout"):]
        assert "hold" in chain and f"lanegate {kind}" in chain, kind
        assert chain.index("hold") < chain.index(f"lanegate {kind}"), kind
        if "regen" in chain:
            assert chain.index("hold") < chain.index("regen"), kind
    assert re.search(r'quarantine\.py --summary "\$tmp/kb-quarantine\.md"', sh)
