"""The server as two processes: the one that serves (`wow-stats ui`) and the
builder it starts (`wow-stats build`), from the same image and command.

Why: the page, the uploads and the MCP's stored reads are small; an
upload's rebuild is not (10 CPU-s on a typical account, 84 on the 703,150-
event one, tools/loadtest/README.md). In one process both ran under one
GIL: every read waited behind a rebuild's Python, and the builds gave way
to every request (wowstats.priority). Now:

* `ui` serves the page, /ingest, /healthz and the MCP endpoint. Every
  person's set is read from its file as the builder writes it
  (prebuilt.Mirror over wowstats.answertable): the page never waits on a
  build's Python, and this process holds no set in memory.
* `build`, WORKERS of them, started by `ui` as its children. Each person
  belongs to one (owner: the account number modulo WORKERS), so one
  person's builds stay in order and two people's run in two processes at
  once. A builder makes its people's sets (prebuilt.start) and everything
  worked out from the events that a set doesn't hold (an MCP call with
  arguments, plan_session, query_metric, a gear choice the set doesn't
  make, the price history): `ui` asks the person's builder over its socket
  in the run's folder (call). The analysis copies, the event cache and the
  analysis workspaces of a person live in their builder alone, never
  twice. The builders run at a lower priority (NICE): the serving
  process' threads go first.

WORKERS (WOW_BUILDERS) is the CPUs less one, at least one: a 2-CPU pod runs
`ui` and one builder. The CPU quota is the pod's, so builders that could
take every core would get the pod throttled as a whole, `ui` with it, and a
1 s /healthz probe missed: the core left over is the one `ui` answers on.
0 builds in the serving process, as before 0.17 (a test, a script).
* Both share the run's folder (WOW_RUN_DIR, made fresh by `ui` at each
  start in the temp folder: run_dir): the events' write generations and
  the wakes (wowstats.bus), the builder's socket and key.

The builder ends with `ui` (it watches a pipe `ui` holds open), and `ui`
starts it again when it ends on its own (a crash, an out-of-memory kill),
after RESTART_S, doubling up to RESTART_MAX_S. Meanwhile the page serves
the sets on disk, marked refreshing as during any rebuild.
"""

from __future__ import annotations

import contextlib
import os
import pickle
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from multiprocessing.connection import Client, Listener
from pathlib import Path

ENV_FD = "WOW_PARENT_FD"
ENV_KEY = "WOW_BUILD_KEY_FILE"
ENV_SHARD = "WOW_BUILD_SHARD"  # "i/n": this builder is number i of n
SOCKET = "builder-{}.sock"
KEY = "builder.key"
RESTART_S = 1.0
RESTART_MAX_S = 30.0
NICE = 5  # BUILD_NICE: the builder's niceness over the serving process'
CALL_TIMEOUT_S = 900.0  # the longest live call (an analysis build) before the caller gives up


def log(*a) -> None:
    print(datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "builder:", *a, flush=True)


def run_dir(env: dict) -> Path:
    """A fresh folder for this run, in the system's temp folder (TMPDIR in
    `env`, else /tmp). Its name is the process id's, so two servers sharing
    one temp folder never share one.

    Never under SQLITE_TMPDIR (the image's /data): the image runs on a
    read-only root with /tmp the one place it may write, /data only when a
    volume is mounted there (0.16.14's smoke test: `ui` exited on its first
    mkdir). Nothing in the folder outlives the run and it is small (the bus'
    rows, a socket and a key per builder), so memory-backed /tmp suits it,
    and a UNIX socket wants a local folder anyway."""
    base = (env.get("TMPDIR") or "").strip() or tempfile.gettempdir()
    root = Path(base) / "wow-run"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    for old in root.glob("run-*"):  # the last runs' folders: nothing in them outlives a run
        with contextlib.suppress(OSError):
            pid = int(old.name.split("-")[1])
            if pid != os.getpid() and not _alive(pid):
                _remove(old)
    d = root / f"run-{os.getpid()}"
    _remove(d)
    d.mkdir(mode=0o700)
    return d


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _remove(d: Path) -> None:
    if not d.exists():
        return
    for p in sorted(d.rglob("*"), reverse=True):
        with contextlib.suppress(OSError):
            p.rmdir() if p.is_dir() else p.unlink()
    with contextlib.suppress(OSError):
        d.rmdir()


