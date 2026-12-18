"""`wow-forever-coach publish`: the sites friends see, as static files.

Two bundles from one pass over the stores, written side by side:

  public/   the public view (wow_forever_coach.redact), served at /
  zogzog/   the full content (other players, gold, prices, people, the
            timeline, 3D), served at ZOGZOG_PATH (default /zogzog/), with
            every data file sealed: AES-256-GCM under ZOGZOG_KEY_FILE, a
            random 96-bit nonce per file and the file's path as associated
            data, named by a keyed hash of that path (sealed_name). The page takes the key from the link's fragment
            (/zogzog/#<key>), which browsers never send to a server.

No Ask links, MCP, LogsQL box or write endpoint in either: those live only on
the dynamic full view behind its login. The 3D view's files (models and
textures the person's own shipper sent: wow_forever_coach.assets) are copied in, in
clear, under model3d/file/<id>: only those the bundle's characters' recipes
need, and only from that person's own store.

Rebuilt when the event count or newest timestamp changes, when the
Battle.net data in vm-wow changed (the exporter refreshes each profile,
look and equipment once a day, with or without a game session: a hash of
them, Store.profile_fingerprint), or when the bundle is older than
MAX_AGE_S whatever happened: Blizzard's API terms keep Battle.net data (the
look from the profile API, the token) at most 30 days, and a daily
rebuild keeps every copy in the bundle far inside that.

Each build is written in <out>/.build-<n>/, renamed to <out>/b<n>/ when
complete, and <out>/current is swapped to it in one rename; older builds
are removed. A failed build removes its own folder; one a killed run left
behind goes at the next run, once nothing in it changed for STALE_BUILD_S
(sweep_builds). The static server (wow_forever_coach.static) reads
<out>/current. Environment: as `wow-forever-coach ui` (EVENTS_STORE, VL_URL, VL_ARCHIVE_URL,
VM_URL, MODEL3D_CACHE_DIR...), plus PUBLISH_DIR, PUBLISH_INTERVAL (600),
ZOGZOG_PATH (/zogzog/, empty: no zogzog bundle), ZOGZOG_KEY_FILE,
ZOGZOG_LINK_BASE (the site's address, for `zogzog-key link`),
PUBLISH_PUSH_URL and PUBLISH_PUSH_TOKEN_FILE (push each build to a
static server's upload port instead of sharing a volume: wow_forever_coach.static;
every address the name resolves to gets it, so with a headless Service each
pod does), PLAUSIBLE_DOMAIN (off when empty), PLAUSIBLE_SCRIPT and
PLAUSIBLE_API (see analytics()), ANALYSIS_SHARE_URL (the full view's
/zogzog/ analysis lines, wow_forever_coach.shareport.share_server; empty: none),
HELP_KEY_FILE and HELP_MCP_URL (the MCP help page, /help/#<key>, sealed under
its own key: wow_forever_coach.mcp.helppage; unset or no such file: no help page),
RENDER_URL, RENDER_BUDGET_S and RENDER_TIMEOUT_S (each past level's picture,
from the renderer: wow_forever_coach.pictures; empty: past levels show the 3D model).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shutil
import socket
import sys
import tarfile
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from wow_forever_coach import (
    __version__,
    armory,
    bar,
    character3d,
    coverage,
    dataversions,
    forever,
    gearmode,
    guard,
    itemcard,
    itemsuffix,
    memreport,
    names,
    notice,
    pictures,
    redact,
    talents,
    tenancy,
    ui,
)
from wow_forever_coach import assets as m3d_assets
from wow_forever_coach import model3d as m3d
from wow_forever_coach.analysis import budget, verify
from wow_forever_coach.plan import planner
from wow_forever_coach.sitesettings import PageSettings, fetch_users
from wow_forever_coach.tenancy import SLUG_RE

MAX_AGE_S = 86400
KEEP = 2  # builds kept besides current, for a request in flight during the swap
# A .build-* folder nothing wrote to for this long belongs to a run that died
# (killed, out of memory, the container stopped): a live build writes files
# every few seconds, and its slowest step (a level's picture) times out in
# minutes. Another publisher's build on the same folder is younger and stays.
STALE_BUILD_S = 3600
ENC = ".enc"
ASK = re.compile(r'\s*<section id="askbox".*?</section>', re.S)
DEBUG = re.compile(r'\s*<details id="debug".*?</details>', re.S)


class PublishError(RuntimeError):
    """A bundle that would show something broken: nothing is published."""


def log(*a) -> None:
    print(datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "publish:", *a, flush=True)


# ------------------------------------------------------------------ the key


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def read_key(path: str) -> bytes | None:
    try:
        raw = Path(path).read_text().strip()
    except OSError:
        return None
    key = unb64u(raw)
    if len(key) != 32:
        raise SystemExit(f"{path}: not a 256-bit key (43 base64url characters)")
    return key


def new_key(path: str) -> str:
    """A fresh 256-bit key, written 0600; returns it as the link's fragment."""
    k = b64u(secrets.token_bytes(32))
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(k + "\n")
    os.replace(tmp, p)
    return k


def seal(key: bytes, path: str, data: bytes) -> bytes:
    """nonce (12 bytes) + AES-256-GCM ciphertext and tag; `path` (the URL
    path inside the bundle, as the page asks for it) is the associated data,
    so a file can't be swapped for another."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(key).encrypt(nonce, data, path.encode())


# The label keeps the name before 1.0.0: web/app.js derives the same names, and the links out there stay.
NAMES_LABEL = b"wow-stats zogzog file names v1"


def sealed_name(key: bytes, path: str) -> str:
    """Where the sealed file for `path` (data/char/<Name>.json...) lives in
    the bundle: data/<HMAC-SHA256 of the path>.enc, under a key derived from
    the link's key. A name in the clear would say which characters exist,
    hidden or not (a 200 against a 404; security review 2026-11-20, finding
    4). The page computes the same name (web/app.js sealedUrl). The seal's
    associated data stays the path itself."""
    names_key = hmac.new(key, NAMES_LABEL, hashlib.sha256).digest()
    return "data/" + b64u(hmac.new(names_key, path.encode(), hashlib.sha256).digest()) + ENC


def unseal(key: bytes, path: str, blob: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    return AESGCM(key).decrypt(blob[:12], blob[12:], path.encode())


# ------------------------------------------------------------------ bundles


def url_part(s) -> str:
    """As the page's encodeURIComponent writes it."""
    return urllib.parse.quote(str(s), safe="-_.!~*'()")


def data_path(what: str, *parts) -> str:
    return "data/" + "/".join([what, *(url_part(p) for p in parts)]) + ".json"


class Bundle:
    def __init__(self, root: Path, key: bytes | None = None):
        self.root, self.key, self.files = root, key, 0
        self.item_ids: set[int] = set()
        self.unnamed: dict[str, set[int]] = {"item": set(), "quest": set()}

    def put(self, rel: str, body: bytes) -> None:
        """rel: the URL path inside the bundle; on disk, its decoded form,
        which must stay inside the bundle (names.inside: every bundle file
        is written here)."""
        try:
            p = names.inside(self.root, rel)
        except names.Escape as e:
            raise PublishError(str(e)) from None
        if self.key is not None and rel.startswith("data/"):
            p = self.root / sealed_name(self.key, rel)
            body = seal(self.key, rel, body)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)
        self.files += 1

    def json(self, rel: str, obj) -> None:
        self.item_ids |= itemcard.item_ids(obj)
        for kind, iid in unnamed(obj):
            self.unnamed[kind].add(iid)
        self.put(rel, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode())


