"""Seed N synthetic accounts into a running `wow-forever-coach ui` the way a friend's
install does: the login proxy names the person (AUTH=proxy, X-Forwarded-User
plus the proxy secret), /api/me/install-code hands out a code, the
installer (GET /install/<code>, as curl) carries the upload password, and
the events go through POST /ingest under it.

    uv run python tools/loadtest/seed.py friends --accounts 50 > friends.json
    uv run python tools/loadtest/seed.py seed --ui http://127.0.0.1:8080 \
        --proxy-secret-file secret [--accounts 50] [--alts 1] [--host 127.0.0.1:8080]

The server must list the accounts' subs in WOW_FRIENDS_FILE (the `friends`
output) and have a PUBLIC_URL. `--host` is the Host header the server
expects (its PUBLIC_URL's), when --ui reaches it by another name.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import accounts  # noqa: E402

CHUNK = 2000  # lines per POST; /ingest takes 8 MiB a post


def wait_ready(http, ui: str, headers: dict, timeout: float = 600) -> None:
    end = time.monotonic() + timeout
    while True:
        try:
            if http.get(f"{ui}/healthz", headers=headers).status_code == 200:
                return
        except Exception:  # noqa: BLE001 - not up yet
            pass
        if time.monotonic() > end:
            sys.exit(f"{ui}/healthz never answered 200")
        time.sleep(2)


def provision(http, ui: str, host: dict, secret: str, i: int) -> tuple[str, str]:
    """Account i's upload login, as its installer carries it: (user, password)."""
    who = {**host, "X-Forwarded-User": accounts.sub(i), "X-Proxy-Auth": secret}
    r = http.get(f"{ui}/api/me", headers=who)
    r.raise_for_status()
    r = http.post(f"{ui}/api/me/install-code", headers={**who, "Content-Type": "application/json"},
                  content=json.dumps({"reset": True}))
    r.raise_for_status()
    code = r.json()["mac"].rsplit("/install/", 1)[1].split()[0].strip("'\"")
    r = http.get(f"{ui}/install/{code}", headers={**host, "User-Agent": "curl/8.7.1"})
    r.raise_for_status()
    m = re.search(r'^user = "([^"]+)"\npassword = "([^"]+)"$', r.text, re.M)
    if not m:
        raise RuntimeError(f"account {i}: no upload password in the installer")
    return m.group(1), m.group(2)


def seed_one(http, ui: str, host: dict, secret: str, i: int, alts: int, end_day: str | None,
             offset: int = 0, hold: int = 0, part: tuple[int, int] | None = None,
             histories: int = 1) -> tuple[int, int]:
    """Account i: provision, install code, password, upload. Returns (events,
    bytes). `hold`: all but its last `hold` lines; with `part` (k, parts),
    only the k-th of `parts` slices of those held lines (a later upload
    that makes the server rebuild while callers ask)."""
    user, password = provision(http, ui, host, secret, i)
    lines = accounts.account_lines(i, alts, end_day, offset, histories)
    if hold and part is None:
        lines = lines[:-hold]
    elif hold:
        held, (k, parts) = lines[-hold:], part
        lines = held[k * len(held) // parts:(k + 1) * len(held) // parts]
    sent = 0
    for k in range(0, len(lines), CHUNK):
        body = b"\n".join(lines[k:k + CHUNK]) + b"\n"
        r = http.post(f"{ui}/ingest", content=body, auth=(user, password),
                      headers={**host, "Content-Type": "application/x-ndjson"})
        r.raise_for_status()
        sent += len(body)
    return len(lines), sent


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Seed synthetic load-test accounts (made-up data).")
    sp = ap.add_subparsers(dest="cmd", required=True)
    f = sp.add_parser("friends", help="print WOW_FRIENDS_FILE for the accounts")
    f.add_argument("--accounts", type=int, default=50)
    s = sp.add_parser("seed", help="upload every account's events")
    s.add_argument("--ui", required=True, help="the ui's base URL")
    s.add_argument("--host", help="Host header to send (the PUBLIC_URL's host:port)")
    s.add_argument("--proxy-secret-file", required=True)
    s.add_argument("--accounts", type=int, default=50)
    s.add_argument("--first", type=int, default=1, help="first account number (resume a partial seed)")
    s.add_argument("--alts", type=int, default=1, help="characters per account besides the main")
    s.add_argument("--end-day", help="the histories' last day (default yesterday, UTC)")
    s.add_argument("--roster-offset", type=int, default=0,
                   help="shift which roster history is each account's main (4 with --alts 0: the shortest ones)")
    s.add_argument("--hold", type=int, default=0, help="keep back each account's last N events (`rest` sends them)")
    s.add_argument("--part", help="K/PARTS: send only the K-th slice (from 0) of the held events, of --first")
    s.add_argument("--large", default="", help="comma-separated account numbers that get --histories")
    s.add_argument("--histories", type=int, default=15,
                   help="Recorder and fight histories of a --large account (15 on account 1: 703,150 events)")
    a = ap.parse_args(argv)
    if a.cmd == "friends":
        print(json.dumps(accounts.friends(a.accounts), indent=1))
        return 0
    import httpx2

    ui = a.ui.rstrip("/")
    host = {"Host": a.host} if a.host else {}
    secret = Path(a.proxy_secret_file).read_text().strip()
    t0 = time.monotonic()
    with httpx2.Client(timeout=300) as http:
        wait_ready(http, ui, host)
        for i in range(a.first, a.accounts + 1):
            t = time.monotonic()
            part = tuple(int(x) for x in a.part.split("/")) if a.part else None
            large = str(i) in a.large.split(",")
            n, size = seed_one(http, ui, host, secret, i, a.alts, a.end_day, a.roster_offset, a.hold, part,
                               a.histories if large else 1)
            print(f"account {i:>3} ({accounts.slug(i)}): {n} events, {size / 2**20:.1f} MiB, "
                  f"{time.monotonic() - t:.1f} s", flush=True)
    print(f"seeded {a.accounts - a.first + 1} accounts in {time.monotonic() - t0:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
