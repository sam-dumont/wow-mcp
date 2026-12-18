"""The fights: each fight's state, context, ranks, pace and heals, the
deaths matched to their fights, the measures and the kill speed.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import marshal
import os
import sqlite3
import tempfile
from dataclasses import dataclass, field

import wowstats.analysis.prep.base as B
from wowstats import (
    fightmix,
    forever,
)
from wowstats.analysis.prep.base import _dicts, _flt, _int, _iso, _json_dict, _json_list, _median, _ratio
from wowstats.analysis.prep.fields import ELITE_HP_RATIO, HP_TYPICAL_MIN, KILL_JOIN_S, RANKS, _at_lookups, superseded
from wowstats.stores import (
    event_seconds,
    parse_t,
    truthy,
)

# The player's state at a fight's pull and end, and the pet's (the wire's
# keys, shipper fight_send; absent from a reader before they were read).
STATE_COLS = ("hp_start", "hp_start_max", "hp_start_pct", "power_type", "power_start", "power_start_max",
              "power_start_pct", "start_s", "start_basis", "hp_end", "hp_end_max", "hp_end_pct", "power_type_end",
              "power_end", "power_end_max", "power_end_pct", "end_s", "end_basis", "pet_present", "pet_basis",
              "pet_npc", "pet_kind", "pet_units", "pet_damage_taken", "pet_damage_share",
              "pet_taken_share", "pet_hp_start", "pet_hp_start_max", "pet_hp_start_pct", "pet_hp_low", "pet_hp_end",
              "pet_hp_max", "pet_hp_end_pct", "pet_power_type", "pet_power_start", "pet_power_start_max", "pet_died",
              "power2_type", "power2_start", "power2_end", "power2_max", "finishers", "finisher_points")
# What makes one fight comparable with another, worked out from its rows
# once every table is in (_fight_context).
CONTEXT_COLS = ("gap_before_s", "grouped", "grouped_basis", "elites", "ranks_unknown", "level_gap", "level_gap_min",
                "level_gap_max", "level_gap_band", "level_gap_why", "creatures_hurt", "creature_hp", "auras_self",
                "auras_target", "long_cooldown", "long_cooldowns", "long_cooldown_why", "matched", "matched_why")
# The healing split and the area damage as the reader sent them (reader 6):
# NULL for an older reader's fight.
HEAL_COLS = ("heal_self", "overheal_self", "heal_pet", "heal_spells", "absorb_own", "aoe_damage", "heal_before",
             "overheal_before", "heal_before_cost")
# Levelling pace per fight, worked out once every fight is in (_fight_pace).
PACE_COLS = ("heal_group", "heal_from_others", "heal_casts", "heal_share", "role", "aoe_share", "aoe_pull",
             "pull_band", "chain_id", "chain_pos", "chain_len", "chain_end_why", "ready_stop", "ready_stop_s",
             "chain_why")
AURAS_PARTIAL = 49  # fights.auras_partial's place in a row (log_start_t's is the one before)
# A wow-fight key or a creature key only a reader that reads the units' state sends.
STATE_KEYS = frozenset({"hp_start", "hp_start_max", "hp_end", "hp_end_max", "power_type", "power_type_end",
                        "pet_kind", "pet_units"})
OLDER_READER = "older reader: the log was read before the reader that reads the units' state"
POWER_TYPES = ("mana", "rage", "energy", "focus", "combo_points", "other")


def _state_reader(r: dict) -> bool:
    """Whether the fight's reader reads the units' state: one of its keys
    on the fight or on a creature row."""
    return bool(STATE_KEYS & set(r)) or any("hp_first" in c or "power_type" in c for c in _dicts(r.get("creatures")))


def _ptype(v) -> str | None:
    return (v if v in POWER_TYPES else "other") if isinstance(v, str) and v else None


def _fight_state(r: dict, has: bool, damage) -> list:
    """STATE_COLS of one fight: the player at the pull and at the end, the
    pet's part. A value no line gave is NULL, its basis says why."""
    newer = _state_reader(r)
    i = lambda k: _int(r.get(k))  # noqa: E731
    pct = lambda a, b: _ratio(a * 100, b, 1) if a is not None and b else None  # noqa: E731
    out = []
    for end in (False, True):
        hp, hp_max = (i("hp_end"), i("hp_end_max")) if end else (i("hp_start"), i("hp_start_max"))
        pw, pw_max = (i("power_end"), i("power_end_max")) if end else (i("power_start"), i("power_start_max"))
        when = _flt(r.get("end_s" if end else "start_s"))
        why = ("combatlog" if hp is not None else
               OLDER_READER if not newer else
               f"no line of the fight described the player {'at its end' if end else 'at the pull'}")
        out += [hp, hp_max, pct(hp, hp_max)]
        if not end:
            out.append(_ptype(r.get("power_type")))
        else:
            out.append(_ptype(r.get("power_type_end")) or (_ptype(r.get("power_type")) if pw is not None else None))
        out += [pw, pw_max, pct(pw, pw_max), when, why]
    pet_dmg = _int(r.get("damage_pet")) or 0
    if newer:
        present, basis = int(bool(r.get("pet_kind") or _int(r.get("pet_units")) or pet_dmg)), "combatlog"
    elif pet_dmg:
        present, basis = 1, "combatlog (the pet's damage)"
    else:
        present, basis = None, OLDER_READER
    taken, mine = i("pet_damage_taken"), _int(r.get("damage_taken"))
    php, php_max = i("pet_hp_start"), i("pet_hp_start_max")
    out += [present, basis, i("pet_npc"), r.get("pet_kind") or None, i("pet_units"),
            taken, _ratio(pet_dmg, damage, 2) if present and damage else None,
            _ratio(taken, (mine or 0) + taken, 2) if present and taken is not None else None,
            php, php_max, pct(php, php_max), i("pet_hp_low"), i("pet_hp_end"), i("pet_hp_max"),
            pct(i("pet_hp_end"), i("pet_hp_max")), _ptype(r.get("pet_power_type")), i("pet_power_start"),
            i("pet_power_start_max"), (int(truthy(r.get("pet_died"))) if present else None),
            _ptype(r.get("power2_type")), i("power2_start"), i("power2_end"), i("power2_max")]
    # Finishers: casts whose own cost column spent combo points (the shipper's count); NULL for a
    # reader before it, and for a fight with no combo points stated (no such resource).
    combo = "combo_points" in (r.get("power_type"), r.get("power2_type"), r.get("power_type_end"))
    out += [i("finishers") if combo or r.get("finishers") else None,
            i("finisher_points") if combo or r.get("finishers") else None]
    return out


