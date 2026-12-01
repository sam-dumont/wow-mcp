"""While a person's page set is being built and the one in hand can't be
served (wowstats.prebuilt.Prebuilt.rebuilding): the page's answers are a
503 with Retry-After and the reason, at once and with no store read, never
worked out beside the builder; what is per request answers as before. A
decision of 2026-12-01: an upload shows when its rebuild is done, and the
page says it is rebuilding meanwhile."""

from __future__ import annotations

import json
import threading
import time

import pytest

from tests.test_prebuilt import CHAR, CountingStore
from tests.test_stored_answers import app_on
from wowstats import eventstore, prebuilt
from wowstats.stores import SourceError


@pytest.fixture(autouse=True)
def released(monkeypatch):
    monkeypatch.setattr(prebuilt, "released", lambda: True)


def built(tmp_path, monkeypatch, store=None):
    """An App with its set built and the builder listing it, as ui.main runs it."""
    app, store = app_on(tmp_path, monkeypatch, store)
    assert app.prebuilt.check() == "first build"
    app.prebuilt.watched = True
    return app, store


def upload(store) -> None:
    eventstore.changed(store.vl_url, store.account_id)  # what /ingest does after a write


def test_an_upload_puts_the_page_s_answers_on_hold_at_once_with_no_store_read(tmp_path, monkeypatch, run_app):
    app, store = built(tmp_path, monkeypatch)
    srv = run_app(app)
    assert srv.get(f"/api/char?name={CHAR}")[0] == 200
    upload(store)
    store.reads.clear()
    for path in (f"/api/char?name={CHAR}", f"/api/overview?name={CHAR}", f"/api/gear?name={CHAR}",
                 f"/api/fights?name={CHAR}", f"/api/dungeons?name={CHAR}"):
        t0 = time.monotonic()
        status, headers, body = srv.get(path)
        took = time.monotonic() - t0
        assert status == 503, (path, status)
        d = json.loads(body)
        assert d["rebuilding"] is True and d["why"] == "new data" and d["since"]
        assert d["expected_s"] == round(app.prebuilt.build_s)  # the last build's measured time, never a guess
        assert d["line"].startswith("New data arrived. Rebuilding the page")
        assert 2 <= int(dict(headers)["Retry-After"]) <= 10
        assert took < 0.5, (path, took)
    assert store.reads == []  # the builder has the store to itself
    assert srv.get("/api/chars")[0] == 200  # the roster (one read) isn't held: who has a page
    # The build is in: the answers are the new set's.
    assert app.prebuilt.check() == "new data"
    assert any(k.startswith("fights:") for k in app.prebuilt.answers)  # the builder's own thread never waits
    assert srv.get(f"/api/char?name={CHAR}")[0] == 200


def test_what_is_per_request_answers_as_before(tmp_path, monkeypatch, run_app):
    """Health and the per-request answers of a character the set in hand
    has (its talent history, the analysis' standing) are not held."""
    app, store = built(tmp_path, monkeypatch)
    srv = run_app(app)
    upload(store)
    assert srv.get("/healthz")[0] == 200
    assert app.known(CHAR)  # from the set in hand: no wait, no read
    for path in ("/api/talents", "/api/analysis", "/api/nudge"):
        assert srv.get(f"{path}?name={CHAR}")[0] != 503, path
    assert srv.get("/api/config")[0] == 200


def test_a_first_upload_s_character_waits_for_its_set_then_has_its_page(tmp_path, monkeypatch, run_app):
    """#240's case: a character the set in hand lacks gets the placeholder,
    never 404 "no events" while its first upload is being built."""
    app, store = built(tmp_path, monkeypatch)
    srv = run_app(app)
    chars = app.views.chars
    monkeypatch.setattr(app.views, "chars", lambda: [*chars(), {"char": "Newcomer-Gearholt"}])  # the store has it
    upload(store)
    status, _, body = srv.get("/api/char?name=Newcomer-Gearholt")
    assert status == 503 and json.loads(body)["rebuilding"]
    assert srv.get("/api/char?name=Nobody-Nowhere")[0] == 404  # a name the store lacks stays "no events"
    assert app.prebuilt.check() == "new data"
    assert app.known("Newcomer-Gearholt")


