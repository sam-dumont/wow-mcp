"""Session plans: "what should I do for the next N hours".

`planner.plan(env, char, hours, constraints, context)` gathers the character's state
and history (wow_forever_coach.plan.facts, game data only), lets the estimator
compute every number (wow_forever_coach.plan.estimate) and keeps the plan for a later
comparison (wow_forever_coach.plan.store). The text is the estimator's own, for
the full view; over MCP the client's model gets the facts and the priced
options, chooses, and check_plan checks its numbers. No model runs on the
server.

Only levelling is planned here; max-level PvE answers "not supported yet"
and points to the knowledge base. A PvP session is planned by the MCP's
plan_session itself (wow_forever_coach.mcp.plantools.pvp_session).

This file imports nothing: the cached plan and its status are
wow_forever_coach.plan.planner's, so reading one part of the package (wings, the
trip costs) doesn't load the planner.
"""
