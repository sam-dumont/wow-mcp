"""How the player plays, in one read: character_summary's `play`.

The first A/B of the analyst stage (2026-11-29) saw each answer rebuild the
same picture in 37 to 569 calls: the solo share, where the XP comes from,
the time on foot, the downtime between pulls, the deaths, the gold an hour.
`profile` reads it once from the semantic layer's own metrics (each field
names them under `metrics`: query_metric gives the same numbers and cuts them
by level, zone or week). A share nobody defined as a metric is its two sides
divided here, both sides shown.

Several addons cover a fact, and a player may miss any of them (owner,
2026-11-30: "if one addon is not there we do our best"). Each field goes
down its own chain, the most accurate source first, and says which one
answered (`source`), how (`basis`), on how much (`n`, `n_of`) and what that
source cannot see (`cannot_see`). `unknown` only when the whole chain is
empty, with every source it tried.

The chains, as the data stands:
- group: the Recorder's group records; then Polestar's dungeon runs and the
  logged fights' damage by others, which say part of it and no share.
- travel: the Recorder's positions; nothing else records movement.
- xp_by_source: the Recorder's XP lines; nothing else splits XP by source.
- downtime: the Recorder's combat spans (all the play), then the combat
  log's fights (the logged sessions only).
- deaths: the Recorder's death records, then the combat log's own deaths
  (inside the logged fights only, so no total).
- gold: the sheets' money between two readings (net), the training the
  Recorder saw (spent: the purse's own fall around a trainer visit, else
  the price the trainer's window asked, else Forever's list price; never
  a Classic table's price), their
  sum (income) and the quest money recorded, over the Recorder's online
  time; with no online time, the amounts with no rate. Nothing records a
  repair, a purchase, a sale or a fare: they stay in `unexplained`.
- professions: the character sheet, then the Recorder's newest skill-up per
  profession.
- pull_size: the combat log's attackers at once; then the Recorder's kills
  per pull.
- damage_make_up: the combat log; nothing else measures damage.
- kill_speed: the combat log's fights, by level and around each change,
  with their mix and like-for-like index; the Recorder's kill speed has no
  mix of pulls (kill_speed_combat_s).
Battle.net's profile read (wowstats.exporter) keeps the level, talents, worn
gear and achievements: none of these nine facts, so it is the last rung of
no chain here (parked 2026-11-30 for professions).
"""

from __future__ import annotations

import re
from collections import defaultdict

from wowstats import fightmix
from wowstats.durations import dur
from wowstats.money import price_text

OFF = "(/psrec on, then /reload; an old Recorder: update it)"
NO_FIGHTS = "no fight logged: the combat log isn't shipped or Advanced Combat Logging is off (coverage.combatlog)"
SPELLS = 4
RECORDER, COMBATLOG, SHEET = "Recorder", "combat log", "character sheet"
BNET_NONE = "Battle.net's profile read holds none"


def _one(m, *names, **q) -> dict:
    return (m.ask(metrics=list(names), **q) or [{}])[0]


def _share(part, whole) -> float | None:
    return round(part / whole, 2) if part is not None and whole else None


def _n(v):
    return int(v) if isinstance(v, float) and v.is_integer() else v


def _unknown(why: str, *metrics: str) -> dict:
    return {"unknown": why, "metrics": list(metrics)}


def _lines() -> dict[int, str]:
    """The profession skill lines with their names (Cooking, First Aid and
    Fishing too): the lines Polestar's profession guides train, as
    data/trainers-reference.json keeps them. Riding, the weapon skills, the
    languages and Forever's sub-lines of a profession are not in it."""
    from wowstats import trainers

    return {int(k): str(v.get("name")) for k, v in (trainers.data().get("professions") or {}).items()
            if v.get("name")}


