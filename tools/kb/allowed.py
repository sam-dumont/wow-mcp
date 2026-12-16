"""What the refresh job may merge without a person: a fixed list of files
(docs/kb.md, "What merges by itself"). tools/kb/gates.py refuses a change
that touches anything else, or that changes an allowed line-pinned file
beyond its one allowed line shape.

Automatic merging of third-party data is a supply-chain path: a release
we watch is written by someone else. So the list is written out here, by
hand, and a test (tests/test_kb_allowed.py) checks that every export the
job runs writes only into it. Two kinds of entry:

- DATA: files read as data (JSON) by the server, the pages or the tests.
  Any content change is allowed; the other gates (schema, licence, churn,
  the ForeverDB shrink guard, the golden characters, instruction-shaped
  text) judge the content, and the PR's CI runs the whole suite on it.
- KB changes: the knowledge base lives in one SQLite file (wowstats/kb),
  and a run hands its changes over as one new file of its own,
  data/kb-changes/<day>-<mode>-<run id>.jsonl (`python -m wowstats.kb
  checkpoint`): never another run's file, never one changed or deleted.
  The file is read as data (changes_problems): every line one changeset
  op on a KB document the job may change (KB_DATA, the research lanes, and
  the two below), each checked on the documents before and after the
  changes, applied to a copy of the base's KB:
  - JSON_KEYS: watch.json, where only the values the job accepted
    (`known`, `taken`, `checked`) may move, never where it fetches from; its
    `official` list may gain a Blizzard forum thread the watch found a staff
    post in, of one exact shape (THREAD: a topic id on the forum the
    `staff_threads` scan names, nothing else).
  - forum-staff.json: new post numbers only, verified directly against
    the numbered post on the Blizzard forum.
  Only the weekly `export` mode folds the changes into a new pin: it may
  change data/kb.lock, delete change files and rewrite the readable export
  (data/kb-export/); tools/kb/apply.py checks that the fold changes nothing.
- LINES: files that are code, docs or pins, where the job only moves a
  version. Each changed line must match the file's pattern before and
  after, and differ only in the pattern's version group(s); a line added,
  removed, or changed by one character outside a version is refused.

Nothing under shipper/ (the Recorder's version and checksum, which
players' machines download), .github/, wowstats/, web/, site/ or any
other code is on the list.

    uv run python tools/kb/allowed.py --base origin/main     # print what the tree changes outside the list

Stdlib only, and the KB's api (wowstats.kb.api) for the changes files.
"""

from __future__ import annotations

import argparse
import base64
import difflib
import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# Read as data. Exact paths, then globs whose suffix is a data format.
DATA = (
    # tools/kb/rebuild.py EXPORTS, the daily ones and ForeverDB's two.
    "data/forever-reference.json",
    "data/dungeons/quests.json",
    "data/quest-places.json.gz",
    "data/route-reference.json",
    "data/gear-reference.json",
    "data/kb-reference.json.gz",
    "data/class-reference.json",
    "data/spell-cooldowns.json",
    "data/spell-costs.json",  # mana costs at class-reference's build: daily since 2026-12-10
    "data/trainers-reference.json",
    "data/craft-reference.json",
    "data/travel-reference.json",
    "data/farm-reference.json",  # reagent drops: Codex, Polestar's loot recordings, ForeverDB's boss loot
    "data/codex-drops.json",  # Polestar Codex rows (ids, numbers, names), read by wowstats.gear.codex_over
    "data/dungeons/wings.json",
    "data/wowsims-talents.json",
    "data/foreverdb/item-sources.json",
    # ForeverDB.net's licence files, which its export copies byte for byte: tools/kb/apply.py checks them
    # against what ForeverDB.net serves and refuses a change that conflicts with GPL-3.0 (tools/kb/licence.py).
    "data/foreverdb/LICENSE.txt",
    "data/foreverdb/NOTICE.txt",
    "data/foreverdb/COPYING.txt",
    "data/foreverdb-weights.json",
    # The golden characters' snapshot (tools/kb/bump.py golden).
    "tests/slices/golden.json",
)
DATA_GLOBS = (
    # Test data the generators rewrite (tools/kb/bump.py regen): JSON only.
    # tests/data also holds .py and .lua files, which are not on the list.
    "tests/data/*.json",
    "tests/data/*.json.gz",
    "tests/data/*.jsonl.gz",
    "tests/analysis/*.json",
    # The analysis fixture the generator rewrites from the route data (11 Dec 2026: Polestar v0.4.5.2 moved
    # stockade_trip.jsonl.gz and the gate refused the whole bump).
    "tests/analysis/*.jsonl.gz",
)

