"""The full view's own refresh over HTTP (wowstats.ui, POST and GET
/api/analysis/refresh; wowstats.analysis.auto, Service.refresh_now): the
server's own run of one character, started from the page. What the page
shows before the click (the status with its offer), the refusals with their
reason, and that no other view has the door. The worker never starts here:
no model, no provider, no run."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from tests import degraded as D
from wowstats import plan as planmod
from wowstats import ui
from wowstats.analysis import auto

pytestmark = pytest.mark.usefixtures("demo_clock")


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    """The demo on a full view and on a public one, with their environments."""
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    planmod._CACHE.clear()
    vl = D.VL(D.rows_for("full"))
    tmp = tmp_path_factory.mktemp("refresh")
    key = tmp / "key"
    key.write_text("not-a-real-key\n")
    out, close = {"key": str(key), "tmp": tmp}, []
    for view in ("full", "public"):
        env = {"VIEW": view, "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "VM_URL": vl.url,
               "MODEL3D": "off", "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp / "a"),
               "WOW_ITEMS": "off", "MODEL3D_CACHE_DIR": str(tmp / "c")}
        app = ui.App(env)
        app.port = 0
        srv = ui.serve(app)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        out[view] = (f"http://127.0.0.1:{srv.server_address[1]}", app.env)  # the live one: a test can change it
        close.append(srv)
    yield out
    for srv in close:
        srv.shutdown()
        srv.server_close()
    vl.close()
    planmod._CACHE.clear()
    mp.undo()


def service(site, monkeypatch, **settings) -> tuple[auto.Service, list]:
    """The process' service with a model configured (or not: settings), its
    worker replaced by a list of what was queued."""
    env = {**site["full"][1], "ANALYSIS_API_KEY_FILE": site["key"], "ANALYSIS_MONTHLY_BUDGET": "50", **settings}
    monkeypatch.setattr(auto, "sdk_installed", lambda module: True)
    s = auto.Service(env)
    queued: list = []
    monkeypatch.setattr(s, "_enqueue", queued.append)
    monkeypatch.setattr(auto, "_SERVICE", s)
    (site["tmp"] / "a" / auto.SPEND_FILE).unlink(missing_ok=True)
    return s, queued


def call(url: str, body=None, ctype: str = "application/json") -> tuple[int, dict]:
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    req = urllib.request.Request(url, data=data, headers={"Content-Type": ctype} if data is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, (json.loads(raw) if raw[:1] == b"{" else {})


def test_the_click_starts_one_run_and_the_second_is_refused_with_the_reason(site, monkeypatch):
    base, env = site["full"]
    s, queued = service(site, monkeypatch)
    # Before the click: the status says what the run costs and on whose credit.
    code, a = call(f"{base}/api/analysis?name={D.CHAR}")
    st = a["analysis_status"]
    assert code == 200 and not a["available"] and st["state"] == "never_run"
    assert st["refresh"]["server"] == {"cost_usd": 3.5, "tokens": auto.RUN_GUESS_TOKENS, "you_pay": True,
                                       "payer": "you", "model": "anthropic:claude-opus-5-5"}
    assert "Refresh button on the dashboard's full page (about $3.50 on your credit)" in st["said"]
    assert call(f"{base}/api/analysis/refresh") == (200, {"run": None, "last": None})

    code, r = call(f"{base}/api/analysis/refresh", {"name": D.CHAR})
    assert code == 202 and r["started"] and (r["state"], r["char"]) == ("queued", D.CHAR) and r["asked_at"]
    assert queued == [s.key(env)] and s._queued[s.key(env)][2] == D.CHAR
    code, p = call(f"{base}/api/analysis/refresh")
    assert code == 200 and (p["run"]["state"], p["run"]["char"], p["run"]["asked_at"]) == ("queued", D.CHAR, r["asked_at"])
    # One run at a time per person.
    code, again = call(f"{base}/api/analysis/refresh", {"name": D.CHAR})
    assert code == 409 and again["refused"] == "in_progress" and again["error"] == "a refresh of yours is already queued"
    assert queued == [s.key(env)]
    # And the status says a run is on its way.
    assert call(f"{base}/api/analysis?name={D.CHAR}")[1]["analysis_status"]["refresh"]["server"]["run"]["state"] == "queued"


def test_the_spend_cap_and_a_server_without_a_model_refuse(site, monkeypatch):
    base, env = site["full"]
    s, queued = service(site, monkeypatch, ANALYSIS_MONTHLY_BUDGET="1")
    code, r = call(f"{base}/api/analysis/refresh", {"name": D.CHAR})
    assert code == 409 and r["refused"] == "cap" and queued == []
    assert r["error"] == "a run would likely cross the budget: about $3.50 a run, $1.00 of $1.00 left this month"
    blocked = call(f"{base}/api/analysis?name={D.CHAR}")[1]["analysis_status"]["refresh"]["server"]["blocked"]
    assert blocked == r["error"]  # said on the page before the click, too

    s, queued = service(site, monkeypatch, ANALYSIS_API_KEY_FILE="")
    code, r = call(f"{base}/api/analysis/refresh", {"name": D.CHAR})
    assert code == 409 and r["refused"] == "no_model" and "no Anthropic credentials" in r["error"] and queued == []
    st = call(f"{base}/api/analysis?name={D.CHAR}")[1]["analysis_status"]
    assert "server" not in st["refresh"] and st["refresh"]["assistant"].startswith("Using the wow connector")


def test_a_request_that_is_not_the_pages_is_refused_before_anything_is_queued(site, monkeypatch):
    base, env = site["full"]
    s, queued = service(site, monkeypatch)
    assert call(f"{base}/api/analysis/refresh", b"name=" + D.CHAR.encode(), "application/x-www-form-urlencoded")[0] == 415
    assert call(f"{base}/api/analysis/refresh", {"name": ""})[0] == 400
    assert call(f"{base}/api/analysis/refresh", ["a list"])[0] == 400
    assert call(f"{base}/api/analysis/refresh", {"name": "Nobody-Nowhere"})[0] == 404
    assert queued == []


def test_a_friends_account_has_no_offer_and_its_click_is_refused(site, monkeypatch):
    """Ruling of 2026-11-30: the button spends the clicker's own credit. A
    friend's account on a shared install (as wowstats.tenancy builds its
    environment: the state root, no owner mark) would spend the host's."""
    base, env = site["full"]
    monkeypatch.setitem(env, "WOW_STATE_DIR", env["ANALYSIS_STATE_DIR"])
    monkeypatch.setitem(env, "OPERATOR_NAME", "Sam")
    s, queued = service(site, monkeypatch)
    st = call(f"{base}/api/analysis?name={D.CHAR}")[1]["analysis_status"]
    tm = st["refresh"]["server_timer"]
    assert "server" not in st["refresh"] and st["refresh"]["assistant"].startswith("Using the wow connector")
    assert (tm["payer"], tm["after_s"]) == ("Sam", s.cfg.stale_s)
    assert tm["in_s"] == max(0, round(s.cfg.stale_s - st["played_s"]))
    assert "Refresh button" not in st["said"] and "Otherwise the server runs one itself " in st["said"]
    assert st["said"].endswith(", on Sam's credit.")
    code, r = call(f"{base}/api/analysis/refresh", {"name": D.CHAR})
    assert code == 409 and r["refused"] == "not_your_credit" and queued == []
    assert r["error"] == ("a run started here would be on Sam's credit: only Sam can start one. "
                          "Asking your own assistant is free")
    # The operator's own account on that install pays: the offer is back.
    monkeypatch.setitem(env, auto.OWNER_MARK, "1")
    assert call(f"{base}/api/analysis?name={D.CHAR}")[1]["analysis_status"]["refresh"]["server"]["you_pay"] is True


def test_only_the_full_view_has_the_door(site, monkeypatch):
    s, queued = service(site, monkeypatch)
    base, env = site["public"]
    assert call(f"{base}/api/analysis/refresh", {"name": D.CHAR})[0] == 404
    assert call(f"{base}/api/analysis/refresh")[0] == 404
    assert call(f"{base}/api/analysis?name={D.CHAR}")[0] == 404
    assert queued == []
