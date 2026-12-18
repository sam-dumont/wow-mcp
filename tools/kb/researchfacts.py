"""The weekly passes' statements into the research lanes' fact rows and notes (wow_forever_coach.kbrows).

A pass (meta.py, refresh.py) still proposes statements: text in its own words, a source with the
page's quote, and now an optional `facts` part: the values the statement states, each with its
subject as the model names it ({type, name, id}), an attribute of the vocabulary, old/new value,
unit, levels, modes and the page's own words for it (`quote`). Code keeps a proposed fact on the
statement only when its quote is the page's own words (refresh.quoted_in) of 15 words at most
(attach); everything else about it is checked when the lifecycle folds it (promote).

lifecycle.py folds each statement into its lane (promote), deterministically, no model:

- a group: what the guides read the statement by (kbstatements.GROUP_KEYS: class, spec, topic, aspect,
  levels, title, slot...), under its id;
- a note: its text, on the subject its class and spec give (else the lane's game system), the
  lane's aspect, its provenance and its quote;
- a fact row per proposed fact whose subject resolves against the client tables (kbrows.resolve)
  and whose attribute and unit are in the vocabulary (kbrows.fact_problems). One that doesn't
  stays a note with its quote and source (`from_fact` says why): never dropped.

One open row per (subject, attribute, applies_to) (kbrows.key_of): the same value twice is one row
(`also_from` names the other statement); another value on an open row's key is refused, listed in
the PR body and kept as a note. A row closes only when the statement `supersedes` the group the
open row came from: every fact of that group gets valid_until (the new statement's day) and moves
to the KB's research-history.json, its notes and group leave. Nothing else closes a row (the
KB-as-facts pilot's inferred closing made 7 of its 10 errors).
"""
from __future__ import annotations

from wow_forever_coach import classmeta, kbrows
from wow_forever_coach.kb import statements as kbstatements

PROMPT = (" When the statement states values (a level, a cost, a cooldown, a drop chance, a reward, where "
          "something is, a number a change sets), fill `facts`: one per value, `subject_type` (one of "
          "class, spell, talent, item, npc, quest, zone, dungeon, raid, battleground, profession, faction, game), "
          "`subject_name` as the page names it (for `game`, one of " + ", ".join(kbrows.GAME) + "), "
          "`attribute` (one of " + ", ".join(kbrows.ATTRIBUTES) + "), `old` and `new` as the page states "
          "them (\"\" when it doesn't), `unit` (one of " + ", ".join(kbrows.UNITS) + ", or \"\"), "
          "`level_min`/`level_max` (0 and 0 for every level), `modes` (\"pve\", \"pvp\" or \"both\"), `effect` (one "
          "short line in your own words) and `quote` (the page's own words that state it, 15 at most). "
          "No value: `facts` [].")
# Types and shapes only: the vocabulary (attribute, unit, modes, the subject's kind) is in PROMPT and checked by
# code after the call (fact_of, kbrows.fact_problems), and a value outside it leaves the fact a note with the
# reason. An enum here grows the grammar the API compiles from every strict schema of the call: the 24
# attributes in this nested array took the official pass's schema past its limit ("The compiled grammar is too
# large", 8 Dec 2026). tests/test_kb_schema_size.py holds every schema the bot sends under its bound.
PROPERTIES = {"facts": {"type": "array", "items": {
    "type": "object",
    "properties": {"subject_type": {"type": "string"}, "subject_name": {"type": "string"},
                   "attribute": {"type": "string"},
                   "old": {"type": "string"}, "new": {"type": "string"}, "unit": {"type": "string"},
                   "level_min": {"type": "integer"}, "level_max": {"type": "integer"},
                   "modes": {"type": "string"},
                   "effect": {"type": "string"}, "quote": {"type": "string"}},
    "required": ["subject_type", "subject_name", "attribute", "old", "new", "unit", "level_min", "level_max",
                 "modes", "effect", "quote"],
    "additionalProperties": False}}}
