"""Weapons as setups: a two-hander against main hand + off hand
(WeaponSetups), the spec's weapon rules and the advice in rows.
"""

from __future__ import annotations

from wow_forever_coach import (
    forever,
)
from wow_forever_coach.gear.refdata import Reference
from wow_forever_coach.gear.rows import _r
from wow_forever_coach.gear.sources import effort_penalty
from wow_forever_coach.gear.tables import EASY, HELD, MAIN, OFF, SLOT_NAMES, SOON_LEVELS
from wow_forever_coach.gear.weights import class_token, resolve_spec, score_with, spec_key, specs_of
from wow_forever_coach.gear.worn import Worn
from wow_forever_coach.kb import rules as kbrules

# --- weapons -----------------------------------------------------------------

WEAPON_INV = {13, 14, 17, 21, 22, 23}
MAIN_INV = {13, 21}


def _pid(part: dict) -> int | None:
    return part["c"]["id"] if part.get("c") else part.get("id")


def _held_part(part: dict | None) -> bool:
    """A part the character already has: worn, or in its bags or bank."""
    return part is None or part["c"] is None or all(x["kind"] in HELD for x in part["c"]["sources"])


def _lead(part: dict, partner: dict | None) -> tuple[dict, dict | None]:
    """Which of a setup's two parts the row is about: the one to go and get.
    An off hand in the bags beside a one-hander that drops in a dungeon is
    the dungeon's upgrade, worn with what the bags hold, never "equip it
    now" (a two-hander leaves the off hand nothing to hold it)."""
    if partner is not None and _held_part(part) and not _held_part(partner):
        return partner, part
    return part, partner


