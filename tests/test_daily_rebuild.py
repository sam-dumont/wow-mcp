"""The daily rebuild of every static data file (owner, 2026-11-25): one list of
exports (tools/kb/rebuild.py), forever-db at its own release
(tools/kb/checkout.py, tools/kb/bump.py forever-db), ForeverDB.net every
day, every rebuilt file shipped in the image and released, and the server
saying which versions it serves (wow_forever_coach.dataversions)."""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "kb"))

import bump  # noqa: E402
import checkout  # noqa: E402
import rebuild  # noqa: E402
import watch  # noqa: E402

from tests import kbtest  # noqa: E402
from wow_forever_coach.kb import api  # noqa: E402


def state() -> dict:
    return watch.load_state()


# ------------------------------------------------------------------ the one list


def test_every_export_writes_committed_files_under_data():
    names = [e.name for e in rebuild.EXPORTS]
    assert len(names) == len(set(names))
    for e in rebuild.EXPORTS:
        assert e.outputs and all(o.startswith("data/") for o in e.outputs), e.name
        assert all((ROOT / o.rstrip("/")).exists() for o in e.outputs), e.name
        assert (ROOT / e.doc).is_file(), e.name
        assert set(e.inputs) <= set(watch.VERSIONS), e.name
        assert e.daily or e.manual or "{files}" in e.cmd, e.name


def test_every_rebuilt_file_ships_in_the_image():
    """A file the daily run rebuilds reaches people only through the image and
    the wheel: each one is COPYed and force-included."""
    docker = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    for out in rebuild.outputs():
        parents = [out.rstrip("/")] + ["/".join(out.split("/")[:i]) for i in range(2, out.count("/") + 1)]
        assert any(f"COPY {p} " in docker for p in parents), f"{out}: no COPY in the Dockerfile"
        assert any(f'"{p}" = ' in pyproject for p in parents), f"{out}: not force-included in the wheel"


def test_a_merged_rebuild_releases():
    """kb-release.yml runs on every file a kb-refresh PR writes."""
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "kb-release.yml").read_text())
    paths = wf[True]["push"]["paths"] if True in wf else wf["on"]["push"]["paths"]
    assert "data/**" in paths and "tools/polestar-tag" in paths and "tools/forever-db-tag" in paths
    assert all(o.startswith("data/") for o in rebuild.outputs())


def test_route_reference_checks_every_daily_export():
    """CI rebuilds what the daily run rebuilds, from the same list, and runs
    when any of its outputs or pins change."""
    text = (ROOT / ".github" / "workflows" / "route-reference.yml").read_text(encoding="utf-8")
    assert "tools/kb/rebuild.py run" in text and "--check" in text and "tools/kb/checkout.py" in text
    for e in rebuild.select():
        for o in e.outputs:
            assert f"- {o}" in text, f"{o} ({e.name}) doesn't start route-reference.yml"


def test_the_lane_runs_the_list_not_its_own():
    lane = (ROOT / "tools" / "kb" / "versions.sh").read_text(encoding="utf-8")
    assert "tools/kb/rebuild.py run" in lane
    for e in rebuild.EXPORTS:
        script = next(c for c in e.cmd if c.endswith((".py", ".mjs")))
        # class-reference: the client-build step's one read of the newest build.
        assert script not in lane or e.name == "class-reference", f"versions.sh runs {script} itself"
    # The daily rebuild runs on every watch run, a version moved or not.
    wf = (ROOT / ".github" / "workflows" / "kb-refresh.yaml").read_text(encoding="utf-8")
    step = wf[wf.index("- name: Versions and the daily rebuild"):]
    assert "steps.watch.outputs.kinds != ''" not in step.split("run:")[0]


