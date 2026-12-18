"""The event store (wow_forever_coach.eventstore): one way in and out for the events,
VictoriaLogs or the SQLite files. The queries themselves are checked on both
stores by tests/test_logsql.py, the degraded suite and the slices; here, what
is the store's own: how a line is kept, tenants, deletion, the settings, and
that nothing else talks to VictoriaLogs."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from wow_forever_coach import admin, eventstore, ingest, stores, ui
from wow_forever_coach.stores import HISTORY_START

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 11, 20, tzinfo=UTC)


def _store(tmp_path, tenant=0):
    where = f"sqlite:{tmp_path / 'events'}"
    return eventstore.get(where), stores.Store(where, account_id=tenant)


def _all(es, tenant=0) -> list[dict]:
    return es.query(tenant, "*", HISTORY_START, datetime.now(UTC), 10_000)


def test_nothing_but_the_event_store_speaks_to_victorialogs():
    """VictoriaLogs' API (its routes, the tenant headers) appears in
    wow_forever_coach/eventstore.py only: a call anywhere else would bypass the
    SQLite store, which then misses it silently."""
    api = re.compile(r"/select/logsql|/insert/jsonline|/delete/run_task|/internal/force_flush|[^f] tenant_headers\(")
    stray = []
    for p in sorted((ROOT / "wow_forever_coach").rglob("*.py")):
        if p.name == "eventstore.py":
            continue
        for i, line in enumerate(p.read_text().splitlines(), 1):
            if api.search(line) and not line.lstrip().startswith("#"):
                stray.append(f"{p.relative_to(ROOT)}:{i}: {line.strip()}")
    assert not stray, "\n".join(stray)


def test_a_line_is_kept_as_victorialogs_keeps_it(tmp_path):
    es, _ = _store(tmp_path)
    lines, bad = ingest.parse(json.dumps({
        "_time": "2026-11-17T15:14:03.120+01:00", "feed": "wow-level", "char": "Testchar-Demo", "level": 12,
        "xp": 1.50, "on": True, "off": False, "none": None, "empty": "", "list": [1, "a"], "obj": {"b": 2}}).encode(),
        now=NOW)
    assert not bad and es.append(0, lines) == 1
    assert _all(es) == [{"_time": "2026-11-17T14:14:03.12Z", "feed": "wow-level", "char": "Testchar-Demo",
                         "level": "12", "xp": "1.5", "on": "true", "off": "false", "list": '[1,"a"]',
                         "obj": '{"b":2}', "component": "wow", "_msg": "wow-level Testchar-Demo"}]


def test_two_copies_of_a_record_on_one_time_stand_by_what_they_hold():
    """A fresh install sends its history again over the rows of the install
    before it: same id, same time, no rev. Which copy stands is decided by
    the two copies, in either order: the one that fills more fields, then
    the greater canonical row. It went to whichever was read last."""
    bare = {"_time": "2026-11-17T15:00:00Z", "feed": "wow-recorder", "char": "A-B", "kind": "kill",
            "source_id": "rec:1:7:42", "npc_id": "299", "zone": "Fixture Vale"}
    named = {**bare, "npc_name": "Young Wolf"}
    other = {**bare, "zone": "Fixture Woods"}  # as many fields, another value
    for a, b, wins in ((bare, named, named), (bare, {**bare, "npc_name": ""}, bare), (bare, other, other),
                       (named, other, named), ({**named, "rev": "1"}, {**bare, "rev": "2"}, {**bare, "rev": "2"})):
        assert stores.dedupe([a, b]) == stores.dedupe([b, a]) == [wins]
    assert stores.dedupe([other, named, bare]) == stores.dedupe([bare, other, named]) == [named]


def test_the_same_line_twice_is_stored_once_a_changed_record_is_kept(tmp_path):
    """A resent file adds nothing; a record sent again with a change (the
    current level's split, a higher rev) or a snapshot seen again later is
    a new line, as VictoriaLogs keeps it: stores.dedupe picks, not the store."""
    es, st = _store(tmp_path)
    split = {"_time": "2026-11-17T15:00:00Z", "feed": "wow-level", "char": "A-B", "source_id": "split:a:12",
             "level": 12, "rev": 1, "partial": True}
    assert es.append(0, [split]) == 1
    assert es.append(0, [split]) == 0
    assert es.append(0, [{**split, "rev": 2, "partial": False}]) == 1
    bags = {"_time": "2026-11-17T16:00:00Z", "feed": "wow-bags", "char": "A-B", "source_id": "bags:a:d1"}
    assert es.append(0, [bags, {**bags, "_time": "2026-11-18T16:00:00Z"}]) == 2
    got = st.vl_direct('feed:=wow-level char:="A-B" | fields source_id, rev')
    assert sorted(r["rev"] for r in got) == ["1", "2"]
    assert [r["rev"] for r in stores.dedupe(_all(es)) if r.get("rev")] == ["2"]


def test_each_tenant_reads_its_own_file_and_a_delete_removes_it(tmp_path):
    es, _ = _store(tmp_path)
    es.append(3, [{"_time": "2026-11-17T15:00:00Z", "feed": "wow-level", "char": "A-B"}])
    assert _all(es, 0) == [] and len(_all(es, 3)) == 1
    assert sorted(p.name for p in (tmp_path / "events").iterdir())[0] == "events-3.sqlite"
    out = es.delete(3)
    assert "events-3.sqlite" in out["deleted_files"] and _all(es, 3) == []
    assert not any(p.name.startswith("events-3.") for p in (tmp_path / "events").iterdir())
    # Written again later: a fresh file, nothing of the old one.
    es.append(3, [{"_time": "2026-11-18T15:00:00Z", "feed": "wow-level", "char": "C-D"}])
    assert [r["char"] for r in _all(es, 3)] == ["C-D"]


def test_the_query_range_and_limit_are_kept(tmp_path):
    es, _ = _store(tmp_path)
    es.append(0, [{"_time": f"2026-11-17T15:00:0{i}Z", "feed": "wow-x", "char": "A-B", "n": i} for i in range(6)])
    got = es.query(0, "feed:wow-* | fields n", datetime(2026, 11, 17, 15, 0, 1, tzinfo=UTC),
                   datetime(2026, 11, 17, 15, 0, 4, tzinfo=UTC), 2)
    assert [r["n"] for r in got] == ["1", "2"]
    assert es.query(0, "_time:>2026-11-17T15:00:04Z | fields n", HISTORY_START, NOW, 10) == [{"n": "5"}]


@pytest.mark.parametrize("where", [
    "demo:=true", "-demo:=true", "kind:in(zone, xp)", "-kind:in(zone, xp)", "zone:*", "-zone:*", "char:*",
    "-char:*", "char:in(A-B) -feed:wow-prices -feed:=wow-y", "-feed:=wow-x kind:=xp", 'item_key:in("7", "8")',
    "kind:=xp level:=3"])
def test_filters_on_fields_are_answered_in_sqlite_exactly_as_in_python(tmp_path, where):
    """sam-dumont/wow-mcp#752: the top-level field terms are kept or refused in SQLite, unparsed;
    the rows that remain are the ones the whole filter keeps, nothing missed
    (a missing field reads "", numbers and booleans are stored as text)."""
    from wow_forever_coach import logsql

    es, _ = _store(tmp_path)
    lines = [{"_time": f"2026-11-17T15:{i // 60:02d}:{i % 60:02d}Z", "feed": ("wow-x", "wow-y", "wow-prices")[i % 3],
              **({"char": "A-B"} if i % 4 else {}), **({"kind": ("zone", "xp", "loot")[i % 5 % 3]} if i % 7 else {}),
              **({"zone": "Elwynn"} if i % 2 else {}), **({"demo": True} if i % 11 == 0 else {}),
              **({"item_key": i % 10} if i % 3 == 2 else {}), "level": i % 6} for i in range(240)]
    es.append(0, lines)
    rows = _all(es)
    want = logsql.parse(where).run(rows)
    assert es.query(0, where, HISTORY_START, datetime.now(UTC), 10_000) == want and want


@pytest.mark.unanswerable_ok
def test_outside_the_subset_the_query_box_says_so(tmp_path):
    """The full view's LogsQL box: the asker's query, so a 400 with why,
    never the store's 502."""
    where = f"sqlite:{tmp_path / 'events'}"
    app = ui.App({"BIND": "127.0.0.1", "VIEW": "full", "AUTH": "none", "EVENTS_STORE": where, "MODEL3D": "off",
                  "HOME": str(tmp_path), "ANALYSIS_STATE_DIR": str(tmp_path / "a")})
    with pytest.raises(ValueError, match="outside what the SQLite store answers"):
        app.views.logsql("* | top 3 by (zone)")
    assert app.views.logsql("* | stats count() as n") == [{"n": "0"}]


def test_settings(tmp_path):
    assert eventstore.events_location({}) == "http://victorialogs:9428"
    assert eventstore.events_location({"VL_URL": "http://vl:9428/"}) == "http://vl:9428"
    assert eventstore.events_location({"EVENTS_STORE": "vl", "VL_URL": "http://vl:9428"}) == "http://vl:9428"
    assert eventstore.events_location({"EVENTS_STORE": "sqlite:/data/events/", "VL_URL": "http://x"}) \
        == "sqlite:/data/events"
    for bad in ("sqlite:", "sqlite", "postgres://x"):
        with pytest.raises(ValueError, match="EVENTS_STORE"):
            eventstore.events_location({"EVENTS_STORE": bad})
    base = {"BIND": "127.0.0.1", "VIEW": "full", "AUTH": "none", "HOME": str(tmp_path), "MODEL3D": "off"}
    with pytest.raises(ui.ConfigError, match="EVENTS_STORE"):
        ui.App({**base, "EVENTS_STORE": "mysql"})
    with pytest.raises(ui.ConfigError, match="VL_ARCHIVE_URL"):
        ui.App({**base, "EVENTS_STORE": f"sqlite:{tmp_path}", "VL_ARCHIVE_URL": "http://vl-archive:9428"})


def test_the_admin_page_checks_the_store_in_use(tmp_path):
    where = f"sqlite:{tmp_path / 'events'}"
    got = admin.checks({"EVENTS_STORE": where, "FRIENDS_VL_URL": "http://unused.invalid:9428"}, None)
    assert [c["name"] for c in got] == ["Store (SQLite files)"] and got[0]["ok"]
    assert eventstore.describe(where) == f"SQLite files in {tmp_path / 'events'}"
    assert eventstore.describe("http://u:p@vl:9428") == "VictoriaLogs at vl:9428"


def test_a_stats_answer_is_kept_and_an_upload_only_folds_in_its_rows(tmp_path, monkeypatch):
    """sam-dumont/wow-mcp#752: a stats read is kept with its rows' groups; the same read again
    parses nothing, an upload's rows (older ones too) are the only ones
    parsed after it, and every answer is the one a whole pass gives."""
    from wow_forever_coach import logsql

    es, _ = _store(tmp_path)

    def line(i, minute):
        return {"_time": f"2026-11-17T{10 + minute // 60:02d}:{minute % 60:02d}:00Z", "feed": ("wow-x", "wow-prices")[i % 2],
                "char": ("A-B", "C-D")[i % 3 % 2], "item_key": str(i % 5), "price_copper": str(100 + i % 7)}

    es.append(0, [line(i, i) for i in range(100)])
    parsed = []
    real = json.loads
    monkeypatch.setattr(eventstore.json, "loads", lambda s, *a, **k: parsed.append(1) or real(s, *a, **k))
    qs = ["feed:wow-* char:* | stats by (char) count() as events, max(_time) as last_seen",
          'feed:="wow-prices" | stats by (item_key) min(price_copper) as lo, max(_time) as t, count() as n']
    end = datetime(2026, 11, 18, tzinfo=UTC)

    def whole(q, a=HISTORY_START):
        return logsql.parse(q).run([r for r in _all(es) if a <= stores.parse_t(r["_time"]) <= end])

    for q in qs:
        assert es.query(0, q, HISTORY_START, end, 100) == whole(q)
    parsed.clear()
    for q in qs:
        assert es.query(0, q, HISTORY_START, end, 100) == whole(q)
    assert len(parsed) == 200  # whole() only: the store parsed none
    es.append(0, [line(i, i - 95) for i in range(100, 110)])  # an upload, some older than the newest
    parsed.clear()
    for q in qs:
        assert es.query(0, q, HISTORY_START, end, 100) == whole(q)
    assert len(parsed) <= 2 * 10 + 2 * 110  # the store parsed the 10 new rows per query, whole() the rest
    later = datetime(2026, 11, 17, 10, 30, tzinfo=UTC)  # another window: worked out again, rightly
    assert es.query(0, qs[1], later, end, 100) == whole(qs[1], later)
    # The two windows are kept apart (the price list's 90 and 30 days): asking
    # each again parses nothing, though the other was asked in between.
    parsed.clear()
    for a in (HISTORY_START, later, HISTORY_START, later):
        assert es.query(0, qs[1], a, end, 100) == whole(qs[1], a)
    assert len(parsed) == 4 * 110


def test_a_read_of_one_feed_is_stale_only_after_a_write_of_that_feed(tmp_path):
    """sam-dumont/wow-mcp#752: the house's prices read past the event cache once made every
    answer reading them stale on any upload; a read is scoped by its own
    filter (stores.read_scope)."""
    from wow_forever_coach import answerdeps

    es, st = _store(tmp_path)
    es.append(0, [{"_time": "2026-11-17T15:00:00Z", "feed": "wow-prices", "char": "A-B", "item_key": "7"}])
    q = 'feed:="wow-prices" | stats by (item_key) count() as n'
    with answerdeps.capturing() as got:
        st.vl_raw(st.vl_url, q, HISTORY_START, NOW, 10)
    assert list(got) == [answerdeps.events_token(st.vl_url, 0, "*", "wow-prices")]

    def stale():
        return any(eventstore.touched_after(*answerdeps.parse_events(t), int(d)) for t, d in got.items())

    ingest_ = [{"_time": "2026-11-17T16:00:00Z", "feed": "wow-recorder", "char": "A-B", "kind": "xp"}]
    es.append(0, ingest_)
    assert not stale()  # a session's rows: the prices answer holds
    es.append(0, [{"_time": "2026-11-17T17:00:00Z", "feed": "wow-prices", "char": "C-D", "item_key": "8"}])
    assert stale()


def test_kept_stats_answers_are_read_back_after_a_restart(tmp_path, monkeypatch):
    """sam-dumont/wow-mcp#752: after a restart the account's first answers folded the whole
    store again. The folds are saved beside the events file and read back:
    the same answers, only an upload's rows parsed; a delete drops them."""
    from wow_forever_coach import logsql

    es, _ = _store(tmp_path)

    def line(i):
        return {"_time": f"2026-11-17T10:{i % 60:02d}:00Z", "feed": "wow-prices", "char": "A-B", "item_key": "7",
                "price_copper": str(100 + i % 7)}

    es.append(0, [line(i) for i in range(120)])  # one group of 120 rows: worth keeping
    q = 'feed:="wow-prices" | stats by (item_key) min(price_copper) as lo, max(_time) as t, count() as n'
    end = datetime(2026, 11, 18, tzinfo=UTC)

    def whole():
        return logsql.parse(q).run([r for r in _all(es) if HISTORY_START <= stores.parse_t(r["_time"]) <= end])

    assert es.query(0, q, HISTORY_START, end, 100) == whole()
    eventstore.save_folds()
    assert es.folds_path(0).exists()
    again = eventstore.SQLiteEvents(str(es.folder))  # a new process' store
    again.append(0, [line(i) for i in range(120, 125)])
    parsed = []
    real = json.loads
    monkeypatch.setattr(eventstore.json, "loads", lambda s, *a, **k: parsed.append(1) or real(s, *a, **k))
    got = again.query(0, q, HISTORY_START, end, 100)
    assert len(parsed) == 5  # the 5 new rows only
    assert got == whole()
    again.delete(0, before=datetime(2026, 11, 17, 10, 3, tzinfo=UTC))
    assert not again.folds_path(0).exists()

def test_header_filters_and_stream_removal_match_logs_ql(tmp_path):
    from wow_forever_coach import logsql

    es, _ = _store(tmp_path)
    es.append(0, [
        {"_time": "2026-01-02T03:04:05.001Z", "char": "A", "feed": "wow-recorder", "_stream": "gone"},
        {"_time": "2026-01-02T03:04:05.002Z", "char": "A", "source_id": "missing-feed"},
        {"_time": "2026-01-02T03:04:05.1Z", "char": "B", "feed": "wow-player"},
    ])
    all_rows = _all(es)
    for query in ("char:in(A,B) -feed:wow-player | rm _stream, _stream_id",
                  "char:in(A,B) -feed:wow-player | stats by (feed) min(_time) as first, max(source_id) as last"):
        want = logsql.parse(query).run(all_rows)
        for limit in (0, 1, 10):
            assert es.query(0, query, HISTORY_START, datetime.now(UTC), limit) == want[:limit]
