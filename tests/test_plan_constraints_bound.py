"""wow_forever_coach/plan/estimate.py parse_constraints reads text a player posts
(the plan request): bounded, whitespace folded, and no pattern it runs can
backtrack for long. Checked as properties, not time: every pattern the
parser runs (read from its source, so a new one cannot be missed) is
parsed with the standard library's regex parser and refused on the two
shapes that backtrack, an unbounded repeat inside an unbounded repeat, and
two unbounded repeats in a row over overlapping characters with nothing
mandatory and disjoint from the first between them; and no pattern ever
runs on more than MAX_CONSTRAINTS characters, which bounds the linear part."""

from __future__ import annotations

import ast
import inspect
import itertools
import re
from re import _constants as C
from re import _parser

import pytest

from wow_forever_coach.plan import estimate

CHARS = frozenset(chr(i) for i in range(256))  # the characters the sets are compared over
REPEATS = (C.MAX_REPEAT, C.MIN_REPEAT, C.POSSESSIVE_REPEAT)
CATEGORIES = {C.CATEGORY_DIGIT: r"\d", C.CATEGORY_NOT_DIGIT: r"\D", C.CATEGORY_SPACE: r"\s",
              C.CATEGORY_NOT_SPACE: r"\S", C.CATEGORY_WORD: r"\w", C.CATEGORY_NOT_WORD: r"\W"}


def unbounded(op, av) -> bool:
    return op in REPEATS and av[1] == C.MAXREPEAT


def chars(seq) -> frozenset:
    """Every character a parsed (sub)pattern can consume."""
    out: set = set()
    for op, av in seq:
        if op == C.LITERAL:
            out.add(chr(av))
        elif op == C.NOT_LITERAL:
            out |= CHARS - {chr(av)}
        elif op == C.IN:
            got = set()
            for o, a in av:
                if o == C.LITERAL:
                    got.add(chr(a))
                elif o == C.RANGE:
                    got |= {chr(c) for c in range(a[0], a[1] + 1)}
                elif o == C.CATEGORY:
                    got |= {c for c in CHARS if re.fullmatch(CATEGORIES[a], c)}
            out |= (CHARS - got) if any(o == C.NEGATE for o, _ in av) else got
        elif op == C.SUBPATTERN:
            out |= chars(av[3])
        elif op == C.BRANCH:
            for b in av[1]:
                out |= chars(b)
        elif op in REPEATS:
            out |= chars(av[2])
        elif op != C.AT:
            out |= CHARS  # ANY, a back reference, a lookaround: taken as able to eat anything
    return frozenset(out)


def inner(op, av) -> list:
    return [av[2]] if op in REPEATS else [av[3]] if op == C.SUBPATTERN else list(av[1]) if op == C.BRANCH else []


def has_unbounded(seq) -> bool:
    return any(unbounded(op, av) or any(has_unbounded(s) for s in inner(op, av)) for op, av in seq)


def nested(seq) -> bool:
    """An unbounded repeat with an unbounded repeat anywhere inside it."""
    return any((unbounded(op, av) and has_unbounded(av[2])) or any(nested(s) for s in inner(op, av))
               for op, av in seq)


def paths(seq):
    """Every way through a parsed pattern, as tokens: ("U", chars) an unbounded
    repeat, ("1", chars) one character, ("0", chars) nothing consumed. Groups
    are spliced in; branches and bounded repeats spread into paths."""
    if not seq:
        yield []
        return
    (op, av), rest = seq[0], seq[1:]
    if unbounded(op, av):
        heads = [[("U", chars(av[2]))]]
    elif op in REPEATS:
        heads = [h for n in range(av[0], av[1] + 1) for h in paths(list(av[2]) * n)]
    elif op == C.SUBPATTERN:
        heads = list(paths(list(av[3])))
    elif op == C.BRANCH:
        heads = [h for b in av[1] for h in paths(list(b))]
    elif op == C.AT:
        heads = [[("0", frozenset())]]
    else:
        heads = [[("1", chars([(op, av)]))]]
    for head, tail in itertools.product(heads, list(paths(rest))):
        yield head + tail


