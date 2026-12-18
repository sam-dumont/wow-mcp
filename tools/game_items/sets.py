"""Writes data/item-sets.json: each item set's bonuses as World of Warcraft:
Forever's own client describes them, and each piece's share of the scored
ones, for the gear advice (wow_forever_coach.gear: a set piece's score).

The client's tables, at the build of the hotfix cache given:

- ItemSparse.ItemSet: which set an item belongs to (the hotfix rows too:
  Forever's Glory pieces, 273944-273947, are hotfix items whose set lists
  other IDs);
- ItemSet: the set's name and listed pieces (their count is the set's size);
- ItemSetSpell: the bonus spell at each piece count;
- SpellEffect: what each bonus spell does.

Forever changes all four by hotfix (Deathbone Guardian's 5 pieces: effect
1194889, -2% dodged and parried, aura 593, became 2 expertise, aura 240, at
1.60.1.71309), so the hotfix cache's rows go over the files' (same build).

A bonus scores as an item's equip line does (tools/game_items/export.py
spell_lines): "% hit" 10 rating a percent, crit 14, dodge 12, parry 15,
block 5, haste and expertise 10 (WoWSims Forever base_stats_auto_gen.go:
HasteRatingPerHastePercent, ExpertiseRatingPerExpertisePercent). Aura 240 is
a percent too: spell 30919 says it ("Reduces the chance for your attacks to
be Dodged or Parried by $m1%", 2 points). One percent on several auras
(crit with spells and attacks, attack and casting speed) is one line, its
largest. Attack power against a creature type isn't scored, as the Forever
Leveling BiS addon doesn't score it; procs, cooldowns, resistances and
other auras aren't either, and the set says which. A piece's share is the
scored total over the set's size, on every piece (ForeverDB's rule, so the
gear score reads it as it read theirs).

Game data (c) Blizzard Entertainment, used as facts. Stdlib only:

    uv run python tools/game_items/sets.py \\
        --dbcache "/Applications/World of Warcraft/_forever_/Cache/ADB/enUS/DBCache.bin"
    uv run python tools/game_items/sets.py --check    # offline: the committed file
"""

from __future__ import annotations

import argparse
import collections
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
def _tool(name: str, path: Path):
    """A tools/<x>/export.py under its own module name: every tool's script is called export, so a bare
    `import export` takes whichever one a process loaded first (pytest-xdist workers, sam-dumont/wow-mcp#679)."""
    import importlib.util  # noqa: PLC0415

    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


gi = _tool("game_items_export", HERE / "export.py")

ROOT = gi.ROOT
OUT = ROOT / "data" / "item-sets.json"
TABLES = ("ItemSet", "ItemSetSpell", "SpellEffect", "ItemSparse")
# WoWDBDefs' table hashes; Forever 1.60's ItemSetSpell row (13 bytes, read off
# the cache's own rows: spell, threshold and set match the file's).
HOTFIX_ITEM_SET, HOTFIX_ITEM_SET_SPELL = 0x8E741A98, 0x8645BB79
SET_SPELL = {HOTFIX_ITEM_SET_SPELL: ("ItemSetSpell", "<HiHBi",
                                     ("ChrSpecID", "SpellID", "TraitSubTreeID", "Threshold", "ItemSetID"))}
SPELL_EFFECT = {k: v for k, v in gi.HOTFIX_EFFECT_TABLES.items() if v[0] == "SpellEffect"}
SET_SIZE = 17  # ItemSet ItemID_0..16
APPLY_AURA = "6"
PRIMARY = {0: "str", 1: "agi", 2: "sta", 3: "int", 4: "spi"}
SCHOOLS = gi.SCHOOLS
# Percent auras -> (stat, rating a percent). Several auras of one kind in a
# spell are the same percent (spells and attacks): the largest counts.
PERCENT = {54: ("hitRating", 10), 55: ("hitRating", 10), 52: ("critRating", 14), 57: ("critRating", 14),
           290: ("critRating", 14), 49: ("dodgeRating", 12), 47: ("parryRating", 15), 51: ("blockRating", 5),
           138: ("haste", 10), 192: ("haste", 10), 342: ("haste", 10), 65: ("haste", 10),
           240: ("expertise", 10)}
# "Reduces the chance for your attacks to be dodged or parried by X%" (misc 2
# dodge, 4 parry, negative): expertise, as WoWSims Forever reads it.
AURA_DODGED_PARRIED = 593
AURA_VERSUS_CREATURE = (102, 131)
NOT_SCORED = {4: "a scripted effect", 42: "a proc", 107: "a spell modifier", 108: "a spell modifier",
              22: "resistance", 23: "a periodic effect", 109: "a proc", 112: "a spell modifier"}
# (set, piece, the share it must carry): the two of issue sam-dumont/wow-mcp#677, one ForeverDB already had right.
CHECKS = {
    ("124", "14624"): {"defense": 0.6, "expertise": 4.0},  # Deathbone Chestplate: +3 defense, 2% expertise (hotfix)
    # Shoulders of Glory: 1% attack and casting speed / 6, and since 1.60.1.71346's hotfix cache (ItemSetSpell
    # 8481, spell 1335843) a 4-piece +24 attack power on top of the one against Humanoids: 24 / 6.
    ("2102", "273946"): {"haste": 1.6667, "ap": 4.0},
    ("2134", "286989"): {"spi": 2.0},                       # Violet Sorcerer's Vestments: 10 Spirit / 5
}


