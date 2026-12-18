"""The time on a guide step has one definition (the timeline's
step_active_s: active time while Polestar showed the step, a dungeon run
left out unless the step is the dungeon's), read by the planner, the
guide_steps tool and the page; and "steps passed over" is counted over
every jump, whatever the page lists (audit 2026-11-28, F10)."""

from __future__ import annotations

from wow_forever_coach import insights, views


def _rows(n_jumps: int) -> list[dict]:
    """A guide whose pointer jumps two steps ahead n times, each step record
    carrying the shipper's own timer (duration_s) of an hour."""
    out, step = [], 1
    for i in range(n_jumps):
        out.append({"_time": f"2026-11-20T10:{i // 60:02d}:{i % 60:02d}Z", "kind": "step", "guide": "g", "step": step,
                    "reason": "next", "duration_s": 3600})
        step += 3
    return out


def test_sanity_counts_every_jump_not_the_listed_ones():
    st = views.build_steps(_rows(40), None, {})
    assert len(st["skipped"]) == 30 and st["jumped_total"] == 39 * 2
    follow = insights.guide_following(st, None, [])
    assert follow["jumped"] == 78 and "78 passed over" in follow["claims"][0]["text"]


def test_the_page_times_a_step_by_the_layers_clock():
    st = views.build_steps(_rows(3), None, {"g#1": 120.0, "g#4": 30.0})
    secs = {a["step"]: a["secs"] for a in st["slowest"]}
    assert secs == {1: 120, 4: 30, 7: 0}  # never the shipper's duration_s (3600 each)
