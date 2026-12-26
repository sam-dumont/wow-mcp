"""The class guide over MCP (wowstats.classguide): how to level the
character's class at its level, from the knowledge base's `classes` lane
and Forever's own trainer and talent data, every statement with its source.
"""

from __future__ import annotations

import wowstats.mcp.common as C
import wowstats.mcp.reads as R
import wowstats.mcp.tools as T
from wowstats import balance, classguide, classmeta, news, prealt, wowsims
from wowstats.stores import opt_num

from .. import fightmix
from ..stores import SNAPSHOT_SORT, newest, pick_sheet, sheet_rows
from .store import parse_t

CHAR = C.CHAR


def _who(ctx: C.Ctx, char: str) -> dict:
    """The character's class, race, side and level, and its talents now
    (T.current_talents: Battle.net's, else the newest whole build an addon
    read, with `source`, `at` and `status`; None when no source has the
    build)."""
    st = ctx.store
    snap = sheet_rows(C.one_row(st), C.cf(char))
    last = st.logs(f"{C.rec(char)} kind:in(xp, level) | fields _time, level | sort by (_time desc) | limit 1",
                   limit=1)
    sheet = st.logs(f'feed:="wow-gear" {C.cf(char)} | fields _time, at_basis, source_id, class, race, faction '
                    f"| {SNAPSHOT_SORT} | limit 1", limit=1)
    s, r, g = pick_sheet(snap), (last or [{}])[0], newest(sheet)
    who = {**R.who(ctx, char), **{k: g[k] for k in ("class", "race", "faction") if g.get(k)},
           **{k: s[k] for k in ("class", "race", "faction") if s.get(k)}}
    newer = r if parse_t(r.get("_time")) >= parse_t(s.get("_time")) else s
    who["level"] = opt_num(newer.get("level")) or opt_num(s.get("level")) or opt_num(r.get("level"))
    who["talents"], _ = R.current_talents(ctx, char, who.get("class"))
    return who


def _spellbook(ctx: C.Ctx, char: str) -> dict | None:
    """What the character knows of its class trainer's ranks, by spell (the
    semantic layer's class_spells: learned, missing, talent or unknown, the
    basis, and `sources`: each source that showed a rank known, in the
    chain's order: Altoholic's spellbook, the Recorder's learn records, the
    player's casts in the combat log). None when no rank is known learned
    or missing (no source has one): every rank is unknown, and the guide
    says so."""
    m = R.metrics(ctx, char)
    if m is None:
        return None
    rows = m.ask(metrics=["spells_trainable_now"],
                 group_by=["spell_id", "spell_status", "spells_basis", "spell_source"])
    if not any(r["spell_status"] in ("learned", "missing") for r in rows):
        return None
    return {"status": {int(r["spell_id"]): r["spell_status"] for r in rows},
            "basis": next((r["spells_basis"] for r in rows if r["spells_basis"]), None),
            "sources": [s for s in ("altoholic", "learn", "combatlog") if any(r["spell_source"] == s for r in rows)]}


def _prices(ctx: C.Ctx, char: str) -> dict | None:
    """What each rank of the class costs this character now, {spell:
    (copper, basis_kind, None)}: the prepared class_rank_prices through the
    semantic layer's class_spells (wowstats.spending.rank_prices, the chain
    gold_spend uses). None without the prepared data."""
    m = R.metrics(ctx, char)
    if m is None:
        return None
    rows = m.ask(metrics=["spells_trainable_now"], group_by=["spell_id", "training_rank_copper", "training_cost_from"])
    return {int(r["spell_id"]): (None if r["training_rank_copper"] is None else round(r["training_rank_copper"]),
                                 r["training_cost_from"] or "none", None) for r in rows if r.get("spell_id")} or None


def _no_class(char: str | None) -> dict:
    """No class known for the character (only level splits arrived): an
    answer that says so and how to ask, never an error."""
    return {"char": char, "answer": None, "why": "the character's class isn't known yet",
            "classes": [x.title() for x in classguide.CLASSES],
            "unlock": "Log in once with Polestar on, then log out; or ask again with `class`."}


# What class_guide with to_level answers: the talent path and its sources.
PATH_KEEP = ("class", "level", "race", "faction", "spec", "talent_path_source", "talent_path", "reference_label",
             "reference_guides", "talents_from", "respec", "talents", "contradictions", "kb", "note")


