"""Local replay: uv run python -m tools.loadtest.rebuild_perf
[uploads|answers|first_ask|prices|house_prices|price_history|dungeons].

Uploads time Prebuilt.check after seeding the full fixture, then after each
of four one-position uploads. Prices time the planner starting from an
already-read auction house (5,000 items x 30 days). Run each case in a fresh
process per revision. Dungeons adds 14 older copies of the Recorder and
fight history and times the cold panel under the normal DuckDB budget.
Compare the output hashes as well as the wall times. Answers (#821) builds
the dashboard with the MCP's answers too, then makes one write of each
kind (a position, a fight, a gear change, a late position, a delete, a
write whose rows aren't known) and says, per answer, whether the build
worked it out again or kept it, its own wall and CPU seconds, whether its
body changed and which of its recorded inputs moved; at the end it checks
every answer against a forced full rebuild in a fresh App. House prices
times the MCP's stored `prices` answers (no item: the whole house, one per
character and one for the account) over a house the size of production's
(55,000 items, about 385,000 item-days), for several accounts in a row,
each with its own read of the same scans (one per build); --profile prints
the run's top functions by cumulative time. First ask times the lazy set
as the server keeps it: after each write (--kinds position, fight, gear),
the check, the MCP's roster and each --tools answer's first request, with
--lines the wall time of each source line on the way (LineSampler), the
store reads each made and its answer's sha256; --house adds a house of
--items items of the character's own scans. Price history refreshes
--accounts price history stores together (each App's, after one check)
over 29 days of a house of --items items (a side house and its neutral
one), the first account's own scans 90% of the house, the second's 5%,
the others none, and prints each store's phases and the sha256 of what it
keeps.
"""

import argparse
import contextlib
import cProfile
import hashlib
import json
import os
import pstats
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import time_machine

from tests import degraded
from tools.answer_review.stack import peak_rss_mb
from tools.loadtest import sampler
from wowstats import ahshared, eventstore, ingest, stores, ui
from wowstats.analysis import copies
from wowstats.logsql import fmt_time
from wowstats.plan import facts
from wowstats.stores import parse_t


def report(label: str, elapsed: float, answer: dict) -> None:
    digest = hashlib.sha256(json.dumps(answer, sort_keys=True).encode()).hexdigest()
    print(f"{label}: {elapsed:.3f}s, {len(answer)} results, sha256 {digest}", flush=True)


def app_for(tmp: str, loc: str) -> ui.App:
    app = ui.App({"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "EVENTS_STORE": loc,
                  "VM_URL": "", "MODEL3D": "off", "DEFAULT_CHAR": degraded.CHAR, "HOME": tmp,
                  "ANALYSIS_STATE_DIR": f"{tmp}/state", "WOW_ITEMS": "off"})
    app.prebuilt.lazy = False  # the whole set's build is what this measures
    return app


def seed(store, rows: list[dict], histories: int) -> int:
    n = store.append(0, rows)
    for i in range(1, histories):
        offset = timedelta(days=i * 90)
        extra = [dict(r, _time=(parse_t(r["_time"]) - offset).isoformat(), source_id=f"{r['source_id']}:history{i}")
                 for r in rows if r.get("source_id") and r.get("feed") in ("wow-fight", "wow-recorder")]
        n += store.append(0, extra)
    return n


def uploads(histories: int = 1, updates: int = 4) -> None:
    rows = degraded.rows_for("full")
    now = degraded.now()
    template = next(r for r in reversed(rows) if r.get("char") == degraded.CHAR and
                    r.get("feed") == "wow-recorder" and r.get("kind") == "pos")
    with (tempfile.TemporaryDirectory() as tmp, time_machine.travel(now, tick=False),
          patch.dict(os.environ, ANALYSIS_STATE_DIR=f"{tmp}/state", WOW_STATE_DIR=f"{tmp}/state")):
        loc = f"sqlite:{tmp}/events"
        store = eventstore.get(loc)
        seed(store, rows, histories)
        app = app_for(tmp, loc)
        for i in range(updates + 1):
            if i:
                event = dict(template, source_id=f"rec:study:9000:{i}", _time=fmt_time(now - timedelta(minutes=4 - i)))
                lines, bad = ingest.parse(json.dumps(event).encode())
                if bad or store.append(0, lines) != 1:
                    raise RuntimeError(f"fixture upload {i} failed")
            start = time.perf_counter()
            why = app.prebuilt.check()
            elapsed = time.perf_counter() - start
            if not why or not app.prebuilt.answers or app.prebuilt.failed:
                raise RuntimeError(f"incomplete build: {why}, {app.prebuilt.failed}")
            report(f"{i} {why}", elapsed, app.prebuilt.answers)
            group_peak = sampler.read(os.getpid()).get("cgroup_peak") if sampler.PROC.is_dir() else None
            group = f", cgroup peak {group_peak / 2**20:.0f} MiB" if group_peak is not None else ""
            print(f"Process peak {peak_rss_mb()} MiB{group}", flush=True)
            pack = app.prebuilt.answers[f"facts:{degraded.CHAR}"]["pack"]
            errors = {lane["id"]: lane["error"] for lane in pack["lanes"] if lane.get("error")}
            if errors:
                raise RuntimeError(f"incomplete analysis lanes: {errors}")


