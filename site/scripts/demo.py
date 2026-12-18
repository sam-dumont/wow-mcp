"""The docs site's demo: nine invented characters' pages, built by the
product's own publisher, as plain files for a static host.

    uv run --frozen --extra publish python site/scripts/demo.py <VictoriaLogs URL> <out dir> [YYYY-MM-DD]

Run by site/scripts/build-demo.sh, which starts an empty, throwaway
VictoriaLogs and VictoriaMetrics and the picture renderer first, and passes
them as VM_URL, RENDER_URL and RENDER_TOKEN_FILE. Steps:

1. tools/fixtures/generate.py's demo roster (demo_roster): the events,
   shifted so the last session is on the given day (default: yesterday, UTC);
2. into VictoriaLogs through wow_forever_coach.ingest's screening, as /ingest would;
3. the Battle.net exporter's series for each character (demo_series:
   profile, look, equipment, talents, the Legacy achievement) into
   VictoriaMetrics, as vm-wow holds them;
4. the nine characters' models, gear and companions from the same read-only
   client store as the local demo (DEMO_3D_STORE);
5. wow_forever_coach.publish, as `wow-forever-coach publish --force`: item cards and their cached
   JPEGs, 3D files from the store and portraits from the renderer;
6. <out>/ the public bundle, <out>/zogzog/ the sealed one, <out>/friends/
   a page that opens it with the demo's key.

The demo's key is no secret: anyone may open the demo's friends' page, so it
is derived from a fixed string, never generated or stored.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "fixtures"))

import demo3d  # noqa: E402
import generate  # noqa: E402

from wow_forever_coach import ingest, publish  # noqa: E402

# The label keeps the name before 1.0.0: the demo's key, and so its links, stay the same.
DEMO_KEY = base64.urlsafe_b64encode(hashlib.sha256(b"wow-stats public demo").digest()).rstrip(b"=").decode()


def send(vl: str, rows: list[dict]) -> int:
    lines, bad = ingest.parse(generate.jsonl(rows))
    if bad:
        raise SystemExit(f"demo: {bad} events the ingest screen refuses")
    q = urllib.parse.urlencode({"_stream_fields": ingest.STREAM_FIELDS, "_time_field": "_time", "_msg_field": "_msg"})
    for i in range(0, len(lines), 5000):
        req = urllib.request.Request(f"{vl}/insert/jsonline?{q}", data=b"\n".join(lines[i:i + 5000]) + b"\n",
                                     method="POST", headers={"Content-Type": "application/stream+json"})
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 - the local store this script was given
            r.read()
    # VictoriaLogs makes new rows searchable within a second or so: wait for
    # all of them, so the publisher never reads half a history.
    for _ in range(60):
        body = urllib.parse.urlencode({"query": "* | stats count() as n"}).encode()
        with urllib.request.urlopen(f"{vl}/select/logsql/query", data=body, timeout=30) as r:  # noqa: S310
            got = int(json.loads(r.read().decode().splitlines()[0])["n"])
        if got >= len(lines):
            return got
        time.sleep(1)
    raise SystemExit(f"demo: VictoriaLogs holds {got} of {len(lines)} events after a minute")


def send_metrics(vm: str, series: list[dict], probe: str = "wow_character_talent_rank") -> int:
    """The exporter's series into VictoriaMetrics (/api/v1/import, a JSON
    line per series), then wait until a query sees the newest."""
    body = "".join(json.dumps(s, separators=(",", ":")) + "\n" for s in series).encode()
    req = urllib.request.Request(f"{vm}/api/v1/import", data=body, method="POST")
    with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 - the local store this script was given
        r.read()
    q = urllib.parse.urlencode({"query": f"count(last_over_time({probe}[1d]))"})
    for _ in range(60):
        # A forced flush: VictoriaMetrics makes rows searchable within seconds.
        with contextlib.suppress(OSError):
            urllib.request.urlopen(f"{vm}/internal/force_flush", timeout=10).read()  # noqa: S310
        with urllib.request.urlopen(f"{vm}/api/v1/query?{q}", timeout=30) as r:  # noqa: S310
            res = json.loads(r.read())["data"]["result"]
        if res and int(float(res[0]["value"][1])) > 0:
            return sum(len(s["values"]) for s in series)
        time.sleep(1)
    raise SystemExit("demo: VictoriaMetrics shows none of the Battle.net series after a minute")


def friends_page(key: str) -> bytes:
    # The friends' link with the key in its fragment, which never reaches a server.
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Dawnwatch friends' page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<script>location.replace("../zogzog/#{key}");</script></head>
<body><p><a href="../zogzog/#{key}">Open the friends' page</a></p></body></html>
""".encode()


