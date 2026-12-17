"""Session plans: "what should I do for the next N hours".

`plan(env, char, hours, constraints, context)` gathers the character's state
and history (wowstats.plan.facts, game data only), lets the estimator
compute every number (wowstats.plan.estimate) and keeps the plan for a later
comparison (wowstats.plan.store). The text is the estimator's own, for
the full view; over MCP the client's model gets the facts and the priced
options, chooses, and check_plan checks its numbers. No model runs on the
server.

Only levelling is planned here; max-level PvE answers "not supported yet"
and points to the knowledge base. A PvP session is planned by the MCP's
plan_session itself (wowstats.mcp.plantools.pvp_session).
"""

from __future__ import annotations

import threading
import time

from wowstats import answerdeps, eventcache
from wowstats.durations import dur
from wowstats.money import price_text

from . import estimate as est_mod
from . import facts
from . import store as plan_store

_LOCK = threading.Lock()
_CACHE: dict = {}
CACHE_S = 120


# Striped, and the cache capped: one lock and one entry per name asked for
# grew without limit (review 0.6.0, S5).
_KEY_LOCKS = [threading.Lock() for _ in range(64)]
MAX_CACHED = 64


def inputs(env: dict, char: str | None = None, store=None, battlenet=None, gear_inputs=None,
           mode: str | None = None, pvp: bool | None = None, gear_key: tuple | None = None) -> dict:
    """facts.gather, kept two minutes: the MCP commands of one conversation
    read the same inputs. One gather per character at a time: the full
    view's page asks for the plan's status and the Dungeons panel at once,
    and two gathers side by side would read every event twice. Keyed by
    the person too (wowstats.tenancy): two people may name a character alike.
    `battlenet`: the item ids Battle.net says it wears now, read live by the
    caller (wowstats.quests.with_battlenet); in the key, so an answer made
    with them never reaches a caller without them. None means the caller
    excludes Battle.net. Even with no worn items, a gear read that allows
    Battle.net can use the API's level, class or talents.
    `gear_inputs`: a callable returning the doll's gear inputs
    (wowstats.views.Views.gear_inputs), called only when the cache misses;
    in the key too, so an answer scored like the doll never reaches a caller
    that didn't ask for it. `gear_key`: what those inputs read
    (Views.inputs_key: the stores, Battle.net's profile series among them,
    and the settings), so a caller that turned Battle.net off never reads
    inputs worked out with it, and the page and the MCP share one gather
    when theirs are equal. And the spec the gear is scored for (WEIGHTS):
    the page and the MCP once shared an entry whichever of them filled it,
    each with its own spec (review-3)."""
    base = _event_inputs(env, char, store, battlenet, gear_inputs, mode, pvp, gear_key)
    return facts.with_reviews(env, char, base)


