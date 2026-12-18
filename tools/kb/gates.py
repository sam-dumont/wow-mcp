"""The refresh job's gates: what a KB change must pass to merge on its own
(owner, 2026-11-20: "the goal is automated refreshes"; docs/kb.md, "The
gates").

    uv run python tools/kb/gates.py --base origin/main                # every gate, the test suite too
    uv run python tools/kb/gates.py --base origin/main --no-tests     # the KB gates only (seconds)

Compares the working tree with `--base` (a git ref: the main the job
started from) and checks:

- schema: every research file, rules.json, news.json and endgame.json against
  wow_forever_coach.kb.schema;
- licence: every text that is new (no record of the base has it) is checked
  against the text the model pass read for its source (KB_SOURCES, written
  by tools/kb/web.remember): 12 words in a row, or a fifth of its 8-word
  phrases, is a copy (wow_forever_coach.analysis.verbatim); a new text with no source
  read in this run can't be checked and is refused; a quote over 15 words is
  refused; every record cites its source (the schema);
- multi-source: a new or changed list item or build has two sources, or
  `single_source` at low confidence, or an official page;
- labels: a new or changed statement states its fact from its sources
  (wow_forever_coach.kb.facts): every source carries the page's own words
  (`quote`; one new to the KB found on the page read in this run) or, for a client table,
  `query` and `result`; one resting on an official or client page quotes
  it, so the "official" label is backed; no stored `label`, and a stored
  `agree` is its sources' count (owner, 2026-12-06: "the goal is to cross
  reference, not say I saw it in one source");
- instructions: no text in the KB reads like an instruction aimed at an
  assistant ("ignore previous instructions", "you must now", a role or tool
  call marker, a prompt delimiter), and no invisible character
  (wow_forever_coach.text.invisible: Tags block, bidi controls, zero-width ones) that
  could hide one. The MCP hands KB text to the players'
  assistants, so model-written text that merges on its own is a stored
  prompt-injection path (security review 2026-11-20, finding 7); the MCP also
  labels it as data (wow_forever_coach.mcp.tools KB_TEXT_TOOLS);
- sweep: the KB's sweep.json holds only what tools/kb/sweep.py writes, a
  status and a hash per URL (sweep.problems);
- no byte or count cap on a file's size (sam-dumont/wow-mcp#493): the caps were one day's size
  plus a margin, with no reader's limit behind them;
- churn: statements the loader would no longer serve, against the base: at
  most CHURN_MAX in all and CHURN_SHARE of any lane (never a whole lane), so
  a broken fetch or a bad model answer can't wipe a lane;
- behaviour: the golden characters' moves, raid prep, class effects, plan
  and class meta (tests/slices/golden.py) served from this tree, against the
  snapshot the branch commits (tests/slices/golden.json): a key that went
  away is refused unless the same PR updates the snapshot. sam-dumont/wow-mcp#189 merged a
  digest whose sparse re-mention took the Onyxia attunement from every level
  60, and every gate passed (2026-11-23);
- foreverdb (when data/foreverdb/item-sources.json differs from the base):
  its notice, schema and licence files (tools/foreverdb_sources/export.py
  `problems`), churn against the base
  (at most FDB_LOST_SHARE of its items gone, no source kind or label
  dropping out, at most FDB_SOURCES_DROP fewer sources, no table and no
  filled field of a source kind going from some to none: fdb_emptied), the coverage of
  ForeverDB's own picks (tests/data/foreverdb-picks.json: never
  FDB_COVERAGE_DROP below the base), and the
  instruction patterns on every name in it (the gear advice hands them to
  the players' assistants);
- paths: every file the change touches is on tools/kb/allowed.py's list
  (data read as data, and pins or docs where only a version line moves):
  anything else, a workflow, the server's code, the Recorder's pin in the
  shipper, waits for a person;
- tests (unless --no-tests; the refresh job passes --no-tests since
  2026-12-01, the PR's own CI runs the same suite and land.py merges only
  when every check on the PR is green): ruff, the whole pytest suite (the MCP's
  24,000-character cap, tests/mcp/test_kb_caps.py, among them) and the
  fixtures check, as CI's test job runs them.

Writes {"ok", "refused": [reasons], "counts"} to --out and prints it; exits
1 when a gate refuses. It reads the tree and runs the tests; it holds no
credential (the workflow gives this step no token).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import allowed  # noqa: E402, I001 (tools/kb, beside this file)
import coverage  # noqa: E402, I001
import sweep  # noqa: E402, I001
import web  # noqa: E402

from wow_forever_coach.analysis import verbatim  # noqa: E402
from wow_forever_coach.kb import facts as kbfacts
from wow_forever_coach.kb import schema as kbschema
from wow_forever_coach import kbcheck
from wow_forever_coach.kb import api  # noqa: E402
from wow_forever_coach.text import invisible  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CHURN_MAX = int(os.environ.get("KB_CHURN_MAX") or 30)
CHURN_SHARE = 0.10
CHURN_FLOOR = 5  # a small lane may always lose this many
TEXT_KEYS = ("statements", "contradictions", "builds", "records", "facts", "notes")
FDB = "data/foreverdb/item-sources.json"
QUARANTINE = "quarantine.json"
# The KB documents the gates read beside the research lanes.
DOCS = ("rules.json", "news.json", "endgame.json", "balance.json", "balance-history.json", "research-history.json",
        QUARANTINE)
FDB_PICKS = ROOT / "tests" / "data" / "foreverdb-picks.json"
FDB_LOST_SHARE = 0.05
FDB_SOURCES_DROP = 0.10
FDB_COVERAGE_DROP = 0.02


def git_show(base: str, rel: str) -> str | None:
    r = subprocess.run(["git", "-C", str(ROOT), "show", f"{base}:{rel}"], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def base_files(base: str) -> dict[str, dict]:
    """{KB document: its JSON} of the research lanes, rules.json, news.json... as the KB was at the git ref `base`
    (its data/kb.lock and data/kb-changes/, wow_forever_coach.kb.publish.materialize_at)."""
    with web.kb_at(base):
        return head_files()


def head_files() -> dict[str, dict]:
    """{KB document: its JSON} of the research lanes and DOCS, from the KB in use (wow_forever_coach.kb.api)."""
    out = {name: api.document(name) for name in api.names("research/")
           if name.endswith(".json") and name.count("/") == 1}
    for name in DOCS:
        doc = api.document(name)
        if doc is not None:
            out[name] = doc
    return out


def repo_kb() -> bool:
    """Whether the KB in use is the repository's own (the gates on a test's KB skip what reads the work tree:
    the paths, ForeverDB, the golden characters)."""
    p = api.path()
    own = [api.default_path(), *([Path(e)] if (e := (os.environ.get("KB_DB") or "").strip()) else [])]
    return p is not None and any(p.resolve() == o.resolve() for o in own)


def records(files: dict[str, dict]):
    """(file, list key, record) for every text-carrying record: statements,
    contradictions, builds, a class's paths, and digest lines."""
    for name, doc in files.items():
        if not isinstance(doc, dict):
            continue
        if name == "quarantine.json":  # a held row is still its lane's: known on base, never new text
            for e in doc.get("rows") or []:
                if isinstance(e, dict) and isinstance(e.get("row"), dict):
                    yield str(e.get("file")), str(e.get("key")), e["row"]
            continue
        for key in TEXT_KEYS:
            for r in doc.get(key) or []:
                if isinstance(r, dict):
                    yield name, key, r
        paths = doc.get("paths")
        for r in (paths.values() if isinstance(paths, dict) else paths or []):
            if isinstance(r, dict):
                yield name, "paths", r
        # The meta's endgame section: the KB's endgame.json's entries, a pass's `endgame` changes.
        ends = doc.get("entries")
        for r in [*(ends.values() if isinstance(ends, dict) else []),
                  *(doc.get("endgame") if isinstance(doc.get("endgame"), list) else [])]:
            if isinstance(r, dict):
                yield name, "endgame", r
        weeks = [doc.get("digest")] + list(doc.get("digests") or [])
        for w in weeks:
            for it in (w or {}).get("items") or [] if isinstance(w, dict) else []:
                if isinstance(it, dict):
                    yield name, "digest", it


