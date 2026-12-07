"""Flight paths and pattern vendors: data/travel-reference.json
(tools/travel_reference/export.py), read for the state block's unlocks and
the professions answer's "where to buy a pattern, and the route there".

- Taxi nodes and direct flights with their fares: Forever's client tables
  (TaxiNodes, TaxiPath), the top authority. A node's map spot is Polestar's
  (TravelData.lua), so a vendor's flight path is the nearest node of its
  side in the same zone.
- Recipe vendors (NPC, copper per vendor stack, limited stock, reputation)
  and where each vendor stands: Polestar's Codex.
- A flight's time is never in the tables: it is the character's own
  measured one, the median of the Recorder's taxi spans (taxi to land, the
  prep's `spans`) for that take-off and destination, with how many flights
  it rests on.
"""

from __future__ import annotations

import heapq
import json
import math
import threading
from pathlib import Path

_HERE = Path(__file__).resolve().parent
BUNDLED = (_HERE / "data" / "travel-reference.json", _HERE.parent / "data" / "travel-reference.json")
SRC_TAXI = "client tables (TaxiNodes, TaxiPath)"
SRC_VENDOR = "polestar codex (Recipes1.lua)"
STANDINGS = ("", "Hated", "Hostile", "Unfriendly", "Neutral", "Friendly", "Honored", "Revered", "Exalted")
# A vendor Polestar's recordings saw sell the pattern on Forever, listed first; one only Classic's databases list.
RECORDED = "recorded selling it on Forever (Polestar's recordings)"
UNRECORDED = "uncorroborated: only Classic's databases (Questie, pfQuest) list it; not in Polestar's Forever recordings"
FARE_NOTE = "the sum of the client's TaxiPath fares along the cheapest chain of known flight paths"

_lock = threading.Lock()
_ref: dict | None = None


def reference() -> dict:
    """The travel data, or {} when the file isn't there (answers then say the flight paths aren't named)."""
    global _ref
    with _lock:
        if _ref is None:
            p = next((p for p in BUNDLED if p.exists()), None)
            _ref = json.loads(p.read_text(encoding="utf-8")) if p else {}
        return _ref


def node(nid) -> dict | None:
    return (reference().get("taxi_nodes") or {}).get(str(nid))


def flies(n: dict, side: str | None) -> bool:
    """Whether a character of `side` may use node `n` (side unknown: any node a side may use)."""
    s = n.get("side")
    return s is not None and (side is None or s in ("both", side))


def named(ids) -> list[dict]:
    """Known node ids with their client names and zones, by zone then name."""
    out = []
    for nid in ids:
        n = node(nid) or {}
        out.append({"id": int(nid), "name": n.get("name"), "zone": n.get("zone")})
    return sorted(out, key=lambda r: (r["zone"] or "~", r["name"] or "~", r["id"]))


def measured(ask) -> dict[tuple[int, int], dict]:
    """(from node, to node) -> {median_s, n}: the character's own flights, taxi to land (the semantic
    layer's flights). A flight with a node missing is left out."""
    if ask is None:
        return {}
    rows = ask(metrics=["flights_landed", "flight_s_median"], group_by=["from_node", "to_node"])
    return {(int(r["from_node"]), int(r["to_node"])): {"median_s": round(float(r["flight_s_median"])),
                                                       "n": int(r["flights_landed"])}
            for r in rows if r.get("from_node") is not None and r.get("to_node") is not None
            and r.get("flight_s_median") is not None and r.get("flights_landed")}


def nearest(map_id, x, y, side: str | None) -> dict | None:
    """The flight path of `side` nearest to a spot (uiMap, map coordinates) in the same zone, else None."""
    best = None
    for nid, n in (reference().get("taxi_nodes") or {}).items():
        if n.get("map") != map_id or not flies(n, side) or x is None or y is None:
            continue
        d = math.hypot(n["x"] - x, n["y"] - y)
        if best is None or d < best[0]:
            best = (d, int(nid), n)
    if not best:
        return None
    return {"id": best[1], "name": best[2]["name"], "zone": best[2].get("zone")}