def _event_inputs(env, char, store, battlenet, gear_inputs, mode, pvp, gear_key):
    # A saved plan changes its reviews immediately. The store events and gear
    # used to build the input tables depend on their own generations and settings.
    from wowstats.eventstore import events_location, generation, generation_of
    from wowstats.stores import tenant_of
    from wowstats.views import parse_weights

    bn = tuple(sorted(set(battlenet or ())))
    scoring = tuple(sorted(parse_weights(env.get("WEIGHTS") or "").items()))
    # `mode`: the weights' mode the gear is scored in (gear.mode_key; None:
    # Leveling), in the key like the spec (gear options with mode pve once
    # answered with the Leveling picks, MCP eval pve_shoulder, 2026-11-24).
    # `pvp`: whether PvP rewards count (wowstats.gearmode; None: the
    # character's saved toggle), in the key like the mode.
    from wowstats import gearmode

    character = char or env.get("DEFAULT_CHAR") or ""
    if mode is None:
        mode = gearmode.saved(env, character)
    if pvp is None:
        pvp = gearmode.pvp(env, character)
    # The events' location first: the write generation below counts per
    # location, so two stores of one process (the tests' demo stand-ins, a
    # degraded copy beside the full one) each hold a generation 1, and a
    # character of the same name was answered from the other store's inputs
    # for CACHE_S (#461's CI shard 1: the Dungeons panel with no rested XP).
    where = getattr(store, "vl_url", None) if store is not None else events_location(env)
    # No worn item from Battle.net reads as none asked (quests._found): the
    # pages' [] and the MCP's None are one entry (#752: the plan's inputs were
    # gathered twice a rebuild, 2 to 4 s each on a long history).
    key = (where, tenant_of(env, store), (char or env.get("DEFAULT_CHAR") or "").lower(),
           bn or None, gear_inputs is not None, gear_key,
           scoring, mode, pvp,
           # The person's state folder: their plans and kept analysis are read
           # in here, never another folder's on the same store (#689).
           (env.get("ANALYSIS_STATE_DIR") or "").strip())
    with _LOCK:
        lock = _KEY_LOCKS[hash(key) % len(_KEY_LOCKS)]
    # The events' write generation (wowstats.eventstore): inputs gathered
    # before an upload this process took are out of date however young.
    gen = generation_of(store) if store is not None else generation(events_location(env), tenant_of(env))
    from wowstats import calltrace

    with calltrace.held(lock, "plan_inputs_lock"):
        with _LOCK:
            hit = _CACHE.get(key)
            if hit and time.time() - hit[0] < CACHE_S and hit[3] == gen \
                    and answerdeps.holds(getattr(hit[2], "deps", None)):  # a plan or gear choice since: again
                eventcache.replay(hit[2])  # the answer says the data it was gathered from (as_of)
                calltrace.count("plan_inputs_hit")
                return hit[1]
        calltrace.count("plan_inputs_miss")
        with calltrace.stage("plan_gather"):
            inp, seen = eventcache.computed(lambda: facts.gather(
                env, char, store=store, battlenet=bn, gear_inputs=gear_inputs() if gear_inputs is not None else None,
                mode=mode, pvp=pvp, include_reviews=False))
        with _LOCK:
            now = time.time()
            # Expired entries go as soon as anything is kept: a plan's inputs
            # hold a character's whole state, and nobody reads them again.
            for k in [k for k, v in _CACHE.items() if now - v[0] >= CACHE_S]:
                del _CACHE[k]
            _CACHE[key] = (now, inp, seen, gen)
            while len(_CACHE) > MAX_CACHED:
                _CACHE.pop(min(_CACHE, key=lambda k: _CACHE[k][0]), None)
        return inp


def prune(now: float | None = None) -> int:
    """Drop the inputs past CACHE_S (the builder's pass, wowstats.ui.main):
    `inputs` drops them only when it keeps another, so a rebuild's last
    gathers stayed at idle until the next one, though nobody reads them
    again (11 MiB for one demo character, 2026-12-05). Returns how many."""
    now = time.time() if now is None else now
    with _LOCK:
        gone = [k for k, v in _CACHE.items() if now - v[0] >= CACHE_S]
        for k in gone:
            del _CACHE[k]
    return len(gone)


def compute(env: dict, char: str | None = None, hours: float | None = None, constraints: str = "",
            context: str | None = None, store=None, battlenet=None) -> dict:
    return est_mod.estimate(inputs(env, char, store, battlenet), hours, constraints, context)


def plan(env: dict, char: str | None = None, hours: float | None = None, constraints: str = "",
         context: str | None = None, store=None, battlenet=None, options=None) -> dict:
    """The plan: {markdown, writer, checked, estimate}. `markdown` is the
    estimator's own text, which the full view shows. `options(inp, e)`:
    the caller's priced options over the same inputs (plan_session:
    wowstats.plan.price), returned as `options` and their numbers kept with
    the plan, so check_plan accepts a write-up that picks a runner-up."""
    from . import price
    from . import write as writer

    inp, seen = eventcache.computed(lambda: inputs(env, char, store, battlenet))
    e = est_mod.estimate(inp, hours, constraints, context)
    if not e.get("supported"):
        return {"markdown": e["message"], "writer": "estimator", "checked": True, "estimate": e}
    # The cached inputs may predate a run the player has already entered.
    e["made_t"] = time.time()
    priced = options(inp, e) if options else None
    if priced:
        e["option_facts"] = {**price.texts(priced["options"]), **(priced.get("coach_facts") or {})}
    at = eventcache.as_of(seen, inp["who"]["char"])
    plan_store.save(env, inp["who"]["char"], {**e, "as_of": at} if at else e, inp)
    return {"markdown": writer.fallback(e), "writer": "estimator", "checked": True, "estimate": e,
            **({"options": priced} if priced else {})}