class WeaponSetups:
    """What goes in the hands, weighed as a whole: the best two-hander
    against the best main hand + off hand pair (Gear.lua compare: a
    two-hander against main hand + off hand; a one-hander against a worn
    two-hander together with an off-hand piece). Each part is an item the
    character can get (a candidate) or the one it wears."""

    def __init__(self, cands: list[dict], worn: Worn, w: dict, dual: bool, level: int,
                 names: dict | None = None, style: str = "any"):
        self.worn, self.level, self.names, self.style = worn, level, names or {}, style
        main = worn.infos.get(MAIN)
        self.worn_two = bool(main and main["inv"] == 17)
        self.current = worn.hands()
        self.parts: list[dict] = []  # {c, role, score, at}
        for c in cands:
            inv = c["info"]["inv"]
            keep = 1 - effort_penalty(c.get("effort", EASY), level)
            if inv == 17:
                sc = score_with(c["info"], w, False, standalone=False) + worn.bonus((MAIN, OFF), c["id"])
                self.parts.append({"c": c, "role": "two", "score": sc, "adj": sc * keep})
            if inv in MAIN_INV:
                sc = score_with(c["info"], w, False, standalone=False) + worn.bonus((MAIN, OFF), c["id"])
                self.parts.append({"c": c, "role": "main", "score": sc, "adj": sc * keep})
            if self._off_ok(c["info"], dual):
                sc = score_with(c["info"], w, True, standalone=False) + worn.bonus((MAIN, OFF), c["id"])
                self.parts.append({"c": c, "role": "off", "score": sc, "adj": sc * keep})
        # What is worn can stay.
        if worn.ids.get(MAIN):
            role = "two" if self.worn_two else "main"
            sc = worn.scores.get(MAIN, 0) + worn.bonus((MAIN, OFF), worn.ids[MAIN])
            self.kept = {role: {"c": None, "role": role, "score": sc, "adj": sc,
                                "id": worn.ids[MAIN]}}
        else:
            self.kept = {}
        if worn.ids.get(OFF):
            sc = worn.scores.get(OFF, 0) + worn.bonus((MAIN, OFF), worn.ids[OFF])
            self.kept["off"] = {"c": None, "role": "off", "score": sc, "adj": sc,
                                "id": worn.ids[OFF]}
        self._pools: dict = {}
        self._ranked: dict = {}
        self._of: dict[int, list[dict]] = {}  # each candidate's parts, in order (compare)
        for p in self.parts:
            self._of.setdefault(id(p["c"]), []).append(p)

        # Only partners in the same set can change a pair's score beyond
        # the two individual contributions against the untouched slots.
        self._set_parts = {}
        if worn.sets:
            for p in [*self.parts, *self.kept.values()]:
                for group in worn.sets.by_item.get(_pid(p), ()):
                    self._set_parts.setdefault((p["role"], group), []).append(p)

    def _mates(self, part, role, level):
        if self._set_parts:
            for group in self.worn.sets.by_item.get(_pid(part), ()):
                for mate in self._set_parts.get((role, group), ()):
                    if role == "off" and mate["c"] and _pid(mate) == self.worn.ids.get(OFF):
                        continue
                    if _pid(mate) != _pid(part) and (mate["c"] is None or mate["c"]["at"] <= level):
                        yield mate

    def _joint(self, part, mate):
        if not (part and mate and self._set_parts):
            return 0.0
        a, b = _pid(part), _pid(mate)
        groups = self.worn.sets.by_item
        if not any(g in groups.get(b, ()) for g in groups.get(a, ())):
            return 0.0
        bonus = self.worn.bonus
        hands = (MAIN, OFF)
        return bonus(hands, a, b) - bonus(hands, a) - bonus(hands, b)

    def _pair_score(self, part, mate, by="score"):
        return part[by] + (mate[by] if mate else 0) + self._joint(part, mate)

    def _best_partner(self, part, role, max_at, raw=False):
        best = self._best(role, max_at, exclude=_pid(part), raw=raw)
        # When both solo scores include the same threshold the best
        # independent partner can lose to an unrelated one.
        if self._joint(part, best) < 0:
            candidates = self._pool(role, max_at, exclude=_pid(part))
        else:
            candidates = self._mates(part, role, max_at)
        by = "score" if raw else "adj"
        for mate in candidates:
            if self._pair_score(part, mate, by) > self._pair_score(part, best, by):
                best = mate
        return best

    def _off_ok(self, info: dict, dual: bool) -> bool:
        """What the spec holds in the off hand (ForeverDB's styles): a
        dual-wielder a weapon, a shield tank a shield, anyone else whatever
        it can hold."""
        inv = info["inv"]
        if not (inv in (14, 23) or (inv in (13, 22) and dual)):
            return False
        if self.style == "dw":
            return info.get("class") == 2
        if self.style == "shield":
            return inv == 14 and info.get("subclass") == 6
        return True

    def _whole_pool(self, role: str, max_at: int) -> list[dict]:
        """_pool with nothing excluded, worked out once per (role, max_at):
        the parts and what is worn are fixed once made (__init__), and a
        compare() per candidate asked for the same pools tens of thousands
        of times per gear answer (2026-12-09 profile: 126k scans, 12 s of a
        165 s build)."""
        k = (role, max_at)
        got = self._pools.get(k)
        if got is None:
            got = [p for p in self.parts if p["role"] == role and p["c"]["at"] <= max_at
                   and not (role == "off" and p["c"]["id"] == self.worn.ids.get(OFF))]
            if role in self.kept:
                got.append(self.kept[role])
            self._pools[k] = got
        return got

    def _pool(self, role: str, max_at: int, exclude: int | None = None) -> list[dict]:
        whole = self._whole_pool(role, max_at)
        return list(whole) if exclude is None else [p for p in whole if _pid(p) != exclude]

    def _best(self, role: str, max_at: int, exclude: int | None = None, raw: bool = False) -> dict | None:
        # The score less its effort's penalty (effort_penalty), or the score
        # alone for the BiS (raw); ForeverDB's order on a tie: the higher
        # item level, then the lower ID. The pool ranked once (a stable sort:
        # the first of equal keys first, as max() picks it), then the first
        # part that isn't the one excluded: max() over the pool less it.
        k = (role, max_at, raw)
        ranked = self._ranked.get(k)
        if ranked is None:
            by = "score" if raw else "adj"
            ranked = self._ranked[k] = sorted(
                self._whole_pool(role, max_at), reverse=True,
                key=lambda p: (p[by], p["c"] is None, (p["c"] or {}).get("info", {}).get("ilvl") or 0,
                               -(_pid(p) or 0)))
        if exclude is None:
            return ranked[0] if ranked else None
        return next((p for p in ranked if _pid(p) != exclude), None)

    def best_setup(self, max_at: int, raw: bool = False) -> dict | None:
        """The best whole setup with parts available by level max_at,
        ForeverDB's way: the best two-hander against the best main hand and
        the best other off hand (an off-hand weapon at half its damage), a tie to the
        two-hander; a dual-wielder or a shield tank takes the pair whenever
        it has both hands, a two-hand spec the two-hander whenever it has one."""
        two = self._best("two", max_at, raw=raw)
        two = {"total": two["score"], "adj": two["adj"], "main": two, "off": None} if two else None
        # The best main hand, then the best off hand that isn't that item.
        m = self._best("main", max_at, raw=raw)
        by = "score" if raw else "adj"
        pair = None
        if m:
            independent = self._best("off", max_at, exclude=_pid(m), raw=raw)
            o = self._best_partner(m, "off", max_at, raw)
            best = self._pair_score(m, o, by)
            if self._joint(m, independent) < 0:
                mains = self._whole_pool("main", max_at)
            else:
                mains = (p for (role, _), parts in self._set_parts.items() if role == "main"
                         for p in parts if not p["c"] or p["c"]["at"] <= max_at)
            for part in mains:
                mate = self._best_partner(part, "off", max_at, raw)
                value = self._pair_score(part, mate, by)
                if value > best:
                    m, o, best = part, mate, value
            pair = {"total": self._pair_score(m, o), "adj": best, "main": m, "off": o}
        if raw:
            for x in (two, pair):
                if x:
                    x["adj"] = x["total"]
        if two is None or pair is None:
            return two or pair
        if self.style == "2h":
            return two
        if self.style in ("dw", "shield") and pair["off"] is not None:
            return pair
        return two if two["adj"] >= pair["adj"] else pair

    def by_kind(self, max_at: int) -> dict:
        """The best two-hander and the best main hand + off hand pair, each
        on its own (a levelling BiS list ranks each setup apart): {"two":
        (score, part), "pair": (score, main, off)}, a kind with no part left
        out."""
        out: dict = {}
        two = self._best("two", max_at)
        if two:
            out["two"] = (two["score"], two)
        for m in self._pool("main", max_at):
            o = self._best_partner(m, "off", max_at)
            total = self._pair_score(m, o)
            if "pair" not in out or total > out["pair"][0]:
                out["pair"] = (total, m, o)
        return out

    def _with(self, part: dict | None, out) -> dict | None:
        """The partner in a setup, in the answer's shape."""
        if part is None:
            return {"kind": "empty"}
        if part["c"] is None:
            slot = OFF if part["role"] == "off" else MAIN
            return {"kind": "worn", "item_id": part["id"], "slot_name": SLOT_NAMES[slot],
                    "name": self.names.get(slot) or forever.item_name(part["id"])}
        return {"kind": "get", **out(part["c"], {"slot": OFF if part["role"] == "off" else MAIN, "new": part["score"],
                                                  "delta": part["score"], "pct": None, "empty": False})}

    def _r(self, slot: int, part: dict, total: float) -> dict:
        delta = total - self.current
        return {"slot": slot, "old": self.current, "new": part["score"], "delta": delta,
                "pct": delta / self.current * 100 if self.current > 0 else None,
                "empty": self.current == 0, "score": part["score"], "equipped": False, "setup_score": total}

    def row(self, bucket: str, out, raw: bool = False) -> dict | None:
        """The equipment panel's weapon line for `bucket` (now / soon): the
        part to get, on the main hand row (with its partner) or, when only
        the off hand changes, on the off-hand row. raw: the setup that
        scores most whatever it takes to get (the slot's BiS)."""
        best = self.best_setup(self.level if bucket == "now" else self.level + SOON_LEVELS, raw)
        if not best or best["total"] <= self.current + 1e-9:
            return None
        m, o = best["main"], best["off"]
        # "Next" only names a setup that needs something not yet in reach.
        if bucket == "soon" and not any(p and p["c"] is not None and p["c"]["at"] > self.level for p in (m, o)):
            return None
        if m["c"] is not None and o is not None and _lead(m, o)[0] is o:
            r = self._r(OFF, o, best["total"])
            row = out(o["c"], r)
            row["with"] = self._with(m, out)
        elif m["c"] is not None:
            r = self._r(MAIN, m, best["total"])
            row = out(m["c"], r)
            if m["role"] == "main":
                row["with"] = self._with(o, out)
        elif o and o["c"] is not None:
            r = self._r(OFF, o, best["total"])
            row = out(o["c"], r)
            row["with"] = self._with(m, out)
        else:
            return None
        row.update(self.worn.changes((MAIN, OFF), _pid(m), _pid(o) if o else None))
        row["setup_score"] = _r(best["total"], 2)
        return row

    def _partner(self, p: dict, owned_only: bool) -> dict | None:
        """The other hand for a one-hand part p. Beside a worn one-hander
        (or nothing in the hands) it is what the other hand holds now: an
        off hand is scored with the main hand worn, never with the best main
        hand on the list, which put that main hand's gain on every off hand
        (a level 33 character's 30 off hands, all scored with one unworn
        weapon). Only against a worn two-hander does a one-hand part need a
        partner it doesn't wear, and then one it can wear now."""
        other = "off" if p["role"] == "main" else "main"
        if not self.worn_two:
            kept = self.kept.get(other)
            return kept if kept and kept["id"] != p["c"]["id"] else None
        if owned_only:
            held = (w for w in self._pool(other, self.level, exclude=p["c"]["id"]) if _held_part(w))
            return max(held, key=lambda w: self._pair_score(p, w), default=None)
        return self._best_partner(p, other, self.level)

    def compare(self, c: dict, *, owned_partner: bool = False) -> dict | None:
        """compare() for one weapon: the best setup it is part of, against
        what is worn in both hands."""
        best = None
        for p in self._of.get(id(c), ()):
            if p["role"] == "two":
                total, partner = p["score"], None
            else:
                partner = self._partner(p, owned_partner)
                if self.worn_two and p["role"] == "off" and partner is None:
                    continue
                total = self._pair_score(p, partner)
            if best is None or total > best[0]:
                best = (total, p, partner)
        if best is None:
            return None
        total, p, partner = best
        lead, other = _lead(p, partner)
        r = self._r(OFF if lead["role"] == "off" else MAIN, lead, total)
        r.update(self.worn.changes((MAIN, OFF), _pid(p), _pid(partner) if partner else None))
        r["lead"] = lead["c"]
        if lead["role"] != "two":
            r["with_part"] = other
        return r

    def partner(self, r: dict, out) -> dict | None:
        return self._with(r.get("with_part"), out) if "with_part" in r else None