def _group(m, t: dict) -> dict:
    names = ("solo_s", "grouped_s", "group_unknown_s", "group_share", "dungeon_s", "dungeon_share")
    if t.get("group_share") is None:
        # No group record: Polestar's dungeon runs (a run is grouped play) and
        # the logged fights' damage by others say part of it, never the share.
        part = ("run_count", "run_s", "fights", "others_damage_share")
        r, f = _one(m, "run_count", "run_s"), _one(m, "fights", "others_damage_share")
        if not r.get("run_count") and not f.get("fights"):
            return _unknown(f"no group record from the Recorder {OFF}, no dungeon run from Polestar, no fight "
                            "logged, and " + BNET_NONE, *names, *part)
        runs = _n(r.get("run_count") or 0)
        used = [x for x, on in ((("Polestar's dungeon runs", "the time inside instances as Polestar times it"), runs),
                                ((COMBATLOG, "the damage other players dealt to the player's creatures in the "
                                             "fights it read"), f.get("fights"))) if on]
        return {"group_share": None, "in_dungeons": dur(r["run_s"]) if runs else None, "dungeon_runs": runs,
                "others_damage_share_in_logged_fights": f.get("others_damage_share") if f.get("fights") else None,
                "n": runs or _n(f["fights"]), "n_of": "dungeon runs" if runs else "logged fights",
                "source": " and ".join(x for x, _ in used), "basis": "; ".join(b for _, b in used),
                "cannot_see": "the solo and grouped share: grouped play outside a dungeon has no record without "
                              f"the Recorder {OFF}", "metrics": list(part)}
    return {"solo": dur(t["solo_s"]), "grouped": dur(t["grouped_s"]), "group_share": t["group_share"],
            "group_state_unknown": dur(t.get("group_unknown_s") or 0),
            "in_dungeons": dur(t.get("dungeon_s") or 0), "dungeon_share": t.get("dungeon_share"),
            "n": round(t["online_s"]), "n_of": "online seconds", "source": RECORDER,
            "basis": "group records over the timeline",
            "cannot_see": "who was in the group; a session's time before its first group record "
                          "(group_state_unknown)", "metrics": list(names)}


def _xp(m) -> dict:
    names = ("xp_gained", "quest_xp", "kill_xp", "explore_xp", "unattributed_xp", "quest_xp_share")
    x = _one(m, *names)
    total = x.get("xp_gained")
    if not total:
        return _unknown(f"no XP reading from the Recorder {OFF}; no other addon splits XP by source, and "
                        + BNET_NONE, *names)

    def part(key, share=None):
        return {"xp": _n(x.get(key)), "share": share if share is not None else _share(x.get(key), total)}

    return {"quests": part("quest_xp", x.get("quest_xp_share")), "kills": part("kill_xp"),
            "discovery": part("explore_xp"), "unattributed": part("unattributed_xp"),
            "n": _n(total), "n_of": "XP the bar gained", "source": RECORDER,
            "basis": "the XP line of each hand-in, kill and discovery against the bar's readings",
            "cannot_see": "the source of the unattributed part (mostly group kills whose XP line wasn't matched); "
                          "XP made with the Recorder off", "metrics": list(names)}


def _travel(m, online) -> dict:
    # No ride_s (boats, trams): its flag fires at stops in a fight (parked, 2026-11-29).
    names = ("unmounted_move_s", "mounted_move_s", "taxi_s")
    v = _one(m, *names)
    # The layer fills a sum with 0 when it has no row. A player online who
    # moved 0 s on foot, on a mount and in flight has no position record:
    # unknown, never "0m on foot" (review of #424).
    if not online or not any(v.get(k) for k in names):
        return _unknown(f"no position record from the Recorder {OFF}; no other addon records movement, and "
                        + BNET_NONE, *names)
    foot, mounted = v.get("unmounted_move_s") or 0, v.get("mounted_move_s") or 0
    return {"on_foot": dur(foot), "on_foot_share": _share(foot, online),
            "mounted": dur(mounted), "mounted_share": _share(mounted, online),
            "flight_paths": dur(v.get("taxi_s") or 0), "n": round(online), "n_of": "online seconds",
            "source": RECORDER, "basis": "positions with a speed, and flight records",
            "cannot_see": "a stop under 20 s (it counts as moving); boats, zeppelins and trams (the metric ride_s has "
                          "them); time with the Recorder off",
            "metrics": [*names, "online_s"]}


def _downtime(m) -> dict:
    names = ("pulls", "pull_down_share", "pull_gap_s_median", "pull_s_median")
    p = _one(m, *names)
    if p.get("pulls"):
        return {"between_pulls_share": p.get("pull_down_share"), "median_gap_s": p.get("pull_gap_s_median"),
                "median_pull_s": p.get("pull_s_median"), "n": _n(p["pulls"]), "n_of": "pulls", "source": RECORDER,
                "basis": "combat spans: the gaps of 300 s or less over those gaps plus the combat time",
                "cannot_see": "what a gap was spent on (drinking, looting, walking: a short questing walk counts "
                              "as downtime)", "metrics": list(names)}
    # No combat span from the Recorder: the logged fights' own gaps.
    logged = ("fights", "fight_down_share", "fight_gap_s_median")
    f = _one(m, *logged)
    if f.get("fight_down_share") is not None:
        return {"between_pulls_share": f["fight_down_share"], "median_gap_s": f.get("fight_gap_s_median"),
                "n": _n(f["fights"]), "n_of": "logged fights", "source": COMBATLOG,
                "basis": "the gaps of 300 s or less between two fights over those gaps plus the fight seconds",
                "cannot_see": "the play outside the logged sessions; what a gap was spent on",
                "metrics": list(logged)}
    # The fights' gaps are cut by the Recorder's login spans (parked, 2026-11-30).
    return _unknown(f"no combat record from the Recorder {OFF}, and no two logged fights inside a login span it "
                    "recorded; " + BNET_NONE, *names, *logged)


