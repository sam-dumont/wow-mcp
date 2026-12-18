from __future__ import annotations

import calendar
import re
import time
from datetime import datetime
from pathlib import Path

from .cbor import CborError, cbor_decode
from .common import log
from .datanames import names
from .events import Out, char_of, iso
from .lua import read_sv_versions

# ---------------------------------------------------------------------------
# Auctionator (account SavedVariables/Auctionator.lua): your own price scans
# ---------------------------------------------------------------------------

# Auctionator counts days from time({year=2020, month=1, day=1, hour=0}): local
# midnight on the player's machine, then whole 86400 s days (Constants/Main.lua).
FACTIONS = ("Alliance", "Horde", "Neutral")


def _text(v) -> str:
    return v.decode("utf-8", errors="replace") if isinstance(v, bytes) else str(v)


def _plain(v):
    """A table read in raw mode, with bytes keys and strings made text."""
    if isinstance(v, dict):
        return {_text(k) if isinstance(k, bytes) else k: _plain(x) for k, x in v.items()}
    return _text(v) if isinstance(v, bytes) else v


def _auctionator_realm(blob, realm: str):
    """A realm is a Lua item table, one CBOR map, or numbered chunks of CBOR."""
    if isinstance(blob, bytes):
        try:
            return cbor_decode(blob)
        except (CborError, TypeError) as e:
            log(f"auctionator: cannot decode {realm}: {e}")
            return None
    if isinstance(blob, dict) and blob.get(b"serialized") is True:
        # Auctionator's PartsSerialize sets this marker beside the numbered
        # CBOR strings. It is metadata, not a price chunk.
        blob = {k: v for k, v in blob.items() if isinstance(k, int) and k > 0}
    if isinstance(blob, dict) and all(isinstance(v, bytes) for v in blob.values()):
        data = {}
        # Numbered chunks precede any named keys in an unfamiliar Lua table.
        for key in sorted(blob, key=lambda k: (0, k) if isinstance(k, (int, float)) else (1, _text(k))):
            try:
                chunk = cbor_decode(blob[key])
            except (CborError, TypeError) as e:
                log(f"auctionator: cannot decode {realm} chunk {_text(key)}: {e}")
                continue
            if isinstance(chunk, dict):
                data.update(chunk)
        return data
    return _plain(blob)


def auctionator_db(acct: Path) -> dict[str, dict]:
    """realm key -> {item key -> {"l": {day: copper}, "h": ..., "a": ..., "m": copper}},
    merged over Auctionator.lua and its .bak."""
    merged: dict[str, dict] = {}
    for db in reversed(read_sv_versions(acct / "SavedVariables" / "Auctionator.lua", raw=True)):
        prices = db.get("AUCTIONATOR_PRICE_DATABASE")
        if not isinstance(prices, dict):
            continue
        for key, blob in prices.items():
            realm = _text(key)
            if realm == "__dbversion":
                continue
            data = _auctionator_realm(blob, realm)
            # A realm Auctionator emptied keeps its bookkeeping alone
            # ({"version": 2}, CBOR bytes): nothing to read, nothing lost
            # (2026-12-08 backfill: the only archived content that warned).
            kept = isinstance(data, dict) and bool(data) and all(_text(k) == "version" for k in data)
            if blob and not kept and (not isinstance(data, dict) or not any(isinstance(v, dict) for v in data.values())):
                log(f"auctionator: {realm} gave 0 items from a non-empty value ({type(blob).__name__})")
            if not isinstance(data, dict):
                continue
            items = merged.setdefault(realm, {})
            for key, rec in data.items():
                if not isinstance(rec, dict):
                    continue
                # A day's numbers only widen while it lasts: lowest low,
                # highest high, most listed, whichever file saw them.
                cur = items.setdefault(str(key), {"l": {}, "h": {}, "a": {}})
                hi = rec.get("h") if isinstance(rec.get("h"), dict) else {}
                lo = rec.get("l") if isinstance(rec.get("l"), dict) else {}
                # Auctionator leaves l out when it equals h: the day's low is h then.
                lows = {**hi, **lo}
                for f, days, pick in (("l", lows, min), ("h", hi, max), ("a", rec.get("a"), max)):
                    for day, v in (days if isinstance(days, dict) else {}).items():
                        v = _num(v)
                        if v is None:
                            continue
                        old = cur[f].get(str(day))
                        cur[f][str(day)] = v if old is None else pick(old, v)
    return merged


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _max(a, b):
    return b if a is None else a if b is None else max(a, b)