POLESTAR_TAG = r"v\d+(?:\.\d+){1,4}"
CLONE = rf" *git clone --depth 1 --branch ({POLESTAR_TAG}) https://github\.com/fitzforge/polestar /tmp/polestar"
# THIRD_PARTY.md's version mentions: a Polestar tag, forever-db's release, a client build.
VERSION = re.compile(rf"\b{POLESTAR_TAG}\b|\b\d{{4}}\.\d{{1,2}}\.\d{{1,3}}\b|\b\d+\.\d+\.\d+\.\d+\b")

# {path: the full-line pattern a changed line must match, before and after}.
# The pattern's groups are the only parts allowed to differ.
LINES = {
    "tools/polestar-tag": rf"({POLESTAR_TAG})",
    "tools/forever-db-tag": r"(data-v\d{4}\.\d{1,2}\.\d{1,3})",
    "docs/route-reference.md": CLONE,
    "docs/gear-reference.md": CLONE,
    "tools/class_reference/export.py": CLONE,
    "tools/kb/export.py": CLONE,
    "tools/trainers/export.py": CLONE,
}
# Files where a changed line may differ only in its version mentions (VERSION).
VERSION_LINES = ("THIRD_PARTY.md",)
# KB documents whose shape is fixed: only the values of these keys may change.
# watch.json also says what the watch fetches (each addon's repo and
# contract, the manifest and page URLs): only the job's accept writes it, and
# it writes the values it took, never where they come from.
JSON_KEYS = {"watch.json": frozenset({"known", "taken", "checked"})}

# The knowledge base (wowstats/kb): its documents by name (wowstats.kb.api), a run's changes in a file of its own.
# The KB documents a run may change, read as data (the other gates judge the content): the weekly review's,
# the lifecycle's and the sweep's. watch.json and forum-staff.json have their own rules (JSON_RULES); every
# other document (sources.json, rules.json, the professions...) waits for a person.
KB_DATA = (
    "news.json",
    "community.json",
    "endgame.json",
    "balance.json",
    "balance-history.json",
    "coverage.json",  # every line of the official posts read, with its row or refusal (tools/kb/coverage.py)
    "research-history.json",
    "quarantine.json",  # rows whose subject stopped resolving, held back (tools/kb/quarantine.py)
    "sweep.json",
    "digest-history.json",
)
# A research lane, or a pass's dated document (meta-<day>, refresh-<day>), which the lifecycle folds.
KB_LANE = re.compile(r"research/[a-z0-9][a-z0-9-]{0,39}\.json")
KB_CHANGES = "data/kb-changes/"
# A run's own changes file: data/kb-changes/<day>-<mode>-<run id>.jsonl (wowstats.kb.publish.run_changes_path).
KB_CHANGES_FILE = re.compile(r"data/kb-changes/[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.jsonl")
KB_LOCK = "data/kb.lock"
KB_EXPORT = "data/kb-export/"  # the readable snapshot the weekly export rewrites (nothing reads it)
EXPORT_MODE = "export"
CHANGES_CAP = 16 << 20  # bytes of one changes file (tools/kb/apply.py FILE_CAP)
VECTOR_KEY = re.compile(r"[0-9a-f]{40}")  # wowstats.analysis.embed.key_of: the SHA-1 of the text embedded
VECTOR_BYTES = 384 * 2  # bge-small-en-v1.5's 384 values as float16 (wowstats/kb/store.py)
# Each changeset op (wowstats/kb/store.py apply) and its fields, exactly.
OPS = {"put": {"op", "doc", "coll", "key", "row"}, "del": {"op", "doc", "coll", "key"}, "head": {"op", "doc", "head"},
       "drop": {"op", "doc"}, "order": {"op", "doc", "coll", "keys"}, "vec": {"op", "key", "v"},
       "unvec": {"op", "key"}}
