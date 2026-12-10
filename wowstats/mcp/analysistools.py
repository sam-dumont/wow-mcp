"""The play analysis over MCP, for any client: the user's own model does the
reasoning, the server holds the run and judges (wowstats.analysis.drive).
No model runs on the server.

  analyse            the `analyse` prompt as a tool, for clients without
                     prompt support (ChatGPT): the procedure and the next step
  dashboard_refresh  `analyse` for the character whose analysis is most out of
                     date, plus the server's automatic-refresh timers
  analysis_brief     the rules and the lane to do now (its question and the
                     facts the server measured), or the synthesis
  play_sql           read-only SQL on the character's prep database, paged
  list_metrics       the semantic layer's catalogue: metrics, definitions, dimensions, grains,
                     the views per grain
  query_metric       a metric question compiled to SQL and run: rows, the SQL, the definitions
  propose_finding    the judge: re-runs the fact, the query_metric call or the SQL, stores or refuses with why
  analysis_submit    a lane or the synthesis; the answer brings the next lane, then the synthesis
  analysis_progress  where the run stands
  kb_get, kb_lookup  knowledge base documents and names by id
"""

from __future__ import annotations

import json

from wowstats.analysis.lanes import LANE_IDS

from . import tools as T

CHAR = T.CHAR


def _env(ctx: T.Ctx) -> dict:
    return ctx.environ()


def _char(ctx: T.Ctx, args: dict) -> str:
    return T.resolve_char(ctx, args).replace(" ", "-")


def _run_char(ctx: T.Ctx, args: dict) -> str:
    """The tools that read or change a run name its character every time:
    falling back to the default one sent a run about one character's
    questions to another's database (first Sonnet run, 2026-11-18)."""
    if not str(args.get("char") or "").strip():
        raise T.ToolError("char is required: the character this run is about, as analysis_brief and "
                          "analysis_progress name it")
    return _char(ctx, args)


def _query_char(ctx: T.Ctx, args: dict) -> str:
    """query_metric's and play_sql's character: a call inside a run (`run` or `lane` named, or the server's lane
    runner) names it (_run_char); an ad-hoc question defaults it like every other tool (resolve_char). The
    refusal outside a run cost the 9 Dec eval three failed calls."""
    from wowstats.analysis import drive

    if _run_id(args) or str(args.get("lane") or "").strip() or drive.LANE.get():
        return _run_char(ctx, args)
    return _char(ctx, args)


def t_analyse(ctx: T.Ctx, args: dict) -> dict:
    from wowstats.analysis import drive, routing

    from . import prompts

    char = _char(ctx, args)
    goals = str(args.get("goals") or "")
    rt = routing.said(goals, LANE_IDS)
    return {"char": char, "instructions": prompts.analyse_text(char, goals),
            **({"routing": rt} if rt else {}), "progress": drive.progress(_env(ctx), char, ctx.store)}


def t_analysis_brief(ctx: T.Ctx, args: dict) -> dict:
    from wowstats.analysis import drive

    try:
        with drive.lane_scope(args.get("lane")):
            return drive.brief(_env(ctx), _char(ctx, args), str(args.get("section") or "") or None,
                               int(args.get("page") or 1), str(args.get("goals") or "") or None,
                               bool(args.get("restart")), ctx.store, run_id=_run_id(args),
                               lanes=args.get("lanes"))
    except ValueError as e:
        raise T.ToolError(str(e)) from None


