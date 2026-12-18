"""The demo character with sources taken away: one row set per missing
source, served by a VictoriaLogs stand-in that answers with wow_forever_coach.logsql,
for the degraded-mode tests (tests/test_degraded.py).

Every scenario is the docs site's demo profile (tools/fixtures/generate.py
build_demo) minus what a player without that source would never send. The
Battle.net store answers nothing in all of them: a friend without a linked
account is the common case, so it is the baseline here.
"""

from __future__ import annotations

import contextlib
import json
import sys
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from wow_forever_coach import eventstore, logsql
from wow_forever_coach.stores import parse_t

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "fixtures"))

import generate  # noqa: E402
import time_machine  # noqa: E402

END = "2026-11-18"
CHAR = generate.DEMO


def _setup(rows: list[dict], *, drop_addons: tuple[str, ...] = (), recorder_on: str | None = None) -> list[dict]:
    out = []
    for r in rows:
        if r["feed"] == "wow-setup":
            r = dict(r)
            addons = {k: v for k, v in json.loads(r["addons"]).items() if k not in drop_addons}
            r["addons"] = json.dumps(addons)
            if recorder_on is not None:
                r["recorder_on"] = recorder_on
        out.append(r)
    return out


def _drop(rows: list[dict], *feeds: str) -> list[dict]:
    return [r for r in rows if r["feed"] not in feeds]


def _old(rows: list[dict]) -> list[dict]:
    """A shipper from before the setup report, the quest and bag feeds and
    the later character fields (bind, resting, sex)."""
    out = []
    for r in _drop(rows, "wow-setup", "wow-quests", "wow-bags", "wow-player"):
        if r["feed"] == "wow-character":
            r = {k: v for k, v in r.items() if k not in ("bind", "resting", "sex")}
        out.append(r)
    return out


# The switch-on day of the "-later" scenarios: splits, sheets and dungeon
# runs from the start, the source's own data from this day on (the friend
# who turned the Recorder on after a week of playing without it).
SWITCH = "2026-11-12T00:00:00Z"


GAP = ("2026-10-23T17:20:00Z", "2026-10-23T18:30:00Z")


def _before(rows: list[dict], t: str = SWITCH) -> list[dict]:
    """The account as it stood just before `t` (the setup report kept: it
    tells what was installed then)."""
    return [r for r in rows if r["feed"] == "wow-setup" or parse_t(r["_time"]) < parse_t(t)]


def _from(rows: list[dict], feeds: tuple[str, ...], t: str = SWITCH) -> list[dict]:
    """`feeds` only from `t` on: the source arrived that day."""
    return [r for r in rows if r["feed"] not in feeds or parse_t(r["_time"]) >= parse_t(t)]


# What a fight event keeps when its damage lines didn't read (shipper
# fight_send): advanced combat logging off, the header says so.
UNREAD = ("damage", "damage_pet", "overkill", "damage_taken", "dps_active", "dps_fight", "target_level",
          "target_level_min", "target_level_max")


# Everything the combat log gives (the game's own log file, which the
# shipper reads: extract_combatlogs): its lines, its fights, the combat
# companion's look, and the players it saw. Optional (off by default).
COMBATLOG_FEEDS = ("wow-combatlog", "wow-fight", "wow-companion")


def from_combatlog(r: dict) -> bool:
    return r["feed"] in COMBATLOG_FEEDS or (r["feed"] == "wow-player" and r.get("source") == "combatlog")


def _no_combatlog(rows: list[dict]) -> list[dict]:
    return [r for r in rows if not from_combatlog(r)]


def _combatlog_later(rows: list[dict], t: str = SWITCH) -> list[dict]:
    return [r for r in rows if not from_combatlog(r) or parse_t(r["_time"]) >= parse_t(t)]


def _unread(rows: list[dict]) -> list[dict]:
    return [r if r["feed"] != "wow-fight" else {**{k: v for k, v in r.items() if k not in UNREAD},
                                                 "unparsed": r["hits"], "layout": "22,ADVANCED_LOG_ENABLED,0"}
            for r in rows]