def _price_twin(seen: dict, realm: str, realm_name: str, faction: str | None, rest: str, lo, hi, av) -> bool:
    """True when the same item and day was already sent under the realm's
    other Auctionator key (and the numbers are no wider): Auctionator keys
    a realm "Realm Faction" on a faction auction house and "Realm" on a
    shared one, and moves an account's prices from one key to the other
    with the same numbers. On 2026-11-18/19 that sent one account's 1,347
    prices twice, once per key. The twin's record is copied under this key,
    so a later change of the day still counts from it."""
    twins = ([f"price:{realm_name}:{rest}"] if faction else
             [f"price:{realm} {f}:{rest}" for f in FACTIONS])
    for t in twins:
        prev = seen.get(t)
        if prev and [min(lo, prev[0]), _max(hi, prev[1]), _max(av, prev[2])] == prev[:3]:
            seen[f"price:{realm}:{rest}"] = list(prev)
            return True
    return False


def extract_auctionator(acct: Path, char: str | None, state: dict, out: Out) -> None:
    """One wow-prices event per item and scan day. A day's numbers can still
    move while it lasts (Auctionator keeps the day's lowest and highest
    minimum buyout and the most it saw listed), so a change sends the day
    again with the next `rev`; readers keep the highest rev per source_id."""
    seen = state.setdefault("prices", {})
    day_zero = time.mktime((2020, 1, 1, 0, 0, 0, 0, 0, -1))
    item_names = names("Items")
    for realm, items in auctionator_db(acct).items():
        realm_name, faction = realm, None
        head, _, tail = realm.rpartition(" ")
        if tail in FACTIONS and head:  # the legacy auction house keys "Realm Faction"
            realm_name, faction = head, tail
        for key, rec in items.items():
            if not isinstance(rec, dict):
                continue  # "version" and other bookkeeping
            key = str(key)
            m = re.match(r"^(?:g:)?(\d+)", key)
            item_id = int(m.group(1)) if m else None
            hi_d, lo_d, av_d = (rec.get(f) if isinstance(rec.get(f), dict) else {} for f in ("h", "l", "a"))
            for day in sorted(set(hi_d) | set(lo_d), key=lambda d: int(d) if str(d).isdigit() else 0):
                if not str(day).isdigit():
                    continue
                hi, lo, av = _num(hi_d.get(day)), _num(lo_d.get(day)), _num(av_d.get(day))
                lo = lo if lo is not None else hi
                if lo is None:
                    continue
                sid = f"price:{realm}:{key}:{day}"
                prev = seen.get(sid)
                if prev is None and _price_twin(seen, realm, realm_name, faction, f"{key}:{day}", lo, hi, av):
                    continue
                if prev:  # within a day the numbers only widen: merge, never go back
                    lo, hi, av = min(lo, prev[0]), _max(hi, prev[1]), _max(av, prev[2])
                    if [lo, hi, av] == prev[:3]:
                        continue
                rev = prev[3] + 1 if prev else 1
                seen[sid] = [lo, hi, av, rev]
                t = day_zero + int(day) * 86400
                name = item_names.get(item_id) if item_id is not None else None
                out.emit({"_time": iso(t), "feed": "wow-prices", "char": char, "source_id": sid, "rev": rev,
                          "_msg": f"{name or key}: lowest {round(lo)} copper on {datetime.fromtimestamp(t):%Y-%m-%d}",
                          "item_id": item_id, "item_key": key, "item_name": name,
                          "price_copper": round(lo), "price_high_copper": round(hi) if hi is not None else None,
                          "available": int(av) if av is not None else None,
                          "scan_day": datetime.fromtimestamp(t).strftime("%Y-%m-%d"),
                          "realm": realm_name, "faction": faction})


