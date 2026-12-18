"""Talent builds from the game's own rules: step 1, the legal space and the
effects table. No scoring, no builds copied from a guide.

`legal_space(cls, level, ranks)` says what a character can spend now: the
class points its level has earned, what is spent in each tree, and for every
talent whether it can be taken and, if not, why (a row gate, an arrow's
prerequisite, its max rank, no points left). `effects(cls)` says what every
rank of every talent does, as the numbers in the client's own spell text
(SpellEffect, the rank curves, the 1.60.1.71139 hotfixes), each classified
and the text kept; whatever the tables cannot resolve is `unparsed`, never
guessed.

Where each rule comes from (data/class-reference.json "talent_rules", made
by tools/class_reference/export.py from the client's tables on wago.tools):

- class points: one per level from 10 to 60, 51 in all (TraitCurrencySource
  of currency 3820, TraitCurrency.SourcedMax): read from the client.
  The Legacy talent "Talented" adds up to 5 more (`extra_points`, which
  the caller knows from the account; the client lists it, nothing here
  reads whether the account has it).
- row gate: a talent opens once N points are spent, N from its TraitNodeGroup
  condition (TraitCond.SpentAmountRequired): read from the client (5 a row,
  as `gate` on each talent).
- what counts as spent for a gate (the points in that talent's own tree)
  is assumed: the tables name no scope.
- a prerequisite arrow (TraitEdge) needs its source talent maxed: assumed
  from Classic, as the guide checks have always done; the tables name an
  arrow and no rule.
"""

from __future__ import annotations

import re
from collections import Counter

from . import classguide, talent_hotfixes, talents

# What the rules' sources are, shown beside each rule so a caller can tell a
# client-read rule from an assumed one.
CLIENT, ASSUMED = "client", "assumed"
KINDS = ("damage_pct", "regen", "mana_cost", "cast_time", "hit_crit", "survival", "other")


def _rules() -> dict:
    return classguide.reference().get("talent_rules") or {}


def points_at(level: int, extra_points: int = 0) -> int:
    """The class points earned by `level`: one for each level the client's
    TraitCurrencySource lists, 10 to 60 on 1.60.1 (so 32 at level 41)."""
    pts = _rules().get("points") or {"first_level": 10, "last_level": 60, "per_level": 1}
    n = max(0, min(int(level), pts["last_level"]) - pts["first_level"] + 1) * pts.get("per_level", 1)
    return n + max(0, int(extra_points))


def _tree(cls: str) -> dict[str, dict]:
    return ((classguide.reference().get("classes") or {}).get(cls) or {}).get("talents") or {}


def _replay(tal: dict, want: dict[str, int]) -> dict[str, int]:
    """Spend `want` in any legal order: a point goes in when its tree has the
    gate's points and its arrow's source is maxed. Spending only ever opens
    more, so one greedy pass finds an order when there is one. Returns the
    ranks it could place."""
    got: Counter = Counter()
    spent: Counter = Counter()
    moved = True
    while moved:
        moved = False
        for name in sorted(want):
            t = tal.get(name)
            if not t:
                continue
            while got[name] < min(want[name], t["max"]):
                need = t.get("needs")
                if spent[t["tree"]] < t.get("gate", 0) or (need and got[need] < tal[need]["max"]):
                    break
                got[name] += 1
                spent[t["tree"]] += 1
                moved = True
    return dict(got)


def why_not(tal: dict, name: str, ranks: dict[str, int], spent: dict[str, int], available: int) -> list[dict]:
    """Why `name` cannot take another rank now: [] when it can. Each reason
    has a `code` (max_rank, row_gate, prerequisite, no_points), the numbers
    and a `text`."""
    t = tal[name]
    out = []
    if ranks.get(name, 0) >= t["max"]:
        out.append({"code": "max_rank", "max": t["max"], "text": f"already at its {t['max']} "
                    f"rank{'s' if t['max'] != 1 else ''}"})
    gate, have = t.get("gate", 0), spent.get(t["tree"], 0)
    if have < gate:
        out.append({"code": "row_gate", "need": gate, "have": have, "tree": t["tree"],
                    "text": f"needs {gate} points in {t['tree']}, has {have}"})
    need = t.get("needs")
    if need and ranks.get(need, 0) < tal[need]["max"]:
        out.append({"code": "prerequisite", "talent": need, "have": ranks.get(need, 0), "need": tal[need]["max"],
                    "text": f"needs {need} maxed first ({ranks.get(need, 0)}/{tal[need]['max']})"})
    if available <= 0:
        out.append({"code": "no_points", "text": "no class points left at this level"})
    return out