# The two required addons only, Polestar and its Recorder: the rows they
# and the shipper itself send are kept (REQUIRED_ROWS), every other row goes,
# so a feed added later is an optional source's until it's listed here. No
# bags (Syndicator), auction scans (Auctionator), quest history (Questie,
# Altoholic), Altoholic's character kinds, talents (WoWSims), ForeverDB, or
# combat log; the setup report lists the two alone. The gear sheet stays as
# the shipper sends it without Syndicator (gear_of): Polestar's profession
# ranks and class trainer visit, no items. One definition for every branch
# that uses the scenario.
REQUIRED_ONLY_DROPPED = ("syndicator", "auctionator", "questie", "altoholic", "wowsims")
_ALL = lambda r: True  # noqa: E731
REQUIRED_ROWS: dict[str, Callable[[dict], bool]] = {
    "wow-setup": _ALL,      # the shipper's own report
    "wow-recorder": _ALL,   # the Recorder
    "wow-level": _ALL,      # Polestar's level splits
    "wow-dungeon": _ALL,    # Polestar's dungeon runs
    "wow-gear": _ALL,       # Polestar's sheet: _polestar_sheet keeps its part
    # Polestar's logout snapshots (no source), and the roster's from the WTF
    # folders and Polestar's alts (shipper extract_roster), not Syndicator's.
    "wow-character": lambda r: not r.get("source") or set(str(r["source"]).split(",")) <= {"folder", "polestar"},
    "wow-player": lambda r: r.get("source") == "polestar-probe",
}


def required(r: dict) -> bool:
    keep = REQUIRED_ROWS.get(r["feed"])
    return bool(keep and keep(r))


def _polestar_sheet(r: dict) -> dict | None:
    """A gear sheet as Polestar alone makes it: its professions (skill, name,
    rank; the caps are Altoholic's), its class trainer visit; items unknown
    (None, never []), and nothing from Syndicator, Altoholic, GearQuest or
    ForeverLevelingBiS. None when that leaves nothing (the shipper sends none)."""
    import json

    raw = r.get("professions")
    profs = [{k: p[k] for k in ("skill_id", "name", "rank") if k in p}
             for p in (json.loads(raw) if isinstance(raw, str) else raw or []) if isinstance(p, dict)]
    if not profs:
        return None
    drop = {"items", "item_level", "ammo_item_id", "recipes", "wanted", "spec", "spec_from", "class", "race",
            "faction", "professions"}
    return {**{k: v for k, v in r.items() if k not in drop}, "items": None, "item_level": None, "wanted": [],
            "professions": json.dumps(profs) if isinstance(raw, str) else profs}


def _required_only(rows: list[dict]) -> list[dict]:
    keep = [_polestar_sheet(r) if r["feed"] == "wow-gear" else r for r in rows if required(r)]
    return _setup([r for r in keep if r is not None], drop_addons=REQUIRED_ONLY_DROPPED)


def _foreverdb_events(rows: list[dict]) -> list[dict]:
    """ForeverDB's talents and worn gear as the shipper sends them
    (extract_foreverdb_armory), made from the demo's own saves: each WoWSims
    build as a capture 5 minutes later, each Syndicator sheet's items as an
    armory snapshot a second later."""
    out = []
    for r in rows:
        t = parse_t(r["_time"]).timestamp()
        if r["feed"] == "wow-talents" and r.get("source") == "wowsims" and r.get("talents"):
            at = t + 300
            out.append({"_time": _iso(at), "feed": "wow-foreverdb", "kind": "talents", "char": r["char"],
                        "source": "foreverdb", "talents": r["talents"], "layout": "1a2b3c", "class": r.get("class"),
                        "level": r.get("level"), "addon_version": "0.77.3", "fdb_v": 1,
                        "source_id": f"foreverdb:talents:{r['char']}:{int(at)}"})
        elif r["feed"] == "wow-gear" and r.get("items"):
            items = json.loads(r["items"]) if isinstance(r["items"], str) else r["items"]
            worn = [[int(i["slot"]), int(i["item_id"]), None, None] for i in items if i.get("item_id")]
            if worn:
                out.append({"_time": _iso(t + 1), "feed": "wow-foreverdb", "kind": "gear", "char": r["char"],
                            "source": "foreverdb", "items": worn, "addon_version": "0.77.3", "fdb_v": 1,
                            "source_id": f"foreverdb:gear:{r['char']}:{int(t + 1)}"})
    return out


