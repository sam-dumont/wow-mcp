"""1.0.0 renamed wow-stats to wow-forever-coach: the shipper moves a 0.16
install's folders, log and environment to the new names (shipper/parts/
migrate.py), and a real 0.16.28 shipper updates itself into this tree and
migrates. Synthetic: a throwaway HOME, never the real install."""

from __future__ import annotations

import gzip
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.test_server import FakeVL, fake_vl  # noqa: F401 - the fixture
from tests.test_shipper_stats_only import CHAR
from tests.test_shipper_update import PW, REAL, ROOT, TEST_KEY, fake, installed, with_version  # noqa: F401
from tests.test_shipper_upgrade import Friend, lab, release, stored  # noqa: F401 - lab: the fixture

OLD = ROOT / "tests" / "fixtures" / "shipper-0.16.28"  # the 0.16.28 release's shipper files, as installed


@pytest.fixture
def home(shipper, tmp_path, monkeypatch):
    """A Linux or Mac HOME with nothing installed."""
    h = (tmp_path / "home").resolve()
    h.mkdir()
    monkeypatch.setattr(shipper, "HOME", h)
    monkeypatch.setattr(shipper, "WINDOWS", False)
    monkeypatch.setattr(shipper.sys, "platform", "darwin")
    for k in [k for k in os.environ if k.startswith(("WOW_STATS_", "WOW_FOREVER_COACH_"))]:
        monkeypatch.delenv(k)
    return h


def old_install(h: Path) -> dict[str, Path]:
    """What a 0.16 Mac install leaves: config, program folder, logs."""
    p = {"conf": h / ".config" / "wow-stats", "prog": h / ".local" / "share" / "wow-stats",
         "log": h / "Library" / "Logs" / "wow-stats.log"}
    p["conf"].mkdir(parents=True)
    (p["conf"] / "config.toml").write_text("[ship]\nurl = 'https://x.example/ingest'\n")
    p["prog"].mkdir(parents=True)
    (p["prog"] / "wow_stats.py").write_text("# 0.16\n")
    (p["prog"] / "LICENSE").write_text("GPL\n")
    p["log"].parent.mkdir(parents=True)
    p["log"].write_text("old log\n")
    return p


def test_a_fresh_install_has_nothing_to_move(shipper, home):
    assert shipper.migrate_legacy() == []
    assert not (home / ".config").exists() and not (home / ".local").exists()
    assert shipper.config_path() == home / ".config" / "wow-forever-coach" / "config.toml"


def test_an_old_install_moves_whole(shipper, home):
    old = old_install(home)
    lines = shipper.migrate_legacy()
    new = home / ".config" / "wow-forever-coach"
    assert (new / "config.toml").read_text().startswith("[ship]")
    assert (home / ".local" / "share" / "wow-forever-coach" / "LICENSE").read_text() == "GPL\n"
    assert (home / "Library" / "Logs" / "wow-forever-coach.log").read_text() == "old log\n"
    assert not old["prog"].exists() and not old["log"].exists()
    assert old["conf"].is_symlink() and old["conf"].resolve() == new.resolve()  # for a 0.16 agent still running
    assert len(lines) == 4 and all(ln.startswith(("moved ", "linked ")) for ln in lines)
    assert shipper.migrate_legacy() == []  # done once
    assert shipper.config_path() == new / "config.toml"


