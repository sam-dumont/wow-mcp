"""From a game save to a fresh browser page and MCP answer, timed stage by stage.

    uv run python tools/loadtest/save_trace.py run --out DIR [--accounts 5] [--idle 8] [--concurrent 3]
        [--server-cgroup /sys/fs/cgroup/wow-perf]

One host, loopback, everything real but the game: the identity provider,
`wow-forever-coach ui` (multi-user, SQLite store, MCP over OAuth), the seeded
accounts of run_local.py. Account 1 gets a disposable WoW folder. Each
trial writes its Polestar.lua with a gold amount no earlier trial used (the
identifiable change), then runs the normal shipper the way launchd's
WatchPaths does on a save (main(), its 5 s quiet wait, archive, extract,
spool, POST /ingest with the installer's upload password). The server's
scheduled rebuild picks it up. Four clients poll until they see that gold:
an MCP session held open (warm) and a new session per poll (cold), both
calling character_summary; a Chromium page reloaded in one context (warm)
and a new context per poll (cold), reading the hero's gold. Account 2
calls character_summary throughout: its latency while account 1 uploads,
and that it never shows account 1's character.

Trials: `idle` (nothing else running), `concurrent` (accounts 3..N publish
a new copy of their whole history at the moment of the save) and one
`duplicate` (`--replay`: everything account 1 sent, again; the answer must
stay the same).

The stages come from two traces with time.time() on the same host clock
(no skew to correct): the shipper's (this file's `ship` command wraps its
functions, then runs its main()) and the server's (the `ui` command wraps
the store's append, the wake-up, the build check and the build, then runs
`wow-forever-coach ui`). Writes DIR/results.json (every sample and trace line) and
DIR/summary.md (medians, p95, the dominant stage, time unaccounted for).
`--server-cgroup`: a cgroup v2 folder the server process is moved into
(`sudo tee`), for a CPU and memory cap with the clients outside it
(.github/workflows/perf.yml).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import re
import resource
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (HERE, ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

PY = sys.executable
SID = re.compile(rb'"source_id":\s*"(character:[^"]+)"')


# ------------------------------------------------------------ the traced processes

class Trace:
    """JSON lines with time.time(), from any thread."""

    def __init__(self, path: str):
        self.f = open(path, "a", buffering=1, encoding="utf-8")  # noqa: SIM115 - open for the process' life
        self.lock = threading.Lock()

    def mark(self, ev: str, **kw) -> None:
        line = json.dumps({"t": time.time(), "ev": ev, "thread": threading.current_thread().name, **kw})
        with self.lock:
            self.f.write(line + "\n")

    def wrap(self, owner, name: str, ev: str, info=None) -> None:
        """owner.name timed: `<ev>` with its start, end and info(args, result)."""
        fn = getattr(owner, name)

        def timed(*a, **kw):
            t0 = time.time()
            r = fn(*a, **kw)
            self.mark(ev, start=t0, **(info(a, r) if info else {}))
            return r

        setattr(owner, name, timed)


def tenant_of(pb) -> int:
    return getattr(getattr(pb.app, "store", None), "account_id", 0) or 0


def ui_main(trace_path: str) -> int:
    """`wow-forever-coach ui` with its upload path and builder traced."""
    from wow_forever_coach import cli, eventstore, ingest, prebuilt, ui

    tr = Trace(trace_path)

    def stored(a, n):
        lines = a[2]
        sids = sorted({m.decode() for ln in lines if isinstance(ln, bytes) for m in SID.findall(ln)})
        return {"tenant": a[1], "lines": len(lines), "new": n, "sids": sids[:20]}

    tr.wrap(eventstore.SQLiteEvents, "append", "append", stored)
    tr.wrap(ingest, "parse", "parse", lambda a, r: {"lines": len(r[0])})
    tr.wrap(prebuilt, "soon", "soon")
    tr.wrap(prebuilt.MEMORY, "acquire", "memory_slot")
    tr.wrap(prebuilt.Prebuilt, "_check", "check", lambda a, r: {"tenant": tenant_of(a[0]), "why": r})
    begin = prebuilt.Prebuilt._build_now

    def build_now(self, now, why, *rest):
        tr.mark("build_start", tenant=tenant_of(self), why=why)
        t0 = time.time()
        r = begin(self, now, why, *rest)
        tr.mark("build", start=t0, tenant=tenant_of(self), why=why, answers=len(self.answers or {}))
        return r

    prebuilt.Prebuilt._build_now = build_now
    warm = ui.App.warm

    def warmed(self):
        tr.mark("warm_start", tenant=getattr(self.store, "account_id", 0) or 0)
        t0 = time.time()
        try:
            return warm(self)
        finally:
            tr.mark("warm", start=t0, tenant=getattr(self.store, "account_id", 0) or 0)

    ui.App.warm = warmed
    tr.mark("ui_start", pid=os.getpid())
    return cli.main(["ui"])


def ship_main(trace_path: str, argv: list[str]) -> int:
    """The shipper's main() with its stages traced (the module from its
    file, as launchd runs it)."""
    spec = importlib.util.spec_from_file_location("wow_stats_shipper", ROOT / "shipper" / "wow_stats.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wow_stats_shipper"] = mod
    spec.loader.exec_module(mod)
    tr = Trace(trace_path)
    tr.wrap(mod, "wait_quiet", "quiet", lambda a, r: {"quiet": r})
    tr.wrap(mod, "archive", "archive")
    tr.wrap(mod, "extract_tree", "extract")
    tr.wrap(mod, "extract_combatlogs", "combatlogs")
    tr.wrap(mod, "ship", "ship")
    tr.wrap(mod, "replay", "replay", lambda a, r: {"sent": r})
    tr.wrap(mod, "post", "post", lambda a, r: {"code": r, "bytes": len(a[2])})
    tr.mark("ship_start", argv=argv)
    sys.argv = ["wow_stats.py", *argv]
    rc = mod.main()
    tr.mark("ship_end", rc=rc)
    return rc


# ------------------------------------------------------------ the fixture

def save(wtf: Path, char: str, copper: int, seen: int) -> None:
    """The game's logout save for `char` (Polestar's alts table), with
    `copper` gold: what the shipper turns into a wow-character snapshot."""
    first, surname = char.split("-", 1)
    sv = wtf / "Account" / "PERF" / "SavedVariables"
    sv.mkdir(parents=True, exist_ok=True)
    text = ('PolestarDB = {\n["alts"] = {\n["chars"] = {\n'
            f'["{char}"] = {{\n["name"] = "{first} {surname}",\n["seen"] = {seen},\n["level"] = 20,\n'
            f'["xp"] = 10,\n["xpMax"] = 100,\n["money"] = {copper},\n["zone"] = "Duskwood",\n'
            '},\n},\n},\n}\n')
    tmp = sv / "Polestar.lua.tmp"
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(sv / "Polestar.lua")  # the client writes a whole new file


def coins(label: str | None) -> int | None:
    """The page's aria-label ('12 gold, 3 silver, 4 copper') back to copper."""
    m = re.fullmatch(r"(\d+) gold, (\d+) silver, (\d+) copper", (label or "").strip())
    return int(m[1]) * 10000 + int(m[2]) * 100 + int(m[3]) if m else None


