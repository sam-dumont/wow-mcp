"""One build of the page's answers reads the auction scans once and works
out each character's gear inputs once, for every gear variant, and keeps
neither once it ends (wow_forever_coach.views.Views.build_scope; memory profile of
2026-12-05: the scans were read 26 times a build, held 723 MiB at idle as
dicts, and gear_inputs ran again for each of the 50 gear variants).
Made-up characters and prices only."""

from __future__ import annotations

import gc
import json
from datetime import UTC, datetime, timedelta

import pytest

from wow_forever_coach import ahshared, eventstore
from wow_forever_coach.stores import Store
from wow_forever_coach.views import Settings, Views

DAY = (datetime.now(UTC) - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
T = DAY.isoformat().replace("+00:00", "Z")
CHAR = "Ada-Normal"


def scans(n: int = 30) -> list[bytes]:
    evs = [{"_time": T, "feed": "wow-character", "char": CHAR, "realm": "Normal", "faction": "Alliance",
            "source_id": f"character:{CHAR}:1"}]
    evs += [{"_time": T, "feed": "wow-prices", "char": CHAR, "source_id": f"price:{i}:1", "rev": 1,
             "item_id": 1000 + i, "item_key": str(1000 + i), "item_name": f"Item {i}", "price_copper": 100 + i,
             "price_high_copper": 200 + i, "available": 3, "scan_day": DAY.strftime("%Y-%m-%d"),
             "realm": "Normal", "faction": "Alliance"} for i in range(n)]
    return [json.dumps(e).encode() for e in evs]


@pytest.fixture
def views(tmp_path):
    loc = f"sqlite:{tmp_path}"
    eventstore.get(loc).append(0, scans())
    return Views(Store(loc, account_id=0), Settings())


def counting(monkeypatch, module, name):
    calls = []
    orig = getattr(module, name)

    def wrapped(*a, **k):
        calls.append(a)
        return orig(*a, **k)

    monkeypatch.setattr(module, name, wrapped)
    return calls


def test_a_build_reads_the_scans_once_for_every_answer_and_variant(views, monkeypatch):
    reads = counting(monkeypatch, ahshared, "price_rows")
    now = [1000.0]
    monkeypatch.setattr("wow_forever_coach.views.time.monotonic", lambda: now[0])
    with views.build_scope():
        first = views.price_rows()
        for _ in range(50):  # every gear variant and the price list, minutes apart
            now[0] += 120
            assert views.price_rows() is first
            assert views.character_price_rows(CHAR)
    assert len(reads) == 1
    assert len(first) == 30
    # Outside a build the minute rule stays: a read per FRESH_S.
    views.price_rows()
    views.price_rows()
    assert len(reads) == 2
    now[0] += 120
    views.price_rows()
    assert len(reads) == 3


def test_gear_inputs_are_worked_out_once_per_character_and_build(views, monkeypatch, tmp_path):
    worked = []

    def inputs(self, char):
        worked.append(char)
        return {"available": False, "why": "made up", "char": char}

    monkeypatch.setattr(Views, "_gear_inputs", inputs)
    with views.build_scope():
        got = [views.gear_inputs(CHAR) for _ in range(50)]
        views.gear_inputs("Bram-Normal")
    assert worked == [CHAR, "Bram-Normal"]
    assert all(g is got[0] for g in got)
    # A request after the build (the MCP's `gear` with a spec, sam-dumont/wow-mcp#615) starts
    # from the build's, until an upload moves the events.
    assert views.gear_inputs(CHAR) is got[0]
    assert worked == [CHAR, "Bram-Normal"]
    eventstore.changed(f"sqlite:{tmp_path}", 0)
    views.gear_inputs(CHAR)
    assert worked == [CHAR, "Bram-Normal", CHAR]


def test_a_gear_read_after_a_build_reads_the_saved_weights_and_toggle_now(monkeypatch):
    """The build's inputs, with the PvP toggle and weights saved since."""
    import wow_forever_coach.views as V

    monkeypatch.setattr(Views, "_gear_inputs", lambda self, c: {"available": True, "sheet": {}, "pvp": False})
    v = Views(store=object())
    with v.build_scope():
        v.gear_inputs(CHAR)
    monkeypatch.setattr(V.gearmode, "pvp", lambda state, c: True)
    assert v.gear_inputs(CHAR)["pvp"] is True


def test_an_upload_during_the_build_reads_the_scans_again(views, monkeypatch, tmp_path):
    reads = counting(monkeypatch, ahshared, "price_rows")
    with views.build_scope():
        views.price_rows()
        eventstore.changed(f"sqlite:{tmp_path}", 0)  # what an upload does
        views.price_rows()
    assert len(reads) == 2


def scan_objects() -> tuple[int, int]:
    """Rows, and dicts shaped like a scan row, alive now (other tests in the
    same process may keep their own: compared before and after)."""
    gc.collect()
    live = gc.get_objects()
    return (sum(isinstance(o, ahshared.Row) for o in live),
            sum(isinstance(o, dict) and "scan_day" in o and "item_key" in o for o in live))


def test_no_scan_row_is_reachable_after_the_build(views):
    before = scan_objects()
    with views.build_scope():
        rows = views.price_rows()
        assert len(rows) == 30 and all(isinstance(r, ahshared.Row) for r in rows)
        assert rows[0]["lo"] == rows[0].get("lo") and {**rows[0]} == dict(rows[0].items())
        assert scan_objects()[0] >= before[0] + 30
        del rows
    assert scan_objects() == before
    assert views._prices is None


def test_a_row_reads_like_the_dict_it_replaces():
    d = {"item_key": "7", "lo": "12", "name": None}
    (row,) = ahshared.compact([d])
    assert row == d and d == row and [row] == [d]
    assert row.get("missing", 3) == 3 and "lo" in row and list(row) == list(d)
    with pytest.raises(KeyError):
        row["missing"]


def test_every_whole_house_reader_shares_one_read_per_window_in_a_build(views, monkeypatch):
    """The price list, the plan's prices, the analysis' and the MCP's `prices`
    read the same scans: inside a build each window is read once, and each
    reader gets what its own narrower read gave (sam-dumont/wow-mcp#752)."""
    loc, store = "", views.store
    start30 = datetime.now(UTC) - timedelta(days=30)
    plan_cols = ("price_copper", "item_name", "item_id", "t")
    plan_agg = ("min(price_copper) as price_copper, max(item_name) as item_name, max(item_id) as item_id, "
                "max(_time) as t", {"price_copper": "min", "item_name": "max", "item_id": "max", "t": "maxtime"})
    mcp_cols = ("price_copper", "price_high_copper", "item_name", "item_id", "t")
    mcp_agg = ("min(price_copper) as price_copper, max(price_high_copper) as price_high_copper, "
               "max(item_name) as item_name, max(item_id) as item_id, max(_time) as t",
               {"price_copper": "min", "price_high_copper": "max", "item_name": "max", "item_id": "max",
                "t": "maxtime"})
    alone = {c: [dict(r) for r in ahshared.scans(store, loc, *agg, start=start30)]
             for c, agg in ((plan_cols, plan_agg), (mcp_cols, mcp_agg))}
    reads = counting(monkeypatch, ahshared, "scans")
    with views.build_scope():
        for _ in range(3):
            for cols in (plan_cols, mcp_cols):
                got = ahshared.as_columns(ahshared.price_rows(store, loc, start=start30), cols)
                assert [dict(r) for r in got] == alone[cols]
                assert [list(r) for r in got] == [list(r) for r in alone[cols]]  # the fields' order too
            views.price_rows()  # the page's own window (90 days): one read of its own
    assert len(reads) == 2
    ahshared.price_rows(store, loc, start=start30)  # outside a build: read each time, as before
    assert len(reads) == 3
