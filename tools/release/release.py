"""The release flow's decisions: which version, what changes in the tree, the notes.

.github/workflows/release.yml calls this; docs/development.md, "Releasing",
says which button to press. Four commands:

  plan  --channel stable|rc --bump auto|patch|minor|major [--kb-note TEXT]
        Reads pyproject.toml, the commits since the one that set its version
        and the repository's v* tags (git only, offline), and prints
        `key=value` lines (GITHUB_OUTPUT format): mode, version, tag,
        prerelease. Refuses with a message on stderr and exit 1 when there is
        nothing to release or the inputs don't fit the tree.
  apply VERSION
        Writes VERSION everywhere the tree carries it.
  notes VERSION --repo OWNER/NAME [--kb-note TEXT] [--more-url URL]
        Prints the GitHub release notes for VERSION: the "Release note" and
        "Upgrading" sections of the pull requests merged since the previous
        v* tag (GitHub's API through `gh`), in merge order, cut to fit
        GitHub's release body with a link to URL when they don't.
  pr-body VERSION
        Prints the release pull request's body: short, never the notes.

Release notes live in GitHub Releases, written from each pull request's
description (.github/pull_request_template.md): "## Release note" (one to
three lines for a player or an operator, or "none") and "## Upgrading" (only
when a variable, port, volume or route changes). A pull request with "none"
or no section adds nothing but its number, under "Other changes", so nothing
disappears without a trace. CHANGELOG.md was removed on 2026-12-06: every
pull request edited its "Unreleased" section, and the ones in flight kept
conflicting on it.

Modes:
  prepare  Commits landed since the version was set: the release commit
           (apply) comes first, through a pull request like any other change,
           then the tag.
  tag      The tree already carries an untagged version and nothing landed
           after the commit that set it: a release commit that was merged but
           never tagged (an interrupted run, or one prepared by hand). Tag it
           as it is.

Versions are X.Y.Z or X.Y.Z-rc.N (a release candidate, a GitHub prerelease).
`bump` picks the next X.Y.Z from the current version (auto means patch);
while a candidate series is open, channel rc cuts the next candidate and
channel stable promotes it, and bump must stay auto. A final's notes carry
its candidates' notes too, newest first.

--kb-note: the knowledge base refresh's line (tools/release/kb.py note, for
a run kb-release.yml started), added under "### Knowledge base" in the
release's notes. It counts as an entry, so a refresh alone makes a release;
it never turns a `tag` run into a new version.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import docs_values  # noqa: E402  (tools/docs_values.py: the values the public pages quote)

VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?$")
# The release PR's squash commit ("Release 0.15.7 (#560)"): never a change of its own.
RELEASE_COMMIT_RE = re.compile(r"^Release \d+\.\d+\.\d+(?:-rc\.\d+)?(?: \(#\d+\))?$")


class Refused(Exception):
    """The inputs don't make a release: the message says why and what to press instead."""


@dataclass(frozen=True)
class Version:
    major: int
    minor: int
    patch: int
    rc: int | None = None

    @classmethod
    def parse(cls, text: str) -> Version:
        m = VERSION_RE.match(text.strip())
        if not m:
            raise Refused(f"not a release version: {text!r} (X.Y.Z or X.Y.Z-rc.N)")
        a, b, c, rc = m.groups()
        return cls(int(a), int(b), int(c), int(rc) if rc else None)

    @property
    def core(self) -> Version:
        return Version(self.major, self.minor, self.patch)

    def bumped(self, kind: str) -> Version:
        if kind == "major":
            return Version(self.major + 1, 0, 0)
        if kind == "minor":
            return Version(self.major, self.minor + 1, 0)
        return Version(self.major, self.minor, self.patch + 1)

    def candidate(self, n: int) -> Version:
        return Version(self.major, self.minor, self.patch, n)

    def pep440(self) -> str:
        """The normalized form packaging tools write (uv.lock): 0.7.0rc1."""
        core = f"{self.major}.{self.minor}.{self.patch}"
        return core if self.rc is None else f"{core}rc{self.rc}"

    def order(self) -> tuple:
        """Sort key: a candidate sorts below its final (0.7.0-rc.4 < 0.7.0)."""
        return (self.major, self.minor, self.patch, self.rc is None, self.rc or 0)

    def __str__(self) -> str:
        core = f"{self.major}.{self.minor}.{self.patch}"
        return core if self.rc is None else f"{core}-rc.{self.rc}"