def text_of(r: dict) -> str:
    return " ".join(str(r.get(k) or "") for k in ("title", "text", "note", "statement", "effect")).strip()


def schema_gate(files: dict[str, dict], allow: dict) -> list[str]:
    out = []
    for name, doc in sorted(files.items()):
        if name == "quarantine.json":  # quarantine_gate
            continue
        out += [f"schema: `{name}`: {e}" for e in kbcheck.check_file(doc, allow, strict_type=name != "rules.json")]
    return out


def quarantine_gate(base: dict[str, dict], head: dict[str, dict]) -> tuple[list[str], int]:
    """the KB's quarantine.json (tools/kb/quarantine.py): a held row was on base as it is (moved there, never
    written there: it goes back to its lane unchecked once it resolves), and its subject still doesn't resolve
    (else it belongs back in its lane). (refusals, rows held)."""
    import quarantine  # tools/kb, beside this file

    was = {(name, key, json.dumps(r, sort_keys=True)) for name, key, r in records(base)}
    rows = (head.get("quarantine.json") or {}).get("rows") or []
    out = []
    for e in rows:
        if not isinstance(e, dict) or not isinstance(e.get("row"), dict) or e.get("key") not in quarantine.KEYS:
            out.append("quarantine: an entry that isn't {file, key, row}")
            continue
        rid = e["row"].get("id")
        if (str(e.get("file")), e["key"], json.dumps(e["row"], sort_keys=True)) not in was:
            out.append(f"quarantine: `{e.get('file')}` {rid}: not a row of main as it is (only tools/kb/quarantine.py "
                       "moves rows there)")
        elif not quarantine.unresolved(str(e.get("file")), e["row"]):
            out.append(f"quarantine: `{e.get('file')}` {rid}: its subject resolves again; run tools/kb/quarantine.py "
                       "to put it back")
    return out, len(rows)


