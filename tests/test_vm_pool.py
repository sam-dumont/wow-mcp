"""The store's reads keep their connection (stores.POOL), and a build reads
each distinct VictoriaMetrics query once (Store.read_once).

On 2026-12-12 a build sent ~350 instant queries a second to vm-wow for 8
minutes, each on a new connection with its own DNS lookup; under that load
the resolver flooded. A real keep-alive server here counts the connections
and the requests it gets."""

from __future__ import annotations

import concurrent.futures
import http.server
import json
import socket
import threading

import pytest

from wow_forever_coach import stores


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keep-alive, like VictoriaMetrics

    def setup(self):
        super().setup()
        with self.server.lock:
            self.server.connections += 1

    def do_GET(self):  # noqa: N802 - http.server's name
        with self.server.lock:
            self.server.requests.append(self.path)
        body = json.dumps({"status": "success", "data": {"resultType": "vector", "result": [
            {"metric": {"character": "Mira", "account_id": "0", "snapshot": "s1"}, "value": [0, "1"]}]}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if self.server.close_after:
            self.close_connection = True  # the server drops it once idle, as on its idle timeout

    def log_message(self, *a):
        pass


@pytest.fixture
def vm():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    srv.lock, srv.connections, srv.requests, srv.close_after = threading.Lock(), 0, [], False
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    stores.POOL.close()
    yield srv
    stores.POOL.close()
    srv.shutdown()
    srv.server_close()


def url(srv) -> str:
    return f"http://127.0.0.1:{srv.server_address[1]}"


def test_many_queries_share_one_connection_and_one_lookup(vm, monkeypatch):
    lookups = []
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: lookups.append(host) or real(host, *a, **k))
    st = stores.Store("http://vl.invalid", vm_url=url(vm))
    for i in range(50):
        assert st.vm_query(f"up{{n=\"{i}\"}}")[0]["metric"]["snapshot"] == "s1"
    assert len(vm.requests) == 50
    assert vm.connections == 1
    assert lookups == ["127.0.0.1"]


def test_threads_reuse_the_pooled_connections(vm):
    st = stores.Store("http://vl.invalid", vm_url=url(vm))
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda i: st.vm_query(f"q{i}"), range(200)))
    assert len(vm.requests) == 200
    assert vm.connections <= 4  # one per thread at most, never one per query


def test_a_connection_the_server_closed_is_replaced_once(vm):
    st = stores.Store("http://vl.invalid", vm_url=url(vm))
    st.vm_query("a")
    vm.close_after = True
    st.vm_query("b")  # answered, then the server closes it
    vm.close_after = False
    st.vm_query("c")  # the pooled one is dead: a new one, no error
    assert len(vm.requests) == 3


def test_an_error_status_is_a_source_error_with_the_host(vm, monkeypatch):
    monkeypatch.setattr(Handler, "do_GET", lambda self: (self.send_error(422, "bad query")))
    with pytest.raises(stores.SourceError, match="422 from 127.0.0.1"):
        stores.Store("http://vl.invalid", vm_url=url(vm)).vm_query("x{")


def test_a_build_reads_each_distinct_query_once(vm):
    # What the build asks per answer: the snapshot marker and the read time,
    # character after character (bnet_read_at, snapshot_info, profile_now).
    st = stores.Store("http://vl.invalid", vm_url=url(vm))
    with st.read_once():
        for _ in range(20):
            for name in ("Mira", "Tobin"):
                st.snapshots(name)
                st.bnet_read_at(name)
    # 2 characters x (the marker, the refreshed time): 4 distinct queries,
    # where each pass sent 5 (snapshots 2, bnet_read_at 3): 200 before.
    assert len(vm.requests) == 4
    before = len(vm.requests)
    st.snapshots("Mira")  # outside a build: read live again
    assert len(vm.requests) == before + 2
