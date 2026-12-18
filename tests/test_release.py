"""tools/release/release.py: the version a release button cuts, the release
commit it writes and the notes it publishes, on a copy of the real tree's
version files in a git repo, with made-up pull requests."""

from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("release", ROOT / "tools/release/release.py")
release = importlib.util.module_from_spec(_spec)
sys.modules["release"] = release  # dataclasses look their module up there
_spec.loader.exec_module(release)
V, Refused, decide, PR = release.Version.parse, release.Refused, release.decide, release.PR


def plan(current, pending="x", tags=(), channel="stable", bump="auto"):
    p = decide(current=V(current), pending=pending, tags=set(tags), channel=channel, bump=bump)
    return p.mode, str(p.version)


@pytest.mark.parametrize("current,channel,bump,want", [
    ("0.6.1", "rc", "minor", "0.7.0-rc.1"),
    ("0.6.1", "stable", "minor", "0.7.0"),
    ("0.6.1", "stable", "auto", "0.6.2"),
    ("0.6.1", "rc", "major", "1.0.0-rc.1"),
    ("0.7.0-rc.1", "rc", "auto", "0.7.0-rc.2"),
    ("0.7.0-rc.2", "stable", "auto", "0.7.0"),
])
def test_next_version(current, channel, bump, want):
    assert plan(current, tags={f"v{current}"}, channel=channel, bump=bump) == ("prepare", want)


def test_a_final_promotes_its_candidate_with_nothing_new():
    assert plan("0.7.0-rc.2", pending="", tags={"v0.7.0-rc.2"}) == ("prepare", "0.7.0")


def test_an_untagged_release_commit_is_tagged_as_it_is():
    # Merged, never tagged (an interrupted run, a release PR made by hand).
    assert plan("0.7.0-rc.1", pending="", tags={"v0.6.1"}, channel="rc") == ("tag", "0.7.0-rc.1")
    assert plan("0.7.0", pending="", tags={"v0.6.1"}) == ("tag", "0.7.0")


@pytest.mark.parametrize("current,pending,tags,channel,bump,says", [
    ("0.6.1", "", {"v0.6.1"}, "stable", "auto", "nothing merged"),
    ("0.7.0-rc.1", "", {"v0.7.0-rc.1"}, "rc", "auto", "nothing merged"),
    ("0.7.0-rc.1", "x", {"v0.7.0-rc.1"}, "rc", "minor", "open release candidate"),
    ("0.7.0-rc.1", "", set(), "stable", "auto", "channel=rc"),
    ("0.7.0", "", set(), "stable", "minor", "bump must be auto"),
    ("0.6.1", "x", set(), "beta", "auto", "channel is"),
    ("0.6.1", "x", set(), "rc", "huge", "bump is"),
])
def test_refusals_say_what_to_press(current, pending, tags, channel, bump, says):
    with pytest.raises(Refused, match=says):
        decide(current=V(current), pending=pending, tags=tags, channel=channel, bump=bump)


def _git(tree, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args], cwd=tree,
                          check=True, capture_output=True, text=True).stdout.strip()


def _commit(tree, subject):
    _git(tree, "add", "-A")
    _git(tree, "commit", "-qm", subject, "--allow-empty")
    return _git(tree, "rev-parse", "HEAD")


@pytest.fixture
def tree(tmp_path):
    """The real files that carry the version, in a git repo at 1.2.0-rc.2, tagged."""
    for rel, *_ in release.TARGETS:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    _git(tmp_path, "init", "-q")
    _commit(tmp_path, "Initial (#1)")
    release.apply(tmp_path, V("1.2.0-rc.2"))
    _commit(tmp_path, "Release 1.2.0-rc.2 (#2)")
    _git(tmp_path, "tag", "v1.2.0-rc.2")
    return tmp_path