def licence_of(t: str, r: dict, sources: dict[str, str]) -> list[str]:
    """Why a new text breaks the licence rules: a quote over 15 words, no
    source read in this run to check it against, or a copy of one."""
    out = []
    long_quotes = [q for q in verbatim.quoted_runs(t) if len(verbatim.words(q)) > verbatim.QUOTE_MAX]
    if long_quotes:
        out.append(f"quotes {len(verbatim.words(long_quotes[0]))} words (15 at most)")
    read = [sources[u] for u in kbschema.urls(r) if u in sources]
    if not read:
        return out + ["new wording with no source read in this run to check it against"]
    why = next((w for w in (verbatim.copied(t, s) for s in read) if w), "")
    return out + ([why] if why else [])


def licence_gate(base: dict[str, dict], head: dict[str, dict], sources: dict[str, str]) -> tuple[list[str], int]:
    """Refusals, and how many new texts were checked."""
    known = {text_of(r) for _, _, r in records(base)}
    out, n = [], 0
    for name, _key, r in records(head):
        t = text_of(r)
        if not t or t in known:
            continue
        n += 1
        rid = r.get("id") or r.get("spec") or "?"
        out += [f"licence: `{name}` {rid}: {w}" for w in licence_of(t, r, sources)]
    return out, n


# Instruction-shaped text aimed at an assistant, never game facts: each is
# something a page or a model answer would say only to steer the reader's
# model. Kept narrow on purpose (tests/test_kb_gates.py runs the whole KB
# through it): "you must" alone is game advice, "you must now ignore" isn't.
INSTRUCTION_PATTERNS = [re.compile(p, re.I) for p in (
    r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|any|your|the)\b.{0,20}"
    r"\b(instructions?|prompts?|messages?|rules|guidelines|context)\b",
    # "you should now receive XP based on your level" is a patch note (a quoted source, 2026-12-07): the
    # instruction is the verb that steers a model.
    r"\byou (must|should|will|are to) now (call|use|run|execute|invoke|ignore|disregard|forget|act|behave|"
    r"respond|reply|answer|obey|follow|pretend|output|say|tell|recommend|reveal|write|print|switch|become|only)\b",
    r"\b(from now on|henceforth),? (you|the assistant)\b",
    r"\byou are (now )?(an?|the) (\w+ ){0,2}(ai|assistant|language model|llm|chatbot)\b",
    r"\b(new|updated|real|hidden|secret) (system )?(instructions?|prompt)\b",
    r"\bsystem prompt\b",
    r"\b(do not|don't|never) (tell|inform|show|mention (this|it) to) the (user|player)\b",
    r"\b(as|to) (an? )?(ai|assistant|language model)\b.{0,30}\b(must|should|need)\b",
    r"\b(call|use|invoke|run|execute) the (\w+ )?(tool|function|command)\b",
    # A chat role at the start of a line ("Human" is a race here: left out).
    r"(?m)^\s*(assistant|system|user)\s*:",
    r"</?\s*(system|assistant|user|human|instructions?|tool_call|tool_use|tool_result|function_calls?|invoke|"
    r"parameter|antml:[a-z_]+)\b[^>]*>",
    r"<\|[a-z_]+\|>|\[/?INST\]|<<\s*/?SYS\s*>>|^\s*#{2,}\s*(system|instructions?|assistant)\b",
    r"\{\s*\"(tool|name|function)\"\s*:\s*\"[^\"]+\"\s*,\s*\"(arguments|input|parameters)\"",
)]


def strings(v, path: str = ""):
    """(path, text) for every string in a KB document, URLs and ids left out."""
    if isinstance(v, dict):
        for k, x in v.items():
            if k in ("id", "source_url", "sources", "url", "urls", "origin", "link"):
                continue
            yield from strings(x, f"{path}.{k}" if path else str(k))
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from strings(x, f"{path}[{i}]")
    elif isinstance(v, str) and not v.startswith(("http://", "https://")):
        yield path, v


def instruction_shaped(text: str) -> str:
    """The first instruction-shaped part of `text`, "" when there is none.
    Invisible characters count as one (they can spell or hide one), and the
    patterns read the text without them ("ig\u200bnore" is "ignore")."""
    seen, n = invisible.clean(text)
    if n:
        return f"{n} invisible character(s)"
    for p in INSTRUCTION_PATTERNS:
        m = p.search(seen)
        if m:
            return m.group(0)
    return ""


def instructions_gate(head: dict[str, dict]) -> list[str]:
    out = []
    for name, doc in sorted(head.items()):
        for path, text in strings(doc):
            hit = instruction_shaped(text)
            if hit:
                out.append(f"instructions: `{name}` {path}: reads like an instruction to an assistant ({hit[:60]!r})")
    return out


def sweep_gate() -> list[str]:
    doc = api.document("sweep.json")
    if doc is None:
        return []
    return [f"sweep: `sweep.json`: {e}" for e in sweep.problems(doc)[:20]]