def _deaths(m, recorded: bool) -> dict:
    names = ("deaths", "deaths_per_online_hour", "deaths_per_100_kills", "fight_deaths", "fights")
    f = _one(m, "fights", "fight_deaths")
    logged = ({"deaths": _n(f["fight_deaths"]), "fights": _n(f["fights"])} if f.get("fights")
              else {"unknown": NO_FIGHTS})
    if not recorded:
        if not f.get("fights"):
            return _unknown(f"unknown, not 0: no record from the Recorder {OFF}, no fight logged, and " + BNET_NONE,
                            *names)
        # The combat log alone: its own deaths, over the fights it read.
        return {"deaths": None, "in_logged_fights": logged, "n": _n(f["fights"]), "n_of": "logged fights",
                "source": COMBATLOG, "basis": "the player's deaths inside the fights the combat log read",
                "cannot_see": "a death outside the logged fights: the total is unknown, never this count",
                "metrics": ["fight_deaths", "fights"]}
    d = _one(m, "deaths", "deaths_per_online_hour", "deaths_per_100_kills")
    by = m.ask(metrics=["deaths"], group_by=["attackers"], where=[{"dimension": "kind", "op": "=", "value": "death"}])
    return {"deaths": _n(d.get("deaths") or 0), "per_online_hour": d.get("deaths_per_online_hour"),
            "per_100_kills": d.get("deaths_per_100_kills"),
            # The Recorder's count, which every death has or lacks: never
            # the logged fights' pull size stretched over them.
            "by_creatures_around": [{"creatures": _n(r["attackers"]) if r["attackers"] is not None else "no count",
                                     "deaths": _n(r["deaths"])} for r in by if r.get("deaths")],
            "in_logged_fights": logged,
            "n": _n(d.get("deaths") or 0), "n_of": "death records", "source": RECORDER,
            "basis": "death records. creatures: the hostile ones seen in the 15 s before the death plus its likely "
                     "killer. in_logged_fights: the combat log's own deaths, over the fights it read only",
            "cannot_see": "who dealt the killing blow (the killer is likely) and how many attacked (creatures are "
                          "seen around); a death with the Recorder off",
            "metrics": [*names, "attackers"]}


# Said in every gold answer that has no source split or no item list, so a
# gap is never silent (owner, 2026-12-06: only Polestar and the Recorder are
# required).
NO_LEDGER = ("net change between purse snapshots only (Polestar and the Recorder): no source split. ForeverDB "
             "Helper (optional) records each change of money with where it happened; install it for sales, "
             "purchases, repairs, training, flights and mail by source from then on")
NO_MAIL = ("no item list of auction sales: ForeverDB's 'Keep a profit and loss ledger from my mail' setting is off "
           "or ForeverDB is not installed. To turn it on: in game, ForeverDB Helper's Settings, search 'mail', tick "
           "it (off by default). It gives each sale, win and expired auction by item, with price and the house's "
           "cut, from then on, read when the mailbox opens: unopened sale mails count, mail already collected does "
           "not (auction sales still count, as mail in, in by_source)")


