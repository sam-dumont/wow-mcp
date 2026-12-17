"""The analysis' knowledge base: game reference and levelling knowledge,
searched with SQLite FTS5 (retrieval, not conclusions loaded up front).

Three sources, each document carrying its own `source`, `date` and `label`:

- `data/kb-reference.json.gz` (tools/kb/export.py): forever-db's quests,
  NPCs and items, and Polestar's own notes on its guides, dungeon runs and
  time model, quoted (GPL-3.0, Polestar's release in the file);
- Forever's client tables on wago.tools (product `wowf`, the latest build):
  spell names and descriptions, zones (AreaTable, with the levels of
  forever-db's quests there), talents, and the game's constraints: dungeon
  and raid level ranges (GroupFinderActivity), riding (mount items, riding
  skill), profession trainer tiers (SpellEffect). Fetched once a
  day at most and kept in the cache folder (MODEL3D_CACHE_DIR, shared with
  the 3D view and the item names);
- `data/kb/*.md`: short notes written from those sources, each saying so in
  its header (`label`).

Forever first; anything from Classic Era is labelled as such (D-345). No
website text: forever-db and Polestar are open (GPL-3.0), the client tables
are the game's own.

Two more inputs, both sourced statement by statement:

- `data/kb/rules.json`: the static rules code reads (riding tiers, rested
  rates, the quest XP share...), each with `source_url`, `source_type`,
  `date`, `confidence` and `scope` (forever | classic_fallback). Code reads
  a rule with `rule(name)`; a rule that isn't there is unknown, and the
  feature that needs it says so and skips (never a guess);
- `data/kb/research/`: the research catalogue, Markdown documents whose
  statements carry their sources, and JSON rules files in the same shape as
  rules.json (their rules win over rules.json's of the same name).

Every document carries where it comes from (`url`, `source_type`,
`confidence`, `scope`), so whoever reads the KB (the model driving the analysis,
the planner, the MCP tools kb_search and kb_rule) can cite it.
`shared(env)` is the one loaded copy a long-running process keeps (rebuilt
once a day at most).
"""

from __future__ import annotations

import contextlib
import csv
import gzip
import io
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

from wowstats import talent_hotfixes, upstream
from wowstats.kb import api

from . import kbfacts, kbschema

_HERE = Path(__file__).resolve()
DATA_DIRS = (_HERE.parents[1] / "data", _HERE.parents[2] / "data")
DAY = 86400
GAME_TABLES = ("SpellName", "Spell", "AreaTable", "Talent", "ChrClasses", "GroupFinderActivity", "Item",
               "ItemSparse", "SpellEffect", "SkillLine", "SkillLineAbility")
SKILL_STEP = "44"  # SpellEffect.Effect: learning a profession's next tier (MiscValue_0 skill, base points the tier)
MOUNT = ("15", "5")  # Item ClassID, SubclassID: Miscellaneous, Mount
RIDING = "762"  # SkillLine
# Search ranks by kind before bm25 (docs/design/coaching.md, section 6): a sourced statement, rule or guide
# answers a topic; an item, NPC or quest row whose name holds the same words only names a thing. Open questions
# sit between: they say what the KB doesn't know yet. A row whose title is the query still comes first.
STATEMENT_KINDS = ("static-rule", "kb-statement", "kb-fact", "kb-note", "kb-contradiction", "kb-build",
                   "polestar-guide", "polestar-dungeon", "note", "research", "research-statement", "rule")
_KIND_TIER = ("(CASE WHEN d.kind IN (" + ",".join(f"'{k}'" for k in STATEMENT_KINDS) + ") THEN 0 "
              "WHEN d.kind = 'kb-open-question' THEN 1 ELSE 2 END)")
# The rows that only name a thing (bulk reference and game tables): bm25 finds them by name, they are not
# embedded (wowstats/analysis/embed.py). Every other kind is, so a new kind of statement is covered as it lands.
UNEMBEDDED_KINDS = ("item", "npc", "quest", "recipe", "vendor", "spell", "zone", "talent", "dungeon", "raid")
FUSE_WINDOW, RRF_K = 50, 60  # the pilot's (2026-12-07): bm25's and the vectors' first 50, reciprocal rank k=60
GET_CAP = 4000  # a document's body as get and search_page(full=True) serve it (characters)


def _tier(kind: str) -> int:
    return 0 if kind in STATEMENT_KINDS else 1 if kind == "kb-open-question" else 2


def data_file(name: str) -> Path | None:
    for d in DATA_DIRS:
        p = d / name
        if p.exists():
            return p
    return None


def parse_md(text: str, name: str) -> dict:
    """A note: `---` front matter (title, source, date, label), then the body."""
    meta, body = {}, text
    if text.startswith("---\n"):
        head, _, body = text[4:].partition("\n---\n")
        for line in head.splitlines():
            k, _, v = line.partition(":")
            if k.strip():
                meta[k.strip()] = v.strip()
    return {"id": f"note:{name}", "kind": "note", "title": meta.get("title") or name, "body": body.strip(),
            "source": meta.get("source", ""), "date": meta.get("date", ""), "label": meta.get("label", "")}


GAME_FILE = "kb-game.json.gz"  # GameTables' cache, in MODEL3D_CACHE_DIR


class GameTables:
    """Forever's client tables from wago.tools, as KB documents."""

    def __init__(self, wago_url: str, product: str, cache: Path | None, on: bool = True):
        self.wago, self.product, self.cache, self.on = wago_url.rstrip("/"), product, cache, on
        self.lock = threading.Lock()

    def docs(self) -> tuple[list[dict], str | None]:
        """(documents, build) from the cache when it is under a day old, else
        from wago.tools; ([], None) when neither has them. In a serving
        process (upstream.fetch_later) a stale or missing cache is fetched in
        its own thread and this answers at once with what the cache has."""
        if not self.on:
            return [], None
        cached = self._cached()  # a whole file or none (write_file): no lock to read it
        if cached and time.time() - cached["checked"] < DAY:
            return cached["docs"], cached["build"]
        if upstream.fetch_later(self, self.refresh, self.cache / GAME_FILE if self.cache else None):
            return (cached["docs"], cached["build"]) if cached else ([], None)
        with self.lock:
            return self._fetched(cached)

    def refresh(self) -> None:
        """fetch_later's work: the tables from wago.tools into the cache."""
        with self.lock:
            self._fetched(self._cached())

    def _fetched(self, cached: dict | None) -> tuple[list[dict], str | None]:
        from wowstats.upstream import Upstream, build_of, builds_url, fetch, table_url
        from wowstats.upstream import write_file as _write

        try:
            build = build_of(fetch(builds_url(self.wago, self.product)))
            if cached and cached["build"] == build:
                docs = cached["docs"]
            else:
                tables = {}
                for t in GAME_TABLES:
                    body = fetch(table_url(self.wago, t, build), timeout=180)
                    tables[t] = list(csv.DictReader(io.StringIO((body or b"").decode("utf-8-sig"))))
                docs = game_docs(tables, f"Forever client tables {build} (wago.tools, product {self.product})")
                if self.product == upstream.PRODUCT and build == talent_hotfixes.BUILD:
                    docs = talent_hotfixes.game_docs(docs)
        except (Upstream, ValueError, KeyError, TypeError):
            return (cached["docs"], cached["build"]) if cached else ([], None)
        if self.cache:
            with contextlib.suppress(OSError):
                _write(self.cache / GAME_FILE, gzip.compress(json.dumps(
                    {"build": build, "checked": time.time(), "docs": docs, "format": 2},
                    separators=(",", ":")).encode(),
                    mtime=0))
        return docs, build

    def _cached(self) -> dict | None:
        if not self.cache:
            return None
        p = self.cache / GAME_FILE
        with contextlib.suppress(OSError, ValueError, KeyError):
            d = json.loads(gzip.decompress(p.read_bytes()))
            d["checked"] = float(d["checked"])
            if d.get("format") != 2 and self.product == upstream.PRODUCT and d["build"] == talent_hotfixes.BUILD:
                d["docs"] = talent_hotfixes.game_docs(d["docs"])
            return d
        return None


