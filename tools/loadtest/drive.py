"""Drive the MCP over HTTP like N real people and sweep how many are active.

Each account logs in the way Claude's connector does: dynamic client
registration, /authorize with PKCE, FastMCP's consent page, the identity
provider (tools/loadtest/idp.py, which logs in the `lt_sub` the driver
names), the code exchange. Each then holds one MCP session (initialize,
mcp-session-id). A level is N distinct accounts active at once, each with
one call in flight at a time and --think seconds between calls, for a fixed
time. Per workload (WORKLOADS, sam-dumont/wow-mcp#825):

  browse     the prepared answers (warm): accounts 1..N
  analytics  fresh query_metric and play_sql (arguments no earlier call
             sent), analysis_brief: account 1 plus N - 1 accounts no
             analytics call touched yet, so each level starts cold
  uploads    browse's readers while accounts 1..N upload their held-back
             events: one every --upload-every seconds (the publish
             interval) and all of them at once halfway (the burst)
  sessions   people playing, not a sweep (the capacity plan's think-time
             profile): N accounts online out of --accounts, each one
             uploading every --session-upload-s (the shipper's 300 s),
             making one MCP call of the browse mix every ~--session-call-s
             (random, 1,000 s by default: 6.8 calls a day over a 2 h
             session) and opening the private page once (run_sessions).
             The others are logged in and idle: the server's own market
             pass and daily rebuild are their only load. --duration is
             the session's length.

Every answer is judged (judge): a transport error, a timeout, a non-200, a
JSON-RPC error, an isError answer (a refusal of this valid workload
included), an `error` or `refused` in a successful payload, an error inside
it (a partial answer), another account's character, a value that disagrees
with the same question's earlier answer on the same data, and an answer
still on the old data --fresh-s after an upload's acknowledgement all fail
the call. Missing telemetry (sampler gaps, cgroup fields, answers without
as_of) is flagged in the report.

    uv run python tools/loadtest/drive.py --mcp-url http://127.0.0.1:8090/mcp \
        --issuer http://127.0.0.1:9000 --accounts 52 --levels 1,2,4,8,15 --duration 180 \
        --workloads browse,analytics,uploads --repeats 2 \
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

# The tool mixes. The live call counts (the `mcp_call` log lines,
# docs/mcp.md) weren't readable when this was written, so
# the weights are an estimate; --mix replaces browse's.
BROWSE = {"character_summary": 20, "next_moves": 15, "gear": 12, "kb_search": 12, "plan_session": 10,
          "professions": 10, "prices": 8, "dungeons": 8}
ANALYTICS = {"query_metric": 45, "play_sql": 45, "analysis_brief": 10}
WORKLOADS = {"browse": BROWSE, "analytics": ANALYTICS, "uploads": BROWSE, "sessions": BROWSE}
MIX = BROWSE
GROUPS = ("zone", "level", "hour")
KB_QUERIES = ("best zone to level at 30", "where to train mining", "Scarlet Monastery quests",
              "how to get a mount", "warrior talents for levelling", "Blackfathom Deeps loot",
              "what does the Favor vendor sell", "fastest way to make gold")
REDIRECT = "http://127.0.0.1:53999/callback"
PROTO = "2025-06-18"
OK_OUTCOMES = ("ok", "tool_error")  # a tool's own refusal is an answer, not a failure of the server


def args_for(tool: str, rng: random.Random, char: str | None = None) -> dict:
    """A valid call. query_metric and play_sql are fresh: the limit (above
    any row count the grouping gives) and the probe literal differ call to
    call, so no answer comes from a cache of the same text; `key` (dropped
    before sending) names what must give the same answer on the same data."""
    if tool == "kb_search":
        return {"query": rng.choice(KB_QUERIES)}
    if tool == "plan_session":
        return {"hours": rng.choice((1, 2, 3))}
    if tool == "query_metric":
        g, lvl = rng.choice(GROUPS), rng.randint(1, 20)
        return {"char": char, "metrics": ["online_s", "active_s"], "group_by": [g],
                "where": [{"dimension": "level", "op": ">=", "value": lvl}], "limit": rng.randint(101, 500),
                "key": f"{g}>={lvl}"}
    if tool == "play_sql":
        lvl, probe = rng.randint(1, 20), rng.randrange(10**8, 10**9)
        return {"char": char, "query": f"SELECT count(*) AS n, sum(deaths) AS d, max(level) AS top, {probe} AS probe "
                                       f"FROM per_level WHERE level >= {lvl}", "key": f">={lvl}", "probe": probe}
    if tool == "analysis_brief":
        return {"char": char} if char else {}
    return {}


def sent(args: dict) -> dict:
    return {k: v for k, v in args.items() if k not in ("key", "probe")}


class Net:
    """One account's HTTP client, with the public-to-actual address map."""

    def __init__(self, maps: dict[str, str], timeout: float):
        import httpx2

        self.maps, self.timeout = maps, timeout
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


