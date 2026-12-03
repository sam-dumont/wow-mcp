"""Build the two level-60 profiles from simulator measurements and PvP guide priorities."""
import json
import statistics
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data"

# First three gear priorities by spec (foreverbattlegrounds.com/gearing/<class>/<spec>/).
# Weapon DPS has no stat-budget unit and retains its simulator slope.
PRIORITIES = {
    "WARRIOR": {"arms": "weapon str sta", "fury": "str sta hitRating", "protection": "sta armor str"},
    "PALADIN": {"holy": "sta heal mp5", "protection": "sta defense hitRating", "retribution": "weapon str sta"},
    "HUNTER": {"beastmastery": "weapon agi hitRating", "marksmanship": "weapon hitRating agi",
               "survival": "weapon hitRating agi"},
    "ROGUE": dict.fromkeys(("assassination", "combat", "subtlety"), "weapon hitRating agi"),
    "PRIEST": {"discipline": "sta heal mp5", "holy": "sta heal mp5", "shadow": "sta sp hitRating"},
    "SHAMAN": {"elemental": "sp sta critRating", "enhancement": "weapon str sta", "restoration": "heal sta mp5"},
    "MAGE": {"arcane": "sta sp critRating", "fire": "sta sp critRating", "frost": "sta sp hitRating"},
    "WARLOCK": {"affliction": "sp sta int", "demonology": "sta sp int", "destruction": "sp critRating sta"},
    "DRUID": {"balance": "sta sp critRating", "feral": "sta agi critRating", "restoration": "mp5 sta heal"},
}
BUDGET = {"sp": .86, "heal": .45, "mp5": 2.5, "armor": .1, "defense": 1.2}
SCHOOLS = ("spFire", "spFrost", "spShadow", "spNature", "spArcane", "spHoly")


def priority_order(w, order):
    """Least-squares projection onto a non-increasing order, per item-budget point."""
    pools = []
    for key in order:
        if key == "weapon":
            continue
        pools.append(([key], w.get(key, 0) / BUDGET.get(key, 1)))
        while len(pools) > 1 and pools[-2][1] < pools[-1][1]:
            right, b = pools.pop()
            left, a = pools.pop()
            pools.append((left + right, (a * len(left) + b * len(right)) / (len(left) + len(right))))
    for keys, mean in pools:
        for key in keys:
            w[key] = mean * BUDGET.get(key, 1)


def healing(profile, metric):
    stats = profile[metric]
    anchor = stats["heal"]["per_point"]
    if anchor <= 2 * stats["heal"]["se"]:
        raise ValueError(f"unresolved healing reference for {profile['fixture']}")
    return {k: v["per_point"] / anchor for k, v in stats.items() if v["per_point"] > 2 * v["se"]}


def profiles(sim, healers, effects, tanks, hp_per_sta):
    result = {}
    for cls, specs in PRIORITIES.items():
        for key, order in specs.items():
            name = f"{cls}/{key}"
            if name in healers:
                pve = healing(healers[name], "hps")
                pvp = healing(healers[name], "burstHps")
                for k in ("spi", "mp5"):
                    pvp[k] = pve.get(k, 0)
            else:
                pve = dict(sim[name]["ep"])
                if cls == "HUNTER":
                    # Generic Attack Power on gear increases both melee and ranged AP.
                    pve["ap"] = pve.get("ap", 0) + pve.get("rap", 0)
                pvp = dict(pve)
                if key == "protection":
                    # Incoming damage over a fight is proportional to its length.
                    # At break-even survival, d(effective health)/H = d(party DPS)/party DPS.
                    # One reference tank, three damage dealers at the median preset and one healer.
                    dps = [e["base_dps"] for n, e in effects.items()
                           if n in sim and not n.endswith("/protection")]
                    party_dps = effects[name]["base_dps"] + 3 * statistics.median(dps)
                    threat = tanks[name]["health"] * effects[name]["dps_per_point"] / (hp_per_sta * party_dps)
                    pve = {k: v * threat for k, v in pve.items()}
                    for stat, slope in tanks[name]["survival"].items():
                        pve[stat] = pve.get(stat, 0) + slope
                        pvp[stat] = max(pvp.get(stat, 0), slope)
                effect = effects[name]
                # Linear marginal hit below the same-level cap. 10 rating = 1%.
                pvp["hitRating"] = effect["base_dps"] / effect["dps_per_point"] / 1000
            pvp["sta"] = max(pvp.get(k, 0) / BUDGET.get(k, 1) for k in ("str", "agi", "int", "sp", "heal"))
            before = pvp.get("sp", 0)
            priority_order(pvp, order.split())
            if before:
                for school in SCHOOLS:
                    pvp[school] = pvp.get(school, 0) * pvp["sp"] / before
            for w in (pve, pvp):
                w["dmgheal"] = w.get("sp", 0) + w.get("heal", 0)
            result[name] = {mode: {k: round(v, 3) for k, v in w.items() if v > 0 or k == "ohdps"}
                            for mode, w in (("pve", pve), ("pvp", pvp))}
    return result


def build():
    def read(name):
        return json.loads((DATA / name).read_text())
    tanks = read("level-weights-tank60.json")
    return profiles(read("level-weights-sim60.json")["specs"], read("level-weights-heal60.json")["specs"],
                    read("item-effects.json")["specs"], tanks["specs"], tanks["health_per_stamina"])