def t_class_guide(ctx: C.Ctx, args: dict) -> dict:
    cls = str(args.get("class") or "").strip()
    who: dict = {}
    char = None
    if not cls or args.get("char") or ctx.default_char:
        try:
            char = R.resolve_char(ctx, args)
            who = _who(ctx, char)
        except C.ToolError:
            if not cls:
                raise
    asked = cls or who.get("class")
    if not asked:
        return _no_class(char)
    if cls and classguide.token(cls) != classguide.token(who.get("class")):
        # Another class: the character's race, level and talents don't apply;
        # its side still says which trainers it can reach.
        who = {"faction": who.get("faction")} if who.get("faction") else {}
    level = opt_num(args.get("level")) or who.get("level") or 1
    to_level = opt_num(args.get("to_level"))
    if to_level is not None and int(to_level) < int(level):
        raise C.ToolError(f"to_level ({int(to_level)}) is below the level asked ({int(level)})")
    own = bool(who.get("class")) and int(level) == int(who.get("level") or 0)
    try:
        g = classguide.guide(asked, int(level), who.get("race"), who.get("faction"), who.get("talents"),
                             _spellbook(ctx, char) if own else None, _prices(ctx, char) if own else None,
                             to_level=int(to_level) if to_level is not None else None)
    except ValueError as e:
        raise C.ToolError(str(e)) from None
    if to_level is not None:
        # The talent path over a range (#715): the path and what says why, not the brackets' advice (one a
        # level, as class_guide without to_level gives it), so the whole path stays under the cap.
        g = {k: g[k] for k in PATH_KEEP if k in g}
        g["talents"] = [s for s in g.get("talents") or [] if not isinstance(s, dict) or not s.get("levels")
                        or (s["levels"][0] <= int(to_level) and s["levels"][-1] >= int(level))]
        g["contradictions"] = [s for s in g.get("contradictions") or [] if s.get("topic") in (None, "talents")
                               and (not s.get("levels") or (s["levels"][0] <= int(to_level)
                                                            and s["levels"][-1] >= int(level)))]
        g["note"] = ("talent_path: the class path's picks from the level to to_level, one a point, `have` when the "
                     "character's talents are known. The trainer spells and each bracket's advice: class_guide "
                     "without to_level. " + g.get("note", ""))
        return {"char": char if who.get("class") else None, **g}
    # The next bracket repeats what still holds from this one: say so instead
    # of sending it twice (the answer stays under tools.KB_CHARS).
    now, nxt = g.get("now") or {}, g.get("next") or {}
    same = [k for k in list(nxt) if k != "levels" and nxt[k] and nxt[k] == now.get(k)]
    for k in same:
        nxt.pop(k)
    if same:
        nxt["same_as_now"] = same
    # A list that only partly repeats: the statements already in `now` go
    # by id (same_ids_as_now), so the answer's room goes to its citations.
    kept_ids = []
    for k, v in list(nxt.items()):
        if k == "levels" or not isinstance(v, list) or not isinstance(now.get(k), list):
            continue
        seen = {x.get("id") for x in now[k] if isinstance(x, dict) and x.get("id")}
        rest = [x for x in v if not (isinstance(x, dict) and x.get("id") in seen and x in now[k])]
        if len(rest) < len(v):
            kept_ids += [x["id"] for x in v if x not in rest]
            nxt[k] = rest
    if kept_ids:
        nxt["same_ids_as_now"] = kept_ids
    if g.get("stats") and g["stats"] == now.get("stats"):
        g.pop("stats")
    # The class-wide lists, kept to the two brackets asked about.
    lo = (now.get("levels") or [int(level)])[0]
    hi = (nxt.get("levels") or now.get("levels") or [int(level)])[-1]
    for k in ("talents", "spells", "contradictions"):
        if isinstance(g.get(k), list):
            g[k] = [s for s in g[k] if not isinstance(s, dict) or not s.get("levels")
                    or (s["levels"][0] <= hi and s["levels"][-1] >= lo)]
    return {"char": char if who.get("class") else None, **g}


