"""Balance changes from the weekly passes, into the KB's balance.json (wow_forever_coach.balance).

The meta pass (meta.py) and the refresh pass (refresh.py) read new patch notes and staff posts; on
a statement about an official balance change the model fills `balance`: the mechanic, the modes
(pve, pvp), the levels, the old and new value as the notes state them, the day it took effect and
a one-line effect. Code keeps it only when (attach):

- the statement is official and high confidence (the source is Blizzard's own notes);
- the mechanic is one of wow_forever_coach.balance.MECHANICS and the modes are pve and/or pvp;
- the day is a real day, no later than the day the source was read, or a later day the source
  names (an announced change: "live on Monday, December 7"; wow_forever_coach.balance shows a record only
  from its day on, so it turns on by itself);
- every number in `old` and `new` is in the source text the model read (no number of its own);
- the effect is short and doesn't copy the source (wow_forever_coach.analysis.verbatim).

lifecycle.py folds it into the KB's balance.json (promote) as a dated fact row (wow_forever_coach.balance): its
subject resolved by code from the change's own fields (balance.resolve: the talent or spell its effect names,
else its spec or class, else a dungeon or a system), its attribute from the mechanic and whether the notes give
a value, valid_from the day it took effect, its quote the statement's (the page's own words the pass already
checked). A row is closed only by a newer one: when the statement `supersedes` the statement an open row was
written from, that row gets valid_until and moves to the KB's balance-history.json; nothing else closes one (the
KB-as-facts pilot's inferred closing made 7 of its 10 errors). A new row on the subject, attribute and
applies_to of an open one, naming none, is refused and listed: one open row per key. One row per change, its classes and
spec the statement's (or, for a statement with no class, the class its topic names: "Hunter: Volley";
a record with no class applies to every class, so a hunter change without one sat in every class's
brief), its levels the model's or, for a statement about one dungeon, that dungeon's (a level-46
character's brief doesn't need Blackmaw Hold's boss), its source the statement's. The KB gates
(gates.py) check the file like the lanes: schema, licence, instruction-shaped text. The same change
read twice (a hotfix post and the announcement it confirms, or a record written by hand before the
pass read its page) is one record (same_change): same day, the same classes and spec (or one of them for the whole
class), and either every number of its old and new among the other's (a hand record often holds
three notes in one line: "x1.75 Maul, x3.33 Lacerate, x3 Primal Bite"), or, with no number, a spell
name both effects carry. The mechanic and the wording are the model's choice and don't count
(7 Dec 2026: 29 of the 32 records a pass added repeated hand records in other words, and the rules
in force no longer fit an analysis brief).
"""
from __future__ import annotations

import re
from datetime import date, datetime

from wow_forever_coach import balance
from wow_forever_coach.analysis import verbatim

MAX_EFFECT = 240
NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")
# Comparing two records: a multiplier's number counts too ("x1.75").
VALUE = re.compile(r"(?<![\d.])\d+(?:\.\d+)?")
NAME = re.compile(r"[A-Z][\w'’-]*")
PROMPT = (" For a statement about an official balance change (a number or behaviour of a class, spell, talent, "
          "pet, item stat, consumable, enemy, Honor, reputation or lockout that changes how strong or how fast "
          "players are), fill `balance`: `mechanic` (one of " + ", ".join(balance.MECHANICS) + "), `modes` "
          "(pve, pvp or both: pvp alone when the notes put it under Player versus Player or it only matters "
          "there), `level_min`/`level_max` (0 and 0 for every level), `old` and `new` as the notes state them "
          "(\"\" when they don't), `effective` (YYYY-MM-DD, the day it took effect) and `effect` (one short line "
          "in your own words), `class` (the one class whose spells, talents, poisons, pets or class mechanic "
          "it changes, as the game names the class, even when the page doesn't say it: Instant Poison is a "
          "Rogue's, Holy Shock a Paladin's; \"\" when it reaches players of every class: an item or enchant "
          "anyone uses, a race, enemies, consumables, a zone). For a bug fix with no balance effect, a quest, "
          "loot or text fix, and anything unofficial: `mechanic` \"\" and the rest empty.")