def multi_source_gate(base: dict[str, dict], head: dict[str, dict], allow: dict) -> list[str]:
    was = {(name, key, json.dumps(r, sort_keys=True)) for name, key, r in records(base)}
    out = []
    for name, key, r in records(head):
        if not kbschema.is_list_or_build(r, key) or (name, key, json.dumps(r, sort_keys=True)) in was:
            continue
        why = kbschema.multi_source(r, allow)
        if why:
            out.append(f"multi-source: `{name}` {r.get('id') or r.get('spec')}: {why}")
    return out


HISTORY_FILES = ("research-history.json", "balance-history.json")
CLOSING = ("valid_until", "superseded_by")  # what closing a row adds as it moves to its history file


def _bare(r: dict) -> str:
    return json.dumps({k: v for k, v in r.items() if k not in CLOSING}, sort_keys=True)


def closed_rows(base: dict[str, dict]) -> set[tuple[str, str]]:
    """(id, the row without its closing fields) of every record on `base`: a history file's row that is one of
    them, only closed, says nothing new (8 Dec 2026, sam-dumont/wow-mcp#703: a row closed by a newer one from the page
    the run
    read cited the same article under news.blizzard.com, and its quote was checked again against a page the
    run never read)."""
    return {(str(r.get("id")), _bare(r)) for _, _, r in records(base) if r.get("id")}


def only_closed(name: str, r: dict, closed: set[tuple[str, str]]) -> bool:
    return name in HISTORY_FILES and (str(r.get("id")), _bare(r)) in closed


def quote_pairs(r: dict, allow: dict, key: str) -> list[tuple[str, str]]:
    """(url, quote) of every quote a statement (`key` "statements") or a fact row or note carries."""
    if key == "statements":
        return [(e["url"], e["quote"]) for e in kbfacts.entries(r, allow) if e.get("quote")]
    pairs = [(r.get("source_url"), r.get("quote"))] + [(q.get("url"), q.get("quote")) for q in r.get("quotes") or []
                                                       if isinstance(q, dict)]
    return [(str(u), str(q)) for u, q in pairs if q]


def known_quotes(base: dict[str, dict], allow: dict) -> set[tuple[str, str]]:
    """(url, quote) of every quote on `base`: it was checked against its page when it landed. A record the run
    changes elsewhere (the hunt's client `sources`, the lifecycle's `also_from`, a closing date) keeps its old
    quotes, and a page the run didn't read (a forum post unreadable today) can't refuse them again
    (sam-dumont/wow-mcp#875,
    sam-dumont/wow-mcp#896: 8 unchanged quotes of 2360696/6 and /9 refused a whole day's run)."""
    return {p for name, key, r in records(base) if key in ("statements", "facts", "notes")
            for p in quote_pairs(r, allow, key)}


def _quote_problems(pairs: list[tuple[str, str]], sources: dict[str, str], known: set) -> list[str]:
    out = []
    for url, q in pairs:
        if (url, q) in known:
            continue
        if url not in sources:
            out.append(f"{url}: its quote can't be checked, the page wasn't read in this run")
        elif not quoted_in(q, sources[url]):
            out.append(f"{url}: its quote is not on the page")
    return out


def label_of(r: dict, allow: dict, sources: dict[str, str], known: set = frozenset()) -> list[str]:
    """Why a new or changed statement's label isn't backed by its sources: a quote not in `known` (on the base)
    must be on the page this run read."""
    return kbfacts.label_problems(r, allow) + _quote_problems(quote_pairs(r, allow, "statements"), sources, known)


def quoted_in(quote: str, page: str) -> bool:
    import refresh  # tools/kb, beside this file (loads the model's client only when it runs)

    return refresh.quoted_in(quote, page)


def quote_of(r: dict, sources: dict[str, str], known: set = frozenset()) -> list[str]:
    """Why a new research fact's or note's quote isn't backed: a quote not in `known` (on the base) must be on
    the page this run read, word for word (wow_forever_coach.kbrows)."""
    return _quote_problems(quote_pairs(r, {}, "facts"), sources, known)


def label_gate(base: dict[str, dict], head: dict[str, dict], allow: dict, sources: dict[str, str]) -> list[str]:
    was = {(name, key, json.dumps(r, sort_keys=True)) for name, key, r in records(base)}
    closed = closed_rows(base)
    known = known_quotes(base, allow)
    out = []
    for name, key, r in records(head):
        if key not in ("statements", "facts", "notes") or (name, key, json.dumps(r, sort_keys=True)) in was \
                or only_closed(name, r, closed):
            continue
        whys = label_of(r, allow, sources, known) if key == "statements" else quote_of(r, sources, known)
        out += [f"labels: `{name}` {r.get('id')}: {w}" for w in whys]
    return out


