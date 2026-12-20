"""What a character's pages can't show yet, and the one thing that fixes it.

One list drives it: steps.json's `data` (each kind of data, the addons that
give it, the signals that show it arrived, the page sections it fills, the
fix) next to its `addons` (names, links, AddOns folders). /start, /help/,
the installers' preflight (the shipper's copy of the list) and this module
read the same file, so a page never hardcodes "add Altoholic".

A kind is missing for a character when none of its signals arrived for it
(for the account, for `scope: account` kinds such as prices). The fix comes
from the shipper's own setup report (feed `wow-setup`: which addons are
installed, which ones each character doesn't load, whether the Recorder's
switch is on), never from the missing data alone:
- none of the kind's addons installed: "Add X";
- installed, but unticked for this character: say so, and where to tick it;
- installed and ticked: the data just hasn't come yet, the kind's `wait`
  (play to your next level, log out or /reload once);
- no report (a shipper older than the report): both, the wait first, then
  what to check; a gap on its own can't tell "not installed" from "not yet".
A character with nothing at all gets one line (NOTHING), never a list of
addons; so does an account without a character.

The two queries are the part after the stream filter; `q` runs one and returns
its rows (the views' vl, the MCP store's logs).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from wowstats import names
from wowstats.stores import opt_num, parse_t

_HERE = Path(__file__).resolve().parent
Query = Callable[[str], list[dict]]
SETUP_FEED = "wow-setup"

# Every signal in one query (a page load's budget, tests/test_bounded_reads):
# feeds by character, plus the two that are a field of a feed (quests by
# source, Altoholic's /played); rows without a char are the account's.
# The newest record of each (`last`) dates every source for wowstats.coverage.
# `obs_*`: ForeverDB's outbox (coverage.foreverdb), one row per outbox
# and count (obs_box, obs_since: a lost state file starts a new count): its
# running totals of batches numbered and read. They only grow within a
# count, so the largest is the newest run's, whatever the parts of a run or
# a line stored twice (a sum counted each part: #396's review); counts add.
# `ilvl`: a gear sheet with items carries their average item level; one
# with the professions only (Polestar's, no Syndicator) doesn't: the `gear`
# kind's signal is a sheet with items (GEAR_ITEMS), never the feed alone.
# `house_from`: whose scan a price is (Forever Profiteer's tick; Auctionator,
# ForeverDB and Profiteer all write wow-prices).
ARRIVED_Q = ("feed:* | stats by (char, feed, source, kind, house_from, obs_box, obs_since) count() as n, "
             "max(_time) as last, max(item_level) as ilvl, max(obs_numbered) as obs_numbered, "
             "max(obs_read) as obs_read")
GEAR_ITEMS = "wow-gear:items"
# ForeverDB's own records (shipper extract_foreverdb_own, the quest-kill
# pace): never the feed alone, which also carries the PvP rank that
# Syndicator or Altoholic saved (`source` says whose).
FOREVERDB_OWN = "foreverdb:own"
FOREVERDB_KINDS = ("obs", "quest_pos", "kill_speed", "quest_kill_pace")
# Its armory's talents and worn gear (shipper extract_foreverdb_armory): a
# player can have them without any kill or drop record, so they date their
# own coverage entry (coverage.foreverdb_armory), never FOREVERDB_OWN.
FOREVERDB_ARMORY = "foreverdb:armory"


def signals_of(r: dict) -> list[str]:
    """The signals one ARRIVED_Q row carries: its feed, and what a field of
    it says (a gear sheet with items, quests by source, Altoholic's
    /played, ForeverDB's own records). The one reading of what arrived,
    for the Missing lines, coverage and the start page's ticks."""
    feed, kind = r.get("feed"), r.get("kind")
    if not feed or feed == SETUP_FEED:
        return []
    out = [feed]
    # Altoholic's gear event is its worn items alone, with no item level when
    # Polestar's item tables lack them: items all the same.
    if ((feed == "wow-gear" and (opt_num(r.get("ilvl")) or r.get("source") == "altoholic"))
            or (feed == "wow-foreverdb" and kind == "gear")):
        out.append(GEAR_ITEMS)  # worn items from Syndicator, Altoholic or ForeverDB (wowstats.gear.sheets.worn_rows)
    if feed == "wow-quests" and r.get("source"):
        out.append(f"quests:{r['source']}")
    elif feed == "wow-character" and kind == "played":
        out.append("played")
    elif feed == "wow-foreverdb" and (kind in FOREVERDB_KINDS or (kind == "pvp" and r.get("source") == "foreverdb")):
        out.append(FOREVERDB_OWN)
    elif feed == "wow-foreverdb" and kind in ("talents", "gear") and r.get("source") == "foreverdb":
        out.append(FOREVERDB_ARMORY)
    elif feed == "wow-foreverdb" and kind in ("talents_format", "gear_format") and r.get("source") in ("unread", "ok"):
        out.append(f"foreverdb:{kind}:{r['source']}")  # coverage.foreverdb_unread
    elif feed == "wow-prices" and r.get("house_from"):
        out.append(f"prices:{r['house_from']}")  # whose scan: Forever Profiteer's own tick on the start page
    return out
SETUP_Q = (f'feed:="{SETUP_FEED}" | fields _time, addons, recorder_on, polestar_lite, saved_chars, off, combatlog, '
           'shipper | sort by (_time desc) | limit 1')


def steps() -> dict:
    """The manual (start-steps.json): the packaged copy, else the repo's (a checkout)."""
    for p in (_HERE / "data" / "start-steps.json", _HERE.parent / "docs" / "videos" / "steps.json"):
        if p.is_file():
            return json.loads(p.read_text(encoding="utf-8"))
    raise FileNotFoundError("start-steps.json")


def kinds() -> list[dict]:
    return list(steps().get("data") or [])


def addons() -> dict[str, dict]:
    return {a["id"]: a for a in steps().get("addons") or []}


def norm(c: str) -> str:
    """'Testpriest Fixture' and 'Testpriest-Fixture' are one character (views.norm_char)."""
    return str(c or "").strip().replace(" ", "-")


def arrived(q: Query, last: dict | None = None, obs: dict | None = None) -> tuple[dict[str, set[str]], set[str]]:
    """(signals per character, signals for the whole account). A character's
    signals count for the account too: prices come with the character who
    scanned, and an account-wide kind is there once anyone has it. `last`,
    when given, gets {char or "": {signal: newest record's time}}; `obs`
    ForeverDB's outboxes {"boxes": [{numbered, read}]}, each outbox's totals
    (a run from a shipper before the count carries none and adds no box)."""
    per: dict[str, set[str]] = {}
    acct: set[str] = set()

    def add(char, sig: str, t) -> None:
        if char:
            per.setdefault(norm(char), set()).add(sig)
        acct.add(sig)
        if last is not None and t:
            for who in ((norm(char), "") if char else ("",)):
                mine = last.setdefault(who, {})
                if mine.get(sig) is None or parse_t(t) > parse_t(mine[sig]):
                    mine[sig] = str(t)

    rows = q(ARRIVED_Q)
    # Rows an older shipper filed under the first name alone are the one
    # character of that first name (names.first_name_aliases, #393), never a
    # character of their own without a realm.
    alias = names.first_name_aliases(r.get("char") for r in rows)
    for r in rows:
        char = r.get("char")
        for sig in signals_of(r):
            add(alias.get(norm(char), char) if char else char, sig, r.get("last"))
        if obs is not None and r.get("feed") == "wow-foreverdb" and r.get("kind") == "obs":
            numbered, read = opt_num(r.get("obs_numbered")), opt_num(r.get("obs_read"))
            if None not in (numbered, read):
                obs.setdefault("boxes", []).append({"numbered": numbered, "read": read})
    return per, acct


def _json(v) -> object:
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v or "{}")
    except (TypeError, ValueError):
        return {}


