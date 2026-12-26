"""Purpose: Test which setups count as measurements.

Description: The first setup of a night calibrates the guider. A setup that
was broken off, or one of a target already set up tonight, measures nothing.
"""

import json
from pathlib import Path

from backend.services.observatory import setup_clock
from backend.services.observatory.setup_clock import SetupClock


def _setup(clock: SetupClock, target: str, start_s: float, taken_s: float) -> None:
    """Show the clock one setup that reaches its first picture."""
    clock.observe(target, "aligning", start_s)
    clock.observe(target, "imaging", start_s + taken_s)


def test_a_new_start_does_not_make_a_later_setup_the_first(tmp_path: Path) -> None:
    """Also after the app is started again."""
    path = tmp_path / "session_setup_times.json"
    clock = SetupClock(path)
    _setup(clock, "NGC 1023", 0.0, 500.0)
    clock.observe(None, None, 600.0)
    _setup(SetupClock(path), "M 1", 700.0, 80.0)

    stored = json.loads(path.read_text())
    assert (stored["first"], stored["later"]) == ([500.0], [80.0])


def test_a_target_set_up_again_is_no_measurement(tmp_path: Path) -> None:
    """Broken off, or finished and begun again: neither is kept."""
    path = tmp_path / "session_setup_times.json"
    clock = SetupClock(path)
    _setup(clock, "NGC 1023", 0.0, 500.0)
    clock.observe("M 1", "aligning", 600.0)
    clock.observe(None, None, 610.0)
    _setup(clock, "M 1", 700.0, 31.0)
    _setup(clock, "NGC 1023", 800.0, 20.0)

    stored = json.loads(path.read_text())
    assert (stored["first"], stored["later"]) == ([500.0], [])


def test_a_setup_past_its_usual_time_is_still_under_way() -> None:
    """Its card stays until the first picture begins."""
    clock = SetupClock()
    clock.observe("M 1", "aligning", 0.0)

    assert clock.times_s(["M 1"], 10_000.0) == [setup_clock.OVERDUE_SETUP_S]
    clock.observe("M 1", "imaging", 10_001.0)
    assert clock.times_s(["M 1"], 10_002.0) == [0.0]
