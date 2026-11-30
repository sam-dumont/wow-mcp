"""The page's answers, built once per new data and served as they are.

A plain open of the page asks for a dozen answers (the character, its
gear, overview, dungeons, loot, people, plan, the market...). Each used to
be worked out when asked, from the stores, and kept CACHE_TTL seconds, so
nearly every open waited on VictoriaLogs ("Reading the logs"). Now one
background thread per process builds every answer a plain open asks for
(ui.App.page_answers: the routes' own methods, so nothing is shaped twice)
when the data changed, and the routes serve that set until the next one is
complete. Opening the page never waits on a store once the first build is
in; before it (the process just started), answers are worked out as before.

An upload this process takes (/ingest) moves the events' write generation
(wowstats.eventstore): the set built before it is not served from then on,
the answers are worked out when asked until the builder, woken by the
upload, has the next one in. A page never shows less than /ingest said 200 to.

"Changed" is what the publisher checks too: the newest event's time, plus
here the number of events (a late upload of an old session moves no
newest time), and the Battle.net fingerprint in vm-wow. One small stats
query and one vm-wow read per check, every CHECK_S, per person. The
token and the ruleset status come from VictoriaMetrics on their own clock:
those answers alone are rebuilt every MARKET_S. Everything is rebuilt at
least every MAX_AGE_S (Battle.net data in an answer stays far inside the
API terms' 30 days).

Per person: with several people (wowstats.tenancy) each App holds its own
set, built from its own stores, and the routes answer it only after their
usual login checks; never on the share port.

On disk (2026-11-30): each full build writes the set to the person's state
folder (ANALYSIS_STATE_DIR, else WOW_STATE_DIR: answers-<view>-<account>.json,
0600, written to a temp file then renamed, one set kept), so a restart serves
it at once instead of working every answer out again (119 s on the owner's
data). It is read back only by a released build (released: a source checkout
keeps its number across code changes), from the same release and
prepared-data version, view, stores and account, and only while younger than
MAX_AGE_S: Battle.net's part stays far inside the store's 23 days. It goes
with the person's state folder (tenancy.delete_tenant). Read back, it is
served like a set of this process' own until the builder's first check,
which rebuilds only when the data moved since it was built; its time-of-day
parts (rested XP, lockouts, the price windows) are as old as in a set kept
in memory, never older: built_at is kept, so the daily rebuild comes when it
would have.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from wowstats.stores import SourceError, iso, public_error

CHECK_S = 60
MARKET_S = 300
MAX_AGE_S = 86400

# Wakes the builder early: a plan was made, the next build shouldn't wait.
WAKE = threading.Event()
# New events came in through /ingest: the builder checks INGEST_WAKE_S after
# the last upload of a burst (VictoriaLogs makes rows searchable within a
# second or so). Without it /start turned green with the character while "My
# page" still said "No character yet" until the next CHECK_S pass.
INGEST_WAKE_S = 3.0
_soon: threading.Timer | None = None
# Called with the App after each full rebuild (new data, a change, the daily
# one): the server's own analysis checks the person's played-time timer
# there (wowstats.analysis.auto, registered by ui.main). A hook must return
# at once: the run itself goes to its own thread.
ON_BUILD: list = []
_soon_lock = threading.Lock()
# Which set each store's answers are at: a new number at every full build,
# every changed() and every set read from disk. The MCP keeps its costly
# answers under it (wowstats.mcp.tools.call), so they go with the set.
_EPOCH: dict[tuple, int] = {}
_EPOCHS = iter(range(1, 1 << 62))
_epoch_lock = threading.Lock()


def _store_key(store) -> tuple:
    return getattr(store, "vl_url", None), getattr(store, "account_id", 0) or 0


def epoch(store) -> int | None:
    """The number of the set built over `store`; None: no builder here."""
    return _EPOCH.get(_store_key(store))


def bump(store) -> None:
    """The answers over `store` may have changed: a new number."""
    with _epoch_lock:
        _EPOCH[_store_key(store)] = next(_EPOCHS)


def soon(delay: float | None = None) -> None:
    """Wake the builder `delay` seconds after the last call (a shipper sends
    its events in several uploads: one check after the burst, not one per
    upload)."""
    global _soon
    with _soon_lock:
        if _soon is not None:
            _soon.cancel()
        _soon = threading.Timer(INGEST_WAKE_S if delay is None else delay, WAKE.set)
        _soon.daemon = True
        _soon.start()


def released() -> bool:
    """Running a released build, not a source checkout: a checkout keeps its
    release number across code changes, so a set it wrote may have another
    shape than its code makes now (the image has no .git)."""
    return not (Path(__file__).resolve().parent.parent / ".git").exists()


def log(*a) -> None:
    print(datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "prebuilt:", *a, flush=True)


class Prebuilt:
    """One App's set of answers (None until the first build)."""

    def __init__(self, app):
        self.app = app
        self.answers: dict[str, dict] | None = None
        self.mark: tuple | None = None
        self.gen = -1  # the events' write generation the set was built at (wowstats.eventstore)
        self.built_at = 0.0
        self.market_at = 0.0
        self.checked_at = ""
        self.error: str | None = None
        self.public_error: str | None = None  # what readers see: no host, no store text (stores.public_error)
        self.failed_at: float | None = None  # when a check last found a store down (health)
        self.dirty = False
        self.seconds = 0.0
        self._lock = threading.Lock()  # one build at a time per App
        self._read = False  # the set on disk was looked for (load)
        self.cold = False  # the set came from disk: the builder opens the copies once (warm)

    def path(self) -> Path | None:
        """Where this App's set is kept: the person's state folder, the view
        and the account in the name; None: the install keeps no state."""
        env = self.app.env
        d = (env.get("ANALYSIS_STATE_DIR") or env.get("WOW_STATE_DIR") or "").strip()
        account = getattr(self.app.store, "account_id", 0) or 0
        return Path(d) / f"answers-{self.app.view}-{account}.json" if d else None

    def version(self) -> list:
        """What a set read back must have been built with: the release, the
        prepared-data version, this App's view and its stores (the account
        too: a file never answers for another person)."""
        from wowstats import __version__
        from wowstats.analysis.prep import PREP_VERSION

        st = self.app.store
        return [__version__, PREP_VERSION, self.app.view, getattr(st, "vl_url", None),
                getattr(st, "vl_archive_url", None), getattr(st, "account_id", 0) or 0]

    def load(self) -> None:
        """The set the last build wrote, once per App, when it is still good
        (same release and prepared-data version, younger than MAX_AGE_S);
        else the file goes."""
        if self._read:
            return
        with self._lock:
            if self._read:
                return
            self._read = True
            p = self.path()
            if p is None or self.answers is not None or not released():
                return
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return
            ok = (isinstance(doc, dict) and doc.get("version") == self.version()
                  and isinstance(doc.get("answers"), dict) and isinstance(doc.get("mark"), list)
                  and 0 <= time.time() - float(doc.get("built_at") or 0) < MAX_AGE_S)
            if not ok:
                with contextlib.suppress(OSError):
                    p.unlink()
                return
            self.answers = doc["answers"]
            self.mark = tuple(doc["mark"])
            self.built_at = float(doc["built_at"])
            self.checked_at = doc.get("checked_at") or ""
            self.gen = self.app.generation()
            self.cold = True
            bump(self.app.store)

    def save(self) -> None:
        """The set, for the next start (load); its market answers are built
        again at the first check (market_at is 0 then). A write that fails
        leaves the old file or none, never half of one."""
        p = self.path()
        if p is None or self.answers is None:
            return
        doc = {"version": self.version(), "mark": list(self.mark or ()), "built_at": self.built_at,
               "checked_at": self.checked_at,
               "answers": self.answers}
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".answers-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(doc, f, separators=(",", ":"))
                os.replace(tmp, p)
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
        except OSError as e:
            log(f"the set wasn't written: {e!r}")

    def warm(self) -> None:
        """After a start that read the set from disk, open each character's
        copy once (wowstats.analysis.copies, the one the MCP's tools read):
        the first tool call doesn't pay for it."""
        self.cold = False
        from wowstats.analysis import copies

        for c in (self.answers or {}).get("chars", {}).get("chars") or []:
            name = c.get("char") if isinstance(c, dict) else None
            if isinstance(name, str) and self.app.valid_char(name):
                try:
                    copies.of(self.app.store, name)
                except Exception as e:  # noqa: BLE001 - the tool opens it when asked
                    log(f"copy of a character: {e!r}")

    def get(self, key: str) -> dict | None:
        """The answer as a plain open gets it; "as of" the last check that
        found nothing new, and marked stale while the stores don't answer."""
        self.load()
        answers = self.answers
        hit = answers.get(key) if answers is not None else None
        if hit is None or self.gen != self.app.generation():
            # Built before an upload this process took: worked out when asked
            # until the next set is in (a few seconds: the upload woke the
            # builder), never an answer that misses what /ingest just said 200
            # to (a new character was "no events for X", testing #239).
            return None
        out = {**hit, "generated_at": self.checked_at or hit.get("generated_at")}
        if self.error:  # the detail stays in self.error, for the owner's overview (wowstats.admin)
            out.update(stale=True, error=self.public_error or "the data store didn't answer")
        return out

    def changed(self, prefix: str = "") -> None:
        """Something the answers read besides the events changed (a plan was
        made): drop those answers, so they are worked out when asked, and
        rebuild everything at the next check, which comes now."""
        answers = self.answers
        if answers is not None and prefix:
            self.answers = {k: v for k, v in answers.items() if not k.startswith(prefix)}
        self.dirty = True
        bump(self.app.store)
        WAKE.set()

    def check(self, now: float | None = None) -> str | None:
        """Rebuild when the data moved; returns why it did, or None."""
        now = time.time() if now is None else now
        self.load()
        with self._lock:
            gen = self.app.generation()  # before the build's reads, like the cache's (ui.App._build)
            try:
                mark = self.app.data_mark(self.mark)
            except SourceError as e:
                self.error, self.public_error = str(e), public_error(e, "the answers' check")
                self.failed_at = now
                return None
            why = ("first build" if self.answers is None else "new data" if mark != self.mark or gen != self.gen
                   else "changed" if self.dirty else "daily rebuild" if now - self.built_at >= MAX_AGE_S
                   else "market" if self.app.view == "full" and now - self.market_at >= MARKET_S else None)
            if why is None:
                self.checked_at, self.error = iso(datetime.now(UTC)), None
                if self.cold:
                    self.warm()
                return None
            t0 = time.monotonic()
            self.dirty = False
            try:
                if why == "market":
                    self.answers = self.app.page_answers(only="market:", keep=self.answers)
                else:
                    self.answers = self.app.page_answers()
                    self.mark, self.built_at, self.gen = mark, now, gen
            except SourceError as e:
                # A store down mid-build: the last set stays, marked stale.
                self.error, self.public_error = str(e), public_error(e, f"the answers' build ({why})")
                self.failed_at = now
                self.dirty = self.dirty or why == "changed"
                log(f"{why}: kept the last answers: {e}")
                return None
            self.market_at = now
            self.checked_at, self.error = iso(datetime.now(UTC)), None
            self.seconds = round(time.monotonic() - t0, 1)
            if why != "market":
                self.cold = False
                bump(self.app.store)
                self.save()
                size = len(json.dumps(self.answers, separators=(",", ":"), default=str)) / 2**20
                log(f"{why}: {len(self.answers)} answers, {size:.1f} MiB, in {self.seconds} s")
                for hook in ON_BUILD:
                    try:
                        hook(self.app)
                    except Exception as e:  # noqa: BLE001 - a hook's bug never fails the build
                        log(f"after the build: {e!r}")
            return why