def rate_of(window: dict | None, field: str) -> str | None:
    return (price_text(window[field], "round") + "/h") if window and window.get(field) is not None else None


def rate_all(gr: dict) -> str | None:
    """The all-time net rate, when another window projects (else it is the rate itself)."""
    return rate_of(gr.get("all_time"), "net_copper_per_hour") if gr.get("window") == "recent" else None


def status(env: dict, char: str | None = None, store=None, battlenet=None, gear_inputs=None, *, archive=False,
           gear_key: tuple | None = None) -> dict:
    """For the full view: the mount goal and how the last plan went."""
    inp = inputs(env, char, store, battlenet, gear_inputs, gear_key=gear_key)
    p = est_mod.pace(inp)
    m = est_mod.mounts(inp, p)
    revs = inp.get("plan_reviews") or []
    tiers = [{"level": t["level"], "need": price_text(t["need_copper"], "round"),
              "left": price_text(t["left_copper"], "round"),
              "bought": t["bought"], "may_be_trained": t.get("may_be_trained", False), "behind": t["behind"],
              "pct": round(100 * (1 - t["left_copper"] / t["target_copper"]))
              if t["target_copper"] and t["left_copper"] is not None else None,
              "quest": t.get("quest"), "trainer_alternative": price_text(t.get("trainer_alternative_copper"), "round"),
              "eta": dur(t["eta_played_s"], minute=True) if t.get("eta_played_s") is not None else None,
              "eta_all_time": dur(t["eta_all_time_played_s"], minute=True)
              if t.get("eta_all_time_played_s") is not None else None, "purse_fell": t.get("purse_fell", False),
              "eta_income": dur(t["eta_income_played_s"], minute=True)
              if t.get("eta_income_played_s") is not None else None,
              "eta_level": t.get("eta_level"), "source": (t.get("source") or {}).get("source_type"),
              **({"eta_why": t["eta_why"]} if t.get("eta_why") else {})}
             for t in m["tiers"]]
    gr = (inp.get("gold_rate") or {})
    last = revs[-1] if revs else None
    return {"available": True, "char": inp["who"]["char"], "coaching_route": inp.get("coaching_route") or {},
            "gold": price_text(m["gold_copper"], "round"),
            "gold_rate": (price_text(gr["copper_per_hour"], "round") + "/h") if gr.get("copper_per_hour") is not None
            else None, "gold_rate_n": gr.get("n"), "gold_rate_window": gr.get("window_text"),
            **({"gold_rate_why": gr.get("why")} if gr.get("copper_per_hour") is None and gr.get("why") else {}),
            "gold_rate_all_time": rate_all(gr), "gold_income_rate": rate_of(gr.get("recent") or gr.get("all_time"),
                                                                "income_copper_per_hour"),
            "purse_fell_why": (m.get("purse_fell") or {}).get("why"),
            "tiers": tiers, "unknown": m.get("unknown") or [],
            "review": None if not last else {
                "hours": last["hours"], "ratio": last["ratio"], "end_planned": last["end_planned_level"],
                "end_actual": last["end_actual_level"], "checkpoints": len(last["checkpoints"]),
                "missed": last["missed"]},
            "dungeon_forecasts": plan_store.dungeon_review(env, inp, archive=archive),
            "calibration": inp.get("calibration")}
