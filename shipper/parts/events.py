from __future__ import annotations

import json
import os
import tempfile
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

from . import common
from .common import flush_fd, fsync_dir

# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

# Files rebuilt from an archived version that has no capture manifest (made
# before it existed): their mtime is the commit's time, an approximate
# capture time. observed() labels what is dated by one.
APPROX: set[Path] = set()


def observed(*files: Path) -> tuple[float | None, str | None]:
    """The observation time of the newest of `files` that exist (its mtime:
    when the game wrote it), and its basis: None when exact, "commit" when
    that file was rebuilt from an archived version without a capture
    manifest, so the time is the commit's, when the shipper captured it: an
    upper bound ("seen by then"), never an exact time. (None, None) when
    none exists. docs/contract.md, "Times"."""
    got = [(f.stat().st_mtime, f) for f in files if f.exists()]
    if not got:
        return None, None
    t, f = max(got)
    return t, ("commit" if f in APPROX else None)


def dated(at: float | None, basis: str | None = None) -> tuple[float, str | None]:
    """A snapshot's (time, at_basis): its observation time, else the run's
    own clock, marked `at_basis: "run"` so readers rank it below any
    snapshot with a real observation time (docs/contract.md, "Times";
    evidence property (b), tests/invariants/test_evidence.py)."""
    return (at, basis) if at is not None else (time.time(), "run")


