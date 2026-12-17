"""While a person's page set is being built and the one in hand can't be
served (wowstats.prebuilt.Prebuilt.rebuilding): the set in hand, each
answer marked `refreshing` (2026-12-08: a backfill held the owner's page on
a 503 for whole builds); with no set holding the answer (a first build, a
release, a first upload's character) or the hidden names changed, a 503
with Retry-After and the reason. Either at once and with no store read, never worked out
beside the builder; what is per request answers as before."""

from __future__ import annotations

import copy
import json
import threading
import time

import pytest

from tests.conftest import build_whole
from tests.test_prebuilt import CHAR, CountingStore
from tests.test_stored_answers import app_on
from wowstats import answerdeps, answertable, eventstore, prebuilt
from wowstats.stores import SourceError

# A module fixture here builds a whole set (31.5 s on CI's runner for the
# one-character demo, 1 Dec 2026): pytest-timeout's func_only keeps that
# setup out of the per-test --timeout (ci.yml), so the bound on it is the
# job's timeout-minutes.
# It needs every answer: the tests read a whole set back, as after a restart, and rebuild it.
pytestmark = pytest.mark.timeout(func_only=True)


@pytest.fixture(autouse=True)
def released(monkeypatch):
    monkeypatch.setattr(prebuilt, "released", lambda: True)


@pytest.fixture(autouse=True)
def own_answer_roots(monkeypatch):
    """Each test starts with no state folder recorded as an answer's input
    root (answerdeps.add_root: a process-wide set; every App here is made
    inside its test and adds its own). A root an earlier test on the same
    worker had added over the shared temp folder made the KB's game tables
    cache (<tmp>/wow-stats-model3d/kb-game.json.gz) an input of dungeons,
    overview and plan: another worker rewrote it and the kept set read as
    "changed" (17 Dec 2026: three tests failing on one CI worker only)."""
    monkeypatch.setattr(answerdeps, "ROOTS", set())
    monkeypatch.setattr(answerdeps, "_ROOTS_T", ())


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    """One set per account, built once for the module (a build is 7 to 30 s
    on CI's runner, beside the budget tests): each test reads a copy back."""
    sets = {}

    def get(account: int):
        if account not in sets:
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(prebuilt, "released", lambda: True)
                store = CountingStore()
                store.account_id = account
                app, _ = app_on(tmp_path_factory.mktemp("kept"), mp, store)
                assert build_whole(app) == "first build"  # a failure names the stage and /healthz
                sets[account] = answertable.Table(app.prebuilt.path()).document()
        return sets[account]

    return get


@pytest.fixture
def built(kept):
    def make(tmp_path, monkeypatch, store=None):
        """An App serving its set, read back as after a restart, the builder
        listing it as ui.main runs it."""
        store = store or CountingStore()
        app, store = app_on(tmp_path, monkeypatch, store)
        # Its settings' digest holds the state folder: the copy says this one.
        doc = {**copy.deepcopy(kept(getattr(store, "account_id", 0) or 0)), "version": app.prebuilt.version()}
        answertable.Table(app.prebuilt.path()).write_document(doc)
        assert app.prebuilt.get(f"char:{CHAR}") is not None
        app.prebuilt.watched = True
        return app, store

    return make


def upload(store) -> None:
    eventstore.changed(store.vl_url, store.account_id)  # what /ingest does after a write


