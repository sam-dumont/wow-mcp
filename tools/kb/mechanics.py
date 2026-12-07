"""Typed game rules extracted only from accepted statements about official changes."""
import math
import re
import sys
from datetime import date

# The number is in the source's units. Percentage changes are relative to the named
# Classic baseline, never compounded with a previously extracted percentage.
FIELDS = {"stats.health_per_stamina.health_per_point": "health per point of Stamina above 20",
          "regen.drink_mana.multiplier": "drink mana multiplier relative to Classic",
          "creature.health.open_world": "open-world enemy health multiplier relative to Classic",
          "creature.health.dungeon": "dungeon enemy health multiplier relative to Classic",
          "creature.damage.open_world": "open-world enemy damage multiplier relative to Classic",
          "creature.damage.dungeon_50_plus": "level 50+ dungeon enemy damage multiplier relative to Classic",
          "regen.five_second_rule.seconds": "seconds until Spirit regeneration resumes after spending mana",
          "combat.wand.global_cooldown": "wand global cooldown in seconds"}
SUBJECT = {"stats": ("stamina", "health"), "regen.drink_mana": ("drink", "mana"),
           "creature.health": ("health",), "creature.damage": ("damage",),
           "regen.five_second_rule": ("regen",), "combat.wand": ("wand", "cooldown")}
PROMPT = (" For an explicit official change to a numeric rule, set mechanic to its exact field, amount to its "
          "new value and effective to the date of that change. A multiplier is relative to Classic and must have "
          "an explicit baseline. For anything else use an empty mechanic and effective, and amount 0. Fields: "
          + ", ".join(f"{key} ({meaning})" for key, meaning in FIELDS.items()))
# A string, not an enum of FIELDS: the field names are in PROMPT and attach() checks them (an enum grew the
# grammar the API compiles; tools/kb/researchfacts.PROPERTIES says why).
PROPERTIES = {"mechanic": {"type": "string"}, "amount": {"type": "number"},
              "effective": {"type": "string"}}


def attach(rec, proposal, evidence):
    key, amount = proposal.get("mechanic"), proposal.get("amount")
    if key and key not in FIELDS:
        print(f"mechanic {key!r} is not one of the fields ({', '.join(FIELDS)}): not taken", file=sys.stderr)
        return
    if (key not in FIELDS or rec["source_type"] != "official" or rec["confidence"] != "high"
            or type(amount) not in (int, float) or not math.isfinite(amount) or amount <= 0):
        return
    try:
        effective = date.fromisoformat(proposal.get("effective", ""))
        if effective > date.fromisoformat(rec["last_verified"]):
            return
    except (ValueError, TypeError):
        return
    words = next(words for prefix, words in SUBJECT.items() if key.startswith(prefix + "."))
    if not all(word in rec["text"].lower() for word in words):
        return
    evidence = " ".join(line for line in re.split(r"(?<=[.!?])\s+|\n", evidence)
                        if all(word in line.lower() for word in words))
    # Require the number in both the official text and the vetted paraphrase.
    numbers = {float(n) for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", evidence)}
    stated = {float(n) for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", rec["text"])}
    possible = {float(amount)}
    if "multiplier" in FIELDS[key]:
        possible.add(round(abs(amount - 1) * 100, 8))
    if numbers & stated & possible:
        rec["mechanic"] = {"field": key, "value": amount, "effective": effective.isoformat()}


def promote(rules, rec):
    fact = rec.get("mechanic") or {}
    field = fact.get("field")
    if field not in FIELDS or rec.get("source_type") != "official" or rec.get("confidence") != "high":
        return
    rule, name = field.rsplit(".", 1)
    old = rules.get(rule) or {}
    provenance = dict(old.get("fields") or {})
    if (provenance.get(name) or {}).get("date", "") > fact["effective"]:
        return
    provenance[name] = {"value": fact["value"], "date": fact["effective"], "source_url": rec["source_url"],
                        "statement": rec["text"]}
    newest = max(provenance.values(), key=lambda f: f["date"])
    rules[rule] = {"statement": newest["statement"], "source_url": newest["source_url"], "date": newest["date"],
                   "source_type": "official", "scope": "forever", "confidence": "high",
                   "last_verified": rec["last_verified"], "value": {k: v["value"] for k, v in provenance.items()},
                   "fields": provenance}
