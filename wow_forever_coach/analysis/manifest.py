"""What one analytical build was computed with: its run manifest.

A kept finding holds its SQL (or its metric query, compiled) and the
nightly recheck runs it on newly prepared data. If the prep's meaning, the
semantic model or the reference data moved in between, the same SQL can
pass while measuring something else. So every build (a driver's workspace,
the nightly recheck) gets a manifest, and every finding keeps the id of the
one it was judged under. The recheck compares the definitions:

- the same prep version, semantic model (the definitions the finding reads)
  and reference versions: recheck as before;
- any of them different (or no manifest at all, a finding kept before
  0.7.0): the finding is "to revalidate". It isn't run, gains or loses
  nothing, is shown so on the page and through MCP, and stays out of the
  checked counts until a client or server analysis proposes it again under
  today's definitions. A finding that cites a lane's fact is the exception
  for the prep version and the semantic model: the code measures the fact
  by its id on today's data, and the recheck renders it again (changed).

Fields: `input` (the newest event, the event count and data_mark: which
play the build saw), `prep_version` (prep.PREP_VERSION, bumped by hand when
the tables' meaning changes), `semantic_hash` (semantic.yaml as loaded,
plus the SQL views the model reads: what a finding kept before
`semantic_reads` is compared on; one kept since compares only the
definitions it reads, wow_forever_coach.analysis.definitions), `reference` (the bundled Polestar and
forever-db versions the KB, the route and the gear advice come from),
`reference_data` (a digest of what each of those kinds' bundled file holds, its
provenance left out: a release that changes no data, Polestar 0.4.4 to
0.4.4.1, moves the version and not the digest, and a kind whose digest is the
same is not "to revalidate"), `settings` (timezone, session and trip gaps, and the gear `scoring`: the
spec the upgrade candidates are scored for, review 6), `built_at`, `freshness` (how
old the newest event was at build time). The id hashes everything but the
build time and freshness, so two builds of the same play under the same
definitions share one.
"""

from __future__ import annotations

import functools
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from wow_forever_coach import route
from wow_forever_coach.analysis import definitions, keeping, prep, semantic
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.kb import rules as kbrules


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


@functools.cache
def _semantic_hash(path: str, mtime_ns: int) -> str:
    try:  # as loaded: comments and spacing don't count
        model = semantic._file()
    except ImportError:  # no Boring Semantic Layer: no metric queries either, the file's bytes stand in
        model = {"raw": hashlib.sha256(Path(path).read_bytes()).hexdigest()}
    return _digest({"model": model, "views": semantic.VIEWS})[:16]


def semantic_hash() -> str:
    p = semantic.MODEL_FILE
    return _semantic_hash(str(p), p.stat().st_mtime_ns)


# What a reference file says about where it comes from, not what it holds: the release's version, tag and
# commit (`polestar`, `forever_db`, `_notice`), the export's `source` line, and each KB doc's `source`,
# which names the Polestar release. A bump that changes only these changes nothing a finding read.
PROVENANCE = ("source", "polestar", "forever_db", "_notice")
# A file's own provenance keys besides those: dungeons/wings.json's `sources` names the repositories and
# commits it was built from (gear-reference.json's `sources` is content: where each item comes from).
FILE_PROVENANCE = {"dungeons/wings.json": ("sources",)}
# The reference kinds a Polestar release moves (reference_versions: its tag for each).
DATA_KINDS = ("kb_polestar", "route", "gear")
# Every bundled file a Polestar release regenerates (tools/kb/rebuild.py, the exports that read `polestar`):
# the prepared tables and answers findings read come from all of them (spending from the craft and trainer
# files, wow_forever_coach.forever, the dungeon quests...), so the three kinds are the same data only when all of
# these are, provenance left out.
POLESTAR_FILES = ("kb-reference.json.gz", "route-reference.json", "gear-reference.json", "class-reference.json",
                  "craft-reference.json", "trainers-reference.json", "forever-reference.json",
                  "dungeons/quests.json", "dungeons/wings.json")
# The digests of releases whose manifests were kept before reference_data (0.13.9 shipped Polestar v0.4.4):
# a finding judged under one of them compares on content too. content digests of POLESTAR_FILES at c668cd5d~1
# (v0.4.4) and c668cd5d (v0.4.4.1): they differ, the craft reference's pattern and vendor prices moved
# (tests/test_analysis_manifest_data.py checks them against git when it has the history).
KNOWN = {"v0.4.4": "816dc24baaf813ee", "v0.4.4.1": "02aa74979c14afdd"}


