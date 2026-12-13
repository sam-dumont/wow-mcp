"""dev/seed.py says why a store refused a post, not only its status."""

import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dev"))
import seed  # noqa: E402


class Refuse(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802 - http.server's name
        self.rfile.read(int(self.headers["Content-Length"]))
        body = b"cannot unmarshal JSON line: unexpected value"
        self.send_response(400)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def test_a_refused_post_exits_with_the_store_reason():
    srv = HTTPServer(("127.0.0.1", 0), Refuse)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(SystemExit) as e:
            seed.post(f"http://127.0.0.1:{srv.server_port}/api/v1/import?x=1", b"{}\n", {})
    finally:
        srv.shutdown()
    assert str(e.value) == (f"POST http://127.0.0.1:{srv.server_port}/api/v1/import: HTTP 400 Bad Request: "
                            "cannot unmarshal JSON line: unexpected value")
