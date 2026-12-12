"""The refresh job's hand-over between the job that builds an update and the
job that writes it to GitHub (.github/workflows/kb-refresh.yaml; docs/kb.md,
"Two jobs, two trust levels").

The build jobs (`build` for watch, `run` for the model's modes) run upstream
release code (Polestar's planner and Lua, the exporters on its files) or
handle text a model wrote from web pages. They hold no write token and no
key, and everything they hand over is treated as written by an attacker.
The apply job (`land`) holds the App's key. It runs only main's code, from
its own fresh checkout, and reads the hand-over as data:

    uv run python tools/kb/apply.py pack --base SHA --mode watch --out DIR   # build job: DIR/candidate.tar
    uv run python tools/kb/apply.py apply --candidate DIR --mode watch --branch kb-watch --out DIR2

`pack` writes one tar: manifest.json (the base commit, the mode, the change
kinds, and per commit its subject and the files it changed), each changed
file's bytes at that commit, and the side files (the reasons, the PR text,
the texts the model read, the issues the run kept).

`apply` never extracts the tar onto disk and never runs, imports or sources
anything from it. It reads each member into memory and refuses the whole
candidate, with one reason per problem, when:

- the download holds anything but one regular file, candidate.tar;
- a member is not a regular file (a symlink, a hard link, a device, a
  folder), its name is absolute, has `..`, a backslash or any character
  outside [A-Za-z0-9._/-], or it is over FILE_CAP (TOTAL_CAP for all);
- the manifest is malformed, names a base that is not a commit of main, a
  kind that is not a plain word, or a path that tools/kb/allowed.py (main's
  copy) doesn't list; a member the manifest doesn't name;
- a pinned file (a tag file, a clone line, THIRD_PARTY.md) changes beyond
  its version (allowed.line_problems); a .json file that isn't JSON, a .gz
  that isn't gzip;
- the run's KB changes file (data/kb-changes/<day>-<mode>-<run id>.jsonl)
  isn't a new file of changeset ops on the KB documents the job may change,
  or watch.json or forum-staff.json move beyond their rules, judged on the
  documents before and after the changes applied to main's KB
  (allowed.changes_problems); in the weekly `export` mode, the new pin and
  the remaining changes don't give main's KB back, or the readable export
  isn't what main's KB exports (export_problems);
- the shrink guard (tools/shrink_guard.py, against main's committed file)
  finds a table emptied or more than a fifth shorter;
- a Polestar or forever-db tag moves and that release's licence or notice
  files changed (tools/kb/bump.py's checks, made again here from the
  releases themselves), or ForeverDB.net's licence files are no longer the
  committed ones.

The checkout never leaves main's head: the base the manifest names is data
only (a file main changed since then is refused, the next run rebuilds it).
A KB change is rows, not a file: when main's KB moved since the build
started, the run's changes are made again on main's (rebase_changes: a
document both changed is merged value by value, merge3; one value both moved
differently is refused).
Otherwise it makes the branch on main's head, one commit per manifest
commit, writing only those files, as plain files (mode 644), and checks the
result once more with allowed.problems. Every text it hands on to GitHub
(the reasons, the PR body, a sweep or budget issue) is made inert first
(`public`): no mention, no HTML, no live link. On a refusal nothing is committed
and `stopped.json` says why; tools/kb/land.py --stopped turns it into the
one stop issue. So does any exception in the checks themselves. Outputs (GITHUB_OUTPUT): base, title, kinds, committed,
stopped.

Stdlib, plus main's own tools for the licence checks and the KB's api (wowstats.kb.api).
"""

from __future__ import annotations

import argparse
import contextlib
import gzip
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import allowed  # noqa: E402 - tools/kb/allowed.py, main's copy

ROOT = Path(__file__).resolve().parents[2]  # the checkout the candidate is applied to
CODE = Path(__file__).resolve().parents[2]  # where main's code is read from (the same checkout in the job)
TAR = "candidate.tar"
MANIFEST = "manifest.json"
FILE_CAP = 16 << 20  # the largest listed file is 2.7 MB (data/gear-reference.json, 2026-12-01)
TOTAL_CAP = 128 << 20
SIDE = {"why": "side/kb-why.json", "body": "side/pr-body.md", "sources": "side/kb-sources.jsonl",
        "issues": "side/kb-issues.jsonl"}
