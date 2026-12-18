"""Writes data/item-effects.json: what an item's proc or on-use effect is
worth, for the gear score (wow_forever_coach.gear).

Three kinds of number, each with its source:

1. **Measured in WoWSims Forever** (github.com/wowsims/forever, MIT, pinned in
   `tools/item_effects/wowsims-forever-commit`). For every item with an
   effect the simulator implements (it registers an item effect for the id),
   and every spec it sims whose class can use the item, at level 60: the
   spec's setup from the simulator's own test suite (gear set, talents,
   rotation, consumables, race, full raid buffs and debuffs, its single-target
   encounter) with the item in the slot, against the same setup with a twin
   of the item (same database row under another id, no proc or on-use
   entries; the simulator keys item effects by id, so the twin keeps stats,
   weapon damage and speed and loses the effect). The DPS gap over the spec's
   DPS per point of attack power (melee, hunters: item attack power is
   melee and ranged at once) or spell damage (casters), from the simulator's
   own stat weights on the same setup, is the effect's worth in that stat.
   One-handers in a dual-wielding setup are measured in each hand. The
   harness that does it is ours (tools/item_effects/harness, GPL-3.0), copied
   into the checkout; nothing of the simulator changes. Same method as the
   Forever Leveling BiS addon states in its file header; none of its numbers
   are used.
2. **Facts from Forever's client tables** (wago.tools CSV at the build of
   data/game-items.json, plus the client's hotfix cache, `--dbcache`) for
   effects priced with arithmetic, at read time (wow_forever_coach.itemeffects):
   an on-use stat buff (stat x duration / cooldown), mana on use (mana /
   cooldown as mana per 5 seconds; a cost cut on every spell for a while,
   what the casts in it save: wow_forever_coach.manacut), absorbs and heals on use, and procs on
   being struck (chance, internal cooldown, what lands). A when-struck
   proc's chance is WoWSims' `db.json` entry when it has one, else the
   client's SpellAuraOptions.ProcChance (101 is a placeholder, not a chance).
3. **Not counted**: everything else with an effect, by reason.

    uv run python tools/item_effects/export.py --sim DIR --dbcache PATH   # hours
    uv run python tools/item_effects/export.py --charges                  # charges only, no sim
    uv run python tools/item_effects/export.py --check                    # offline, seconds

**When it runs.** Never with a release: the file is committed and the
server reads it. `--check` (CI) fails only when the file disagrees with
itself or with the simulator pin, the settings, the harness or a spec's
preset: then the file is stale and is built again. Every stored value is
recomputed from its stored raw numbers, so a value that doesn't follow from
them fails too. It reports, without failing,
item data that moved since (the client build or hotfix cache of
data/game-items.json, its gear items): the scorer counts an effect the file
lacks as not counted until a rerun.

`--sim DIR` is a WoWSims Forever checkout at the pinned commit with its Go
protos generated (`make sim/core/proto/api.pb.go`, which needs protoc and
protoc-gen-go) and Go at its go.mod toolchain line. `--check` reads nothing
from the network and runs no simulation: it checks the stored file against
this script's settings and pin, recomputes every value from the stored raw
measurements, and checks the effect facts against the stored client rows'
shape.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _game_items():
    """tools/game_items/export.py, by path (both scripts are named export)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("game_items_export", ROOT / "tools" / "game_items" / "export.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gi = _game_items()

HERE = Path(__file__).resolve().parent
OUT = ROOT / "data" / "item-effects.json"
ITEMS = ROOT / "data" / "game-items.json"
PIN = HERE / "wowsims-forever-commit"
HARNESS = HERE / "harness"
SCHEMA = 1

# The simulator's own settings: the iterations its site and CLI sim with
# (cmd/wowsimcli defaultIterations, ui Sim.DEFAULT_ITERATIONS) and the seed
# its test suites fix (core.DefaultSimTestOptions.RandomSeed), with its
# labelled random streams, which its stat weights use to cut noise.
ITERATIONS = 12500
SEED = 101
# The spread check: a second run at another seed for these specs.
SPREAD_SPECS = ("WARRIOR/fury", "ROGUE/combat", "MAGE/fire")
SPREAD_SEED = 202

# Spec key (data/foreverdb-weights.json) -> the simulator package whose suite
# setup it sims (harness/adapters/<package>/zz_effects_test.go) and the stat
# the gap is turned into. Healers and the paladin's Holy have no DPS setup.
SIM_SPECS = {
    "WARRIOR/arms": ("warrior/dps", "ap"), "WARRIOR/fury": ("warrior/dps", "ap"),
    "WARRIOR/protection": ("warrior/protection", "ap"),
    "PALADIN/retribution": ("paladin/retribution", "ap"), "PALADIN/protection": ("paladin/protection", "dmgheal"),
    "HUNTER/beastmastery": ("hunter", "ap"), "HUNTER/marksmanship": ("hunter", "ap"),
    "HUNTER/survival": ("hunter", "ap"),
    "ROGUE/assassination": ("rogue", "ap"), "ROGUE/combat": ("rogue", "ap"), "ROGUE/subtlety": ("rogue", "ap"),
    "PRIEST/shadow": ("priest", "dmgheal"),
    "SHAMAN/elemental": ("shaman/elemental", "dmgheal"), "SHAMAN/enhancement": ("shaman/enhancement", "ap"),
    "MAGE/arcane": ("mage", "dmgheal"), "MAGE/fire": ("mage", "dmgheal"), "MAGE/frost": ("mage", "dmgheal"),
    "WARLOCK/affliction": ("warlock", "dmgheal"), "WARLOCK/demonology": ("warlock", "dmgheal"),
    "WARLOCK/destruction": ("warlock", "dmgheal"),
    "DRUID/balance": ("druid/balance", "dmgheal"), "DRUID/feral": ("druid/feralcat", "ap"),
}
CLIENT_TABLES = ("ItemEffect", "ItemXItemEffect", "SpellEffect", "SpellMisc", "SpellDuration", "SpellAuraOptions")

# ItemEffect.TriggerType
ON_USE, ON_EQUIP, ON_HIT = "0", "1", "2"
# SpellEffect: Effect 6 applies an aura, 35 a party aura; 2 school damage,
# 9 health leech, 10 heal, 30 energize. EffectAura 42/43 make an equip
# spell a proc.
APPLY_AURA, AREA_AURA, SCHOOL_DAMAGE, LEECH, HEAL, ENERGIZE = 6, 35, 2, 9, 10, 30
PROC_AURAS = {42, 43}
# SpellAuraOptions.ProcTypeMask_0 bits for hits taken (melee and ranged,
# auto attacks and abilities): the proc fires on being struck.
TAKEN_MASK = 0x8 | 0x20 | 0x80 | 0x200
PLACEHOLDER_CHANCE = 101
# Aura -> what an on-use or proc buff gives, as data/foreverdb-weights.json's
# stat keys; percent lines as ratings (wow_forever_coach.gear.tables.PCT_RATING).
PRIMARY = {0: "str", 1: "agi", 2: "sta", 3: "int", 4: "spi"}
PCT = {49: ("dodgeRating", 12), 47: ("parryRating", 15), 51: ("blockRating", 5), 52: ("critRating", 14),
       290: ("critRating", 14), 71: ("critRating", 14), 54: ("hitRating", 10), 55: ("hitRating", 10)}
DEFENSIVE = {"sta", "armor", "dodgeRating", "parryRating", "blockRating", "defense", "blockValue"}
ABSORB_AURAS = {69, 674}
MANA = 0  # power type


def i(v) -> int:
    return gi.i(v)


def f(v) -> float:
    return gi.f(v)


# --- the client's facts ----------------------------------------------------------------------------------


def client(build: str, dbcache: Path) -> dict[str, list[dict]]:
    hot_build = gi.hotfix_rows(dbcache)[0]
    if str(hot_build) != build.rsplit(".", 1)[-1]:
        raise SystemExit(f"{dbcache} is build {hot_build}, data/game-items.json is {build}")
    t = {name: gi.wago(name, build) for name in CLIENT_TABLES}
    for name, rows in gi.hotfix_effects(dbcache).items():
        if name in t:
            t[name] = gi.with_hotfixes(t[name], rows)
    return t


class Tables:
    def __init__(self, t: dict[str, list[dict]]):
        ie = {r["ID"]: r for r in t["ItemEffect"]}
        self.item_effects: dict[str, list[dict]] = collections.defaultdict(list)
        for r in t["ItemXItemEffect"]:
            if e := ie.get(r["ItemEffectID"]):
                self.item_effects[r["ItemID"]].append(e)
        for v in self.item_effects.values():
            v.sort(key=lambda e: (i(e["TriggerType"]), i(e["LegacySlotIndex"]), i(e["ID"])))
        self.effects: dict[str, list[dict]] = collections.defaultdict(list)
        for r in t["SpellEffect"]:
            self.effects[r["SpellID"]].append(r)
        for v in self.effects.values():
            v.sort(key=lambda e: i(e["EffectIndex"]))
        durations = {r["ID"]: i(r["Duration"]) for r in t["SpellDuration"]}
        self.duration_ms = {r["SpellID"]: durations.get(r["DurationIndex"], 0) for r in t["SpellMisc"]}
        self.aura_options = {r["SpellID"]: r for r in t["SpellAuraOptions"]}

    def auras(self, sid: str) -> list[tuple[int, int, float, int]]:
        """(aura, misc, amount, period ms) of a spell's aura effects."""
        return [(i(e["EffectAura"]), i(e["EffectMiscValue_0"]), f(e["EffectBasePointsF"]), i(e["EffectAuraPeriod"]))
                for e in self.effects.get(sid, []) if i(e["Effect"]) in (APPLY_AURA, AREA_AURA)]

    def kinds(self, item_id: str) -> list[dict]:
        """The item's effects the score could count: chance on hit, on use,
        and equip spells that are procs."""
        out = []
        for e in self.item_effects.get(item_id, []):
            trig, sid = e["TriggerType"], e["SpellID"]
            if trig == ON_HIT:
                kind = "hit"
            elif trig == ON_USE:
                kind = "use"
            elif trig == ON_EQUIP and any(a in PROC_AURAS for a, _m, _v, _p in self.auras(sid)):
                kind = "equip_proc"
            else:
                continue
            out.append({"kind": kind, "spell": i(sid), "cooldown_s": max(i(e["CoolDownMSec"]), 0) / 1000,
                        **charges(e)})
        return out


def charges(e: dict) -> dict:
    """An effect's uses for the item's whole life, from ItemEffect.Charges: 3 on the Manual Crowd
    Pummeler (the item stays, spent), -1 an item used up on its last use; 0 is unlimited."""
    n = abs(i(e.get("Charges")))
    return {"charges": n} if n else {}


def buff_stats(auras: list[tuple[int, int, float, int]]) -> dict[str, float]:
    """A buff's stats, as the weights' keys (an aura raising all primary
    stats, misc -1, raises each)."""
    out: dict[str, float] = {}

    def add(k: str, v: float) -> None:  # one spell's same line twice (another target) counts once
        out[k] = v if abs(v) > abs(out.get(k, 0)) else out.get(k, 0)

    for a, m, v, _p in auras:
        if a == 29:
            for k in (PRIMARY.values() if m == -1 else [PRIMARY.get(m)]):
                if k:
                    add(k, v)
        elif a == 99:
            add("ap", v)
        elif a == 124:
            add("rap", v)
        elif a in PCT:
            k, per = PCT[a]
            add(k, v * per)
        elif a == 22 and m == 1:
            add("armor", v)
        elif a == 85 and m == MANA:
            add("mp5", v)
        elif a == 13 and v > 0:
            add("sp" if m & gi.ALL_MAGIC == gi.ALL_MAGIC else gi.SCHOOLS.get(m, "sp"), v)
        elif a == 135 and v > 0:
            add("heal", v)
    return {k: round(v, 3) for k, v in out.items() if v}


def facts(tb: Tables, eff: dict, wsdb: dict) -> dict | None:
    """The arithmetic kinds' facts for one effect, or None."""
    sid = str(eff["spell"])
    auras = tb.auras(sid)
    dur_s = tb.duration_ms.get(sid, 0) / 1000
    if eff["kind"] == "use":
        cd = eff["cooldown_s"]
        if not cd:
            return None
        rows = tb.effects.get(sid, [])
        heal = sum(f(e["EffectBasePointsF"]) for e in rows if i(e["Effect"]) == HEAL)
        absorb = sum(v for a, _m, v, _p in auras if a in ABSORB_AURAS and v > 0)
        if heal > 0 or absorb > 0:
            return {"type": "health_on_use", "health": heal or absorb, "how": "heal" if heal else "absorb",
                    "cooldown_s": cd}
        mana = 0.0
        how = None
        cut: dict = {}
        for a, m, v, p in auras:
            if a == 24 and m == MANA and p > 0 and dur_s > 0:  # periodic mana, ticks over the duration
                mana += v * int(dur_s * 1000 // p)
                how = "over time"
            elif a == 73 and v < 0:  # spell mana cost cut
                mana += -v
                how = "cost cut"
                # what each spell loses, on which schools, and how many spells (SpellAuraOptions.ProcCharges;
                # 0: every spell cast for the duration, priced by wow_forever_coach.manacut)
                cut = {"cut": -v, "schools": m,
                       "aura_charges": i((tb.aura_options.get(sid) or {}).get("ProcCharges"))}
        mana += sum(f(e["EffectBasePointsF"]) for e in rows if i(e["Effect"]) == ENERGIZE
                    and i(e["EffectMiscValue_0"]) == MANA)
        if mana:
            return {"type": "mana_on_use", "mana": mana, "how": how or "instant", "cooldown_s": cd,
                    "duration_s": dur_s, **cut}
        stats = buff_stats(auras)
        if stats and dur_s > 0:
            return {"type": "stat_on_use", "stats": stats, "duration_s": dur_s, "cooldown_s": cd}
        return None
    if eff["kind"] == "equip_proc":
        opt = tb.aura_options.get(sid) or {}
        if not i(opt.get("ProcTypeMask_0")) & TAKEN_MASK:
            return None
        trig = next((i(e["EffectTriggerSpell"]) for e in tb.effects.get(sid, [])
                     if i(e["EffectAura"]) in PROC_AURAS and i(e["EffectTriggerSpell"])), 0)
        if not trig:
            return None
        chance, icd, source = proc_rate(opt, wsdb, trig)
        t = str(trig)
        rows = tb.effects.get(t, [])
        tauras = tb.auras(t)
        tdur = tb.duration_ms.get(t, 0) / 1000
        ws_dur = (wsdb.get("durations") or {}).get(trig)
        if ws_dur and ws_dur > 0:
            tdur = ws_dur / 1000
        out = {"type": "when_struck", "trigger_spell": trig, "chance": chance, "icd_s": icd,
               "rate_source": source}
        health = sum(f(e["EffectBasePointsF"]) for e in rows if i(e["Effect"]) in (HEAL, LEECH))
        absorb = sum(v for a, _m, v, _p in tauras if a in ABSORB_AURAS)
        leech = sum(v * int(tdur * 1000 // p) for a, _m, v, p in tauras if a == 53 and p > 0 and tdur > 0)
        flat = sum(-v for a, _m, v, _p in tauras if a == 14 and v < 0)
        immune = any(a == 40 for a, _m, _v, _p in tauras)
        stats = buff_stats(tauras)
        if health or absorb or leech:
            out |= {"lands": "health", "health": health + absorb + leech}
        elif flat:
            out |= {"lands": "less damage a hit", "per_hit": flat, "duration_s": tdur}
        elif immune:
            out |= {"lands": "immunity", "duration_s": tdur}
        elif stats and tdur > 0:
            out |= {"lands": "stats", "stats": stats, "duration_s": tdur}
        else:
            return None
        if chance is None:
            out["not_counted"] = "no proc chance in the client or WoWSims"
        return out
    return None


def proc_rate(opt: dict, wsdb: dict, trig: int) -> tuple[float | None, float, str]:
    ws = (wsdb.get("procs") or {}).get(trig)
    icd = i(opt.get("ProcCategoryRecovery")) / 1000
    if ws and ws.get("procChance"):
        return ws["procChance"], (ws.get("icdMs") or 0) / 1000 or icd, "wowsims"
    chance = i(opt.get("ProcChance"))
    if 0 < chance < PLACEHOLDER_CHANCE:
        return chance / 100, (ws or {}).get("icdMs", 0) / 1000 or icd, "client"
    return None, icd, "none"


def wowsims_db(checkout: Path) -> dict:
    """WoWSims' proc chance, internal cooldown and buff duration by the spell
    its effect entry names (buffId)."""
    db = json.loads((checkout / "assets" / "database" / "db.json").read_text(encoding="utf-8"))
    procs, durations = {}, {}
    for it in db["items"]:
        for e in it.get("itemEffects") or []:
            b = e.get("buffId")
            if b and e.get("proc"):
                procs[b] = e["proc"]
            if b and e.get("effectDurationMs"):
                durations[b] = e["effectDurationMs"]
    return {"procs": procs, "durations": durations}


# --- the simulator -----------------------------------------------------------------------------------------


def toolchain(checkout: Path) -> str:
    for line in (checkout / "go.mod").read_text().splitlines():
        if line.startswith("toolchain "):
            return line.split()[1]
    raise SystemExit("go.mod has no toolchain line")


def install_harness(checkout: Path) -> None:
    dst = checkout / "sim" / "zzeffects"
    dst.mkdir(exist_ok=True)
    shutil.copy(HARNESS / "zzeffects" / "measure.go", dst / "measure.go")
    for src in (HARNESS / "adapters").rglob("*.go"):
        shutil.copy(src, checkout / "sim" / src.relative_to(HARNESS / "adapters"))


def go_test(checkout: Path, packages: list[str], payload: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.json"):  # a spec file another run left would read as this run's
        old.unlink()
    inp = out / "input.json"
    inp.write_text(json.dumps(payload), encoding="utf-8")
    env = os.environ | {"GOTOOLCHAIN": toolchain(checkout), "ZZ_EFFECTS_IN": str(inp), "ZZ_EFFECTS_OUT": str(out)}
    for pkg in packages:
        subprocess.run(["go", "test", "-tags=with_db", "-count=1", "-timeout=0", "-run", "^TestZZEffects$",
                        f"./sim/{pkg}/"], cwd=checkout, env=env, check=True)


def slots(info: dict) -> list[tuple[str, str]]:
    """(slot, hand) for a job: one-handers in each hand, the harness skips
    the off hand where the setup does not dual-wield."""
    inv = info["inv"]
    if inv == 13:
        return [("mainhand", "main"), ("offhand", "off")]
    if inv in (17, 21):
        return [("mainhand", "main")]
    if inv == 22:
        return [("offhand", "off")]
    if inv in (15, 25, 26, 28):
        return [("ranged", "main")]
    return [("auto", "main")]


def probe_run(checkout: Path, effect_ids: list[str], work: Path) -> dict:
    """Which items the simulator's database holds and which it implements an effect for (1 iteration)."""
    install_harness(checkout)
    pkg = sorted({pkg for pkg, _ in SIM_SPECS.values()})[0]
    go_test(checkout, [pkg], {"iterations": 1, "seed": SEED, "probe": [int(x) for x in effect_ids], "jobs": []},
            work / "probe")
    return {str(p["item"]): p for p in json.loads((work / "probe" / "probe.json").read_text())}


def simulate(checkout: Path, items: dict, effect_ids: list[str], work: Path, probe: dict) -> tuple[dict, dict]:
    """-> spec outputs by spec, the spread run's spec outputs."""
    from wow_forever_coach.gear import refdata as gearrefdata
    from wow_forever_coach.gear import weights as gearweights

    ref = gearrefdata.reference()
    jobs = []
    for iid in effect_ids:
        if not probe.get(iid, {}).get("registered"):
            continue
        info = items[iid]
        for spec in SIM_SPECS:
            cls = spec.split("/")[0]
            if not gearweights.usability(ref, info, cls, 60)[0]:
                continue
            for slot, _hand in slots(info):
                jobs.append({"spec": spec, "item": int(iid), "slot": slot})
    packages = sorted({SIM_SPECS[j["spec"]][0] for j in jobs})
    print(f"{len(jobs)} jobs over {len({j['spec'] for j in jobs})} specs", file=sys.stderr)
    go_test(checkout, packages, {"iterations": ITERATIONS, "seed": SEED, "jobs": jobs}, work / "main")
    spread_jobs = [j for j in jobs if j["spec"] in SPREAD_SPECS]
    spread_pkgs = sorted({SIM_SPECS[s][0] for s in SPREAD_SPECS})
    go_test(checkout, spread_pkgs, {"iterations": ITERATIONS, "seed": SPREAD_SEED, "jobs": spread_jobs},
            work / "spread")

    return read(work / "main"), read(work / "spread")


def read(d: Path) -> dict:
    """The harness's spec outputs in a work folder."""
    return {spec: json.loads(p.read_text()) for spec in SIM_SPECS
            if (p := d / (spec.replace("/", "_") + ".json")).exists()}


# --- values ---------------------------------------------------------------------------------------------------


def worth(gap: float, gap_se: float, per_point: float, per_point_se: float) -> tuple[float, float]:
    """A DPS gap in points of the reference stat, and its standard error."""
    v = gap / per_point
    se = math.hypot(gap_se / per_point, v * per_point_se / per_point)
    return v, se


def rounded(v: float, step: float) -> float:
    return round(round(v / step) * step, 6)


def spread_step(main: dict, spread: dict) -> tuple[float, dict]:
    """The rounding step the seed-to-seed spread allows: the spread's 90th
    percentile in points, rounded up to a step of 0.5, 1, 2 or 5: never
    finer than the spread."""
    diffs = []
    for spec, a in spread.items():
        b = main[spec]
        by = {(r["item"], r["slot"]): r for r in b["results"] if not r.get("error")}
        for r in a["results"]:
            o = by.get((r["item"], r["slot"]))
            if o and not r.get("error"):
                v1 = r["gap"] / a["dps_per_point"]
                v2 = o["gap"] / b["dps_per_point"]
                diffs.append(abs(v1 - v2))
    diffs.sort()
    p90 = diffs[int(0.9 * (len(diffs) - 1))] if diffs else 0.0
    step = next((s for s in (0.5, 1.0, 2.0, 5.0) if s >= p90), 5.0)
    return step, {"pairs": len(diffs), "median": round(diffs[len(diffs) // 2], 2) if diffs else None,
                  "p90": round(p90, 2), "max": round(diffs[-1], 2) if diffs else None}


# --- the file ---------------------------------------------------------------------------------------------


def pin() -> str:
    return next(line.split()[0] for line in PIN.read_text().splitlines() if line and not line.startswith("#"))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def preset_file(spec: str) -> Path:
    return HARNESS / "adapters" / SIM_SPECS[spec][0] / "zz_effects_test.go"


def inputs(game: dict | None = None) -> dict:
    """What the file's numbers depend on besides each item's own effects,
    all readable offline from this repository."""
    game = game or json.loads(ITEMS.read_text(encoding="utf-8"))
    gear_ids = sorted(int(k) for k, v in game["items"].items() if v.get("from") != "era" and v["inv"] in gi.GEAR_INV)
    return {
        "simulator": pin(),
        "settings": {"iterations": ITERATIONS, "seed": SEED, "spread_seed": SPREAD_SEED},
        "harness": _sha((HARNESS / "zzeffects" / "measure.go").read_bytes()),
        "presets": {spec: _sha(preset_file(spec).read_bytes()) for spec in sorted(SIM_SPECS)},
        "client": {"build": game["source"]["build"], "hotfix_cache": game["source"].get("hotfix_cache")},
        "gear_items": {"count": len(gear_ids), "sha256": _sha(json.dumps(gear_ids).encode())},
    }


CODE = ("simulator", "settings", "harness", "presets")


def moved(stored: dict, now: dict) -> list[str]:
    """What changed in the generator's own code and settings between two
    `inputs`, one line each: the file is stale until it is built again."""
    out = []
    if stored.get("simulator") != now["simulator"]:
        out.append(f"the simulator pin moved ({stored.get('simulator')} -> {now['simulator']}): a full rerun is due")
    if stored.get("settings") != now["settings"]:
        out.append(f"the settings moved ({stored.get('settings')} -> {now['settings']}): a full rerun is due")
    if stored.get("harness") != now["harness"]:
        out.append("the harness (tools/item_effects/harness/zzeffects/measure.go) changed: a full rerun is due")
    for spec, h in now["presets"].items():
        if (stored.get("presets") or {}).get(spec) != h:
            out.append(f"{spec}'s preset ({preset_file(spec).relative_to(ROOT)}) changed: that spec reruns")
    return out


def drifted(stored: dict, now: dict) -> list[str]:
    """What moved in the item data since the file was built, one line each:
    reported, never a failure. The scorer counts an effect the file lacks as
    not counted, so the drift costs those items their effect until a rerun."""
    out = []
    if stored.get("client") != now["client"]:
        out.append(f"data/game-items.json's client data moved ({stored.get('client')} -> {now['client']}): "
                   "a rerun reads the effects again")
    sg, ng = stored.get("gear_items") or {}, now["gear_items"]
    if sg != ng:
        out.append(f"data/game-items.json holds {ng['count']} gear items, the file examined {sg.get('count')} "
                   "(another set): a rerun looks for effects on the new ones")
    return out


ERA_REASON = "an item Forever's own item tables don't list (Classic Era's numbers): not simulated"


def build_doc(items: dict, tb: Tables, wsdb: dict, probe: dict, main: dict, spread: dict, build: str,
              run_s: float, era: dict | None = None) -> dict:
    step, spread_info = spread_step(main, spread)
    specs = {}
    for spec, out in sorted(main.items()):
        specs[spec] = {"stat": SIM_SPECS[spec][1], "reference": out["reference"],
                       "dps_per_point": round(out["dps_per_point"], 5),
                       "dps_per_point_se": round(out["dps_per_point_se"], 5),
                       "base_dps": round(out["base_dps"], 2), "setup": out["setup"]}
    measured: dict[str, dict] = collections.defaultdict(dict)
    for spec, out in main.items():
        for r in out["results"]:
            if r.get("error"):
                continue
            hand = "off" if r["slot"] == "offhand" else "main"
            # from the stored (rounded) numbers, so --check recomputes the same value
            v, se = worth(round(r["gap"], 4), round(r["gap_se"], 4), specs[spec]["dps_per_point"],
                          specs[spec]["dps_per_point_se"])
            measured[str(r["item"])].setdefault(spec, {})[hand] = {
                "value": rounded(v, step), "se": round(se, 2),
                "raw": {"gap": round(r["gap"], 4), "gap_se": round(r["gap_se"], 4)},
                **({"static_diff": r["static_diff"]} if r.get("static_diff") else {}),
            }
    out_items = {}
    counts = collections.Counter()
    for iid in sorted(items, key=int):
        kinds = tb.kinds(iid)
        if not kinds:
            continue
        p = probe.get(iid, {})
        entry: dict = {"name": items[iid]["name"], "effects": kinds,
                       "simulated": bool(p.get("registered"))}
        if measured.get(iid):
            entry["measured"] = dict(sorted(measured[iid].items()))
        formula = [x | ({"charges": k["charges"]} if k.get("charges") else {})
                   for k in kinds if (x := facts(tb, k, wsdb))]
        if formula:
            entry["facts"] = formula
        if not entry.get("measured") and not formula:
            entry["not_counted"] = ("the simulator has no code for it" if not p.get("registered") else
                                    "no spec the simulator sims can use it")
        counts["effect items"] += 1
        counts["measured" if entry.get("measured") else "not measured"] += 1
        for x in formula:
            counts[x["type"]] += 1
        if "not_counted" in entry:
            counts["not counted"] += 1
        out_items[iid] = entry
    for iid in sorted(era or {}, key=int):
        # Era-only items (tools/game_items/export.py --era) with an effect: said, never priced.
        if kinds := tb.kinds(iid):
            out_items[iid] = {"name": era[iid]["name"], "effects": kinds, "simulated": False,
                              "not_counted": ERA_REASON}
            counts["era items, not counted"] += 1
    out_items = dict(sorted(out_items.items(), key=lambda kv: int(kv[0])))
    return {
        "schema": SCHEMA,
        "about": "What an item's proc or on-use effect is worth, at level 60. measured: WoWSims Forever's DPS "
                 "with the item minus with an effectless twin, over the spec's DPS per point of `stat` "
                 "(specs[spec].stat), per hand. facts: client-table facts the score prices with arithmetic "
                 "(wow_forever_coach.itemeffects). tools/item_effects/export.py; credits in THIRD_PARTY.md.",
        "source": {
            "simulator": {"repo": "wowsims/forever", "commit": pin(), "licence": "MIT"},
            "client": {"build": build, "tables": list(CLIENT_TABLES), "hotfix_cache": True,
                       "charges": sum(1 for e in out_items.values() for k in e["effects"] if k.get("charges"))},
            "settings": {"iterations": ITERATIONS, "seed": SEED, "labeled_rands": True, "level": 60,
                         "encounter": "each spec suite's: single target, 180 s, level 63 boss unless the "
                                      "preset sets its own",
                         "twin": "same row, new id, no proc or on-use entries"},
            "spread": {"seed": SPREAD_SEED, "specs": sorted(spread), **spread_info, "rounding_step": step},
            "generated": dt.date.today().isoformat(),
            "run_seconds": round(run_s),
            "counts": dict(sorted(counts.items())),
            "inputs": inputs(),
        },
        "specs": specs,
        "items": out_items,
    }


USE_FACTS = ("stat_on_use", "mana_on_use", "health_on_use")


def refresh_charges(doc: dict, item_effect: list[dict], x_effect: list[dict]) -> int:
    """Each stored effect's charges (charges()) from ItemEffect and ItemXItemEffect rows at the
    file's build, the simulated values untouched: what `--charges` writes without a rerun.
    An on-use fact takes its item's on-use charges. -> effects with charges."""
    ie = {r["ID"]: r for r in item_effect}
    by_item: dict[str, list[dict]] = collections.defaultdict(list)
    for r in x_effect:
        if e := ie.get(r["ItemEffectID"]):
            by_item[r["ItemID"]].append(e)
    trig = {"use": ON_USE, "hit": ON_HIT, "equip_proc": ON_EQUIP}
    n = 0
    for iid, entry in doc["items"].items():
        use = set()
        for k in entry.get("effects") or []:
            k.pop("charges", None)
            row = next((e for e in by_item.get(iid, []) if i(e["SpellID"]) == k["spell"]
                        and e["TriggerType"] == trig[k["kind"]]), None)
            if row and (c := charges(row)):
                k.update(c)
                n += 1
            if k["kind"] == "use":
                use.add(k.get("charges", 0))
        for x in entry.get("facts") or []:
            x.pop("charges", None)
            if x["type"] in USE_FACTS and len(use) == 1 and (c := next(iter(use))):
                x["charges"] = c
    doc["source"]["client"]["charges"] = n
    return n


def dump(doc: dict) -> str:
    return json.dumps(doc, indent=1, sort_keys=False, ensure_ascii=False) + "\n"


def drift(path: Path = OUT) -> list[str]:
    """What moved in data/game-items.json since the file was built (text, never a failure)."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    out = drifted((doc.get("source") or {}).get("inputs") or {}, inputs())
    items = json.loads(ITEMS.read_text(encoding="utf-8"))["items"]
    gone = [iid for iid in doc.get("items", {}) if iid not in items]
    if gone:
        out.append(f"{len(gone)} items of the file are no longer in data/game-items.json, {gone[:5]} first")
    return out


def check(path: Path = OUT) -> list[str]:
    """The file against itself and against this script's code and settings:
    what CI fails on. Item data drift is drift()'s."""
    bad: list[str] = []
    doc = json.loads(path.read_text(encoding="utf-8"))
    src = doc.get("source") or {}
    if doc.get("schema") != SCHEMA:
        bad.append(f"schema {doc.get('schema')}, this script writes {SCHEMA}")
    if src.get("simulator", {}).get("commit") != pin():
        bad.append(f"simulator commit {src.get('simulator', {}).get('commit')}, the pin is {pin()}")
    s = src.get("settings") or {}
    if (s.get("iterations"), s.get("seed")) != (ITERATIONS, SEED):
        bad.append(f"settings {s.get('iterations')}/{s.get('seed')}, this script sims {ITERATIONS}/{SEED}")
    step = (src.get("spread") or {}).get("rounding_step")
    if not step:
        bad.append("no rounding step")
        return bad
    bad += moved(src.get("inputs") or {}, inputs())
    if set(doc.get("specs", {})) - set(SIM_SPECS):
        bad.append(f"specs this script does not sim: {sorted(set(doc['specs']) - set(SIM_SPECS))}")
    for iid, e in doc.get("items", {}).items():
        for spec, hands in (e.get("measured") or {}).items():
            sp = doc["specs"].get(spec)
            if not sp:
                bad.append(f"{iid}: measured for {spec}, which has no setup")
                continue
            for hand, m in hands.items():
                v, _se = worth(m["raw"]["gap"], m["raw"]["gap_se"], sp["dps_per_point"], sp["dps_per_point_se"])
                if abs(rounded(v, step) - m["value"]) > step / 2 + 1e-6:
                    bad.append(f"{iid} {spec} {hand}: {m['value']}, its raw gap gives {rounded(v, step)}")
        if not e.get("measured") and not e.get("facts") and not e.get("not_counted"):
            bad.append(f"{iid}: neither measured, nor facts, nor a reason it is not counted")
        for x in [*(e.get("effects") or []), *(e.get("facts") or [])]:
            if "charges" in x and not (isinstance(x["charges"], int) and x["charges"] > 0):
                bad.append(f"{iid}: charges {x['charges']!r}, a count of uses is a positive whole number")
        for x in e.get("facts") or []:
            if x["type"] not in ("stat_on_use", "mana_on_use", "health_on_use", "when_struck"):
                bad.append(f"{iid}: unknown fact type {x['type']}")
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sim", type=Path, help="a WoWSims Forever checkout at the pinned commit, protos generated")
    ap.add_argument("--dbcache", type=Path, help="a Forever client's DBCache.bin, same build as game-items.json")
    ap.add_argument("--work", type=Path, help="where the raw sim outputs go (default: a folder under --sim)")
    ap.add_argument("--reuse", action="store_true", help="read the raw sim outputs in --work instead of simming")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="check the committed file, offline, and say what moved")
    ap.add_argument("--charges", action="store_true",
                    help="refresh only the effects' charges (ItemEffect.Charges) at the file's build, no sim")
    a = ap.parse_args(argv)
    if a.charges:
        doc = json.loads(a.out.read_text(encoding="utf-8"))
        build = doc["source"]["client"]["build"]
        t = {name: gi.wago(name, build) for name in ("ItemEffect", "ItemXItemEffect")}
        if a.dbcache and str(gi.hotfix_rows(a.dbcache)[0]) == build.rsplit(".", 1)[-1]:
            for name, rows in gi.hotfix_effects(a.dbcache).items():
                if name in t:
                    t[name] = gi.with_hotfixes(t[name], rows)
        n = refresh_charges(doc, t["ItemEffect"], t["ItemXItemEffect"])
        a.out.write_text(dump(doc), encoding="utf-8")
        print(f"{a.out}: {n} effects with charges, build {build}")
        return 0
    if a.check:
        bad = check(a.out)
        for b in bad:
            print(b, file=sys.stderr)
        for d in drift(a.out):
            print(f"drift (not a failure): {d}")
        print(f"{a.out}: {'ok' if not bad else f'{len(bad)} problems'}")
        return 1 if bad else 0
    if not (a.sim and a.dbcache):
        ap.error("--sim and --dbcache are needed to build the file")
    head = subprocess.run(["git", "-C", str(a.sim), "rev-parse", "HEAD"], capture_output=True, text=True,
                          check=True).stdout.strip()
    if not head.startswith(pin()):
        raise SystemExit(f"{a.sim} is at {head}, the pin is {pin()}")
    game = json.loads(ITEMS.read_text(encoding="utf-8"))
    build, items = game["source"]["build"], {k: v for k, v in game["items"].items() if v.get("from") != "era"}
    tb = Tables(client(build, a.dbcache))
    wsdb = wowsims_db(a.sim)
    era = {k: v for k, v in game["items"].items() if v.get("from") == "era" and v["inv"] in gi.GEAR_INV}
    effect_ids = [iid for iid in sorted(items, key=int) if items[iid]["inv"] in gi.GEAR_INV and tb.kinds(iid)]
    items = {iid: items[iid] for iid in effect_ids}
    work = a.work or (a.sim / "zz-effects-out")
    t0 = time.time()
    if a.reuse:
        probe = {str(p["item"]): p for p in json.loads((work / "probe" / "probe.json").read_text())}
        main_out, spread = read(work / "main"), read(work / "spread")
        run_s = json.loads((work / "run_seconds.json").read_text())
    else:
        probe = probe_run(a.sim, effect_ids, work)
        main_out, spread = simulate(a.sim, items, effect_ids, work, probe)
        run_s = time.time() - t0
        (work / "run_seconds.json").write_text(json.dumps(run_s))
    doc = build_doc(items, tb, wsdb, probe, main_out, spread, build, run_s, era)
    a.out.write_text(dump(doc), encoding="utf-8")
    print(f"{a.out}: {doc['source']['counts']}, {round(run_s)} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
