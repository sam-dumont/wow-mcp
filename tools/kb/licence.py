"""Whether an upstream licence or notice change still lets us bundle the source
under GPL-3.0 (owner, 2026-12-11: the project is GPL-3.0).

The watch used to stop on any licence or notice line that moved beyond a
revision or a count, and every stop waited for a person: ForeverDB.net's
NOTICE.txt gained a credit for a new source (sam-dumont/wow-mcp#775), Polestar v0.4.5's data
notices gained a credit line and a names source (sam-dumont/wow-mcp#759), and both sat in
issues although nothing in them touched what we may do. Now only a change
that makes bundling the source incompatible with GPL-3.0 stops: a term that
forbids commercial use, derivatives or redistribution, makes it proprietary
or asks permission, a licence GPL-3.0 can't carry (GPL-2.0-only, SSPL, the
Business Source License, the Commons Clause, "good, not evil"), or the
licence file gone. Wording, credits, dates, builds, counts, a new
attribution line, a move between GPL-compatible licences: all land, the
new text committed, and the PR says what changed.

`blockers(old, new)` counts each incompatible term in both versions: a term
the new text holds more often than the old one blocks, quoted line by line
for the owner. A term the old text already held (a trademark notice's "all
rights reserved", the GPL's own "proprietary programs") was read when the
source was first bundled, so it doesn't block again. A whole standard
licence text that GPL-3.0 can carry (STANDARD) is that licence, not lines to
scan: the GPL's own text says "proprietary".

Stdlib only.
"""

from __future__ import annotations

import difflib
import re

# {what makes it incompatible: the words that say it}. Case-insensitive.
INCOMPATIBLE = {
    "non-commercial only": r"non[- ]?commercial|\bBY-NC\b|not for (any )?commercial|commercial (use|purposes?|"
                           r"redistribution) (is |are )?(not (permitted|allowed)|prohibited|forbidden)",
    "no derivatives": r"no[- ]?derivatives?\b|\bBY(-NC)?-ND\b|may not (be )?(modif|adapt|alter)",
    "no redistribution": r"(may|must|shall) not (be )?(re-?)?(distribut|publish|sell|sold|share|shared|convey)|"
                         r"not (to )?be (re-?)?(distributed|published|shared)|(re-?)?distribution (is |are )?"
                         r"(not (permitted|allowed)|prohibited|forbidden)|do not (re-?)?(distribut|publish|share)",
    "proprietary": r"\bproprietary\b|all rights reserved",
    "asks permission": r"without (the )?(prior |express )*(written )?(permission|consent)|"
                       r"(prior |express )+(written )?(permission|consent)|written (permission|consent)",
    "personal use only": r"personal use only|for personal(,)? non",
    "a licence GPL-3.0 can't carry": r"GPL-?2(\.0)?-only|GPL ?v?2 only|version 2 only|\bSSPL\b|server side public "
                                    r"licen|business source licen|\bBUSL\b|commons clause|elastic licen|"
                                    r"good,? not evil",
}
_RX = {k: re.compile(v, re.I) for k, v in INCOMPATIBLE.items()}
# An upstream line quoted in an issue or a PR: no markup, links or mentions.
_QUOTE = re.compile(r"[^\w .,;:'\"()/+%&=-]")
# Whole licence texts GPL-3.0 can carry, by their title near the top: {SPDX id: title}.
STANDARD = {
    "GPL-3.0": r"GNU GENERAL PUBLIC LICENSE\s+Version 3, 29 June 2007",
    "LGPL-3.0": r"GNU LESSER GENERAL PUBLIC LICENSE\s+Version 3, 29 June 2007",
    "AGPL-3.0": r"GNU AFFERO GENERAL PUBLIC LICENSE\s+Version 3, 19 November 2007",
    "Apache-2.0": r"Apache License\s+Version 2\.0, January 2004",
    "CC-BY-4.0": r"^\s*(Creative Commons )?Attribution 4\.0 International",
    "CC-BY-SA-4.0": r"^\s*(Creative Commons )?Attribution-ShareAlike 4\.0 International",
    "CC0-1.0": r"CC0 1\.0 Universal",
}