def iso(epoch: float) -> str:
    dt = datetime.fromtimestamp(epoch, tz=UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def char_of(display: str) -> str:
    """'Testpriest Fixture' -> 'Testpriest-Fixture', the form of the client's character folders.
    NFC: the Mac client's folder names come back decomposed ("E" + a combining
    accent), which valid_char refuses and which differs from the name the
    addons save; a friend's levels and dungeons were all skipped (2026-11-20)."""
    return unicodedata.normalize("NFC", display.strip()).replace(" ", "-")


def player_of(raw: str) -> tuple[str, str | None]:
    """A player as a source names them -> (player, realm). Forever names are
    'First Surname'; a cross-realm name carries '-Realm'. The player field
    uses the character-folder form, so it compares with `char`."""
    name, _, realm = raw.partition("-")
    return char_of(name), (realm or None)


def nfc(name):
    """A name in one form (Unicode NFC) before the rule and before it is
    kept: an accented letter sent decomposed is the same name. Letters of
    any script stay letters (other regions' players have such names)."""
    return unicodedata.normalize("NFC", name) if isinstance(name, str) else name


def player_name(name) -> bool:
    """Another player's name as a fight may carry it: the game's rule, a
    name or a name and a surname joined by a hyphen, each 2 to 12 letters.
    Text someone else chose, so nothing else passes: no space, no digit,
    no punctuation (every one of the 911 names on the owner's store does)."""
    if not isinstance(name, str):
        return False
    parts = nfc(name).split("-")
    return 1 <= len(parts) <= 2 and all(
        2 <= len(p) <= 12 and all(unicodedata.category(c).startswith("L") for c in p) for p in parts)


PLACEHOLDER = "Unknown"  # what the client writes for a unit whose name it hasn't got yet


def name_refused(name) -> str | None:
    """Why another player's name may not be kept (a sighting's, a fight's):
    `placeholder`, the game's own stand-in for a name, which is nobody's;
    `not a name`, what the game's rule refuses (player_name). None: kept."""
    if name == PLACEHOLDER:
        return "placeholder"
    return None if player_name(name) else "not a name"


def valid_char(name) -> bool:
    """A character name the app accepts (wow_forever_coach/names.py, the same rule:
    tests/test_names.py keeps them equal). The publisher writes each
    character's files under its name, so /ingest refuses any other."""
    if not isinstance(name, str) or not 0 < len(name) <= 64:
        return False
    if not unicodedata.category(name[0]).startswith("L"):
        return False
    return all(c in " -'0123456789" or unicodedata.category(c).startswith("L") for c in name)


class Out:
    """Collects events: to stdout (dry run) or a spool file."""

    def __init__(self, dry: bool):
        self.dry = dry
        self.counts: dict[str, int] = {}
        self.skipped = 0
        self.unnamed: dict[str, int] = {}  # sightings left out, per reason (name_refused)
        self.failed: dict[str, int] = {}  # a step beside the feed that failed this run (fail), the feed went on
        self.watch: tuple[str, ...] = ()  # source_id prefixes whose ids this run remembers (archive_history)
        self.ids: set[str] = set()
        self.chars: dict[str, int] = {}
        self.fh = None
        self.tmp: Path | None = None

    def emit(self, ev: dict) -> None:
        ev = {k: v for k, v in ev.items() if v is not None and v != ""}
        if "char" in ev and not valid_char(ev["char"]):
            self.skipped += 1  # the app would refuse the whole batch
            return
        if ev.get("feed") == "wow-player" and "player" in ev:
            ev["player"] = nfc(ev["player"])  # one form, as /ingest keeps it
        if ev.get("feed") == "wow-player" and "player" in ev and (why := name_refused(ev["player"])):
            self.unnamed[why] = self.unnamed.get(why, 0) + 1  # nobody's name, or no name: /ingest leaves it out too
            return
        if self.watch and str(ev.get("source_id", "")).startswith(self.watch):
            self.ids.add(ev["source_id"])
        key = ev["feed"] + (":" + ev["kind"] if "kind" in ev else "")
        self.counts[key] = self.counts.get(key, 0) + 1
        # No char: the account's own (wow-setup, ForeverDB's quest_pos/obs/...,
        # docs/contract.md), never a lost name; the log said "?" (2026-12-08).
        who = ev.get("char") or "(account)"
        self.chars[who] = self.chars.get(who, 0) + 1
        line = json.dumps(ev, ensure_ascii=False, separators=(",", ":"))
        if self.dry:
            print(line)
            return
        if self.fh is None:
            common.SPOOL.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(dir=common.SPOOL, prefix="partial-", suffix=".partial")
            self.fh, self.tmp = os.fdopen(fd, "w", encoding="utf-8"), Path(name)
        self.fh.write(line + "\n")

    def fail(self, what: str) -> None:
        """Count a failure of a step beside the feed (the run summary says it)."""
        self.failed[what] = self.failed.get(what, 0) + 1

    def close(self) -> Path | None:
        if self.fh is None:
            return None
        self.fh.flush()
        flush_fd(self.fh.fileno())  # on the disk before the state that counts on it (docs/guarantees.md)
        self.fh.close()
        dest = common.SPOOL / (datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + ".ndjson")
        os.replace(self.tmp, dest)
        fsync_dir(common.SPOOL)  # the rename too, before the state that counts on it
        return dest

    def summary(self) -> str:
        """Events per feed and per character, for the log."""
        feeds: dict[str, int] = {}
        for key, n in self.counts.items():
            feeds[key.split(":")[0]] = feeds.get(key.split(":")[0], 0) + n
        return (f"{sum(feeds.values())} events; per feed {json.dumps(dict(sorted(feeds.items())))}; "
                f"per character {json.dumps(dict(sorted(self.chars.items())), ensure_ascii=False)}"
                + (f"; {self.skipped} skipped (a character name the app refuses)" if self.skipped else "")
                + (f"; sightings left out for the player's name: {json.dumps(dict(sorted(self.unnamed.items())))}"
                   if self.unnamed else "")
                + (f"; failed, the feed went on: {json.dumps(dict(sorted(self.failed.items())))}"
                   if self.failed else ""))

    def discard(self) -> None:
        if self.fh is not None:
            self.fh.close()
            self.tmp.unlink(missing_ok=True)
PLAYER_KEYS = frozenset({"player", "context", "zone", "level", "class", "race", "dungeon", "role", "source",
                         "guildmate"})


class Held(Out):
    """Events kept in memory, as Out would write them."""

    def __init__(self):
        super().__init__(dry=True)
        self.events: list[dict] = []

    def emit(self, ev: dict) -> None:
        self.events.append({k: v for k, v in ev.items() if v is not None and v != ""})
