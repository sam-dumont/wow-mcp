"""`wow-stats ui`: the web UI, its JSON API, and the optional ingest endpoint.

Stdlib only. It reads the stores (GETs), answers GETs, and when INGEST is
set up, hands the shipper's NDJSON to the event store (VictoriaLogs, or the
SQLite files: wowstats.eventstore). The answers a plain
open asks for are built once per new data in the background and served as
they are (wowstats.prebuilt); the rest, and all of them before the first
build, are worked out when asked and kept in memory for CACHE_TTL seconds.

Environment (defaults suit deploy/compose):
  VIEW                   full | public. Unset: full on a loopback BIND, else
                         the server refuses to start. One process serves one
                         view, so two deployments of the same image can't
                         leak into each other through a routing mistake.
  EVENTS_STORE           vl (VictoriaLogs at VL_URL, the default) or sqlite:<folder>
                         (one SQLite file per person; wowstats.eventstore)
  VL_URL                 VictoriaLogs with the events (http://victorialogs:9428)
  VL_ARCHIVE_URL         optional second VictoriaLogs holding older days:
                         ranges older than VL_ARCHIVE_AFTER_DAYS (89) are read there
  VM_URL                 VictoriaMetrics with the Battle.net exporter's gauges
                         (empty: no exporter; full view only)
  LOGS_FILTER            LogsQL filter that selects the events (feed:wow-*)
  VL_CONCURRENCY         VictoriaLogs requests at once, all callers together (2)
  DEFAULT_CHAR           character opened first (empty: the latest seen)
  BIND, PORT             127.0.0.1, 8080
  AUTH                   none | basic | proxy | open (docs/install.md, "Logins")
  BASIC_AUTH_USER, BASIC_AUTH_PASSWORD or BASIC_AUTH_PASSWORD_FILE
  INGEST_PASSWORD or INGEST_PASSWORD_FILE, INGEST_USER (wow): turns on
                         POST /ingest for the shipper, with its own login
  PRICE_DAYS             days of Auctionator scans in the prices panel (90)
  MCP_PUBLIC_URL, MCP_*: the MCP endpoint (wowstats.mcp, docs/mcp.md), FastMCP
                         on its own port (MCP_PORT, 8090) in this process; off
                         until MCP_PUBLIC_URL is set (or MCP_AUTH=none on a
                         loopback BIND)
  MODEL3D, MODEL3D_*     the 3D character (wowstats.model3d), full view only;
                         on unless MODEL3D=off
  USERS_URL, ANALYSIS_SHARE_TOKEN_FILE: public view only, with several
                         people: the full view's /users.json, so the live
                         page follows Settings (public page off, hidden
                         characters; wowstats.sitesettings)
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import importlib
import ipaddress
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from datetime import UTC, datetime
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from wowstats import (
    answerdeps,
    bar,
    buildproc,
    dataversions,
    eventstore,
    frozen,
    gearmode,
    guard,
    httpserve,
    insights,
    itemcard,
    itemfacts,
    model3d,
    prebuilt,
    pricehistory,
    redact,
)
from wowstats import gear as gearmod
from wowstats.eventstore import generation_of
from wowstats.stores import SourceError, Store, env_account, iso, parse_t, public_error
from wowstats.views import (  # noqa: F401 - parse_weights: ui.parse_weights
    ConfigError,
    Views,
    no_level,
    parse_weights,
    settings_from_env,
)

# media-src: the manual's clips, from /start/media/ and, on the help page, as
# blob: URLs of the clips it decrypts (wowstats.mcp.helppage).
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; "
       "connect-src 'self'; font-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'; "
       "frame-ancestors 'none'")
# The full page with the 3D character only adds a frame of its own origin:
# /model3d/view, sandboxed under its own policy (wowstats.model3d).
CSP_3D = CSP.replace("frame-ancestors 'none'", "frame-src 'self'; frame-ancestors 'none'")
CHAR_RE = re.compile(r"^[^\x00-\x1f\"\\]{1,64}$")
SPEC_RE = re.compile(r"^[a-z]{1,20}$")
FULL_BLOCK = re.compile(r"<!--full-->.*?<!--/full-->", re.S)
MODEL3D_BLOCK = re.compile(r"<!--model3d-->.*?<!--/model3d-->", re.S)
INGEST_MAX_BYTES = 8 * 1024 * 1024
# Worked out in the request even with a builder (App.cached): the 3D
# viewer's answer, keyed by the model files' stamp, which files arriving move
# without new data, and what it reads while it is built (model3d_answer).
UNHELD = ("model3d:",)
MISS_S = 10  # how long a name the store lacked is answered from memory (App.known)
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/base.css": ("base.css", "text/css; charset=utf-8"),
    "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
    "/items.js": ("items.js", "text/javascript; charset=utf-8"),
}
# The game's item and talent icons (App.icon), full view only: from the
# person's own game client, sent by their shipper (wowstats.clienticons).
ICON_PATH = re.compile(r"/icons/(large|medium)/([a-z0-9][a-z0-9_-]{0,79})\.png")
# The character's picture (wowstats.armory): our own still of its 3D model,
# read from the static site, which the publisher fills.
RENDER_PATH = re.compile(r"^/render/([^/]{1,80})\.webp$")
# /fonts/<name>.woff2: the pages' own fonts (bar.FONTS; OFL, vendored in
# web/fonts): no font CDN, CSP font-src 'self'.
FONTS = {"/" + rel: rel for rel in bar.FONTS}


def static_dir() -> Path:
    if os.environ.get("STATIC_DIR"):
        return Path(os.environ["STATIC_DIR"])
    here = Path(__file__).resolve().parent
    packaged = here / "web"  # the wheel carries web/ inside the package
    return packaged if packaged.is_dir() else here.parent / "web"


def optional(name: str):
    """wowstats.mcp is optional: absent, its routes 404.
    A module that exists but fails to import is a bug, not an absence."""
    try:
        return importlib.import_module(f"wowstats.{name}")
    except ModuleNotFoundError as e:
        if e.name == f"wowstats.{name}":
            return None
        raise


class FullOnly(Exception):
    """An answer the public view doesn't have: the route answers 404."""


def _loopback(bind: str) -> bool:
    try:
        return ipaddress.ip_address(bind).is_loopback
    except ValueError:
        return bind == "localhost"


def _secret(env: dict, name: str) -> str:
    if env.get(f"{name}_FILE"):
        return Path(env[f"{name}_FILE"]).read_text(encoding="utf-8").strip()
    return env.get(name, "")


def _basic(user: str, pw: str) -> bytes:
    return b"Basic " + base64.b64encode(f"{user}:{pw}".encode())


def plan_status(char: str, store, env: dict | None = None, battlenet: list[int] | None = None,
                gear_inputs=None, *, archive=False, gear_key: tuple | None = None) -> dict:
    from wowstats import plan

    return plan.status(dict(os.environ if env is None else env), char or None, store, battlenet=battlenet,
                       gear_inputs=gear_inputs, archive=archive, gear_key=gear_key)


def with_as_of(name: str, fn) -> dict:
    """fn()'s answer with `as_of`: the newest event of the character's
    snapshot it was built from (wowstats.eventcache), the same field the MCP
    answers carry, so the page and the AI can tell they read the same data.
    Left out when no event was read. The public shape drops it (redact)."""
    from wowstats import eventcache

    out, seen = eventcache.computed(fn)
    at = eventcache.as_of(seen, name)
    return {**out, "as_of": at} if at and isinstance(out, dict) else out


def chars_out(rows: list[dict], view: str, hide) -> dict:
    """/api/chars' roster as `view` shows it: the public one without the
    hidden names, cut to what it draws."""
    if view == "full":
        return {"chars": rows}
    return redact.public("chars", {"chars": [c for c in rows if c["char"] not in hide]})


def char_out(d: dict, view: str, render_from: bool, advice) -> dict:
    """The character page's answer as `view` shows it; `advice()` the gear
    advice behind the public doll's badges (None: no badges)."""
    if render_from and isinstance(d.get("gear"), dict):
        # The live view can't know whether the publisher has drawn the
        # still yet: the page asks /render/<char>.webp and keeps the
        # silhouette and the 3D toggle when there is none.
        d = {**d, "gear": {**d["gear"], "render": {"ext": "webp"}}}
    if view == "full":
        return d
    if isinstance(d.get("gear"), dict):
        # The doll's BiS badges (owner, 2026-11-23): the worn slots'
        # standing from the gear advice, cut to rank, percent and label
        # (redact.worn_standing). The advice itself stays full-view only.
        a = advice()
        d = {**d, "gear": {**d["gear"], "standing": redact.worn_standing(a), "badges": redact.worn_badges(a)}}
    return redact.char(d)


def public_timeline(name: str, d: dict) -> dict:
    """The public slider's stops only: the levels with a span of time, from
    the character page's own answer (no events read at all)."""
    return redact.public("timeline", {"char": name, "levels": sorted(insights.windows(d)),
                                      "generated_at": d.get("generated_at")})


def gear_choice(env: dict, name: str, mode: str | None, pvp: bool | None) -> tuple[str, bool]:
    """The gear advice's mode and PvP toggle: the viewer's pick, else what
    is saved for the character (wowstats.gearmode: Leveling when none is).
    A file read, no store."""
    mode = gearmod.mode_key(mode) if mode else gearmode.saved(env, name)
    # The PvP rewards toggle in the key: a pick never serves the other's answer.
    return mode, gearmode.pvp(env, name) if pvp is None else pvp


def gear_key(name: str, spec: str | None, mode: str, pvp: bool) -> str:
    return f"gear:{name}:{spec or ''}:{mode}:{pvp}"


def as_built(answer: dict) -> dict:
    """An answer without the time it was worked out or served at: what a
    key made from it digests (fights_key)."""
    return {k: v for k, v in answer.items() if k not in ("generated_at", "stale", "error", "refreshing", "built_at")}


def fights_key(name: str, history: dict) -> str:
    """The Fights answer's key: the talent history it was worked out from,
    by digest (views.fight_builds keys its own the same way)."""
    digest = hashlib.sha256(json.dumps(as_built(history), sort_keys=True, default=str).encode()).hexdigest()[:16]
    return f"fights:{name}:{digest}"


# The roster's call (prebuilt.LAZY_CALLS): what makes the set's "chars".
CHARS = ("chars", ())


def call_of(key: str) -> tuple | None:
    """The App call that makes a set's key (prebuilt.LAZY_CALLS), as the
    page and the MCP name it when they ask: the parity check works every
    answer of a built set out lazily with it. None for an answer only
    another makes (the missing list's snapshot, an MCP footnote)."""
    if key in ("chars", "api:chars", "prices", "market:api"):
        return {"chars": CHARS, "api:chars": ("api_chars", ()), "prices": ("prices", ()),
                "market:api": ("market", ())}[key]
    if key.startswith("mcp:"):
        rest = key[key.index("]:") + 2:]
        if rest == "roster":
            return ("mcp_roster", ())
        tool, _, char = rest.partition(":")
        return None if tool.startswith("~") else ("mcp_answer", (tool, char))
    kind, _, rest = key.partition(":")
    if kind == "api":
        sub, _, name = rest.partition(":")
        return (f"api_{sub}", (name,)) if sub in ("char", "journal") else None
    if kind in ("char", "journal", "overview", "timeline", "talents", "loot", "dungeons", "people", "meta", "plan",
                "facts"):
        return (kind, (rest,))
    if kind == "fights":
        return ("fights", (rest.rsplit(":", 1)[0],))
    if kind == "snapshot":
        name, _, level = rest.rpartition(":")
        return ("snapshot", (name, int(level)))
    if kind == "news":
        name, _, week = rest.rpartition(":")
        return ("news", (name or None, week or None))
    if kind == "gear":
        name, spec, mode, pvp = rest.rsplit(":", 3)
        return ("gear", (name, spec or None, mode, pvp == "True"))
    return None