@dataclass(frozen=True)
class Plan:
    mode: str  # prepare | tag
    version: Version

    def lines(self) -> list[str]:
        return [f"mode={self.mode}", f"version={self.version}", f"tag=v{self.version}",
                f"prerelease={'true' if self.version.rc is not None else 'false'}"]


# ------------------------------------------------------------------ reading


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout


def current_version(root: Path) -> Version:
    m = re.search(r'^version = "([^"]+)"', (root / "pyproject.toml").read_text(), re.M)
    if not m:
        raise Refused("pyproject.toml has no version")
    return Version.parse(m.group(1))


def git_tags(root: Path) -> set[str]:
    return set(git(root, "tag", "--list", "v*").split())


def commits(root: Path, since: str | None, head: str = "HEAD") -> list[tuple[str, str]]:
    """(sha, subject) of each change in since..head, oldest first, without release commits."""
    rng = f"{since}..{head}" if since else head
    out = git(root, "log", "--reverse", "--format=%H%x09%s", rng)
    pairs = [tuple(line.split("\t", 1)) for line in out.splitlines() if line.strip()]
    return [(sha, subject) for sha, subject in pairs if not RELEASE_COMMIT_RE.match(subject)]


def pending(root: Path, current: Version) -> str:
    """The changes landed since the tree's version was released (its tag), or
    since the commit that set it (its release commit) while it has none. The
    tag, when there is one: a release whose main moved during its run is
    tagged on the commit it checked, and what merged after that is pending."""
    tag = f"v{current}"
    base = tag if tag in git_tags(root) else git(
        root, "log", "-1", "--format=%H", "-S", f'version = "{current}"', "--", "pyproject.toml").strip()
    return "\n".join(f"{sha[:12]} {subject}" for sha, subject in commits(root, base or None))


# ----------------------------------------------------------------- deciding


def decide(*, current: Version, pending: str, tags: set[str], channel: str, bump: str, kb_note: str = "") -> Plan:
    if channel not in ("stable", "rc"):
        raise Refused(f"channel is stable or rc, not {channel!r}")
    if bump not in ("auto", "patch", "minor", "major"):
        raise Refused(f"bump is auto, patch, minor or major, not {bump!r}")
    written = bool(pending.strip())
    has_entries = written or bool(kb_note.strip())
    tagged = f"v{current}" in tags

    if not tagged and not written:
        # A release commit is on main without its tag: finish that release.
        if (channel == "rc") != (current.rc is not None):
            raise Refused(f"main carries {current}, untagged, ready to release; run channel="
                          f"{'rc' if current.rc is not None else 'stable'} to tag it")
        if bump != "auto":
            raise Refused(f"main carries {current}, untagged, ready to release; bump must be auto")
        return Plan("tag", current)

    if current.rc is not None:
        if bump != "auto":
            raise Refused(f"{current} is an open release candidate series: bump=auto with channel=rc "
                          f"cuts the next candidate, channel=stable releases {current.core}")
        if channel == "stable":
            return Plan("prepare", current.core)
        if not has_entries:
            raise Refused(f"nothing merged since {current}")
        return Plan("prepare", current.candidate(current.rc + 1))

    if not has_entries:
        raise Refused(f"nothing merged since {current}")
    core = current.bumped("patch" if bump == "auto" else bump)
    return Plan("prepare", core.candidate(1) if channel == "rc" else core)


