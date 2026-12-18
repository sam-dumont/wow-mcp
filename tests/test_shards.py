"""CI's pytest parts (tests/conftest.py --shard K/N): whole files, split by
their measured time so no part runs much longer than the others (sam-dumont/wow-mcp#235: the
hash of the path gave one part 17 minutes and another 5)."""

from __future__ import annotations

import json

from tests import conftest


def test_the_parts_are_balanced_by_measured_time(tmp_path, monkeypatch):
    table = tmp_path / "shard_times.json"
    table.write_text(json.dumps({"tests/a.py": 700, "tests/b.py": 300, "tests/c.py": 300, "tests/d.py": 100}))
    monkeypatch.setattr(conftest, "SHARD_TIMES", table)
    part = conftest._shards({"tests/a.py", "tests/b.py", "tests/c.py", "tests/d.py"}, 2)
    assert part == {"tests/a.py": 1, "tests/b.py": 2, "tests/c.py": 2, "tests/d.py": 2}


def test_a_new_file_weighs_the_median_and_browser_files_split_apart(tmp_path, monkeypatch):
    table = tmp_path / "shard_times.json"
    table.write_text(json.dumps({"tests/a.py": 10, "tests/b.py": 10, "tests/c.py": 1}))
    monkeypatch.setattr(conftest, "SHARD_TIMES", table)
    part = conftest._shards({"tests/a.py", "tests/b.py", "tests/new.py", "tests/x_browser.py",
                             "tests/y_browser.py"}, 2)
    assert part["tests/new.py"] != part["tests/a.py"] or part["tests/new.py"] != part["tests/b.py"]
    assert {part["tests/x_browser.py"], part["tests/y_browser.py"]} == {1, 2}


def test_a_new_browser_file_weighs_the_browser_files_median(tmp_path, monkeypatch):
    """The fast files' median (a few seconds) made every browser file weigh
    the same, so the browser split went by count (sam-dumont/wow-mcp#703)."""
    table = tmp_path / "shard_times.json"
    table.write_text(json.dumps({"tests/a.py": 1, "tests/b.py": 1, "tests/c.py": 1, "tests/d.py": 1,
                                 "tests/x_browser.py": 400, "tests/y_browser.py": 200, "tests/z_browser.py": 300}))
    monkeypatch.setattr(conftest, "SHARD_TIMES", table)
    part = conftest._shards({"tests/x_browser.py", "tests/y_browser.py", "tests/z_browser.py",
                             "tests/new_browser.py"}, 2)
    # The new file weighs 300 s: x and y 600 s, the new file and z 600 s.
    # At the whole table's median (1 s) it would join x: 401 s against 500 s.
    assert part == {"tests/x_browser.py": 1, "tests/y_browser.py": 1, "tests/z_browser.py": 2,
                    "tests/new_browser.py": 2}


def test_the_table_lists_real_files():
    """A renamed or deleted file left in the table only costs balance, but a
    table of nothing but stale names would split by the median alone."""
    names = json.loads(conftest.SHARD_TIMES.read_text())
    real = [n for n in names if (conftest.ROOT / n).exists()]
    assert len(real) >= 0.9 * len(names)


def test_a_file_run_alone_before_a_part_starts_its_load(tmp_path, monkeypatch):
    """ci.yml runs test_eval_mcp.py on one process before part 2's run: its
    wall time starts each of part 2's workers, so part 2 gets less of the
    rest."""
    table = tmp_path / "shard_times.json"
    table.write_text(json.dumps({"tests/test_eval_mcp.py": 100, "tests/a.py": 400, "tests/b.py": 400,
                                 "tests/c.py": 300, "tests/d.py": 300}))
    monkeypatch.setattr(conftest, "SHARD_TIMES", table)
    monkeypatch.setattr(conftest, "RUNNER_WORKERS", 2)
    part = conftest._shards({"tests/a.py", "tests/b.py", "tests/c.py", "tests/d.py"}, 2)
    # Two workers each: a | b (400 s) against 100 + c | 100 + d (400 s).
    assert part == {"tests/a.py": 1, "tests/b.py": 1, "tests/c.py": 2, "tests/d.py": 2}
    # Collected (a run without the --ignore), it's a file like the others.
    assert conftest._shards({"tests/test_eval_mcp.py", "tests/a.py"}, 2)["tests/test_eval_mcp.py"] == 2




def test_a_part_is_balanced_per_worker(tmp_path, monkeypatch):
    """A part runs its files on RUNNER_WORKERS workers, one file per worker
    (--dist loadfile): its wall is its slowest worker's, not its sum over
    the workers (sam-dumont/wow-mcp#929: part 4 ran 10 minutes against 6 to 8 for the others)."""
    table = tmp_path / "shard_times.json"
    table.write_text(json.dumps({"tests/a.py": 300, "tests/b.py": 400, "tests/c.py": 600,
                                 "tests/d.py": 400, "tests/e.py": 300}))
    monkeypatch.setattr(conftest, "SHARD_TIMES", table)
    monkeypatch.setattr(conftest, "RUNNER_WORKERS", 2)
    part = conftest._shards({"tests/a.py", "tests/b.py", "tests/c.py", "tests/d.py", "tests/e.py"}, 2)
    # c | a + e (600 s) against b | d (400 s). By sums, c + a (900 s) against
    # b + d + e (1,100 s): b | d + e, 700 s.
    assert part == {"tests/c.py": 1, "tests/a.py": 1, "tests/e.py": 1, "tests/b.py": 2, "tests/d.py": 2}