def _creature_state(c: dict, newer: bool) -> list:
    """A creature's health and power at its first line in the fight:
    hp_first, hp_first_pct, power_type, power, power_max, power_unknown. The
    power is its power type's (a rage creature's is rage), NULL with why."""
    hp, top = _int(c.get("hp_first")), _int(c.get("hp_max"))
    pw, pw_max, kind = _int(c.get("power_first")), _int(c.get("power_max")), _ptype(c.get("power_type"))
    why = None if pw is not None else OLDER_READER if not newer else "no line of the fight described this creature"
    if pw_max == 0:  # the log writes rage or energy at 0 of 0 for a creature with no power
        kind, pw, why = None, None, "no power"
    return [hp, _ratio(hp * 100, top, 1) if hp is not None and top else None, kind, pw, pw_max, why]


class FightStage:
    """The seven tables written by _fights, before the later annotations,
    from the same character's previous build: _fights takes the rows of the
    fights that build wrote the same way (same payload, level and login
    span: FightKeys) up to the first that differs, and works out the rest.
    Kept in memory (bytes, up to `limit`), or as a file in `folder` (a long
    history's scratch folder, copies._Frozen), whatever its size.
    `image`: (keys, bytes or path), None when there is nothing to start from."""

    tables = ("fights", "fight_spells", "fight_damage_sources", "fight_creatures",
              "fight_players", "fight_auras", "fight_deaths")

    def __init__(self, limit: int, previous=None, folder: str | None = None):
        self.limit = limit
        self.image = previous
        self.folder = folder

    def fill(self, db, rows):
        prior, self.image = self.image, None
        fights = [r for r in rows if r.get("feed") == "wow-fight"]
        if not fights or not hasattr(db, "serialize") or not hasattr(db, "deserialize"):
            _fights(db, rows)
            return
        reuse = None
        if prior is not None:
            db.execute("ATTACH ? AS combat_stage", (prior[1] if isinstance(prior[1], str) else ":memory:",))
            if not isinstance(prior[1], str):
                db.deserialize(prior[1], name="combat_stage")
            reuse = (prior[0], "combat_stage")
        try:
            keys = _fights(db, rows, reuse)
        finally:
            if reuse is not None:
                db.commit()
                db.execute("DETACH combat_stage")
        if self.folder is not None:
            fd, path = tempfile.mkstemp(dir=self.folder, prefix="fights-", suffix=".sqlite")
            os.close(fd)
            db.commit()
            db.execute("ATTACH ? AS combat_keep", (path,))
            try:
                db.execute("PRAGMA combat_keep.journal_mode=OFF")
                db.execute("PRAGMA combat_keep.synchronous=OFF")
                for table in self.tables:
                    db.execute(f"CREATE TABLE combat_keep.{table} AS SELECT * FROM main.{table} ORDER BY rowid")
                db.commit()
            finally:
                db.execute("DETACH combat_keep")
            self.image = (keys, path)
            return
        # dbstat counts the source b-tree pages before allocating a
        # second database. Some SQLite builds omit this optional table.
        try:
            size = db.execute("SELECT SUM(pgsize) FROM dbstat WHERE name IN (?,?,?,?,?,?,?)",
                              self.tables).fetchone()[0]
        except sqlite3.OperationalError:
            return
        if not size or size > self.limit:
            return
        db.execute("ATTACH ':memory:' AS combat_stage")
        for table in self.tables:
            db.execute(f"CREATE TABLE combat_stage.{table} AS SELECT * FROM main.{table} ORDER BY rowid")
        image = db.serialize(name="combat_stage")
        if len(image) <= self.limit:
            self.image = (keys, image)
        # This build's private DB has no readers yet. Release the temporary
        # pages before annotating fights or constructing the DuckDB mirror.
        db.commit()
        db.execute("DETACH combat_stage")


def _kept_prefix(keys: list, prior: list) -> int:
    """How many of the first fights' rows a build takes from the previous
    one: the fights before the first whose key differs, cut where no fight
    of either build shares the last one's time (the rows are taken by time)."""
    k, n = 0, min(len(keys), len(prior))
    while k < n and keys[k] == prior[k]:
        k += 1
    while k and ((k < len(keys) and keys[k][1] == keys[k - 1][1])
                 or (k < len(prior) and prior[k][1] == prior[k - 1][1])):
        k -= 1
    return k


@dataclass
class _FightRows:
    """The rows _fights writes, one list per table, in insertion order."""

    fights: list = field(default_factory=list)
    spells: list = field(default_factory=list)
    sources: list = field(default_factory=list)
    creatures: list = field(default_factory=list)
    players: list = field(default_factory=list)
    auras: list = field(default_factory=list)
    deaths: list = field(default_factory=list)


def _fights(db, rows, reuse: tuple | None = None) -> list:
    """The player's own fights from the combat log (shipper fight_send,
    feed wow-fight): one row per fight, and its detail's rows (fight_spells,
    fight_damage_sources, fight_creatures, fight_players, fight_auras,
    fight_deaths, each joined to it on fight_t). A fight the shipper sent,
    then reopened with lines the client wrote late, or read again with a
    newer reader, comes again whole under the same source_id and a higher
    rev: build's dedupe keeps that copy, and the half of a pull an older
    reader cut in two is left out (superseded). Its level is the Recorder's
    at the fight's start (the log has no level of the player). A fight an
    older shipper read has no detail: its detail columns are NULL and
    `detail` says why.

    `reuse`: (keys, schema), a previous build's keys and its tables under
    that schema (FightStage): the rows of the fights its keys share with
    this build's, up to the first that differs (_kept_prefix), are taken
    from it; the auras' and kills' joins, which read every fight, run on
    all of them. Returns this build's keys: per fight in time order, its
    payload's digest, time, level and login span."""
    rows = superseded(rows)
    fights = own_fights(rows, kept=True)
    keys, late = _fight_keys(db, fights)
    kept = _kept_prefix(keys, reuse[0]) if reuse else 0
    if kept:
        _take_fights(db, reuse[1], keys[kept - 1][1], late)
    out = _FightRows()
    for r, key in zip(fights[kept:], keys[kept:], strict=True):
        _fight(out, r, key)
    # A death no fight carries (shipper death_send): no fight open, or one the player dealt no damage in.
    for r in sorted((r for r in rows if truthy(r.get("lone_death"))), key=event_seconds):
        _add_deaths(out.deaths, None, r)
    # A log that didn't begin by listing the player's auras: any of its fights may miss one.
    for f in out.fights:
        if f[AURAS_PARTIAL] is not None:  # with log_start_t before it
            f[AURAS_PARTIAL] = int(f[AURAS_PARTIAL - 1] is None or f[AURAS_PARTIAL - 1] in late)
    _kill_records(db, out.creatures, kept)
    _insert_fights(db, out)
    return keys


