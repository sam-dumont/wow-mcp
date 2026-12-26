"""Writes data/craft-reference.json: what a craft takes, so the server can
say what levelling a profession costs and what stands between a character
and a crafted item (wowstats.crafting).

Two sources, both read as they ship:

- Polestar's profession guides (a release checkout, GPL-3.0, the same tag as
  the other Polestar exports: tools/polestar-tag), the route of record
  (owner, 2026-11-25: Polestar is the source of truth). The compiled guide
  pack (addon/Polestar_Guides/Guides.lua) is read by
  tools/route_reference/dump.lua, which runs it in an empty Lua environment
  as data. Kept per profession: each step's title and note (the guide's own
  text, its {item:N}-style tokens written out with the guide's names table)
  and its goals: what to craft (spell, made item, count or `until` skill,
  yellow and grey, reagents), learn, train, buy, take from the auction house
  or collect. From the notes, the numbers the goals don't carry: the skill a
  recipe is orange from ("is orange at 104"), what a trainer recipe needs and
  costs ("{spell:3866} (from 85, 2s 50c)"), a pattern's vendor price
  ("teaches ... for 15s") and the vendor goods' prices ("44 {item:2321}
  (44s)": a unit price). Since v0.4.4 the notes carry none of these: the
  patterns and vendor goods a guide buys are priced from the release's
  Codex (`--codex`, tools/polestar_codex.py: the release zip's
  Polestar_Codex, the client's vendor price per stack), and what is left
  from the pinned v0.4.3.1 notes (`--notes`, tools/polestar_notes.py),
  except a trainer recipe's price: that is ForeverDB's (data/foreverdb/
  item-sources.json `trainer_costs`), joined by wowstats.crafting.
- Forever's client tables on wago.tools (`--build`, by default the watched
  build, data/kb/watch.json's: the client-build kind reruns this export), with
  the hotfix cache's rows laid over them (data/client-hotfixes.json, tools/
  client_hotfixes/export.py: the 8 December 2026 reagent cuts are hotfixes,
  never in wago.tools' tables): every recipe of a crafting profession
  (SkillLineAbility: its skill line, yellow and grey; SpellReagents; the item
  it makes, SpellEffect 24), every recipe item and the recipe it teaches
  (ItemEffect trigger 6, through ItemXItemEffect) with the skill it asks
  (ItemSparse RequiredSkillRank), and which made items bind when picked up
  (ItemSparse Bonding 1: nobody can sell one on the auction house).

Stdlib only, the same file byte for byte on every run:

    git clone --depth 1 --branch "$(cat tools/polestar-tag)" https://github.com/fitzforge/polestar /tmp/polestar
    uv run python tools/craft_reference/export.py --polestar /tmp/polestar
    uv run python tools/craft_reference/export.py --check     # offline: the committed file
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import shrink_guard  # noqa: E402 - tools/shrink_guard.py

OUT = ROOT / "data" / "craft-reference.json"
# The tables read from text Polestar writes for players (its notes and goals): checked for lost rows.
GUARDED = ("guides", "trainer", "pattern_vendor", "vendor", "trainer_npcs", "recipes", "patterns")
DUMP = ROOT / "tools" / "route_reference" / "dump.lua"


def watched_build() -> str:
    """The client build the KB watch took (watch.json in the KB, tools/kb/watch.py): every client table
    follows it."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from wowstats.kb import api  # noqa: PLC0415

    return api.document("watch.json")["client_build"]["known"]

HOTFIXES = ROOT / "data" / "client-hotfixes.json"
# The crafting skill lines (and the gathering ones whose guides craft:
# Mining smelts). Fishing, Herbalism and Skinning make nothing.
CRAFTING = {129: "First Aid", 164: "Blacksmithing", 165: "Leatherworking", 171: "Alchemy", 185: "Cooking",
            186: "Mining", 197: "Tailoring", 202: "Engineering", 333: "Enchanting"}
TABLES = ("SkillLineAbility", "SpellReagents", "SpellEffect", "ItemEffect", "ItemXItemEffect", "ItemSparse",
          "SpellName", "SpellMisc", "SpellCastTimes", "SpellCooldowns", "SpellTotems", "TotemCategory",
          "SpellItemEnchantment", "SpellEquippedItems")
CREATE_ITEM = "24"  # SpellEffect.Effect: create an item
LEARN_TRIGGER = "6"  # ItemEffect.TriggerType: on learn (a recipe item)
USE_TRIGGER = "0"  # ItemEffect.TriggerType: on use (food, a potion)
BIND_ON_PICKUP = 1
COIN = {"g": 10000, "s": 100, "c": 1}
MONEY = r"\d+[gsc](?: \d+[gsc])*"
TOKEN = re.compile(r"\{(\w+):(\d+)\}")
# Numbers Polestar writes in its notes and not in its goals.
ORANGE = re.compile(r"\{(?:spell|item):(\d+)\} is orange at (\d+)")
LEARN_FROM = re.compile(r"\{spell:(\d+)\} \(from (\d+)(?:, (" + MONEY + r"))?\)")
TEACHES = re.compile(r"\{item:(\d+)\} teaches \{item:\d+\} \(\{skill:\d+\} (\d+)\) for (" + MONEY + ")")
VENDOR = re.compile(r"(\d+) \{item:(\d+)\} \((" + MONEY + r")\)")