def legal_space(cls: str, level: int, ranks: dict[str, int] | None = None, extra_points: int = 0) -> dict:
    """What the class's trees allow at `level` with `ranks` ({talent name:
    rank}) spent: the points earned, spent and left, the points in each
    tree, whether the ranks are a legal build at this level (`valid`, with
    `problems`), and per talent whether it can be taken now and why not.
    The rules say, per rule, whether the client or an assumption gives it."""
    c = classguide.token(cls)
    if not c:
        raise ValueError(f"unknown class {cls!r}")
    tal = _tree(c)
    ranks = {k: int(v) for k, v in (ranks or {}).items() if v}
    earned = points_at(level, extra_points)
    spent_total = sum(ranks.values())
    spent: Counter = Counter()
    problems = []
    for name, r in ranks.items():
        if name not in tal:
            problems.append(f"{name} is not a {c.title()} talent on Forever's trees")
            continue
        spent[tal[name]["tree"]] += r
        if r > tal[name]["max"]:
            problems.append(f"{name} has {r} ranks, its max is {tal[name]['max']}")
    if spent_total > earned:
        problems.append(f"{spent_total} points spent, level {level} has earned {earned}")
    placed = _replay(tal, {k: v for k, v in ranks.items() if k in tal})
    for name in sorted(ranks):
        if name in tal and placed.get(name, 0) < min(ranks[name], tal[name]["max"]):
            t = tal[name]
            problems.append(f"{name} {ranks[name]}/{t['max']} cannot be reached: "
                            + "; ".join(x["text"] for x in why_not(tal, name, placed, _by_tree(tal, placed), 1)
                                        if x["code"] != "max_rank"))
    available = earned - spent_total
    here = dict(spent)
    out = {}
    for name, t in sorted(tal.items()):
        reasons = why_not(tal, name, ranks, here, available)
        out[name] = {"tree": t["tree"], "row": t["row"], "col": t["col"], "rank": ranks.get(name, 0),
                     "max": t["max"], "gate": t.get("gate", 0), "needs": t.get("needs"),
                     "can_take": not reasons, "why_not": reasons}
    rules = _rules()
    return {"class": c, "level": int(level),
            "points": {"earned": earned, "spent": spent_total, "available": available},
            "by_tree": {k: here.get(k, 0) for k in sorted({t["tree"] for t in tal.values()})},
            "valid": not problems, "problems": problems, "talents": out,
            "rules": {"points": {"status": CLIENT, **(rules.get("points") or {})},
                      "gate": {"status": CLIENT, "scope": (rules.get("gate") or {}).get("scope", "tree"),
                               "scope_status": ASSUMED},
                      "prerequisite": {"status": ASSUMED, "rule": "the arrow's source talent is maxed first"},
                      "build": rules.get("build")}}


def _by_tree(tal: dict, ranks: dict[str, int]) -> dict[str, int]:
    out: Counter = Counter()
    for name, r in ranks.items():
        if name in tal:
            out[tal[name]["tree"]] += r
    return dict(out)


# ------------------------------------------------------------------ effects

_NUM = re.compile(r"(?<![\w.$])(\d+(?:\.\d+)?)\s*(%|sec(?:onds?)?\b|min\b|yards?\b|yds?\b)?")
_SENT = re.compile(r"(?<=[.!?])\s+")
_CLASSIFY = (
    ("mana_cost", re.compile(r"mana cost|less mana|costs? .*?mana|reduces? the mana|mana usage", re.I)),
    ("cast_time", re.compile(r"cast(?:ing)? time|\bcasts?\b.*?\b(?:faster|slower)\b", re.I)),
    ("survival", re.compile(r"critically hit|damage taken|taken by|armor|resist|dodge|parry|block\b|avoid|"
                            r"reduces? (?:all )?damage|chance to be |health|stamina", re.I)),
    ("hit_crit", re.compile(r"critical strike|\bcrit|chance to hit|hit chance|chance to miss|spell hit", re.I)),
    ("regen", re.compile(r"regenerat|restor|per \d+ sec|every \d+ sec|mana per|mana every|spirit|"
                         r"while casting", re.I)),
    ("damage_pct", re.compile(r"damage|healing", re.I)),
)