def item_set_rows(path: Path) -> dict[str, dict | None]:
    """ItemSet rows of a DBCache.bin (name, 10 bytes of flags and skill, 17
    item IDs), each record's newest, None when removed."""
    sys.path.insert(0, str(ROOT / "shipper"))
    import wow_stats as ws

    data = path.read_bytes()
    pos = ws.HOTFIX_HEADER.get(struct.unpack_from("<I", data, 4)[0])
    if data[:4] != b"XFTH" or pos is None:
        raise SystemExit(f"{path}: not a hotfix cache this reads")
    newest: dict = {}
    n = 0
    while pos + 32 <= len(data) and data[pos:pos + 4] == b"XFTH":
        _region, push, _uniq, table, rid, size, status = struct.unpack_from("<iiIIIiB", data, pos + 4)
        if size < 0 or pos + 32 + size > len(data):
            break
        n += 1
        if table == HOTFIX_ITEM_SET:
            rank = (push < ws.HOTFIX_QUERIED, push, n)
            old = newest.get(rid)
            if old is None or rank > old[0]:
                newest[rid] = (rank, status, data[pos + 32:pos + 32 + size])
        pos += 32 + size
    out: dict[str, dict | None] = {}
    for rid, (_rank, status, raw) in newest.items():
        if status == gi.HOTFIX_REMOVED:
            out[str(rid)] = None
            continue
        name, sep, rest = raw.partition(b"\0")
        if status != ws.HOTFIX_VALID or not sep or len(rest) != 10 + 4 * SET_SIZE:
            continue
        ids = struct.unpack_from(f"<{SET_SIZE}i", rest, 10)
        out[str(rid)] = {"ID": str(rid), "Name_lang": name.decode("utf-8", "replace")} | {
            f"ItemID_{k}": str(v) for k, v in enumerate(ids)}
    return out


def bonus(effects: list[dict]) -> tuple[dict[str, float], list[str]]:
    """One bonus spell's scored stats (rating units) and what it leaves out."""
    st: dict[str, float] = collections.Counter()
    pct: dict[str, float] = {}
    dmg = heal = 0.0
    left: list[str] = []
    for e in effects:
        if e.get("Effect") != APPLY_AURA:
            left.append(f"effect {e.get('Effect')}")
            continue
        a, m, v = gi.i(e["EffectAura"]), gi.i(e["EffectMiscValue_0"]), gi.f(e["EffectBasePointsF"])
        if a in PERCENT and v > 0:
            key, per = PERCENT[a]
            pct[key] = max(pct.get(key, 0), v * per)
        elif a == AURA_DODGED_PARRIED and m in (2, 4) and v < 0:
            pct["expertise"] = max(pct.get("expertise", 0), -v * 10)
        elif a == 29 and m in PRIMARY:
            st[PRIMARY[m]] += v
        elif a == 13 and m & gi.ALL_MAGIC == gi.ALL_MAGIC:
            dmg = max(dmg, v)
        elif a == 13 and m in SCHOOLS:
            st[SCHOOLS[m]] += v
        elif a == 135:
            heal = max(heal, v)
        elif a == 99:
            st["ap"] += v
        elif a == 124:
            st["rap"] += v
        elif a == 85 and m == 0:
            st["mp5"] += v
        elif a == 161:
            st["hp5"] += v
        elif a in (22, 674) and m == 1:
            st["armor"] += v
        elif a == 30 and m == 95:
            st["defense"] += v
        elif a == 158:
            st["blockValue"] += v
        elif a in AURA_VERSUS_CREATURE:
            left.append(f"attack power against {gi.creature_types(m)} (as the Forever Leveling BiS addon)")
        else:
            left.append(NOT_SCORED.get(a, f"aura {a}"))
    if st.get("rap") and st.get("rap") == st.get("ap"):  # "+X Attack Power" sets both: one line
        st.pop("rap")
    if dmg and dmg == heal:
        st["dmgheal"] += dmg
    else:
        if dmg:
            st["sp"] += dmg
        if heal:
            st["heal"] += heal
    st.update(pct)
    return {k: gi._num(v) for k, v in st.items() if v}, sorted(set(left))