META_HOW = ("score: 0-100, the weighted mean of the parts measured (talents 40, gear 40, enchants 20; a part "
            "with no data is left out, never counted as 0). talents: the share of the levelling build's points "
            "(the class path at the character's level) the character has where the build puts them. gear: worn "
            "points over worn plus each slot's best gain now, with our levelling weights below 60, "
            "PvE or PvP weights at 60 (see `score_source`). enchants: the enchantable slots the meta names an "
            "enchant for at this level, "
            "enchanted or not (only when the item links say). gaps: the moves that cost the score most, each with "
            "what, where and what blocks it. meta: the knowledge base's statements with their source, date, "
            "confidence and scope; checked is the newest day they were checked or changed, stale past 21 days. "
            "Consumables and professions are described, not measured. A tank or healer spec's talents score against "
            "the levelling build before 60 and against the role's endgame build at 60 (meta.build.target); with no "
            "sourced build the part is 'no target yet' and left out; before 60, a tank or healer spec asked (or worn) "
            "still gets meta.build.target, its level-60 build marked beside_levelling: the build to plan a second "
            "spec for, not the one scored. meta.coming_up: what is coming on Forever "
            "(raid or dungeon openings, phases, rulesets) with its day, or 'announced, no date' when none was "
            "announced (never guess one), what it changes for this class, its source; adherence.prep: what to "
            "get ready for an event within 4 weeks that concerns the character (advice, not part of the score).")


def t_class_meta(ctx: C.Ctx, args: dict) -> dict:
    """The state of the meta for a class and spec (wowstats.classmeta), and,
    for the character, how close it is to it."""
    cls = str(args.get("class") or "").strip()
    spec = str(args.get("spec") or "").strip() or None
    char = None
    if not cls or args.get("char") or ctx.default_char:
        try:
            char = R.resolve_char(ctx, args)
        except C.ToolError:
            if not cls:
                raise
    if char:
        v = R._views(ctx)
        v.own_aliases(char)  # the character's aliases (Name-Realm and Name Realm are one)
        data = v.char(char)
        hd = dict(data.get("header") or {})
        if not hd.get("class") or not hd.get("level"):
            # The page's answer reads the newest sheet; the class guide's
            # reads (_who) also take the Recorder's and the snapshots'.
            who = _who(ctx, char)
            hd.update({k: who[k] for k in ("class", "race", "faction", "level") if who.get(k) and not hd.get(k)})
            if isinstance(hd.get("level"), float):
                hd["level"] = int(hd["level"])
            tal = data.get("talents") if (data.get("talents") or {}).get("available") else who.get("talents")
            data = {**data, "header": hd, "talents": tal}
        mine = hd.get("class")
        if not cls and not mine:
            return _no_class(char)
        if not cls or classguide.token(cls) == classguide.token(mine):
            if spec:
                data = {**data, "spec": {**(data.get("spec") or {}), "name": spec}}
            a = v.meta(char, data, cite=True, cov=T.coverage_for(ctx, char))
            if not a.get("available"):
                raise C.ToolError(a.get("why") or "no meta for this class yet")
            return {**a, "how": META_HOW}
    if not cls:
        raise C.ToolError("the character's class isn't known yet: name one with `class`")
    if not classguide.token(cls):
        raise C.ToolError(f"unknown class {cls!r}: one of {', '.join(x.title() for x in classguide.CLASSES)}")
    level = opt_num(args.get("level"))
    d = classmeta.describe(cls, spec, int(level) if level else None, cite=True)
    if not d:
        raise C.ToolError(f"the knowledge base has no meta for {cls} yet")
    return {"char": None, "meta": d, "adherence": None,
            "how": "Another class than the character's: the meta only, no adherence. " + META_HOW}


NEWS_HOW = ("Each item is one line in our own words from the weekly knowledge-base pass over Forever's news "
            "feeds (Wowhead's Forever news, Blizzard's blue posts, the guides the KB cites), with its category, "
            "the day it was said, its source and who it concerns (classes, levels, roles). for_you: it concerns "
            "the character (class, level, role). upcoming: events to come, soonest first; `starts` is the "
            "announced day, null when none was announced ('announced, no date'): never guess one. Past events "
            "are left out. community: what players are saying that week on the official forums and "
            "r/wowforever, each thread a title, a link, a day, its counts and one line in our own words: opinions, "
            "never a fact or a date; cite them as what players say. category=community returns only those. "
            "category=pvp: the PvP items and every class change (the classes the character fights). `do` on an "
            "item: what each balance change it reports asks of the character, from its build (talent and "
            "points) and the change's mechanic; rules_in_force has each change with its own `do`.")


