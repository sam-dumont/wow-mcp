"""Every bundled set of Forever client tables follows the build the KB watch took (data/kb/watch.json), and one
that can't is held back and said, never a red PR.

2026-12-10: data_status said zones and spells 1.60.1.71346, items and crafting 1.60.1.71139. The crafting export
read data/game-items.json's build (a manual export) instead of the watched one, so the client-build kind reran it
at the old build; the 8 December reagent cuts, hotfixes wago.tools never shows, were in neither. The daily exports
now move with the watch's client-build kind (tools/kb/rebuild.py) and must be at its build. The tables only a game
client's hotfix cache rebuilds (wowstats.dataversions.HOTFIX_CACHE_TABLES) keep their data at their own build
until a person reruns them: the rest of the update lands (#761), data_status names them in `client_build_mixed`
and the watch keeps one issue naming the export to rerun (tools/kb/watch.py lag_issue).
"""
import json
import re
import shutil
import sys
from pathlib import Path

from tests import kbtest
from wowstats import dataversions
from wowstats.kb import api

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "kb"))
import watch  # noqa: E402 - tools/kb/watch.py

DATA = Path(__file__).resolve().parents[1] / "data"
WATCHED = api.document("watch.json")["client_build"]["known"]

# The daily exports' files -> where their client tables' builds are (a hotfix cache's as a bare number).
DAILY = {
    "class-reference.json": [("source", "client", "build")],
    "spell-cooldowns.json": [("source", "client", "build")],
    "spell-costs.json": [("source", "client", "build")],
    "alt-reference.json": [("source", "client", "build")],
    "forever-reference.json": [("source", "client_tables", "build")],
    "craft-reference.json": [("source", "client_tables", "build")],
    "travel-reference.json": [("source", "client_tables", "build")],
}
CACHE = {file for file, _path, _rerun in dataversions.HOTFIX_CACHE_TABLES.values()}
# Files naming a build that are not the watched client's tables, and why.
OTHER = {
    "battlenet-look.json": "Battle.net's look ids, pinned at a retail and a Forever build (manual)",
    "foreverdb-weights.json": "ForeverDB.net's data, at the build ForeverDB read",
    "foreverdb/item-sources.json": "ForeverDB.net's data, at the build ForeverDB read",
    "farm-reference.json": "the build of the ForeverDB.net boss loot it read (data/foreverdb/item-sources.json)",
    "item-effects.json": "a WoWSims simulation at game-items' build of its day: hours to rerun, its --check says "
                         "what moved since",
    "level-weights.json": "a weights fit, at the client build of its day",
    "level-weights-judgments.json": "the ruleset's pre-patch baseline values, at the build before each rule",
    "trainers-reference.json": "Polestar's pinned v0.4.3.1 notes and the build they name",
    "gear-reference.json": "the Codex's version string",
    "dungeons/quests.json": "forever-db's client build, as the release names it",
}
# data/kb/: the knowledge base (its text cites builds) and the watch itself, never client tables.


def _get(doc, path):
    for k in path:
        doc = doc.get(k) if isinstance(doc, dict) else None
    return doc


def test_every_daily_client_table_is_at_the_watched_build():
    wrong = []
    for name, paths in DAILY.items():
        doc = json.loads((DATA / name).read_text(encoding="utf-8"))
        for path in paths:
            got = _get(doc, path)
            want = WATCHED if not isinstance(got, int) else int(WATCHED.rsplit(".", 1)[-1])
            if got != want:
                wrong.append(f"{name} {'.'.join(path)}: {got}")
    assert not wrong, f"not at the watched build {WATCHED} (the client-build kind reruns them): {wrong}"


def test_a_hotfix_cache_table_behind_the_watch_is_held_back_and_said(tmp_path):
    """The watch takes a newer build: the daily exports move, game-items and the recipe hotfixes can't without
    a client. Nothing fails; data_status and the watch's issue name what lags and the export to rerun, and the
    issue closes once they are rerun."""
    data = tmp_path / "data"
    for f in [*CACHE, "game-items.json"]:
        (data / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(DATA / f, data / f)
    newer = WATCHED.rsplit(".", 1)[0] + "." + str(int(WATCHED.rsplit(".", 1)[1]) + 1)
    w = api.document("watch.json")
    w["client_build"]["known"] = newer
    kb = kbtest.over_real(tmp_path, {"watch.json": w})
    kb.__enter__()
    lag = dataversions.lagging(data)
    assert {x["table"] for x in lag} == set(dataversions.HOTFIX_CACHE_TABLES)
    # Each held table at its own build: the watched one, or older while a person hasn't rerun it yet.
    own = {t: _get(json.loads((data / f).read_text(encoding="utf-8")), path)
           for t, (f, path, _rerun) in dataversions.HOTFIX_CACHE_TABLES.items()}
    assert all(x["build"] == own[x["table"]] and x["watched"] == newer for x in lag)
    mixed = dataversions.build(data)["client_build_mixed"]
    assert "held at their build until a person reruns them" in mixed
    assert "tools/client_hotfixes/export.py --dbcache <DBCache.bin>" in mixed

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

    gh = GH()
    assert watch.lag_issue(gh, data) == "opened"
    body = gh.issues[1]["body"]
    assert newer in body and all(x["rerun"] in body for x in lag) and "What a person does" in body
    # Rerun at the watched build (the watch at the tables' own build): nothing lags, the issue closes.
    assert len(set(own.values())) == 1
    w["client_build"]["known"] = next(iter(own.values()))
    api.put_document("watch.json", w)
    assert dataversions.lagging(data) == [] and watch.lag_issue(gh, data) == "closed"
    kb.__exit__(None, None, None)


def test_every_file_naming_a_build_is_classified():
    """A new file with client tables joins CLIENT (or OTHER, with its reason): none slips past the check."""
    named = {str(p.relative_to(DATA)) for p in DATA.rglob("*.json")
             if re.search(r'"wowf"|\b1\.60\.1\.\d{5}\b', p.read_text(encoding="utf-8", errors="replace"))}
    assert named - DAILY.keys() - CACHE - OTHER.keys() == set()


def test_the_crafting_tables_carry_the_reagent_hotfix_of_8_december():
    """The four recipes as the game showed them on 10 December 2026 (client 1.60.1.71346), on the regenerated
    file: wago.tools' SpellReagents at that build still has the old counts; the hotfix cache's rows win."""
    recipes = json.loads((DATA / "craft-reference.json").read_text(encoding="utf-8"))["recipes"]
    runecloth, thread, magenta, cerulean, pearl, leather = 14048, 8343, 249430, 249409, 7971, 249427
    assert recipes["1257482"]["name"] == "Black Sandals" and recipes["1257482"]["r"] == [
        [runecloth, 6], [thread, 4], [magenta, 6], [cerulean, 4], [pearl, 6], [leather, 4]]
    assert recipes["1257469"]["name"] == "Black Waistcord" and recipes["1257469"]["r"] == [
        [runecloth, 4], [thread, 4], [magenta, 4], [cerulean, 4], [pearl, 6]]
    # Greater Nether Essence's count went to 0: no longer a reagent.
    assert recipes["1257450"]["name"] == "Nethergeld Shoulders" and recipes["1257450"]["r"] == [
        [4339, 8], [thread, 3], [magenta, 2], [cerulean, 2], [3577, 4]]
    assert recipes["1249061"]["name"] == "Radiant Staff" and recipes["1249061"]["r"] == [
        [11178, 4], [11177, 2], [11291, 4], [11175, 4], [11176, 6], [cerulean, 2], [magenta, 2]]