class Page:
    """The page's answers as a request has them when a builder makes them
    (prebuilt.BUILDER): each read from the set through a Shelf, shaped for
    the view, with the viewer's choices (the gear mode and PvP toggle, a
    news week) picking the key. It holds the Shelf and the request's facts
    (the view, the settings folder, the hidden names) and nothing else: no
    App, no Views, no store, so a route has no way to work an answer out.
    The same methods as the App's, which an App no builder lists hands out
    instead (App.page: a test, a script)."""

    __slots__ = ("_shelf", "_view", "_env", "_hide", "_render_from", "_variant")

    def __init__(self, shelf: prebuilt.Shelf, view: str, env: dict, hide: frozenset, render_from: bool,
                 variant=None):
        self._shelf, self._view, self._env, self._hide, self._render_from = shelf, view, env, hide, render_from
        # The gear page's other choices, worked out on first request (App.gear_variant), never in the request.
        self._variant = variant

    def _full_only(self) -> None:
        if self._view != "full":
            raise FullOnly()

    def known(self, name: str) -> bool:
        """In the set's roster: a name it lacks is "no events" once the set
        is in, never looked up in the store. While a set is being built, a
        name the set in hand has is known (its page is served the set in
        hand meanwhile), another waits for the new set."""
        if name in self._hide:
            return False
        got = self._shelf.read("chars", CHARS)
        if name in {c.get("char") for c in got["chars"]}:
            return True
        if not got.get("refreshing"):
            return False
        try:
            self._shelf.wait("chars")  # the set being built may have it (a first upload's character, #240)
        except prebuilt.NotBuilt:  # the new set came in meanwhile: its roster says
            return name in {c.get("char") for c in self._shelf.read("chars", CHARS)["chars"]}
        return False

    def chars(self) -> dict:
        return chars_out(self._shelf.read("chars", CHARS)["chars"], self._view, self._hide)

    def api_chars(self) -> dict:
        return self._shelf.read("api:chars", ("api_chars", ())) if self._view == "full" else self.chars()

    def char(self, name: str) -> dict:
        def advice():
            try:
                pvp = gearmode.pvp(self._env, name)
                return self._shelf.read(gear_key(name, None, gearmode.saved(self._env, name), pvp),
                                        ("standing_advice", (name, pvp)))
            except SourceError:
                return None

        return char_out(self._shelf.read(f"char:{name}", ("char", (name,))), self._view, self._render_from, advice)

    def api_char(self, name: str) -> dict:
        if self._view != "full":
            return self.char(name)
        return self._shelf.read(f"api:char:{name}", ("api_char", (name,)))

    def api_journal(self, name: str) -> dict:
        self._full_only()
        return self._shelf.read(f"api:journal:{name}", ("api_journal", (name,)))

    def news(self, name: str | None, week: str | None = None) -> dict:
        """The set holds this week and every week the digest offers; a week
        it doesn't offer is answered as main did (news.digest falls back to
        the newest week): this week's."""
        self._full_only()
        now = self._shelf.read(f"news:{name or ''}:", ("news", (name or None, None)))
        offered = {w.get("week") for w in now.get("weeks") or [] if isinstance(w, dict)}
        if not week or week not in offered:
            return now
        return self._shelf.read(f"news:{name or ''}:{week}", ("news", (name or None, week)))

    def gear(self, name: str, spec: str | None, mode: str | None = None, pvp: bool | None = None) -> dict:
        """The saved choice's advice from the set; another spec, mode or PvP
        toggle is worked out on its first request and kept until the next
        data version (prebuilt.Prebuilt.variant): "Working this view out"
        until it is in."""
        self._full_only()
        mode, pvp = gear_choice(self._env, name, mode, pvp)
        key = gear_key(name, spec, mode, pvp)
        try:
            return self._shelf.read(key, ("gear", (name, spec, mode, pvp)))
        except (prebuilt.NotBuilt, prebuilt.Rebuilding):
            if self._shelf.lazy:
                raise  # worked out as any answer of a lazy set: no variant beside it
            # In no set: never made by a build (a choice just saved is, by
            # the next one; this request doesn't wait minutes for it). The
            # first build under way too: a click waited for the whole build
            # (122 s on the demo with 20 accounts building, #752); the view
            # is worked out ahead of it (wowstats.priority).
            if self._variant is None or self._shelf.held(key) is not None or not self.known(name):
                raise
            return self._variant(key, name, spec, mode, pvp)

    def timeline(self, name: str) -> dict:
        if self._view == "full":
            return self._shelf.read(f"timeline:{name}", ("timeline", (name,)))
        return public_timeline(name, self._shelf.read(f"char:{name}", ("char", (name,))))

    def snapshot(self, name: str, level: int) -> dict:
        """Built for each level of the timeline; another has no record."""
        tl = self.timeline(name)
        if level not in (tl.get("levels") or []):
            d = {**no_level(name, level), "generated_at": tl.get("generated_at")}
        else:
            d = self._shelf.read(f"snapshot:{name}:{level}", ("snapshot", (name, level)))
        return d if self._view == "full" else redact.public("snapshot", d)

    def talents(self, name: str) -> dict:
        return self._shelf.read(f"talents:{name}", ("talents", (name,)))

    def fights(self, name: str) -> dict:
        """Read with the talent history the set was built with (App.fights)."""
        self._full_only()
        return self._shelf.read(fights_key(name, self.talents(name)), ("fights", (name,)))

    def _full(self, kind: str, name: str) -> dict:
        self._full_only()
        return self._shelf.read(f"{kind}:{name}", (kind, (name,)))

    def overview(self, name: str) -> dict:
        return self._full("overview", name)

    def loot(self, name: str) -> dict:
        return self._full("loot", name)

    def dungeons(self, name: str) -> dict:
        return self._full("dungeons", name)

    def meta(self, name: str) -> dict:
        return self._full("meta", name)

    def people(self, name: str) -> dict:
        return self._full("people", name)

    def plan(self, name: str) -> dict:
        return self._full("plan", name)

    def market(self) -> dict:
        self._full_only()
        return self._shelf.read("market:api", ("market", ()))

    def prices(self) -> dict:
        self._full_only()
        return self._shelf.read("prices", ("prices", ()))