def t_news(ctx: C.Ctx, args: dict) -> dict:
    """What's up on Forever this week (or since a day), for the character
    or a class/level/role."""
    since = str(args.get("since") or "").strip() or None
    if since and not news.DAY.match(since):
        raise C.ToolError("since is YYYY-MM-DD")
    week = str(args.get("week") or "").strip() or None
    if week and not news.DAY.match(week):
        raise C.ToolError("week is YYYY-MM-DD")
    cls = str(args.get("class") or "").strip() or None
    if cls and not classguide.token(cls):
        raise C.ToolError(f"unknown class {cls!r}: one of {', '.join(x.title() for x in classguide.CLASSES)}")
    level = opt_num(args.get("level"))
    role = args.get("role") or None
    category = str(args.get("category") or "").strip().lower() or None
    if category and category not in (*news.CATEGORIES, "community"):
        raise C.ToolError(f"unknown category {category!r}: one of {', '.join((*news.CATEGORIES, 'community'))}")
    chars = []
    char = None
    who = None
    if not (level or role) and (args.get("char") or ctx.default_char):
        try:
            char = R.resolve_char(ctx, args)
        except C.ToolError:
            char = None
        if char:
            who = _who(ctx, char)
            # A class filter for another class than the character's: that class's news, nothing of the build.
            if cls and classguide.token(who.get("class")) != classguide.token(cls):
                char, who = None, None
            else:
                spec = (who.get("talents") or {}).get("spec") if isinstance(who.get("talents"), dict) else None
                chars = [{**who, "spec": spec}]
    out = news.digest(chars=chars if not cls else [], since=since, week=week, cls=cls,
                      level=int(level) if level else None, role=role, cite=True, category=category)
    if who:
        _news_do(out["items"], who)
    # A class-filtered answer stays the class's (no character block): its rules carry the build when the class is
    # the character's own (tools.rules_unnamed).
    return {"char": None if cls else char, **out, "how": NEWS_HOW}


def _news_do(rows: list[dict], who: dict) -> None:
    """Each item for the character that reports balance changes (the records citing the same notes): what each
    asks of it (balance.consequence: its build's talent and points, the change's mechanic), in place."""
    tal = who.get("talents") if isinstance(who.get("talents"), dict) else {}
    w = balance.who(who.get("class"), tal.get("spec"), who.get("level"))
    build = balance.build_of(tal)
    by_url: dict[str, list[dict]] = {}
    for r in balance.records():
        by_url.setdefault(str(r["source_url"]).rstrip("/"), []).append(r)
    for row in rows:
        if row.get("for_you") is False:
            continue
        recs = by_url.get(str(row.get("source_url") or "").rstrip("/")) or []
        do = [f"{d} ({r['effect']})" for r in recs if balance.applies(r, w)
              and (d := balance.consequence(r, w, build))]
        if do:
            row["do"] = do