def test_the_model_modes_and_the_watch_store_the_search_vectors_before_their_commit():
    # The run job (official, review, refresh, sweep) writes KB text, and the watch's exports move the data files
    # the index reads: both store the KB's vectors (tools/kb/embed.py, into the KB) before the commit that writes
    # the run's changes file (2026-12-08: review PR sam-dumont/wow-mcp#636 failed route-reference.yml's check without them).
    yaml = pytest.importorskip("yaml")
    steps = yaml.safe_load((ROOT / ".github" / "workflows" / "kb-refresh.yaml").read_text())["jobs"]["run"]["steps"]
    names = [s.get("name") for s in steps]
    vectors = steps[names.index("The KB's search vectors")]
    assert names.index("The KB's search vectors") < names.index("Commit and describe")
    assert "tools/kb/embed.py" in vectors["run"] and "--extra embeddings" in vectors["run"]
    commit = steps[names.index("Commit and describe")]["run"]
    assert commit.index("python -m wow_forever_coach.kb checkpoint") < commit.index("git add -A")
    lane = (ROOT / "tools" / "kb" / "versions.sh").read_text(encoding="utf-8")
    assert "tools/kb/embed.py" in lane and lane.index("tools/kb/embed.py") > lane.rindex("tools/kb/rebuild.py run")
    assert "kb-embeddings" not in {e.name for e in rebuild.EXPORTS}  # no file: the vectors live in the KB


def test_every_commit_of_a_refresh_run_writes_its_changes_file_first():
    """The KB isn't in git: what a run changed in it reaches its PR only as data/kb-changes/<run>.jsonl, written
    by `python -m wow_forever_coach.kb checkpoint`. Every `git add -A` of the workflow and of versions.sh follows one."""
    wf = (ROOT / ".github" / "workflows" / "kb-refresh.yaml").read_text(encoding="utf-8")
    adds = [m.start() for m in re.finditer(r"git add -A", wf)]
    assert adds
    for at in adds:
        step = wf[:at][wf[:at].rindex("- name:"):]
        if "wow_forever_coach.kb compact" in step:  # the weekly export writes the pin and removes changes files itself
            continue
        assert "python -m wow_forever_coach.kb checkpoint" in step, step[:80]
    assert wf.count("KB_CHANGES_NAME=") >= 2  # the build and the run job name their file
    lane = (ROOT / "tools" / "kb" / "versions.sh").read_text(encoding="utf-8")
    body = lane[lane.index("commit() {"):]
    body = body[:body.index("\n}\n")]
    assert body.index("checkpoint") < body.index("git add -A")
    assert lane.count("git add -A") == 1  # every commit goes through commit()


def test_the_docs_table_is_the_list():
    assert rebuild.table() in (ROOT / "docs" / "kb.md").read_text(encoding="utf-8")


def test_select_reads_the_inputs():
    names = {e.name for e in rebuild.select(["forever-db"])}
    assert {"forever-reference", "dungeon-quests", "kb-reference", "dungeon-wings"} <= names
    # Polestar's planner and rules run on the forever-db its addon carries (sam-dumont/wow-mcp#266);
    # the route trips still follow the forever reference and the wings (`reads`).
    assert not names & {"gear-reference", "route-reference"}
    route = next(e for e in rebuild.EXPORTS if e.name == "route-reference")
    assert "{polestar}" in route.cmd and "data/dungeons/wings.json" in route.reads
    assert not [e for e in rebuild.select() if not e.daily]
    order = [e.name for e in rebuild.EXPORTS]
    assert order.index("forever-reference") < order.index("dungeon-quests") < order.index("route-reference")


@pytest.mark.parametrize(("dirty", "exit_code"), [(False, 0), (True, 0), (True, 7)])
def test_check_preserves_the_tree_and_index(tmp_path, monkeypatch, dirty, exit_code):
    tree = tmp_path / "caller"
    tree.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=tree, check=True)
    output = tree / "data.txt"
    output.write_text("original")
    subprocess.run(["git", "add", "data.txt"], cwd=tree, check=True)
    if dirty:
        output.write_text("staged")
        subprocess.run(["git", "add", "data.txt"], cwd=tree, check=True)
        output.write_text("unstaged")
    # Even a generator that writes a partial file and then exits can't touch the caller.
    (tree / "input").write_text("original")
    cmd = (sys.executable, "-c", "from pathlib import Path; Path('data.txt').write_bytes(Path('input').read_bytes()); "
           f"raise SystemExit({exit_code})")
    export = rebuild.Export("test", cmd, ("data.txt",), (), "doc")
    before = output.read_bytes(), (tree / ".git/index").read_bytes()
    monkeypatch.setattr(rebuild, "ROOT", tree)
    assert rebuild.run([export], tmp_path, "lua", tmp_path / "work", check=True) == int(dirty)
    assert (output.read_bytes(), (tree / ".git/index").read_bytes()) == before


