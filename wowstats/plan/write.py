"""A plan's write-up, checked here.

No model runs on the server (owner, 2026-11-18). plan_session hands the
client the estimator's facts (name -> formatted value), the blocks and the
options priced beside the route; the client's model chooses, writes, and
check_plan runs `check()`: every number in the text must be in a fact's
value or a priced option's, or declared as another tool's (`other`). A
date, the plan's year and what sits inside a link are no number of the
plan and are not checked. `fallback()` is the estimator's own text, which
the full view shows; no brief scripts the client's (two versions of one
brief gave the same sentences, analyst A/B 2026-11-29).
"""

from __future__ import annotations

import re

NUM = re.compile(r"\d+(?:[.,:]\d+)*")


def check(text: str, facts: dict, constraints: dict | None = None, hours: float | None = None,
          other: list[dict] | None = None, year: int | None = None) -> dict:
    """A write-up (anyone's) against a plan: the numbers in it that no fact
    holds, and the player's own constraints from the session request
    (estimate.parse_constraints: the activities they ruled out, and the
    time budget, `hours`). Matching numbers alone passed "spend the entire
    session in a dungeon" after "no dungeons" (review, 2026-11-19).

    `other`: the numbers the writer says another tool gave, [{value,
    tool}]: accepted on that word and returned as `declared`, since no
    answer of another tool is kept here to check them against. `year`: the
    year the plan was made in; it and its neighbours read as years."""
    declared = [{"value": str(o.get("value") or "").strip(), "tool": str(o.get("tool") or "").strip()}
                for o in other or [] if isinstance(o, dict)]
    declared = [o for o in declared if o["value"] and o["tool"]]
    held = {**facts, **{f"other.{i}": o["value"] for i, o in enumerate(declared)}}
    errs = rendered_ok(claims(text, year), held)
    cons = constraint_checks(text, facts, constraints or {}, hours)
    errs += [c["problem"] for c in cons if not c["ok"]]
    return {"ok": not errs, "problems": errs, "constraints": cons,
            **({"declared": declared, "declared_is": "numbers you said another tool gave: accepted on your word, "
                                                     "not checked here"} if declared else {})}


# What holds digits and is no number of the plan: a link's target (an item
# id in a Wowhead URL), a date as people and the tools write it, the year.
LINK = re.compile(r"\]\([^)\s]*\)|<?https?://[^\s)>\]]+>?")
_MONTH = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|"
          r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b\.?")
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTH + r"(?:,?\s+\d{4})?(?![\w:])|\b"
                  + _MONTH + r"\s+\d{1,2}(?:st|nd|rd|th)?(?![\w:])(?:,?\s+\d{4}\b)?")


def claims(text: str, year: int | None = None) -> str:
    """The write-up without its links' targets, its dates and the plan's
    year (the one before and after too): what is left is checked."""
    out = DATE.sub(" ", LINK.sub("] ", text or ""))
    if year:
        out = re.sub(rf"(?<![\d.,:])(?:{year - 1}|{year}|{year + 1})(?![\d:]|[.,]\d)", " ", out)
    return out


# Words that turn a sentence naming an activity into one ruling it out.
NEGATION = re.compile(r"\b(no|not|never|none|skip(?:ping|ped)?|without|avoid(?:ing)?|instead of|don'?t|do not|"
                      r"isn'?t|aren'?t|won'?t|left out|leave out|leaving out|as you asked|ruled out)\b", re.I)
DUNGEON_WORDS = re.compile(r"\b(dungeons?|instances?|group(?:ing)? up|clears?|loop(?:ing)? it)\b", re.I)
# Profession work, not a profession's name alone: a guide step or a quest
# can be titled after one ("Camping 101: First Aid").
_PROFS = (r"(?:tailoring|enchanting|cooking|first aid|fishing|alchemy|blacksmithing|leatherworking|engineering|"
          r"herbalism|mining|skinning)")
PROFESSION_WORDS = re.compile(r"\b(professions?|crafting|craft\s+\w+|" + _PROFS + r"\s+(?:trainer|skill(?:-ups?)?)|"
                              r"(?:level|train|skill(?:\s+up)?|work on|push|grind)\s+(?:up\s+)?(?:your\s+|my\s+)?"
                              + _PROFS + r")\b", re.I)
# A duration as the plans and people write it: 2h 47m (the page's, wowstats.durations), 45m,
# 2h00, +1h51, 3 hours, 4h, 1.5 hrs, 45 min.
DUR = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(h(?:ours?|rs?)?\b|h(?=\d)|min(?:ute)?s?\b|m\b)"
                 r"(?:(\d{1,2})(?!\d)|\s+(\d{1,2})m\b)?", re.I)
SLACK_S = 60  # the plan's own rounding


def sentences(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"[.!?;\n]+", text or "") if x.strip()]


