"""A Polestar bump that changes no data marks no finding "to revalidate"; one that changes a byte of any file it
regenerates does (wow_forever_coach.analysis.manifest reference_data, owner 2026-12-01: Polestar 0.4.4 to 0.4.4.1 marked
every kept finding for its version strings)."""

from __future__ import annotations

import copy
import gzip
import json
import subprocess
from pathlib import Path

import pytest

from wow_forever_coach.analysis import manifest as M
from wow_forever_coach.analysis import statefiles

ROOT = Path(__file__).resolve().parents[1]
KINDS = ["gear", "kb_polestar", "route"]


def _load(name: str) -> dict:
    raw = (ROOT / "data" / name).read_bytes()
    return json.loads(gzip.decompress(raw) if name.endswith(".gz") else raw)


@pytest.fixture(scope="module")
def bundled():
    return {n: _load(n) for n in M.POLESTAR_FILES}


def _digest(files: dict) -> str:
    return M.polestar_digest({n: M.content_digest(d, n) for n, d in files.items()})


def _version_only(d: dict, name: str) -> dict:
    """A file as a version-only bump writes it: Polestar's tag and commit, and every source line, moved."""
    d = copy.deepcopy(d)
    for k in ("polestar", "sources") if name == "dungeons/wings.json" else ("polestar",):
        if isinstance(d.get(k), dict):
            d[k] = {**d[k], "tag": "v9.9.9", "commit": "0" * 40}
    if isinstance(d.get("source"), str):
        d["source"] += " (v9.9.9)"
    for doc in d.get("docs") or []:
        if isinstance(doc, dict) and isinstance(doc.get("source"), str):
            doc["source"] += " (v9.9.9)"
    return d


def _build(tag: str, digest: str | None) -> dict:
    m = {"prep_version": 1, "semantic_hash": "s", "settings": {},
         "reference": {"kb_polestar": tag, "route": tag, "gear": tag, "forever_db": "2026.11.2"}}
    if digest is not None:
        m["reference_data"] = {"polestar": digest}
    return m


def test_a_version_only_bump_of_every_file_marks_nothing(bundled):
    old = _digest(bundled)
    new = _digest({n: _version_only(d, n) for n, d in bundled.items()})
    assert old == new
    assert M.changed(_build("v1.0", old), _build("v9.9.9", new)) == []


@pytest.mark.parametrize("name", M.POLESTAR_FILES)
def test_one_value_moved_in_any_regenerated_file_marks_the_polestar_kinds(name, bundled):
    moved = copy.deepcopy(bundled)
    key = next(k for k in moved[name] if k not in (*M.PROVENANCE, *M.FILE_PROVENANCE.get(name, ())) and k != "schema")
    moved[name][key] = {"moved": True}
    assert M.changed(_build("v1.0", _digest(bundled)), _build("v9.9.9", _digest(moved))) == [
        f"{k} v1.0 -> v9.9.9" for k in KINDS]


def test_a_craft_price_moved_marks_a_gold_spend_finding(bundled):
    """0.4.3.1 to 0.4.4 changed only the profession guides' prices: a finding over spend_copper reads them."""
    moved = copy.deepcopy(bundled)
    row = next(iter(moved["craft-reference.json"]["vendor"]))
    moved["craft-reference.json"]["vendor"][row] = moved["craft-reference.json"]["vendor"][row] + 1
    assert M.changed(_build("v1.0", _digest(bundled)), _build("v1.1", _digest(moved))) != []


def test_one_gear_item_source_moved_marks_the_polestar_kinds(bundled):
    """gear-reference.json's `sources` is where each item comes from, content the gear advice reads."""
    moved = copy.deepcopy(bundled)
    srcs = moved["gear-reference.json"]["sources"]
    item = next(iter(srcs))
    srcs[item] = [*srcs[item], {"moved": True}] if isinstance(srcs[item], list) else {"moved": True}
    assert M.changed(_build("v1.0", _digest(bundled)), _build("v1.1", _digest(moved))) == [
        f"{k} v1.0 -> v1.1" for k in KINDS]


def test_a_build_without_a_digest_compares_its_version_as_before():
    assert M.changed(_build("v0.4.3.1", None), _build("v0.4.4.1", None)) == [
        f"{k} v0.4.3.1 -> v0.4.4.1" for k in KINDS]


def test_a_manifest_kept_before_digests_compares_on_what_its_release_held():
    """0.13.9 shipped manifests with tags only: KNOWN gives their releases' digests."""
    # A later version-only release, against a finding judged under v0.4.4.1 before digests: same data.
    assert M.changed(_build("v0.4.4.1", None), _build("v0.4.4.2", M.KNOWN["v0.4.4.1"])) == []
    # v0.4.4 to v0.4.4.1 moved the craft reference's pattern and vendor prices: marked, rightly.
    assert M.changed(_build("v0.4.4", None), _build("v0.4.4.1", M.KNOWN["v0.4.4.1"])) == [
        f"{k} v0.4.4 -> v0.4.4.1" for k in KINDS]


def test_the_known_digests_are_the_files_at_those_releases():
    for rev, tag in (("c668cd5d~1", "v0.4.4"), ("c668cd5d", "v0.4.4.1")):
        files = {}
        for n in M.POLESTAR_FILES:
            r = subprocess.run(["git", "-C", str(ROOT), "show", f"{rev}:data/{n}"], capture_output=True)
            if r.returncode:
                pytest.skip("no git history for the releases (a shallow clone)")
            files[n] = json.loads(gzip.decompress(r.stdout) if n.endswith(".gz") else r.stdout)
        assert M.KNOWN[tag] == _digest(files), tag


def _state(judged_tag: str, why: list[str]) -> tuple[dict, dict]:
    from wow_forever_coach.analysis import prep

    judged = {**_build(judged_tag, None), "id": "old"}
    last = {**_build("v0.4.4.2", M.KNOWN["v0.4.4.1"]), "id": "new"}
    for m in (judged, last):
        m["prep_version"], m["semantic_hash"] = prep.PREP_VERSION, M.semantic_hash()
    f = {"manifest": "old", "text": "x", "revalidate": {"since": "2026-12-01T06:00:00+00:00", "why": why}}
    return {"manifests": {"old": judged, "new": last}, "runs": [{"manifest": "new"}], "findings": {"k": f}}, f


def test_a_finding_marked_for_a_version_alone_is_the_rechecks_again():
    """A finding a version-only bump marked: on load (migrate) its reasons are said again against what the
    server serves; the data is the same, so it holds again and the next recheck runs it."""
    state, f = _state("v0.4.4.1", [f"{k} v0.4.4.1 -> v0.4.4.2" for k in KINDS])
    statefiles.migrate(state)
    assert f["revalidate"]["why"] == [statefiles.HOLDS_AGAIN] and not statefiles.awaits_analysis(f)


def test_a_finding_marked_by_the_v0441_bump_still_waits_for_an_analysis():
    """0.4.4.1 moved the craft reference's prices: a finding judged under v0.4.4 keeps its mark."""
    state, f = _state("v0.4.4", [f"{k} v0.4.4 -> v0.4.4.1" for k in KINDS])
    statefiles.migrate(state)
    assert statefiles.awaits_analysis(f) and "route v0.4.4 -> v0.4.4.2" in f["revalidate"]["why"]