class PerAnswer:
    """Each answer a build works out (App.cached on the builder's thread):
    its own wall and thread CPU seconds, the answers it asked for inside
    counted to themselves."""

    def __init__(self, app, profile: tuple[str, ...] = ()):
        self.app, self.real, self.took, self.stack = app, app.cached, {}, []
        self.profile = profile
        app.cached = self.cached

    def cached(self, key, fn):
        building = getattr(self.app._building, "answers", None)
        if building is None or key in building:
            return self.real(key, fn)
        t0, c0 = time.perf_counter(), time.thread_time()
        self.stack.append([0.0, 0.0])
        prof = None
        if self.profile and any(p in key for p in self.profile):
            import cProfile

            prof = cProfile.Profile()
            prof.enable()
        try:
            return self.real(key, fn)
        finally:
            if prof is not None:
                import io
                import pstats

                prof.disable()
                out = io.StringIO()
                st = pstats.Stats(prof, stream=out)
                st.sort_stats("cumulative").print_stats(90)
                st.sort_stats("tottime").print_stats(50)
                print(f"profile {key}:\n{out.getvalue()}", flush=True)
            inner = self.stack.pop()
            wall, cpu = time.perf_counter() - t0, time.thread_time() - c0
            self.took[key] = (round(wall - inner[0], 4), round(cpu - inner[1], 4))
            if self.stack:
                self.stack[-1][0] += wall
                self.stack[-1][1] += cpu


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def differences(a, b, path: str = "", out: list | None = None, cap: int = 12) -> list[dict]:
    """Where two answers differ: up to `cap` JSON paths, each with both values cut to 160 characters."""
    out = [] if out is None else out
    if len(out) >= cap:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if a.get(k, ...) != b.get(k, ...):
                differences(a.get(k, "<missing>"), b.get(k, "<missing>"), f"{path}.{k}", out, cap)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            if x != y:
                differences(x, y, f"{path}[{i}]", out, cap)
    elif a != b:
        cut = lambda v: json.dumps(v, sort_keys=True, default=str)[:160]  # noqa: E731
        out.append({"path": path or ".", "kept": cut(a), "full": cut(b)})
    return out


def moved_inputs(pb, key: str) -> list[str]:
    """The recorded inputs of `key` a write since its build moved (Prebuilt._moved, one token at a time)."""
    return [tok for tok, dig in (pb.deps.get(key) or {}).items() if pb._moved({tok: dig}, {})]


def work_done() -> dict:
    """The process's walks and mirrors so far: the copy builds that started
    from the last one (#765) next to all of them."""
    from wowstats.analysis import duck, prep

    return {"copy_builds": copies.STATS["builds"], "walks_taken": prep.STATS.get("walk_taken"),
            "walks_kept": prep.STATS.get("walk_kept"), "mirrors": duck.STATS["mirrors"],
            "mirrors_since": duck.STATS.get("mirrors_since")}