CLIENT_LOCK = threading.Lock()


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
        # What judge checks answers against (sam-dumont/wow-mcp#825): the character and data
        # the settle answer showed, each question's first answer per as_of,
        # an upload not yet seen in an answer (acknowledged at, as_of before).
        self.names = accounts.first_names(i)
        self.char: str | None = None
        self.as_of: str | None = None
        self.refs: dict = {}
        self.pending: tuple[float, str | None, list[dict]] | None = None
        self.touched = False  # an analytics call went out: its next ones are warm
        self.relogins = 0
        self.upload_auth: tuple[str, str] | None = None
        self.parts_sent = 0

    CLIENTS: dict[str, str] = {}  # one registered client per server, as one connector serves many people

    def login(self) -> None:
        # Registering per account (and again per lost session) filled the server's 100-client cap in the
        # staging run of sam-dumont/wow-mcp#825: production's connectors are a few clients shared by everyone.
        with CLIENT_LOCK:
            client_id = Account.CLIENTS.get(self.base)
            if client_id is None:
                r = self.net.post(f"{self.base}/register", json={
                    "redirect_uris": [REDIRECT], "token_endpoint_auth_method": "none", "client_name": "wow-loadtest",
                    "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]})
                if r.status_code not in (200, 201):
                    raise RuntimeError(f"{self.sub}: register {r.status_code} {r.text[:200]}")
                client_id = Account.CLIENTS[self.base] = r.json()["client_id"]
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
                self.relogins += 1
                self.login()
                self.open_session()
                r = self.net.post(self.mcp_url, headers=self._headers(), json=body)
        except Exception as e:  # noqa: BLE001 - a reset, a timeout: the call failed
            kind = type(e).__name__
            return ("timeout" if "Timeout" in kind else f"transport:{kind}"), 0, None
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


def payload_of(res: dict | None):
    """A tool result's JSON: structuredContent, else its text parsed."""
    if not res:
        return None
    if isinstance(res.get("structuredContent"), dict):
        return res["structuredContent"]
    for c in res.get("content") or ():
        if c.get("type") == "text":
            try:
                return json.loads(c["text"])
            except (ValueError, TypeError):
                return None
    return None


def nested_error(v, path: str = "", depth: int = 0) -> str | None:
    """The path of an `error` inside the answer (a lane or a part that failed
    while the call succeeded), else None. Text other people wrote is skipped."""
    if depth > 6:
        return None
    if isinstance(v, dict):
        for k, x in v.items():
            if k in ("untrusted", "untrusted_reference_data"):
                continue
            if k == "error" and depth and x:
                return f"{path}.error"
            if (found := nested_error(x, f"{path}.{k}", depth + 1)) is not None:
                return found
    elif isinstance(v, list):
        for j, x in enumerate(v[:200]):
            if (found := nested_error(x, f"{path}[{j}]", depth + 1)) is not None:
                return found
    return None


def judge(acct: Account, tool: str, args: dict, outcome: str, res: dict | None, start: float) -> tuple[str, str]:
    """(outcome, detail) of one answer, failed unless "ok" (report.failed).
    Also moves the account's baseline when an upload became visible."""
    if outcome != "ok":
        return outcome, ""
    out = payload_of(res)
    if not isinstance(out, dict):
        return "bad_payload", ""
    if "error" in out:
        return "payload_error", str(out["error"])[:160]
    if out.get("refused") or out.get("accepted") is False:
        return "refused", str(out.get("refused") or out.get("why"))[:160]
    if out.get("answers") == "incomplete" or (where := nested_error(out)):
        return "partial", out.get("answers") == "incomplete" and "answers incomplete" or where
    char = out.get("char")
    if isinstance(char, str) and (char.split("-", 1)[0] not in acct.names or (acct.char and char != acct.char)):
        return "wrong", f"char {char}, expected {acct.char}"
    as_of = out.get("as_of") if isinstance(out.get("as_of"), str) else None
    if tool == "character_summary":
        if not isinstance(out.get("level"), int):
            return "wrong", "no level"
        with acct.lock:
            pend = acct.pending
            if pend and as_of and as_of != pend[1]:
                # Visible: each upload whose newest event the answer's as_of reaches (any change, when
                # the times don't compare), timed from its own acknowledgement.
                at, left = when(as_of), []
                for rec in pend[2]:
                    newest = when(rec.get("newest"))
                    if at is None or newest is None or at >= newest:
                        rec.setdefault("visible_s", time.time() - rec["start"] - rec["ack_s"])
                    else:
                        left.append(rec)
                acct.as_of = as_of
                acct.pending = (left[0]["start"] + left[0]["ack_s"], as_of, left) if left else None
            elif pend and start > pend[0] + FRESH_S and as_of == pend[1]:
                return "stale", f"as_of {as_of} {start - pend[0]:.0f} s after the upload's acknowledgement"
    if tool == "play_sql":
        text = str(out.get("result") or "")
        if str(args["probe"]) not in text or not out.get("rows"):
            return "wrong", "the probe literal is not in the result"
        text = text.replace(str(args["probe"]), "PROBE")
    elif tool == "query_metric":
        text = f"{out.get('rows')}|{out.get('result')}"
    else:
        text = None
    if text is not None:
        ref = acct.refs.setdefault((tool, args["key"], as_of), text)
        if ref != text:
            return "wrong", f"{tool} {args['key']} differs from its first answer on the same data"
    if as_of is None and tool in AS_OF_TOOLS:
        return "ok", "no as_of"
    return "ok", ""


def when(t) -> float | None:
    """An ISO time as epoch seconds, to the second; None when it isn't one."""
    from datetime import UTC, datetime

    try:
        d = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    except ValueError:
        return None
    return float(int((d if d.tzinfo else d.replace(tzinfo=UTC)).timestamp()))


# The tools whose answers stand on the character's events, so carry as_of
# (wow_forever_coach.mcp.tools.call). Without it the freshness check is blind: flagged.
AS_OF_TOOLS = ("character_summary", "query_metric", "play_sql")
FRESH_S = 180.0  # report.BUDGETS["uploads"]["fresh_max"]: an upload is visible within this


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


class Health(threading.Thread):
    """/healthz every second with a 1 s timeout, the way the deployment's
    readiness probe asks it (sam-dumont/wow-mcp#825: it timed out while the builder ran, and
    each timeout took the pod out of the Service). `samples`: {"t", "s"}, s
    None for a timeout or a failed probe."""

    def __init__(self, ui: str | None, host: dict, every: float = 1.0, timeout: float = 1.0):
        super().__init__(daemon=True)
        self.url, self.host, self.every, self.timeout = (ui or "").rstrip("/"), host, every, timeout
        self.samples: list[dict] = []
        self.stop_ = threading.Event()

    def run(self):
        if not self.url:
            return
        import httpx2

        with httpx2.Client(timeout=self.timeout) as c:
            while not self.stop_.is_set():
                got = {"t": time.time()}
                for key, path in (("s", "/healthz"), ("live_s", "/livez")):  # /livez: no work, the process' own wait
                    t0 = time.monotonic()
                    try:
                        ok = c.get(self.url + path, headers=self.host).status_code == 200
                    except Exception:  # noqa: BLE001 - a timeout or a refused connection: a failed probe
                        ok = False
                    got[key] = time.monotonic() - t0 if ok else None
                self.samples.append(got)
                self.stop_.wait(max(0.0, self.every - (time.time() - got["t"])))


class Uploads:
    """The held-back events (seed.py --hold), sent a part at a time the way a
    friend's install posts them (seed.provision once, then POST /ingest)."""

    def __init__(self, a: argparse.Namespace, maps: dict[str, str]):
        import httpx2

        self.ui, self.host = a.ui.rstrip("/"), ({"Host": a.ui_host} if a.ui_host else {})
        self.secret = Path(a.proxy_secret_file).read_text().strip() if a.proxy_secret_file else ""
        self.a, self.http = a, httpx2.Client(timeout=a.timeout)
        self.held: dict[int, list[bytes]] = {}
        self.lock = threading.Lock()
        self.log: list[dict] = []

    def part(self, acct: Account) -> list[bytes]:
        a = self.a
        if acct.i not in self.held:
            # The held lines are the newest: the same with or without the long history's older copies.
            self.held[acct.i] = accounts.account_lines(acct.i, a.alts, a.end_day, a.roster_offset)[-a.hold:]
        held, k = self.held[acct.i], acct.parts_sent
        if k >= a.parts:
            return []
        return held[k * len(held) // a.parts:(k + 1) * len(held) // a.parts]

    def send(self, acct: Account, label: str, kind: str) -> None:
        import seed

        lines = self.part(acct)
        if not lines:
            return
        newest = max((json.loads(x).get("_time") or "" for x in lines if b'"char"' in x), default=None)
        rec = {"level": label, "account": acct.i, "kind": kind, "events": len(lines), "newest": newest,
               "start": time.time()}
        try:
            if acct.upload_auth is None:
                acct.upload_auth = seed.provision(self.http, self.ui, self.host, self.secret, acct.i)
            before = acct.as_of
            r = self.http.post(f"{self.ui}/ingest", content=b"\n".join(lines) + b"\n", auth=acct.upload_auth,
                               headers={**self.host, "Content-Type": "application/x-ndjson"})
            rec.update(status=r.status_code, ack_s=time.time() - rec["start"])
            if r.status_code == 200:
                with acct.lock:
                    acct.parts_sent += 1
                    if acct.pending is None:  # the earliest acknowledgement not yet seen: freshness counts from it
                        acct.pending = (time.time(), before, [rec])
                    else:
                        acct.pending[2].append(rec)
        except Exception as e:  # noqa: BLE001 - the upload failed: recorded, counted
            rec.update(status=f"transport:{type(e).__name__}", ack_s=time.time() - rec["start"])
        with self.lock:
            self.log.append(rec)


def run_level(accts: list[Account], workload: str, duration: float, seed: int, label: str, think: float = 0.0,
              mix: dict[str, int] | None = None, uploads: Uploads | None = None, upload_every: float = 0.0) -> dict:
    """Each account its own worker, one call in flight, `think` seconds
    between calls, for `duration`."""
    mix = mix or WORKLOADS[workload]
    tools_, weights = list(mix), list(mix.values())
    out: list[dict] = []
    lock = threading.Lock()
    inflight = {"now": 0, "max": 0, "area": 0.0, "t": time.monotonic()}
    t0 = time.time()
    end = time.monotonic() + duration
    stop = threading.Event()

    def tick(delta: int):
        with lock:
            now = time.monotonic()
            inflight["area"] += inflight["now"] * (now - inflight["t"])
            inflight["t"], inflight["now"] = now, inflight["now"] + delta
            inflight["max"] = max(inflight["max"], inflight["now"])

    def worker(w: int):
        rng = random.Random(seed * 1000 + w)
        a = accts[w]
        while time.monotonic() < end:
            tool = rng.choices(tools_, weights)[0]
            args = args_for(tool, rng, a.char)
            cold = tool in ANALYTICS and not a.touched
            if tool in ANALYTICS:
                a.touched = True
            s = time.time()
            tick(1)
            outcome, size, res = a.answer(tool, sent(args))
            tick(-1)
            verdict, detail = judge(a, tool, args, outcome, res, s)
            if verdict == "ok" and time.time() - s > a.net.timeout:
                # httpx's timeout is per read: a stream that keeps sending can outlast it. The person's client
                # gives up on the whole call.
                verdict, detail = "timeout", f"answered after {time.time() - s:.0f} s"
            with lock:
                out.append({"level": label, "worker": w, "account": a.i, "tool": tool, "start": s,
                            "seconds": time.time() - s, "outcome": verdict, "detail": detail, "bytes": size,
                            "cold": cold})
            if think:
                stop.wait(think)

    def uploader():
        # One account after another every upload_every seconds, all at once halfway (the burst).
        burst_at, j, nxt = time.monotonic() + duration / 2, 0, time.monotonic() + min(5.0, upload_every)
        burst = False
        while not stop.wait(0.5):
            now = time.monotonic()
            if now >= end:
                return
            if not burst and now >= burst_at:
                burst = True
                ths = [threading.Thread(target=uploads.send, args=(a, label, "burst")) for a in accts]
                for th in ths:
                    th.start()
                for th in ths:
                    th.join()
            if upload_every and now >= nxt:
                uploads.send(accts[j % len(accts)], label, "staggered")
                j, nxt = j + 1, nxt + upload_every

    threads = [threading.Thread(target=worker, args=(w,), daemon=True) for w in range(len(accts))]
    up = threading.Thread(target=uploader, daemon=True) if uploads is not None else None
    for th in threads:
        th.start()
    if up:
        up.start()
    for th in threads:
        th.join()
    stop.set()
    if up:
        up.join()
    t1 = time.time()
    tick(0)
    return {"label": label, "workload": workload, "concurrency": len(accts), "accounts": [a.i for a in accts],
            "think": think, "start": t0, "end": t1, "calls": out, "inflight_max": inflight["max"],
            "inflight_avg": inflight["area"] / max(1e-9, t1 - t0)}


# What the private page asks for when it opens (web/app.js): the page, then
# the first tab's answers for the character it shows.
PAGE = ("/api/config", "/api/chars")
# The character's tab as web/app.js asks it: every answer by `name`, the plan panel by `char` (ui.py).
PAGE_CHAR = (("/api/char", "name"), ("/api/overview", "name"), ("/api/fights", "name"), ("/api/talents", "name"),
             ("/api/timeline", "name"), ("/api/journal", "name"), ("/api/news", "name"), ("/api/plan", "char"))
PROBE_S = 15.0  # sessions: how often an account with an upload not yet seen asks character_summary


def open_page(acct: Account, uploads: Uploads) -> tuple[str, str]:
    """(outcome, detail) of opening the private page as the account's login
    proxy sends it: every request 200, else the first that wasn't."""
    who = {**uploads.host, "X-Forwarded-User": acct.sub, "X-Proxy-Auth": uploads.secret}
    paths = [("/", {"Accept": "text/html"}), *((p, {}) for p in PAGE),
             *((p + ("?" + urllib.parse.urlencode({k: acct.char}) if acct.char else ""), {}) for p, k in PAGE_CHAR)]
    for path, extra in paths:
        try:
            r = uploads.http.get(uploads.ui + path, headers={**who, **extra})
        except Exception as e:  # noqa: BLE001 - a reset, a timeout: the open failed
            return ("timeout" if "Timeout" in type(e).__name__ else f"transport:{type(e).__name__}"), path
        if r.status_code != 200:
            return ("building" if r.status_code == 503 else f"http_{r.status_code}"), path
    return "ok", ""


def run_sessions(accts: list[Account], duration: float, seed: int, label: str, uploads: Uploads,
                 upload_s: float, call_s: float, mix: dict[str, int] | None = None) -> dict:
    """The think-time profile: each account in `accts` online for
    `duration`. Per account, from a random start in its first upload
    interval: an upload every `upload_s`, one MCP call of the mix after an
    exponential wait of mean `call_s` (then again), the private page once
    in the session's first `upload_s`, and while an upload isn't seen yet
    a character_summary every PROBE_S (`probe`: when the upload showed,
    report's fresh_max). Each account's work is one thread, one thing at a
    time, as one person's shipper and assistant."""
    mix = mix or WORKLOADS["sessions"]
    tools_, weights = list(mix), list(mix.values())
    out: list[dict] = []
    lock = threading.Lock()
    inflight = {"now": 0, "max": 0, "area": 0.0, "t": time.monotonic()}
    t0, start = time.time(), time.monotonic()
    end = start + duration
    stop = threading.Event()

    def tick(delta: int):
        with lock:
            now = time.monotonic()
            inflight["area"] += inflight["now"] * (now - inflight["t"])
            inflight["t"], inflight["now"] = now, inflight["now"] + delta
            inflight["max"] = max(inflight["max"], inflight["now"])

    def record(a: Account, tool: str, s: float, verdict: str, detail: str, size: int = 0, probe: bool = False):
        with lock:
            out.append({"level": label, "worker": a.i, "account": a.i, "tool": tool, "start": s,
                        "seconds": time.time() - s, "outcome": verdict, "detail": detail, "bytes": size,
                        "cold": False, "probe": probe})

    def ask(a: Account, tool: str, args: dict, probe: bool = False):
        s = time.time()
        tick(1)
        outcome, size, res = a.answer(tool, sent(args))
        tick(-1)
        verdict, detail = judge(a, tool, args, outcome, res, s)
        if verdict == "ok" and time.time() - s > a.net.timeout:
            verdict, detail = "timeout", f"answered after {time.time() - s:.0f} s"
        record(a, tool, s, verdict, detail, size, probe)

    def person(w: int):
        rng = random.Random(seed * 1000 + w)
        a = accts[w]
        now = time.monotonic()
        nxt_up = now + rng.uniform(0, upload_s)
        nxt_call = now + rng.expovariate(1 / call_s)
        page_at = now + rng.uniform(0, upload_s)
        nxt_probe = None
        while True:
            now = time.monotonic()
            if now >= end:
                return
            if page_at is not None and now >= page_at:
                page_at, s = None, time.time()
                tick(1)
                verdict, detail = open_page(a, uploads)
                tick(-1)
                record(a, "dashboard", s, verdict, detail)
            elif now >= nxt_up:
                uploads.send(a, label, "session")
                nxt_up += upload_s
                nxt_probe = time.monotonic() + PROBE_S
            elif now >= nxt_call:
                tool = rng.choices(tools_, weights)[0]
                ask(a, tool, args_for(tool, rng, a.char))
                nxt_call = time.monotonic() + rng.expovariate(1 / call_s)
            elif nxt_probe is not None and now >= nxt_probe:
                if a.pending:
                    ask(a, "character_summary", {}, probe=True)
                    nxt_probe = time.monotonic() + PROBE_S
                else:
                    nxt_probe = None
            else:
                due = [t for t in (page_at, nxt_up, nxt_call, nxt_probe, end) if t is not None]
                stop.wait(max(0.05, min(due) - now))

    threads = [threading.Thread(target=person, args=(w,), daemon=True) for w in range(len(accts))]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    t1 = time.time()
    tick(0)
    return {"label": label, "workload": "sessions", "concurrency": len(accts), "accounts": [a.i for a in accts],
            "think": call_s, "start": t0, "end": t1, "calls": out, "inflight_max": inflight["max"],
            "inflight_avg": inflight["area"] / max(1e-9, t1 - t0), "upload_s": upload_s}


def settle(accts: list[Account], conc: int, timeout: float, pause: float, sampler: Sampler, runs: list) -> None:
    """Every account answers character_summary once before the sweep (after
    an upload the server rebuilds each person's prepared answers; the sweep
    measures the steady state). Its answer is the account's baseline:
    character, as_of. Recorded as "warmup", outside the verdict."""
    from concurrent.futures import ThreadPoolExecutor

    def one(acc: Account) -> dict:
        s = time.time()
        outcome, size, res = acc.answer("character_summary", {})
        out = payload_of(res) if outcome == "ok" else None
        if isinstance(out, dict) and isinstance(out.get("char"), str) and "error" not in out:
            acc.char, acc.as_of = out["char"], out.get("as_of")
        elif outcome == "ok":
            outcome = "bad_payload"
        return {"level": "warmup", "account": acc.i, "tool": "character_summary", "start": s,
                "seconds": time.time() - s, "outcome": outcome, "detail": "", "bytes": size, "cold": False}

    end = time.monotonic() + timeout
    pending = list(accts)
    while pending:
        r = {"label": "warmup", "workload": "settle", "concurrency": 0, "accounts": [], "think": 0,
             "start": time.time(), "inflight_max": conc, "inflight_avg": 0}
        with ThreadPoolExecutor(conc) as ex:
            r["calls"] = list(ex.map(one, pending))
        r["end"] = time.time()
        runs.append(r)
        print(report.level_line(r, sampler.samples), flush=True)
        pending = [acc for acc in pending if acc.char is None]
        print(f"settle: {len(accts) - len(pending)}/{len(accts)} settled", flush=True)
        if pending and time.monotonic() > end:
            sys.exit(f"accounts {[acc.i for acc in pending]} never answered within --settle-timeout")
        if pending:
            time.sleep(pause)
    wrong = [acc.i for acc in accts if acc.char.split("-", 1)[0] not in acc.names]
    if wrong:
        sys.exit(f"accounts {wrong} answered with another account's character")


def _s(x: float | None) -> str:
    return "never (timeout)" if x is None else f"{x:.0f} s"


def cores(sampler: Sampler, hold: float = 30) -> float | None:
    """The server's CPU, in cores, over the last `hold` seconds; None
    without two readings of the same process."""
    now = time.time()
    xs = [x for x in sampler.samples if x.get("t", 0) >= now - hold and "cpu_seconds" in x]
    if len(xs) >= hold / 2 and xs[0].get("pid") == xs[-1].get("pid") and xs[-1]["t"] > xs[0]["t"]:
        return (xs[-1]["cpu_seconds"] - xs[0]["cpu_seconds"]) / (xs[-1]["t"] - xs[0]["t"])
    return None


def quiet(sampler: Sampler, below: float, hold: float = 30, timeout: float = 120) -> float | None:
    """Seconds until the server's CPU stayed under `below` cores for `hold`
    seconds (rebuilds after a seed or an upload done: every level starts
    from the same state); None past `timeout` or without CPU readings. The
    cap is short on purpose: past it the level starts anyway and records the
    backlog it started with (cores()), instead of waiting a long rebuild out."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        c = cores(sampler, hold)
        if c is not None and c < below:
            return time.monotonic() - t0
        if c is None and not sampler.url:
            return None
        time.sleep(min(5.0, max(0.0, timeout - (time.monotonic() - t0))))
    return None


def plan_seconds(workloads: list[str], levels: list[int], repeats: int, duration: float) -> float:
    """The requested load: every level of every workload, each repeat."""
    return len(workloads) * len(levels) * repeats * duration


def drain(accts: list[Account], timeout: float = 600, every: float = 5) -> float | None:
    """After an uploads level: seconds until every upload shows in its
    account's character_summary (the rebuild queue drained), None past
    `timeout`."""
    t0 = time.monotonic()
    while any(a.pending for a in accts):
        if time.monotonic() - t0 > timeout:
            return None
        for a in [a for a in accts if a.pending]:
            s = time.time()
            outcome, _, res = a.answer("character_summary", {})
            judge(a, "character_summary", {}, outcome, res, s)
        time.sleep(every)
    return time.monotonic() - t0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="MCP load test: a sweep of active accounts per workload.")
    ap.add_argument("--mcp-url", required=True, help="the MCP_PUBLIC_URL the server was given")
    ap.add_argument("--issuer", required=True, help="the OIDC_ISSUER the server was given (tools/loadtest/idp.py)")
    ap.add_argument("--map", action="append", default=[], metavar="PUBLIC=ACTUAL")
    ap.add_argument("--accounts", type=int, default=52, help="accounts logged in (all seeded)")
    ap.add_argument("--levels", default="1,2,4,8,15", help="accounts active at once, per level")
    ap.add_argument("--workloads", default="browse", help=f"comma-separated, of {', '.join(WORKLOADS)}")
    ap.add_argument("--repeats", type=int, default=1, help="runs of each level; it passes when every run passes")
    ap.add_argument("--duration", type=float, default=120, help="seconds per level")
    ap.add_argument("--think", type=float, default=0, help="seconds an account waits between its calls")
    ap.add_argument("--cooldown", type=float, default=10, help="seconds idle between levels")
    ap.add_argument("--no-warmup", action="store_true", help="skip the settle phase (every account answers once)")
    ap.add_argument("--settle-first", type=int, default=0,
                    help="settle only the first N accounts (the online ones: the others' first builds still "
                         "queue when the level starts, as after a seed or a release)")
    ap.add_argument("--settle-timeout", type=float, default=6 * 3600, help="seconds the settle phase may take")
    ap.add_argument("--settle-pause", type=float, default=5,
                    help="seconds between settle rounds (a refusal answers at once: no pause was 40-75 calls/s)")
    ap.add_argument("--mix", help='JSON {"tool": weight} replacing the browse mix')
    ap.add_argument("--sampler", help="tools/loadtest/sampler.py's URL")
    ap.add_argument("--limit-gib", type=float, default=7.0,
                    help="the server container's memory limit, when the sampler can't read memory.max")
    ap.add_argument("--timeout", type=float, default=180, help="seconds a call may take before it counts as failed")
    ap.add_argument("--exclude", default="", help="accounts kept out of every level (e.g. the long history: a "
                                                 "typical-only sweep); still logged in and settled")
    ap.add_argument("--large", default="", help="accounts seeded with the long history (report's per-history split)")
    # The uploads workload: where to post, and the held-back events (the seed's --hold, --alts, ...).
    ap.add_argument("--ui", help="the ui's base URL (uploads)")
    ap.add_argument("--ui-host", help="Host header for --ui (the PUBLIC_URL's host:port)")
    ap.add_argument("--proxy-secret-file", help="the login proxy's secret (uploads provision like seed.py)")
    ap.add_argument("--hold", type=int, default=1200, help="events each account held back at the seed")
    ap.add_argument("--parts", type=int, default=100, help="the held events go in this many uploads")
    ap.add_argument("--upload-every", type=float, default=20, help="seconds between staggered uploads")
    ap.add_argument("--session-upload-s", type=float, default=300,
                    help="sessions: seconds between one online account's uploads (the shipper's interval)")
    ap.add_argument("--session-call-s", type=float, default=1000,
                    help="sessions: mean seconds between one online account's MCP calls")
    ap.add_argument("--alts", type=int, default=0)
    ap.add_argument("--roster-offset", type=int, default=0)
    ap.add_argument("--end-day", help="the seed's --end-day (the held lines must be the same)")
    ap.add_argument("--quiet-cpu", type=float, default=0.3,
                    help="before each level, wait until the server used under this many cores for 30 s (0: off)")
    ap.add_argument("--quiet-max", type=float, default=120,
                    help="seconds that wait may take; past it the level starts and reports the backlog (cores)")
    ap.add_argument("--deadline", type=float,
                    help="seconds the whole run may take, logins and settle included (default: the requested "
                         "load, workloads x levels x repeats x duration, plus 3,600); levels that would end "
                         "past it are skipped and the report is written")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--print-report", action="store_true", help="also print report.md at the end")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    maps = dict(m.split("=", 1) for m in a.map)
    if a.mix:
        WORKLOADS["browse"] = WORKLOADS["uploads"] = WORKLOADS["sessions"] = json.loads(a.mix)
    levels = [int(x) for x in a.levels.split(",") if x.strip()]
    workloads = [w for w in a.workloads.split(",") if w]
    if unknown := set(workloads) - set(WORKLOADS):
        sys.exit(f"unknown workloads {sorted(unknown)}")
    if max(levels) > a.accounts:
        sys.exit(f"level {max(levels)} needs that many accounts; --accounts {a.accounts}")
    if {"uploads", "sessions"} & set(workloads) and not (a.ui and a.proxy_secret_file):
        sys.exit("the uploads and sessions workloads need --ui and --proxy-secret-file")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    t = time.monotonic()
    load = plan_seconds(workloads, levels, a.repeats, a.duration)
    deadline = a.deadline if a.deadline is not None else load + 3600
    stop_at = t + deadline
    print(f"plan: {load:.0f} s of load ({len(workloads)} workload(s) x {len(levels)} level(s) x {a.repeats} "
          f"x {a.duration:.0f} s); at most {deadline:.0f} s wall ({deadline / 3600:.1f} h), ending by "
          f"{time.strftime('%H:%M UTC', time.gmtime(time.time() + deadline))}", flush=True)
    accts = [Account(i, a.mcp_url, a.issuer, maps, a.timeout) for i in range(1, a.accounts + 1)]
    for acc in accts:
        acc.login()
        acc.open_session()
    print(f"{len(accts)} accounts logged in, one MCP session each, {time.monotonic() - t:.1f} s", flush=True)

    sampler = Sampler(a.sampler)
    sampler.start()
    health = Health(a.ui, {"Host": a.ui_host} if a.ui_host else {})
    health.start()
    runs: list[dict] = []
    if not a.no_warmup:
        settle(accts[:a.settle_first] if a.settle_first else accts, min(4, len(accts)),
               min(a.settle_timeout, max(0.0, stop_at - time.monotonic())),
               a.settle_pause, sampler, runs)
        time.sleep(a.cooldown)
    uploads = Uploads(a, maps) if {"uploads", "sessions"} & set(workloads) else None
    limit = int(a.limit_gib * 2**30)
    # analytics: account 1 (the long history, when it has it) and accounts no analytics call touched yet.
    out_ = {int(x) for x in a.exclude.split(",") if x}
    pool = [x for x in accts if x.i not in out_]
    if max(levels) > len(pool):
        sys.exit(f"level {max(levels)} needs that many accounts; {len(pool)} left after --exclude")
    fresh = iter(pool[1:])
    sweep = {}
    for wl in workloads:
        sweep[wl] = {"passed": [], "failed": None, "stopped": False}
        for n in levels:
            ok_all, ran = True, 0
            for rep in range(1, a.repeats + 1):
                if time.monotonic() + a.duration > stop_at:
                    break  # this run would end past --deadline
                if wl == "analytics":
                    group = [pool[0]]
                    while len(group) < n and (x := next(fresh, None)) is not None:
                        group.append(x)
                    # Out of untouched accounts: warm ones (each call's `cold` says which).
                    group += [x for x in pool if x.touched and x not in group][:n - len(group)]
                else:
                    group = pool[:n]
                label = f"{wl}:{n}" + (f"#{rep}" if a.repeats > 1 else "")
                cap = min(a.quiet_max, max(0.0, stop_at - a.duration - time.monotonic()))
                waited = quiet(sampler, a.quiet_cpu, timeout=cap) if a.quiet_cpu and a.sampler else None
                backlog = cores(sampler) if a.sampler else None
                if a.quiet_cpu and a.sampler:
                    print(f"{label}: " + (f"server quiet after {_s(waited)}" if waited is not None else
                                          f"not quiet after {cap:.0f} s, starting with a backlog of "
                                          f"{'n/a' if backlog is None else f'{backlog:.2f}'} cores"), flush=True)
                if wl == "sessions":
                    r = run_sessions(group, a.duration, a.seed + 100 * n + rep, label, uploads,
                                     a.session_upload_s, a.session_call_s)
                else:
                    r = run_level(group, wl, a.duration, a.seed + 100 * n + rep, label, a.think,
                                  uploads=uploads if wl == "uploads" else None, upload_every=a.upload_every)
                r["large"] = [int(x) for x in a.large.split(",") if x]
                r["backlog_cores"] = backlog
                if a.quiet_cpu and a.sampler:
                    r["quiet_wait_s"] = waited  # None: the cap ran out, backlog_cores says how busy
                r["healthz"] = [h for h in health.samples if r["start"] <= h["t"] <= r["end"]]
                if wl in ("uploads", "sessions"):
                    r["drain_s"] = drain(group, timeout=min(600.0, max(0.0, stop_at - time.monotonic())))
                    r["uploads"] = [u for u in uploads.log if u["level"] == label]
                runs.append(r)
                lv = report.level_stats(r, sampler.samples)
                verdict = report.judge_level(lv, wl, report.limit_of(sampler.samples, limit))
                print(report.level_line(r, sampler.samples) + f" -> {'pass' if verdict['pass'] else 'FAIL'} "
                      + "; ".join(verdict["why"]), flush=True)
                ok_all, ran = ok_all and verdict["pass"], ran + 1
                time.sleep(a.cooldown)
            if not ok_all:
                # Stop raising this workload's load: the first level that failed is its ceiling.
                sweep[wl]["failed"], sweep[wl]["stopped"] = n, True
                break
            if ran < a.repeats:  # --deadline cut this level short: no verdict for it
                sweep[wl]["stopped"] = sweep[wl]["deadline"] = True
                break
            sweep[wl]["passed"].append(n)
    sampler.stop_.set()
    sampler.join(timeout=5)
    health.stop_.set()
    meta = {"accounts": len(accts), "levels": levels, "duration": a.duration, "workloads": workloads,
            "repeats": a.repeats, "think": a.think, "mixes": {w: WORKLOADS[w] for w in workloads},
            "mix": WORKLOADS["browse"], "limit_bytes": report.limit_of(sampler.samples, limit),
            "mcp_url": a.mcp_url, "sampler": bool(a.sampler), "timeout": a.timeout,
            "large": [int(x) for x in a.large.split(",") if x], "excluded": sorted(out_),
            "upload_every": a.upload_every, "session_upload_s": a.session_upload_s,
            "session_call_s": a.session_call_s,
            "relogins": sum(x.relogins for x in accts), "sweep": sweep, "deadline": deadline,
            "quiet_max": a.quiet_max, "wall_s": time.monotonic() - t}
    (out / "results.json").write_text(json.dumps({"meta": meta, "runs": runs, "samples": sampler.samples}))
    (out / "report.md").write_text(report.render(meta, runs, sampler.samples))
    print(f"wrote {out / 'results.json'} and {out / 'report.md'}", flush=True)
    if a.print_report:  # a Job's files go with its pod: the log keeps the report
        print("\n" + (out / "report.md").read_text(), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