# ForeverDB 0.24+ (Auctions.lua) scans the auction house it is open at and
# keeps each house apart: ForeverDB_DB.auctions (ahPrivate when "Share prices
# with ForeverDB" is off) ["<realm>|<A|H|N>"] = {r, f, t, b, m, n, i,
# d = {["YYYY-MM-DD" (UTC)] = {["<itemID>[:<suffix>]"] = "min,median,max
# quantity,max auctions,scans"}}}, per unit, the last 14 days. Auctionator
# can't do that on Forever: it keys its prices by the ruleset and the
# player's faction ("PvE Alliance", Source_ModernAH/Variables/Main.lua), so
# a scan at the neutral goblin house (Blackwater) lands under the player's
# own faction. ForeverDB's scans are what makes Blackwater a market of its own.
FDB_HOUSES = {"A": "Alliance", "H": "Horde", "N": "Neutral"}
# The client's realm name on Forever is "<host> Realm <n> <ruleset>";
# Auctionator spells the ruleset alone (wow_forever_coach.ahsource.ruleset_key).
_FDB_REALM = re.compile(r"^.*\bRealm \d+\s+(?=\S)")


def extract_foreverdb_auctions(acct: Path, char: str | None, state: dict, out: Out) -> None:
    """One wow-prices event per house, item and UTC day of ForeverDB's
    daily summaries, with the house's faction (Neutral for Blackwater). A
    day's numbers only move while it lasts: a change sends the day again
    with the next `rev`."""
    seen = state.setdefault("fdb_prices", {})
    item_names = names("Items")
    for db in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")[:1]:
        root = db.get("ForeverDB_DB") if isinstance(db, dict) else None
        if not isinstance(root, dict):
            continue
        for kind in ("auctions", "ahPrivate"):
            houses = root.get(kind)
            for hkey, house in (houses.items() if isinstance(houses, dict) else ()):
                if not isinstance(house, dict):
                    continue
                realm, _, side = str(hkey).rpartition("|")
                faction = FDB_HOUSES.get(str(house.get("f") or side))
                ruleset = _FDB_REALM.sub("", str(house.get("r") or realm).strip())
                days = house.get("d")
                if not faction or not ruleset or not isinstance(days, dict):
                    continue
                for day, items in days.items():
                    if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(day)) or not isinstance(items, dict):
                        continue
                    t = calendar.timegm(time.strptime(str(day), "%Y-%m-%d"))
                    for key, rec in items.items():
                        parts = [_num(_to_num(p)) for p in str(rec).split(",")]
                        lo = parts[0] if parts else None
                        if not lo or lo <= 0:
                            continue
                        av = parts[2] if len(parts) > 2 else None
                        key = str(key)
                        m = re.match(r"^(\d+)", key)
                        item_id = int(m.group(1)) if m else None
                        sid = f"price:foreverdb:{ruleset}|{faction}:{key}:{day}"
                        now = [lo, av]
                        prev = seen.get(sid)
                        if prev and prev[:2] == now:
                            continue
                        rev = prev[2] + 1 if prev else 1
                        seen[sid] = [*now, rev]
                        name = item_names.get(item_id) if item_id is not None else None
                        out.emit({"_time": iso(t), "feed": "wow-prices", "char": char, "source_id": sid, "rev": rev,
                                  "_msg": f"{name or key}: lowest {round(lo)} copper on {day} ({faction} house)",
                                  "item_id": item_id, "item_key": key, "item_name": name,
                                  "price_copper": round(lo),
                                  "available": int(av) if av is not None else None,
                                  "scan_day": str(day), "realm": ruleset, "faction": faction,
                                  "house_from": "foreverdb"})