class Clock:
    """Each stage's seconds, printed as it ends: the build says where its
    time went (CI's log, a laptop's terminal)."""

    def __init__(self) -> None:
        self.t0 = self.t = time.monotonic()

    def lap(self, stage: str) -> None:
        now = time.monotonic()
        print(f"demo: {stage}: {now - self.t:.1f} s (total {now - self.t0:.1f} s)", flush=True)
        self.t = now


def main(argv: list[str]) -> int:
    # Line by line into CI's log: through a pipe Python held these lines
    # back until the publisher's own log flushed them, and the log read as
    # if 370 s went before the events were sent (pages run of 2026-12-01).
    # They took 8 s on a laptop; the publisher took 197 of the 206.
    sys.stdout.reconfigure(line_buffering=True)
    # The demo shows item cards and their icons whoever builds it: the test
    # suite turns item tables off for its own process (tests/conftest.py),
    # and a build its fixture started inherited that, so the bundle had no
    # item card and no large icon (sam-dumont/wow-mcp#487).
    os.environ["WOW_ITEMS"] = "on"
    clock = Clock()
    vl, out = argv[0], Path(argv[1])
    end = argv[2] if len(argv) > 2 else (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    vm = os.environ.get("VM_URL", "").rstrip("/")
    with tempfile.TemporaryDirectory() as tmp:
        if os.environ.get("DEMO_3D_TEST_FIXTURES") == "1":
            import roster3d

            store = Path(tmp) / "test-assets"
            looks = {generate.DEMO: roster3d.write_store(store)["look"]}
        else:
            if not os.environ.get("DEMO_3D_STORE"):
                raise SystemExit("demo: provide a prepared DEMO_3D_STORE or run site/scripts/build-demo.sh")
            store = Path(os.environ["DEMO_3D_STORE"]).resolve()
            looks = demo3d.read_looks(store, with_icons=True)
        clock.lap("the roster's looks checked against the client store")
        rows = generate.demo_roster(end)
        clock.lap("the nine characters' events generated")
        n = send(vl, rows)
        print(f"demo: {n} events for nine characters, last session {end}")
        clock.lap("the events in VictoriaLogs")
        if vm:
            series = generate.demo_series(rows, time.time(), looks)
            clock.lap("the armory series generated")
            n = send_metrics(vm, series)
            print(f"demo: {n} simulated armory samples")
            clock.lap("the armory series in VictoriaMetrics")
        else:
            print("demo: no VM_URL, so no armory profiles, talents or looks")
        key_file = Path(tmp) / "zogzog.key"
        key_file.write_text(DEMO_KEY + "\n")
        # Catalogs and icons are shared process-wide. Local builds can reuse a warm cache.
        os.environ.setdefault("MODEL3D_CACHE_DIR", f"{tmp}/model3d")
        env = {**os.environ, "VL_URL": vl, "VL_ARCHIVE_URL": "", "VM_URL": vm, "PUBLISH_DIR": f"{tmp}/site",
               "ZOGZOG_KEY_FILE": str(key_file), "PLAUSIBLE_DOMAIN": "", "ANALYSIS_SHARE_URL": "",
               "HELP_KEY_FILE": "", "PUBLISH_PUSH_URL": "", "USERS_URL": "", "DEFAULT_CHAR": generate.DEMO,
               "MODEL3D": "on", "MODEL3D_ASSETS_DIR": str(store),
               # Every level's picture in this one build: the publisher's
               # budget is for a server that builds again in ten minutes.
               "RENDER_URL": os.environ.get("RENDER_URL", ""), "RENDER_BUDGET_S": "900"}
        if not env["RENDER_URL"]:
            print("demo: no RENDER_URL, so no picture: the paperdoll and each level show the 3D toggle")
        res = publish.publish(env, force=True)
        if not res.get("built"):
            raise SystemExit(f"demo: the publisher built nothing: {res}")
        clock.lap("the publisher's build")
        cur = Path(tmp) / "site" / "current"
        shutil.rmtree(out, ignore_errors=True)
        shutil.copytree(cur / "public", out)
        shutil.copytree(cur / "zogzog", out / "zogzog")
    (out / "friends").mkdir()
    (out / "friends" / "index.html").write_bytes(friends_page(DEMO_KEY))
    clock.lap("the bundles copied out")
    print(f"demo: {sum(1 for _ in out.rglob('*'))} files in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
