"""The gear advice in the prep: the held items' cards, the item catalog's
mark, the upgrades table, the advice database and each item's fit.
"""

from __future__ import annotations

import os
import re
import sqlite3

from wow_forever_coach import itemcard, itemsuffix
from wow_forever_coach.analysis.duck import plain
from wow_forever_coach.analysis.prep.base import _flt, _int, norm
from wow_forever_coach.analysis.prep.schema import _schema
from wow_forever_coach.gear import bis as gearbis
from wow_forever_coach.gear import sources as gearsources
from wow_forever_coach.gear import tables as geartables


def _held_catalog():
    """The item catalog this process already loaded (the pages and the plan
    load it), or None: prep never fetches it, so a build stays offline and
    its tests too."""
    cat = itemcard._shared
    if cat is None or not cat.on or not cat.cards:
        return None
    return cat


def _held_cards():
    cat = _held_catalog()
    return None if cat is None else cat.cards.get


def catalog_mark() -> str | None:
    """Which item catalog a build made now would read for item_values: the
    game build and size of the one this process holds, None while it holds
    none. Whoever keeps a prep compares it (copies.of's probe, the
    workspace's _outdated): the same events gave an empty item_values for
    as long as the copy lived when it was built before a page or the plan
    had loaded the catalog. Now that copy is built again the first time it
    is read with the catalog there, and again on a new game build."""
    cat = _held_catalog()
    parts = [f"{cat.build}:{len(cat.cards)}"] if cat is not None else []
    if build := itemsuffix.mark(os.environ):
        parts.append(f"suffixes-{build}")
    return ":".join(parts) or None


def _upgrades(db, ups: list[dict]) -> None:
    out = []
    for u in ups:
        base = (_int(u.get("item_id")), u.get("name"), _int(u.get("quality")), u.get("slot_name"), _flt(u.get("gain")),
                _flt(u.get("gain_share_pct")), _int(u.get("level")), 1 if u.get("now") else 0,
                1 if u.get("fills_empty") else 0, _int((u.get("with") or {}).get("item_id")))
        badge = (_flt(u.get("bis_pct")), _flt(u.get("bis_pct_worn")), (u.get("fit") or {}).get("for_you"))
        for s in u.get("sources") or []:
            lv = s.get("levels") or [None, None]
            out.append(base + (s.get("kind"), s.get("zone") if (s.get("instance") or s.get("dungeon")) else None,
                               _int(lv[0]), _int(lv[1]), s.get("zone"), s.get("boss"), _int(s.get("npc_id")),
                               _flt(s.get("chance_pct")), _int(s.get("kills")), _int(s.get("quest_id")), s.get("name"),
                               _int(s.get("choices")), s.get("profession"), _int(s.get("skill")),
                               None if s.get("can_make") is None else int(bool(s.get("can_make"))))
                       + badge + (gearbis.source_text(s, short=True), gearbis.source_link(s), _int(u.get("slot")),
                                  geartables.EFFORT[gearsources.source_effort(s)]))
    db.executemany("INSERT INTO upgrade_candidates VALUES (" + ",".join("?" * 32) + ")", out)


def advice_db(advice: dict, char: str, cls: str | None, upgrades: list[dict],
              worn: list[dict] | None = None) -> sqlite3.Connection:
    """The gear advice alone as a prep build holds it: the worn items (gear,
    scored by _gear_fit), `upgrades` (upgrade_candidates, one row per item
    and source) and the character's name and class (meta), every other
    table empty. The worn items are the advice's own, or `worn` (gear rows
    as dicts: a build's own, as prep.build scores them). For a reader that
    scores the gear with its own inputs (the MCP's gear: the level, zone,
    quests done, bags, auction house; the planner): the character's copy
    takes these rows for the time of the reading (copies.Copy.scored)."""
    db = sqlite3.connect(":memory:", check_same_thread=False)
    _schema(db)
    if worn is not None:
        cols = [c[1] for c in db.execute("PRAGMA table_info(gear)")]
        db.executemany(f"INSERT INTO gear VALUES ({','.join('?' * len(cols))})",
                       [tuple(_scrub(w.get(c)) for c in cols) for w in worn])
    else:
        rows = [(_int(sl.get("slot")), sl.get("slot_name"), _int(cur.get("item_id")), cur.get("name"),
                 _int(cur.get("quality"))) for sl in advice.get("slots") or [] for cur in [sl.get("current") or {}]
                if cur.get("item_id")]
        db.executemany("INSERT INTO gear (slot, slot_name, item_id, name, quality) VALUES (?,?,?,?,?)", rows)
    _upgrades(db, upgrades)
    _gear_fit(db, advice)
    db.executemany("INSERT INTO meta VALUES (?,?)", [("char", norm(char)), ("class", cls)])
    db.commit()
    return db


def _scrub(v):
    """A DuckDB value back as SQLite takes it (a Decimal, a bool)."""
    return plain(v)


def _gear_fit(db, advice: dict | None) -> None:
    """The worn items as the gear advice scores them: for which spec, how
    many points, their share of the slot's best, and how they fit the spec
    (wow_forever_coach.gearfit). Without it a Shadow circlet worn by a Holy priest
    reads as any other head (seeded evaluation, wrong_spec_gear)."""
    if not advice:
        return
    spec = advice.get("spec") or {}
    label = spec.get("label") or spec.get("key")
    out = []
    for sl in advice.get("slots") or []:
        cur = sl.get("current") or {}
        if not cur.get("item_id"):
            continue
        f = cur.get("fit") or {}
        st = sl.get("standing") or {}
        out.append((label, _flt(cur.get("score")) if cur.get("known") else None, _flt(st.get("pct")),
                    f.get("for_you"), f.get("built_for"), _int(sl.get("slot")), _int(cur.get("item_id"))))
    db.executemany("UPDATE gear SET scored_for=?, score=?, bis_pct=?, fit=?, built_for=? WHERE slot=? AND item_id=?",
                   out)


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