def content_digest(d: dict, name: str = "") -> str:
    """A reference file's digest with its provenance (PROVENANCE, and FILE_PROVENANCE for `name`) left out."""
    drop = (*PROVENANCE, *FILE_PROVENANCE.get(name, ()))
    body = {k: v for k, v in d.items() if k not in drop}
    if isinstance(body.get("docs"), list):
        body["docs"] = [{k: v for k, v in x.items() if k != "source"} if isinstance(x, dict) else x
                        for x in body["docs"]]
    return _digest(body)[:16]


def polestar_digest(files: dict[str, str | None]) -> str | None:
    """One digest over the POLESTAR_FILES' content digests ({name: digest}); None when one is missing."""
    if set(files) != set(POLESTAR_FILES) or not all(files.values()):
        return None
    return _digest(sorted(files.items()))[:16]


@functools.cache
def _file_digest(path: str, mtime_ns: int, name: str = "") -> str | None:
    import gzip

    try:
        raw = Path(path).read_bytes()
        d = json.loads(gzip.decompress(raw) if path.endswith(".gz") else raw)
    except (OSError, ValueError):
        return None
    return content_digest(d, name) if isinstance(d, dict) else None


def _digest_of(p: Path | None, name: str = "") -> str | None:
    try:
        return _file_digest(str(p), p.stat().st_mtime_ns, name) if p else None
    except OSError:
        return None


def reference_data() -> dict:
    """{"polestar": one content digest of every file a Polestar release regenerates}, the files read where
    the server reads them; {} when one is missing."""
    chosen = route.reference_file()
    where = {n: kbrules.data_file(n) for n in POLESTAR_FILES}
    where["route-reference.json"] = chosen[0] if chosen else None
    where["gear-reference.json"] = next((p for p in gearrefdata.reference_files() if p.is_file()), None)
    d = polestar_digest({n: _digest_of(p, n) for n, p in where.items()})
    return {"polestar": d} if d else {}


def _data_of(m: dict, kind: str) -> str | None:
    """A build's Polestar data digest: its own, or the one KNOWN gives its tag (a manifest kept before)."""
    return (m.get("reference_data") or {}).get("polestar") or KNOWN.get((m.get("reference") or {}).get(kind))


def _same_data(kind: str, judged: dict, now: dict) -> bool:
    """Whether a Polestar kind's data is the same in both builds though its version moved."""
    if kind not in DATA_KINDS:
        return False
    a, b = _data_of(judged, kind), _data_of(now, kind)
    return bool(a) and a == b


def reference_versions(knowledge=None, route_ref=None) -> dict:
    """The reference data's versions in use: the KB's packaged Polestar and
    forever-db export, the route planner's and the gear data's Polestar.
    The game tables' build (wago.tools) is left out: it comes and goes with
    the network, and no prep table reads it."""
    out: dict = {}
    if knowledge is not None:
        meta = getattr(knowledge, "meta", {}) or {}
        out["kb_polestar"] = (meta.get("polestar") or {}).get("tag")
        out["forever_db"] = (meta.get("forever_db") or {}).get("version")
    if route_ref is not None:
        out["route"] = (getattr(route_ref, "polestar", {}) or {}).get("tag") if route_ref.available else None
    try:
        from wow_forever_coach.gear import refdata as gearrefdata

        g = gearrefdata.reference()
        out["gear"] = g.meta().get("tag") if g.available else None
    except Exception:  # noqa: BLE001 - a broken gear file is the gear advice's error to report
        out["gear"] = None
    return out


def build(db, rows: list, knowledge=None, route_ref=None, now: datetime | None = None,
          scoring: dict | None = None) -> dict:
    now = now or datetime.now(UTC)
    newest = (db.execute("SELECT value FROM meta WHERE key='last_record'").fetchone() or [None])[0]
    lag = None
    if newest:
        lag = max(0, round((now - datetime.fromisoformat(newest.replace("Z", "+00:00"))).total_seconds()))
    m = {"input": {"newest_event": newest, "events": len(rows), "data_mark": keeping.data_mark(db)},
         "prep_version": prep.PREP_VERSION, "semantic_hash": semantic_hash(),
         "reference": reference_versions(knowledge, route_ref), "reference_data": reference_data(),
         "settings": {"timezone": prep.base.TZ_NAME, "session_gap_s": prep.OFFLINE_S, "trip_gap_s": prep.TRIP_GAP_S,
                      "scoring": scoring or {"spec": None}}}
    m["id"] = _digest(m)[:16]
    m["built_at"] = now.isoformat(timespec="seconds")
    m["freshness"] = {"newest_event": newest, "lag_s": lag}
    return m