def unnamed(obj):
    """(kind, id) of every item or quest an answer shows by id alone: a
    dict with an "item_id" or a "quest_id" and no "name"."""
    if isinstance(obj, dict):
        for kind in ("item", "quest"):
            iid = obj.get(f"{kind}_id")
            if isinstance(iid, int) and iid > 0 and not obj.get("name"):
                yield kind, iid
        for v in obj.values():
            yield from unnamed(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from unnamed(v)


# ------------------------------------------------------------------ analytics

DOMAIN = re.compile(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
# A path on the site's own origin: one leading slash, never two (//host is
# another origin), no scheme, nothing to escape.
OWN_PATH = re.compile(r"^/(?!/)[A-Za-z0-9._~/-]*$")


def analytics(env: dict) -> dict | None:
    """Plausible on the two static sites and every page of the live full
    view (wow_forever_coach.ui, Handler.send), off unless PLAUSIBLE_DOMAIN is set
    (a standalone install tracks nobody by default). Pageviews only, through
    Plausible's `manual` script: no hash routing, no outbound-link or file
    download events, and the page sends its address itself, as the bundle's
    path alone (stats.js): never the #fragment, where /zogzog/'s key lives,
    nor the query. PLAUSIBLE_SCRIPT and PLAUSIBLE_API are paths on the site's
    own origin, which your reverse proxy sends to Plausible (its
    /js/script.manual.js and /api/event): the page's CSP stays 'self' and the
    browser never calls a third party. One PLAUSIBLE_DOMAIN for every host
    (the public page, each friend's, the full view): one Plausible site,
    told apart by Plausible's Hostname filter."""
    domain = env.get("PLAUSIBLE_DOMAIN", "").strip().lower()
    if not domain:
        return None
    script = env.get("PLAUSIBLE_SCRIPT", "/js/script.js").strip()
    api = env.get("PLAUSIBLE_API", "/api/event").strip()
    if not DOMAIN.match(domain):
        raise SystemExit(f"PLAUSIBLE_DOMAIN={domain!r}: a host name, as the site is named in Plausible")
    for name, val in (("PLAUSIBLE_SCRIPT", script), ("PLAUSIBLE_API", api)):
        if not OWN_PATH.match(val):
            raise SystemExit(f"{name}={val!r}: a path on this site (/js/script.js), never another host")
    return {"domain": domain, "script": script, "api": api}


def page(app: ui.App, sealed: bool, model3d_on: bool, stats: dict | None = None, path: str = "/") -> str:
    """index.html for a static bundle: the full-only
    sections kept in zogzog minus the Ask links and the query box. `path`: where
    the bundle is served, the only address the analytics ever send."""
    html = app.dashboard_html(model3d_on=model3d_on)
    if app.view == "full":
        html = DEBUG.sub("", ASK.sub("", html))
    # Home is the bundle's own page; no link to anything behind the login.
    html = bar.fill(html, "./")
    if stats is not None:
        html = html.replace("</head>", ui.stats_tags(stats, "stats.js", path) + "</head>", 1)
    attrs = 'data-static="1"' + (' data-sealed="1"' if sealed else "")
    return html.replace("<html ", f"<html {attrs} ", 1)


def copy_static(app: ui.App, b: Bundle, stats: dict | None = None) -> None:
    web = app.static
    for name in ("app.js", "app.css", "items.js") + (("stats.js",) if stats is not None else ()):
        b.put(name, (web / name).read_bytes())
    bar.write(b, web)
    for name in m3d.OWN:
        b.put(f"model3d/{name}", (web / "model3d" / name).read_bytes())
    b.put("model3d/view.html", m3d.view_page(web / "model3d"))


# The files each bundle holds, by answer, and each answer cut down to its
# shape in wow_forever_coach.redact (PUBLIC, ZOGZOG): a new answer, or a new field in
# one, reaches a static site only once it is listed in both places. No
# "people" in either: other players stay in the live full view (/full/).
FILES = {
    "public": ("config", "chars", "char", "timeline", "snapshot", "model3d", "items", "talents"),
    "zogzog": ("config", "chars", "market", "prices", "char", "journal", "gear", "overview", "timeline", "loot",
               "dungeons", "snapshot", "model3d", "items", "analysis", "talents"),
}


def fetch_analysis(env: dict) -> dict | None:
    """The play analysis' cards and time per level per character from the
    full view (its share port). No text a model wrote reaches the bundle,
    whatever the other side sent: each card's words are rebuilt here from its
    subjects and level (verify.recheck_card), pattern lines are dropped
    (wow_forever_coach.analysis docstring). None is a temporary
    failure; a refusal or an explicit empty answer withdraws the content."""
    url = (env.get("ANALYSIS_SHARE_URL") or "").strip()
    if not url:
        return {"available": False}
    try:
        from wow_forever_coach import guard

        with guard.share_open(url, env) as r:
            a = json.loads(r.read(2_000_000))
    except PermissionError as e:
        log(f"analysis: {e}")
        return {"available": False}
    except urllib.error.HTTPError as e:
        log(f"analysis: HTTP {e.code}")
        return {"available": False} if e.code in (401, 403, 404, 410) else None
    except (OSError, ValueError) as e:
        log(f"analysis: {e}")
        return None
    if isinstance(a, dict) and a.get("available") is False:
        return {"available": False}
    if not isinstance(a, dict) or a.get("available") is not True or not isinstance(a.get("chars"), dict):
        return None
    def cards(xs):
        return [c for c in map(verify.recheck_card, xs if isinstance(xs, list) else []) if c][:4]

    chars = {c: {**{k: v for k, v in x.items() if k not in ("patterns", "nudges")}, "nudges": cards(x.get("nudges"))}
             for c, x in a["chars"].items() if isinstance(x, dict) and x.get("available") and x.get("char") == c}
    return {"available": bool(chars), "chars": chars}


def client_icons(full_app: ui.App):
    """`(icon(name, size) -> bytes | None, strict)`: the game client's icons,
    never another site's. The hosted demo's store carries every one it can
    show (strict: a missing one fails the publish); a person's own come from
    their shipper (ui.App.icon), and one it hasn't sent yet is left out: the
    page draws its own mark for it until the next publish."""
    store = full_app.assets.store if getattr(full_app, "assets", None) is not None else None
    strict = getattr(store, "icon_root", lambda: None)() is not None
    return full_app.icon, strict


def put_items(b: Bundle, tier: str, cards_of=None, icons=None) -> int:
    """The tooltips of every item the bundle's answers name, and their icons
    (both sizes) under data/icon/, sealed in /zogzog/ like every data file:
    which icons a bundle holds would list its loot. Icons come from the game
    client (client_icons), never from another site. Returns the icons written.

    Every item gets an icon: its own, or the game's question mark for an
    item the client tables have no icon for (or don't have at all). A
    missing icon fails a strict (demo) publish with the list (0.2.3:
    Forever's new items, whose icon is only on their appearance, came out
    blank and nothing said so); a person's own is logged and the page draws
    its mark until the shipper sends the file. `cards_of(ids)`:
    the person's cards (ui.App.item_cards: the catalog's, and their item
    facts for what it lacks), else the catalog's. `icons` (client_icons):
    the icons come from there and only there."""
    cat = itemcard.shared()
    ids = sorted(b.item_ids)
    catalog = cat.many(ids)
    cards = cards_of(ids) if cards_of is not None else catalog
    # Written even empty (no catalog, no items): the page always asks for it,
    # and a 404 in a bundle is a bug the browser test looks for.
    b.json("data/items.json", redact.TIERS[tier]("items", {"items": [{"id": int(k), **v} for k, v in cards.items()]}))
    if not getattr(cat, "on", True):
        return 0  # WOW_ITEMS=off: no cards, no icons, the page draws its own marks
    if ids and not catalog and not getattr(cat, "cards", True):
        # No catalog at all (wago.tools down and nothing cached): every item
        # would come out as the question mark. Publish nothing, so the last
        # bundle, icons and all, stays up until the next try.
        raise PublishError(f"{tier}: the item catalog couldn't be read (wago.tools, no cached copy); the last "
                           f"bundle stays up")
    icon_of = {i: (cards.get(str(i)) or {}).get("i") or itemcard.QUESTION for i in ids}
    get, strict = icons if icons else (lambda name, size: None, False)
    n, failed = 0, set()
    for name in sorted(set(icon_of.values()) | {itemcard.QUESTION}):
        for size in itemcard.SIZES:
            body = get(name, size)
            if body is None:
                failed.add(name)
                continue
            b.put(f"data/icon/{size}/{name}.png", body)
            n += 1
    no_card = [i for i in ids if str(i) not in cards]
    if no_card:
        log(f"{tier}: {len(no_card)} item(s) the client tables don't have, shown with the question mark: "
            + ", ".join(map(str, no_card)))
    if failed:
        bad = [f"{i} ({icon_of[i]})" for i in ids if icon_of[i] in failed]
        if strict:
            raise PublishError(f"{tier}: no icon for {len(bad)} item(s), the page would show empty frames: "
                               + ", ".join(bad or sorted(failed)))
        log(f"{tier}: {len(failed)} icon(s) the shipper hasn't sent yet, drawn as the page's own mark: "
            + ", ".join(sorted(failed)[:20]))
    return n


def check_names(b: Bundle, tier: str, cards_of=None) -> None:
    """Every item and quest the bundle shows has a name. One that a source
    names but the answer doesn't fails the publish (a view that skipped the
    lookup: 0.2.3's journal printed "quest 631"); one no source names is
    logged, and the page says "Unknown quest (631)" (an item: its slot,
    with its Wowhead link)."""
    many = cards_of if cards_of is not None else itemcard.shared().many
    cards = many(sorted(b.unnamed["item"])) if b.unnamed["item"] else {}
    items = [i for i in sorted(b.unnamed["item"]) if not (cards.get(str(i)) or {}).get("n")]
    quests = sorted(b.unnamed["quest"])
    missed = [q for q in quests if (forever.quest(q) or {}).get("name")]
    if missed:
        raise PublishError(f"{tier}: {len(missed)} quest(s) shown by id that forever-db names: "
                           + ", ".join(map(str, missed)))
    if quests:
        log(f"{tier}: {len(quests)} quest(s) no source names, shown as Unknown quest: " + ", ".join(map(str, quests)))
    if items:
        log(f"{tier}: {len(items)} item(s) no source names, shown by slot with a Wowhead link: "
            + ", ".join(map(str, items)))


def build_view(app: ui.App, full_app: ui.App, b: Bundle, chars: list[dict], m3d_files: dict[str, set[int]],
               stats: dict | None = None, path: str = "/", shared: dict | None = None,
               canonical: str = "", pics: pictures.Pictures | None = None) -> None:
    """Every answer the page asks for, saved where api() looks for it.
    `m3d_files` gets each character's 3D file ids (its recipes' needs), for
    copy_3d."""
    sealed = b.key is not None
    tier = "public" if app.view == "public" else "zogzog"
    files = FILES[tier]
    full = app.view == "full"
    # Every answer goes through its tier's shape here, the public ones a
    # second time (the App already cut them down): whatever is added between
    # the store and the file stays out.
    out = redact.TIERS[tier]

    def put(what: str, rel: str, fn) -> None:
        if what not in files:
            return
        try:
            body = out(what, fn())
            b.json(rel, body)
        except Exception as e:  # noqa: BLE001 - a store that is down drops one section
            if what not in ("market", "prices"):
                raise
            log(f"{what}: {e}")

    head = None
    # The og tags: the bundle's own first character, through this tier's
    # shape. Never on a sealed page: its HTML is in clear, and a link preview
    # of /zogzog/ named the character with the public page off (outside
    # review, 2026-11-19). It gets the generic preview; the page sets its
    # window title once the data is open.
    if chars and not sealed:
        try:
            dc = app.settings.default_char
            name = dc if dc in {c["char"] for c in chars} else chars[0]["char"]
            head = out("char", app.char(name)).get("header")
        except Exception:  # noqa: BLE001
            head = None
    shell = page(app, sealed, full_app.model3d is not None, stats, path)
    html = ui.og_generic(shell) if sealed else ui.og_tags(shell, head)
    if canonical:  # the site's one address, fixed at build time (an alias host serves the same bundle)
        url = canonical.rstrip("/") + path
        html = html.replace("</head>", f'<link rel="canonical" href="{url}">\n'
                                       f'<meta property="og:url" content="{url}">\n</head>', 1)
    b.put("index.html", html.encode())
    copy_static(app, b, stats)
    feats = {**app.features(), "mcp": False, "debug": False, "static": True, "people": False,
             "players": False, "loot": full}
    put("config", data_path("config"), lambda: feats)
    # Only the bundle's own characters: one hidden by its player stays out of
    # the list too, not just out of the files.
    own = {c["char"] for c in chars}
    put("chars", data_path("chars"), lambda: {**{k: (v if k != "chars" else [c for c in v if c.get("char") in own])
                                                 for k, v in app.chars().items()}, "sources": app.store.sources()})
    if full and feats.get("market"):
        put("market", data_path("market"), app.views.market)
    if full and feats.get("prices"):
        put("prices", data_path("prices"), app.views.prices)
    for c in chars:
        name = c["char"]
        still = put_still(b, full_app, pics, name) if "char" in files else None
        put("char", data_path("char", name), lambda: with_still({**app.char(name), "sources": app.store.sources(),
                                                                "coverage": static_coverage(full_app, tier, name)},
                                                               still))
        if "char" in files:
            copy_icons(b, talents.icon_names(app.char(name)), icons=client_icons(full_app))
        put("journal", data_path("journal", name), lambda: app.journal(name))
        put("gear", data_path("gear", name), lambda: app.gear(name, None))
        put("overview", data_path("overview", name), lambda: app.overview(name))
        tl = app.timeline(name)
        put("timeline", data_path("timeline", name), lambda: tl)
        put("loot", data_path("loot", name), lambda: app.loot(name))
        put("dungeons", data_path("dungeons", name), lambda: app.dungeons(name))
        if "talents" in files:
            # The talent changes as the full view tells them, by the same
            # chain: the stored history (the player's own addons' saves and
            # records) and Battle.net's readings of the last 3 weeks, read
            # from the server's own store (vm-wow, 23 days) as the page is
            # built, never from Battle.net. `generated_at`: when, so a page
            # nobody rebuilt drops the Battle.net part once that is past the
            # store's days (web/app.js BNET_KEPT_DAYS; Blizzard's cap is 30).
            th = app.talent_history(name)
            if th.get("available"):
                put("talents", data_path("talents", name),
                    lambda: {**th, "generated_at": ui.iso(datetime.now(UTC))})
        # Every character gets the file (the page asks for it); those with a
        # kept analysis get their lines.
        sh = ((shared or {}).get("chars") or {}).get(name) or {"available": False}
        put("analysis", data_path("analysis", name), lambda: sh)
        mine = m3d_files.setdefault(name, set())
        if full_app.model3d is not None:
            ans = model_answer(full_app, name, None)
            put("model3d", data_path("model3d", name), lambda: ans)
            mine |= character3d.needs(ans.get("recipe")) | character3d.needs(ans.get("recipe_sd"))
        for lv in tl.get("levels") or []:
            sn = app.snapshot(name, lv)
            if full_app.model3d is not None and sn.get("gear"):
                ans = model_answer(full_app, name, lv)
                put("model3d", data_path("model3d", name, lv), lambda: ans)
                mine |= character3d.needs(ans.get("recipe")) | character3d.needs(ans.get("recipe_sd"))
                sn = {**sn, **put_picture(b, pics, name, lv, ans, store_reader(full_app))}
            put("snapshot", data_path("snapshot", name, lv), lambda: sn)
    if "items" in files:
        put_items(b, tier, full_app.item_cards, client_icons(full_app))
    check_names(b, tier, full_app.item_cards)


def static_coverage(full_app: ui.App, tier: str, name: str) -> dict:
    """The coverage a bundle's character answer carries (owner, 2026-11-22):
    /zogzog/ the full view's, so it says the same lines (its shape keeps
    what they read); the public site a state per source and nothing else
    (wow_forever_coach.coverage.public). Read from the full view: the public App has
    no Battle.net store."""
    cov = full_app.coverage(name)
    return cov if tier == "zogzog" else coverage.public(cov)


def put_picture(b: Bundle, pics: pictures.Pictures | None, name: str, level: int, ans: dict,
                read=None) -> dict:
    """The level's picture (wow_forever_coach.pictures) at data/picture/<char>/<level>.webp,
    sealed in /zogzog/, and what the snapshot's answer says of it: drawn,
    pending, or nothing (no renderer, or nothing to draw: the page keeps the
    3D model)."""
    got = pics.get(ans, read) if pics is not None else None
    if got is None:
        return {}
    if got == "pending":
        return {"picture": {"pending": True}}
    b.put(f"data/picture/{url_part(name)}/{int(level)}.{pictures.EXT}", got)
    return {"picture": {"ext": pictures.EXT}}


def put_still(b: Bundle, full_app: ui.App, pics: pictures.Pictures | None, name: str) -> dict | None:
    """The paperdoll's picture: our renderer's still of the 3D model as the
    character is now (its race, look and gear: the 3D view's own answer),
    at data/render/<char>.webp, sealed in /zogzog/. Never Blizzard's render
    (wow_forever_coach.armory). Kept per tenant, character and recipe, so new gear or
    a new look draws it again. Returns the answer's gear.render: {"ext"},
    {"pending": True} (the page says it's on its way), or None (no renderer,
    nothing to draw: the page keeps the 3D toggle)."""
    if pics is None or not pics.on or full_app.model3d is None:
        return None
    ans = model_answer(full_app, name, None)
    scope = f"{getattr(full_app.store, 'account_id', 0)}\t{name}"
    got = pics.get(ans, store_reader(full_app), scope=scope)
    if got is None:
        return None
    if got == "pending":
        return {"pending": True}
    if armory.kind(got) != armory.EXT:
        return None
    b.put(armory.rel(name), got)
    return {"ext": armory.EXT}


def with_still(d: dict, still: dict | None) -> dict:
    """The char answer with the bundle's own word on the picture."""
    if isinstance(d.get("gear"), dict):
        return {**d, "gear": {**d["gear"], "render": still}}
    return d


def copy_icons(b: Bundle, names: set[str], size: str = "medium", icons=None) -> int:
    """The talent frame's icons, from the game client (client_icons), so a
    visitor's browser never calls an outside site. A missing one fails a
    strict (demo) publish with its name; else the frame draws its own mark."""
    if not icons:
        return 0
    get, strict = icons
    got = {name: get(name, size) for name in sorted(names)}
    lost = sorted(name for name, body in got.items() if body is None)
    if lost and strict:
        raise PublishError(f"no client icon for talent(s): {', '.join(lost)}")
    if lost:
        log(f"talent icons the shipper hasn't sent yet: {', '.join(lost[:20])}")
    for name, body in got.items():
        if body is not None:
            b.put(talents.icon_path(name, size), body)
    return len(got) - len(lost)


def model_answer(full_app: ui.App, name: str, level: int | None) -> dict:
    return full_app.model3d.for_char(full_app, name, level)


def store_reader(full_app: ui.App):
    """file id -> its bytes from the person's own store, or None."""
    store = full_app.model3d.store if full_app.model3d is not None else None
    return store.read if store is not None else (lambda fdid: None)


def copy_3d(full_app: ui.App, b: Bundle, per_char: dict[str, set[int]], last: Path | None = None) -> int:
    """The files the bundle's characters' recipes need (and what their
    models name: wow_forever_coach.assets.closure) at model3d/file/<id>, from the
    person's own store; the last build's copy of a file when it has one (a
    file id's content never changes). Logs each character's size. Returns
    the number of files."""
    read_store = store_reader(full_app)
    olds = [last / part / "model3d" / "file" for part in ("public", "zogzog")] if last else []

    def read(fdid: int) -> bytes | None:
        for d in olds:
            p = d / str(int(fdid))
            if p.is_file():
                with contextlib.suppress(OSError):
                    return p.read_bytes()
        return read_store(fdid)

    seen: dict[int, bytes | None] = {}

    def once(fdid: int) -> bytes | None:
        if fdid not in seen:
            seen[fdid] = read(fdid)
        return seen[fdid]

    put: set[int] = set()
    for name, ids in sorted(per_char.items()):
        if not ids:
            continue
        have, missing = m3d_assets.closure(ids, once)
        log(f"3D files for {name} in {b.root.name}: {len(have)} files, {sum(have.values()) / 1e6:.1f} MB"
            + (f", {len(missing)} not on the server yet" if missing else ""))
        for fdid in sorted(set(have) - put):
            b.put(f"model3d/file/{fdid}", once(fdid))
            put.add(fdid)
    return len(put)


# ------------------------------------------------------------------ push


def _push_req(base: str, token: str, method: str, build: str = "", body: bytes | None = None,
              slug: str = "") -> dict:
    q = urllib.parse.urlencode({k: v for k, v in (("slug", slug), ("build", build)) if v})
    url = base + "/bundle" + (f"?{q}" if q else "")
    req = urllib.request.Request(url, data=body, method=method, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def push_targets(url: str) -> list[str]:
    """One base URL per address PUBLISH_PUSH_URL's name resolves to. Behind a
    load-balanced Service the check and the push could each land on any pod,
    and a new pod stayed unready (404, no bundle) until chance sent it one
    (the 0.2.1 rollout); a headless Service lists every pod, ready or not,
    and each gets the build. https keeps the name: its certificate needs it."""
    u = urllib.parse.urlsplit(url.rstrip("/"))
    if u.scheme != "http" or not u.hostname:
        return [url.rstrip("/")]
    out: list[str] = []
    for *_, addr in socket.getaddrinfo(u.hostname, u.port or 80, type=socket.SOCK_STREAM):
        host = f"[{addr[0]}]" if ":" in addr[0] else addr[0]
        base = f"http://{host}:{addr[1]}{u.path}"
        if base not in out:
            out.append(base)
    return out


def push(env: dict, build_dir: Path, slug: str = "") -> None:
    """The build as a tar.gz to every static server that doesn't have it yet
    (each forgets everything on restart: its files live in an emptyDir). One
    that fails doesn't keep the others waiting; the first error is raised
    after all were tried, and the next pass tries again."""
    if not env.get("PUBLISH_PUSH_URL"):
        return
    token = Path(env["PUBLISH_PUSH_TOKEN_FILE"]).read_text().strip()
    tarball: bytes | None = None
    errors: list[Exception] = []
    for base in push_targets(env["PUBLISH_PUSH_URL"]):
        try:
            if _push_req(base, token, "GET", slug=slug).get("build") == build_dir.name:
                continue
            if tarball is None:
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tf:
                    for p in sorted(build_dir.iterdir()):
                        tf.add(p, arcname=p.name)
                tarball = buf.getvalue()
            _push_req(base, token, "PUT", build_dir.name, tarball, slug=slug)
            log(f"pushed {build_dir.name} to {base} ({len(tarball) // 1024} KiB)")
        except (OSError, ValueError) as e:
            log(f"push to {base}: {e}")
            errors.append(e)
    if errors:
        raise errors[0]


BUILD_NAME = re.compile(r"^b\d{1,12}$")


def recover(env: dict, folder: Path, slug: str = "") -> str | None:
    """The live build back from a static pod, into `folder` (its `current`
    pointing at it), when this publisher holds none: its builds live in an
    emptyDir, so after a deploy it had nothing to give the new static pod
    for its whole first build (903 s for two characters, 0.16.0 rollout)
    while the old pod still served the last one. The first pod that sends a
    build wins; one too old to send any (before this release) is skipped.
    The next pass still builds: no state.json comes with it."""
    token = Path(env["PUBLISH_PUSH_TOKEN_FILE"]).read_text().strip()
    q = urllib.parse.urlencode({k: v for k, v in (("slug", slug), ("download", "1")) if v})
    for base in push_targets(env["PUBLISH_PUSH_URL"]):
        req = urllib.request.Request(f"{base}/bundle?{q}", headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                build = r.headers.get("X-Build") or ""
                if r.headers.get("Content-Type") != "application/gzip" or not BUILD_NAME.match(build):
                    continue
                body = r.read()
            folder.mkdir(parents=True, exist_ok=True)
            tmp = folder / f".build-{build[1:]}"
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir()
            with tarfile.open(fileobj=io.BytesIO(body), mode="r:gz") as tf:
                tf.extractall(tmp, filter="data")
            if (folder / "current").exists():  # a build of our own landed meanwhile: it wins
                shutil.rmtree(tmp, ignore_errors=True)
                return None
            os.replace(tmp, folder / build)
            link = folder / ".current.tmp"
            if link.is_symlink() or link.exists():
                link.unlink()
            link.symlink_to(build)
            os.replace(link, folder / "current")
            log(f"{slug or 'site'}: took {build} back from {base} ({len(body) // 1024} KiB)")
            return build
        except (OSError, ValueError, tarfile.TarError) as e:
            log(f"{slug or 'site'}: no build back from {base}: {e}")
    return None


def repush(env: dict, keep: set[str] | None = None) -> None:
    """The stored builds again, without building, to every static server
    that has none or another (sam-dumont/wow-mcp#686): a static pod that restarted comes back
    empty and served 404 on / until the next build finished, minutes later.
    `keep` None: the one site in PUBLISH_DIR. Several people: only the sites
    in `keep` (the active ones), so a removed person's page never comes
    back. A site with no build here is first taken back from a pod that
    serves one (recover). A push that fails is logged; the next look tries
    again."""
    if not env.get("PUBLISH_PUSH_URL"):
        return
    out = Path(env.get("PUBLISH_DIR", "/data/site"))
    sites = [(out, "")] if keep is None else [(out / s, s) for s in sorted(keep)]
    for folder, slug in sites:
        if not (folder / "current").is_dir() and recover(env, folder, slug) is None:
            continue
        try:
            push(env, (folder / "current").resolve(), slug)
        except (OSError, ValueError) as e:
            log(f"{slug or 'site'}: stored build not sent again: {e}")


# ------------------------------------------------------------------ one run


def profile_fingerprint(app: ui.App, before: str | None) -> str | None:
    """vm-wow's fingerprint; when it doesn't answer, the last one seen, so an
    outage neither forces a rebuild nor hides a change (the next pass that
    reaches it compares against the last build)."""
    try:
        return app.store.profile_fingerprint()
    except Exception as e:  # noqa: BLE001 - vm-wow down: judge on the events and the age alone
        log(f"vm-wow: {e}")
        return before


def safe_chars(chars: list[dict]) -> list[dict]:
    """The characters whose name can be a file name (names.valid_char).
    /ingest and the shipper refuse any other; one stored before
    that is skipped here and logged, never written."""
    out = []
    for c in chars:
        if names.valid_char(c.get("char")):
            out.append(c)
        else:
            log(f"skipped a character whose name can't be a file name: {str(c.get('char'))[:80]!r}")
    return out


def publish(env: dict | None = None, force: bool = False, *, zz_key: bytes | None = None, public: bool = True,
            hide_public: frozenset = frozenset(), hide_zogzog: frozenset = frozenset(), slug: str = "",
            canonical: str = "") -> dict:
    """One site. With several people (publish_all) each person's: their key
    (zz_key), whether the public page is on, the characters they hid from
    each bundle, their slug for the push and their site's address."""
    env = dict(os.environ if env is None else env)
    out = Path(env.get("PUBLISH_DIR", "/data/site"))
    out.mkdir(parents=True, exist_ok=True)
    sweep_builds(out)
    zz_path = env.get("ZOGZOG_PATH", "/zogzog/").strip()
    gear_dir = env.get("PUBLISH_GEAR_SETTINGS_DIR")
    gear_env = {**env, "ANALYSIS_STATE_DIR": gear_dir} if gear_dir else env
    env[gearmode.PUBLISHED] = gearmode.for_publish(gear_env)
    base = {**env, "BIND": "127.0.0.1", "AUTH": "none", "MCP_PUBLIC_URL": "", "MCP_AUTH": "",
            "INGEST_PASSWORD": "", "INGEST_PASSWORD_FILE": ""}
    full_app = ui.App({**base, "VIEW": "full"})
    pub_app = ui.App({**base, "VIEW": "public"})
    # The bundles work every answer out: a server's set kept on disk was built
    # under that process's settings, not the ones published (wow_forever_coach.prebuilt).
    full_app.prebuilt._read = pub_app.prebuilt._read = True
    stats = analytics(env)
    pics = pictures.Pictures(env, out, log)
    # The page itself changes with a new version or analytics setting: rebuild
    # then too, not only on new data.
    page_id = hashlib.sha256(json.dumps([dataversions.status(), stats, zz_path, public, sorted(hide_public),
                                         sorted(hide_zogzog), canonical, pics.on, full_app.model3d is not None,
                                         env.get("MODEL3D_MODELS", ""),
                                         full_app.settings.weights, env[gearmode.PUBLISHED], itemsuffix.mark(env)],
                                        sort_keys=True).encode()).hexdigest()[:12]

    state_f = out / "state.json"
    try:
        state = json.loads(state_f.read_text())
    except (OSError, ValueError):
        state = {}
    # Sample before assembly. Assets arriving during the build trigger the next pass.
    asset_store = full_app.model3d.store if full_app.model3d is not None else None
    asset_stamp = list(asset_store.stamp()) if asset_store is not None else []
    newest, count = full_app.event_mark()
    profiles = profile_fingerprint(full_app, state.get("profiles"))
    shared = fetch_analysis(env) if zz_path else {"available": False}
    age = time.time() - float(state.get("built_at", 0))
    if zz_path and zz_key is None:
        kf = env.get("ZOGZOG_KEY_FILE", str(out.parent / "zogzog.key"))
        zz_key = read_key(kf)
        if zz_key is None:
            zz_key = unb64u(new_key(kf))
            # Never the key or the link in a log (outside review, 2026-11-19:
            # the first key's whole link sat in the publisher's log).
            log(f"made a new key for the full-content link in {kf}; "
                "`wow-forever-coach zogzog-key link` prints the link")
            force = True
    help_key = help_key_of(env)
    key_id = hashlib.sha256((zz_key or b"") + b"|" + (help_key or b"")).hexdigest()[:12] if zz_key or help_key else ""
    audience = hashlib.sha256(zz_key or b"").hexdigest()
    share_scope = hashlib.sha256(json.dumps([slug, full_app.store.account_id, full_app.store.vl_url,
                                             full_app.store.vl_archive_url, env.get("ANALYSIS_SHARE_URL"),
                                             zz_path, audience]).encode()).hexdigest()
    last = (out / "current").resolve() if (out / "current").exists() else None
    keep_analysis = (shared is None and last is not None and last.name == state.get("build")
                     and state.get("share_scope") == share_scope)
    shared_id = (state.get("analysis_id") if keep_analysis else
                 hashlib.sha256(json.dumps(shared or {"available": False}, sort_keys=True).encode()).hexdigest()[:12])
    events_changed = state.get("newest") != newest or state.get("event_count") != count
    analysis_changed = (state.get("analysis_id") != shared_id or state.get("share_scope") != share_scope
                        or (shared is not None and state.get("analysis_needs_refresh")))
    why = ("forced" if force else "no build yet" if not (out / "current").exists()
           else "new events" if events_changed
           else "Battle.net data changed" if state.get("profiles", "") != (profiles or "")
           else f"older than {MAX_AGE_S // 3600} h" if age >= MAX_AGE_S
           else "new key" if state.get("key_id") != key_id
           else "new version or page settings" if state.get("page_id") != page_id
           else "analysis changed" if analysis_changed
           else "picture files arrived" if pics.on and pics.files_changed(state.get("pictures_missing") or {},
                                                                           store_reader(full_app))
           else "level pictures pending" if pics.on and state.get("pictures_pending")
           and time.time() >= float(state.get("pictures_retry_at") or 0)
           else "3D assets changed" if asset_stamp and asset_stamp != state.get("asset_stamp") else None)
    if why is None:
        push(env, (out / "current").resolve(), slug)
        return {"built": False, "why": "no new events, no Battle.net change", "newest": newest,
                "built_at": state.get("built_at")}

    if events_changed:
        # Ingest usually runs in another process. Its late rows must also
        # invalidate the character and plan caches used during this build.
        from wow_forever_coach import eventstore

        eventstore.changed(full_app.store.vl_url, full_app.store.account_id)

    t0 = time.time()
    # Builds are named by the second; two in the same second (a forced one
    # right after another, or another publisher's build in progress) take the
    # next free number.
    n = int(t0)
    while (out / f"b{n}").exists() or (out / f".build-{n}").exists():
        n += 1
    build = out / f".build-{n}"
    # One read of the auction scans and one gear_inputs per character for the
    # whole build, both views' (Views.build_scope, as the server's rebuild):
    # outside it the scans were read again every FRESH_S of a build that
    # takes minutes, and gear_inputs worked out again for each answer (sam-dumont/wow-mcp#540).
    scope = contextlib.ExitStack()
    scope.enter_context(full_app.views.build_scope())
    try:
        chars = safe_chars(full_app.views.chars())
        # The public page off: no public/ in the build (the static server answers
        # 404 there), the 3D files gathered in a scratch folder for zogzog.
        # No character at all yet (a new account): the short empty page, public
        # page on or off, so the person's own address says what comes next
        # instead of "Not found". It names nobody; the build that brings the
        # first character (new events) replaces it.
        empty = not chars
        n3d = 0
        pub = Bundle(build / ("public" if public or empty else ".scratch"))
        if empty:
            notice.write_empty(pub)
        elif public:
            pub_files: dict[str, set[int]] = {}
            build_view(pub_app, full_app, pub, [c for c in chars if c["char"] not in hide_public], pub_files, stats,
                       "/", canonical=canonical, pics=pics)
            if full_app.model3d is not None:
                n3d += copy_3d(full_app, pub, pub_files, last)
        if help_key is not None and public:
            from wow_forever_coach.mcp import helppage

            helppage.build(pub, help_key, env.get("HELP_MCP_URL", "").strip() or env.get("MCP_PUBLIC_URL", "").strip())
        zz = None
        if zz_path and zz_key is not None:
            zz = Bundle(build / "zogzog", zz_key)
            zz_files: dict[str, set[int]] = {}
            visible = [c for c in chars if c["char"] not in hide_zogzog]
            build_view(full_app, full_app, zz, visible, zz_files, stats,
                       "/" + zz_path.strip("/") + "/", shared, canonical=canonical, pics=pics)
            if keep_analysis:
                # Copy only this audience's already-screened, sealed answer
                # for characters still visible in its new bundle.
                for c in visible:
                    rel = sealed_name(zz_key, data_path("analysis", c["char"]))
                    old_answer = last / "zogzog" / rel
                    if old_answer.is_file():
                        shutil.copyfile(old_answer, zz.root / rel)
            if full_app.model3d is not None:
                n3d += copy_3d(full_app, zz, zz_files, last)
        shutil.rmtree(build / ".scratch", ignore_errors=True)
        (build / "BUILT").write_text(json.dumps({"at": datetime.now(UTC).isoformat(), "newest": newest}))
        final = out / f"b{n}"
        os.replace(build, final)
    except BaseException:
        # A failed build never takes the site down (current still points at
        # the last good one), and it gives its disk back now.
        shutil.rmtree(build, ignore_errors=True)
        raise
    finally:
        scope.close()
    tmp = out / ".current.tmp"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(final.name)
    os.replace(tmp, out / "current")
    old = sorted((p for p in out.glob("b*") if p.is_dir() and p != final), key=lambda p: p.name)
    for p in old[:-KEEP] if KEEP else old:
        shutil.rmtree(p, ignore_errors=True)
    pics.prune()
    state = {"newest": newest, "event_count": count, "profiles": profiles or "", "built_at": t0,
             "key_id": key_id, "page_id": page_id, "asset_stamp": asset_stamp,
             "build": final.name, "analysis_id": shared_id, "share_scope": share_scope,
             "analysis_needs_refresh": shared is None, **pics.state()}
    state_f.write_text(json.dumps(state))
    push(env, final, slug)
    res = {"built": True, "why": why, "build": final.name, "built_at": t0, "chars": len(chars),
           "public_files": pub.files, "zogzog_files": zz.files if zz else 0, "files_3d": n3d,
           "seconds": round(time.time() - t0, 1)}
    if pics.on:
        res["pictures"] = {"drawn": pics.drawn, "pending": len(pics.pending), "render_s": round(pics.spent, 1)}
    log(json.dumps(res))
    return res


def _last_write(p: Path) -> float:
    newest = p.lstat().st_mtime
    for q in p.rglob("*"):
        try:
            newest = max(newest, q.lstat().st_mtime)
        except OSError:  # removed under us: that build is alive
            return time.time()
    return newest


def sweep_builds(out: Path, now: float | None = None) -> list[str]:
    """Remove the .build-* folders a dead run left in `out` (nothing in them
    changed for STALE_BUILD_S). Never current's target or a b* bundle: only
    unfinished builds are named .build-*. Returns the names removed."""
    now = time.time() if now is None else now
    live = (out / "current").resolve() if (out / "current").exists() else None
    gone = []
    for p in sorted(out.glob(".build-*")):
        if p.is_symlink() or not p.is_dir() or p.resolve() == live:
            continue
        try:
            if now - _last_write(p) < STALE_BUILD_S:
                continue
        except OSError:
            continue
        shutil.rmtree(p, ignore_errors=True)
        gone.append(p.name)
    if gone:
        log(f"removed {len(gone)} abandoned build folder(s): {', '.join(gone)}")
    return gone


def help_key_of(env: dict) -> bytes | None:
    """The help page's own key (never zogzog's: one link opens one page).
    HELP_KEY_FILE unset, or no file there yet: no help page, and no failure."""
    kf = env.get("HELP_KEY_FILE", "").strip()
    if not kf:
        return None
    key = read_key(kf)
    if key is None:
        log(f"HELP_KEY_FILE {kf}: no such file, no help page (a key: 32 random bytes, base64url, 43 characters)")
    return key


def rotate(env: dict | None = None) -> int:
    """A new zogzog key: every old link stops working at the next publish,
    which this run does now."""
    env = dict(os.environ if env is None else env)
    out = Path(env.get("PUBLISH_DIR", "/data/site"))
    kf = env.get("ZOGZOG_KEY_FILE", str(out.parent / "zogzog.key"))
    new_key(kf)
    print(f"New key in {kf}: every old link stops working. `wow-forever-coach zogzog-key link` prints the new one.",
          flush=True)
    publish(env, force=True)
    return 0


def link(env: dict | None = None) -> int:
    """The full-content link, on the terminal of whoever asks for it (never
    in a log): `wow-forever-coach zogzog-key link`."""
    env = dict(os.environ if env is None else env)
    out = Path(env.get("PUBLISH_DIR", "/data/site"))
    kf = env.get("ZOGZOG_KEY_FILE", str(out.parent / "zogzog.key"))
    key = read_key(kf)
    if key is None:
        print(f"no key in {kf} yet: the publisher makes one on its first run", file=sys.stderr)
        return 1
    zz_path = env.get("ZOGZOG_PATH", "/zogzog/").strip() or "/zogzog/"
    sys.stdout.write(env.get("ZOGZOG_LINK_BASE", "").rstrip("/") + "/" + zz_path.strip("/") + "/#" + b64u(key) + "\n")
    return 0


def user_env(env: dict, u: dict) -> dict:
    """One person's settings for a publish run: their tenant and store, their
    own folder, their analysis lines."""
    slug = str(u.get("slug") or "")
    if not SLUG_RE.match(slug):
        raise PublishError(f"bad slug {slug!r}")
    out = Path(env.get("PUBLISH_DIR", "/data/site"))
    e = {**env, "PUBLISH_DIR": str(out / slug), "VL_ACCOUNT_ID": str(int(u["account_id"]))}
    if isinstance(u.get("gear_settings"), dict):
        e[gearmode.PUBLISHED] = u["gear_settings"]
    if u.get("store") == "owner" and "weights" in u:
        e["WEIGHTS"] = u["weights"]
    if u.get("models") in ("hd", "sd"):  # the 3D view's default models, their setting
        e["MODEL3D_MODELS"] = u["models"]
    # Their 3D files (tables, models, textures) from the full view's share
    # port, next to the users list: the publisher has no disk of theirs.
    users = urllib.parse.urlsplit((env.get("USERS_URL") or "").strip())
    if users.scheme in ("http", "https") and users.netloc:
        e["MODEL3D_ASSETS_URL"] = f"{users.scheme}://{users.netloc}/assets/{slug}/"
        e["ITEM_FACTS_URL"] = f"{users.scheme}://{users.netloc}/items/{slug}/"
    share = (env.get("ANALYSIS_SHARE_URL") or "").strip()
    if share:
        e["ANALYSIS_SHARE_URL"] = share + ("&" if "?" in share else "?") + urllib.parse.urlencode({"slug": slug})
    if u.get("store") != "owner":
        from wow_forever_coach.eventstore import events_location, is_sqlite

        # The SQLite store keeps friends in the owner's folder, a file each
        # (VL_ACCOUNT_ID above picks theirs): no store of their own to name.
        friends = events_location(env) if is_sqlite(events_location(env)) else (env.get("FRIENDS_VL_URL") or "").strip()
        if not friends:
            raise PublishError("FRIENDS_VL_URL is unset")
        e.update({"VL_URL": friends, "VL_ARCHIVE_URL": "", "DEFAULT_CHAR": "", "WEIGHTS": "",
                  "HELP_KEY_FILE": "", "ZOGZOG_KEY_FILE": ""})
        # An older share server sends no settings: never inherit the owner's.
        e[gearmode.PUBLISHED] = u.get("gear_settings") or {}
    return e


def user_key(env: dict, u: dict) -> bytes:
    """A person's /zogzog/ key from the registry's line (tenancy.person_key:
    the same one the full view puts in their link)."""
    key = tenancy.person_key(env, int(u["account_id"]), int(u.get("zogzog_gen") or 0), u.get("store") == "owner")
    if key is None:
        raise PublishError("ZOGZOG_MASTER_KEY_FILE is unset or unreadable")
    return key


def publish_all(env: dict | None = None, force: bool = False) -> list[dict]:
    """Every person's site (USERS_URL set): PUBLISH_DIR/<slug>/, sealed with
    their own key (user_key: the owner's ZOGZOG_KEY_FILE until his first new
    link, then like friends', derived from ZOGZOG_MASTER_KEY_FILE), public only when they turned it on, pushed with
    their slug. A slug that left the list loses its folder and its pushed
    copies (the person was deleted, switched off or taken off the friends
    list), and between builds drop_inactive takes it down sooner."""
    env = dict(os.environ if env is None else env)
    out = Path(env.get("PUBLISH_DIR", "/data/site"))
    out.mkdir(parents=True, exist_ok=True)
    res, keep = [], set()
    started = time.time()
    users = [u for u in fetch_users(env) if u.get("status") == "active"]
    # Before any build: a static pod that restarted gets its sites back in
    # seconds, not after every build of this pass.
    repush(env, {str(u.get("slug") or "") for u in users} - {""})
    for u in users:
        slug = str(u.get("slug") or "")
        try:
            e = user_env(env, u)
            # The owner's first generation: None, so publish() reads (or
            # makes) ZOGZOG_KEY_FILE as before.
            key = None if u.get("store") == "owner" and not int(u.get("zogzog_gen") or 0) else user_key(env, u)
            keep.add(slug)
            s = PageSettings.of(u)  # the live public view reads them the same way (wow_forever_coach.sitesettings)
            r = publish(e, force, zz_key=key, public=s.public, hide_public=s.hide_public,
                        hide_zogzog=s.hide_zogzog, slug=slug,
                        canonical=f"https://{u['canonical']}" if u.get("canonical") else "")
            res.append({"slug": slug, **r})
        except Exception as e:  # noqa: BLE001 - one person's store down doesn't stop the others
            log(f"{slug}: {e!r}")
            keep.add(slug)  # never drop a site on an error
            res.append({"slug": slug, "built": False, "why": f"failed: {e!r}", "error": error_line(e),
                        "built_at": last_built(out / slug)})
    drop_sites(env, out, keep)
    send_report(env, res, started)
    return res


def drop_sites(env: dict, out: Path, keep: set[str]) -> None:
    """Every site not in `keep`, from PUBLISH_DIR and every static pod."""
    if not out.is_dir():
        return unpush_others(env, keep)
    for d in out.iterdir():
        if d.is_dir() and tenancy.SLUG_RE.match(d.name) and d.name not in keep:
            shutil.rmtree(d, ignore_errors=True)
            log(f"{d.name}: no longer in the list, site removed")
    unpush_others(env, keep)


# How often, between two builds, the publisher asks who is still active and
# takes down the others' sites: a friend taken off the list (or switched
# off) loses their public page and /zogzog/ link within this, not at the
# next build up to PUBLISH_INTERVAL later (owner, 2026-11-22: removal
# revokes at once). One small read of /users.json and of each static pod's
# list; nothing is built.
REVOKE_S = 60


def drop_inactive(env: dict) -> set[str] | None:
    """The sites of everyone not active in /users.json, gone now; the active
    slugs. A failed read keeps everything (None): a share port that doesn't
    answer is no reason to take anyone's page down."""
    try:
        users = fetch_users(env)
    except Exception as e:  # noqa: BLE001 - the next look, or the next build
        log(f"who is active: {e!r}")
        return None
    keep = {str(u.get("slug") or "") for u in users if u.get("status") == "active"} - {""}
    drop_sites(env, Path(env.get("PUBLISH_DIR", "/data/site")), keep)
    return keep


def wait(env: dict, interval: float, sleep=time.sleep, multi: bool = True) -> None:
    """PUBLISH_INTERVAL until the next build. Every REVOKE_S: drop_inactive
    (several people), then the stored builds to any static pod that lost
    them (repush), so a restarted pod is empty for a minute at most."""
    left = interval
    while left > 0:
        step = min(REVOKE_S, left)
        sleep(step)
        left -= step
        if not multi:
            repush(env)
        elif (keep := drop_inactive(env)) is not None:
            repush(env, keep)


# ------------------------------------------------------------------ the pass, for the owner's overview


def error_line(e: BaseException) -> str:
    """One line for the overview: the error's kind and its first line, short."""
    first = (str(e).strip().splitlines() or [""])[0]
    return f"{type(e).__name__}: {first}"[:200]


def last_built(folder: Path) -> float | None:
    try:
        return float(json.loads((folder / "state.json").read_text()).get("built_at") or 0) or None
    except (OSError, ValueError, AttributeError):
        return None


def ping(url: str, headers: dict | None = None, timeout: float = 5) -> dict:
    """{ok, ms} for one GET, or {ok: False, error} when it fails."""
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=timeout) as r:
            r.read(4096)
        return {"ok": True, "ms": round((time.monotonic() - t0) * 1000)}
    except Exception as e:  # noqa: BLE001 - any failure is the answer
        return {"ok": False, "ms": round((time.monotonic() - t0) * 1000), "error": error_line(e)}


def report_url(env: dict) -> str:
    """Where the pass is reported: PUBLISH_REPORT_URL, else next to USERS_URL
    on the full view's share port (/publisher.json)."""
    url = (env.get("PUBLISH_REPORT_URL") or "").strip()
    if url:
        return url
    users = (env.get("USERS_URL") or "").strip()
    if not users:
        return ""
    p = urllib.parse.urlsplit(users)
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path.rsplit("/", 1)[0] + "/publisher.json", "", ""))


def send_report(env: dict, res: list[dict], started: float) -> None:
    """The pass for the owner's overview (wow_forever_coach.admin): per site whether
    it built and when it last did, the error line if any; whether the
    renderer and the static sites' upload port answer. No content, no
    character, no key. A refused or unreachable report is logged and the
    pass goes on."""
    url = report_url(env)
    if not url:
        return
    render = (env.get("RENDER_URL") or "").strip().rstrip("/")
    push_url = (env.get("PUBLISH_PUSH_URL") or "").strip().rstrip("/")
    upload = None
    if push_url:
        try:
            token = Path(env["PUBLISH_PUSH_TOKEN_FILE"]).read_text().strip()
            upload = ping(push_targets(push_url)[0] + "/bundles", {"Authorization": f"Bearer {token}"})
        except (OSError, KeyError, IndexError) as e:
            upload = {"ok": False, "error": error_line(e)}
    body = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "seconds": round(time.time() - started, 1),
            "version": __version__,
            "renderer": ping(render + "/healthz") if render else None, "upload": upload,
            "sites": [{"slug": r.get("slug"), "built": bool(r.get("built")), "built_at": r.get("built_at"),
                       "error": r.get("error") or ""} for r in res]}
    try:
        guard.share_post(url, json.dumps(body).encode(), env)
    except OSError as e:
        log(f"report to the full view: {e}")