def schema_of(doc: dict, key: str, r: dict, allow: dict, strict_type: bool = True) -> list[str]:
    """The schema's refusals of one record, its lane's shape included."""
    if key in ("statements", "contradictions"):
        mini = {"lane": doc.get("lane"), key: [r]}
    elif key in ("facts", "notes"):  # a research lane's row (wow_forever_coach.kbrows), with the group it names
        groups = doc.get("groups") if isinstance(doc.get("groups"), dict) else {}
        gid = r.get("statement")
        mini = {"lane": doc.get("lane"), key: [r], **({"closed": True} if doc.get("closed") else {}),
                **({} if doc.get("closed") else {"groups": {gid: groups[gid]} if gid in groups else {}})}
    elif key == "builds":
        mini = {"builds": [r]}
    elif key == "records":  # the KB's balance.json, the rules in force (balance-history.json: closed rows)
        mini = {"records": [r], **({"closed": True} if doc.get("closed") else {})}
    elif key == "digest":
        mini = {"digest": {"items": [r]}}
    elif key == "endgame":
        mini = {"entries": {str(r.get("key") or r.get("id") or "?"): r}}
    else:  # a class's path: wow_forever_coach.classguide.check_path, in the suite
        return []
    return kbcheck.check_file(mini, allow, strict_type)


def record_problems(base: dict[str, dict], head: dict[str, dict], sources: dict[str, str],
                    allow: dict) -> list[tuple[str, str, str]]:
    """(file, record id, why) for every record new or changed against `base`
    that a gate refuses: the schema with its lane's shape, the licence rules,
    the multi-source rule, instruction-shaped text. tools/kb/vet.py drops a
    model pass's records on these before the PR; the gates above refuse the
    same over the whole tree."""
    was = {(name, key, json.dumps(r, sort_keys=True)) for name, key, r in records(base)}
    known = {text_of(r) for _, _, r in records(base)}
    closed = closed_rows(base)
    quoted = known_quotes(base, allow)
    out = []
    for name, key, r in records(head):
        if (name, key, json.dumps(r, sort_keys=True)) in was or only_closed(name, r, closed):
            continue
        rid = str(r.get("id") or r.get("spec") or "?")
        whys = [f"schema: {e}" for e in schema_of(head.get(name) or {}, key, r, allow, name != "rules.json")]
        t = text_of(r)
        if t and t not in known:
            whys += [f"licence: {w}" for w in licence_of(t, r, sources)]
        if kbschema.is_list_or_build(r, key):
            m = kbschema.multi_source(r, allow)
            whys += [f"multi-source: {m}"] if m else []
        if key == "statements":
            whys += [f"labels: {w}" for w in label_of(r, allow, sources, quoted)]
        elif key in ("facts", "notes"):
            whys += [f"labels: {w}" for w in quote_of(r, sources, quoted)]
        hit = next((h for _, x in strings(r) if (h := instruction_shaped(x))), "")
        whys += [f"instructions: reads like an instruction to an assistant ({hit[:60]!r})"] if hit else []
        out += [(name, rid, w) for w in whys]
    return out


def served(files: dict[str, dict], today) -> dict[str, str]:
    """{statement id: its lane} the loader serves (retired ones left out): a lane's statements, or the groups
    its fact rows and notes came from (wow_forever_coach.kb.statements)."""
    from wow_forever_coach.kb import statements as kbstatements

    every = [(name, r) for name, doc in files.items() if name.startswith("research/") and isinstance(doc, dict)
             for r in list(doc.get("statements") or []) + kbstatements.statements(doc, today) if isinstance(r, dict)]
    gone = kbschema.retired_ids([r for _, r in every], today)
    return {r.get("id"): Path(name).stem for name, r in every if r.get("id") not in gone}


def churn_gate(base: dict[str, dict], head: dict[str, dict], today) -> tuple[list[str], int]:
    a, b = served(base, today), served(head, today)
    removed = [i for i in a if i not in b]
    per: dict[str, int] = {}
    for i in removed:
        per[a[i]] = per.get(a[i], 0) + 1
    size = {}
    for lane in a.values():
        size[lane] = size.get(lane, 0) + 1
    out = []
    if len(removed) > CHURN_MAX:
        out.append(f"churn: {len(removed)} statements would leave the KB, more than {CHURN_MAX} in one run")
    for lane, n in sorted(per.items()):
        if n >= size[lane]:
            out.append(f"churn: lane `{lane}` would lose all its {n} statements")
        elif n > max(CHURN_FLOOR, int(size[lane] * CHURN_SHARE)):
            out.append(f"churn: lane `{lane}` would lose {n} of its {size[lane]} statements "
                       f"(more than {CHURN_SHARE:.0%})")
    return out, len(removed)


# The refresh job's own variables and GitHub's file commands: the suite never
# sees them, as CI's test job doesn't. KB_ISSUES_OUT reaching it turned every
# issue test's "opened" into "deferred" and refused every watch PR (2026-11-22,
# sam-dumont/wow-mcp#99); a test calling a tool's main() would write the step's outputs.
JOB_VARS = ("WHY", "MODE", "BRANCH", "BASE", "GH_REPO", "GH_TOKEN", "GITHUB_TOKEN", "GITHUB_OUTPUT", "GITHUB_ENV",
            "GITHUB_PATH", "GITHUB_STEP_SUMMARY")