SPEC_WHY = {
    "page": "you picked it on this page",
    "server": "the site's WEIGHTS setting picks {label} for this character",
    "picked": "you picked {label} in {addon}",
    "default": "it's the usual leveling spec for a {cls}",
}


SHORT_SOURCE = {"page": "this page", "server": "site setting",
                "talents": "most talent points", "picked": "your pick", "default": "leveling default"}


def scored_for(ref: Reference, cls, sheet: dict, weights: str | None = None) -> dict | None:
    """What the gear advice scores for, for the character card: {key, label,
    source} (the advice's own order, without a page choice). None when gear
    advice is off or the class is unknown."""
    token = class_token(cls)
    if not ref.available or not token or token not in (ref.gear.get("CLASSES") or {}):
        return None
    key, how = resolve_spec(ref, token, sheet, None, weights)
    if not key:
        return None
    label = next((s["label"] for s in specs_of(ref, token) if s["key"] == key), key)
    return {"key": key, "label": label, "source": SHORT_SOURCE.get(how, how)}


def capstone_rule() -> tuple[int, int] | None:
    """(level, points) of a tree's last talent, from the knowledge base's
    talents.points: one point a level from first_level, so capstone_points
    by first_level + capstone_points - 1 (31 by 40 on Forever). None when
    the KB has no such rule: no check."""
    v = (kbrules.static_rule("talents.points") or {}).get("value") or {}
    if not v.get("first_level") or not v.get("capstone_points"):
        return None
    return v["first_level"] + v["capstone_points"] - 1, v["capstone_points"]