def bounded_brief(out: dict, args: dict) -> dict:
    """Page complete facts or synthesis lanes after the tool attaches its footnotes."""
    from wowstats.analysis.auto import RESULT_CHARS

    if T._size(out) <= RESULT_CHARS:
        return out
    section = "lane" if "lane" in out else "synthesis"
    field = "facts" if section == "lane" else "lanes"
    part = out.get(section) or {}
    rows = part.get(field) or []
    call = {k: args[k] for k in ("char", "lane", "run") if args.get(k)}
    call.setdefault("char", out.get("char"))
    call["section"] = section
    if isinstance(out.get("run"), str) and call.get("lane"):
        call["run"] = out["run"]
    # Start includes both the common instructions and the lane. Send them separately
    # when the section by itself would fit, preserving the original facts.
    if args.get("section", "start") == "start" and not args.get("lane") and section in out:
        intro = {k: v for k, v in out.items() if k != section}
        intro["read_section"] = {"tool": "analysis_brief", "arguments": call}
        if T._size(intro) <= RESULT_CHARS:
            return intro

    error = {"error": "brief_too_large", "section": section,
             "why": "One part exceeds the tool result limit. Read its evidence with query_metric or play_sql."}
    if not rows:
        return error
    header = {**out, section: {k: v for k, v in part.items() if k != field}}
    # Reserve the exact envelope cost, including the widest possible page number.
    max_pages = len(rows)
    envelope = {**header, section: {**header[section], field: []}, "page": max_pages, "pages": max_pages,
                "next_page": {"tool": "analysis_brief", "arguments": {**call, "page": max_pages}}}
    capacity = RESULT_CHARS - T._size(envelope)
    pages, batch, used = [], [], 0
    for row in rows:
        size = T._size(row)
        if size > capacity:
            # One fact can itself carry a huge measurement. Preserve its evidence query.
            row = {k: row[k] for k in ("id", "lane", "query") if k in row}
            row["why"] = error["why"]
            size = T._size(row)
            if size > capacity:
                return error
        if batch and used + 2 + size > capacity:
            pages.append(batch)
            batch, used = [], 0
        used += size + (2 if batch else 0)
        batch.append(row)
    pages.append(batch)
    page = max(1, min(int(args.get("page") or 1), len(pages)))
    result = {**header, section: {**header[section], field: pages[page - 1]}, "page": page, "pages": len(pages)}
    if page < len(pages):
        result["next_page"] = {"tool": "analysis_brief", "arguments": {**call, "page": page + 1}}
    return result


def t_play_sql(ctx: T.Ctx, args: dict) -> dict:
    from wowstats.analysis import drive

    q = str(args.get("query") or "")
    if not q.strip():
        raise T.ToolError("query is required")
    char, page = _query_char(ctx, args), int(args.get("page") or 1)
    with drive.lane_scope(args.get("lane")):
        out = drive.sql(_env(ctx), char, q, page, int(args.get("page_size") or 40), ctx.store, run_id=_run_id(args))
    if page == 1 and "error" not in out:  # once per query, not on every page
        # What every other answer on this character carries (tools.coverage_for):
        # one coverage, so query_metric, play_sql and the rest never disagree.
        out["coverage"] = T.coverage_for(ctx, char)
    return out


# The query_metric grammar, with the filtered calls only: the unfiltered
# index sat at 31,974 of its 32,000 characters (2026-11-25). The input
# schema alone has every argument, and the wow-analyse-play skill repeats it.
METRIC_HOW = ("query_metric with metrics (names above), group_by (dimensions), where ([{dimension, op, value}] or "
              "values for in), grain (day, week, month: groups by time), since/until (YYYY-MM-DD), order_by "
              "(names, '-name' for descending), limit. Metrics from different models are each aggregated, then "
              "joined on group_by. A metric with eligibility reads only the rows it names, on every side; one "
              "with min_evidence is NULL below that many observations, and its <name>_evidence column counts "
              "them (0: none, unavailable).")
TOOL_METRICS_HOW = ("The store models' metrics: what players, prices and talent_changes compute over the rows they "
                    "read from the store for that one answer (nothing kept). Call those tools for them; "
                    "query_metric and play_sql don't hold their rows.")
VIEWS_HOW = ("The views per grain are these metrics compiled at one entity each, one row per key: read them with "
             "play_sql (SELECT * FROM per_level WHERE level >= 30), before the raw tables. Each metric column "
             "follows its metric's rules (eligibility, min_evidence).")