# GitHub's own limits, the only ones on these texts: its API refuses (422) an issue, comment or PR body
# over 65,536 characters and a title over 256.
GITHUB_BODY_MAX = 65_536
GITHUB_TITLE_MAX = 256
# What the build job wrote, made inert before the trusted job posts it under the App's name.
MD_LINK = re.compile(r"!?\[([^\]\n]*)\]\(([^)\s]*)\)")
URL = re.compile(r"(?<!`)\b(?:(?:https?|ftp)://|www\.)[^\s<>`]+", re.I)  # not one a Markdown link already quoted
MENTION = re.compile(r"@(?=[A-Za-z0-9_-])")
NAME = re.compile(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*")
KIND = re.compile(r"[a-z][a-z-]{0,30}")
SHA = re.compile(r"[0-9a-f]{40}")
MODES = ("watch", "official", "review", "refresh", "sweep", "export")
TEXT = re.compile(r"[^\w .,:;()'/#+=-]")  # a subject or a title: no markup, no backticks, no newlines
ISSUE_KINDS = ("sweep", "budget")  # the issues a build job may keep (web.keep_issue, KB_ISSUES_OUT)
LABEL = "kb-watch"
# The exports whose tables the shrink guard counts: {data file: the exporter that names its tables}.
GUARDED = {"data/trainers-reference.json": "tools/trainers/export.py",
           "data/craft-reference.json": "tools/craft_reference/export.py",
           "data/travel-reference.json": "tools/travel_reference/export.py"}
FDB_LICENCES = "data/foreverdb"
POLESTAR_TAG, FDB_TAG = "tools/polestar-tag", "tools/forever-db-tag"


class Refused(Exception):
    pass


def git(*args: str, check: bool = True) -> str:
    r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"git {args[0]}: {r.stderr.strip()[:200]}")
    return r.stdout


def public(s: object, cap: int = GITHUB_BODY_MAX) -> str:
    """Text the build job wrote, safe to post: no notification (`@` gets a zero-width space after it),
    no raw HTML or entity (`&` and `<` escaped), no live link (a Markdown link becomes `text (url)` and
    every URL sits in backticks), bounded only by GitHub's limit."""
    s = s if isinstance(s, str) else ""
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    s = MD_LINK.sub(lambda m: f"{m.group(1)} (`{m.group(2).replace('`', '')}`)", s)
    s = URL.sub(lambda m: "`" + m.group(0).replace("`", "") + "`", s)
    return MENTION.sub("@\u200b", s)[:cap]


def text(s: object, cap: int) -> str:
    return " ".join(TEXT.sub("", s if isinstance(s, str) else "").split())[:cap]


# ------------------------------------------------------------------ pack (the build job)


def pack(base: str, mode: str, out: Path, kinds: str = "", title: str = "", side: dict[str, str] | None = None) -> Path:
    """DIR/candidate.tar from the commits base..HEAD. No check here: the apply job checks everything."""
    commits = git("rev-list", "--reverse", f"{base}..HEAD").split()
    man = {"version": 1, "mode": mode, "base": base, "kinds": kinds.split(), "title": title, "commits": []}
    out.mkdir(parents=True, exist_ok=True)
    blobs: dict[str, bytes] = {}
    for i, c in enumerate(commits):
        entry = {"subject": git("log", "-1", "--format=%s", c).strip(), "files": [], "deleted": []}
        raw = git("diff-tree", "--no-commit-id", "-r", "--no-renames", "-z", "--name-status", c).split("\0")
        for status, path in zip(raw[0::2], raw[1::2], strict=False):
            if status == "D":
                entry["deleted"].append(path)
            elif path:
                entry["files"].append(path)
                blobs[f"blobs/{i}/{path}"] = subprocess.run(["git", "-C", str(ROOT), "show", f"{c}:{path}"],
                                                            capture_output=True, check=True).stdout
        man["commits"].append(entry)
    for key, src in (side or {}).items():
        if src and Path(src).is_file():
            blobs[SIDE[key]] = Path(src).read_bytes()
    with tarfile.open(out / TAR, "w") as tar:
        for name, data in [(MANIFEST, json.dumps(man, indent=1).encode()), *sorted(blobs.items())]:
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o644
            tar.addfile(info, io.BytesIO(data))
    return out / TAR


# ------------------------------------------------------------------ apply (the job with the key)


def safe_path(p: object) -> str:
    """A repository path that can't leave the checkout, or Refused."""
    if not isinstance(p, str) or not p or len(p) > 200:
        raise Refused("a path that isn't a short string")
    shown = allowed.SAFE.sub("", p)[:120]
    if p.startswith("/") or "\\" in p or not NAME.fullmatch(p) or any(x in ("", ".", "..") for x in p.split("/")):
        raise Refused(f"`{shown}`: not a plain relative path")
    return p


