"""One addon list everywhere (owner, 2026-11-20): /help/, /start (the live
page draws account.addons(), the printable one from the same list), the
docs and the installers' preflight show exactly steps.json's addons, each
with what it unlocks and its one step, and an addon dropped from the list
(sam-dumont/wow-mcp#121) shows nowhere a player reads."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from wow_forever_coach import account
from wow_forever_coach.mcp import helppage

ROOT = Path(__file__).resolve().parent.parent
REMOVED = ("CharacterExport", "Narcissus", "SimBench")
# Still read when a player has them, never suggested (owner, 2026-11-29):
# other sources cover what they give (on one real archive Questie's list
# stayed at 183 ids, the exporter equalled ForeverDB's build wherever
# comparable, Altoholic's worn items and bags equalled Syndicator's).
NOT_SUGGESTED = ("Questie", "WoWSims Exporter", "Syndicator")
_N = "|".join(re.escape(n) for n in NOT_SUGGESTED)
ASKS = re.compile(rf"\b(add|install|get|tick|turn|enable)\s+(?:it\s+)?(?:the\s+)?({_N})|with ({_N}) (on|enabled)"
                  rf"|({_N}) shows (it|them) right away", re.I)
# What a player reads: the pages, the help, the player docs. contract.md
# and the changelog keep the history on purpose (old events' fields).
USER_FACING = ["README.md", "docs/install.md", "docs/faq.md", "docs/reference/addons.md",
               "docs/videos/steps.json", "docs/explanation/*.md", "docs/players/*.md", "docs/ai/*.md",
               "web/*.js", "web/*.html", "site/pages/*.md"]


def names() -> list[str]:
    return [a["name"] for a in account.steps()["addons"]]


def test_every_addon_has_what_it_unlocks_and_one_step():
    for a in account.steps()["addons"]:
        assert a["what"] and a.get("step") and a.get("then"), a["id"]
        assert "install" not in a["then"].lower(), a["id"]  # what's left once it's installed
        assert a["url"] and a["url"].startswith("https://"), a["id"]


@pytest.mark.parametrize("where", ["help", "start-print", "start-live", "docs-addons", "docs-faq", "shipper"])
def test_the_same_addons_everywhere(where):
    from shipper import wow_stats as shipper

    text = {
        "help": lambda: helppage.render("https://wow.example/mcp", here=True),
        "start-print": lambda: account.start_page(printable=True).decode(),
        "start-live": lambda: " ".join(f"{a['name']} {a['what']} {a.get('step')}" for a in account.addons()),
        "docs-addons": lambda: (ROOT / "docs/reference/addons.md").read_text(encoding="utf-8"),
        "docs-faq": lambda: re.search(r"<!-- generated:addon-list -->(.*?)<!-- /generated:addon-list -->",
                                      (ROOT / "docs/faq.md").read_text(encoding="utf-8"), re.S).group(1),
        "shipper": lambda: " ".join(a["name"] for a in shipper.ADDONS),
    }[where]()
    for n in names():
        assert n in text, (where, n)
    for n in REMOVED:
        assert n not in text, (where, n)
    if where in ("help", "start-print", "docs-addons", "docs-faq"):  # each says its one step
        for a in account.steps()["addons"]:
            plain = re.sub(r"</?code>|`", "", text)
            assert a["step"] in plain or (a["required"] and where == "help"), (where, a["id"])


def test_no_dropped_addon_where_players_read():
    hits = []
    for pat in USER_FACING:
        for p in ROOT.glob(pat):
            t = p.read_text(encoding="utf-8")
            hits += [f"{p.relative_to(ROOT)}: {n}" for n in REMOVED if n.lower() in t.lower()]
    assert not hits


def test_no_line_asks_for_an_addon_no_longer_suggested():
    """Questie, WoWSims Exporter and Syndicator: in no list, no fix line, no page or
    doc telling a player to add them; the readers stay."""
    from shipper import wow_stats as shipper
    from wow_forever_coach import missing

    assert not set(NOT_SUGGESTED) & set(names())
    assert not set(NOT_SUGGESTED) & {a["name"] for a in shipper.ADDONS}
    for k in missing.kinds():
        assert not {"questie", "wowsims", "syndicator"} & set(k["addons"]), k["id"]
    hits = []
    for pat in [*USER_FACING, "wow_forever_coach/*.py", "wow_forever_coach/*/*.py", "wow_forever_coach/analysis/semantic.yaml",
                "docs/reference/*.md", "shipper/wow_stats.py"]:
        for p in ROOT.glob(pat):
            for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if ASKS.search(ln):
                    hits.append(f"{p.relative_to(ROOT)}:{i}: {ln.strip()[:120]}")
    assert not hits, "\n".join(hits)
