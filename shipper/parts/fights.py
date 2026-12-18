from __future__ import annotations

import json

from .combatlog import (
    AFFIL_MINE,
    ANSWER_S,
    AOE_INSTANT_S,
    AURA_LIST_S,
    CAST_LEAD_S,
    CL_AURAS,
    CL_BLOCKS,
    CL_DAMAGE,
    CL_MOB,
    CL_PET_GUID,
    CONTROL_PLAYER,
    DEATH_S,
    FIGHT_GAP_S,
    FIGHT_PAUSE_S,
    FIGHT_READER,
    FIGHT_REV,
    NEAR_MAX,
    NEAR_S,
    OWN,
    SEEN_MAX,
    SEEN_S,
    TYPE_MASK,
    TYPE_PLAYER,
    ZERO_GUID,
    _flags,
    cl_damage,
    cl_finisher,
    cl_keep,
    cl_layout,
    cl_player,
    cl_power,
    cl_standard,
    cl_unit,
)
from .events import Out, iso, name_refused, nfc


def fight_grew(f: dict) -> None:
    """A line went into the fight: it is (again) to be sent, and its rev,
    the lines it holds, says which of two copies of it is the more complete
    (the server keeps the highest rev of a source_id, docs/contract.md)."""
    f["sent"], f["rev"] = False, f.get("rev", 0) + 1


def _token(guid: str, flags: int) -> str:
    """Who a source is, in the state: a player's or a pet's own GUID (the
    owner is looked up when the fight is sent), `npc` for anything else."""
    return guid if guid.startswith("Player-") or flags & CONTROL_PLAYER or guid.startswith("Pet-") else "npc"


