"""The exports' patience with wago.tools (wow_forever_coach.upstream.fetch_patiently): on 16 Dec 2026 a 504 and then a
timeout from wago.tools failed two exports in CI on their first try. A 5xx is tried again with a growing wait
inside one budget per job; a 4xx never is; a spent budget says which host and how long it tried."""

from __future__ import annotations

import http.server
import threading

import pytest

from wow_forever_coach import upstream


def serve(answers: list[int]):
    """A local stand-in for wago.tools: each GET takes the next status of `answers` (the last one repeats)."""
    hits: list[str] = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - the stdlib's name
            hits.append(self.path)
            code = answers[min(len(hits), len(answers)) - 1]
            body = b"ID,Name\n1,Ok\n" if code == 200 else b"no"
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = upstream.allow(f"http://127.0.0.1:{srv.server_address[1]}/db2/Map/csv?build=1.60.1.71427")
    return srv, url, hits


@pytest.fixture(autouse=True)
def fresh_budget(monkeypatch):
    monkeypatch.setattr(upstream, "_RETRY_SPENT", [0.0])


def test_two_504s_then_the_table():
    srv, url, hits = serve([504, 504, 200])
    waits: list[float] = []
    try:
        assert upstream.fetch_patiently(url, timeout=5, sleep=waits.append) == b"ID,Name\n1,Ok\n"
    finally:
        srv.shutdown()
    assert len(hits) == 3 and waits == [upstream.RETRY_FIRST_S, 2 * upstream.RETRY_FIRST_S]


@pytest.mark.parametrize("code", [400, 403, 408, 429])
def test_a_4xx_is_never_tried_again(code):
    srv, url, hits = serve([code, 200])
    try:
        with pytest.raises(upstream.Upstream, match=str(code)):
            upstream.fetch_patiently(url, timeout=5, sleep=lambda s: pytest.fail("waited on a 4xx"))
    finally:
        srv.shutdown()
    assert len(hits) == 1


def test_a_spent_budget_names_the_host_and_stops():
    srv, url, hits = serve([503])
    waits: list[float] = []
    try:
        with pytest.raises(upstream.Upstream) as e:
            upstream.fetch_patiently(url, timeout=5, budget=40, sleep=waits.append)
    finally:
        srv.shutdown()
    # 5 + 10 + 20 = 35 s of waits fit in 40; the next 40 doesn't.
    assert waits == [5, 10, 20] and len(hits) == 4
    assert "127.0.0.1 still failing after 4 tries" in str(e.value) and "40 s retry budget" in str(e.value)
    # The budget is the job's: the next table gives up at once, on its first 5xx.
    srv, url, hits = serve([503])
    try:
        with pytest.raises(upstream.Upstream, match="after 1 tries"):
            upstream.fetch_patiently(url, timeout=5, budget=40, sleep=waits.append)
    finally:
        srv.shutdown()
    assert len(hits) == 1


def test_a_serving_process_never_waits_for_wago_in_a_request(tmp_path, monkeypatch):
    """17 Dec 2026: the local demo's page stayed busy past 6 minutes, an answer waiting on wago.tools' tables
    (120 to 180 s a table). In `ui` and the processes it starts (LATER_ENV) a reader answers at once with what
    it has, the tables come in their own thread, and the answer made without one names its file as an input."""
    from wow_forever_coach import answerdeps, itemcard, items, talents
    from wow_forever_coach.analysis import kb

    gate = threading.Event()
    asked: list[str] = []

    def wago(url, timeout=30):
        asked.append(url)
        if "/api/builds/" in url:
            return b'{"version": "1.60.1.71427"}'
        assert gate.wait(10), "the table was never let through"
        return b"ID,Display_lang,OverallQualityID\n19019,Thunderfury,5\n"

    monkeypatch.setattr(upstream, "fetch", wago)
    monkeypatch.setenv(upstream.LATER_ENV, "1")
    names = items.Items("https://wago.tools", "wowf", tmp_path)
    readers = [lambda: names.get(19019), lambda: itemcard.Catalog("https://wago.tools", "wowf", tmp_path).card(19019),
               lambda: talents.Catalog("https://wago.tools", "wowf", tmp_path).get(),
               lambda: kb.GameTables("https://wago.tools", "wowf", tmp_path).docs()]
    for read in readers:
        done = threading.Event()
        threading.Thread(target=lambda r=read: (r(), done.set()), daemon=True).start()
        assert done.wait(2), "a reader waited for wago.tools"
    with answerdeps.capturing() as read:
        names.get(19019)  # on its way: answered without it
    token = "file:" + str(names.file)
    assert read[token] == "-"
    gate.set()
    for _ in range(200):
        if names.file.is_file():
            break
        threading.Event().wait(0.05)
    assert answerdeps.current(token) != read[token]  # that answer is made again
    assert names.get(19019) == ("Thunderfury", 5)


def test_without_the_flag_the_caller_fetches(tmp_path, monkeypatch):
    """A test, the publisher or a CLI (no LATER_ENV) gets the table in the same call, as before."""
    from wow_forever_coach import items

    monkeypatch.delenv(upstream.LATER_ENV, raising=False)
    monkeypatch.setattr(upstream, "fetch", lambda url, timeout=30: b'{"version": "1.60.1.71427"}' if "/api/builds/" in url
                        else b"ID,Display_lang,OverallQualityID\n19019,Thunderfury,5\n")
    assert items.Items("https://wago.tools", "wowf", tmp_path).get(19019) == ("Thunderfury", 5)