def game_docs(tables: dict[str, list[dict]], source: str) -> list[dict]:
    """KB documents from the client tables: one per named spell, zone and talent."""
    names = {r["ID"]: r.get("Name_lang") or "" for r in tables.get("SpellName", [])}
    desc = {r["ID"]: r for r in tables.get("Spell", [])}
    classes = {r["ID"]: r.get("Name_lang") or r.get("Filename") or r["ID"] for r in tables.get("ChrClasses", [])}
    docs = []

    def clean(s: str) -> str:
        return re.sub(r"\s+", " ", s or "").strip()

    for sid, name in names.items():
        if not name:
            continue
        d = desc.get(sid) or {}
        body = f"Spell {sid}: {name}."
        if clean(d.get("NameSubtext_lang")):
            body += f" ({clean(d['NameSubtext_lang'])})"
        if clean(d.get("Description_lang")):
            body += f" Description: {clean(d['Description_lang'])}"
        if clean(d.get("AuraDescription_lang")):
            body += f" Aura: {clean(d['AuraDescription_lang'])}"
        docs.append({"id": f"spell:{sid}", "kind": "spell", "title": name, "body": body, "source": source,
                     "date": "", "label": "game data"})
    areas = {r["ID"]: r for r in tables.get("AreaTable", [])}
    for aid, r in areas.items():
        name = r.get("AreaName_lang") or r.get("ZoneName") or ""
        if not name:
            continue
        parent = areas.get(r.get("ParentAreaID") or "")
        body = (f"Area {aid}: {name}." + (f" Inside {parent.get('AreaName_lang')} (area {parent['ID']})."
                                           if parent and parent.get("AreaName_lang") else "")
                + (f" Exploration level {r['ExplorationLevel']}." if r.get("ExplorationLevel") not in (None, "", "0")
                   else ""))
        docs.append({"id": f"zone:{aid}", "kind": "zone", "title": name, "body": body, "source": source, "date": "",
                     "label": "game data"})
    for r in tables.get("Talent", []):
        spells = [r.get(f"SpellRank_{i}") for i in range(9)]
        spells = [s for s in spells if s and s != "0"]
        if not spells:
            continue
        name = names.get(spells[0], "")
        d = desc.get(spells[0]) or {}
        body = (f"Talent {r['ID']}: {name} ({classes.get(r.get('ClassID'), 'class ' + str(r.get('ClassID')))}, "
                f"tab {r.get('TabID')}, row {r.get('TierID')}, column {r.get('ColumnIndex')}, {len(spells)} ranks; "
                f"rank spells {', '.join(spells)}). {clean(d.get('Description_lang'))}")
        docs.append({"id": f"talent:{r['ID']}", "kind": "talent", "title": name or f"talent {r['ID']}", "body": body,
                     "source": source, "date": "", "label": "game data"})
    docs += rule_docs(tables, source)
    return docs


def _num(v) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError, OverflowError):
        return 0


def _money(c: int) -> str:
    g, rest = divmod(c, 10000)
    s, cp = divmod(rest, 100)
    return " ".join(f"{n}{u}" for n, u in ((g, "g"), (s, "s"), (cp, "c")) if n) or "0"


def rule_docs(tables: dict[str, list[dict]], source: str) -> list[dict]:
    """The game's own constraints, from the client tables: dungeon level
    ranges (Group Finder), riding (mount items, riding skill), profession
    tiers. Facts only; the analysis looks them up."""
    names = {r["ID"]: r.get("Name_lang") or "" for r in tables.get("SpellName", [])}
    docs = []
    for r in tables.get("GroupFinderActivity", []):
        lo, hi = _num(r.get("MinLevel")), _num(r.get("MaxLevelSuggestion"))
        name = r.get("FullName_lang") or ""
        if not name or not hi:
            continue
        size = _num(r.get("MaxPlayers"))
        kind = "raid" if size > 5 else "dungeon"
        docs.append({"id": f"{kind}:{r['ID']}", "kind": kind, "title": name, "source": source, "date": "",
                     "label": "game data",
                     "body": f"{name}: the Group Finder lists it for levels {lo} to {hi} (Forever client, "
                             f"GroupFinderActivity {r['ID']}; map {r.get('MapID')}"
                             + (f", up to {size} players" if size else "") + ")."})
    item = {r["ID"]: r for r in tables.get("Item", [])}
    sparse = {r["ID"]: r for r in tables.get("ItemSparse", [])}
    tiers: dict[tuple[int, int], list[str]] = {}
    for iid, r in item.items():
        if (r.get("ClassID"), r.get("SubclassID")) != MOUNT or iid not in sparse:
            continue
        sp = sparse[iid]
        tiers.setdefault((_num(sp.get("RequiredLevel")), _num(sp.get("BuyPrice"))), []).append(
            f"{sp.get('Display_lang')} ({iid})")
    riding = [(names.get(r.get("Spell"), "") or f"spell {r.get('Spell')}", r.get("Spell"),
               _num(r.get("MinSkillLineRank"))) for r in tables.get("SkillLineAbility", [])
              if r.get("SkillLine") == RIDING]
    if tiers or riding:
        lines = []
        for (lv, price), its in sorted(tiers.items(), key=lambda x: (x[0][0], x[0][1])):
            lines.append(f"{len(its)} mount items need level {lv}" + (f" and list a vendor price of {_money(price)}"
                                                                     if price else ", no vendor price")
                         + f" (e.g. {', '.join(sorted(its)[:3])})")
        body = ("Riding in the Forever client's tables. Mount items (Item class 15, subclass 5): "
                + "; ".join(lines) + ". "
                + ("Riding skill spells: " + "; ".join(f"{n} (spell {i}, from riding skill {k})"
                                                     for n, i, k in sorted(riding, key=lambda x: x[2])) + ". "
                   if riding else "")
                + "Vendor prices are the client's, before any reputation discount; the trainer's fee is not in the "
                  "client (see the riding note for the Classic Era numbers).")
        docs.append({"id": "rule:riding", "kind": "rule", "title": "Riding: levels and prices", "body": body,
                     "source": source, "date": "", "label": "game data"})
    skills = {r["ID"]: r.get("DisplayName_lang") or "" for r in tables.get("SkillLine", [])}
    steps: dict[str, list[tuple[int, str, str]]] = {}
    for r in tables.get("SpellEffect", []):
        if r.get("Effect") != SKILL_STEP:
            continue
        sk = skills.get(r.get("EffectMiscValue_0") or "")
        tier = _num(r.get("EffectBasePoints") or r.get("EffectBasePointsF"))
        if sk and tier:
            steps.setdefault(sk, []).append((tier, names.get(r.get("SpellID"), ""), r.get("SpellID")))
    for sk, ts in sorted(steps.items()):
        seen, parts = set(), []
        for tier, n, sid in sorted(ts):
            if tier in seen:
                continue
            seen.add(tier)
            parts.append(f"tier {tier}: {n or 'spell'} (spell {sid})")
        docs.append({"id": f"rule:profession:{sk.lower().replace(' ', '-')}", "kind": "rule",
                     "title": f"{sk}: trainer tiers", "source": source, "date": "", "label": "game data",
                     "body": f"{sk} trainer tiers in the Forever client: " + "; ".join(parts)
                             + ". The skill cap per tier is not in the client (see the professions note)."})
    return docs


