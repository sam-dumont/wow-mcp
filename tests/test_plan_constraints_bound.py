"""wowstats/plan/estimate.py parse_constraints reads text a player posts
(the plan request): bounded, whitespace folded, so no input makes its
patterns backtrack for long. The bound is checked as work, not time: no
pattern ever reads more than MAX_CONSTRAINTS characters."""

from __future__ import annotations

import re

from wowstats.plan import estimate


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