def _gold(m) -> dict:
    """Net (the purse at the end less the purse at the start), what the
    records price as spent, the income that makes, the income the records
    show and the part no record explains, all-time and over the recent
    sessions (wowstats.spending.flow): the trend is the two side by side."""
    from wowstats import spending

    names = [*spending.FLOW, "gold_moves", "gold_first_t", "gold_last_t", "spend_copper", "spend_records",
             "spend_unpriced", "spend_basis", "spend_table_copper"]
    f = spending.flow(m.ask)
    every = f["all_time"]
    if not every or not every["changes"]:
        return _unknown("no purse change between two character sheets (Polestar's, or Altoholic's); "
                        + BNET_NONE, *names)

    def window(w: dict | None) -> dict | None:
        if not w:
            return None
        # net_per_hour is the net over the same moves' online hours, so it has the net's sign. The play's own
        # rate (mail and auction money out: no play time earned it) is a separate pair when that money exists.
        mail = w.get("mail_in_copper") or 0
        rate = {"no_rate": w.get("rate_why")} if w["net_copper_per_hour"] is None else {
            "net_per_hour": price_text(w["purse_copper_per_hour"], "exact"),
            "income_per_hour": price_text(w["purse_income_copper_per_hour"], "exact"),
            **({"mail_and_auction_in": price_text(mail, "exact"),
                "play_net": price_text(w["net_copper"] - mail, "exact"),
                "play_net_per_hour": price_text(w["net_copper_per_hour"], "exact"),
                "play_income_per_hour": price_text(w["income_copper_per_hour"], "exact"),
                "play_is": "net and income less the money that came by mail or from the auction house (no play "
                           "time earned it): the rate the plan and the mount time use"} if mail else {})}
        return {"net": price_text(w["net_copper"], "exact"), "spent": price_text(w["spent_copper"], "exact"),
                "income": price_text(w["income_copper"], "exact"),
                "quest_money": price_text(w["quest_copper"], "exact"),
                "unexplained": price_text(w["unexplained_copper"], "exact"), **rate,
                "online": dur(w["online_s"]) if w["online_s"] else None, "purse_moves": w["moves"],
                "sessions": w["sessions"], "unpriced_spends": w["unpriced_spends"],
                "between": [w.get("from_t"), w.get("to_t")],
                **ledger(w.get("ledger"), w["net_copper"])}

    def ledger(led: dict | None, net: int | None) -> dict:
        """Where the gold came from and went (ForeverDB_Helper's ledger), by
        source, and how it adds up to the purse moves it covers."""
        if not led:
            return {"by_source": None, "by_source_is": NO_LEDGER}
        return {"by_source": [{"source": r["source"], "in": price_text(r["in_copper"], "exact"),
                               "out": price_text(r["out_copper"], "exact"),
                               "net": price_text(r["net_copper"], "exact"),
                               **({"net_per_hour": price_text(r["net_copper_per_hour"], "exact")}
                                  if r["net_copper_per_hour"] is not None else {}), "changes": r["changes"]}
                              for r in led["by_source"]],
                "by_source_adds_up": {"purse_moved": price_text(led["moved_copper"], "exact"),
                                      "ledger_saw": price_text(led["seen_copper"], "exact"),
                                      "ledger_missed": price_text(led["unseen_copper"], "exact"),
                                      "online": dur(led["online_s"]) if led["online_s"] else None,
                                      "before_ledger": price_text((net or 0) - led["moved_copper"], "exact"),
                                      "before_ledger_is": "net purse change of the moves before ForeverDB Helper's "
                                                          "ledger started: no source, only the snapshots"}}

    kinds = [{"kind": r["spend_kind"], "basis": r["spend_basis"],
              "spent": price_text(r["spend_copper"], "exact") if r["spend_copper"] is not None else None,
              "records": _n(r["spend_records"])}
             for r in m.ask(metrics=["spend_copper", "spend_records"], group_by=["spend_kind", "spend_basis"])]
    # What the trainer really asked: the purse's own fall against the bundled table (Forever's list price for
    # a class spell), and how many prices the trainer's own window showed.
    paid = spending.paid_share(m.ask)
    shown = len(spending.window_prices(m.ask))
    price = {**({"paid_share_of_table": paid["share"], "paid": price_text(paid["paid_copper"], "exact"),
                 "table": price_text(paid["table_copper"], "exact"), "n": paid["ranks"],
                 "n_of": "ranks learned between two purse readings with nothing else that moves money"}
                if paid else {"measured": "no trainer visit sits alone between two purse readings"}),
             "table_is": "Forever's list price for a class spell, a recipe and riding, before a reputation "
                         "discount; Classic's for a profession rank, an upper bound never counted as spent",
             "window_prices": shown,
             "window_prices_of": "spells whose price the trainer's own window showed this character (ForeverDB, "
                                 "or the Recorder's trainer record), its reputation discount included"}
    timed = bool(every["online_s"])  # the Recorder saw time; a rate may still need more of it (rate_why)
    # The auction house's mail by item (ForeverDB's mail ledger, when its setting is on).
    auctions = [{"item": r["item_name"], "outcome": r["auction_outcome"], "mails": _n(r["auction_mails"]),
                 "qty": _n(r["auction_qty"]), "price": price_text(r["auction_price_copper"] or 0, "exact"),
                 "cut": price_text(r["auction_cut_copper"] or 0, "exact"),
                 "net": price_text(r["auction_net_copper"] or 0, "exact")}
                for r in sorted(m.ask(metrics=["auction_mails", "auction_qty", "auction_price_copper",
                                               "auction_cut_copper", "auction_net_copper"],
                                      group_by=["auction_outcome", "item_name"]),
                                key=lambda r: -abs(r.get("auction_net_copper") or 0)) if r.get("auction_outcome")]
    return {"all_time": window(every), "recent": window(f["recent"]), "earlier": window(f["earlier"]),
            **({"auction_mail": auctions} if auctions else {"auction_mail": None, "auction_mail_is": NO_MAIL}),
            "recent_is": f["recent_rule"] if f["recent"] else
            "no recent window: the history is not longer than it, or no session is known (no Recorder)",
            "spent_by_kind": kinds, "trainer_price": price,
            "n": every["moves"], "n_of": "purse moves between two readings (logout or /reload)",
            "source": f"{SHEET} and {RECORDER}" if timed else SHEET,
            "basis": "net: the purse at the last reading less the purse at the first, summed over the moves. "
                     "spent: what the Recorder saw learned, at the purse's own fall where two readings sit around "
                     "a trainer visit alone (measured), else at the price the trainer's window asked (game price), "
                     "else at Forever's list price (forever price), else for what only Classic's table prices at "
                     "that price times what those visits paid of Classic's (estimated); never a Classic price "
                     "itself. income: net plus "
                     "spent, so at least this was earned (at least the net when nothing is counted). quest_money: "
                     "the quest gold handed in between the window's first and last purse reading (`between`), not "
                     "every quest the character did: all_time starts at the first purse reading. unexplained: "
                     "income less quest_money, loot coin and sales less the spending no record prices. "
                     "spent_by_kind counts every record, the ones before the first purse reading too",
            "cannot_see": ("which item a sale or a purchase was for (by_source has the amounts; ForeverDB's auction "
                           "mail ledger names the auction house's items when its setting is on); a repair apart "
                           "from a vendor purchase; " if every.get("ledger") else
                           "repairs, vendor and auction purchases and sales, coin looted, mail and flight fares: "
                           "they sit in unexplained without ForeverDB_Helper, whose money ledger splits them by "
                           "source; ") + "a reputation discount; "
                          + ("the time of a move with the Recorder off" if timed else
                             f"the online time between two sheets, so no rate: that is the Recorder's {OFF}"),
            "metrics": names}


