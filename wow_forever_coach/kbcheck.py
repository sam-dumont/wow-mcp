"""Every refusal in a knowledge base file, whatever it holds: rules, research lanes and their fact rows, balance
rows, the endgame entries, the weekly digests, role builds. Each record is checked against the schema
(wow_forever_coach.kb.schema.check); the shapes the readers need on top of it come from the readers themselves
(wow_forever_coach.balance, wow_forever_coach.kbrows, wow_forever_coach.classguide), so this module sits above them.
tests/test_kb_schema.py runs it on the shipped files; the refresh job's gates (tools/kb/gates.py) on every change.
"""

from __future__ import annotations

from wow_forever_coach import balance, classguide, kbrows
from wow_forever_coach.kb import schema as kbschema


def check_file(doc: dict, allow: dict, strict_type: bool = True) -> list[str]:
    """Every refusal in a rules or research file, as "<where>: <why>"."""
    out = []
    for name, r in ((doc.get("rules") or {}) if isinstance(doc, dict) else {}).items():
        errs = kbschema.check(r, allow, strict_type) if isinstance(r, dict) else ["not an object"]
        out += [f"rule {name}: {e}" for e in errs]
    ends = doc.get("entries") if isinstance(doc, dict) else None
    for key, r in (ends.items() if isinstance(ends, dict) else []):
        # data/kb/endgame.json, the meta's endgame section (wow_forever_coach.endgame)
        errs = kbschema.check(r, allow) if isinstance(r, dict) else ["not an object"]
        if isinstance(r, dict):
            if r.get("status") not in ("open", "announced", "not-open"):
                errs.append(f"status {r.get('status')!r} is not open, announced or not-open")
            if r.get("opens") is not None and not kbschema.DAY.match(str(r["opens"])):
                errs.append(f"opens {r['opens']!r} is not YYYY-MM-DD")
            if not (r.get("statement") or "").strip():
                errs.append("no statement")
        out += [f"endgame {key}: {e}" for e in errs]
    # data/kb/balance.json, the rules in force as fact rows (wow_forever_coach.balance), and
    # data/kb/balance-history.json, the closed ones: sourced like a statement,
    # with their own fields, and one open row per key.
    if isinstance(doc, dict) and isinstance(doc.get("records"), list):
        for i, r in enumerate(doc["records"]):
            where = f"balance {r.get('id') or i}" if isinstance(r, dict) else f"balance {i}"
            out += [f"{where}: {e}" for e in (balance.problems(r, allow) if isinstance(r, dict)
                                              else ["not an object"])]
        out += balance.file_problems(doc)
    shape = class_guide_shape if isinstance(doc, dict) and doc.get("lane") == "classes" else None
    # A research lane's fact rows, notes and the groups they came from (wow_forever_coach.kbrows), and
    # data/kb/research-history.json, the closed rows.
    if isinstance(doc, dict) and any(k in doc for k in ("facts", "notes", "groups")):
        out += kbrows.file_problems(doc, allow)
        for gid, g in (doc.get("groups") or {}).items() if isinstance(doc.get("groups"), dict) else ():
            if shape and isinstance(g, dict):
                out += [f"group {gid}: {e}" for e in shape(g, "statements")]
            if isinstance(g, dict) and g.get("expires") and not kbschema.DAY.match(str(g["expires"])):
                out.append(f"group {gid}: expires {g['expires']!r} is not YYYY-MM-DD")
    for key in ("statements", "contradictions"):
        for i, r in enumerate(doc.get(key) or []):
            where = f"{key[:-1]} {r.get('id') or i}" if isinstance(r, dict) else f"{key[:-1]} {i}"
            out += [f"{where}: {e}" for e in (kbschema.check(r, allow) if isinstance(r, dict) else ["not an object"])]
            if isinstance(r, dict) and not (r.get("text") or "").strip():
                out.append(f"{where}: no text")
            if shape and isinstance(r, dict):
                out += [f"{where}: {e}" for e in shape(r, key)]
    # The weekly digests (wow_forever_coach.news; `digest` in a pass's own file,
    # `digests` in data/kb/news.json): each line sourced like a statement;
    # an event's day, when it has one, a real day.
    weeks = ([doc.get("digest")] + list(doc.get("digests") or [])) if isinstance(doc, dict) else []
    items = [it for w in weeks if isinstance(w, dict) for it in w.get("items") or []]
    for i, it in enumerate(items):
        where = f"digest {it.get('id') or i}" if isinstance(it, dict) else f"digest {i}"
        if not isinstance(it, dict):
            out.append(f"{where}: not an object")
            continue
        out += [f"{where}: {e}" for e in kbschema.check(it, allow)]
        if not (it.get("text") or "").strip():
            out.append(f"{where}: no text")
        ev = it.get("event") or {}
        if ev and (not ev.get("key") or not ev.get("name")):
            out.append(f"{where}: an event needs a key and a name")
        if ev.get("starts") and not kbschema.DAY.match(str(ev["starts"])):
            out.append(f"{where}: starts {ev['starts']!r} is not YYYY-MM-DD")
    # A sourced role build (class-meta: a tank or healer spec's level-60 talents).
    for i, b in enumerate((doc.get("builds") or []) if isinstance(doc, dict) else []):
        where = f"build {i}"
        out += [f"{where}: {e}" for e in (kbschema.check(b, allow) if isinstance(b, dict) else ["not an object"])]
    for i, q in enumerate(doc.get("open_questions") or []):
        if not isinstance(q, dict) or not (q.get("text") or "").strip():
            out.append(f"open question {i}: no text")
    return out


def class_guide_shape(rec: dict, key: str) -> list[str]:
    """What the class guide (wow_forever_coach.classguide, data/kb/research/classes.json)
    needs of a record: its class; a statement also its topic and level range.
    A model statement that replaced one without them (2026-11-22, sam-dumont/wow-mcp#99) dropped
    the class's 10-19 talent order from the guide."""
    errs = []
    if rec.get("class") not in classguide.CLASSES:
        errs.append(f"class {rec.get('class')!r} is not one of the guide's classes")
    if key == "statements":
        if rec.get("topic") not in classguide.TOPICS:
            errs.append(f"topic {rec.get('topic')!r} is not one of the guide's topics")
        lv = rec.get("levels")
        if not (isinstance(lv, list) and len(lv) == 2 and all(isinstance(x, int) for x in lv)
                and 1 <= lv[0] <= lv[1] <= classguide.MAX_LEVEL):
            errs.append(f"levels {lv!r} is not [from, to] within 1-{classguide.MAX_LEVEL}")
    return errs
