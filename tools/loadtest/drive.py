"""Drive the MCP over HTTP like N real clients and sweep the concurrency.

Each account logs in the way Claude's connector does: dynamic client
registration, /authorize with PKCE, FastMCP's consent page, the identity
provider (tools/loadtest/idp.py, which logs in the `lt_sub` the driver
names), the code exchange. Each then holds one MCP session (initialize,
mcp-session-id). For every level of the sweep, C workers call tools back to
back (no think time: C calls in flight at once) for a fixed time, each
worker rotating over its share of the accounts, tools drawn from MIX.

    uv run python tools/loadtest/drive.py --mcp-url http://127.0.0.1:8090/mcp \
        --accounts 50 --levels 5,10,15,20,30 --duration 120 \
        --sampler http://127.0.0.1:9465 --out loadtest-out [--map PUBLIC=ACTUAL ...]

--map rewrites a public address (the MCP_PUBLIC_URL's origin, the issuer)
to where the driver reaches it, keeping the public Host header: the server
accepts http only on 127.0.0.1, so in Kubernetes the public addresses are
loopback ones and the driver goes through the Service.

Writes <out>/results.json (every call, every sample) and <out>/report.md.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import random
import re
import secrets
import sys
import threading
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import accounts  # noqa: E402
import report  # noqa: E402

# The tool mix. The brief's list: the live call counts (the `mcp_call` log
# lines, docs/self-host/monitoring.md) weren't readable when this was
# written, so the weights are an estimate; --mix replaces them.
MIX = {"character_summary": 20, "next_moves": 15, "gear": 12, "kb_search": 12, "plan_session": 10,
       "professions": 10, "prices": 8, "dungeons": 8, "analysis_brief": 5}
KB_QUERIES = ("best zone to level at 30", "where to train mining", "Scarlet Monastery quests",
              "how to get a mount", "warrior talents for levelling", "Blackfathom Deeps loot",
              "what does the Favor vendor sell", "fastest way to make gold")
REDIRECT = "http://127.0.0.1:53999/callback"
PROTO = "2025-06-18"
OK_OUTCOMES = ("ok", "tool_error")  # a tool's own refusal is an answer, not a failure of the server


def args_for(tool: str, rng: random.Random) -> dict:
    if tool == "kb_search":
        return {"query": rng.choice(KB_QUERIES)}
    if tool == "plan_session":
        return {"hours": rng.choice((1, 2, 3))}
    return {}


class Net:
    """One account's HTTP client, with the public-to-actual address map."""

    def __init__(self, maps: dict[str, str], timeout: float):
        import httpx2

        self.maps = maps
        self.http = httpx2.Client(follow_redirects=False, timeout=timeout)

    def _to(self, url: str) -> tuple[str, dict]:
        for public, actual in self.maps.items():
            if url.startswith(public):
                return actual + url[len(public):], {"Host": urllib.parse.urlsplit(public).netloc}
        return url, {}

    def get(self, url: str, **kw):
        u, h = self._to(url)
        return self.http.get(u, headers={**h, **kw.pop("headers", {})}, **kw)

    def post(self, url: str, **kw):
        u, h = self._to(url)
        return self.http.post(u, headers={**h, **kw.pop("headers", {})}, **kw)


def message(r, want_id: int) -> dict:
    """The JSON-RPC answer with id `want_id`, from JSON or an SSE stream."""
    if r.headers.get("content-type", "").startswith("text/event-stream"):
        for line in r.text.splitlines():
            if line.startswith("data:"):
                m = json.loads(line[5:].strip())
                if m.get("id") == want_id:
                    return m
        return {}
    return r.json()