# ------------------------------------------------------------------ forever-db


def test_the_pin_is_the_known_release():
    s = state()
    assert (ROOT / "tools" / "forever-db-tag").read_text().strip() == s["forever_db"]["known"]
    assert watch.DATA_TAG.match(s["forever_db"]["known"])


def test_the_newest_final_data_release_is_taken():
    class GH:
        def list_releases(self, repo):
            return [{"tag_name": "v0.4.2.2"}, {"tag_name": "data-v2026.12.1", "prerelease": True},
                    {"tag_name": "data-v2026.11.10"}, {"tag_name": "data-v2026.11.2"}, {"tag_name": "client-v0.1.8"},
                    {"tag_name": "data-v2026.11.3; rm -rf /"}]

        def release_gone(self, repo, tag):
            return False

    assert watch.forever_db_release(GH(), "fitzforge/polestar") == "data-v2026.11.10"
    s = state()
    s["forever_db"]["known"] = "data-v2026.11.2"  # main's pin moves on; the fake releases are from November
    now = watch.current(s, None, GH(), ["forever-db"])
    assert now["forever-db"]["release"] == "data-v2026.11.10"
    assert watch.changes(s, now)["forever_db_tag"] == "data-v2026.11.10"


def zip_of(files: dict[str, bytes], version: str = "2026.11.9", prefix: str = "forever-db/") -> bytes:
    pkg = {"version": version, "resources": [{"path": p, "hash": "sha256:" + hashlib.sha256(b).hexdigest()}
                                              for p, b in files.items() if p.startswith("data/")]}
    files = {**files, "datapackage.json": json.dumps(pkg).encode(),
             "index.json": json.dumps({"version": version, "schemaVersion": 1, "clientBuild": "1.60.1.1"}).encode()}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for p, b in files.items():
            z.writestr(prefix + p, b)
    return buf.getvalue()


def sums(body: bytes, name: str = "forever-db-2026.11.9.zip") -> str:
    return f"{hashlib.sha256(body).hexdigest()}  {name}\n"


def test_exports_use_the_verified_release_when_an_addon_has_the_same_version(tmp_path, monkeypatch):
    from tools.forever_reference import upstream

    version = "2026.11.9"
    name = f"forever-db-{version}.zip"
    body = zip_of({"data/quest.jsonl": b"{}", "corrections/quests.json": b'{"88758":{"remove":true}}'})
    addon = tmp_path / "addon"
    bundled = addon / "forever-db"
    # The source checkout and release agree on index.json and compiled data.
    # The addon's corrections can already contain unpublished changes.
    checkout.unpack(body, sums(body), name, version, bundled)
    (bundled / checkout.VERIFIED).unlink()
    (bundled / "corrections/quests.json").write_text('{"2701":{"remove":true}}')
    reads = []

    def asset(url, *args):
        reads.append(url)
        return sums(body).encode() if url.endswith("/SHA256SUMS") else body

    monkeypatch.setattr(checkout, "get", asset)
    release = upstream.forever_db(version, tmp_path / "cache", addon)
    assert release != bundled and json.loads((release / "corrections/quests.json").read_text()) == {"88758": {"remove": True}}
    assert upstream.forever_db(version, tmp_path / "cache", addon) == release and len(reads) == 2
    overlay = tmp_path / "overlay"
    checkout.unpack(body, sums(body), name, version, overlay / "forever-db")
    assert upstream.forever_db(version, tmp_path / "cache", overlay) == overlay / "forever-db"
    (overlay / "forever-db/corrections/quests.json").write_text("{}")
    assert upstream.forever_db(version, tmp_path / "cache", overlay) == release and len(reads) == 2


