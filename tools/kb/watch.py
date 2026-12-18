"""The knowledge base's watchers: deterministic, no model.

    uv run python tools/kb/watch.py                      # print what changed
    uv run python tools/kb/watch.py --kinds versions     # the upstream versions only
    uv run python tools/kb/watch.py --accept polestar --release v1.2  # the tag the bump checked
    uv run python tools/kb/watch.py --accept official --handoff read.json  # what a step processed
    uv run python tools/kb/watch.py --github --why why.json   # the issues, at the end of a run

Compares what the KB's watch.json knows (the values the KB was last checked
against) with today's:

- client-build: Forever's current client build on wago.tools;
- polestar: the Polestar addon's newest final release on GitHub, its tag a
  plain version (the repository also releases its desktop client,
  `client-v*`, and pre-releases: neither is the addon);
- addons: the latest releases of the install docs' other addons that
  publish on GitHub (the CurseForge- and Wago-only ones have no keyless
  feed: listed, not watched);
- forever-db: Polestar's open quest database, released on its own
  (`data-v<YYYY.MM.N>` releases of Polestar's repository, ahead of the addon
  releases that bundle it): its newest final release. The exports read it
  in place of the copy the Polestar tag carries (tools/kb/checkout.sh);
- foreverdb: ForeverDB.net's addon data, where gear comes from and the stat
  weights (a short hash of its manifest's SHA-256s for the files read,
  tools/foreverdb_sources/export.py `fingerprint`: a new data version whose
  files we read didn't change is no change). Every daily run (owner,
  2026-11-25: "a daily rebuild of static files like addon dependencies or
  ForeverDB"); until then it was held to once a week, which is why the
  2026-11-25 run took nothing;
- official: Blizzard's hotfix and patch-note pages (a page's normalised
  text hash; a forum thread's highest staff post, from Discourse's JSON),
  and every Forever forum thread a Blizzard staff member posted in
  (`staff_threads`, discover_staff_threads: owner, 2026-12-08, "blue posts
  are the most important posts"): a thread found is watched from then on
  as its own `forum-<id>` page, read line by line by the official pass.

The first five are upstream versions (`--kinds versions`): the refresh
job's daily `watch` mode (.github/workflows/kb-refresh.yaml) lands each one
like Dependabot would, with no model at all: the Polestar and forever-db
bumps, the addons' contract check (tools/kb/bump.py), a new client build,
then every export of tools/kb/exporters.py rerun at the new inputs. `official` is prose a model has to read: the weekly
`review` mode checks it here (`--kinds official`, free) and runs the model
pass (tools/kb/refresh.py) only on the pages that changed (owner,
2026-11-22: the deterministic part as often as needed, the model once a
week). `--accept` records what went through, at the value the step that
processed it saw, never a fresh fetch: a fresh read could acknowledge a post
that came in while the model read the thread, or a release newer than the
one the bump checked (Codex review, 2026-11-22). `official` comes from the
model pass's `--handoff` file (tools/kb/refresh.py), `addons` from the
bump's (tools/kb/bump.py addons), `client-build` from the class-reference
export's (tools/class_reference/export.py), `foreverdb` from its bump's
(tools/kb/bump.py foreverdb), `polestar` and `forever-db` from `--release`.
`--github` runs last: a kind
back to its known value (the PR merged) closes its issue; a kind still
changed keeps one issue (label kb-watch) that says why it wasn't merged
(`--why`: {kind: reason}, written by the run's steps), or that the run
stopped before a PR. Each mode keeps only its own kinds' issues.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import web  # noqa: E402
from wow_forever_coach.kb import api  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
STATE = "watch.json"  # the KB document (wow_forever_coach.kb.api)
LABEL = "kb-watch"
TAG = re.compile(r"^v\d+(\.\d+){1,4}$")
# forever-db's own releases in Polestar's repository: data-v2026.11.2.
DATA_TAG = re.compile(r"^data-v\d{4}\.\d{1,2}\.\d{1,3}$")
TITLES = {"client-build": "KB watch: new Forever client build", "official": "KB watch: official patch notes changed",
          "polestar": "KB watch: new Polestar release", "addons": "KB watch: addon releases",
          "foreverdb": "KB watch: new ForeverDB.net data", "forever-db": "KB watch: new forever-db release"}
# Upstream versions, landed without a model; the rest is prose for the weekly review.
VERSIONS = ("client-build", "polestar", "forever-db", "addons", "foreverdb")
# Kinds whose new value comes from --release (a tag), not a step's handoff.
RELEASED = ("polestar", "forever-db")
GROUPS = {"versions": list(VERSIONS), "official": ["official"]}


def kinds_of(names: list[str] | None) -> list[str]:
    """Kind names, `versions` standing for the upstream ones; none given: all."""
    out = [k for n in names or list(TITLES) for k in GROUPS.get(n, [n])]
    bad = [k for k in out if k not in TITLES]
    if bad:
        raise SystemExit(f"unknown kind: {', '.join(bad)}")
    return [k for k in TITLES if k in out]


FOREVERDB_POST = re.compile(r"^https://foreverdb\.net/news/post/forums-us-(\d+)$")  # a US forum post, by id


def _stamp(iso: str | None) -> float:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def thread_entry(forum: str, topic: int) -> dict:
    """A staff thread as watch.json's `official` holds it (tools/kb/allowed.py accepts this shape only)."""
    return {"key": f"forum-{topic}", "kind": "discourse", "url": f"{forum}/t/{topic}.json",
            "page": f"{forum}/t/{topic}", "known": web.UNREAD}


