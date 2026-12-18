import contextlib
import importlib.util
import os
import socket
import socketserver
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
# Fixtures only: the shipper (and every subprocess a test starts) refuses a
# WoW folder outside a temp directory, never the real install of the machine
# running the tests (2026-11-20).
os.environ["NO_REAL_WOW"] = "1"


def _fake_home() -> Path:
    """HOME is a temp folder from here on, for this process and every
    subprocess, before any shipper or app module reads it: a module or
    session fixture runs before the per-test HOME patch below, and a run of
    shipper.main() there renamed the machine's own ~/.config/wow-stats
    (2026-12-18), its LOG default wrote the machine's log. The machine's
    caches and tools that tests use (uv, Playwright's browsers, Docker's
    plugins) keep their place, and
    WOW_TESTS_REAL_HOME names the real one for the opt-in real_home tests."""
    import atexit
    import shutil
    import tempfile

    real = Path.home()
    os.environ.setdefault("WOW_TESTS_REAL_HOME", str(real))
    if os.name != "nt":
        cache = Path(os.environ.get("XDG_CACHE_HOME") or real / ".cache")
        data = Path(os.environ.get("XDG_DATA_HOME") or real / ".local" / "share")
        os.environ.setdefault("DOCKER_CONFIG", str(real / ".docker"))  # the compose plugin (ci_only tests)
        os.environ.setdefault("UV_CACHE_DIR", str(cache / "uv"))
        os.environ.setdefault("UV_PYTHON_INSTALL_DIR", str(data / "uv" / "python"))
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(
            real / "Library" / "Caches" / "ms-playwright" if sys.platform == "darwin" else cache / "ms-playwright"))
    home = Path(tempfile.mkdtemp(prefix="wfc-test-home-")).resolve()
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    os.environ["HOME"] = str(home)
    for k, sub in (("XDG_CONFIG_HOME", ".config"), ("XDG_DATA_HOME", ".local/share"),
                   ("XDG_STATE_HOME", ".local/state"), ("XDG_CACHE_HOME", ".cache")):
        os.environ[k] = str(home / sub)
    return home


FAKE_HOME = _fake_home()
# No build worker processes (wow_forever_coach.workers) unless a test asks: a spawned
# worker doesn't see a test's monkeypatches. tests/test_workers.py runs them.
os.environ.setdefault("WOW_BUILD_WORKERS", "0")

# A server's shutdown() waits for serve_forever's next look at its flag,
# every 0.5 s by default: up to half a second for each of the HTTP servers
# the tests start in a thread and close, all through a run. Here shutdown()
# wakes the server's select with a connection, which serve_forever answers
# by leaving (it reads the flag before it accepts anything), so a close
# takes about 10 ms. Looking more often instead (poll_interval=0.02) cost a
# busy thread 27% with 100 servers alive. The product's servers outside
# this process keep their own shutdown.
_shutdown = socketserver.BaseServer.shutdown


def _shutdown_now(self):
    done = threading.Event()

    def wake():
        while not done.wait(0.01):  # after shutdown() below has set the flag
            with contextlib.suppress(OSError, TypeError, ValueError):
                socket.create_connection(self.server_address[:2], timeout=0.2).close()

    threading.Thread(target=wake, daemon=True).start()
    try:
        _shutdown(self)
    finally:
        done.set()


socketserver.BaseServer.shutdown = _shutdown_now

# A host that cannot exist fails at once, with no resolver asked (tests/nodns.py).
from tests import nodns  # noqa: E402

nodns.install()


@pytest.fixture(scope="session", autouse=True)
def sealed_names():
    """Every sealed /zogzog/ file's keyed name, kept with its path
    (tests/sealed.py), so a test can open a bundle by path."""
    from tests import sealed

    sealed.record()


@pytest.fixture(scope="session")
def derived():
    """The derived fixtures (planner inputs, gear answer), built once per
    change of their inputs and cached (tests/derived.py): call it with a
    file name, `derived("plan-inputs.json.gz")`, for the parsed JSON."""
    from tests import derived as D

    D.ensure()
    return D.load