def durations(s: str) -> list[tuple[str, int]]:
    out = []
    for m in DUR.finditer(s or ""):
        v = float(m.group(1).replace(",", "."))
        mins = int(m.group(3) or m.group(4) or 0)
        secs = v * 3600 + mins * 60 if m.group(2).lower().startswith("h") else v * 60
        out.append((m.group(0).strip(), round(secs)))
    return out


def _activity(name: str, asked: str, words: re.Pattern, names: set[str], text: str) -> dict:
    bad = [x for x in sentences(text)
           if (words.search(x) or any(n.lower() in x.lower() for n in names)) and not NEGATION.search(x)]
    out = {"constraint": name, "ok": not bad, "breaks": bad[:3]}
    if bad:
        out["problem"] = f'constraint "{name}" (you asked: "{asked}") broken by: "{bad[0][:120]}"'
    return out


def constraint_checks(text: str, facts: dict, cons: dict, hours: float | None) -> list[dict]:
    asked = str(cons.get("text") or "").strip()
    out = []
    if cons.get("no_dungeons"):
        names = {str(v) for k, v in facts.items() if re.fullmatch(r"d\d+\.name|branch\.dungeon", k) and v}
        out.append(_activity("no dungeons", asked, DUNGEON_WORDS, names, text))
    if cons.get("no_professions"):
        out.append(_activity("no professions", asked, PROFESSION_WORDS, set(), text))
    if hours:
        budget = float(hours) * 3600
        # A fact's own duration may be longer (the mount's ETA, a dungeon's
        # whole trip): it names something else, not the session.
        known = {s for v in facts.values() for _, s in durations(str(v))}
        over = [span for span, secs in durations(text) if secs > budget + SLACK_S and secs not in known]
        label = f"time budget {facts.get('hours') or f'{hours:g}h'}"
        c = {"constraint": label, "ok": not over, "breaks": over[:3]}
        if over:
            c["problem"] = (f'{label} ({f"you asked: {asked!r}" if cons.get("hours") else "the plan"}): '
                            f'"{over[0]}" is longer than the session')
        out.append(c)
    return out


def derived_check(asked: list, facts: dict) -> list[dict]:
    """A write-up's own derived numbers, [{value, formula}]: each formula
    recomputed (wowstats.options.formula) and each of its numbers held by the
    plan (or by a derived number before it); ok when both hold."""
    from wowstats.options import formula

    allowed: set[str] = set()
    for v in facts.values():
        allowed |= numbers(str(v))
    out = []
    for d in asked[:40]:
        if not isinstance(d, dict):
            continue
        value, f = str(d.get("value") or "").strip(), str(d.get("formula") or "").strip()
        row = {"value": value, "formula": f, "ok": False}
        stray = sorted(numbers(f) - allowed)
        try:
            got = formula.evaluate(f)
        except ValueError as e:
            out.append({**row, "why": str(e)})
            continue
        row["got"] = round(got, 4)
        if stray:
            row["why"] = "numbers in the formula that the plan doesn't hold: " + ", ".join(stray[:5])
        elif not formula.close(value, got):
            row["why"] = f"the formula gives {round(got, 4)}"
        else:
            row["ok"] = True
            allowed |= numbers(value)
        out.append(row)
    return out


def numbers(s: str) -> set[str]:
    return {n.replace(",", "") for n in NUM.findall(s or "")}


def rendered_ok(text: str, facts: dict) -> list[str]:
    allowed: set[str] = set()
    for v in facts.values():
        allowed |= numbers(str(v))
    stray = sorted(numbers(text) - allowed)
    return ["numbers not in the facts: " + ", ".join(stray[:10])] if stray else []