def plan(root: Path, channel: str, bump: str, kb_note: str = "") -> Plan:
    current = current_version(root)
    return decide(current=current, pending=pending(root, current), tags=git_tags(root),
                  channel=channel, bump=bump, kb_note=kb_note)


# ----------------------------------------------------------------- applying

# Every file that carries the version, with the line that holds it.
# tests/test_shipper_update.py keeps pyproject, the package and the shipper
# equal; uv.lock holds the project's own entry in PEP 440 form. The shipper's
# line is in its part and in the file built from it (tools/shipper_bundle.py).
TARGETS = (
    ("pyproject.toml", r'^(version = ")[^"]+(")', str),
    ("wow_forever_coach/__init__.py", r'^(__version__ = ")[^"]+(")', str),
    ("shipper/parts/common.py", r'^(VERSION = ")[^"]+(")', str),
    ("shipper/wow_stats.py", r'^(VERSION = ")[^"]+(")', str),
    ("uv.lock", r'(\[\[package\]\]\nname = "wow-forever-coach-mcp"\nversion = ")[^"]+(")', Version.pep440),
    (".github/ISSUE_TEMPLATE/bug.yml", r'^(\s*placeholder: "wow-forever-coach )[^"]+(")', str),
)


def apply(root: Path, version: Version) -> list[str]:
    changed = []
    for rel, pattern, form in TARGETS:
        path = root / rel
        text = path.read_text()
        new, n = re.subn(pattern, lambda m: f"{m.group(1)}{form(version)}{m.group(2)}", text, count=1, flags=re.M)
        if n != 1:
            raise Refused(f"{rel}: no version line to rewrite")
        if new != text:
            path.write_text(new)
            changed.append(rel)
    return changed


# ------------------------------------------------- the pull requests' notes


@dataclass(frozen=True)
class PR:
    number: int
    body: str


HEADING_RE = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t#]*$", re.M)
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
NONE_RE = re.compile(r"^\W*(none|n/?a|nothing)\W*$", re.I)


def section(body: str, name: str) -> str:
    """The text under a "## <name>" heading of a PR description, comments out, "none" as empty."""
    text = COMMENT_RE.sub("", (body or "").replace("\r\n", "\n"))
    heads = list(HEADING_RE.finditer(text))
    for i, h in enumerate(heads):
        if h.group(1).strip().lower().rstrip(":") == name.lower():
            end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
            got = text[h.end():end].strip()
            return "" if NONE_RE.match(got) else got
    return ""


def bullets(text: str) -> list[str]:
    """One bullet per line or list item; an indented line continues the item above."""
    items: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        if line[:1] in (" ", "\t") and items and not re.match(r"\s*[-*+] ", line):
            items[-1] += " " + line.strip()
            continue
        items.append(re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line).strip())
    return [f"- {item}" for item in items if item]


def freeze(text: str, values: dict[str, str]) -> str:
    """`{{name}}` -> the value this release ships with; an unknown name stays as it is."""
    return docs_values.PLACEHOLDER.sub(lambda m: values.get(m[1], m[0]), text)


def compose(changes: Iterable[tuple[str, PR | None]], kb_note: str = "") -> str:
    """The notes of one range: (sha, its PR or None) in merge order."""
    lines: list[str] = []
    upgrading: list[str] = []
    other: list[str] = []
    seen: set[int] = set()
    for sha, pr in changes:
        if pr is None:
            other.append(sha[:7])
            continue
        if pr.number in seen:
            continue
        seen.add(pr.number)
        note = bullets(section(pr.body, "Release note"))
        up = section(pr.body, "Upgrading")
        lines += note
        if up:
            upgrading.append(up)
        if not note and not up:
            other.append(f"#{pr.number}")
    parts = ["\n".join(lines)] if lines else []
    if upgrading:
        parts.append("### Upgrading\n\n" + "\n\n".join(upgrading))
    if kb_note.strip():  # one line, whatever it was given
        parts.append(f"### Knowledge base\n\n- {' '.join(kb_note.split())}")
    if other:
        parts.append(f"<details><summary>Other changes ({len(other)})</summary>\n\n{', '.join(other)}\n\n</details>")
    return "\n\n".join(parts)