def standard(text: str) -> str | None:
    """The SPDX id of a whole standard licence text GPL-3.0 can carry, by its title in its first lines."""
    head = "\n".join(text.splitlines()[:12])
    return next((spdx for spdx, title in STANDARD.items() if re.search(title, head, re.I | re.M)), None)


def _hits(text: str) -> dict[str, list[str]]:
    if standard(text):
        return {}
    out: dict[str, list[str]] = {}
    for line in text.splitlines():
        for what, rx in _RX.items():
            out.setdefault(what, []).extend(line.strip() for _ in rx.finditer(line))
    return out


def blockers(old: str | None, new: str | None) -> list[str]:
    """Why the new version of a licence or notice file stops the bump (it makes bundling incompatible with
    GPL-3.0), each with the new lines that say it; [] when it may land. `old` None: a file the source
    didn't have; `new` None: the file is gone."""
    if new is None:
        return [] if old is None else ["the licence file is gone: nothing left to bundle the source under"]
    a, b = _hits(old or ""), _hits(new)
    out = []
    for what, lines in b.items():
        if len(lines) > len(a.get(what) or []):
            fresh = [ln for ln in dict.fromkeys(lines) if ln not in (a.get(what) or [])] or lines[:1]
            out.append(f"{what}: " + "; ".join(f'"{_QUOTE.sub("", ln)[:200]}"' for ln in fresh[:5]))
    return out


def changes(old: str | None, new: str | None, most: int = 12) -> list[str]:
    """The lines that changed, "-" removed and "+" added, for the PR."""
    a, b = (old or "").splitlines(), (new or "").splitlines()
    out = [f"{t[0]} {_QUOTE.sub('', t[1:].strip())}"[:200] for t in difflib.unified_diff(a, b, lineterm="", n=0)
           if t[:1] in "+-" and not t.startswith(("+++", "---")) and t[1:].strip()]
    return out[:most] + ([f"... {len(out) - most} more"] if len(out) > most else [])


# THIRD_PARTY.md's copy of forever-db's NOTICE.md: from the line after this one to the end of its level-two
# Markdown section. A compatible notice change rewrites the copy (tools/kb/bump.py forever-db); the land job
# checks the copy against the release's own NOTICE.md (tools/kb/apply.py), so tools/kb/allowed.py lets it move.
NOTICE_START = re.compile(r"^forever-db's `NOTICE\.md`")
NOTICE_END = re.compile(r"^#{1,2}\s")


def notice_span(third_party: str) -> tuple[int, int] | None:
    """The [start, end) line numbers of the copy's body in THIRD_PARTY.md, None when it has none."""
    lines = third_party.splitlines()
    start = next((i + 1 for i, ln in enumerate(lines) if NOTICE_START.match(ln)), None)
    if start is None:
        return None
    end = next((i for i in range(start, len(lines)) if NOTICE_END.match(lines[i])), len(lines))
    return start, end


def notice_copy(notice_md: str) -> str:
    """forever-db's NOTICE.md as THIRD_PARTY.md copies it: its title dropped, its headings one level down."""
    out = []
    for ln in notice_md.splitlines():
        if re.match(r"#\s", ln):
            continue
        out.append("#" + ln if re.match(r"#{2,}\s", ln) else ln.rstrip())
    while out and not out[0].strip():
        out.pop(0)
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out)


def with_notice(third_party: str, notice_md: str) -> str:
    """THIRD_PARTY.md with its forever-db notice copy replaced by `notice_md`'s."""
    span = notice_span(third_party)
    if span is None:
        return third_party
    lines = third_party.splitlines()
    body = ["", *notice_copy(notice_md).splitlines(), ""]
    return "\n".join(lines[:span[0]] + body + lines[span[1]:]) + ("\n" if third_party.endswith("\n") else "")


def without_notice(third_party: str) -> str:
    """THIRD_PARTY.md with its forever-db notice copy's body as one placeholder line."""
    span = notice_span(third_party)
    if span is None:
        return third_party
    lines = third_party.splitlines()
    return "\n".join(lines[:span[0]] + ["<forever-db NOTICE.md>"] + lines[span[1]:]) + (
        "\n" if third_party.endswith("\n") else "")