def money_in(result: dict | None) -> int | None:
    """character_summary's money_copper, from a tools/call result."""
    for part in (result or {}).get("content") or []:
        try:
            body = json.loads(part.get("text") or "")
        except ValueError:
            continue
        if isinstance(body, dict) and isinstance(body.get("money_copper"), int):
            return body["money_copper"]
    return None


# ------------------------------------------------------------ the clients

class Poller(threading.Thread):
    """Calls observe() back to back (interval apart) for the whole run; while
    a trial is open each sample goes to it: (start, end, value, error)."""

    def __init__(self, name: str, observe, interval: float, setup=None):
        super().__init__(name=name, daemon=True)
        self.observe, self.interval, self.setup = observe, interval, setup
        self.box: list | None = None
        self.stop_ = threading.Event()
        self.ready = threading.Event()
        self.error: str | None = None

    def run(self):
        ctx = None
        try:
            ctx = self.setup() if self.setup else None
        except Exception as e:  # noqa: BLE001 - said in the results
            self.error = f"{type(e).__name__}: {e}"
        self.ready.set()
        if self.error:
            return
        while not self.stop_.is_set():
            box = self.box
            if box is None:  # between trials: no load on the server
                self.stop_.wait(0.05)
                continue
            t0 = time.time()
            try:
                value, err = self.observe(ctx), None
            except Exception as e:  # noqa: BLE001 - a failed poll is a sample
                value, err = None, f"{type(e).__name__}: {str(e)[:200]}"
            box.append({"start": t0, "end": time.time(), "value": value, "error": err})
            self.stop_.wait(self.interval)