class Account:
    def __init__(self, i: int, mcp_url: str, issuer: str, maps: dict[str, str], timeout: float):
        self.i, self.sub, self.mcp_url, self.issuer = i, accounts.sub(i), mcp_url, issuer.rstrip("/")
        p = urllib.parse.urlsplit(mcp_url)
        self.base = f"{p.scheme}://{p.netloc}"
        self.net = Net(maps, timeout)
        self.token = ""
        self.session = ""
        self.next_id = 1
        self.lock = threading.Lock()

    def login(self) -> None:
        r = self.net.post(f"{self.base}/register", json={
            "redirect_uris": [REDIRECT], "token_endpoint_auth_method": "none", "client_name": "wow-loadtest",
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]})
        if r.status_code not in (200, 201):
            raise RuntimeError(f"{self.sub}: register {r.status_code} {r.text[:200]}")
        client_id = r.json()["client_id"]
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        q = {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "code_challenge": challenge,
             "code_challenge_method": "S256", "state": secrets.token_urlsafe(8), "resource": self.mcp_url,
             "scope": "openid"}
        url = f"{self.base}/authorize?" + urllib.parse.urlencode(q)
        r = self.net.get(url)
        code = None
        for _ in range(12):
            if r.status_code == 200 and "csrf_token" in r.text:  # FastMCP's consent page
                fields = dict(re.findall(r'name="(txn_id|csrf_token)" value="([^"]*)"', r.text))
                r = self.net.post(f"{self.base}/consent", data={**fields, "submit": "true", "action": "approve"})
                continue
            if r.status_code in (302, 303, 307):
                loc = urllib.parse.urljoin(url, r.headers["location"])
                if loc.startswith(REDIRECT):
                    code = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(loc).query)).get("code")
                    break
                if loc.startswith(self.issuer + "/authorize"):
                    loc += "&" + urllib.parse.urlencode({"lt_sub": self.sub})
                url = loc
                r = self.net.get(loc)
                continue
            break
        if not code:
            raise RuntimeError(f"{self.sub}: login stopped at {r.status_code} {r.text[:200]}")
        r = self.net.post(f"{self.base}/token", data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT, "client_id": client_id,
            "code_verifier": verifier, "resource": self.mcp_url})
        if r.status_code != 200:
            raise RuntimeError(f"{self.sub}: token {r.status_code} {r.text[:200]}")
        self.token = r.json()["access_token"]

    def _headers(self) -> dict:
        h = {"Authorization": f"Bearer {self.token}", "Accept": "application/json, text/event-stream",
             "Content-Type": "application/json"}
        if self.session:
            h.update({"mcp-session-id": self.session, "mcp-protocol-version": PROTO})
        return h

    def open_session(self) -> None:
        self.session = ""
        r = self.net.post(self.mcp_url, headers=self._headers(), json={
            "jsonrpc": "2.0", "id": 0, "method": "initialize",
            "params": {"protocolVersion": PROTO, "capabilities": {}, "clientInfo": {"name": "wow-loadtest",
                                                                                    "version": "1"}}})
        if r.status_code != 200:
            raise RuntimeError(f"{self.sub}: initialize {r.status_code} {r.text[:200]}")
        self.session = r.headers.get("mcp-session-id", "")
        self.net.post(self.mcp_url, headers=self._headers(),
                      json={"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, tool: str, arguments: dict) -> tuple[str, int]:
        """(outcome, answer bytes): ok, tool_error, rpc_error, http_<code> or transport."""
        outcome, size, _ = self.answer(tool, arguments)
        return outcome, size

    def answer(self, tool: str, arguments: dict) -> tuple[str, int, dict | None]:
        """call's outcome and size, and the JSON-RPC result when there is one."""
        with self.lock:
            rid = self.next_id
            self.next_id += 1
        body = {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
        try:
            r = self.net.post(self.mcp_url, headers=self._headers(), json=body)
            if r.status_code in (401, 404):  # token or session gone (a restart): log in again once
                self.login()
                self.open_session()
                r = self.net.post(self.mcp_url, headers=self._headers(), json=body)
        except Exception as e:  # noqa: BLE001 - a reset, a timeout: the call failed
            return f"transport:{type(e).__name__}", 0, None
        if r.status_code != 200:
            return f"http_{r.status_code}", len(r.content), None
        try:
            m = message(r, rid)
        except ValueError:
            return "rpc_error", len(r.content), None
        if "error" in m or "result" not in m:
            return "rpc_error", len(r.content), None
        res = m["result"]
        if res.get("isError"):
            # The server's own "answer still building, retry" (AnswerBuildingError, after its 55 s wait):
            # the person got no answer, so it counts as failed, unlike a tool's refusal.
            if "retry_after_seconds" in (res.get("_meta") or {}) or "Try again in" in json.dumps(res.get("content")):
                return "building", len(r.content), res
            return "tool_error", len(r.content), res
        return "ok", len(r.content), res


class Sampler(threading.Thread):
    def __init__(self, url: str | None, every: float = 1.0):
        super().__init__(daemon=True)
        self.url, self.every, self.samples, self.stop_ = url, every, [], threading.Event()

    def run(self):
        if not self.url:
            return
        import httpx2

        with httpx2.Client(timeout=5) as c:
            while not self.stop_.is_set():
                try:
                    r = c.get(self.url.rstrip("/") + "/sample")
                    s = r.json()
                    s.setdefault("t", time.time())
                    self.samples.append(s)
                except Exception as e:  # noqa: BLE001 - the server's pod restarting
                    self.samples.append({"t": time.time(), "error": type(e).__name__})
                self.stop_.wait(self.every)


def run_level(accts: list[Account], conc: int, duration: float, mix: dict[str, int], seed: int,
              label: str, calls_per_worker: int | None = None) -> dict:
    tools_, weights = list(mix), list(mix.values())
    out: list[dict] = []
    lock = threading.Lock()
    t0 = time.time()
    end = time.monotonic() + duration

    def worker(w: int):
        rng = random.Random(seed * 1000 + w)
        # Worker w takes accounts w, w+C, w+2C...; with more workers than
        # accounts, some accounts have two calls in flight.
        mine = accts[w::conc] if conc <= len(accts) else [accts[w % len(accts)]]
        k = 0
        while (time.monotonic() < end) if calls_per_worker is None else (k < calls_per_worker):
            a = mine[k % len(mine)]
            tool = "character_summary" if calls_per_worker is not None else rng.choices(tools_, weights)[0]
            s = time.time()
            outcome, size = a.call(tool, args_for(tool, rng))
            with lock:
                out.append({"level": label, "worker": w, "account": a.i, "tool": tool, "start": s,
                            "seconds": time.time() - s, "outcome": outcome, "bytes": size})
            k += 1

    threads = [threading.Thread(target=worker, args=(w,), daemon=True) for w in range(conc)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return {"label": label, "concurrency": conc, "start": t0, "end": time.time(), "calls": out}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="MCP load test: concurrency sweep over synthetic accounts.")
    ap.add_argument("--mcp-url", required=True, help="the MCP_PUBLIC_URL the server was given")
    ap.add_argument("--issuer", required=True, help="the OIDC_ISSUER the server was given (tools/loadtest/idp.py)")
    ap.add_argument("--map", action="append", default=[], metavar="PUBLIC=ACTUAL")
    ap.add_argument("--accounts", type=int, default=50)
    ap.add_argument("--levels", default="5,10,15,20,30")
    ap.add_argument("--duration", type=float, default=120, help="seconds per level")
    ap.add_argument("--cooldown", type=float, default=10, help="seconds idle between levels")
    ap.add_argument("--no-warmup", action="store_true", help="skip the settle phase (every account answers once)")
    ap.add_argument("--settle-timeout", type=float, default=6 * 3600, help="seconds the settle phase may take")
    ap.add_argument("--settle-pause", type=float, default=5,
                    help="seconds between settle rounds (a refusal answers at once: no pause was 40-75 calls/s)")
    ap.add_argument("--mix", help='JSON {"tool": weight} replacing the default mix')
    ap.add_argument("--sampler", help="tools/loadtest/sampler.py's URL")
    ap.add_argument("--limit-gib", type=float, default=7.0, help="the server container's memory limit")
    ap.add_argument("--timeout", type=float, default=180, help="seconds a call may take before it counts as failed")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--print-report", action="store_true", help="also print report.md at the end")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    maps = dict(m.split("=", 1) for m in a.map)
    mix = json.loads(a.mix) if a.mix else MIX
    levels = [int(x) for x in a.levels.split(",") if x.strip()]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    t = time.monotonic()
    accts = [Account(i, a.mcp_url, a.issuer, maps, a.timeout) for i in range(1, a.accounts + 1)]
    for acc in accts:
        acc.login()
        acc.open_session()
    print(f"{len(accts)} accounts logged in, one MCP session each, {time.monotonic() - t:.1f} s", flush=True)

    sampler = Sampler(a.sampler)
    sampler.start()
    runs = []
    if not a.no_warmup:
        # Settle first: after an upload the server rebuilds each person's prepared answers, and calls
        # wait on that ("building"). The sweep measures the steady state, so every account's
        # character_summary must answer before it starts. Recorded as "warmup", outside the verdict.
        end = time.monotonic() + a.settle_timeout
        pending = list(accts)
        while pending:
            conc = min(levels[0], len(pending))
            r = run_level(pending, conc, 0, mix, a.seed, "warmup", calls_per_worker=-(-len(pending) // conc))
            runs.append(r)
            print(report.level_line(r, sampler.samples), flush=True)
            done = {c["account"] for c in r["calls"] if c["outcome"] == "ok"}
            pending = [acc for acc in pending if acc.i not in done]
            print(f"settle: {len(accts) - len(pending)}/{len(accts)} settled", flush=True)
            if pending and time.monotonic() > end:
                sys.exit(f"accounts {[acc.i for acc in pending]} never answered within --settle-timeout")
            if pending:
                time.sleep(a.settle_pause)
        time.sleep(a.cooldown)
    for c in levels:
        r = run_level(accts, c, a.duration, mix, a.seed + c, str(c))
        runs.append(r)
        print(report.level_line(r, sampler.samples), flush=True)
        time.sleep(a.cooldown)
    sampler.stop_.set()
    sampler.join(timeout=5)
    meta = {"accounts": len(accts), "levels": levels, "duration": a.duration, "mix": mix,
            "limit_bytes": int(a.limit_gib * 2**30), "mcp_url": a.mcp_url, "sampler": bool(a.sampler)}
    (out / "results.json").write_text(json.dumps({"meta": meta, "runs": runs, "samples": sampler.samples}))
    (out / "report.md").write_text(report.render(meta, runs, sampler.samples))
    print(f"wrote {out / 'results.json'} and {out / 'report.md'}", flush=True)
    if a.print_report:  # a Job's files go with its pod: the log keeps the report
        print("\n" + (out / "report.md").read_text(), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