def discover_staff_threads(state: dict, fetch, now: datetime | None = None) -> list[str]:
    """The Forever forum threads with a Blizzard staff post that `official` doesn't watch yet, added to it
    (each a `forum-<id>` discourse page, `known` web.UNREAD so the official pass reads every staff post of it,
    first: changes); their
    keys. The forum's own lists only (robots.txt disallows its search and the staff group pages, and the
    staff's profiles are hidden): the Forever category's latest topics, page by page back to the last scan
    (`known`), a topic with `first_tracked_post` having a staff post; then ForeverDB's news feed, whose
    /news/post/forums-us-<id> items name forum posts, each read on the forum (/posts/<id>.json) and counted
    only when the forum says staff wrote it. A failed page stops the scan where it is and keeps `known`, so
    the next run reads the same window again."""
    cfg = state.get("staff_threads")
    if not cfg:
        return []
    now = now or datetime.now(UTC)
    forum = cfg["forum"]
    watched = {m.group(1) for p in state["official"]
               for m in [re.search(r"/t/(?:[^/]+/)?(\d+)(?:\.json)?$", str(p.get("url") or ""))] if m}
    since = _stamp(cfg.get("known")) or now.timestamp() - 3 * 86400
    found: dict[int, str] = {}
    complete = True
    for page in range(int(cfg.get("max_pages") or 48)):
        status, body = fetch.get(f"{forum}/c/{cfg['category']}/l/latest.json?page={page}")
        try:
            topics = json.loads(body)["topic_list"]["topics"] if status == 200 else None
        except (ValueError, KeyError, TypeError):
            topics = None
        if topics is None:
            complete = False
            print(f"staff threads: latest page {page}: HTTP {status}; the scan stops here", file=sys.stderr)
            break
        for t in topics:
            first = t.get("first_tracked_post")
            if not first or not isinstance(t.get("id"), int) or str(t["id"]) in watched or t["id"] in found:
                continue
            if not web.staff_group(first.get("group") if isinstance(first, dict) else None):
                # An MVP's reply first: the thread counts only when its topic JSON lists a staff post too.
                status, raw = fetch.get(f"{forum}/t/{t['id']}.json")
                try:
                    staff = web.staff_numbers(json.loads(raw)) if status == 200 else None
                except ValueError:
                    staff = None
                if status != 200 and status not in web.GONE:
                    complete = False  # unread: the next run scans this window again
                if not staff:
                    continue
            found[t["id"]] = t.get("title") or ""
        bumped = [_stamp(t.get("bumped_at")) for t in topics if not t.get("pinned")]
        if not topics or (bumped and min(bumped) < since):
            break
    if cfg.get("foreverdb"):
        import xml.etree.ElementTree as ET  # noqa: PLC0415 - only for the feed
        from email.utils import parsedate_to_datetime  # noqa: PLC0415

        status, body = fetch.get(cfg["foreverdb"])
        try:
            channel = ET.fromstring(body).find("channel") if status == 200 else None
        except ET.ParseError:
            channel = None
        if channel is None:
            print(f"staff threads: ForeverDB's feed HTTP {status}", file=sys.stderr)
        for it in channel.findall("item") if channel is not None else []:
            m = FOREVERDB_POST.search((it.findtext("link") or "").strip())
            try:
                when = parsedate_to_datetime(it.findtext("pubDate") or "").timestamp()
            except (TypeError, ValueError):
                continue
            if not m or when < since:
                continue
            status, raw = fetch.get(f"{forum}/posts/{m.group(1)}.json")
            try:
                post = json.loads(raw) if status == 200 else None
            except ValueError:
                post = None
            if isinstance(post, dict) and post.get("staff") is True and isinstance(post.get("topic_id"), int) \
                    and str(post["topic_id"]) not in watched:
                found.setdefault(post["topic_id"], "")
    for topic in sorted(found):
        state["official"].append(thread_entry(forum, topic))
    if complete:
        cfg["known"] = now.isoformat(timespec="seconds").replace("+00:00", "Z")
    return [f"forum-{t}" for t in sorted(found)]