def _professions(m) -> dict:
    names = ("profession_rank", "profession_max_rank")
    rows = [r for r in m.ask(metrics=list(names), group_by=["profession"]) if r.get("profession")]
    if rows:
        return {"list": [{"profession": r["profession"], "rank": _n(r["profession_rank"]),
                          "max_rank": _n(r["profession_max_rank"])} for r in rows],
                "n": len(rows), "n_of": "professions", "source": SHEET,
                "basis": "the game's own list on the newest sheet",
                "cannot_see": "a point gained since that sheet (the last logout it was saved at)",
                "metrics": list(names)}
    # No sheet: the Recorder's newest skill-up per profession skill line.
    ups, lines = ("skill_rank_now", "skill_cap_now"), _lines()
    seen = [r for r in m.ask(metrics=list(ups), group_by=["skill_id"])
            if r.get("skill_id") in lines and r.get("skill_rank_now") is not None]
    if seen:
        return {"list": [{"profession": lines[int(r["skill_id"])], "rank": _n(r["skill_rank_now"]),
                          "max_rank": _n(r.get("skill_cap_now"))}
                         for r in sorted(seen, key=lambda r: lines[int(r["skill_id"])])],
                "n": len(seen), "n_of": "professions with a skill-up recorded", "source": f"{RECORDER} skill-ups",
                "basis": "the newest skill-up of each profession skill line",
                "cannot_see": "a profession with no skill-up since recording started: the list may be short; a "
                              "cap trained since the last point",
                "metrics": [*ups, "skill_id"]}
    return _unknown(f"no profession on a character sheet, no profession skill-up from the Recorder {OFF}, and "
                    + BNET_NONE, *names, *ups)