def build_report(app, label: str, before: dict | None, why: dict | None = None,
                 profile: tuple[str, ...] = ()) -> dict:
    """One Prebuilt.check, timed per answer, as JSON lines: one per answer
    (`answer`), then the build's (`call`, the summary perf_summary reads).
    `profile`: answer key prefixes to run under cProfile (their top 40
    functions by cumulative time, and every input they recorded)."""
    per = PerAnswer(app, profile)
    start, cpu = time.perf_counter(), time.process_time()
    try:
        reason = app.prebuilt.check()
    finally:
        app.cached = per.real
    wall, cpu = time.perf_counter() - start, time.process_time() - cpu
    answers = app.prebuilt.answers or {}
    if not reason or not answers or app.prebuilt.failed:
        raise RuntimeError(f"incomplete build: {reason}, {app.prebuilt.failed}")
    hashes = {k: digest(v) for k, v in answers.items()}
    changed = {k for k in hashes if before is None or before.get(k) != hashes[k]}
    for k in sorted(hashes):
        w, c = per.took.get(k, (None, None))
        print(json.dumps({"answer": k, "update": label, "recomputed": k in per.took, "changed": k in changed,
                          "wall_s": w, "cpu_s": c, "moved": (why or {}).get(k, [])[:6]}), flush=True)
    for k in sorted(hashes):
        if profile and k.startswith(profile):
            print(json.dumps({"deps": k, "update": label, "tokens": app.prebuilt.deps.get(k)}), flush=True)
    wasted = [per.took[k] for k in per.took if k not in changed]
    print(json.dumps({"call": f"{label} rebuild", "wall_s": round(wall, 4), "parent_cpu_s": round(cpu, 4),
                      "why": reason, "answers": len(answers), "recomputed": len(per.took),
                      "reused": len(answers) - len(per.took), "changed": len(changed),
                      "recomputed_unchanged": len(wasted),
                      "recomputed_unchanged_wall_s": round(sum(w for w, _ in wasted), 4),
                      "recomputed_unchanged_cpu_s": round(sum(c for _, c in wasted), 4),
                      "peak_rss_mib": peak_rss_mb(), "sha256": digest(answers), **work_done()}), flush=True)
    return hashes


def account_fixture(i: int) -> tuple[list[dict], str, datetime]:
    """Load-test account i (tools/loadtest/accounts.py): its main and one alt
    of the demo roster, renamed, as #825's typical accounts are. Returns the
    rows, the main's name and "now", an hour after the newest row."""
    from tools.loadtest import accounts

    rows = [json.loads(line) for line in accounts.account_lines(i, alts=1)]
    _, chars = accounts.roster(None)
    main = accounts.names(i, chars)[chars[(i - 1) % len(chars)]]
    return rows, main, max(parse_t(r["_time"]) for r in rows) + timedelta(hours=1)


def answers_case(histories: int, kinds: list[str], profile: tuple[str, ...] = (),
                 account: int | None = None) -> None:
    from wowstats.analysis import copies

    if account is None:
        rows, char, now = degraded.rows_for("full"), degraded.CHAR, degraded.now()
    else:
        rows, char, now = account_fixture(account)
    print(json.dumps({"fixture": f"account {account}" if account else "demo", "char": char,
                      "events": len(rows) + (histories - 1) * sum(
                          1 for r in rows if r.get("source_id") and r.get("feed") in ("wow-fight", "wow-recorder"))}),
          flush=True)
    last = {}
    for r in rows:
        if r.get("char") == char:
            last[(r["feed"], r.get("kind"))] = r
    with (tempfile.TemporaryDirectory() as tmp, time_machine.travel(now, tick=False),
          patch.dict(os.environ, ANALYSIS_STATE_DIR=f"{tmp}/state", WOW_STATE_DIR=f"{tmp}/state")):
        loc = f"sqlite:{tmp}/events"
        store = eventstore.get(loc)
        seed(store, rows, histories)
        oldest = min(parse_t(r["_time"]) for r in rows) - timedelta(days=(histories - 1) * 90)
        del rows
        app = mcp_app(tmp, loc, f"{tmp}/state", char)
        hashes = build_report(app, "cold", None)
        for i, kind in enumerate(kinds, 1):
            at = fmt_time(now - timedelta(minutes=30 - i))
            if kind == "delete":
                store.delete(0, before=oldest + timedelta(days=1))  # the oldest day of the history
            elif kind == "unknown":
                eventstore.changed(loc, 0, None)
            else:
                feed, k, when = {"position": ("wow-recorder", "pos", at), "fight": ("wow-fight", None, at),
                                 "gear": ("wow-gear", None, at),
                                 "late": ("wow-recorder", "pos", fmt_time(now - timedelta(days=40)))}[kind]
                if (feed, k) not in last:
                    raise SystemExit(f"--kinds {kind}: {char} has no {feed} row to copy")
                event = dict(last[(feed, k)], source_id=f"perf:{kind}:{i}", _time=when)
                lines, bad = ingest.parse(json.dumps(event).encode())
                if bad or store.append(0, lines) != 1:
                    raise RuntimeError(f"fixture write {kind} failed")
            why = {k: moved_inputs(app.prebuilt, k) for k in (app.prebuilt.answers or {})}
            hashes = build_report(app, f"{i} {kind}", hashes, why, profile if i == 1 else ())
        # The reference: every answer worked out again from nothing, its own state folder.
        copies.clear()
        full = mcp_app(tmp, loc, f"{tmp}/full", char)
        ref = build_report(full, "forced full rebuild", None)
        off = sorted(k for k in set(ref) | set(hashes) if ref.get(k) != hashes.get(k))
        for k in off:
            a, b = (app.prebuilt.answers or {}).get(k), (full.prebuilt.answers or {}).get(k)
            print(json.dumps({"mismatch": k, "differences": differences(a, b)}, default=str), flush=True)
        print(json.dumps({"call": "parity with the forced full rebuild", "wall_s": 0, "answers": len(ref),
                          "mismatched": off, "sha256": digest(sorted(off))}), flush=True)
        lazy_parity(tmp, loc, char, full)
        # What a serving process reads when the builds run in their own (prebuilt.Mirror): the set's
        # file, written answer by answer through the uploads above, against the same reference.
        from wowstats import answertable

        served = answertable.Table(app.prebuilt.table().path).document() or {}
        kept = {k: digest(v) for k, v in (served.get("answers") or {}).items()}
        off = sorted(k for k in set(ref) | set(kept) if ref.get(k) != kept.get(k))
        print(json.dumps({"call": "parity of the served set's file", "wall_s": 0, "answers": len(kept),
                          "mismatched": off, "sha256": digest(sorted(off))}), flush=True)


