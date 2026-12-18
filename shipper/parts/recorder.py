from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import common
from .common import HOME, WINDOWS, accounts, char_sv_dirs, log
from .datanames import names
from .events import Out, iso
from .lua import read_sv_versions

# ---------------------------------------------------------------------------
# Polestar Recorder records (Polestar_Recorder/Recorder.lua, schema 2)
# ---------------------------------------------------------------------------

# Field names per kind, in the order the addon's ns.Rec calls write them.
# "P" is the position: map, x, y (hundredths of a percent) or three empty fields.
KINDS = {
    "session": ["char_id", "race", "class", "faction", "sex", "level", "locale", "build", "interface",
                "region", "ruleset", "recorder_version", "polestar_version", "packs"],
    "dropped": ["chunks_dropped"],
    "map": ["map", "map_type", "parent_map_id", "continent", "top", "left", "bottom", "right"],
    "mark": ["P", "text"],
    "where": ["where_kind", "where_id", "subzone", "indoors"],
    "poi": ["quest_id", "done", "P"],
    "imap": ["world_map_id", "inst_map_id", "group", "floor"],
    "open": ["spell_id", "P", "npc_kind", "npc_id"],
    "rep": ["faction_id", "reaction", "standing", "rep_gained"],
    "skill": ["skill_id", "rank", "max_rank"],
    "explore": ["area_id", "xp_reward", "P"],
    "craft": ["spell_id", "item_id", "count"],
    "learn": ["spell_id"],
    "achieve": ["achievement_id"],
    "step": ["guide", "step", "reason", "P"],
    "combat": ["on", "P"],
    "afk": ["on"],
    "revive": ["P", "how"],
    "objectives": ["quest_id", "objectives"],
    "escort": ["quest_id", "on", "P"],
    "progress": ["quest_id", "objective", "have", "need", "P"],
    "complete": ["quest_id"],
    "fail": ["quest_id", "P"],
    "offer": ["npc_kind", "npc_id", "P", "quests_available", "quests_active", "quests_log", "quests_done",
              "quests_not_offered"],
    "text": ["quest_id", "title", "objective", "text"],
    "detail": ["quest_id", "npc_kind", "npc_id", "P", "item_id"],
    "accept": ["quest_id", "npc_kind", "npc_id", "P", "level", "xp_reward", "money_copper", "items", "choices"],
    "turnin": ["quest_id", "npc_kind", "npc_id", "P", "level", "xp_reward", "money_copper", "item"],
    "abandon": ["quest_id"],
    "gossip": ["npc_kind", "npc_id", "P", "gossip_id", "text"],
    "unit": ["npc_id", "level", "classification", "reaction", "P", "seen_by"],
    "unitx": ["npc_id", "spawn_uid", "P"],
    "rare": ["npc_id", "level", "classification", "P", "seen_by"],
    "treasure": ["object_id", "P"],
    "kill": ["npc_id", "level", "classification", "P", "xp_reward", "rested_bonus", "tapped", "quests"],
    "spawn": ["npc_id", "spawn_uid", "P"],
    "engage": ["encounter_id", "difficulty", "size"],
    "encounter": ["encounter_id", "success", "difficulty", "size"],
    "gather": ["object_id", "P", "how", "skill_line", "skill_rank"],
    "loot": ["npc_kind", "npc_id", "P", "gather", "items", "wanted"],
    "enter": ["instance_id", "instance_kind", "difficulty", "P"],
    "pos": ["P", "flags", "speed"],
    "ride": ["on", "P"],
    "zone": ["P", "zone", "subzone"],
    "xp": ["xp", "xp_max", "rested_xp"],
    "level": ["level", "P", "played_s"],
    "death": ["P", "npc_id", "npc_level"],
    "flightmaster": ["npc_id", "P", "taxi_node", "known_nodes"],
    "taxi": ["from_node", "to_node"],
    "land": ["to_node", "seconds", "P"],
    "bind": ["npc_id", "P"],
    "trainer": ["npc_id", "P", "services"],
    "vendor": ["npc_id", "P", "items"],
    "cast": ["spell_id", "item_id", "P", "npc_kind", "npc_id"],
    "rest": ["rest_kind", "seconds"],
    "group": ["size", "raid"],
    "refuse": ["P", "npc_kind", "npc_id", "error"],
}
TEXT_FIELDS = {
    "char_id", "race", "class", "faction", "locale", "ruleset", "recorder_version", "polestar_version", "packs",
    "text", "where_kind", "subzone", "guide", "reason", "how", "objectives", "npc_kind", "quests_available",
    "quests_active", "quests_log", "quests_done", "quests_not_offered", "title", "objective", "items", "choices",
    "item", "classification", "reaction", "seen_by", "spawn_uid", "quests", "gather", "wanted", "instance_kind",
    "zone", "known_nodes", "services", "rest_kind", "error", "skill_line",
}
BOOL_FIELDS = {"indoors", "done", "on", "tapped", "success", "raid", "wanted"}
# What a Recorder event may carry (security review H1): its kind's own fields
# (KINDS), what the shipper derives from them, and the fields every event
# has. A kind this list doesn't know goes with its time and kind only, and a
# record's fields past its spec are dropped: a Recorder version that records
# more (other players, say) sends nothing new until the shipper learns it.
# wow_forever_coach/otherplayers.py holds a copy for 0.6.x shippers' events;
# tests/test_otherplayers.py keeps the two equal.
REC_DERIVED = frozenset({"map_id", "x", "y", "login", "quest_name", "duration_s", "xp_gained", "npc_name",
                         "item_names", "zone"})