def setup(q: Query) -> dict | None:
    """The shipper's newest setup report: {at, addons: {id: version},
    recorder_on, polestar_lite (Polestar v0.5.0's Lite Mode; None from an
    older shipper or before Polestar saved its settings), saved_chars,
    off: {char: [addon ids it doesn't load]}, shipper: its version}. `off` is None from a shipper that doesn't say
    (older than 0.5), `shipper` from one that can't update itself.
    `combatlog`: the combat log on that PC (the shipper's combatlog_report:
    folder, files, newest, version, advanced, readable; a fact not seen is
    None), None from a shipper that doesn't say."""
    rows = sorted(q(SETUP_Q), key=lambda r: str(r.get("_time") or ""), reverse=True)
    if not rows:
        return None
    r = rows[0]
    got = _json(r.get("addons"))
    raw_off = _json(r.get("off")) if r.get("off") not in (None, "") else None
    off = ({norm(c): sorted(str(i) for i in ids) for c, ids in raw_off.items() if isinstance(ids, list)}
           if isinstance(raw_off, dict) else None)
    on = r.get("recorder_on")
    saved = opt_num(r.get("saved_chars"))
    cl = _json(r.get("combatlog")) if r.get("combatlog") not in (None, "") else None
    return {"at": r.get("_time"), "addons": {str(k): str(v) for k, v in got.items()} if isinstance(got, dict) else {},
            "recorder_on": {"true": True, "false": False}.get(str(on).lower()),
            "polestar_lite": {"true": True, "false": False}.get(str(r.get("polestar_lite")).lower()),
            "saved_chars": saved,
            "off": off, "combatlog": cl if isinstance(cl, dict) else None,
            "shipper": str(r.get("shipper") or "") or None}