def _altoholic_events(rows: list[dict]) -> list[dict]:
    """Altoholic's worn items and bags as the shipper sends them
    (extract_altoholic_gear: wow-gear and wow-bags with source altoholic),
    made from the demo's own Syndicator saves two seconds later."""
    out = []
    for r in rows:
        t = parse_t(r["_time"]).timestamp() + 2
        if r["feed"] == "wow-gear" and r.get("items"):
            out.append({"_time": _iso(t), "feed": "wow-gear", "char": r["char"], "source": "altoholic",
                        "items": r["items"], "item_level": r.get("item_level"),
                        "source_id": f"gear:altoholic:{r['char']}:{int(t)}"})
        elif r["feed"] == "wow-bags" and r.get("source") != "altoholic":
            out.append({**{k: v for k, v in r.items() if k not in ("_time", "source_id", "at_basis")},
                        "_time": _iso(t), "source": "altoholic", "source_id": f"bags:altoholic:{r['char']}:{int(t)}"})
    return out


def _no_syndicator(rows: list[dict]) -> list[dict]:
    """Syndicator gone: its bags, and its items, spec and class off the gear
    sheet; Polestar's own sheet (its professions) stays (V391a: dropping the
    whole wow-gear feed took Polestar's part with it)."""
    keep = [_polestar_sheet(r) if r["feed"] == "wow-gear" else r for r in rows if r["feed"] != "wow-bags"]
    return _setup([r for r in keep if r is not None], drop_addons=("syndicator",))


def _syndicator_from(rows: list[dict], t: str = SWITCH) -> list[dict]:
    """Syndicator installed at `t`: before it, Polestar's sheet alone and no bags."""
    cut = parse_t(t)
    keep = [_polestar_sheet(r) if r["feed"] == "wow-gear" and parse_t(r["_time"]) < cut else r
            for r in rows if r["feed"] != "wow-bags" or parse_t(r["_time"]) >= cut]
    return [r for r in keep if r is not None]


SUGGESTED = ("polestar", "recorder", "altoholic", "foreverdb", "auctionator")


def _suggested(rows: list[dict]) -> list[dict]:
    """The suggested set (owner, 2026-11-29): Polestar, its Recorder,
    Altoholic, ForeverDB and Auctionator; Syndicator, Questie and WoWSims
    Exporter not installed."""
    keep = [r for r in _required_only(rows) if r["feed"] != "wow-setup"]
    extra = [r for r in rows if r["feed"] == "wow-prices" or r.get("source") == "foreverdb-helper"]
    setup = []
    for r in rows:
        if r["feed"] == "wow-setup":
            have = json.loads(r["addons"])
            setup.append({**r, "addons": json.dumps({k: have.get(k, "1") for k in SUGGESTED})})
    return setup + keep + extra + _altoholic_events(rows) + _foreverdb_events(rows)


def _without_altoholic(rows: list[dict]) -> list[dict]:
    """Every event Altoholic's DataStore gave the shipper left out."""
    return [r for r in rows if r.get("source") != "altoholic" and r["feed"] != "wow-altoholic"
            and not (r["feed"] == "wow-character" and r.get("kind") == "played")]


