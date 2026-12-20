"""Fetching from the few outside hosts the server reads (wago.tools' copies
of Forever's client tables), and writing what came to disk in one step.
Shared by wowstats.items, itemcard, talents and the KB."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from email.utils import parsedate_to_datetime
from pathlib import Path

from wowstats import __version__

WAGO_URL = "https://wago.tools"
PRODUCT = "wowf"  # WoW Forever on wago.tools
USER_AGENT = f"wow-stats/{__version__}"
MAX_FILE = 48 * 1024 * 1024

# The origins fetch() may reach: the fixed upstream. Config (MODEL3D_WAGO_URL)
# and tests add theirs with allow(); nothing a request or an upstream answer
# carries ever does (CodeQL #42, py/partial-ssrf). No image host: the icons
# come from the person's own game client (wowstats.clienticons).
ALLOWED: set[tuple[str, str, int | None]] = {("https", "wago.tools", 443)}
_PORTS = {"https": 443, "http": 80}

# The values that go into URLs and paths, each a strict shape: an icon name
# from a request path, a build from wago.tools' own JSON, a table or product from the
# code. Real icon names carry hyphens (ui-hud-actionbar-keyring); none is over
# 76 characters (Forever 1.60.1, 2026-11-22).
ICON_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
ICON_SIZE = re.compile(r"small|medium|large")
BUILD = re.compile(r"[0-9]{1,4}(?:\.[0-9]{1,7}){3}")
PRODUCT_NAME = re.compile(r"[a-z0-9_]{1,32}")
# Every client table the server and its tools read from wago.tools.
WAGO_TABLES = frozenset({
    "AreaTable", "ArmorLocation", "CharBaseInfo", "ChrClasses", "ChrRaces", "CurvePoint", "GroupFinderActivity",
    "Item", "ItemAppearance",
    "ItemArmorQuality", "ItemArmorShield", "ItemArmorTotal", "ItemDamageOneHand", "ItemDamageOneHandCaster",
    "ItemDamageRanged", "ItemDamageThrown", "ItemDamageTwoHand", "ItemDamageTwoHandCaster", "ItemDamageWand",
    "ItemBonus", "ItemEffect", "ItemLimitCategory", "ItemModifiedAppearance", "ItemNameDescription",
    "ItemSet", "ItemSetSpell", "ItemSparse", "ItemSubClass",
    "ItemXItemEffect", "ManifestInterfaceData", "RandPropPoints", "SkillLine", "SkillLineAbility", "Spell",
    "SpellAuraOptions", "SpellAuraRestrictions", "SpellCastTimes", "SpellCastingRequirements", "SpellCooldowns",
    "SpellDuration", "SpellEffect", "SpellEquippedItems", "SpellItemEnchantment", "SpellLevels", "SpellMisc",
    "SpellName", "SpellPower", "SpellRadius", "SpellReagents", "SpellTotems", "Talent", "TalentTab", "TaxiNodes",
    "TaxiPath",
    "TotemCategory", "TraitCurrencySource", "TraitDefinition",
    "TraitDefinitionEffectPoints", "TraitEdge", "TraitNode", "TraitNodeEntry", "TraitNodeXTraitNodeEntry",
    "TraitTree", "TraitTreeXTraitCurrency", "TraitCond", "TraitNodeGroupXTraitCond", "TraitNodeGroupXTraitNode",
    "TraitCurrency",
})


class Upstream(Exception):
    pass


class _Temporary(Upstream):
    def __init__(self, message: str, retry_after: str | None = None, retry: bool = True):
        super().__init__(message)
        self.retry = retry  # a 5xx or no answer at all; a 408 or a 429 is the client's, never retried
        self.delay = 0.0
        if retry_after:
            if retry_after.isascii() and retry_after.isdigit():
                self.delay = float(retry_after)
            else:
                with contextlib.suppress(ValueError, TypeError, OverflowError):
                    self.delay = parsedate_to_datetime(retry_after).timestamp() - time.time()


def _origin(url: str) -> tuple[str, str, int | None]:
    u = urllib.parse.urlsplit(url)
    return u.scheme, (u.hostname or "").lower(), u.port or _PORTS.get(u.scheme)


def allow(url: str) -> str:
    """Let fetch() reach `url`'s origin (scheme, host, port): a configured
    upstream, or a test's local server. Never called with request input."""
    ALLOWED.add(_origin(url))
    return url


def allowed(url: str) -> bool:
    try:
        u = urllib.parse.urlsplit(url)
        return u.username is None and u.password is None and _origin(url) in ALLOWED
    except ValueError:  # a bad port
        return False


# Each check below is a direct fullmatch on a module-level pattern, one value
# per `if`: CodeQL's request-forgery query only takes that shape as a guard (a
# helper handed the pattern, or `in` a frozenset, left alert #42 open).
def _str(value, what: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"not a {what}")  # the value is never echoed: it may be anything
    return value


