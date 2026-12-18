"""The 3D view's game files sent by the shipper (wow_forever_coach.assets, the
/install/assets routes, shipper ship_assets): the upload password, the
limits, one file id stored once, each person's files in their own folder
and gone with them. Every file here is made-up bytes (tests/casc_fixture.py)."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests import casc_fixture as cf
from tests.test_shipper_casc import BODY, CHAR, ITEM_DB2, PARENT, PSTAND, SKEL, SKIN0, STAND, TEX, WALK
from tests.test_shipper_casc import install as casc_install
from tests.test_tenancy import FRIEND, OWNER, TenantVL, as_user
from wow_forever_coach import assets, tenancy, ui

PW = "assets-password-long-enough"
BUILD = "1.60.1.70959"
AUTH = {"Authorization": ui._basic("wow", PW).decode()}


def table(name: str) -> bytes:
    return b"WDC5" + name.encode() * 8


def model() -> bytes:
    return cf.m2(skins=(SKIN0,), textures=(TEX,), skel=SKEL, anims=((0, 0, STAND),))


def post(srv, path, body, headers=None, sha=True):
    h = {**AUTH, **(headers or {})}
    if sha:
        h["X-Content-SHA256"] = hashlib.sha256(body).hexdigest()
    return srv.get(path, headers=h, method="POST", data=body)


@pytest.fixture
def one(run_app, tmp_path):
    app = ui.App({"BIND": "127.0.0.1", "VIEW": "full", "AUTH": "none", "VL_URL": "http://vl.invalid",
                  "INGEST_PASSWORD": PW, "MCP_PUBLIC_URL": "", "MODEL3D_CACHE_DIR": str(tmp_path / "cache"),
                  "MODEL3D_ASSETS_DIR": str(tmp_path / "assets")})
    srv = run_app(app)
    srv.app = app
    return srv


def test_share_stamp_and_table_cache_track_same_build_changes(tmp_path, monkeypatch):
    store = assets.Store(tmp_path / "local")
    requested = []

    def remote_get(self, path):
        class Reply:
            def reply(self, status, data, mime=None):
                return data if status == 200 else None

        requested.append(path)
        return assets.share_route(Reply(), store.root, path)

    monkeypatch.setattr(assets.RemoteStore, "_get", remote_get)

    def client():
        return assets.RemoteStore("https://share.invalid/assets/owner/", {}, tmp_path / "cache")

    store.put_table("ChrModel", BUILD, table("first"))
    first = client()
    assert first.table("ChrModel") == table("first") and first.stamp() == store.stamp()
    store.put_file(TEX, b"BLP2texture")
    more = client()
    assert more.stamp()[:2] == first.stamp()[:2] and more.stamp()[2] != first.stamp()[2]
    assert more.table("ChrModel") == table("first")
    assert requested.count("table/ChrModel") == 1  # a new texture doesn't invalidate the table
    store.put_table("ChrModel", BUILD, table("replacement"))
    latest = client()
    assert latest.stamp()[1] != more.stamp()[1] and latest.table("ChrModel") == table("replacement")
    assert requested.count("table/ChrModel") == 2


def test_upgrading_the_server_requests_only_its_new_spell_tables(tmp_path):
    from wow_forever_coach import spellart

    store = assets.Store(tmp_path)
    for name in assets.TABLES.keys() - spellart.TABLES.keys():
        store.put_table(name, BUILD, table(name))
    assert store.tables_needed(BUILD) == {n: assets.TABLES[n] for n in spellart.TABLES}
    store.put_table("SpellMisc", BUILD, table("SpellMisc"))
    assert "SpellMisc" not in store.tables_needed(BUILD) and "SpellVisualKit" in store.tables_needed(BUILD)


def test_store_tables_follow_the_build(tmp_path):
    s = assets.Store(tmp_path)
    assert s.tables_needed(BUILD) == assets.TABLES
    s.put_table("ChrModel", BUILD, table("ChrModel"))
    assert "ChrModel" not in s.tables_needed(BUILD)
    assert s.tables_needed("1.60.1.99999") == assets.TABLES  # another build wants them all again
    s.put_table("Item", "1.60.1.99999", table("Item"))
    assert s.table("ChrModel") is None and s.table("Item") == table("Item")  # the old build's went
    for name, build, data, status in (("NotATable", BUILD, table("x"), 404), ("Item", "latest", table("x"), 400),
                                      ("Item", BUILD, b"BLP2" + bytes(8), 415)):
        with pytest.raises(assets.Refused) as e:
            s.put_table(name, build, data)
        assert e.value.status == status


def test_store_room_and_dedupe(tmp_path):
    s = assets.Store(tmp_path, max_mb=1)
    assert s.put_file(CHAR, model()) == "m2"
    used = s.used()
    s.put_file(CHAR, model() + b"different bytes, same id")  # a file id's content never changes: kept once
    assert s.used() == used
    with pytest.raises(assets.Refused) as e:
        s.put_file(BODY, b"BLP2" + bytes(1024 * 1024))
    assert e.value.status == 507 and s.path(BODY) is None
    assert s.refs() == {SKIN0, TEX, SKEL, STAND}


def test_a_raw_anim_is_taken_when_a_stored_model_names_it(tmp_path):
    """Forever's HD gnome keeps its emotes in .anim files with no header (an
    M2 without a skeleton): 48 of them were refused (415) on the owner's own
    data until the store asked the models that name them."""
    raw = bytes(4) + b"!\x00\x00\x00C\x00\x00\x00" + bytes(64)  # how one starts on the real client
    talk, walk, swim = 900941, 900950, 900951
    assert assets.kind_of(raw) is None and assets.kind_of(raw, anim=True) == "anim"
    s = assets.Store(tmp_path)
    for fid in (talk, walk, swim):  # no model names them yet
        with pytest.raises(assets.Refused) as e:
            s.put_file(fid, raw)
        assert e.value.status == 415
    s.put_file(CHAR, cf.m2(skins=(SKIN0,), anims=((60, 0, talk), (4, 0, walk), (42, 0, swim))))
    assert {talk, walk} <= s.refs() and swim not in s.refs()
    assert s.put_file(talk, raw) == "anim" and s.read(talk) == raw
    assert s.put_file(walk, raw) == "anim"
    with pytest.raises(assets.Refused):
        s.put_file(swim, raw)
    # A new Store on the same folder (a restart) knows it from the stored model.
    assert assets.Store(tmp_path).put_file(talk, raw) == "anim"
    # The still pictures never ask for the moves' files.
    have, missing = assets.closure({CHAR}, s.read, animations=assets.STILL)
    assert talk not in have and talk not in missing


def test_model_refs_match_the_shippers(shipper):
    for data in (model(), cf.m2(skins=(1, 2), textures=(3, 4), skel=0, anims=((0, 0, 5), (4, 0, 6), (0, 2, 7))),
                 cf.skel(parent=PARENT, anims=((0, 0, 8), (1, 0, 9))), cf.skel(), b"MD21", b""):
        assert assets.model_refs(data) == shipper.model_refs(data)
    # Keep every variation the viewer can play, including the mount's gaits and seated rider.
    anims = ((0, 0, 8), (15, 0, 10), (15, 3, 11), (4, 0, 12), (66, 0, 13), (60, 1, 14),
             (5, 0, 20), (91, 0, 21), (42, 0, 22))
    hands = cf.skel(parent=PARENT, anims=anims)
    assert assets.model_refs(hands) == shipper.model_refs(hands) == {PARENT, 8, 10, 11, 12, 13, 14, 20, 21}
    assert shipper.CASC_ANIMATIONS == assets.ANIMATIONS


def test_the_viewer_plays_only_the_animations_the_server_asks_for():
    """draw.js's M3D.ANIMATIONS (Stand, HandsClosed, every Idle move for any
    weapon) is the server's ANIMATIONS: a move added to the viewer without
    its .anim files would never play for a real player."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    m3d = Path(__file__).resolve().parent.parent / "web" / "model3d" / "m3d"
    order = [n.strip() for n in (m3d / "ORDER.txt").read_text().splitlines() if n.strip()]
    js = ("const fs = require('fs'), path = require('path'), vm = require('vm');"
          f"for (const f of {json.dumps(order)})"
          f" vm.runInThisContext(fs.readFileSync(path.join({json.dumps(str(m3d))}, f), 'utf8'), {{ filename: f }});"
          "process.stdout.write(JSON.stringify(M3D.ANIMATIONS));")
    out = subprocess.run([node, "-"], input=js, text=True, capture_output=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert set(json.loads(out.stdout)) == assets.ANIMATIONS


def test_routes_on_a_one_person_server(one):
    app = one.app
    assert one.get(f"/install/assets/need?build={BUILD}")[0] == 401
    assert one.get("/install/assets/need?build=latest", headers=AUTH)[0] == 400
    code, _, body = one.get(f"/install/assets/need?build={BUILD}", headers={**AUTH, "Host": "any-name.example"})
    need = json.loads(body)
    assert code == 200 and need["tables"] == assets.TABLES and need["files"] == []
    assert post(one, f"/install/assets/table/ChrModel?build={BUILD}", table("ChrModel"))[0] == 200
    assert post(one, f"/install/assets/table/ChrModel?build={BUILD}", b"nope")[0] == 415

    app.assets.wanted = lambda: {CHAR}  # the character assembly's answer
    need = json.loads(one.get(f"/install/assets/need?build={BUILD}", headers=AUTH)[2])
    assert need["files"] == [CHAR] and "ChrModel" not in need["tables"]
    assert post(one, f"/install/assets/file/{BODY}", b"BLP2" + bytes(64))[0] == 409  # never asked for
    assert post(one, f"/install/assets/file/{CHAR}", model(), {"X-Content-SHA256": "0" * 64}, sha=False)[0] == 400
    assert post(one, f"/install/assets/file/{CHAR}", b"PK\x03\x04 not a model")[0] == 415
    app.assets.wanted = lambda: {CHAR, BODY}
    code, _, body = post(one, f"/install/assets/file/{CHAR}", model())
    assert code == 200 and json.loads(body) == {"stored": CHAR, "kind": "m2"}
    # What the model names comes next, without the character assembly knowing it.
    need = json.loads(one.get(f"/install/assets/need?build={BUILD}", headers=AUTH)[2])
    assert need["files"] == sorted({BODY, SKIN0, TEX, SKEL, STAND})
    assert post(one, f"/install/assets/file/{SKEL}", cf.skel(parent=PARENT))[0] == 200
    # Over the size limit: refused on the Content-Length, before the body.
    c = http.client.HTTPConnection(one.base.split("//", 1)[1], timeout=10)
    c.request("POST", f"/install/assets/file/{TEX}", headers={**AUTH, "Content-Length": str(assets.MAX_FILE + 1)})
    assert c.getresponse().status == 413
    c.close()
    assert one.get(f"/install/assets/file/{TEX}", headers=AUTH)[0] == 404  # nothing to read back
    assert (Path(app.assets.store.root) / "files" / f"{CHAR}.m2").read_bytes() == model()


def test_routes_off_without_the_upload_password_or_the_3d_view(run_app, tmp_path):
    base = {"BIND": "127.0.0.1", "VIEW": "full", "AUTH": "none", "VL_URL": "http://vl.invalid", "MCP_PUBLIC_URL": "",
            "MODEL3D_CACHE_DIR": str(tmp_path / "cache")}
    for env in (base, {**base, "INGEST_PASSWORD": PW, "MODEL3D": "off"}):
        srv = run_app(ui.App(env))
        assert srv.get(f"/install/assets/need?build={BUILD}", headers=AUTH)[0] == 404


@pytest.fixture
def several(run_app, tmp_path):
    vl = TenantVL()
    master = tmp_path / "master.key"
    master.write_text(tenancy.b64u(b"m" * 32))
    friends = tmp_path / "friends.json"
    friends.write_text(json.dumps({FRIEND: "mira", "friend-3": "pip"}))
    env = {"BIND": "127.0.0.1", "VIEW": "full", "AUTH": "proxy", "PROXY_TRUSTED_CIDRS": "127.0.0.1/32",
           "VL_URL": vl.url, "VM_URL": vl.url, "FRIENDS_VL_URL": vl.url, "WOW_STATE_DIR": str(tmp_path / "state"),
           "WOW_OWNER_SUB": OWNER, "WOW_OWNER_SLUG": "sam", "WOW_FRIENDS_FILE": str(friends),
           "SITE_DOMAIN": "m.example", "PUBLIC_URL": "https://wow-full.m.example",
           "ZOGZOG_MASTER_KEY_FILE": str(master), "ZOGZOG_KEY_FILE": str(tmp_path / "owner-zogzog.key"),
           "MODEL3D_CACHE_DIR": str(tmp_path / "cache"), "ANALYSIS_STATE_DIR": str(tmp_path / "owner-analysis"),
           "INGEST_DAILY_MB": str(3000 / 1024 / 1024)}
    app = ui.App(env)
    t = ui.tenancy_of(env, app)
    srv = run_app(app)
    srv.srv.RequestHandlerClass = ui.make_handler(app, t)
    srv.t = t
    for sub in (FRIEND, "friend-3"):
        srv.get("/api/me", headers=as_user(sub))
    yield srv
    vl.close()
    assert vl.untagged == []


def auth_of(srv, sub, slug):
    _, token = srv.t.registry.redeem(srv.t.registry.new_code(sub))
    return {"Authorization": "Basic " + base64.b64encode(f"{slug}:{token}".encode()).decode()}


def test_each_person_their_own_files(several):
    t = several.t
    mira, pip = t.registry.get(FRIEND), t.registry.get("friend-3")
    a_mira, a_pip = auth_of(several, FRIEND, "mira"), auth_of(several, "friend-3", "pip")
    t.app_for(mira).assets.wanted = lambda: {CHAR}
    t.app_for(pip).assets.wanted = lambda: set()
    data = model()
    sha = {"X-Content-SHA256": hashlib.sha256(data).hexdigest()}
    assert several.get(f"/install/assets/file/{CHAR}", headers={**a_mira, **sha}, method="POST", data=data)[0] == 200
    assert (t.user_dir(mira) / "assets" / "files" / f"{CHAR}.m2").is_file()
    # Pip's server never asked for it and never sees Mira's.
    assert several.get(f"/install/assets/file/{CHAR}", headers={**a_pip, **sha}, method="POST", data=data)[0] == 409
    assert t.app_for(pip).assets.store.have() == set()
    need = json.loads(several.get(f"/install/assets/need?build={BUILD}", headers=a_pip)[2])
    assert need["files"] == []
    # The day's budget is /ingest's (3000 bytes here): spent by what was stored.
    big = b"BLP2" + bytes(2990)
    t.app_for(mira).assets.wanted = lambda: {CHAR, BODY, TEX}
    h = {**a_mira, "X-Content-SHA256": hashlib.sha256(big).hexdigest()}
    assert several.get(f"/install/assets/file/{BODY}", headers=h, method="POST", data=big)[0] == 429
    assert several.get(f"/install/assets/file/{BODY}", headers={**a_pip, "X-Content-SHA256": h["X-Content-SHA256"]},
                       method="POST", data=big)[0] == 409  # pip's own budget, pip's own rules
    # Removing Mira takes her files.
    tenancy.delete_tenant(t, mira)
    assert not (t.user_dir(mira) / "assets").exists()


def test_the_shipper_sends_what_the_server_asks(one, shipper, tmp_path, monkeypatch):
    root = casc_install(tmp_path, shipper)
    monkeypatch.setattr(shipper, "WOW", root / "_forever_")
    monkeypatch.setattr(shipper, "LOG", tmp_path / "wow-forever-coach.log")
    monkeypatch.setattr(shipper, "DRY", False)
    monkeypatch.setattr(shipper, "CONFIG", {"ship": {"url": one.base + "/ingest", "user": "wow", "password": PW}})
    store = one.app.assets.store
    one.app.assets.wanted = lambda: {CHAR, BODY}
    # Tables go by file id (Forever's root has no names): the made-up
    # install has Item at ITEM_DB2, and no ChrModel.
    monkeypatch.setattr(assets, "TABLES", {"Item": ITEM_DB2, "ChrModel": 999999})
    state: dict = {}
    assert shipper.ship_assets(state, now=1000) == "sent"
    # Rounds: the character and the texture asked for, then the skin,
    # texture, skeleton and animation the model names, the parent skeleton,
    # its animation and the walking gait.
    assert store.have() == {CHAR, BODY, SKIN0, TEX, SKEL, PARENT, STAND, PSTAND, WALK}
    assert store.table("Item") == b"WDC5" + b"rows" * 50 and store.build() == "1.60.1.70959"
    assert store.table("ChrModel") is None and ITEM_DB2 not in store.have()
    assert shipper.ship_assets(state, now=1001) is None  # 15 minutes between runs
    assert shipper.ship_assets(state, now=1000 + shipper.ASSETS_EVERY_S) == "nothing new"
    monkeypatch.setattr(shipper, "CONFIG", {**shipper.CONFIG, "model3d_files": False})
    assert shipper.ship_assets({}, now=0) is None


def test_a_forever_hd_character_model_fits():
    """Forever's HD character models are 17-28 MB with their animations
    (rc.2 on the lab: four of them over a 16 MB cap, never sent)."""
    assert assets.MAX_FILE >= 32 * 1024 * 1024