def copper(text: str | None) -> int | None:
    if not text:
        return None
    return sum(int(n) * COIN[u] for n, u in re.findall(r"(\d+)([gsc])", text))


def i(v) -> int:
    try:
        return int(float(v or 0))
    except (TypeError, ValueError):
        return 0


def wago(table: str, build: str) -> list[dict]:
    sys.path.insert(0, str(ROOT))
    from wowstats.upstream import WAGO_URL, fetch_patiently, table_url

    body = fetch_patiently(table_url(WAGO_URL, table, build), timeout=180)
    if not body:
        raise SystemExit(f"wago.tools has no {table} for {build}")
    rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))
    if not rows:
        raise SystemExit(f"wago.tools has no {table} rows for {build}")
    return rows


def guides(checkout: Path, lua: str) -> list[dict]:
    """The profession guides the release ships, as dump.lua reads them."""
    r = subprocess.run([lua, str(DUMP), str(checkout / "addon"), "guides"], capture_output=True, text=True,
                       check=False)
    if r.returncode != 0:
        raise SystemExit(f"{lua} dump.lua: {r.stderr}")
    return [g for g in json.loads(r.stdout)["guides"] if str(g.get("id", "")).startswith("forever/professions/")]


def render(text: str, names: dict) -> str:
    """A guide's text with its tokens written out from its own names table."""
    return TOKEN.sub(lambda m: names.get(f"{m.group(1)}:{m.group(2)}") or f"{m.group(1)} {m.group(2)}", text or "")


def _goal(g: dict, orange: dict) -> dict | None:
    t = g.get("t")
    if t == "craft":
        out = {"t": "craft", "spell": g["spell"], "item": g.get("item"),
               "reagents": [[r["item"], r["count"]] for r in g.get("reagents") or []]}
        for k, key in (("count", "count"), ("untilSkill", "until"), ("yellow", "yellow"), ("grey", "grey")):
            if g.get(k) is not None:
                out[key] = g[k]
        if g["spell"] in orange:
            out["orange"] = orange[g["spell"]]
        return out
    if t == "learn":
        # `learn <spell> npc <id>,<id>` (pack format 12): the trainers who teach it, one as `npc`, several as
        # `candidates`; a recipe item's learn names none.
        npcs = {c["npc"] for c in g.get("candidates") or [] if c.get("npc")} | ({g["npc"]} if g.get("npc") else set())
        npcs = sorted(npcs)
        return {"t": "learn", "spell": g["spell"], **({"item": g["item"]} if g.get("item") else {}),
                **({"only": g["only"]} if g.get("only") else {}), **({"npcs": npcs} if npcs else {})}
    if t == "spec":
        # A profession specialisation to pick (pack format 12): the spell, the choice it is one of, who starts it.
        return {"t": "spec", "spell": g["spell"], "choices": sorted(g.get("specs") or [g["spell"]]),
                **({"npc": g["npc"]} if g.get("npc") else {}), **({"only": g["only"]} if g.get("only") else {})}
    if t == "train":
        # A gathering guide's train goal names the cap only (Fishing, Mining).
        return {"t": "train", **({"rank": g["rank"]} if g.get("rank") else {}),
                **({"max": g["rankMax"]} if g.get("rankMax") else {}),
                **({"optional": True} if g.get("optional") else {})}
    if t in ("buy", "auction", "collect"):
        return {"t": t, "item": g["item"], **({"count": g["count"]} if g.get("count") else {})}
    if t in ("level", "skill"):
        return {"t": t, "level": g.get("level")}
    return None  # goto, accept, turnin, complete: the guide's own errands, shown by its text


def guide_out(g: dict) -> tuple[int, dict, dict, dict, dict, dict]:
    """(skill line, the guide as kept, trainer recipes, pattern prices, vendor unit prices, the trainers
    who teach each recipe)."""
    names = g.get("names") or {}
    line = next((s["skillLine"] for s in g.get("sections") or [] if s.get("skillLine")), None)
    learn: dict[int, dict] = {}
    teachers: dict[int, set] = {}
    patterns: dict[int, dict] = {}
    vendor: dict[int, int] = {}
    steps = []
    for n, s in enumerate(g.get("steps") or [], 1):
        note = s.get("note") or ""
        orange: dict[int, int] = {}
        for ident, at in ORANGE.findall(note):
            craft = next((x for x in s.get("goals") or [] if x.get("t") == "craft"
                          and int(ident) in (x.get("spell"), x.get("item")) and x.get("untilSkill")), None)
            if craft:
                orange[craft["spell"]] = int(at)
        for spell, frm, price in LEARN_FROM.findall(note):
            learn[int(spell)] = {"from": int(frm), "copper": copper(price)}
        for item, skill, price in TEACHES.findall(note):
            patterns[int(item)] = {"skill": int(skill), "copper": copper(price)}
        for count, item, price in VENDOR.findall(note):
            if int(count) > 0:
                vendor[int(item)] = round(copper(price) / int(count))
        goals = [x for x in (_goal(x, orange) for x in s.get("goals") or []) if x]
        for x in goals:
            if x["t"] == "learn" and x.get("npcs"):  # trainers teach it, whatever item the step names too (#665)
                teachers.setdefault(x["spell"], set()).update(x["npcs"])
        # `when spec <spell>` (pack format 12): the step belongs to that specialisation's branch only.
        spec = next((w["spell"] for w in s.get("when") or [] if w.get("k") == "spec" and not w.get("neg")), None)
        steps.append({"n": n, "title": render(s.get("title"), names), "note": render(note, names),
                      "section": s.get("section"), "goals": goals, **({"spec": spec} if spec else {})})
    out = {"id": g["id"], "title": render(g.get("title"), names),
           "sections": [[x["from"], x["to"]] for x in g.get("sections") or []], "steps": steps}
    return line, out, learn, patterns, vendor, {k: sorted(v) for k, v in teachers.items()}