# ------------------------------------------------------------ the serving process' side


class Builder:
    """The builder process, seen from `ui`: started, watched, started
    again when it ends; `call` asks it to work something out."""

    def __init__(self, env: dict, folder: Path, key: bytes, shard: int = 0, of: int = 1):
        self.env, self.folder, self.key = dict(env), folder, key
        self.shard, self.of = shard, of
        self.address = str(folder / SOCKET.format(shard))
        self.proc: subprocess.Popen | None = None
        self.starts = 0
        self.last_exit: int | None = None
        self._read_end, self._write_end = os.pipe()  # the write end stays open here: its close is our end
        os.set_inheritable(self._read_end, True)
        self._lock = threading.Lock()

    def start(self) -> None:
        threading.Thread(target=self._watch, name=f"builder-watch-{self.shard}", daemon=True).start()

    def _spawn(self) -> subprocess.Popen:
        from wowstats import bus

        env = {**self.env, bus.ENV: str(self.folder), ENV_FD: str(self._read_end), ENV_KEY: str(self.folder / KEY),
               ENV_SHARD: f"{self.shard}/{self.of}"}
        return subprocess.Popen([sys.executable, "-m", "wowstats", "build"], env=env, pass_fds=(self._read_end,),
                                close_fds=True)

    def _watch(self) -> None:
        wait = RESTART_S
        while True:
            t0 = time.monotonic()
            with self._lock:
                self.proc = self._spawn()
                self.starts += 1
            code = self.proc.wait()
            self.last_exit = code
            ran = time.monotonic() - t0
            wait = RESTART_S if ran > 10 * RESTART_MAX_S else min(wait * 2, RESTART_MAX_S)
            log(f"builder {self.shard} ended (exit {code}) after {ran:.0f} s; started again in {wait:.0f} s")
            time.sleep(wait)

    def running(self) -> bool:
        p = self.proc
        return p is not None and p.poll() is None

    def call(self, op: str, *args, timeout: float = CALL_TIMEOUT_S):
        """`op(*args)` worked out in the builder (Serve.OPS): its answer, or
        its exception raised here (a tool's error, a rebuild under way)."""
        deadline = time.monotonic() + 30
        while True:
            try:
                conn = Client(self.address, family="AF_UNIX", authkey=self.key)
                break
            except (FileNotFoundError, ConnectionRefusedError):
                # The builder is starting (again): its socket comes with its first moments.
                if time.monotonic() > deadline:
                    raise Unavailable("the builder isn't answering; try again in a minute") from None
                time.sleep(0.2)
        with conn:
            conn.send((op, args))
            if not conn.poll(timeout):
                raise Unavailable(f"the builder didn't answer within {timeout:.0f} s")
            ok, value = conn.recv()
        if ok:
            return value
        raise value


class Unavailable(Exception):
    """The builder couldn't be reached or didn't answer in time."""


_BUILDERS: list[Builder] = []


def workers(env: dict) -> int:
    """How many builder processes `ui` starts (WOW_BUILDERS; the module's
    docstring says why the CPUs less one); 0: it builds in its own."""
    raw = (env.get("WOW_BUILDERS") or "").strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            raise ValueError(f"WOW_BUILDERS must be a whole number, not {raw!r}") from None
    from wowstats import prebuilt

    return max(1, prebuilt.cpus() - 1)


def owner(account: int, of: int) -> int:
    """Which of `of` builders makes `account`'s sets: always the same one."""
    return int(account or 0) % max(1, of)


def builder(account: int = 0) -> Builder | None:
    """The builder of `account`, when this process serves and builders run elsewhere (start_front)."""
    if not _BUILDERS:
        return None
    return _BUILDERS[owner(account, len(_BUILDERS))]


