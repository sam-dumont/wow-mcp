"""The level slider's finished levels, worked out once and kept (sam-dumont/wow-mcp#752).

A finished level's snapshot (Views.snapshot: its gear then and the best
upgrades then, its time, zones, quests and deaths) reads nothing that
happened after its last second. It used to be worked out again on every
upload, with the rest of the person's answers: on the owner's data 31
levels, a fifth of a build, each the same as the build before. Now it is
kept in the person's state folder, beside the page's set, and served again
while its key holds:

- the release and the settings the set is built under (Prebuilt.version:
  a new release works every level out once more, its code may shape them
  otherwise), the person's item facts (the item names and stats it shows);
- the level's span (its ding and the next one) and how many of the
  character's events fall up to the span's end: an upload of a new session
  moves neither; a backfill of an older session, or a rewritten record of
  the level (a higher `rev` is a new row), moves the count and that level
  is worked out again, and every later one with it.

The current level is never kept: it moves with each session. The levels
list each snapshot carries is the timeline's of the moment, put on when a
kept one is served (the slider's range grows with each ding).

One file per view and account (frozen-<view>-<account>.json, 0600, written
whole to a temp file then renamed), read once per process, written after a
build that added to it. It goes with the person's state folder.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
import threading
from pathlib import Path


class Frozen:
    """One person's kept snapshots: {char: {level: [key, answer]}}."""

    def __init__(self, path: Path | None):
        self.path = path
        self._lock = threading.Lock()
        self._kept: dict[str, dict[str, list]] | None = None
        self._dirty = False
        self.hits = 0
        self.made = 0

    def _load(self) -> dict:
        if self._kept is None:
            kept: dict = {}
            if self.path is not None:
                from wow_forever_coach import answerdeps

                try:
                    # No answer's input: each kept level holds its own key, and
                    # the file the build writes would make every snapshot stale.
                    with answerdeps.quiet():
                        doc = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(doc, dict) and isinstance(doc.get("chars"), dict):
                        kept = doc["chars"]
                except (OSError, ValueError):
                    kept = {}
            self._kept = kept
        return self._kept

    def get(self, char: str, level: int, key: str, count: bool = True) -> dict | None:
        """The kept answer of `char` at `level` when it was kept under `key`."""
        with self._lock:
            got = self._load().get(char, {}).get(str(level))
        if not isinstance(got, list) or len(got) != 2 or got[0] != key or not isinstance(got[1], dict):
            return None
        self.hits += count
        return got[1]

    def put(self, char: str, level: int, key: str, answer: dict) -> None:
        with self._lock:
            self._load().setdefault(char, {})[str(level)] = [key, answer]
            self._dirty = True
            self.made += 1

    def save(self) -> None:
        """Written when something was added since the last save."""
        with self._lock:
            if not self._dirty or self.path is None or self._kept is None:
                return
            body = json.dumps({"chars": self._kept}, separators=(",", ":"), default=str)
            self._dirty = False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".frozen-", dir=self.path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(body)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.path)
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
        except OSError:
            with self._lock:
                self._dirty = True  # tried again after the next build


def key_of(version, facts: str, span: tuple[str | None, str | None], count: int) -> str:
    """A level's key: what its kept snapshot holds for (the module's list)."""
    raw = json.dumps([version, facts, list(span), count], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:24]