def test_a_half_run_install_leaves_0_16_reading_its_config(shipper, home):
    """The installer moves the config first and stops the old agent only once
    the new one runs; an install that stops in between (set -e) left the 0.16
    agent without its config (2026-12-18). Its old path reads the moved file,
    and a later run, through the link, moves nothing twice."""
    old = old_install(home)
    assert shipper.migrate_legacy(skip=(shipper.legacy_install_dir(),))  # what --migrate does
    assert (old["conf"] / "config.toml").read_text().startswith("[ship]")
    (old["conf"] / "state.txt").write_text("written by 0.16\n")  # lands in the new folder
    assert (home / ".config" / "wow-forever-coach" / "state.txt").exists()
    assert shipper.migrate_legacy(skip=(shipper.legacy_install_dir(),)) == []
    mac = (ROOT / "shipper" / "install-mac.sh").read_text()
    assert mac.index('launchctl bootout "gui/$(id -u)/$OLD_LABEL"') < mac.index('rm -f "$HOME/.config/wow-stats"')
    win = (ROOT / "shipper" / "install-windows.ps1").read_text()
    assert win.index("Unregister-ScheduledTask -TaskName $OldTask") < win.index("[System.IO.Directory]::Delete(")


def test_linux_moves_the_config_without_a_link(shipper, home, monkeypatch):
    """No installer and no 0.16 agent on Linux: the run that moves the config
    is the new code itself, and nothing would remove a link later."""
    monkeypatch.setattr(shipper.sys, "platform", "linux")
    old = old_install(home)
    shipper.migrate_legacy()
    assert (home / ".config" / "wow-forever-coach" / "config.toml").is_file()
    assert not os.path.lexists(old["conf"])


def test_the_test_sandbox_never_moves_a_home_outside_temp(shipper, home, monkeypatch):
    """NO_REAL_WOW=1 with a HOME outside every temp folder (what a module
    fixture saw before conftest's HOME): nothing is even looked at."""
    monkeypatch.setattr(shipper, "HOME", Path("/wow-forever-coach-not-a-temp-home"))
    touched = []
    monkeypatch.setattr(shipper.os.path, "lexists", lambda p: touched.append(p) or True)
    monkeypatch.setattr(shipper.os, "rename", lambda a, b: touched.append((a, b)))
    assert shipper.SANDBOX and shipper.migrate_legacy() == [] and touched == []


@pytest.fixture(scope="module")
def module_run(shipper):
    """A module fixture runs before any per-test patch: what main() sees there."""
    seen = {"home": Path.home(), "shipper_home": shipper.HOME, "log": shipper.LOG}
    # Nothing written, nothing run, unless HOME is the sandbox's.
    assert shipper.in_temp(seen["home"]) and shipper.in_temp(seen["shipper_home"]), seen
    seen["conf"] = Path.home() / ".config" / "wow-stats"
    seen["conf"].mkdir(parents=True, exist_ok=True)
    (seen["conf"] / "config.toml").write_text("# 0.16\n")
    argv = sys.argv
    sys.argv = ["wow_stats.py", "--migrate"]
    try:
        seen["rc"] = shipper.main()
    finally:
        sys.argv = argv
    yield seen
    for d in (seen["conf"], seen["conf"].with_name("wow-forever-coach")):  # the session's HOME, for later tests
        if d.is_symlink():
            d.unlink()
        elif d.is_dir():
            shutil.rmtree(d)


def test_a_module_fixture_running_main_stays_in_a_temp_home(shipper, module_run):
    """2026-12-18: a module fixture's shipper.main() renamed the machine's own
    ~/.config/wow-stats. HOME is a temp folder from conftest's import on."""
    real = Path(os.environ["WOW_TESTS_REAL_HOME"])
    assert module_run["rc"] == 0
    for k in ("home", "shipper_home", "log"):
        assert shipper.in_temp(module_run[k]) and not module_run[k].is_relative_to(real), (k, module_run[k])
    assert (module_run["home"] / ".config" / "wow-forever-coach" / "config.toml").read_text() == "# 0.16\n"