def builds_url(base: str, product: str) -> str:
    """wago.tools' latest build of `product`."""
    product = _str(product, "product")
    if not PRODUCT_NAME.fullmatch(product):
        raise ValueError("not a product")
    return f"{base.rstrip('/')}/api/builds/{urllib.parse.quote(product, safe='')}/latest"


def build_of(body: bytes | None) -> str:
    """The build in builds_url()'s answer; ValueError when there is none or
    it isn't one (wago.tools' answer is data, like a request)."""
    d = json.loads(body or b"{}")
    version = str(d.get("version") if isinstance(d, dict) else None)
    if not BUILD.fullmatch(version):
        raise ValueError("not a build")
    return version


def table_url(base: str, table: str, build: str) -> str:
    """One client table of one build, as CSV."""
    if table not in WAGO_TABLES:
        raise ValueError("not a listed table")
    build = _str(build, "build")
    if not BUILD.fullmatch(build):
        raise ValueError("not a build")
    return f"{base.rstrip('/')}/db2/{urllib.parse.quote(table, safe='')}/csv?build={urllib.parse.quote(build, safe='')}"


def same_origin(url: str):
    """The redirect rule for a fixed host: only to the same scheme, host and
    port as `url`."""
    want = urllib.parse.urlsplit(url)

    def ok(new: str) -> bool:
        u = urllib.parse.urlsplit(new)
        return (u.scheme, u.hostname, u.port) == (want.scheme, want.hostname, want.port) and not u.username

    return ok