def _unit(word: str) -> str:
    w = (word or "").lower()
    return "%" if w == "%" else "sec" if w.startswith("sec") else "min" if w == "min" else "yd" if w[:1] == "y" else ""


def classify(sentence: str, unit: str) -> str:
    """The kind of a number from the words around it. The numbers are the
    client's, exact; this label is a keyword reading of its sentence, so a
    sentence about two things gives them both its first match."""
    for kind, rx in _CLASSIFY:
        if rx.search(sentence):
            if kind == "damage_pct":
                return "damage_pct" if unit == "%" and re.search(r"damage", sentence, re.I) else "other"
            return kind
    return "other"


def numbers_in(text: str) -> list[dict]:
    """Every number in a rendered description with its unit, kind and the
    sentence it sits in."""
    out = []
    for sent in _SENT.split(text or ""):
        for m in _NUM.finditer(sent):
            unit = _unit(m.group(2))
            out.append({"value": float(m.group(1)), "unit": unit, "kind": classify(sent, unit),
                        "sentence": sent.strip()})
    return out


def _entry(rank: int, raw: str, text: str, unresolved: list[str], source: str) -> dict:
    refs = sorted(set(re.findall(r"\$(?:[/*]\d+;)?(\d+)[a-zA-Z]", raw or "")))
    status = "no_text" if not (raw or "").strip() else "unparsed" if unresolved else "parsed"
    return {"rank": rank, "source": source, "status": status, "raw": raw or "", "text": text,
            "unparsed": unresolved, "other_spells": refs,
            "numbers": numbers_in(text) if status != "no_text" else []}


def effects(cls: str, cat: dict | None = None) -> dict:
    """What each rank of each talent of `cls` does: {"talents": {name:
    {tree, max, row, gate, ranks: [{rank, text, raw, status, numbers,
    unparsed}]}}}. `cat` is the client's talent catalog (default: the live
    one, wow_forever_coach.talents.shared()). status is "parsed" (every $ variable
    resolved from the client's tables or the hotfixes), "unparsed" (some
    could not be: `unparsed` lists them and `text` is what is left, never a
    guess) or "no_text". A hotfixed rank (1.60.1.71139) reads the hotfix
    number, source "hotfix"."""
    c = classguide.token(cls)
    if not c:
        raise ValueError(f"unknown class {cls!r}")
    cat = cat if cat is not None else talents.shared().get()
    out: dict = {"class": c, "talents": {}, "why": None}
    if not cat:
        out["why"] = "the client's talent tables are not loaded"
        return out
    spells = cat.get("spells") or {}
    for tr in cat.get("trees") or []:
        if tr.get("kind") != "class" or tr.get("class") != c:
            continue
        for sec in tr["sections"]:
            for nd in sec["nodes"]:
                fix = talent_hotfixes.BALANCE.get(nd.get("hotfix"))
                base = spells.get(nd["spells"][0]) or {}
                name = (fix.name if fix else None) or base.get("name")
                if not name:
                    continue
                ranks = []
                for r in range(1, nd["max"] + 1):
                    if fix:
                        ranks.append(_entry(r, fix.text, fix.description(r), [], "hotfix"))
                        continue
                    sp, values = talents.rank_view(cat, nd, r)
                    miss: list[str] = []
                    text = talents.describe(sp.get("desc") or "", values, spell=sp, spells=spells, unresolved=miss)
                    ranks.append(_entry(r, sp.get("desc") or "", text, miss, "client"))
                out["talents"][name] = {"tree": sec["name"], "max": nd["max"], "row": nd["row"],
                                        "gate": nd.get("gate", 0), "ranks": ranks}
    return out


def coverage(table: dict) -> dict:
    """How much of an effects() table is parsed: counts of rank entries by
    status, `pct_parsed` of those with a text, `numeric` those with a
    number."""
    es = [r for t in table["talents"].values() for r in t["ranks"]]
    n = Counter(r["status"] for r in es)
    texted = n["parsed"] + n["unparsed"]
    return {"entries": len(es), "parsed": n["parsed"], "unparsed": n["unparsed"], "no_text": n["no_text"],
            "numeric": sum(1 for r in es if r["numbers"] and r["status"] == "parsed"),
            "pct_parsed": round(100 * n["parsed"] / texted, 1) if texted else 0.0}
