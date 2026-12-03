"""Measure healer equivalence points using the pinned forever-engine Rust checkout.

Build the engine with cargo build --locked --release, then pass its checkout
as the only argument. Fixtures, seeds and stat perturbations are reproducible.
"""
import json
import math
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

REVISION = "2b9a52954044456861edb12eb584e296fd44e40b"
ENGINE = "https://github.com/Ltz-lab/forever-engine"
FIXTURES = {
    "DRUID/restoration": "healers/restoration-druid",
    "PALADIN/holy": "mage/prepared-v2/holy-paladin-healing",
    "PRIEST/discipline": "healers/holy-priest",
    "PRIEST/holy": "healers/holy-priest",
    "SHAMAN/restoration": "healers/restoration-shaman",
}
# Index in the engine's proto.Stat array and extra points on the gear.
STATS = {"heal": (4, 40), "int": (3, 20), "spi": (16, 20), "mp5": (34, 10),
         "critRating": (13, 28), "haste": (14, 20)}
ITERATIONS = 1200
OUT = Path(__file__).resolve().parents[2] / "data" / "level-weights-heal60.json"


def request(checkout, spec):
    path = checkout / "fixtures" / (FIXTURES[spec] + ".request.json")
    req = json.loads(path.read_text())
    req["simOptions"] = {"iterations": ITERATIONS, "randomSeed": "101", "saveAllValues": True}
    player = req["raid"]["parties"][0]["players"][0]
    if spec == "PRIEST/discipline":
        # Forever Priests' 31/20 healing build. Use its trained Penance on cooldown.
        player["talentsString"] = "005005031330011531-0350501303"
        player["rotation"]["priorityList"].insert(1, {"action": {"castSpell": {
            "spellId": {"spellId": 1316995}, "target": {"type": "Self"}}}})
    return req


def simulate(checkout, req, work):
    infile = work / "request.json"
    infile.write_text(json.dumps(req))
    result = subprocess.run([checkout / "target/release/forever-engine", "sim", "--gate",
                             "--request", infile], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    player = json.loads(result.stdout)["result"]["raidMetrics"]["parties"][0]["players"][0]
    return {k: player[k]["allValues"] for k in ("hps", "burstHps")}


def measure(checkout, spec, work):
    req = request(checkout, spec)
    baseline = simulate(checkout, req, work)
    player = req["raid"]["parties"][0]["players"][0]
    result = {k: {} for k in baseline}
    for stat, (index, step) in STATS.items():
        stats = [0] * 41
        stats[index] = step
        player["bonusStats"] = {"stats": stats}
        sample = simulate(checkout, req, work)
        for metric, before in baseline.items():
            paired = [(b - a) / step for a, b in zip(before, sample[metric], strict=True)]
            result[metric][stat] = {"per_point": round(statistics.mean(paired), 6),
                                    "se": round(statistics.stdev(paired) / math.sqrt(len(paired)), 6)}
    return {"fixture": FIXTURES[spec], "talents": player["talentsString"], **result}


def main(checkout):
    revision = subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"], text=True).strip()
    if revision != REVISION:
        raise ValueError(f"expected forever-engine {REVISION}, found {revision}")
    doc = {"engine": ENGINE, "commit": revision, "seed": 101, "iterations": ITERATIONS, "specs": {}}
    with tempfile.TemporaryDirectory() as work:
        for spec in FIXTURES:
            doc["specs"][spec] = measure(checkout, spec, Path(work))
            print(spec, flush=True)
    OUT.write_text(json.dumps(doc, indent=1) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