# What the SQLite event store couldn't answer (wow_forever_coach.eventstore.Unanswerable),
# even where the app caught it: that store has no VictoriaLogs to fall back on,
# so every query the app issues must fit wow_forever_coach.logsql's subset.
UNANSWERED: list[str] = []


@pytest.fixture(scope="session", autouse=True)
def _record_unanswered():
    from wow_forever_coach import eventstore

    orig = eventstore.SQLiteEvents.query

    def query(self, *a, **k):
        try:
            return orig(self, *a, **k)
        except eventstore.Unanswerable as e:
            UNANSWERED.append(str(e))
            raise

    eventstore.SQLiteEvents.query = query
    yield
    eventstore.SQLiteEvents.query = orig


@pytest.fixture(autouse=True)
def sqlite_answers_every_query(request):
    """Fails the test (or the first test after a module fixture) during
    which the SQLite store met a query outside the subset."""
    yield
    got, UNANSWERED[:] = list(UNANSWERED), []
    if not request.node.get_closest_marker("unanswerable_ok"):
        assert not got, f"the SQLite event store couldn't answer {len(got)} queries: {got[:3]}"


@pytest.fixture(scope="session", autouse=True)
def whole_builds():
    """The full view's set is lazy in a server (prebuilt.Prebuilt.lazy,
    2026-12-14). The tests written for the whole build's mechanics (stages,
    swaps, waits, kept sets: the public view's build) build it whole, a
    module's shared App too (set for the session, before any module
    fixture); a test marked `lazy` gets the server's set."""
    from wow_forever_coach import prebuilt

    prebuilt.LAZY = False
    yield
    prebuilt.LAZY = True


@pytest.fixture(autouse=True)
def no_wake_timer_from_another_test():
    """An upload's wake (prebuilt.soon) fires INGEST_WAKE_S after the test
    that posted it ended, in whatever test the worker runs next: one that
    watches WAKE saw it set with nothing new (tests/test_bus.py, main's CI
    on 2026-12-14). Cancelled when its test ends."""
    yield
    from wow_forever_coach import prebuilt

    with prebuilt._soon_lock:
        if prebuilt._soon is not None:
            prebuilt._soon.cancel()
            prebuilt._soon = None


@pytest.fixture(autouse=True)
def lazy_when_marked(request, monkeypatch):
    if request.node.get_closest_marker("lazy"):
        from wow_forever_coach import prebuilt

        monkeypatch.setattr(prebuilt, "LAZY", True)
    yield


@pytest.fixture(autouse=True)
def no_price_list_from_another_test():
    """The whole-house price lists kept for a minute (wow_forever_coach.ahshared.cached):
    a fake store's port comes back in a later test with other rows."""
    from wow_forever_coach import ahshared

    ahshared._CACHE.clear()
    yield


@pytest.fixture(autouse=True)
def wow_folder_is_a_fixture():
    yield
    mod = sys.modules.get("wow_stats_shipper")
    if mod is not None:
        assert mod.SANDBOX and mod.in_temp(mod.WOW), f"a test pointed the shipper at {mod.WOW}"


@pytest.fixture(autouse=True)
def shipper_never_reads_the_machines_client(request, monkeypatch, tmp_path_factory):
    """The shipper's default Polestar client folder is under HOME: on a dev
    Mac with the client installed, a test's main() loaded its real chunks
    into CLIENT, and they leaked into every later extract_tree (2026-11-22).
    HOME is a temp dir for the shipper, and CLIENT starts and ends empty."""
    mod = sys.modules.get("wow_stats_shipper")
    if mod is not None:
        monkeypatch.setattr(mod, "HOME", Path(os.environ["WOW_TESTS_REAL_HOME"])  # the opt-in real-data test
                            if request.node.get_closest_marker("real_home") else tmp_path_factory.mktemp("home"))
        mod.CLIENT.clear()
    yield
    if mod is not None:
        mod.CLIENT.clear()


