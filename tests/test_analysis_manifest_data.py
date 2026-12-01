"""A reference bump that changes no data marks no finding "to revalidate"; one that changes a byte of a kind's
data does (wowstats.analysis.manifest reference_data, owner 2026-12-01: Polestar 0.4.4 to 0.4.4.1 marked every
kept finding for a version string)."""

from __future__ import annotations

import copy
import gzip
import json
import subprocess
from pathlib import Path

import pytest

from wowstats import analysis
from wowstats.analysis import manifest as M

ROOT = Path(__file__).resolve().parents[1]
FILES = {"kb_polestar": "data/kb-reference.json.gz", "route": "data/route-reference.json",
         "gear": "data/gear-reference.json"}


def _load(path: Path) -> dict:
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def _build(tag: str, data: dict | None) -> dict:
    m = {"prep_version": 1, "semantic_hash": "s", "settings": {},
         "reference": {"kb_polestar": tag, "route": tag, "gear": tag, "forever_db": "2026.11.2"}}
    if data is not None:
        m["reference_data"] = data
    return m


@pytest.fixture(scope="module")
def bundled():
    return {k: _load(ROOT / p) for k, p in FILES.items()}


def _version_only(kind: str, d: dict) -> dict:
    """The file as a version-only bump writes it: Polestar's tag, commit and every source line moved."""
    d = copy.deepcopy(d)
    d["polestar"] = {**(d.get("polestar") or {}), "tag": "v9.9.9", "version": "9.9.9", "commit": "0" * 40}
    if "source" in d:
        d["source"] = f"{d['source']} (v9.9.9)"
    for doc in d.get("docs") or []:
        if isinstance(doc, dict) and "source" in doc:
            doc["source"] = doc["source"].replace("Polestar v", "Polestar v9.9.9 was v")
    return d


def _one_byte(kind: str, d: dict) -> dict:
    """The same file with one data value moved."""
    d = copy.deepcopy(d)
    key = next(k for k in d if k not in M.PROVENANCE and k != "schema")
    d[key] = {"moved": True} if not isinstance(d[key], dict) else {**d[key], "moved": True}
    return d


@pytest.mark.parametrize("kind", M.DATA_KINDS)
def test_same_data_under_a_new_version_marks_nothing(kind, bundled):
    d = bundled[kind]
    old, new = M.content_digest(d), M.content_digest(_version_only(kind, d))
    assert old == new
    judged, now = _build("v1.0", {kind: old}), _build("v1.0", {kind: new})
    now["reference"][kind] = "v9.9.9"
    assert M.changed(judged, now) == []


@pytest.mark.parametrize("kind", M.DATA_KINDS)
def test_one_byte_of_a_kinds_data_marks_it(kind, bundled):
    d = bundled[kind]
    judged, now = _build("v1.0", {kind: M.content_digest(d)}), _build("v1.0", {kind: M.content_digest(_one_byte(kind, d))})
    now["reference"][kind] = "v9.9.9"
    assert M.changed(judged, now) == [f"{kind} v1.0 -> v9.9.9"]


def test_a_kind_without_a_digest_compares_its_version_as_before():
    judged, now = _build("v0.4.3.1", None), _build("v0.4.4.1", None)
    assert M.changed(judged, now) == [f"{k} v0.4.3.1 -> v0.4.4.1" for k in ("gear", "kb_polestar", "route")]


def test_a_finding_judged_under_v044_before_digests_compares_on_content():
    """0.13.9 shipped v0.4.4 with no reference_data in its manifests: KNOWN gives its digests."""
    now = _build("v0.4.4.1", M.reference_data())
    assert M.changed(_build("v0.4.4", None), now) == []
    assert M.changed(_build("v0.4.3.1", None), now) == [f"{k} v0.4.3.1 -> v0.4.4.1"
                                                        for k in ("gear", "kb_polestar", "route")]


def test_the_known_digests_are_the_files_at_those_releases():
    for kind, path in FILES.items():
        for rev, tag in (("c668cd5d~1", "v0.4.4"), ("c668cd5d", "v0.4.4.1")):
            r = subprocess.run(["git", "-C", str(ROOT), "show", f"{rev}:{path}"], capture_output=True)
            if r.returncode:
                pytest.skip("no git history for the releases (a shallow clone)")
            raw = r.stdout
            d = json.loads(gzip.decompress(raw) if path.endswith(".gz") else raw)
            assert M.KNOWN[kind][tag] == M.content_digest(d), (kind, tag)


def test_a_finding_marked_by_the_v0441_bump_is_the_rechecks_again():
    """A server that kept findings marked "kb_polestar v0.4.4 -> v0.4.4.1" by that bump: on load (migrate) the
    reasons are said again against what it serves; the data is the same, so it holds again and the next
    recheck runs it, with no analysis asked of it."""
    judged = {**_build("v0.4.4", None), "id": "old"}
    last = {**_build("v0.4.4.1", M.reference_data()), "id": "new"}
    f = {"manifest": "old", "text": "x",
         "revalidate": {"since": "2026-12-01T06:00:00+00:00",
                        "why": ["gear v0.4.4 -> v0.4.4.1", "kb_polestar v0.4.4 -> v0.4.4.1", "route v0.4.4 -> v0.4.4.1"]}}
    state = {"manifests": {"old": judged, "new": last}, "runs": [{"manifest": "new"}], "findings": {"k": f}}
    from wowstats.analysis import prep

    for m in (judged, last):
        m["prep_version"], m["semantic_hash"] = prep.PREP_VERSION, M.semantic_hash()
    analysis.migrate(state)
    assert f["revalidate"]["why"] == [analysis.HOLDS_AGAIN] and not analysis.awaits_analysis(f)
    # The same finding judged under v0.4.3.1, whose data differs, still waits for an analysis.
    judged["reference"] = _build("v0.4.3.1", None)["reference"]
    f["revalidate"]["why"] = ["route v0.4.3.1 -> v0.4.4.1"]
    analysis.migrate(state)
    assert analysis.awaits_analysis(f) and "route v0.4.3.1 -> v0.4.4.1" in f["revalidate"]["why"]