def test_apply_writes_every_version(tree):
    changed = release.apply(tree, V("1.2.0-rc.3"))
    assert set(changed) == {rel for rel, *_ in release.TARGETS}
    assert tomllib.loads((tree / "pyproject.toml").read_text())["project"]["version"] == "1.2.0-rc.3"
    assert '__version__ = "1.2.0-rc.3"' in (tree / "wow_forever_coach/__init__.py").read_text()
    assert re.search(r'^VERSION = "1\.2\.0-rc\.3"$', (tree / "shipper/wow_stats.py").read_text(), re.M)
    lock = (tree / "uv.lock").read_text()
    assert '[[package]]\nname = "wow-forever-coach-mcp"\nversion = "1.2.0rc3"' in lock  # PEP 440, as uv writes it
    assert 'placeholder: "wow-forever-coach 1.2.0-rc.3"' in (tree / ".github/ISSUE_TEMPLATE/bug.yml").read_text()
    assert release.current_version(tree) == V("1.2.0-rc.3")


def test_plan_reads_the_commits_and_the_tags(tree):
    with pytest.raises(Refused, match="nothing merged since 1.2.0-rc.2"):
        release.plan(tree, "rc", "auto")
    _commit(tree, "A new page (#3)")
    assert release.plan(tree, "rc", "auto") == release.Plan("prepare", V("1.2.0-rc.3"))
    release.apply(tree, V("1.2.0-rc.3"))
    _commit(tree, "Release 1.2.0-rc.3 (#4)")
    # Merged, not tagged: the commit that set the version has nothing after it.
    assert release.plan(tree, "rc", "auto") == release.Plan("tag", V("1.2.0-rc.3"))
    _git(tree, "tag", "v1.2.0-rc.3")
    assert release.plan(tree, "stable", "auto") == release.Plan("prepare", V("1.2.0"))
    assert release.Plan("prepare", V("1.2.0-rc.4")).lines() == [
        "mode=prepare", "version=1.2.0-rc.4", "tag=v1.2.0-rc.4", "prerelease=true"]


def test_a_release_tagged_off_main_leaves_what_merged_meanwhile_pending(tree):
    """main moved while a release ran: release.yml tags the commit it checked, off main's line, and the squash
    of its PR lands on main after the change that moved it (sam-dumont/wow-mcp#751). That change is the next release's."""
    checked = _commit(tree, "A page (#3)")
    _git(tree, "checkout", "-q", "-b", "release/v1.2.0-rc.3")
    release.apply(tree, V("1.2.0-rc.3"))
    _commit(tree, "Release 1.2.0-rc.3")
    _git(tree, "tag", "v1.2.0-rc.3")
    _git(tree, "checkout", "-q", checked)
    _commit(tree, "A fix (#4)")
    release.apply(tree, V("1.2.0-rc.3"))
    _commit(tree, "Release 1.2.0-rc.3 (#5)")
    assert release.last_tag(tree) == "v1.2.0-rc.3"
    assert "v1.2.0-rc.3" in release.released_tags(tree)
    assert [s for _, s in release.commits(tree, release.last_tag(tree))] == ["A fix (#4)"]
    assert release.plan(tree, "rc", "auto") == release.Plan("prepare", V("1.2.0-rc.4"))
    assert release.ranges(release.released_tags(tree), V("1.2.0-rc.4")) == [("1.2.0-rc.4", "v1.2.0-rc.3")]


def test_the_server_announces_a_candidate_shipper(tree):
    """The server reads the shipper's VERSION line to announce updates
    (wow_forever_coach/account.py): a candidate's must read too, or every install
    sees "the server names no version"."""
    from wow_forever_coach import account

    release.apply(tree, V("1.2.0-rc.3"))
    m = account._SHIPPER_VERSION.search((tree / "shipper/wow_stats.py").read_bytes())
    assert m and m.group(1) == b"1.2.0-rc.3"


# ------------------------------------------- the pull requests' sections

TEMPLATE_BODY = """## What and why

Stuff.

## Release note

<!-- One to three lines a player or an operator would notice; or "none". -->

- Gear advice names the dungeon.
- The dashboard loads faster.

## Upgrading

Rename `OLD_VAR` to `NEW_VAR` in `.env`.

## Not checked

Nothing.
"""


