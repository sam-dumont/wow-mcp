"""WoWSims Forever's own level-60 stat weights for every spec preset the
item-effects run sims (tools/item_effects SIM_SPECS), one spec per process:
the "easy" variant's damage stats (docs/level-weights.md).

    GOTOOLCHAIN from the checkout's go.mod; 12,500 iterations, seed 101.
    uv run --frozen python tools/level_weights/sim60.py --checkout DIR --work DIR

Installs tools/item_effects/harness (its adapters hold each package's
preset) and, beside each adapter, a copy calling harness/zzlevelweights;
writes data/level-weights-sim60.json (`specs`, with each spec's wall time).

`stdev` is the simulator's EpValuesStdev: the spread of one paired iteration's
difference, not the weight's uncertainty. `se` is that over the square root of
the paired samples behind the weight (12,500 at these settings): Arms hit's
stdev 14.65 is an se of 0.13 on 4.07. A rerun keeps the spec's other keys
(`ep_nohit`, `stats60`, `weapons60`), which come from their own runs.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "item_effects"))
OUT = ROOT / "data" / "level-weights-sim60.json"
HERE = Path(__file__).resolve().parent / "harness"
STAT_KEYS = {
    0: "str",
    1: "agi",
    2: "sta",
    3: "int",
    13: "spi",
    5: "sp",
    6: "spArcane",
    7: "spFire",
    8: "spFrost",
    9: "spHoly",
    10: "spNature",
    11: "spShadow",
    14: "ap",
    15: "rap",
    17: "hitRating",
    18: "critRating",
    19: "haste",
    21: "expertise",
    31: "mp5",
    27: "armor",
}
PSEUDO_KEYS = {0: "dps", 1: "ohdps", 2: "rdps"}
# Levelling builds no item-effects preset covers: Survival levels at range (docs/level-weights.md), and the
# simulator ships a ranged Survival build beside the melee one.
EXTRA = {"HUNTER/survival_ranged": ("hunter", "sv.siml")}


def install(checkout: Path) -> None:
    import export as fx  # tools/item_effects/export.py: its harness, unchanged

    fx.install_harness(checkout)
    dst = checkout / "sim" / "zzlevelweights"
    dst.mkdir(exist_ok=True)
    shutil.copy(HERE / "zzlevelweights" / "weights.go", dst / "weights.go")
    for src in (fx.HARNESS / "adapters").rglob("zz_effects_test.go"):
        t = src.read_text()
        t = t.replace("func TestZZEffects(", "func TestZZLevelWeights(")
        t = t.replace("zzeffects.Run(", "zzlevelweights.Run(").replace(
            "zzeffects.References", "zzlevelweights.References"
        )
        t = t.replace(
            '"github.com/wowsims/forever/sim/zzeffects"',
            '"github.com/wowsims/forever/sim/zzeffects"\n\t"github.com/wowsims/forever/sim/zzlevelweights"',
        )
        t += "\nvar _ = zzeffects.References\n"
        for spec, (pkg, siml) in EXTRA.items():  # levelling builds the item-effects run has no preset for
            if src.parent.relative_to(fx.HARNESS / "adapters").as_posix() == pkg:
                t = t.replace("\tzzlevelweights.Run(",
                              f'\tspecs["{spec}"] = zzeffects.FromSIML(proto.Class_ClassHunter, '
                              f'dir+"{siml}")\n\tzzlevelweights.References["{spec}"] = "ap+rap"\n\tzzlevelweights.Run(')
        (checkout / "sim" / src.parent.relative_to(fx.HARNESS / "adapters") / "zz_levelweights_test.go").write_text(t)


def main(argv: list[str] | None = None) -> int:
    import export as fx

    ap = argparse.ArgumentParser()
    ap.add_argument("--checkout", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--nohit", action="store_true", help="the preset less its gear's hit rating: `ep_nohit`")
    ap.add_argument("--stats", action="store_true", help="the preset's final stats at 60: `stats60`")
    a = ap.parse_args(argv)
    install(a.checkout)
    a.work.mkdir(parents=True, exist_ok=True)
    doc = json.loads(OUT.read_text()) if OUT.exists() else {}
    specs = doc.setdefault("specs", {})
    env = os.environ | {"GOTOOLCHAIN": fx.toolchain(a.checkout), "ZZ_LW_OUT": str(a.work)}
    runs = {**fx.SIM_SPECS, **{k: (v[0], "ap") for k, v in EXTRA.items()}}
    for spec, (pkg, _ref) in runs.items():
        if a.only and spec not in a.only:
            continue
        t0 = time.monotonic()
        subprocess.run(
            ["go", "test", "-tags=with_db", "-count=1", "-timeout=0", "-run", "^TestZZLevelWeights$", f"./sim/{pkg}/"],
            cwd=a.checkout,
            env=env | {"ZZ_LW_SPEC": spec, "ZZ_LW_NOHIT": "1" if a.nohit else "",
                       "ZZ_LW_STATS": "1" if a.stats else ""},
            check=True,
        )
        if a.stats:
            r = json.loads((a.work / (spec.replace("/", "_") + "_stats.json")).read_text())
            items = r["equipment"]["items"]
            specs[spec]["stats60"] = {k: round(r["final"][i], 1) for i, k in STAT_KEYS.items()
                                      if k not in ("mp5", "armor", "haste")}
            # main hand, off hand, ranged (proto.ItemSlot 14, 15, 16)
            specs[spec]["weapons60"] = [(items[i] or {}).get("id") if i < len(items) else None for i in (14, 15, 16)]
            OUT.write_text(json.dumps(doc, indent=1) + "\n")
            continue
        wall = round(time.monotonic() - t0, 1)
        r = json.loads((a.work / (spec.replace("/", "_") + ("_nohit" if a.nohit else "") + ".json")).read_text())
        st, ps, sd, pd = r["stats"], r["pseudo"], r["stats_stdev"], r["pseudo_stdev"]
        ep = {
            **{k: round(st[i], 4) for i, k in STAT_KEYS.items()},
            **{k: round(ps[i], 4) for i, k in PSEUDO_KEYS.items()},
        }
        if a.nohit:
            specs[spec]["ep_nohit"] = ep
            specs[spec]["nohit"] = {"gear_hit_rating": r["gear_hit_rating"], "wall_s": round(time.monotonic() - t0, 1)}
            OUT.write_text(json.dumps(doc, indent=1) + "\n")
            continue
        n = r.get("samples") or []
        specs[spec] = {
            **specs.get(spec, {}),
            "reference": r["reference"],
            "wall_s": wall,
            "talents": r["talents"],
            "ep": {
                **{k: round(st[i], 4) for i, k in STAT_KEYS.items()},
                **{k: round(ps[i], 4) for i, k in PSEUDO_KEYS.items()},
            },
            "stdev": {
                **{k: round(sd[i], 4) for i, k in STAT_KEYS.items()},
                **{k: round(pd[i], 4) for i, k in PSEUDO_KEYS.items()},
            },
            "se": {k: round(sd[i] / n[i] ** 0.5, 4) for i, k in STAT_KEYS.items() if i < len(n) and n[i] > 0},
            "weapons": [(it or {}).get("id") for it in (r.get("equipment") or {}).get("items", [])][15:18],
        }
        print(spec, wall, "s", file=sys.stderr)
        OUT.write_text(json.dumps(doc, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
