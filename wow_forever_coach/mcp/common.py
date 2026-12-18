"""What every tool module builds on: the call's context (Ctx), the tool's
description (Tool, schema), the errors and the argument readers.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .. import alt as alt_mod
from ..stores import (
    stands_over,
)
from .store import Store, lq, parse_when

GROUPED = {"grouped", "dungeon"}


class ToolError(Exception):
    """A bad argument or an empty answer the caller should read as text."""


class AnswerBuildingError(ToolError):
    """A read-only answer will become available when this account's builder publishes it."""

    def __init__(self, message: str, retry: int):
        super().__init__(f"{message.rstrip('.')}. Try again in {retry} seconds.")
        self.retry = retry

    def __reduce__(self):  # raised in the builder process, raised again in the serving one (buildproc)
        return _building_again, (str(self), self.retry)


def _building_again(text: str, retry: int) -> AnswerBuildingError:
    e = AnswerBuildingError.__new__(AnswerBuildingError)
    Exception.__init__(e, text)
    e.retry = retry
    return e


@dataclass
class Ctx:
    store: Store
    default_char: str = ""
    # The page's title line for a character (ui.App.title, views.card_title),
    # set by the live view that serves /mcp; None in a bare context (tests).
    title: Callable[[str], str | None] | None = None
    # The person's settings (wow_forever_coach.tenancy.Tenancy.env_for): their
    # ANALYSIS_STATE_DIR, their store. None: this process's environment
    # (one person per install).
    env: dict | None = None
    # None on a single-user install: VM_URL allows character profiles there.
    # On a shared install only explicit True permits profiles and `market`.
    bnet: bool | None = None
    # Who the session is signed in as, said to them when their account has
    # no data: the person's slug (wow_forever_coach.tenancy.Tenancy.ctx_for). "" on a
    # one-person install. A connector signed in through the Battle.net button
    # landed on another account of the owner's and only heard "is the shipper
    # sending?" (2026-11-21).
    who: str = ""
    prepared: Callable | None = None  # bound only to the full view of this account
    # In the process that serves (wow_forever_coach.buildproc): remote(name, args) works a call the set
    # doesn't answer out in the builder's process, where the analysis copies are. None: here.
    remote: Callable | None = None

    def environ(self) -> dict:
        return dict(os.environ) if self.env is None else dict(self.env)


# ---------------------------------------------------------------- helpers


