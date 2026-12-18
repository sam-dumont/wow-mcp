"""A person's set of answers on disk, one row per answer (wow_forever_coach.prebuilt).

One SQLite file per view and account in the person's state folder
(answers-<view>-<account>.sqlite, 0600). The builder writes it; any process
of the server reads it, each answer as soon as it is in.

* `answers`: (slot, key) -> the answer as JSON, and what it read
  (wow_forever_coach.answerdeps, the state folder's paths written from it: "@state/").
  Slots: "set" is the set in hand, "build" the build under way's answers so
  far (the ones it kept from the set included), "variant" the answers the
  builder worked out on a first request (a gear choice the set doesn't
  make), until the next set is in.
* `state`: two JSON documents. "set" says what the "set" slot was built
  from (release, data mark, built_at...: prebuilt.Prebuilt.save, read back
  by load at a start). "live" is the builder's state now (the build under
  way, its stage, the store's error, the failed answers...), with the run it
  was written in (wow_forever_coach.bus): what a reader in another process serves by
  (prebuilt.Mirror).
* `asks`: what a reader asks of the builder, one counter per name (a choice
  saved: "dirty").

Each change a reader must see whole (a build's start with the answers it
keeps, a set swapped in) is one transaction.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
from pathlib import Path

SET, BUILD, VARIANT = "set", "build", "variant"


def dumps(value) -> str:
    return json.dumps(value, separators=(",", ":"))


class Table:
    """One set's file. Thread-safe: one connection under a lock."""

    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._con: sqlite3.Connection | None = None
        self._depth = 0

    def _open(self) -> sqlite3.Connection:
        if self._con is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fresh = not self.path.exists()
            con = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            if fresh:
                with contextlib.suppress(OSError):
                    os.chmod(self.path, 0o600)
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute("CREATE TABLE IF NOT EXISTS answers (slot TEXT NOT NULL, key TEXT NOT NULL, "
                        "body TEXT NOT NULL, deps TEXT, PRIMARY KEY (slot, key)) WITHOUT ROWID")
            con.execute("CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, doc TEXT NOT NULL)")
            con.execute("CREATE TABLE IF NOT EXISTS asks (name TEXT PRIMARY KEY, seq INTEGER NOT NULL)")
            self._con = con
        return self._con

    def exists(self) -> bool:
        return self._con is not None or self.path.exists()

    def close(self) -> None:
        with self._lock:
            if self._con is not None:
                with contextlib.suppress(sqlite3.Error):
                    self._con.close()
                self._con = None

    @contextlib.contextmanager
    def writing(self):
        """One transaction (nested: the outer one's)."""
        with self._lock:
            con = self._open()
            if self._depth:
                self._depth += 1
                try:
                    yield con
                finally:
                    self._depth -= 1
                return
            con.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield con
            except BaseException:
                self._depth = 0
                con.execute("ROLLBACK")
                raise
            self._depth = 0
            con.execute("COMMIT")

    def _read(self, sql: str, args=()) -> list:
        with self._lock:
            if self._con is None and not self.path.exists():
                return []
            return self._open().execute(sql, args).fetchall()

    def version(self) -> int | None:
        """Moves when another connection wrote (PRAGMA data_version): a reader's cue to look again."""
        with self._lock:
            if self._con is None and not self.path.exists():
                return None
            return self._open().execute("PRAGMA data_version").fetchone()[0]

    # ------------------------------------------------------------ state

    def state(self, name: str) -> dict | None:
        rows = self._read("SELECT doc FROM state WHERE name = ?", (name,))
        if not rows:
            return None
        try:
            doc = json.loads(rows[0][0])
        except ValueError:
            return None
        return doc if isinstance(doc, dict) else None

    def put_state(self, name: str, doc: dict) -> None:
        with self.writing() as con:
            con.execute("INSERT OR REPLACE INTO state (name, doc) VALUES (?, ?)", (name, dumps(doc)))

    # ------------------------------------------------------------ answers

    def put(self, slot: str, key: str, answer, deps: dict | None) -> None:
        with self.writing() as con:
            con.execute("INSERT OR REPLACE INTO answers (slot, key, body, deps) VALUES (?, ?, ?, ?)",
                        (slot, key, dumps(answer), None if deps is None else dumps(deps)))

    def put_many(self, slot: str, rows) -> None:
        """rows: (key, answer, deps)."""
        with self.writing() as con:
            con.executemany("INSERT OR REPLACE INTO answers (slot, key, body, deps) VALUES (?, ?, ?, ?)",
                            [(slot, k, dumps(a), None if d is None else dumps(d)) for k, a, d in rows])

    def set_deps(self, slot: str, deps: dict) -> None:
        """Rows' inputs alone, {key: deps}."""
        with self.writing() as con:
            con.executemany("UPDATE answers SET deps = ? WHERE slot = ? AND key = ?",
                            [(None if d is None else dumps(d), slot, k) for k, d in deps.items()])

    def drop(self, slot: str, keys=None) -> None:
        """The slot's rows, all of them or `keys`."""
        with self.writing() as con:
            if keys is None:
                con.execute("DELETE FROM answers WHERE slot = ?", (slot,))
            else:
                con.executemany("DELETE FROM answers WHERE slot = ? AND key = ?", [(slot, k) for k in keys])

    def copy(self, src: str, dst: str, keys) -> None:
        """`keys`' rows of slot `src` into slot `dst`, as they are."""
        with self.writing() as con:
            con.executemany("INSERT OR REPLACE INTO answers (slot, key, body, deps) "
                            "SELECT ?, key, body, deps FROM answers WHERE slot = ? AND key = ?",
                            [(dst, src, k) for k in keys])

    def promote(self, src: str, dst: str, keep=None) -> None:
        """Slot `dst` becomes slot `src`'s rows (those in `keep` when given); `src` is emptied."""
        with self.writing() as con:
            con.execute("DELETE FROM answers WHERE slot = ?", (dst,))
            if keep is not None:
                keep = set(keep)
                gone = [k for (k,) in con.execute("SELECT key FROM answers WHERE slot = ?", (src,)) if k not in keep]
                con.executemany("DELETE FROM answers WHERE slot = ? AND key = ?", [(src, k) for k in gone])
            con.execute("UPDATE answers SET slot = ? WHERE slot = ?", (dst, src))

    def body(self, slot: str, key: str) -> str | None:
        rows = self._read("SELECT body FROM answers WHERE slot = ? AND key = ?", (slot, key))
        return rows[0][0] if rows else None

    def deps(self, slot: str, key: str) -> tuple[bool, str | None]:
        """(whether the row is there, its deps' JSON)."""
        rows = self._read("SELECT deps FROM answers WHERE slot = ? AND key = ?", (slot, key))
        return (True, rows[0][0]) if rows else (False, None)

    def keys(self, slot: str) -> list[str]:
        return [k for (k,) in self._read("SELECT key FROM answers WHERE slot = ? ORDER BY key", (slot,))]

    def count(self, slot: str) -> int:
        rows = self._read("SELECT COUNT(*) FROM answers WHERE slot = ?", (slot,))
        return rows[0][0] if rows else 0

    def all_deps(self, slot: str) -> dict[str, str | None]:
        return dict(self._read("SELECT key, deps FROM answers WHERE slot = ?", (slot,)))

    def rows(self, slot: str) -> list[tuple[str, str, str | None]]:
        """Every row of the slot: (key, body, deps), as JSON."""
        return self._read("SELECT key, body, deps FROM answers WHERE slot = ?", (slot,))

    def bytes(self, slot: str) -> int:
        """The slot's answers as JSON, in bytes."""
        rows = self._read("SELECT IFNULL(SUM(LENGTH(body)), 0) FROM answers WHERE slot = ?", (slot,))
        return rows[0][0] if rows else 0

    # ------------------------------------------------------------ the set as one document

    def document(self) -> dict | None:
        """The "set" slot as one document: its state's fields with "answers"
        and "deps" ({key: ...}), the shape 0.16.12's JSON file had. None
        when no set is kept."""
        doc = self.state(SET) if self.exists() else None
        if doc is None:
            return None
        answers, deps = {}, {}
        for k, body, dj in self.rows(SET):
            answers[k] = json.loads(body)
            if dj is not None:
                deps[k] = json.loads(dj)
        return {**doc, "answers": answers, "deps": deps}

    def write_document(self, doc: dict) -> None:
        """document()'s shape, written as the "set" slot (whatever was there goes)."""
        deps = doc.get("deps") or {}
        with self.writing():
            self.drop(SET)
            self.put_many(SET, [(k, a, deps.get(k)) for k, a in (doc.get("answers") or {}).items()])
            self.put_state(SET, {k: v for k, v in doc.items() if k not in ("answers", "deps")})

    def forget(self) -> None:
        """No set kept, no build, no state: the file stays (a reader may hold it open)."""
        with self.writing() as con:
            con.execute("DELETE FROM answers")
            con.execute("DELETE FROM state")

    # ------------------------------------------------------------ asks

    def ask(self, name: str) -> int:
        """One more ask of `name` (a reader's: the builder sees the count move)."""
        with self.writing() as con:
            con.execute("INSERT INTO asks (name, seq) VALUES (?, 1) ON CONFLICT (name) DO UPDATE SET seq = seq + 1",
                        (name,))
            return con.execute("SELECT seq FROM asks WHERE name = ?", (name,)).fetchone()[0]

    def asked(self, name: str) -> int:
        rows = self._read("SELECT seq FROM asks WHERE name = ?", (name,))
        return rows[0][0] if rows else 0