def keep_guide(by_line: dict, line, g: dict, out: dict) -> None:
    """One guide per skill line. v0.4.4 adds paired guides (mining-blacksmithing, tailoring-enchanting) that
    start on the same line: the profession's own guide is the route of record, whichever comes first."""
    skill = next((s.get("skill") for s in g.get("sections") or [] if s.get("skillLine") == line), None) or ""
    own = g["id"].rsplit("/", 1)[-1] == skill.lower().replace(" ", "-")
    if line and (own or str(line) not in by_line):
        by_line[str(line)] = out


def notes_tables(compiled: list[dict]) -> tuple[dict, dict, dict]:
    """The trainer recipes, pattern prices and vendor prices the guides' notes carry."""
    learn, patterns, vendor = {}, {}, {}
    for g in compiled:
        _, _, ln, pt, vd, _ = guide_out(g)
        learn.update(ln)
        patterns.update(pt)
        vendor.update(vd)
    return learn, patterns, vendor


def codex_tables(compiled: list[dict], codex: dict[int, list[str]], stack: dict[int, int], patterns: dict,
                 label: str) -> tuple[dict, dict]:
    """The items the guides send the player to buy (their `buy` goals), priced from Polestar's Codex
    (tools/polestar_codex.py): the patterns among them ({skill, copper}) and the vendor goods (copper per
    unit: the Codex's stack price over ItemSparse's VendorStackCount, at a vendor with unlimited stock).
    Only what a guide buys: the Codex lists Classic's limited-supply vendors (herbs, leather, engineering
    parts) without their limit, so a reagent it merely lists a vendor for isn't a vendor good."""
    import polestar_codex as PC  # noqa: PLC0415 - tools/polestar_codex.py

    bought = {x["item"] for g in compiled for s in g.get("steps") or [] for x in s.get("goals") or []
              if x.get("t") == "buy" and x.get("item")}
    pats, goods = {}, {}
    for item in sorted(bought):
        rec = codex.get(item) or []
        free, limited = PC.vendor(rec)
        if str(item) in patterns and (free or limited):
            pats[item] = {"skill": PC.skill(rec) or patterns[str(item)][1], "copper": min(free or limited),
                          "source": label}
        elif free:
            goods[item] = round(min(free) / max(1, stack.get(item, 1)))
    return pats, goods


def tool_tables(totems: list[dict], categories: list[dict], sparse: dict, recipes: dict) -> dict:
    """The tools a recipe needs on it, not used up (SpellTotems): `tc`, the tool categories (an Enchanting rod,
    a Blacksmith Hammer: TotemCategory) and `ti`, a named item (Flint and Tinder), on each recipe; and `tools`,
    each category with the items that count as it (ItemSparse TotemCategoryID of the same category type whose
    mask covers the category's: a Runed Truesilver Rod is a Runed Copper Rod too), the lowest first."""
    cats = {r["ID"]: r for r in categories}
    used: set[str] = set()
    for r in totems:
        e = recipes.get(r["SpellID"])
        if not e:
            continue
        tc = sorted({i(r[f"RequiredTotemCategoryID_{k}"]) for k in range(2)} - {0})
        ti = sorted({i(r[f"Totem_{k}"]) for k in range(2)} - {0})
        if tc:
            e["tc"] = tc
            used |= {str(c) for c in tc}
        if ti:
            e["ti"] = ti
    tools = {}
    for c in sorted(used, key=int):
        cat = cats.get(c) or {}
        mask, kind = i(cat.get("TotemCategoryMask")), cat.get("TotemCategoryType")
        items = []
        for item, s in sparse.items():
            ic = cats.get(s.get("TotemCategoryID") or "0")
            if ic and ic.get("TotemCategoryType") == kind and i(ic["TotemCategoryMask"]) & mask == mask:
                items.append((i(ic["TotemCategoryMask"]) & 0xFFFFFFFF, i(item)))
        tools[c] = {"name": cat.get("Name_lang"), "items": [x for _m, x in sorted(items)]}
    return tools




def hotfixes() -> dict:
    """data/client-hotfixes.json ({} without it)."""
    return json.loads(HOTFIXES.read_text(encoding="utf-8")) if HOTFIXES.exists() else {}


def with_hotfixes(rows: list[dict], hot: dict) -> list[dict]:
    """A file table with the hotfix cache's rows over it, by record id (None: the hotfix removed the row)."""
    by_id = {r["ID"]: r for r in rows}
    for rid, r in hot.items():
        if r is None:
            by_id.pop(rid, None)
        else:
            by_id[rid] = r
    return list(by_id.values())


