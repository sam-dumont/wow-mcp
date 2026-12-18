"""The page's answer set kept on disk (wow_forever_coach.prebuilt: save, load): a
restart serves the last set without working anything out and builds it again
in the background, and a set built under another release, settings, view or
account is never served."""

from __future__ import annotations

import json
import os
import stat
import time

import pytest
import time_machine

from tests.test_prebuilt import CHAR, CountingStore, before_a_rested_step, body_of, page_open, without_clock
from tests.test_tenancy import FRIEND, OWNER, env, friend_ready, server, vl  # noqa: F401
from wow_forever_coach import answertable, prebuilt, tenancy, ui


@pytest.fixture(autouse=True)
def released(monkeypatch):
    """A released build: a source checkout never reads a set back (prebuilt.released)."""
    monkeypatch.setattr(prebuilt, "released", lambda: True)


def app_on(tmp_path, monkeypatch, store=None):
    from wow_forever_coach.plan import facts

    monkeypatch.setattr(facts, "store_for", lambda _env, like=None: like)
    # No game tables from wago.tools: with them on, an answer built without them records their cache
    # (<tmp>/wow-forever-coach-model3d/kb-game.json.gz, shared by every test and worker) as an input, and another
    # test writing it made a whole kept set read as changed (test_rebuilding, 17 Dec 2026).
    e = {"VIEW": "full", "BIND": "127.0.0.1", "MODEL3D": "off", "ANALYSIS_STATE_DIR": str(tmp_path / "state"),
         "KB_GAME_TABLES": "off"}
    store = store or CountingStore()
    return ui.App(e, store=store), store


def test_a_restart_serves_the_set_from_disk_without_rebuilding(tmp_path, monkeypatch, run_app):
    first, _ = app_on(tmp_path, monkeypatch)
    assert first.prebuilt.check() == "first build"
    kept = first.prebuilt.path()
    assert kept.is_file() and stat.S_IMODE(os.stat(kept).st_mode) == 0o600
    assert answertable.Table(kept).document()["answers"] == first.prebuilt.answers
    built = run_app(first)

    again, store = app_on(tmp_path, monkeypatch)
    computed = []
    monkeypatch.setattr(again, "_build", lambda key, fn, lock: computed.append(key) or fn())
    srv = run_app(again)
    store.reads.clear()
    # Both reads at one instant: what follows the clock (rested XP, an
    # auction's "days ago", the days to an event) moves between two.
    with time_machine.travel(before_a_rested_step(store) + 15, tick=False):
        for path in page_open(CHAR)[1:] + [f"/api/snapshot?name={CHAR}&level=12",
                                           f"/api/news?name={CHAR}"]:
            if path.startswith(("/api/analysis", "/api/nudge")):  # not in the set: read per request
                continue
            assert without_clock(body_of(srv, path)) == without_clock(body_of(built, path)), path
    assert computed == [], f"worked out after a restart: {computed[:5]}"
    assert store.reads == [], f"read the stores after a restart: {store.reads[:5]}"
    # Nothing moved while it was down (data, settings, gear modes, plans):
    # nothing is built again but the market's answers, on their own clock.
    warmed = []
    monkeypatch.setattr(again, "warm", lambda: warmed.append(1))
    assert again.prebuilt.check() == "market"
    assert again.prebuilt.check() is None
    assert warmed == [1]  # the copy the per-request answers read, made once at the start


def test_each_build_leaves_the_characters_copies_open_the_default_last(tmp_path, monkeypatch):
    """sam-dumont/wow-mcp#609: a read the set doesn't serve (an MCP call with arguments) found
    the build's copies evicted past the cap and built its own, 15 to 68 s.
    Each build ends by opening them: the default character and the newest,
    as many as the cap keeps, the default last (the last one evicted)."""
    from wow_forever_coach.analysis import copies

    app, _ = app_on(tmp_path, monkeypatch)
    warm = app.warm
    warmed = []
    monkeypatch.setattr(app, "warm", lambda: warmed.append(1))
    assert app.prebuilt.check() == "first build"
    assert app.prebuilt.check() is None
    assert warmed == [1]  # once per build, not per check
    roster = [{"char": "Newest-Gearholt"}, {"char": CHAR}, {"char": "Older-Gearholt"}, {"char": "Oldest-Gearholt"}]
    monkeypatch.setattr(app, "chars", lambda: {"chars": roster})
    monkeypatch.setattr(app, "known", lambda name: True)
    monkeypatch.setattr(app.settings, "default_char", CHAR)
    monkeypatch.setattr(copies, "cap", lambda *_: 3)
    opened = []
    monkeypatch.setattr(app.views, "layer_copy", opened.append)
    warm()
    assert opened == ["Older-Gearholt", "Newest-Gearholt", CHAR]


