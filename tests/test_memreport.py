"""The memory report after each rebuild (wow_forever_coach.memreport): the sampled
size against an exact walk, shared objects counted once, a container that
changes under the read, and the report's shape without any name in it."""

from __future__ import annotations

import json
import random
import sys
import threading

from wow_forever_coach import eventcache, memreport

TOLERANCE = 0.10  # memreport.SAMPLE's measured error is under 3 %


def exact(root) -> int:
    seen, stack, total = set(), [root], 0
    while stack:
        o = stack.pop()
        if id(o) in seen:
            continue
        seen.add(id(o))
        total += sys.getsizeof(o)
        if isinstance(o, dict):
            stack.extend(x for kv in o.items() for x in kv)
        elif isinstance(o, (list, tuple, set)):
            stack.extend(o)
    return total


def history(n: int, seed: int = 1) -> tuple:
    rnd = random.Random(seed)
    kinds = [sys.intern(k) for k in ("loot", "kill", "zone", "xp", "quest")]
    return tuple({"_time": f"2026-11-{i % 28:02d}T10:{i % 60:02d}:{i % 59:02d}Z", "kind": rnd.choice(kinds),
                  "source_id": f"id:{i}", "xp": rnd.randint(300, 5000) * 1000,
                  "items": [f"item {j} of {i}" * rnd.randint(1, 4) for j in range(rnd.randint(0, 6))]}
                 for i in range(n))


def test_the_sample_is_close_to_the_exact_size():
    for rows in (history(50_000), [list(r.values()) for r in history(20_000, 2)], {i: r for i, r in
                                                                                  enumerate(history(30_000, 3))}):
        assert abs(memreport.deep_size(rows) / exact(rows) - 1) < TOLERANCE
    small = {"a": [1, 2, 3], "b": ("x" * 100, {"c": 1.5})}
    assert memreport.deep_size(small) == exact(small)  # under the sample: read whole


def test_a_shared_string_counts_once():
    big = "a shared value " * 1000
    rows = [{"k": big, "n": f"own {i}"} for i in range(20_000)]
    alone = [{"k": "", "n": f"own {i}"} for i in range(20_000)]
    got = memreport.deep_size(rows) - memreport.deep_size(alone)
    assert abs(got - sys.getsizeof(big)) < sys.getsizeof(big) * TOLERANCE + 1024


def test_our_instances_are_followed():
    e = eventcache._Entry(rows=history(5_000))
    assert memreport.deep_size(e) > 0.9 * exact(e.rows)


def test_a_container_changed_under_the_read_never_raises():
    d = {i: [i] * 10 for i in range(200_000)}
    stop = threading.Event()

    def churn():
        i = 10**6
        while not stop.is_set():
            d[i] = [i]
            d.pop(i - 50, None)
            i += 1

    t = threading.Thread(target=churn)
    t.start()
    try:
        for _ in range(20):
            assert memreport.deep_size(d, 64) > 0
    finally:
        stop.set()
        t.join()


class FakeApp:
    def __init__(self, answers):
        self.prebuilt = type("P", (), {"answers": answers, "build": None})()


def test_the_report_has_numbers_and_no_names(monkeypatch, capsys):
    name = "Testchar-Somerealm"
    cache = eventcache.EventCache(type("S", (), {"stream": "s"})())
    cache._entries[name] = eventcache._Entry(rows=tuple({**r, "char": name} for r in history(2_000)))
    monkeypatch.setattr(eventcache, "_SHARED", {("http://vl.invalid", None, "s", 7, 42): cache})
    apps = [FakeApp({f"overview:{name}": {"char": name, "level": 30}})]
    memreport.after_build(lambda: apps)
    out = capsys.readouterr().out.strip().splitlines()
    line = json.loads(out[-1])
    assert line["event"] == "memory" and line["level"] == "info" and "ts" in line
    assert set(line) >= {"process", "container", "allocator", "caches", "seconds"}
    assert line["caches"]["events"] == [{"characters": 1, "rows": 2_000, "bytes": line["caches"]["events"][0]["bytes"]}]
    assert line["caches"]["events"][0]["bytes"] > 0
    assert line["caches"]["answers"][0]["answers"] == 1
    assert line["allocator"]["python_blocks"] > 0
    assert memreport.LAST["caches"]["events"] == line["caches"]["events"]
    for word in (name, "Testchar", "Somerealm", "vl.invalid", "overview"):
        assert word not in out[-1]