def mcp_app(tmp: str, loc: str, state: str, char: str = degraded.CHAR, lazy: bool = False) -> ui.App:
    """The dashboard with the MCP's stored answers (live_perf's App, no listener); `lazy`: the
    set as the server keeps it (prebuilt.Prebuilt.lazy), else built whole."""
    app = ui.App({"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "PORT": "0", "EVENTS_STORE": loc,
                  "DEFAULT_CHAR": char, "MCP_AUTH": "none", "MCP_PORT": "0", "MODEL3D": "off",
                  "ANALYSIS_STATE_DIR": state, "HOME": tmp, "VM_URL": "", "WOW_ITEMS": "off"})
    app.prebuilt.lazy = lazy
    return app


def lazy_parity(tmp: str, loc: str, char: str, full) -> None:
    """Every answer of the forced full rebuild `full`, worked out one by one
    on request in a lazy set (Prebuilt.work_out, by ui.call_of), compared:
    the lazy set must say exactly what the whole build says. Each first
    request's seconds too."""
    app = mcp_app(tmp, loc, f"{tmp}/lazy", char, lazy=True)
    start = time.perf_counter()
    app.prebuilt.check()
    check_s = time.perf_counter() - start
    took = []
    ref = {k: digest(v) for k, v in (full.prebuilt.answers or {}).items()}
    for k in sorted(ref):
        call = ui.call_of(k)
        if call is None or k in (app.prebuilt.answers or {}):
            continue
        t0 = time.perf_counter()
        app.prebuilt.work_out(k, call, None)
        took.append(time.perf_counter() - t0)
    got = {k: digest(v) for k, v in (app.prebuilt.answers or {}).items()}
    off = sorted(k for k in ref if ref.get(k) != got.get(k))
    for k in off:
        a, b = (app.prebuilt.answers or {}).get(k), full.prebuilt.answers.get(k)
        print(json.dumps({"mismatch": k, "differences": differences(a, b)}, default=str), flush=True)
    took.sort()
    q = (lambda f: round(took[min(len(took) - 1, int(f * len(took)))], 4)) if took else (lambda f: None)  # noqa: E731
    print(json.dumps({"call": "parity of the lazy set with the forced full rebuild", "wall_s": round(check_s, 4),
                      "answers": len(ref), "asked": len(took), "first_request_p50_s": q(0.5),
                      "first_request_p95_s": q(0.95), "first_request_max_s": round(took[-1], 4) if took else None,
                      "mismatched": off, "sha256": digest(sorted(off))}), flush=True)


class LineSampler:
    """Line-level wall time of one thread: every `every` s, the thread's
    stack (sys._current_frames); each line on it counts once per sample
    (inclusive), the innermost one also as its own (self). No dependency,
    a few percent of overhead at 5 ms."""

    def __init__(self, ident: int, every: float = 0.005):
        self.ident, self.every, self.n = ident, every, 0
        self.incl: dict[str, int] = {}
        self.own: dict[str, int] = {}
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join()

    def _run(self) -> None:
        import sys

        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        while not self._stop.wait(self.every):
            f = sys._current_frames().get(self.ident)
            if f is None:
                continue
            self.n += 1
            seen, first = set(), True
            while f is not None:
                where = f"{os.path.relpath(f.f_code.co_filename, root)}:{f.f_lineno} {f.f_code.co_name}"
                if first:
                    self.own[where] = self.own.get(where, 0) + 1
                    first = False
                if where not in seen and "site-packages" not in where and "/lib/python" not in where:
                    seen.add(where)
                    self.incl[where] = self.incl.get(where, 0) + 1
                f = f.f_back

    def report(self, label: str, top: int = 400) -> None:
        s = self.every
        print(json.dumps({"lines": label, "samples": self.n, "every_s": s,
                          "inclusive_s": [[w, round(c * s, 2)] for w, c in
                                          sorted(self.incl.items(), key=lambda kv: -kv[1])[:top]],
                          "self_s": [[w, round(c * s, 2)] for w, c in
                                     sorted(self.own.items(), key=lambda kv: -kv[1])[:120]]}), flush=True)