@pytest.mark.parametrize("body,note,upgrading", [
    (TEMPLATE_BODY, "- Gear advice names the dungeon.\n- The dashboard loads faster.",
     "Rename `OLD_VAR` to `NEW_VAR` in `.env`."),
    ("## Release note\n\nnone\n\n## Upgrading\n\n<!-- Otherwise delete this section. -->\n", "", ""),
    ("## Release note\r\n\r\nNone.\r\n", "", ""),
    ("A body from before the template, or a bot's.", "", ""),
    ("", "", ""),
    ("### Release note:\nOne line.\n", "One line.", ""),
])
def test_sections_of_a_description(body, note, upgrading):
    assert release.section(body, "Release note") == note
    assert release.section(body, "Upgrading") == upgrading


def test_compose_in_merge_order_with_every_pr_accounted_for():
    changes = [
        ("1" * 40, PR(10, TEMPLATE_BODY)),
        ("2" * 40, PR(11, "## Release note\n\nnone\n")),
        ("3" * 40, PR(12, "Bump filelock.")),
        ("4" * 40, PR(13, "## Release note\n\nA fix for players,\n  in two lines.\n\n## Upgrading\n\nnone\n")),
        ("5" * 40, None),  # pushed without a pull request
        ("6" * 40, PR(14, "## Release note\n\nnone\n\n## Upgrading\n\n- Add the `/livez` route to the proxy.\n")),
    ]
    assert release.compose(changes) == (
        "- Gear advice names the dungeon.\n"
        "- The dashboard loads faster.\n"
        "- A fix for players, in two lines.\n\n"
        "### Upgrading\n\n"
        "Rename `OLD_VAR` to `NEW_VAR` in `.env`.\n\n"
        "- Add the `/livez` route to the proxy.\n\n"
        "<details><summary>Other changes (3)</summary>\n\n#11, #12, 5555555\n\n</details>")


def test_compose_of_nothing_is_empty():
    assert release.compose([]) == ""


def test_placeholders_keep_the_value_the_release_ships_with():
    vals = {"polestar_version": "0.4.4.2"}
    assert release.freeze("Polestar {{polestar_version}}, {{nope}}", vals) == "Polestar 0.4.4.2, {{nope}}"


# --------------------------------------------------- ranges and the notes


@pytest.mark.parametrize("tags,version,want", [
    ({"v1.1.0"}, "1.1.1", [("1.1.1", "v1.1.0")]),
    ({"v1.1.0", "v1.2.0-rc.1"}, "1.2.0-rc.2", [("1.2.0-rc.2", "v1.2.0-rc.1")]),
    ({"v1.1.0", "v1.2.0-rc.1", "v1.2.0-rc.2"}, "1.2.0",
     [("1.2.0", "v1.2.0-rc.2"), ("1.2.0-rc.2", "v1.2.0-rc.1"), ("1.2.0-rc.1", "v1.1.0")]),
    # A rerun after its own tag was made: the tag is not its own start.
    ({"v1.1.0", "v1.1.1"}, "1.1.1", [("1.1.1", "v1.1.0")]),
    (set(), "0.1.0", [("0.1.0", None)]),
])
def test_ranges(tags, version, want):
    assert release.ranges(tags, V(version)) == want


@pytest.fixture
def series(tree):
    """1.2.0-rc.2 tagged (from the fixture), then rc.3 with #20 and a final with #21."""
    shas = {}
    shas[20] = _commit(tree, "Candidate fix (#20)")
    release.apply(tree, V("1.2.0-rc.3"))
    _commit(tree, "Release 1.2.0-rc.3 (#22)")
    _git(tree, "tag", "v1.2.0-rc.3")
    shas[21] = _commit(tree, "Final fix (#21)")
    bodies = {20: "## Release note\n\nCandidate fix.\n", 21: "## Release note\n\nFinal fix.\n"}
    by_sha = {sha: PR(n, bodies[n]) for n, sha in shas.items()}
    asked = []

    def prs(wanted):
        asked.extend(wanted)
        return {s: by_sha.get(s) for s in wanted}
    return tree, prs, asked