PROVENANCE = ("source_url", "source_type", "confidence", "scope", "last_verified")


def _qualified(lane: str, sid: str) -> str:
    """A statement id with its lane in front, once: a row's id is it plus the row's number."""
    return sid if sid.startswith(lane + ":") else f"{lane}:{sid}"


def attach(rec: dict, proposal: dict, evidence: str) -> int:
    """Keep on rec["facts"] the proposed facts whose quote is the page's own words, 15 words at most;
    how many were left out."""
    from refresh import quoted_in

    got, out = [f for f in proposal.get("facts") or [] if isinstance(f, dict)], []
    for f in got:
        q = " ".join(str(f.get("quote") or "").split())
        if q and len(q.split()) <= kbrows.QUOTE_WORDS and quoted_in(q, evidence):
            out.append({**f, "quote": q})
    if out:
        rec["facts"] = out
    return len(got) - len(out)


def group_of(s: dict) -> dict:
    return {k: s[k] for k in kbstatements.GROUP_KEYS if k in s and s[k] not in (None, "", [])}


def _who(s: dict) -> tuple[str | None, str | None]:
    """The statement's class and spec: balancechange.statement_class (its class, else the class its topic names:
    "classes:hunter"), so a hotfix line on one class is that class's, not everyone's (sam-dumont/wow-mcp#638)."""
    from balancechange import statement_class

    cls = statement_class(s, spells=False)
    spec = classmeta.spec_name(cls, s.get("spec")) if cls and s.get("spec") else None
    return cls, spec


def _quote(s: dict) -> str | None:
    for src in s.get("sources") or []:
        if isinstance(src, dict) and str(src.get("quote") or "").strip():
            return " ".join(str(src["quote"]).split())
    return None


def _levels(lv) -> list[int] | None:
    return [int(lv[0]), int(lv[1])] if isinstance(lv, list) and len(lv) == 2 \
        and all(isinstance(x, int) for x in lv) and 0 < lv[0] <= lv[1] else None


def note_of(s: dict, lane: str, n: int = 1) -> dict:
    """The statement as a note: its text on its class and spec (else the lane's game system)."""
    cls, spec = _who(s)
    game = kbrows.LANE_GAME.get(lane, "realm_rules")
    subject = f"class:{cls}/{spec}" if spec else f"class:{cls}" if cls else f"game:{game}"
    q = _quote(s)
    return {"id": f"{_qualified(lane, s['id'])}:n{n}", "subject": subject,
            "aspect": kbrows.LANE_ASPECT.get(lane, "meta"),
            "text": s["text"], "applies_to": {"classes": [cls] if cls else [], "specs": [spec] if spec else [],
                                              "levels": _levels(s.get("levels")), "modes": list(kbrows.MODES)},
            **{k: s[k] for k in PROVENANCE if k in s},
            **({"sources": s["sources"]} if s.get("sources") and s["sources"] != [s.get("source_url")] else {}),
            **({"quote": q} if q else {}), "date": s.get("date"), "statement": s["id"]}


def fact_of(s: dict, f: dict, lane: str, n: int) -> dict:
    """A proposed fact as a row: its subject resolved by code (None when it doesn't: the row is refused)."""
    cls, spec = _who(s)
    classes = [cls] if cls else []
    kind, name = str(f.get("subject_type") or ""), str(f.get("subject_name") or "")
    subject = kbrows.resolve(kind, name, "", classes) or f"{kind}:{name}"
    lo, hi = f.get("level_min") or 0, f.get("level_max") or 0
    # "pve", "pvp", "both" or "": a word outside them stays, so kbrows.fact_problems refuses the fact with why.
    said = str(f.get("modes") or "").strip().lower()
    modes = list(kbrows.MODES) if said in ("", "both") else [m.strip() for m in said.replace("/", ",").split(",")]
    unit = str(f.get("unit") or "") or None
    return {"id": f"{_qualified(lane, s['id'])}:{n}", "subject": subject, "attribute": f.get("attribute"),
            "applies_to": {"classes": classes, "specs": [spec] if spec else [],
                           "levels": _levels([lo, hi]), "modes": modes},
            "valid_from": s.get("date"), "valid_until": None, "old": str(f.get("old") or "") or None,
            "new": str(f.get("new") or "") or None, "unit": unit,
            "effect": " ".join(str(f.get("effect") or "").split()),
            "quote": f.get("quote"), "quote_from": "page", **{k: s[k] for k in PROVENANCE if k in s},
            "date": s.get("date"), "statement": s["id"]}


