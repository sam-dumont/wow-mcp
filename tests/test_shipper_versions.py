"""The shipper keeps its own file versions, with the standard library alone
(owner, 2026-11-29, on learning that the archive needed git: "Whyyyyy ????
Git ???? Wtf").

Up to 0.13.5 the versions of the addon files lived in a git repository, so a
PC without git kept none, and only its own log said so. The store
(<archive_dir>/versions) is written by the shipper itself: one object per
content, named by its SHA-256, whole or as lines of an earlier content, and
one small file per version. A git archive made before is taken over once.
Made-up characters and files under tmp_path only."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import zlib

import pytest

from wow_forever_coach import admin

GIT = pytest.mark.skipif(not shutil.which("git"), reason="no git")
T0 = 1795766288
DAY = 86400.0
NOW = T0 + 30 * DAY
ACCT = "Account/DEMO/SavedVariables"
CHAR = "Account/DEMO/Realm/Zoëlle/SavedVariables"  # an accented folder: git quotes such a path unless asked not to


def polestar(level: int) -> str:
    return ('PolestarDB = {\n["alts"] = {\n["chars"] = {\n["Demo-Player"] = {\n["name"] = "Demo Player",\n'
            f'["seen"] = {1794900000 + level},\n["level"] = {level},\n["class"] = "PRIEST",\n}},\n}},\n}},\n}}\n')


@pytest.fixture
def pc(shipper, tmp_path, monkeypatch):
    """A PC with the game's folder and an empty archive folder; write(rel,
    text, at) saves a file as the game would."""
    wow, arch = tmp_path / "wow", tmp_path / "arch"
    for name, value in (("WOW", wow), ("ARCHIVE", arch), ("REPO", arch / "wtf"), ("SENT", arch / "sent"),
                        ("SPOOL", arch / "spool"), ("STATE", arch / "state.json"), ("LOG", tmp_path / "log")):
        monkeypatch.setattr(shipper, name, value)
    monkeypatch.setattr(shipper, "ARCHIVE_ERROR", "")

    def write(rel: str, data: str | bytes, at: float) -> None:
        f = wow / "WTF" / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data.encode() if isinstance(data, str) else data)
        os.utime(f, (at, at))

    write(f"{ACCT}/Polestar.lua", polestar(12), T0)
    write(f"{CHAR}/Polestar_Recorder.lua", 'PolestarRecorderCharDB = {\n["id"] = "aaaa",\n}\n', T0)
    write("Config.wtf", "SET x 1\n", T0)  # no reader reads it: never kept
    return write


def rebuilt(shipper) -> list[tuple]:
    """Every version as a reader gets it: (id, {file: (bytes, mtime in ns)},
    {character folder: its time}, dated)."""
    out = []
    for vid, tree, dated in shipper.archived_versions():
        files = {f.relative_to(tree).as_posix(): (f.read_bytes(), f.stat().st_mtime_ns, f in shipper.APPROX)
                 for f in sorted(tree.rglob("*")) if f.is_file() and f.name != "_captured"}
        marks = {f.parent.relative_to(tree).as_posix(): f.stat().st_mtime_ns for f in tree.rglob("_captured")}
        out.append((vid, files, marks, dated))
    return out


LINES = [f'["k{i}"] = {i},\n'.encode() for i in range(3000)]
CONTENTS = {
    "empty": b"",
    "no newline at the end": b"a = 1\nb = 2",
    "windows line ends": b"a = 1\r\nb = 2\r\n",
    "one long line of bytes": bytes(range(256)) * 4000,
    "a lone carriage return and a nul": b"a\rb\x00c\n\n\nd",
    "many lines": b"".join(LINES),
}


@pytest.mark.parametrize("name", CONTENTS)
def test_a_content_reads_back_byte_for_byte(shipper, pc, name):
    """Whole, and as a delta of each other content: what is read is what was
    written, whatever its line ends."""
    data = CONTENTS[name]
    assert shipper.obj_read(shipper.obj_write(data))[0] == data
    for other in CONTENTS.values():
        base = shipper.obj_write(other)
        changed = data.replace(b"1", b"7", 3) + b"tail"
        assert shipper.obj_read(shipper.obj_write(changed, base))[0] == changed


def test_a_file_that_changes_a_few_lines_at_each_save_is_kept_as_deltas_and_reads_back(shipper, pc):
    """Thirty saves of a 3,000-line file, 20 lines changed each time, spread
    all over: every save reads back, most are deltas a fraction of a whole
    copy, and none is more than DELTA_CHAIN deltas from a whole one."""
    lines, names, saves = list(LINES), [], []
    for n in range(30):
        for i in range(n, 3000, 150):
            lines[i] = f'["k{i}"] = "save {n}",\n'.encode()
        if n % 7 == 3:
            lines.insert(40 * n, b"-- a new line\n")
        saves.append(b"".join(lines))
        names.append(shipper.obj_write(saves[-1], names[-1] if names else None))
    got = [shipper.obj_read(sha) for sha in names]
    assert [data for data, _ in got] == saves
    depths = [depth for _, depth in got]
    assert max(depths) == shipper.DELTA_CHAIN and depths.count(0) == 3
    sizes = [shipper.obj_path(sha).stat().st_size for sha in names]
    assert max(s for s, d in zip(sizes, depths, strict=True) if d) * 5 < sizes[0]


def test_a_crash_mid_write_leaves_versions_that_read_whole(shipper, pc, monkeypatch):
    """The power goes while a version is written: after the temp file, before
    its rename, at each rename in turn. No half file under a real name: the
    version before still reads whole, and the next run keeps the new one."""
    assert shipper.archive()
    before = rebuilt(shipper)
    pc(f"{ACCT}/Polestar.lua", polestar(13), T0 + 3600)
    real, renames = os.replace, []

    def cut(src, dst, at):
        renames.append(dst)
        if len(renames) == at:
            raise OSError("power cut")
        return real(src, dst)

    for at in (1, 2):  # the changed file's content, then the version that names it
        renames.clear()
        monkeypatch.setattr(os, "replace", lambda src, dst, at=at: cut(src, dst, at))
        with pytest.raises(OSError, match="power cut"):
            shipper.archive()
        monkeypatch.setattr(os, "replace", real)
        assert rebuilt(shipper) == before
    assert shipper.archive()
    after = rebuilt(shipper)
    assert len(after) == 2 and after[0] == before[0]
    assert after[1][1][f"{ACCT}/Polestar.lua"] == (polestar(13).encode(), (T0 + 3600) * 10**9, False)


def test_a_pc_without_git_keeps_versions_and_says_so(shipper, pc, tmp_path, monkeypatch):
    """No git on the PC, and no setting changed: the first run keeps a
    version, a changed file a second one, each with the bytes and the times
    the game wrote; a file rewritten with the same content makes none. No
    other file of WTF is copied. The run's summary and the setup report say
    how many versions there are."""
    real = subprocess.run
    monkeypatch.setattr(shutil, "which", lambda name, *a, **kw: None if name == "git" else "/usr/bin/" + name)
    monkeypatch.setattr(subprocess, "run", lambda cmd, *a, **kw: (_ for _ in ()).throw(AssertionError(cmd))
                        if cmd[0] == "git" else real(cmd, *a, **kw))
    (tmp_path / "config.toml").write_text(f"wow_dir = '{tmp_path / 'wow'}'\narchive_dir = '{tmp_path / 'arch'}'\n"
                                          f"log_file = '{tmp_path / 'log'}'\n")
    monkeypatch.setenv("WOW_FOREVER_COACH_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setattr(shipper, "QUIET_S", 0)
    monkeypatch.setattr(shipper.sys, "argv", ["wow_stats.py", "--no-ship"])
    assert shipper.main() == 0
    pc(f"{ACCT}/Polestar.lua", polestar(13), T0 + 3600)
    assert shipper.main() == 0
    pc(f"{ACCT}/Polestar.lua", polestar(13), T0 + 7200)  # the same content, a later save
    assert shipper.main() == 0
    got = rebuilt(shipper)
    assert [(set(files), dated) for _, files, _, dated in got] == [
        ({f"{ACCT}/Polestar.lua", f"{CHAR}/Polestar_Recorder.lua"}, True)] * 2
    assert [files[f"{ACCT}/Polestar.lua"] for _, files, _, _ in got] == [
        (polestar(12).encode(), T0 * 10**9, False), (polestar(13).encode(), (T0 + 3600) * 10**9, False)]
    assert [marks for _, _, marks, _ in got] == [{"Account/DEMO/Realm/Zoëlle": T0 * 10**9}] * 2
    arch = tmp_path / "arch"
    assert not (arch / "wtf").exists() and b"SET x 1" not in b"".join(
        zlib.decompress(f.read_bytes()) for f in (arch / "versions" / "objects").rglob("*") if f.is_file())
    log = (tmp_path / "log").read_text()
    assert "file versions kept: 1" in log and "file versions kept: 2" in log and "git" not in log
    sent = [json.loads(ln) for f in sorted((arch / "spool").glob("*.ndjson")) for ln in f.read_text().splitlines()]
    assert [e["versions"] for e in sent if e["feed"] == "wow-setup"][-1] == 2


def test_with_the_archive_off_no_version_is_kept_and_the_owner_is_told(shipper, pc, monkeypatch):
    """`wtf_archive = false`, or a store that can't be written: the setup
    report says no version is kept and why, and the owner's overview flags
    that person. A count, or a shipper too old to say, flags nothing."""
    monkeypatch.setattr(shipper, "CONFIG", {"wtf_archive": False})
    assert shipper.versions_report() == {"versions_off": "wtf_archive = false"}
    assert "file versions NOT kept: wtf_archive = false" in shipper.versions_note()
    monkeypatch.setattr(shipper, "CONFIG", {})
    assert shipper.versions_report() == {"versions": 0}
    monkeypatch.setattr(shipper, "ARCHIVE_ERROR", "OSError: disk full")
    assert shipper.setup_report(shipper.WOW)["versions_off"] == "OSError: disk full"
    assert admin.versions_not_kept({"versions_off": "wtf_archive = false"}) == (
        "file versions not kept: wtf_archive = false")
    assert admin.versions_not_kept({"versions": "12"}) == admin.versions_not_kept({"shipper": "0.13.5"}) == ""
    assert admin.versions_not_kept(None) == ""
    assert "versions_off" in admin.SETUP_Q and "versions" in admin.SETUP_Q
    # The count alone is no news: one more version sends no report by itself; keeping none does.
    monkeypatch.setattr(shipper, "ARCHIVE_ERROR", "")
    sent, state, out = [], {}, shipper.Out(dry=True)
    out.emit = sent.append
    shipper.setup_event(state, out, force=False)
    assert shipper.archive()
    shipper.setup_event(state, out, force=False)
    assert [e["versions"] for e in sent] == [0]
    monkeypatch.setattr(shipper, "ARCHIVE_ERROR", "OSError: disk full")
    shipper.setup_event(state, out, force=False)
    assert [e.get("versions_off") for e in sent] == [None, "OSError: disk full"]


def test_the_price_file_keeps_one_content_a_day(shipper, pc):
    """Auctionator's file holds its own prices per day, and it is rewritten
    whole at each save: the first save of a day is kept, later ones that day
    are not, and the next day's is. Its .bak, the save before, is never
    kept. Another file saved alongside still makes its version, which shows
    the price file as it was last kept."""
    day = [T0, T0 + 3600, T0 + 7200, T0 + DAY + 3600]
    pc(f"{ACCT}/Auctionator.lua", "AUCTIONATOR_PRICE_DATABASE = 1\n", day[0])
    assert shipper.archive()
    pc(f"{ACCT}/Auctionator.lua.bak", "AUCTIONATOR_PRICE_DATABASE = 1\n", day[0])
    pc(f"{ACCT}/Auctionator.lua", "AUCTIONATOR_PRICE_DATABASE = 2\n", day[1])
    assert not shipper.archive()
    pc(f"{ACCT}/Auctionator.lua", "AUCTIONATOR_PRICE_DATABASE = 3\n", day[2])
    pc(f"{ACCT}/Polestar.lua", polestar(13), day[2])
    assert shipper.archive()
    pc(f"{ACCT}/Auctionator.lua", "AUCTIONATOR_PRICE_DATABASE = 4\n", day[3])
    assert shipper.archive()
    assert not any(f"{ACCT}/Auctionator.lua.bak" in files for _, files, _, _ in rebuilt(shipper))
    assert [files[f"{ACCT}/Auctionator.lua"][:2] for _, files, _, _ in rebuilt(shipper)] == [
        (b"AUCTIONATOR_PRICE_DATABASE = 1\n", int(day[0]) * 10**9)] * 2 + [
        (b"AUCTIONATOR_PRICE_DATABASE = 4\n", int(day[3]) * 10**9)]


def test_a_damaged_content_is_left_out_never_read_as_something_else(shipper, pc):
    """A flipped byte in an object: reading it raises, the rebuilt version
    lacks that file and has the others, and the log says which. A version
    file that doesn't read is left out too, and the next save is kept all
    the same."""
    assert shipper.archive()
    man = shipper.version_read(shipper.version_files()[0])
    sha = man["files"][f"{ACCT}/Polestar.lua"][0]
    shipper.obj_path(sha).write_bytes(zlib.compress(b"F\n" + polestar(60).encode()))
    with pytest.raises(ValueError, match="doesn't read back"):
        shipper.obj_read(sha)
    assert [set(files) for _, files, _, _ in rebuilt(shipper)] == [{f"{CHAR}/Polestar_Recorder.lua"}]
    assert "Polestar.lua of version" in shipper.LOG.read_text() and "left out" in shipper.LOG.read_text()
    shipper.version_files()[0].write_bytes(b"not a version")
    assert rebuilt(shipper) == []
    pc(f"{ACCT}/Polestar.lua", polestar(13), T0 + 3600)
    assert shipper.archive()
    assert [set(files) for _, files, _, _ in rebuilt(shipper)] == [
        {f"{ACCT}/Polestar.lua", f"{CHAR}/Polestar_Recorder.lua"}]


# ---- an archive a shipper up to 0.13.5 made with git

def old_archive(shipper, monkeypatch, at: float, manifest: bool = True) -> str:
    """The archive step as 0.13.5 did it: the whole WTF mirrored into a git
    repository and committed, with the addon list and the capture manifest.
    The commit it made."""
    src, repo = shipper.WOW / "WTF", shipper.REPO

    def git(*a):
        return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout

    if not (repo / ".git").is_dir():
        repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, capture_output=True)
        for k, v in (("user.name", "wow-forever-coach"), ("user.email", "wow-forever-coach@localhost"), ("commit.gpgsign", "false")):
            git("config", k, v)
    # The mirror's own files only: the walk used to go through .git/objects
    # too, and a folder there that went between listing and scan failed the
    # setup once under -n 9 (sam-dumont/wow-mcp#482).
    for top in (p for p in repo.iterdir() if p.name != ".git"):
        for f in top.rglob("*") if top.is_dir() else [top]:
            if f.is_file():
                f.unlink()
    times = {}
    for p in src.rglob("*"):
        if p.is_file():
            rel = p.relative_to(src)
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, repo / rel)
            if shipper.ARCHIVED_SOURCES.match(rel.as_posix()):
                times[rel.as_posix()] = p.stat().st_mtime_ns
    folders = {d.relative_to(src).as_posix(): max(f.stat().st_mtime_ns for f in d.rglob("*") if f.is_file())
               for acct in shipper.accounts(src) for d in shipper.char_folders(acct)}
    (repo / shipper.ADDONS_FILE).write_text(shipper.addon_list(), encoding="utf-8")
    if manifest:
        (repo / shipper.CAPTURE_FILE).write_text(json.dumps({"version": 1, "mtime_ns": times, "folders": folders}))
    monkeypatch.setenv("GIT_COMMITTER_DATE", f"{int(at)} +0000")
    git("add", "-A")
    git("commit", "-q", "-m", "WTF")
    return git("rev-parse", "HEAD").strip()


@pytest.fixture
def git_pc(shipper, pc, monkeypatch):
    """A PC with a git archive of three commits: one from before the capture
    manifest, a level gained, and a save that changed a file no reader
    reads. [(commit, its time, {file: (bytes, time or None)})], oldest first."""
    commits = []
    for i, (level, config, manifest) in enumerate([(12, "1", False), (13, "1", True), (13, "2", True)]):
        at = T0 + 3600 * i
        pc(f"{ACCT}/Polestar.lua", polestar(level), at)
        pc("Config.wtf", f"SET x {config}\n", at)
        files = {f"{ACCT}/Polestar.lua": (polestar(level).encode(), int(at) * 10**9 if manifest else None),
                 f"{CHAR}/Polestar_Recorder.lua": (b'PolestarRecorderCharDB = {\n["id"] = "aaaa",\n}\n',
                                                   T0 * 10**9 if manifest else None)}
        commits.append((old_archive(shipper, monkeypatch, at + 600, manifest), int(at + 600), files))
    return commits


class Git:
    """The git calls made while it is there, each with the time it was
    given, and made to fail or hang when asked."""

    def __init__(self, monkeypatch):
        self.real, self.calls, self.log_fails, self.hangs_from = subprocess.run, [], False, None
        monkeypatch.setattr(subprocess, "run", self.run)

    def run(self, cmd, **kw):
        if cmd[0] != "git":
            return self.real(cmd, **kw)
        self.calls.append((cmd[3], kw.get("timeout")))
        if cmd[3] == "log" and self.log_fails:
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: bad object HEAD")
        if self.hangs_from is not None and sum(verb == "ls-tree" for verb, _ in self.calls) >= self.hangs_from:
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        return self.real(cmd, **kw)


@GIT
@pytest.mark.parametrize("budget, runs", [(60.0, 1), (-1.0, 3)])
def test_a_git_archive_is_taken_over_with_the_same_versions_and_times(shipper, git_pc, monkeypatch, budget, runs):
    """Each commit becomes a version under the commit's id, in the commits'
    order, with the bytes git held and the times its manifest gave; a commit
    from before the manifest dates its files at the commit's time and says
    so. With no time left it takes one commit a run and ends alike. Every
    git call has a time limit, and once it is done git is never called
    again. A version kept afterwards comes after them."""
    git = Git(monkeypatch)
    took = 0
    while shipper.git_import_pending():
        assert shipper.git_import(budget, NOW) == (took + 1 == runs)
        took += 1
    assert took == runs and shipper.git_mark() == {"done": NOW, "read": 3}
    assert {verb for verb, _ in git.calls} == {"rev-parse", "log", "ls-tree", "show"}
    assert all(limit is not None and 0 < limit <= shipper.ARCHIVE_GIT_S for _, limit in git.calls)
    got = rebuilt(shipper)
    assert [vid for vid, _, _, _ in got] == [c for c, _, _ in git_pc]
    for (_vid, files, marks, dated), (_c, at, want) in zip(got, git_pc, strict=True):
        assert files == {rel: (data, ns if ns is not None else at * 10**9, ns is None)
                         for rel, (data, ns) in want.items()}
        assert dated == (marks != {}) == all(ns is not None for _, ns in want.values())
    git.calls.clear()
    assert shipper.git_import(budget, NOW + 60) and not shipper.git_import_pending()
    assert not shipper.archive()  # the files are as the last commit had them: no version for that
    git_pc_write = shipper.WOW / "WTF" / ACCT / "Polestar.lua"
    git_pc_write.write_text(polestar(14))
    assert shipper.archive() and git.calls == []
    assert [vid for vid, _, _, _ in rebuilt(shipper)][:3] == [c for c, _, _ in git_pc] and len(rebuilt(shipper)) == 4
    assert "can be deleted except _polestar-client" in shipper.LOG.read_text()


@GIT
def test_a_git_that_fails_or_hangs_is_not_done_and_waits_a_day(shipper, git_pc, monkeypatch):
    """`git log` fails: nothing is marked done, the count and the error are
    in the mark and the summary, and for a day no run touches git. A day
    later git hangs on the second commit: the call is cut, the first commit
    stays taken over. The day after, the cause is gone: it goes on from
    there and ends. Until then the history walk waits, since it has to start
    at the oldest version."""
    git = Git(monkeypatch)
    git.log_fails = True
    assert not shipper.git_import(60.0, NOW)
    failed = shipper.git_mark()["failed"]
    assert failed == {"n": 1, "error": failed["error"], "at": NOW, "retry": NOW + DAY} and "bad object" in failed["error"]
    note = shipper.archive_note({})
    assert "old git archive: failed 1 times in a row" in note and "bad object" in note
    git.calls.clear()
    assert not shipper.git_import(60.0, NOW + DAY - 60) and git.calls == [] and shipper.version_files() == []

    git.log_fails, git.hangs_from = False, 2
    assert not shipper.git_import(60.0, NOW + DAY)
    mark = shipper.git_mark()
    assert (mark["after"], mark["read"], mark["failed"]["n"]) == (git_pc[0][0], 1, 2)
    assert "no answer in" in mark["failed"]["error"] and len(shipper.version_files()) == 1
    state: dict = {}
    shipper.archive_history(state, shipper.Out(dry=True), 60.0, NOW + DAY)
    assert state == {} and shipper.archive_due(state, NOW + DAY)  # owed still: it waits for the takeover

    git.hangs_from = None
    assert shipper.git_import(60.0, NOW + 2 * DAY)
    assert shipper.git_mark() == {"done": NOW + 2 * DAY, "read": 3} and shipper.archive_note({}) == ""
    assert [vid for vid, _, _, _ in rebuilt(shipper)] == [c for c, _, _ in git_pc]
    shipper.archive_history(state, shipper.Out(dry=True), 60.0, NOW + 2 * DAY)
    assert shipper.archive_due(state, NOW + 2 * DAY) == {}


@GIT
def test_without_git_an_old_archive_waits_and_new_versions_are_kept_all_the_same(shipper, git_pc, monkeypatch):
    """A PC that lost git after its archive was made: the takeover says what
    it needs and tries again a day later, and versions are kept from now on."""
    monkeypatch.setattr(shutil, "which", lambda name, *a, **kw: None)
    assert not shipper.git_import(60.0, NOW)
    assert "git not found" in shipper.git_mark()["failed"]["error"] and shipper.git_import_pending()
    assert shipper.archive() and len(shipper.version_files()) == 1