EVENT_BASE = frozenset({"_time", "feed", "char", "kind", "source_id", "_msg", "rev", "demo"})
QUEST_NAME_KINDS = {"accept", "turnin", "complete", "abandon", "fail"}
LOGIN_GAP_S = 120  # more than a /reload: the first record after it is a login


def _scalar(name: str, v: str):
    if name in BOOL_FIELDS and v in ("0", "1"):
        return v == "1"
    if name in TEXT_FIELDS:
        return v
    try:
        return int(v)
    except ValueError:
        try:
            return float(v)
        except ValueError:
            return v


def rec_keys(kind: str) -> frozenset:
    """The fields an event of this Recorder kind may carry, besides EVENT_BASE."""
    spec = KINDS.get(kind)
    return frozenset(n for n in spec if n != "P") | REC_DERIVED if spec else frozenset()


def rec_line(kind: str, line: str) -> str:
    """A record line cut to the fields its kind is known to have: the kind,
    the time offset and KINDS' fields ("P" is three)."""
    spec = KINDS.get(kind) or []
    return "\t".join(line.split("\t")[:2 + sum(3 if n == "P" else 1 for n in spec)])


def parse_record(kind: str, fields: list[str]) -> dict:
    """The known fields of a record; anything past its spec, or every field
    of a kind KINDS doesn't know, is left out (rec_keys)."""
    spec = KINDS.get(kind)
    out: dict = {}
    if spec is None:
        return out
    i = 0
    for name in spec:
        if name == "P":
            m, x, y = (fields[i:i + 3] + ["", "", ""])[:3]
            i += 3
            if m:
                out["map_id"] = int(m)
            if x and y:
                out["x"], out["y"] = int(x) / 100, int(y) / 100
            continue
        if i < len(fields) and fields[i] != "":
            out[name] = _scalar(name, fields[i])
        i += 1
    if kind == "pos" and isinstance(out.get("speed"), int):
        out["speed"] = out["speed"] / 10  # tenths of a yard per second
    if kind == "map" and "map" in out:  # a map's projection, not a position
        out["map_id"] = out.pop("map")
    return out


def load_chunks(sv_dirs: list[Path]) -> tuple[dict, dict[int, int]]:
    """(charId, seq) -> (epoch, lines), from every Polestar_Recorder.lua(.bak)
    found, and map id -> map type (Enum.UIMapType: 2 continent, 3 zone, 4 dungeon)."""
    chunks: dict = {}
    map_types: dict[int, int] = {}
    for d in sv_dirs:
        for db in read_sv_versions(d / "Polestar_Recorder.lua"):
            rdb = db.get("PolestarRecorderDB")
            if not isinstance(rdb, dict) or not isinstance(rdb.get("chunks"), dict):
                continue
            for text in (rdb.get("maps") or {}).values():
                f = str(text).split("\t")
                if len(f) > 1 and f[0].isdigit() and f[1].isdigit():
                    map_types[int(f[0])] = int(f[1])
            for text in rdb["chunks"].values():
                add_chunk(chunks, text)
    return chunks, map_types


