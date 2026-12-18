"""One way to write an amount of copper as text. Every answer, page fact and
analysis label goes through `price_text`; the styles below are the wordings
the pages and answers already show, kept in one place so two of them never
print one quantity two ways (review of sam-dumont/wow-mcp#467: "17g 69s" against "17g 68s").

    tag     12g 40s, 45s 21c, 7c, 0c   a price tag: copper only under a gold
    round   12g 05s, 123g, 45s         the Gold card: to the silver, to the gold
                                       from 100g; "n/a" for no figure
    exact   12g 0s 5c, 45s 21c         every coin (the MCP answers' `gold`)
    ledger  1g 05s 00c                 fixed width (the analysis state's labels)
    words   3 gold 40 silver           prose (the insight cards)

A negative amount keeps its sign in front. None stays None (round: "n/a")."""

from __future__ import annotations

from wow_forever_coach.stores import opt_num


def price_text(copper, style: str = "tag") -> str | None:
    c = opt_num(copper)
    if c is None:
        return "n/a" if style == "round" else None
    c = int(round(c)) if style == "round" else int(c)  # the Gold card rounds, the rest cut
    sign = "-" if c < 0 else ""
    g, rest = divmod(abs(c), 10000)
    s, cp = divmod(rest, 100)
    if style == "tag":
        parts = [f"{g}g" if g else "", f"{s}s" if s else "", f"{cp}c" if cp and not g else ""]
        return sign + (" ".join(p for p in parts if p) or "0c")
    if style == "round":
        if g >= 100:
            return f"{sign}{g}g"
        return f"{sign}{g}g {s:02d}s" if g else f"{sign}{s}s"
    if style == "exact":
        return f"{sign}{g}g {s}s {cp}c" if g else f"{sign}{s}s {cp}c"
    if style == "ledger":
        return f"{sign}{g}g {s:02d}s {cp:02d}c"
    if style == "words":
        parts = [f"{g} gold" if g else "", f"{s} silver" if s else "", f"{cp} copper" if cp else ""]
        return sign + (" ".join(p for p in parts if p) or "0 copper")
    raise ValueError(f"unknown money style {style!r}")