def fallback(est: dict) -> str:
    """The estimator's own plan text: every number straight from the facts."""
    f = est["facts"]
    xp = (f" ({f['end.xp']} XP" + (f", {f['end.rested_used']} of it rested" if est['end']['rested_used'] else "")
          + ")") if "end.xp" in f else " (on the route's own clock: none of your levels measured yet)"
    if est.get("mode") == "by_level":
        # No route step known: an estimate by level, said once, with the
        # one thing that makes it the step-by-step plan.
        basis = (f"your last {f['xph.n']} levels, {f['xph']} XP an hour with your breaks" if "xph" in f
                 else "Polestar's own time per level")
        out = [f"## Your next {f['hours']} (estimated)",
               f"Level {f['start.level']} now, about {f['end.level']} at the end{xp}, at the pace of {basis}."]
    else:
        rate = (f" at {f['xph']} XP an hour, your recent rate (your last {f['xph.n']} finished levels)"
                if "xph" in f and "end.xp" in f else "")
        left = (f" {f['unplanned']} of it unplanned: the next step is a town or travel step longer than what is "
                f"left, or the route ends." if est["end"].get("unplanned_s") else "")
        out = [f"## Your next {f['hours']}",
               f"Level {f['start.level']} now, about {f['end.level']} at the end{xp}{rate}. "
               f"{f['play']} of play, {f['stops']} kept for unplanned stops ({f['stops.share']} of your recent "
               f"sessions).{left}"]
    out.append("\n### Blocks")
    for b in est["blocks"]:
        i = b["id"]
        out.append(f"- **{f[i + '.start']} to {f[i + '.end']}** · {f[i + '.title']} → level {f[i + '.level']}")
        for j in range(1, 4):
            if f"{i}.why{j}" in f:
                out.append(f"  - {f[i + '.why' + str(j)]}")
        if b.get("town_stop") and est.get("town_stop"):
            out.append("  - Town stop here: " + "; ".join(f[k] for k in sorted(f) if k.startswith("town.errand")))
    cps = [k for k in f if re.fullmatch(r"cp\d+\.level", k)]
    if cps:
        out.append("\n### Checkpoints")
        out += [f"- Level {f[k]} at about {f[k[:-6] + '.at']}" for k in sorted(cps, key=lambda k: int(k[2:-6]))]
    if est.get("town_stop") and not any(b.get("town_stop") for b in est["blocks"]):
        out.append("\n### Town stop (at the end)")
        out += [f"- {f[k]}" for k in sorted(f) if k.startswith("town.errand")]
    sk = [k for k in sorted(f) if re.match(r"(skip|abandon)\d+$", k)]
    if sk:
        out.append("\n### Look at, maybe skip")
        out += [f"- {f[k]}" for k in sk]
    if "branch.dungeon" in f:
        out.append("\n### If you get a group")
        gear = f", gear {f['branch.gear']} points expected" if f["branch.gear"] not in ("+0", "+0.0") else ""
        xp = (f"{f['branch.xp']} quest XP, kill XP unknown" if est["branch"].get("kills_unknown") else
              f"about {f['branch.xp']} XP ({f['branch.xph']} XP/h)")
        out.append(f"- {f['branch.dungeon']}: {f['branch.verdict']}. {f['branch.time']} for the whole trip, "
                   f"{xp}{gear} ({f['branch.from']}).")
        if "branch.vs_guide" in f:
            out.append(f"  - {f['branch.vs_guide']}")
    m = est["mount"]
    cur = m.get("current")
    if cur:
        i = m["tiers"].index(cur) + 1
        if cur.get("quest"):
            line = f"- {f[f'mount{i}.quest']} Paid trainer alternative: {f[f'mount{i}.trainer']}."
        elif est["start"].get("gold_copper") is None:  # no character sheet yet: the gold isn't known
            line = f"- Riding at {f[f'mount{i}.level']}: {f[f'mount{i}.need']} needed (your gold isn't known yet)"
        else:
            line = (f"- Riding at {f[f'mount{i}.level']}: {f[f'mount{i}.need']} needed, {f[f'mount{i}.left']} to go"
                    + (f" at {f['gold.rate']} net" + (f" over {f['gold.rate.window']}" if "gold.rate.window" in f
                                                      else "")
                       if f.get("gold.rate") != "n/a"
                       else ", time unknown until more play is recorded "
                       f"({f.get('gold.rate.why', 'no gold rate measured')})"))
        if f"mount{i}.eta" in f and not cur.get("quest"):
            line += f": about {f[f'mount{i}.eta']} of play" + (f" (level {f[f'mount{i}.eta_level']})"
                                                               if f"mount{i}.eta_level" in f else
                                                               ", past the route's last level at this rate")
        # A purse that fell over the window gives no time at that rate: say why, never "never".
        if f"mount{i}.eta" not in f and "gold.fell" in f and not cur.get("quest"):
            line += f": the purse fell over that window ({f['gold.fell']})"
        # The all-time rate next to the one that projects, when they differ.
        recent = f.get("gold.rate.window", "").startswith("the last")
        if f"mount{i}.eta_all_time" in f and "gold.all_time.net" in f and recent and not cur.get("quest"):
            line += f"; about {f[f'mount{i}.eta_all_time']} at the all-time {f['gold.all_time.net']}"
        # And the window's income rate: the time if nothing more is spent.
        inc = f.get("gold.recent.income" if recent else "gold.all_time.income")
        if f"mount{i}.eta_income" in f and inc and "gold.fell" in f and not cur.get("quest"):
            line += f"; about {f[f'mount{i}.eta_income']} at the {inc} that came in, if nothing more is spent"
        out.append("\n### Mount")
        out.append(line)
        out += [f"- {f[k]}" for k in sorted(f) if k.startswith("goldopt")]
    out.append("\n### Log out")
    out.append(f"- {f['logout.where']}" + (f" ({f['logout.how']})" if "logout.how" in f else "")
               + (f": {f['logout.rested']}" if "logout.rested" in f else ""))
    if f.get("unlock"):
        out.append("\n" + f["unlock"])
    return "\n".join(out)