# Full definitions per filtered call: 40 is about 20,000 characters. The
# unfiltered call is an index (~30,000 characters): the whole catalogue was
# 200,000, over Claude Code's MCP output limit and the server runner's cut
# (analysis.auto.RESULT_CHARS), so a model saw a fifth of it (2026-11-23).
METRICS_PER_CALL = 40
# The index's line for the metrics that read two models (the model file's cross section).
CROSS = "Ratios and shares across two models on a shared dimension: XP an hour by source, kills and deaths an hour."
# 110 until the fights metrics (2026-11-28, 32,295 characters then, over INDEX_BUDGET: 32,000); 100 until
# the kill counts (2026-11-29: 32,200 with 342 metrics; 31,407 at 90).
LINE_CHARS = 90


def _line(text: str | None) -> str:
    """A description's first sentence, at most LINE_CHARS."""
    import re

    t = " ".join(str(text or "").split())
    m = re.match(r"(.+?\.)(\s|$)", t)
    t = m.group(1) if m else t
    return t if len(t) <= LINE_CHARS else t[:LINE_CHARS - 1].rsplit(" ", 1)[0] + "…"


def t_list_metrics(ctx: T.Ctx, args: dict) -> dict:
    """The semantic layer's catalogue: an index without a filter, full
    definitions for the metrics and views a filter picks."""
    from wowstats.analysis import semantic

    cat = semantic.catalogue()
    store = semantic.store_catalogue()["metrics"]
    views = semantic.views()
    names = args.get("names")
    if names is not None and (not isinstance(names, list) or not all(isinstance(n, str) for n in names)):
        raise T.ToolError("names is a list of metric or view names, e.g. [\"played_s\", \"per_level\"]")
    model = str(args.get("model") or "").strip()
    search = str(args.get("search") or "").strip().lower()
    if not (names or model or search):
        # Two levels (the index passed its budget at 413 metrics a line each,
        # tests/mcp/test_tool_surface.py): here a model's one line and its
        # metrics' names; a metric's own text comes with the model, the
        # names or the search, in full.
        spec = semantic.spec()
        index: dict[str, dict] = {}
        for m in cat["metrics"]:
            index.setdefault(m["model"], {"about": _line((spec.get(m["model"]) or {}).get("description")) or CROSS,
                                          "metrics": []})["metrics"].append(m["name"])
        tool_index: dict[str, list] = {}
        for m in store:
            tool_index.setdefault(m["model"], []).append(m["name"])
        return {"models": index, "tool_metrics": tool_index,
                "views": {n: _line(v["description"]) for n, v in views.items()},
                "dimensions": [d["name"] for d in cat["dimensions"]], "grains": cat["grains"], "ops": cat["ops"],
                "how": "An index, first level: each model with one line on what its rows are, and its metrics' "
                       "names. Second level, a metric's definition (description, kind, unit, caveats, aggregation, "
                       "eligibility, min_evidence, group_by): call list_metrics with model (one model above: all "
                       "its metrics), names (metric or view names) or search (words in a name or description). "
                       "Read a metric's definition before you quote it. query_metric's arguments are in its "
                       "input schema; a filtered call here also gives their grammar."}
    known_models = {m["model"] for m in cat["metrics"]} | {m["model"] for m in store}
    if model and model not in known_models:
        raise T.ToolError(f"unknown model {model!r}: list_metrics without arguments lists the models")
    if names:
        known = {m["name"] for m in cat["metrics"]} | {m["name"] for m in store} | set(views)
        bad = [n for n in names if n not in known]
        if bad:
            raise T.ToolError(f"unknown metric or view {', '.join(map(repr, bad))}: list_metrics without "
                              "arguments lists them")

    def keep(m: dict) -> bool:
        return ((not names or m["name"] in names) and (not model or m["model"] == model)
                and (not search or search in f"{m['name']} {m.get('description') or ''}".lower()))

    metrics = [m for m in cat["metrics"] if keep(m)]
    tool_metrics = [m for m in store if keep(m)]
    picked_views = {n: v for n, v in views.items() if (names and n in names) or (
        search and not names and not model and search in f"{n} {v['description']}".lower())}
    more = max(0, len(metrics) - METRICS_PER_CALL)
    metrics = metrics[:METRICS_PER_CALL]
    dims = set().union(*(m.get("group_by") or () for m in metrics)) if metrics else set()
    return {"metrics": [{k: m[k] for k in ("name", "model", "kind", "unit", "description", "caveats",
                                            *semantic.FIELDS, "group_by")} for m in metrics],
            **({"more": f"{more} more match: narrow with names or model"} if more else {}),
            "dimensions": [{k: d[k] for k in ("name", "description", "models", "unit") if d.get(k) is not None} | (
                {"grains": d["grains"]} if "grains" in d else {}) for d in cat["dimensions"] if d["name"] in dims],
            "grains": cat["grains"], "ops": cat["ops"],
            "views": [{"name": n, "one_row_per": v["entity"], "description": v["description"],
                       "columns": [{k: c[k] for k in ("name", "unit", "description") if c.get(k)}
                                   for c in v["columns"]]} for n, v in picked_views.items()],
            "tool_metrics": [{k: m[k] for k in ("name", "model", "unit", "description", *semantic.FIELDS) if k in m}
                             for m in tool_metrics],
            **({"tool_metrics_how": TOOL_METRICS_HOW} if tool_metrics else {}),
            **({"views_how": VIEWS_HOW} if picked_views else {}),
            "how": METRIC_HOW}