def mcp_pollers(drive, a1, a2, interval: float, hidden: list[str]) -> list[Poller]:
    """Account 1's warm and cold sessions; account 2's, which must never
    name what `hidden` lists (account 1's characters)."""
    def warm(_):
        outcome, _, res = a1.answer("character_summary", {})
        return money_in(res) if outcome == "ok" else outcome

    def cold(_):
        a1c = drive.Account(a1.i, a1.mcp_url, a1.issuer, {}, 120)
        a1c.token = a1.token
        a1c.open_session()
        outcome, _, res = a1c.answer("character_summary", {})
        return money_in(res) if outcome == "ok" else outcome

    def other(_):
        outcome, size, res = a2.answer("character_summary", {})
        text = json.dumps(res or {})
        return {"outcome": outcome, "bytes": size, "leak": any(n in text for n in hidden)}

    return [Poller("mcp_warm", warm, interval), Poller("mcp_cold", cold, interval),
            Poller("other_account", other, interval)]


def browser_poller(name: str, url: str, headers: dict, cold: bool, interval: float) -> Poller:
    state: dict = {}

    def setup():
        from playwright.sync_api import sync_playwright

        state["pw"] = sync_playwright().start()
        state["browser"] = state["pw"].chromium.launch()
        if not cold:
            state["page"] = state["browser"].new_context(extra_http_headers=headers).new_page()
        return state

    def observe(st):
        ctx = None
        if cold:
            ctx = st["browser"].new_context(extra_http_headers=headers)
            page = ctx.new_page()
        else:
            page = st["page"]
        try:
            page.goto(url, wait_until="commit", timeout=60_000)
            page.locator("#hero .coins").first.wait_for(state="attached", timeout=30_000)
            page.locator("html:not([data-busy])").wait_for(state="attached", timeout=30_000)
            return coins(page.locator("#hero .coins").first.get_attribute("aria-label"))
        finally:
            if ctx is not None:
                ctx.close()

    return Poller(name, observe, interval, setup=setup)


# ------------------------------------------------------------ one run

def read_trace(path: Path, since: float) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("t", 0) >= since:
            out.append(r)
    return out


def busy(path: Path) -> bool:
    """A build or a warm-up began in the server trace and hasn't ended."""
    rows = read_trace(path, 0)
    n = {ev: sum(1 for r in rows if r["ev"] == ev) for ev in ("build_start", "build", "warm_start", "warm")}
    return n["build_start"] > n["build"] or n["warm_start"] > n["warm"]


def settle(path: Path, quiet: float = 3.0, timeout: float = 1800) -> None:
    """Until the server has built and warmed everything it was asked to and
    stayed so for `quiet` seconds: an idle trial starts on an idle server."""
    end, since = time.time() + timeout, None
    while time.time() < end:
        last = max((r["t"] for r in read_trace(path, time.time() - quiet)), default=0)
        if busy(path) or time.time() - last < quiet:
            since = None
        elif since is None:
            since = time.time()
        elif time.time() - since >= quiet:
            return
        time.sleep(0.5)
    raise RuntimeError("the server never went idle")


def first(rows, pred, after: float = 0.0):
    return next((r for r in rows if pred(r) and r["t"] >= after), None)


def build_done(srv: list[dict], marker: str) -> bool:
    """A build of the marker's tenant that started after its rows were stored has ended."""
    app = first(srv, lambda r: r["ev"] == "append" and marker in r.get("sids", []))
    return bool(app and first(srv, lambda r: r["ev"] == "build" and r.get("tenant") == app["tenant"]
                              and r["start"] >= app["t"]))