def members(candidate: Path) -> dict[str, bytes]:
    """The tar's members by name, read into memory. Refused on anything but plain files with plain names."""
    entries = sorted(os.listdir(candidate)) if candidate.is_dir() else []
    if entries != [TAR]:
        raise Refused(f"the build job's hand-over holds {len(entries)} entries, not one `{TAR}`")
    f = candidate / TAR
    st = f.lstat()
    if not f.is_file() or f.is_symlink() or st.st_size > TOTAL_CAP:
        raise Refused(f"`{TAR}` is not a regular file under {TOTAL_CAP >> 20} MB")
    out, total = {}, 0
    try:
        with tarfile.open(f, "r:") as tar:
            for m in tar.getmembers():
                name = safe_path(m.name)
                if not m.isreg():
                    raise Refused(f"`{name}` is not a regular file (a link, a folder or a device)")
                if m.mode & 0o7111:
                    raise Refused(f"`{name}` is executable or setuid: only plain files (644) are data")
                if m.size > FILE_CAP:
                    raise Refused(f"`{name}` is over {FILE_CAP >> 20} MB")
                total += m.size
                if total > TOTAL_CAP or name in out:
                    raise Refused(f"the candidate is over {TOTAL_CAP >> 20} MB or names `{name}` twice")
                out[name] = tar.extractfile(m).read()
    except (tarfile.TarError, OSError, EOFError) as e:
        raise Refused(f"`{TAR}` isn't a readable tar ({type(e).__name__})") from None
    return out


def manifest(blobs: dict[str, bytes], mode: str, main: str) -> dict:
    try:
        man = json.loads(blobs.get(MANIFEST, b"").decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refused("the manifest isn't JSON") from None
    if not isinstance(man, dict) or man.get("version") != 1 or man.get("mode") != mode:
        raise Refused(f"the manifest isn't version 1 of mode {mode}")
    base = man.get("base")
    if not isinstance(base, str) or not SHA.fullmatch(base):
        raise Refused("the manifest's base isn't a commit id")
    if subprocess.run(["git", "-C", str(ROOT), "merge-base", "--is-ancestor", base, main],
                      capture_output=True).returncode:
        raise Refused(f"the base {base[:12]} isn't a commit of main")
    kinds = man.get("kinds")
    if not isinstance(kinds, list) or len(kinds) > 12 or not all(isinstance(k, str) and KIND.fullmatch(k)
                                                                 for k in kinds):
        raise Refused("the manifest's kinds aren't plain words")
    commits = man.get("commits")
    if not isinstance(commits, list) or len(commits) > 30:
        raise Refused("the manifest's commits aren't a short list")
    named = {MANIFEST} | {v for v in SIDE.values() if v in blobs}
    for i, c in enumerate(commits):
        if not isinstance(c, dict) or not isinstance(c.get("files"), list) or not isinstance(c.get("deleted"), list):
            raise Refused(f"commit {i} of the manifest is malformed")
        for p in c["files"] + c["deleted"]:
            p = safe_path(p)
            if not allowed.may_change(p, mode):
                raise Refused(f"`{allowed.SAFE.sub('', p)}`: not on the list the job may merge alone "
                              "(tools/kb/allowed.py)")
            if mode == allowed.EXPORT_MODE and not allowed.is_export(p) and not (allowed.is_changes(p)
                                                                                 and p in c["deleted"]):
                raise Refused(f"`{p}`: the export only moves the KB's pin, folds its changes files and "
                              "rewrites the readable export")
        for p in c["deleted"]:
            if not (allowed.is_data(p) or (mode == allowed.EXPORT_MODE and (allowed.is_changes(p)
                                                                             or allowed.is_export(p)))):
                raise Refused(f"`{p}`: only a data file may be deleted")
        for p in c["files"]:
            if f"blobs/{i}/{p}" not in blobs:
                raise Refused(f"`{p}`: named in commit {i} but not in the candidate")
            named.add(f"blobs/{i}/{p}")
    extra = sorted(set(blobs) - named)
    if extra:
        raise Refused(f"the candidate holds files its manifest doesn't name: `{allowed.SAFE.sub('', extra[0])}`")
    return man


def content_problems(path: str, old: bytes | None, new: bytes) -> list[str]:
    """What's wrong with one file's new bytes, against main's code's rules."""
    if allowed.is_changes(path):
        try:
            text_ = new.decode("utf-8")
        except UnicodeDecodeError:
            return [f"`{path}` isn't UTF-8 text"]
        if old is not None:
            return [f"`{path}`: a run never changes another run's KB changes file"]
        # Judged on main's KB, the one in use in this checkout (wowstats.kb.api).
        return allowed.changes_problems(path, text_)
    if path in allowed.LINES or path in allowed.VERSION_LINES:
        try:
            a, b = (x.decode("utf-8") if x is not None else None for x in (old, new))
        except UnicodeDecodeError:
            return [f"`{path}` isn't UTF-8 text"]
        return allowed.line_problems(path, a, b)
    if path.endswith(".gz"):
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(new)) as z:
                while z.read(1 << 20):
                    pass
        except (OSError, EOFError):
            return [f"`{path}` isn't gzip"]
        return []
    if path.endswith(".json"):
        try:
            json.loads(new.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return [f"`{path}` isn't JSON"]
    return []


def _guarded_tables(exporter: str) -> list[str]:
    spec = importlib.util.spec_from_file_location(f"guard_{Path(exporter).parent.name}", CODE / exporter)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(CODE / "tools"))
    spec.loader.exec_module(mod)
    return list(mod.GUARDED)