def unpush_others(env: dict, keep: set[str]) -> None:
    """Every static pod drops the sites of people who left, asked for its
    own list: this pod's folders are an emptyDir, so after a restart it
    no longer knows who it pushed."""
    if not env.get("PUBLISH_PUSH_URL"):
        return
    token = Path(env["PUBLISH_PUSH_TOKEN_FILE"]).read_text().strip()
    for base in push_targets(env["PUBLISH_PUSH_URL"]):
        try:
            req = urllib.request.Request(base + "/bundles", headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=30) as r:
                held = json.loads(r.read()).get("slugs") or []
            for slug in sorted(set(held) - keep):
                _push_req(base, token, "DELETE", slug=slug)
                log(f"{slug}: removed from {base}")
        except (OSError, ValueError) as e:
            log(f"sites on {base}: {e}")


def after_pass() -> None:
    """What a pass gathered and nobody reads before the next one, let go
    (sam-dumont/wow-mcp#540), as the server's builder does after each of its passes
    (ui.main's chore, prebuilt's budget.trim): the planner's inputs, kept
    two minutes for a conversation's commands, held here until the next
    build because planner.inputs drops old entries only when it keeps a new
    one; then the heap's free pages back to the system. Then one
    `"event":"memory"` line, as the server logs after each rebuild
    (wow_forever_coach.memreport): what the publisher still holds between passes. No
    App outlives a publish(), so no answer set is listed."""
    import math

    planner.prune(math.inf)  # every entry: the next pass is PUBLISH_INTERVAL away
    budget.trim()
    memreport.after_build(lambda: [])


def main(argv: list[str]) -> int:
    # Two malloc arenas, before any thread (sam-dumont/wow-mcp#540): the builds' thread pools
    # (Views.pool) each got their own, and kept what was freed in them.
    budget.cap_arenas(2)
    loop = "--loop" in argv
    force = "--force" in argv
    interval = int(os.environ.get("PUBLISH_INTERVAL", "600"))
    while True:
        try:
            itemsuffix.refresh(os.environ)
            if os.environ.get("USERS_URL", "").strip():
                for r in publish_all(force=force):
                    if not r["built"]:
                        log(f"{r['slug']}: {r['why']}")
                after_pass()
                if not loop:
                    return 0
                force = False
                wait(dict(os.environ), interval)
                continue
            repush(dict(os.environ))  # before the build: a restarted static pod gets the last one now
            r = publish(force=force)
            after_pass()
            if not r["built"]:
                log(r["why"])
        except Exception as e:  # noqa: BLE001 - one bad run waits for the next
            if not loop:
                raise
            log(f"failed: {e!r}")
        if not loop:
            return 0
        force = False
        wait(dict(os.environ), interval, multi=False)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