def _names(ids: list[str], known: dict[str, dict], last: str = "or") -> str:
    names = [known.get(i, {}).get("name", i) for i in ids]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" {last} " + names[-1]


def _links(ids: list[str], known: dict[str, dict]) -> list[dict]:
    return [known[i] for i in ids if i in known]


WAIT = "Log in with this character, then log out or type /reload once."


def evident(signals: set[str]) -> set[str]:
    """The addons whose own data arrived: one of the addon's own `feeds`
    (steps.json, the start page's ticks) is there. It is installed whatever
    the setup report says (an older report, a renamed folder): no line tells
    the player to add it. Never a kind's signals: a kind has several
    sources (Altoholic's quest list or Questie's, read but not suggested),
    and one source's data says nothing of another's install."""
    return {a["id"] for a in addons().values() if any(f in signals for f in a.get("feeds") or ())}


def line_for(kind: dict, rep: dict | None, known: dict[str, dict] | None = None,
             char: str | None = None, signals: set[str] | None = None) -> tuple[str, list[dict]]:
    """The fix for one missing kind on `char`, and the addons it names (for
    links). See the module's docstring for the four cases; an addon whose
    other data arrived (evident) is installed, so only the wait is left."""
    known = known or addons()
    ids = kind["addons"]
    wait = kind.get("wait") or WAIT
    if evident(signals or set()) & set(ids):
        return wait, []
    if rep is None:
        return (f"{wait} Still nothing after that? Check that {_names(ids, known)} is installed "
                "and ticked in AddOns at character select."), _links(ids, known)
    have = [i for i in ids if i in rep["addons"]]
    if not have:
        return f"Add {_names(ids, known)}.", _links(ids, known)
    # None too: the switch was never saved ("unknown"; a shipper before 0.7.0
    # left the field out), so the Recorder never ran with it on.
    if "recorder" in have and rep.get("recorder_on") is not True:
        return kind["fix"], []
    # Which characters skip an addon only means something for a character's
    # own kinds; an account-wide one (prices) comes from whoever has it on.
    off = set(((rep.get("off") or {}).get(norm(char)) or ()) if char and kind.get("scope") != "account" else ())
    if all(i in off for i in have):
        verb = "is" if len(have) == 1 else "are"
        return (f"{_names(have, known, 'and')} {verb} installed but not ticked for this character: "
                f"tick {'it' if len(have) == 1 else 'one'} in AddOns at character select, then log in."), []
    return wait, []