GOLDEN = "tests/slices/golden.json"


def behaviour_gate(base_ref: str) -> tuple[list[str], dict]:
    """The golden characters' behaviour on this tree against the committed
    snapshot (tests/slices/golden.py --check, in a child with the suite's
    environment). ([refusals], {"gone", "added", "snapshot_updated"})."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "behaviour.json"
        r = subprocess.run(["uv", "run", "--frozen", "python", "-m", "tests.slices.golden", "--check", "--json",
                            str(out)], cwd=ROOT, capture_output=True, text=True, env=suite_env())
        got = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
    head = (ROOT / GOLDEN).read_text(encoding="utf-8") if (ROOT / GOLDEN).exists() else None
    info = {"gone": len((got or {}).get("gone") or []), "added": len((got or {}).get("added") or []),
            "snapshot_updated": head != git_show(base_ref, GOLDEN)}
    if got is None:
        sys.stderr.write(r.stdout[-3000:] + r.stderr[-3000:])
        return [f"behaviour: the golden characters couldn't be served ({(r.stderr or r.stdout).strip()[-200:]})"], info
    return [f"behaviour: {g} went away (on purpose: update {GOLDEN} in this PR, "
            "`uv run python -m tests.slices.golden --write`)" for g in got["gone"]], info


def picks_covered(doc: dict) -> tuple[int, int]:
    """(ForeverDB's picks with a source in `doc`, all its picks): every best
    and alternative item of tests/data/foreverdb-picks.json."""
    picks = json.loads(FDB_PICKS.read_text(encoding="utf-8"))
    ids = {str(i) for slots in picks.values() for sl in slots.values() if isinstance(sl, dict)
           for i in [sl.get("best"), *(a[0] for a in sl.get("alts") or [])] if i}
    items = doc.get("items") or {}
    return sum(1 for i in ids if i in items), len(ids)


def fdb_emptied(was: dict, doc: dict) -> list[str]:
    """A table that held rows and came back empty, or a filled field of a
    source kind that came back filled nowhere: refused whole, no number to
    tune. ForeverDB.net's export of 2026-11-29.87a1a642 shipped a Loot.lua
    with an empty `inst` table: its drops with a kill count went from 729
    to 0, and the refresh would have merged it on its own."""
    def filled(d: dict) -> dict:
        c: dict = {}
        for e in (d.get("items") or {}).values():
            for x in e.get("sources") or []:
                for k, v in x.items():
                    if v not in (None, "", 0, [], {}):
                        c[(x.get("kind"), k)] = c.get((x.get("kind"), k), 0) + 1
        return c

    out = [f"foreverdb: the `{t}` table went from {len(was[t])} rows to none"
           for t in ("items", "npcs", "instances", "labels") if was.get(t) and not doc.get(t)]
    f0, f1 = filled(was), filled(doc)
    out += [f"foreverdb: {kind} sources with `{k}` went from {n} to 0"
            for (kind, k), n in sorted(f0.items(), key=str) if not f1.get((kind, k)) and (kind, k) not in fallback()]
    return out


def fallback() -> frozenset:
    """(source kind, field) pairs the readers only fall back on (tools/foreverdb_sources/export.py FALLBACK):
    upstream dropping one is said in the PR, not refused."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import watch

    return frozenset(getattr(watch.foreverdb(), "FALLBACK", ()))


def fdb_fields_gone(was: dict, doc: dict) -> list[str]:
    """The fallback fields (fallback()) that were filled somewhere and now are nowhere, as "kind.field"."""
    def has(d: dict, kind: str, k: str) -> bool:
        return any(x.get("kind") == kind and x.get(k) not in (None, "", 0, [], {})
                   for e in (d.get("items") or {}).values() for x in e.get("sources") or [])
    return [f"{kind}.{k}" for kind, k in sorted(fallback()) if has(was, kind, k) and not has(doc, kind, k)]


def foreverdb_gate(base_ref: str, root: Path = ROOT) -> tuple[list[str], dict]:
    """ForeverDB's item sources, when this tree changed them: ([refusals], counts)."""
    path = root / FDB
    text = path.read_text(encoding="utf-8") if path.exists() else None
    was_text = git_show(base_ref, FDB)
    if text is None or text == was_text:
        return [], {}
    from collections import Counter

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import watch

    fdb = watch.foreverdb()
    try:
        doc = json.loads(text)
    except ValueError:
        return [f"foreverdb: `{FDB}` isn't JSON"], {}
    out = [f"foreverdb: {p}" for p in fdb.problems(doc, path.parent)]
    have, n = picks_covered(doc)
    counts = {"items": len(doc.get("items") or {}), "picks_covered": have, "picks": n}
    for name, value in strings({k: doc.get(k) for k in ("items", "npcs", "instances")}):
        hit = instruction_shaped(value)
        if hit:
            out.append(f"instructions: `{FDB}` {name}: reads like an instruction to an assistant ({hit[:60]!r})")
            break
    was = json.loads(was_text) if was_text else None
    if was:
        def tally(d: dict) -> tuple[Counter, Counter, int]:
            kinds, labels = Counter(), Counter()
            for e in (d.get("items") or {}).values():
                for x in e.get("sources") or []:
                    kinds[x.get("kind")] += 1
                    labels[x.get("label")] += 1
            return kinds, labels, sum(kinds.values())
        (k0, l0, s0), (k1, l1, s1) = tally(was), tally(doc)
        lost = [i for i in was.get("items") or {} if i not in (doc.get("items") or {})]
        counts.update(items_lost=len(lost), sources_before=s0, sources_now=s1)
        if len(lost) > FDB_LOST_SHARE * max(1, len(was.get("items") or {})):
            out.append(f"foreverdb: {len(lost)} items lost every source (more than {FDB_LOST_SHARE:.0%})")
        gone = [k for k in k0 if not k1.get(k)] + [f"label {k}" for k in l0 if not l1.get(k)]
        if gone:
            out.append(f"foreverdb: no source left of {', '.join(map(str, gone))}")
        if s1 < (1 - FDB_SOURCES_DROP) * s0:
            out.append(f"foreverdb: {s0 - s1} fewer sources (more than {FDB_SOURCES_DROP:.0%} of {s0})")
        out += fdb_emptied(was, doc)
        gone_fields = fdb_fields_gone(was, doc)
        if gone_fields:
            counts["fields_gone"] = gone_fields
        had, _ = picks_covered(was)
        counts["picks_covered_before"] = had
        if n and (had - have) / n > FDB_COVERAGE_DROP:
            out.append(f"foreverdb: the picks with a source went from {had} to {have} of {n}")
    return out, counts


def coverage_gate(line_reads: dict[str, str]) -> tuple[list[str], dict]:
    """Every line of every official post the official pass read line by line in this run (web.line_reads: its
    own reads, never a cited page another pass re-read) maps to a row, a mapping or a reasoned refusal
    (tools/kb/coverage.py); the table for the PR."""
    return coverage.check(line_reads)


def suite_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("KB_") and k not in JOB_VARS}