def own_fights(rows: list[dict], kept: bool = False) -> list[dict]:
    """The fight rows the fights table holds, by start: the ones a newer
    reader's fight doesn't hold (superseded; `kept`: `rows` are past it
    already) that carry a duration."""
    return sorted((r for r in (rows if kept else superseded(rows)) if _flt(r.get("duration_s")) is not None),
                  key=event_seconds)


def _fight_keys(db, fights: list[dict]) -> tuple[list, set[float]]:
    """Each fight's key (its payload's digest, time, level and login span), and the logs that didn't list
    the player's auras when they began."""
    late: set[float] = set()
    level_then, session_at = _at_lookups(db)
    keys = []
    for r in fights:
        t = event_seconds(r)
        keys.append((hashlib.blake2b(marshal.dumps(r, 2), digest_size=16).digest(), t, level_then(t), session_at(t)))
        if (_int(r.get("damage")) is not None and r.get("absorbed") is not None and r.get("log_start")
                and (_dicts(r.get("auras_late")) or not truthy(r.get("auras_listed")))):
            late.add(parse_t(r["log_start"]).timestamp())
    return keys, late


def _take_fights(db, src: str, last: float, late: set[float]) -> None:
    """The previous build's rows of the fights up to `last` (schema `src`), and their auras' flag again: a
    log the fights after them show as not listing the auras may miss one in theirs too."""
    db.execute(f"INSERT INTO fights SELECT * FROM {src}.fights WHERE t <= ? ORDER BY rowid", (last,))
    for table in ("fight_spells", "fight_damage_sources", "fight_creatures", "fight_players", "fight_auras",
                  "fight_deaths"):
        db.execute(f"INSERT INTO {table} SELECT * FROM {src}.{table} WHERE fight_t <= ? ORDER BY rowid", (last,))
    cols = [c[1] for c in db.execute("PRAGMA table_info(fights)")]
    start_c, partial_c = cols[AURAS_PARTIAL - 1], cols[AURAS_PARTIAL]
    db.execute("CREATE TEMP TABLE fights_late (s REAL PRIMARY KEY)")
    db.executemany("INSERT OR IGNORE INTO temp.fights_late VALUES (?)", [(x,) for x in late])
    db.execute(f"UPDATE fights SET {partial_c} = ({start_c} IS NULL OR {start_c} IN "
               f"(SELECT s FROM temp.fights_late)) WHERE {partial_c} IS NOT NULL")
    db.execute("DROP TABLE temp.fights_late")


def _fight(out: _FightRows, r: dict, key: tuple) -> None:
    """One fight's row and, when its reader read the damage lines, its detail's rows."""
    crs, pls, sps = _dicts(r.get("creatures")), _dicts(r.get("players")), _dicts(r.get("spells"))
    damage = _int(r.get("damage"))
    has = damage is not None and r.get("absorbed") is not None
    out.fights.append(_fight_row(r, key, damage, has, crs, pls, sps))
    if not has:
        return
    t = key[1]
    out.spells.extend((t, _int(s.get("id")), s.get("name"), s.get("by") or "player", _int(s.get("damage")) or 0,
                       _int(s.get("overkill")) or 0, _int(s.get("hits")) or 0, _int(s.get("crits")) or 0,
                       _int(s.get("casts")) or 0, _int(s.get("points"))) for s in sps)
    out.sources.extend((t, s.get("kind"), _int(s.get("npc")), s.get("name"), s.get("player"),
                        _int(s.get("spell")), s.get("spell_name"), _int(s.get("damage")) or 0,
                        _int(s.get("hits")) or 0) for s in _dicts(r.get("taken")))
    newer = _state_reader(r)
    out.creatures.extend(_creature_row(t, i, c, newer) for i, c in enumerate(crs))
    out.players.extend((t, p.get("player"), p.get("side"), p.get("aff"), p.get("reaction"),
                        _int(p.get("damage")) or 0, _int(p.get("heal_to_me")) or 0,
                        _int(p.get("heal_from_me")) or 0, _int(p.get("damage_to_me")) or 0,
                        _int(p.get("damage_from_me")) or 0, _int(p.get("hp_max")),
                        int(truthy(p.get("died"))) if p.get("side") == "opponent" else None,
                        p.get("kill_by"), p.get("kill_player")) for p in pls)
    known = {(_int(a.get("id"))) for a in _dicts(r.get("auras_late"))}
    out.auras.extend((t, _int(a.get("id")), a.get("name"), a.get("on"), _flt(a.get("up_s")),
                      int(a.get("on") == "self" and _int(a.get("id")) in known)) for a in _dicts(r.get("auras")))
    _add_deaths(out.deaths, t, r)


