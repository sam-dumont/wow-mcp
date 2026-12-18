from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .events import Out, char_of, dated, iso
from .lua import read_sv_versions

# ---------------------------------------------------------------------------
# The roster: every character any local file knows, not only Polestar's
# ---------------------------------------------------------------------------

def char_folders(acct: Path) -> list[Path]:
    """Each character's WTF folder in an account folder: <realm>/<char>/."""
    return [d for d in sorted(acct.glob("*/*")) if d.is_dir() and d.parent.name != "SavedVariables"]


def roster(acct: Path) -> dict[str, dict]:
    """Every character of one account folder: its WTF folder
    (<realm>/<char>/, written at each login), Polestar's alts list and
    Syndicator's characters. Auctionator keeps nothing per character.
    char -> what is known: realm, race, class, faction, money, level, last
    seen, and which sources know it. Sex and guild are Battle.net's (owner,
    2026-11-20), not read here."""
    chars: dict[str, dict] = {}

    def put(char: str, source: str, **kv) -> None:
        c = chars.setdefault(char, {"sources": set(), "seen": 0.0})
        c["sources"].add(source)
        for k, v in kv.items():
            if k == "seen":
                c["seen"] = max(c["seen"], v or 0.0)
            elif v not in (None, "") and c.get(k) in (None, ""):
                c[k] = v

    for d in char_folders(acct):
        times = [f.stat().st_mtime for f in d.rglob("*") if f.is_file()]
        put(char_of(d.name), "folder", folder=d, seen=max(times, default=0.0), realm=d.parent.name)
    for db in read_sv_versions(acct / "SavedVariables" / "Polestar.lua"):
        for key, c in ((((db.get("PolestarDB") or {}).get("alts") or {}).get("chars")) or {}).items():
            if isinstance(c, dict):
                put(char_of(c.get("name") or str(key).split("-")[0]), "polestar",
                    seen=c.get("seen") if isinstance(c.get("seen"), (int, float)) else 0.0,
                    level=c.get("level"), race=c.get("race"), **{"class": c.get("class")},
                    faction=c.get("faction"))
    synd = next(iter(read_sv_versions(acct / "SavedVariables" / "Syndicator.lua")), None) or {}
    for c in (((synd.get("SYNDICATOR_DATA") or {}).get("Characters")) or {}).values():
        det = (c or {}).get("details") if isinstance(c, dict) else None
        if not isinstance(det, dict) or not det.get("character"):
            continue
        put(char_of(str(det["character"])), "syndicator", race=det.get("race"),
            **{"class": det.get("className")}, faction=det.get("faction"),
            money_copper=c.get("money") if isinstance(c.get("money"), int) else None)
    return chars


def extract_roster(chars: dict[str, dict], state: dict, out: Out) -> None:
    """A wow-character snapshot for each character Polestar doesn't track
    (Polestar's own logout snapshots cover the others), each time what is
    known about it changes. Its time is the newest file in its WTF folder:
    the client writes them at login and logout."""
    sent = state.setdefault("roster", {})
    for char, c in sorted(chars.items()):
        if "polestar" in c["sources"]:
            continue
        ev = {"realm": c.get("realm"), "race": c.get("race"), "class": c.get("class"),
              "faction": c.get("faction"), "money_copper": c.get("money_copper"),
              "level": c.get("level"), "source": ",".join(sorted(c["sources"]))}
        digest = hashlib.sha1(json.dumps(ev, sort_keys=True).encode()).hexdigest()[:12]
        if sent.get(char) == digest:
            continue
        sent[char] = digest
        what = " ".join(str(x).title() for x in (c.get("race"), c.get("class")) if x)
        at, basis = dated(c["seen"] or None)
        out.emit({"_time": iso(at), "feed": "wow-character", "char": char, "at_basis": basis,
                  "source_id": f"character:{char}:{digest}",
                  "_msg": f"{char}: {what or 'only its WTF folder'} ({ev['source']})", **ev})
