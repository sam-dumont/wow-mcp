"""What the server's processes share while it runs: one SQLite file in the
run's folder (WOW_RUN_DIR, made by the process that starts the others).

The page and its uploads are served by one process and the answers are
built by others (wow_forever_coach.prebuilt). Two things they must agree on live
in this file:

* The events' write generations (wow_forever_coach.eventstore): each write appends
  a row (its store, its tenant, the generation it gives, the rows it
  touched: eventstore.touched_of, NULL when not known). Every process folds
  the rows it has not seen into its own counters before it reads one, so a
  generation an answer recorded in one process means the same writes in
  every other one, and an upload taken by the page's process makes the
  builders' answers stale the moment /ingest says 200 (sam-dumont/wow-mcp#239).
* Wakes: what woke a builder in one process (an upload's burst ended, a
  plan was saved, a gear choice changed, an answer is wanted) wakes the
  builders of the others. A row per wake; each builder looks every
  WATCH_S seconds.

The run's id (`run_id`, made by the first process to open the file) marks
what was written in this run: an answer recorded generation 12 in another
run means nothing here (wow_forever_coach.answertable's "set" document).

Nothing in it outlives the run: the folder is made fresh at each start, as
the generations restarted with the one process before (a set read back
from disk takes its events tokens at the generation of the moment:
prebuilt.Prebuilt.load).
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sqlite3
import threading
from pathlib import Path

from wow_forever_coach import eventstore

ENV = "WOW_RUN_DIR"
FILE = "bus.sqlite"
WATCH_S = 0.5  # a builder's look at the wakes: an upload shows in the time a check takes, plus this
KEEP_WAKES = 1000  # wakes kept past the newest: only the newest matters, the rest is history


class Bus:
    """One process' handle on the run's file. Thread-safe: one connection
    under a lock (each read is one indexed statement, microseconds)."""

    def __init__(self, folder: str | os.PathLike):
        self.path = Path(folder) / FILE
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._con = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA synchronous=NORMAL")
        with self._lock:
            self._con.execute("BEGIN IMMEDIATE")
            try:
                self._con.execute("CREATE TABLE IF NOT EXISTS writes (seq INTEGER PRIMARY KEY, loc TEXT NOT NULL, "
                                  "tenant INTEGER NOT NULL, gen INTEGER NOT NULL, parts TEXT)")
                self._con.execute("CREATE INDEX IF NOT EXISTS writes_key ON writes (loc, tenant, gen)")
                self._con.execute("CREATE TABLE IF NOT EXISTS wakes (seq INTEGER PRIMARY KEY, why TEXT)")
                self._con.execute("CREATE TABLE IF NOT EXISTS run (id TEXT NOT NULL)")
                if self._con.execute("SELECT COUNT(*) FROM run").fetchone()[0] == 0:
                    self._con.execute("INSERT INTO run (id) VALUES (?)", (secrets.token_hex(8),))
                self.run_id = self._con.execute("SELECT id FROM run").fetchone()[0]
                self._con.execute("COMMIT")
            except BaseException:
                self._con.execute("ROLLBACK")
                raise
        self._seen = 0  # the last write row folded in (writes)
        self._version = None  # PRAGMA data_version at the last look: unchanged, nothing new to fold

    def close(self) -> None:
        with self._lock:
            self._con.close()

    # ------------------------------------------------------------ writes

    def write(self, loc: str, tenant: int, touched: set | None) -> None:
        """A write to `loc` for `tenant` this process made: the next
        generation of that store and tenant, in every process. `touched`:
        eventstore.touched_of's set, None when the rows aren't known."""
        parts = None if touched is None else json.dumps(sorted(list(p) for p in touched))
        with self._lock:
            self._con.execute("BEGIN IMMEDIATE")  # the generation is read and written as one
            try:
                gen = self._con.execute("SELECT IFNULL(MAX(gen), 0) + 1 FROM writes WHERE loc = ? AND tenant = ?",
                                        (loc, int(tenant))).fetchone()[0]
                self._con.execute("INSERT INTO writes (loc, tenant, gen, parts) VALUES (?, ?, ?, ?)",
                                  (loc, int(tenant), gen, parts))
                self._con.execute("COMMIT")
            except BaseException:
                self._con.execute("ROLLBACK")
                raise

    def new_writes(self) -> list[tuple[str, int, int, set | None]]:
        """The writes any process made since this one last asked, oldest
        first: (store, tenant, generation, touched or None). Empty at once
        when the file did not change (PRAGMA data_version)."""
        with self._lock:
            version = self._con.execute("PRAGMA data_version").fetchone()[0]
            if version == self._version:
                return []
            rows = self._con.execute("SELECT seq, loc, tenant, gen, parts FROM writes WHERE seq > ? ORDER BY seq",
                                     (self._seen,)).fetchall()
            self._version = version
            if rows:
                self._seen = rows[-1][0]
        return [(loc, tenant, gen, None if parts is None else {tuple(p) for p in json.loads(parts)})
                for _, loc, tenant, gen, parts in rows]

    def mine(self) -> None:
        """Look again at the next new_writes even if no other connection
        wrote: this process' own write is in the file."""
        with self._lock:
            self._version = None

    # ------------------------------------------------------------ wakes

    def wake(self, why: str = "") -> None:
        """Wake every builder (prebuilt.WAKE in each process)."""
        with self._lock:
            cur = self._con.execute("INSERT INTO wakes (why) VALUES (?)", (why,))
            seq = cur.lastrowid
            if seq and seq % KEEP_WAKES == 0:
                self._con.execute("DELETE FROM wakes WHERE seq <= ?", (seq - KEEP_WAKES,))

    def last_wake(self) -> int:
        with self._lock:
            return self._con.execute("SELECT IFNULL(MAX(seq), 0) FROM wakes").fetchone()[0]


_BUS: Bus | None = None
_BUS_LOCK = threading.Lock()


def attach(folder: str | os.PathLike) -> Bus:
    """This process' bus, on the run's folder: the events' generations come
    from it from here on (wow_forever_coach.eventstore.share)."""
    global _BUS
    with _BUS_LOCK:
        if _BUS is None or _BUS.path != Path(folder) / FILE:
            _BUS = Bus(folder)
        eventstore.share(_BUS)
        return _BUS


def detach() -> None:
    """Back to this process' own generations (tests)."""
    global _BUS
    with _BUS_LOCK:
        eventstore.share(None)
        if _BUS is not None:
            with contextlib.suppress(sqlite3.Error):
                _BUS.close()
        _BUS = None


def current() -> Bus | None:
    return _BUS


def from_env(env: dict) -> Bus | None:
    """The bus of the run this process was started into (WOW_RUN_DIR), else None."""
    folder = (env.get(ENV) or "").strip()
    return attach(folder) if folder else None
