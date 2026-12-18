"""/api/fights from fights that carry their context, through the server's own
code: wow-fight rows as the shipper sends them (tests/test_fight_detail.py's
helpers) prepared into a layer (prep.build, semantic.local), each fight's
build from storemodels.fight_builds and the answer from killspeed.answer,
as Views.fights joins them. The docs demo's fights predate the context, so
the page's Fights block with a mix and a like-for-like index is checked on
this one (tests/test_page_blocks_browser.py).

Made up: three talent builds. The second against the first has an index
(30 fights each, the same mix: level gaps -3..+3, single and double pulls,
a pet on every fight, chains of two); the third has 3 fights, under the minimum, so its
index is null with the server's reason (without it, the newest build is
the second and its index is the sentence's)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from tests.test_fight_detail import CHAR, T0, creature, fight, rec
from wow_forever_coach import killspeed, storemodels
from wow_forever_coach.analysis import prep, semantic

PET = {"pet_npc": 1234, "pet_kind": "pet", "pet_units": 1, "pet_damage_taken": 200, "pet_hp_start": 950,
       "pet_hp_start_max": 1000, "pet_hp_end": 700, "pet_hp_max": 1000}
STATE = {"hp_start": 2200, "hp_start_max": 2368, "start_s": -1.5, "hp_end": 1500, "hp_end_max": 2368,
         "end_s": 19.0, "power_type": "mana", "power_start": 900, "power_start_max": 1000}
GAPS = (-3, -1, 0, 1, 3)  # the mobs' level against the character's 32


def _fights(start: int, n: int, dur: float, damage: int) -> list[dict]:
    """Chains of two: 10 s after an even fight (CHAIN_GAP_S is 20), 40 s
    after an odd one; every other chain ends near full health, so ready."""
    out, t = [], start
    for i in range(n):
        two = i % 3 == 0  # a third of the pulls are doubles
        level = 32 + GAPS[i % len(GAPS)]
        mobs = [creature(900000 + start + i * 2 + k, 1000, level=level) for k in range(2 if two else 1)]
        state = {**STATE, "hp_end": 2300} if i % 4 == 1 else STATE
        out.append(fight(t, mobs, **state, **PET, duration_s=dur * (2 if two else 1),
                         active_s=dur * (2 if two else 1), damage=damage * (2 if two else 1),
                         damage_pet=damage // 4, damage_taken=150, damage_others=0,
                         kills=2 if two else 1))
        t += round(dur * (2 if two else 1)) + (10 if i % 2 == 0 else 40)
    return out


def rows(third: bool) -> list[dict]:
    return [rec(0, "session", 0, level=32), rec(1, "group", 1, size=0),
            *_fights(100, 30, 16.0, 1500), *_fights(4000, 30, 15.0, 1560),
            *(_fights(8000, 3, 14.0, 1600) if third else [])]


SPANS = ((0, 3000, "0/5/26"), (3500, 7000, "0/10/21"), (7500, 10000, "0/15/16"))


def answer(third: bool = True) -> dict:
    """`third`: with the third build, whose index is null with its reason."""
    layer, ro = semantic.local(prep.build(rows(third), CHAR, None))

    def run(q):
        return semantic.run(layer, ro, q)

    got = run({"metrics": ["damage", "fight_s", "fight_active_s", "fight_kills"],
               "group_by": ["fight_t", "level", "zone", "fight_context"], "order_by": ["fight_t"], "limit": 500})
    fights = [{**json.loads(r["fight_context"] or "{}"), "fight_t": r["fight_t"],
               "t_end": float(r["fight_t"]) + float(r["fight_s"] or 0), "level": r["level"], "zone": r["zone"],
               "damage": r["damage"], "active_s": r["fight_active_s"], "kills": r["fight_kills"]}
              for r in (dict(zip(got["columns"], x, strict=True)) for x in got["rows"])]
    def iso(t):
        return datetime.fromtimestamp(T0 + t, UTC).isoformat().replace("+00:00", "Z")

    spans = [{"source": "foreverdb", "build": b, "from": iso(a), "until": iso(z), "from_t": float(T0 + a),
              "until_t": float(T0 + z), "points": 31, "spec": "Shadow", "trees": []} for a, z, b in SPANS]
    return {"char": CHAR, **killspeed.answer(run, storemodels.fight_builds(fights, spans, ("foreverdb",)))}