def test_a_final_carries_its_candidates_newest_first(series):
    tree, prs, asked = series
    notes = release.notes(tree, V("1.2.0"), prs=prs, kb_note="Knowledge base refresh (#12 watch).")
    assert notes.index("- Final fix.") < notes.index("### Knowledge base") < notes.index("### From 1.2.0-rc.3")
    assert notes.index("### From 1.2.0-rc.3\n\n- Candidate fix.") < notes.index("### From 1.2.0-rc.2")
    assert len(asked) == len(set(asked))  # one lookup per commit; release commits skipped
    assert release.notes(tree, V("1.2.0-rc.4"), prs=prs) == "- Final fix.\n"


def test_a_final_with_nothing_new_says_so(series):
    tree, prs, _ = series
    _git(tree, "tag", "v1.2.0-rc.4")
    assert release.notes(tree, V("1.2.0"), prs=prs).startswith("No changes since the last release candidate.\n")


def test_notes_without_a_repo_refuse(tree):
    with pytest.raises(Refused, match="--repo"):
        release.notes(tree, V("1.2.0-rc.3"))


def test_notes_past_the_limit_stop_at_a_paragraph_and_link_the_rest(series):
    tree, prs, _ = series
    big = "\n\n".join(f"Entry {i}: " + "é" * 300 for i in range(1_000))  # multibyte: bytes count

    def many(wanted):
        return {s: PR(i, f"## Release note\n\n{big}\n") for i, s in enumerate(wanted)}
    notes = release.notes(tree, V("1.2.0"), prs=many, more_url="https://x/commits/abc", limit=50_000)
    assert release.size(notes) <= 50_000
    assert notes.endswith("All of them: [the merged pull requests](https://x/commits/abc).\n")
    assert notes.startswith("- Entry 0: ")


def test_the_release_pr_body_is_short():
    pr = release.pr_body(V("1.2.0"))
    assert "v1.2.0" in pr and release.size(pr) < 1_000


def test_the_release_workflow_reads_the_prs_and_owns_its_branch():
    yaml = pytest.importorskip("yaml")
    jobs = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["jobs"]
    prepare = next(s["run"] for s in jobs["prepare"]["steps"] if s.get("id") == "pr")
    assert "release pr-body" in prepare and "release notes" not in prepare
    # A leftover branch is replaced only when it is this workflow's own commit, as read.
    assert "git push -qf" not in prepare
    assert '--force-with-lease="refs/heads/$branch:$old"' in prepare
    assert '"Release_$VERSION"' in prepare and "github-actions[bot]" in prepare
    publish = " ".join(s.get("run", "") for s in jobs["publish"]["steps"])
    assert 'release.py notes "$VERSION"' in publish and '--repo "$GITHUB_REPOSITORY"' in publish
    assert '--kb-note "$KB_NOTE"' in publish and jobs["publish"]["permissions"]["pull-requests"] == "read"
    checkout = next(s for s in jobs["publish"]["steps"] if "actions/checkout" in s.get("uses", ""))
    assert checkout["with"]["fetch-depth"] == 0 and checkout["with"]["fetch-tags"] is True
    p = release.decide(current=V("0.7.0"), pending="", tags={"v0.7.0"}, channel="stable", bump="patch",
                       kb_note="Knowledge base refresh (#12 watch).")
    assert (p.mode, str(p.version)) == ("prepare", "0.7.1")
    with pytest.raises(release.Refused, match="nothing merged"):
        release.decide(current=V("0.7.0"), pending="", tags={"v0.7.0"}, channel="stable", bump="patch")


def test_the_pr_template_has_both_sections():
    body = (ROOT / ".github/pull_request_template.md").read_text()
    assert release.section(body, "Release note") == ""  # "none" until the author writes one
    assert "## Upgrading" in body and "CHANGELOG" not in body
