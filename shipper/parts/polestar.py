from __future__ import annotations

from pathlib import Path

from .events import Out, char_of, iso, player_of
from .lua import read_sv_versions
from .recorder import where_at

# ---------------------------------------------------------------------------
# Polestar (account and character SavedVariables)
# ---------------------------------------------------------------------------

def extract_polestar(acct: Path, char_dirs: list[Path], sessions, char_ids, state, out: Out) -> str | None:
    seen_keys = set(state.setdefault("emitted", []))
    new_keys: list[str] = []

    def once(key: str) -> bool:
        if key in seen_keys:
            return False
        seen_keys.add(key)
        new_keys.append(key)
        return True

    map_names = state.get("map_names", {})
    alts_latest = None
    for db in read_sv_versions(acct / "SavedVariables" / "Polestar.lua"):
        pdb = db.get("PolestarDB") or {}
        chars = ((pdb.get("alts") or {}).get("chars")) or {}
        for key, c in chars.items():
            if not isinstance(c, dict) or not isinstance(c.get("seen"), (int, float)):
                continue
            char = char_of(c.get("name") or str(key).split("-")[0])
            if alts_latest is None or c["seen"] > alts_latest[1]:
                alts_latest = (char, c["seen"])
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
        # Players Polestar's version probe asked: same faction, targeted or moused
        # over out of combat, outside groups, guilds, instances and rest areas;
        # one per player a week, at most 10 a session (Polestar/Core/Update.lua).
        # Only what the People tab shows goes (PLAYER_KEYS): the name, when and
        # the zone. Never their realm (security review H1).
        probed = ((pdb.get("update") or {}).get("probed")) or {}
        for raw, at in probed.items():
            if not isinstance(at, (int, float)) or not isinstance(raw, str):
                continue
            player = player_of(raw)[0]
            sid = f"player:probed:{player}:{int(at)}"
            if not once(sid):
                continue
            char, zone, _ = where_at(sessions, char_ids, map_names, at)
            char = char or (alts_latest[0] if alts_latest else None)
            out.emit({"_time": iso(at), "feed": "wow-player", "char": char, "source_id": sid,
                      "_msg": f"seen {player}" + (f" in {zone}" if zone else ""),
                      "player": player, "context": "seen", "source": "polestar-probe", "zone": zone})

    for cdir in char_dirs:
        char = char_of(cdir.parent.name)
        for db in read_sv_versions(cdir / "Polestar.lua"):
            cdb = db.get("PolestarCharDB") or {}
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
    state["emitted"] = sorted(seen_keys)
    return alts_latest[0] if alts_latest else None