def capstone_check(ref: Reference, cls, key: str, level, tree_points: dict[str, int],
                   capstone: str | None = None) -> str | None:
    """One neutral line when the weights' tree can't reach its 31-point
    talent by level 40 without a respec: only from level 30, only when the
    talents are known. tree_points: tree name -> points (the frame's names).
    The respec cost isn't in any data the kit reads, so it isn't given."""
    token = class_token(cls)
    rule = capstone_rule()
    if rule is None:
        return None
    CAPSTONE_LEVEL, CAPSTONE_POINTS = rule  # noqa: N806 - the names the line reads
    if not isinstance(level, int) or not (CAPSTONE_LEVEL - 10 <= level < CAPSTONE_LEVEL) or not tree_points:
        return None
    mine = sum(p for t, p in tree_points.items() if spec_key(ref, token, t) == key)
    if mine + (CAPSTONE_LEVEL - level) >= CAPSTONE_POINTS:
        return None
    label = next((s["label"] for s in specs_of(ref, token) if s["key"] == key), key)
    talent = capstone or f"{label}'s 31-point talent"
    return (f"{talent} at {CAPSTONE_LEVEL} = full respec into {label}: {mine} point{'s' if mine != 1 else ''} "
            f"there now, {CAPSTONE_LEVEL - level} more by level {CAPSTONE_LEVEL}, {CAPSTONE_POINTS} needed.")


