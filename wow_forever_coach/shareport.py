"""The share port (ANALYSIS_SHARE_PORT): the listener next to the full view
that the publisher and the exporter read, never routed from outside."""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from wow_forever_coach import admin, guard
from wow_forever_coach.analysis import served, statefiles


def share_server(env: dict, tenancy=None):
    """ANALYSIS_SHARE_PORT: a second listener for the publisher and the
    exporter next to the full view: GET /analysis.json with the /zogzog/
    shape (screened lines and time per level) for the publisher. Never
    routed from outside.

    Every request carries `Authorization: Bearer <token>` from
    ANALYSIS_SHARE_TOKEN_FILE (made on first start when missing: 0600, in
    the state dir by default), whatever the network: a network policy is
    one deployment's luck, and on a flat Docker network or a published port
    the sealed tier's lines and the users list were anyone's (pre-publication
    review M3). It binds to ANALYSIS_SHARE_BIND, BIND by default.

    The lines are per character ({available, chars: {...}}, served.shared()).
    With several people (wow_forever_coach.tenancy) it also answers
    /analysis.json?slug=<slug> (that person's lines), /users.json (who has a
    site and what is on: no hashes, no keys) for the publisher,
    /profile-characters (every person's characters, "<account_id>\t<name>"
    per line) for the exporter, /hosts.json (each site's host) for the host's DNS automation, and
    /assets/<slug>/{build,table/<Name>,file/<id>} (that person's 3D files, wow_forever_coach.assets.RemoteStore)
    and /items/<slug>/facts (that person's item facts, wow_forever_coach.itemfacts.RemoteFacts)
    for the publisher; the publisher POSTs its pass to /publisher.json (the owner's overview)."""
    port = (env.get("ANALYSIS_SHARE_PORT") or "").strip()
    if not port or (statefiles.state_dir(env) is None and tenancy is None):
        return None
    token = guard.share_token(env)

    def analysis_of(slug: str) -> dict:
        if tenancy is None or not slug:
            return served.shared(env) if statefiles.state_dir(env) else {"available": False, "chars": {}}
        u = tenancy.registry.by_slug(slug)
        if u is None or not u.active:
            return {"available": False, "chars": {}}
        return served.shared(tenancy.env_for(u))

    class H(BaseHTTPRequestHandler):
        timeout = 30  # a slow client holds one thread, not one forever

        def do_GET(self):  # noqa: N802
            if not guard.bearer_ok(self.headers, token):
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Bearer realm="wow-forever-coach share"')
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            u = urlsplit(self.path)
            qs = parse_qs(u.query)
            m = re.fullmatch(r"/assets/([a-z0-9]{2,20})/(.{1,60})", u.path) if tenancy is not None else None
            if m:
                from wow_forever_coach import assets

                person = tenancy.registry.by_slug(m.group(1))
                if person is None or not person.active:
                    return self.reply(404, b"")
                return assets.share_route(self, Path(tenancy.env_for(person)["MODEL3D_ASSETS_DIR"]), m.group(2))
            m = re.fullmatch(r"/items/([a-z0-9]{2,20})/facts", u.path) if tenancy is not None else None
            if m:
                from wow_forever_coach import itemfacts

                person = tenancy.registry.by_slug(m.group(1))
                if person is None or not person.active:
                    return self.reply(404, b"")
                return itemfacts.share_route(self, itemfacts.default_dir(tenancy.env_for(person)))
            if u.path == "/analysis.json":
                body, ctype = json.dumps(analysis_of(qs.get("slug", [""])[0])).encode(), "application/json"
            elif tenancy is not None and u.path == "/users.json":
                body, ctype = json.dumps(tenancy.users_json()).encode(), "application/json"
            elif tenancy is not None and u.path == "/hosts.json":
                body, ctype = json.dumps({"hosts": tenancy.host_list()}).encode(), "application/json"
            elif tenancy is not None and u.path == "/profile-characters":
                body = "".join(f"{a}\t{c}\n" for a, c in tenancy.profile_characters()).encode()
                ctype = "text/plain"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def reply(self, code: int, body: bytes, ctype: str = "application/octet-stream") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):  # noqa: N802
            """POST /publisher.json: the publisher's report of its last pass
            (wow_forever_coach.admin.take_report), for the owner's overview."""
            if not guard.bearer_ok(self.headers, token):
                self.send_response(401)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if tenancy is None or urlsplit(self.path).path != "/publisher.json":
                self.send_error(404)
                return
            try:
                n = int(self.headers.get("Content-Length") or "-1")
            except ValueError:
                n = -1
            ok = 0 <= n <= admin.REPORT_MAX_BYTES and admin.take_report(tenancy, self.rfile.read(n))
            self.send_response(204 if ok else 400)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    bind = (env.get("ANALYSIS_SHARE_BIND") or env.get("BIND") or "127.0.0.1").strip()
    srv = ThreadingHTTPServer((bind, int(port)), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name="analysis-share", daemon=True).start()
    return srv