def _pull_size(m) -> dict:
    names = ("fights", "damage_taken_per_fight", "lowest_health_pct", "fight_deaths")
    rows = [r for r in m.ask(metrics=list(names), group_by=["attackers"],
                             where=[{"dimension": "attackers", "op": "is not null"}]) if r.get("fights")]
    if not rows:
        # No logged fight: the Recorder's kills over its combat spans.
        k = _one(m, "kill_records", "pulls")
        if not k.get("kill_records") or not k.get("pulls"):
            return _unknown(NO_FIGHTS + f"; no kill and combat record from the Recorder {OFF}; " + BNET_NONE,
                            *names, "kill_records", "pulls")
        return {"by_attackers": None, "kills_per_pull": round(k["kill_records"] / k["pulls"], 2),
                "kills": _n(k["kill_records"]),
                "n": _n(k["pulls"]), "n_of": "pulls", "source": RECORDER,
                "basis": "kill records over combat spans: the creatures killed per pull, on average",
                "cannot_see": "the attackers at once, the lowest health and the damage of a fight: " + NO_FIGHTS,
                "metrics": ["kill_records", "pulls"]}
    return {"by_attackers": [{"attackers": _n(r["attackers"]), "fights": _n(r["fights"]),
                              "lowest_health_pct": r.get("lowest_health_pct"),
                              "damage_taken_per_fight": r.get("damage_taken_per_fight"),
                              "deaths_in_them": _n(r.get("fight_deaths"))} for r in rows],
            "n": sum(int(r["fights"]) for r in rows), "n_of": "logged fights", "source": COMBATLOG,
            "basis": "the most attackers at once in each fight it read (view per_pull_size), creatures and enemy "
                     "players alike. 0: nothing struck the player (killed before it hit back), or a PvP fight read "
                     "by a shipper before its fight reader 8, which counted creatures only",
            "cannot_see": "the fights before combat logging was on, and the deaths outside them "
                          "(deaths.by_creatures_around)",
            "metrics": [*names, "attackers"]}


def _damage(m) -> dict:
    names = ("spell_damage_share", "spell_damage", "spell_casts")
    rows = [r for r in m.ask(metrics=list(names), group_by=["fight_spell"],
                             order_by=[{"name": "spell_damage", "dir": "desc"}], limit=SPELLS) if r.get("spell_damage")]
    if not rows:
        return _unknown(NO_FIGHTS + "; nothing else measures damage", *names)
    return {"top": [{"spell": r["fight_spell"], "share": r.get("spell_damage_share"), "casts": _n(r.get("spell_casts"))}
                    for r in rows],
            "n": sum(int(r["spell_damage"]) for r in rows), "n_of": f"damage dealt by the top {len(rows)} spells",
            "source": COMBATLOG, "basis": "the damage the player and pets dealt in the fights it read, by spell",
            "cannot_see": "the fights before combat logging was on", "metrics": [*names, "fight_spell"]}


CHANGES_SHOWN = 8  # the newest changes with fights on both sides, each with its like-for-like index
SPEED_HOW = ("like_for_like compares a period with the one before on the same mix of fights (wowstats.fightmix "
             "cells); the all-fights s_per_kill uses every fight and moves with the mix. Seconds per kill moves "
             "with the creatures' health (mix.creature_hp); damage per second is the character's own output. "
             "The index is NULL with why under " + str(fightmix.MATCH_MIN_FIGHTS) + " fights or "
             + str(fightmix.CHANGE_MIN_KILLS) + " kills a side in shared cells; read it with fights_used and "
             "dps_index beside it: a slower index with a steady dps_index is time without kills, not less output. "
             "The index doesn't control for a long cooldown used (mix.long_cooldown: the share of fights with one), "
             "nor tell a 5-creature pull from a 3 (its cells stop at 3+; mix.pull_bands); fights played as a healer "
             "stay out of it (left_out). A chain: fights at most " + str(fightmix.CHAIN_GAP_S) + " s apart "
             "(mix.in_chain, chain_fights); ready_stops: chains that ended ready and stopped, with their seconds.")


def _speed_side(fights: list[dict]) -> dict:
    from wowstats import fightmix

    kills = sum(f["kills"] or 0 for f in fights)
    hit = [f for f in fights if f["damage"] is not None]
    active = sum(f["active_s"] or 0 for f in hit)
    return {"fights": len(fights), "kills": kills,
            "s_per_kill": round(sum(f["dur_s"] or 0 for f in fights) / kills, 1) if kills else None,
            "dps": round(sum(f["damage"] for f in hit) / active, 1) if active else None, "mix": fightmix.mix(fights)}