def ranges(tags: Iterable[str], version: Version) -> list[tuple[str, str | None]]:
    """(name, tag the range starts after) of VERSION's own changes, then each candidate's (newest first).

    Each range ends at the next one's start; VERSION's own ends at HEAD.
    """
    earlier = sorted((Version.parse(t[1:]) for t in tags if VERSION_RE.match(t[1:])), key=Version.order)
    earlier = [v for v in earlier if v.order() < version.order()]
    if version.rc is not None or not earlier:
        return [(str(version), f"v{earlier[-1]}" if earlier else None)]
    finals = [v for v in earlier if v.rc is None]
    after = finals[-1].order() if finals else ()
    series = [v for v in earlier if v.rc is not None and v.core == version and v.order() > after]
    start = f"v{finals[-1]}" if finals else None
    if not series:
        return [(str(version), f"v{earlier[-1]}")]
    out = [(str(version), f"v{series[-1]}")]
    for i in range(len(series) - 1, -1, -1):
        out.append((str(series[i]), f"v{series[i - 1]}" if i else start))
    return out


def released_tags(root: Path, head: str = "HEAD") -> list[str]:
    """The v* tags HEAD contains, and those at or below the tree's version:
    a release whose main moved during its run is tagged on the commit it
    checked, off main's line (release.yml, land), where `git tag --merged`
    misses it."""
    merged = set(git(root, "tag", "--merged", head, "--list", "v*").split())
    current = current_version(root)
    return sorted(t for t in git_tags(root) if t in merged or (
        VERSION_RE.match(t[1:]) and Version.parse(t[1:]).order() <= current.order()))


def last_tag(root: Path) -> str:
    """The newest release's tag (released_tags), "" if none."""
    tags = [t for t in released_tags(root) if VERSION_RE.match(t[1:])]
    return max(tags, key=lambda t: Version.parse(t[1:]).order()) if tags else ""


def fetch_prs(repo: str, shas: list[str]) -> dict[str, PR | None]:
    """Each commit's pull request (the one it was merged as), from GitHub's GraphQL API through `gh`."""
    owner, name = repo.split("/", 1)
    got: dict[str, PR | None] = {}
    for i in range(0, len(shas), 40):
        chunk = shas[i:i + 40]
        fields = " ".join(
            f'c{j}: object(oid: "{sha}") {{ ... on Commit {{ associatedPullRequests(first: 5) '
            f"{{ nodes {{ number body merged mergeCommit {{ oid }} }} }} }} }}"
            for j, sha in enumerate(chunk))
        query = f'query {{ repository(owner: "{owner}", name: "{name}") {{ {fields} }} }}'
        out = subprocess.run(["gh", "api", "graphql", "-f", f"query={query}"], capture_output=True, text=True,
                             check=True).stdout
        repo_data = json.loads(out)["data"]["repository"]
        for j, sha in enumerate(chunk):
            nodes = ((repo_data.get(f"c{j}") or {}).get("associatedPullRequests") or {}).get("nodes") or []
            nodes = [n for n in nodes if n.get("merged")]
            own = [n for n in nodes if (n.get("mergeCommit") or {}).get("oid") == sha] or nodes
            got[sha] = PR(own[0]["number"], own[0].get("body") or "") if own else None
    return got


# GitHub's limits are in characters; size() counts UTF-8 bytes, never fewer.
PR_BODY_LIMIT = 65_536
RELEASE_BODY_LIMIT = 125_000
# The notes' share of the release body: publish appends the "### Images"
# lines (two tag@digest refs, a few hundred bytes) after them.
NOTES_LIMIT = RELEASE_BODY_LIMIT - 5_000