def _foreverdb_unread(rows: list[dict], t: str = SWITCH) -> list[dict]:
    """The shipper's notes that ForeverDB's talents and gear could not be
    read (their shape changed), and nothing else of ForeverDB's."""
    char = next(r["char"] for r in rows if r.get("char"))
    return [{"_time": _iso(parse_t(t).timestamp() + i), "feed": "wow-foreverdb", "kind": f"{part}_format",
             "char": char, "source": "unread", "at_basis": "run", "addon_version": "0.78.0", "fdb_v": 1,
             "why": part, "source_id": f"foreverdb:{part}_format:{char}:{i}"}
            for i, part in enumerate(("talents", "gear"))]


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def scenarios(switch: str = SWITCH, gap: tuple[str, str] = GAP) -> dict[str, Callable[[list[dict]], list[dict]]]:
    """Every scenario, its "later" ones switching on at `switch` and the
    Recorder's hour off being `gap`: the demo's own (SCENARIOS), or the short
    history's (SHORT_SCENARIOS)."""
    return {
        "full": lambda rows: rows,
        # The combat log (optional, off by default): never on; on without advanced
        # logging (fights without damage); turned on at `switch` after days without.
        "no-combatlog": _no_combatlog,
        "combatlog-no-advanced": _unread,
        "combatlog-later": lambda rows: _combatlog_later(rows, switch),
        # The Recorder never installed: no events of it, and the report says so.
        "no-recorder": lambda rows: _setup(_drop(rows, "wow-recorder"), drop_addons=("recorder",)),
        # Installed, its switch never turned on (the friend who asked for a plan).
        "recorder-off": lambda rows: _setup(_drop(rows, "wow-recorder"), recorder_on="false"),
        "no-syndicator": _no_syndicator,
        "no-auctionator": lambda rows: _setup(_drop(rows, "wow-prices"), drop_addons=("auctionator",)),
        "no-quests-addon": lambda rows: _setup(_drop(rows, "wow-quests"), drop_addons=("questie", "altoholic")),
        "old-shipper": _old,
        # Polestar alone, Recorder off: splits, the character sheet, dungeon runs.
        "polestar-only": lambda rows: _setup([r for r in rows if r["feed"] in (
            "wow-level", "wow-character", "wow-dungeon", "wow-setup")], recorder_on="false",
            drop_addons=("auctionator", "questie", "altoholic")),
        "only-level-splits": lambda rows: [r for r in rows if r["feed"] == "wow-level"],
        # The Recorder switched on at `switch`, after days without it: before and after.
        "recorder-later-before": lambda rows: _setup(_before(_drop(rows, "wow-recorder"), switch),
                                                     recorder_on="false"),
        "recorder-later": lambda rows: _from(rows, ("wow-recorder",), switch),
        # The Recorder off for an hour in the middle of one evening (/psrec off,
        # then on again): that level's split is longer than the Recorder saw.
        "recorder-gap": lambda rows: [r for r in rows if r["feed"] != "wow-recorder" or not (
            parse_t(gap[0]) <= parse_t(r["_time"]) < parse_t(gap[1]))],
        # Level 44 finished with neither Polestar's split nor the Recorder's ding
        # out of it (the split lost, the Recorder off at the ding): its records
        # are there, the level in play is 46.
        "split-missing": lambda rows: [r for r in rows if not (
            r["feed"] == "wow-level" and str(r.get("level")) == "44"
            or r["feed"] == "wow-recorder" and r.get("kind") == "level" and str(r.get("level")) == "45")],
        # Syndicator installed at `switch`.
        "syndicator-later-before": lambda rows: _setup(_before(_no_syndicator(rows), switch),
                                                       drop_addons=("syndicator",)),
        "syndicator-later": lambda rows: _syndicator_from(rows, switch),
        "required-only": _required_only,
        "no-wowsims": lambda rows: _setup(_drop(rows, "wow-talents"), drop_addons=("wowsims",)),
        # ForeverDB (optional) beside the required addons: its talents and worn
        # gear; and the same with a ForeverDB whose format the shipper can't read.
        "foreverdb": lambda rows: _required_only(rows) + _foreverdb_events(rows),
        "foreverdb-unread": lambda rows: _required_only(rows) + _foreverdb_unread(rows, switch),
        # The suggested set (Altoholic's worn items and bags, no Syndicator), and
        # it with Altoholic alone removed (the gear from ForeverDB, no bags).
        "suggested": _suggested,
        "no-altoholic": lambda rows: _setup(_without_altoholic(_suggested(rows)),
                                            drop_addons=("syndicator", "questie", "wowsims", "altoholic")),
    }