def _fight_row(r: dict, key: tuple, damage: int | None, has: bool, crs: list, pls: list, sps: list) -> list:
    """The fights table's row: without damage (lines that didn't read: unparsed) every damage column is
    NULL, never 0; without the detail its columns are NULL too."""
    t, dur, level = key[1], _flt(r.get("duration_s")), key[2]
    npcs = [e for e in _json_list(r.get("kill_npcs")) if isinstance(e, list) and len(e) == 2]
    part = (lambda k: _int(r.get(k)) or 0) if damage is not None else (lambda k: None)
    num = (lambda k: _int(r.get(k)) or 0) if has else (lambda k: None)
    opener, hp_t = _json_dict(r.get("opener")), r.get("hp_low_time")
    active, others = _flt(r.get("active_s")), _int(r.get("damage_others")) or 0
    by_level = [(_int(c.get("level")), _int(c.get("damage")) or 0) for c in crs]
    weight = sum(d for lv, d in by_level if lv)
    start = parse_t(r["log_start"]).timestamp() if has and r.get("log_start") else None
    pvp = truthy(r.get("pvp")) if has else None
    foes = sum(1 for p in pls if p.get("side") == "opponent")
    return [t, round(t + dur, 3), _iso(t, B.TZ), key[3], level, r.get("zone") or None, dur,
            active, damage, part("damage_pet"), part("overkill"), part("damage_taken"),
            _int(r.get("hits")) or 0, _int(r.get("kills")) or 0, json.dumps(npcs),
            _ratio(damage, active, 1), _ratio(damage, dur, 1),
            # From the creatures' own rows where the fight has them; an older reader's fight
            # (no detail) has only the mean its shipper sent.
            _ratio(sum(lv * d for lv, d in by_level if lv), weight, 1) if weight
            else _flt(r.get("target_level")),
            _int(r.get("target_level_min")), _int(r.get("target_level_max")),
            _int(r.get("unparsed")) or 0, r.get("layout") or None, "combatlog",
            "full" if has else "damage lines unread" if damage is None else "older reader",
            "recorder" if level is not None else "no level record at or before the fight",
            len(crs) if has else None, sum(_int(s.get("casts")) or 0 for s in sps) if has else None,
            _int(opener.get("id")), opener.get("name"), num("absorbed"), num("heal_taken"),
            num("overheal_taken"), num("heal_done"), num("overheal_done"), _int(r.get("hp_low")),
            _int(r.get("hp_low_max")), parse_t(hp_t).timestamp() if has and hp_t else None,
            num("attackers"), num("attackers_peak"), num("damage_others"),
            _ratio(damage, damage + others, 2) if has else None, num("others"), num("other_pets"),
            len(_dicts(r.get("deaths"))) if has else None, int(pvp) if has else None,
            r.get("pvp_outcome") if pvp else None, foes if pvp else None, len(pls) - foes if pvp else None,
            start, 0 if has else None, num("names_dropped"), num("names_placeholder"),
            *_fight_state(r, has, damage), *[None] * len(CONTEXT_COLS),
            *_heal_raw(r), *[None] * len(PACE_COLS)]


def _creature_row(t: float, i: int, c: dict, newer) -> list:
    """A fought creature's row; its kill record's columns (17-19) are filled by _kill_records."""
    first, died = _flt(c.get("first_s")), _flt(c.get("died_s"))
    lv, hp = _int(c.get("level")), _int(c.get("hp_max"))
    return [t, i, _int(c.get("npc")), c.get("name"), lv, hp,
            None if lv and hp else "no line of the fight described this creature",
            first, died,
            round(died - first, 3) if died is not None and first is not None else None,
            _int(c.get("damage")) or 0, _int(c.get("damage_others")) or 0,
            _int(c.get("others")) or 0, _int(c.get("damage_to_me")) or 0,
            int(died is not None), c.get("kill_by"), c.get("kill_player"),
            None, None, None if died is not None else "not killed in the fight",
            None, None, None, None, None, *_creature_state(c, newer)]


def _add_deaths(deaths: list, fight_t, r: dict) -> None:
    for d in _dicts(r.get("deaths")):
        last, taken = _json_dict(d.get("last")), _dicts(d.get("taken"))
        dt = event_seconds(r) + (_flt(d.get("s")) or 0.0)
        deaths.append((fight_t, dt, _iso(dt, B.TZ), last.get("kind"), _int(last.get("npc")), last.get("name"),
                       last.get("player"), _int(last.get("spell")), last.get("spell_name"),
                       _int(last.get("amount")), sum(_int(x.get("damage")) or 0 for x in taken),
                       json.dumps(taken)))


def _kill_records(db, creatures: list, kept: int) -> None:
    """Each killed creature to the Recorder's kill record of its npc nearest its death: its XP. The
    Recorder's clock and the log's differ by a second or so, the same way all along: nearest once that
    offset is taken out, the closest pairs first, so two creatures of one npc dying a second apart keep each
    their own record. Every fight's creatures: the ones taken from the previous build first (their kill
    columns cleared here, written again where they moved)."""
    kills: dict[int, list] = {}
    for rec_id, kt, npc, xp in db.execute("SELECT rec_id, t, npc_id, xp_reward FROM records WHERE kind = 'kill' "
                                          "AND npc_id IS NOT NULL ORDER BY t").fetchall():
        kills.setdefault(npc, []).append((kt, rec_id, xp))
    cols = [c[1] for c in db.execute("PRAGMA table_info(fight_creatures)")] if kept else []
    held = _held_creatures(db, cols) if kept else []
    everyone = [c for _r, _v, c in held] + creatures
    pairs = _kill_pairs(everyone, kills)
    nearest: dict[int, float] = {}
    for d, i, _k in pairs:
        if i not in nearest or abs(d) < abs(nearest[i]):
            nearest[i] = d
    offset = _median(list(nearest.values())) or 0.0
    taken: set = set()
    for _d, i, k in sorted(pairs, key=lambda p: (abs(p[0] - offset), p[1])):
        c = everyone[i]
        if c[17] is None and k[1] not in taken:
            taken.add(k[1])
            c[17] = k[1]
            c[18], c[19] = (k[2], "recorder") if k[2] else (None, "its kill record has no XP line")
    for c in everyone:
        if c[8] is not None and c[17] is None:
            c[19] = "no kill record of this creature within 5 s of its death"
    moved = [(*c[17:20], rowid) for rowid, was, c in held if tuple(c[17:20]) != was]
    if moved:
        db.executemany(f"UPDATE fight_creatures SET {cols[17]} = ?, {cols[18]} = ?, {cols[19]} = ? WHERE rowid = ?",
                       moved)