def fight_seen(x: dict, cols: list[str], src: int, dst: int, t: float) -> None:
    """The other players this line names, by GUID (their name as the log
    writes it and their flags), on the PC only: a fight names its players
    from here. Forgotten after SEEN_S seconds without a line."""
    who = x.setdefault("who", {})
    for guid, name, flags in ((cols[0], cols[1], src), (cols[4], cols[5], dst)):
        if guid.startswith("Player-") and not flags & AFFIL_MINE:
            who[guid] = [name, flags, t]
    if x.get("tick") != (tick := int(t // 60)):
        x["tick"] = tick
        for k in [k for k, v in who.items() if t - v[2] > SEEN_S]:
            del who[k]
        for k in list(who)[:max(0, len(who) - SEEN_MAX)]:
            del who[k]
        owners = x.get("owners") or {}
        for k in [k for k, v in owners.items() if t - v[1] > SEEN_S]:
            del owners[k]
        near = x.get("near") or {}
        for k in [k for k, v in near.items() if t - v[0] > NEAR_S]:
            del near[k]
        casts = x.get("casts") or []
        casts[:] = [c for c in casts if t - c[0] <= CAST_LEAD_S]


def fight_block(f: dict | None, x: dict, block, cols: list[str], src: int, dst: int, t: float,
                took: int = 0) -> bool:
    """What an advanced block says: a pet's owner (kept on the PC); the
    player's health and power, kept on the PC as the last seen (x["me"]: the
    pull's, when a fight opens within CAST_LEAD_S of it); and with a fight
    open the player's lowest health, first and last state, a creature's
    health at its first line, its power and max health, an opponent's max
    health. `took`: the damage of a damage line onto the block's unit: the
    block is written after it lands, so the unit's health before the line
    is its health plus that. True when the fight took something from it."""
    if block is None:
        return False
    unit, owner, hp, top, power = block
    if owner != ZERO_GUID and owner.startswith("Player-"):
        x.setdefault("owners", {})[unit] = [owner, t]
    before = min(top, hp + took) if unit == cols[4] else hp
    mine = (unit == cols[0] and src & OWN == OWN) or (unit == cols[4] and dst & OWN == OWN)
    if mine:
        power = cl_keep((x.get("me") or [None] * 4)[3], power)
        x["me"] = [t, hp, top, power]
    pet = (unit == cols[0] and _own_unit(src)) or (unit == cols[4] and _own_unit(dst))
    if pet:
        seen = x.setdefault("pets", {})
        power = cl_keep((seen.pop(unit, None) or [None] * 4)[3], power)
        seen[unit] = [t, hp, top, power]
        for k in list(seen)[:max(0, len(seen) - 8)]:
            del seen[k]
    if f is None:
        return False
    if pet:
        p = fight_pet(f, x, unit, cols[1] if unit == cols[0] else cols[5], t)
        p["s0"] = p["s0"] or [t, before, top, power]
        p["s1"] = [t, hp, top, power]
        p["lo"] = hp if p["lo"] is None else min(p["lo"], hp)
        return True
    if mine:
        if f["hp"] is None or hp < f["hp"][0]:
            f["hp"] = [hp, top, t]
        if f["me0"] is None:
            f["me0"] = [t, before, top, power]
        f["me1"] = [t, hp, top, power]
        return True
    u = f["u"].get(unit)
    if u is None:
        return False
    grew = "h0" not in u or u.get("hp") != top
    u.setdefault("h0", before)
    u.setdefault("pw", power)
    u["hp"] = top
    return grew


def _own_unit(flags: int) -> bool:
    """A unit of the player's that is not the player: a pet, a guardian, a
    totem, a charmed creature (the log's flags: affiliation mine, type not
    player)."""
    return bool(flags & AFFIL_MINE) and flags & TYPE_MASK != TYPE_PLAYER


def fight_pet(f: dict, x: dict, guid: str, name: str, t: float) -> dict:
    """The fight's record of one of the player's own units, by GUID, on the
    PC only: damage dealt and taken, its state at the pull (its last line
    before, CAST_LEAD_S at most, else its first in the fight), its last, its
    lowest health, its death."""
    p = f["pets"].get(guid)
    if p is None:
        before = (x.get("pets") or {}).get(guid)
        p = f["pets"][guid] = {"n": name, "d": 0, "tk": 0, "lo": None, "s1": None, "died": False,
                               "s0": before if before and t - before[0] <= CAST_LEAD_S else None}
    return p


def fight_unit(f: dict, x: dict, guid: str, name: str, flags: int) -> dict:
    """The fight's record of a unit the player fights (a creature, a player, a
    player's pet or guardian: `pc`), by GUID, on the PC only. What others
    did to it in the NEAR_S seconds before comes with it."""
    u = f["u"].get(guid)
    if u is None:
        u = f["u"][guid] = {"n": name, "d": 0, "o": 0, "tk": 0, "by": {}}
        if not CL_MOB.fullmatch(guid) or flags & CONTROL_PLAYER:
            u["pc"] = 1
        near = (x.get("near") or {}).pop(guid, None)
        if near:
            u["o"], u["by"] = near[1], near[2]
    return u


def fight_player(f: dict, x: dict, guid: str) -> dict:
    """The fight's record of another player, by GUID: the name and flags the
    log gave them last."""
    p = f["pl"].get(guid)
    seen = (x.get("who") or {}).get(guid)
    if p is None:
        p = f["pl"][guid] = {"n": None, "fl": 0}
    if seen:
        p["n"], p["fl"] = seen[0], seen[1]
    return p


def fight_casts(f: dict, x: dict, upto: float) -> None:
    """The player's casts not yet in a fight, up to `upto`, into this one: those from
    CAST_LEAD_S before its first damage on."""
    keep = []
    for c in x.get("casts") or []:
        t, spell, name, hostile, points = c[:5]
        if t > upto:
            keep.append(c)
        elif t >= f["start"] - CAST_LEAD_S:
            s = f["sp"].setdefault(f"m{spell}", [name, 0, 0, 0, 0, 0, 0])
            s[5] += 1
            if points:
                s[6] += points
                fin = f.setdefault("fin", [0, 0])
                fin[0], fin[1] = fin[0] + 1, fin[1] + points
            if hostile and f["op"] is None:
                f["op"] = [spell, name]
            if len(c) > 5 and c[5]:
                f["aim"] = 1  # a cast with no target (a trap, Consecration, Volley): its damage has other ids
            fight_grew(f)
    x["casts"] = keep


def fight_aura(f: dict | None, x: dict, event: str, cols: list[str], src: int, dst: int, t: float) -> None:
    """An aura on the player (any source) or by the player on another unit: when it went
    up and down. One the log first mentions by a refresh, a dose or its
    removal was up since the log began (x["seg"])."""
    if len(cols) < 12:
        return
    if dst & OWN == OWN:
        on = "S"
    elif src & OWN == OWN and not dst & AFFIL_MINE:
        on = cols[4]
    else:
        return
    auras = x.setdefault("auras", {})
    key = f"{on}|{cols[8]}"
    if on == "S" and event == "SPELL_AURA_APPLIED" and t - x.get("seg", t - AURA_LIST_S - 1) <= AURA_LIST_S:
        x["listed"] = 1
    if key not in auras:
        if event != "SPELL_AURA_APPLIED":
            since = x.get("seg", t)
            if on == "S":
                (f["late"] if f else x.setdefault("late", [])).append([cols[8], cols[9]])
                if f:
                    fight_grew(f)
        else:
            since = t
        auras[key] = [cols[9], since]
        for k in list(auras)[:max(0, len(auras) - NEAR_MAX)]:
            del auras[k]
    if event == "SPELL_AURA_REMOVED":
        name, since = auras.pop(key)
        if f:
            f["au"].append([on, cols[8], name, since, t])
            fight_grew(f)


def fight_hit(x: dict, hit: list) -> None:
    """A hit on the player, kept DEATH_S seconds whether a fight is open or
    not: what a death says hit the player before it."""
    x["rc"] = [h for h in x.get("rc") or [] if hit[0] - h[0] <= DEATH_S] + [hit]


def fight_on(f: dict, guid: str, t: float) -> None:
    """A line at `t` between the player and the unit `guid` that is no
    damage: when that unit is one of the fight's and not dead, the fight is
    still on at `t` (the rule in the header). Its end stays the last damage."""
    u = f["u"].get(guid)
    if u is not None and "t1" not in u:
        f["live"] = t


def fight_open(fs: dict, x: dict, char: str | None, t: float) -> dict:
    f = fs["fight"] = {"char": char, "start": t, "end": t, "zone": fs.get("zone"), "layout": fs.get("layout"),
                       "damage": 0,
                       "damage_pet": 0, "overkill": 0, "taken": 0, "hits": 0, "active": 0.0, "last_hit": None,
                       "unparsed": 0, "mobs": {}, "kills": {}, "levels": {},
                       # the detail: units fought, spells, damage taken, other players, closed auras, the last
                       # seconds' hits on the player, the player's deaths, the lowest health, the opener
                       "u": {}, "sp": {}, "tk": {}, "pl": {}, "au": [], "dth": [], "late": x.pop("late", []),
                       "abs": 0, "ht": 0, "oht": 0, "hd": 0, "ohd": 0, "hp": None, "op": None,
                       # the player's state: at the pull (the last line before it, CAST_LEAD_S at most), then
                       # the last line of the fight that describes the player
                       "me0": me if (me := x.get("me")) and t - me[0] <= CAST_LEAD_S else None, "me1": None,
                       "pets": {}, "gap": fight_gap(x)}
    return f


def fight_gap(x: dict) -> list:
    """The player's heals on itself since the last fight: [effective, overheal,
    the power its healing casts cost], then forgotten."""
    g = x.pop("gap", None) or [0, 0]
    spent = x.pop("gap_cast", None) or {}
    healed = set(x.pop("gap_heal_spells", None) or [])
    return [g[0], g[1], sum(c for s, c in spent.items() if s in healed)]


def fight_aoe(f: dict, spell: str | None = None, unit: str = "", n: int = 0, t: float = 0.0) -> None:
    """An own hit of `spell` on `unit` at `t`: with the spell's last instant
    when within AOE_INSTANT_S of it, else that instant is done (its damage
    counts in aoe_damage when it hit 2 or more units). No spell: every
    instant is done (the fight is sent)."""
    inst = f.setdefault("inst", {})
    for k in [k for k, v in inst.items() if spell is None or (k == spell and t - v[0] > AOE_INSTANT_S)]:
        v = inst.pop(k)
        if len(v[1]) >= 2:
            f["aoe"] = f.get("aoe", 0) + v[2]
    if spell is None:
        return
    v = inst.setdefault(spell, [t, [], 0])
    if unit not in v[1]:
        v[1].append(unit)
    v[2] += n


def fight_upgrade(f: dict, x: dict) -> None:
    """A fight left open in the state by a shipper before FIGHT_READER 4: the
    keys that reader added, empty, so it closes and sends as a newer one."""
    f.update(me0=None, me1=None, pets={})
    for sp in f.get("sp", {}).values():
        sp.extend([0] * (7 - len(sp)))
    x["casts"] = [c if len(c) >= 5 else [*c, 0] for c in x.get("casts") or []]


def fight_line(fs: dict, char: str | None, event: str, cols: list[str], t: float, out: Out,
               known: frozenset | set = frozenset(), realm: str | None = None) -> None:
    """One combat log line into the open fight (fs["fight"]), closing and
    sending it first when the gap ran out. `known` and `realm`: the account's
    characters and the realm the log writes after them, which name the other
    players of a fight as the sightings do (cl_player)."""
    f = fs.get("fight")
    if f and "pets" not in f:
        fight_upgrade(f, fs.get("x") or {})
    if f and (t - max(f["end"], f.get("live", 0)) > FIGHT_GAP_S or event == "COMBAT_LOG_VERSION"
              or (f["char"] and char != f["char"])):
        fight_close(fs, out, known, realm)
        f = None
    if event == "COMBAT_LOG_VERSION":
        fs["advanced"] = cl_layout(cols)
        fs["layout"] = ",".join(cols[:3])
        fs["x"] = {"seg": t}  # a new log: nothing known of the auras, the pets or who is around
        return
    if not cl_standard(cols):
        return
    x = fs.setdefault("x", {})
    src, dst = _flags(cols[2]), _flags(cols[6])
    fight_seen(x, cols, src, dst, t)
    fight_struck(x, event, cols, src, dst, t)
    if event == "UNIT_DIED":
        if f is None and dst & OWN == OWN and char:  # no fight open: the gap ran out, or nothing but a fall
            lone = fight_open({"zone": fs.get("zone")}, {}, char, t)
            lone["dth"].append([t, [h for h in x.get("rc") or [] if t - h[0] <= DEATH_S]])
            death_send(lone, x, out, known, realm)
        fight_died(f, x, cols, dst, t)
    elif event in CL_DAMAGE:
        fight_damage(fs, f, x, char, event, cols, src, dst, t)
    elif fs.get("advanced") is not None:
        fight_other(f, x, event, cols, src, dst, t, fs["advanced"])


def fight_died(f: dict | None, x: dict, cols: list[str], dst: int, t: float) -> None:
    """A unit died: a creature of the fight is a kill of it, whoever landed
    the blow; the player's own death is kept with what hit the player last."""
    guid = cols[4]
    (x.get("near") or {}).pop(guid, None)
    auras = x.get("auras") or {}
    for key in [k for k in auras if k.startswith(guid + "|")]:
        name, since = auras.pop(key)
        if f:
            f["au"].append([guid, key.rpartition("|")[2], name, since, t])
    if not f:
        return
    grew = False
    if f["mobs"].get(guid) == 1:
        npc = CL_MOB.fullmatch(guid)[1]
        f["mobs"][guid] = 2
        f["kills"][npc] = f["kills"].get(npc, 0) + 1
        grew = True
    u = f["u"].get(guid)
    if u is not None and "t1" not in u:
        u["t1"] = t
        grew = True
    if dst & OWN == OWN:
        f["dth"].append([t, [h for h in x.get("rc") or [] if t - h[0] <= DEATH_S]])
        grew = True
    if _own_unit(dst) and guid in f["pets"]:
        f["pets"][guid]["died"] = True
        grew = True
    if grew:
        fight_grew(f)


def _swing_landed(f: dict | None, x: dict, cols: list[str], src: int, dst: int, t: float, advanced: int | None,
                  dealt: bool, taken: bool) -> None:
    """SWING_DAMAGE_LANDED: an own swing's target level (its damage is the
    SWING_DAMAGE's), and the state of the units it names."""
    event = "SWING_DAMAGE_LANDED"
    d = cl_damage(event, cols, advanced) if f and (dealt or taken) else None
    grew = False
    if d and dealt and d[3] and d[2] == cols[4] and CL_MOB.fullmatch(d[2]):
        f["levels"][str(d[3])] = f["levels"].get(str(d[3]), 0) + d[0] - d[1]
        if cols[4] in f["u"]:
            f["u"][cols[4]]["lv"] = d[3]
        grew = True
    if f and not dealt and not taken and _own_unit(dst) and not src & AFFIL_MINE:  # onto his pet: its state
        d = cl_damage(event, cols, advanced)
        grew = fight_block(f, x, cl_unit(cols, 8, advanced), cols, src, dst, t, d[0] - d[1] if d else 0)
    if f and (dealt or taken) and fight_block(f, x, cl_unit(cols, 8, advanced), cols, src, dst, t,
                                              d[0] - d[1] if d else 0):
        grew = True
    if grew:
        fight_grew(f)


def _onto_pet(f: dict, x: dict, event: str, cols: list[str], src: int, dst: int, t: float,
              advanced: int | None) -> None:
    """Someone's damage onto the player's pet: its part of what was taken."""
    d = cl_damage(event, cols, advanced)
    if d is not None:
        p = fight_pet(f, x, cols[4], cols[5], t)
        p["tk"] += d[0] - d[1]
        fight_block(f, x, cl_unit(cols, CL_DAMAGE[event], advanced), cols, src, dst, t, d[0] - d[1])
        fight_on(f, cols[0], t)
        fight_grew(f)


def _others_on_unit(f: dict, x: dict, u: dict, event: str, cols: list[str], token: str, d: tuple,
                    advanced: int | None) -> None:
    """Someone else's damage on a unit of the fight."""
    u["o"] += d[0] - d[1]
    u["by"][token] = u["by"].get(token, 0) + d[0] - d[1]
    if cols[CL_DAMAGE[event] + advanced + 2] != "-1":
        u["kb"] = token
    if token.startswith("Player-"):
        fight_player(f, x, token)
    if d[3] and d[2] == cols[4]:
        u["lv"] = d[3]
    fight_grew(f)


def _near(x: dict, cols: list[str], token: str, d: tuple, t: float) -> None:
    """Damage on a creature the player may fight next: kept NEAR_S seconds,
    the newest NEAR_MAX."""
    near = x.setdefault("near", {})
    n = near.get(cols[4]) or [t, 0, {}]
    n[0], n[1] = t, n[1] + d[0] - d[1]
    n[2][token] = n[2].get(token, 0) + d[0] - d[1]
    near.pop(cols[4], None)
    near[cols[4]] = n
    for k in list(near)[:max(0, len(near) - NEAR_MAX)]:
        del near[k]


def _others_damage(f: dict | None, x: dict, event: str, cols: list[str], src: int, dst: int, t: float,
                   advanced: int | None) -> None:
    """A damage line neither dealt nor taken by the player."""
    if f and _own_unit(dst) and not src & AFFIL_MINE:
        _onto_pet(f, x, event, cols, src, dst, t, advanced)
        return
    if src & AFFIL_MINE or dst & AFFIL_MINE:
        return  # onto one of the player's own units
    d = cl_damage(event, cols, advanced)
    if d is None:
        return
    token = _token(cols[0], src)
    u = f["u"].get(cols[4]) if f else None
    fight_block(f if u is not None else None, x, cl_unit(cols, CL_DAMAGE[event], advanced), cols, src, dst, t,
                d[0] - d[1])
    if u is not None:
        _others_on_unit(f, x, u, event, cols, token, d, advanced)
    elif CL_MOB.fullmatch(cols[4]):
        _near(x, cols, token, d, t)


def _own_line(fs: dict, f: dict | None, x: dict, char: str | None, t: float) -> dict:
    """The fight a line of the player's own opens or extends."""
    if f is None:
        f = fight_open(fs, x, char, t)
    # A pet's line can open a fight before a line names the player (several
    # characters on the account): the fight is the next one named's.
    f["char"] = f["char"] or char
    f["end"] = t
    fight_grew(f)
    fight_casts(f, x, t)
    return f


def _hit_counted(fs: dict, f: dict, cols: list[str], t: float, dealt: bool) -> None:
    fs["damage_lines"] = fs.get("damage_lines", 0) + 1
    if dealt:
        f["hits"] += 1
        if f["last_hit"] is not None:
            f["active"] += min(t - f["last_hit"], FIGHT_PAUSE_S)
        f["last_hit"] = t
        if CL_MOB.fullmatch(cols[4]) and cols[4] not in f["mobs"]:
            f["mobs"][cols[4]] = 1  # a creature's GUID, kept in the state only until the fight closes


def _damage_taken(f: dict, x: dict, cols: list[str], src: int, dst: int, t: float, d: tuple, spell: str,
                  name: str, block) -> None:
    amount, overkill, unit, level = d
    f["taken"] += amount - overkill
    u = fight_unit(f, x, cols[0], cols[1], src)
    u["tk"] += amount - overkill
    u.setdefault("a0", t)
    u["a1"] = t
    if level and unit == cols[0] and CL_MOB.fullmatch(unit):
        u["lv"] = level
    if cols[0].startswith("Player-"):
        fight_player(f, x, cols[0])
    m = None if "pc" in u else CL_MOB.fullmatch(cols[0])
    k = f"{'c' + m[1] if m else cols[0]}|{spell}"
    s = f["tk"].setdefault(k, [cols[1] if m else None, name, 0, 0])
    s[2] += amount - overkill
    s[3] += 1
    fight_hit(x, [t, "c" + m[1] if m else cols[0], cols[1] if m else None, spell, name, amount - overkill])
    fight_block(f, x, block, cols, src, dst, t, amount - overkill)


def _damage_dealt(f: dict, x: dict, event: str, cols: list[str], src: int, dst: int, t: float, d: tuple,
                  spell: str, name: str, block, advanced: int | None) -> None:
    amount, overkill, unit, level = d
    base = CL_DAMAGE[event]
    f["damage"] += amount - overkill
    f["overkill"] += overkill
    own = src & TYPE_MASK == TYPE_PLAYER
    if not own:
        f["damage_pet"] += amount - overkill
        fight_pet(f, x, cols[0], cols[1], t)["d"] += amount - overkill
    if level and unit == cols[4] and CL_MOB.fullmatch(unit):
        f["levels"][str(level)] = f["levels"].get(str(level), 0) + amount - overkill
    u = fight_unit(f, x, cols[4], cols[5], dst)
    u["d"] += amount - overkill
    u.setdefault("t0", t)
    if level and unit == cols[4] and CL_MOB.fullmatch(unit):
        u["lv"] = level
    if cols[base + advanced + 2] != "-1":
        u["kb"] = "me" if own else "pet"
    if cols[4].startswith("Player-"):
        fight_player(f, x, cols[4])
    # A damage shield's hit (Thorns, Retribution Aura, Spiked Shell: an aura
    # on the player or a pet that hits whoever strikes it) is its own row,
    # apart from what the player cast or swung: `by` shield.
    key = "s" if event == "DAMAGE_SHIELD" else "m" if own else "p"
    s = f["sp"].setdefault(f"{key}{spell}", [name, 0, 0, 0, 0, 0, 0])
    s[1] += amount - overkill
    s[2] += overkill
    s[3] += 1
    s[4] += cols[base + advanced + 7] == "1"
    if own and (event in ("SPELL_DAMAGE", "RANGE_DAMAGE") or event == "SPELL_PERIODIC_DAMAGE" and cols[-1] == "AOE"):
        fight_aoe(f, spell, cols[4], amount - overkill, t)
    if own and f["op"] is None and fight_act(f, x, event, spell, cols[4], t):
        f["op"] = [spell, name]
    fight_block(f, x, block, cols, src, dst, t, amount - overkill)


def fight_damage(fs: dict, f: dict | None, x: dict, char: str | None, event: str, cols: list[str],
                 src: int, dst: int, t: float) -> None:
    """A damage line: the player's own (dealt by the player or a pet, or taken)
    opens or extends the fight; anyone else's onto a unit of the fight is the
    others' part of it."""
    advanced = fs.get("advanced")
    dealt = bool(src & AFFIL_MINE) and not dst & AFFIL_MINE
    taken = (dst & OWN) == OWN and not src & AFFIL_MINE
    if event == "SWING_DAMAGE_LANDED":
        _swing_landed(f, x, cols, src, dst, t, advanced, dealt, taken)
        return
    if not (dealt or taken):
        _others_damage(f, x, event, cols, src, dst, t, advanced)
        return
    f = _own_line(fs, f, x, char, t)
    d = cl_damage(event, cols, advanced)
    _hit_counted(fs, f, cols, t, dealt)
    if d is None:
        f["unparsed"] += 1
        fs["unparsed"] = fs.get("unparsed", 0) + 1
        return
    base = CL_DAMAGE[event]
    spell, name = (cols[8], cols[9]) if base == 11 else ("0", "Melee")
    block = cl_unit(cols, base, advanced)
    if taken:
        _damage_taken(f, x, cols, src, dst, t, d, spell, name, block)
    else:
        _damage_dealt(f, x, event, cols, src, dst, t, d, spell, name, block, advanced)


def fight_act(f: dict, x: dict, event: str, spell: str, unit: str, t: float) -> bool:
    """An own damage line that is something the player did: a swing, a
    shot, a spell the player cast in this fight (a SPELL_CAST_SUCCESS read
    into it, fight_casts), or, after a cast with no target in the fight's
    cast window (a trap, Consecration, Volley: their hits carry other spell
    ids), a spell hit that answers no strike. An answer is a hit on a unit
    that struck the player in the ANSWER_S before (fight_struck): a damage
    shield, Lightning Shield, an on-hit proc. Never a DAMAGE_SHIELD line,
    nor a proc of the player's own swing (the swing's line comes first),
    nor a spell cast before the window."""
    if event in ("SWING_DAMAGE", "RANGE_DAMAGE"):
        return True
    if event not in ("SPELL_DAMAGE", "SPELL_PERIODIC_DAMAGE"):
        return False
    if (f["sp"].get(f"m{spell}") or [0] * 6)[5] > 0:
        return True
    struck = (x.get("struck") or {}).get(unit)
    return bool(f.get("aim")) and not (struck is not None and 0 <= t - struck <= ANSWER_S)


def fight_struck(x: dict, event: str, cols: list[str], src: int, dst: int, t: float) -> None:
    """A unit's attack on the player (a hit or a miss), kept ANSWER_S: what
    a damage shield or an on-hit proc answers (fight_act)."""
    if dst & OWN == OWN and not src & AFFIL_MINE and not event.startswith("DAMAGE_SHIELD") and (
            event in CL_DAMAGE or event == "SWING_DAMAGE_LANDED" or event.endswith("_MISSED")):
        struck = x.setdefault("struck", {})
        struck.pop(cols[0], None)
        struck[cols[0]] = t
        for k in [k for k, v in struck.items() if t - v > ANSWER_S]:
            del struck[k]


def _own_cast(f: dict | None, x: dict, cols: list[str], src: int, dst: int, t: float, at: int) -> None:
    """SPELL_CAST_SUCCESS by the player: the cast, and between fights what
    each spell cost, for the heals on the player (fight_gap)."""
    if src & OWN != OWN:
        return
    hostile = cols[4] != ZERO_GUID and not dst & AFFIL_MINE and bool(dst & 0x60)
    # a finisher: a cast whose cost spends combo points (the block's own cost column, cl_finisher)
    points = cl_finisher(cl_power(cols, at))
    x.setdefault("casts", []).append([t, cols[8], cols[9], hostile, points, cols[4] == ZERO_GUID])
    if f:
        fight_on(f, cols[4], t)
    else:
        main = next((r for r in cl_power(cols, at) or [] if r[0] != "combo_points"), None)
        spent = x.setdefault("gap_cast", {})
        spent[cols[8]] = spent.get(cols[8], 0) + (main[3] if main else 0)


def _heal_amounts(cols: list[str]) -> tuple[int, int] | None:
    """(healed, overhealed) of a heal line, None when its columns aren't numbers."""
    try:
        over = max(0, int(cols[32]))
        return max(0, int(cols[30]) - over), over
    except ValueError:
        return None


def _gap_heal(x: dict, heal: int, over: int, spell: str) -> None:
    """A heal on the player between fights."""
    g = x.setdefault("gap", [0, 0])
    g[0] += heal
    g[1] += over
    if spell not in (hs := x.setdefault("gap_heal_spells", [])):
        hs.append(spell)


def _fight_heal(f: dict, x: dict, cols: list[str], src: int, dst: int, heal: int, over: int) -> bool:
    """A heal during the fight, by or on the player; True when it grew the fight."""
    grew = False
    if src & OWN == OWN:
        if dst & OWN == OWN:
            f["hs"] = f.get("hs", 0) + heal
            f["ohs"] = f.get("ohs", 0) + over
        elif _own_unit(dst):
            f["hpet"] = f.get("hpet", 0) + heal
        if cols[8] not in (hsp := f.setdefault("hsp", [])):
            hsp.append(cols[8])
    if dst & OWN == OWN:
        f["ht"] += heal
        f["oht"] += over
        grew = True
        if cols[0].startswith("Player-") and not src & AFFIL_MINE:
            p = fight_player(f, x, cols[0])
            p["h2"] = p.get("h2", 0) + heal
    if src & OWN == OWN:
        f["hd"] += heal
        f["ohd"] += over
        grew = True
        if cols[4].startswith("Player-") and not dst & AFFIL_MINE:
            p = fight_player(f, x, cols[4])
            p["hf"] = p.get("hf", 0) + heal
    return grew


def _block_line(f: dict | None, x: dict, event: str, cols: list[str], src: int, dst: int, t: float,
                advanced: int, at: tuple[int, int]) -> None:
    """A line with an advanced block (CL_BLOCKS): a cast, a fall, a heal."""
    if len(cols) != at[1]:
        return
    grew = fight_block(f, x, cl_unit(cols, at[0], advanced), cols, src, dst, t)
    if event == "SPELL_CAST_SUCCESS":
        _own_cast(f, x, cols, src, dst, t, at[0])
    elif event == "ENVIRONMENTAL_DAMAGE":
        if dst & OWN == OWN and cols[28].isdigit():  # a fall opens no fight, and can still end the player
            fight_hit(x, [t, "env", cols[27], "0", cols[27], int(cols[28])])
            grew = f is not None
    elif f or src & OWN == OWN and dst & OWN == OWN:  # a heal: in the fight, or on the player between fights
        amounts = _heal_amounts(cols)
        if amounts is None:
            return
        if f:
            grew = _fight_heal(f, x, cols, src, dst, *amounts) or grew
        else:
            _gap_heal(x, *amounts, cols[8])
    if grew and f:
        fight_grew(f)


def _absorbed(f: dict, cols: list[str], dst: int, foe: str | None, t: float) -> None:
    if dst & OWN == OWN and len(cols) in (18, 21) and cols[-3].isdigit():
        f["abs"] += int(cols[-3])
        fight_grew(f)
    if len(cols) in (18, 21) and cols[-3].isdigit() and _flags(cols[-8]) & OWN == OWN:
        f["ao"] = f.get("ao", 0) + int(cols[-3])  # the player's own shield, on anyone
        fight_grew(f)
    if foe:
        fight_on(f, foe, t)


def _missed(f: dict, x: dict, cols: list[str], src: int, dst: int, foe: str | None, t: float) -> None:
    if dst & OWN == OWN and not src & AFFIL_MINE:
        u = fight_unit(f, x, cols[0], cols[1], src)  # an attack that did no damage is still an attacker
        u.setdefault("a0", t)
        u["a1"] = t
        if cols[0].startswith("Player-"):
            fight_player(f, x, cols[0])
        fight_grew(f)
    if foe and "EVADE" not in cols[8:12]:
        fight_on(f, foe, t)


def _foe(cols: list[str], src: int, dst: int) -> str | None:
    """The other unit of a line between the player's side and one that isn't."""
    if dst & OWN == OWN and not src & AFFIL_MINE:
        return cols[0]
    return cols[4] if src & AFFIL_MINE and not dst & AFFIL_MINE else None


def _party_kill(f: dict, cols: list[str], src: int) -> None:
    u = f["u"].get(cols[4])
    if u is not None:
        u["pk"] = ("me" if src & TYPE_MASK == TYPE_PLAYER else "pet") if src & AFFIL_MINE else _token(cols[0], src)
        fight_grew(f)


def fight_other(f: dict | None, x: dict, event: str, cols: list[str], src: int, dst: int, t: float,
                advanced: int) -> None:
    """The lines that are no damage: heals, absorbs, casts, auras, misses,
    PARTY_KILL, a summon's owner, a fall. `foe`: the other unit of a line
    between the player's side and one that isn't (fight_on)."""
    foe = _foe(cols, src, dst)
    at = CL_BLOCKS.get(event)
    if at:
        _block_line(f, x, event, cols, src, dst, t, advanced, at)
    elif event in CL_AURAS:
        fight_aura(f, x, event, cols, src, dst, t)
        if f and foe and len(cols) > 11 and cols[11] == "DEBUFF" and not event.startswith("SPELL_AURA_REMOVED"):
            fight_on(f, foe, t)
    elif event == "SPELL_SUMMON":
        if cols[0].startswith("Player-") and not src & AFFIL_MINE:
            x.setdefault("owners", {})[cols[4]] = [cols[0], t]
    elif not f:
        return
    elif event == "SPELL_ABSORBED":
        _absorbed(f, cols, dst, foe, t)
    elif event == "PARTY_KILL":
        _party_kill(f, cols, src)
    elif event.endswith("_MISSED"):
        _missed(f, x, cols, src, dst, foe, t)


def fight_state(f: dict) -> dict:
    """The player's health and power at the pull (`_start`) and at the
    fight's last line that describes the player (`_end`), each with when, in
    seconds from the fight's start (`start_s` below 0: a line before the
    first damage). Nothing when no line of the fight described the player."""
    out: dict = {}
    for key, at in (("start", f.get("me0")), ("end", f.get("me1"))):
        if not at:
            continue
        t, hp, top, power = at
        out.update({f"hp_{key}": hp, f"hp_{key}_max": top, f"{key}_s": round(t - f["start"], 3)})
        if power:
            first = power[0]
            out.update({"power_type" if key == "start" else "power_type_end": first[0], f"power_{key}": first[1],
                        f"power_{key}_max": first[2]})
        if power and len(power) > 1:  # a second power: combo points beside energy
            out.update({"power2_type": power[1][0], f"power2_{key}": power[1][1], "power2_max": power[1][2]})
    if f.get("fin"):
        out.update(finishers=f["fin"][0], finisher_points=f["fin"][1])
    return out


def fight_pets(f: dict) -> dict:
    """The player's own pet in the fight: a Pet- unit before any other (a
    hunter's or warlock's pet over a totem), then the most damage dealt and
    taken, what it is
    (`pet_kind`: pet, a Pet- GUID; guardian, any other owned unit), its
    state at the pull and at its last line, its lowest health, its death;
    and all own units' damage taken. Nothing when no own unit acted."""
    pets = f.get("pets") or {}
    if not pets:
        return {}
    guid, p = max(pets.items(), key=lambda kv: (kv[0].startswith("Pet-"), kv[1]["d"] + kv[1]["tk"]))
    m = CL_PET_GUID.match(guid)
    out = {"pet_npc": int(m[2]) if m else None,
           "pet_kind": "pet" if guid.startswith("Pet-") else "guardian", "pet_units": len(pets),
           "pet_damage_taken": sum(q["tk"] for q in pets.values()), "pet_died": True if p["died"] else None,
           "pet_hp_low": p["lo"]}
    if p["s0"]:
        _t, hp, top, power = p["s0"]
        out.update(pet_hp_start=hp, pet_hp_start_max=top)
        if power:
            out.update(pet_power_type=power[0][0], pet_power_start=power[0][1], pet_power_start_max=power[0][2])
    if p["s1"]:
        out.update(pet_hp_end=p["s1"][1], pet_hp_max=p["s1"][2])
    return {k: v for k, v in out.items() if v is not None}


def _most_at_once(spans: list[tuple[float, float]]) -> int:
    marks = sorted([(a, 0) for a, _b in spans] + [(b, 1) for _a, b in spans])
    most = now = 0
    for _t, end in marks:
        now += -1 if end else 1
        most = max(most, now)
    return most


class _FightPeople:
    """Who the units of a fight are: players by the key the event names them
    by (none for a name refused, name_refused), pets by their owner."""

    def __init__(self, f: dict, x: dict, known: frozenset | set, realm: str | None):
        self.f, self.x, self.known, self.realm = f, x, known, realm
        self.owners = x.get("owners") or {}
        self.refused: dict[str, str] = {}  # player GUID -> why its name isn't sent (name_refused)
        self.players: dict[str, dict] = {}
        self.loose: set[str] = set()  # pets with no owner known

    def player_of_unit(self, guid: str) -> str | None:
        """The player a GUID is or belongs to, None for a pet with no owner known."""
        return guid if guid.startswith("Player-") else (self.owners.get(guid) or [None])[0]

    def key_of(self, guid: str) -> str | None:
        raw = fight_player(self.f, self.x, guid)["n"]
        key = nfc(cl_player(raw, self.known, self.realm)[0]) if raw else None
        if not key or key in self.known:
            return None
        if why := name_refused(key):
            self.refused[guid] = why
            return None
        return key

    def killer(self, u: dict) -> dict:
        if "t1" not in u:
            return {}
        tok = u.get("kb") or u.get("pk")
        if tok in ("me", "pet"):
            return {"kill_by": "self" if tok == "me" else "own pet"}
        if tok == "npc":
            return {"kill_by": "creature"}
        if tok is None:
            return {"kill_by": "unknown"}
        owner = self.player_of_unit(tok)
        return {"kill_by": "player", "kill_player": self.key_of(owner) if owner else None}

    def source(self, tok: str, name) -> dict:
        """Who hit the player, as the event names it."""
        if tok == "env":
            return {"kind": "environment", "name": name}
        if tok[0] == "c" and tok[1:].isdigit():
            return {"kind": "creature", "npc": int(tok[1:]), "name": name}
        owner = self.player_of_unit(tok)
        return {"kind": "player", "player": self.key_of(owner)} if owner else {"kind": "pet"}

    def entry(self, guid: str) -> dict | None:
        owner = self.player_of_unit(guid)
        if owner is None:
            self.loose.add(guid)
            return None
        return self.players.setdefault(owner, {})


def _fight_units(f: dict, who: _FightPeople, start: float) -> tuple[list, list, int]:
    """(the creatures, each attacker's (first, last) attack, the others'
    damage) of the fight's units; the players among them go to who.players."""
    creatures, attacks, others = [], [], 0
    for guid, u in f["u"].items():
        others += u["o"]
        for tok, n in u["by"].items():
            if tok != "npc" and (p := who.entry(tok)) is not None:
                p["damage"] = p.get("damage", 0) + n
        m = None if "pc" in u else CL_MOB.fullmatch(guid)
        if "a0" in u:  # it attacked the player: part of the pull's size (a player or a pet too)
            attacks.append((u["a0"], u["a1"]))
        if not m:  # a player, or a player's pet: an opponent
            _opponent(who, guid, u)
            continue
        pw = (u.get("pw") or [[None, None, None]])[0]
        creatures.append({"npc": int(m[1]), "name": u["n"], "level": u.get("lv"), "hp_max": u.get("hp"),
                          "hp_first": u.get("h0"), "power_type": pw[0], "power_first": pw[1], "power_max": pw[2],
                          "first_s": round(u["t0"] - start, 3) if "t0" in u else None,
                          "died_s": round(u["t1"] - start, 3) if "t1" in u else None,
                          "damage": u["d"], "damage_others": u["o"], "others": len(u["by"]),
                          "damage_to_me": u["tk"], **who.killer(u)})
    return creatures, attacks, others


def _opponent(who: _FightPeople, guid: str, u: dict) -> None:
    p = who.entry(guid)
    if p is None:
        return
    p["side"] = "opponent"
    p["damage_from_me"] = p.get("damage_from_me", 0) + u["d"]
    p["damage_to_me"] = p.get("damage_to_me", 0) + u["tk"]
    if guid.startswith("Player-"):
        p.update(hp_max=u.get("hp"), died="t1" in u or None, **who.killer(u))


def _fight_people(f: dict, x: dict, who: _FightPeople) -> list[dict]:
    """The players of the fight, allies (who healed or was healed) and opponents."""
    for guid, p in f["pl"].items():
        if p.get("h2") or p.get("hf"):
            who.players.setdefault(guid, {}).update(heal_to_me=p.get("h2"), heal_from_me=p.get("hf"))
    people = []
    for guid, p in who.players.items():
        fl = fight_player(f, x, guid)["fl"]
        people.append({"player": who.key_of(guid), "aff": "party" if fl & 0x2 else "raid" if fl & 0x4 else "outsider",
                       "reaction": "hostile" if fl & 0x40 else "neutral" if fl & 0x20 else "friendly"
                       if fl & 0x10 else None, "side": p.get("side", "ally"), **{k: v for k, v in p.items()
                                                                                  if k != "side"}})
    people.sort(key=lambda p: (p["side"], p.get("player") or "~", -(p.get("damage") or 0)))
    return people


def _taken_rows(rows, who: _FightPeople) -> dict[tuple, dict]:
    """Damage taken per source and spell, from (tok, name, spell, spell_name, damage, hits)."""
    taken: dict[tuple, dict] = {}
    for tok, name, spell, spell_name, n, hits in rows:
        src = who.source(tok, name)
        row = taken.setdefault((json.dumps(src, sort_keys=True), spell),
                               {**src, "spell": int(spell), "spell_name": spell_name, "damage": 0, "hits": 0})
        row["damage"] += n
        row["hits"] += hits
    return taken


def _aura_uptime(f: dict, x: dict, start: float, end: float) -> dict[tuple, list]:
    """Seconds each aura was up during the fight, on the player or a unit of
    it (the auras still on count to the end)."""
    up: dict[tuple, list] = {}
    live = [[k.rpartition("|")[0], k.rpartition("|")[2], v[0], v[1], end] for k, v in (x.get("auras") or {}).items()]
    for on, spell, name, a, b in [*f["au"], *live]:
        if on != "S" and on not in f["u"]:
            continue
        secs = min(b, end) - max(a, start)
        if secs > 0:
            row = up.setdefault(("self" if on == "S" else "target", spell), [name, 0.0])
            row[1] += secs
    return up


def _fight_deaths(f: dict, who: _FightPeople, start: float) -> list[dict]:
    deaths = []
    for t, hits in f["dth"]:
        by = _taken_rows(((tok, name, spell, spell_name, n, 1) for _ht, tok, name, spell, spell_name, n in hits), who)
        last = hits[-1] if hits else None
        deaths.append({"s": round(t - start, 3),
                       "last": {**who.source(last[1], last[2]), "spell": int(last[3]), "spell_name": last[4],
                                "amount": last[5]} if last else None,
                       "taken": sorted(by.values(), key=lambda r: -r["damage"])})
    return deaths


def _lean(v):
    """v without its None values, at every depth."""
    if isinstance(v, dict):
        return {k: _lean(w) for k, w in v.items() if w is not None}
    return [_lean(w) for w in v] if isinstance(v, list) else v


def _heal_fields(f: dict) -> dict:
    return {
        "absorbed": f["abs"], "heal_taken": f["ht"], "overheal_taken": f["oht"], "heal_done": f["hd"],
        "overheal_done": f["ohd"], "heal_self": f.get("hs", 0), "overheal_self": f.get("ohs", 0),
        "heal_pet": f.get("hpet", 0), "heal_spells": [int(s) for s in f.get("hsp") or [] if s.isdigit()] or None,
        "absorb_own": f.get("ao", 0), "aoe_damage": f.get("aoe", 0),
        **({"heal_before": f["gap"][0], "overheal_before": f["gap"][1], "heal_before_cost": f["gap"][2]}
           if f.get("gap") else {}),
        "hp_low": f["hp"][0] if f["hp"] else None, "hp_low_max": f["hp"][1] if f["hp"] else None,
        "hp_low_time": iso(f["hp"][2]) if f["hp"] else None,
    }


def _pvp_fields(f: dict, people: list[dict], deaths: list[dict], who: _FightPeople) -> dict:
    pvp = any("pc" in u for u in f["u"].values())
    won = any(p.get("died") and p.get("side") == "opponent" for p in people)
    return {
        "pvp": True if pvp else None,
        "pvp_outcome": (("both" if won else "died") if deaths else "killed" if won else "neither") if pvp else None,
        "names_dropped": len(who.refused) or None,
        "names_placeholder": sum(1 for why in who.refused.values() if why == "placeholder") or None,
    }


def fight_detail(f: dict, x: dict, known: frozenset | set, realm: str | None) -> dict:
    """The fight's nested fields, from its state: see the comment above
    FIGHT_READER for what each one is."""
    fight_aoe(f)  # the last instants of each spell
    start, end, dmg = f["start"], f["end"], f["damage"]
    who = _FightPeople(f, x, known, realm)
    creatures, attacks, others = _fight_units(f, who, start)
    people = _fight_people(f, x, who)
    taken = _taken_rows(((key.rpartition("|")[0], name, key.rpartition("|")[2], spell_name, n, hits)
                         for key, (name, spell_name, n, hits) in f["tk"].items()), who)
    up = _aura_uptime(f, x, start, end)
    deaths = _fight_deaths(f, who, start)
    return {
        "spells": _lean([{"id": int(k[1:]), "name": s[0], "by": {"p": "pet", "s": "shield"}.get(k[0]), "damage": s[1],
                          "overkill": s[2], "hits": s[3], "crits": s[4], "casts": s[5],
                          "points": s[6] or None}
                         for k, s in sorted(f["sp"].items(), key=lambda kv: (-kv[1][1], kv[0]))]),
        "opener": {"id": int(f["op"][0]), "name": f["op"][1]} if f["op"] else None,
        "taken": _lean(sorted(taken.values(), key=lambda r: (-r["damage"], r["spell"]))),
        **_heal_fields(f),
        **fight_state(f), **fight_pets(f),
        "attackers": len(attacks), "attackers_peak": _most_at_once(attacks),
        "damage_others": others, "own_share": round(dmg / (dmg + others), 4) if dmg + others else None,
        "others": len(who.players), "other_pets": len(who.loose),
        "players": _lean(people) or None, "creatures": _lean(creatures) or None,
        "auras": [{"id": int(spell), "name": name, "on": on, "up_s": round(secs, 1)}
                  for (on, spell), (name, secs) in sorted(up.items(), key=lambda kv: (kv[0][0], -kv[1][1], kv[0][1]))
                  if spell.isdigit() and round(secs, 1) > 0] or None,
        "auras_late": [{"id": int(i), "name": n} for i, n in f["late"] if i.isdigit()] or None,
        "log_start": iso(x["seg"]) if x.get("seg") else None,
        "auras_listed": True if x.get("listed") else None,
        "deaths": _lean(deaths) or None,
        **_pvp_fields(f, people, deaths, who),
    }


def fight_send(f: dict, out: Out, fs: dict | None = None, known: frozenset | set = frozenset(),
               realm: str | None = None) -> None:
    """Send a fight (when it dealt damage and has a character). Without
    damage numbers when any of its lines didn't read: never a part sum."""
    x = (fs or {}).get("x") or {}
    fight_casts(f, x, f["end"])  # a cast on the tick of the last damage, written after it
    f["sent"] = True
    if not f["hits"] or not f["char"]:
        if f["char"] and f["dth"]:
            death_send(f, x, out, known, realm)
        return
    dur = max(1.0, f["end"] - f["start"])
    active = max(1.0, f["active"])
    kills = sum(f["kills"].values())
    char = f["char"]
    dmg = None if f["unparsed"] else f["damage"]
    lv = {int(k): v for k, v in f["levels"].items()}
    weight = sum(lv.values())
    out.emit({"_time": iso(f["start"]), "feed": "wow-fight", "char": char,
              "source_id": f"fight:{char}:{round(f['start'] * 1000)}", "rev": FIGHT_READER * FIGHT_REV + f["rev"],
              "_msg": f"{char}: fight, " + (f"{dmg} damage" if dmg is not None else "damage unread")
                      + f" in {dur:.0f} s, {kills} kills" + (f" in {f['zone']}" if f.get("zone") else ""),
              "end_time": iso(f["end"]), "duration_s": round(dur, 3), "active_s": round(active, 3),
              "zone": f.get("zone"), "damage": dmg, "hits": f["hits"], "kills": kills,
              "kill_npcs": [[int(n), c] for n, c in sorted(f["kills"].items(), key=lambda kv: int(kv[0]))],
              **({} if dmg is None else {
                  "damage_pet": f["damage_pet"], "overkill": f["overkill"], "damage_taken": f["taken"],
                  "dps_active": round(dmg / active, 1), "dps_fight": round(dmg / dur, 1),
                  **fight_detail(f, x, known, realm)}),
              "target_level": round(sum(k * v for k, v in lv.items()) / weight, 1) if weight else None,
              "target_level_min": min(lv) if lv else None, "target_level_max": max(lv) if lv else None,
              "unparsed": f["unparsed"] or None, "layout": f.get("layout") if f["unparsed"] else None})


def death_send(f: dict, x: dict, out: Out, known: frozenset | set, realm: str | None) -> None:
    """The player's deaths that no fight carries, each as its own small
    wow-fight event (`lone_death`: the time, the last hit, the DEATH_S
    seconds before by source): a death with no fight open (more than
    FIGHT_GAP_S after the last line that kept it open, or after nothing but
    a fall), and those of a fight that isn't sent because the player dealt no damage
    in it. So no death in a logged stretch is lost."""
    d = fight_detail(f, x, known, realm)
    char, zone = f["char"], f.get("zone")
    for row in d["deaths"] or []:
        t = f["start"] + row["s"]
        out.emit({"_time": iso(t), "feed": "wow-fight", "char": char, "source_id": f"death:{char}:{round(t * 1000)}",
                  "rev": FIGHT_READER * FIGHT_REV + 1, "lone_death": True,
                  "_msg": f"{char}: died outside a fight" + (f" in {zone}" if zone else ""), "zone": zone,
                  "deaths": [{**row, "s": 0}], "names_dropped": d["names_dropped"],
                  "names_placeholder": d["names_placeholder"]})


def fight_close(fs: dict, out: Out, known: frozenset | set = frozenset(), realm: str | None = None) -> None:
    """Send the open fight unless it went already, and forget it."""
    f = fs.pop("fight", None)
    if f and not f.get("sent"):
        fight_send(f, out, fs, known, realm)