# Forever Profiteer (optional) keeps the player's own scans in
# SavedVariables/ForeverProfiteer.lua: ForeverProfiteerDB.realms["?-<Alliance|
# Horde|Neutral>"].prices[<itemID>] = {min buyout per unit, quantity, scan time}
# per house, the item's newest scan only. The addon spells the realm "?", so
# the ruleset comes from Polestar's characters ("<Name>-<realm>"). Only the
# player's own scans are read: ForeverProfiteer_Data/Data.lua (the addon's
# server data) is never read.
PROFITEER_HOUSES = {"Alliance": "Alliance", "Horde": "Horde", "Neutral": "Neutral"}


def polestar_rulesets(acct: Path) -> dict[str, str]:
    """char -> ruleset (as Auctionator spells it) from Polestar's alts keys "<Name>-<realm>"."""
    out: dict[str, str] = {}
    for db in read_sv_versions(acct / "SavedVariables" / "Polestar.lua")[:1]:
        alts = (((db.get("PolestarDB") or {}).get("alts") or {}).get("chars")) if isinstance(db, dict) else None
        for key, c in (alts.items() if isinstance(alts, dict) else ()):
            name, _, realm = str(key).rpartition("-")
            ruleset = _FDB_REALM.sub("", realm.strip())
            if name and ruleset:
                out[char_of((c.get("name") if isinstance(c, dict) else None) or name)] = ruleset
    return out


def extract_profiteer(acct: Path, char: str | None, state: dict, out: Out) -> None:
    """One wow-prices event per house, item and scan of Forever Profiteer
    (each scan its own event: within a day the latest scan wins, not the
    lowest), with the house's faction (Neutral for Blackwater) and
    `scan_at`, the scan's own time. An item is sent again only when a newer
    scan priced it."""
    path = acct / "SavedVariables" / "ForeverProfiteer.lua"
    if not path.exists():
        return
    rulesets = polestar_rulesets(acct)
    ruleset = (next(iter(set(rulesets.values()))) if len(set(rulesets.values())) == 1
               else rulesets.get(char or ""))
    if not ruleset:
        log("profiteer: no ruleset from Polestar's characters; prices not sent")
        return
    seen = state.setdefault("profiteer_prices", {})
    item_names = names("Items")
    for db in read_sv_versions(path)[:1]:
        realms = (db.get("ForeverProfiteerDB") or {}).get("realms") if isinstance(db, dict) else None
        for hkey, house in (realms.items() if isinstance(realms, dict) else ()):
            faction = PROFITEER_HOUSES.get(str(hkey).rpartition("-")[2])
            prices = house.get("prices") if isinstance(house, dict) else None
            if not faction or not isinstance(prices, dict):
                continue
            for key, rec in prices.items():
                if not isinstance(rec, dict):
                    continue
                lo, qty, at = _num(rec.get(1)), _num(rec.get(2)), _num(rec.get(3))
                key = str(key)
                if not lo or lo <= 0 or not at or not key.isdigit():
                    continue
                at, mark = int(at), f"{ruleset}|{faction}:{key}"
                if at <= seen.get(mark, 0):
                    continue
                seen[mark] = at
                item_id, day = int(key), datetime.fromtimestamp(at).strftime("%Y-%m-%d")
                name = item_names.get(item_id)
                out.emit({"_time": iso(at), "feed": "wow-prices", "char": char,
                          "source_id": f"price:profiteer:{mark}:{at}", "rev": 1,
                          "_msg": f"{name or key}: lowest {round(lo)} copper on {day} ({faction} house)",
                          "item_id": item_id, "item_key": key, "item_name": name, "price_copper": round(lo),
                          "available": int(qty) if qty is not None else None, "scan_day": day, "scan_at": at,
                          "realm": ruleset, "faction": faction, "house_from": "profiteer"})


def _to_num(s: str):
    try:
        return float(s) if "." in s else int(s)
    except ValueError:
        return None