def serving(last: dict | None) -> dict | None:
    """What a kept finding's definitions are compared with on read, between
    two builds: the last build's manifest (its reference versions and
    settings come from the KB and the character's events, read at a build),
    with what the running code itself defines read from the code now: the
    prepared data's version and the semantic model. A manifest kept by the
    last recheck names the version the server had that night; after an
    upgrade it isn't the one the server serves (2026-11-30: chips said
    "prep version 17 -> 25" under a status line saying the server serves
    30). None without a whole last manifest: nothing to compare with."""
    if not last or "reference" not in last:
        return None
    return {**last, "prep_version": prep.PREP_VERSION, "semantic_hash": semantic_hash()}


# The prep tables the gear scoring fills (from runner.advice_for): prep's
# upgrade_candidates (and ah_upgrades, its items on the auction house), and
# gear's score, bis_pct and fit for the scored spec.
# A scoring change means something else only there. A query reads them
# directly or through any view over them (sem_upgrades, sem_gear, per_slot,
# a metric_query's compiled SQL): semantic.reads resolves which.
SCORED_TABLES = ("upgrade_candidates", "gear", "ah_upgrades")
# The scoring's parts a ForeverDB.net data refresh moves (runner.scoring_for: its item sources and
# set bonus versions). Kept in the manifest for the record, never a reason "to revalidate" (owner,
# 2026-12-02): ForeverDB is an optional source, and the nightly recheck runs a finding on the refreshed data
# anyway (a fact finding on that night's facts), so one whose numbers moved is rendered again or fades.
FOREVERDB_SCORING = ("item_sources", "set_bonuses", "weights")  # weights is the older manifest field


def reads_scoring(finding: dict | None) -> bool:
    """Whether a finding's query reads what the gear scoring fills, through
    whatever relation. Without the finding (or its SQL), assume it does."""
    sql = str((finding or {}).get("sql") or "")
    return not sql.strip() or bool(semantic.reads(semantic.relations_in(sql)) & set(SCORED_TABLES))


def changed(judged: dict | None, now: dict, finding: dict | None = None) -> list[str]:
    """What moved between the build a finding was judged under and today's,
    in words; [] when it rechecks as before. The definitions and the
    settings that change what a query means (the timezone its hours and days
    are in, the session and trip gaps, the spec the gear is scored for) count; the input and the times are
    kept for the record, since the recheck's whole job is to run on new input.
    `finding`: the gear scoring counts only for one that reads what it fills
    (reads_scoring), and a ForeverDB data refresh (FOREVERDB_SCORING) for
    none: a WEIGHTS change says nothing new about online time; the
    semantic model only through the definitions it reads (its
    `semantic_reads`, wow_forever_coach.analysis.definitions), else the whole file."""
    if not judged:
        return ["judged before builds kept a manifest"]
    out = []
    # A finding that cites a lane's fact (engine "fact", wow_forever_coach.analysis.lanes)
    # reads the fact by its id, which the running code measures from today's
    # prepared data and semantic model: neither moving changes what it cites,
    # so the recheck renders it again from that night's facts instead of
    # holding it until the next analysis.
    fact = (finding or {}).get("engine") == "fact"
    if judged.get("prep_version") != now["prep_version"] and not fact:
        out.append(f"prep version {judged.get('prep_version')} -> {now['prep_version']}")
    if not fact and definitions.changed(finding, judged, now):  # only what it reads, when it says (definitions.py)
        out.append("the semantic model changed")
    old, new = judged.get("reference") or {}, now["reference"]
    out += [f"{k} {old.get(k)} -> {new.get(k)}" for k in sorted(set(old) | set(new))
            if old.get(k) != new.get(k) and not _same_data(k, judged, now)]
    old, new = judged.get("settings") or {}, now.get("settings") or {}
    for k in sorted(set(old) | set(new)):
        a, b = old.get(k), new.get(k)
        if a == b or (k == "scoring" and not reads_scoring(finding)):
            continue
        if isinstance(a, dict) or isinstance(b, dict):  # the scoring: say which part moved
            a, b = a if isinstance(a, dict) else {}, b if isinstance(b, dict) else {}
            out += [f"{k} {p} {a.get(p)} -> {b.get(p)}" for p in sorted(set(a) | set(b))
                    if a.get(p) != b.get(p) and not (k == "scoring" and p in FOREVERDB_SCORING)]
        else:
            out.append(f"{k} {a} -> {b}")
    return out


def kept(manifests: dict | None, findings: dict, current: dict | None = None) -> dict:
    """The manifests still worth keeping: those a kept finding names, plus
    the current build's."""
    keep = {f.get("manifest") for f in findings.values()}
    out = {k: v for k, v in (manifests or {}).items() if k in keep}
    if current is not None:
        out[current["id"]] = current
    return out