def test_an_old_release_set_is_never_served(tmp_path, monkeypatch):
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    kept = answertable.Table(first.prebuilt.path())
    doc = kept.document()
    doc["version"][0] = "0.0.1"
    kept.write_document(doc)
    again, _ = app_on(tmp_path, monkeypatch)
    assert again.prebuilt.get(f"char:{CHAR}") is None
    # Kept on disk and in hand for Shelf.previous (marked refreshing) until this release's first set replaces
    # it: a deploy doesn't refuse the stored tools for the whole first build (the eval of 2026-12-09).
    assert kept.document() is not None and f"char:{CHAR}" in again.prebuilt.carried
    assert again.prebuilt.check() == "first build"
    assert again.prebuilt.carried is None and kept.document()["version"][0] != "0.0.1"


def test_the_json_file_of_0_16_12_is_moved_into_the_table_once(tmp_path, monkeypatch):
    """The upgrade keeps serving the set the last release wrote as one JSON
    file: read back once, moved into the table, the file gone."""
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    table = answertable.Table(first.prebuilt.path())
    doc = table.document()
    table.forget()
    legacy = first.prebuilt.path(".json")
    legacy.write_text(json.dumps(doc))
    again, _ = app_on(tmp_path, monkeypatch)
    assert again.prebuilt.get(f"char:{CHAR}") is not None
    assert not legacy.exists() and table.document()["answers"] == doc["answers"]


def test_a_set_past_a_day_is_not_read_back(tmp_path, monkeypatch):
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    kept = answertable.Table(first.prebuilt.path())
    doc = kept.document()
    doc["built_at"] -= prebuilt.MAX_AGE_S
    kept.write_document(doc)
    again, _ = app_on(tmp_path, monkeypatch)
    assert again.prebuilt.get(f"char:{CHAR}") is None and kept.document() is None


def test_new_data_after_a_restart_serves_the_old_set_until_the_new_one(tmp_path, monkeypatch):
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    again, store = app_on(tmp_path, monkeypatch)
    old = again.prebuilt.get(f"char:{CHAR}")
    assert old is not None
    store.mark = ("2026-11-17T16:00:00Z", "13")
    assert again.prebuilt.check() == "new data"
    assert again.prebuilt.get(f"char:{CHAR}") is not None


def test_a_set_built_under_other_settings_is_never_served(tmp_path, monkeypatch):
    """PRICE_DAYS, WEIGHTS... are in the file's key: a restart with others
    works its answers out until its own first build."""
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    kept = answertable.Table(first.prebuilt.path())
    store = CountingStore()
    again = ui.App({**first.env, "PRICE_DAYS": "7", "WEIGHTS": f"{CHAR}:holy"}, store=store)
    assert again.prebuilt.get(f"char:{CHAR}") is None and kept.document() is None


def test_a_change_before_a_restart_is_built_at_the_first_check(tmp_path, monkeypatch):
    """A choice (changed()) and a restart before the builder ran: the
    answers it shapes are not served from the file, the others are, and the
    first check after the start builds them again."""
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    first.prebuilt.changed()
    again, _ = app_on(tmp_path, monkeypatch)
    assert again.prebuilt.get(f"overview:{CHAR}") is None
    assert again.prebuilt.get(f"char:{CHAR}") is not None
    assert again.prebuilt.check() == "changed"
    assert again.prebuilt.get(f"overview:{CHAR}") is not None


def test_a_source_checkout_never_reads_a_set_back(tmp_path, monkeypatch):
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    monkeypatch.undo()
    assert not prebuilt.released()  # these tests run from a checkout
    again, _ = app_on(tmp_path, monkeypatch)
    assert again.prebuilt.get(f"char:{CHAR}") is None