def test_new_data_from_another_process_stops_serving_the_old_set_while_it_builds(tmp_path, monkeypatch):
    """The store's mark moved (another server took the upload): from the
    check that sees it until its build is in, the page waits."""
    app, store = built(tmp_path, monkeypatch)
    seen = []
    page_answers = app.page_answers

    def during(**k):
        seen.append(app.prebuilt.rebuilding())
        return page_answers(**k)

    monkeypatch.setattr(app, "page_answers", during)
    store.mark = ("2026-11-17T16:00:00Z", "13")
    assert app.prebuilt.check() == "new data"
    assert seen[0]["why"] == "new data" and app.prebuilt.rebuilding() is None


@pytest.mark.parametrize("fails", ["store down", "bug"])
def test_a_failed_rebuild_never_leaves_the_page_waiting(tmp_path, monkeypatch, run_app, fails):
    """The builder raised: the page stops waiting and gets the failure's own
    answers (the cold path, the stores' error), as before this placeholder."""
    app, store = built(tmp_path, monkeypatch)
    srv = run_app(app)
    upload(store)
    assert app.prebuilt.rebuilding() is not None

    def broken(**_k):
        if fails == "bug":
            raise RuntimeError("a bug in a builder")
        raise SourceError("VictoriaLogs unreachable")

    monkeypatch.setattr(app, "page_answers", broken)
    if fails == "bug":
        with pytest.raises(RuntimeError):
            app.prebuilt.check()
    else:
        assert app.prebuilt.check() is None
    assert app.prebuilt.rebuilding() is None and app.prebuilt.error
    assert srv.get(f"/api/char?name={CHAR}")[0] != 503


def test_one_account_s_rebuild_never_holds_another_account_s_page(tmp_path, monkeypatch, run_app):
    first, store = built(tmp_path, monkeypatch)
    other = CountingStore()
    other.account_id = 7
    second, _ = built(tmp_path, monkeypatch, other)
    upload(store)
    assert first.prebuilt.rebuilding() is not None
    assert second.prebuilt.rebuilding() is None
    assert run_app(second).get(f"/api/char?name={CHAR}")[0] == 200


def test_a_start_with_no_set_and_after_a_release_waits_with_the_last_build_s_time(tmp_path, monkeypatch):
    fresh, _ = app_on(tmp_path / "fresh", monkeypatch)
    fresh.prebuilt.watched = True
    r = fresh.prebuilt.rebuilding()
    assert r["why"] == "first" and r["expected_s"] is None and r["line"] == "Building the page for the first time."
    app, _ = built(tmp_path, monkeypatch)
    doc = json.loads(app.prebuilt.path().read_text())
    doc["version"][0] = "0.0.0-old"
    app.prebuilt.path().write_text(json.dumps(doc))
    again, _ = app_on(tmp_path, monkeypatch)
    again.prebuilt.watched = True
    r = again.prebuilt.rebuilding()
    assert r["why"] == "version" and r["expected_s"] == round(doc["build_s"])
    with pytest.raises(prebuilt.Rebuilding):
        again.char(CHAR)


def test_an_app_no_builder_lists_never_waits(tmp_path, monkeypatch, run_app):
    """A static build's or a test's App (no builder, prebuilt.start): the
    cold path as before, whatever the set's state."""
    app, store = app_on(tmp_path, monkeypatch)
    upload(store)
    assert app.prebuilt.rebuilding() is None
    assert run_app(app).get(f"/api/char?name={CHAR}")[0] == 200


def test_the_builder_holds_only_the_full_view_s_pages(monkeypatch):
    """The live public view (VIEW=public) is never put on hold: it works its
    answers out as before; each person's full view waits for its set."""
    from types import SimpleNamespace

    apps = [SimpleNamespace(view=v, prebuilt=SimpleNamespace(watched=False, until=float("inf"), check=lambda: None))
            for v in ("full", "public")]
    done = threading.Event()
    monkeypatch.setattr(prebuilt.WAKE, "wait", lambda _t=None: done.set() or time.sleep(3600))
    prebuilt.start(lambda: apps)
    assert done.wait(10)
    assert [a.prebuilt.watched for a in apps] == [True, False]