def size(text: str) -> int:
    return len(text.encode())


def notes(root: Path, version: Version, *, kb_note: str = "", more_url: str = "", head: str = "HEAD",
          prs: Callable[[list[str]], dict[str, PR | None]] | None = None, limit: int = NOTES_LIMIT,
          repo: str = "") -> str:
    """VERSION's notes from the PRs merged since the previous tag; a final also carries its candidates'.

    Past `limit`, the notes stop at the last paragraph that fits and link
    `more_url` (the compare view of the range) instead.
    """
    if prs is None:
        if not repo:
            raise Refused("notes need --repo OWNER/NAME to read the pull requests")
        prs = lambda shas: fetch_prs(repo, shas)  # noqa: E731
    parts_of = ranges(released_tags(root, head), version)
    bounds = [head] + [f"v{name}" for name, _ in parts_of[1:]]
    spans = [(name, since, commits(root, since, end)) for (name, since), end in zip(parts_of, bounds, strict=True)]
    found = prs([sha for *_, cs in spans for sha, _ in cs])
    texts = []
    for i, (name, _, cs) in enumerate(spans):
        text = compose(((sha, found.get(sha)) for sha, _ in cs), kb_note if i == 0 else "")
        if i == 0:
            if not text and len(spans) > 1:
                text = "No changes since the last release candidate."
            texts.append(text or "No changes.")
        elif text:
            texts.append(f"### From {name}\n\n{text}")
    full = "\n\n".join(texts).strip() + "\n"
    if docs_values.PLACEHOLDER.search(full):
        # "Polestar {{polestar_version}}" in a PR's note keeps the value this release ships with.
        full = freeze(full, docs_values.values(root))
    if size(full) <= limit:
        return full
    where = f"[the merged pull requests]({more_url})" if more_url else "the merged pull requests"
    tail = f"\n\n**The notes stop here: GitHub caps a release's text.** All of them: {where}.\n"
    cut = full.encode()[:limit - size(tail)].decode(errors="ignore")
    # A paragraph boundary, so no list, table or code fence is cut in half; else a line.
    cut = cut[:cut.rfind("\n\n")] if "\n\n" in cut else cut[:cut.rfind("\n")]
    return cut.rstrip() + tail


def pr_body(version: Version) -> str:
    """The release PR's body, whatever the release's size: nothing in it grows with the notes."""
    return (f"The release commit for v{version}: the version in every file that carries it. The release run "
            "merges it once the checks pass, then builds, tags and publishes.\n\n"
            "The notes are the \"Release note\" and \"Upgrading\" sections of the pull requests merged since "
            "the previous release: the run's summary shows them, the GitHub release carries them once published.\n")


# ---------------------------------------------------------------------- cli


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--channel", default="stable")
    p.add_argument("--bump", default="auto")
    p.add_argument("--kb-note", default="")
    a = sub.add_parser("apply")
    a.add_argument("version")
    n = sub.add_parser("notes")
    n.add_argument("version")
    n.add_argument("--repo", required=True)
    n.add_argument("--kb-note", default="")
    n.add_argument("--more-url", default="")
    n.add_argument("--head", default="HEAD")
    b = sub.add_parser("pr-body")
    b.add_argument("version")
    ap.add_argument("--root", type=Path, default=ROOT)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "plan":
            print("\n".join(plan(args.root, args.channel, args.bump, args.kb_note).lines()))
        elif args.cmd == "apply":
            print("\n".join(apply(args.root, Version.parse(args.version))))
        elif args.cmd == "notes":
            sys.stdout.write(notes(args.root, Version.parse(args.version), kb_note=args.kb_note,
                                   more_url=args.more_url, head=args.head, repo=args.repo))
        else:
            sys.stdout.write(pr_body(Version.parse(args.version)))
    except Refused as e:
        print(f"release: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