class App:
    """Everything one server process needs, read from the environment once."""

    def __init__(self, env: dict | None = None, store: Store | None = None, *, mcp_only: bool = False):
        env = dict(os.environ if env is None else env)
        self.env = env
        self.bind = env.get("BIND", "127.0.0.1")
        self.port = int(env.get("PORT", "8080"))
        # Where the character's picture comes from: the static site, whose
        # bundles hold the publisher's still of the 3D model (wowstats.armory).
        # Empty: no picture, the page shows the 3D toggle.
        self.render_from = env.get("RENDER_FROM", "").strip()
        from wowstats import armory

        armory.forget_blizzard_cache(env)  # 0.7.0-rc.4 and older: Blizzard's renders, never shown again
        # With several people: () -> (the person's site host, their /zogzog/
        # key), set by wowstats.tenancy and read at each request (a new link
        # changes the key).
        self.render_site = None
        self.zogzog_path = env.get("ZOGZOG_PATH", "/zogzog/").strip()
        loopback = _loopback(self.bind)

        view = env.get("VIEW", "").strip().lower()
        if not view:
            if not loopback:
                raise ConfigError(f"BIND={self.bind} is not a loopback address and VIEW is unset: set VIEW=public "
                                  "(anonymous visitors) or VIEW=full (behind a login).")
            view = "full"
        if view not in ("full", "public"):
            raise ConfigError(f"VIEW={view}: use full or public.")
        self.view = view

        mode = env.get("AUTH", "").strip().lower() or ("none" if loopback else "")
        if mode == "":
            raise ConfigError(f"BIND={self.bind} is not a loopback address and AUTH is unset: set AUTH=basic or "
                              "AUTH=proxy (or AUTH=none with BIND=127.0.0.1, AUTH=open when the port is "
                              "published on 127.0.0.1 only or the view is public).")
        if mode == "none" and not loopback:
            raise ConfigError(f"AUTH=none on BIND={self.bind}: anyone who reaches this port would see the stats. "
                              "Bind to 127.0.0.1, or set AUTH=basic, AUTH=proxy, or AUTH=open on purpose.")
        self.auth_expected: bytes | None = None
        if mode == "basic":
            user, pw = env.get("BASIC_AUTH_USER", ""), _secret(env, "BASIC_AUTH_PASSWORD")
            if not user or len(pw) < 12:
                raise ConfigError("AUTH=basic needs BASIC_AUTH_USER and a BASIC_AUTH_PASSWORD (or _FILE) "
                                  "of 12+ characters.")
            self.auth_expected = _basic(user, pw)
        elif mode not in ("none", "proxy", "open"):
            raise ConfigError(f"AUTH={mode}: use none, basic, proxy or open.")
        self.auth_mode = mode
        # Fail closed whatever is in front (wowstats.guard): no open door off
        # loopback by accident, a proxy header only from the proxy, and only
        # the hosts this server is reached by.
        try:
            if mode == "open":
                guard.check_open(env, self.bind)
                if self.view == "full" and (env.get("ALLOW_OPEN") or "").strip().lower() not in guard.TRUE:
                    guard.check_open_hosts(env)
            self.proxy = guard.ProxyTrust(env) if mode == "proxy" else None
        except guard.GuardError as e:
            raise ConfigError(str(e.code)) from None
        self.hosts = guard.Hosts(env)
        self.open_on_purpose = (env.get("ALLOW_OPEN") or "").strip().lower() in guard.TRUE

        ingest_pw = _secret(env, "INGEST_PASSWORD")
        self.ingest_expected: bytes | None = None
        if ingest_pw:
            if len(ingest_pw) < 12:
                raise ConfigError("INGEST_PASSWORD (or _FILE) needs 12+ characters.")
            self.ingest_expected = _basic(env.get("INGEST_USER", "wow"), ingest_pw)
        from wowstats import ingest
        from wowstats.analysis import copies, drive

        try:  # a wrong number stops the start, not the first upload or analysis call
            # One gate for the process: with several people every upload
            # comes through this (the root) App's handler.
            self.uploads = ingest.Gate(env.get("INGEST_CONCURRENCY"), env.get("INGEST_WAIT_S"))
            drive.read_limits(env)
            copies.cap(env)
        except ValueError as e:
            raise ConfigError(str(e)) from None

        try:
            events = eventstore.events_location(env)
        except ValueError as e:
            raise ConfigError(str(e)) from None
        if eventstore.is_sqlite(events) and (env.get("VL_ARCHIVE_URL") or "").strip():
            raise ConfigError("VL_ARCHIVE_URL is VictoriaLogs' archive of older days: with EVENTS_STORE=sqlite:... "
                              "every day stays in the SQLite files. Unset it.")
        self.store = store or Store(
            events, env.get("VL_ARCHIVE_URL", ""),
            env.get("VM_URL", "") if view == "full" else "",  # the live public view: no market, no 3D
            env.get("LOGS_FILTER", "feed:wow-*"), int(env.get("VL_ARCHIVE_AFTER_DAYS", "89")),
            profile_vm_url=env.get("VM_URL", ""),  # the profile: allowed in public (stores.py)
            account_id=env_account(env))
        self.settings = settings_from_env(env, view)
        self.views = Views(self.store, self.settings)
        # The person's Settings (public page on or off, hidden characters) for
        # the live public view, from the full view's share port; None: one
        # person, no Settings, everything shown (wowstats.sitesettings).
        self.page_settings = None
        if view == "public":
            from wowstats import sitesettings

            self.page_settings = sitesettings.live(env, env_account(env))
        self.cache_ttl = int(env.get("CACHE_TTL", "45"))
        door = env.get("FULL_DOOR_PATH", "/full/").strip().strip("/")
        self.door = f"/{door}/" if door else ""
        self.static = static_dir()
        full = view == "full"
        self.mcp = self._mcp(env) if full else None
        # The play analysis (wowstats.analysis): the full view reads its kept
        # state; the nightly recheck starts from main().
        self.analysis_env = {k: v for k, v in env.items() if k.startswith("ANALYSIS_")} if full else {}
        self._nudges: dict[str, tuple[float, dict | None]] = {}  # nudge(): name -> (when, answer)
        self._misses: dict[str, tuple] = {}  # known(): a name the store lacked -> (data mark, upload generation)
        # Never in the public view: its routes don't exist there, its markup
        # is stripped and the page's CSP stays the strict one.
        on = env.get("MODEL3D", "on").strip().lower() not in ("off", "0", "false", "no")
        self.model3d = model3d.Model3D(env, self.static) if full and on else None
        # The game files the person's shipper sends for the 3D view
        # (wowstats.assets): theirs only, with the 3D view only. The shipper
        # is asked for what this person's characters' recipes name.
        from wowstats import assets

        self.assets = assets.Assets(env, self.model3d.cache) if self.model3d is not None else None
        if self.model3d is not None:
            self.model3d.assets = self.assets
            self.assets.wanted = self.model3d_wanted
        # The item and talent icons, from the same shipper and the same
        # store (wowstats.clienticons): the person's own game client.
        from wowstats import clienticons

        store = self.assets.store if self.assets is not None else None
        self.icons = clienticons.Icons(store, clienticons.folder(store)) if store is not None else None
        if self.icons is not None:
            self.assets.icons_wanted = self.icons.wanted
        # The facts of the items the reference lacks, from the person's own
        # game client (wowstats.itemfacts): read for their answers only.
        self.item_facts = itemfacts.for_env(env)
        # Plausible on every page of the full view too (owner, 2026-11-20):
        # the same PLAUSIBLE_DOMAIN as the static sites, so every wow host
        # counts into one Plausible site, told apart by hostname. Checked
        # now, so a bad value stops the server at start.
        self.stats = None
        if full:
            from wowstats import publish

            self.stats = publish.analytics(env)
        self.env = env
        self._cache: dict[str, tuple[float, dict, int]] = {}  # key -> (when, answer, write generation)
        # key -> [lock, users]: only keys being built (review 0.6.0, S5).
        self._locks: dict[str, list] = {}
        self._guard = threading.Lock()
        # The answers built once per new data (wowstats.prebuilt); the thread
        # building them records into its own dict (page_answers).
        self.mcp_only = mcp_only
        self.mcp_context = (lambda: self.mcp.ctx) if self.mcp else None
        if self.mcp:
            self.mcp.ctx.prepared = self.read_mcp
            # None unless the builders run in other processes (wowstats.buildproc).
            self.mcp.ctx.remote = buildproc.remote(None, getattr(self.store, "account_id", 0) or 0)
        self.prebuilt = prebuilt.for_app(self)
        # The level slider's finished levels, kept across builds and restarts (wowstats.frozen).
        fp = self.prebuilt.path()
        self.frozen = frozen.Frozen(fp.with_name(fp.name.replace("answers-", "frozen-", 1)) if fp else None)
        # Every item's price history (wowstats.pricehistory): read after a build when a new scan came in.
        self.price_history = pricehistory.Store()
        if self.analysis_env.get("ANALYSIS_STATE_DIR"):
            # The analysis reads its fact pack from this set (App.facts).
            prebuilt.register(self.analysis_env["ANALYSIS_STATE_DIR"], self.prebuilt)
        self._building = threading.local()
        self._unheld = threading.local()  # model3d_answer: its reads never wait for a rebuild

    def _mcp(self, env: dict):
        """The MCP endpoint's settings, checked now so a bad one stops the
        server at start rather than later; main() starts it on its own port.
        Off until MCP_PUBLIC_URL says where clients reach it."""
        mod = optional("mcp")
        if mod is None:
            return None
        try:
            ep = mod.endpoint(env, self.bind)
        except SystemExit as e:
            raise ConfigError(str(e.code)) from None
        if ep is not None:
            ep.ctx.title = self.title  # character_summary's title: the page's own
        return ep

    def page(self):
        """What a request reads the page's answers from: with a builder
        (prebuilt.BUILDER, every server), a Page over the set, which can't
        work one out; without one (a test's App, a script), this App, which
        works each out when asked."""
        if not self.prebuilt.watched:
            return self
        shelf = prebuilt.Shelf(self.prebuilt, keep_while_rebuilding=True)
        return Page(shelf, self.view, self.env, self.hidden(), bool(self.render_from), self.gear_variant)

    def gear_variant(self, key: str, name: str, spec: str | None, mode: str, pvp: bool) -> dict:
        """A gear choice the set doesn't hold, worked out off the request
        (prebuilt.Prebuilt.variant) the way the build works its answers
        out: the same route method, its inputs recorded."""
        def work():
            self._building.answers, self._building.deps = {}, {}
            try:
                self.gear(name, spec, mode, pvp)
                return self._building.answers[key], self._building.deps.get(key) or {}
            finally:
                self._building.answers = self._building.deps = None

        return self.prebuilt.variant(key, work, ("gear_variant", (key, name, spec, mode, pvp)))

    def price_history_answer(self, q: str, item: str) -> dict:
        """/api/price-history's answer from the price history this process keeps (where the set is built):
        a search for `q`, else `item`'s history. ValueError: not an item key."""
        ph = self.price_history
        if q:
            return {"items": ph.search(q)}
        got = ph.history(item)
        if got is None:
            return {"item_key": item, "houses": [], "note": "not in the scans read so far" if ph.mark else
                    "the price history is still being read: try again in a minute"}
        return got

    # ------------------------------------------------------------ cache

    def cached(self, key: str, fn):
        """The prebuilt answer when there is one (wowstats.prebuilt). Else
        fresh for cache_ttl seconds; one refresh at a time per key; a failed
        refresh serves the last good answer, marked stale."""
        # Worked out with this person's item facts (wowstats.itemfacts), never another's.
        fn = self._with_facts(fn)
        building = getattr(self._building, "answers", None)
        if building is not None:  # the builder's own thread: worked out now, once per build
            deps = getattr(self._building, "deps", None)
            if deps is None:
                deps = self._building.deps = {}
            if key not in building:
                # What it reads goes with it (wowstats.answerdeps): only a
                # change to one of those makes it stale.
                gen = self.generation()
                with answerdeps.capturing() as got, prebuilt.timed(key):
                    value = {**fn(), "generated_at": iso(datetime.now(UTC))}
                if not any(t.startswith(("ev:", "val:")) for t in got):
                    # No read of the events recorded (a store that answers by
                    # itself, as tests' do): counted as reading all of them,
                    # so an upload never leaves it served unseen (#239).
                    loc = getattr(self.store, "vl_url", None)
                    if isinstance(loc, str):
                        got[answerdeps.events_token(loc, getattr(self.store, "account_id", 0) or 0, "*")] = str(gen)
                deps[key] = dict(got)
                building[key] = value
            else:  # an answer read by another: the reader read its inputs too
                answerdeps.replay(deps.get(key))
            return building[key]
        hit = self.prebuilt.get(key)
        if hit is not None:
            return prebuilt.on_top(key, hit)  # the clock's part, at this request's time
        if self.prebuilt.watched and not key.startswith(UNHELD) and not getattr(self._unheld, "on", False):
            # A builder makes this App's answers: a request only reads them
            # (owner, 2026-12-01: "every time data is sent: we recompute, AND
            # ONLY SERVE STATIC DATA"). No set yet, or one being built: the
            # placeholder (503); not in a finished set: an error naming it.
            self.prebuilt.miss(key)
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self.cache_ttl and hit[2] == self.generation():
            return prebuilt.on_top(key, hit[1])
        # One lock per key in flight, dropped with its last user: a fixed
        # array of locks would deadlock a build that asks for another key.
        with self._guard:
            entry = self._locks.setdefault(key, [threading.Lock(), 0])
            entry[1] += 1
        try:
            return self._build(key, fn, entry[0])
        finally:
            with self._guard:
                entry[1] -= 1
                if entry[1] == 0:
                    self._locks.pop(key, None)

    def _with_facts(self, fn):
        def run():
            with itemfacts.using(self.item_facts.facts()):
                return fn()

        return run

    def icon(self, name: str, size: str) -> bytes | None:
        """An item or talent icon: the hosted demo's store's (client JPEGs,
        tools/fixtures/demo_icons.py), else the PNG made from the person's
        own client file (wowstats.clienticons). None until it's here."""
        from wowstats.upstream import cached_icon

        store = self.assets.store if self.assets is not None else None
        root = getattr(store, "icon_root", lambda: None)()
        if root is not None:
            return cached_icon(root, size, name)
        return self.icons.get(name, size) if self.icons is not None else None

    def item_cards(self, ids) -> dict[str, dict]:
        """The tooltip cards of `ids` (wowstats.itemcard), and for an item the
        catalog has no card for, or a card without stats, this person's item
        facts (wowstats.itemfacts): the catalog's card wins field by field."""
        cat = itemcard.shared()
        cards = cat.many(ids)
        facts = self.item_facts.facts()
        if not facts:
            return cards
        for i in ids:
            if str(i) in cards and (cards[str(i)].get("w") or cards[str(i)].get("g")):
                continue
            got = facts.card(i, getattr(cat, "icon_files", None), getattr(cat, "subclasses", None))
            if got:
                cards[str(i)] = {**got, **cards.get(str(i), {})}
        return cards

    def generation(self) -> int:
        """The events' write generation (wowstats.eventstore): an answer
        built at another one predates an upload this process took, and
        is out of date however young (a character ingested for the first
        time was "no events for X" for CACHE_TTL, testing #239)."""
        return generation_of(self.store)

    def _build(self, key: str, fn, lock: threading.Lock):
        with lock:
            gen = self.generation()  # before the read: an upload during it makes the next ask build again
            hit = self._cache.get(key)
            if hit and time.time() - hit[0] < self.cache_ttl and hit[2] == gen:
                return prebuilt.on_top(key, hit[1])
            try:
                value = fn()
            except SourceError as e:
                if hit:
                    # Nothing from the key in the log: it can hold the 3D
                    # view's sex (CodeQL py/clear-text-logging, PR #8).
                    return {**prebuilt.on_top(key, hit[1]), "stale": True, "error": public_error(e, "a cached answer")}
                raise
            value = {**value, "generated_at": iso(datetime.now(UTC))}
            self._cache[key] = (time.time(), value, gen)
            if len(self._cache) > 64:  # a few characters at most; never grows unbounded
                oldest = min(self._cache, key=lambda k: self._cache[k][0])
                self._cache.pop(oldest, None)
            # Worked out now, but from inputs that may be older: the
            # planner's are kept up to plan.CACHE_S (120 s), shared by every
            # App in the process. The clock's part at this request's time, as
            # for a kept answer, so one instant gives one rested XP whichever
            # path served it (a step between a build and a request: 2625 kept
            # against 2622 worked out, the 0.14.0 release run).
            return prebuilt.on_top(key, value)

    # ------------------------------------------------------------ data, already shaped for this view

    def features(self) -> dict:
        full = self.view == "full"
        feats = {"view": self.view, "players": full, "gold": full, "market": full, "prices": full,
                 "debug": full, "mcp": bool(self.mcp), "journal": full, "people": full,
                 "loot": full, "analysis": bool(self.analysis_env.get("ANALYSIS_STATE_DIR")),
                 "plan": full,
                 # Each outside source's version as the bundled files record
                 # it (wowstats.dataversions), public: nothing about a person.
                 **dataversions.status()}
        return feats if full else redact.public("config", feats)

    def nudge(self, name: str) -> dict | None:
        """The full view's "refresh it yourself" card (wowstats.analysis.auto,
        Service.nudge): the character's play since its last analysis, near
        the server's own refresh. None without a state folder, or when the
        timer can't be read (the card is a nudge, never an error)."""
        if not self.analysis_env.get("ANALYSIS_STATE_DIR"):
            return None
        from wowstats.analysis import auto

        hit = self._nudges.get(name)
        if hit is not None and time.time() - hit[0] < 60:  # one store read a minute per character
            return hit[1]
        try:
            n = auto.service().nudge(self.env, char=name)
        except Exception:  # noqa: BLE001 - the store down: no card
            n = None
        if len(self._nudges) > 32:
            self._nudges.clear()
        self._nudges[name] = (time.time(), n)
        return n

    def analysis_age(self, name: str) -> dict | None:
        """How old the character's analysis is (wowstats.analysis.auto,
        Service.age): the full view's out-of-date mark."""
        from wowstats.analysis import auto

        return auto.service().age(self.env, name)

    def analysis_status(self, name: str) -> dict:
        """Where the character's analysis stands and the ways to refresh it
        (auto.Service.freshness): the full view's line and its button, the
        MCP's `analysis_status`. A read that failed is said in it."""
        from wowstats.analysis import auto

        return auto.service().freshness(self.env, name)

    def public_off(self) -> bool:
        """The person turned their public page off in Settings (public view only)."""
        return self.page_settings is not None and not self.page_settings.get().public

    def hidden(self) -> frozenset:
        """The characters this view never shows: the public view's hidden list."""
        return self.page_settings.get().hide_public if self.page_settings is not None else frozenset()

    def chars(self) -> dict:
        rows = self.cached("chars", lambda: {"chars": self.views.chars()})["chars"]
        if not rows:
            # A store with nothing yet (a fresh install, the demo before its
            # seed): ask again next time instead of showing no one for CACHE_TTL.
            self._cache.pop("chars", None)
        return chars_out(rows, self.view, self.hidden())

    @staticmethod
    def valid_char(name: str) -> bool:
        return bool(CHAR_RE.match(name))

    def known(self, name: str) -> bool:
        """Whether `name` is one of this view's characters. An answer that
        asks depends on that, not on every character's newest row (#752)."""
        gen = answerdeps.value_mark(self.store)
        with answerdeps.apart():
            got = self._known(name)
        answerdeps.note_value("known", name, got, gen)
        return got

    @staticmethod
    def _other_levels(rows: list[dict], name: str | None) -> list:
        return [c.get("level") for c in rows if c.get("char") != name]

    def _missing_snapshot(self) -> dict:
        from wowstats import missing

        return missing.snapshot(lambda q: self.views.vl(f"{self.views.stream} {q}"))

    def value_now(self, name: str, arg: str, memo: dict):
        """A value an answer read (answerdeps.note_value), as the store says
        it now: the builder's check after a write (prebuilt._moved). Each
        account-wide read once per check (`memo`)."""
        from wowstats import missing
        from wowstats.mcp import tools

        def once(key, fn):
            if key not in memo:
                memo[key] = fn()
            return memo[key]

        if name == "snap":
            ctx = self.mcp_context()
            return tools.snap_part(once("_mcp_snap", lambda: missing.snapshot(ctx.store.logs)), arg)
        if name == "psnap":
            return tools.snap_part(once("_page_snap", self._missing_snapshot), arg)
        if name == "others":
            return once(("_others", arg), lambda: tools.other_characters(self.mcp_context(), arg, note=False))
        rows = once("_chars", self.views.chars)
        if name == "aliases":
            return sorted(self.views._aliases.get(arg) or [])
        if name == "levels":
            return self._other_levels(chars_out(rows, self.view, self.hidden())["chars"], arg or None)
        if name == "known":
            return arg not in self.hidden() and arg in {c["char"] for c in rows}
        raise LookupError(name)

    def _known(self, name: str) -> bool:
        if name in self.hidden():
            return False
        if self.prebuilt.rebuilding() is not None:
            # A name the set in hand has answers as now (the talent history,
            # the analysis: per request); another is looked up in the roster,
            # which isn't held: a first upload's character (#240) is known,
            # and its page waits for the new set.
            old = (self.prebuilt.answers or {}).get("chars") or {}
            if name in {c.get("char") for c in old.get("chars") or []}:
                return True
            return name in {c["char"] for c in self.cached("chars", lambda: {"chars": self.views.chars()})["chars"]}
        if name in {c["char"] for c in self.cached("chars", lambda: {"chars": self.views.chars()})["chars"]}:
            return True
        # A set built while the last uploads weren't searchable yet misses
        # their characters until the next build (the image smoke's 7th demo
        # character, 404 for 120 s): a name it lacks is asked of the store.
        # A name the store lacks too is remembered for MISS_S, or until an
        # upload or a build moves (a read costs 2.6 s on SQLite): a
        # character that lands meanwhile is found within MISS_S.
        if self.prebuilt.get("chars") is None:
            return False
        at = (self.prebuilt.mark, self.generation())
        miss = self._misses.get(name)
        if miss and miss[0] == at and time.monotonic() - miss[1] < MISS_S:
            return False
        if name in {c["char"] for c in self.views.chars()}:
            return True
        if len(self._misses) > 256:
            self._misses.clear()
        self._misses[name] = (at, time.monotonic())
        return False

    def render(self, name: str) -> bytes | None:
        """The picture of a known character (/render/<char>.webp): the
        publisher's still of its 3D model, from the static site."""
        from wowstats import armory

        if not self.render_from or not self.known(name):
            return None
        host, key = self.render_site() if self.render_site else ("", None)
        return armory.from_site(self.render_from, name, host=host, key=key, zogzog=self.zogzog_path)

    # The public view answers char, timeline and snapshot only (redact.PUBLIC);
    # journal, overview, gear advice and people are full-view answers.

    def char(self, name: str) -> dict:
        d = self.cached(f"char:{name}", lambda: with_as_of(name, lambda: self.views.char(name)))
        return char_out(d, self.view, bool(self.render_from), lambda: self.worn_advice(name))

    def worn_advice(self, name: str) -> dict | None:
        """The gear advice behind the public doll's badges; None when it
        can't be read (a store down): the card shows without badges."""
        try:
            return self.standing_advice(name, gearmode.pvp(self.env, name))
        except SourceError:
            return None

    def standing_advice(self, name: str, pvp: bool) -> dict:
        """The public doll's badges use the same endgame preference as the gear page."""
        mode = gearmode.saved(self.env, name)
        return self.cached(gear_key(name, None, mode, pvp), lambda: self.views.gear(name, None, mode, pvp))

    def missing(self, name: str) -> list[dict]:
        """What name's pages can't show yet and the fix (wowstats.missing);
        full view only: the static sites leave it out (no tier lists it)."""
        from wowstats import missing
        from wowstats.mcp import tools

        gen = answerdeps.value_mark(self.store)
        with answerdeps.apart():  # every character's rows: the answer depends on its own part (snap_part)
            snap = self.cached("missing", self._missing_snapshot)
        answerdeps.note_value("psnap", name, tools.snap_part(snap, name), gen)
        return missing.for_char(snap, name)

    def coverage(self, name: str) -> dict:
        """What name's answers stood on (wowstats.coverage): the missing
        list's snapshot with its times, the journal's Recorder gaps and the
        Battle.net read; full view only, like `missing`."""
        from wowstats import coverage
        from wowstats.mcp import tools

        try:
            gen = answerdeps.value_mark(self.store)
            with answerdeps.apart():  # every character's rows: the answer depends on its own part (snap_part)
                snap = self.cached("missing", self._missing_snapshot)
            answerdeps.note_value("psnap", name, tools.snap_part(snap, name), gen)
        except SourceError:
            return coverage.unknown()
        try:
            gaps = self.journal(name).get("recorder_gaps")
        except SourceError:
            gaps = None
        try:
            parts = coverage.read_parts(self.views.q, self.views.char_filter(name))
        except SourceError:
            parts = {}
        try:  # the page's own splits and level: no read of its own
            d = self.char(name)
            splits = coverage.polestar_gaps([lv["level"] for lv in d.get("levels") or []],
                                            (d.get("header") or {}).get("level"))
        except SourceError:
            splits = None
        return coverage.with_parts(coverage.build(snap, name, gaps, coverage.bnet_of(self.store, name), splits),
                                   parts)

    def journal(self, name: str) -> dict:
        self._full_only()
        return self.cached(f"journal:{name}", lambda: self.views.journal(name))

    def overview(self, name: str) -> dict:
        self._full_only()

        def build() -> dict:
            panel = {}
            with contextlib.suppress(SourceError):
                panel = self.dungeons(name)
            return self.views.overview(name, dungeon_panel=panel)

        return self.cached(f"overview:{name}", build)

    def timeline(self, name: str) -> dict:
        if self.view == "full":
            return self.cached(f"timeline:{name}", lambda: self.views.timeline(name))
        d = self.cached(f"char:{name}", lambda: with_as_of(name, lambda: self.views.char(name)))
        return public_timeline(name, d)

    def snapshot(self, name: str, level: int) -> dict:
        d = self.cached(f"snapshot:{name}:{level}", lambda: self._snapshot(name, level))
        return d if self.view == "full" else redact.public("snapshot", d)

    def frozen_key(self, name: str, level: int) -> str | None:
        """A finished level's key in the kept snapshots (wowstats.frozen), None for the level in play."""
        span = self.views.finished_span(name, level)
        if span is None:
            return None
        return frozen.key_of(self.prebuilt.version(), self.facts_mark(), span[:2], span[2])

    def is_frozen(self, name: str, level: int) -> bool:
        key = self.frozen_key(name, level)
        return key is not None and self.frozen.get(name, level, key, count=False) is not None

    def _snapshot(self, name: str, level: int) -> dict:
        """Views.snapshot, a finished level's once (wowstats.frozen): kept
        while nothing up to its last second moved."""
        key = self.frozen_key(name, level)
        if key is not None:
            got = self.frozen.get(name, level, key)
            if got is not None:
                _, wins, _, _, _ = self.views.snapshot_inputs(name)
                return {**got, "levels": sorted(wins)}
        d = self.views.snapshot(name, level)
        if key is not None and d.get("available"):
            self.frozen.put(name, level, key, d)
        return d

    def facts_mark(self) -> str:
        """The person's item facts and suffix tables, as data_mark says them."""
        f = self.item_facts.facts()
        facts = f"{len(f.items)}:{len(f.budget)}:{sum(int(v.get('h') or 0) for v in f.items.values())}"
        from wowstats import itemcard, items, itemsuffix, talents, upstream
        from wowstats.analysis import kb

        # wago.tools' tables on disk, where they come beside the requests (upstream.fetch_later): an answer
        # made before one came is made again. Elsewhere the caller fetched them before answering.
        if os.environ.get(upstream.LATER_ENV) == "1":
            catalogs = (items.shared(), itemcard.shared(), talents.shared())
            facts += ":tables-" + upstream.tables_mark([*(getattr(c, "file", None) for c in catalogs),
                                                        kb.game_cache(self.env)])

        if suffix_build := itemsuffix.mark(self.env):
            facts += f":suffixes-{suffix_build}"
        return facts

    def talents(self, name: str) -> dict:
        """/api/talents: the talent history as the set keeps it (talents:<name>,
        built by the builder, again when Battle.net's talent reads move:
        data_mark; outside the prepared tables, gone with the set). An App no
        builder lists works it out when asked."""
        if self.prebuilt.watched or getattr(self._building, "answers", None) is not None:
            return self.cached(f"talents:{name}", lambda: self.talent_history(name))
        return self.talent_history(name)

    def fights(self, name: str) -> dict:
        """The Fights block (Views.fights), with the build in force at each
        fight from the talent history. Built by the builder: the history is
        one of the set's answers too (talents:<name>, outside the prepared
        tables, gone with the set, built again when Battle.net reads the
        talents: data_mark), and a request reads both (Page.fights). An App
        no builder lists reads the history when asked, as /api/talents.
        Full view only: no bundle carries it."""
        self._full_only()
        history = as_built(self.talents(name))
        return self.cached(fights_key(name, history), lambda: self.views.fights(name, history))

    def facts(self, name: str) -> dict:
        """The play analysis' fact pack of the character and its hash
        (analysis.lanes.build), built with the page's answers once per data
        change and stored in the set (prebuilt.facts_key): a run and the
        server's runner read it (prebuilt.facts), never work it out. Full
        view with the analysis on only: no page shows it."""
        self._full_only()
        if not self.analysis_env.get("ANALYSIS_STATE_DIR"):
            raise FullOnly
        from wowstats.analysis import lanes

        key = prebuilt.facts_key(name)
        # A build after a kept analysis, a plan or an upload starts with the
        # set in hand's facts while what they read holds (prebuilt's carry).

        def build() -> dict:
            try:
                out = lanes.build(self.env, name, self.store)
            except Exception as e:
                # Said where the run waits on them: its last try and /admin (prebuilt.facts).
                self.prebuilt.fact_errors[key] = f"{type(e).__name__}: {e}"[:300]
                raise
            self.prebuilt.fact_errors.pop(key, None)
            return out

        return self.cached(key, build)

    def loot(self, name: str) -> dict:
        self._full_only()
        return self.cached(f"loot:{name}", lambda: self.views.loot(name))

    def bnet_worn(self, name: str) -> list[int]:
        """What Battle.net says the character wears now (item ids), read live
        for the planner's quest answer (wowstats.quests.with_battlenet)."""
        from wowstats import gear, quests

        return quests.worn_ids(gear.armory_worn(self.store, name))

    def dungeons(self, name: str) -> dict:
        """The Dungeons panel (wowstats.plan.dungeonview), from the planner's
        inputs: what each dungeon holds for the character."""
        self._full_only()

        def build() -> dict:
            from wowstats import plan
            from wowstats.plan import dungeonview

            try:
                # Scored from the doll's own inputs: one BiS share per slot.
                inp = plan.inputs(self.env, name, self.store, battlenet=self.bnet_worn(name),
                                  gear_inputs=lambda: self.views.gear_inputs(name),
                                  gear_key=self.views.inputs_key(name))
            except LookupError as e:
                return {"char": name, "available": False, "why": str(e)}
            panel = insights.with_parties(dungeonview.build(inp),
                                          insights.dungeon_runs(self.views.q, self.views.char_filter(name)))
            return {**panel, "available": True}

        return self.cached(f"dungeons:{name}", build)

    def gear(self, name: str, spec: str | None, mode: str | None = None, pvp: bool | None = None) -> dict:
        """The gear advice in `mode`, else in the mode saved for the
        character (wowstats.gearmode: Leveling when none is)."""
        self._full_only()
        mode, pvp = gear_choice(self.env, name, mode, pvp)
        return self.cached(gear_key(name, spec, mode, pvp), lambda: self.views.gear(name, spec, mode, pvp))

    def save_gear_mode(self, name: str, mode: str) -> str:
        """The gear page's picker: keep the character's mode on the server
        (wowstats.gearmode). The class meta reads the gear in that mode, so
        its answer is worked out again."""
        self._full_only()
        kept = gearmode.save(self.env, name, mode)
        self.prebuilt.changed()
        return kept

    def save_gear_pvp(self, name: str, on: bool) -> bool:
        """The gear page's PvP rewards toggle (wowstats.gearmode). Every
        answer that ranks gear reads it (the Overview's moves, the
        Dungeons panel, the plan, the meta), so those are built again; until
        then they are the placeholder, never the other toggle's answer. The
        gear page's own answers are in the set for both toggles."""
        self._full_only()
        kept = gearmode.save_pvp(self.env, name, on)
        with self._guard:
            for k in [k for k in self._cache if k.endswith(f":{name}") or f":{name}:" in k]:
                self._cache.pop(k, None)
        self.prebuilt.changed()  # the answers it shapes wait for the rebuild (prebuilt.CHOICE)
        return kept

    def meta(self, name: str) -> dict:
        """The class's meta and the character's adherence (wowstats.classmeta),
        from the page's own char and gear answers; full view only."""
        self._full_only()
        return self.cached(f"meta:{name}",
                           lambda: self.views.meta(name, self.char(name), self.gear(name, None), cite=True,
                                                   cov=self.coverage(name)))

    def talent_history(self, name: str, live: bool = True) -> dict:
        """The talent history (wowstats.views): every stored source, and with
        `live` Battle.net's last 3 weeks from vm-wow, worked out now. The
        builder keeps it in the set (talents, read by /api/talents and keyed
        on by fights); an App no builder lists, and the copy's warm-up
        (warm), call it directly. Every view has it (owner, 2026-11-30: the
        published pages follow the private page's chain): the public one cut
        down to what its section draws (redact.PUBLIC), and both bundles are
        built with it (publish)."""
        try:
            hd = (self.char(name) or {}).get("header") or {}
        except prebuilt.Rebuilding:
            # Its class from the set in hand, which the rebuild doesn't change.
            old = (self.prebuilt.answers or {}).get(f"char:{name}")
            if old is None:
                raise
            hd = old.get("header") or {}
        h = self.views.talent_history(name, hd.get("class"), live=live)
        return h if self.view == "full" else redact.public("talents", h)

    def warm(self) -> None:
        """This process' copies of the characters' events (wowstats.analysis.
        copies, the event cache), made after each build and once after a
        restart that built nothing: what a read the set doesn't serve reads
        (an MCP call with arguments, inventory's `item`; the talent history,
        the analysis). Before, such a read built the copy itself (#609): the
        build's own copies were gone past the cap (the demo's 8 characters,
        4 kept) and a restart warmed the default character's alone; 1.6 to
        3.7 s per character on the demo, 17 s on a real account's.
        The default character and the newest, as many as stay open
        (copies.cap), the default made last: the last one evicted."""
        from wowstats.analysis import copies

        names = [c.get("char") for c in self.chars()["chars"]]
        names = [n for n in names if isinstance(n, str) and self.valid_char(n) and self.known(n)]
        first = self.settings.default_char
        names.sort(key=lambda n: n != first)  # the default first, then newest first, as page_answers
        for name in reversed(names[:copies.cap()]):
            with copies.holding():
                self.views.layer_copy(name)

    def news(self, name: str | None, week: str | None = None) -> dict:
        """This week on Forever (wowstats.news): the weekly digest, what
        concerns the viewer's characters first (the open one by class,
        level and role; the others by level), and what is coming. Full view
        only; the earlier weeks with `week`."""
        self._full_only()
        from wowstats import news

        def build() -> dict:
            mine = []
            if name:
                data = self.char(name) or {}
                # Its professions too: an official change naming one concerns it (news.official_view).
                mine.append({**(data.get("header") or {}),
                             "professions": ((data.get("gear") or {}).get("professions")) or []})
            gen = answerdeps.value_mark(self.store)
            with answerdeps.apart():  # the other characters' levels, not their newest rows (#752)
                levels = self._other_levels(self.chars()["chars"], name)
            answerdeps.note_value("levels", name or "", levels, gen)
            mine += [{"level": lv} for lv in levels]
            return news.digest(chars=mine, week=week, only_mine=bool(name))

        return self.cached(f"news:{name or ''}:{week or ''}", build)

    def api_chars(self) -> dict:
        """/api/chars as the route sends it."""
        if self.view != "full":
            return self.chars()
        return self.cached("api:chars", lambda: {**self.chars(), "sources": self.store.sources()})

    def api_char(self, name: str) -> dict:
        """/api/char as the route sends it: the full view adds the sources and
        what the character's pages can't show yet."""
        if self.view != "full":
            return self.char(name)
        return self.cached(f"api:char:{name}", lambda: {**self.char(name), "sources": self.store.sources(),
                                                        "missing": self.missing(name),
                                                        "coverage": self.coverage(name),
                                                        "craft_next": self.craft_next(name)})

    def craft_next(self, name: str) -> list[dict] | None:
        """Per crafting profession, what to craft to the next rank and what it costs: the MCP professions
        answer's own route (the materials bought or crafted, the bags and bank counted first), the one
        prepared answer the build stores for the MCP too (App.mcp_answer: worked out here, read back there).
        None without the MCP's own tools (the server installed without them, or an endpoint that isn't
        wowstats.mcp's: the character answer never depends on them)."""
        if not self.mcp_context:
            return None
        try:
            from wowstats.mcp import tools
        except ImportError:
            return None
        if not isinstance(self.mcp_context(), tools.Ctx):
            return None
        from wowstats import missing

        got = (self.mcp_answer("professions", missing.norm(name)) or {}).get("answer") or {}
        out = []
        for p in got.get("professions") or []:
            route, gold = p.get("route") or {}, p.get("gold") or {}
            if not route.get("crafts"):
                continue
            out.append({"profession": p["profession"], "skill": p.get("skill"), "to": route.get("to"),
                        "complete": route.get("complete"),
                        "crafts": [{k: c[k] for k in ("craft", "count", "skill_from", "skill_to", "known",
                                                      "materials_copper") if k in c} for c in route["crafts"]],
                        "total_copper": gold.get("total_copper"), "mats_copper": gold.get("mats_copper"),
                        "recipes_copper": gold.get("recipes_copper"), "training_copper": gold.get("training_copper"),
                        "unpriced": gold.get("unpriced"), "line": gold.get("line")})
        return out

    def api_journal(self, name: str) -> dict:
        self._full_only()
        return self.cached(f"api:journal:{name}", lambda: {**self.journal(name), "sources": self.store.sources()})

    def people(self, name: str) -> dict:
        self._full_only()
        return self.cached(f"people:{name}", lambda: self.views.people(name))

    def plan(self, name: str) -> dict:
        """The mount goal and the last plan against what happened."""
        self._full_only()

        def build() -> dict:
            try:
                return plan_status(name, self.store, self.env, battlenet=self.bnet_worn(name),
                                   archive=getattr(self._building, "answers", None) is not None,
                                   gear_inputs=lambda: self.views.gear_inputs(name),
                                   gear_key=self.views.inputs_key(name))
            except LookupError as e:
                return {"available": False, "why": str(e)}

        return self.cached(f"plan:{name}", build)

    def market(self) -> dict:
        self._full_only()
        return self.cached("market:api", self.views.market)

    def prices(self) -> dict:
        self._full_only()
        return self.cached("prices", self.views.prices)

    @contextlib.contextmanager
    def _model3d_reads(self):
        # A shipper must be able to supply a new outfit's files while the
        # dashboard is rebuilding, just as the viewer can request that outfit.
        previous = getattr(self._unheld, "on", False)
        self._unheld.on = True
        try:
            yield
        finally:
            self._unheld.on = previous

    def model3d_wanted(self) -> set[int]:
        with self._model3d_reads():
            return self.model3d.wanted(self)

    def model3d_answer(self, name: str, level: int | None = None, sex: str = "") -> dict:
        """/api/model3d: the 3D viewer's answer (wowstats.model3d)."""
        # The store's stamp in the key: files that arrive make a recipe
        # drawable without a new event (a prebuilt answer would wait for one).
        def build():
            # The 3D viewer's answer is never in the set, nor what it reads
            # (the character's look): worked out when asked, rebuild or not.
            with self._model3d_reads():
                return self.model3d.for_char(self, name, level, sex)

        return self.cached(f"model3d:{name}:{level or ''}:{sex}:{self.model3d.stamp()}", build)

    # ------------------------------------------------------------ prebuilt

    def event_mark(self) -> tuple[str, str]:
        """The newest event and count across the recent store and archive."""
        rows = self.views.vl(f"{self.views.stream} | stats max(_time) as t, count() as n", (),
                             {"t": "maxtime", "n": "sum"})
        r = rows[0] if rows else {}
        return str(r.get("t") or ""), str(r.get("n") or "0")

    def data_mark(self, before: tuple | None = None) -> tuple:
        """What says the answers may have changed (wowstats.prebuilt): the
        newest event and the number of events (an old session sent late
        moves only the count), vm-wow's Battle.net fingerprint (when vm-wow
        doesn't answer, the last one seen, as the publisher does), the day, and
        the person's item facts: their shipper sends those after its events, so
        a build the events started missed them (rc.2 on the lab: the Drowned
        City kept its bare names for a day)."""
        events = self.event_mark()
        try:
            fp = self.store.profile_fingerprint()
            reads = self.store.talent_reads_mark() if hasattr(self.store, "talent_reads_mark") else ""
            fp = f"{fp}:{reads}" if reads else fp  # a talent read too: the set holds the talent history
        except Exception:  # noqa: BLE001 - vm-wow down: judge on the events alone
            # Marked once: the set built then holds a talent history without
            # Battle.net's reads, and vm-wow answering again moves the mark.
            fp = before[2] if before else ""
            fp = fp if fp.endswith(":down") else fp + ":down"
        facts = self.facts_mark()
        # The day too: what is coming up (news) and the other dated parts
        # are worked out again each day, whatever the data does.
        return *events, fp, facts, datetime.now(UTC).date().isoformat()

    def read_mcp(self, ctx, tool: str, args: dict) -> dict | None:
        from wowstats import missing
        from wowstats.mcp import tools

        if not self.prebuilt.watched:
            return None
        shelf = prebuilt.Shelf(self.prebuilt)
        prefix = tools.stored_prefix(ctx)
        old: list = []  # when served from the set the rebuild replaces: when it was worked out

        lazy = shelf.lazy

        def read(key: str, call: tuple) -> dict | None:
            # A lazy set (prebuilt.Prebuilt.lazy, 2026-12-14): an answer it
            # doesn't hold fresh is worked out now, by the builder, and kept;
            # the call waits for it, never for anything else.
            if lazy:
                return shelf.read(key, call, None)
            # While the person's rebuild runs, the answer it replaces, marked
            # (#689): their calls never wait on their own plan or upload.
            # No set holds one (the first build after a release or a restart, a
            # new character): None, and the call works it out live as a call
            # with arguments does. The eval of 2026-12-09 was refused "try again
            # in 5 seconds" for 25 minutes after a deploy on seven tools.
            try:
                return shelf.read(key)
            except prebuilt.Rebuilding:
                prev = shelf.previous(key)
                if prev is None:
                    return None
                old.append(prev.get("built_at"))
                return prev

        try:
            roster = read(prefix + "roster", ("mcp_roster", ()))
            if roster is None:
                return None  # computed live (read)
            char = missing.norm(args.get("char") or "")
            if char and char not in roster["chars"]:
                known = ", ".join(roster["chars"][:10]) or "none"
                raise tools.ToolError(f"unknown character {char!r}: yours are {known}")
            if not char and tool not in ("news", "prices"):
                char = roster["default"]
            row = read(prefix + tool + ":" + char, ("mcp_answer", (tool, char)))
            if row is None:
                return None
        except prebuilt.Rebuilding as exc:
            raise tools.AnswerBuildingError(str(exc), exc.retry) from None
        except prebuilt.NotBuilt:
            if self.prebuilt.answers and prefix + "roster" not in self.prebuilt.answers and not self.prebuilt.dirty:
                self.prebuilt.changed()  # a restored set predates this consent or account label
            raise tools.ToolError(f"The stored {tool} answer is unavailable until the next rebuild.") from None
        except SourceError as exc:
            raise tools.ToolError(str(exc)) from None
        if "tool_error" in row:
            raise tools.ToolError(row["tool_error"])
        out = row["answer"]
        if isinstance(out, dict) and tools.FOOTERS in out:
            notes = {}
            try:
                for what, c in out[tools.FOOTERS].items():
                    got = read(f"{prefix}~{what}:{c}", ("mcp_answer", (tool, char)))
                    if got is None:
                        return None  # computed live, as an answer the set doesn't hold
                    notes[what] = got["value"]
            except (prebuilt.Rebuilding, prebuilt.NotBuilt):
                return None
            except SourceError as exc:
                raise tools.ToolError(str(exc)) from None
            out = tools.splice(tool, out, notes)
        if row.get("stale"):
            out = {**out, "stale": True, "error": row["error"]}
        if old and isinstance(out, dict):
            built = [t for t in old if t]
            out = {**out, "refreshing": True, "built_at": min(built) if built else None}
        return out

    def mcp_answer(self, tool: str, char: str):
        from dataclasses import replace

        from wowstats.mcp import tools

        ctx = replace(self.mcp_context(), prepared=None)

        prefix = tools.stored_prefix(ctx)

        def compute():
            try:
                out = tools.call(ctx, tool, {"char": char} if char else {}, bare=True)
            except tools.ToolError as exc:
                if isinstance(exc.__context__, (tools.SourceError, SourceError)):
                    raise SourceError(str(exc)) from exc
                return {"tool_error": str(exc)}
            notes(out)  # in before the answer that names them
            return {"answer": out}

        def notes(out):
            # The footnotes, each its own answer of the set with its own inputs
            # (tools.splice joins them when served): an upload reworks these
            # and the uploader's own answers, not every character's (#752).
            with answerdeps.apart():
                for what, c in (out.get(tools.FOOTERS) or {}).items() if isinstance(out, dict) else ():
                    self.cached(f"{prefix}~{what}:{c}", lambda what=what, c=c: {"value": tools.footer(ctx, what, c)})

        row = self.cached(prefix + tool + ":" + char, compute)
        notes(row.get("answer"))  # an answer kept from the last set: its footnotes are worked out again if they moved
        return row

    def mcp_roster(self) -> dict:
        """The stored MCP reads' roster (mcp_requests), as page_answers makes it."""
        from wowstats.mcp import tools

        rows = self.cached("chars", lambda: {"chars": self.views.chars()})["chars"]
        names = [c.get("char") for c in rows]
        names = [n for n in names if isinstance(n, str) and self.valid_char(n) and n not in self.hidden()]
        first = self.settings.default_char
        names.sort(key=lambda n: n != first)
        self.mcp_requests(names)
        return self.cached(tools.stored_prefix(self.mcp_context()) + "roster", dict)

    def lazy_answer(self, key: str, method: str, args: list) -> dict:
        """The builder's side of a lazy answer asked from the serving process
        (prebuilt.Mirror.work_out): worked out here, kept in the set's file."""
        return self.prebuilt.work_out(key, (method, tuple(args)), None)

    def mcp_requests(self, names):
        from wowstats import missing
        from wowstats.mcp import tools

        ctx = self.mcp_context()
        default = missing.norm(ctx.default_char or (names[0] if names else ""))
        snapshot = tools._snapshot(ctx)
        known = set(snapshot["per"]) | set((snapshot.get("setup") or {}).get("off") or {})
        roster = sorted({missing.norm(n) for n in [*names, *known, default] if n})
        self.cached(tools.stored_prefix(ctx) + "roster", lambda: {"chars": roster, "default": default})
        # These common character reads can serve from the partial set before the other tabs build.
        first = [(tool, default) for tool in ("character_summary", "deaths") if default and tool in tools.STORED]
        rest = [(tool, char) for char in dict.fromkeys([default, *roster, ""]) for tool in tools.STORED
                if (char or not default or tool in ("news", "prices")) and (tool, char) not in first]
        return first, rest

    def page_answers(self, only: str = "", keep: dict | None = None, retry: list | None = None,
                     deps: dict | None = None) -> dict:
        """Every answer a plain open of the page asks for (web/app.js loadChar
        and start), the Timeline's, and every choice the page offers (each
        gear spec, mode and PvP toggle, each news week), worked out now
        through the routes' own methods. `only`: rebuild those keys alone,
        over `keep`; `retry`: the calls a build failed on (Prebuilt.failed),
        over `keep`. A store down raises SourceError (the last set stays);
        any other failure leaves that answer out, noted in Prebuilt.failed
        and retried at the builder's next pass: a request for it meanwhile
        is an error naming its key (prebuilt.NotBuilt), never worked out.

        The order is the reader's (each answer is served as soon as it is
        in, Prebuilt.get): the roster and default MCP summary and deaths, then the default character's first
        tab (its page, the Overview and what the Overview reads: Fights and
        its talent history, the timeline, the journal, this week's news, the
        plan), then the other characters' first tab, newest first, the remaining stored MCP reads, then
        each one's analysis facts (when the analysis is on) and other tabs
        with the saved gear choice; then the gear
        page's other specs, modes and PvP toggles, the earlier news weeks
        and the level snapshots. Past the analysis copies' cap, the
        characters go in groups of the cap, each group through all of it
        before the next (_build_group): each copy built once (#615). The builder checks every App, the
        owner's first (ui.prebuilt_apps), and builds several at once within the memory
        (prebuilt.MEMORY). /healthz says which stage is in (prebuilt.STAGES): a test waits for the one it reads.
        `deps`: where each answer worked out records what it read
        (wowstats.answerdeps): the build record's own, else this dict."""
        out = {k: v for k, v in (keep or {}).items() if not (only and k.startswith(only))}
        # The build's record (prebuilt.Build), when the builder started one:
        # its answers are filled here, each served as soon as it is in.
        record = self.prebuilt.build if not only and retry is None else None
        if record is not None:
            out = record.answers
        self._building.deps = record.deps if record is not None else ({} if deps is None else deps)
        self._building.answers = out
        failed: list = []
        scope = contextlib.ExitStack()

        def ask(what, *a):
            from wowstats.analysis import copies

            try:
                with copies.holding():  # the copies one answer reads stay open until it's built
                    return what(*a)
            except (FullOnly, LookupError):
                return None
            except SourceError:
                if what in (self.market, self.prices):  # vm-wow down: that section only, as the publisher
                    return None
                raise
            except Exception as e:  # noqa: BLE001 - one answer's bug: retried at the next pass
                name = getattr(what, "__name__", str(what))
                prebuilt.log(f"{name}{a}: {e!r}")
                failed.append((name, list(a)))
                return None

        try:
            if retry is not None:
                for name, a in retry:
                    if callable(getattr(self, name, None)):
                        ask(getattr(self, name), *a)
                return out
            full = self.view == "full"
            if full and not self.mcp_only:
                ask(self.market)
            if only:
                return out
            self.views.expire()  # nothing read before this build is reused in it
            # The scans and each character's gear inputs read once for the
            # whole build, let go when it ends (Views.build_scope).
            scope.enter_context(self.views.build_scope())
            ask(self.api_chars)
            rows = self.cached("chars", lambda: {"chars": self.views.chars()})["chars"]
            names = [c.get("char") for c in rows]
            names = [n for n in names if isinstance(n, str) and self.valid_char(n) and n not in self.hidden()]
            first = self.settings.default_char
            names.sort(key=lambda n: n != first)  # the default character first, then newest first
            first_mcp, other_mcp = self.mcp_requests(names) if full and self.mcp_context else ([], [])
            for tool, char in first_mcp:
                ask(self.mcp_answer, tool, char)
            # The characters in groups of as many analysis copies as stay open
            # (copies.cap), every pass of a group before the next group: a
            # pass over all of them evicted the first ones' copies before the
            # next pass came back to them (the demo's 8 characters, 4 kept:
            # 28 copies built in one build, #615). Each copy is built once.
            from wowstats import missing
            from wowstats.analysis import copies

            size = max(1, copies.cap())
            groups = [names[i:i + size] for i in range(0, len(names), size)] or [[]]
            group_of = {missing.norm(n): i for i, g in enumerate(groups) for n in g}
            mcp_of: list[list] = [[] for _ in groups]
            for tool, char in other_mcp:
                # The account's own (no character: the default's reads) with the default's group; the
                # roster's characters the page doesn't show, last.
                at = group_of.get(missing.norm(char or self.settings.default_char or ""), len(groups) - 1)
                mcp_of[at if char else 0].append((tool, char))
            if self.mcp_only:
                for i, group in enumerate(groups):
                    for tool, char in mcp_of[i]:
                        ask(self.mcp_answer, tool, char)
                    for name in group:
                        if self.analysis_env.get("ANALYSIS_STATE_DIR"):
                            ask(self.facts, name)
                return out
            if full:
                ask(self.news, None)  # the page with no character: this week
            last = len(groups) - 1
            for i, group in enumerate(groups):
                self._build_group(ask, group, mcp_of[i], full, prices=i == 0,
                                  record=record if i == last else None)
            return out
        finally:
            scope.close()
            self._building.answers = None
            self._building.deps = None
            if not only:
                self.prebuilt.failed = failed

    def _build_group(self, ask, names: list[str], mcp: list, full: bool, prices: bool, record) -> None:
        """page_answers' passes over one group of characters, in the reader's
        order: each one's first tab, then (`prices`) the price list, the
        group's stored MCP reads, the other tabs with the saved gear choice,
        then every other choice the page offers. `record`: the last group's
        build record, whose stage (prebuilt.STAGES) moves with these passes."""
        timelines = {}
        for name in names:  # the level snapshots' gear advice to the worker processes, first (views.prefetch_bis)
            try:
                self.views.prefetch_bis(name, skip=lambda lv, name=name: self.is_frozen(name, lv))
            except Exception as e:  # noqa: BLE001 - worked out in the build thread then
                prebuilt.log(f"prefetch_bis: {e!r}")
        for name in names:  # each character's first tab
            ask(self.api_char, name)
            if full:
                for fn in (self.overview, self.fights, self.talents):
                    ask(fn, name)
            timelines[name] = ask(self.timeline, name) or {}
            if full:
                for fn in (self.api_journal, self.news, self.plan):
                    ask(fn, name)
            else:
                ask(self.talents, name)
        if full and prices:
            ask(self.prices)
        if record is not None:
            record.stage = "first tab"  # every character's (/healthz answers_stage)
        for tool, char in mcp:
            ask(self.mcp_answer, tool, char)
        for name in names:  # the other tabs, with the saved gear choice
            if full:
                # The analysis' facts first: a run waits for them, a tab doesn't.
                if self.analysis_env.get("ANALYSIS_STATE_DIR"):
                    ask(self.facts, name)
                for fn in (self.dungeons, self.loot, self.people, self.meta):
                    ask(fn, name)
                # The saved choice only: another spec, mode or PvP toggle is
                # worked out when the page first asks for it (Page.gear, #752).
                ask(self.gear, name, None)
                if self.model3d is not None:
                    ask(self.model3d_answer, name)
            else:
                for pvp in (False, True):  # the public doll's badges, under either saved toggle
                    ask(self.standing_advice, name, pvp)
        if record is not None:
            record.stage = "default choices"  # every tab as it opens, saved choices: the variants next
        for name in names:  # every other choice the page offers
            if full:
                # Each earlier week the digest offers a click to.
                for who in (None, name):
                    for w in (ask(self.news, who) or {}).get("weeks") or []:
                        if isinstance(w, dict) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(w.get("week"))):
                            ask(self.news, who, w["week"])
            for lv in timelines[name].get("levels") or []:
                if isinstance(lv, int) and 1 <= lv <= 60:
                    ask(self.snapshot, name, lv)
                    if full and self.model3d is not None:
                        ask(self.model3d_answer, name, lv)

    def _full_only(self) -> None:
        if self.view != "full":
            raise FullOnly

    def dashboard_html(self, *, model3d_on: bool) -> str:
        """The common dashboard shell, with only the sections its data source serves."""
        html = (self.static / "index.html").read_text(encoding="utf-8")
        if self.view == "public":
            html = FULL_BLOCK.sub("", html)
        if not model3d_on:
            html = MODEL3D_BLOCK.sub("", html)
        return html.replace("@VIEW@", self.view)

    def index_html(self, nav: str = "") -> bytes:
        """The character pages; `nav`: the reader's pages in the bar (bar.links)."""
        html = self.dashboard_html(model3d_on=self.model3d is not None)
        # The tab icon from where no login stands in the way (bar.ICON).
        html = bar.fill(html, "./", nav).replace('rel="icon" href="favicon.svg"', f'rel="icon" href="{bar.ICON}"', 1)
        return og_tags(html, self.default_header()).encode()

    def worked_out(self, key: str) -> bool:
        """An answer already worked out: in the set, or fresh in memory."""
        hit = self._cache.get(key)
        return self.prebuilt.get(key) is not None or bool(
            hit and time.time() - hit[0] < self.cache_ttl and hit[2] == self.generation())

    def default_header(self) -> dict | None:
        """The page's own character's header (as this view may show it), for
        the og tags; None when the store can't answer, or when the answer
        isn't worked out yet: the page's HTML never waits on the cold path
        (a fresh process took 16 to 25 s on the demo before sending it)."""
        try:
            if not self.worked_out("chars"):
                return None
            name = self.settings.default_char if self.settings.default_char not in self.hidden() else ""
            name = name or next(iter(c["char"] for c in self.chars()["chars"]), "")
            return self.char(name)["header"] if name and self.worked_out(f"char:{name}") else None
        except Exception:  # noqa: BLE001 - a link preview is never worth a failed page
            return None

    def title(self, name: str) -> str | None:
        """The character's title line (views.card_title), as the page shows it."""
        try:
            return (self.char(name).get("header") or {}).get("title")
        except Exception:  # noqa: BLE001
            return None