def adjacent(seq) -> bool:
    """Two unbounded repeats over overlapping characters, with nothing
    mandatory and disjoint from the first between them: where one ends and
    the next starts is ambiguous, and a failed match tries every split."""
    for path in paths(list(seq)):
        for i, (kind, first) in enumerate(path):
            if kind != "U":
                continue
            for kind2, later in path[i + 1:]:
                if kind2 == "U" and first & later:
                    return True
                if kind2 == "1" and not first & later:
                    break  # a character the first repeat can't eat separates them
    return False


def backtracks(pattern: str) -> bool:
    seq = list(_parser.parse(pattern))
    return nested(seq) or adjacent(seq)


def parser_patterns() -> list[str]:
    """Every pattern parse_constraints hands to `re`, read from its source."""
    tree = ast.parse(inspect.getsource(estimate.parse_constraints))
    found = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "re"):
            arg = node.args[0]
            assert isinstance(arg, ast.Constant) and isinstance(arg.value, str), ast.unparse(node)
            found.append(arg.value)
    return found


def test_no_pattern_the_parser_runs_can_backtrack():
    found = parser_patterns()
    assert len(found) >= 7, found
    assert [p for p in found if backtracks(p)] == []


@pytest.mark.parametrize("pattern", [
    r"\d+\d+\d+x",  # cubic: 3.85 s on 200,000 digits (review of sam-dumont/wow-mcp#477)
    r"(\d+)+x$",    # exponential: a repeat of a repeat (review of sam-dumont/wow-mcp#477)
    r"\s+ ?\s+",    # an optional character between does not separate them
    r"(?:a|\d)+\d+",
])
def test_the_check_refuses_patterns_that_backtrack(pattern):
    assert backtracks(pattern)


@pytest.mark.parametrize("pattern", [
    r"(\d+(?:[.,]\d+)?) ?(h|hours?)\b",  # the [.,] is mandatory and the digits can't eat it
    r"\b(level|push)\s+(?:up\s+)?(?:my\s+)?(tailoring|mining)\b",
    r"\d+ \d+",
])
def test_the_check_accepts_patterns_that_do_not(pattern):
    assert not backtracks(pattern)


class Reads:
    """estimate's `re`, noting the longest text a pattern was run on."""

    def __init__(self):
        self.longest = 0

    def __getattr__(self, name):
        fn = getattr(re, name)

        def run(pattern, *args, **kw):
            text = args[-1] if name == "sub" else args[0]
            self.longest = max(self.longest, len(text))
            return fn(pattern, *args, **kw)
        return run


def test_a_pathological_request_reads_a_bounded_text(monkeypatch):
    reads = Reads()
    monkeypatch.setattr(estimate, "re", reads)
    for text in (" " * 200_000 + "x", "only" + " " * 200_000 + "2", "1" * 200_000 + " h", "for 2" + "\t" * 100_000):
        out = estimate.parse_constraints(text)
        assert len(out["text"]) <= estimate.MAX_CONSTRAINTS
    assert 0 < reads.longest <= estimate.MAX_CONSTRAINTS


def test_the_usual_requests_still_parse():
    assert estimate.parse_constraints("only  2h, no dungeons")["hours"] == 2
    assert estimate.parse_constraints("about 90 minutes")["hours"] == 1.5
    out = estimate.parse_constraints("I want to level   tailoring with friends")
    assert out["profession"] == "Tailoring" and out["group"] is True
    assert estimate.parse_constraints("no professions")["no_professions"] is True


@pytest.mark.parametrize("text, per_day, ranged", [
    ("6-7 h/day", (6, 7), True), ("6 hours a day", (6,), False), ("2h per day", (2,), False),
    ("5 to 6 hrs each night", (5, 6), True), ("90 min daily", (1.5,), False),
])
def test_hours_a_day_are_not_one_session(text, per_day, ranged):
    out = estimate.parse_constraints(text)
    assert out["hours_per_day"] == min(per_day) and "hours" not in out and "not_understood" not in out
    assert ("low end" in out.get("hours_per_day_rule", "")) is ranged


def test_a_horizon_in_words():
    assert estimate.parse_constraints("the next 5 days")["days"] == 5
    assert estimate.parse_constraints("2 weeks")["days"] == 14
    out = estimate.parse_constraints("only 2h tonight, 6 hours a day until 2026-12-20")
    assert out["hours"] == 2 and out["hours_per_day"] == 6 and out["until"] == "2026-12-20"
