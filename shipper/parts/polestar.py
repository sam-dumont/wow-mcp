from __future__ import annotations

from pathlib import Path

from .events import Out, char_of, iso, player_of
from .lua import read_sv_versions
from .recorder import where_at

# ---------------------------------------------------------------------------
# Polestar (account and character SavedVariables)
# ---------------------------------------------------------------------------

class _Once:
    """The source ids sent before (the state's `emitted`): a call says
    whether an id is new, and remembers it."""

    def __init__(self, sent: list[str]):
        self.seen = set(sent)

    def __call__(self, key: str) -> bool:
        if key in self.seen:
            return False
        self.seen.add(key)
        return True


def _alts(pdb: dict, once: _Once, latest: tuple | None, out: Out) -> tuple | None:
    """One wow-character per alt snapshot; (the character, when) of the
    latest snapshot, this version's or `latest`."""
    chars = ((pdb.get("alts") or {}).get("chars")) or {}
    for key, c in chars.items():
        if not isinstance(c, dict) or not isinstance(c.get("seen"), (int, float)):
            continue
        char = char_of(c.get("name") or str(key).split("-")[0])
        if latest is None or c["seen"] > latest[1]:
            latest = (char, c["seen"])
        sid = f"character:{char}:{int(c['seen'])}"
        if not once(sid):
            continue
        out.emit({"_time": iso(c["seen"]), "feed": "wow-character", "char": char, "source_id": sid,
                  "_msg": f"{char} level {c.get('level')} {c.get('xp')}/{c.get('xpMax')} xp, "
                          f"{(c.get('money') or 0) // 10000}g in {c.get('zone')}",
                  "level": c.get("level"), "xp": c.get("xp"), "xp_max": c.get("xpMax"),
                  "money_copper": c.get("money"), "zone": c.get("zone"), "class": c.get("class"),
                  "race": c.get("race"), "faction": c.get("faction"), "realm": c.get("realm"),
                  "bind": c.get("bind"), "resting": c.get("resting")})
    return latest


def _probed(pdb: dict, once: _Once, where, latest: tuple | None, out: Out) -> None:
    """Players Polestar's version probe asked: same faction, targeted or moused
    over out of combat, outside groups, guilds, instances and rest areas;
    one per player a week, at most 10 a session (Polestar/Core/Update.lua).
    Only what the People tab shows goes (PLAYER_KEYS): the name, when and
    the zone. Never their realm (security review H1). `where`: epoch ->
    (char, zone, map id), from the Recorder (where_at)."""
    probed = ((pdb.get("update") or {}).get("probed")) or {}
    for raw, at in probed.items():
        if not isinstance(at, (int, float)) or not isinstance(raw, str):
            continue
        player = player_of(raw)[0]
        sid = f"player:probed:{player}:{int(at)}"
        if not once(sid):
            continue
        char, zone, _ = where(at)
        char = char or (latest[0] if latest else None)
        out.emit({"_time": iso(at), "feed": "wow-player", "char": char, "source_id": sid,
                  "_msg": f"seen {player}" + (f" in {zone}" if zone else ""),
                  "player": player, "context": "seen", "source": "polestar-probe", "zone": zone})


def _level_splits(cdb: dict, char: str, once: _Once, out: Out) -> None:
    """One wow-level per level Polestar timed."""
    splits = (((cdb.get("qol") or {}).get("xp") or {}).get("splits")) or {}
    for level, sp in splits.items():
        if not isinstance(sp, dict) or not isinstance(sp.get("at"), (int, float)):
            continue
        sid = f"level:{char}:{level}"
        if not once(sid):
            continue
        secs = sp.get("seconds")
        out.emit({"_time": iso(sp["at"]), "feed": "wow-level", "char": char, "source_id": sid,
                  "_msg": f"{char} finished level {level} in "
                          f"{round(secs / 3600, 2) if isinstance(secs, (int, float)) else '?'} h played, "
                          f"{sp.get('quests')} quests, {sp.get('kills')} kills",
                  "level": level, "seconds": secs, "xp": sp.get("xp"), "quests": sp.get("quests"),
                  "kills": sp.get("kills"), "partial": bool(sp.get("partial", False))})


def _dungeon_runs(cdb: dict, char: str, once: _Once, out: Out) -> None:
    """One wow-dungeon per instance run that is over."""
    runs = cdb.get("instanceRuns") or {}
    for run in runs.values():
        if not isinstance(run, dict) or not isinstance(run.get("entered"), (int, float)):
            continue
        if not isinstance(run.get("left"), (int, float)):
            continue  # still inside: emitted once it is over
        sid = f"dungeon:{char}:{int(run['entered'])}"
        if not once(sid):
            continue
        out.emit({"_time": iso(run["entered"]), "feed": "wow-dungeon", "char": char, "source_id": sid,
                  "_msg": f"{char} ran {run.get('name')} at level {run.get('level')}: "
                          f"{round((run.get('time') or 0) / 60)} min, {run.get('xp')} xp",
                  "dungeon_id": run.get("id"), "name": run.get("name"), "dungeon_kind": run.get("kind"),
                  "level": run.get("level"), "seconds": run.get("time"), "xp": run.get("xp"),
                  "left": iso(run["left"]), "resumed": iso(run["resumed"]) if run.get("resumed") else None})


def extract_polestar(acct: Path, char_dirs: list[Path], sessions, char_ids, state, out: Out) -> str | None:
    once = _Once(state.setdefault("emitted", []))
    map_names = state.get("map_names", {})
    latest = None
    for db in read_sv_versions(acct / "SavedVariables" / "Polestar.lua"):
        pdb = db.get("PolestarDB") or {}
        latest = _alts(pdb, once, latest, out)
        _probed(pdb, once, lambda at: where_at(sessions, char_ids, map_names, at), latest, out)
    for cdir in char_dirs:
        char = char_of(cdir.parent.name)
        for db in read_sv_versions(cdir / "Polestar.lua"):
            cdb = db.get("PolestarCharDB") or {}
            _level_splits(cdb, char, once, out)
            _dungeon_runs(cdb, char, once, out)
    state["emitted"] = sorted(once.seen)
    return latest[0] if latest else None
