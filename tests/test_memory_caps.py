"""One friend can't grow the shared process without limit (review 0.6.0, S5),
and a proxy can't put a no-login full view on the internet (S4)."""

import pytest

from tests.test_public_view import CHAR, fake_extras, make  # noqa: F401 - fixtures and helpers
from wow_forever_coach import guard, ui
from wow_forever_coach.plan import planner
from wow_forever_coach.ui import ConfigError

# ---------------------------------------------------------------- S5


def test_model3d_refuses_a_free_form_sex(run_app, tmp_path, monkeypatch, fake_extras):  # noqa: F811
    app = make("full", MODEL3D_CACHE_DIR=str(tmp_path / "cache"))
    monkeypatch.setattr(app, "known", lambda name: True)
    srv = run_app(app)
    before = len(app._cache)
    for sex in ("x" * 2000, "Male", "other"):
        st, _, _ = srv.get(f"/api/model3d?name={CHAR}&sex={sex}")
        assert st == 400
    assert len(app._cache) == before and not any("model3d" in k for k in app._cache)


def test_plan_get_checks_the_character(run_app, monkeypatch):
    app = ui.App({"BIND": "127.0.0.1", "AUTH": "none", "VIEW": "full"})
    monkeypatch.setattr(app, "known", lambda name: name == CHAR)
    asked = []
    monkeypatch.setattr(app, "plan", lambda name: asked.append(name) or {"available": False})
    srv = run_app(app)
    assert srv.get("/api/plan?char=Nobody-Here")[0] == 404
    assert srv.get("/api/plan?char=" + "%22" * 3)[0] == 400
    assert srv.get(f"/api/plan?char={CHAR}")[0] == 200
    assert asked == [CHAR]


def test_the_lock_maps_stay_bounded(monkeypatch):
    app = ui.App({"BIND": "127.0.0.1", "AUTH": "none", "VIEW": "full"})
    for i in range(500):
        app.cached(f"plan:name{i}", lambda: {})
    assert app._locks == {}
    # A build that asks for another key (api_char asks for the roster) must not wait on itself.
    assert app.cached("a", lambda: app.cached("b", lambda: {"x": 1}))["x"] == 1

    from wow_forever_coach.plan import facts

    monkeypatch.setattr(facts, "gather", lambda env, char, **kwargs: {})
    planner._CACHE.clear()
    k = len(planner._KEY_LOCKS)
    for i in range(500):
        planner.inputs({"DEFAULT_CHAR": "x"}, f"name{i}")
    assert len(planner._KEY_LOCKS) == k
    assert len(planner._CACHE) <= planner.MAX_CACHED
    planner._CACHE.clear()


def test_the_plan_s_old_inputs_go_at_the_builder_s_pass(monkeypatch):
    """A rebuild's last gathers stay only CACHE_S: the builder's pass drops
    them though nothing else is gathered after."""
    monkeypatch.setattr(planner, "_CACHE", {"old": (100.0, {"x": 1}, None, 0), "new": (200.0, {"y": 1}, None, 0)})
    assert planner.prune(now=100.0 + planner.CACHE_S) == 1
    assert list(planner._CACHE) == ["new"]


def test_two_stores_never_share_a_character_s_inputs(monkeypatch):
    """Each store's inputs are its own, whoever asked first: the write
    generation counts per location, so two stores of one process can both be
    at 1. Keyed without the location, a degraded copy's inputs (no rested
    XP) answered the full demo's page for two minutes (sam-dumont/wow-mcp#461, CI shard 1)."""
    from types import SimpleNamespace

    from wow_forever_coach.plan import facts

    monkeypatch.setattr(facts, "gather", lambda env, char, store=None, **k: {"from": store.vl_url})
    monkeypatch.setattr(planner, "_CACHE", {})
    a, b = (SimpleNamespace(vl_url=f"sqlite:/{w}", account_id=0) for w in ("full", "degraded"))
    env = {"DEFAULT_CHAR": "Nibbet-Gearholt"}
    assert planner.inputs(env, "Nibbet-Gearholt", store=a, pvp=False)["from"] == "sqlite:/full"
    assert planner.inputs(env, "Nibbet-Gearholt", store=b, pvp=False)["from"] == "sqlite:/degraded"


# ---------------------------------------------------------------- S4

PROXY_HEADERS = guard.PROXY_HEADERS
BASIC = {"AUTH": "basic", "BASIC_AUTH_USER": "me", "BASIC_AUTH_PASSWORD": "a-long-enough-password"}


@pytest.mark.parametrize("header", PROXY_HEADERS)
def test_a_proxied_request_is_refused_without_a_login(run_app, header):
    srv = run_app(ui.App({"BIND": "127.0.0.1", "AUTH": "open", "VIEW": "full"}))
    assert srv.get("/api/config")[0] == 200
    st, _, body = srv.get("/api/config", headers={header: "203.0.113.9"})
    assert st == 403 and b"AUTH=basic" in body
    assert srv.get("/healthz", headers={header: "x"})[0] == 200


@pytest.mark.parametrize("header", PROXY_HEADERS)
def test_a_proxied_request_is_fine_with_a_login(run_app, header):
    import base64

    srv = run_app(ui.App({"BIND": "127.0.0.1", "VIEW": "full", **BASIC}))
    auth = {"Authorization": "Basic " + base64.b64encode(b"me:a-long-enough-password").decode()}
    assert srv.get("/api/config", headers={**auth, header: "203.0.113.9"})[0] == 200


def test_the_public_view_may_sit_behind_a_proxy(run_app):
    srv = run_app(ui.App({"BIND": "127.0.0.1", "AUTH": "open", "VIEW": "public", "ALLOWED_HOSTS": "wow.example.org"}))
    assert srv.get("/api/config", headers={"X-Forwarded-For": "203.0.113.9"})[0] == 200


def test_open_with_allowed_hosts_refuses_to_start():
    with pytest.raises(ConfigError, match="ALLOWED_HOSTS"):
        ui.App({"BIND": "127.0.0.1", "AUTH": "open", "VIEW": "full", "ALLOWED_HOSTS": "wow.example.org"})
    assert ui.App({"BIND": "127.0.0.1", "AUTH": "basic", "VIEW": "full", "ALLOWED_HOSTS": "wow.example.org",
                   **{k: v for k, v in BASIC.items() if k != "AUTH"}}).auth_mode == "basic"


def test_the_421_page_says_to_set_a_login():
    assert b"set a login" in guard.Hosts({}).refusal("evil.example")