def demoted(row: dict, s: dict, lane: str, n: int, reasons: list[str]) -> dict:
    """A fact that can't stay a fact, kept as a note with its quote and source."""
    val = str(row.get("new") or "")
    text = row["effect"] if not val or val.lower() in row["effect"].lower() else \
        f"{row['effect']} ({row['attribute']}: {val})"
    subject = row["subject"] if kbrows.subject_info(row["subject"]) else note_of(s, lane)["subject"]
    return {"id": f"{_qualified(lane, s['id'])}:d{n}", "subject": subject,
            "aspect": kbrows.LANE_ASPECT.get(lane, "meta"),
            "text": text or s["text"], "applies_to": row["applies_to"], **{k: s[k] for k in PROVENANCE if k in s},
            **({"quote": row["quote"]} if row.get("quote") else {}),
            "from_fact": {"subject": row["subject"], "attribute": row.get("attribute"), "reasons": reasons},
            "date": s.get("date"), "statement": s["id"]}


def close_group(lanes: dict[str, dict], gid: str, day: str, history: dict, closed: list) -> str | None:
    """A statement replaced: its group's facts close (valid_until `day`) into `history`, its notes and group
    leave. The lane it was in, or None when no lane has it."""
    for name, doc in lanes.items():
        if gid not in (doc.get("groups") or {}):
            continue
        keep = []
        for r in doc.get("facts") or []:
            if r.get("statement") == gid:
                history.setdefault("facts", []).insert(0, {**r, "valid_until": max(day, str(r.get("valid_from")))})
                closed.append(r["id"])
            else:
                keep.append(r)
        doc["facts"] = keep
        doc["notes"] = [r for r in doc.get("notes") or [] if r.get("statement") != gid]
        del doc["groups"][gid]
        return name
    return None


def promote(doc: dict, s: dict, lane: str, allow: dict, refused: list) -> list[str]:
    """Fold a statement into a lane's group, note and fact rows; the ids of the fact rows added."""
    doc.setdefault("groups", {})[s["id"]] = group_of(s)
    notes, facts = doc.setdefault("notes", []), doc.setdefault("facts", [])
    notes.append(note_of(s, lane))
    open_ = {kbrows.key_of(r): r for r in facts}
    added, d = [], 0
    for n, f in enumerate(s.get("facts") or [], 1):
        row = fact_of(s, f, lane, n)
        whys = kbrows.fact_problems(row, allow)
        clash = open_.get(kbrows.key_of(row)) if not whys else None
        if clash is not None and str(clash.get("new")).lower() == str(row.get("new")).lower():
            clash["also_from"] = sorted({*clash.get("also_from", []), s["id"]})
            continue
        if clash is not None:
            whys = [f"{row['subject']} {row['attribute']} already has an open row ({clash['id']}) with another "
                    "value that the statement doesn't supersede"]
            refused.append(f"research fact {row['id']}: {whys[0]}; kept as a note, add it by hand with "
                           "`supersedes`")
        if whys:
            d += 1
            notes.append(demoted(row, s, lane, d, whys))
            continue
        facts.append(row)
        open_[kbrows.key_of(row)] = row
        added.append(row["id"])
    return added