def _held_creatures(db, cols: list[str]) -> list[tuple]:
    """The creatures taken from the previous build: (rowid, their kill columns as they were, a row with what
    the join reads and those columns cleared)."""
    held = []
    for rowid, *vals in db.execute(f"SELECT rowid, {cols[0]}, {cols[2]}, {cols[8]}, {cols[17]}, {cols[18]}, "
                                   f"{cols[19]} FROM fight_creatures ORDER BY rowid"):
        c = [None] * 20
        c[0], c[2], c[8] = vals[0], vals[1], vals[2]
        c[19] = vals[5] if vals[2] is None else None
        held.append((rowid, tuple(vals[3:]), c))
    return held


def _kill_pairs(everyone: list, kills: dict[int, list]) -> list[tuple]:
    """(the kill record's time minus the death's, the creature's index, the kill) for each killed creature
    and each kill record of its npc within KILL_JOIN_S. The kill records for each NPC are in time order:
    only those in the join window are candidates, even for a frequently farmed NPC."""
    pairs = []
    for i, creature in enumerate(everyone):
        if creature[8] is None:
            continue
        died = creature[0] + creature[8]
        candidates = kills.get(creature[2], ())

        # Compare the same difference as the matching rule, including ties
        # at both ends and fractional combat-log times.
        def difference(kill, died=died):
            return kill[0] - died
        lo = bisect.bisect_left(candidates, -KILL_JOIN_S, key=difference)
        hi = bisect.bisect_right(candidates, KILL_JOIN_S, lo, key=difference)
        pairs.extend((difference(k), i, k) for k in candidates[lo:hi])
    return pairs


def _insert_fights(db, out: _FightRows) -> None:
    width = 52 + len(STATE_COLS) + len(CONTEXT_COLS) + len(HEAL_COLS) + len(PACE_COLS)
    db.executemany(f"INSERT INTO fights VALUES ({','.join('?' * width)})", out.fights)
    db.executemany(f"INSERT INTO fight_spells VALUES ({','.join('?' * 10)})", out.spells)
    db.executemany(f"INSERT INTO fight_damage_sources VALUES ({','.join('?' * 9)})", out.sources)
    db.executemany(f"INSERT INTO fight_creatures VALUES ({','.join('?' * 31)})", out.creatures)
    db.executemany(f"INSERT INTO fight_players VALUES ({','.join('?' * 14)})", out.players)
    db.executemany(f"INSERT INTO fight_auras VALUES ({','.join('?' * 6)})", out.auras)
    db.executemany(f"INSERT INTO fight_deaths VALUES ({','.join('?' * 12)})", out.deaths)


def _fight_ranks(db) -> None:
    """Each fought creature's rank, the combat log having none: the game's
    own classification from the Recorder (the matched kill record, else any
    record of that npc), else forever-db's, else from its health against the
    typical normal creature's of its level (ELITE_HP_RATIO), else unknown,
    with the reason. hp_ratio and what it rests on are on every row that has
    a max health and enough creatures of its level."""
    seen: dict[int, str] = {}
    for npc, cls in db.execute("SELECT npc_id, json_extract(extra, '$.classification') FROM records "
                               "WHERE kind IN ('kill', 'unit', 'rare') AND npc_id IS NOT NULL ORDER BY t").fetchall():
        if RANKS.get(cls):
            seen[npc] = RANKS[cls]
    runs = db.execute("SELECT start_t, COALESCE(left_t, start_t + seconds) FROM dungeon_runs").fetchall()
    rows = db.execute("SELECT rowid, fight_t, npc_id, level, hp_max, kill_rec_id FROM fight_creatures").fetchall()
    rank: dict[int, tuple[str, str]] = {}
    for rowid, _t, npc, _lv, _hp, rec in rows:
        cls = db.execute("SELECT json_extract(extra, '$.classification') FROM records WHERE rec_id = ?",
                         (rec,)).fetchone() if rec is not None else None
        if cls and RANKS.get(cls[0]):
            rank[rowid] = (RANKS[cls[0]], "recorder")
        elif npc in seen:
            rank[rowid] = (seen[npc], "recorder")
        elif (known := forever.npc_rank(npc)) and known[1] in set(RANKS.values()):
            rank[rowid] = (known[1], "forever-db")
    by_level: dict[int, list[int]] = {}
    for rowid, t, _npc, lv, hp, _rec in rows:
        inside = any(a <= t <= (b if b is not None else t) for a, b in runs)
        if lv and hp and not inside and rank.get(rowid, ("normal",))[0] == "normal":
            by_level.setdefault(lv, []).append(hp)
    # A creature nothing ranks whose health says elite is no normal creature either: the median without it.
    for lv, hps in by_level.items():
        cut = ELITE_HP_RATIO * (_median([float(x) for x in hps]) or 0)
        by_level[lv] = [x for x in hps if x < cut] if len(hps) >= HP_TYPICAL_MIN else hps
    out = []
    for rowid, _t, _npc, lv, hp, _rec in rows:
        peers = by_level.get(lv) or []
        typical = _median([float(x) for x in peers]) if len(peers) >= HP_TYPICAL_MIN else None
        ratio = _ratio(hp, typical, 2) if hp else None
        if rowid in rank:
            got = rank[rowid]
        elif ratio is not None:
            got = ("elite" if ratio >= ELITE_HP_RATIO else "normal", "inferred from health")
        else:
            got = ("unknown", "no max health in the log" if not hp else
                   f"fewer than {HP_TYPICAL_MIN} normal creatures of level {lv} fought outside instances")
        out.append((*got, ratio, typical, len(peers) if lv else None, rowid))
    db.executemany("UPDATE fight_creatures SET rank = ?, rank_basis = ?, hp_ratio = ?, hp_typical = ?, "
                   "hp_typical_n = ? WHERE rowid = ?", out)