def stages(tr: dict) -> dict:
    """One trial's stage times, seconds after the save (None: not reached)."""
    t0, ship, srv, marker, tenant = tr["save"], tr["shipper"], tr["server"], tr["marker"], tr.get("tenant")
    rel = lambda t: None if t is None else round(t - t0, 3)  # noqa: E731
    s: dict = {"launch": rel(tr["launch"])}
    q = first(ship, lambda r: r["ev"] == "quiet")
    s["quiet_end"] = rel(q and q["t"])
    ex = [r for r in ship if r["ev"] in ("archive", "extract", "combatlogs")]
    s["extracted"] = rel(max((r["t"] for r in ex), default=None))
    posts = [r for r in ship if r["ev"] == "post"]
    s["upload_start"] = rel(posts[0]["start"] if posts else None)
    s["ack"] = rel(posts[-1]["t"] if posts else None)
    s["shipper_exit"] = rel(tr["shipper_exit"])
    app = first(srv, lambda r: r["ev"] == "append" and (marker in r.get("sids", []) if marker else
                                                        r.get("tenant") == tenant))
    if app:
        tenant = app["tenant"]
        s["received"] = rel(app["start"])
        s["durable"] = rel(app["t"])
        s["new_events"] = app.get("new")
    after = app["t"] if app else t0
    soon = first(srv, lambda r: r["ev"] == "soon", after)
    s["queued"] = rel(soon and soon["start"])
    chk = first(srv, lambda r: r["ev"] == "build_start" and r.get("tenant") == tenant, after)
    s["build_start"] = rel(chk and chk["t"])
    b = first(srv, lambda r: r["ev"] == "build" and r.get("tenant") == tenant and r["start"] >= after)
    s["build_end"] = rel(b and b["t"])
    if b:
        s["build_why"], s["answers"] = b.get("why"), b.get("answers")
    checks = [r for r in srv if r["ev"] == "check" and r.get("tenant") == tenant and r["start"] >= after]
    s["check_start"] = rel(checks[0]["start"] if checks else None)
    for name, samples in tr["clients"].items():
        ok = next((x for x in samples if x["value"] == tr["expected"]), None)
        s[f"visible_{name}"] = rel(ok and ok["end"])
        s[f"polls_{name}"] = len(samples)
    return s


SEGMENTS = [("trigger", "save", "launch"), ("quiet wait", "launch", "quiet_end"),
            ("archive+extract+spool", "quiet_end", "extracted"), ("to upload", "extracted", "upload_start"),
            ("upload to ack", "upload_start", "ack"), ("ack to build start", "ack", "build_start"),
            ("build start to visible", "build_start", "visible")]
NAMES = [n for n, _, _ in SEGMENTS] + ["ack to visible (live read)", "unaccounted"]


def segments(s: dict, client: str) -> dict[str, float]:
    """Save to visible for one client as consecutive stages. An answer seen
    before the build started was worked out live (the read found its rows
    moved): that client's last stage is ack to visible instead."""
    vis = s.get(f"visible_{client}")
    s = {"save": 0.0, **s, "visible": vis}
    live = vis is not None and (s.get("build_start") is None or vis < s["build_start"])
    out = {}
    for name, a, b in SEGMENTS:
        if live and b in ("build_start", "visible"):
            continue
        if s.get(a) is not None and s.get(b) is not None:
            out[name] = round(s[b] - s[a], 3)
    if live and s.get("ack") is not None:
        out["ack to visible (live read)"] = round(vis - s["ack"], 3)
    if vis is not None:
        out["unaccounted"] = round(vis - sum(out.values()), 3)
    return out


def pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = max(0, min(len(xs) - 1, round(p / 100 * len(xs) + 0.5) - 1))  # nearest rank
    return xs[k]