def t_query_metric(ctx: T.Ctx, args: dict) -> dict:
    from wowstats.analysis import drive

    q = {k: _obj(args[k]) if k in ("where",) else args[k] for k in
         ("metrics", "group_by", "where", "grain", "since", "until", "order_by", "limit") if k in args}
    with drive.lane_scope(args.get("lane")):
        out = drive.metric(_env(ctx), _query_char(ctx, args), q, ctx.store, run_id=_run_id(args))
    if out.get("refused") == "lane":
        return {"error": out["error"]}
    if "error" in out:  # an unknown metric, a bad filter: the call failed, so it says so (isError)
        raise T.ToolError(out["error"])
    if not args.get("show_sql"):  # the SQL on request: 2 KB a call nobody reads in a lane (propose_finding re-runs it)
        out = {k: v for k, v in out.items() if k not in ("sql", "params")}
    return {**out, "coverage": T.coverage_for(ctx, out["char"])}


def _obj(v):
    """Some clients send nested objects as JSON text."""
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


def t_propose_finding(ctx: T.Ctx, args: dict) -> dict:
    from wowstats.analysis import drive

    f = _obj(args.get("finding"))
    if not isinstance(f, dict):
        raise T.ToolError("finding must be an object (analysis_brief's finding_shape)")
    if args.get("sql"):
        f = {**f, "sql": args["sql"]}
    if args.get("metric_query"):
        f = {**f, "metric_query": _obj(args["metric_query"])}
    with drive.lane_scope(args.get("lane")):
        return drive.propose(_env(ctx), _run_char(ctx, args), f, ctx.store, _run_id(args))


def t_analysis_submit(ctx: T.Ctx, args: dict) -> dict:
    from wowstats.analysis import drive

    with drive.lane_scope(args.get("lane")):
        return drive.submit(_env(ctx), _run_char(ctx, args), str(args.get("pass") or ""), _obj(args.get("answer")),
                            ctx.store, _run_id(args), str(args.get("missing") or "").strip() or None)


def _run_id(args: dict) -> str | None:
    return str(args.get("run") or "").strip() or None


def t_analysis_progress(ctx: T.Ctx, args: dict) -> dict:
    from wowstats.analysis import drive

    return drive.progress(_env(ctx), _char(ctx, args), ctx.store)