def current(state: dict, fetch, gh, kinds: list[str] | None = None) -> dict:
    """Today's value of every watched thing of `kinds` (default all), as
    {kind: {key: value}}; a value that can't be read is None (said in the
    issue, never a change). A kind not asked for is {} and nothing is fetched
    for it."""
    kinds = list(TITLES) if kinds is None else kinds
    out: dict[str, dict] = {k: {} for k in TITLES}
    if "client-build" in kinds:
        b = state["client_build"]
        status, body = fetch.get(b["url"])
        try:
            out["client-build"]["build"] = json.loads(body)["version"] if status == 200 else None
        except (ValueError, KeyError):
            out["client-build"]["build"] = None
    for p in state["official"] if "official" in kinds else []:
        status, body = fetch.get(p["url"])
        out["official"][p["key"]] = web.official_version(p["kind"], body) if status == 200 else None
    if "polestar" in kinds:
        ps = state["polestar"]
        out["polestar"]["release"] = (forward(gh, ps["repo"], ps["known"], polestar_release(gh, ps["repo"]))
                                      if gh else None)
    if "forever-db" in kinds:
        fd = state["forever_db"]
        out["forever-db"]["release"] = (forward(gh, fd["repo"], fd["known"], forever_db_release(gh, fd["repo"]))
                                        if gh else None)
    for a in state["addons"] if "addons" in kinds else []:
        if a.get("repo"):
            out["addons"][a["name"]] = addon_release(gh, a) if gh else None
    if "foreverdb" in kinds:
        status, body = fetch.get(state["foreverdb"]["manifest"])
        try:
            out["foreverdb"]["data"] = foreverdb().fingerprint(json.loads(body)) if status == 200 else None
        except (ValueError, AttributeError, TypeError, foreverdb().Refused):
            out["foreverdb"]["data"] = None
    return out


def version_key(tag: str | None) -> tuple[int, ...]:
    """A tag's numbers in order (`bundle/v12.13.0+v1.1.5` is 12, 13, 0, 1, 1, 5)."""
    return tuple(int(n) for n in re.findall(r"\d+", tag or ""))


def older(tag: str | None, than: str | None) -> bool:
    a, b = version_key(tag), version_key(than)
    return bool(a and b) and a < b


def forward(gh, repo: str, known: str | None, latest: str | None) -> str | None:
    """`latest`, never a version back from `known` while known's release still
    exists: then `known` (no change). 2026-11-24: wowsims/exporter's v3.2.11
    release went away (the tag stayed), GitHub's Latest fell back to v3.2.10
    and the watch moved `known` back without a word (sam-dumont/wow-mcp#211). A known release
    that is gone (404) lets the older one through: it is what people can
    install now, and the bump says so in its commit (`moved_back`)."""
    if older(latest, known) and not gh.release_gone(repo, known):
        return known
    return latest


def addon_release(gh, addon: dict) -> str | None:
    """The release of an addon the watch and the bump compare with its `known`."""
    return forward(gh, addon["repo"], addon.get("known"), gh.latest_release(addon["repo"]))


def moved_back(state: dict, checked: dict[str, str]) -> list[str]:
    """What a step takes that is older than what the KB knew, said in its commit."""
    return [f"{a['name']} back to {checked[a['name']]} ({a['known']}'s release is gone upstream)"
            for a in state["addons"] if a["name"] in checked and older(checked[a["name"]], a.get("known"))]