SCENARIOS = scenarios()

# The short history: the demo's last four days (levels 44 to 46: two level
# splits, a dungeon run, gear sheets, bags, auction scans, talents, fights,
# the quest list, the setup report), 6,695 rows of its 47,004. What a test
# of one mechanism reads (a missing source becomes a coverage entry, an
# answer says it is an estimate): every page of it answers in 2 s where the
# demo's take 11. The whole demo is for the tests that walk the whole
# product once (tests/test_degraded.py's two walks, tests/slices).
SHORT_FROM = "2026-11-15"
SHORT_SWITCH = "2026-11-17T00:00:00Z"
SHORT_GAP = ("2026-11-16T17:20:00Z", "2026-11-16T18:30:00Z")
SHORT_SCENARIOS = scenarios(SHORT_SWITCH, SHORT_GAP)

_BASE: list[dict] = []


def base_rows() -> list[dict]:
    if not _BASE:
        _BASE.extend(generate.build_demo(END))
    return [dict(r) for r in _BASE]


def short_rows() -> list[dict]:
    """The short history (SHORT_FROM): the demo from that day on, and the
    setup report (the demo's is on its last day already)."""
    return [r for r in base_rows() if r["_time"][:10] >= SHORT_FROM or r["feed"] == "wow-setup"]


def rows_for(scenario: str, short: bool = False) -> list[dict]:
    """The demo with `scenario`'s sources taken away; `short`: the short
    history with them taken away (SHORT_SCENARIOS: its own switch-on day)."""
    return SHORT_SCENARIOS[scenario](short_rows()) if short else SCENARIOS[scenario](base_rows())


def now() -> datetime:
    """The demo's "now": an hour after its newest event (END's morning).
    Taken from the rows, never the wall clock."""
    return max(parse_t(r["_time"]) for r in base_rows()) + timedelta(hours=1)


@contextlib.contextmanager
def clock() -> Iterator[None]:
    """Every clock the app reads (time.time, datetime.now, date.today) set
    to now() and ticking from there. The demo days are fixed and the app's
    windows (the gold rate's 14 days of sheets, the loot's, the price days)
    count back from the clock: on the wall clock each window slid across the
    demo a little more every hour, and the gold-rate test went red when its
    oldest sheet fell out (2026-11-21 19:16 UTC; it passed at 19:09)."""
    with time_machine.travel(now(), tick=True):
        yield


def ticking() -> Callable[[], datetime]:
    """now(), ticking from the moment this is called: the clock of a server
    process that runs on the demo's time (tools/eval_mcp/server.py), for a
    store that runs in another process."""
    t0 = time.monotonic()
    return lambda: now() + timedelta(seconds=time.monotonic() - t0)