PROPERTIES = {"balance": {
    "type": "object",
    "properties": {"mechanic": {"type": "string", "enum": ["", *balance.MECHANICS]},
                   "modes": {"type": "array", "items": {"type": "string", "enum": list(balance.MODES)}},
                   "level_min": {"type": "integer"}, "level_max": {"type": "integer"},
                   "old": {"type": "string"}, "new": {"type": "string"}, "effective": {"type": "string"},
                   "effect": {"type": "string"}, "class": {"type": "string"}},
    "required": ["mechanic", "modes", "level_min", "level_max", "old", "new", "effective", "effect", "class"],
    "additionalProperties": False}}


MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december")


def date_in_text(day: str, text: str) -> bool:
    """Whether the text itself names that day: 2026-12-09, "9 Dec", "Dec. 9th",
    "December 9", "9 décembre" is not read (English sources). A numeric
    12/9 is ambiguous and never counts."""
    try:
        d = datetime.fromisoformat(day).date()
    except ValueError:
        return False
    t = " ".join(str(text or "").lower().split())
    if d.isoformat() in t:
        return True
    mon = MONTHS[d.month - 1]
    m = rf"(?:{mon}|{mon[:3]}\.?)"
    n = rf"0?{d.day}(?:st|nd|rd|th)?"
    return bool(re.search(rf"\b{n}\s+(?:of\s+)?{m}\b|\b{m}\s+{n}\b", t))


def _numbers(text: str) -> set[float]:
    return {float(n) for n in NUMBER.findall(text or "")}


def attach(rec: dict, proposal: dict, evidence: str) -> str:
    """Set rec["balance"] from the model's proposal when every gate passes;
    the reason it didn't ("" when it did, or when nothing was proposed)."""
    b = proposal.get("balance") if isinstance(proposal.get("balance"), dict) else {}
    if not b.get("mechanic"):
        return ""
    if b["mechanic"] not in balance.MECHANICS:
        return f"balance: mechanic {b['mechanic']!r} is not one of the list"
    if rec.get("source_type") != "official" or rec.get("confidence") != "high":
        return "balance: only an official, high-confidence change becomes a rule in force"
    modes = [m for m in b.get("modes") or [] if m in balance.MODES]
    if not modes:
        return "balance: no mode"
    try:
        effective = date.fromisoformat(str(b.get("effective") or ""))
        read = date.fromisoformat(rec["last_verified"])
        if effective > read and not date_in_text(effective.isoformat(), evidence):
            return "balance: takes effect after the source was read, on a day the source doesn't name"
    except (ValueError, TypeError, KeyError):
        return "balance: no day it took effect"
    old, new = " ".join(str(b.get("old") or "").split())[:120], " ".join(str(b.get("new") or "").split())[:120]
    stated = _numbers(evidence)
    if not (_numbers(old) | _numbers(new)) <= stated:
        return "balance: a number in old or new is not in the source"
    effect = " ".join(str(b.get("effect") or "").split())
    if not effect or len(effect) > MAX_EFFECT:
        return "balance: no effect line, or one too long"
    if verbatim.copied(effect, evidence):
        return "balance: the effect copies its source"
    lo, hi = b.get("level_min") or 0, b.get("level_max") or 0
    levels = [lo, hi] if isinstance(lo, int) and isinstance(hi, int) and 0 < lo <= hi <= 60 else None
    cls = balance.who(str(b.get("class") or "").strip() or None)["class"]  # a class the game has, or none
    rec["balance"] = {"mechanic": b["mechanic"], "modes": modes, "levels": levels, "old": old or None,
                      "new": new or None, "effective": effective.isoformat(), "effect": effect,
                      **({"class": cls} if cls else {})}
    return ""


def _topic_class(topic) -> str | None:
    """The class a statement's topic names in any of its parts ("Hunter: Volley", "hunter", and the lane-prefixed
    "classes:hunter" the refresh pass writes), or None."""
    from wow_forever_coach import classguide

    # A part, or its first word: "Rogue poisons" is the rogue's (11 Dec 2026: Instant Poison's +20% went into
    # every class's rules in force under that topic).
    return next((t for p in str(topic or "").split(":") if p.strip()
                 and (t := classguide.token(p.strip()) or classguide.token(p.split()[0]))), None)