def t_dashboard_refresh(ctx: T.Ctx, args: dict) -> dict:
    """Refresh the caller's dashboard on the client: the caller's own model
    runs the analysis (`analyse`'s procedure, the same tools), so it costs
    the server nothing. It used to queue a run of the server's model, and the
    owner's own AI calling it spent the host's provider money in the lab
    (2026-11-21). The server's automatic refreshes stay for players who never
    refresh themselves (wowstats.analysis.auto); this only reads their timers."""
    from wowstats.analysis import auto

    server = auto.service().status(ctx)
    timers = (server.get("timer") or {}).get("chars") or []
    # The most out of date first: due, then most play since its refresh.
    order = [t["char"] for t in sorted(timers, key=lambda t: (not t["due"], -t["played_since_s"]))
             if t["played_since_s"] > 0]
    char = _char(ctx, args) if str(args.get("char") or "").strip() else (order or [_char(ctx, {})])[0]
    # While the server's own run holds this character's run, `analyse` is
    # refused here as every driving tool is (drive.SecondDriver): the answer
    # is that refusal, never a second run to start beside it.
    out = t_analyse(ctx, {"char": char, "goals": args.get("goals")})
    do = (f"Run the analysis now for {char}: follow `instructions` (analysis_brief first), lane by lane, and hand "
          f"each lane and then the synthesis in with analysis_submit. The accepted synthesis refreshes the "
          f"dashboard (How you play) and resets {char}'s timer.")
    rest = [c for c in order if c != char]
    return {"runs_on": "client",
            "server_cost": "none: your own model does the analysis; this call starts nothing on the server",
            "do": do, **({"then": rest, "then_do": "the same for each, one character per run"} if rest else {}),
            **out, "server_automatic_refresh": server}


def warm(ctx: T.Ctx, args: dict) -> bool:
    """The call's character already has its workspace open (no build ahead):
    the MCP answers it inline rather than as a task (wowstats.mcp.tasks)."""
    from wowstats.analysis import drive

    c = str(args.get("char") or "").strip().replace(" ", "-")
    return bool(c) and drive.warm(_env(ctx), c, ctx.store)


def _ids(args: dict, cap: int) -> list[str]:
    ids = args.get("ids") or []
    if isinstance(args.get("id"), str) and args["id"].strip():  # kb_get's single id: what clients send (#668)
        ids = [args["id"].strip(), *(ids if isinstance(ids, list) else [])]
    if not isinstance(ids, list) or not ids:
        raise T.ToolError("ids is a list of kind:id strings, e.g. [\"npc:1234\", \"quest:56\"]")
    return [str(i) for i in ids][:cap]


def _note_kb(ctx: T.Ctx, args: dict) -> None:
    from wowstats.analysis import drive

    if str(args.get("char") or "").strip():
        drive.note_kb(_env(ctx), _char(ctx, args))


def t_kb_get(ctx: T.Ctx, args: dict) -> dict:
    from wowstats import kbrows
    from wowstats.analysis import kb

    if args.get("subject"):  # a subject's research rows, whole, with their quotes (the brief's kb_facts index)
        _note_kb(ctx, args)
        return kbrows.subject_page(str(args["subject"]), int(args.get("page") or 1))
    ids = _ids(args, 10)
    _note_kb(ctx, args)
    return {"documents": kb.shared(_env(ctx)).get(ids)}


def t_kb_lookup(ctx: T.Ctx, args: dict) -> dict:
    from wowstats.analysis import kb

    ids = _ids(args, 100)
    _note_kb(ctx, args)
    k = kb.shared(_env(ctx))
    out = {}
    for i in range(0, len(ids), 10):
        for d in k.get(ids[i:i + 10], cap=0):
            out[d["id"]] = None if d.get("missing") else d.get("title")
    return {"names": out, "note": "null: the knowledge base doesn't have it"}


def _guard(fn):
    def wrapped(ctx, args):
        from wowstats.analysis import drive

        try:
            return fn(ctx, args)
        except drive.SecondDriver as e:
            # One driver per run: the server's own run holds this character's.
            # Refused whole, in the shape every driving tool's caller reads.
            return {"refused": "second_driver", "accepted": False, "stored": False, "why": str(e),
                    "driver": e.holder, "next": dict(drive.WAIT)}
        except drive.FactsPending as e:
            if e.retry > 0:
                # A build under way makes them: the server waits and asks
                # again (AnswerBuildingError), as for any answer the builder
                # publishes; answering "none" let a client conclude there
                # was no run (CI: the evaluation's first_pass, whenever the
                # build was still going).
                raise T.AnswerBuildingError(str(e), e.retry) from None
            return {"answer": None, "why": str(e)}
        except LookupError as e:
            return {"answer": None, "why": str(e)}
    wrapped.__name__ = fn.__name__
    return wrapped