def _fight_context(db) -> None:
    """CONTEXT_COLS of every fight, what makes it comparable with another
    (wowstats.fightmix): the seconds since the fight before in its login
    span; grouped, by the combat log (a party or raid member in the fight)
    then the Recorder (its group record in force); the elites and the ranks
    nobody knows; the creatures' level against the character's; the
    creatures someone else had hurt before the player's first line on them;
    the player's auras on self and on the creatures; matched."""
    party = {t for (t,) in db.execute("SELECT DISTINCT fight_t FROM fight_players "
                                      "WHERE affiliation IN ('party', 'raid')")}
    crs: dict[float, list] = {}
    for row in db.execute("SELECT fight_t, level, died, rank, hp_first, hp_max FROM fight_creatures"):
        crs.setdefault(row[0], []).append(row[1:])
    auras = {(t, u): n for t, u, n in db.execute("SELECT fight_t, on_unit, COUNT(*) FROM fight_auras "
                                                  "GROUP BY fight_t, on_unit")}
    casts: dict[float, list] = {}
    for t, sid, name in db.execute("SELECT fight_t, spell_id, spell FROM fight_spells WHERE by = 'player' "
                                   "AND casts > 0 AND spell_id > 0"):
        casts.setdefault(t, []).append((sid, name))
    cols = ["t", "t_end", "session_id", "level", "detail", "creatures", "hp_start_pct", "pet_present",
            "pet_hp_start_pct"]
    fights = [dict(zip(cols, r, strict=True)) for r in db.execute(f"SELECT {', '.join(cols)} FROM fights ORDER BY t")]
    out, prev = [], None
    for f in fights:
        t, full = f["t"], f["detail"] == "full"
        gap = (round(max(0.0, t - prev["t_end"]), 1) if prev is not None and f["session_id"] is not None
               and prev["session_id"] == f["session_id"] else None)
        prev = f
        size = _group_size_at(db, t, f["session_id"])
        if t in party:
            grouped, gb = 1, "combatlog"
        elif size is not None:
            grouped, gb = int(size > 0), "recorder"
        elif full:
            grouped, gb = 0, "combatlog: no party or raid member in the fight, no group record in force"
        else:
            grouped, gb = None, "older reader: no player list, and no group record of the Recorder in force"
        rows = crs.get(t, [])
        elites = sum(1 for c in rows if c[2] in fightmix.ELITE_RANKS) if full else None
        unknown = sum(1 for c in rows if c[2] in (None, "unknown")) if full else None
        died = [c[0] - f["level"] for c in rows if c[1] and c[0] is not None and f["level"] is not None]
        every = [c[0] - f["level"] for c in rows if c[0] is not None and f["level"] is not None]
        gaps = died or every
        why = (None if gaps else "no level of the character at the fight" if f["level"] is None else
               "older reader: no creature rows" if not full else "no line of the fight gave a creature's level")
        lg = round(sum(gaps) / len(gaps), 1) if gaps else None
        hurt = ([c for c in rows if c[3] is not None and c[4]] if full else [])
        state = any(c[3] is not None for c in rows)
        f.update(grouped=grouped, elites=elites, ranks_unknown=unknown, level_gap=lg)
        out.append((gap, grouped, gb, elites, unknown, lg, min(every) if every else None,
                    max(every) if every else None, fightmix.band(lg), why,
                    sum(1 for c in hurt if c[3] < c[4]) if state else None, _creature_hp(rows),
                    auras.get((t, "self"), 0) if full else None, auras.get((t, "target"), 0) if full else None,
                    *_long_cooldown(casts.get(t, []), full),
                    int(fightmix.unmatched_why(f) is None), fightmix.unmatched_why(f), t))
    db.executemany(f"UPDATE fights SET {', '.join(c + ' = ?' for c in CONTEXT_COLS)} WHERE t = ?", out)


def _heal_raw(r: dict) -> list:
    """HEAL_COLS of one fight, NULL when its reader didn't read them."""
    if "heal_self" not in r:
        return [None] * len(HEAL_COLS)
    ids = [i for i in r.get("heal_spells") or [] if isinstance(i, int)]
    return [_int(r.get("heal_self")) or 0, _int(r.get("overheal_self")) or 0, _int(r.get("heal_pet")) or 0,
            json.dumps(ids) if ids else None, _int(r.get("absorb_own")) or 0, _int(r.get("aoe_damage")) or 0,
            _int(r.get("heal_before")), _int(r.get("overheal_before")), _int(r.get("heal_before_cost"))]


def _fight_pace(db) -> None:
    """PACE_COLS of every fight (wowstats.fightmix holds the rules): the
    healing it did for others and got from them, its pure heal casts, its
    role in a group; its area damage share; its pull band; its chain (fights
    with at most CHAIN_GAP_S between them in one login span), its place in
    it, and for a chain's last fight why it ended: died, low health, low
    power (a reserve power), each under the median its level's chained
    pulls started with (a fight that followed another without a stop), or ready
    (ready_stop, with the stop's seconds: it ended ready and stopped; travel
    or a choice, not a claim that it should have pulled)."""
    from statistics import median

    pure: dict = {}
    for t, sid, casts, dmg in db.execute("SELECT fight_t, spell_id, casts, damage FROM fight_spells "
                                          "WHERE by = 'player' AND casts > 0"):
        pure.setdefault(t, []).append((sid, casts, dmg))
    cols = ["t", "session_id", "level", "detail", "creatures", "grouped", "damage", "damage_pet", "heal_done",
            "heal_taken", "heal_self", "heal_pet", "heal_spells", "aoe_damage", "gap_before_s", "hp_start_pct",
            "hp_end_pct", "power_type", "power_type_end", "power_start_pct", "power_end_pct", "deaths"]
    fights = [dict(zip(cols, r, strict=True)) for r in db.execute(f"SELECT {', '.join(cols)} FROM fights ORDER BY t")]
    chains, cur = [], []
    for f in fights:
        if f["session_id"] is None:  # no login span: its gaps are unknown, so is its chain
            continue
        if cur and (f["gap_before_s"] is None or f["gap_before_s"] > fightmix.CHAIN_GAP_S):
            chains.append(cur)
            cur = []
        cur.append(f)
    if cur:
        chains.append(cur)
    # What the level's chained pulls (a fight that followed another without a
    # stop) started with: the health and power the character chains on.
    at: dict = {}
    for chain in chains:
        for f in chain[1:]:
            at.setdefault(f["level"], []).append(f)

    def med(fs: list, k: str):
        v = [f[k] for f in fs if f[k] is not None]
        return median(v) if v else None

    ready = {lv: (med(fs, "hp_start_pct"), med(fs, "power_start_pct")) for lv, fs in at.items()}
    out = []
    where = {f["t"]: (i, pos) for i, chain in enumerate(chains) for pos, f in enumerate(chain, 1)}
    for f in fights:
        if f["t"] not in where:
            chains.append([f])
    for i, chain in enumerate(chains):
        nxt = chains[i + 1][0] if i + 1 < len(chains) else None
        for pos, f in enumerate(chain, 1):
            spanned = f["t"] in where
            heal = f["heal_self"] is not None
            own = (f["damage"] or 0) - (f["damage_pet"] or 0)
            group = max(0, (f["heal_done"] or 0) - f["heal_self"] - f["heal_pet"]) if heal else None
            share = _ratio(group, group + own, 2) if heal and f["grouped"] and group + own else None
            ids = set(json.loads(f["heal_spells"])) if f["heal_spells"] else set()
            casts = sum(c for s, c, d in pure.get(f["t"], []) if s in ids and not d) if heal else None
            aoe = _ratio(f["aoe_damage"], own, 2) if heal and own else None
            why = stop = stop_s = cwhy = None
            if not spanned:
                cwhy = "no login span: the gap before and after it is unknown"
            elif pos == len(chain):
                level_ready = ready.get(f["level"], (None, None))
                why, stop = fightmix.chain_end(f, level_ready), 0
                if why is None:
                    stop = None
                    cwhy = ("no chained pull at its level to judge readiness against" if level_ready[0] is None
                            else "no state of the player at the fight's end")
                elif why == "ready" and nxt is not None and nxt["session_id"] == f["session_id"] \
                        and nxt["gap_before_s"] is not None:
                    stop, stop_s = 1, nxt["gap_before_s"]
                elif why == "ready":
                    why = "end of the login span"
            out.append((group, max(0, (f["heal_taken"] or 0) - f["heal_self"]) if heal else None, casts, share,
                        None if share is None else "healer" if share >= fightmix.HEALER_SHARE else "damage",
                        aoe, None if aoe is None else int(aoe >= fightmix.AOE_PULL_SHARE),
                        fightmix.pull_band(f["creatures"]), *((chain[0]["t"], pos, len(chain)) if spanned
                                                              else (None, None, None)),
                        why, stop, stop_s, cwhy, f["t"]))
    db.executemany(f"UPDATE fights SET {', '.join(c + ' = ?' for c in PACE_COLS)} WHERE t = ?", out)