def fares_to(target: int, known: set[int]) -> dict[int, tuple[int, int]]:
    """known node -> (fare in copper, legs) to `target` over flights between known nodes (the game flies a
    character only through the flight paths it knows), cheapest first."""
    into: dict[int, list[tuple[int, int]]] = {}
    for a, b, c in reference().get("taxi_paths") or []:
        if a in known and b in known | {target}:
            into.setdefault(b, []).append((a, c))
    best: dict[int, tuple[int, int]] = {target: (0, 0)}
    todo = [(0, 0, target)]
    while todo:
        fare, legs, at = heapq.heappop(todo)
        if best.get(at, (math.inf, 0))[0] < fare:
            continue
        for a, c in into.get(at, ()):
            if fare + c < best.get(a, (math.inf, 0))[0]:
                best[a] = (fare + c, legs + 1)
                heapq.heappush(todo, (fare + c, legs + 1, a))
    best.pop(target)
    return best


def route(map_id, x, y, side: str | None, known: set[int] | None, times: dict | None = None) -> dict:
    """How to get to a spot: its zone's nearest flight path of the side, known or not, and from each known
    flight path the fare there (cheapest first) with the character's measured time where it flew it."""
    fly = nearest(map_id, x, y, side)
    if not fly:
        return {"flight_path": None, "why": "no flight path of the character's side in that zone in the "
                                            "client tables: walk from the nearest one"}
    out = {"flight_path": {**fly, "known": None if known is None else fly["id"] in known}, "src": SRC_TAXI}
    if known is None:
        out["unknown"] = "the known flight paths aren't read yet: open a flight map once with the Recorder on"
        return out
    if fly["id"] not in known:
        out["learn"] = f"walk or ride to {fly['name']} and talk to its flight master to learn it"
        return out
    rows = []
    for a, (fare, legs) in sorted(fares_to(fly["id"], known).items(), key=lambda kv: (kv[1], kv[0])):
        t = (times or {}).get((a, fly["id"]))
        rows.append({"from": (node(a) or {}).get("name"), "from_id": a, "copper": fare, "legs": legs,
                     **({"measured_s": t["median_s"], "flights": t["n"]} if t else {})})
    out.update(fly_from=rows, fare=FARE_NOTE,
               time=("measured_s: the median of the character's own flights on that route (flights: how many); "
                     "absent: never flown, the client tables carry no flight time"))
    return out


def pattern_vendors(item, side: str | None, known: set[int] | None = None, times: dict | None = None
                    ) -> list[dict]:
    """Who sells pattern `item` to a character of `side` (a vendor of the other side only is left out), with
    where it stands and the route there: the vendors Polestar's recordings saw on Forever first, then the
    cheapest."""
    ref = reference()
    r = (ref.get("recipe_vendors") or {}).get(str(item))
    if not r:
        return []
    out = []
    for v in r.get("vendors") or []:
        npc = (ref.get("npcs") or {}).get(str(v["npc"])) or {}
        if side and npc.get("side") not in (None, "both", side):
            continue
        row = {"npc": npc.get("name"), "npc_id": v["npc"], "copper": v.get("copper"),
               "limited_stock": "flagged" if v.get("limited") else "not flagged by the Codex",
               "zone": npc.get("zone"), "x": npc.get("x"), "y": npc.get("y"),
               "side": npc.get("side") or "not in the data", "src": SRC_VENDOR,
               "seen": RECORDED if v.get("recorded") else UNRECORDED}
        if npc.get("title"):
            row["title"] = npc["title"]
        if r.get("rep"):
            st = r["rep"]["standing"]
            row["needs"] = {"faction": r["rep"].get("name"), "faction_id": r["rep"].get("faction"),
                            "standing": STANDINGS[st] if 0 < st < len(STANDINGS) else st}
        if npc.get("map") is not None:
            row["route"] = route(npc["map"], npc.get("x"), npc.get("y"), side, known, times)
        out.append(row)
    return out