TALENT_HOW = ("Every source of the talent history, none hidden (sources): what each can and can't show, its "
              "standing (current; outpaced: other sources stored talent changes after its newest read, so its newest "
              "value may be old: say so; no_events: nothing from it for this character, unknown, never 'no "
              "change'; unavailable: not on this site, or Battle.net data to my AI is off; behind: Battle.net's "
              "profile lags the game and its newest read shows a build an addon's earlier capture (`behind`) has "
              "grown out of: not used for a fight, not a change) and its newest read. "
              "Each change: its source, basis (event: the change itself, to the second; reads or "
              "first_seen: somewhere between window_start and t; open_start: already there at the source's first "
              "read), the points per tree before and after (ForeverDB, WoWSims Exporter, Battle.net) and the talents "
              "gained or dropped (rank before and after; from and to null: a talent spell learned or removed, its rank "
              "unknown). Two sources can show one respec twice, each with its own window: `row` is the same number "
              "on the changes that tell one move, newest row first. disagree: where two "
              "sources' current builds differ, both values (say both), Battle.net's newest read among them; "
              "`behind`: the source whose build is not the one the fights are filed under. not_recorded: talents "
              "Battle.net shows learned that WoWSims Exporter can't save. A Battle.net change is listed only "
              "where no addon that reads the whole build has a read on both sides of its window; outage: reads "
              "were missed inside the window, so it is wider than the 2 hours between two reads. fight_builds: "
              "the combat log's fights by the build in force, oldest build first, with fights, kills, dps and "
              "s_per_kill, and beside them each build's mix (n; level_gap and the below/at/above shares; "
              "pull_creatures and multi_pull; elite; grouped; hp_start_pct; power per type, its share given only "
              "where it means readiness (mana), else what it can't tell; gap_before_s; the pet's part) and "
              "like_for_like (" + fightmix.LFL_RULE + "; strict: " + fightmix.MATCH_RULE + ", a detail). The "
              "index compares two builds on the same mix of fights; the all-fights s_per_kill and dps use every "
              "fight and move with the mix: show both, the mix beside them. Seconds per kill moves with the "
              "creatures' health (mix.creature_hp); damage per second is the character's own output; the index "
              "doesn't control for a long cooldown used (mix.long_cooldown). One build is "
              "one row "
              "whatever the source: every source's build is told in the class's "
              "three trees, in the game's order (sources: who read it for how many of the fights; basis reads: "
              "between two reads that showed the build; in_force: after the source's newest read with no talent "
              "change and, for an addon, no level gained stored since; level: no read holds the fight, it is "
              "placed between two captures of an addon by the level then: certain at the level of the earlier "
              "build's points, above it on the assumption that each point was spent at its ding, so say it as "
              "placed by level, never as read; a build no read ever showed has the two captures around it as from "
              "and until); two builds one after the other are the "
              "before and after of the change between them, and they are also two periods (other levels, zones, "
              "creatures, gear): no proof the build did it. unknown: the fights with no build and why, never "
              "guessed. keepable false: joined for this answer and kept nowhere (Battle.net's builds live 3 "
              "weeks and never enter the prepared tables), so no kept finding can quote these numbers: say them "
              "in the conversation, with the build's source and dates.")


def t_talent_changes(ctx: C.Ctx, args: dict) -> dict:
    """How the talents changed (wowstats.views.talent_history), for the
    caller's own account: the state history's sources (WoWSims Exporter's
    saves, the Recorder's learned talent spells, Altoholic's spellbook) and
    Battle.net's last 3 weeks behind the Battle.net switch, read live and
    never kept. The same answer as the character page, and the build in
    force at each fight (Views.fight_builds), Battle.net's among them only
    behind that switch."""
    char = R.resolve_char(ctx, args)
    views = R._views(ctx)
    who = _who(ctx, char)
    h = views.talent_history(char, who.get("class"), live=bool(R.bnet_vm_url(ctx)))
    fights = {**views.fight_builds(char, h), "keepable": False}
    changes = h["changes"]
    # Each build beside class_meta's target at its level (#718), the changes and fight builds copied, never the
    # kept answers changed.
    if meta := _vs_meta(who, changes, fights.get("builds") or []):
        changes, fights["builds"] = meta.pop("changes"), meta.pop("builds")
    srcs = h["sources"]
    if not R.bnet_vm_url(ctx) and ctx.store.vm_url:
        srcs = [*srcs, {"source": "battlenet", "name": "Battle.net", "status": "unavailable", "why": R.BNET_OFF,
                        "last_read": None}]
    # Whether Battle.net's builds were among the ones tried, said with the fights: off is not "no build".
    bn = next((x for x in srcs if x["source"] == "battlenet"), None)
    fights["battlenet"] = ({"status": bn["status"], "why": bn.get("why")} if bn else
                           {"status": "unavailable", "why": "no Battle.net data on this site"})
    why = None
    if not h["available"]:
        why = ("No talent source has sent anything for this character: the Recorder writes a talent spell when "
               "you learn it; ForeverDB captures the whole build at each logout.")
    elif not h["changes"]:
        why = "No talent change in what the sources hold."
    return {"char": char, "days": h["days"], "sources": srcs, "changes": changes, "why": why,
            "not_recorded": h.get("not_recorded") or [], "disagree": h.get("disagree") or [],
            "fight_builds": fights, **({"vs_meta": meta} if meta else {}), "how": TALENT_HOW + VS_META_HOW}