def health() -> dict:
    """/healthz's part: the builders running now, of how many, and their starts (restarts past the first)."""
    if not _BUILDERS:
        return {}
    return {"builders": len(_BUILDERS), "builders_running": sum(b.running() for b in _BUILDERS),
            "builder_starts": sum(b.starts for b in _BUILDERS)}


def attach_front(env: dict):
    """`ui`'s side, before its Apps are made: the run's folder and bus, and
    every set read from its file (prebuilt.Mirror) from here on."""
    from wowstats import bus, prebuilt

    folder = run_dir(env)
    b = bus.attach(folder)
    prebuilt.READER = b
    prebuilt.forward_wakes(b)
    return b


def start_front(env: dict, n: int) -> list[Builder]:
    """`ui`'s builders: `n` processes, started and watched (attach_front first)."""
    from wowstats import bus

    b = bus.current()
    if b is None:
        raise RuntimeError("attach_front comes first")
    folder = b.path.parent
    key = secrets.token_bytes(32)
    fd = os.open(folder / KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key)
    _BUILDERS[:] = [Builder(env, folder, key, i, n) for i in range(n)]
    for one in _BUILDERS:
        one.start()
    log(f"{n} builder process{'es' if n != 1 else ''} started")
    return _BUILDERS


def remote(sub: str | None, account: int = 0):
    """The MCP context's `remote` (tools.Ctx) in a process that serves while
    others build: a tool call the set doesn't answer, worked out in the
    builder of `account` for the person signed in as `sub` (None: the
    install's one person). None in a builder itself and in one process."""
    from wowstats import prebuilt

    if prebuilt.READER is None:
        return None

    def call(name: str, args: dict):
        from wowstats import calltrace
        from wowstats.analysis import drive
        from wowstats.mcp.tools import AnswerBuildingError

        b = builder(account)
        if b is None:
            raise AnswerBuildingError("the builder isn't started yet", retry=5)
        try:
            with calltrace.stage("builder"):
                out, stages = b.call("tool", sub, name, args, drive.CALLER.get())
        except Unavailable as e:  # restarting: the MCP server asks again within its wait (mcp.server)
            raise AnswerBuildingError(str(e), retry=5) from None
        calltrace.merge(stages)
        return out

    return call


# ------------------------------------------------------------ the builder's side


class Serve:
    """The builder's socket: each connection one call, in its own thread."""

    def __init__(self, address: str, key: bytes, ops: dict):
        self.listener = Listener(address, family="AF_UNIX", authkey=key)
        self.ops = ops

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self._accept, name="builder-serve", daemon=True)
        t.start()
        return t

    def _accept(self) -> None:
        while True:
            try:
                conn = self.listener.accept()
            except Exception as e:  # noqa: BLE001 - a client that failed the key or hung up
                log(f"a call was refused: {e!r}")
                continue
            threading.Thread(target=self._one, args=(conn,), name="builder-call", daemon=True).start()

    def _one(self, conn) -> None:
        with conn:
            try:
                op, args = conn.recv()
            except (EOFError, OSError):
                return
            try:
                out = (True, self.ops[op](*args))
            except Exception as e:  # noqa: BLE001 - sent back, raised on the caller's side
                out = (False, e)
            if not out[0]:
                try:  # an exception the caller can't make again (its own arguments) is said as text
                    pickle.loads(pickle.dumps(out[1]))
                except Exception:  # noqa: BLE001
                    out = (False, RuntimeError(f"in the builder: {out[1]!r}"[:2000]))
            try:
                conn.send(out)
            except Exception as e:  # noqa: BLE001 - an answer that doesn't pickle: said as text
                log(f"an answer wasn't sent back: {e!r}")
                with contextlib.suppress(Exception):
                    conn.send((False, RuntimeError(f"{type(e).__name__} in the builder")))


