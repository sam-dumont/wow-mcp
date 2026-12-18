"""The whole load test on one machine, on loopback: test-only secrets in a
fresh folder, the identity provider, `wow-forever-coach ui` with the MCP (multi-user,
SQLite store), the sampler, the seeder, then the driver. Everything stops at
the end; the folder keeps the server's log, results.json and report.md.

    uv run python tools/loadtest/run_local.py --accounts 5 --alts 0 --roster-offset 4 --levels 2,3,5 \
        --duration 30 --out DIR

A small run checks the tool, not the server's capacity: the laptop isn't
the 7 GiB pod. The staging run is tools/loadtest/k8s (README there).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable
UI, MCP, IDP, SAMPLER = 18080, 18090, 19000, 19465
# --rebuild-during: account 1's last events kept back from the seed and sent
# a share per pass once the callers settled (a rebuild under their calls).
HOLD = 600
UPLOAD_HOLD = 1200  # the uploads workload's held-back events (drive.py --hold)


def wait(url: str, timeout: float = 300) -> None:
    import httpx2

    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if httpx2.get(url, timeout=3).status_code < 500:
                return
        except Exception:  # noqa: BLE001 - not up yet
            pass
        time.sleep(1)
    sys.exit(f"{url} never answered")


def server_env(out: Path, n_accounts: int) -> tuple[dict, Path]:
    """Test-only secrets in out/secrets, the friends list for accounts 1..n,
    and `wow-forever-coach ui`'s environment on loopback: multi-user behind the
    login proxy, the SQLite store, the MCP with OAuth through idp.py.
    Returns (env, secrets folder)."""
    sec = out / "secrets"
    sec.mkdir(exist_ok=True)
    for name, value in (("proxy", secrets.token_urlsafe(32)), ("oidc", secrets.token_urlsafe(32)),
                        ("signing", secrets.token_hex(32)),
                        ("zogzog", base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode())):
        (sec / name).write_text(value)
        (sec / name).chmod(0o600)
    (out / "friends.json").write_text(subprocess.run(
        [PY, HERE / "seed.py", "friends", "--accounts", str(n_accounts)], check=True, capture_output=True,
        text=True).stdout)
    env = {**os.environ, "BIND": "127.0.0.1", "PORT": str(UI), "VIEW": "full", "AUTH": "proxy",
           "PROXY_SECRET_FILE": str(sec / "proxy"), "WOW_STATE_DIR": str(out / "state"),
           "WOW_OWNER_SUB": "loadtest-owner", "WOW_OWNER_SLUG": "ltowner",
           "WOW_FRIENDS_FILE": str(out / "friends.json"),
           "PUBLIC_URL": f"http://127.0.0.1:{UI}", "ZOGZOG_MASTER_KEY_FILE": str(sec / "zogzog"),
           "EVENTS_STORE": f"sqlite:{out / 'events'}", "ANALYSIS_STATE_DIR": str(out / "analysis"),
           "MCP_PUBLIC_URL": f"http://127.0.0.1:{MCP}/mcp", "MCP_PORT": str(MCP), "MCP_AUTH": "oauth",
           "OIDC_ISSUER": f"http://127.0.0.1:{IDP}", "OIDC_CLIENT_ID": "wow-loadtest",
           "OIDC_CLIENT_SECRET_FILE": str(sec / "oidc"), "MCP_SIGNING_KEY_FILE": str(sec / "signing"),
           "MCP_STATE_DIR": str(out / "mcp-state"), "MODEL3D": "off", "WOW_ITEMS": "off", "INGEST_DAILY_MB": "0"}
    return env, sec


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Run the MCP load test locally on loopback.")
    ap.add_argument("--accounts", type=int, default=5)
    ap.add_argument("--alts", type=int, default=1)
    ap.add_argument("--roster-offset", type=int, default=0, help="4 with --alts 0: the shortest histories")
    ap.add_argument("--levels", default="2,3,5")
    ap.add_argument("--duration", type=float, default=30)
    ap.add_argument("--cooldown", type=float, default=5)
    ap.add_argument("--limit-gib", type=float, default=7.0)
    ap.add_argument("--rebuild-during", action="store_true",
                    help="hold back account 1's last events and send a share of them once each pass "
                         "settled: the server rebuilds while the callers ask")
    ap.add_argument("--workloads", default="browse", help="drive.py's: browse, analytics, uploads")
    ap.add_argument("--repeats", type=int, default=1, help="drive.py's runs per level")
    ap.add_argument("--repeat", type=int, default=1,
                    help="drive the same server this many times: pass 1 cold, the others warm (OUT/pass-N)")
    ap.add_argument("--quiet-cpu", type=float, default=0.3, help="drive.py's: wait for a quiet server first (0: off)")
    ap.add_argument("--settle-first", type=int, default=0, help="drive.py's: settle only the first N accounts")
    ap.add_argument("--session-upload-s", type=float, default=300, help="drive.py's, for sessions")
    ap.add_argument("--session-call-s", type=float, default=1000, help="drive.py's, for sessions")
    ap.add_argument("--large", type=int, default=0, help="seed.py's: accounts 1..N get the long history")
    ap.add_argument("--histories", type=int, default=0, help="seed.py's: the long history's copies")
    ap.add_argument("--server-env", action="append", default=[], metavar="NAME=VALUE",
                    help="one more variable of the server's environment (e.g. WOW_BUILDERS=2)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    env, sec = server_env(out, a.accounts)
    env.update(dict(x.split("=", 1) for x in a.server_env))
    procs = []
    try:
        procs.append(subprocess.Popen([PY, HERE / "idp.py", "--issuer", env["OIDC_ISSUER"], "--port", str(IDP),
                                       "--client-secret-file", sec / "oidc"]))
        wait(f"{env['OIDC_ISSUER']}/healthz")
        log = (out / "server.log").open("w")
        ui = subprocess.Popen([PY, "-m", "wow_forever_coach", "ui"], env=env, stdout=log, stderr=subprocess.STDOUT)
        procs.append(ui)
        procs.append(subprocess.Popen([PY, HERE / "sampler.py", "--pid", str(ui.pid), "--port", str(SAMPLER)]))
        wait(f"http://127.0.0.1:{UI}/healthz")
        wait(f"http://127.0.0.1:{MCP}/.well-known/oauth-authorization-server")
        uploads = bool({"uploads", "sessions"} & set(a.workloads.split(",")))
        hold = UPLOAD_HOLD if uploads else HOLD if a.rebuild_during else 0
        t = time.monotonic()
        subprocess.run([PY, HERE / "seed.py", "seed", "--ui", f"http://127.0.0.1:{UI}", "--accounts",
                        str(a.accounts), "--alts", str(a.alts), "--roster-offset", str(a.roster_offset),
                        "--proxy-secret-file", sec / "proxy", "--hold", str(hold),
                        *(["--large", ",".join(str(i) for i in range(1, a.large + 1)),
                           "--histories", str(a.histories or 15)] if a.large else [])],
                       check=True)
        print(f"seed: {time.monotonic() - t:.0f} s", flush=True)
        passes = [out] if a.repeat <= 1 else [out / f"pass-{i}" for i in range(1, a.repeat + 1)]
        for k, dest in enumerate(passes):
            dest.mkdir(exist_ok=True)
            late = None
            drive = subprocess.Popen([PY, HERE / "drive.py", "--mcp-url", env["MCP_PUBLIC_URL"], "--issuer",
                                      env["OIDC_ISSUER"], "--accounts", str(a.accounts), "--levels", a.levels,
                                      "--duration", str(a.duration), "--cooldown", str(a.cooldown),
                                      "--limit-gib", str(a.limit_gib), "--sampler", f"http://127.0.0.1:{SAMPLER}",
                                      "--workloads", a.workloads, "--repeats", str(a.repeats),
                                      "--quiet-cpu", str(a.quiet_cpu), "--settle-first", str(a.settle_first),
                                      "--session-upload-s", str(a.session_upload_s),
                                      "--session-call-s", str(a.session_call_s),
                                      *(["--large", ",".join(str(i) for i in range(1, a.large + 1))]
                                        if a.large else []),
                                      *(["--ui", f"http://127.0.0.1:{UI}", "--proxy-secret-file", sec / "proxy",
                                         "--hold", str(hold), "--alts", str(a.alts), "--roster-offset",
                                         str(a.roster_offset)] if uploads else []),
                                      "--out", dest], stdout=subprocess.PIPE, text=True)
            for line in drive.stdout:
                print(line, end="", flush=True)
                settled = re.match(r"settle: (\d+)/(\d+) settled", line)
                if a.rebuild_during and late is None and settled and settled[1] == settled[2]:
                    # Everyone answered: the sweep starts after the cooldown, the upload lands in it.
                    late = threading.Thread(target=subprocess.run, args=([
                        PY, HERE / "seed.py", "seed", "--ui", f"http://127.0.0.1:{UI}", "--accounts", "1",
                        "--alts", str(a.alts), "--roster-offset", str(a.roster_offset), "--proxy-secret-file",
                        sec / "proxy", "--hold", str(HOLD), "--part", f"{k}/{len(passes)}"],),
                        kwargs={"check": True})
                    late.start()
            if drive.wait():
                raise subprocess.CalledProcessError(drive.returncode, "drive.py")
            if late is not None:
                late.join()
    finally:
        for p in reversed(procs):
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=20)
            except subprocess.TimeoutExpired:
                p.kill()
    for i, dest in enumerate(passes, 1):
        head = "cold" if i == 1 else "warm"
        tail = subprocess.run([PY, HERE / "tail_report.py", dest], capture_output=True, text=True)
        print(f"## Pass {i} ({head})\n\n{tail.stdout or tail.stderr}", flush=True)
    print(json.dumps({"report": str(out / "report.md")}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