def client(build: str) -> dict:
    t = {name: wago(name, build) for name in TABLES}
    t["SpellReagents"] = with_hotfixes(t["SpellReagents"], hotfixes().get("SpellReagents") or {})
    reagents = {}
    for r in t["SpellReagents"]:
        # A count of 0 is a reagent the hotfix took out (Nethergeld Shoulders' Greater Nether Essence, 2026-12-08).
        rs = [[i(r[f"Reagent_{k}"]), i(r[f"ReagentCount_{k}"])] for k in range(8)
              if i(r.get(f"Reagent_{k}")) and i(r.get(f"ReagentCount_{k}"))]
        if rs:
            reagents[r["SpellID"]] = rs
    makes: dict[str, list[int]] = {}
    for e in t["SpellEffect"]:
        if e["Effect"] == CREATE_ITEM and i(e["EffectItemType"]) and e["SpellID"] not in makes:
            makes[e["SpellID"]] = [i(e["EffectItemType"]), max(1, i(e["EffectBasePointsF"]))]
    names = {r["ID"]: r["Name_lang"] for r in t["SpellName"]}
    # A craft's cast time, milliseconds: SpellMisc's CastingTimeIndex (the base difficulty row) into
    # SpellCastTimes' Base, the time the client's spell tooltip shows (wowstats.crafting: the time a route takes).
    cast_ms = {r["ID"]: i(r["Base"]) for r in t["SpellCastTimes"]}
    casts = {r["SpellID"]: cast_ms.get(r["CastingTimeIndex"]) for r in t["SpellMisc"] if i(r.get("DifficultyID")) == 0}
    # A craft's cooldown, milliseconds (a transmute's): SpellCooldowns' own or category recovery time.
    cooldowns = {r["SpellID"]: max(i(r["RecoveryTime"]), i(r["CategoryRecoveryTime"]))
                 for r in t["SpellCooldowns"] if i(r.get("DifficultyID")) == 0}
    recipes = {}
    for r in t["SkillLineAbility"]:
        line = i(r["SkillLine"])
        if line not in CRAFTING or r["Spell"] not in reagents:
            continue
        e = {"p": line, "name": names.get(r["Spell"]) or None, "y": i(r["TrivialSkillLineRankLow"]),
             "g": i(r["TrivialSkillLineRankHigh"]), "r": reagents[r["Spell"]]}
        if r["Spell"] in makes:
            e["i"], e["n"] = makes[r["Spell"]]
        if casts.get(r["Spell"]):
            e["c"] = casts[r["Spell"]]
        if cooldowns.get(r["Spell"]):
            e["cd"] = cooldowns[r["Spell"]]
        if r["AcquireMethod"] == "1":
            e["auto"] = True  # learned with the skill itself
        recipes[r["Spell"]] = e
    sparse = {r["ID"]: r for r in t["ItemSparse"]}
    effect = {r["ID"]: r for r in t["ItemEffect"]}
    teaches = {}
    for x in t["ItemXItemEffect"]:
        e = effect.get(x["ItemEffectID"])
        if e and e["TriggerType"] == LEARN_TRIGGER and e["SpellID"] in recipes:
            s = sparse.get(x["ItemID"]) or {}
            teaches[x["ItemID"]] = [i(e["SpellID"]), i(s.get("RequiredSkillRank"))]
    # A pattern's own name in the client (ItemSparse Display_lang): forever-db keeps the names of items Forever
    # renamed from Classic's (16221 teaches Enchant Chest - Major Stamina, "Formula: Enchant Chest - Major Stamina"
    # in the client, "... Major Health" in forever-db). A pattern only in the hotfix cache has none here.
    pattern_names = {k: sparse[k]["Display_lang"] for k in sorted(teaches, key=int)
                     if (sparse.get(k) or {}).get("Display_lang")}
    # The reputation a pattern asks before its quartermaster sells it (ItemSparse MinFactionID, MinReputation
    # 0 Hated .. 7 Exalted): Plans: Blackfury is Thorium Brotherhood Revered, [59, 6].
    gates = {k: [i(sparse[k].get("MinFactionID")), i(sparse[k]["MinReputation"])] for k in teaches
             if k in sparse and i(sparse[k].get("MinReputation")) > 0 and i(sparse[k].get("MinFactionID")) > 0}
    tools = tool_tables(t["SpellTotems"], t["TotemCategory"], sparse, recipes)
    by_spell: dict[str, list[dict]] = {}
    for e in t["SpellEffect"]:
        if i(e.get("DifficultyID")) == 0:
            by_spell.setdefault(e["SpellID"], []).append(e)
    # The buff a made food or drink leaves (its use spells, ItemEffect TriggerType 0): what Cooking's answers
    # rank food by. Enchanting's enchants and their stats, for the character's own slots.
    uses: dict[str, list[str]] = {}
    for x in t["ItemXItemEffect"]:
        e = effect.get(x["ItemEffectID"])
        if e and e["TriggerType"] == USE_TRIGGER:
            uses.setdefault(x["ItemID"], []).append(e["SpellID"])
    buffs = {}
    for k in sorted({str(e["i"]) for e in recipes.values() if e.get("i")}, key=int):
        b = food_buff(uses.get(k, []), by_spell, names)
        if b:
            buffs[k] = b
    ench_spells, ench_stats = enchants(recipes, t, by_spell)
    made = {str(e["i"]) for e in recipes.values() if e.get("i")}
    bop = sorted(int(k) for k in made | teaches.keys() if i((sparse.get(k) or {}).get("Bonding")) == BIND_ON_PICKUP)
    # SellPrice: what a vendor pays for one made item (copper): the value of a craft past what the auction
    # house can take (wowstats.crafting.resale), and the base of an auction's deposit.
    sell = {k: i((sparse.get(k) or {}).get("SellPrice")) for k in sorted(made, key=int)
            if i((sparse.get(k) or {}).get("SellPrice"))}
    # VendorStackCount: how many one vendor price buys (Codex prices are per stack); popped by main.
    stack = {i(k): i(r.get("VendorStackCount")) for k, r in sparse.items() if i(r.get("VendorStackCount")) > 1}
    # BuyPrice over VendorStackCount: one unit's vendor price at this build, which reprices the vendor goods
    # and patterns the guides and the Codex name (their copper is the Codex's, taken at Polestar's build):
    # 1.60.1.71346 cut six rep-recipe reagents' BuyPrice 10g -> 2g (2026-12-09). Popped by main.
    buy = {i(k): round(i(r["BuyPrice"]) / max(1, i(r.get("VendorStackCount")))) for k, r in sparse.items()
           if i(r.get("BuyPrice")) > 0}
    return {"recipes": dict(sorted(recipes.items(), key=lambda kv: int(kv[0]))),
            "patterns": dict(sorted(teaches.items(), key=lambda kv: int(kv[0]))), "pattern_names": pattern_names,
            "pattern_gates": dict(sorted(gates.items(), key=lambda kv: int(kv[0]))), "bop": bop, "sell": sell,
            "tools": tools, "buffs": buffs, "enchants": ench_spells, "enchant_stats": ench_stats,
            "_stack": stack, "_buy": buy}


