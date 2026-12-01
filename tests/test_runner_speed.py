"""The page budget's limits follow the runner's measured speed
(tests/runner_speed.py): today's limits on a normal runner, scaled on a slow
one, capped so a broken one fails."""

import pytest

from tests import runner_speed as R


@pytest.fixture
def speed(monkeypatch):
    def at(seconds):
        monkeypatch.setattr(R, "measured", lambda: seconds)

    return at


def test_a_normal_or_faster_machine_keeps_todays_limits(speed):
    for s in (0.05, R.REFERENCE_S):
        speed(s)
        assert R.factor() == 1.0 and R.limit(250.0) == 250.0


def test_a_slow_runner_scales_and_a_broken_one_is_capped(speed):
    speed(R.REFERENCE_S * 1.4)  # 1 Dec 2026: parts at 671 to 725 s against their usual ~480
    assert R.factor() == pytest.approx(1.4)
    # The day's false alarms pass at that speed...
    for took, base in ((60.6, 60), (64.6, 60), (65.1, 60), (67.8, 60), (68.2, 60), (69.7, 60), (69.8, 60), (76.8, 60),
                       (8.66, 8), (9.43, 8)):
        assert took < R.limit(base)
    # ... and #466's regression (Fights' talent history worked out per request) still fails.
    for ms in (788, 817, 877, 901, 904, 937):
        assert ms > R.limit(250.0)
    speed(R.REFERENCE_S * 10)
    assert R.factor() == R.MAX_FACTOR
    assert "x 3.00" in R.said("the walk", 200.0, 60.0)


def test_the_workload_is_the_same_work_each_time():
    R.workload()  # its own assertion: 7 characters x 53 zones grouped