def shrink_problems(path: str, old: bytes | None, new: bytes, tables=_guarded_tables) -> list[str]:
    if path not in GUARDED or old is None:
        return []
    sys.path.insert(0, str(CODE / "tools"))
    import shrink_guard  # noqa: PLC0415 - tools/shrink_guard.py

    try:
        a, b = json.loads(old), json.loads(new)
    except ValueError:
        return []  # content_problems says it
    return [f"`{path}`: tables lost rows ({'; '.join(lost)}): tools/shrink_guard.py"
            for lost in [shrink_guard.shrunk(a, b, tables(GUARDED[path]))] if lost]


def _show(ref: str, path: str) -> bytes | None:
    r = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:{path}"], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def licence_problems(base: str, final: dict[str, bytes]) -> list[str]:
    # `base`: main's head, what the candidate's tags move from.
    """tools/kb/bump.py's licence and notice checks, made again from the releases themselves (data reads:
    GitHub's API, the release zips against their SHA256SUMS, ForeverDB.net's files against its manifest)."""
    import bump  # noqa: PLC0415 - tools/kb/bump.py, main's copy

    out = []

    def tag(path: str, ref_bytes: bytes | None) -> str:
        return (ref_bytes or b"").decode("utf-8", "replace").strip()

    if POLESTAR_TAG in final:
        old, new = tag(POLESTAR_TAG, _show(base, POLESTAR_TAG)), tag(POLESTAR_TAG, final[POLESTAR_TAG])
        from wowstats.kb import api  # noqa: PLC0415 - main's KB, the checkout's

        repo = (api.document("watch.json") or {}).get("polestar", {}).get("repo", "")
        if old != new:
            with tempfile.TemporaryDirectory(prefix="polestar-zips-") as zips:
                out += [f"polestar: {r}" for r in bump.check_polestar(
                    bump.Repo(), repo, old, new, codex=lambda rel: bump.codex_notice(rel, Path(zips)))]
    if FDB_TAG in final:
        old, new = tag(FDB_TAG, _show(base, FDB_TAG)), tag(FDB_TAG, final[FDB_TAG])
        if old != new:
            import checkout  # noqa: PLC0415 - tools/kb/checkout.py

            with tempfile.TemporaryDirectory(prefix="forever-db-") as tmp:
                try:
                    a = checkout.forever_db(old, Path(tmp) / "old")
                    b = checkout.forever_db(new, Path(tmp) / "new")
                    third = (_show(base, "THIRD_PARTY.md") or b"").decode("utf-8")
                    out += [f"forever-db: {r}" for r in bump.check_forever_db(Path(tmp) / "old", Path(tmp) / "new",
                                                                              a, b, third)]
                    notice = Path(tmp) / "new" / "NOTICE.md"
                    if "THIRD_PARTY.md" in final and notice.is_file():
                        mine = bump.approved_notice(final["THIRD_PARTY.md"].decode("utf-8"))
                        if bump._prose(mine) != bump._prose(notice.read_text(encoding="utf-8")) and \
                                bump._prose(mine) != bump._prose(bump.approved_notice(third)):
                            out.append("forever-db: THIRD_PARTY.md's notice copy is neither main's nor the release's")
                except Exception as e:  # noqa: BLE001 - an unusable release is a refusal
                    out.append(f"forever-db: the release couldn't be read again ({type(e).__name__})")
    if "THIRD_PARTY.md" in final and FDB_TAG not in final:
        import licence  # noqa: PLC0415 - tools/kb/licence.py

        if licence.notice_span(final["THIRD_PARTY.md"].decode("utf-8")) is None or \
                bump.approved_notice(final["THIRD_PARTY.md"].decode("utf-8")) != \
                bump.approved_notice((_show(base, "THIRD_PARTY.md") or b"").decode("utf-8")):
            out.append("THIRD_PARTY.md: its forever-db notice copy moved without a forever-db release")
    fdb_files = [f"{FDB_LICENCES}/{n}" for n in ("LICENSE.txt", "NOTICE.txt", "COPYING.txt")]
    if "data/foreverdb/item-sources.json" in final or any(f in final for f in fdb_files):
        import watch  # noqa: PLC0415

        fdb = watch.foreverdb()
        with tempfile.TemporaryDirectory(prefix="foreverdb-") as tmp:
            try:
                fdb.download(Path(tmp))
                _, _, lic = fdb.read_files(Path(tmp))
            except Exception as e:  # noqa: BLE001
                return out + [f"foreverdb: ForeverDB.net's files couldn't be read again ({type(e).__name__})"]
        for n, b in lic.items():
            path = f"{FDB_LICENCES}/{n}"
            was = _show(base, path)
            if path not in final:
                # The candidate keeps main's copy. A file ForeverDB.net changed since the build downloaded it is
                # the next run's to take, checked by its bump; not a reason to hold back what this run built
                # (11 Dec 2026: NOTICE.txt reworded a credit mid-run and the whole watch candidate was refused).
                continue
            if final[path] != b:
                out.append(f"foreverdb: `{path}` isn't what ForeverDB.net serves")
            elif was != b:
                out += [f"foreverdb: `{path}` makes bundling it incompatible with GPL-3.0, the owner decides: {w}"
                        for w in bump.licence.blockers(None if was is None else was.decode("utf-8", "replace"),
                                                       b.decode("utf-8", "replace"))]
    return out