def build_sets(t: dict[str, list[dict]], hot_sparse: dict) -> tuple[dict, dict]:
    """-> (sets, item -> share)."""
    effects: dict[str, list[dict]] = collections.defaultdict(list)
    for e in t["SpellEffect"]:
        effects[e["SpellID"]].append(e)
    for v in effects.values():
        v.sort(key=lambda e: gi.i(e["EffectIndex"]))
    spells: dict[str, list[dict]] = collections.defaultdict(list)
    for r in t["ItemSetSpell"]:
        spells[r["ItemSetID"]].append(r)
    sparse = {r["ID"]: gi.i(r.get("ItemSet")) for r in t["ItemSparse"]}
    sparse.update({k: gi.i(r.get("ItemSet")) for k, r in hot_sparse.items()})
    members: dict[str, list[int]] = collections.defaultdict(list)
    for iid, sid in sparse.items():
        if sid:
            members[str(sid)].append(int(iid))
    sets, shares = {}, {}
    for r in sorted(t["ItemSet"], key=lambda r: int(r["ID"])):
        sid = r["ID"]
        listed = [gi.i(r.get(f"ItemID_{k}")) for k in range(SET_SIZE)]
        size = sum(1 for x in listed if x)
        pieces = sorted(members.get(sid) or [x for x in listed if x])
        if not size or not pieces:
            continue
        bonuses, total = [], collections.Counter()
        for s in sorted(spells.get(sid, []), key=lambda s: (gi.i(s["Threshold"]), gi.i(s["SpellID"]))):
            got, left = bonus(effects.get(s["SpellID"], []))
            b = {"pieces": gi.i(s["Threshold"]), "spell": gi.i(s["SpellID"])}
            if gi.i(s.get("ChrSpecID")):
                b["spec"] = gi.i(s["ChrSpecID"])  # one spec's bonus: listed, not scored
                left, got = [*left, *([f"scored stats for one spec only: {got}"] if got else [])], {}
            if got:
                b["stats"] = got
                total.update(got)
            if left:
                b["not_scored"] = left
            bonuses.append(b)
        share = {k: round(v / size, 4) for k, v in sorted(total.items()) if v}
        sets[sid] = {"name": r["Name_lang"], "size": size, "pieces": pieces, "bonuses": bonuses}
        if share:
            sets[sid]["share"] = share
            for p in pieces:
                shares[str(p)] = share
    return sets, dict(sorted(shares.items(), key=lambda kv: int(kv[0])))


def problems(doc: dict) -> list[str]:
    bad = []
    if doc.get("schema") != 1 or not isinstance(doc.get("sets"), dict) or not isinstance(doc.get("items"), dict):
        return ["not an item-sets file (schema 1, sets, items)"]
    if not (doc.get("source") or {}).get("hotfix_cache", {}).get("build"):
        bad.append("no hotfix cache build (source.hotfix_cache)")
    for (sid, iid), want in CHECKS.items():
        s = doc["sets"].get(sid)
        if not s or int(iid) not in s["pieces"]:
            bad.append(f"set {sid} without piece {iid}")
        if doc["items"].get(iid) != want:
            bad.append(f"item {iid}: share {doc['items'].get(iid)}, want {want}")
    return bad


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dbcache", type=Path, help="a Forever client's DBCache.bin; its build is the files' build")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="check the committed file, offline")
    a = ap.parse_args(argv)
    if a.check:
        try:
            bad = problems(json.loads(a.out.read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            bad = [str(e)]
        for b in bad:
            print(b, file=sys.stderr)
        print(f"{a.out}: {'ok' if not bad else f'{len(bad)} problems'}")
        return 1 if bad else 0
    if not a.dbcache:
        ap.error("--dbcache is required")
    from wow_forever_coach.upstream import PRODUCT, WAGO_URL, build_of, builds_url, fetch

    hot_build, hot_sparse, _item, _cat = gi.hotfix_rows(a.dbcache)
    build = build_of(fetch(builds_url(WAGO_URL, PRODUCT)))
    if build.rsplit(".", 1)[-1] != str(hot_build):
        raise SystemExit(f"{a.dbcache} is build {hot_build}, wago.tools' latest is {build}: log in with that client")
    t = {name: gi.wago(name, build) for name in TABLES}
    hot = {"ItemSet": item_set_rows(a.dbcache), **gi.hotfix_effects(a.dbcache, SET_SPELL),
           **gi.hotfix_effects(a.dbcache, SPELL_EFFECT)}
    for name, rows in hot.items():
        t[name] = gi.with_hotfixes(t[name], rows)
    sets, items = build_sets(t, hot_sparse)
    doc = {
        "schema": 1,
        "source": {
            "via": "wago.tools", "product": PRODUCT, "build": build, "tables": list(TABLES),
            "hotfix_cache": {"build": hot_build, "rows": {name: len(rows) for name, rows in hot.items()},
                             "items": sum(1 for r in hot_sparse.values() if gi.i(r.get("ItemSet"))),
                             "note": "ItemSet, ItemSetSpell, SpellEffect and ItemSparse's set from a same-build "
                                     "Forever DBCache.bin, over the files' rows"},
            "units": "a piece's share of the set's scored bonuses (their total over the set's size); percent "
                     "lines as rating: hit 10, crit 14, dodge 12, parry 15, block 5, haste 10, expertise 10",
            "note": "Game data (c) Blizzard Entertainment, used as facts",
        },
        "sets": sets,
        "items": items,
    }
    bad = problems(doc)
    if bad:
        for b in bad:
            print(b, file=sys.stderr)
        return 1
    a.out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{a.out}: {len(sets)} sets, {len(items)} pieces with a scored share, build {build}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
