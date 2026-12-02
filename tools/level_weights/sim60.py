"""WoWSims Forever's own level-60 stat weights for every spec preset the
item-effects run sims (tools/item_effects SIM_SPECS), one spec per process:
the "easy" variant's damage stats (docs/level-weights.md).

    GOTOOLCHAIN from the checkout's go.mod; 12,500 iterations, seed 101.
    uv run --frozen python tools/level_weights/sim60.py --checkout DIR --work DIR

Installs tools/item_effects/harness (its adapters hold each package's
preset) and, beside each adapter, a copy calling harness/zzlevelweights;
writes data/level-weights-sim60.json (`specs`, with each spec's wall time).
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
    31: "mp5",
    27: "armor",
}
PSEUDO_KEYS = {0: "dps", 1: "ohdps", 2: "rdps"}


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
        (checkout / "sim" / src.parent.relative_to(fx.HARNESS / "adapters") / "zz_levelweights_test.go").write_text(t)


def main(argv: list[str] | None = None) -> int:
    import export as fx

    ap = argparse.ArgumentParser()
    ap.add_argument("--checkout", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    install(a.checkout)
    a.work.mkdir(parents=True, exist_ok=True)
    doc = json.loads(OUT.read_text()) if OUT.exists() else {}
    specs = doc.setdefault("specs", {})
    env = os.environ | {"GOTOOLCHAIN": fx.toolchain(a.checkout), "ZZ_LW_OUT": str(a.work)}
    for spec, (pkg, _ref) in fx.SIM_SPECS.items():
        if a.only and spec not in a.only:
            continue
        t0 = time.monotonic()
        subprocess.run(
            ["go", "test", "-tags=with_db", "-count=1", "-timeout=0", "-run", "^TestZZLevelWeights$", f"./sim/{pkg}/"],
            cwd=a.checkout,
            env=env | {"ZZ_LW_SPEC": spec},
            check=True,
        )
        wall = round(time.monotonic() - t0, 1)
        r = json.loads((a.work / (spec.replace("/", "_") + ".json")).read_text())
        st, ps, sd, pd = r["stats"], r["pseudo"], r["stats_stdev"], r["pseudo_stdev"]
        specs[spec] = {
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
            "weapons": [(it or {}).get("id") for it in (r.get("equipment") or {}).get("items", [])][15:18],
        }
        print(spec, wall, "s", file=sys.stderr)
        OUT.write_text(json.dumps(doc, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