VS_META_HOW = (" vs_meta: each build against class_meta's target at the level its points reach (points + 9: the "
               "levelling path's picks to then, or a tank or healer spec's endgame build at 60): `now` is the "
               "current build scored as class_meta scores it (have of the build's points, off_build, the next "
               "picks); each change's and each fight build's `vs_meta` gives the points per tree beside the "
               "meta's (`by`: above or below it) and the talents gained that the meta doesn't take by then. A "
               "change without points per tree (the Recorder, Altoholic) is read against the whole path.")


def _meta_trees(cls: str, trees: list[dict], spec: str | None) -> dict | None:
    """A build told as points per tree against the meta's target at the level those points reach
    (classmeta.target: the levelling path's picks, or a role's endgame build at 60)."""
    pts = sum(int(t.get("points") or 0) for t in trees)
    if not pts:
        return None
    level = min(classguide.MAX_LEVEL, pts + 9)
    t = classmeta.target(cls, classmeta.spec_name(cls, spec), level)
    if not t["want"]:
        return None
    ref = ((classguide.reference().get("classes") or {}).get(cls) or {}).get("talents") or {}
    meta: dict[str, int] = {}
    for name, rank in t["want"].items():
        tree = (ref.get(name) or {}).get("tree")
        meta[tree] = meta.get(tree, 0) + int(rank)
    rows = [{"tree": x["tree"], "points": int(x.get("points") or 0), "meta": meta.get(x["tree"], 0)} for x in trees]
    for r in rows:
        r["by"] = r["points"] - r["meta"]
    # A tree the meta spends in that the row doesn't name (a change lists the trees it moved): its points unknown.
    told = {x["tree"] for x in trees}
    rows += [{"tree": k, "points": None, "meta": n, "by": None} for k, n in meta.items() if k and k not in told]
    known = all(r["by"] is not None for r in rows)
    return {"level": level, "meta": t["label"], "trees": rows,
            "on_meta": all(r["by"] == 0 for r in rows) if known else None}


def _vs_meta(who: dict, changes: list[dict], builds: list[dict]) -> dict | None:
    """talent_changes beside class_meta (#718): the current build scored as class_meta scores it, and each
    change and fight build against the meta at its level (new rows: `changes`, `builds`). None for a class with
    no meta path."""
    cls = classguide.token(who.get("class"))
    if not cls or not classguide.path(cls).get("picks"):
        return None
    tal = who.get("talents") if isinstance(who.get("talents"), dict) else None
    spec = classmeta.spec_name(cls, (tal or {}).get("spec"))
    now = None
    if who.get("level"):
        part = classmeta.talents_part(cls, int(who["level"]), tal, who, spec)
        if part:
            now = {k: part[k] for k in ("target", "spec", "role", "score", "known", "have", "of", "free",
                                        "off_build") if k in part}
            if part.get("comparison"):
                now["different"] = part["comparison"]["different"]
            nxt = [g.get("detail") for g in part.get("gaps") or [] if g.get("detail")]
            if nxt:
                now["next"] = nxt[0]
    whole = classguide.path_talents(cls, classguide.MAX_LEVEL)
    tabs = wowsims.tabs(cls) or classmeta.trees(cls)
    rows = []
    for c in changes:
        v = _meta_trees(cls, c.get("after") or [], spec) if c.get("after") else None
        want = (classmeta.target(cls, spec, v["level"])["want"] or {}) if v else whole
        off = [g["name"] for g in c.get("gained") or [] if g.get("name") and g["name"] not in want]
        rows.append({**c, "vs_meta": {**(v or {"against": "the whole levelling path"}), "gained_off_meta": off}}
                    if v or c.get("gained") else c)
    fights = []
    for b in builds:
        trees = b.get("trees") or [{"tree": t, "points": int(p)} for t, p in
                                   zip(tabs, str(b.get("build") or "").split("/"), strict=False) if p.isdigit()]
        v = _meta_trees(cls, trees, b.get("spec") or spec)
        fights.append({**b, "vs_meta": v} if v else b)
    return {"now": now, "path": classguide.path(cls).get("spec"), "changes": rows, "builds": fights}