def summarize(trials: list[dict]) -> str:
    clients = ["mcp_warm", "mcp_cold", "browser_warm", "browser_cold"]
    lines = ["| Scenario | Client | n | Median save to visible | p95 | Max | Dominant stage (median s) |",
             "| --- | --- | ---: | ---: | ---: | ---: | --- |"]
    for scen in sorted({t["scenario"] for t in trials if t["scenario"] != "duplicate"}):
        ts = [t for t in trials if t["scenario"] == scen]
        for c in clients:
            vis = [t["stages"][f"visible_{c}"] for t in ts if t["stages"].get(f"visible_{c}") is not None]
            segs: dict[str, list[float]] = {}
            for t in ts:
                for k, v in segments(t["stages"], c).items():
                    segs.setdefault(k, []).append(v)
            med = {k: statistics.median(v) for k, v in segs.items() if k != "unaccounted"}
            dom = max(med, key=med.get) if med else "n/a"
            f = lambda x: "n/a" if x is None else f"{x:.2f} s"  # noqa: E731
            lines.append(f"| {scen} | {c} | {len(vis)}/{len(ts)} | {f(statistics.median(vis) if vis else None)} | "
                         f"{f(pct(vis, 95))} | {f(max(vis) if vis else None)} | {dom} ({f(med.get(dom))}) |")
    lines += ["", "Stage medians, seconds (n: trials with the stage):", "",
              "| Scenario | Client | " + " | ".join(NAMES) + " | whole build |",
              "| --- | --- |" + " ---: |" * (len(NAMES) + 1)]
    for scen in sorted({t["scenario"] for t in trials if t["scenario"] != "duplicate"}):
        ts = [t for t in trials if t["scenario"] == scen]
        for c in clients:
            row = []
            for name in NAMES:
                v = [x for x in (segments(t["stages"], c).get(name) for t in ts) if x is not None]
                row.append(f"{statistics.median(v):.2f} ({len(v)})" if v else "n/a")
            b = [t["stages"]["build_end"] - t["stages"]["build_start"] for t in ts
                 if t["stages"].get("build_end") is not None and t["stages"].get("build_start") is not None]
            row.append(f"{statistics.median(b):.2f} ({len(b)})" if b else "n/a")
            lines.append(f"| {scen} | {c} | " + " | ".join(row) + " |")
    other = [x for t in trials for x in t.get("other_account", [])]
    if other:
        lat = [x["end"] - x["start"] for x in other]
        bad = sum(1 for x in other if x.get("error") or (x.get("value") or {}).get("outcome") != "ok")
        leaks = sum(1 for x in other if (x.get("value") or {}).get("leak"))
        lines += ["", f"Account 2 during the trials: {len(other)} character_summary calls, median "
                      f"{statistics.median(lat):.3f} s, p95 {pct(lat, 95):.3f} s, max {max(lat):.3f} s, "
                      f"{bad} not ok, {leaks} showing account 1's character."]
    dup = [t for t in trials if t["scenario"] == "duplicate"]
    for t in dup:
        s = t["stages"]
        lines += ["", f"Duplicate replay: ack {s.get('ack')} s after the run started, {s.get('new_events')} new "
                      f"events stored, rebuild: {s.get('build_why') or 'none'}, answers unchanged: "
                      f"{t.get('unchanged')}."]
    return "\n".join(lines) + "\n"


def cgroup_cpu(folder: str | None) -> float | None:
    """CPU seconds of the server's whole process tree (its cgroup), when it has one."""
    try:
        stat = dict(ln.split() for ln in (Path(folder) / "cpu.stat").read_text().splitlines()) if folder else {}
        return int(stat["usage_usec"]) / 1e6
    except (OSError, KeyError, ValueError):
        return None


