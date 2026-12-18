"""The knowledge base's static rules and bundled reference, without the search index: what the readers below
the analysis (crafting, the Forever reference, the planner, the gear advice) read.

- `static_rule(name)`: one sourced rule (rules.json and the research lanes' rules), loaded once per process,
  other lanes' versions resolved by authority (wow_forever_coach.kb.facts);
- `packaged()`: the bundled reference documents (data/kb-reference.json.gz, tools/kb/export.py);
- `load_rules`, `rules_paths`, `lanes`: the rules documents and research lanes as the index reads them.

The search index over all of it is wow_forever_coach.analysis.kb, which sits above this module. What this module keeps
is dropped with every other KB cache (wow_forever_coach.kbcache) when the KB changes.
"""

from __future__ import annotations

import gzip
import json
import threading
from pathlib import Path

from wow_forever_coach import kbcache

from . import api
from . import facts as kbfacts
from . import schema as kbschema

_HERE = Path(__file__).resolve()
DATA_DIRS = (_HERE.parents[1] / "data", _HERE.parents[2] / "data")


def data_file(name: str) -> Path | None:
    for d in DATA_DIRS:
        p = d / name
        if p.exists():
            return p
    return None


def packaged() -> tuple[list[dict], dict]:
    p = data_file("kb-reference.json.gz")
    if p is None:
        return [], {}
    d = json.loads(gzip.decompress(p.read_bytes()))
    meta = {"polestar": d.get("polestar"), "forever_db": d.get("forever_db"),
            "ui_map": {int(k): tuple(v) for k, v in (d.get("ui_map") or {}).items()}}
    return d.get("docs") or [], meta


def lanes() -> list[tuple[str, dict]]:
    """[(document name, document)] of the research lanes (research/*.json), in name order."""
    out = []
    for n in api.names("research/"):
        if n.endswith(".json") and n.count("/") == 1:
            d = api.document(n)
            if isinstance(d, dict):
                out.append((n, d))
    return out


def load_rules(paths: list, allow: dict | None = None) -> tuple[dict, list[str]]:
    """Rules documents in order (later ones win; each a document name, or a (name, document) pair): {name: rule};
    a rule that fails
    the schema (wow_forever_coach.kb.schema: a source field missing, an
    unknown scope or confidence, a domain off data/kb/sources.json) is left
    out, and said so."""
    allow = kbschema.load_allow() if allow is None else allow
    out, bad = {}, []
    for p in paths:
        name_of, d = (p, api.document(p)) if isinstance(p, str) else p
        fname = Path(name_of).name
        if not isinstance(d, dict):
            bad.append(f"{fname}: not in the KB")
            continue
        strict = name_of.startswith("research/")
        for name, r in (d.get("rules") or {}).items():
            errs = kbschema.check(r, allow, strict_type=strict) if isinstance(r, dict) else ["not an object"]
            if errs:
                bad.append(f"{fname}: {name}: {'; '.join(errs)}")
                continue
            out[name] = {**r, "name": name, "file": fname}
    return out, bad


# its own: the index's build (wow_forever_coach.analysis.kb) runs under its lock and reads it too
_ALLOW_LOCK = threading.Lock()


def allowed() -> dict:
    """The source allow-list (data/kb/sources.json), loaded once per KB."""
    with _ALLOW_LOCK:
        if "allow" not in _RULES:
            _RULES["allow"] = kbschema.load_allow()
        return _RULES["allow"]


def rules_paths() -> list[str]:
    """The documents that hold rules, in load order: rules.json, then the research lanes."""
    return [n for n in ["rules.json"] + [n for n, _ in lanes()] if api.exists(n)]


_RULES: dict = {}


# Its own: the index's build (wow_forever_coach.analysis.kb) runs under its lock and its research rows' dungeon subjects
# read
# a static rule
# (dungeonview.kb_rows); one lock for both waited on itself.
_STATIC_LOCK = threading.Lock()


def static_rules() -> dict:
    """Every sourced rule by name (rules.json and the research rules), loaded
    once per process: the raw records, before their dated periods and
    corroboration (static_rule serves one of them)."""
    with _STATIC_LOCK:
        if "rules" not in _RULES:
            _RULES["rules"] = load_rules(rules_paths())[0]
        return _RULES["rules"]


def static_rule(name: str) -> dict | None:
    """One sourced rule without building the index (the Overview, the
    Dungeons panel and the gear advice read a few rules on every request):
    rules.json and the research rules, loaded once per process, other
    lanes' versions resolved by authority (kbfacts.resolve). None: unknown."""
    rules = static_rules()
    r = rules.get(name)
    if r is None:
        return None
    # Its other lanes, worked out once per name: the rules are loaded once
    # per process, and a page build asks a few of them 400,000 times (the
    # gear advice, per item); sorting every rule per ask was a fifth of the
    # nine-character build (sam-dumont/wow-mcp#474).
    # Its corroboration likewise, once per name; the dated periods are
    # evaluated on every ask (the day moves, the server keeps running).
    lanes = _RULES.setdefault("lanes", {})
    if name not in lanes:
        allow = allowed()
        others = [{**v, **kbfacts.corroborate(v, allow)} for k, v in sorted(rules.items()) if k.startswith(name + "@")]
        whole = {**r, **kbfacts.corroborate(r, allow)}
        dated = bool(r.get("dated")) or any(v.get("dated") for v in others)
        # Versions from other lanes: resolved by authority (kbfacts.resolve),
        # once here when nothing in them is dated.
        lanes[name] = ((kbfacts.resolve([whole, *others], allow) if others and not dated else whole), others,
                       dated)
    whole, others, dated = lanes[name]
    if not dated:
        return whole
    if others:
        return kbfacts.resolve([whole, *others], allowed())
    return kbfacts.in_force(whole)


@kbcache.register
def _drop() -> None:
    """The KB changed (wow_forever_coach.kb.api's write side, or another file in use): the rules and allow-list go."""
    with _STATIC_LOCK:
        _RULES.pop("rules", None)
        _RULES.pop("lanes", None)
    with _ALLOW_LOCK:
        _RULES.pop("allow", None)