# What a buff or an enchant adds, in the gear weights' stat keys (wowstats.gear stat_weight): a SpellEffect's
# aura (EffectAura) and its EffectMiscValue_0, read on the 1.60.1 client's food and enchant spells. Stats the
# weights don't score (resistances, gathering skills, speed) are named, not scored: `other`.
PRIMARY = {0: "str", 1: "agi", 2: "sta", 3: "int", 4: "spi"}
SCHOOL = {2: "spHoly", 4: "spFire", 8: "spNature", 16: "spFrost", 32: "spShadow", 64: "spArcane"}
ALL_MAGIC = 126
ITEM_STAT = {3: "agi", 4: "str", 5: "int", 6: "spi", 7: "sta", 12: "defense", 38: "ap", 39: "rap", 41: "heal",
             42: "sp", 43: "mp5", 45: ("sp", "heal"), 46: "hp5", 48: "blockValue", 84: "spHoly", 85: "spFire",
             86: "spNature", 87: "spFrost", 88: "spShadow", 89: "spArcane"}
APPLY_AURA, EQUIP_SPELL, ENCHANT_STAT, ENCHANT_RESIST, ENCHANT_DAMAGE, ENCHANT_ITEM = "6", 3, 5, 4, 2, "53"
PERIODIC_VALUE, PERIODIC_TRIGGER = "227", "23"  # Forever's food passes the amount to Well Fed (227)


def aura_stats(aura: int, misc: int, amount: float) -> dict:
    """{stat key: amount} for one aura, {"other": text} for an aura the weights don't score, {} for none."""
    if amount == 0:
        return {}
    if aura == 29:  # MOD_STAT
        return {k: amount for k in PRIMARY.values()} if misc == -1 else (
            {PRIMARY[misc]: amount} if misc in PRIMARY else {})
    if aura in (13, 135):  # MOD_DAMAGE_DONE, MOD_HEALING_DONE
        if aura == 135:
            return {"heal": amount}
        if misc & ALL_MAGIC == ALL_MAGIC:
            return {"sp": amount}
        return {SCHOOL[b]: amount for b in SCHOOL if misc & b}
    simple = {85: "mp5", 84: "hp5", 99: "ap", 124: "rap", 52: "crit", 57: "spellCrit", 54: "hit", 55: "spellHit",
              49: "dodge", 47: "parry", 51: "block"}
    if aura in simple:
        return {simple[aura]: amount}
    if aura == 290:  # MOD_CRIT_PCT: melee, ranged and spells
        return {"crit": amount, "spellCrit": amount}
    if aura == 30 and misc == 95:  # MOD_SKILL Defense
        return {"defense": amount}
    if aura == 22:  # MOD_RESISTANCE: armour is bit 1
        return {"armor": amount} if misc == 1 else {"other": f"+{amount:g} resistance"}
    return {"other": f"aura {aura}"}


def _add(into: dict, more: dict) -> None:
    for k, v in more.items():
        if k == "other":
            into.setdefault("other", [])
            for x in v if isinstance(v, list) else [v]:
                if x not in into["other"]:
                    into["other"].append(x)
        else:
            into[k] = into.get(k, 0) + v