def today():
    return datetime.now(UTC).date()


def foreverdb():
    """tools/foreverdb_sources/export.py, by path (tools/kb has an export.py of its own)."""
    if "foreverdb_export" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "foreverdb_export", ROOT / "tools" / "foreverdb_sources" / "export.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["foreverdb_export"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["foreverdb_export"]


def polestar_release(gh, repo: str) -> str | None:
    """Polestar's newest final addon release: GitHub's Latest when its tag is a
    plain version, else the newest plain-version release that is neither a
    draft nor a pre-release. None when there is none (not a change)."""
    tag = gh.latest_release(repo)
    if tag and TAG.match(tag):
        return tag
    return next((r["tag_name"] for r in gh.list_releases(repo)
                 if not r.get("draft") and not r.get("prerelease") and TAG.match(str(r.get("tag_name") or ""))),
                None)


def forever_db_release(gh, repo: str) -> str | None:
    """forever-db's newest final release (`data-v<YYYY.MM.N>`), neither a
    draft nor a pre-release; None when there is none (not a change). Its
    releases share the repository with the addon's and the client's."""
    tags = [str(r.get("tag_name") or "") for r in gh.list_releases(repo)
            if not r.get("draft") and not r.get("prerelease")]
    tags = [t for t in tags if DATA_TAG.match(t)]
    return max(tags, key=version_key, default=None)


def known(state: dict) -> dict:
    return {"client-build": {"build": state["client_build"]["known"]},
            "official": {p["key"]: p["known"] for p in state["official"]},
            "polestar": {"release": state["polestar"]["known"]},
            # A watch.json from before forever-db had its own kind (2026-11-25) knows none.
            "forever-db": {"release": (state.get("forever_db") or {}).get("known")},
            "addons": {a["name"]: a["known"] for a in state["addons"] if a.get("repo")},
            "foreverdb": {"data": state["foreverdb"]["known"]}}


def links(state: dict, kind: str, key: str) -> str:
    if kind == "official":
        p = next(p for p in state["official"] if p["key"] == key)
        return p.get("page") or p["url"]
    if kind == "polestar":
        return f"https://github.com/{state['polestar']['repo']}/releases"
    if kind == "forever-db":
        return state["forever_db"].get("page") or f"https://github.com/{state['forever_db']['repo']}/releases"
    if kind == "addons":
        a = next(a for a in state["addons"] if a["name"] == key)
        return f"https://github.com/{a['repo']}/releases"
    if kind == "foreverdb":
        return state["foreverdb"].get("page") or state["foreverdb"]["manifest"]
    return state["client_build"].get("page") or state["client_build"]["url"]


RUN_URL = "{server}/{repo}/actions/runs/{run}"
# tools/kb/land.py PR_STOP and STOP_TITLE (watch.py is imported by land.py, not the other way).
PR_STOP = "@pr-stop"
STOP_TITLE = "KB watch: the update is stopped"

# What a person does when the job couldn't land a kind itself.
NEXT = {
    "client-build": "Re-run the client-table export (tools/class_reference/export.py, with Polestar at "
                    "tools/polestar-tag) with `--handoff seen.json`, check the diff and the tests, then "
                    "`watch.py --accept client-build --handoff seen.json`.",
    "official": "Read the refused PR's statements against the page, fix or drop what the gates name, merge; or "
                "run kb-refresh with mode refresh and the page keys once the cause is fixed.",
    "polestar": "Bump tools/polestar-tag, re-run the exports (docs/route-reference.md), check what the gates or "
                "the contract check name, then `watch.py --accept polestar --release <tag>`.",
    "forever-db": "Read what tools/kb/bump.py forever-db refused (its licence files or schema version changed, or "
                  "an export or a gate failed on the new data), fix the cause, move tools/forever-db-tag, rerun "
                  "the exports (tools/kb/rebuild.py), then `watch.py --accept forever-db --release <tag>`.",
    "addons": "Check what the addon saves against shipper/wow_stats.py (docs/reference/addons.md), then "
              "record the release you checked: `watch.py --accept addons --handoff seen.json`, seen.json "
              "holding `{\"addons\": {\"<name>\": \"<tag>\"}}`.",
    "foreverdb": "Read what tools/kb/bump.py foreverdb refused (a format comment or a licence file that changed, "
                 "or a gate): check the new files against tools/foreverdb_sources/export.py and the licence, rerun "
                 "the bump by hand, then `watch.py --accept foreverdb --handoff seen.json`.",
}