PLAIN_KEY = re.compile(r"[A-Za-z0-9_.:@/+-]{1,200}")  # a row collection's name or a row's key
SAFE = re.compile(r"[^\w./+-]")  # a path in an issue: no markup


def is_data(path: str) -> bool:
    # A glob's * stays inside its folder: tests/data/deep/x.json is not on the list.
    return path in DATA or any(fnmatch.fnmatchcase(path, g) and path.count("/") == g.count("/")
                               for g in DATA_GLOBS)


def is_changes(path: str) -> bool:
    """A KB changes file (data/kb-changes/<plain name>.jsonl)."""
    return bool(KB_CHANGES_FILE.fullmatch(path))


def is_export(path: str) -> bool:
    """What only the weekly export mode writes: the pin, and the readable snapshot."""
    return path == KB_LOCK or (path.startswith(KB_EXPORT) and ".." not in path.split("/"))


def kb_document(name: str) -> bool:
    """A KB document a run may change: KB_DATA, a research lane, or one with its own rule (JSON_RULES)."""
    return isinstance(name, str) and (name in KB_DATA or bool(KB_LANE.fullmatch(name)) or name in JSON_RULES)


def may_change(path: str, mode: str | None = None) -> bool:
    """Whether the job may change `path` at all (its content rules apply after): every file any mode writes
    is here (tests/test_kb_watch_stops.py checks each mode's writers)."""
    return (is_data(path) or path in LINES or path in VERSION_LINES or is_changes(path)
            or (mode == EXPORT_MODE and is_export(path)))


def _same_but(pattern: str, a: str, b: str) -> bool:
    """Whether lines `a` and `b` both match `pattern` whole and agree outside its groups."""
    rx = re.compile(pattern)
    ma, mb = rx.fullmatch(a), rx.fullmatch(b)
    if not ma or not mb:
        return False

    def outside(m: re.Match) -> list[str]:
        s, parts, at = m.string, [], 0
        for i in range(1, (m.re.groups or 0) + 1):
            parts.append(s[at:m.start(i)])
            at = m.end(i)
        return parts + [s[at:]]

    return outside(ma) == outside(mb)


def _versions_only(a: str, b: str) -> bool:
    return a != b and VERSION.sub("#", a) == VERSION.sub("#", b)


def line_problems(path: str, old: str | None, new: str | None) -> list[str]:
    """Why a change to a line-pinned file isn't a version move, or []."""
    if old is None or new is None:
        return [f"`{path}` was {'added' if old is None else 'deleted'}: only its version line may change"]
    if path == "THIRD_PARTY.md":
        # Its copy of forever-db's NOTICE.md moves with a release whose notice moved and still lets us bundle it
        # under GPL-3.0: tools/kb/apply.py checks the copy against that release's own NOTICE.md.
        from tools.kb import licence  # noqa: PLC0415

        old, new = licence.without_notice(old), licence.without_notice(new)
    a, b = old.splitlines(), new.splitlines()
    same = (lambda x, y: _same_but(LINES[path], x, y)) if path in LINES else _versions_only
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        if op != "replace" or i2 - i1 != j2 - j1:
            out.append(f"`{path}`: lines added or removed (only a version may change, line for line)")
            continue
        bad = [i1 + k + 1 for k, (x, y) in enumerate(zip(a[i1:i2], b[j1:j2], strict=True)) if not same(x, y)]
        if bad:
            out.append(f"`{path}` line {bad[0]}: changed beyond its version")
    if old.endswith("\n") != new.endswith("\n"):
        out.append(f"`{path}`: its last line's ending changed")
    return out


# A staff thread the watch adds to watch.json's `official` (tools/kb/watch.py thread_entry): its forum is the
# `staff_threads` scan's, its key, URL and page the topic id's, nothing else; `known` a one-line value, never ""
# (unread is web.UNREAD).
THREAD = re.compile(r"[1-9][0-9]{0,11}")