def og_tags(html: str, header: dict | None) -> str:
    """The link preview: og:title "<name> · <title line>", the same string
    the page puts in its window title (views.card_title)."""
    if not header or not header.get("name"):
        return html
    t = header.get("title")
    title = f"{header['name']} · {t}" if t else str(header["name"])
    tags = (f'<meta property="og:type" content="profile">\n'
            f'<meta property="og:title" content="{escape(title)}">\n')
    if t:
        tags += f'<meta property="og:description" content="{escape(t)}">\n'
    return html.replace("</head>", tags + "</head>", 1)


INSTALL_CODE_PATH = re.compile(r"/install/(?!update\b)[^/]+")
# The shipper's auto-update: its version and files (wowstats.account.handle_shipper).
SHIPPER_UPDATE = "/install/update/shipper"
ASSETS = "/install/assets/"
# The item facts the shipper reads from the game's hotfix cache (wowstats.itemfacts).
ITEMS = "/install/items/"
# web/stats.js on the full view: under /privacy/ with the privacy note's
# other files, the only paths the login proxy lets through before a login
# (with /install/), so the privacy note counts its visits too.
STATS_JS = "/privacy/stats.js"
# The tab icon (web/favicon.svg), any view, before any login (bar.ICON).
ICON_PATHS = ("/favicon.ico", "/favicon.svg", bar.ICON)