def test_both_present_keeps_the_new_and_takes_what_it_lacks(shipper, home):
    old = old_install(home)
    (old["conf"] / "notes.txt").write_text("mine\n")
    new = home / ".config" / "wow-forever-coach"
    new.mkdir(parents=True)
    (new / "config.toml").write_text("# written by the new installer\n")
    lines = shipper.migrate_legacy()
    assert (new / "config.toml").read_text() == "# written by the new installer\n"
    assert (new / "notes.txt").read_text() == "mine\n"
    assert (old["conf"] / "config.toml").exists() and not (old["conf"] / "notes.txt").exists()
    assert f"kept {old['conf'] / 'config.toml'}: {new / 'config.toml'} exists" in lines
    assert shipper.migrate_legacy() == [f"kept {old['conf'] / 'config.toml'}: {new / 'config.toml'} exists"]


def test_a_rename_that_fails_copies_and_keeps_the_old(shipper, home, monkeypatch):
    """A folder in use (Windows) can't be renamed: copied, the old one kept
    and marked, and the next runs leave it alone."""
    old = old_install(home)
    rename = os.rename

    def busy(a, b):
        if Path(a) == old["prog"]:
            raise PermissionError(32, "in use")
        return rename(a, b)

    monkeypatch.setattr(shipper.os, "rename", busy)
    lines = shipper.migrate_legacy()
    new = home / ".local" / "share" / "wow-forever-coach"
    assert (new / "wow_stats.py").read_text() == "# 0.16\n" and (old["prog"] / "wow_stats.py").exists()
    assert (old["prog"] / shipper.MOVED_MARK).exists() and not (new / shipper.MOVED_MARK).exists()
    assert any(ln.startswith(f"copied {old['prog']}") for ln in lines)
    assert not (new.parent / ".wow-forever-coach.migrating").exists()
    assert shipper.migrate_legacy() == []


def test_a_copy_that_fails_too_leaves_everything_readable(shipper, home, monkeypatch):
    """Neither rename nor copy: nothing half-made under the new name, and the
    config is read where 0.16 left it."""
    old = old_install(home)
    monkeypatch.setattr(shipper.os, "rename", lambda a, b: (_ for _ in ()).throw(OSError(18, "cross-device")))
    monkeypatch.setattr(shipper.shutil, "copytree", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "disk full")))
    lines = shipper.migrate_legacy()
    assert any("stays where it is" in ln for ln in lines)
    assert not (home / ".config" / "wow-forever-coach").exists()
    assert not (home / ".config" / ".wow-forever-coach.migrating").exists()
    assert shipper.config_path() == old["conf"] / "config.toml"


def test_a_log_the_new_one_already_has_goes_in_front_once(shipper, home):
    """The new log exists (written before the move): the old lines go in
    front of it and the old file goes; the next run has nothing to do."""
    old = old_install(home)
    new = home / "Library" / "Logs" / "wow-forever-coach.log"
    new.write_text("new log\n")
    lines = shipper.migrate_legacy(skip=(old["prog"],))
    assert new.read_text() == "old log\nnew log\n" and not old["log"].exists()
    assert f"moved {old['log']} into {new}" in lines
    assert shipper.migrate_legacy(skip=(old["prog"],)) == []


def test_a_log_held_open_is_emptied_then_removed(shipper, home, monkeypatch):
    """Windows CI, 2026-12-18: 0.16 points its installer's output at its log,
    so the log can't be renamed or removed while the installer runs. Its lines
    move all the same, the file is emptied, and a later run removes it: no
    line twice, no "kept" every run, and the old folder can go."""
    old = old_install(home)
    rename, unlink = os.rename, Path.unlink
    held = {old["log"]}
    monkeypatch.setattr(shipper.os, "rename",
                        lambda a, b: (_ for _ in ()).throw(PermissionError(32, "in use")) if Path(a) in held
                        else rename(a, b))
    monkeypatch.setattr(Path, "unlink", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError(32, "in use"))
                        if self in held else unlink(self, *a, **k))
    new = home / "Library" / "Logs" / "wow-forever-coach.log"
    shipper.migrate_legacy(skip=(old["prog"],))
    assert new.read_text() == "old log\n" and old["log"].read_bytes() == b""
    with new.open("a") as fh:
        fh.write("1.0 run\n")
    assert shipper.migrate_legacy(skip=(old["prog"],)) == []  # still held: nothing taken twice
    held.clear()
    assert shipper.migrate_legacy(skip=(old["prog"],)) == [f"removed the empty {old['log']}"]
    assert new.read_text() == "old log\n1.0 run\n" and not old["log"].exists()