S = T.schema
GOALS = {"type": "string", "maxLength": 600,
         "description": "The player's own words for what they want from the game; kept for the next runs."}
# Lanes at once, one subagent each: every call of a subagent names its lane.
LANE = {"type": "string",
        "description": "Only when lanes run at once, one subagent each: the id of the lane this call is for. "
                       "Leave it out to go lane by lane."}
RUN = {"type": "string",
       "description": "With lane: the run id the lane's brief gave (`run`). Every call that names a lane may name it; "
                      "a call for another run is refused and says which run is open."}
# Said where only a client reads it: in the arguments below, which the server's
# own lane conversations never get (CLIENT_ONLY, auto.tool_defs). They already
# run inside one lane each.
BRIEF_LANE = {**LANE, "description": LANE["description"] + (
    " With subagents, the lanes can go at once: after start, give each open lane to a subagent. "
    "Every call a lane's subagent makes passes the same `lane` and `run`: `analysis_brief`, `play_sql`, "
    "`query_metric`, `propose_finding`, `analysis_submit`. When every lane is handed in or "
    "missing, analysis_brief(section=\"synthesis\") without a lane.")}
SUBMIT_LANE = {**LANE, "description": LANE["description"] + (
    " The call hands in that lane only, once, and no other lane comes back.")}
MISSING = {"type": "string",
           "description": "With pass lane and `lane`: why this lane couldn't be done (its subagent stopped, an "
                          "error), in a few words. The lane is then missing: the synthesis, the page and "
                          "play_analysis say so, as for a lane the server couldn't finish. A lane done whose facts "
                          "hold nothing worth saying is handed in with findings [] instead."}
CLIENT_ONLY = ("lane", "run", "missing", "lanes")
# A focused run: only the lanes a question needs (routing in analyse and the start brief names them).
LANES = {"type": "array", "items": {"type": "string", "enum": list(LANE_IDS)}, "minItems": 1,
         "maxItems": len(LANE_IDS),
         "description": "Run only these lanes (a focused run, e.g. [\"deaths\", \"pulls\"] for \"why do I "
                        "die\"): `routing` in analyse's and the start's answer names them for the goals. A new "
                        "run; with a run open on other lanes, add restart."}