# What a person decides, by what the reason names (the kind's own refusal).
DECIDE = (
    (re.compile(r"licen[cs]e|notice", re.I),
     "Whether the new licence or notice terms still allow what THIRD_PARTY.md says we bundle. Read the files "
     "named above at the new release. Yes: commit the new text where we keep it (THIRD_PARTY.md, or "
     "data/foreverdb/ for ForeverDB.net) and do the bump as in Next. No: leave it; this issue stays open."),
    (re.compile(r"saves other tables|no longer has|SavedVariables", re.I),
     "Whether the shipper still reads what the addon saves: compare the saved tables named above with "
     "shipper/wow_stats.py. Still fine: accept the release as in Next. Not fine: the shipper needs a change "
     "first."),
    (re.compile(r"lost rows|empty|shrink|emptied", re.I),
     "Whether upstream really dropped those rows (then what we stop answering is your call) or our exporter "
     "misreads a new format (then fix the exporter on main: the watch takes the release itself on its next run)."),
    (re.compile(r"failed|refused the new data|wasn't usable|couldn't", re.I),
     "Nothing to decide unless it repeats: an exporter or a download failed on the new release. If the log shows "
     "a new format, fix the exporter on main; the watch takes the release itself on its next run."),
)


def decision(reason: str) -> str:
    return next((text for rx, text in DECIDE if rx.search(reason or "")), "")


def run_link() -> str:
    env = os.environ
    if env.get("GITHUB_RUN_ID") and env.get("GITHUB_REPOSITORY"):
        return RUN_URL.format(server=env.get("GITHUB_SERVER_URL") or "https://github.com",
                              repo=env["GITHUB_REPOSITORY"], run=env["GITHUB_RUN_ID"])
    return "the refresh job's run"


MOVED = ("This run landed the value it sampled; upstream published a newer one after that sample. "
         "The next daily run will land it.")


def red_kinds(did: dict, why: dict | None = None, landed: list[str] | None = None) -> list[str]:
    """The kinds whose refusal repeats: an issue an earlier run opened and this
    run still couldn't close (`edited`), unless this run landed the kind and
    nothing refused it (`why` empty), where upstream only moved after the run's
    sample (2026-11-28: ForeverDB.net published again during the run, sam-dumont/wow-mcp#370, a
    false red). A refused kind stays out of the PR either way (the rest of the
    PR lands) and its issue says why; a first refusal (`opened`) is not red:
    the next run tries again, and only a second one asks a person (2026-12-06:
    one ForeverDB.net download whose Recipes.lua didn't match its manifest,
    while ForeverDB published, turned the run red although sam-dumont/wow-mcp#548 landed).
    Polestar v0.4.2.1 sat unread in an issue on 2026-11-22: a repeat is red."""
    why, landed = why or {}, landed or []
    return [k for k, v in did.items() if v == "edited" and (k in why or k not in landed)]


def report(state: dict, now: dict, was: dict, why: dict | None = None,
           kinds: list[str] | None = None, landed: list[str] | None = None) -> dict[str, str | None]:
    """{kind: issue body, or None when nothing of that kind changed}, for
    `kinds` (default all). `why`: {kind: why the run didn't land it}; a
    changed kind without one means the run stopped before its PR (a failed
    step), unless the run landed it (`landed`): then it moved upstream after
    the run's sample."""
    out: dict[str, str | None] = {}
    why = why or {}
    day = datetime.now(UTC).date().isoformat()
    for kind in kinds or TITLES:
        changed = [(k, was[kind].get(k), v) for k, v in now[kind].items() if v is not None and v != was[kind].get(k)]
        unread = [k for k, v in now[kind].items() if v is None]
        if not changed:
            out[kind] = None
            continue
        rows = "\n".join(f"| {k} | `{o}` | `{n}` | {links(state, kind, k)} |" for k, o, n in changed)
        stopped = (f"The run stopped before it could land this change ({run_link()}): read its "
                   "failed step. The next run tries again.")
        reason = why.get(kind) or (MOVED if kind in (landed or []) else stopped)
        body = (f"Checked {day} by `tools/kb/watch.py` (workflow kb-refresh). What the KB was last checked "
                f"against (its `watch.json`) changed:\n\n| What | Known | Now | Link |\n|---|---|---|---|\n{rows}\n"
                + (f"\nCouldn't read: {', '.join(unread)} (not counted as a change).\n" if unread else "")
                + f"\n## Why it isn't merged\n{reason}\n"
                + (f"\n## What a person decides\n{decision(reason)}\n" if decision(reason) else "")
                + f"\n## Next\n- [ ] {NEXT[kind]}\n"
                  "\nThe refresh job lands a change itself when its gates pass (docs/kb.md, \"The refresh job\"). "
                  "This issue closes itself once the KB's `watch.json` on main matches again.\n")
        out[kind] = body
    return out