def test_a_run_from_the_new_folder_removes_the_old_one(shipper, home):
    old = old_install(home)
    (old["prog"] / "wow_stats.py.prev").write_text("# 0.16.27\n")
    new = home / ".local" / "share" / "wow-forever-coach"
    new.mkdir(parents=True)
    assert shipper.drop_legacy_install(new) == [f"removed {old['prog']}"]
    assert not old["prog"].exists() and (new / "wow_stats.py.prev").read_text() == "# 0.16.27\n"
    assert shipper.drop_legacy_install(new) == []


def test_windows_folders_and_the_log_inside(shipper, home, monkeypatch, tmp_path):
    monkeypatch.setattr(shipper, "WINDOWS", True)
    roaming, local = tmp_path / "Roaming", tmp_path / "Local"
    monkeypatch.setenv("APPDATA", str(roaming))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    (roaming / "wow-stats").mkdir(parents=True)
    (roaming / "wow-stats" / "config.toml").write_text("x = 1\n")
    (local / "wow-stats").mkdir(parents=True)
    (local / "wow-stats" / "wow-stats.log").write_text("log\n")
    shipper.migrate_legacy()
    assert (roaming / "wow-forever-coach" / "config.toml").read_text() == "x = 1\n"
    assert (local / "wow-forever-coach" / "wow-forever-coach.log").read_text() == "log\n"
    assert (roaming / "wow-stats").is_symlink() and not (local / "wow-stats").exists()  # the link for 0.16
    assert shipper.legacy_install_dir() == local / "wow-stats"


def test_old_environment_names_are_read_for_one_version(shipper, home, monkeypatch, capsys):
    monkeypatch.setattr(shipper, "_OLD_ENV_SEEN", set())
    assert shipper.env_value("WOW_FOREVER_COACH_QUIET") is None
    monkeypatch.setenv("WOW_STATS_QUIET", "1")
    assert shipper.env_value("WOW_FOREVER_COACH_QUIET") == "1"
    assert "WOW_STATS_QUIET is deprecated: set WOW_FOREVER_COACH_QUIET" in capsys.readouterr().err
    assert shipper.old_env_used() == ["WOW_STATS_QUIET"]
    monkeypatch.setenv("WOW_FOREVER_COACH_QUIET", "0")
    assert shipper.env_value("WOW_FOREVER_COACH_QUIET") == "0"  # the new name wins


def test_an_old_config_path_reads_the_moved_copy(shipper, home, monkeypatch):
    """A 0.16 shipper passes its own config path to the new installer."""
    old_install(home)
    monkeypatch.setenv("WOW_STATS_CONFIG", str(home / ".config" / "wow-stats" / "config.toml"))
    assert shipper.config_path() == home / ".config" / "wow-stats" / "config.toml"
    shipper.migrate_legacy()
    assert shipper.config_path() == home / ".config" / "wow-forever-coach" / "config.toml"


def test_the_installers_replace_the_old_agent_only_once_the_new_one_runs():
    """Config and logs move first, the new agent starts, then the old agent
    and its folder go: a stop halfway leaves an agent that works, and two
    runs never overlap (the archive's lock)."""
    mac = (ROOT / "shipper" / "install-mac.sh").read_text()
    assert mac.index("--migrate") < mac.index('launchctl bootstrap "$domain" "$PLIST"') \
        < mac.index('launchctl bootout "gui/$(id -u)/$OLD_LABEL"') < mac.index('rm -rf "$OLD_DIR"')
    win = (ROOT / "shipper" / "install-windows.ps1").read_text()
    assert win.index("--migrate") < win.index("Register-ScheduledTask -TaskName $TaskName") \
        < win.index("Unregister-ScheduledTask -TaskName $OldTask") < win.index("Remove-Item -Recurse -Force $OldDest")