def spell_stats(spell: str, effects: dict) -> dict:
    """The stats one spell's auras give."""
    out: dict = {}
    for e in effects.get(spell, []):
        if e["Effect"] == APPLY_AURA:
            _add(out, aura_stats(i(e["EffectAura"]), i(e["EffectMiscValue_0"]), float(e["EffectBasePointsF"] or 0)))
    return out


def food_buff(spells: list[str], effects: dict, names: dict) -> dict | None:
    """The buff an eaten or drunk item leaves (Well Fed and its kin): {spell, name, stats} from its use spells'
    triggered spells. Forever's food (Nutritious Food) gives the amount on its own aura 227 effect and the stat
    on the triggered Well Fed's (base points 1 there); Classic's (aura 23) on the triggered spell."""
    for sp in spells:
        for e in effects.get(sp, []):
            trig = e.get("EffectTriggerSpell") or "0"
            if e["Effect"] != APPLY_AURA or e["EffectAura"] not in (PERIODIC_VALUE, PERIODIC_TRIGGER) or trig == "0":
                continue
            stats: dict = {}
            for f in effects.get(trig, []):
                if f["Effect"] != APPLY_AURA:
                    continue
                amount = float(e["EffectBasePointsF"] or 0) if e["EffectAura"] == PERIODIC_VALUE \
                    else float(f["EffectBasePointsF"] or 0)
                _add(stats, aura_stats(i(f["EffectAura"]), i(f["EffectMiscValue_0"]), amount))
            if stats and set(stats) != {"other"}:
                return {"spell": i(trig), "name": names.get(trig), "stats": stats}
    return None


def enchant_stats(row: dict, effects: dict) -> dict:
    """What one SpellItemEnchantment adds: its equip spells' auras, its stat lines (ItemStat ids), resistances,
    weapon damage; a proc or on-use effect is named in `other`, never scored."""
    out: dict = {}
    for k in range(3):
        kind, arg, pts = i(row.get(f"Effect_{k}")), i(row.get(f"EffectArg_{k}")), i(row.get(f"EffectPointsMin_{k}"))
        if kind == EQUIP_SPELL:
            _add(out, spell_stats(str(arg), effects))
        elif kind == ENCHANT_STAT and arg in ITEM_STAT:
            keys = ITEM_STAT[arg]
            _add(out, {key: pts for key in (keys if isinstance(keys, tuple) else (keys,))})
        elif kind == ENCHANT_RESIST:
            _add(out, {"armor": pts} if arg == 0 else {"other": f"+{pts} resistance"})
        elif kind == ENCHANT_DAMAGE:
            _add(out, {"wpndmg": pts})
        elif kind:
            _add(out, {"other": "proc or on-use effect"})
    return out


# Character slots (the shipper's `slot`) an enchant's equipped-item rule reaches (SpellEquippedItems):
# InventoryType bits for armour, the item class for weapons.
INV_SLOT = {2: 2, 5: 5, 20: 5, 8: 8, 9: 9, 10: 10, 16: 15, 14: 17, 23: 17}
WEAPON_CLASS, ARMOR_CLASS, SHIELD_SUBCLASS = 2, 4, 6
TWO_HAND_SUBCLASSES = (1, 5, 6, 8, 10)  # two-handed axe, mace, polearm, sword, staff


def enchant_slots(rule: dict | None) -> list[int]:
    """The character slots one enchant spell reaches."""
    if not rule:
        return []
    cls, inv, sub = i(rule["EquippedItemClass"]), i(rule["EquippedItemInvTypes"]), i(rule["EquippedItemSubclass"])
    if cls == WEAPON_CLASS:
        return [16]
    if cls == ARMOR_CLASS and inv:
        return sorted({s for b, s in INV_SLOT.items() if inv & (1 << b)})
    if cls == ARMOR_CLASS and sub & (1 << SHIELD_SUBCLASS):
        return [17]
    return []


def enchants(recipes: dict, t: dict, effects: dict) -> tuple[dict, dict]:
    """Enchanting's enchant recipes ({spell: {e, slots, two_hand}}) and every enchant's stats ({enchant id:
    {name, stats}}), the ones worn too: a worn item's enchant id says what it has."""
    rows = {r["ID"]: r for r in t["SpellItemEnchantment"]}
    rules = {r["SpellID"]: r for r in t["SpellEquippedItems"]}
    by_spell = {}
    for sp, r in recipes.items():
        if r["p"] != 333 or r.get("i"):
            continue
        e = next((x for x in effects.get(sp, []) if x["Effect"] == ENCHANT_ITEM and i(x["EffectMiscValue_0"])), None)
        if not e:
            continue
        rule = rules.get(sp)
        out = {"e": i(e["EffectMiscValue_0"]), "slots": enchant_slots(rule)}
        if rule and i(rule["EquippedItemClass"]) == ARMOR_CLASS and i(rule["EquippedItemInvTypes"]):
            # The inventory types it takes (a shield's 14, not a held off-hand's 23).
            out["inv"] = [b for b in range(32) if i(rule["EquippedItemInvTypes"]) & (1 << b)]
        elif rule and i(rule["EquippedItemClass"]) == ARMOR_CLASS:
            out["inv"] = [14]
        if rule and i(rule["EquippedItemClass"]) == WEAPON_CLASS and i(rule["EquippedItemSubclass"]) and not (
                i(rule["EquippedItemSubclass"]) & ~sum(1 << s for s in TWO_HAND_SUBCLASSES)):
            out["two_hand"] = True
        by_spell[sp] = out
    stats = {}
    for rid, r in rows.items():
        st = enchant_stats(r, effects)
        if st:
            stats[rid] = {"name": r.get("Name_lang") or None, "stats": st}
    return (dict(sorted(by_spell.items(), key=lambda kv: int(kv[0]))),
            dict(sorted(stats.items(), key=lambda kv: int(kv[0]))))