def test_an_upload_keeps_the_page_on_the_set_in_hand_marked_refreshing(tmp_path, monkeypatch, run_app, built):
    """0.16.0 on the lab: the owner's backfill put /api/char on a 503 for a
    whole build (11 minutes) after each upload. The set in hand is served
    meanwhile, at once and with no store read, marked refreshing."""
    app, store = built(tmp_path, monkeypatch)
    srv = run_app(app)
    status, _, body = srv.get(f"/api/char?name={CHAR}")
    assert status == 200 and "refreshing" not in json.loads(body)
    before = app.prebuilt.answers[f"api:char:{CHAR}"]["generated_at"]
    upload(store)
    store.reads.clear()
    for path in (f"/api/char?name={CHAR}", f"/api/overview?name={CHAR}", f"/api/gear?name={CHAR}",
                 f"/api/fights?name={CHAR}", f"/api/dungeons?name={CHAR}", "/api/chars"):
        status, _, body = srv.get(path)
        assert status == 200, (path, status)
        d = json.loads(body)
        assert d["refreshing"] is True and d["built_at"], path
    assert json.loads(srv.get(f"/api/char?name={CHAR}")[2])["built_at"] == before
    assert store.reads == []  # at once: no store read, no wait on the builder's lock
    r = app.prebuilt.rebuilding()  # /healthz and the builder still know a build is due
    assert r["why"] == "new data" and r["expected_s"] == round(app.prebuilt.build_s)
    # The build is in: the answers are the new set's.
    assert app.prebuilt.check() == "new data"
    assert any(k.startswith("fights:") for k in app.prebuilt.answers)  # the builder's own thread never waits
    status, _, body = srv.get(f"/api/char?name={CHAR}")
    assert status == 200 and "refreshing" not in json.loads(body)


def test_what_is_per_request_answers_as_before(tmp_path, monkeypatch, run_app, built):
    """Health and the per-request reads of a character the set in hand has
    (the analysis' run file, the nudge) are not held; its talent history is
    one of the set's answers, served from the set in hand like the page."""
    app, store = built(tmp_path, monkeypatch)
    srv = run_app(app)
    upload(store)
    assert srv.get("/healthz")[0] == 200
    assert app.known(CHAR)  # from the set in hand: no wait, no read
    for path in ("/api/analysis", "/api/nudge"):
        assert srv.get(f"{path}?name={CHAR}")[0] != 503, path
    status, _, body = srv.get(f"/api/talents?name={CHAR}")
    assert status == 200 and json.loads(body)["refreshing"] is True
    assert srv.get("/api/config")[0] == 200


def test_a_first_upload_s_character_waits_for_its_set_then_has_its_page(tmp_path, monkeypatch, run_app, built):
    """#240's case: a character the set in hand lacks gets the placeholder,
    never 404 "no events" while its first upload is being built."""
    app, store = built(tmp_path, monkeypatch)
    srv = run_app(app)
    chars = app.views.chars
    monkeypatch.setattr(app.views, "chars", lambda: [*chars(), {"char": "Newcomer-Gearholt"}])  # the store has it
    upload(store)
    status, _, body = srv.get("/api/char?name=Newcomer-Gearholt")
    assert status == 503 and json.loads(body)["rebuilding"]
    # A name the store lacks: the roster is being built too, so the
    # placeholder, then "no events" once the build is in.
    assert srv.get("/api/char?name=Nobody-Nowhere")[0] == 503
    assert app.prebuilt.check() == "new data"
    assert app.known("Newcomer-Gearholt")
    assert srv.get("/api/char?name=Nobody-Nowhere")[0] == 404


def test_new_data_from_another_process_stops_serving_the_old_set_while_it_builds(tmp_path, monkeypatch, built):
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


