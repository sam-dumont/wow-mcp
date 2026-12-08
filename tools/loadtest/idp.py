"""A test-only OpenID Connect provider for the load test, after
tests/mcp/oidc_standin.py: discovery, JWKS, an authorization endpoint that
logs in whoever the `lt_sub` query parameter names without asking (the
driver adds it when it follows the redirect), a token endpoint (code with
PKCE, refresh) and userinfo. Its RSA key is made at start and never saved:
nothing it signs means anything outside the throwaway server.

    uv run python tools/loadtest/idp.py --issuer http://127.0.0.1:9000 \
        --client-secret-file secret [--bind 0.0.0.0] [--port 9000]

The server accepts an http issuer on 127.0.0.1 only, so in Kubernetes this
runs beside the server in its pod; the driver reaches it through the
Service and maps the issuer's address to that (drive.py --map).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CLIENT_ID = "wow-loadtest"


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class Provider:
    def __init__(self, issuer: str, client_secret: str):
        from cryptography.hazmat.primitives.asymmetric import rsa

        self.issuer, self.client_secret = issuer.rstrip("/"), client_secret
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.lock = threading.Lock()
        self.codes: dict[str, dict] = {}
        self.access: dict[str, str] = {}
        self.refresh: dict[str, str] = {}

    def discovery(self) -> dict:
        i = self.issuer
        return {"issuer": i, "authorization_endpoint": f"{i}/authorize", "token_endpoint": f"{i}/token",
                "userinfo_endpoint": f"{i}/userinfo", "jwks_uri": f"{i}/jwks", "response_types_supported": ["code"],
                "subject_types_supported": ["public"], "id_token_signing_alg_values_supported": ["RS256"],
                "scopes_supported": ["openid", "offline_access"], "code_challenge_methods_supported": ["S256"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"]}

    def jwk(self) -> dict:
        n = self.key.public_key().public_numbers()
        return {"kty": "RSA", "kid": "lt1", "use": "sig", "alg": "RS256",
                "n": b64u(n.n.to_bytes((n.n.bit_length() + 7) // 8, "big")), "e": b64u(n.e.to_bytes(3, "big"))}

    def sign(self, claims: dict) -> str:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        head = b64u(json.dumps({"alg": "RS256", "typ": "JWT", "kid": "lt1"}).encode())
        body = b64u(json.dumps(claims).encode())
        sig = self.key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{head}.{body}.{b64u(sig)}"

    def tokens(self, sub: str, nonce: str | None, ttl: int = 86400) -> dict:
        now = int(time.time())
        claims = {"iss": self.issuer, "sub": sub, "aud": CLIENT_ID, "iat": now, "exp": now + ttl}
        if nonce:
            claims["nonce"] = nonce
        at, rt = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        with self.lock:
            self.access[at] = sub
            self.refresh[rt] = sub
        return {"access_token": at, "token_type": "Bearer", "expires_in": ttl, "id_token": self.sign(claims),
                "refresh_token": rt, "scope": "openid offline_access"}


def handler(p: Provider):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code: int, obj: dict) -> None:
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            q = dict(urllib.parse.parse_qsl(u.query))
            if u.path == "/.well-known/openid-configuration":
                return self._json(200, p.discovery())
            if u.path == "/jwks":
                return self._json(200, {"keys": [p.jwk()]})
            if u.path == "/healthz":
                return self._json(200, {"status": "ok"})
            if u.path == "/authorize":
                sub = q.get("lt_sub", "")
                if not sub.startswith("loadtest-"):
                    return self._json(400, {"error": "lt_sub: a load-test account's sub"})
                code = secrets.token_urlsafe(16)
                with p.lock:
                    p.codes[code] = {"sub": sub, "nonce": q.get("nonce"), "challenge": q.get("code_challenge"),
                                     "redirect": q.get("redirect_uri")}
                loc = q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": code, "state": q.get("state", "")})
                self.send_response(302)
                self.send_header("Location", loc)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None
            if u.path == "/userinfo":
                sub = p.access.get((self.headers.get("Authorization") or "")[7:])
                if sub is None:
                    return self._json(401, {"error": "invalid_token"})
                return self._json(200, {"sub": sub})
            return self._json(404, {})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            form = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))
            if urllib.parse.urlsplit(self.path).path != "/token":
                return self._json(404, {})
            auth = self.headers.get("Authorization") or ""
            if auth.startswith("Basic "):
                cid, _, sec = base64.b64decode(auth[6:]).decode().partition(":")
            else:
                cid, sec = form.get("client_id", ""), form.get("client_secret", "")
            if urllib.parse.unquote(cid) != CLIENT_ID or urllib.parse.unquote(sec) != p.client_secret:
                return self._json(401, {"error": "invalid_client"})
            if form.get("grant_type") == "authorization_code":
                with p.lock:
                    c = p.codes.pop(form.get("code", ""), None)
                if c is None or c["redirect"] != form.get("redirect_uri"):
                    return self._json(400, {"error": "invalid_grant"})
                if c["challenge"]:
                    v = form.get("code_verifier", "")
                    if b64u(hashlib.sha256(v.encode()).digest()) != c["challenge"]:
                        return self._json(400, {"error": "invalid_grant"})
                return self._json(200, p.tokens(c["sub"], c["nonce"]))
            if form.get("grant_type") == "refresh_token":
                with p.lock:
                    sub = p.refresh.pop(form.get("refresh_token", ""), None)
                if sub is None:
                    return self._json(400, {"error": "invalid_grant"})
                return self._json(200, p.tokens(sub, None))
            return self._json(400, {"error": "unsupported_grant_type"})

    return H


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Test-only OIDC provider for the load test.")
    ap.add_argument("--issuer", required=True, help="the issuer URL the server is given (OIDC_ISSUER)")
    ap.add_argument("--client-secret-file", required=True, help="the same file as OIDC_CLIENT_SECRET_FILE")
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9000)
    a = ap.parse_args(argv)
    p = Provider(a.issuer, Path(a.client_secret_file).read_text().strip())
    srv = ThreadingHTTPServer((a.bind, a.port), handler(p))
    srv.daemon_threads = True
    print(f"loadtest idp: {a.issuer} on {a.bind}:{a.port}", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