def _thread_entry(entry, forum: str) -> bool:
    if not isinstance(entry, dict) or set(entry) != {"key", "kind", "url", "page", "known"}:
        return False
    topic = str(entry.get("key") or "").removeprefix("forum-")
    return (str(entry["key"]).startswith("forum-") and bool(THREAD.fullmatch(topic))
            and forum == "https://us.forums.blizzard.com/en/wow" and entry["kind"] == "discourse"
            and entry["url"] == f"{forum}/t/{topic}.json" and entry["page"] == f"{forum}/t/{topic}"
            and isinstance(entry["known"], str) and 0 < len(entry["known"]) < 200 and "\n" not in entry["known"])


def _new_threads(a, b) -> str | None:
    """watch.json's staff threads added at the end of `official`, taken off `b` when each is of the one shape
    (THREAD); why not otherwise."""
    if not (isinstance(a, dict) and isinstance(b, dict) and isinstance(a.get("official"), list)
            and isinstance(b.get("official"), list)) or len(b["official"]) <= len(a["official"]):
        return None
    forum = str(((a.get("staff_threads") or {}).get("forum")) or "")
    extra = b["official"][len(a["official"]):]
    known = {json.dumps(e, sort_keys=True) for e in a["official"]}
    if not all(_thread_entry(e, forum) for e in extra) or any(json.dumps(e, sort_keys=True) in known for e in extra) \
            or len({e["key"] for e in extra} | {e.get("key") for e in a["official"]}) != \
            len(extra) + len(a["official"]):
        return "/official gained an entry that isn't a new forum staff thread"
    b["official"] = b["official"][:len(a["official"])]
    return None


def json_problems(path: str, old: str | None, new: str | None) -> list[str]:
    """Why a change to a JSON_KEYS file moves more than its values at the allowed keys, or []."""
    keys = JSON_KEYS[path]
    try:
        a, b = json.loads(old or ""), json.loads(new or "")
    except ValueError:
        return [f"`{path}` was added, deleted or isn't JSON"]
    if path == "watch.json" and (why := _new_threads(a, b)):
        return [f"`{path}`: {why}"]

    def walk(x, y, at: str) -> str | None:
        if isinstance(x, dict) and isinstance(y, dict):
            if set(x) != set(y):
                return f"{at or '/'} gained or lost keys"
            return next((w for k in x if k not in keys for w in [walk(x[k], y[k], f"{at}/{k}")] if w), None)
        if isinstance(x, list) and isinstance(y, list):
            if len(x) != len(y):
                return f"{at} gained or lost entries"
            return next((w for i, (u, v) in enumerate(zip(x, y, strict=True)) for w in [walk(u, v, f"{at}/{i}")]
                         if w), None)
        return None if x == y else f"{at} changed"

    where = walk(a, b, "")
    return [f"`{path}`: {SAFE.sub('', where)[:120]} (only {', '.join(sorted(keys))} may move)"] if where else []


STAFF_REGISTRY = "forum-staff.json"


def _staff_entries(registry: dict) -> set[tuple[str, str, int]]:
    from wowstats.analysis.kbschema import FORUMS

    if not isinstance(registry, dict) or set(registry) - FORUMS:
        raise ValueError("unexpected forum")
    entries = set()
    for host, topics in registry.items():
        if not isinstance(topics, dict) or not topics:
            raise ValueError("expected topics")
        for topic, numbers in topics.items():
            if not re.fullmatch(r"[1-9][0-9]{0,9}", topic) or not isinstance(numbers, list) or not numbers:
                raise ValueError("invalid topic or empty post list")
            if any(type(n) is not int or not 1 <= n <= 2**31 - 1 for n in numbers) or numbers != sorted(set(numbers)):
                raise ValueError("expected ordered, distinct post numbers")
            entries.update((host, topic, n) for n in numbers)
    return entries


def staff_problems(path: str, old: str | None, new: str | None) -> list[str]:
    """The build may suggest new staff posts. The trusted job checks their authorship itself."""
    from tools.kb.web import Fetcher

    try:
        before, after = (_staff_entries(json.loads(s or "")) for s in (old, new))
    except ValueError as exc:
        return [f"`{path}`: invalid staff registry ({exc})"]
    if before - after:
        return [f"`{path}`: verified posts cannot be removed by the refresh"]
    added = after - before
    if len(added) > 100:
        return [f"`{path}`: over 100 new staff posts in one change"]
    fetch = Fetcher()
    for host, topic, n in sorted(added):
        status, body = fetch.get(f"https://{host}/en/wow/posts/by_number/{topic}/{n}.json")
        try:
            post = json.loads(body) if status == 200 else None
        except ValueError:
            post = None
        if not (isinstance(post, dict) and post.get("staff") is True
                and post.get("topic_id") == int(topic) and post.get("post_number") == n):
            return [f"`{path}`: Blizzard did not verify {host} topic {topic} post {n} as staff (HTTP {status})"]
    return []


