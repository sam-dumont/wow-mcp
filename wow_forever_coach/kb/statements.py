"""A research lane file as the guides read it (wow_forever_coach.classguide,
wow_forever_coach.classmeta, wow_forever_coach.news, the plan's KB loot): one entry per
statement group, its text its notes and its facts' effects, its sources
theirs (statements, with_statements). Pure: it reads the lane given, so the
guides can use it without loading the rest of the KB rows (wow_forever_coach.kbrows).
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from wow_forever_coach.kb import schema as kbschema

# What a group keeps of its statement: what the guides select and show it by.
GROUP_KEYS = ("class", "spec", "aspect", "topic", "levels", "title", "doc", "slot", "enchant", "spell_id",
              "item_id", "action", "stats", "spells", "order", "expires", "dated", "single_source")


def statements(doc: dict, today: date | None = None) -> list[dict]:
    """One entry per group of a lane, in the shape the guides read (wow_forever_coach.classguide,
    wow_forever_coach.classmeta):
    the group's keys (class, spec, topic, aspect, levels, title...), `text` its notes' texts (a group with no
    note: its facts' effects; the values are in its `rows`, kb_get), `sources` its rows' URLs, `source_url`,
    `source_type`, `date`, `confidence` its first row's (the notes first), `scope`, `last_verified` the newest.
    A group none of whose rows is left is not there; one past its `expires` neither."""
    groups = doc.get("groups") if isinstance(doc.get("groups"), dict) else {}
    rows: dict[str, list[dict]] = {}
    # A note that keeps the statement's own text (`from_statement`: a list code parses, wow_forever_coach.plan.kbloot)
    # comes first, then the other notes, then the facts.
    notes = sorted((n for n in doc.get("notes") or [] if isinstance(n, dict)),
                   key=lambda n: not n.get("from_statement"))
    for r in notes + list(doc.get("facts") or []):
        if isinstance(r, dict) and r.get("statement"):
            rows.setdefault(r["statement"], []).append(r)
    day = today or datetime.now(UTC).date()
    out = []
    for sid, got in rows.items():
        g = groups.get(sid) or {}
        if kbschema.expired(g, day):
            continue
        # Its notes' text; a group with no note says its facts' effects.
        said = [r for r in got if "text" in r] or got
        texts = list(dict.fromkeys(str(r.get("text") or r.get("effect") or "").strip() for r in said))
        first = got[0]
        out.append({"id": sid, **{k: g[k] for k in GROUP_KEYS if k in g},
                    "text": " ".join(t if t.endswith((".", "!", "?")) else t + "." for t in texts if t),
                    "source_url": first.get("source_url"),
                    "sources": _sources([r["source_url"] for r in got if r.get("source_url")],
                                        g.get("sources") or []),
                    **{k: first.get(k) for k in ("source_type", "date", "confidence", "scope")},
                    "last_verified": max(str(r.get("last_verified") or "") for r in got),
                    "rows": [r.get("id") for r in got]})
    return out


def _sources(urls: list[str], kept: list) -> list:
    """The rows' URLs, then the statement's other sources (a URL, or {url, quote...} with the page's words);
    a URL once, as its fullest form."""
    objs = {x["url"]: x for x in kept if isinstance(x, dict) and isinstance(x.get("url"), str)}
    order = list(dict.fromkeys(urls + [x if isinstance(x, str) else x.get("url") for x in kept]))
    return [objs.get(u, u) for u in order if u]


def with_statements(doc: dict, today: date | None = None) -> dict:
    """A lane file as the guides read it: its `statements` the groups' view (statements()) when it holds rows."""
    if not isinstance(doc, dict) or "groups" not in doc:
        return doc
    return {**doc, "statements": statements(doc, today)}