def test_a_release_is_read_only_as_its_checksums_say(tmp_path):
    good = zip_of({"data/quest.jsonl": b'{"id":1}\n', "LICENSE": b"GPL"})
    idx = checkout.unpack(good, sums(good), "forever-db-2026.11.9.zip", "2026.11.9", tmp_path / "f")
    assert idx["version"] == "2026.11.9" and (tmp_path / "f" / "data" / "quest.jsonl").read_bytes() == b'{"id":1}\n'
    with pytest.raises(checkout.Refused, match="SHA256SUMS"):
        checkout.unpack(good, sums(b"other"), "forever-db-2026.11.9.zip", "2026.11.9", tmp_path / "g")
    with pytest.raises(checkout.Refused, match="its tag"):
        checkout.unpack(good, sums(good), "forever-db-2026.11.9.zip", "2026.11.8", tmp_path / "g")
    evil = zip_of({"data/quest.jsonl": b"x"}, prefix="forever-db/../")
    with pytest.raises(checkout.Refused, match="unexpected path"):
        checkout.unpack(evil, sums(evil), "forever-db-2026.11.9.zip", "2026.11.9", tmp_path / "g")
    # A data file that isn't what datapackage.json says.
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(good)) as z, zipfile.ZipFile(buf, "w") as out:
        for i in z.infolist():
            out.writestr(i, b'{"id":2}\n' if i.filename.endswith("quest.jsonl") else z.read(i))
    bad = buf.getvalue()
    with pytest.raises(checkout.Refused, match="datapackage"):
        checkout.unpack(bad, sums(bad), "forever-db-2026.11.9.zip", "2026.11.9", tmp_path / "g")
    assert not (tmp_path / "g").exists()


def test_a_forever_db_release_needs_a_person_when_its_terms_move(tmp_path):
    tp = (ROOT / "THIRD_PARTY.md").read_text(encoding="utf-8")
    approved = bump.approved_notice(tp)
    assert "independent sources" in approved and "Polestar's own notice" not in approved
    # A neighbouring component's credit is outside forever-db's notice.
    extra = tp.replace("## QuestieDB", "## Another component\n\nAnother copyright holder.\n\n## QuestieDB")
    assert bump.approved_notice(extra) == approved
    old, new = tmp_path / "old", tmp_path / "new"
    for d in (old, new):
        d.mkdir()
        (d / "LICENSE").write_text("GNU GENERAL PUBLIC LICENSE\nVersion 3\n")
        (d / "LICENSE-CC-BY-4.0.txt").write_text("Attribution 4.0 International\n")
    # THIRD_PARTY.md nests the notice's headings one level down: not a change.
    (new / "NOTICE.md").write_text("# NOTICE\n\n" + approved.replace("### ", "## "))
    idx = {"schemaVersion": 1}
    assert bump.check_forever_db(old, new, idx, idx, tp) == []
    (new / "NOTICE.md").write_text(approved + "\nAll rights reserved by a new source.\n")
    assert "NOTICE.md" in " ".join(bump.check_forever_db(old, new, idx, idx, tp))
    # A new credit GPL-3.0 can carry lands, noted for the PR (owner, 2026-12-11).
    notes = []
    (new / "NOTICE.md").write_text(approved + "\n- **A new source** (https://example.org), MIT.\n")
    assert bump.check_forever_db(old, new, idx, idx, tp, notes) == [] and "A new source" in notes[0]
    (new / "NOTICE.md").write_text(approved)
    (new / "LICENSE").write_text("Proprietary\n")
    assert "LICENSE" in " ".join(bump.check_forever_db(old, new, idx, idx, tp))
    (new / "LICENSE").write_text((old / "LICENSE").read_text())
    assert "schema" in " ".join(bump.check_forever_db(old, new, idx, {"schemaVersion": 2}, tp))