@pytest.fixture(scope="session", autouse=True)
def no_item_tables_in_any_fixture():
    """WOW_ITEMS off for the whole run, so a module's fixture gets it too.
    The per-test fixture below starts after the module's fixtures: the
    planner's inputs made in one (tests/plan/test_price.py,
    tests/test_degraded_price.py) loaded the item catalog from wago.tools
    and left it on for the rest of the worker, and prep.build reads the
    catalog the process holds (item_values). On CI the arrival test's module
    fixture then had 57 item values and its tests none."""
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    yield
    mp.undo()


@pytest.fixture(autouse=True)
def no_item_tables(monkeypatch):
    """The loot history's item table comes from wago.tools: never in tests."""
    from wow_forever_coach import clienticons, itemcard, items, talents

    monkeypatch.setenv("WOW_ITEMS", "off")
    # The catalogs too: each test starts without one.
    monkeypatch.setattr(itemcard, "_shared", None)
    monkeypatch.setattr(items, "_shared", None)
    monkeypatch.setattr(talents, "_shared", None)
    monkeypatch.setattr(clienticons, "_files", {})


class _SharedBrowser:
    """What a test's `launch()` returns: the module's one real browser, whose
    close() does nothing (the module's teardown closes it). Launching a
    Chromium per test was most of the browser suites' time (2026-11-20)."""

    def __init__(self, real):
        self._real = real

    def close(self):
        pass

    def __getattr__(self, name):
        return getattr(self._real, name)


@pytest.fixture(scope="module")
def demo_clock():
    """The clock at the demo's own "now" for a whole module (tests/degraded.py
    clock()): `pytestmark = pytest.mark.usefixtures("demo_clock")` in every
    module that serves the fixed demo days, so its module fixtures are made
    under it too."""
    from tests import degraded

    with degraded.clock():
        yield


@pytest.fixture(autouse=True, scope="module")
def one_browser_per_module():
    """Tests launch browsers as they like (one per test, closed on their last
    line, which an assertion before it skips: 71 Chromium and dozens of WebKit
    left open on a local machine, 2026-11-20). Behind it, each Playwright
    instance (one per module) launches each engine once, and every module
    closes what it opened, failed tests included."""
    try:
        from playwright.sync_api import BrowserType
    except ImportError:
        yield
        return
    opened: dict = {}
    launch = BrowserType.launch

    def shared(self, *a, **k):
        key = (id(self), repr(a), repr(sorted(k.items())))
        if key not in opened:
            opened[key] = launch(self, *a, **k)
        return _SharedBrowser(opened[key])

    BrowserType.launch = shared
    try:
        yield
    finally:
        BrowserType.launch = launch
        for b in opened.values():
            with contextlib.suppress(Exception):  # its driver may already be stopped
                b.close()


@pytest.fixture(scope="session")
def shipper():
    """shipper/wow_stats.py is a standalone script, not part of the package."""
    spec = importlib.util.spec_from_file_location("wow_stats_shipper", ROOT / "shipper" / "wow_stats.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wow_stats_shipper"] = mod
    spec.loader.exec_module(mod)
    return mod


class Running:
    def __init__(self, app):
        from wow_forever_coach import ui

        app.port = 0
        self.srv = ui.serve(app)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def get(self, path, headers=None, method="GET", data=None):
        """(status, headers, body) without following redirects."""

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None

        opener = urllib.request.build_opener(NoRedirect)
        req = urllib.request.Request(self.base + path, headers=headers or {}, method=method, data=data)
        try:
            # Generous: a route works for real here (the planner's first
            # gather, references read cold), and CI runs 4 workers on 4 slow
            # cores; 10 s timed out once there. A hung server still fails.
            with opener.open(req, timeout=60) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def run_app():
    started = []

    def start(app):
        r = Running(app)
        started.append(r)
        return r

    yield start
    for r in started:
        r.close()


# Need docker compose, a Polestar checkout or Windows: CI's jobs and the release run them.
CI_ONLY = {"test_compose.py", "test_windows_e2e.py"}


def pytest_addoption(parser):
    parser.addoption("--shard", default=None, metavar="K/N",
                     help="run the K-th of N parts of the suite, whole test files each (ci.yml's test matrix)")


