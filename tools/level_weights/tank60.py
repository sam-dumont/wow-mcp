"""Measure physical survival slopes in the two pinned protection fixtures."""
import json
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

from heal60 import ENGINE, ITERATIONS, REVISION

FIXTURES = {"WARRIOR/protection": "protection-warrior-shield-bash",
            "PALADIN/protection": "protection-paladin-devotion-aura"}
STATS = {"str": (0, 30), "agi": (1, 30), "armor": (30, 200), "blockValue": (27, 30), "blockRating": (26, 15),
         "defense": (25, 20), "dodgeRating": (28, 24), "parryRating": (29, 30)}
DATA = Path(__file__).resolve().parents[2] / "data"


def measure(checkout, fixture, work, hp_per_sta):
    req = json.loads((checkout / f"fixtures/forever-gaps/{fixture}.request.json").read_text())
    req["simOptions"] = {"iterations": ITERATIONS, "randomSeed": "101", "saveAllValues": True}
    player = req["raid"]["parties"][0]["players"][0]
    path = work / "request.json"
    engine = checkout / "target/release/forever-engine"

    def run(command, *args):
        path.write_text(json.dumps(req))
        return json.loads(subprocess.check_output([engine, command, "--request", path, *args]))

    def dtps():
        sim = run("sim", "--gate")
        return sim["result"]["raidMetrics"]["parties"][0]["players"][0]["dtps"]["allValues"]

    prepared = run("prepare")["player"]["stats"]
    # The pinned engine still uses 10 health above the first 20 Stamina.
    health = prepared["Health"] + (hp_per_sta - 10) * max(0, prepared["Stamina"] - 20)
    baseline = dtps()
    result = {"sta": 1.0}
    for stat, (index, step) in STATS.items():
        stats = [0] * 41
        stats[index] = step
        player["bonusStats"] = {"stats": stats}
        # Health / mean incoming DPS is the expected time to die without heals.
        # Compare the gear swap to the HP from one Stamina on the live ruleset.
        after = dtps()
        change = (statistics.mean(baseline) / statistics.mean(after) - 1) * health
        result[stat] = round(max(0, change / (step * hp_per_sta)), 5)
    return {"health": health, "survival": result}


def main(checkout):
    revision = subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"], text=True).strip()
    if revision != REVISION:
        raise ValueError(f"expected forever-engine {REVISION}")
    hp = json.loads((DATA / "level-weights-judgments.json").read_text())["ruleset"]["health_per_stamina"]["value"]
    with tempfile.TemporaryDirectory() as work:
        specs = {spec: measure(checkout, fixture, Path(work), hp) for spec, fixture in FIXTURES.items()}
    doc = {"engine": ENGINE, "commit": revision, "seed": 101, "iterations": ITERATIONS,
           "fixtures": FIXTURES, "health_per_stamina": hp, "specs": specs}
    (DATA / "level-weights-tank60.json").write_text(json.dumps(doc, indent=1) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
