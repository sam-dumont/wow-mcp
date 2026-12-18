"""Where an MCP call's time went (wow_forever_coach.calltrace, sam-dumont/wow-mcp#823)."""

import threading

from wow_forever_coach import calltrace


def test_a_trace_counts_waits_stages_and_hits_and_nothing_outside_one():
    lock = threading.Lock()
    calltrace.count("outside")  # no trace: nothing to record, no error
    with calltrace.tracing() as got:
        with calltrace.held(lock, "build_lock"):
            assert lock.locked()
            with calltrace.stage("build"):
                pass
        calltrace.count("hit")
        calltrace.count("hit")
    assert not lock.locked()
    assert set(got) == {"wait:build_lock", "build", "hit"}
    assert got["hit"] == [0.0, 2] and got["build"][1] == 1 and got["wait:build_lock"][1] == 1


def test_another_thread_s_wait_is_its_own_call_s():
    lock = threading.Lock()
    lock.acquire()
    with calltrace.tracing() as mine:
        def other():
            with calltrace.tracing() as theirs, calltrace.held(lock, "l"):
                pass
            assert theirs["wait:l"][1] == 1

        t = threading.Thread(target=other)
        t.start()
        lock.release()
        t.join()
    assert mine == {}