def house_events(char: str, items: int, now: datetime) -> list[dict]:
    """A production-sized house of `char`'s own Auctionator scans (wow-prices events): `items` items on
    the demo's Alliance house, 1 to 13 scan days each over the last 26 days, as house_rows' rows."""
    rows = []
    for i in range(1, items + 1):
        for day in range(i % 13 + 1):
            t = now - timedelta(days=day * 2, hours=i % 7 + 1)
            d = t.date().isoformat()
            rows.append({"_time": fmt_time(t), "char": char, "component": "wow", "feed": "wow-prices",
                         "layer": "app", "item_id": str(100000 + i), "item_key": str(100000 + i),
                         "item_name": f"Bench Item {i}", "price_copper": str(100 + (i * 37 + day * 11) % 90_000),
                         "price_high_copper": str(200 + (i * 53 + day * 7) % 120_000),
                         "available": str(1 + (i + day) % 40), "scan_day": d, "realm": "Dawnwatch",
                         "faction": "Alliance", "source_id": f"bench:{i}:{d}"})
    return rows


def first_ask(histories: int, account: int | None, kinds: list[str], tools_: tuple[str, ...], lines: bool,
              house_items: int = 0) -> None:
    """The lazy set as the server keeps it: a cold check, the page and the
    asked MCP answers worked out (a builder that served the person before),
    then per write: the check, and each asked answer's first request after
    it, timed, with its line-level wall time (LineSampler) when `lines`."""
    if account is None:
        rows, char, now = degraded.rows_for("full"), degraded.CHAR, degraded.now()
    else:
        rows, char, now = account_fixture(account)
    last = {}
    for r in rows:
        if r.get("char") == char:
            last[(r["feed"], r.get("kind") if r["feed"] == "wow-recorder" else None)] = r
    with (tempfile.TemporaryDirectory() as tmp, time_machine.travel(now, tick=False),
          patch.dict(os.environ, ANALYSIS_STATE_DIR=f"{tmp}/state", WOW_STATE_DIR=f"{tmp}/state")):
        loc = f"sqlite:{tmp}/events"
        store = eventstore.get(loc)
        n = seed(store, rows, histories)
        if house_items:
            n += store.append(0, house_events(char, house_items, now))
        print(json.dumps({"fixture": f"account {account}" if account else "demo", "char": char, "events": n}),
              flush=True)
        del rows
        app = mcp_app(tmp, loc, f"{tmp}/state", char, lazy=True)
        app.prebuilt.check()
        keys = [f"mcp:[null,\"\"]:{t}:{char}" for t in tools_]

        if lines:  # each table's comparison in the mirror (duck._same_rows), for the line profile
            from wowstats.analysis import duck

            real_same, took = duck._same_rows, {}

            def timed_same(db, t, cols, n, top):
                t0 = time.perf_counter()
                try:
                    return real_same(db, t, cols, n, top)
                finally:
                    took[t] = round(time.perf_counter() - t0 + took.get(t, 0), 3)

            duck._same_rows = timed_same

        def ask(key: str, label: str, sample: bool) -> float:
            if lines:
                took.clear()
            reads = []
            real_read = stores.Store.vl_direct

            def counted(self, query, *a, **k):
                reads.append(query)
                return real_read(self, query, *a, **k)

            stores.Store.vl_direct = counted
            t0, c0 = time.perf_counter(), time.thread_time()
            if sample:
                with LineSampler(threading.get_ident()) as ls:
                    app.prebuilt.work_out(key, ui.call_of(key), None)
            else:
                app.prebuilt.work_out(key, ui.call_of(key), None)
            wall, cpu = time.perf_counter() - t0, time.thread_time() - c0
            stores.Store.vl_direct = real_read
            print(json.dumps({"call": f"{label} first {key.split(':')[2]}", "wall_s": round(wall, 3),
                              "cpu_s": round(cpu, 3), "store_reads": len(reads), "reads": [q[:160] for q in reads],
                              "peak_rss_mib": peak_rss_mb(),
                              "sha256": digest((app.prebuilt.answers or {}).get(key)), **work_done()}), flush=True)
            if sample:
                ls.report(f"{label} {key}")
                print(json.dumps({"same_rows_s": dict(sorted(took.items(), key=lambda kv: -kv[1]))}), flush=True)
            return wall

        for k in keys:
            ask(k, "cold", False)
        for k in ("char", "overview"):
            call = ui.call_of(f"{k}:{char}")
            if call:
                with contextlib.suppress(Exception):
                    app.prebuilt.work_out(f"{k}:{char}", call, None)
        for i, kind in enumerate(kinds, 1):
            at = fmt_time(now - timedelta(minutes=30 - i))
            feed, k, when = {"position": ("wow-recorder", "pos", at), "fight": ("wow-fight", None, at),
                             "gear": ("wow-gear", None, at)}[kind]
            event = dict(last[(feed, k)], source_id=f"perf:{kind}:{i}", _time=when)
            parsed, bad = ingest.parse(json.dumps(event).encode())
            if bad or store.append(0, parsed) != 1:
                raise RuntimeError(f"fixture write {kind} failed")
            t0 = time.perf_counter()
            app.prebuilt.check()
            print(json.dumps({"call": f"{i} {kind} check", "wall_s": round(time.perf_counter() - t0, 3)}), flush=True)
            ask('mcp:[null,""]:roster', f"{i} {kind}", False)  # the MCP's roster, asked before the tool
            for key in keys:
                ask(key, f"{i} {kind}", lines)


