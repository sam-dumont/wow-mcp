"""Every bundled set of Forever client tables is at the build the KB watch took (data/kb/watch.json).

2026-12-10: data_status said zones and spells 1.60.1.71346, items and crafting 1.60.1.71139. The crafting export
read data/game-items.json's build (a manual export) instead of the watched one, so the client-build kind reran it
at the old build; the 8 December reagent cuts, hotfixes wago.tools never shows, were in neither. A file that
falls behind now fails here, whichever export it comes from: the daily ones move with the watch's client-build
kind (tools/kb/rebuild.py), the ones that read a game client's hotfix cache (game-items, item-sets,
client-hotfixes) are rerun by hand with the client logged in at that build.
"""
import json
import re
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
WATCHED = json.loads((DATA / "kb" / "watch.json").read_text(encoding="utf-8"))["client_build"]["known"]

# file -> where its client tables' builds are (a hotfix cache's as a bare number)
CLIENT = {
    "class-reference.json": [("source", "client", "build")],
    "spell-cooldowns.json": [("source", "client", "build")],
    "spell-costs.json": [("source", "client", "build")],
    "forever-reference.json": [("source", "client_tables", "build")],
    "craft-reference.json": [("source", "client_tables", "build"), ("source", "client_tables", "hotfix_cache", "build")],
    "travel-reference.json": [("source", "client_tables", "build")],
    "game-items.json": [("source", "build"), ("source", "hotfix_cache", "build"), ("source", "gates", "build"),
                        ("source", "bind", "build")],
    "item-sets.json": [("source", "build"), ("source", "hotfix_cache", "build")],
    "client-hotfixes.json": [("source", "build")],
}
# Files naming a build that are not the watched client's tables, and why.
OTHER = {
    "battlenet-look.json": "Battle.net's look ids, pinned at a retail and a Forever build (manual)",
    "foreverdb-weights.json": "ForeverDB.net's data, at the build ForeverDB read",
    "foreverdb/item-sources.json": "ForeverDB.net's data, at the build ForeverDB read",
    "item-effects.json": "a WoWSims simulation at game-items' build of its day: hours to rerun, its --check says "
                         "what moved since",
    "level-weights.json": "a weights fit, at the client build of its day",
    "trainers-reference.json": "Polestar's pinned v0.4.3.1 notes and the build they name",
    "gear-reference.json": "the Codex's version string",
    "dungeons/quests.json": "forever-db's client build, as the release names it",
}
# data/kb/: the knowledge base (its text cites builds) and the watch itself, never client tables.


def _get(doc, path):
    for k in path:
        doc = doc.get(k) if isinstance(doc, dict) else None
    return doc


def test_every_client_table_is_at_the_watched_build():
    wrong = []
    for name, paths in CLIENT.items():
        doc = json.loads((DATA / name).read_text(encoding="utf-8"))
        for path in paths:
            got = _get(doc, path)
            want = WATCHED if not isinstance(got, int) else int(WATCHED.rsplit(".", 1)[-1])
            if got != want:
                wrong.append(f"{name} {'.'.join(path)}: {got}")
    assert not wrong, f"not at the watched build {WATCHED} (tools/kb/rebuild.py list says how to rerun): {wrong}"


def test_every_file_naming_a_build_is_classified():
    """A new file with client tables joins CLIENT (or OTHER, with its reason): none slips past the check."""
    named = {str(p.relative_to(DATA)) for p in DATA.rglob("*.json") if p.relative_to(DATA).parts[0] != "kb"
             and re.search(r'"wowf"|\b1\.60\.1\.\d{5}\b', p.read_text(encoding="utf-8", errors="replace"))}
    assert named - CLIENT.keys() - OTHER.keys() == set()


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