def _subject_class(s: dict) -> str | None:
    """The one class whose talents or trainer spells the statement's proposed facts are about: each fact's
    subject as the model names it (`subject_type` spell or talent), resolved by code against the class reference
    (exported from the client's SkillLineAbility); None when they name none, or spells of two classes. A class
    spell the text only mentions (a racial "on targets under Frost Nova", a boss's Purge) doesn't count."""
    from wow_forever_coach import kbrows

    found = {info["class"] for f in s.get("facts") or [] if isinstance(f, dict)
             and (kind := str(f.get("subject_type") or "")) in ("spell", "talent")
             and (sub := kbrows.resolve(kind, str(f.get("subject_name") or "")))
             and (info := balance.subject_info(sub)) and info.get("class")}
    return found.pop() if len(found) == 1 else None


def statement_class(s: dict, spells: bool = True) -> str | None:
    """The class a statement is for, by code: its `class`, else the class a part of its topic names, else (with
    `spells`: a balance change, not about one dungeon, whose bosses cast class spells) the class of the spells its
    facts are about, else the class the model named for the balance change (`balance.class`, a class the game
    has: "Revelation now lets Holy Shock crit" names no class and no spell fact, 11 Dec 2026). None: everyone's.
    Before this, a hotfix line under the topic "classes:hunter" (Arcane Shot's
    damage) went into every class's rules in force (sam-dumont/wow-mcp#638). A research lane's guide text passes
    spells=False: a
    boss's Drain Life is not a warlock's."""
    return (balance.who(s.get("class"))["class"] if s.get("class") else None) or _topic_class(s.get("topic")) \
        or (_subject_class(s) if spells and not _dungeon_levels(s) else None) \
        or (s.get("balance") or {}).get("class")


def _letters(name: str) -> str:
    return re.sub(r"[^a-z]", "", str(name or "").lower())


def _dungeon_levels(s: dict) -> list[int] | None:
    """The level range of the one dungeon a statement is about, from the panel's list of dungeons: the
    one its topic names ("dungeon:blackmaw-hold", "Dungeon: Excavation Site: Wetlands", "Blackmaw Hold:
    Elder Bloodmane"), else the one its text names (the longest name: a wing over its dungeon); None
    when it names none. A change to one dungeon's enemies is for the characters of its levels, not in
    every brief."""
    from wow_forever_coach.plan import dungeonview

    areas = [a for a in dungeonview.known_areas().values() if len(a.get("levels") or []) == 2 and a.get("name")]
    topic = str(s.get("topic") or "")
    parts = [p for p in topic.split(":") if p.strip().lower() not in ("dungeon", "dungeons")]
    pieces = {_letters(":".join(parts[i:j])) for i in range(len(parts)) for j in range(i + 1, len(parts) + 1)}
    hits = [a for a in areas if _letters(a["name"]) in pieces]
    if not hits:
        text = f"{topic} {s.get('text') or ''}".lower()
        hits = [a for a in areas if re.search(rf"\b{re.escape(a['name'].lower())}\b", text)]
    if not hits:
        return None
    lv = max(hits, key=lambda a: len(a["name"]))["levels"]
    return [int(lv[0]), int(lv[1])]


def _quote(s: dict) -> str | None:
    """The statement's quote: the page's own words the pass checked against the page (refresh.quoted_in)."""
    for src in s.get("sources") or []:
        if isinstance(src, dict) and str(src.get("quote") or "").strip():
            return " ".join(str(src["quote"]).split())
    return None