ANALYSIS_TOOLS: tuple[T.Tool, ...] = (
    T.Tool("analyse", "Analyse my play",
           "Start the play analysis of a character, or go on with the open run: you (the model) run it lane by "
           "lane with the tools below, the server judges every finding. Returns the procedure, where the run "
           "stands, and with goals (\"why do I die\", \"gold for dual spec\") the lanes that answer them "
           "(`routing`). The same as the `analyse` prompt, for clients without prompts; dashboard_refresh returns it "
           "for the character whose analysis is most out of date.",
           S({"char": CHAR, "goals": GOALS}), _guard(t_analyse)),
    T.Tool("analysis_brief", "Analysis brief",
           "The play analysis' brief: start (the rules, the ten lanes in order, and the lane to do now: its "
           "question, the time at stake and the facts the server measured, each with an id to cite), lane (that "
           "lane again), synthesis (every lane distilled, after the last), schema (the tables play_sql reads, "
           "paged), kb_facts (the knowledge base's facts on the character's own subjects, paged). "
           "Oversized briefs return read_section or next_page with the next call. "
           "The first call opens a run; `restart` starts a new one.",
           S({"char": CHAR, "section": {"type": "string", "enum": ["start", "lane", "synthesis", "schema", "kb_facts"],
                                    "description": "Which part of the brief: start, then whatever `next` says."},
              "lane": BRIEF_LANE, "run": RUN,
              "page": {"type": "integer", "minimum": 1,
                       "description": "The page of the schema, kb_facts, lane facts or synthesis."}, "goals": GOALS,
              "restart": {"type": "boolean", "description": "Drop the open run and start a new one."},
              "lanes": LANES}),
           _guard(t_analysis_brief), writes="replaces", task=True),
    T.Tool("play_sql", "Query the play database",
           "One read-only DuckDB SELECT on the character's analysis database. Governed views first: per_level, "
           "per_session, per_zone, per_dungeon, per_trip, per_guide, per_quest, per_slot (list_metrics `views`), "
           "named metrics one row per key; the next guide step: route_position; raw tables (analysis_brief "
           "schema) are the fallback. DuckDB: 7/2 = 3.5, COUNT(*) FILTER (WHERE ...). Paged (page_size <= 60).",
           S({"char": CHAR, "query": {"type": "string", "maxLength": 8000,
                                 "description": "One read-only DuckDB SELECT (WITH allowed): the views per "
                                                "grain (per_level...) first, else the raw tables."},
              "page": {"type": "integer", "minimum": 1, "maximum": 25,
                       "description": "Which page of the result."},
              "page_size": {"type": "integer", "minimum": 1, "maximum": 60,
                            "description": "Rows per page (default 40)."}, "lane": LANE, "run": RUN},
             ("char", "query")),
           _guard(t_play_sql), writes="counts", task=True),
    T.Tool("list_metrics", "Metric catalogue",
           "The semantic layer's catalogue. Without arguments: an index (each model in one line with its "
           "metrics' names; the views per grain play_sql reads; dimensions, grains). With names, model or search: full "
           "definitions (kind, unit, caveats, dimensions) and the views' columns. Time at a level: played_s "
           "(Polestar's split), online_s (Recorder), active_s (AFK off), calendar_s (ding to ding).",
           S({"names": {"type": "array", "items": {"type": "string"}, "maxItems": 40,
                        "description": "Metric or view names, e.g. [\"played_s\", \"per_level\"]."},
              "model": {"type": "string", "maxLength": 40, "description": "One model's metrics, e.g. levels."},
              "search": {"type": "string", "maxLength": 80,
                         "description": "Words in a metric's name or description, e.g. death."}}),
           _guard(t_list_metrics)),
    T.Tool("query_metric", "Query a metric",
           "Named metrics (list_metrics) grouped by dimensions, filtered, cut by a time grain: the server "
           "compiles the question from the declared model and runs it read-only on the character's data. "
           "Returns the rows and each metric's definition and caveats; with show_sql, the SQL and its "
           "bound parameters too (values never go into the SQL). propose_finding takes the same call as "
           "evidence (metric_query).",
           S({"char": CHAR,
              "metrics": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 8,
                          "description": "Metric names from list_metrics, e.g. [\"played_s\", \"online_s\"]."},
              "group_by": {"type": "array", "items": {"type": "string"}, "maxItems": 4,
                           "description": "Dimension names, e.g. [\"level\"] or [\"zone\"]."},
              "where": {"type": "array", "maxItems": 8, "items": {"type": "object"},
                        "description": "Conditions [{dimension, op, value}]: op is =, !=, <, <=, >, >=, in, "
                                       "not in (with values: [...]), is null, is not null."},
              "grain": {"type": "string", "enum": ["day", "week", "month"],
                        "description": "Group by time at this grain (local time)."},
              "since": {"type": "string", "description": "From this date, YYYY-MM-DD (local time)."},
              "until": {"type": "string", "description": "Through this date, YYYY-MM-DD (local time)."},
              "order_by": {"type": "array", "items": {"type": "string"}, "maxItems": 4,
                           "description": "Output names; prefix with - for descending, e.g. [\"-deaths\"]."},
              "limit": {"type": "integer", "minimum": 1, "maximum": 500,
                        "description": "Rows at most (default 50)."},
              "show_sql": {"type": "boolean", "description": "Also return the compiled SQL and its parameters."},
              "lane": LANE, "run": RUN}, ("char", "metrics")),
           _guard(t_query_metric), writes="counts", task=True),
    T.Tool("propose_finding", "Propose a finding",
           "Hand one finding to the judge: its evidence is a lane's fact (`fact`: its id; the server fills the "
           "numbers and adds the row's caveat), a query_metric call or one SQL. The judge re-runs it, checks the "
           "values, the action and the KB ids, then stores it or says why not. Every measured number is a "
           "placeholder ({n}, {rows[1].gain:.1f}); any other goes in `constants`. `action: null`: an observation.",
           S({"char": CHAR, "finding": {"type": "object", "description": "key, title, claim, relevance, action "
                                        "({do, where, blocked_by, next_step} or null), one of fact (a lane "
                                        "fact's id), metric_query or sql (with expect), and optionally "
                                        "constants ([{value, label}]: label is level, top-n, threshold, "
                                        "game-rule, patch, group-size or ordinal), holds, effect, sample, kb"},
              "sql": {"type": "string", "maxLength": 8000,
                      "description": "The SQL behind the finding, re-run by the judge."},
              "metric_query": {"type": "object",
                               "description": "Instead of sql: the query_metric arguments behind the finding "
                                              "(metrics, group_by, where, grain...); the judge compiles and re-runs "
                                              "it, and the finding's placeholders name its output columns."},
              "lane": LANE, "run": RUN},
             ("char", "finding")),
           _guard(t_propose_finding), writes="replaces", task=True),
    T.Tool("analysis_submit", "Hand in a lane or the synthesis",
           "Hand in a lane ({lane, read, findings}: the answer brings the next lane, after the last one the "
           "synthesis) or the synthesis ({keep, drop, findings, nudges, patterns, clashes, driver}; drop: each "
           "finding left out, with why). The server checks it and answers with what comes next.",
           S({"char": CHAR, "pass": {"type": "string", "enum": ["lane", "synthesis"],
                                "description": "lane, or synthesis once every lane is handed in."},
              "answer": {"type": "object", "description": "The answer, in the shape analysis_brief gives."},
              "lane": SUBMIT_LANE, "run": RUN, "missing": MISSING},
             ("char", "pass", "answer")), _guard(t_analysis_submit), writes="replaces"),
    T.Tool("analysis_progress", "Analysis progress",
           "Where the analysis run stands (lanes done and open, failed lanes with why, queries, findings "
           "proposed, verified, refused with why), the next step, the last run and nightly recheck. `resumes`: "
           "what going on keeps when the run sat an hour or was another driver's. While the server runs it, "
           "driving calls answer refused: second_driver, with who and where.",
           S({"char": CHAR}), _guard(t_analysis_progress)),
    T.Tool("dashboard_refresh", "Refresh my dashboard",
           "Refresh your dashboard (How you play) on the client: you, the calling model, run the analysis; it "
           "costs the server nothing and starts nothing there. Returns `analyse`'s procedure for the character "
           "most out of date (or `char`), `do`, and `then` for the others; the accepted synthesis refreshes the "
           "dashboard and resets its timer. Also: the server's automatic refreshes, the install's "
           "budget and yours.",
           S({"char": CHAR, "goals": GOALS}), _guard(t_dashboard_refresh)),
    T.Tool("kb_get", "Knowledge base documents",
           "Full knowledge base documents by id (kind:id, e.g. npc:1234, quest:56, note:xp-sources), up to 10, each "
           "with its source. Or `subject` (a typed id from the analysis brief's kb_facts index, e.g. dungeon:1583, "
           "game:riding): that subject's open research facts and notes, each with its quote and source, paged.",
           S({"char": CHAR, "ids": {"type": "array", "items": {"type": "string"}, "maxItems": 10,
                               "description": "Up to 10 kind:id strings, e.g. npc:1234, quest:56."},
              "id": {"type": "string", "description": "One kind:id, e.g. npc:1234 (the same as ids with one)."},
              "subject": {"type": "string", "description": "A research subject id, e.g. dungeon:1583, class:MAGE."},
              "page": {"type": "integer", "minimum": 1, "description": "The subject's page (default 1)."}}, ()),
           _guard(t_kb_get), writes="counts"),
    T.Tool("kb_lookup", "Names for ids",
           "Names for up to 100 ids at once (kind:id: spell, item, quest, npc, zone...); null when the knowledge "
           "base doesn't have it.",
           S({"char": CHAR, "ids": {"type": "array", "items": {"type": "string"}, "maxItems": 100,
                               "description": "Up to 100 kind:id strings, e.g. npc:1234, quest:56."}}, ("ids",)),
           _guard(t_kb_lookup), writes="counts"),
)