def health(apps) -> dict:
    """The stores' state for /healthz, from the builder's last check of each
    App (one small read every CHECK_S, none per probe): "failing" while a
    store didn't answer it (VictoriaLogs down: uploads and fresh reads fail,
    the page serves its last answers marked stale), "ok" once one answered,
    "idle" before the first. A time, never the store's text or a name."""
    apps = list(apps)
    failed = [a.prebuilt.failed_at for a in apps if a.prebuilt.error]
    if failed:
        return {"store": "failing", "store_failed_at": iso(datetime.fromtimestamp(max(failed), UTC))}
    return {"store": "ok" if any(a.prebuilt.checked_at for a in apps) else "idle"}


def start(apps, every: float = CHECK_S, chore=None) -> threading.Thread:
    """The builder: every `every` seconds (or when woken), each App that
    apps() lists, one after the other, so a process never builds two sets
    at once."""
    def loop():
        while True:
            WAKE.clear()
            try:
                todo = list(apps())
            except Exception as e:  # noqa: BLE001 - the list comes back at the next pass
                log(f"no list of people: {e!r}")
                todo = []
            for app in todo:
                try:
                    app.prebuilt.check()
                except Exception as e:  # noqa: BLE001 - one person's bug doesn't stop the others
                    log(f"build failed: {e!r}")
            if chore is not None:
                try:
                    chore()
                except Exception as e:  # noqa: BLE001 - housekeeping never stops the builds
                    log(f"chore failed: {e!r}")
            WAKE.wait(every)

    t = threading.Thread(target=loop, name="prebuilt", daemon=True)
    t.start()
    return t