def _fight_changes(m, levels):
    """Resolve repeated observations, then compare each distinct pair of fight samples once."""
    from wowstats import talents
    from wowstats.analysis import state

    metrics = ["change_kills_before"]
    labels = m.every("change_id", metrics=metrics, group_by=["change_id", "change_kind", "change_what",
                                                            "change_text", "change_key", "change_new"])
    times = m.every("change_id", metrics=metrics, group_by=["change_id", "change_t", "change_window_s", "level",
                                                           "change_source", "class"])
    by_id = {r["change_id"]: r for r in labels}
    copies = defaultdict(list)
    missing_spells = False
    for time in times:
        c = {**by_id[time["change_id"]], **time}
        kind, key = c["change_kind"], c["change_key"]
        if kind == "spell":
            spells = state.spell_names(talents.class_token(c.get("class")) or "")
            missing_spells |= not spells
            if not str(key).isdecimal() or int(key) not in spells:
                continue
        c["end"] = float(c["change_t"])
        c["start"] = c["end"] - float(c["change_window_s"] or 0)
        copies[kind, key, c["change_new"], c["level"]].append(c)

    def preference(c):
        source = c["change_source"]
        return c["end"] - c["start"], state.CADENCE.index(state.SOURCES[source][0]), source, c["change_id"]

    windows = defaultdict(list)
    sides = {}
    dropped = 0
    for observations in copies.values():
        clusters = []
        end = float("-inf")
        for c in sorted(observations, key=lambda row: row["start"]):
            if c["start"] > end:
                clusters.append([])
            end = max(end, c["end"])
            clusters[-1].append(c)
        for cluster in clusters:
            named = [c for c in cluster if c["change_kind"] != "gear"
                     or not re.search(r"\bitem \d+\b", f"{c['change_what']} {c['change_text']}")]
            if not named:
                dropped += 1
                continue
            c = min(named, key=preference)
            at = levels.get(c["level"], [])
            before = [f for f in at if f["t_end"] < c["start"]]
            after = [f for f in at if f["t"] > c["end"]]
            if before and after:
                window = c["level"], len(before), len(after)
                windows[window].append(c)
                sides[window] = before, after

    changes = []
    kinds = ("gear", "talent", "talent_spec", "spell")
    for window, group in windows.items():
        group.sort(key=lambda c: (kinds.index(c["change_kind"]), c["change_id"]))
        before, after = sides[window]
        changes.append({"change_id": group[0]["change_id"], "changes": len(group),
                        "kind": "+".join(dict.fromkeys(c["change_kind"] for c in group)),
                        "what": ", ".join(c["change_what"] for c in group),
                        "change": "; ".join(c["change_text"] for c in group),
                        "t": max(c["end"] for c in group), "level": window[0],
                        "before": _speed_side(before), "after": _speed_side(after),
                        "like_for_like": fightmix.like_for_like(before, after)})
    changes.sort(key=lambda c: (-c["t"], c["change_id"]))
    return changes, dropped, missing_spells


def _kill_speed(m) -> dict:
    """Kill speed by level and around each dated change (a spell, the gear,
    the talents), every logged fight in it, each with its mix and, against
    the level before or the change's before, the like-for-like index
    (wowstats.fightmix.like_for_like, at read time)."""
    import json

    from wowstats import fightmix

    names = ["fight_s", "fight_active_s", "fight_kills", "damage"]
    rows = m.every("fight_t", metrics=names, group_by=["fight_t", "level", "fight_context"])
    fights = [{**json.loads(r["fight_context"] or "{}"), "t": float(r["fight_t"]),
               "t_end": float(r["fight_t"]) + float(r["fight_s"] or 0), "level": r["level"], "dur_s": r["fight_s"],
               "active_s": r["fight_active_s"], "kills": r["fight_kills"], "damage": r["damage"]}
              for r in rows if r.get("fight_t") is not None]
    if not fights:
        return _unknown(NO_FIGHTS + "; the Recorder's kill speed per level is kill_speed_combat_s, with no mix "
                        "of pulls", *names)
    levels: dict = {}
    for f in fights:
        if f["level"] is not None:
            levels.setdefault(int(f["level"]), []).append(f)
    by_level, prev = [], None
    for lv in sorted(levels):
        by_level.append({"level": lv, **_speed_side(levels[lv]),
                         "like_for_like": fightmix.like_for_like(prev[1], levels[lv]) if prev else None,
                         "against": prev[0] if prev else None})
        prev = (lv, levels[lv])
    changes, dropped, missing_spells = _fight_changes(m, levels)
    return {"by_level": by_level, "changes": changes[:CHANGES_SHOWN], "changes_with_fights": len(changes),
            "unnamed_dropped": dropped, "how": SPEED_HOW, "n": len(fights), "n_of": "logged fights",
            "source": COMBATLOG,
            "basis": "fight seconds over kills, every logged fight; a change's sides: the fights at its level "
                     "before its window and after it",
            "cannot_see": "the fights before combat logging was on (kill_speed_combat_s: the Recorder's, no mix of "
                          "pulls)" + ("; spell changes: the class reference has no spells for this class"
                                     if missing_spells else ""),
            "metrics": [*names, "change_id"]}