def _write(path: str, data: bytes | None) -> None:
    """One listed file in the checkout, as a plain file; never through a symlink."""
    at = ROOT
    for part in path.split("/")[:-1]:
        at = at / part
        if at.is_symlink() or (at.exists() and not at.is_dir()):
            raise Refused(f"`{path}`: a folder on its way isn't a plain folder")
        at.mkdir(exist_ok=True)
    f = ROOT / path
    if f.is_symlink():
        f.unlink()
    if data is None:
        f.unlink(missing_ok=True)
        return
    f.write_bytes(data)
    f.chmod(0o644)


def side_files(blobs: dict[str, bytes], out: Path, mode: str = "watch") -> dict[str, Path]:
    """The reasons, the PR text, the texts the model read, the issues: checked shapes, and every text that
    reaches GitHub made inert (public)."""
    got = {}
    for key, name in SIDE.items():
        data = blobs.get(name)
        if data is None:
            continue
        if key == "issues" and mode == "watch":
            raise Refused(f"`{name}`: the watch keeps no sweep or budget issue")
        try:
            s = data.decode("utf-8")
        except UnicodeDecodeError:
            raise Refused(f"`{name}` isn't UTF-8") from None
        try:
            if key == "why":
                d = json.loads(s)
                if not isinstance(d, dict) or not all(isinstance(k, str) and KIND.fullmatch(k) and isinstance(v, str)
                                                      for k, v in d.items()):
                    raise Refused("the reasons aren't {kind: text}")
                # One line each: a reason is echoed after `::error::` too, where a newline starts a command.
                s = json.dumps({k: public(" ".join(v.split())) for k, v in d.items()}, indent=1) + "\n"
            elif key == "body":
                s = public(s)
            elif key in ("sources", "issues"):
                lines = []
                for line in s.splitlines():
                    if line.strip():
                        r = json.loads(line)
                        if not isinstance(r, dict):
                            raise Refused(f"`{name}` holds a line that isn't an object")
                        if key == "issues" and (r.get("kind") not in ISSUE_KINDS or r.get("label") != LABEL
                                                or not all(isinstance(r.get(k), str | None) for k in
                                                           ("title", "body", "closing"))):
                            raise Refused(f"`{name}`: an issue the build job may not keep")
                        if key == "issues":
                            r = {**r, "title": public(" ".join((r.get("title") or "").split()), GITHUB_TITLE_MAX),
                                 **{k: None if r.get(k) is None else public(r[k]) for k in ("body", "closing")}}
                        lines.append(json.dumps(r))
                if key == "issues":
                    s = "".join(f"{x}\n" for x in lines)
        except ValueError:
            raise Refused(f"`{name}` isn't JSON") from None
        p = out / Path(name).name
        p.write_text(s, encoding="utf-8")
        got[key] = p
    return got