def dungeons(histories: int) -> None:
    rows = degraded.rows_for("full")
    with tempfile.TemporaryDirectory() as tmp, time_machine.travel(degraded.now(), tick=False):
        loc = f"sqlite:{tmp}/events"
        store = eventstore.get(loc)
        n = seed(store, rows, histories)
        app = app_for(tmp, loc)
        start = time.perf_counter()
        answer = app.dungeons(degraded.CHAR)
        elapsed = time.perf_counter() - start
        if not answer.get("available"):
            raise RuntimeError("dungeon panel unavailable")
        report(f"dungeons over {n} events", elapsed, answer)
        print(f"Resident DuckDB copies after the panel: {sum(cp.memory() for cp in copies.live()) / 2**20:.1f} MiB")


def prices() -> None:
    rows = []
    for day in range(30):
        t = datetime(2026, 12, 1, tzinfo=UTC) - timedelta(days=day)
        stamp = t.isoformat()
        for i in range(1, 5001):
            rows.append({"item_key": str(i), "item_id": str(i), "scan_day": stamp[:10], "name": f"Item {i}",
                         "lo": str(i + len(stamp) + t.day), "hi": str(i + 5000), "t": stamp,
                         "ruleset": "", "faction": ""})
    rows = ahshared.compact(rows)
    with patch.object(ahshared, "price_rows", return_value=rows):
        for i in range(4):
            start = time.perf_counter()
            answer = facts.prices(None)
            report(f"price read {i}", time.perf_counter() - start, answer)