def stats_tags(stats: dict, src: str, path: str) -> str:
    """The two script tags of a Plausible pageview (wowstats.publish
    analytics()): stats.js first, which queues the pageview with `path` as
    its address, then Plausible's manual script, which sends it. `path` is
    the page's path alone, percent-encoded: never the query, never the
    #fragment, and an install code (a bearer for 15 minutes) never."""
    path = INSTALL_CODE_PATH.sub("/install/code", path)[:200]
    path = urllib.parse.quote(path, safe="/-._~") or "/"
    return (f'<script src="{src}" data-path="{path}" defer></script>\n'
            f'<script src="{stats["script"]}" data-domain="{stats["domain"]}" data-api="{stats["api"]}" defer>'
            "</script>\n")


def og_generic(html: str) -> str:
    """The link preview of a sealed page: the page's own generic title and
    nothing about whose it is."""
    tags = ('<meta property="og:type" content="website">\n'
            '<meta property="og:title" content="Leveling log">\n')
    return html.replace("</head>", tags + "</head>", 1)


class ClientStream:
    """The answer's stream to the client, which remembers that the client
    went away mid-answer (a closed tab, a page that moved on). The catch-all
    in _route then has no one to send its 500 to, and nothing went wrong on
    this side: it used to log a bug, write a 500 into the same dead socket
    and print that second broken pipe's traceback (the 0.7.0 release gate's
    log)."""

    __slots__ = ("raw", "gone")

    def __init__(self, raw):
        self.raw = raw
        self.gone = False

    def write(self, b):
        try:
            return self.raw.write(b)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.gone = True
            raise

    def __getattr__(self, name):
        return getattr(self.raw, name)