def client_source(build: str) -> dict:
    hot = hotfixes().get("source") or {}
    return {"via": "wago.tools", "product": "wowf", "build": build, "tables": list(TABLES),
            **({"hotfix_cache": {"build": hot["build"], "tables": ["SpellReagents"],
                                 "file": "data/client-hotfixes.json"}} if hot.get("build") else {}),
            "note": "Game data (c) Blizzard Entertainment, used as facts"}


def reprice(vendor: dict, patterns: dict, buy: dict[int, int]) -> tuple[dict, dict]:
    """The vendor goods and patterns at the client build's own price (client()'s `_buy`), where it has one."""
    goods = {k: buy.get(int(k), v) for k, v in vendor.items()}
    pats = {k: {**v, "copper": buy[int(k)]} if int(k) in buy and "copper" in v else v for k, v in patterns.items()}
    return goods, pats


def check(path: Path) -> list[str]:
    """What's wrong with the committed file (offline)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"{path}: {e}"]
    bad = []
    if doc.get("schema") != 1 or not isinstance(doc.get("recipes"), dict) or not isinstance(doc.get("guides"), dict):
        return ["not a craft-reference file (schema 1, recipes, guides)"]
    for line, g in doc["guides"].items():
        if not line.isdigit() or not g.get("steps"):
            bad.append(f"guide {line}: no steps")
        for s in g.get("steps") or []:
            for x in s.get("goals") or []:
                if x.get("t") == "craft" and not (x.get("count") or x.get("until")):
                    bad.append(f"guide {line} step {s.get('n')}: a craft with neither a count nor a skill")
    for t in ("trainer", "pattern_vendor", "vendor"):
        if not doc.get(t):
            bad.append(f"{t}: empty (the guides' notes gave none: tools/polestar_notes.py, tools/shrink_guard.py)")
    for spell, r in doc["recipes"].items():
        if not spell.isdigit() or not r.get("r") or r.get("p") not in CRAFTING:
            bad.append(f"recipe {spell}: malformed")
    for item, (spell, _) in doc.get("patterns", {}).items():
        if str(spell) not in doc["recipes"]:
            bad.append(f"pattern {item} teaches {spell}, no such recipe")
    # Known facts (Forever client, 1.60.1): Gloves of Meditation's colours, the
    # Filigreed Shadow Circlet's pattern and its binding.
    gm = doc["recipes"].get("3852") or {}
    if (gm.get("y"), gm.get("g"), gm.get("i")) != (125, 155, 4318):
        bad.append("Gloves of Meditation (3852): yellow 125, grey 155, makes 4318")
    if doc.get("patterns", {}).get("253982") != [1257416, 125]:
        bad.append("Pattern: Filigreed Shadow Circlet (253982) teaches 1257416 at Tailoring 125")
    if 253981 not in doc.get("bop", []):
        bad.append("Filigreed Shadow Circlet (253981) binds when picked up")
    if doc.get("pattern_names", {}).get("16221") != "Formula: Enchant Chest - Major Stamina":
        bad.append("pattern 16221 is the client's Formula: Enchant Chest - Major Stamina (pattern_names)")
    return bad[:20]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--polestar", type=Path, help="a Polestar release checkout (tools/polestar-tag)")
    ap.add_argument("--lua", default="lua", help="a Lua 5.1-5.4 interpreter")
    ap.add_argument("--build", help="Forever's client build (default: data/kb/watch.json's)")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="check the committed file, offline")
    ap.add_argument("--codex", type=Path, help="tools/polestar_codex.py's release zip at the same tag: the "
                                               "pattern and vendor prices the guides' notes no longer carry")
    ap.add_argument("--notes", type=Path, help="tools/polestar_notes.py's pinned guides: the note tables' "
                                               "fallback, where the release's guides carry none")
    ap.add_argument("--client-only", action="store_true",
                    help="refresh only the client tables of the committed file and reprice its vendor goods, at "
                         "its own build or --build's (no Polestar)")
    a = ap.parse_args(argv)
    if a.client_only:
        doc = json.loads(a.out.read_text(encoding="utf-8"))
        doc["source"]["client_tables"] = client_source(a.build or doc["source"]["client_tables"]["build"])
        tables = client(doc["source"]["client_tables"]["build"])
        tables.pop("_stack")
        buy = tables.pop("_buy")
        if "vendor" in doc or "pattern_vendor" in doc:
            doc["vendor"], doc["pattern_vendor"] = reprice(doc.get("vendor") or {}, doc.get("pattern_vendor") or {},
                                                           buy)
        # The full build writes the client tables last, in client()'s order: a new table appended by
        # doc.update() landed after "tools" and failed the daily rebuild's --check (#588).
        doc = {k: v for k, v in doc.items() if k not in tables} | tables
        a.out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{a.out}: client tables at {doc['source']['client_tables']['build']}, "
              f"{len(doc['pattern_gates'])} patterns behind a reputation")
        return 0
    if a.check:
        bad = check(a.out)
        for b in bad:
            print(b, file=sys.stderr)
        print(f"{a.out}: {'ok' if not bad else f'{len(bad)} problems'}")
        return 1 if bad else 0
    if not a.polestar:
        ap.error("--polestar is required")
    build = a.build or watched_build()
    tag = (ROOT / "tools" / "polestar-tag").read_text(encoding="utf-8").strip()
    commit = subprocess.run(["git", "-C", str(a.polestar), "rev-parse", "HEAD"], capture_output=True, text=True,
                            check=False).stdout.strip() or None
    by_line, learn, patterns, vendor, teachers = {}, {}, {}, {}, {}
    compiled = guides(a.polestar, a.lua)
    for g in compiled:
        line, out, ln, pt, vd, tc = guide_out(g)
        keep_guide(by_line, line, g, out)
        learn.update(ln)
        patterns.update(pt)
        vendor.update(vd)
        for k, v in tc.items():
            teachers[k] = sorted(set(teachers.get(k, [])) | set(v))
    tables = client(build)
    stack = tables.pop("_stack")
    buy = tables.pop("_buy")
    # The chain for the note tables: the release's own notes, then its Codex (patterns and vendor goods),
    # then the pinned notes (tools/polestar_notes.py).
    codex_src = None
    if a.codex:
        import polestar_codex as PC  # noqa: PLC0415 - tools/polestar_codex.py

        c_pat, c_vend = codex_tables(compiled, PC.records(a.codex), stack, tables["patterns"],
                                     f"Polestar {tag} Codex")
        took = {"pattern_vendor": c_pat.keys() - patterns.keys(), "vendor": c_vend.keys() - vendor.keys()}
        patterns = {**c_pat, **patterns}
        vendor = {**c_vend, **vendor}
        codex_src = {"tag": tag, "file": a.codex.name, "licence": "GPL-3.0",
                     "notice": "Polestar_Codex/LICENSE-DATA.txt",
                     "files": ["Polestar_Codex/Items*.lua", "Polestar_Codex/Recipes*.lua"],
                     "note": "vendor prices (the client's ItemSparse BuyPrice per vendor stack) and patterns' skill, "
                             "for the items the guides buy",
                     "rows": {k: len(v) for k, v in took.items()}}
    notes_src = None
    if a.notes:
        import polestar_notes as PN  # noqa: PLC0415 - tools/polestar_notes.py

        n_learn, n_pat, n_vend = notes_tables(guides(a.notes, a.lua))
        took = {"trainer": n_learn.keys() - learn.keys(), "pattern_vendor": n_pat.keys() - patterns.keys(),
                "vendor": n_vend.keys() - vendor.keys()}
        learn = {**n_learn, **learn}
        patterns = {**n_pat, **patterns}
        vendor = {**n_vend, **vendor}
        if any(took.values()):
            notes_src = {"tag": PN.TAG, "commit": PN.COMMIT, "licence": "GPL-3.0", "files": sorted(PN.FILES),
                         "why": PN.WHY, "rows": {k: len(v) for k, v in took.items()}}
            # The pin gives a trainer recipe's "from" skill only: its price is ForeverDB's, joined where it is
            # read (wowstats.crafting._trainer_recipe, data/foreverdb/item-sources.json trainer_costs).
            for k in took["trainer"]:
                learn[k] = {**{f: v for f, v in learn[k].items() if f != "copper"}, "source": PN.LABEL}
            for k in took["pattern_vendor"]:
                patterns[k] = {**patterns[k], "source": PN.LABEL}
    vendor, patterns = reprice(vendor, patterns, buy)
    doc = {
        "schema": 1,
        "source": {
            "polestar": {"tag": tag, "commit": commit, "licence": "GPL-3.0",
                         "files": ["addon/Polestar_Guides/Guides.lua"],
                         "note": "profession guides: the route, trainer recipes and prices, vendor goods"},
            **({"polestar_codex": codex_src} if codex_src else {}),
            **({"polestar_notes": notes_src} if notes_src else {}),
            "client_tables": client_source(build),
        },
        "guides": dict(sorted(by_line.items(), key=lambda kv: int(kv[0]))),
        "trainer": {str(k): v for k, v in sorted(learn.items())},
        "pattern_vendor": {str(k): v for k, v in sorted(patterns.items())},
        "vendor": {str(k): v for k, v in sorted(vendor.items())},
        "trainer_npcs": {str(k): v for k, v in sorted(teachers.items())},
        **tables,
    }
    lost = shrink_guard.shrunk(shrink_guard.committed(a.out), doc, list(GUARDED))
    if lost:
        print(f"{a.out}: tables lost rows, nothing written ({'; '.join(lost)}): tools/shrink_guard.py",
              file=sys.stderr)
        return 1
    # indent 1 (one key per line, like data/dungeons/wings.json): git merges disjoint changes, where the
    # one-line file conflicted on every PR that touched it (2026-11-25).
    a.out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{a.out}: {len(doc['guides'])} guides, {len(doc['recipes'])} recipes, {len(doc['patterns'])} patterns, "
          f"build {build}")
    bad = check(a.out)
    for b in bad:
        print(b, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
