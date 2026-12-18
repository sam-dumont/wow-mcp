"""The run's bus (wow_forever_coach.bus): what the server's processes share. A write
taken by one process gives the same generation in every other one, says
the rows it touched there too, and a wake in one wakes the builders of the
others."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time

import pytest

from wow_forever_coach import bus, eventstore, prebuilt

LOC = "sqlite:/nowhere/events"
POS = ("nibbet-gearholt", "wow-recorder", "pos")


@pytest.fixture
def run_dir(tmp_path):
    yield tmp_path / "run"
    bus.detach()


def other_process(folder, *writes) -> dict:
    """A second Python process on the same bus: it makes `writes` ((tenant,
    [char, feed, kind] or None), ...), then says what it reads."""
    code = f"""
import json, sys
from wow_forever_coach import bus, eventstore
bus.attach({str(folder)!r})
for tenant, part in json.loads(sys.argv[1]):
    eventstore.changed({LOC!r}, tenant, None if part is None else {{tuple(part)}})
print(json.dumps({{"gen0": eventstore.generation({LOC!r}, 0), "gen1": eventstore.generation({LOC!r}, 1),
                  "pos_after_1": eventstore.touched_after({LOC!r}, 0, {list(POS)!r}, 1),
                  "known_since_0": eventstore.known_since({LOC!r}, 0, 0)}}))
"""
    out = subprocess.run([sys.executable, "-c", code, json.dumps(writes)], capture_output=True, text=True,
                         check=True, timeout=120)
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_write_in_another_process_is_this_process_generation_and_rows(run_dir):
    bus.attach(run_dir)
    eventstore.changed(LOC, 0, {POS})
    assert eventstore.generation(LOC, 0) == 1
    seen = other_process(run_dir, (0, ["nibbet-gearholt", "wow-fight", ""]), (1, None))
    # The other process numbered after this one's write, and saw it.
    assert seen == {"gen0": 2, "gen1": 1, "pos_after_1": False, "known_since_0": True}
    # Here, its writes are in at the next read past eventstore.PULL_S: generation 2 touched the fights, not
    # the positions.
    time.sleep(eventstore.PULL_S)
    assert eventstore.generation(LOC, 0) == 2
    assert eventstore.generation(LOC, 1) == 1
    assert not eventstore.touched_after(LOC, 0, POS, 1)
    assert eventstore.touched_after(LOC, 0, ("nibbet-gearholt", "wow-fight"), 1)
    assert eventstore.touched_after(LOC, 0, ("*",), 1)
    assert not eventstore.known_since(LOC, 1, 0)  # tenant 1's write didn't say its rows
    eventstore.changed(LOC, 0, {POS})
    assert other_process(run_dir)["gen0"] == 3


def test_without_a_bus_the_generations_are_the_process_own(run_dir):
    bus.attach(run_dir)
    eventstore.changed(LOC, 0, {POS})
    bus.detach()
    assert eventstore.generation(LOC, 0) == 0  # started over, as at a process start
    eventstore.changed(LOC, 0, {POS})
    assert eventstore.generation(LOC, 0) == 1
    assert eventstore.touched_after(LOC, 0, POS, 0)


def test_a_wake_on_the_page_process_wakes_a_builder(run_dir):
    """forward_wakes (the page's process) and watch_wakes (a builder's) on
    two connections, as two processes have; one after the other, since both
    sides share this process' WAKE here."""
    front, builder = bus.Bus(run_dir), bus.Bus(run_dir)
    stop_out, stop_in = threading.Event(), threading.Event()
    prebuilt.WAKE.clear()
    try:
        prebuilt.forward_wakes(front, stop=stop_out)
        prebuilt.WAKE.set()  # an upload's burst ended on the page's side: consumed and passed on
        deadline = time.monotonic() + 10
        while builder.last_wake() == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert builder.last_wake() == 1
        stop_out.set()
        time.sleep(1.1)  # the forwarder's last look
        prebuilt.WAKE.clear()
        prebuilt.watch_wakes(builder, every=0.05, stop=stop_in)
        time.sleep(0.2)
        assert not prebuilt.WAKE.is_set()  # nothing new since it started
        front.wake("plan saved")
        assert prebuilt.WAKE.wait(10)
        assert builder.run_id == front.run_id != bus.Bus(run_dir.parent / "next").run_id
    finally:
        stop_out.set()
        stop_in.set()
        prebuilt.WAKE.clear()
        front.close()
        builder.close()