def missing(signals: set[str], acct: set[str], rep: dict | None, char: str | None = None) -> list[dict]:
    """The kinds a character lacks, in the list's order: {id, ids, what,
    fix, line, sections, partial, addons: [{id, name, url}]}; `ids` lists
    the kinds one line covers (the first is `id`). partial: the
    sections still show the rest (quests done before installing); otherwise
    they are empty without it, and the line replaces their own empty note."""
    known = addons()
    out = []
    for k in kinds():
        have = acct if k.get("scope") == "account" else signals
        if any(s in have for s in k["signals"]):
            continue
        fix, named = line_for(k, rep, known, char, signals)
        prev = out[-1] if out else None
        if prev and prev["fix"] == fix and prev["from"] == k["addons"]:
            # Two kinds from one addon with one fix (gear and bags, both
            # Syndicator's) are one line: the player has one thing to do.
            prev["ids"].append(k["id"])
            prev["what"] = f"{prev['what']} and {k['what']}"
            prev["line"] = f"Missing: {prev['what']}. {fix}"
            prev["sections"] += [s for s in k["sections"] if s not in prev["sections"]]
            prev["partial"] = prev["partial"] and bool(k.get("partial"))
            continue
        out.append({"id": k["id"], "ids": [k["id"]], "from": k["addons"], "what": k["what"], "fix": fix,
                    "line": f"Missing: {k['what']}. {fix}",
                    "sections": list(k["sections"]), "partial": bool(k.get("partial")),
                    "addons": [{"id": a["id"], "name": a["name"], "url": a.get("url")} for a in named]})
    for e in out:
        del e["from"]
    return out


NOTHING = {"id": "nothing", "what": "everything", "fix": "Play a bit, then log out.",
           "line": "Nothing arrived yet. Play a bit, then log out.", "sections": [], "addons": []}


def snapshot(q: Query) -> dict:
    """What arrived and the setup report, once for every character (the
    callers cache it: three stats queries and one row)."""
    last: dict = {}
    obs: dict = {}
    per, acct = arrived(q, last, obs)
    return {"per": {c: sorted(s) for c, s in per.items()}, "acct": sorted(acct), "setup": setup(q), "last": last,
            "foreverdb_obs": obs}


def for_char(snap: dict, char: str) -> list[dict]:
    """What `char`'s pages can't show. Nothing at all arrived for it: one
    line, play a bit (its sections would all say the same)."""
    sig = set(snap["per"].get(norm(char)) or ())
    if not sig:
        return [dict(NOTHING)]
    return missing(sig, set(snap["acct"]), snap["setup"], char)


def _who(chars: list[str]) -> str:
    return chars[0] if len(chars) == 1 else ", ".join(chars[:-1]) + " and " + chars[-1]


def for_account(snap: dict) -> dict:
    """/api/me/status' part: the setup report and the gaps, once per kind
    and fix, each with the characters it concerns (`chars`; `who` and the
    `line`, "Missing for Alt-Realm: ...", name them unless the kind is the
    account's): on the account page a line that doesn't say whose it is
    reads as the main character's."""
    out: dict[tuple[str, str], dict] = {}
    for char, sig in sorted(snap["per"].items()):
        for m in missing(set(sig), set(snap["acct"]), snap["setup"], char):
            e = out.setdefault((m["id"], m["fix"]), {**{k: m[k] for k in ("id", "what", "fix", "addons")}, "chars": []})
            e["chars"].append(char)
    scope = {k["id"]: k.get("scope") for k in kinds()}
    for e in out.values():
        # An account-wide kind (prices) is no one character's.
        e["who"] = "" if scope.get(e["id"]) == "account" else _who(e["chars"])
        e["line"] = f"Missing{' for ' + e['who'] if e['who'] else ''}: {e['what']}. {e['fix']}"
    gaps = list(out.values())
    if not snap["per"]:
        gaps = [{**{k: v for k, v in NOTHING.items() if k != "sections"}, "chars": []}]
    return {"setup": snap["setup"], "missing": gaps}