def test_a_build_stores_the_semantic_views(tmp_path, monkeypatch, built):
    """The builder is the one place that stores the compiled semantic views
    for the next process (semantic.store_views); a request never does."""
    app, store = built(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(prebuilt, "store_views", lambda: calls.append(1))
    store.mark = ("2026-11-17T16:00:00Z", "13")
    assert app.prebuilt.check() == "new data"
    assert calls == [1]


@pytest.mark.parametrize("fails", ["store down", "bug"])
def test_a_failed_rebuild_never_leaves_the_page_waiting(tmp_path, monkeypatch, run_app, fails, built):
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


def test_one_account_s_rebuild_never_holds_another_account_s_page(tmp_path, monkeypatch, run_app, built):
    first, store = built(tmp_path, monkeypatch)
    other = CountingStore()
    other.account_id = 7
    second, _ = built(tmp_path, monkeypatch, other)
    upload(store)
    assert first.prebuilt.rebuilding() is not None
    assert second.prebuilt.rebuilding() is None
    assert run_app(second).get(f"/api/char?name={CHAR}")[0] == 200


def test_a_start_with_no_set_and_after_a_release_waits_for_the_set(tmp_path, monkeypatch, run_app, built):
    """No set to serve (a first start, another release, a set with no
    character): the placeholder until the builder's set is in, never an
    answer worked out in the request (owner, 2026-12-01)."""
    fresh, store = app_on(tmp_path / "fresh", monkeypatch)
    fresh.prebuilt.watched = True
    srv = run_app(fresh)
    status, _, body = srv.get(f"/api/char?name={CHAR}")
    assert status == 503 and json.loads(body)["line"].startswith("Building the page for the first time")
    assert store.reads == []
    assert fresh.prebuilt.check() == "first build"
    assert srv.get(f"/api/char?name={CHAR}")[0] == 200
    app, _ = built(tmp_path, monkeypatch)
    table = answertable.Table(app.prebuilt.path())
    doc = table.document()
    doc["version"][0] = "0.0.0-old"
    table.write_document(doc)
    again, store = app_on(tmp_path, monkeypatch)
    again.prebuilt.watched = True
    status, _, body = run_app(again).get(f"/api/char?name={CHAR}")
    assert status == 503 and json.loads(body)["line"].startswith("A new version is in")
    assert store.reads == []


@pytest.mark.parametrize("moves", ["day", "fingerprint", "count"])
def test_only_new_events_put_the_page_on_hold(tmp_path, monkeypatch, moves, built):
    """The data mark also carries the UTC day and vm-wow's Battle.net
    fingerprint (rewritten at every profile refresh): those rebuild while
    the set in hand is served; a count move (new events) holds the page."""
    from datetime import UTC, datetime, timedelta

    import time_machine

    app, store = built(tmp_path, monkeypatch)
    seen = []
    page_answers = app.page_answers

    def during(**k):
        box = []
        t = threading.Thread(target=lambda: box.append(app.prebuilt.rebuilding()))  # a request's thread
        t.start()
        t.join()
        seen.append(box[0])
        return page_answers(**k)

    monkeypatch.setattr(app, "page_answers", during)
    if moves == "fingerprint":
        monkeypatch.setattr(store, "profile_fingerprint", lambda: "another-refresh", raising=False)
    if moves == "count":
        store.mark = (store.mark[0], "13")
    with time_machine.travel(datetime.now(UTC) + timedelta(days=1 if moves == "day" else 0), tick=True):
        assert app.prebuilt.check() == "new data"
    assert (seen[0] is not None) == (moves == "count"), seen


def test_an_app_no_builder_lists_never_waits(tmp_path, monkeypatch, run_app):
    """A static build's or a test's App (no builder, prebuilt.start): the
    cold path as before, whatever the set's state."""
    app, store = app_on(tmp_path, monkeypatch)
    upload(store)
    assert app.prebuilt.rebuilding() is None
    assert run_app(app).get(f"/api/char?name={CHAR}")[0] == 200


def test_every_app_of_a_process_with_a_builder_reads_its_set(tmp_path, monkeypatch, run_app):
    """From the builder's start, every App of the process reads its set, one
    made later (a friend's first visit) and the live public view's too,
    before the builder's first pass lists it: no request works an answer
    out."""
    monkeypatch.setattr(prebuilt, "BUILDER", False)
    done = threading.Event()
    monkeypatch.setattr(prebuilt.WAKE, "wait", lambda _t=None: done.set() or time.sleep(3600))
    prebuilt.start(lambda: [])
    assert done.wait(10)
    app, store = app_on(tmp_path, monkeypatch)
    public, _ = app_on(tmp_path / "public", monkeypatch, store)
    public.view = "public"
    for a in (app, public):
        assert a.prebuilt.watched
        status, _, body = run_app(a).get(f"/api/char?name={CHAR}")
        assert status == 503 and json.loads(body)["why"] == "first", (a.view, status)
    assert store.reads == []


def test_an_answer_is_served_as_soon_as_the_build_makes_it(tmp_path, monkeypatch, run_app):
    """The first build (a first start, a release): each answer is read as
    soon as it is in, in the reader's order (the page, then its Overview,
    before the other tabs), while the ones not built yet wait."""
    app, store = app_on(tmp_path, monkeypatch)
    app.prebuilt.watched = True
    srv = run_app(app)
    seen = {}
    timeline = app.timeline

    def during(name):
        if not seen:
            seen.update({p: srv.get(f"{p}?name={CHAR}")[0] for p in ("/api/char", "/api/overview", "/api/loot")})
            seen["/api/chars"] = srv.get("/api/chars")[0]
        return timeline(name)

    monkeypatch.setattr(app, "timeline", during)
    store.reads.clear()
    assert app.prebuilt.check() == "first build"
    assert seen == {"/api/char": 200, "/api/overview": 200, "/api/loot": 503, "/api/chars": 200}, seen


def test_a_finished_set_without_an_answer_says_which_and_works_nothing_out(tmp_path, monkeypatch, run_app, built):
    app, store = built(tmp_path, monkeypatch)
    app.prebuilt.answers = {k: v for k, v in app.prebuilt.answers.items() if k != f"loot:{CHAR}"}
    store.reads.clear()
    status, _, body = run_app(app).get(f"/api/loot?name={CHAR}")
    assert status == 500 and f"loot:{CHAR}" in json.loads(body)["error"]
    assert store.reads == []


def test_a_gear_choice_serves_the_set_in_hand_until_the_answers_it_changes_are_in(tmp_path, monkeypatch, run_app,
                                                                                    built):
    """The PvP toggle makes the answers that rank gear stale: the builder
    makes them at once, the page is served the set in hand meanwhile, marked
    refreshing, and never works them out."""
    app, store = built(tmp_path, monkeypatch)
    srv = run_app(app)
    app.save_gear_pvp(CHAR, True)
    store.reads.clear()
    status, _, body = srv.get(f"/api/overview?name={CHAR}")
    assert status == 200 and json.loads(body)["refreshing"] is True
    # The rest waits exactly when its recorded inputs read the toggle file
    # (#689): /api/char reads it through the gear inputs in some builds.
    status, _, body = srv.get(f"/api/char?name={CHAR}")
    assert status == 200
    if not any(t.endswith("/gear-modes.json") for t in app.prebuilt.deps.get(f"char:{CHAR}") or {}):
        assert "refreshing" not in json.loads(body)
    assert store.reads == []
    # The gear page under the new toggle: no set has it (the build makes the
    # saved choice only, #752), so it is worked out off the request at once,
    # "Working this view out" meanwhile, never the whole rebuild's wait.
    status, _, body = srv.get(f"/api/gear?name={CHAR}")
    assert status == 503 and json.loads(body)["line"] == "Working this view out."
    for _ in range(600):
        status, _, body = srv.get(f"/api/gear?name={CHAR}")
        if status != 503:
            break
        time.sleep(0.05)
    assert status == 200 and json.loads(body)["available"] is not None
    assert app.prebuilt.check() == "changed"
    status, _, body = srv.get(f"/api/overview?name={CHAR}")
    assert status == 200 and "refreshing" not in json.loads(body)


@pytest.mark.parametrize("s,said", [(42, "42s"), (59.4, "59s"), (60, "1m"), (89, "1m"), (98, "2m"), (168, "3m"),
                                    (3600, "1h 00m"), (5460, "1h 31m")])
def test_the_line_says_seconds_under_a_minute_else_the_nearest_minute(s, said):
    assert prebuilt.about(s) == said


def test_health_says_when_the_page_s_set_is_ready(tmp_path, monkeypatch, built):
    """/healthz `answers`: what a smoke or a test waits on, instead of a
    slow first answer."""
    app, store = built(tmp_path, monkeypatch)
    app.prebuilt.watched = True
    pb = app.prebuilt
    # Not ready names why: a failed answer, a build due, or the input that moved.
    moved = sorted((k, t, d, pb._now(t, {})) for k, ds in pb.deps.items() if pb._moved(ds, {})
                   for t, d in ds.items() if not t.startswith(("ev:", "val:", "vm", "until:")) and pb._now(t, {}) != d)
    assert prebuilt.health([app])["answers"] == "ready", (
        f"failed {pb.failed}, partial {pb.partial is not None}, dirty {pb.dirty}, replacing {pb.replacing},"
        f" stale {pb._stale(pb.stamp, None, pb.stamp_now())}, moved (answer, input, read, now) {moved}")
    upload(store)
    assert prebuilt.health([app])["answers"] == "building"
    assert app.prebuilt.check() == "new data"
    assert prebuilt.health([app])["answers"] == "ready"


# An answer is served only while what it was built FROM still holds: the
# data (the arrival counter), the choices that shape it, the hidden names.
# For each kind of input, changed before a build, during one, and after
# one: no 200 comes from a build that started before the change.


def public_app(tmp_path, monkeypatch, hide):
    from wowstats import ui
    from wowstats.plan import facts

    monkeypatch.setattr(facts, "store_for", lambda _env, like=None: like)
    store = CountingStore()
    app = ui.App({"VIEW": "public", "BIND": "127.0.0.1", "MODEL3D": "off",
                  "ANALYSIS_STATE_DIR": str(tmp_path / "state")}, store=store)
    monkeypatch.setattr(app, "hidden", lambda: hide["on"])
    app.prebuilt.watched = True
    return app, store


@pytest.mark.parametrize("kind", ["data", "choice", "hidden"])
def test_no_answer_is_served_from_a_build_older_than_its_inputs(kind, tmp_path, monkeypatch, run_app, built):
    hide = {"on": frozenset()}
    if kind == "hidden":
        app, store = public_app(tmp_path, monkeypatch, hide)
        assert app.prebuilt.check() == "first build"
    else:
        app, store = built(tmp_path, monkeypatch)
    srv = run_app(app)
    # The roster for the hidden names (a hidden name's own page is a 404 from
    # the request's facts at once), the Overview for a choice.
    path = {"data": f"/api/char?name={CHAR}", "choice": f"/api/overview?name={CHAR}", "hidden": "/api/chars"}[kind]
    pvp = {"on": False}

    def change():
        if kind == "data":
            upload(store)
        elif kind == "choice":
            pvp["on"] = not pvp["on"]
            app.save_gear_pvp(CHAR, pvp["on"])
        else:
            hide["on"] = frozenset() if hide["on"] else frozenset({CHAR})

    builds, at = [], {"change": 0.0}
    page_answers = app.page_answers

    def recorded(**k):
        t0 = time.monotonic()
        try:
            return page_answers(**k)
        finally:
            builds.append((t0, time.monotonic()))

    monkeypatch.setattr(app, "page_answers", recorded)

    # The set in hand, marked refreshing (never as if current); a change of
    # the hidden names: the placeholder (the set may show a name hidden since).
    held = 503 if kind == "hidden" else "kept"

    def ask() -> int | str:
        t = time.monotonic()
        status, _, body = srv.get(path)
        if status == 200 and json.loads(body).get("refreshing"):
            return "kept"
        if status == 200:
            assert any(t0 > at["change"] and t1 < t for t0, t1 in builds), "served from a build older than the change"
        return status

    def changed_now():
        at["change"] = time.monotonic()
        change()

    # Before a build: the set in hand, then the change.
    changed_now()
    assert ask() == held
    assert app.prebuilt.check() in ("new data", "changed")
    assert ask() in (200, 404)
    # After a build: the one just made, then the change.
    changed_now()
    assert ask() == held
    app.prebuilt.check()
    assert ask() in (200, 404)
    # During a build: the change once its first answers are made.
    timeline, seen = app.timeline, []

    def during(name):
        out = timeline(name)
        if not seen:
            changed_now()
            seen.append(ask())
        return out

    monkeypatch.setattr(app, "timeline", during)
    upload(store)  # a build to run (data: the change is a second upload)
    app.prebuilt.check()
    assert seen == [held]
    assert ask() == held  # the build that just ended started before the change
    monkeypatch.setattr(app, "timeline", timeline)
    app.prebuilt.check()
    assert ask() in (200, 404)


def test_a_choice_made_during_a_build_is_not_served_after_it(tmp_path, monkeypatch, run_app, built):
    """Review of #474, probe 1: the PvP toggle after the build made the
    Overview: that Overview is not served once the build ends."""
    app, store = built(tmp_path, monkeypatch)
    srv = run_app(app)
    meta, done = app.meta, []

    def during(name):
        out = meta(name)
        if not done:
            done.append(app.save_gear_pvp(CHAR, True))
        return out

    monkeypatch.setattr(app, "meta", during)
    upload(store)
    assert app.prebuilt.check() == "new data"
    status, _, body = srv.get(f"/api/overview?name={CHAR}")
    assert status == 200 and json.loads(body)["refreshing"] is True
    monkeypatch.setattr(app, "meta", meta)
    assert app.prebuilt.check() == "changed"
    status, _, body = srv.get(f"/api/overview?name={CHAR}")
    assert status == 200 and "refreshing" not in json.loads(body)


def test_a_second_upload_during_a_build_never_starves_the_page(tmp_path, monkeypatch, run_app, built):
    """Review of #474, probe 2 (#239): after /ingest said 200 to an upload,
    no answer from a build that started before it is served as current. A
    backfill sends while every build runs: the overtaken build still goes
    in (marked refreshing) and the next starts at once, or the page would
    keep the set from before the backfill for as long as it sends."""
    app, store = built(tmp_path, monkeypatch)
    srv = run_app(app)
    meta, seen = app.meta, []

    def during(name):
        out = meta(name)
        if not seen:
            upload(store)
            status, _, body = srv.get(f"/api/char?name={CHAR}")
            seen.append((status, json.loads(body).get("refreshing")))
        return out

    monkeypatch.setattr(app, "meta", during)
    upload(store)
    old = app.prebuilt.built_at
    prebuilt.WAKE.clear()
    assert app.prebuilt.check() == "new data"
    assert seen == [(200, True)]
    assert app.prebuilt.built_at != old, "the overtaken build was dropped"
    assert prebuilt.WAKE.is_set()  # the next build starts now
    status, _, body = srv.get(f"/api/char?name={CHAR}")
    assert status == 200 and json.loads(body)["refreshing"] is True
    store.down = True
    assert app.prebuilt.check() is None
    status, _, body = srv.get(f"/api/char?name={CHAR}")
    assert status == 200 and json.loads(body)["stale"] is True
    store.down = False
    monkeypatch.setattr(app, "meta", meta)
    assert app.prebuilt.check() == "new data"
    assert srv.get(f"/api/char?name={CHAR}")[0] == 200


def test_unhiding_a_character_on_the_public_view_rebuilds_its_page(tmp_path, monkeypatch, run_app):
    """Review of #474, probe 3: the hidden names are among what the set was
    built from; un-hiding is the placeholder, then the character's page."""
    hide = {"on": frozenset({CHAR})}
    app, _ = public_app(tmp_path, monkeypatch, hide)
    assert app.prebuilt.check() == "first build"
    srv = run_app(app)
    assert srv.get(f"/api/char?name={CHAR}")[0] == 404
    hide["on"] = frozenset()
    assert srv.get(f"/api/char?name={CHAR}")[0] == 503
    assert app.prebuilt.check() == "changed"
    assert srv.get(f"/api/char?name={CHAR}")[0] == 200


def test_a_failed_answer_is_retried_and_said_while_the_others_serve(tmp_path, monkeypatch, run_app, built):
    """One answer's build fails: that block is an error naming its key, the
    rest of the page serves, /healthz says which kind fails, and the
    builder's next pass makes it."""
    app, store = built(tmp_path, monkeypatch)
    srv = run_app(app)
    real, broken = app.loot, {"on": True}

    def loot(name):
        if broken["on"]:
            raise RuntimeError("a bug")
        return real(name)

    monkeypatch.setattr(app, "loot", loot)
    upload(store)
    assert app.prebuilt.check() == "new data"
    status, _, body = srv.get(f"/api/loot?name={CHAR}")
    assert status == 500 and f"loot:{CHAR}" in json.loads(body)["error"]
    assert srv.get(f"/api/overview?name={CHAR}")[0] == 200
    h = prebuilt.health([app])
    assert h["answers"] == "incomplete" and h["answers_failing"] == ["loot"]
    broken["on"] = False
    assert app.prebuilt.check() == "retry"
    assert srv.get(f"/api/loot?name={CHAR}")[0] == 200
    assert prebuilt.health([app])["answers"] == "ready"


def test_a_news_week_the_digest_does_not_offer_is_this_week_s_as_on_main(tmp_path, monkeypatch, run_app, built):
    app, _ = built(tmp_path, monkeypatch)
    srv = run_app(app)
    now = srv.get(f"/api/news?name={CHAR}")
    old = srv.get(f"/api/news?name={CHAR}&week=2001-01-01")
    assert now[0] == old[0] == 200 and json.loads(now[2]) == json.loads(old[2])


# At any moment a page reads from one generation (Prebuilt._source): the
# set in hand whole while nothing a reader knows of made it wrong, else the
# build under way. For every trigger the builder knows (Prebuilt.due), at
# moments all through the rebuild, every answer served comes from one.

TRIGGERS = {
    "first build": lambda app, store: setattr(app.prebuilt, "answers", None),
    "new data": lambda app, store: upload(store),
    "changed": lambda app, store: app.save_gear_pvp(CHAR, True),
    "daily rebuild": lambda app, store: setattr(app.prebuilt, "built_at", time.time() - prebuilt.MAX_AGE_S),
    "window": lambda app, store: setattr(app.prebuilt, "until", 0.0),
    "retry": lambda app, store: setattr(app.prebuilt, "failed", [("loot", [CHAR])]),
    "market": lambda app, store: setattr(app.prebuilt, "market_at", 0.0),
}
# new data without an upload: the rest of data_mark (the day, Battle.net's
# fingerprint, a talent read, item facts) moved; the events didn't.
MARK_ONLY = lambda app, store: setattr(store, "mark", (store.mark[0], str(int(store.mark[1]) + 1)))  # noqa: E731


def test_the_triggers_tested_are_the_builder_s():
    app = type("A", (), {"view": "full"})()
    p = prebuilt.Prebuilt.__new__(prebuilt.Prebuilt)
    p.app, p.answers, p.mark, p.gen, p.dirty, p.inputs, p.hide = app, {}, None, 0, False, "", ""
    p.built_at, p.until, p.failed, p.market_at = 0.0, 0.0, [], 0.0
    assert list(p.due(0.0, None, 0, "", "")) == list(TRIGGERS)


def generations(app, keys) -> set:
    out = set()
    for k in keys:
        v = app.prebuilt.get(k)
        if v is not None:
            out.add(v.get("_gen", "new"))
    return out


@pytest.mark.parametrize("trigger", [*TRIGGERS, "new data: no new event"])
def test_a_page_reads_one_generation_all_through_any_rebuild(trigger, tmp_path, monkeypatch, built):
    app, store = built(tmp_path, monkeypatch)
    app.prebuilt.market_at = time.time()  # only the trigger under test is due
    app.prebuilt.check()  # nothing due: the set in hand stays
    keys = list(app.prebuilt.answers)
    for v in app.prebuilt.answers.values():
        if isinstance(v, dict):
            v["_gen"] = "old"
    (MARK_ONLY if trigger.startswith("new data:") else TRIGGERS[trigger])(app, store)
    seen, cached = [], app.cached

    def sampled(key, fn):
        out = cached(key, fn)  # stored in the build under way (App.cached), then a moment sampled
        seen.append(generations(app, keys))
        return out

    monkeypatch.setattr(app, "cached", sampled)
    assert app.prebuilt.check(now=time.time()) == trigger.split(":")[0]
    assert seen, "no moment sampled"
    assert all(len(g) <= 1 for g in seen), [g for g in seen if len(g) > 1][:3]


def test_a_daily_rebuild_serves_the_old_set_whole_until_the_swap(tmp_path, monkeypatch, run_app, built):
    """Review of #474 (re-review): during a daily rebuild the character's
    page was the new build's while Dungeons was the old set's."""
    app, _ = built(tmp_path, monkeypatch)
    srv = run_app(app)
    for v in app.prebuilt.answers.values():
        if isinstance(v, dict):
            v["_gen"] = "old"
    app.prebuilt.built_at = time.time() - prebuilt.MAX_AGE_S
    dungeons, seen = app.dungeons, {}

    def during(name):
        if not seen:
            assert f"char:{CHAR}" in app.prebuilt.partial  # the new build has made the page already
            for path in ("/api/char", "/api/overview", "/api/dungeons"):
                status, _, body = srv.get(f"{path}?name={CHAR}")
                seen[path] = (status, json.loads(body).get("_gen"))
        return dungeons(name)

    monkeypatch.setattr(app, "dungeons", during)
    assert app.prebuilt.check() == "daily rebuild"
    assert seen == {p: (200, "old") for p in ("/api/char", "/api/overview", "/api/dungeons")}, seen
    assert "_gen" not in json.loads(srv.get(f"/api/dungeons?name={CHAR}")[2])  # swapped in whole at the end


# /healthz answers_stage is the stage of the generation a reader is served
# now: a new build's record starts with none of its own, and a build whose
# inputs moved under it reports none.
FIRST_TAB = {"char", "overview", "fights", "talents", "timeline", "journal", "plan"}
DEFAULTS = FIRST_TAB | {"dungeons", "loot", "people", "meta"}


def stage_now(app):
    return prebuilt.health([app]).get("answers_stage")


def test_a_new_build_s_stage_is_never_ahead_of_its_answers(tmp_path, monkeypatch, built):
    app, store = built(tmp_path, monkeypatch)
    keys = [k for k in app.prebuilt.answers if prebuilt.kind_of(k) in DEFAULTS]
    upload(store)
    seen, cached = [], app.cached

    def sampled(key, fn):
        out = cached(key, fn)
        got, made = stage_now(app), app.prebuilt.partial or {}
        need = {None: set(), "first tab": FIRST_TAB, "default choices": DEFAULTS}.get(got)
        assert need is not None, got  # never "whole" for a build under way
        missing = [k for k in keys if prebuilt.kind_of(k) in need and k not in made]
        assert not missing, (got, missing[:3])
        seen.append(got)
        return out

    monkeypatch.setattr(app, "cached", sampled)
    assert app.prebuilt.check() == "new data"
    assert seen[0] is None and "default choices" in seen  # the last build's stage was never this one's
    assert stage_now(app) == "whole"


def test_an_upload_during_a_build_leaves_it_no_stage(tmp_path, monkeypatch, built):
    app, store = built(tmp_path, monkeypatch)
    upload(store)
    cached, seen = app.cached, []

    def during(key, fn):
        out = cached(key, fn)
        if not seen and stage_now(app) == "first tab":
            seen.append("first tab")
            upload(store)
            seen.append(stage_now(app))  # every answer of this build is the placeholder now
        return out

    monkeypatch.setattr(app, "cached", during)
    assert app.prebuilt.check() == "new data"
    assert seen == ["first tab", None]
    assert stage_now(app) is None  # the set just made predates the upload too