def test_one_account_never_reads_another_s_set(tmp_path, monkeypatch):
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    other = CountingStore()
    other.account_id = 7
    second, _ = app_on(tmp_path, monkeypatch, other)
    assert second.prebuilt.path() != first.prebuilt.path()
    assert second.prebuilt.get(f"char:{CHAR}") is None
    # Even under its name, another account's file is refused, and goes.
    theirs = answertable.Table(second.prebuilt.path())
    theirs.write_document(answertable.Table(first.prebuilt.path()).document())
    third, _ = app_on(tmp_path, monkeypatch, other)
    assert third.prebuilt.get(f"char:{CHAR}") is None and theirs.document() is None
    # The clock's part and the unknown-name memo are per process and account:
    # an hour on, the second still has no set to move on, and a name the
    # first account's store lacks costs the second its own read.
    with time_machine.travel(time.time() + 3600, tick=False):
        assert third.prebuilt.check() == "first build"
        key = next(k for k in third.prebuilt.answers if k.startswith("dungeons:"))  # its rested XP moves on
        assert third.cached(key, lambda: None) == prebuilt.on_top(key, third.prebuilt.get(key))
    assert not first.known("Nobody") and first._misses and not third._misses


def test_a_friend_s_set_is_in_their_folder_and_goes_with_them(server):  # noqa: F811
    friend_ready(server)
    t = server.t
    u = t.registry.get(FRIEND)
    mine, theirs = t.app_for(t.registry.get(OWNER)).prebuilt.path(), t.app_for(u).prebuilt.path()
    assert mine != theirs and theirs.is_relative_to(t.user_dir(u))
    theirs.parent.mkdir(parents=True, exist_ok=True)
    theirs.write_text("{}")
    tenancy.delete_tenant(t, u)
    assert not theirs.exists()


def test_the_page_s_html_never_waits_on_the_cold_path(tmp_path, monkeypatch, run_app):
    """The link preview's tags only from answers already worked out: a fresh
    process sends the HTML at once (the local demo's first page took 16 to
    25 s, past the browser tests' 30 s on slow runners), with its tags once
    the set is in."""
    app, _ = app_on(tmp_path, monkeypatch)
    computed = []
    build = app._build
    monkeypatch.setattr(app, "_build", lambda key, fn, lock: computed.append(key) or build(key, fn, lock))
    srv = run_app(app)
    html = srv.get("/")[2].decode()
    assert computed == [] and "og:title" not in html
    app.prebuilt.check()
    assert "og:title" in srv.get("/")[2].decode()


def test_a_character_the_set_missed_is_still_known(tmp_path, monkeypatch):
    """A set built before the last uploads were searchable lacks their
    characters: the store is asked, never "no events" until the next build."""
    app, _ = app_on(tmp_path, monkeypatch)
    app.prebuilt.check()
    app.prebuilt.answers["chars"] = {"chars": []}
    assert app.known(CHAR)


@pytest.mark.parametrize("what", ["pvp", "gear mode", "plan"])
def test_a_choice_saved_while_the_process_was_down_is_built_at_the_first_check(tmp_path, monkeypatch, what):
    """The kept set's state-folder digest (Prebuilt.inputs_now): a PvP toggle,
    a gear mode or a plan written by another process (the stdio MCP) or by
    hand before a restart makes the first check build everything again;
    meanwhile the answers it shapes (prebuilt.CHOICE) aren't served."""
    from wow_forever_coach import gearmode
    from wow_forever_coach.plan import store as plans

    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    e = first.env
    if what == "pvp":
        gearmode.save_pvp(e, CHAR, True)
    elif what == "gear mode":
        gearmode.save(e, CHAR, "pve")
    else:
        plans.path(e).write_text(json.dumps({"schema": plans.SCHEMA, "plans": {CHAR: [{"made_t": 1}]}}))
    again, _ = app_on(tmp_path, monkeypatch)
    assert again.prebuilt.get(f"overview:{CHAR}") is None  # waits for the build (rebuilding)
    assert again.prebuilt.get(f"char:{CHAR}") is not None  # no choice shapes it
    assert again.prebuilt.check() == "changed"
    assert again.prebuilt.get(f"overview:{CHAR}") is not None