def _end_with_parent(fd: int) -> None:
    """Exit when `ui` is gone: the pipe's write end it holds closes then."""
    def watch():
        try:
            while os.read(fd, 1):
                pass
        except OSError:
            pass
        os._exit(0)

    threading.Thread(target=watch, name="builder-parent", daemon=True).start()


# What `ui` may ask of a builder's App (the "app" call), and nothing else.
APP_CALLS = frozenset({"gear_variant", "price_history_answer"})


class Work:
    """A builder's people: the App of each (ui.prebuilt_apps), those it owns
    (owner), and the calls `ui` sends it (Serve)."""

    def __init__(self, env: dict, shard: int, of: int):
        from wowstats import ui

        self.env, self.shard, self.of = env, shard, of
        self.app = ui.App(env)
        self.tenancy = ui.tenancy_of(env, self.app)

    def owns(self, app) -> bool:
        return owner(getattr(app.store, "account_id", 0) or 0, self.of) == self.shard

    def apps(self) -> list:
        from wowstats import ui

        return [a for a in ui.prebuilt_apps(self.app, self.tenancy) if self.owns(a)]

    def app_of(self, account: int):
        if self.tenancy is None:
            return self.app
        u = next((u for u in self.tenancy.registry.users() if u.account_id == account and u.active), None)
        if u is None:
            raise PermissionError("this account was removed or switched off")
        return self.tenancy.app_for(u)

    def tool(self, sub: str | None, name: str, args: dict, caller: str | None):
        """An MCP call the serving process' set didn't answer: (its answer,
        where its time went: calltrace)."""
        from wowstats import calltrace, priority
        from wowstats.analysis import drive
        from wowstats.mcp import tools

        if self.tenancy is None or sub is None:
            ctx = self.app.mcp.ctx
        else:
            u = self.tenancy.mcp_user(sub)
            if u is None:
                raise PermissionError("this account was removed or switched off")
            self.tenancy.app_for(u)
            ctx = self.tenancy.ctx_for(u)
        reg = tools.mcp_tools(ctx)
        registry = tools.TOOLS if reg == tools.TOOLS else reg
        drive.CALLER.set(caller)
        with calltrace.tracing() as got, priority.interactive():
            out = tools.call(ctx, name, dict(args or {}), registry)
        return out, got

    def call_app(self, account: int, method: str, args: list):
        from wowstats import priority

        if method not in APP_CALLS:
            raise PermissionError(f"not a builder call: {method}")
        with priority.interactive():
            return getattr(self.app_of(int(account)), method)(*args)


def main() -> int:
    """`wow-stats build`: one builder, started by `ui` (start_front) with the
    run's folder, its number and the key of its socket in the environment."""
    from wowstats import bus, prebuilt, ui

    env = dict(os.environ)
    fd = (env.get(ENV_FD) or "").strip()
    if fd:
        _end_with_parent(int(fd))
    try:
        shard, of = (int(x) for x in (env.get(ENV_SHARD) or "0/1").split("/"))
        folder = Path(env[bus.ENV])
        key = Path(env[ENV_KEY]).read_bytes()
    except (KeyError, ValueError, OSError) as e:
        print(f"wow-stats build is started by wow-stats ui ({e!r})", file=sys.stderr)
        return 2
    with contextlib.suppress(OSError):
        os.nice(NICE)
    if not (os.environ.get("WOW_BUILD_WORKERS") or "").strip():
        # The gear advice's worker processes (wowstats.workers): the CPUs less one, shared by the builders.
        os.environ["WOW_BUILD_WORKERS"] = str(max(1, (prebuilt.cpus() - 1) // max(1, of)))
    b = bus.attach(folder)
    work = Work(env, shard, of)
    Serve(str(folder / SOCKET.format(shard)), key, {"tool": work.tool, "app": work.call_app}).start()
    prebuilt.watch_wakes(b)
    chore = ui.build_hooks(env, work.app, work.tenancy)
    prebuilt.start(work.apps, chore=chore if shard == 0 else None)
    log(f"builder {shard} of {of} running, pid {os.getpid()}")
    threading.Event().wait()
    return 0