def _long_cooldown(casts: list, full: bool) -> tuple:
    """long_cooldown, long_cooldowns, long_cooldown_why of a fight (fightmix.long_cooldowns)."""
    if not full:
        return None, None, "older reader: no spell rows"
    flag, names, why = fightmix.long_cooldowns(casts)
    return flag, json.dumps(names, ensure_ascii=False) if names else None, why


def _creature_hp(rows: list) -> float | None:
    """The mean max health of a fight's creatures that died, else of all of
    them; rows: (level, died, rank, hp_first, hp_max)."""
    tops = [c[4] for c in rows if c[1] and c[4]] or [c[4] for c in rows if c[4]]
    return round(sum(tops) / len(tops), 1) if tops else None


def _group_size_at(db, t: float, session_id) -> int | None:
    """The size the Recorder's group record in force at t in its login span
    gives (as the timeline's group_size: 0 solo, else the others in the
    party or the raid's size); None before the span's first group record."""
    if session_id is None:
        return None
    row = db.execute(GROUP_AT, (session_id, t)).fetchone()
    return _int(row[0]) if row else None


GROUP_AT = ("SELECT json_extract(extra, '$.size') FROM records WHERE kind = 'group' AND session_id = ? AND t <= ? "
            "ORDER BY t DESC LIMIT 1")


# kill_speed's mix: fightmix.tally's counts per row, so a share over many
# rows is a ratio of sums (the semantic layer's kill_speed_* mix measures).
MIX_COUNTS = ("n", "gap_n", "gap_sum", "below_n", "at_n", "above_n", "pull_n", "pull_sum", "multi_n",
              "elite_known_n", "elite_n", "grouped_known_n", "grouped_n", "hp_n", "hp_sum", "pet_known_n", "pet_n")


DEATH_MATCH_S = 5


def _death_fights(db) -> None:
    pairs = db.execute("SELECT r.rec_id, r.t, r.zone, d.rowid, d.t, d.fight_t, d.last_kind, d.last_npc_id, "
                       "d.last_name, d.sources FROM fight_deaths d JOIN records r ON r.kind='death' "
                       "AND r.t BETWEEN d.t - ? AND d.t + ? ORDER BY ABS(d.t-r.t), r.t, d.t, r.rec_id, d.rowid",
                       (DEATH_MATCH_S, DEATH_MATCH_S)).fetchall()
    if not pairs:
        return
    dungeons = forever.instance_areas("dungeon")
    seen_rec, seen_log = set(), set()
    for rec, rt, zone, log_id, dt, ft, kind, npc, name, sources in pairs:
        if rec in seen_rec or log_id in seen_log:
            continue
        seen_rec.add(rec)
        seen_log.add(log_id)
        mobs = db.execute("SELECT npc_id, name, level, damage_to_me FROM fight_creatures WHERE fight_t=? "
                          "ORDER BY damage_to_me DESC, idx", (ft,)).fetchall()
        hit = [(i, n) for i, n, _, damage in mobs if damage and damage > 0]
        level = next((lv for i, _, lv, _ in mobs if i == npc and lv is not None), None)
        recent = {x["npc"] for x in _dicts(sources) if x.get("kind") == "creature" and x.get("npc")}
        # One fight_creatures row per creature instance: ten Cleft Scorpids are ten attackers, not one id
        # (the eval of 2026-12-09 read an Uldaman swarm of 11 as 2).
        attackers = len(hit) if ft is not None else len(recent)
        area = forever.area_id(zone)
        dungeon = dungeons.get(str(area))
        boss_id = boss_name = fight_kind = None
        if dungeon:
            bosses = dungeon.get("bosses") or []
            for i, n in hit:
                label = forever.npc_name(i) or n
                if label in bosses:
                    boss_id, boss_name = i, label
                    break
            fight_kind = "trash" if hit and all(forever.npc_name(i) for i, _ in hit) else "unknown"
            if boss_name:
                fight_kind = "boss"
        db.execute("INSERT INTO death_fights VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (rt, dt, ft, kind, npc, name, level, attackers or None, len(recent) or None,
                    area if dungeon else None, boss_id, boss_name, fight_kind))
        if kind == "creature" and npc:
            db.execute("UPDATE records SET npc_id=?, npc_level=? WHERE rec_id=? AND npc_id IS NULL", (npc, level, rec))