def test_a_plan_rebuilds_its_own_characters_answers_only(tmp_path, monkeypatch):
    """sam-dumont/wow-mcp#652: a plan saved for one character leaves every other character's
    answers served from the set in hand, and the build it starts works out
    only the answers that character's plans shape (prebuilt.CHOICE)."""
    from wow_forever_coach.plan import store as plans

    app, _ = app_on(tmp_path, monkeypatch)
    app.prebuilt.check(now=1000.0)
    computed: list[str] = []
    cached = app.cached

    def spy(key, fn):
        if (b := getattr(app._building, "answers", None)) is not None and key not in b:
            computed.append(key)
        return cached(key, fn)

    monkeypatch.setattr(app, "cached", spy)

    def save(char):
        f = plans.path(app.env)
        doc = json.loads(f.read_text()) if f.is_file() else {"schema": plans.SCHEMA, "plans": {}}
        doc["plans"].setdefault(char, []).append({"made_t": len(computed) + 1})
        f.write_text(json.dumps(doc))

    save("Someone-Else")
    assert app.prebuilt.get(f"overview:{CHAR}") is not None  # another character's plan: still served
    assert app.prebuilt.why_not(f"plan:{CHAR}") is None
    assert app.prebuilt.check(now=1001.0) is None  # sam-dumont/wow-mcp#689: no answer read that character's plans
    assert computed == []  # nothing of this character's to work out
    app.prebuilt.changed("plan:")  # the page's /api/plan after its write: wakes the builder only
    save(CHAR)
    assert app.prebuilt.get(f"overview:{CHAR}") is None  # this character's: waits for the build
    assert app.prebuilt.get(f"char:{CHAR}") is not None  # no choice shapes it
    assert app.prebuilt.check(now=1002.0) == "changed"
    assert computed and all(prebuilt.kind_of(k) in prebuilt.CHOICE and prebuilt.char_of(k) in (CHAR, "")
                            for k in computed), computed
    assert app.prebuilt.get(f"overview:{CHAR}") is not None


@pytest.mark.parametrize("ref", ["off", "file"])
def test_another_gear_reference_before_a_restart_is_never_served_from_the_set(tmp_path, monkeypatch, ref):
    """GEAR_REFERENCE_FILE is read outside the settings (gearrefdata.reference): its
    value and the file it names are in the set's key, so a restart with
    another one works the gear advice out again."""
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    gear = next(k for k in first.prebuilt.answers if k.startswith("gear:"))
    if ref == "off":
        monkeypatch.setenv("GEAR_REFERENCE_FILE", "off")
    else:
        f = tmp_path / "gear.json"
        f.write_text("{}")
        monkeypatch.setenv("GEAR_REFERENCE_FILE", str(f))
        mid, _ = app_on(tmp_path, monkeypatch)
        mid.prebuilt.check()
        assert mid.prebuilt.get(gear) is not None
        f.write_text("{} ")  # the same name, another file
    again, _ = app_on(tmp_path, monkeypatch)
    assert again.prebuilt.get(gear) is None


def test_the_fights_block_follows_a_talent_history_that_moved_after_the_build(tmp_path, monkeypatch):
    """The talent history is read per request (a Battle.net read, a source
    back after a build): the Fights block kept in the set serves only the
    history it was worked out from, and a moved one is worked out again."""
    app, _ = app_on(tmp_path, monkeypatch)
    app.prebuilt.check()
    kept = app.fights(CHAR)
    history = app.views.talent_history
    calls = []
    fights = app.views.fights
    monkeypatch.setattr(app.views, "fights", lambda name, h=None: calls.append(1) or fights(name, h))
    assert app.fights(CHAR) == kept and calls == []  # the same history: from the set
    moved = {**app.talent_history(CHAR), "builds": [{"source": "battlenet", "t": "2026-11-18T20:00:00Z"}]}
    monkeypatch.setattr(app.views, "talent_history", lambda *a, **k: moved)
    got = {k: v for k, v in app.fights(CHAR).items() if k != "generated_at"}
    assert calls == [1] and got == fights(CHAR, moved)  # worked out again, with the moved history
    monkeypatch.setattr(app.views, "talent_history", history)


def test_a_name_the_store_lacks_costs_one_read_per_data_mark(tmp_path, monkeypatch):
    """An unknown name asks the store once; asked again before the data
    moved, and within MISS_S, it is answered from memory. A character
    uploaded after the set was built is found at once: the upload moves the
    generation, new data the mark."""
    from wow_forever_coach import eventstore

    app, store = app_on(tmp_path, monkeypatch)
    app.prebuilt.check()
    asked = []
    chars = app.views.chars
    monkeypatch.setattr(app.views, "chars", lambda: asked.append(1) or chars())
    assert not app.known("Nobody-Nowhere") and not app.known("Nobody-Nowhere")
    assert len(asked) == 1
    # It arrives: the store has it now, uploaded through this process.
    monkeypatch.setattr(app.views, "chars", lambda: asked.append(1) or [*chars(), {"char": "Nobody-Nowhere"}])
    eventstore.changed(store.vl_url, store.account_id)
    assert app.known("Nobody-Nowhere")
    # Or it lands without this process (another shipper path): the builder's
    # next check sees the new data and the name is asked again.
    app._misses["Late-Comer"] = ((app.prebuilt.mark, app.generation()), time.monotonic())
    store.mark = ("2026-11-17T16:00:00Z", "13")
    assert app.prebuilt.check() == "new data"
    monkeypatch.setattr(app.views, "chars", lambda: [*chars(), {"char": "Late-Comer"}])
    app.prebuilt.answers["chars"] = {"chars": []}  # the new set missed it too
    assert app.known("Late-Comer")