def test_a_run_from_0_16s_folder_reruns_the_new_installer_at_the_same_version(shipper, installed, fake, monkeypatch):  # noqa: F811
    """1.0.0 still in 0.16's folder (its installer didn't finish): each update
    check takes the server's signed installer, the same version too, and runs
    it until the install moved. The script itself stays as it is."""
    monkeypatch.setattr(shipper, "WINDOWS", False)
    monkeypatch.setattr(shipper.sys, "platform", "darwin")
    d = installed.path.parent
    monkeypatch.setattr(shipper, "legacy_install_dir", lambda: d)
    monkeypatch.setattr(shipper, "install_dir", lambda: d.parent / "wow-forever-coach")
    before = installed.path.read_bytes()
    script, plist = b"#!/bin/bash\n# 1.0.0\n", b"<plist/>\n"
    fake.offer("0.5.1", with_version(REAL, "0.5.1"), extra={"install-mac.sh": script, "wow-stats.plist": plist})
    installed.ship(fake.base + "/ingest")
    assert shipper.check_update({}, now=1) == "updated"
    assert installed.installers == [d / ".update"] and installed.path.read_bytes() == before
    assert (d / ".update" / "install-mac.sh").read_bytes() == script
    assert "its installer runs again to move it" in installed.lines()[-1]
    # From the new folder the same version is current, as ever.
    monkeypatch.setattr(shipper, "legacy_install_dir", lambda: d.parent / "wow-stats-gone")
    monkeypatch.setattr(shipper, "install_dir", lambda: d)
    assert shipper.check_update({}, now=1) == "current"


# ---------------------------------------------------------- a real 0.16.28 shipper


class Old016(Friend):
    """A friend's 0.16.28 install (the release's own files), pinned to the
    test key so this tree's release, signed with it, is an update it takes."""

    def __init__(self, root: Path, base: str):
        self.home = root.resolve() / "home"
        self.inst = self.home / ".local" / "share" / "wow-stats"
        self.inst.mkdir(parents=True)
        src = gzip.decompress((OLD / "wow_stats.py.gz").read_bytes())
        self.old = re.sub(rb'(?m)^UPDATE_KEY = "[0-9a-f]{64}"$', f'UPDATE_KEY = "{TEST_KEY}"'.encode(), src)
        assert re.search(rb'(?m)^VERSION = "0\.16\.28"$', self.old)
        for n in ("install-mac.sh", "wow-stats.plist", "install-windows.ps1", "config.example.toml"):
            (self.inst / n).write_bytes((OLD / n).read_bytes())
        self.script.write_bytes(self.old)
        self.script.chmod(0o755)
        wow = root / "wow"
        sv = wow / "WTF" / "Account" / "DEMO" / "SavedVariables"
        sv.mkdir(parents=True)
        (sv / "Polestar.lua").write_text(CHAR)
        past = time.time() - 3600
        for p in (sv / "Polestar.lua", sv, sv.parent, wow / "WTF"):
            os.utime(p, (past, past))
        # The default log place, so the move is seen; the archive outside HOME's renamed folders.
        self.arch = self.home / "WoWArchive"
        self.log = self.home / ("Library/Logs" if sys.platform == "darwin" else ".local/state/wow-stats") / "wow-stats.log"
        self.conf = self.home / ".config" / "wow-stats" / "config.toml"
        self.conf.parent.mkdir(parents=True)
        self.conf.write_text(f"wow_dir = '{wow}'\narchive_dir = '{self.arch}'\nwtf_archive = false\n"
                             f"[ship]\nurl = '{base}/ingest'\nuser = 'wow'\npassword = '{PW}'\n")
        # As launchd runs it: no config variable. The installer it reruns
        # leaves launchd alone; the Recorder's download goes nowhere.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("WOW_STATS_", "WOW_FOREVER_COACH_"))}
        self.env.update({"HOME": str(self.home), "WOW_STATS_NO_LOAD": "1",
                         "WOW_STATS_RECORDER_URL": "http://127.0.0.1:9/none.zip",
                         "WOW_STATS_RECORDER_SHA256": "0" * 64})

    def logged(self) -> str:
        new = self.home / ("Library/Logs" if sys.platform == "darwin" else ".local/state/wow-forever-coach")
        return "".join(p.read_text() for p in (self.log, new / "wow-forever-coach.log") if p.exists())