def _fight_measures(db) -> None:
    """fight_measures: the fights at the newest level with any, as the
    semantic layer counts them (sem_pulls' combatlog gaps, damage_sources'
    hits), melee swings alone. A gap is read within a login span, else,
    without the Recorder's spans, within one combat log file, else between
    any two fights (a gap over 300 s is a break either way): the combat log
    alone prices the effects."""
    lv = db.execute("SELECT MAX(level) FROM fights WHERE dur_s > 0").fetchone()[0]
    if lv is None:
        return
    n, secs = db.execute("SELECT COUNT(*), SUM(dur_s) FROM fights WHERE level = ? AND dur_s > 0", (lv,)).fetchone()
    gap, in_fight = db.execute(
        "SELECT SUM(CASE WHEN gap IS NOT NULL AND MAX(0, gap) <= 300 THEN MAX(0, gap) END), SUM(dur_s) FROM ("
        "SELECT level, dur_s, LEAD(t) OVER (PARTITION BY CASE WHEN session_id IS NOT NULL THEN 's' || session_id "
        "ELSE 'l' || COALESCE(log_start_t, 0) END ORDER BY t) - t_end AS gap FROM fights) WHERE level = ?",
        (lv,)).fetchone()
    hits, dmg = db.execute(
        "SELECT SUM(d.hits), SUM(d.damage) FROM fight_damage_sources d JOIN fights f ON f.t = d.fight_t "
        "WHERE f.level = ? AND f.dur_s > 0 AND d.spell_id = 0", (lv,)).fetchone()
    secs_d = db.execute("SELECT SUM(dur_s) FROM fights WHERE level = ? AND dur_s > 0 AND detail = 'full'",
                        (lv,)).fetchone()[0]
    mean = secs / n
    db.execute("INSERT INTO fight_measures VALUES (?,?,?,?,?,?,?)", (
        lv, n, round(mean, 2),
        round(mean * (gap + in_fight) / in_fight, 2) if gap is not None and in_fight else None,
        hits or 0, round(hits / secs_d, 4) if hits and secs_d else None,
        round(dmg / hits, 2) if hits and dmg else None))


def _kill_speed(db) -> None:
    """Seconds per kill, one row per login span and level: from the combat
    log's fights where that span and level has any (basis combatlog: fight
    seconds over the kills in them), else from the Recorder (basis recorder:
    seconds in combat over the kill records that paid XP, the kills the
    fights count: a third of the records paid nothing on real data), both
    outside instances: inside one the group's kills mostly carry no XP line,
    so a dungeon level read 239 s a kill where Polestar's count gave 16
    (semantic check 2026-11-29). Fights outside any span the Recorder saw
    are one row per level with no session_id. Each row carries its mix
    (fightmix.tally): over its fights, else over its paid kills as the
    Recorder sees them (the creature's level and rank from the kill record,
    grouped from the group record in force; no pull size, no health)."""
    cols = ["session_id", "level", "creatures", "elites", "ranks_unknown", "level_gap", "grouped", "hp_start_pct",
            "pet_present"]
    by: dict[tuple, list[dict]] = {}
    for r in db.execute(f"SELECT {', '.join(cols)} FROM fights"):
        f = dict(zip(cols, r, strict=True))
        by.setdefault((f["session_id"], f["level"]), []).append(f)

    def counts(rows, basis):
        t = fightmix.tally(rows)
        return (basis, *(t[k] for k in MIX_COUNTS))

    out = []
    have = set()
    for sid, lv, t, secs, kills, n in db.execute(
            "SELECT session_id, level, MIN(t), SUM(dur_s), SUM(kills), COUNT(*) FROM fights "
            "GROUP BY session_id, level").fetchall():
        have.add((sid, lv))
        out.append((sid, lv, t, _iso(t, B.TZ), "combatlog", secs, kills, n, secs / kills if kills else None,
                    *counts(by.get((sid, lv), []), "combatlog")))
    combat = {(sid, lv): (t, s) for sid, lv, t, s in db.execute(
        "SELECT session_id, level, MIN(t0), SUM(dur_s) FROM timeline WHERE combat = 1 AND session_id IS NOT NULL "
        "AND instance IS NULL GROUP BY session_id, level").fetchall()}
    paid: dict[tuple, list] = {}
    for sid, lv, kt, npc_lv, cls, size in db.execute(
            "SELECT r.session_id, r.level, r.t, r.npc_level, json_extract(r.extra, '$.classification'), "
            "(SELECT json_extract(g.extra, '$.size') FROM records g WHERE g.kind = 'group' AND g.session_id = "
            "r.session_id AND g.t <= r.t ORDER BY g.t DESC LIMIT 1) FROM records r WHERE r.kind = 'kill' "
            "AND r.xp_reward > 0 AND r.session_id IS NOT NULL AND (SELECT CASE WHEN r.t <= tl.t1 "
            "THEN tl.instance END FROM timeline tl WHERE tl.t0 < r.t ORDER BY tl.t0 DESC LIMIT 1) IS NULL "
            "ORDER BY r.t").fetchall():
        rank = RANKS.get(cls)
        paid.setdefault((sid, lv), []).append(
            {"t": kt, "level_gap": npc_lv - lv if npc_lv is not None and lv is not None else None,
             "elites": None if rank is None else int(rank in fightmix.ELITE_RANKS),
             "grouped": None if _int(size) is None else int(_int(size) > 0)})
    for key in sorted(set(combat) | set(paid), key=lambda k: (k[0], k[1] if k[1] is not None else -1)):
        if key in have:
            continue
        # Paid kills with no combat interval: the Recorder's combat records
        # are missing there (a kill never takes 0 s), so the seconds are
        # unknown, never 0.
        (t1, secs), kl = combat.get(key, (None, None)), paid.get(key, [])
        t = min(x for x in (t1, kl[0]["t"] if kl else None) if x is not None)
        k = len(kl)
        out.append((key[0], key[1], t, _iso(t, B.TZ), "recorder", secs, k, None,
                    secs / k if k and secs is not None else None, *counts(kl, "recorder")))
    db.executemany(f"INSERT INTO kill_speed VALUES ({','.join('?' * (10 + len(MIX_COUNTS)))})", out)