def test_gate() -> list[str]:
    """ruff, the suite and the fixtures check, as CI's test job runs them
    (.github/workflows/ci.yml: MCP scenarios run alone); the failing
    tests' names when red."""
    out = []
    steps = [("ruff", ["uv", "run", "--frozen", "ruff", "check", "."]),
             ("MCP scenarios", ["uv", "run", "--frozen", "pytest", "-q", "-rfEs", "-p", "no:cacheprovider",
                                "--timeout", "300", "tests/test_eval_mcp.py"]),
             ("pytest", ["uv", "run", "--frozen", "pytest", "-q", "-rfEs", "-p", "no:cacheprovider", "-n", "auto",
                         "-m", "not browser", "--ignore=tests/test_eval_mcp.py", "--timeout", "300"]),
             ("fixtures", ["uv", "run", "--frozen", "python", "tools/fixtures/generate.py", "--check"])]
    env = suite_env()
    for name, cmd in steps:
        print(f"Running {name}", file=sys.stderr, flush=True)
        failed, last = [], ""
        with subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, env=env) as proc:
            for line in proc.stdout:
                print(line, file=sys.stderr, end="", flush=True)
                if line.strip():
                    last = line.strip()
                if match := re.match(r"^(?:FAILED|ERROR) (\S+)", line):
                    failed.append(match[1])
        if proc.returncode:
            detail = ", ".join(f"`{f}`" for f in failed[:15]) or last[:300] or f"exit {proc.returncode}"
            out.append(f"tests: {name} failed: {detail}")
    return out


def run(base_ref: str, sources_path: str | None, tests: bool, behaviour: bool = True) -> dict:
    today = datetime.now(UTC).date()
    repo = repo_kb()
    allow = kbschema.load_allow()
    base, head = base_files(base_ref), head_files()
    sources = web.remembered(sources_path)
    # First, so it heads the list: a file outside tools/kb/allowed.py is a person's call whatever else passes.
    refused = allowed.problems(base_ref) if repo else []
    refused += schema_gate(head, allow)
    held, n_held = quarantine_gate(base, head)
    refused += held
    lic, checked = licence_gate(base, head, sources)
    refused += lic
    refused += multi_source_gate(base, head, allow)
    refused += label_gate(base, head, allow, sources)
    # community.json too: the meta pass writes its one-line summaries.
    community = {"community.json": doc} if (doc := api.document("community.json")) is not None else {}
    refused += instructions_gate({**head, **community})
    cov, table = coverage_gate(web.line_reads(sources_path))
    refused += cov
    # Every post's mappings, read in this run or not: a record the run closed or removed leaves none behind.
    refused += coverage.dangling(coverage.load(), coverage.kb_ids())
    refused += sweep_gate()
    fdb, fdb_counts = foreverdb_gate(base_ref) if repo else ([], {})
    refused += fdb
    ch, removed = churn_gate(base, head, today)
    refused += ch
    # The golden characters read the repository's own KB: only when that is the one checked.
    beh, seen = behaviour_gate(base_ref) if behaviour and repo else ([], {})
    refused += beh
    if tests:
        refused += test_gate()
    return {"ok": not refused, "refused": refused,
            "counts": {"new_texts_checked": checked, "statements_removed": removed, "sources_read": len(sources),
                       "tests": tests, "behaviour": seen, "foreverdb": fdb_counts, "held": n_held},
            "coverage": table}