class _Conflict(Exception):
    pass


_MISSING = object()


def _by_key(v) -> str | None:
    """The field a list's rows are keyed by (`id`, else `key`) when every row is an object with a distinct one."""
    if not isinstance(v, list) or not v or not all(isinstance(x, dict) for x in v):
        return None
    for k in ("id", "key"):
        ids = [x.get(k) for x in v]
        if all(isinstance(i, str) and i for i in ids) and len(set(ids)) == len(ids):
            return k
    return None


def merge3(base, head, new):
    """`new`'s changes from `base`, onto `head`: a value only the build moved takes the build's, one only main
    moved keeps main's, one both moved to the same is that; both moved differently is _Conflict. An object's keys
    and a list of rows with ids merge one by one (main's order, then what the build added); _MISSING is a value
    one side doesn't have."""
    if new == base or head == new:
        return head
    if head == base:
        return new
    sides = [x for x in (base, head, new) if x is not _MISSING]
    if all(isinstance(x, dict) for x in sides):
        b, h, n = ({} if x is _MISSING else x for x in (base, head, new))
        out = {}
        for k in [*h, *(k for k in n if k not in h)]:
            v = merge3(b.get(k, _MISSING), h.get(k, _MISSING), n.get(k, _MISSING))
            if v is not _MISSING:
                out[k] = v
        return out
    if all(isinstance(x, list) for x in sides):
        if base is not _MISSING and len(base) == len(head) == len(new) and _by_key(head) is None:
            return [merge3(b, h, n) for b, h, n in zip(base, head, new, strict=True)]
        key = _by_key(head) or _by_key(new)
        if key and all(_by_key(x) == key or x == [] for x in sides):
            as_dict = [None if x is _MISSING else {r[key]: r for r in x} for x in (base, head, new)]
            merged = merge3(*(_MISSING if d is None else d for d in as_dict))
            return list(merged.values()) if isinstance(merged, dict) else merged
    raise _Conflict


def _changes_text(ops: list[dict]) -> str:
    return "".join(json.dumps(op, ensure_ascii=False, separators=(",", ":")) + "\n" for op in ops)


def rebase_changes(ops: list[dict], built_on: str, onto: str | None = None) -> list[dict]:
    """A run's KB changes (built on the KB at git ref `built_on`) made again on the KB at `onto` (None: the KB in
    use, main's in this checkout): each document the run changed, merged with what main did to it since
    (merge3, Refused when both moved one value differently), and its vectors; the changes that turn main's KB
    into that. Unchanged when main didn't touch those documents. Each run hands over its own changes file, so
    two never conflict in git: the conflict is here, value by value, as it was for watch.json's state
    (2026-12-06: the watch's #548 moved `client_build`, then the official candidate rewrote the whole file)."""
    import shutil  # noqa: PLC0415

    import web  # noqa: PLC0415 - tools/kb/web.py, main's copy
    from wowstats.kb import api  # noqa: PLC0415

    docs = sorted({op["doc"] for op in ops if "doc" in op})
    with tempfile.TemporaryDirectory(prefix="kb-rebase-") as t:
        t = Path(t)
        new, main_db, merged, changes = t / "new.db", t / "main.db", t / "merged.db", t / "changes.jsonl"
        with web.kb_at(built_on) as p:
            shutil.copy(p, new)
            b = {d: api.document(d) for d in docs}
        with web.kb_at(onto) if onto else contextlib.nullcontext(api.path()) as p:
            shutil.copy(p, main_db)
            shutil.copy(p, merged)
            m = {d: api.document(d) for d in docs}
        if b == m:
            return ops
        changes.write_text(_changes_text(ops), encoding="utf-8")
        web.kb_cli("apply", str(changes), "--db", str(new))
        with api.use(new):
            n = {d: api.document(d) for d in docs}
        with api.use(merged):
            for d in docs:
                try:
                    got = merge3(*(_MISSING if x is None else x for x in (b[d], m[d], n[d])))
                except _Conflict:
                    raise Refused(f"`{d}`: main moved a value this build moved too, differently (built on "
                                  f"{built_on[:12]}); the next run makes it from main") from None
                if got is _MISSING:
                    if api.exists(d):
                        api.delete_document(d)
                elif got != m[d]:
                    api.put_document(d, got)
        vecs = [op for op in ops if op["op"] in ("vec", "unvec")]
        if vecs:
            changes.write_text(_changes_text(vecs), encoding="utf-8")
            web.kb_cli("apply", str(changes), "--db", str(merged))
        web.kb_cli("diff", str(main_db), "--out", str(changes), "--db", str(merged))
        return [json.loads(line) for line in changes.read_text(encoding="utf-8").splitlines() if line.strip()]