def kill_speed(m) -> dict:
    """_kill_speed, once per copy of the character's events (copies.Copy.kept):
    a function of the store, never computed again per answer."""
    cp = getattr(m, "copy", None)
    return cp.kept("kill_speed", lambda: _kill_speed(m)) if cp is not None else _kill_speed(m)


def _mix_line(mix: dict) -> str:
    """A mix in one line: what a first answer needs to read a speed. A
    clause whose value is unknown is left out."""
    g = mix.get
    power = ", ".join(f"{p['type']} {p['start_pct']}% at the pull" for p in g("power") or []
                      if p.get("start_pct") is not None)
    parts = [(g("n"), f"{g('n')} fights"), (g("level_gap"), f"level gap {g('level_gap')}"),
             (g("pull_creatures"), f"{g('pull_creatures')} a pull"), (g("multi_pull"), f"multi-pull {g('multi_pull')}"),
             (g("elite"), f"elite {g('elite')}"), (g("grouped"), f"grouped {g('grouped')}"),
             (g("pet"), f"pet {g('pet')}"),
             (g("hp_start_pct"), f"health {g('hp_start_pct')}% at the pull"), (power or None, power),
             (g("creature_hp"), f"creature hp {g('creature_hp')}"), (g("in_chain"), f"in a chain {g('in_chain')}"),
             (g("chain_fights"), f"{g('chain_fights')} fights a chain"),
             (g("ready_stops"), f"ready stops {g('ready_stops')} ({g('ready_stop_s')} s)"),
             (g("aoe_pull"), f"area pulls {g('aoe_pull')}"), (g("healer"), f"healer {g('healer')}")]
    return "; ".join(text for value, text in parts if value is not None)


def _lfl_brief(lfl: dict | None) -> dict | None:
    if lfl is None:
        return None
    return {k: lfl.get(k) for k in ("index", "dps_index", "coverage", "fights_used", "why")}


def kill_speed_brief(k: dict) -> dict:
    """The summary's kill speed: the current level against the one before and
    the latest dated change, each with its all-fights speed, the index, its
    coverage and the mix in a line; the rest from character_summary with
    kill_speed "full"."""
    if "unknown" in k:
        return k
    lv = k["by_level"][-1] if k["by_level"] else None
    ch = k["changes"][0] if k["changes"] else None

    def side(s: dict) -> dict:
        return {"fights": s["fights"], "kills": s["kills"], "s_per_kill": s["s_per_kill"], "dps": s["dps"],
                "mix": _mix_line(s["mix"])}

    return {"level": lv and {"level": lv["level"], "against": lv["against"], **side(lv),
                             "like_for_like": _lfl_brief(lv["like_for_like"])},
            "latest_change": ch and {"kind": ch["kind"], "what": ch["what"], "change": ch["change"], "t": ch["t"],
                                     "level": ch["level"], "before": side(ch["before"]),
                                     "after": side(ch["after"]), "like_for_like": _lfl_brief(ch["like_for_like"])},
            "levels": len(k["by_level"]), "changes_with_fights": k["changes_with_fights"],
            "more": 'character_summary with kill_speed "full": every level and dated change with its full mix and '
                    'like_for_like; talent_changes: per build',
            **{x: k[x] for x in ("how", "n", "n_of", "source", "basis", "cannot_see", "metrics")}}


def profile(m, recorded: bool, full_speed: bool = False) -> dict:
    """`m`: the character's Metrics (wowstats.mcp.tools); `recorded`: a
    Recorder record exists (else its death count is unknown, never 0);
    `full_speed`: kill_speed whole, not the brief (kill_speed_brief)."""
    t = _one(m, "online_s", "solo_s", "grouped_s", "group_unknown_s", "group_share", "dungeon_s", "dungeon_share")
    online = t.get("online_s")
    return {"group": _group(m, t), "xp_by_source": _xp(m), "travel": _travel(m, online),
            "downtime": _downtime(m), "deaths": _deaths(m, recorded), "gold": _gold(m),
            "professions": _professions(m), "pull_size": _pull_size(m), "damage_make_up": _damage(m),
            "kill_speed": kill_speed(m) if full_speed else kill_speed_brief(kill_speed(m))}