def spec_why(ref: Reference, cls: str, key: str, label: str, how: str, sheet: dict) -> str:
    """Where the spec came from, in plain words: "Scored for Shadow because
    most of your talent points are there (Shadow 21, Discipline 5, as
    Battle.net last read them)", naming who read them (sheet talents_from:
    Battle.net, or the addon whose whole build it is)."""
    if how == "talents":
        pts = [t for t in sheet.get("talents") or [] if isinstance(t, dict) and t.get("points")]
        shown = ", ".join(f"{t.get('tree') or '?'} {t['points']}" for t in sorted(pts, key=lambda t: -t["points"]))
        why = (f"most of your talent points are in {label} ({shown}, as {sheet.get('talents_from') or 'Battle.net'} "
               f"last read them) and nothing "
               f"else picks a spec: pick one on the gear page or set the site's WEIGHTS to score for another")
    else:
        addon = sheet.get("spec_from") or "a gear addon (ForeverLevelingBiS or GearQuestForever)"
        why = SPEC_WHY.get(how, how).format(label=label, addon=addon, cls=cls.title())
        if how == "default":
            why += (". No talents known yet: once Battle.net's read (every 2 hours) knows the character, or an "
                    "addon that saves the whole build (ForeverDB, WoWSims Exporter) sends one, the tree with "
                    "the most points is the hint")
    return f"Scored for {label} because {why}."