def kb_moved(built_on: str, head: str) -> bool:
    """Whether main's KB (its pin and its changes files) moved between two commits."""
    def files(ref: str) -> str:
        return git("ls-tree", "-r", ref, "--", allowed.KB_LOCK, allowed.KB_CHANGES, check=False)
    return files(built_on) != files(head)


def export_problems(head: str, final: dict[str, bytes], deleted: list[str], content: str) -> list[str]:
    """The weekly export's fold, checked in the checkout once its commits are made: the new pin and the changes
    files left give main's KB back (its content hash, `content`: the pinned file pulled from GHCR and checked
    against its digest by `python -m wowstats.kb materialize`), and every readable export file it writes is what
    main's KB exports, byte for byte."""
    import web  # noqa: PLC0415 - tools/kb/web.py, main's copy

    out = []
    with tempfile.TemporaryDirectory(prefix="kb-export-") as t:
        t = Path(t)
        try:
            web.kb_cli("materialize", "--out", str(t / "folded.db"), "--force")
            got = web.kb_cli("hash", "--db", str(t / "folded.db")).strip()
        except RuntimeError as e:
            return [f"export: the new pin can't be read ({allowed.SAFE.sub(' ', str(e))[:200]})"]
        if got != content:
            return [f"export: the new pin and the changes left give KB content {got[:16]}, main's is {content[:16]}"]
        web.kb_cli("export", "--out", str(t / "export"), "--db", str(t / "folded.db"))
        for p, data in final.items():
            if not p.startswith(allowed.KB_EXPORT):
                continue
            rel = p[len(allowed.KB_EXPORT):]
            want = (t / "export" / rel).read_bytes() if (t / "export" / rel).is_file() else _show(head, p)
            if data != want:
                out.append(f"export: `{p}` isn't what main's KB exports")
        out += [f"export: `{p}` was removed but main's KB still exports it" for p in deleted
                if p.startswith(allowed.KB_EXPORT) and (t / "export" / p[len(allowed.KB_EXPORT):]).is_file()]
    return out


