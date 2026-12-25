"""Purpose: Test that the cards and the scheduler place runs alike.

Description: The backend works out the times on its cards and the library's
scheduler orders the night. Both must give the same times for the same list.
"""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta

import pytest

from backend.services.observatory import run_times as cards
from backend.services.observatory import setup_clock
from wayfindinglib.analytics import run_times as library
from wayfindinglib.analytics import start_time

NOW = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
"""The present moment of the tests."""


def _job(module: object, key: str, minutes: float, rate: float, **values: object) -> object:
    """Make one job of a module.

    Returns
    -------
    job : `object`
        Its target rises or sets at `rate` degrees every 10 minutes.
    """
    sky = [
        module.SkySample(NOW + timedelta(minutes=10 * step), -30.0 if step > 6 else -5.0, 35.0 + rate * step)
        for step in range(60)
    ]
    return module.Job(key, exposures_s=minutes * 60.0, floor_deg=20.0, sky=sky, target_id=key, **values)


@pytest.mark.parametrize("is_running", [False, True])
def test_both_give_the_same_times(is_running: bool) -> None:
    """Fixed times, waits and problems included."""
    dark = {"dark_starts": NOW + timedelta(minutes=70), "dark_ends": NOW + timedelta(hours=7)}
    found = []
    for module in (cards, library):
        jobs = [
            _job(module, "a", 60, 1.0, setup_s=300.0),
            _job(module, "b", 30, -0.5, timing="START_AT", timing_at=NOW + timedelta(hours=3)),
            _job(module, "c", 50, 0.0, timing="FINISH_BY", timing_at=NOW + timedelta(hours=5)),
            _job(module, "d", 200, -1.0),
        ]
        times = module.run_times(jobs, NOW, is_running=is_running, **dark)
        found.append({key: asdict(value) for key, value in times.items()})

    assert found[0] == found[1]


def test_both_expect_the_same_setup_before_one_was_measured() -> None:
    """The cards and the telescope's start agree on the first night too."""
    assert start_time.FIRST_SETUP_S.default == pytest.approx(setup_clock.FIRST_SETUP_S)
    assert start_time.LATER_SETUP_S.default == pytest.approx(setup_clock.LATER_SETUP_S)