def accept(state: dict, now: dict, kinds: list[str]) -> dict:
    """The given values into the state, for `kinds`: what a step processed
    (read_handoff, --release); a page or addon it doesn't name keeps its `known`."""
    if "client-build" in kinds and now["client-build"].get("build"):
        state["client_build"]["known"] = now["client-build"]["build"]
    for p in state["official"]:
        if "official" in kinds and now["official"].get(p["key"]):
            p["known"] = now["official"][p["key"]]
    if "polestar" in kinds and now["polestar"].get("release"):
        state["polestar"]["known"] = now["polestar"]["release"]
    if "forever-db" in kinds and now["forever-db"].get("release"):
        state["forever_db"]["known"] = now["forever-db"]["release"]
    for a in state["addons"]:
        if "addons" in kinds and now["addons"].get(a["name"]):
            a["known"] = now["addons"][a["name"]]
    if "foreverdb" in kinds and now["foreverdb"].get("data"):
        if now["foreverdb"]["data"] != state["foreverdb"]["known"]:
            state["foreverdb"]["taken"] = today().isoformat()
        state["foreverdb"]["known"] = now["foreverdb"]["data"]
    state["checked"] = today().isoformat()
    return state


def read_handoff(path: str, state: dict) -> dict[str, dict[str, str]]:
    """{kind: {key: value}} from a step's handoff file: what it processed, at
    the value it saw. `official` {page key: version} (tools/kb/refresh.py),
    `addons` {name: release tag} (tools/kb/bump.py addons), `client-build`
    {"build": build} (tools/class_reference/export.py), `foreverdb` {"data":
    fingerprint} (tools/kb/bump.py foreverdb). Kinds and keys not
    watched, and values that aren't one line of text, are left out."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    allowed = {"official": {p["key"] for p in state["official"]},
               "addons": {a["name"] for a in state["addons"] if a.get("repo")}, "client-build": {"build"},
               "foreverdb": {"data"}}
    out: dict[str, dict[str, str]] = {}
    for kind, keys in allowed.items():
        got = doc.get(kind) if isinstance(doc, dict) else None
        if isinstance(got, dict):
            out[kind] = {k: v for k, v in got.items()
                         if k in keys and isinstance(v, str) and v and len(v) < 200 and "\n" not in v}
    return out


def changes(state: dict, now: dict) -> dict:
    """What the job's steps need: the changed kinds, the changed official
    pages, and the new values they act on."""
    was = known(state)
    kinds = [k for k in TITLES if any(v is not None and v != was[k].get(n) for n, v in now[k].items())]
    tag = now["polestar"]["release"] if "polestar" in kinds else ""
    # A release tag goes into a git command and a file: only a plain version passes.
    if tag and not TAG.match(tag):
        tag = ""
    data = now["forever-db"]["release"] if "forever-db" in kinds else ""
    if data and not DATA_TAG.match(data):
        data = ""
    official = [k for k, v in now["official"].items() if v and v != was["official"].get(k)]
    # A thread no pass has read goes first: the model pass reads the keys in order under a spend cap, and
    # 2026-12-08 (sam-dumont/wow-mcp#694) a news page that ran out of tokens spent it before the three threads found
    # that run.
    unread = {k for k, v in was["official"].items() if v in (web.UNREAD, "", None)}
    official.sort(key=lambda k: k not in unread)
    return {"kinds": kinds, "changed_official": official, "polestar_tag": tag, "forever_db_tag": data}


def run(state: dict, fetch, gh, github: bool, why: dict | None = None, kinds: list[str] | None = None,
        landed: list[str] | None = None, discover: bool = False) -> dict:
    kinds = list(TITLES) if kinds is None else kinds
    # New staff threads first, so today's read sees them changed ("" known) and the official pass reads them.
    found = discover_staff_threads(state, fetch) if discover and "official" in kinds else []
    now = current(state, fetch, gh, kinds)
    bodies = report(state, now, known(state), why, kinds, landed)
    did, held = {}, []
    for kind, body in bodies.items():
        closing = "Landed: the KB's `watch.json` on main matches again."
        if body and (why or {}).get(kind, "").startswith(PR_STOP):
            # Held back by the PR's own stop: one issue for that cause
            # (tools/kb/land.py STOP_TITLE), none copied into this kind's.
            body, closing = None, (f"This change is in the watch's PR; what stops it is in the issue \"{STOP_TITLE}\" "
                                   "(one issue for one cause), which closes when the PR merges.")
            held.append(kind)
        did[kind] = web.keep_issue(gh, kind, LABEL, TITLES[kind], body, closing) if github else (
            "changed" if body else "none")
    return {"now": now, "did": did, "red": red_kinds(did, why, landed) + held, **changes(state, now),
            "staff_threads": found}


def load_state(path: str | Path | None = None) -> dict:
    """watch.json: the KB's, or a file's (`--state FILE`: the end-of-run issues read main's copy)."""
    if path:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    doc = api.document(STATE)
    if not isinstance(doc, dict):
        raise FileNotFoundError(f"the KB has no {STATE}")
    return doc


def save_state(doc: dict, path: str | Path | None = None) -> None:
    if path:
        Path(path).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    else:
        api.put_document(STATE, doc)


HELD_TITLE = "KB rows held back: their subject stopped resolving"


def quarantine_issue(gh, github: bool = True) -> str:
    """The one issue that lists the KB rows held back (the KB's quarantine.json, tools/kb/quarantine.py), for a
    person to rewrite on the subject that replaced theirs or drop; closed when none is held. Never red: the
    rest of the KB served on, and a held row goes back to its lane by itself when its subject resolves again."""
    import quarantine  # tools/kb, beside this file

    rows = quarantine.load()["rows"]
    body = None
    if rows:
        body = ("An upstream release dropped the subject these KB rows are about, so the refresh moved them to "
                "the KB's `quarantine.json` and the MCP no longer serves them. The rest of the update landed.\n\n"
                + "\n".join(f"- {quarantine.line(e)}" for e in rows)
                + "\n\n## What a person decides\nFor each row: rewrite it on the subject that replaced the old one "
                  "(the upstream release notes name it) in its lane, or drop it; then remove its entry from "
                  "the KB's `quarantine.json`. A row whose subject comes back returns to its lane by itself.\n")
    if not github:
        return "changed" if body else "none"
    return web.keep_issue(gh, "quarantine", LABEL, HELD_TITLE, body, "No KB row is held back any more.")


LAG_TITLE = "Client tables held at an older build: rerun with a game client"


def lag_issue(gh, data_dir: Path = ROOT / "data", github: bool = True) -> str:
    """The one issue that names the hotfix-cache tables held at an older build than the watched one
    (wow_forever_coach.dataversions.lagging) and the export to rerun for each; closed when none lags. Never red: the
    client-build kind landed every daily export, these kept their previous data (sam-dumont/wow-mcp#761: the bot lands
    what
    passes and holds back what can't, per kind)."""
    sys.path.insert(0, str(ROOT))
    from wow_forever_coach import dataversions

    lag = dataversions.lagging(data_dir)
    body = None
    if lag:
        body = (f"The watch took client build {lag[0]['watched']}. Every daily export moved to it; these tables "
                "need a game client's hotfix cache (DBCache.bin), so they kept their data at their own build "
                "(data_status says so in `client_build_mixed`):\n\n"
                + "\n".join(f"- {x['table']} (`{x['file']}`): {x['build']}" for x in lag)
                + "\n\n## What a person does\nLog in with the client at the watched build, then rerun on that "
                  "machine, and open a PR with the files:\n\n"
                + "\n".join(f"    uv run python {x['rerun']}" for x in lag)
                + "\n\nthen `tools/craft_reference/export.py --client-only` (its recipes read the hotfix rows).\n")
    if not github:
        return "changed" if body else "none"
    return web.keep_issue(gh, "client-lag", LABEL, LAG_TITLE, body, "Every client table is at the watched build.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--state", help="a watch.json file to read and write instead of the KB's (default: the KB)")
    ap.add_argument("--github", action="store_true", help="open, edit or close the issues (GH_TOKEN)")
    ap.add_argument("--why", help="--github: a JSON file {kind: why the run didn't land it}")
    ap.add_argument("--landed", help="--github: a JSON file [kind] of the kinds this run's PR merged "
                    "(tools/kb/land.py --landed-out)")
    ap.add_argument("--accept", nargs="*", metavar="KIND", help="record today's values (all kinds if none given)")
    ap.add_argument("--handoff", help="--accept official, addons, client-build, foreverdb: the file of the step that "
                    "processed them, each value as it saw it")
    ap.add_argument("--release", help="--accept polestar or forever-db: this tag, not a fresh read")
    ap.add_argument("--kinds", nargs="*", metavar="KIND",
                    help="only these kinds (`versions`: client-build, polestar, forever-db, addons, foreverdb); "
                    "default all")
    a = ap.parse_args(argv)
    state = load_state(a.state)
    gh = web.GitHub(web.repo())
    watched = kinds_of(a.kinds)
    if a.accept is not None:
        kinds = kinds_of(a.accept) if a.accept else watched
        # 2026-11-22 (Codex review): a fresh read here acknowledged posts that
        # came in after the model read the thread, or that it never got; the
        # same for a release or build newer than the one the bump checked.
        missing = [k for k in kinds if not (a.release if k in RELEASED else a.handoff)]
        if missing:
            print(f"{', '.join(missing)}: accept what the step processed (--handoff, or --release for polestar), "
                  "never a fresh read", file=sys.stderr)
            return 2
        got = read_handoff(a.handoff, state) if a.handoff else {}
        now = {k: got.get(k, {}) for k in ("client-build", "official", "addons", "foreverdb")}
        # The tag the job checked and exported.
        now["polestar"] = {"release": a.release if a.release and TAG.match(a.release) else None}
        now["forever-db"] = {"release": a.release if a.release and DATA_TAG.match(a.release) else None}
        unread = [k for k in kinds if k != "addons" and not any(now[k].values())]
        if unread:
            # 2026-11-20: an accept that silently kept the old Polestar value
            # left the bump's PR red on a tag-file test.
            print(f"no processed value for: {', '.join(unread)}; nothing accepted", file=sys.stderr)
            return 3
        new = accept(state, now, kinds)
        save_state(new, a.state)
        return 0
    why = json.loads(Path(a.why).read_text(encoding="utf-8")) if a.why and Path(a.why).exists() else {}
    landed = json.loads(Path(a.landed).read_text(encoding="utf-8")) if a.landed and Path(a.landed).exists() else []
    before = json.dumps(state.get("staff_threads"), sort_keys=True), len(state["official"])
    # The check step of a run (never --github, the end-of-run issues on another state file) records the staff
    # threads it found in the tree: the official pass reads them next, and the run's PR carries them.
    out = run(state, web.Fetcher(), gh, a.github, why, watched, landed, discover=not a.github)
    if a.github and set(watched) & set(VERSIONS):
        out["did"]["quarantine"] = quarantine_issue(gh)
        out["did"]["client-lag"] = lag_issue(gh)
    if (json.dumps(state.get("staff_threads"), sort_keys=True), len(state["official"])) != before:
        save_state(state, a.state)
        print(f"staff threads found: {', '.join(out['staff_threads']) or 'none'}", file=sys.stderr)
    print(json.dumps({"did": out["did"], "red": out["red"], "kinds": out["kinds"],
                      "changed_official": out["changed_official"], "polestar_tag": out["polestar_tag"],
                      "forever_db_tag": out["forever_db_tag"]}, indent=1))
    if os.environ.get("GITHUB_OUTPUT") and not a.github:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"changed_official={json.dumps(out['changed_official'])}\nkinds={' '.join(out['kinds'])}\n"
                    f"polestar_tag={out['polestar_tag']}\nforever_db_tag={out['forever_db_tag']}\n")
    unwatched = [a["name"] for a in state["addons"] if not a.get("repo")]
    if unwatched:
        print(f"not watched (no keyless release feed): {', '.join(unwatched)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