class VL:
    """VictoriaLogs over `rows`, and a VictoriaMetrics that answers each
    query with the first `metrics` entry whose key is in it (else nothing),
    on a port.

    `clock`: the store's "now", which a relative filter (`_time:3d`) counts
    back from. Real VictoriaLogs and the app share the wall clock; here the
    default is this process's clock (D.clock() when a test travels), and a
    server in another process on the demo's time (the MCP check's stdio
    server) needs its store on that time too: on the wall clock the
    auction scans' `_time:3d` read found nothing and the gear advice showed
    no scan, while `prices` (an absolute start) showed them (eval-mcp,
    2026-11-24)."""

    def __init__(self, rows: list[dict], metrics: dict[str, list[dict]] | None = None,
                 clock: Callable[[], datetime] | None = None):
        self.rows = sorted(rows, key=lambda r: parse_t(r.get("_time")))
        self.metrics = metrics or {}
        self.clock = clock
        self.unsupported: list[str] = []
        self._times: tuple = (None, [])
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                if u.path == "/select/logsql/query":
                    try:
                        parsed = logsql.parse(q.get("query", ""))
                    except logsql.Unsupported:
                        fake.unsupported.append(q.get("query", ""))
                        return self._send(400, b"unsupported in the stand-in")
                    lo = parse_t(q["start"]) if q.get("start") else None
                    hi = parse_t(q["end"]) if q.get("end") else None
                    rows = fake.between(lo, hi)
                    out = parsed.run(rows, now=fake.clock() if fake.clock else None)[:int(q.get("limit") or 10 ** 9)]
                    return self._send(200, "".join(json.dumps(r) + "\n" for r in out).encode(),
                                      "application/stream+json")
                if u.path.startswith("/api/v1/"):
                    res = next((v for k, v in fake.metrics.items() if k in q.get("query", "")), [])
                    return self._send(200, json.dumps({"status": "success", "data": {"result": res}}).encode())
                self._send(404, b"")

            def do_POST(self):
                if urllib.parse.urlsplit(self.path).path == "/insert/jsonline":  # what /ingest stores
                    body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                    new = [json.loads(line) for line in body.splitlines() if line.strip()]
                    fake.rows = sorted(fake.rows + new, key=lambda r: parse_t(r.get("_time")))
                    return self._send(200, b"")
                return self.do_GET()

        srv = type("S", (ThreadingHTTPServer,), {"request_queue_size": 64, "daemon_threads": True})
        self.httpd = srv(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        # No earlier stand-in's rows here: another test's server on this port
        # (not every stand-in is this class, nor drops its cache on close)
        # would answer for this one's (close() below does it for this class).
        self._forget()
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def between(self, lo: datetime | None, hi: datetime | None) -> list[dict]:
        """The rows from `lo` to `hi`, in their stored order. Each row's time
        is parsed once per set of rows, not once per query: a page of the
        demo asks 386 queries over 47,004 rows."""
        rows = self.rows
        if lo is None and hi is None:
            return list(rows)
        if self._times[0] is not rows or len(self._times[1]) != len(rows):  # a test replaced the rows, or added some
            self._times = (rows, [parse_t(r["_time"]) for r in rows])
        return [r for r, t in zip(rows, self._times[1], strict=True)
                if (lo is None or lo <= t) and (hi is None or t <= hi)]

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        # The process's event cache for this URL goes with the stand-in: the
        # kernel hands the port out again, and a later test's stand-in there
        # was answered from this one's rows for FRESH_S (test_incomplete's
        # "a second over a page" did not raise, CI shard 1, 30 Nov 2026).
        self._forget()

    def _forget(self) -> None:
        """The process's event cache for this URL, dropped."""
        from wow_forever_coach import eventcache

        with eventcache._SHARED_LOCK:
            for k in [k for k in eventcache._SHARED if self.url in (k[0], k[1])]:
                del eventcache._SHARED[k]


# The event stores every app test runs on (wow_forever_coach.eventstore): this
# stand-in for VictoriaLogs, and the SQLite files, which answer every query
# with wow_forever_coach.logsql and nothing else.
BACKENDS = ("vl", "sqlite")

def store_env(backend: str, rows: list[dict], tmp: Path, metrics: dict | None = None) -> tuple[dict, VL]:
    """({VL_URL, VM_URL, and EVENTS_STORE for sqlite}, the stand-in) with
    `rows` stored in `backend`. The stand-in also answers VM_URL (metrics)
    for both; with sqlite it holds no events."""
    vl = VL(rows if backend == "vl" else [], metrics)
    env = {"VL_URL": vl.url, "VM_URL": vl.url}
    if backend == "sqlite":
        where = "sqlite:" + str(tmp / "events")
        eventstore.get(where).append(0, rows)
        env["EVENTS_STORE"] = where
    return env, vl