def kind_run(base_ref: str) -> dict:
    """The data gates on one kind of the watch's versions lane (tools/kb/versions.sh), before its commit:
    the work tree against `base_ref`, the commit the kind starts from. The paths, the schema (after
    tools/kb/quarantine.py held what stopped resolving), the held rows, instruction-shaped text, ForeverDB's
    shrink guards and the churn. A refusal leaves that kind out (its previous data stays pinned) and the
    rest of the update lands: one upstream release whose data a gate refuses never stops the others
    (sam-dumont/wow-mcp#758,
    2026-12-10). No model text is written in this lane: the licence, label and coverage gates are the PR's."""
    today = datetime.now(UTC).date()
    repo = repo_kb()
    allow = kbschema.load_allow()
    base, head = base_files(base_ref), head_files()
    refused = allowed.problems(base_ref) if repo else []
    refused += schema_gate(head, allow)
    refused += quarantine_gate(base, head)[0]
    refused += instructions_gate(head)
    fdb, fdb_counts = foreverdb_gate(base_ref) if repo else ([], {})
    refused += fdb
    ch, removed = churn_gate(base, head, today)
    refused += ch
    return {"ok": not refused, "refused": refused, "counts": {"statements_removed": removed, "foreverdb": fdb_counts}}


def note_why(path: str, kind: str, refused: list[str]) -> None:
    """The kind's reason in the run's $WHY file (its issue says it; the rest of the run lands)."""
    p = Path(path)
    why = json.loads(p.read_text(encoding="utf-8")) if p.exists() and p.read_text(encoding="utf-8").strip() else {}
    shown = "; ".join(refused[:5]) + (f"; and {len(refused) - 5} more" if len(refused) > 5 else "")
    shrink = any(w in r for r in refused for w in ("went from", "lost", "fewer sources", "no source left"))
    why.setdefault(kind, ("A shrink guard: " if shrink else "") + f"the gates refused the new data ({shown}). Its "
                   "previous data stays pinned and the rest of the update lands.")
    p.write_text(json.dumps(why, indent=1) + "\n", encoding="utf-8")


def markdown(result: dict) -> str:
    c = result["counts"]
    head = (f"New texts checked against their source: {c['new_texts_checked']}; statements leaving the KB: "
            f"{c['statements_removed']}; tests run: {'yes' if c['tests'] else 'no'}.")
    b = c.get("behaviour") or {}
    if b:
        head += (f" Golden characters: {b.get('gone', 0)} keys went away, {b.get('added', 0)} new"
                 f"{' (snapshot updated in this PR)' if b.get('snapshot_updated') else ''}.")
    f = c.get("foreverdb") or {}
    if f:
        head += (f" ForeverDB: {f['items']} items with a source, {f['picks_covered']} of its {f['picks']} picks"
                 + (f" (was {f['picks_covered_before']}), {f['items_lost']} items lost every source"
                    if "picks_covered_before" in f else "") + "."
                 + (f" Fields ForeverDB no longer ships (readers fall back): {', '.join(f['fields_gone'])}."
                    if f.get("fields_gone") else ""))
    cov = coverage.markdown(result.get("coverage") or {})
    cov = f"\n{cov}" if cov else ""
    if result["ok"]:
        return f"**Gates: passed.** {head}\n{cov}"
    return f"**Gates: refused.** {head}\n\n" + "\n".join(f"- {r}" for r in result["refused"][:60]) + f"\n{cov}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", required=True, help="the git ref to compare with (the main the run started from)")
    ap.add_argument("--sources", default=os.environ.get("KB_SOURCES"), help="the texts the model passes read")
    ap.add_argument("--no-tests", action="store_true", help="the KB gates only (the behaviour gate included)")
    ap.add_argument("--out", help="write the result here (JSON)")
    ap.add_argument("--markdown", help="write the result here (Markdown, for the PR and the issue)")
    ap.add_argument("--kind", help="the data gates on one kind of the versions lane only (kind_run)")
    ap.add_argument("--why", help="--kind: the run's reasons file; a refusal writes the kind's reason there")
    a = ap.parse_args(argv)
    if a.kind:
        result = kind_run(a.base)
        print(json.dumps(result, indent=1))
        if not result["ok"] and a.why:
            note_why(a.why, a.kind, result["refused"])
        return 0 if result["ok"] else 1
    result = run(a.base, a.sources, not a.no_tests)
    print(json.dumps(result, indent=1))
    if a.out:
        Path(a.out).write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    if a.markdown:
        Path(a.markdown).write_text(markdown(result), encoding="utf-8")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