def num(v, default=0.0) -> float:
    """A number from a store row; `default` when there is none. VictoriaLogs
    answers sum() or max() over rows without the field as "NaN": no number
    (recovery drill, 2026-11-22: `zones` failed on it)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def truthy(v) -> bool:
    return str(v).lower() in ("true", "1", "yes")


def dedupe(rows: list[dict]) -> list[dict]:
    """One row per source_id, the copy that stands over the others
    (stores.stands_over: the newest, and two copies on one time by what
    they hold, never by which came back first): the shipper may send a
    growing record (the current level's split) again under the same key."""
    best: dict[str, dict] = {}
    for r in rows:
        k = r.get("source_id") or json.dumps(r, sort_keys=True)
        if k not in best or stands_over(r, best[k]):
            best[k] = r
    return list(best.values())


def limit_arg(args: dict, default: int, cap: int = 200) -> int:
    try:
        n = int(args.get("limit", default))
    except (TypeError, ValueError):
        raise ToolError("limit must be a whole number") from None
    return max(1, min(n, cap))


OFFSET = {"type": "integer", "minimum": 0, "description": "Continue the same search from next_offset."}


def offset_arg(args: dict) -> int:
    """next_offset as the client sends it back: an int, or the same whole
    number as a float (100.0) or a string ("100"), as limit_arg takes it.
    Only the strict int was taken, so a client sending 100 as "100" could
    not page past the first pages (sam-dumont/wow-mcp#708)."""
    offset = args.get("offset", 0)
    if isinstance(offset, float) and offset.is_integer():
        offset = int(offset)
    elif isinstance(offset, str) and offset.strip().isdecimal():
        offset = int(offset.strip())
    if type(offset) is not int or offset < 0 or offset > 2**63 - 1:
        raise ToolError("offset must be a non-negative whole number within the supported range")
    return offset


def page_info(offset: int, returned: int, total: int | None) -> dict:
    end = offset + returned
    more = total is not None and end < total
    info = {"offset": offset, "returned": returned, "total": total, "next_offset": end if more else None}
    if more:
        info["page_note"] = (f"Showing matches {offset + 1}–{end} of {total}. Continue with offset {end} "
                             "and the same filters to check the remaining matches.")
    return info


def item_terms(query: str) -> list[str]:
    """Word fragments for item labels. A player asking for bags also wants items named Bag."""
    return [word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word
            for word in query.casefold().split()]


def time_range(args: dict, default_days: int | None) -> tuple[datetime | None, datetime | None]:
    now = datetime.now(UTC)
    default = now - timedelta(days=default_days) if default_days else None
    try:
        start = parse_when(args.get("since"), now, default)
        end = parse_when(args.get("until"), now, now) if args.get("until") else None
    except ValueError as e:
        raise ToolError(str(e)) from None
    if start and end and start >= end:
        raise ToolError("since must be before until")
    return start, end


def cf(char: str) -> str:
    return f"char:={lq(char)}"


def rec(char: str) -> str:
    return f'feed:="wow-recorder" {cf(char)}'


def one_row(st: Store):
    """A reader of one row per store (stores.in_force: every query is a `limit 1`)."""
    return lambda q: st.logs(q, limit=1)


# ---------------------------------------------------------------- the schemas' shared arguments

CHAR = {"type": "string", "description": "Character as Name-Realm. Default: DEFAULT_CHAR, else the one seen last."}

ALT = alt_mod.SCHEMA
SINCE = {"type": "string", "description": "Start of the range: 7d, 36h, 2w, or an ISO date (UTC)."}
UNTIL = {"type": "string", "description": "End of the range, same forms as since. Default: now."}


def lim(default: int, cap: int = 200) -> dict:
    return {"type": "integer", "minimum": 1, "maximum": cap, "description": f"Max rows (default {default})."}


def schema(props: dict, required: tuple = ()) -> dict:
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


# What a tool does to the person's state (the analysis run and kept
# findings, the plans: ANALYSIS_STATE_DIR), for its MCP annotations
# (server._annotations): "" reads only; "counts" only counts the call in an
# open analysis run's coverage (bookkeeping the person never sees as a
# change: annotated read-only, so a client doesn't ask to approve a lookup;
# owner, 2026-11-23); "replaces" can overwrite or drop what is there. Every
# tool says it, and tests/mcp/test_annotations.py runs each one to check.
WRITES = ("", "counts", "replaces")


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    input_schema: dict
    fn: Callable[[Ctx, dict], dict]
    writes: str = ""
    # Reaches outside the server, for the MCP's openWorldHint. None does
    # today: dashboard_refresh reached the host's AI provider until it moved
    # to the client (2026-11-21).
    open_world: bool = False
    # May run as an MCP task (wow_forever_coach.mcp.tasks): its first call for a
    # character builds the analysis workspace, seconds of work.
    task: bool = False
    # Carries `coverage` and `missing` (call): what the answer stood on and
    # what it can't see. None: every tool that only reads. A tool that
    # writes and still answers from the character's play (plan_session)
    # says True.
    footnotes: bool | None = None

    @property
    def says_sources(self) -> bool:
        return (not self.writes) if self.footnotes is None else self.footnotes

    def __post_init__(self):
        if self.writes not in WRITES:
            raise ValueError(f"{self.name}: writes is one of {WRITES}")

    @property
    def read_only(self) -> bool:
        return self.writes in ("", "counts")