def test_a_compatible_notice_change_rewrites_third_partys_copy(tmp_path, monkeypatch):
    """The copy moves with the release, and allowed.py lets only that section and the version lines move."""
    import allowed

    tp_text = (ROOT / "THIRD_PARTY.md").read_text(encoding="utf-8")
    (tmp_path / "tools").mkdir()
    (tmp_path / "THIRD_PARTY.md").write_text(tp_text)
    notice = "# NOTICE\n\n" + bump.approved_notice(tp_text).replace("### ", "## ") + \
        "\n- **A new source** (https://example.org), MIT.\n"

    def fake(tag, dest):
        (dest).mkdir(parents=True)
        (dest / "NOTICE.md").write_text(notice)
        return {"version": tag.removeprefix("data-v"), "clientBuild": "1.60.1.71091", "schemaVersion": 1}

    monkeypatch.setattr(bump.checkout, "forever_db", fake)
    monkeypatch.setattr(bump, "check_forever_db", lambda *a: [])
    assert bump.forever_db("data-v2026.11.3", None, "data-v2026.11.2", root=tmp_path) == 0
    after = (tmp_path / "THIRD_PARTY.md").read_text()
    assert "A new source" in bump.approved_notice(after)
    assert allowed.line_problems("THIRD_PARTY.md", tp_text, after) == []
    assert allowed.line_problems("THIRD_PARTY.md", tp_text, after.replace("## QuestieDB", "## QuestieDB\nx"))


def test_the_bump_moves_the_pin_and_the_credit(tmp_path, monkeypatch):
    (tmp_path / "tools").mkdir()
    (tmp_path / "THIRD_PARTY.md").write_text((ROOT / "THIRD_PARTY.md").read_text(encoding="utf-8"))
    monkeypatch.setattr(bump.checkout, "forever_db", lambda tag, dest: dest.mkdir(parents=True) or {
        "version": tag.removeprefix("data-v"), "clientBuild": "1.60.1.71091", "schemaVersion": 1})
    monkeypatch.setattr(bump, "check_forever_db", lambda *a: [])
    assert bump.forever_db("data-v2026.11.3", None, "data-v2026.11.2", root=tmp_path) == 0
    assert (tmp_path / "tools" / "forever-db-tag").read_text() == "data-v2026.11.3\n"
    assert "`tools/forever-db-tag` (2026.11.3, client build 1.60.1.71091)" in (tmp_path / "THIRD_PARTY.md").read_text()
    assert bump.forever_db("data-v2026.11.4; x", str(tmp_path / "why.json"), "data-v2026.11.2", root=tmp_path) == 3


def test_a_moved_forever_db_is_accepted_at_the_checked_tag(tmp_path):
    p = tmp_path / "watch.json"
    p.write_text(json.dumps(state()))
    assert watch.main(["--state", str(p), "--accept", "forever-db", "--release", "data-v2026.11.2"]) == 0
    assert json.loads(p.read_text())["forever_db"]["known"] == "data-v2026.11.2"
    assert watch.main(["--state", str(p), "--accept", "forever-db", "--release", "v0.4.2.2"]) == 3
    # Without --state: the KB's own watch.json.
    with kbtest.over_real(tmp_path, {}):
        assert watch.main(["--accept", "forever-db", "--release", "data-v2026.11.2"]) == 0
        assert api.document("watch.json")["forever_db"]["known"] == "data-v2026.11.2"


# ------------------------------------------------------------------ ForeverDB.net, daily