def apply(candidate: Path, mode: str, branch: str, out: Path, main: str = "origin/main",
          licences=licence_problems, tables=_guarded_tables) -> dict:
    """{'base', 'title', 'kinds', 'committed', 'stopped': [reasons]}; the branch made in the checkout.

    The checkout stays at main's head for the whole job: the code that judges (this file, allowed.py, the
    shrink guard, bump.py, and every later step: the gates, the rebase, land.py) is main's head, never a
    tree the candidate names. The candidate's base is data only: a file main changed since the build
    started can't be judged against what the build saw, so it is refused and the next watch run rebuilds
    from main, except the run's KB changes file, made again on main's KB when it moved (rebase_changes) and
    judged there like any other; every other file is whole and goes onto main's head as it is.
    `base` in the result is that head. Any exception is a stop too, with its one-line message: a broken
    check is never silent."""
    out.mkdir(parents=True, exist_ok=True)
    head = git("rev-parse", "HEAD").strip()
    res = {"base": head, "title": "", "kinds": "", "committed": 0, "stopped": []}
    written: list[str] = []
    if not candidate.exists():  # the build job handed nothing over (it failed early): nothing to apply
        return res
    try:
        blobs = members(candidate)
        man = manifest(blobs, mode, main)
        built_on = man["base"]
        res.update(kinds=" ".join(man["kinds"]), title=text(man.get("title"), 200))
        side_files(blobs, out, mode)
        touched = sorted({p for c in man["commits"] for p in c["files"] + c["deleted"]})
        moved = [p for p in touched if _show(built_on, p) != _show(head, p)]
        if mode != allowed.EXPORT_MODE and kb_moved(built_on, head):
            for i, c in enumerate(man["commits"]):
                for p in [p for p in c["files"] if allowed.is_changes(p)]:
                    ops, why = allowed.read_changes(p, blobs[f"blobs/{i}/{p}"].decode("utf-8", "replace"))
                    if why:
                        raise Refused(*why)
                    blobs[f"blobs/{i}/{p}"] = _changes_text(rebase_changes(ops, built_on)).encode()
        if moved:
            raise Refused(*(f"`{p}`: main changed it after the build started (built on {built_on[:12]}, main is "
                            f"{head[:12]}); the next watch run rebuilds the update from main" for p in moved))
        git("switch", "-q", "-C", branch)  # at main's head: the same tree, the same code
        final: dict[str, bytes] = {}
        problems = []
        for i, c in enumerate(man["commits"]):
            for p in c["files"]:
                new = blobs[f"blobs/{i}/{p}"]
                if not allowed.is_changes(p):  # the run's own changes file grows commit by commit: judged whole
                    problems += content_problems(p, final[p] if p in final else _show(head, p), new)
                final[p] = new
        for p in [p for p in final if allowed.is_changes(p)]:
            problems += content_problems(p, _show(head, p), final[p])
        for p, new in final.items():
            problems += shrink_problems(p, _show(head, p), new, tables)
        if problems:
            raise Refused(*dict.fromkeys(problems))
        if mode == allowed.EXPORT_MODE:
            import web  # noqa: PLC0415 - tools/kb/web.py, main's copy
            from wowstats.kb import api  # noqa: PLC0415

            content = web.kb_cli("hash", "--db", str(api.path())).strip()  # main's KB, before the commits
        lic = licences(head, final)
        if lic:
            raise Refused(*lic)
        for i, c in enumerate(man["commits"]):
            paths = c["files"] + c["deleted"]
            for p in c["files"]:
                written.append(p)
                _write(p, blobs[f"blobs/{i}/{p}"])
            for p in c["deleted"]:
                _write(p, None)
            if paths:
                git("add", "-A", "--", *paths)
            if git("diff", "--cached", "--name-only").strip():
                git("commit", "-q", "-m", text(c.get("subject"), 200) or f"kb-refresh {mode}")
        if mode == allowed.EXPORT_MODE:
            gone = [p for c in man["commits"] for p in c["deleted"]]
            exp = export_problems(head, final, gone, content)
            if exp:
                raise Refused(*exp)
        left = allowed.problems(head, "HEAD", mode)
        if left:
            raise Refused(*left)
        res["committed"] = int(bool(git("rev-list", f"{head}..HEAD").strip()))
    except Exception as e:  # noqa: BLE001 - a refusal, or the check itself broke: both stop, with the reason
        reasons = ([f"candidate: {r}" for r in e.args] if isinstance(e, Refused) else
                   [f"candidate: the check itself failed ({type(e).__name__}: "
                    f"{allowed.SAFE.sub(' ', (str(e).strip().splitlines() or [''])[0])[:300].strip()})"])
        git("switch", "-q", "-f", "-C", branch, head, check=False)  # main's head, nothing of the candidate left
        git("reset", "-q", "--hard", head, check=False)
        for p in written:
            if _show(head, p) is None:
                (ROOT / p).unlink(missing_ok=True)
        res.update(committed=0, stopped=reasons)
        (out / "stopped.json").write_text(json.dumps({"refused": reasons}, indent=1) + "\n", encoding="utf-8")
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack")
    p.add_argument("--base", required=True)
    p.add_argument("--mode", required=True, choices=MODES)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--kinds", default="")
    p.add_argument("--title", default="")
    for k in SIDE:
        p.add_argument(f"--{k}")
    a_ = sub.add_parser("apply")
    a_.add_argument("--candidate", required=True, type=Path)
    a_.add_argument("--mode", required=True, choices=MODES)
    a_.add_argument("--branch", required=True)
    a_.add_argument("--out", required=True, type=Path)
    a_.add_argument("--main", default="origin/main")
    a = ap.parse_args(argv)
    if a.cmd == "pack":
        print(pack(a.base, a.mode, a.out, a.kinds, a.title, {k: getattr(a, k) for k in SIDE}))
        return 0
    res = apply(a.candidate, a.mode, a.branch, a.out, a.main)
    print(json.dumps(res, indent=1))
    if gh_out := os.environ.get("GITHUB_OUTPUT"):
        with open(gh_out, "a", encoding="utf-8") as f:
            for k in ("base", "title", "kinds", "committed"):
                f.write(f"{k}={res[k]}\n")
            f.write(f"stopped={1 if res['stopped'] else 0}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