def record(s: dict) -> dict | None:
    """A statement carrying `balance` as a balance.json fact row."""
    b = s.get("balance")
    if not isinstance(b, dict):
        return None
    cls = statement_class(s)
    spec = balance.who(cls, s.get("spec"))["spec"] if cls else None
    key = re.sub(r"[^a-z0-9]+", "-", str(s.get("id") or "").lower()).strip("-")
    classes, specs = [cls] if cls else [], [spec] if spec else []
    subject, also = balance.resolve(classes, specs, b["effect"], b["mechanic"])
    return {"id": f"balance:{b['effective']}:{key}", "subject": subject, **({"also": also} if also else {}),
            "attribute": balance.attribute_of(b["mechanic"], b.get("old"), b.get("new")),
            "applies_to": {"classes": classes, "specs": specs,
                           "levels": b.get("levels") or (None if cls else _dungeon_levels(s)), "modes": b["modes"]},
            "valid_from": b["effective"], "valid_until": None, "mechanic": b["mechanic"], "old": b.get("old"),
            "new": b.get("new"), **({"unit": u} if (u := balance.unit_of(b.get("new"))) else {}),
            "effect": b["effect"], "quote": _quote(s), "statement": s.get("id"),
            **{k: s[k] for k in ("source_url", "source_type", "confidence", "scope", "last_verified") if k in s}}


def _values(r: dict) -> set[float]:
    return {float(n) for n in VALUE.findall(f"{r.get('old') or ''} {r.get('new') or ''}")}


def _names(text: str) -> set[str]:
    """The names of two or more capitalised words in a text ("Strider Kick", "Aimed Shot")."""
    words = [(m.group(), m.start(), m.end()) for m in NAME.finditer(text or "")]
    out, run = set(), []
    for w in words:
        if run and text[run[-1][2]:w[1]] != " ":
            run = []
        run.append(w)
        out |= {" ".join(x[0] for x in run[i:]) for i in range(len(run) - 1)}
    return out


def same_change(a: dict, b: dict) -> bool:
    """Whether record `b` (new) is a change record `a` already says: same day,
    same classes (none: every class) and spec (or either for the whole class),
    and every number of b's old and new among a's, or with no number a spell
    name both effects carry. The mechanic, the source and the words don't
    count: the model picks them, and the hand record often groups notes."""
    if a.get("date") != b.get("date"):
        return False
    if sorted(a.get("classes") or []) != sorted(b.get("classes") or []):
        return False
    if a.get("specs") and b.get("specs") and sorted(a["specs"]) != sorted(b["specs"]):
        return False
    if (nb := _values(b)):
        return nb <= _values(a)
    return bool(_names(a.get("effect") or "") & _names(b.get("effect") or ""))


def promote(doc: dict, s: dict, history: dict | None = None, closed: list | None = None,
            refused: list | None = None) -> bool:
    """Fold a statement's balance change into the KB's balance.json's open
    rows, newest first; the same change twice (same_change) is one row. When
    the statement `supersedes` the statement an open row came from, that row
    closes (valid_until: the new row's valid_from) and moves to `history`
    (the KB's balance-history.json), its id in `closed`. A row with no quote,
    or on the key of an open row it doesn't supersede, is not added (the
    second listed in `refused`)."""
    r = record(s)
    if r is None or not r.get("quote"):
        return False
    rows = doc.setdefault("records", [])
    if any(same_change(balance.view(x), balance.view(r)) for x in rows):
        return False
    old = s.get("supersedes")
    gone = next((x for x in rows if old and x.get("statement") == old), None) if history is not None else None
    if gone is not None:
        r["supersedes"] = gone["id"]
    clash = next((x for x in rows if x is not gone and balance.key_of(x) == balance.key_of(r)), None)
    if clash is not None:
        if refused is not None:
            refused.append(f"balance {r['id']}: {r['subject']} {r['attribute']} already has an open row "
                           f"({clash['id']}) the change doesn't supersede; add it by hand with `supersedes`")
        return False
    if gone is not None:
        rows.remove(gone)
        hist = history.setdefault("records", [])
        hist.insert(0, {**gone, "valid_until": r["valid_from"]})
        if closed is not None:
            closed.append(gone["id"])
    rows.append(r)
    rows.sort(key=lambda x: (str(x.get("valid_from")), str(x.get("id"))), reverse=True)
    return True