CLASS_TOOLS = (
    C.Tool("class_guide", "Class guide",
           "How to level the character's class at its level on Forever: spec, talent picks (reference: guide "
           "consensus), trainer spells to buy now and next, priced, and where, stats, solo "
           "play, dungeon role, class quests, mistakes, the respec moment. Each statement sourced (date, "
           "confidence, scope); contradictions listed. `class` and `level` ask about another; `to_level`: the "
           "talent path from the level to it instead, one pick a point (talent_path). `alt`: a class not made yet, "
           "levelled next to the main (`char`): race and racials, spec and talent order, what makes it fast or "
           "slow, what the main sends and the gold to set aside at the account's house, professions, route by "
           "bracket and hours to 60: a summary that names its sections; `section` gives one in full, paged by "
           "`offset`. `alt.twink`: an alt the main gears out, with its gear and enchants per bracket.",
           C.schema({"char": CHAR, "alt": prealt.SCHEMA,
                     "class": {"type": "string", "description": "A class to ask about instead of the character's, "
                                                                "e.g. mage."},
                     "level": {"type": "integer", "minimum": 1, "maximum": 60,
                               "description": "The level to ask about. Default: the character's."},
                     "to_level": {"type": "integer", "minimum": 1, "maximum": 60,
                                  "description": "A target level: the talent path from the level to it in one "
                                                 "answer, e.g. 60."},
                     "section": {"type": "string", "enum": list(prealt.SECTIONS),
                                 "description": "With `alt`: one part of the pre-alt plan in full (gear: every "
                                                "bracket's quest, dungeon and house rows; professions: every "
                                                "route step and material; send, race, bags...). Without it, "
                                                "the summary, which names the sections."},
                     "offset": {"type": "integer", "minimum": 0,
                                "description": "With `section`: the row to start from (next_offset)."}}),
           t_class_guide),
    C.Tool("class_meta", "State of the meta",
           "How close am I to the meta? The Forever meta for the character's class and spec (specs, build, "
           "stats, gear, enchants, consumables, professions, recent changes; sourced and dated) and a 0-100 "
           "score with its parts and the top gaps, each with where to fix it. `class` asks about another "
           "class, without the score.",
           C.schema({"char": CHAR,
                     "class": {"type": "string", "description": "A class to ask about instead of the character's."},
                     "spec": {"type": "string", "description": "A spec (talent tree) to ask about, e.g. Fury. "
                                                               "Default: the character's, else the levelling one."},
                     "level": {"type": "integer", "minimum": 1, "maximum": 60,
                               "description": "Another class's level to ask about."}}),
           t_class_meta),
    C.Tool("talent_changes", "Talent changes",
           "How the character's talents changed, from every source: ForeverDB's captures, the Recorder's "
           "learned talent spells (to the second), Altoholic, WoWSims Exporter, Battle.net's last 3 weeks. Each "
           "change: source, how exact, window, points per tree, talents gained or dropped. Each source: current, "
           "outpaced, behind, no_events or unavailable. fight_builds: the build at each fight, "
           "never kept.",
           C.schema({"char": CHAR}), t_talent_changes),
    C.Tool("news", "This week on Forever",
           "New on Forever: this week's news digest (patches, hotfixes, class changes, openings, phases, "
           "known issues), or everything since a day, what concerns the character first; what is coming, with "
           "its announced day or 'announced, no date'; and what players say (community: opinions). "
           "Sourced, dated. `class`, `level`, `role` filter instead; `category` keeps one.",
           C.schema({"char": CHAR,
                     "since": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$",
                               "description": "Everything said since this day (YYYY-MM-DD) instead of one week."},
                     "week": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$",
                              "description": "An earlier week's digest, by its day (from `weeks`)."},
                     "class": {"type": "string", "description": "Only what concerns this class (and everyone)."},
                     "level": {"type": "integer", "minimum": 1, "maximum": 60,
                               "description": "Only what concerns this level (and everyone)."},
                     "role": {"type": "string", "enum": ["tank", "healer", "dps"],
                              "description": "Only what concerns this role (and everyone)."},
                     "category": {"type": "string",
                                  "enum": ["opening", "phase", "event", "patch", "hotfix", "class", "meta",
                                           "known-issue", "pvp", "economy", "announcement", "community"],
                                  "description": "Only this category. community: what players are saying "
                                                 "(forums, r/wowforever), opinions, never facts."}}),
           t_news),
)