def run(a) -> int:
    import accounts
    import drive
    import httpx2
    import run_local
    import seed
    from sampler import read as sample

    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    env, sec = run_local.server_env(out, a.accounts)
    server_trace, ship_trace = out / "server-trace.jsonl", out / "shipper-trace.jsonl"
    ui_url, mcp_url, issuer = env["PUBLIC_URL"], env["MCP_PUBLIC_URL"], env["OIDC_ISSUER"]
    secret = (sec / "proxy").read_text().strip()
    procs: list[subprocess.Popen] = []
    pollers: list[Poller] = []
    trials: list[dict] = []
    meta = {"platform": platform.platform(), "python": platform.python_version(), "cpus": os.cpu_count(),
            "client_cpus": sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
            "trigger": "watcher: the shipper starts as soon as the save is written (launchd WatchPaths)",
            "network": "loopback, no TLS proxy; clients on the same host", "backend": "SQLite (EVENTS_STORE)",
            "clock": "one host: every stamp is time.time() on the same clock, no skew",
            "accounts": a.accounts, "roster_offset": a.roster_offset, "poll_interval_s": a.interval}
    try:
        procs.append(subprocess.Popen([PY, HERE / "idp.py", "--issuer", issuer, "--port", str(run_local.IDP),
                                       "--client-secret-file", sec / "oidc"]))
        run_local.wait(f"{issuer}/healthz")
        log = (out / "server.log").open("w")
        ui = subprocess.Popen([PY, HERE / "save_trace.py", "ui", "--trace", server_trace], env=env, stdout=log,
                              stderr=subprocess.STDOUT)
        procs.append(ui)
        if a.server_cgroup:
            subprocess.run(["sudo", "-n", "tee", f"{a.server_cgroup}/cgroup.procs"], input=str(ui.pid).encode(),
                           check=True, stdout=subprocess.DEVNULL)
            cg = Path(a.server_cgroup)
            meta["server_cgroup"] = {k: (cg / k).read_text().strip() for k in
                                     ("memory.max", "memory.swap.max", "cpuset.cpus.effective") if (cg / k).exists()}
        run_local.wait(f"{ui_url}/healthz")
        run_local.wait(f"{mcp_url.rsplit('/mcp', 1)[0]}/.well-known/oauth-authorization-server")
        creds = {}
        with httpx2.Client(timeout=600) as http:
            for i in range(1, a.accounts + 1):
                t = time.monotonic()
                n, _ = seed.seed_one(http, ui_url, {}, secret, i, 0, None, a.roster_offset)
                creds[i] = seed.provision(http, ui_url, {}, secret, i) if i == 1 else None
                print(f"seed account {i}: {n} events in {time.monotonic() - t:.1f} s", flush=True)
        rows, chars = accounts.roster(None)
        char = accounts.names(1, chars)[chars[a.roster_offset % len(chars)]]
        meta["char"] = "account 1's main (an invented name)"
        accts = [drive.Account(i, mcp_url, issuer, {}, 180) for i in (1, 2)]
        for acc in accts:
            acc.login()
            acc.open_session()
        settle_by = time.monotonic() + a.settle_timeout
        for acc in accts:
            while acc.answer("character_summary", {})[0] != "ok":
                if time.monotonic() > settle_by:
                    sys.exit(f"account {acc.i} never answered")
                time.sleep(2)
        print("accounts 1 and 2 answer", flush=True)
        settle(server_trace)

        wow = out / "wow"
        wtf = wow / "WTF"
        home = out / "shipper-home"
        home.mkdir(exist_ok=True)
        cfg = out / "shipper.toml"
        user, password = creds[1]
        (sec / "upload").write_text(password)
        (sec / "upload").chmod(0o600)
        cfg.write_text(f"wow_dir = '{wow}'\narchive_dir = '{out / 'archive'}'\nlog_file = '{out / 'shipper.log'}'\n"
                       "auto_update = false\nmodel3d_files = false\nitem_facts = false\n"
                       f"[ship]\nurl = '{ui_url}/ingest'\nuser = '{user}'\npassword_file = '{sec / 'upload'}'\n")
        ship_env = {**os.environ, "WOW_FOREVER_COACH_CONFIG": str(cfg), "HOME": str(home)}

        pollers += mcp_pollers(drive, accts[0], accts[1], a.interval, [char])
        page = {"X-Forwarded-User": accounts.sub(1), "X-Proxy-Auth": secret}
        if not a.no_browser:
            pollers += [browser_poller("browser_warm", ui_url + "/", page, False, a.interval),
                        browser_poller("browser_cold", ui_url + "/", page, True, a.interval)]
        for p in pollers:
            p.start()
        for p in pollers:
            p.ready.wait(120)
            if p.error:
                sys.exit(f"{p.name}: {p.error}")

        plan = (["idle"] * a.idle + ["concurrent"] * a.concurrent + (["duplicate"] if a.duplicate else []))
        expected = None
        for k, scenario in enumerate(plan):
            boxes = {p.name: [] for p in pollers}
            copper = expected if scenario == "duplicate" else (a.seed * 1000 + k + 1) * 10000 + 4321
            t_save = time.time()
            if scenario != "duplicate":
                save(wtf, char, copper, int(t_save))
            for p in pollers:
                p.box = boxes[p.name]
            pubs = []
            if scenario == "concurrent":
                def publish(i, copy):
                    lines = [ln.replace(b'"source_id":"', f'"source_id":"pub{copy}:'.encode())
                             for ln in accounts.account_lines(i, 0, None, a.roster_offset)]
                    with httpx2.Client(timeout=600) as h:
                        user_i, pw_i = seed.provision(h, ui_url, {}, secret, i)
                        for j in range(0, len(lines), seed.CHUNK):
                            h.post(f"{ui_url}/ingest", content=b"\n".join(lines[j:j + seed.CHUNK]) + b"\n",
                                   auth=(user_i, pw_i), headers={"Content-Type": "application/x-ndjson"})
                pubs = [threading.Thread(target=publish, args=(i, k)) for i in range(3, a.accounts + 1)]
                for th in pubs:
                    th.start()
            cpu0, kids0 = cgroup_cpu(a.server_cgroup), resource.getrusage(resource.RUSAGE_CHILDREN)
            t_launch = time.time()
            subprocess.run([PY, HERE / "save_trace.py", "ship", "--trace", ship_trace,
                            *(["--", "--replay"] if scenario == "duplicate" else [])], env=ship_env, check=True)
            t_exit = time.time()
            kids1 = resource.getrusage(resource.RUSAGE_CHILDREN)
            deadline = time.time() + a.trial_timeout
            if scenario == "duplicate":
                time.sleep(a.duplicate_wait)
            else:
                while time.time() < deadline and not all(
                        any(x["value"] == copper for x in boxes[n]) for n in boxes if n != "other_account"):
                    time.sleep(0.2)
            for p in pollers:
                p.box = None
            for th in pubs:
                th.join()
            marker = f"character:{char}:{int(t_save)}" if scenario != "duplicate" else None
            if marker:  # the build that serves the save, to its end
                while time.time() < deadline and not build_done(read_trace(server_trace, t_save), marker):
                    time.sleep(0.5)
            settle(server_trace)
            tr = {"scenario": scenario, "n": k, "save": t_save, "launch": t_launch, "shipper_exit": t_exit,
                  "expected": copper, "marker": marker,
                  "tenant": trials[-1]["tenant"] if trials else None,
                  "shipper": read_trace(ship_trace, t_save), "server": read_trace(server_trace, t_save),
                  "clients": {n: v for n, v in boxes.items() if n != "other_account"},
                  "other_account": boxes.get("other_account", []),
                  "server_sample": sample(ui.pid) if Path("/proc").is_dir() else None,
                  "shipper_cpu_s": round(kids1.ru_utime + kids1.ru_stime - kids0.ru_utime - kids0.ru_stime, 3),
                  "server_tree_cpu_s": (None if cpu0 is None else round(cgroup_cpu(a.server_cgroup) - cpu0, 3))}
            tr["stages"] = stages(tr)
            app = first(tr["server"], lambda r: r["ev"] == "append" and marker in r.get("sids", [])) if marker else None
            tr["tenant"] = app["tenant"] if app else tr["tenant"]
            if scenario == "duplicate":
                tr["unchanged"] = all(x["value"] == copper for n, v in boxes.items() if n != "other_account"
                                      for x in v if x["error"] is None)
            trials.append(tr)
            expected = copper
            print(json.dumps({"trial": k, "scenario": scenario, **tr["stages"]}), flush=True)
            time.sleep(a.gap)
    finally:
        for p in pollers:
            p.stop_.set()
        for p in reversed(procs):
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()
    (out / "results.json").write_text(json.dumps({"meta": meta, "trials": trials}, default=str))
    text = "# Save to visible\n\n" + "\n".join(f"- {k}: {v}" for k, v in meta.items()) + "\n\n" + summarize(trials)
    (out / "summary.md").write_text(text)
    print(text, flush=True)
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("run", help="the whole trace")
    r.add_argument("--out", required=True)
    r.add_argument("--accounts", type=int, default=5, help="1: the traced one, 2: the reader, 3..N: publishers")
    r.add_argument("--roster-offset", type=int, default=4, help="run_local's: 4 gives the five shortest histories")
    r.add_argument("--idle", type=int, default=8, help="trials with nothing else running")
    r.add_argument("--concurrent", type=int, default=3, help="trials while accounts 3..N publish")
    r.add_argument("--no-duplicate", dest="duplicate", action="store_false", help="skip the --replay trial")
    r.add_argument("--interval", type=float, default=0.5, help="seconds between a client's polls (the resolution)")
    r.add_argument("--trial-timeout", type=float, default=600)
    r.add_argument("--duplicate-wait", type=float, default=20, help="seconds the clients watch after a replay")
    r.add_argument("--gap", type=float, default=3, help="seconds between trials")
    r.add_argument("--settle-timeout", type=float, default=1800)
    r.add_argument("--seed", type=int, default=1, help="makes each run's gold amounts its own")
    r.add_argument("--no-browser", action="store_true")
    r.add_argument("--server-cgroup", help="cgroup v2 folder to move the server into (sudo tee)")
    u = sp.add_parser("ui", help="internal: the traced server")
    u.add_argument("--trace", required=True)
    s = sp.add_parser("ship", help="internal: the traced shipper")
    s.add_argument("--trace", required=True)
    s.add_argument("rest", nargs="*")
    a = ap.parse_args(argv)
    if a.cmd == "ui":
        return ui_main(a.trace)
    if a.cmd == "ship":
        return ship_main(a.trace, a.rest)
    if a.accounts < 2:
        ap.error("--accounts: at least 2 (the traced account and the reader)")
    return run(a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