def test_a_0_16_shipper_updates_itself_into_1_0_and_migrates(lab):  # noqa: F811
    served, srv, tmp = lab
    files = served.set("1.0.0")
    friend = Old016(tmp, srv.base)
    new_conf = friend.home / ".config" / "wow-forever-coach" / "config.toml"
    new_inst = friend.home / ".local" / "share" / "wow-forever-coach"

    # 0.16.28's run: it ships, takes 1.0.0 (signed, sha256 checked) and, on
    # a Mac, reruns the new installer: the agent files changed.
    friend.run()
    assert "auto-update: 0.16.28 -> 1.0.0, from the next run on" in friend.logged(), friend.logged()
    assert any(e.get("char") == "Demo-Player" for e in stored()), "0.16.28 shipped nothing"
    if sys.platform == "darwin":
        plist = friend.home / "Library" / "LaunchAgents" / "local.wow-forever-coach.plist"
        for _ in range(120):  # detached, after 5 s
            if plist.exists() and (new_inst / "wow-stats.plist").exists():
                break
            time.sleep(0.5)
        assert plist.exists(), friend.logged()
        assert str(new_inst / "wow_stats.py") in plist.read_text()
        assert [q.name for q in plist.parent.iterdir()] == ["local.wow-forever-coach.plist"]  # one agent
        assert (new_inst / "wow_stats.py").read_bytes() == files["wow_stats.py"]
        assert not friend.inst.exists() and new_conf.is_file()
        assert (friend.home / "Library" / "Logs" / "wow-forever-coach.log").is_file()
        friend.inst = new_inst
    else:
        # No agent on Linux: 1.0.0 runs from 0.16's folder, which stays; the rest moves on its first run.
        assert friend.script.read_bytes() == files["wow_stats.py"]

    FakeVL.got.clear()
    friend.run()
    setup = [e for e in stored() if e.get("feed") == "wow-setup"]
    assert setup and setup[-1]["shipper"] == "1.0.0", stored()
    assert new_conf.is_file() and not (friend.home / ".config" / "wow-stats").exists()
    assert "auto-update" in friend.logged()
    if sys.platform != "darwin":
        assert "migrate: running from" in friend.logged()
    # Still updating where it runs: the signed 1.0.1 goes in.
    files = served.set("1.0.1")
    friend.due()
    friend.run()
    assert friend.version() == "1.0.1" and friend.script.read_bytes() == files["wow_stats.py"]


def test_release_pins_the_test_key():
    assert re.search(rf'(?m)^UPDATE_KEY = "{TEST_KEY}"$', release("1.0.0").decode())


def test_the_0_16_files_are_the_release():
    """The vendored 0.16.28 files: the old updater asks for these names."""
    assert sorted(p.name for p in OLD.iterdir()) == ["config.example.toml", "install-mac.sh", "install-windows.ps1",
                                                     "wow-stats.plist", "wow_stats.py.gz"]
    assert subprocess.run([sys.executable, "-c", "import gzip,sys; compile(gzip.open(sys.argv[1]).read(), 'x', 'exec')",
                           str(OLD / "wow_stats.py.gz")]).returncode == 0
