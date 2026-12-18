"""The prep tables a driver's SQL may read, each with where its data comes from.
"""

from __future__ import annotations

# What a driver's SQL may read, each with where its data comes from: the
# player's own game files (VictoriaLogs) or what the prep derives from them
# ("game", the only evidence a finding stands on: verify.history_read), the
# game's quest text ("text": play_sql reads it, no finding quotes it), the
# game client's item prices ("reference") and the prep's own documentation.
# Nothing from Battle.net (vm-wow) is in the database at all.
TABLES = {
    "records": "game", "positions": "game", "loot_items": "game", "xp": "game", "timeline": "game", "activity": "game",
    "spans": "game", "sessions": "game", "levels": "game", "route_steps": "game", "route_position": "game",
    "dungeon_runs": "game",
    "dungeon_trips": "game", "quests": "game", "quests_done": "game", "gold_moves": "game", "gold_spend": "game",
    "gold_ledger": "game", "auction_ledger": "game",
    "trainer_prices": "game", "class_rank_prices": "game",
    "gear": "game", "gear_sheets": "game", "professions": "game", "snapshots": "game",
    "upgrade_candidates": "game", "reps": "game", "offers": "game", "quest_rewards": "game",
    "spells_known": "game", "flight_nodes": "game", "attunement_steps": "game", "achievements_seen": "game",
    "char_stats": "game", "quest_kill_pace": "game", "fights": "game", "fight_measures": "game", "kill_speed": "game",
    "lockouts": "game",
    # A fight's detail. Some of its columns are other players' names (prep.NAME_COLUMNS).
    "fight_spells": "game", "fight_damage_sources": "game", "fight_creatures": "game", "fight_players": "game",
    "fight_auras": "game", "fight_deaths": "game", "death_fights": "game",
    "quest_text": "text", "item_values": "reference",
    "inventory": "game", "ah_prices": "game", "ah_upgrades": "game", "agg_session": "game",
    "agg_level": "game", "agg_zone": "game", "agg_hour": "game", "dictionary": "doc", "record_kinds": "doc",
    "meta": "doc",
    # The state history (wow_forever_coach.analysis.state).
    "state": "game", "state_changes": "game", "state_now": "game", "state_one": "game", "state_sources": "game",
    "state_by_session": "game", "spec_now": "game",
}