def add_chunk(chunks: dict, text) -> None:
    """One chunk's text into chunks[(charId, seq)] = (epoch, lines), whatever
    its source (the SavedVariables or Polestar Client's sent.jsonl): the same
    text gives the same records, so the same events. The longest version wins:
    the chunk being written grows until it rolls."""
    if not isinstance(text, str):
        return
    lines = text.split("\n")
    head = lines[0].split("\t")
    if head[0] != "chunk" or len(head) < 5:
        return
    try:
        key, epoch = (head[4], int(head[2])), int(head[3])
    except ValueError:
        return
    if key not in chunks or len(lines) > len(chunks[key][1]):
        chunks[key] = (epoch, lines)


# Polestar Client (the uploader) keeps every chunk its server accepted in the
# last 8 days in sent.jsonl, one {"at", "install", "seq", "text"} per line,
# where `text` is the chunk exactly as in PolestarRecorderDB.chunks. The
# Recorder deletes acked chunks from its SavedVariables at the next login, so
# a chunk the WTF archive never saw (a run that didn't happen, the history
# before the shipper was installed) is still there for a week. Read only.
CLIENT_ID = "gg.polestar.client"
CLIENT: dict = {}  # its chunks, loaded by main() for the current tree's extraction


def client_dir() -> Path:
    """Tauri's app_data_dir() for the client (apps/client/src-tauri/src/lib.rs in
    github.com/fitzforge/polestar): <data dir>/gg.polestar.client."""
    if common.CONFIG.get("polestar_client_dir"):
        return Path(os.path.expandvars(str(common.CONFIG["polestar_client_dir"]))).expanduser()
    if WINDOWS:
        base = Path(os.environ.get("APPDATA") or HOME / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = HOME / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local" / "share")
    return base / CLIENT_ID


def client_chunks(d: Path | None = None) -> dict:
    """(charId, seq) -> (epoch, lines) from the client's sent.jsonl. No client
    (no file) is the usual case for players who don't run it: empty."""
    chunks: dict = {}
    p = (d or client_dir()) / "sent.jsonl"
    try:
        data = p.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return chunks
    except OSError as e:
        log(f"polestar client: can't read {p}: {e}")
        return chunks
    for line in data.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            add_chunk(chunks, rec.get("text"))
    return chunks


def client_chunks_of(acct: Path) -> dict:
    """CLIENT's chunks of the characters whose folders are in acct (by the
    Recorder's per-character id, as extract_tree maps them); a character no
    account folder knows goes with the first account."""
    if not CLIENT:
        return {}
    accts = accounts(acct.parent.parent)
    owner: dict[str, Path] = {}
    for a in accts:
        for d in char_sv_dirs(a):
            for db in read_sv_versions(d / "Polestar_Recorder.lua"):
                cid = (db.get("PolestarRecorderCharDB") or {}).get("id")
                if isinstance(cid, str):
                    owner.setdefault(cid, a)
    return {k: v for k, v in CLIENT.items() if owner.get(k[0], accts[0]) == acct}


def merge_chunks(chunks: dict, more: dict) -> None:
    for key, (epoch, lines) in more.items():
        if key not in chunks or len(lines) > len(chunks[key][1]):
            chunks[key] = (epoch, lines)


def sessions_of(chunks: dict) -> list[dict]:
    """Records grouped into play sessions per character. A chunk continues
    the previous one when it opened as that one rolled (5 min age or 16 KiB)
    or right after a /reload; a gap means the player logged out."""
    by_char: dict[str, list] = {}
    for (cid, seq), (epoch, lines) in chunks.items():
        recs = []
        for idx, line in enumerate(lines):
            f = line.split("\t")
            if len(f) < 2 or idx == 0:
                continue
            try:
                dt = int(f[1])
            except ValueError:
                continue
            recs.append({"idx": idx, "kind": f[0], "t": epoch + dt / 10, "line": line, "fields": f[2:]})
        by_char.setdefault(cid, []).append({"seq": seq, "epoch": epoch, "recs": recs})
    sessions = []
    for cid, lst in by_char.items():
        lst.sort(key=lambda c: c["seq"])
        cur = None
        for c in lst:
            last_t = cur["chunks"][-1]["recs"][-1]["t"] if cur and cur["chunks"][-1]["recs"] else None
            prev_epoch = cur["chunks"][-1]["epoch"] if cur else None
            cont = cur is not None and (c["epoch"] - prev_epoch <= 330 or (last_t is not None and c["epoch"] - last_t <= 120))
            if not cont:
                cur = {"char_id": cid, "chunks": []}
                sessions.append(cur)
            cur["chunks"].append(c)
    for s in sessions:
        s["recs"] = [(c["seq"], r) for c in s["chunks"] for r in c["recs"]]
        ts = [r["t"] for _, r in s["recs"]] or [s["chunks"][0]["epoch"]]
        s["start"], s["end"] = s["chunks"][0]["epoch"], max(ts)
    sessions.sort(key=lambda s: s["start"])
    return sessions


# Records whose creature gets its name (LibForeverData's NPC table): a death's
# likely killer, the units around it and the kills.
NPC_NAMED = {"death", "unit", "kill", "rare", "loot"}


class _Cursor:
    """What a session carries from one record to the next: the zone in
    effect and the time of the last guide step."""

    def __init__(self, zone: str | None, step_t: float):
        self.zone, self.step_t = zone, step_t


def _learn_map_names(sessions: list[dict], map_types: dict, map_names: dict) -> None:
    """Map names first: a zone record names the map it was written on, but
    at login that can still be the continent's (type 2)."""
    for s in sessions:
        for _, r in s["recs"]:
            if r["kind"] == "zone":
                p = parse_record("zone", r["fields"])
                if "map_id" in p and p.get("zone") and map_types.get(p["map_id"], 0) >= 3:
                    map_names[str(p["map_id"])] = p["zone"]


def _xp_before(sessions: list[dict], last_xp: dict) -> dict:
    """Each character's last XP bar from earlier runs, when it came before
    the first XP record of this run."""
    first_xp_t: dict[str, float] = {}
    for s in sessions:
        for _, r in s["recs"]:
            if r["kind"] == "xp":
                first_xp_t.setdefault(s["char_id"], r["t"])
    return {cid: v for cid, v in last_xp.items() if cid in first_xp_t and v[0] < first_xp_t[cid]}


def _learn_quest_titles(sessions: list[dict], quest_titles: dict) -> None:
    """Quest titles: Polestar_QuestDB when installed, else the ones the
    Recorder saw itself (`text` records carry the title)."""
    for s in sessions:
        for _, r in s["recs"]:
            if r["kind"] == "text":
                p = parse_record("text", r["fields"])
                if isinstance(p.get("quest_id"), int) and p.get("title"):
                    quest_titles[str(p["quest_id"])] = p["title"]


def _session_start(s: dict, held: dict) -> tuple[_Cursor, bool]:
    """The cursor a session starts from, and whether the chunk before
    (held from this run or an earlier one) continues into it, by
    sessions_of's own rule."""
    first = s["chunks"][0]
    prev_seq = max((int(q) for q in held if int(q) < first["seq"]), default=None)
    prev = held.get(str(prev_seq)) if prev_seq is not None else None
    carried = prev is not None and (first["epoch"] - prev["epoch"] <= 330 or first["epoch"] - prev["t"] <= 120)
    return _Cursor(prev["zone"] if carried else None, prev["step_t"] if carried else s["start"]), carried


def _is_login(s: dict, carried: bool, ends: tuple[float | None, ...]) -> bool:
    """The session's first record is a login, not a /reload or a chunk roll.
    The latest end before this session: one earlier in this run, or the last
    run's when it came before (a chunk sent before and seen again must not
    make a later session a login)."""
    if not s["recs"]:
        return False
    before = max((x for x in ends if x is not None and x < s["start"]), default=None)
    login_t = s["recs"][0][1]["t"]
    return not (carried or (before is not None and login_t - before <= LOGIN_GAP_S))


def _timing(ev: dict, i: int, r: dict, s: dict, cur: _Cursor) -> None:
    """duration_s of a zone (until the next one), a guide step (since the
    one before) and a flight (its landing's seconds); the cursor's zone."""
    kind, recs = r["kind"], s["recs"]
    if kind == "zone":
        cur.zone = ev.get("zone") or cur.zone
        nxt = next((r2["t"] for _, r2 in recs[i + 1:] if r2["kind"] == "zone"), s["end"])
        ev["duration_s"] = round(nxt - r["t"], 1)
    elif kind == "step":
        ev["duration_s"] = round(r["t"] - cur.step_t, 1)
        cur.step_t = r["t"]
    elif kind == "taxi":
        land = next((r2 for _, r2 in recs[i + 1:] if r2["kind"] == "land"), None)
        if land:
            secs = parse_record("land", land["fields"]).get("seconds")
            ev["duration_s"] = secs if isinstance(secs, (int, float)) else round(land["t"] - r["t"], 1)


def _xp_gained(ev: dict, r: dict, cid: str, prev_xp: dict) -> None:
    """xp_gained since the character's last XP record; a level that went by
    counts the rest of the old bar plus the new one."""
    if not (r["kind"] == "xp" and isinstance(ev.get("xp"), int) and isinstance(ev.get("xp_max"), int)):
        return
    p = prev_xp.get(cid)
    if p:
        _, pxp, pmax = p
        if ev["xp_max"] == pmax and ev["xp"] >= pxp:
            ev["xp_gained"] = ev["xp"] - pxp
        else:
            ev["xp_gained"] = max(0, pmax - pxp) + ev["xp"]
    prev_xp[cid] = [r["t"], ev["xp"], ev["xp_max"]]


def _names(ev: dict, kind: str) -> None:
    """The NPC's name, and the loot history's item names (LibForeverData's
    item table: the server's own tables don't name every Forever item)."""
    if isinstance(ev.get("npc_id"), int) and kind in NPC_NAMED:
        nm = names("Npcs").get(ev["npc_id"])
        if nm:
            ev["npc_name"] = nm
    if kind == "loot" and isinstance(ev.get("items"), str):
        inames = {i: names("Items").get(int(i)) for i, _, _ in
                  (part.partition(":") for part in ev["items"].split(";")) if i.isdigit()}
        inames = {i: n for i, n in inames.items() if n}
        if inames:
            ev["item_names"] = json.dumps(inames, ensure_ascii=False, separators=(",", ":"))


def _zone(ev: dict, kind: str, map_names: dict, cur: _Cursor) -> None:
    """The zone a record happened in: its map's name, else the zone in effect."""
    if kind == "map":
        return
    if "map_id" in ev and str(ev["map_id"]) in map_names:
        ev.setdefault("zone", map_names[str(ev["map_id"])])
    elif cur.zone:
        ev.setdefault("zone", cur.zone)


class _RecRun:
    """One run's reading of the Recorder sessions: what every session reads
    and updates (the state's tables, the names)."""

    def __init__(self, map_names: dict, quest_titles: dict, prev_xp: dict):
        self.map_names, self.quest_titles, self.prev_xp = map_names, quest_titles, prev_xp
        self.qdb = names("Quests")

    def event(self, s: dict, i: int, r: dict, cur: _Cursor, login: bool) -> dict:
        """Record i of session s as the event's fields."""
        kind = r["kind"]
        ev = parse_record(kind, r["fields"])
        if login:
            ev["login"] = True
        if kind in QUEST_NAME_KINDS and isinstance(ev.get("quest_id"), int):
            ev["quest_name"] = self.qdb.get(ev["quest_id"]) or self.quest_titles.get(str(ev["quest_id"]))
        _timing(ev, i, r, s, cur)
        _xp_gained(ev, r, s["char_id"], self.prev_xp)
        _names(ev, kind)
        _zone(ev, kind, self.map_names, cur)
        return ev


def _send_session(run: _RecRun, s: dict, char: str, cur: _Cursor, login: bool, held: dict, done: dict,
                  out: Out) -> None:
    """The session's records not sent yet; each chunk's last record leaves
    the cursor to the next chunk (held)."""
    cid = s["char_id"]
    chunk_end = {c["seq"]: (c["recs"][-1]["idx"] if c["recs"] else 0) for c in s["chunks"]}
    for i, (seq, r) in enumerate(s["recs"]):
        ev = run.event(s, i, r, cur, login and i == 0)
        if r["idx"] == chunk_end[seq]:
            c = next(c for c in s["chunks"] if c["seq"] == seq)
            held[str(seq)] = {"epoch": c["epoch"], "t": r["t"], "zone": cur.zone, "step_t": cur.step_t}
        if r["idx"] <= done.get(f"{cid}:{seq}", 0):
            continue
        kind, keys = r["kind"], rec_keys(r["kind"])
        out.emit({"_time": iso(r["t"]), "feed": "wow-recorder", "char": char, "kind": kind,
                  "_msg": rec_line(kind, r["line"]), "source_id": f"rec:{cid}:{seq}:{r['idx']}",
                  **{k: v for k, v in ev.items() if k in keys}})
    for c in s["chunks"]:
        key = f"{cid}:{c['seq']}"
        done[key] = max(done.get(key, 0), c["recs"][-1]["idx"] if c["recs"] else 0)


def extract_recorder(sessions: list[dict], map_types: dict, char_ids: dict, state: dict, out: Out) -> None:
    done = state.setdefault("rec", {})
    map_names = state.setdefault("map_names", {})
    last_xp = state.setdefault("last_xp", {})
    _learn_map_names(sessions, map_types, map_names)
    prev_xp = _xp_before(sessions, last_xp)
    quest_titles = state.setdefault("quest_titles", {})
    _learn_quest_titles(sessions, quest_titles)
    run = _RecRun(map_names, quest_titles, prev_xp)
    # The end of each character's previous session, to tell a login from a
    # chunk that only continues one (every chunk opens with a `session` record).
    last_end = state.setdefault("last_rec_t", {})
    run_end: dict[str, float] = {}
    # What a chunk leaves to the next one of its session (the zone in effect,
    # the last guide step's time), per character and chunk: the next chunk
    # may come in a later run, once this one is acked and gone from the file.
    # Without it a run that started mid-session sent its records with no zone
    # and its first step timed from the chunk, not the step before
    # (invariants, property 3: the same history in one run or several).
    chunk_ctx = state.setdefault("rec_ctx", {})
    for s in sessions:
        cid = s["char_id"]
        held = chunk_ctx.get(cid, {})
        cur, carried = _session_start(s, held)
        login = _is_login(s, carried, (run_end.get(cid), last_end.get(cid)))
        run_end[cid] = max(run_end.get(cid, 0), s["end"])
        _send_session(run, s, char_ids.get(cid, f"charid-{cid}"), cur, login, held, done, out)
        if held:
            # The newest few chunks are all a later run can continue from.
            chunk_ctx[cid] = {q: held[q] for q in sorted(held, key=int)[-8:]}
    for cid, v in prev_xp.items():
        if cid not in last_xp or v[0] >= last_xp[cid][0]:
            last_xp[cid] = v
    for cid, t in run_end.items():
        last_end[cid] = max(last_end.get(cid, 0), t)


def where_at(sessions: list[dict], char_ids: dict, map_names: dict, t: float):
    """(char, zone, map_id) of the session playing at epoch t, from the Recorder."""
    for s in sessions:
        if s["start"] - 60 <= t <= s["end"] + 60:
            zone = map_id = None
            for _, r in s["recs"]:
                if r["t"] > t:
                    break
                if r["kind"] in ("zone", "pos"):
                    p = parse_record(r["kind"], r["fields"])
                    map_id = p.get("map_id", map_id)
                    if r["kind"] == "zone" and p.get("zone"):
                        zone = p["zone"]
            if map_id is not None and str(map_id) in map_names:
                zone = map_names[str(map_id)]
            return char_ids.get(s["char_id"]), zone, map_id
    return None, None, None