def test_foreverdb_is_read_every_day():
    """2026-11-25: taken the day before, the weekly hold read the known value
    and the daily watch took nothing while the manifest had moved."""
    s = state()
    s["foreverdb"]["taken"] = watch.today().isoformat()
    fdb = watch.foreverdb()
    files = [{"path": p, "sha256": "c" * 64, "url": "downloads/addon-data/x.lua?v=1"} for p in fdb.READ]
    man = {"data": {"version": "2026-11-25.68f55f62", "files": files}}

    class Fetch:
        def get(self, url):
            return 200, json.dumps(man).encode()

    now = watch.current(s, Fetch(), None, ["foreverdb"])
    assert now["foreverdb"]["data"] == fdb.fingerprint(man) != s["foreverdb"]["known"]
    assert "foreverdb" in watch.changes(s, now)["kinds"]
    assert not hasattr(watch, "FOREVERDB_DAYS")


# ------------------------------------------------------------------ what the server says


def test_the_server_says_what_its_data_was_built_from():
    from wow_forever_coach import dataversions, redact

    v = dataversions.versions()
    src = json.loads((ROOT / "data" / "foreverdb" / "item-sources.json").read_text())["source"]
    fref = json.loads((ROOT / "data" / "forever-reference.json").read_text())["source"]
    assert v["foreverdb"]["data_version"] == src["data_version"]
    assert v["forever_db"]["version"] == fref["forever_db"]["version"]
    assert re.fullmatch(r"v\d+(\.\d+)+", v["polestar"])
    assert set(v["client_build"]) == {"zones", "spells", "items", "crafting"}
    # Said exactly when a hotfix-cache table waits for a person's rerun: tests/test_client_builds.py holds the
    # daily ones at the watched build, and the watch lands while those three lag (sam-dumont/wow-mcp#761).
    assert ("client_build_mixed" in v) == bool(dataversions.lagging(ROOT / "data"))
    craft = json.loads((ROOT / "data/craft-reference.json").read_text())
    assert v["client_build"]["crafting"] == craft["source"]["client_tables"]["build"]
    assert v["foreverdb"]["fingerprint"] == src["fingerprint"]
    assert v["foreverdb"]["addon_version"] == src["addon_version"]
    talent_order = json.loads((ROOT / "data/wowsims-talents.json").read_text())
    assert v["wowsims"] == {k: talent_order[k] for k in ("exporter", "sim")}
    checked = {a["name"]: a["known"] for a in state()["addons"] if a.get("repo") and a.get("known")}
    assert v["checked_addons"] == checked
    assert {"Questie", "WoWSims Exporter"} <= set(checked)
    assert v["checked"] == state()["checked"]
    learning = api.document("professions/learning.json")
    assert v["profession_file_versions"] == {name: row["version"] for name, row in learning["foreverdb"]["files"].items()}
    assert v["observations"]["profession_latest_capture_build"] == learning["eg_link"]["latest_build"]
    assert v["observations"]["gear_eg_link_commit"] == fref["reviewed_loot"]["eg_link_commit"]
    assert v["watched_client_build"] == state()["client_build"]["known"]
    classes = json.loads((ROOT / "data/class-reference.json").read_text())["source"]
    weights = json.loads((ROOT / "data/foreverdb-weights.json").read_text())["source"]
    # The hotfix pin is written only at the build it was read for (tools/class_reference/export.py): a newer
    # client build drops it, and the server then says none (2026-12-05, sam-dumont/wow-mcp#533 at build 71309).
    assert v.get("spell_hotfix_push") == (classes["client"].get("hotfix") or {}).get("push")
    assert v["foreverdb"]["weights_fetched"] == weights["fetched"]
    for name, group in (("news", "digests"), ("community", "weeks")):
        digests = api.document(f"{name}.json")[group]
        assert v["kb_digest_week"][name] == max(row["week"] for row in digests)
    pub = redact.public("config", {"view": "public", "debug": True, "data_versions": v})
    assert pub["data_versions"] == v and "debug" not in pub
    assert redact.zogzog("config", {"view": "zogzog", "data_versions": v})["data_versions"] == v