# Seconds each test file takes, summed over its tests (setup and teardown
# included), from a run of the whole suite: tools/shard_times.py writes it.
SHARD_TIMES = ROOT / "tests" / "shard_times.json"
# Files ci.yml runs on their own before a part's run, on one process, with
# that part: {path: part}. Their table time is wall time, so it counts that
# part's load once per worker (a runner's 4 cores). Without it part 2 got
# an equal share plus test_eval_mcp.py's 3 minutes, and was the slowest
# part on main (13 to 20 minutes, cancelled once, 2026-11-28).
RUN_ALONE = {"tests/test_eval_mcp.py": 2}
RUNNER_WORKERS = 4


def _shards(paths: set[str], n: int) -> dict[str, int]:
    """Each file's part, 1 to N: the slowest file first, each to the part
    with the fewest seconds so far (ties to the lowest part, then by path, so
    every job of the matrix computes the same split). A file the table
    doesn't know weighs its pool's median until it's measured. The browser
    files are split on their own: a run keeps either them or the rest, so
    each pool is balanced by itself, against its own times (with no browser
    file in the table, every one weighed the fast files' median and the
    split went by count: browser (2/3) got the local kit and the next
    heaviest files, 672 to 1,113 s against 427 to 776 s for the others,
    and ran past its 20 minutes on). RUN_ALONE's files start their
    part's load.

    A part of the fast pool is its RUNNER_WORKERS workers, each file on one
    of them (--dist loadfile): the file goes where its part's wall grows
    least. Each part's sum balanced alone, on a table a week old, put the
    three heaviest files (455, 302 and 295 s) in part 4: 10 minutes on a
    fast runner against 6 to 8 for the others, and past the 20-minute limit
    on a runner 1.7 times slower. Replayed on main's times, a fresh
    table with sums gives 7.4 to 8.3 minutes a part; per worker, 7.5 to 7.6,
    the heaviest file's own time."""
    import json
    import statistics

    times = json.loads(SHARD_TIMES.read_text()) if SHARD_TIMES.exists() else {}
    out: dict[str, int] = {}
    for browser in (True, False):
        pool = sorted(p for p in paths if ("browser" in Path(p).name) == browser)
        known = [float(t) for p, t in times.items() if ("browser" in Path(p).name) == browser]
        default = statistics.median(known) if known else 1.0
        # The browser parts run on one process (ci.yml), the others on every core.
        workers = 1 if browser else RUNNER_WORKERS
        load = [[0.0] * workers for _ in range(n)]
        for path, k in ({} if browser else RUN_ALONE).items():
            if path not in paths and k <= n:
                # Run before the part, on one process: every worker waits for it.
                load[k - 1] = [w + float(times.get(path, 0)) for w in load[k - 1]]

        def after(k: int, w: int, t: float) -> tuple:
            # The part's wall with the file on worker w: that worker's load or
            # the part's mean, whichever is longer; then the lighter part.
            total = sum(load[k]) + t
            return max(load[k][w] + t, total / workers), total, k, w

        for path in sorted(pool, key=lambda p: -float(times.get(p, default))):
            t = float(times.get(path, default))
            _, _, k, w = min(after(k, w, t) for k in range(n) for w in range(workers))
            load[k][w] += t
            out[path] = k + 1
    return out


def pytest_collection_modifyitems(config, items):
    """Every test in a *browser* file carries the `browser` marker, so the
    default run (pyproject's `-m "not browser and not ci_only"`) is the fast
    suite and `-m browser` the heavy one (tools/test_changed.py picks between
    them from the diff).

    `--shard K/N` keeps the K-th of N parts: CI runs the suite as N jobs side
    by side (one job on 4 cores reached its 20 minutes, 2026-11-22). Whole
    files, so a module's fixtures are built in one job only, split by their
    measured time (_shards). The parts used to be the hash of the path: on
    2026-11-24 part 2 got 1,568 tests and 17 minutes, part 1 995 and 5, and a
    slower runner cancelled part 2 at its 20 minutes."""
    for item in items:
        name = Path(str(item.fspath)).name
        if "browser" in name:
            item.add_marker(pytest.mark.browser)
        if name in CI_ONLY:
            item.add_marker(pytest.mark.ci_only)
    shard = config.getoption("--shard")
    if shard:
        k, n = (int(x) for x in shard.split("/"))
        if not 1 <= k <= n:
            raise pytest.UsageError(f"--shard {shard}: K from 1 to N")
        keep, drop = [], []
        rel = {item: Path(str(item.fspath)).resolve().relative_to(ROOT).as_posix() for item in items}
        part = _shards(set(rel.values()), n)
        for item in items:
            (keep if part[rel[item]] == k else drop).append(item)
        if drop:
            config.hook.pytest_deselected(items=drop)
            items[:] = keep