QUEST_RE = re.compile(r"Level (\d+), needs level (\d+).*?area (\d+)\.")


def zone_levels(docs: list[dict]) -> dict[str, str]:
    """Per area id, a line on the levels of the quests given there, from
    forever-db's quests (the packaged KB)."""
    by: dict[str, list[tuple[int, int]]] = {}
    for d in docs:
        if d.get("kind") == "quest" and (m := QUEST_RE.search(d.get("body") or "")):
            by.setdefault(m.group(3), []).append((int(m.group(1)), int(m.group(2))))
    out = {}
    for area, qs in by.items():
        lv = sorted(q[0] for q in qs if q[0] > 0)
        if len(lv) < 3:
            continue
        mid = lv[len(lv) // 4], lv[(3 * len(lv)) // 4]
        out[area] = (f" Quests here (forever-db, {len(lv)}): levels {lv[0]} to {lv[-1]}, the middle half {mid[0]} "
                     f"to {mid[1]}; the lowest needs level {min(q[1] for q in qs)}.")
    return out


class KB:
    """The document and FTS5 tables in one SQLite database."""

    def __init__(self, docs: list[dict], meta: dict | None = None, db: sqlite3.Connection | None = None):
        self.meta = meta or {}
        self.lock = threading.Lock()
        self.vec = None  # (ids, unit vectors, encoder): attach_vectors
        if db is not None:  # an index saved by save(), opened read-only
            self.db = db
            return
        # The packaged index has over 60,000 documents. Its FTS pages can
        # be reclaimed while the character's history occupies memory.
        self.db = sqlite3.connect("" if len(docs) >= 10_000 else ":memory:", check_same_thread=False)
        # `fact`: a sourced record's corroboration and dated periods
        # (wowstats.analysis.kbfacts), as JSON; served with each hit, the
        # periods evaluated on the day of the request.
        self.db.execute("CREATE TABLE docs (id TEXT PRIMARY KEY, kind TEXT, title TEXT, body TEXT, source TEXT, "
                        "date TEXT, label TEXT, url TEXT, source_type TEXT, confidence TEXT, scope TEXT, "
                        "last_verified TEXT, fact TEXT)")
        self.db.execute("CREATE VIRTUAL TABLE fts USING fts5(title, body, kind UNINDEXED, content='docs', "
                        "content_rowid='rowid', tokenize='unicode61 remove_diacritics 2')")
        def records():
            seen = set()
            for d in docs:
                if d["id"] in seen:
                    continue
                seen.add(d["id"])
                prov = provenance(d)
                yield (d["id"], d["kind"], d["title"], d["body"], d.get("source", ""), d.get("date", ""),
                       d.get("label", ""), prov["url"], prov["source_type"], prov["confidence"], prov["scope"],
                       prov.get("last_verified") or "",
                       json.dumps(d["fact"], ensure_ascii=False) if d.get("fact") else "")

        self.db.executemany("INSERT INTO docs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", records())
        self.db.execute("INSERT INTO fts(rowid, title, body, kind) SELECT rowid, title, body, kind FROM docs")
        self.db.execute("CREATE TABLE meta (value TEXT)")
        self.db.execute("INSERT INTO meta VALUES (?)", (json.dumps(self.meta, default=list),))
        self.db.commit()

    def save(self, path: str) -> None:
        """The index as a file: each tool server of a run opens it read-only
        instead of building its own."""
        out = sqlite3.connect(path)
        with self.lock:
            self.db.backup(out)
        out.close()

    @classmethod
    def open(cls, path: str) -> KB:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        meta = json.loads(db.execute("SELECT value FROM meta").fetchone()[0])
        return cls([], meta, db)

    def __len__(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM docs").fetchone()[0]

    def kinds(self) -> dict[str, int]:
        with self.lock:
            return dict(self.db.execute("SELECT kind, COUNT(*) FROM docs GROUP BY kind ORDER BY kind").fetchall())

    @staticmethod
    def _terms(q: str) -> list[str]:
        """Free text to FTS5 terms: each word once, quoted, prefix-free."""
        words = re.findall(r"[\w']+", q.lower())
        return list(dict.fromkeys('"' + w.replace('"', "") + '"' for w in words[:12]))

    @classmethod
    def _match(cls, q: str) -> str:
        """Free text to an FTS5 query: words ANDed."""
        return " ".join(cls._terms(q))

    def search(self, query: str, kind: str | None = None, limit: int = 8, scope: str | None = None) -> list[dict]:
        return self.search_page(query, kind, limit, scope)["results"]

    def search_page(self, query: str, kind: str | None = None, limit: int = 8, scope: str | None = None,
                    offset: int = 0, full: bool = False) -> dict:
        """Rows with every word first. When fewer than a page have every word, the rows with some of them follow,
        those with more of the words first (`matched_terms`: all, all_then_some, or any when none has them all).
        The set is decided by the query and page size, never by the offset, so paging never switches sets.
        Within that, statements, rules and guides rank above item, NPC and quest rows (STATEMENT_KINDS), then
        bm25 with the title weighted 4 to 1.

        With the vectors attached (attach_vectors), the first FUSE_WINDOW rows are hybrid: bm25's first
        FUSE_WINDOW and the closest FUSE_WINDOW embedded documents fused by reciprocal rank (k=RRF_K), a row whose
        title is the query first, then the kind tier as above. Past the window, bm25's order goes on.

        `full`: each result also carries its document's `body` (cut like get's), so a rule check is one
        call, not a search then a kb_get (#717)."""
        terms = self._terms(query)
        if not terms:
            return {"results": [], "total": 0, "matched_terms": "all"}
        limit = max(1, min(int(limit or 8), 25))
        qv = None
        if self.vec is not None and kind not in UNEMBEDDED_KINDS:
            with contextlib.suppress(Exception):  # the vector half is a bonus: any failure there is BM25 alone
                qv = self.vec[2].embed([query])[0]
        with self.lock:
            if qv is None:
                rows, total, matched_terms, *_ = self._bm25(terms, query, kind, scope, limit, limit, offset)
            else:
                rows, total, matched_terms = self._hybrid(terms, query, kind, scope, limit, offset, qv)
            body = {}
            if full and rows:
                ids = [r[0] for r in rows]
                body = dict(self.db.execute(f"SELECT id, substr(body, 1, {GET_CAP}) FROM docs WHERE id IN "
                                            f"({', '.join('?' * len(ids))})", ids).fetchall())
        return {"results": [served_fact({"id": r[0], "kind": r[1], "title": r[2], "snippet": r[3], "source": r[4],
                                         "label": r[5], "url": r[6], "source_type": r[7], "date": r[8],
                                         "confidence": r[9], "scope": r[10], "last_verified": r[11],
                                         **({"body": body.get(r[0])} if full else {})}, r[12])
                            for r in rows],
                "total": total, "matched_terms": matched_terms}

    _COLS = ("d.id, d.kind, d.title, {snippet}, d.source, d.label, d.url, d.source_type, d.date, d.confidence, "
             "d.scope, d.last_verified, d.fact")

    def _bm25(self, terms: list[str], query: str, kind: str | None, scope: str | None, page: int, n: int,
              offset: int) -> tuple[list[tuple], int, str, str, list]:
        """(n rows from offset, total, matched_terms, the match's SQL and its arguments) in bm25's order; `page`
        decides the set (search_page)."""
        source = " FROM fts JOIN docs d ON d.rowid = fts.rowid WHERE fts MATCH ?"
        args: list = [" ".join(terms)]
        if kind:
            source += " AND d.kind = ?"
            args.append(kind)
        if scope:
            source += " AND d.scope = ?"
            args.append(scope)
        count = "SELECT COUNT(*)" + source
        total = self.db.execute(count, args).fetchone()[0]
        matched_terms = "all"
        covered, cover_args = "", []
        if total < page and len(terms) > 1:
            matched_terms = "all_then_some" if total else "any"
            args[0] = " OR ".join(terms)
            total = self.db.execute(count, args).fetchone()[0]
            # How many of the query's words a row has: each term's matches are computed once by SQLite.
            covered = "(" + " + ".join(["(d.rowid IN (SELECT rowid FROM fts WHERE fts MATCH ?))"] * len(terms))
            covered += ") DESC, "
            cover_args = terms
        sql = ("SELECT " + self._COLS.format(snippet="snippet(fts, 1, '[', ']', ' ... ', 24)") + source
               + f" ORDER BY (d.title = ? COLLATE NOCASE) DESC, {covered}{_KIND_TIER}, bm25(fts, 4.0, 1.0), d.id"
               " LIMIT ? OFFSET ?")
        rows = self.db.execute(sql, [*args, query.strip(), *cover_args, n, offset]).fetchall()
        return rows, total, matched_terms, source, args

    def _hybrid(self, terms: list[str], query: str, kind: str | None, scope: str | None, limit: int, offset: int,
                qv) -> tuple[list[tuple], int, str]:
        bm, total, matched_terms, source, args = self._bm25(terms, query, kind, scope, limit, FUSE_WINDOW, 0)
        ids, mat, _ = self.vec
        near = []
        for i in (-(mat @ qv)).argsort(kind="stable")[:FUSE_WINDOW * 4 if kind or scope else FUSE_WINDOW]:
            near.append(ids[int(i)])
        if kind or scope:  # the closest of those the filters keep
            marks = ",".join("?" * len(near))
            keep = {r[0] for r in self.db.execute(
                f"SELECT id FROM docs WHERE id IN ({marks})" + (" AND kind = ?" if kind else "")
                + (" AND scope = ?" if scope else ""), [*near, *([kind] if kind else []), *([scope] if scope else [])])}
            near = [i for i in near if i in keep]
        near = near[:FUSE_WINDOW]
        score: dict[str, float] = {}
        for ranked in ([r[0] for r in bm], near):
            for rank, i in enumerate(ranked):
                score[i] = score.get(i, 0.0) + 1.0 / (RRF_K + rank)
        rows = {r[0]: r for r in bm}
        extra = [i for i in near if i not in rows]
        if extra:
            marks = ",".join("?" * len(extra))
            # Rows the words matched beyond bm25's window are counted in `total` already.
            matched = {r[0] for r in self.db.execute(f"SELECT d.id{source} AND d.id IN ({marks})", [*args, *extra])}
            total += sum(1 for i in extra if i not in matched)
            for r in self.db.execute("SELECT " + self._COLS.format(snippet="substr(d.body, 1, 200)")
                                     + f" FROM docs d WHERE d.id IN ({marks})", extra):
                rows[r[0]] = r
        want = query.strip().lower()
        fused = sorted(score, key=lambda i: ((rows[i][2] or "").lower() != want, _tier(rows[i][1]), -score[i], i))
        page = [rows[i] for i in fused[offset:offset + limit]]
        if len(page) < limit and total > len(fused):  # past the window: bm25's order, less what the window showed
            skip, seen = max(0, offset - len(fused)), set(fused)
            more, *_ = self._bm25(terms, query, kind, scope, limit, skip + limit + len(extra), FUSE_WINDOW)
            page += [r for r in more if r[0] not in seen][skip:skip + limit - len(page)]
        return page, total, matched_terms

    def attach_vectors(self, enc, stored: tuple[list[str], object] | None) -> int:
        """The embedded documents' vectors (embed.read_vectors), matched by the text embedded: a document whose
        text has no stored vector is ranked by bm25 alone. Returns how many documents have one."""
        if enc is None or not stored:
            return 0
        from . import embed

        keys, mat = stored
        at = {k: i for i, k in enumerate(keys)}
        ids, rows = [], []
        with self.lock:
            marks = ",".join("?" * len(UNEMBEDDED_KINDS))
            for i, title, body in self.db.execute(f"SELECT id, title, body FROM docs WHERE kind NOT IN ({marks}) "
                                                  "ORDER BY id", UNEMBEDDED_KINDS):
                j = at.get(embed.key_of(embed.text_of({"title": title, "body": body})))
                if j is not None:
                    ids.append(i)
                    rows.append(j)
        if ids:
            self.vec = (ids, mat[rows], enc)
        return len(ids)

    def get(self, ids: list[str], cap: int = GET_CAP) -> list[dict]:
        out = []
        with self.lock:
            for i in ids[:10]:
                r = self.db.execute("SELECT id, kind, title, body, source, date, label, url, source_type, "
                                    "confidence, scope, last_verified, fact FROM docs WHERE id = ?",
                                    (str(i),)).fetchone()
                if r:
                    out.append(served_fact({"id": r[0], "kind": r[1], "title": r[2], "body": r[3][:cap],
                                            "source": r[4], "date": r[5], "label": r[6], "url": r[7],
                                            "source_type": r[8], "confidence": r[9], "scope": r[10],
                                            "last_verified": r[11]}, r[12]))
                elif (g := (self.meta.get("groups") or {}).get(str(i))):
                    # A research group (the statement the guides cite): its text and its rows' ids.
                    out.append({"id": g["id"], "kind": "kb-group", "title": f"{g['lane']} {g.get('title') or ''}"
                                .strip(), "body": g["text"][:cap], "rows": g["rows"], "source": g["source_url"],
                                "date": g["date"], "url": g["source_url"], "source_type": g["source_type"],
                                "confidence": g["confidence"], "scope": g["scope"],
                                "last_verified": g["last_verified"]})
                else:
                    out.append({"id": str(i), "missing": True})
        return out

    def rule(self, name: str) -> dict | None:
        """A static rule by name (rules.json, or the research's rules), with
        its source; None when the KB has no sourced rule of that name. When
        another lane says otherwise (`<name>@<lane>`), the versions are
        resolved by source authority (kbfacts.resolve): the winner, the
        lower versions under `outranked` with their quote, a dispute at the
        same authority under `conflicts`."""
        rules = self.meta.get("rules") or {}
        r = rules.get(name)
        if r is None:
            return None
        allow = _allow()
        others = [v for k, v in sorted(rules.items()) if k.startswith(name + "@")]
        return kbfacts.resolve([r, *others], allow) if others else kbfacts.serve(r, allow)

    def rules(self) -> dict:
        return dict(self.meta.get("rules") or {})

    def nearest_rules(self, name: str, n: int = 8) -> list[str]:
        """Rule names close to one the KB doesn't have, closest first: words in common (split on dots,
        underscores, spaces and dashes, a word matching another's start counting), then the longest shared
        start, then spelling. `mobs.outdoor_damage` finds `creature.damage`."""
        import difflib

        def words(s: str) -> list[str]:
            return [w for w in re.split(r"[._\s-]+", s.lower()) if w]

        want = words(name)
        if not want:
            return []
        low = name.lower().strip()
        scored = []
        for k in (self.meta.get("rules") or {}):
            if "@" in k:
                continue
            have = words(k)
            shared = sum(any(h.startswith(w) or w.startswith(h) for h in have) for w in want if len(w) > 2)
            prefix = len(os.path.commonprefix([low, k.lower()]))
            close = difflib.SequenceMatcher(None, low, k.lower()).ratio()
            if shared or prefix >= 3 or close >= 0.6:
                scored.append((-shared, -prefix, -close, k))
        return [k for *_, k in sorted(scored)[:n]]

    def names(self, kind: str) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT title FROM docs WHERE kind = ?", (kind,)) if r[0]}


def packaged() -> tuple[list[dict], dict]:
    p = data_file("kb-reference.json.gz")
    if p is None:
        return [], {}
    d = json.loads(gzip.decompress(p.read_bytes()))
    meta = {"polestar": d.get("polestar"), "forever_db": d.get("forever_db"),
            "ui_map": {int(k): tuple(v) for k, v in (d.get("ui_map") or {}).items()}}
    return d.get("docs") or [], meta


def with_craft_docs(items: list[dict]) -> list[dict]:
    """Index the craft reference alongside the short item entries, even with live DB2 downloads off."""
    from wowstats import crafting

    ref = crafting.reference()
    build = ref.get("source", {}).get("client_tables", {}).get("build")
    if not build:
        return items
    related = {}
    docs = []
    for spell, r in ref["recipes"].items():
        ident = f"recipe:{spell}"
        title = r.get("name") or f"Spell {spell}"
        profession = crafting.NAMES[r["p"]]
        mats = ", ".join(f"{n} × {crafting.name(i)} ({i})" for i, n in r["r"])
        parts = [f"{profession} spell {spell}.", f"Yellow at {r['y']}, grey at {r['g']}.", f"Reagents: {mats}."]
        if iid := r.get("i"):
            parts.append(f"Creates {r['n']} × {crafting.name(iid)} (item {iid}).")
            related.setdefault(iid, []).append(ident)
        for pattern in ref["_teaches"].get(int(spell), []):
            rank = ref["patterns"][str(pattern)][1]
            need = f" requires {profession} {rank}" if rank else ""
            parts.append(f"{crafting.name(pattern)} (item {pattern}){need}.")
            related.setdefault(pattern, []).append(ident)
            if (pattern, "Alliance") in ref["_favor"] or (pattern, "Horde") in ref["_favor"]:
                parts.append(f"Recorded Merchant's Favor vendors: favor:{pattern}.")
        docs.append({"id": ident, "kind": "recipe", "title": title, "body": " ".join(parts),
                     "source": f"Forever client tables {build} (SkillLineAbility, SpellReagents, SpellEffect, "
                               "ItemSparse)",
                     "label": "game data", "url": f"https://wago.tools/db2/SkillLineAbility?build={build}",
                     "source_type": "Forever client tables", "scope": "forever", "confidence": "high"})
    # A lookup by item ID can go straight to the recipe, including when this item teaches it.
    indexed = []
    for d in items:
        if d["kind"] == "item" and (key := d["id"].removeprefix("item:")).isdecimal() and int(key) in related:
            d = {**d, "body": d["body"] + " Craft reference: " + ", ".join(related[int(key)]) + "."}
        indexed.append(d)
    offers = {}
    for (iid, side), w in ref["_favor"].items():
        offers.setdefault(iid, []).append(f"{side}: {w['npc']} in {w['area']} ({w['x']}, {w['y']}), {w['price']}.")
    for iid, lines in offers.items():
        source = next(ref["_favor"][iid, s]["source"] for s in ("Alliance", "Horde") if (iid, s) in ref["_favor"])
        docs.append({"id": f"favor:{iid}", "kind": "vendor", "title": crafting.name(iid), "body": " ".join(lines),
                     "source": "Data from ForeverDB.net (https://foreverdb.net)", "url": source,
                     "source_type": "recorded vendor offers", "scope": "forever", "confidence": "high",
                     "label": "vendor observation"})
    return indexed + docs


def notes() -> list[dict]:
    """The KB's Markdown notes (riding.md, professions.md...), top level only."""
    return [parse_md(api.document(n), Path(n).stem) for n in api.names() if n.endswith(".md") and "/" not in n]


def lanes() -> list[tuple[str, dict]]:
    """[(document name, document)] of the research lanes (research/*.json), in name order."""
    out = []
    for n in api.names("research/"):
        if n.endswith(".json") and n.count("/") == 1:
            d = api.document(n)
            if isinstance(d, dict):
                out.append((n, d))
    return out


RULE_FIELDS = ("source_url", "source_type", "date", "confidence", "scope", "last_verified")
SCOPES = ("forever", "classic_fallback")


def load_rules(paths: list, allow: dict | None = None) -> tuple[dict, list[str]]:
    """Rules documents in order (later ones win; each a document name, or a (name, document) pair): {name: rule};
    a rule that fails
    the schema (wowstats.analysis.kbschema: a source field missing, an
    unknown scope or confidence, a domain off data/kb/sources.json) is left
    out, and said so."""
    from . import kbschema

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


def research_records(allow: dict | None = None) -> tuple[list[dict], list[str]]:
    """The research lanes' fact rows and notes (row_docs), contradictions and open questions
    (data/kb/research/*.json, tools/kb/import_lane.py) as KB documents, each
    with its sources and last_verified; a record that fails the schema is
    left out, and said so."""
    from . import kbschema

    files = [(Path(n), d) for n, d in lanes()]
    if not files:
        return [], []
    allow = kbschema.load_allow() if allow is None else allow
    docs, bad = [], []
    # A refresh (tools/kb/refresh.py) replaces a statement by naming it in
    # `supersedes`, or the old one names its replacement in `superseded_by`;
    # past its `expires` a statement is out. The weekly job
    # (tools/kb/lifecycle.py) removes them from the files; until it runs,
    # the loader already leaves them out.
    from datetime import UTC, datetime

    today = datetime.now(UTC).date()
    gone = kbschema.retired_ids([r for _, f in files for r in f.get("statements") or []], today)
    for p, f in files:
        lane = f.get("lane") or p.stem
        docs += row_docs(lane, f, allow, today, bad, p.name)
        for key, kind in (("statements", "kb-statement"), ("contradictions", "kb-contradiction")):
            for r in f.get(key) or []:
                if r.get("id") in gone:
                    continue
                errs = kbschema.check(r, allow)
                if errs:
                    bad.append(f"{p.name}: {r.get('id')}: {'; '.join(errs)}")
                    continue
                title = (r.get("title") or "") + (" (contradiction)" if kind == "kb-contradiction" else "")
                fact = fact_of(r, allow)
                us = kbschema.urls(r)
                docs.append({"id": r["id"], "kind": kind, "title": f"{lane} {r.get('doc') or ''} {title}".strip(),
                             "body": dated_body(r, r["text"], "text") + (" Sources: " + " ".join(us) if len(us) > 1
                                                                         else ""),
                             "source": r["source_url"], "date": r["date"], "label": fact["label"],
                             "url": r["source_url"], "source_type": r["source_type"],
                             "confidence": fact["confidence"], "scope": r["scope"],
                             "last_verified": r["last_verified"], "lane": lane, "fact": fact})
        # Talent builds (class-meta `builds`, a list) and levelling paths (classes `paths`, by class): sourced
        # records like statements, so searchable like them.
        for key in ("builds", "paths"):
            recs = f.get(key) or []
            for cls, r in (recs.items() if isinstance(recs, dict) else ((None, r) for r in recs)):
                if not isinstance(r, dict) or r.get("id") in gone:
                    continue
                errs = kbschema.check(r, allow)
                if errs:
                    bad.append(f"{p.name}: {key}: {r.get('id') or cls}: {'; '.join(errs)}")
                    continue
                docs.append(build_doc(lane, key, cls, r, fact_of(r, allow)))
        for i, q in enumerate(f.get("open_questions") or [], 1):
            # One without an id gets its place in the list: a shared fallback id kept only the first of them.
            docs.append({"id": open_question_id(lane, i, q), "kind": "kb-open-question",
                         "title": f"{lane}: open question", "body": q.get("text", "") + (
                             f" ({q['why']})" if q.get("why") else ""),
                         "source": f"research lane {lane}: an open question, no source answers it", "date": "",
                         "label": "no source answers this: unknown", "url": "", "source_type": "open question",
                         "confidence": "", "scope": "", "lane": lane})
    return docs, bad


# The research files' record collections and the kind each is indexed as; `rules` go through load_rules,
# `groups` are what kb_get answers for a group's id (research_groups), never a search hit of their own.
# tests/test_kb_index_whole.py fails on a collection named in no list here.
RESEARCH_COLLECTIONS = {"statements": "kb-statement", "facts": "kb-fact", "notes": "kb-note",
                        "contradictions": "kb-contradiction", "builds": "kb-build", "paths": "kb-build",
                        "open_questions": "kb-open-question", "rules": "static-rule", "groups": "kb-group"}


def _who(a: dict) -> str:
    """Who a row is for, in words: "" for everyone at every level."""
    parts = [", ".join(a.get("specs") or []), ", ".join(c.title() for c in a.get("classes") or [])]
    lv = a.get("levels")
    parts.append(f"levels {lv[0]}-{lv[1]}" if lv else "")
    modes = a.get("modes") or []
    parts.append(f"{modes[0]} only" if len(modes) == 1 else "")
    parts.append(a.get("side") or "")
    return " ".join(x for x in parts if x)


def row_docs(lane: str, f: dict, allow: dict, today, bad: list, fname: str) -> list[dict]:
    """A research lane's fact rows and notes (wowstats.kbrows) as KB documents: a fact's subject, attribute,
    value, who it is for, since when and the source's own words; a note's subject and text. A row of a group
    past its `expires`, or one a newer row names in `supersedes`, is left out until the weekly job removes it."""
    from wowstats import kbrows

    from . import kbschema

    groups = f.get("groups") if isinstance(f.get("groups"), dict) else {}
    rows = [r for r in f.get("facts") or [] if isinstance(r, dict)]
    gone = {r["supersedes"] for r in rows if r.get("supersedes")}
    out = []
    for kind, key in (("kb-fact", "facts"), ("kb-note", "notes")):
        for r in f.get(key) or []:
            if not isinstance(r, dict) or r.get("id") in gone or r.get("valid_until") \
                    or kbschema.expired(groups.get(r.get("statement")) or {}, today):
                continue
            errs = kbrows.fact_problems(r, allow) if kind == "kb-fact" else kbrows.note_problems(r, allow)
            if errs:
                bad.append(f"{fname}: {r.get('id')}: {'; '.join(errs)}")
                continue
            name = kbrows.subject_name(r["subject"])
            g = groups.get(r.get("statement")) or {}
            who = _who(r.get("applies_to") or {})
            if kind == "kb-fact":
                value = r["effect"] if r["attribute"] == "effect" else \
                    f"{r['old']} -> {r['new']}" if r.get("old") not in (None, "") else r.get("new")
                unit = f" {r['unit']}" if r.get("unit") else ""
                body = (f"{name}: {r['effect']}. {r['attribute'].replace('_', ' ')}: {value}{unit}"
                        f"{f' ({who})' if who else ''}. In force since {r['valid_from']}. "
                        f"The source says: \"{r['quote']}\"")
                title = f"{lane} {name} {r['attribute'].replace('_', ' ')}"
                src = {**r, "sources": [{"url": r["source_url"], "quote": r["quote"]}]}
            else:
                body = f"{name}: {r['text']}" + (f" ({who})" if who else "")
                title = f"{lane} {g.get('title') or name}"
                src = r
            fact = fact_of(src, allow)
            out.append({"id": r["id"], "kind": kind, "title": title, "body": body, "source": r["source_url"],
                        "date": r.get("valid_from") or r["date"], "label": fact["label"], "url": r["source_url"],
                        "source_type": r["source_type"], "confidence": fact["confidence"], "scope": r["scope"],
                        "last_verified": r["last_verified"], "lane": lane, "fact": fact})
    return out


def research_groups() -> dict[str, dict]:
    """{group id: the group as the guides read it (wowstats.kbrows.statements), with its lane}: kb_get's answer
    for a statement id the guides and gear fit cite."""
    from wowstats import kbrows

    return {g["id"]: {**g, "lane": lane} for lane, doc in kbrows.lanes().items() for g in kbrows.statements(doc)}


def open_question_id(lane: str, i: int, q: dict) -> str:
    return q.get("id") or f"{lane}:open:{i}"


def build_doc(lane: str, key: str, cls: str | None, r: dict, fact: dict) -> dict:
    """A talent build (`builds`) or levelling path (`paths`, keyed by class) as a KB document."""
    who = (r.get("class") or cls or "").title()
    level = f"level {r['level']} " if r.get("level") else ""
    what = "levelling talent path" if key == "paths" else f"{level}talent build"
    title = " ".join(x for x in (lane, r.get("spec"), who, r.get("role"), what) if x)
    talents = ", ".join(f"{t['talent']} {t['rank']}" for t in r.get("key_talents") or [] if t.get("talent"))
    parts = [f"{r.get('spec') or ''} {who} {what}, split {r.get('split') or 'unknown'}.".strip(),
             r.get("note") or r.get("based_on") or "",
             f"Key talents: {talents}." if talents else "",
             " ".join(f"{a}." for a in r.get("alternatives") or [])]
    return {"id": r.get("id") or f"{lane}:{key}:{(cls or '').lower()}", "kind": "kb-build", "title": title,
            "body": " ".join(x for x in parts if x), "source": r["source_url"], "date": r["date"],
            "label": fact["label"], "url": r["source_url"], "source_type": r["source_type"],
            "confidence": fact["confidence"], "scope": r["scope"], "last_verified": r["last_verified"],
            "lane": lane, "fact": fact}


def rule_docs_of(rules: dict, allow: dict | None = None) -> list[dict]:
    allow = _allow() if allow is None else allow
    out = []
    for n, r in sorted(rules.items()):
        fact = fact_of(r, allow)
        body = (f"{r.get('statement') or ''} Value: {json.dumps(r.get('value'), ensure_ascii=False)}."
                if not r.get("dated") else dated_body(r, "", "value"))
        out.append({"id": f"static-rule:{n}", "kind": "static-rule", "title": f"Rule {n}", "body": body.strip(),
                    "source": r["source_url"], "date": r["date"], "label": fact["label"], "url": r["source_url"],
                    "source_type": r["source_type"], "confidence": fact["confidence"], "scope": r["scope"],
                    "last_verified": r.get("last_verified", ""), "fact": fact})
    return out


def fact_of(r: dict, allow: dict) -> dict:
    """What a search hit carries of a sourced record: its corroboration
    (kbfacts.corroborate) and, when dated, its periods."""
    f = kbfacts.corroborate(r, allow)
    return {**f, "dated": r["dated"]} if r.get("dated") else f


def dated_body(r: dict, text: str, key: str) -> str:
    """A dated record's indexed text: every period's wording, so a search
    finds it whatever the day; the hit says which one holds (served_fact)."""
    if not r.get("dated"):
        return text
    parts = []
    for p in r["dated"]:
        when = " ".join(x for x in (f"from {p['from']}" if p.get("from") else "",
                                    f"until {p['until']}" if p.get("until") else "") if x)
        said = p.get("text") or p.get("statement") or ""
        parts.append(f"{when.capitalize()}: {said}" + ("" if key != "value" or "value" not in p else
                                                       f" Value: {json.dumps(p['value'], ensure_ascii=False)}."))
    return " ".join(parts)


def served_fact(row: dict, fact: str | None) -> dict:
    """A search or get hit with its record's corroboration and, when
    dated, what holds today (kbfacts.in_force)."""
    if not fact:
        return row
    f = json.loads(fact)
    periods = f.pop("dated", None)
    row = {**row, **{k: v for k, v in f.items() if k != "confidence"}}
    if periods:
        now = kbfacts.in_force({"dated": periods})
        row["now"] = {k: now[k] for k in ("value", "statement", "text", "as_of", "next_change", "since") if k in now}
    return row


_ALLOW_LOCK = threading.Lock()  # its own: build() runs under _SHARED_LOCK and reads it too


def _allow() -> dict:
    with _ALLOW_LOCK:
        if "allow" not in _RULES:
            _RULES["allow"] = kbschema.load_allow()
        return _RULES["allow"]


STATEMENT_URL = re.compile(r"https?://[^\s)>\]]+")


def research_docs() -> list[dict]:
    """The research catalogue's Markdown: one document per file, plus one per
    statement that names its source (a line or bullet with a URL; its
    `type:`, `date:`, `confidence:` and `scope:` read from the same line
    when written there, else from the file's front matter)."""
    out = []
    for n in api.names("research/"):
        if not n.endswith(".md"):
            continue
        p = Path(n)
        doc = parse_md(api.document(n), p.stem)
        doc.update(id=f"research:{p.stem}", kind="research")
        front = {k: doc.get(k) for k in ("source_type", "confidence", "scope")}
        out.append(doc)
        for i, line in enumerate(doc["body"].splitlines(), 1):
            urls = STATEMENT_URL.findall(line)
            if not urls:
                continue
            meta = {k: (re.search(rf"\b{k}:\s*([\w.-]+)", line, re.I) or [None, None])[1]
                    for k in ("type", "date", "confidence", "scope")}
            text = re.sub(r"^[\s*-]+", "", line).strip()
            out.append({"id": f"research:{p.stem}:{i}", "kind": "research-statement",
                        "title": text[:80], "body": text, "source": urls[0], "date": meta["date"] or doc["date"],
                        "label": doc.get("label", ""), "url": urls[0],
                        "source_type": meta["type"] or front.get("source_type") or "research",
                        "confidence": meta["confidence"] or front.get("confidence") or "",
                        "scope": meta["scope"] or front.get("scope") or ""})
    return out


def rules_paths() -> list[str]:
    """The documents that hold rules, in load order: rules.json, then the research lanes."""
    return [n for n in ["rules.json"] + [n for n, _ in lanes()] if api.exists(n)]


def research_summary() -> dict:
    """Per research lane: its title, last_verified and counts (the MCP's
    kb_topics and the analysis brief list them)."""
    out = {}
    for n, f in lanes():
        p = Path(n)
        with contextlib.suppress(OSError, ValueError):
            # A lane's research documents, by id. Statements folded in from
            # another lane or written by a model pass carry no document: they
            # count as statements, never as a nameless "" document.
            docs: dict[str, str] = {}
            groups = f.get("groups") if isinstance(f.get("groups"), dict) else {}
            for s in list(f.get("statements") or []) + list(groups.values()):
                if s.get("doc"):
                    docs.setdefault(s["doc"], s.get("title") or "")
            out[f.get("lane") or p.stem] = {
                "title": f.get("title"), "last_verified": f.get("last_verified"),
                "facts": len(f.get("facts") or []), "notes": len(f.get("notes") or []),
                "rules": len(f.get("rules") or {}),
                "contradictions": len(f.get("contradictions") or []),
                "open_questions": len(f.get("open_questions") or []), "documents": docs}
    return out


POLESTAR_URL = "https://github.com/fitzforge/polestar/blob/{commit}/{path}"


def provenance(d: dict) -> dict:
    """Where a document comes from, for a citation: url, source_type,
    confidence, scope. Set on the document when it says (rules, research);
    otherwise from its kind and source line."""
    if d.get("source_type"):
        return {k: d.get(k) or "" for k in ("url", "source_type", "confidence", "scope", "last_verified")}
    kind, src, label = d.get("kind") or "", d.get("source") or "", d.get("label") or ""
    if kind in ("spell", "zone", "talent", "dungeon", "raid", "rule"):
        build = (re.search(r"tables ([\d.]+)", src) or [None, ""])[1]
        return {"url": f"https://wago.tools/db2?build={build}" if build else "https://wago.tools/db2",
                "source_type": "Forever client tables (DB2, wago.tools)", "confidence": "high", "scope": "forever",
                "last_verified": ""}
    if kind.startswith("polestar") or kind in ("quest", "npc", "item"):
        m = re.search(r"\(([0-9a-f]{7,40})\)[^,]*, GPL-3.0, ([^ ,]+)", src)
        url = POLESTAR_URL.format(commit=m.group(1), path=m.group(2)) if m else "https://github.com/fitzforge/polestar"
        classic = "Classic" in src or "Classic" in label
        return {"url": url, "source_type": "Polestar data (forever-db, guides, model)" if kind in (
            "quest", "npc", "item") or kind.startswith("polestar") else "Polestar data",
                "confidence": "low" if classic else "medium", "scope": "classic_fallback" if classic else "forever",
                "last_verified": ""}
    if kind == "note":
        return {"url": "", "source_type": "note written by an LLM from the sources it names (no URL)",
                "confidence": "low", "scope": "classic_fallback" if "Classic" in label else "forever",
                "last_verified": ""}
    return {"url": "", "source_type": "none", "confidence": "", "scope": "", "last_verified": ""}


_RULES: dict = {}
_SHARED_LOCK = threading.Lock()
# Its own: build() runs under _SHARED_LOCK and its research rows' dungeon subjects read a static rule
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
    # nine-character build (#474).
    # Its corroboration likewise, once per name; the dated periods are
    # evaluated on every ask (the day moves, the server keeps running).
    lanes = _RULES.setdefault("lanes", {})
    if name not in lanes:
        allow = _allow()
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
        return kbfacts.resolve([whole, *others], _allow())
    return kbfacts.in_force(whole)


_SHARED: dict = {}


def reset_shared() -> None:
    """The KB changed (wowstats.kb.api's write side, or another file in use): every cache built from it goes."""
    with _SHARED_LOCK:
        _SHARED.clear()
    with _STATIC_LOCK:
        _RULES.pop("rules", None)
        _RULES.pop("lanes", None)
    with _ALLOW_LOCK:
        _RULES.pop("allow", None)
    from wowstats import kbcache  # noqa: PLC0415

    kbcache.clear()


def game_cache(env: dict | None = None) -> Path | None:
    """Where GameTables keeps Forever's client tables; None when they are
    off. Wago's tables, like the item and talent catalogs: WOW_ITEMS=off (the
    compose kit's small preset) means no download from there at all."""
    env = os.environ if env is None else env
    off = ("off", "0", "false", "no")
    if (env.get("KB_GAME_TABLES", "on").strip().lower() in off
            or env.get("WOW_ITEMS", "on").strip().lower() in off):
        return None
    return Path(env.get("MODEL3D_CACHE_DIR") or Path(tempfile.gettempdir()) / "wow-stats-model3d") / GAME_FILE


def shared(env: dict | None = None) -> KB:
    """One KB per process, rebuilt once a day at most: the MCP tools, the
    planner and the MCP tools read this one; the nightly analysis builds its own."""
    with _SHARED_LOCK:
        k = _SHARED.get("kb")
        # Built while the game tables were still on their way (upstream.fetch_later): again once they are in.
        # Once: a cache file the build can't read would otherwise rebuild it at every call.
        game = game_cache(env)
        late = (k is not None and k.meta.get("game_build") is None and not _SHARED.get("late")
                and game is not None and game.is_file())
        if k is None or late or time.time() - _SHARED.get("at", 0) > DAY:
            k = build(env)
            _SHARED.update(kb=k, at=time.time(), late=late)
        if k.meta.get("game_build") is None:
            upstream.note_table(game)  # an answer read without the game tables: again once they are in
        return k


def build(env: dict | None = None, game: GameTables | None = None) -> KB:
    env = dict(os.environ if env is None else env)
    from wowstats import forever

    docs, meta = packaged()
    forever.game_lookups(docs, meta)
    rules, bad = load_rules(rules_paths())
    research, refused = research_records()
    meta["rules"], meta["rules_refused"] = rules, bad + refused
    meta["research"] = research_summary()
    meta["groups"] = research_groups()
    docs = with_craft_docs(docs) + notes() + rule_docs_of(rules, _allow()) + research_docs() + research
    if game is None:
        from wowstats.upstream import PRODUCT, WAGO_URL, allow

        cache = Path(env.get("MODEL3D_CACHE_DIR") or Path(tempfile.gettempdir()) / "wow-stats-model3d")
        try:
            cache.mkdir(parents=True, exist_ok=True)
        except OSError:
            cache = None
        game = GameTables(allow(env.get("MODEL3D_WAGO_URL", WAGO_URL)), env.get("MODEL3D_PRODUCT", PRODUCT), cache,
                          on=game_cache(env) is not None)
    gdocs, build_id = game.docs()
    meta["game_build"] = build_id
    levels = zone_levels(docs)
    gdocs = [{**d, "body": d["body"] + levels[d["id"][5:]]} if d.get("kind") == "zone" and d["id"][5:] in levels
             else d for d in gdocs]
    index = KB(docs + gdocs, meta)
    # kb_search's vector half: the model where KB_EMBED_MODEL_DIR has it (the image), the vectors the KB
    # rebuild stored (tools/kb/embed.py). Without either, bm25 alone.
    from . import embed

    enc = embed.encoder(env)
    if enc is not None:
        meta["embedded"] = index.attach_vectors(enc, api.vectors())
    return index