class _Redirects(urllib.request.HTTPRedirectHandler):
    """urllib follows a redirect anywhere; this one only where `allow` says
    (2026-11-20 server review, info 4). Off it, the redirect itself comes back
    as an HTTPError with its code."""

    def __init__(self, allow):
        self.allow = allow

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.allow(urllib.parse.urljoin(req.full_url, newurl)):
            raise urllib.error.HTTPError(req.full_url, code, "redirect off the allowed hosts", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urlopen(req: urllib.request.Request, timeout: float, allow=None):
    """urllib.request.urlopen, with redirects followed only where `allow`
    (a function of the new URL) says; by default to the same origin."""
    return urllib.request.build_opener(_Redirects(allow or same_origin(req.full_url))).open(req, timeout=timeout)


def fetch(url: str, timeout: int = 30) -> bytes | None:
    """GET a URL: the body, None on a 404, Upstream on anything else, before
    any request when it isn't on an allowed origin."""
    if not allowed(url):
        raise Upstream("not an allowed upstream")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(req, timeout=timeout) as r:  # allowed origins only; redirects stay on them
            body = r.read(MAX_FILE + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        message = f"{urllib.parse.urlsplit(url).hostname} answered {e.code}"
        if e.code in (408, 429, 500, 502, 503, 504):
            raise _Temporary(message, e.headers.get("Retry-After") if e.headers else None,
                             retry=e.code >= 500) from None
        raise Upstream(message) from None
    except (urllib.error.URLError, http.client.IncompleteRead, TimeoutError, OSError) as e:
        raise _Temporary(f"{urllib.parse.urlsplit(url).hostname} unreachable: {e}") from None
    if len(body) > MAX_FILE:
        raise Upstream(f"{urllib.parse.urlsplit(url).hostname}: file too large")
    return body


# A batch job's patience with wago.tools (fetch_patiently): on 16 Dec 2026 wago.tools answered 504 and timed
# out for about ten minutes, and two exports in CI failed on their first error. The time a process spends on
# failed tries and the waits between them is one budget for all its fetches, so an outage costs a job
# RETRY_BUDGET_S at most however many tables it reads (the rebuild check runs ~13 exports in about two
# minutes, under GitHub's 6-hour job limit by far); a request the server answers never waits (fetch).
RETRY_BUDGET_S = 300.0
RETRY_FIRST_S = 5.0
RETRY_MOST_S = 60.0
_RETRY_SPENT = [0.0]


def fetch_patiently(url: str, timeout: int = 180, budget: float | None = None, sleep=time.sleep) -> bytes | None:
    """fetch() for an export or a check: a 5xx, a timeout or no connection is tried again after 5, 10, 20...
    seconds (at most 60, longer when Retry-After says so) while the process' retry budget lasts
    (RETRY_BUDGET_S, or WAGO_RETRY_BUDGET_S in the environment); a 4xx never is. Once the budget is spent,
    Upstream names the host, the tries and the last error."""
    if budget is None:
        budget = float(os.environ.get("WAGO_RETRY_BUDGET_S") or RETRY_BUDGET_S)
    host = urllib.parse.urlsplit(url).hostname
    wait, tries = RETRY_FIRST_S, 0
    while True:
        tries += 1
        start = time.monotonic()
        try:
            return fetch(url, timeout)
        except _Temporary as e:
            if not e.retry:
                raise
            _RETRY_SPENT[0] += time.monotonic() - start
            pause = min(max(wait, e.delay), RETRY_MOST_S)
            if _RETRY_SPENT[0] + pause > budget:
                raise Upstream(f"{host} still failing after {tries} tries, {_RETRY_SPENT[0]:.0f} s of this job's "
                               f"{budget:.0f} s retry budget spent: {e}") from None
            print(f"{host}: {e}; trying again in {pause:.0f} s", file=sys.stderr)
            sleep(pause)
            _RETRY_SPENT[0] += pause
            wait *= 2


# A process that serves pages (`ui` and its builders) never waits for wago.tools in a request: the item,
# card, talent and KB tables a request finds missing or a day old are fetched in their own thread
# (fetch_later), and the request goes on with what is on disk or in memory. On 17 Dec 2026 a release's
# local demo check held its page busy past 6 minutes: an answer waited on a table download (120 to 180 s
# a table, several tables) while wago.tools was slow; a stand-in that never sent a table did it every
# time. An answer made without a table records its file as an input (note_table, wowstats.answerdeps), so
# that answer alone is made again once the file is there. Never in the data mark: a table landing there
# dropped every answer, the characters' list too (the 3D check's 500s, 17 Dec 2026). `ui` turns it
# on for itself and every process it starts (its builders, their gear workers); off (a test, the
# publisher, a CLI), the caller fetches, as before.
LATER_ENV = "WOW_TABLES_LATER"
_LATER_LOCK = threading.Lock()
_LATER: set[int] = set()


def fetch_later(owner, work, table: Path | None = None) -> bool:
    """In a serving process (LATER_ENV): `work()` runs in its own thread,
    one at a time per `owner`, and True says the caller goes on without
    waiting; the answer being worked out records `table` (the file `work`
    writes) as its input, so it is made again once the file is there.
    False: the caller fetches itself."""
    if os.environ.get(LATER_ENV) != "1":
        return False
    note_table(table)
    with _LATER_LOCK:
        if id(owner) in _LATER:
            return True
        _LATER.add(id(owner))

    def run():
        try:
            work()
        except Exception as e:  # noqa: BLE001 - a table that didn't come: tried again at its next ask
            print(f"wago.tools tables: {e!r}", file=sys.stderr, flush=True)
        finally:
            with _LATER_LOCK:
                _LATER.discard(id(owner))

    threading.Thread(target=run, name="wago-tables", daemon=True).start()
    return True


def fetch_now(owner, work) -> bool:
    """`work()` here and now, in fetch_later's slot for `owner`: a reader
    meanwhile goes on without waiting, as with fetch_later, and never starts
    a second download (wowstats.warmup's item cards). False: one is under
    way already."""
    with _LATER_LOCK:
        if id(owner) in _LATER:
            return False
        _LATER.add(id(owner))
    try:
        work()
    except Exception as e:  # noqa: BLE001 - a table that didn't come: tried again at its next ask
        print(f"wago.tools tables: {e!r}", file=sys.stderr, flush=True)
    finally:
        with _LATER_LOCK:
            _LATER.discard(id(owner))
    return True


def note_table(table: Path | None) -> None:
    """The answer being worked out read `table` as it is now (missing, or
    a day old): an input of it (wowstats.answerdeps), like a state file."""
    if table is not None:
        from wowstats import answerdeps

        answerdeps.note("file:" + str(table), answerdeps.file_digest(str(table)))


def cached_icon(cache: Path | None, size: str, name: str) -> bytes | None:
    """The hosted demo's client icon: <cache>/icons/<size>/<name>.png
    (tools/fixtures/demo_icons.py), or the .jpg an archive before
    demo-3d-11 carries; None without one. Nothing is fetched."""
    if cache is None or not isinstance(size, str) or not ICON_SIZE.fullmatch(size):
        return None
    if not isinstance(name, str) or not ICON_NAME.fullmatch(name):
        return None
    # Resolve symlinks before checking the boundary. The trailing separator
    # keeps a sibling with the same prefix outside the folder.
    root = os.path.realpath(cache / "icons")
    for ext, ok in (("png", lambda b: b.startswith(b"\x89PNG\r\n\x1a\n")),
                    ("jpg", lambda b: b.startswith(b"\xff\xd8\xff") and b.endswith(b"\xff\xd9"))):
        candidate = os.path.realpath(os.path.join(root, size, f"{name}.{ext}"))
        if not candidate.startswith(root + os.sep):
            return None
        with contextlib.suppress(OSError):
            body = Path(candidate).read_bytes()
            if ok(body):
                return body
    return None


def write_file(path: Path, data: bytes) -> None:
    """Write a file whole or not at all (a temporary file, then a rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".part-")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