JSON_RULES = {**dict.fromkeys(JSON_KEYS, json_problems), STAFF_REGISTRY: staff_problems}


def op_problem(op) -> str | None:
    """Why one line of a changes file isn't a changeset op the job may apply, or None."""
    if not isinstance(op, dict) or op.get("op") not in OPS or set(op) != OPS[op["op"]]:
        return "not a changeset op (wowstats/kb/store.py: put, del, head, drop, order, vec, unvec, their fields only)"
    kind = op["op"]
    if kind in ("vec", "unvec"):
        if not isinstance(op["key"], str) or not VECTOR_KEY.fullmatch(op["key"]):
            return "a vector's key isn't a text's SHA-1"
        if kind == "vec":
            try:
                raw = base64.b64decode(op["v"], validate=True) if isinstance(op["v"], str) else b""
            except ValueError:
                raw = b""
            if len(raw) != VECTOR_BYTES:
                return f"a vector that isn't {VECTOR_BYTES} bytes of float16"
        return None
    doc = op["doc"]
    if not kb_document(doc):
        return f"`{SAFE.sub('', str(doc))[:80]}` isn't a KB document the job may change"
    if kind == "drop" and doc in JSON_RULES:
        return f"`{doc}` can't be deleted"
    if kind in ("put", "del", "order") and not (isinstance(op["coll"], str) and PLAIN_KEY.fullmatch(op["coll"])):
        return "a row collection that isn't a plain name"
    if kind in ("put", "del") and not (isinstance(op["key"], str) and 0 < len(op["key"]) <= 300):
        return "a row key that isn't a short string"
    if kind == "put" and not isinstance(op["row"], dict):
        return "a row that isn't an object"
    if kind == "head" and not isinstance(op["head"], dict):
        return "a head that isn't an object"
    if kind == "order" and not (isinstance(op["keys"], list) and all(isinstance(k, str) for k in op["keys"])):
        return "an order that isn't a list of keys"
    return None


def read_changes(path: str, text: str) -> tuple[list[dict], list[str]]:
    """(the ops, why the file isn't a changes file the job may apply: [] when it is)."""
    if len(text.encode("utf-8")) > CHANGES_CAP:
        return [], [f"`{path}` is over {CHANGES_CAP >> 20} MB"]
    ops = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            op = json.loads(line)
        except ValueError:
            return [], [f"`{path}` line {n} isn't JSON"]
        why = op_problem(op)
        if why:
            return [], [f"`{path}` line {n}: {why}"]
        ops.append(op)
    return ops, []


def _dump(doc) -> str | None:
    return None if doc is None else json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def changes_problems(path: str, text: str | None, base: str | None = None) -> list[str]:
    """Why a run's KB changes file isn't the job's to merge alone, or []: its ops (read_changes), then each
    document with a rule (JSON_RULES) as the KB holds it before and after the changes, applied to a copy of the
    KB at git ref `base` (None: the KB in use, wowstats.kb.api)."""
    if text is None:
        return [f"`{path}` was deleted: a run never deletes a KB changes file (the weekly export folds them)"]
    ops, out = read_changes(path, text)
    if out:
        return out
    ruled = sorted({op["doc"] for op in ops if op.get("doc") in JSON_RULES})
    if not ruled:
        return []
    import contextlib  # noqa: PLC0415
    import shutil  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import web  # noqa: PLC0415 - tools/kb/web.py
    from wowstats.kb import api  # noqa: PLC0415

    with (web.kb_at(base) if base else contextlib.nullcontext()), tempfile.TemporaryDirectory() as t:
        before = {d: api.document(d) for d in ruled}
        copy, changes = Path(t) / "after.db", Path(t) / "changes.jsonl"
        shutil.copy(api.path(), copy)
        changes.write_text("".join(json.dumps(op, ensure_ascii=False) + "\n" for op in ops), encoding="utf-8")
        web.kb_cli("apply", str(changes), "--db", str(copy))
        with api.use(copy):
            after = {d: api.document(d) for d in ruled}
    for d in ruled:
        out += JSON_RULES[d](d, _dump(before[d]), _dump(after[d]))
    return out


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)