def make_handler(root: App, tenancy=None):
    """One App (one person), or a tenancy front (wowstats.tenancy): then the
    login says who is asking and each request runs on that person's App."""
    class Handler(BaseHTTPRequestHandler):
        server_version = "wow-stats"
        sys_version = ""

        def setup(self):
            super().setup()
            self.wfile = ClientStream(self.wfile)

        def log_message(self, fmt, *args):  # one line per request, no query strings
            # An install code is a bearer for 15 minutes: never in the log.
            path = INSTALL_CODE_PATH.sub("/install/<code>", urllib.parse.urlsplit(self.path).path)
            sys.stdout.write(f"{self.command} {path} {args[1] if len(args) > 1 else ''}\n")
            sys.stdout.flush()

        # Helpers the optional MCP module may use too.
        def send(self, code: int, body: bytes, ctype: str, cache: str = "no-store", headers: dict | None = None,
                 csp: str = CSP, stats: bool = True):
            """`stats`: every HTML page of the full view gets the Plausible
            pageview when PLAUSIBLE_DOMAIN is set (App.stats); False for a
            page inside another one (the 3D viewer's frame), which would
            count the visit twice."""
            if stats and root.stats is not None and ctype.startswith("text/html") and b"</head>" in body:
                tags = stats_tags(root.stats, STATS_JS, urllib.parse.urlsplit(self.path).path)
                body = body.replace(b"</head>", tags.encode() + b"</head>", 1)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("Content-Security-Policy", csp)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def json(self, code: int, obj) -> None:
            self.send(code, json.dumps(obj, separators=(",", ":")).encode(), "application/json")

        def not_found(self) -> None:
            """404. A person's browser on the full view gets a page with the
            way back (their page, Start, Help); scripts, the API and the
            MCP clients keep the short plain answer."""
            path = urllib.parse.urlsplit(self.path).path
            if (tenancy is not None and root.view == "full" and self.command in ("GET", "HEAD")
                    and "text/html" in (self.headers.get("Accept") or "") and not path.startswith("/api/")):
                from wowstats import account

                return self.send(404, account.not_found_page(), "text/html; charset=utf-8")
            self.send(404, b"not found\n", "text/plain")

        def read_body(self, limit: int) -> bytes | None:
            try:
                n = int(self.headers.get("Content-Length") or "-1")
            except ValueError:
                n = -1
            if n < 0 or n > limit:
                return None
            body = self.rfile.read(n)
            # The sender died or the line dropped mid-upload: what came is
            # not the upload, even when every line of it reads whole
            # (crash points, docs/guarantees.md). Refused, never stored.
            if len(body) < n:
                self.close_connection = True
                return None
            return body

        def _authorized(self, expected: bytes | None) -> bool:
            if expected is None:
                return True
            got = (self.headers.get("Authorization") or "").encode()
            if hmac.compare_digest(got, expected):
                return True
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="wow-stats", charset="UTF-8"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            self._held_route()

        def do_POST(self):
            self._held_route()

        def do_DELETE(self):
            self._held_route()

        def _held_route(self):
            from wowstats.analysis import copies

            with copies.holding():  # the copies a request reads stay open until it answers
                self._route()

        def do_OPTIONS(self):  # CORS preflight on the MCP and OAuth paths; anything else 404s
            self._route()

        def _route(self):
            url = urllib.parse.urlsplit(self.path)
            path = url.path
            qs = urllib.parse.parse_qs(url.query)
            app = root
            full = app.view == "full"
            try:
                if path == "/livez" and self.command in ("GET", "HEAD"):
                    return self.send(200, b"ok\n", "text/plain")
                if path == "/healthz" and self.command in ("GET", "HEAD"):
                    # 200 while the process serves: a failing semantic layer
                    # or a store that doesn't answer leaves the last good
                    # answers up, marked stale, so each is a field to alert
                    # on, not a reason to restart the pod.
                    # The open analysis workspaces and the upload gate: counts for
                    # the deployment's monitoring, no names.
                    from wowstats.analysis import copies, drive, pages

                    try:
                        apps = prebuilt_apps(root, tenancy)
                    except Exception:  # noqa: BLE001 - the friends list unreadable: the owner's alone
                        apps = [root]
                    body = json.dumps({"status": "ok", **pages.health(), **prebuilt.health(apps),
                                       **buildproc.health(), **drive.health(),
                                       **copies.stats(), **root.uploads.health(),
                                       **(root.mcp.health() if root.mcp is not None else {})}).encode() + b"\n"
                    return self.send(200, body, "application/json")
                if not full and app.public_off():  # what the static server says for a site built with it off
                    return self.not_found()
                # /ingest and the shipper's update carry their own credentials,
                # which a rebinding page doesn't have; the shipper may know the
                # server by any name.
                shipper = (path == SHIPPER_UPDATE or path.startswith(SHIPPER_UPDATE + "/")
                           or path.startswith(ASSETS) or path.startswith(ITEMS))
                if path != "/ingest" and not shipper and not root.hosts.ok(self.headers.get("Host")):
                    return self.send(421, root.hosts.refusal(self.headers.get("Host")), "text/plain; charset=utf-8")
                if (path != "/ingest" and not shipper and app.auth_mode == "open" and full
                        and not app.open_on_purpose and guard.proxied(self.headers)):
                    return self.send(403, guard.PROXIED, "text/plain; charset=utf-8")
                if path == "/ingest":
                    if self.command != "POST":
                        return self.not_found()
                    if tenancy is not None:
                        return self._ingest_tenant()
                    if app.ingest_expected is None:
                        return self.not_found()
                    if not self._authorized(app.ingest_expected):
                        return None
                    return self._ingest(app.store.vl_url, app.store.account_id)
                if path.startswith(ITEMS) and full:  # item facts: the upload password and budget of /ingest
                    allows = spend = None
                    target = app
                    if tenancy is not None:
                        u = self._ingest_user()
                        if u is None:
                            return None
                        target = tenancy.app_for(u)
                        allows = lambda n, s=u.slug: tenancy.ingest_budget.allows(s, n)  # noqa: E731
                        spend = lambda n, s=u.slug: tenancy.ingest_budget.spend(s, n)  # noqa: E731
                    elif app.ingest_expected is None:
                        return self.not_found()
                    elif not self._authorized(app.ingest_expected):
                        return None
                    return target.item_facts.handle(self, path[len(ITEMS):], qs, allows, spend)
                if path.startswith(ASSETS):  # the 3D view's files: the upload password and budget of /ingest
                    allows = spend = None
                    target = app
                    if tenancy is not None:
                        u = self._ingest_user()
                        if u is None:
                            return None
                        target = tenancy.app_for(u)
                        allows = lambda n, s=u.slug: tenancy.ingest_budget.allows(s, n)  # noqa: E731
                        spend = lambda n, s=u.slug: tenancy.ingest_budget.spend(s, n)  # noqa: E731
                    elif app.ingest_expected is None:
                        return self.not_found()
                    elif not self._authorized(app.ingest_expected):
                        return None
                    if target.assets is None:
                        return self.not_found()
                    return target.assets.handle(self, path[len(ASSETS):], qs, allows, spend)
                if shipper:  # the upload password, like /ingest: the same installs, no page login
                    if self.command not in ("GET", "HEAD"):
                        return self.not_found()
                    if tenancy is not None:
                        if self._ingest_user() is None:
                            return None
                    elif app.ingest_expected is None:
                        return self.not_found()
                    elif not self._authorized(app.ingest_expected):
                        return None
                    from wowstats import account

                    return account.handle_shipper(self, path[len(SHIPPER_UPDATE):])
                if tenancy is not None and path.startswith("/install/") and self.command in ("GET", "HEAD"):
                    from wowstats import account

                    return account.handle_install(self, tenancy, path[len("/install/"):])
                if path in ICON_PATHS and self.command in ("GET", "HEAD"):
                    # Before any login: browsers ask for the icon without being
                    # told to, and a 401 there is noise on every page.
                    return self.send(200, (root.static / "favicon.svg").read_bytes(), "image/svg+xml",
                                     "public, max-age=86400")
                if path == STATS_JS and root.stats is not None and self.command in ("GET", "HEAD"):
                    # Before any login: the privacy note loads it too.
                    return self.send(200, (root.static / "stats.js").read_bytes(), "text/javascript; charset=utf-8",
                                     "public, max-age=3600")
                if tenancy is not None and path == "/privacy" and self.command in ("GET", "HEAD"):
                    from wowstats import account

                    page = account.privacy_page(self._via_proxy() and bool(self.headers.get(tenancy.user_header)),
                                                tenancy.env)
                    return self.send(200, page, "text/html; charset=utf-8", "no-cache")
                if tenancy is not None and path.startswith("/privacy/") and self.command in ("GET", "HEAD"):
                    from wowstats import account

                    hit = account.privacy_asset(app.static, path[len("/privacy/"):])
                    if hit is None:
                        return self.not_found()
                    return self.send(200, hit[0], hit[1], "public, max-age=3600")
                if not self._authorized(app.auth_expected):
                    return None
                if root.proxy is not None and not self._via_proxy():
                    return self.send(403, b"This server takes requests through its login proxy only.\n",
                                     "text/plain; charset=utf-8")
                if tenancy is not None:
                    who = tenancy.from_headers(self.headers)
                    if who.user is None:
                        return self._refused(who.status, who.why, path)
                    me, app = who.user, tenancy.app_for(who.user)
                    tenancy.activity.seen(me, "full")
                    from wowstats import account

                    if account.route(self, tenancy, me, app, path):
                        return None
                    if path == "/" and self.command in ("GET", "HEAD") and not me.slug:
                        return self.send(302, b"", "text/plain", headers={"Location": "/start"})
                if full and path == "/api/gear-mode" and self.command == "POST":
                    # JSON only, as /api/plan: a cross-site form can't send it
                    # without a preflight, which is never granted.
                    if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
                        return self.json(415, {"error": "send JSON (Content-Type: application/json)"})
                    try:
                        n = int(self.headers.get("Content-Length") or "0")
                        body = json.loads(self.rfile.read(n) if 0 < n <= 1024 else b"{}")
                    except ValueError:
                        body = None
                    if not isinstance(body, dict):
                        return self.json(400, {"error": "expected {\"name\": \"Name-Realm\", \"mode\": \"pvp\"}"})
                    name, mode = str(body.get("name") or ""), str(body.get("mode") or "").strip().lower()
                    if not CHAR_RE.match(name):
                        return self.json(400, {"error": "bad character name"})
                    if "pvp" in body:
                        # The PvP rewards toggle: {"name", "pvp": true|false}.
                        if not isinstance(body["pvp"], bool):
                            return self.json(400, {"error": "pvp: true or false"})
                        if not app.page().known(name):
                            return self.json(404, {"error": f"no events for {name}"})
                        try:
                            on = app.save_gear_pvp(name, body["pvp"])
                        except gearmode.ModeError as e:
                            return self.json(409, {"error": str(e)})
                        return self.json(200, {"ok": True, "pvp": on})
                    if mode not in gearmod.MODE_NAMES:
                        return self.json(400, {"error": "bad mode: lvl, pvp or pve"})
                    if not app.page().known(name):
                        return self.json(404, {"error": f"no events for {name}"})
                    try:
                        kept = app.save_gear_mode(name, mode)
                    except gearmode.ModeError as e:
                        return self.json(409, {"error": str(e)})
                    return self.json(200, {"ok": True, "mode": gearmod.modes_out(kept)})
                if full and path == "/api/plan" and self.command == "POST":
                    from wowstats.plan import http as plan_http

                    plan_http.handle(self, app.store, app.env)
                    # A new plan changes the plan panel's review: built again now.
                    return app.prebuilt.changed("plan:")
                if app.model3d is not None and app.model3d.owns(path):
                    return app.model3d.handle(self, app, path, qs)
                if self.command not in ("GET", "HEAD"):
                    return self.not_found()
                if full and app.door and path in (app.door, app.door.rstrip("/")):
                    # The login door (FULL_DOOR_PATH): whatever logged the
                    # visitor in sent them here; the full home page is at /.
                    return self.send(302, b"", "text/plain", headers={"Location": "/"})
                if path in STATIC:
                    name, ctype = STATIC[path]
                    if name != "index.html":
                        return self.send(200, (app.static / name).read_bytes(), ctype, "no-cache")
                    # The person's own pages (wowstats.account), with several people.
                    html = app.index_html(bar.links("/") if tenancy is not None else "")
                    return self.send(200, html, ctype, "no-cache", csp=CSP_3D if app.model3d is not None else CSP)
                if path in FONTS:
                    return self.send(200, (app.static / FONTS[path]).read_bytes(), "font/woff2",
                                     "public, max-age=604800")
                if path == "/api/config":
                    return self.json(200, app.features())
                if path == "/api/items":
                    ids = [int(x) for x in qs.get("ids", [""])[0].split(",")[:400] if x.isdigit() and len(x) < 9]
                    return self.json(200, {"items": [{"id": int(k), **v}
                                                     for k, v in app.item_cards(ids).items()]})
                m = ICON_PATH.fullmatch(path) if full else None
                if m:
                    from wowstats.clienticons import image_type

                    body = app.icon(m.group(2), m.group(1))
                    if body is None:  # not sent yet: the page draws its own mark
                        return self.not_found()
                    return self.send(200, body, image_type(body), "private, max-age=604800")
                m = RENDER_PATH.match(path)
                if m:
                    name = urllib.parse.unquote(m.group(1))
                    body = app.render(name) if CHAR_RE.match(name) else None
                    if body is None:
                        return self.not_found()
                    # A new still (new gear) shows within 5 minutes.
                    return self.send(200, body, "image/webp", "private, max-age=300")
                if path == "/api/chars":
                    return self.json(200, app.page().api_chars())
                if path == "/api/news" and full:
                    name = qs.get("name", [""])[0]
                    week = qs.get("week", [""])[0]
                    if (name and not CHAR_RE.match(name)) or (week and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", week)):
                        return self.json(400, {"error": "bad character name or week"})
                    page = app.page()
                    return self.json(200, page.news(name if name and page.known(name) else None, week or None))
                if path == "/api/gear" and full:
                    name = qs.get("name", [""])[0]
                    spec = qs.get("spec", [""])[0].strip().lower() or None
                    mode = qs.get("mode", [""])[0].strip().lower() or None
                    # The PvP rewards toggle when the install couldn't keep it
                    # (no state folder): 1 or 0; else the saved one.
                    pvp = {"1": True, "0": False}.get(qs.get("pvp", [""])[0].strip())
                    if not CHAR_RE.match(name):
                        return self.json(400, {"error": "bad character name"})
                    if spec is not None and not SPEC_RE.match(spec):
                        return self.json(400, {"error": "bad spec"})
                    if mode is not None and mode not in gearmod.MODE_NAMES:
                        return self.json(400, {"error": "bad mode: lvl, pvp or pve"})
                    if not app.page().known(name):
                        return self.json(404, {"error": f"no events for {name}"})
                    return self.json(200, app.page().gear(name, spec, mode, pvp))
                if path in ("/api/overview", "/api/timeline", "/api/snapshot", "/api/people", "/api/loot",
                            "/api/dungeons", "/api/meta", "/api/talents", "/api/fights"):
                    name = qs.get("name", [""])[0]
                    if not CHAR_RE.match(name):
                        return self.json(400, {"error": "bad character name"})
                    if path in ("/api/people", "/api/overview", "/api/loot", "/api/dungeons", "/api/meta",
                                "/api/fights") and not full:
                        return self.not_found()  # full view only (redact.PUBLIC)
                    if not app.page().known(name):
                        return self.json(404, {"error": f"no events for {name}"})
                    if path == "/api/overview":
                        return self.json(200, app.page().overview(name))
                    if path == "/api/timeline":
                        return self.json(200, app.page().timeline(name))
                    if path == "/api/loot":
                        return self.json(200, app.page().loot(name))
                    if path == "/api/dungeons":
                        return self.json(200, app.page().dungeons(name))
                    if path == "/api/meta":
                        return self.json(200, app.page().meta(name))
                    if path == "/api/talents":
                        return self.json(200, app.page().talents(name))
                    if path == "/api/fights":
                        return self.json(200, app.page().fights(name))
                    if path == "/api/people":
                        return self.json(200, app.page().people(name))
                    lv = qs.get("level", [""])[0]
                    if not lv.isdigit() or not 1 <= int(lv) <= 60:
                        return self.json(400, {"error": "level is 1 to 60"})
                    return self.json(200, app.page().snapshot(name, int(lv)))
                if path == "/api/char" or (path == "/api/journal" and full):
                    name = qs.get("name", [""])[0]
                    if not CHAR_RE.match(name):
                        return self.json(400, {"error": "bad character name"})
                    if not app.page().known(name):
                        return self.json(404, {"error": f"no events for {name}"})
                    if path == "/api/journal":
                        return self.json(200, app.page().api_journal(name))
                    return self.json(200, app.page().api_char(name))
                if not full:
                    return self.not_found()
                if path == "/api/analysis":
                    from wowstats import analysis

                    name = (qs.get("name", [""])[0] or "").replace(" ", "-")
                    if not CHAR_RE.match(name):
                        return self.json(400, {"error": "bad character name"})
                    def coaching_route(_state):
                        try:
                            return app.page().plan(name).get("coaching_route") or {"unavailable": True}
                        except (prebuilt.NotBuilt, prebuilt.Rebuilding, SourceError):
                            # Saved observations are readable while the current plan is being built.
                            return {"unavailable": True}

                    a = analysis.answer(app.analysis_env, name, "full", route_for=coaching_route)
                    if a.get("last_analysis"):  # how old it is (auto.Service.age): the page marks it out of date
                        a["age"] = app.analysis_age(name)
                    # Where it stands, in every state, and the ways to refresh it.
                    if app.analysis_env.get("ANALYSIS_STATE_DIR") and app.page().known(name):
                        a["analysis_status"] = app.analysis_status(name)
                    return self.json(200, a)
                if path == "/api/nudge":  # refresh from your own assistant before the server pays for it
                    name = (qs.get("name", [""])[0] or "").replace(" ", "-")
                    if not CHAR_RE.match(name):
                        return self.json(400, {"error": "bad character name"})
                    return self.json(200, {"nudge": app.nudge(name)})
                if path == "/api/plan":  # the mount goal and the last plan against what happened
                    name = (qs.get("char", [""])[0] or app.settings.default_char or "").replace(" ", "-")
                    if not CHAR_RE.match(name):
                        return self.json(400, {"error": "bad character name"})
                    if not app.page().known(name):
                        return self.json(404, {"error": f"no events for {name}"})
                    return self.json(200, app.page().plan(name))
                if path == "/api/market":
                    return self.json(200, app.page().market())
                if path == "/api/prices":
                    return self.json(200, app.page().prices())
                if path == "/api/price-history" and full:
                    # From the store the builder keeps (wowstats.pricehistory), never read on the request.
                    q, item = (qs.get("q") or [""])[0], qs.get("item", [""])[0]
                    b = buildproc.builder(getattr(app.store, "account_id", 0) or 0)
                    try:
                        got = (app.price_history_answer(q, item) if b is None
                               else b.call("app", getattr(app.store, "account_id", 0) or 0, "price_history_answer",
                                           [q, item], timeout=30))
                    except ValueError:
                        return self.json(400, {"error": "item must be an item key (an item id)"})
                    except buildproc.Unavailable:
                        got = {"item_key": item, "houses": [],
                               "note": "the price history is still being read: try again in a minute"}
                    return self.json(200, got)
                if path == "/api/logsql":
                    try:
                        rows = app.views.logsql(qs.get("q", [""])[0])
                    except ValueError as e:
                        return self.json(400, {"error": str(e)})
                    return self.json(200, {"rows": rows})
                return self.not_found()
            except FullOnly:
                return self.not_found()
            except prebuilt.NotBuilt as e:
                # A finished set without this answer: a bug of the build (its
                # log says why), never worked out in the request instead.
                sys.stdout.write(f"error on {path}: {e}\n")
                return self.json(500, {"error": str(e)})
            except prebuilt.Rebuilding as r:
                # Neither an error nor "no data": the page shows its
                # placeholder and asks again after Retry-After.
                return self.send(503, json.dumps(r.body, separators=(",", ":")).encode(), "application/json",
                                 headers={"Retry-After": str(r.retry)})
            except SourceError as e:
                return self.json(502, {"error": public_error(e, path)})
            except Exception as e:  # noqa: BLE001 - the page shows it; the log keeps it
                if self.wfile.gone:  # the client left mid-answer: no one to tell
                    self.close_connection = True
                    return None
                sys.stdout.write(f"error on {path}: {e!r}\n")
                return self.json(500, {"error": "the server hit a bug; see its log"})

        def _via_proxy(self) -> bool:
            """From the login proxy (AUTH=proxy: wowstats.guard.ProxyTrust)."""
            return root.proxy is None or root.proxy.trusted(self.client_address[0], self.headers)

        def _refused(self, status: int, why: str, path: str):
            """A login the app doesn't take: no data, a short page saying why."""
            if path.startswith("/api/"):
                return self.json(status, {"error": why})
            from wowstats import account

            return self.send(status, account.refused_page(why), "text/html; charset=utf-8", "no-store")

        def _ingest_user(self):
            """The person whose upload password (basic auth: slug and ingest
            token, wowstats.tenancy) the request carries; None after a 401."""
            raw = (self.headers.get("Authorization") or "")
            user = pw = ""
            if raw.lower().startswith("basic "):
                try:
                    user, _, pw = base64.b64decode(raw[6:].strip()).decode("utf-8").partition(":")
                except (ValueError, UnicodeDecodeError):
                    user = pw = ""
            u = tenancy.registry.check_ingest(user, pw) if user else None
            if u is None:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="wow-stats", charset="UTF-8"')
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None
            return u

        def _ingest_tenant(self):
            """POST /ingest with several people: the person's events go to
            their own tenant."""
            u = self._ingest_user()
            if u is None:
                return None
            from wowstats import ingest

            n = ingest.length(self.headers)
            if not tenancy.ingest_budget.allows(u.slug, n):  # review L7: one person can't fill the store
                return self.json(429, {"error": "today's upload budget is used up; the rest goes tomorrow"})
            app = tenancy.app_for(u)

            def stored(lines: int) -> None:
                tenancy.ingest_budget.spend(u.slug, n)
                tenancy.activity.uploaded(u, lines)
                if not u.first_event:
                    tenancy.registry.update(u.sub, first_event=datetime.now(UTC).isoformat(timespec="seconds"))

            def share(lines: list[bytes]) -> None:
                # The scans' price fields to the install's shared auction
                # scans (wowstats.ahshared). After the person's own store
                # took them: a failure here costs no upload, and
                # `users ah-share` copies what it missed.
                from wowstats import ahshared

                try:
                    ahshared.share(ahshared.location(app.env), lines)
                except (SourceError, ValueError) as e:
                    public_error(e, "/ingest (shared auction scans)")

            return self._ingest(app.store.vl_url, app.store.account_id, stored, share)

        def _ingest(self, vl_url: str, account_id: int, stored=None, share=None):
            """The shipper's NDJSON, screened line by line (wowstats.ingest,
            a shared receiver's rules), then handed to the event store
            (wowstats.eventstore: VictoriaLogs' jsonline API or the
            person's SQLite file), in the sender's tenant. `stored(n)`
            runs once the store has taken the n lines, before the 200: a
            refused write leaves no upload, budget or first event behind
            (review 2026-11-21, D)."""
            from wowstats import ingest

            with root.uploads.slot() as ok:
                if not ok:  # the shipper keeps the file and sends it on its next run (wowstats.ingest)
                    ingest.drain(self.rfile, min(ingest.length(self.headers), INGEST_MAX_BYTES))
                    self.close_connection = True
                    return self.send(503, json.dumps({"error": "too many uploads at once; try again in a few "
                                                               "minutes, nothing is lost"}).encode(),
                                     "application/json", headers={"Retry-After": "60"})
                return self._ingest_one(vl_url, account_id, stored, share)

        def _ingest_one(self, vl_url: str, account_id: int, stored=None, share=None):
            """One upload, its slot held: read whole (INGEST_MAX_BYTES at most),
            screened, stored."""
            from wowstats import ingest

            body = self.read_body(INGEST_MAX_BYTES)
            declared = self.headers.get("Content-Length") or ""
            if body is None and declared.isdigit() and int(declared) <= INGEST_MAX_BYTES:
                return self.json(400, {"error": "the upload ended before its Content-Length: nothing stored"})
            if body is None:
                return self.json(413, {"error": f"send a Content-Length of at most {INGEST_MAX_BYTES} bytes"})
            dropped: dict[str, int] = {}
            lines, bad = ingest.parse(body, dropped=dropped)
            if bad:  # all or nothing: the shipper keeps the file and moves bad lines aside
                return self.json(400, {"error": f"{bad} lines are not wow-stats events"})
            if lines:
                from wowstats import eventstore

                try:  # the error names the store's host or folder: the log's, never the reply's
                    eventstore.get(vl_url).append(account_id, lines)
                except SourceError as e:
                    return self.json(502, {"error": public_error(e, "/ingest")})
                if stored is not None:
                    stored(len(lines))
                if share is not None:
                    share(lines)
                prebuilt.soon()  # the page catches up with the start page's "It works"
            # Left out (per reason), said, never stored: sightings for their player's name, and a fight
            # over its size (ingest.FIGHT_MAX_BYTES).
            big = {k: dropped.pop(k) for k in [ingest.FIGHT_TOO_BIG] if k in dropped}
            return self.json(200, {"accepted": len(lines), **({"names_dropped": dropped} if dropped else {}),
                                   **({"left_out": big} if big else {})})

    return Handler


class Server(httpserve.Server):
    """Timeouts and a connection cap (wowstats.httpserve, review L8)."""


def serve(app: App, tenancy=None) -> ThreadingHTTPServer:
    srv = Server((app.bind, app.port), make_handler(app, tenancy))
    srv.daemon_threads = True
    return srv


def _newest(app: App) -> str | None:
    """The newest event's time, as the analysis records it (meta.last_record)."""
    rows = app.views.vl(f"{app.views.stream} | stats max(_time) as t")
    t = max((r.get("t") or "" for r in rows), default="")
    return parse_t(t).astimezone(UTC).isoformat(timespec="seconds") if t else None


def tenancy_of(env: dict, app: App):
    """WOW_STATE_DIR turns on several people (wowstats.tenancy): full view
    behind a login proxy only, and the MCP built with the registry's checks."""
    if not (env.get("WOW_STATE_DIR") or "").strip():
        return None
    if app.view != "full" or app.auth_mode != "proxy":
        raise ConfigError("WOW_STATE_DIR (several people) needs VIEW=full and AUTH=proxy: the login proxy says who "
                          "is asking.")
    from wowstats import tenancy as T

    if app.mcp is not None and (env.get("MCP_AUTH") or "oauth").strip().lower() == "none":
        raise ConfigError("WOW_STATE_DIR (several people) with MCP_AUTH=none: the MCP couldn't tell who is asking. "
                          "Use MCP_AUTH=oauth.")
    t = T.Tenancy(env)
    if app.mcp is not None:
        app.mcp.attach_tenancy(t)
    return t


def prebuilt_apps(app: App, tenancy=None) -> list[App]:
    """Whose answers the builder keeps (wowstats.prebuilt): this process'
    App, or with several people every active person's, the owner first."""
    if tenancy is None:
        return [app]
    users = sorted((u for u in tenancy.registry.users() if u.active), key=lambda u: not u.owner)
    return [tenancy.app_for(u) for u in users]


def recheck_targets(app: App, tenancy=None) -> list[tuple[dict, object]]:
    """Whom the nightly recheck covers: every active person's environment
    (the owner first), each with how to read their newest event."""
    return [(a.env, lambda a=a: _newest(a)) for a in prebuilt_apps(app, tenancy)]


def build_hooks(env: dict, app: App, tenancy=None):
    """What runs with the builds, in the process that builds (this one, or
    each builder: wowstats.buildproc): the memory line and the server's own
    analysis after each rebuild (prebuilt.ON_BUILD). Returns the builder's
    chore, run before each pass (one builder runs it)."""
    from wowstats import ahshared, itemsuffix
    from wowstats import plan as planner

    def chore():
        # The plan's inputs past their two minutes: nobody reads them again.
        planner.prune()
        itemsuffix.refresh(env)
        # The shared auction scans keep PRICE_DAYS days (wowstats.ahshared).
        if tenancy is not None and tenancy.friends_vl:
            ahshared.prune_daily(tenancy.friends_vl, (tenancy.env.get("FRIENDS_VL_DELETE_KEY_FILE") or "").strip())

    # After each rebuild, one `"event":"memory"` line: what the process holds
    # (wowstats.memreport).
    from wowstats import memreport

    prebuilt.ON_BUILD.append(lambda a: memreport.after_build(lambda: prebuilt_apps(app, tenancy)))
    if app.view == "full":
        from wowstats.analysis import auto

        # The server's own analysis (a model the host configured): each
        # person's rebuild checks their played-time timer, the run goes on
        # in the background (wowstats.analysis.auto).
        cfg = auto.service().cfg
        if cfg.on and cfg.auto:
            prebuilt.ON_BUILD.append(
                lambda a: a.analysis_env.get("ANALYSIS_STATE_DIR") and auto.service().on_rebuild(a.env))
    return chore


def main() -> int:
    from wowstats import upstream

    # wago.tools' tables are fetched beside the requests, never in one (upstream.fetch_later): here and in
    # every process this one starts.
    os.environ[upstream.LATER_ENV] = "1"
    env = dict(os.environ)
    try:
        workers = buildproc.workers(env)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    if workers:
        # The builds run in their own processes (wowstats.buildproc): this
        # one serves, every set read from its file as they write it.
        buildproc.attach_front(env)
    try:
        app = App(env)
        tenancy = tenancy_of(env, app)
    except ConfigError as e:
        print(e.code, file=sys.stderr)
        return 2
    srv = serve(app, tenancy)
    if tenancy is not None:
        from wowstats import tenancy as T

        if T.start_reconcile(tenancy, on_change=prebuilt.WAKE.set) is not None:
            print(f"friends: the list in {tenancy.friends_file}, watched every {T.WATCH_S} s (a full pass every "
                  f"{env.get('FRIENDS_RECONCILE_S') or '120'} s)", flush=True)
    # The answers a plain open asks for, built in the background once per new
    # data (wowstats.prebuilt): each person's, the owner first.
    if workers:
        buildproc.start_front(env, workers)
    else:
        prebuilt.start(lambda: prebuilt_apps(app, tenancy), chore=build_hooks(env, app, tenancy))
    if app.mcp is not None:
        # FastMCP on its own port (wowstats.mcp): a bad OIDC issuer stops the
        # start here, like a bad setting.
        try:
            run = app.mcp.start()
        except SystemExit as e:
            print(e.code, file=sys.stderr)
            return 2
        print(f"mcp: on {app.bind}:{run.port}, path {app.mcp.path}", flush=True)
        print("mcp: call log on, one mcp_call line per tool call (docs/mcp.md)", flush=True)
    if app.view == "full":
        from wowstats import analysis

        # The nightly recheck (no model), for every person: each one's own
        # environment, one after another, each in its own child process with
        # a time cap, so one process never rereads every person's history
        # at once (vl-wow, 1 GiB). Before 2026-11-22 it ran for the owner
        # only and a friend's findings went unchecked (external review).
        if analysis.start_schedule(lambda: recheck_targets(app, tenancy)) is not None:
            print("analysis: nightly recheck on, for every person, one at a time", flush=True)
        from wowstats.analysis import auto

        # The server's own analysis after a rebuild: build_hooks, where the builds run.
        cfg = auto.service().cfg
        if cfg.on:
            print(f"analysis: the server's own runs on {cfg.provider}:{cfg.model} ({cfg.auth}), "
                  + (f"after {auto.hours(cfg.stale_s)} of play" if cfg.auto else "off (ANALYSIS_AUTO)")
                  + (f", budget ${cfg.budget:g} a month" if cfg.priced else ", cost unknown (no prices)")
                  + (f", {cfg.tokens_cap:,} tokens a month" if cfg.tokens_cap else ""), flush=True)
        try:
            share = analysis.share_server(env, tenancy)
        except guard.GuardError as e:
            print(e.code, file=sys.stderr)
            return 2
        if share is not None:
            print(f"analysis: the share port on {share.server_address[0]}:{share.server_address[1]}, token in "
                  f"{guard.share_token_path(env)}", flush=True)
    extras = [n for n, m in (("mcp", app.mcp), ("3d", app.model3d)) if m is not None]
    print(f"wow-stats ui on {app.bind}:{app.port}: view {app.view}, auth {app.auth_mode}, "
          f"hosts {', '.join(sorted(app.hosts.names)) or 'loopback and IP addresses only'}, "
          f"ingest {'on' if app.ingest_expected else 'off'}, events {eventstore.describe(app.store.vl_url)} "
          f"(archive {app.store.vl_archive_url or 'off'}), metrics {app.store.vm_url or 'off'}"
          + (f", with {', '.join(extras)}" if extras else "")
          + (f", {workers} builder process{'es' if workers != 1 else ''}" if workers else ", builds in this process"),
          flush=True)
    srv.serve_forever()
    return 0