def house_rows(items: int, sides: tuple[str, ...] = ("Alliance", "Horde")) -> list[dict]:
    """price_rows' rows (ahshared.PRICE_AGG) of one ruleset's houses: `items`
    items on the first side, 1 to 13 scan days each (7 on average), a tenth
    as many on the others."""
    words = ("Copper", "Linen", "Iron", "Mageweave", "Elixir", "Silk", "Thorium", "Wool", "Potion", "Scroll",
             "Leather", "Gem", "Ore", "Bar", "Cloth", "Dust", "Essence")
    now = datetime(2026, 12, 14, 12, tzinfo=UTC)
    rows = []
    for n, faction in enumerate(sides):
        for i in range(1, (items if not n else items // 10) + 1):
            for day in range(i % 13 + 1):
                t = now - timedelta(days=day * 2, hours=i % 7)
                rows.append({"item_key": str(i), "scan_day": t.date().isoformat(), "ruleset": "PvE",
                             "faction": faction, "lo": str(100 + (i * 37 + day * 11) % 90_000),
                             "hi": str(200 + (i * 53 + day * 7) % 120_000), "av": str(1 + (i + day) % 40),
                             "name": f"{words[i % len(words)]} {words[(i // 17) % len(words)]} {i}",
                             "item_id": str(i), "t": t.isoformat().replace("+00:00", "Z")})
    return rows


def house_prices(accounts: int, chars: int, items: int, profile: bool) -> None:
    """The MCP's stored `prices` answers of `accounts` accounts in a row,
    each a fresh read of the same house (a build's price_rows), `chars`
    characters each plus the account's answer (char "")."""
    from wowstats.mcp import reads, tools

    raw = house_rows(items)
    print(f"house: {len({r['item_key'] for r in raw if r['faction'] == 'Alliance'})} items, {len(raw)} item-days",
          flush=True)
    read = {}
    prof = cProfile.Profile() if profile else None
    answers, total = [], 0.0
    with (time_machine.travel(datetime(2026, 12, 14, 18, tzinfo=UTC), tick=False),
          patch.object(ahshared, "price_rows", lambda *a, **k: read["rows"]),
          patch.object(ahshared, "latest_scan", lambda *a, **k: "2026-12-14T12:00:00Z/1"),
          patch.object(ahshared, "character_house", lambda own, char: ("PvE", "Alliance")),
          patch.object(reads, "resolve_char", lambda ctx, args: (args.get("char") or "").strip() or ctx.default_char)):
        for n in range(accounts):
            read["rows"] = ahshared.compact(raw)  # each build reads the scans again
            names = [f"Char{n}x{c}" for c in range(chars)]
            ctx = tools.Ctx(store=SimpleNamespace(events=SimpleNamespace(vl_url="bench", account_id=n + 1,
                                                                          stream=f"account:{n + 1}")),
                            default_char=names[0], env={ahshared.ENV: "sqlite:/bench"})
            start = time.perf_counter()
            if prof:
                prof.enable()
            for c in ["", *names]:
                answers.append(tools.t_prices(ctx, {"char": c} if c else {}))
            if prof:
                prof.disable()
            took = time.perf_counter() - start
            total += took
            print(json.dumps({"call": f"account {n + 1}: {chars + 1} prices calls", "wall_s": round(took, 3),
                              "sha256": digest(answers[-chars - 1:])}), flush=True)
    print(json.dumps({"call": "house prices, every account", "wall_s": round(total, 3), "answers": len(answers),
                      "peak_rss_mb": peak_rss_mb(), "sha256": digest(answers)}), flush=True)
    if prof:
        pstats.Stats(prof).sort_stats("cumulative").print_stats(30)


def price_history(accounts: int, items: int) -> None:
    """Price history stores of `accounts` accounts refreshing together over 29 scan days of one ruleset's
    side house (`items` items, each on sale 5 to 25 days; a fifth also in ForeverDB's neutral read)."""
    import random
    import re

    from wowstats import pricehistory

    days = [(datetime(2026, 11, 20, tzinfo=UTC) + timedelta(days=i)).date().isoformat() for i in range(29)]
    rnd = random.Random(7)
    side: dict[str, list] = {d: [] for d in days}
    neutral: dict[str, list] = {d: [] for d in days}
    for i in range(1, items + 1):
        for k in sorted(rnd.sample(range(29), rnd.randint(5, 25))):
            d, lo = days[k], 100 + (i * 37 + k * 11) % 90_000
            side[d].append({"item_key": str(i), "lo": str(lo), **({"hi": str(lo * 2)} if i % 3 else {}),
                            "av": str(1 + (i + k) % 40), **({"name": f"Item {i}"} if i % 11 else {}),
                            **({"item_id": str(i)} if i % 13 else {}), "t": f"{d}T{i % 20:02d}:00:00Z",
                            "price_from": "auctionator"})
            if i % 5 == 0:
                neutral[d].append({"item_key": str(i), "lo": str(lo + k % 2), "hi": str(lo * 3),
                                   "av": str(1 + i % 9), "name": f"Item {i}", "item_id": str(i),
                                   "t": f"{d}T23:00:00Z", "price_from": "foreverdb"})

    def scan_day(query):
        return re.search(r'scan_day:="?([\d-]+)', query).group(1)

    class Scans:
        def __init__(self, n: int, share: float):
            self.stream, self.n, self.share = f"account:{n}", n, share

        def vl_direct(self, query, keys=(), ops=None, limit=0, start=None, end=None):
            if "max(_time) as t, count() as n" in query:
                return [{"t": days[-1], "n": self.n}]
            if "stats by (scan_day)" in query:
                return [{"scan_day": d, "n": 1} for d in days]
            if "scan_day:=" not in query:
                return []
            if self.stream == "shared":
                d = scan_day(query)
                ruleset, faction = re.search(r'ruleset:="([^"]+)" faction:="([^"]+)"', query).groups()
                return [{"scan_day": d, "ruleset": ruleset, "faction": faction, **r}
                        for r in (neutral if faction == ahshared.NEUTRAL else side)[d]]
            d = scan_day(query)
            out = []
            for r in side[d]:
                if int(r["item_key"]) % 100 < self.share * 100:
                    r = {k: v for k, v in r.items() if k != "price_from"}
                    if int(r["item_key"]) % 7 == 0:
                        r["lo"] = str(int(r["lo"]) + 1)  # an own scan a copper apart: the lower one wins
                    out.append({"scan_day": d, "realm": "PvE", "faction": "Alliance", "house_from": "auctionator",
                                **r})
            return out

    def digest_of(st) -> str:
        h = hashlib.sha256()
        for k in sorted(st.points):
            h.update(repr((k, st.names[k], sorted((x, a.tobytes()) for x, a in st.points[k].items()))).encode())
        return h.hexdigest()

    shared = Scans(0, 0)
    shared.stream = "shared"
    owns = [Scans(n + 1, (0.9, 0.05)[n] if n < 2 else 0.0) for n in range(accounts)]
    stores_ = [pricehistory.Store() for _ in owns]
    with (patch.object(ahshared, "store", lambda loc: shared),
          patch.object(ahshared, "homes", lambda own: {("PvE", "Alliance")})):
        t0, c0 = time.perf_counter(), time.process_time()
        runs = [threading.Thread(target=st._read, args=(o, "bench", "mark"))
                for st, o in zip(stores_, owns, strict=True)]
        for t in runs:
            t.start()
        for t in runs:
            t.join()
    print(json.dumps({"call": "price history refresh, every account", "items": items,
                      "item_days": sum(len(v) for v in side.values()), "wall_s": round(time.perf_counter() - t0, 2),
                      "cpu_s": round(time.process_time() - c0, 2)}), flush=True)
    for n, st in enumerate(stores_):
        print(json.dumps({"account": n + 1, **st.size()["phases"], "sha256": digest_of(st)}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=["uploads", "answers", "first_ask", "prices", "house_prices", "price_history",
                                           "dungeons"],
                        default="uploads", nargs="?")
    parser.add_argument("--kinds", default="position,fight,gear,late,delete,unknown",
                        help="answers: the writes, in order (position, fight, gear, late, delete, unknown)")
    parser.add_argument("--profile", default="",
                        help="answers: comma-separated answer key prefixes to profile in the first write's build; "
                             "house_prices: any value profiles the run")
    parser.add_argument("--histories", type=int, help="Recorder histories (uploads defaults to 1, dungeons to 15)")
    parser.add_argument("--account", type=int,
                        help="answers: seed load-test account N (its main and one alt of the demo roster, as "
                             "#825's typical accounts) instead of the demo character; 5 is the median main")
    parser.add_argument("--tools", default="character_summary",
                        help="first_ask: the MCP answers asked after each write, comma-separated")
    parser.add_argument("--lines", action="store_true", help="first_ask: line-level wall time of each first request")
    parser.add_argument("--house", action="store_true",
                        help="first_ask: add a house of --items items of the character's own scans")
    parser.add_argument("--accounts", type=int, default=3,
                        help="house_prices: accounts built in a row; price_history: stores refreshing together")
    parser.add_argument("--chars", type=int, default=7, help="house_prices: characters per account")
    parser.add_argument("--items", type=int, default=55_000, help="house_prices, price_history: items in the house")
    parser.add_argument("--updates", type=int, default=4, choices=range(5), help="one-event updates after seeding")
    args = parser.parse_args()
    if args.histories is not None and args.histories < 1:
        parser.error("--histories must be positive")
    os.environ.update(WOW_BUILD_WORKERS="0", WOW_ITEMS="off")
    threading.current_thread().name = "prebuilt"
    if args.case == "uploads":
        uploads(args.histories or 1, args.updates)
    elif args.case == "answers":
        answers_case(args.histories or 1, [k for k in args.kinds.split(",") if k],
                     tuple(p for p in args.profile.split(",") if p), args.account)
    elif args.case == "first_ask":
        first_ask(args.histories or 1, args.account, [k for k in (args.kinds or "position").split(",") if k],
                  tuple(t for t in args.tools.split(",") if t), args.lines, args.items if args.house else 0)
    elif args.case == "house_prices":
        house_prices(args.accounts, args.chars, args.items, bool(args.profile))
    elif args.case == "price_history":
        price_history(args.accounts, args.items)
    elif args.case == "dungeons":
        dungeons(args.histories or 15)
    else:
        prices()