def test_a_name_the_store_shows_later_with_nothing_moved_is_found_within_the_memo_s_life(tmp_path, monkeypatch):
    """A miss, then the store shows the name with the same data mark and
    upload generation and no build yet (another process wrote it): found once
    the memo entry is MISS_S old, never later than that."""
    app, _ = app_on(tmp_path, monkeypatch)
    app.prebuilt.check()
    chars = app.views.chars
    clock = [1000.0]
    monkeypatch.setattr(ui.time, "monotonic", lambda: clock[0])
    assert not app.known("Quiet-Arrival")
    monkeypatch.setattr(app.views, "chars", lambda: [*chars(), {"char": "Quiet-Arrival"}])
    clock[0] += ui.MISS_S - 1
    assert not app.known("Quiet-Arrival")  # still answered from memory
    clock[0] += 1
    assert app.known("Quiet-Arrival")


def test_a_moving_window_dropping_a_row_builds_the_set_again(tmp_path, monkeypatch):
    """The gold per level counts the last GOLD_DAYS of snapshots: the set
    notes when its oldest one leaves (timebounds.window_edge), and the check
    at that instant builds everything again."""
    import time
    from datetime import UTC, datetime

    from wow_forever_coach import ahsource, timebounds

    now = time.time()
    rows = [{"_time": datetime.fromtimestamp(now - d * 86400, UTC).isoformat(), "level": lv, "money_copper": m}
            for d, lv, m in ((10, 30, 100), (1, 31, 900))]
    with timebounds.windows() as edge:
        assert ahsource.gold_per_level(rows, now=now) == 800
    assert abs(edge[0] - (now - 10 * 86400 + ahsource.GOLD_DAYS * 86400)) < 1
    app, _ = app_on(tmp_path, monkeypatch)
    app.prebuilt.check()
    app.prebuilt.until = time.time() - 1
    assert app.prebuilt.check() == "window"


def test_a_build_past_the_copies_cap_builds_each_character_s_copy_once(tmp_path, monkeypatch):
    """sam-dumont/wow-mcp#615: the build walked every character once per pass (first tab, the
    other tabs, the choices), so past the copies' cap each pass found the
    first ones' copies evicted: 28 built for the demo's 8 characters, 4 kept.
    Now groups of the cap go through every pass, one group after the other:
    the characters' reads, run through a cache of the cap's size, miss once
    per character."""
    from collections import OrderedDict

    from wow_forever_coach.analysis import copies

    app, _ = app_on(tmp_path, monkeypatch)
    roster = ["Newest-Gearholt", CHAR, "Older-Gearholt", "Oldest-Gearholt", "Last-Gearholt"]
    monkeypatch.setattr(app.views, "chars", lambda: [{"char": n} for n in roster])
    monkeypatch.setattr(app.settings, "default_char", CHAR)
    monkeypatch.setattr(app, "mcp_context", None)
    monkeypatch.setattr(copies, "cap", lambda *_: 2)
    reads: list[str] = []

    def reader(name):
        def read(char=None, *a):
            if char in roster:
                reads.append(char)
            return {"levels": [10, 11]} if name == "timeline" else {}
        read.__name__ = name
        return read

    for name in ("api_chars", "market", "news", "prices", "api_char", "overview", "fights", "talents", "timeline",
                 "api_journal", "plan", "facts", "dungeons", "loot", "people", "meta", "gear", "snapshot"):
        monkeypatch.setattr(app, name, reader(name))
    app.page_answers()
    assert set(reads) == set(roster)
    kept: OrderedDict = OrderedDict()
    built = 0
    for c in reads:
        if c not in kept:
            built += 1
            kept[c] = True
            if len(kept) > 2:
                kept.popitem(last=False)
        kept.move_to_end(c)
    assert built == len(roster), f"{built} copy builds for {len(roster)} characters"
    assert reads[0] == CHAR  # the default character's first tab still comes first