def test_a_copy_in_use_is_not_waited_for():
    import duckdb

    con = duckdb.connect()
    con.execute("CREATE TABLE t AS SELECT range AS x FROM range(100000)")
    from wow_forever_coach.analysis.copies import Copy

    cp = Copy.__new__(Copy)
    cp.lock, cp.closed, cp.con = threading.RLock(), False, con
    assert cp.memory() > 0
    held = threading.Event()
    done = threading.Event()

    def reader():
        with cp.lock:
            held.set()
            done.wait(5)

    t = threading.Thread(target=reader)
    t.start()
    held.wait(5)
    try:
        assert cp.memory() == 0
    finally:
        done.set()
        t.join()
        con.close()


def test_a_failing_part_never_raises(monkeypatch, capsys):
    monkeypatch.setattr(memreport, "process", lambda: 1 / 0)
    memreport.after_build(lambda: [])
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["process"] == {"error": "ZeroDivisionError"}
    memreport.after_build(lambda: 1 / 0)  # the apps unreadable: a warning line, no exception
    assert json.loads(capsys.readouterr().out.strip())["level"] == "warning"


def test_a_catalog_holder_is_one_entry(monkeypatch):
    """A module holder that is one object, not a dict (the client tables'
    catalogs the publisher reads): counted as one entry, sized."""
    from wow_forever_coach import itemcard

    held = eventcache._Entry(rows=history(2_000))  # one of our objects, as a catalog is
    monkeypatch.setattr(itemcard, "_shared", held)
    got = memreport._holders()["itemcard._shared"]
    assert got["entries"] == 1 and got["bytes"] > 0.9 * exact(held.rows)


def test_every_cache_the_line_reports_is_read_without_error(monkeypatch):
    """Each holder the caches block names exists, and an open analysis copy
    is sized: on 0.16.11 a copy's sizing read an attribute sam-dumont/wow-mcp#819 had removed,
    and every report said `"error":"AttributeError"` in place of its caches
    (sam-dumont/wow-mcp#825)."""
    import importlib

    from wow_forever_coach.analysis import copies, drive  # noqa: F401 - the workspaces part reads it when loaded

    for mod, attr in memreport.HOLDERS:
        assert hasattr(importlib.import_module(mod), attr), f"{mod}.{attr}"
    cp = copies.build([{"_time": "2026-11-01T10:00:00Z", "feed": "wow-level", "char": "A-B", "level": 2}], "A-B")
    try:
        cp.kept("k", lambda: {"rows": list(range(1_000))})
        monkeypatch.setattr(copies, "live", lambda: [cp])
        caches = memreport.build()["caches"]
    finally:
        cp.close()

    def errors(o, path=""):
        if isinstance(o, dict):
            for k, v in o.items():
                yield from (["/".join([path, k])] if k == "error" else errors(v, f"{path}/{k}"))
        elif isinstance(o, list):
            for i, v in enumerate(o):
                yield from errors(v, f"{path}/{i}")

    assert list(errors(caches)) == []
    assert caches["copies"]["open"] == 1 and caches["copies"]["bytes"] > 0
    assert "workspaces" in caches
    loaded = {f"{m.removeprefix('wow_forever_coach.')}.{a}" for m, a in memreport.HOLDERS
              if getattr(sys.modules[m], a) is not None}
    assert loaded <= set(caches)


def test_a_failing_spread_part_keeps_its_name(monkeypatch):
    monkeypatch.setattr(memreport, "_holders", lambda: 1 / 0)
    caches = memreport.build()["caches"]
    assert caches["holders"] == {"error": "ZeroDivisionError"} and "error" not in caches