# release.yml's browser gate sets WOW_BROWSER_GATE: there a browser test that
# skips (no Playwright, an engine that won't start, a fixture missing) fails
# instead, so a green gate means every page was really opened in Chromium and
# WebKit. Locally they still skip without their browsers.
BROWSER_GATE = os.environ.get("WOW_BROWSER_GATE") == "1"


def _gate(report, what):
    if BROWSER_GATE and report.skipped and "browser" in Path(str(report.fspath)).name:
        reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else report.longrepr
        report.outcome = "failed"
        report.longrepr = f"WOW_BROWSER_GATE: {what} skipped: {reason}"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if not hasattr(report, "wasxfail"):
        _gate(report, item.nodeid)


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    outcome = yield
    _gate(outcome.get_result(), str(collector.nodeid))


# ci.yml's browser step sets WOW_TEST_START_LINES: each test's name goes out
# on a line of its own, flushed, before its fixtures start. A runner's log
# shows whole lines only: -q's dots and -v's "name PASSED" end theirs after
# the test, so a step that hit its limit named nothing (browser (2/3),
# 2026-12-07 and again on).
START_LINES = os.environ.get("WOW_TEST_START_LINES") == "1"


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    tr = item.config.pluginmanager.get_plugin("terminalreporter") if START_LINES else None
    if tr is not None:
        tr.write_line(f"start {item.nodeid}")
        tr.flush()


# /healthz and the other test requests answer from memory (the placeholder
# while the set builds): 30 s without a byte is a hung server, and the
# request fails with the URL instead of waiting on the CI step's limit.
HEALTHZ_TIMEOUT = 30


def answers_at(base: str, stage: str) -> bool:
    """A server's /healthz says its page serves `stage` whole
    (wow_forever_coach.prebuilt.STAGES: "first tab", "default choices", "whole"): a
    test waits for the answers it reads, never for the whole set. One
    poll, answered at once by a live server (HEALTHZ_TIMEOUT bounds a hung
    one); the caller loops, bounded by its test's --timeout or its own
    limit."""
    import json

    from wow_forever_coach.prebuilt import STAGES

    with urllib.request.urlopen(base.rstrip("/") + "/healthz", timeout=HEALTHZ_TIMEOUT) as r:  # noqa: S310 - the test's own server
        got = json.loads(r.read()).get("answers_stage")
    return got is not None and STAGES.index(got) >= STAGES.index(stage)


def build_whole(app, stage: str = "whole"):
    """Builds `app`'s page set as the builder does (its own thread, named
    as prebuilt.start names it) and returns the check's reason once
    `stage` is served (wow_forever_coach.prebuilt.STAGES). Fails at once, naming
    the stage and what /healthz said last, when the build reports an error
    or its thread dies first; no bound in seconds: a build that goes on is
    waited for, as the job's timeout-minutes allows."""
    from wow_forever_coach import prebuilt
    from wow_forever_coach.prebuilt import STAGES

    out: dict = {}

    def run():
        try:
            out["why"] = app.prebuilt.check()
        except BaseException as e:  # noqa: BLE001 - said below, with the stage
            out["error"] = repr(e)

    t = threading.Thread(target=run, name="prebuilt", daemon=True)
    t.start()
    said = None
    while t.is_alive():
        said = prebuilt.health([app])
        t.join(1)  # a poll, not a limit
    said = prebuilt.health([app])
    got = said.get("answers_stage")
    error = out.get("error") or app.prebuilt.error
    if error or got is None or STAGES.index(got) < STAGES.index(stage):
        pytest.fail(f"the page set's build stopped before {stage!r}: {error or 'no error'}; /healthz said {said}")
    return out.get("why")
