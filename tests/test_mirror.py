"""A set read from its file by another process (prebuilt.Mirror) serves
exactly what its builder serves from memory: the same answers, the same
waits and refreshing marks, at every point of a build, after an upload or
a saved choice, and after a restart before the builder read the set back.

Both sides live in this process here, each with its own connection to the
set's file and the run's bus, as two processes have."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.test_prebuilt import CHAR, CountingStore
from wow_forever_coach import bus, eventstore, prebuilt, ui


@pytest.fixture
def pair(tmp_path, monkeypatch):
    """(builder App, reader App): one env and store, the reader's set a Mirror."""
    from wow_forever_coach.plan import facts

    monkeypatch.setattr(facts, "store_for", lambda _env, like=None: like)
    monkeypatch.setattr(prebuilt, "released", lambda: True)
    for name, value in (("ON_BUILD", []), ("store_views", lambda: None)):
        monkeypatch.setattr(prebuilt, name, value)
    run = bus.attach(tmp_path / "run")
    env = {"VIEW": "full", "BIND": "127.0.0.1", "MODEL3D": "off", "ANALYSIS_STATE_DIR": str(tmp_path / "state")}
    store = CountingStore()
    builder = ui.App(env, store=store)
    builder.prebuilt.watched = True
    reader = ui.App(env, store=store)
    reader.prebuilt = prebuilt.Mirror(reader, run)
    yield builder, reader, store
    bus.detach()


def same(builder: ui.App, reader: ui.App, keys) -> None:
    """Every answer, its wait and its kept copy: the reader's as the builder's."""
    b, r = builder.prebuilt, reader.prebuilt
    assert r.why_not() == b.why_not()
    assert r.done() == b.done()
    assert r.ready() == b.ready()
    for key in keys:
        assert r.get(key) == b.get(key), key
        assert r.why_not(key) == b.why_not(key), key
        kept_b, kept_r = b.kept_while_rebuilding(key), r.kept_while_rebuilding(key)
        assert (kept_r is None) == (kept_b is None), key
    hb, hr = prebuilt.health([builder]), prebuilt.health([reader])
    assert hr == hb


def test_the_reader_serves_the_builder_s_set_at_every_step(pair):
    builder, reader, store = pair
    assert reader.prebuilt.why_not() == builder.prebuilt.why_not() == "first"
    seen = []
    real = builder.plan

    def plan(name):
        # Mid-build: the first tab's answers so far, served by both alike to a
        # request (another thread: the build's own never waits).
        keys = list(builder.prebuilt.partial)
        assert keys and len(reader.prebuilt.partial) == len(keys)
        with ThreadPoolExecutor(1) as ex:
            ex.submit(same, builder, reader, keys).result()
        seen.append(len(keys))
        return real(name)

    builder.plan = plan
    assert builder.prebuilt.check() == "first build"
    builder.plan = real
    assert seen
    keys = sorted(builder.prebuilt.answers)
    same(builder, reader, keys)
    assert all(reader.prebuilt.get(k) is not None for k in keys)

    # An upload this process took: stale on both sides, the set kept while rebuilding.
    eventstore.changed(store.vl_url, store.account_id)
    store.mark = ("2026-11-17T16:00:00Z", "13")
    same(builder, reader, keys)
    assert reader.prebuilt.why_not() == "new data"
    assert builder.prebuilt.check() == "new data"
    same(builder, reader, sorted(builder.prebuilt.answers))


def test_a_choice_saved_on_the_reader_s_side_is_built(pair):
    builder, reader, _ = pair
    assert builder.prebuilt.check() == "first build"
    prebuilt.WAKE.clear()
    reader.prebuilt.changed()  # a gear mode saved in the page's process
    assert prebuilt.WAKE.is_set()
    assert reader.prebuilt.get(f"overview:{CHAR}") is None  # what a choice shapes waits for the build
    assert reader.prebuilt.get(f"char:{CHAR}") is not None
    assert builder.prebuilt.check() == "changed"
    same(builder, reader, sorted(builder.prebuilt.answers))
    assert builder.prebuilt.check() is None  # the ask is covered by that build


def test_a_restart_serves_the_kept_set_before_the_builder_reads_it_back(pair, tmp_path):
    builder, reader, store = pair
    assert builder.prebuilt.check() == "first build"
    keys = sorted(builder.prebuilt.answers)
    # A new run (both processes started again): the reader first, the builder not yet started.
    bus.detach()
    run = bus.attach(tmp_path / "run2")
    again = ui.App(reader.env, store=store)
    again.prebuilt = prebuilt.Mirror(again, run)
    assert again.prebuilt.why_not() is None
    later = ui.App(builder.env, store=store)
    later.prebuilt.watched = True
    later.prebuilt.load()
    same(later, again, keys)
    eventstore.changed(store.vl_url, store.account_id)
    same(later, again, keys)
    assert again.prebuilt.why_not() == "new data"