def test_data_status_reads_dates_from_the_bundle_without_a_character(tmp_path, monkeypatch, capsys):
    from wow_forever_coach import __version__, cli, dataversions

    monkeypatch.setattr(dataversions, "DATA_DIRS", (tmp_path,))
    with kbtest.use(tmp_path, {}, name="empty.db"):
        assert cli.main(["data-status"]) == 0
    assert json.loads(capsys.readouterr().out) == {"version": __version__, "data_versions": {}}
    with kbtest.use(tmp_path, {"research/dungeons.json": {"statements": [
            {"last_verified": "2026-10-01"}, {}, {"last_verified": "2026-11-01"}]}}):
        first = dataversions.versions()["kb_statement_reviews"]
        assert first == {"oldest": "2026-10-01", "newest": "2026-11-01"}
        api.put_document("research/new.json", {"statements": [{"last_verified": "2026-11-26"}]})
        assert dataversions.versions()["kb_statement_reviews"]["newest"] == "2026-11-26"


def test_the_release_note_names_forever_db_and_the_rebuild():
    sys.path.insert(0, str(ROOT / "tools" / "release"))
    import kb

    before, after = state(), state()
    after["forever_db"]["known"] = "data-v2026.11.3"
    after["foreverdb"]["known"] = "x"
    c = kb.Change(1, "watch", before, after, ("data/forever-reference.json", "data/wowsims-talents.json"))
    moved = kb.parts([c])
    assert "forever-db 2026.11.3" in moved and "ForeverDB.net data" in moved
    assert "data rebuilt: forever-reference, wowsims-talents" in moved


def test_reads_name_daily_outputs():
    daily = {o for e in rebuild.select() for o in e.outputs}
    for e in rebuild.EXPORTS:
        assert set(e.reads) <= daily, e.name


def test_an_export_whose_input_moved_runs_again(tmp_path, monkeypatch):
    """forever-db 2026.11.2: the wings moved after the route reference had read
    them, so the route reference runs once more (rebuild.run's passes)."""
    ran: list[str] = []
    state = {"data/dungeons/wings.json": "old"}

    def command(e, values):
        ran.append(e.name)
        if e.name == "dungeon-wings":
            state["data/dungeons/wings.json"] = "new"  # moves once, then stays
        return ["true"]

    monkeypatch.setattr(rebuild.subprocess, "run",
                        lambda cmd, **k: type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})())
    monkeypatch.setattr(rebuild, "command", command)
    monkeypatch.setattr(rebuild, "_digest", lambda root, paths: tuple(state.get(p, p) for p in paths))
    monkeypatch.setitem(rebuild.FETCH, "cmangos", lambda w: w)
    picked = [e for e in rebuild.EXPORTS if e.name in ("route-reference", "dungeon-wings")]
    assert rebuild.run(picked, tmp_path, "lua5.4", tmp_path / "w") == 0
    assert ran == ["route-reference", "dungeon-wings", "route-reference"]


def test_client_tables_at_different_builds_are_said_not_left_to_spot(tmp_path):
    """2026-12-10: data_status listed zones and spells at 71346, items and crafting at 71139, and nothing said
    so. Mixed builds now come with a sentence naming the ones behind the watch."""
    from wow_forever_coach import dataversions

    (tmp_path / "class-reference.json").write_text(json.dumps({"source": {"client": {"build": "1.60.1.200"}}}))
    (tmp_path / "game-items.json").write_text(json.dumps({"source": {"build": "1.60.1.100"}}))
    with kbtest.use(tmp_path, {"watch.json": {"client_build": {"known": "1.60.1.200"}}}):
        v = dataversions.build(tmp_path)
        (tmp_path / "game-items.json").write_text(json.dumps({"source": {"build": "1.60.1.200"}}))
        assert "client_build_mixed" not in dataversions.build(tmp_path)
    assert v["client_build"] == {"spells": "1.60.1.200", "items": "1.60.1.100"}
    assert v["client_build_mixed"] == ("client tables at different builds: spells 1.60.1.200, items 1.60.1.100; the "
                                       "watch took 1.60.1.200: items predate it, so their data may miss the changes "
                                       "since; held at their build until a person reruns them with a client at the "
                                       "watched one: items 1.60.1.100 (tools/game_items/export.py --dbcache "
                                       "<DBCache.bin>)")

