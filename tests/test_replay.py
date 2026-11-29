"""The same events in any arrival order, twice, or with a line re-sent,
build the same prepared tables (ledger A10, the audit's a6 replay). The
store keeps the first copy of a line it has seen; the readers keep the
newest record under one id (then the highest rev), and on a full tie the
first to arrive, so a line a second shipper run sends again with one
derived field changed (a step's duration_s) changes nothing."""

from __future__ import annotations

import copy
import hashlib
import json
import random
from datetime import UTC, datetime

import pytest

from tests import degraded as D
from wowstats.analysis import prep
from wowstats.mcp import route

pytestmark = pytest.mark.usefixtures("demo_clock")
NOW = datetime(2026, 11, 28, 20, 0, tzinfo=UTC)  # built_at, the one wall-clock field


def tables(rows: list[dict]) -> dict:
    db = prep.build(copy.deepcopy(rows), D.CHAR, route.reference(), now=NOW)
    out = {}
    for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        rs = sorted(json.dumps(r, default=str) for r in db.execute(f'SELECT * FROM "{t}"').fetchall())
        out[t] = hashlib.sha1("\n".join(rs).encode()).hexdigest()
    return out


@pytest.fixture(scope="module")
def base():
    rows = [r for r in D.rows_for("full") if r.get("char") in (D.CHAR, None)]
    return rows, tables(rows)


def differ(a: dict, b: dict) -> list[str]:
    return sorted(t for t in a.keys() | b.keys() if a.get(t) != b.get(t))


def test_arrival_order_and_a_second_copy_change_nothing(base):
    rows, ref = base
    shuffled = list(rows)
    random.Random(7).shuffle(shuffled)
    for variant in (list(reversed(rows)), shuffled, rows + rows):
        assert differ(ref, tables(variant)) == []


def test_a_line_re_sent_with_a_derived_field_changed_keeps_the_first(base):
    rows, ref = base
    steps = [r for r in rows if r.get("feed") == "wow-recorder" and r.get("kind") == "step" and r.get("duration_s")]
    assert steps
    resent = [{**r, "duration_s": str(round(float(r["duration_s"]) + 600, 1))} for r in steps]
    assert differ(ref, tables(rows + resent)) == []