def changed(base: str, head: str | None = None) -> list[str]:
    """Every path `head` (default: the work tree, commits, uncommitted and untracked) changes against `base`."""
    if head:
        return sorted(set(_git("diff", "--name-only", "--no-renames", base, head).stdout.split()))
    paths = set(_git("diff", "--name-only", "--no-renames", base).stdout.split())
    paths |= set(_git("ls-files", "--others", "--exclude-standard").stdout.split())
    return sorted(paths)


# A plain file, or none on that side (added or removed). Never a symlink (120000), an executable
# (100755) or a submodule (160000): a symlink at a data path could point at code or at secrets.
PLAIN = {"100644", "000000"}


def bad_modes(base: str, head: str | None = None) -> list[str]:
    """The changed paths whose file mode, on either side, isn't a plain file."""
    args = ["diff", "--raw", "--no-renames", "--no-abbrev", base] + ([head] if head else [])
    bad = set()
    for line in _git(*args).stdout.splitlines():
        meta, _, path = line.partition("\t")
        modes = meta.lstrip(":").split()[:2]
        if path and any(m not in PLAIN for m in modes):
            bad.add(path)
    if not head:
        for path in _git("ls-files", "--others", "--exclude-standard").stdout.split():
            f = ROOT / path
            if f.is_symlink() or not f.is_file() or f.stat().st_mode & 0o111:
                bad.add(path)
    return sorted(bad)


def _text(ref: str | None, p: str) -> str | None:
    if ref is None:
        f = ROOT / p
        return f.read_text(encoding="utf-8") if f.is_file() else None
    r = _git("show", f"{ref}:{p}")
    return r.stdout if r.returncode == 0 else None


def problems(base: str, head: str | None = None, mode: str | None = None) -> list[str]:
    """Why the change from `base` to `head` (default: the work tree) isn't the job's to merge alone: [] when
    every path is allowed. `mode`: the refresh job's (default: $MODE); only `export` may move the KB's pin."""
    mode = mode if mode is not None else os.environ.get("MODE")
    out, outside = [], []
    modes = bad_modes(base, head)
    if modes:
        out.append("not plain files (a symlink, an executable or a submodule): "
                   + ", ".join(f"`{SAFE.sub('', p)}`" for p in modes[:20]))
    for p in changed(base, head):
        if p in modes:
            continue
        if is_data(p):
            continue
        if is_changes(p):
            was, now = _text(base, p), _text(head, p)
            if now is None and mode == EXPORT_MODE and was is not None:
                continue  # the weekly export folded it into the pin
            # The run's own file (KB_CHANGES_NAME, set by the refresh job) grows with each of its commits.
            own = p == f"{KB_CHANGES}{os.environ.get('KB_CHANGES_NAME') or '-'}.jsonl"
            if was is not None and now is not None and not own:
                out.append(f"`{SAFE.sub('', p)}`: a run never changes another run's KB changes file")
                continue
            out += changes_problems(p, now, base)
            continue
        if mode == EXPORT_MODE and is_export(p):
            continue
        if p in LINES or p in VERSION_LINES:
            out += line_problems(p, _text(base, p), _text(head, p))
            continue
        outside.append(p)
    if outside:
        safe = [SAFE.sub("", p) for p in outside[:20]]
        out.insert(0, "paths: the change touches files the job may not merge alone (tools/kb/allowed.py): "
                    + ", ".join(f"`{p}`" for p in safe)
                    + (f" and {len(outside) - 20} more" if len(outside) > 20 else ""))
    return [x if x.startswith("paths:") else f"paths: {x}" for x in out]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", help="a commit to check instead of the work tree")
    ap.add_argument("--mode", help="the refresh job's mode (default: $MODE)")
    a = ap.parse_args(argv)
    got = problems(a.base, a.head, a.mode)
    print("\n".join(got) or "every changed path is on the list")
    return 1 if got else 0


if __name__ == "__main__":
    sys.exit(main())
