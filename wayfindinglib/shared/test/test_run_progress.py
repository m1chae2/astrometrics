"""Tests for what is noted of a night that runs."""

import json
from pathlib import Path

import pytest

from wayfindinglib.shared.run_progress import RunProgress, measured_setup_s


def test_a_target_that_waits_is_not_timed_until_it_sets_up() -> None:
    """Waiting for dark is neither time on the target nor setup."""
    progress = RunProgress()
    progress.observe("running", "M 81", "waiting", 0.0)
    assert (progress.target_id, progress.began) == ("M 81", None)

    progress.observe("running", "M 81", "moving", 100.0)
    began = progress.began
    assert began is not None

    progress.observe("running", "M 81", "imaging", 400.0)
    progress.observe("running", "M 81", "waiting", 500.0)
    assert (progress.began, progress.taken_s) == (began, 300.0)


def test_a_paused_target_keeps_its_start_and_its_setup() -> None:
    """A pause moves only the end; out of reach, what was seen still holds."""
    progress = RunProgress()
    progress.observe("running", "M 81", "imaging", 0.0)
    began = progress.began

    progress.observe("paused", "M 81", None, 60.0)
    progress.observe("offline", None, None, 70.0)

    assert (progress.target_id, progress.began, progress.is_running) == ("M 81", began, True)
    assert progress.setup_left_s(["M 81"], 540.0, 300.0, 80.0) == [0.0]


def test_a_new_start_times_the_target_anew() -> None:
    """The time of the send before belongs to another job."""
    progress = RunProgress()
    progress.observe("running", "M 81", "imaging", 0.0)
    began = progress.began

    progress.observe("done", None, None, 60.0)
    progress.observe("running", "M 81", "moving", 120.0)

    assert progress.began > began
    assert progress.setup_left_s(["M 81", "M 81", "M 57"], 540.0, 300.0, 120.0) == [540.0, 0.0, 300.0]


def _setup(progress: RunProgress, target: str, start_s: float, taken_s: float) -> None:
    """Show one setup that reaches its first picture."""
    progress.observe("running", target, "aligning", start_s)
    progress.observe("running", target, "imaging", start_s + taken_s)


def test_a_new_start_does_not_make_a_later_setup_the_first(tmp_path: Path) -> None:
    """Also after the app is started again."""
    logs = str(tmp_path / "logs.db")
    progress = RunProgress()
    progress.keep_setup_times(logs)
    _setup(progress, "NGC 1023", 0.0, 500.0)
    progress.observe("idle", None, None, 600.0)
    again = RunProgress()
    again.keep_setup_times(logs)
    _setup(again, "M 1", 700.0, 80.0)

    stored = json.loads((tmp_path / "session_setup_times.json").read_text())
    assert (stored["first"], stored["later"]) == ([500.0], [80.0])
    assert measured_setup_s(logs, is_first=True) == pytest.approx(500.0)


def test_a_setup_broken_off_or_done_again_is_no_measurement(tmp_path: Path) -> None:
    """A pause breaks it off, and a target of tonight is set up fast."""
    progress = RunProgress()
    progress.keep_setup_times(str(tmp_path / "logs.db"))
    _setup(progress, "NGC 1023", 0.0, 500.0)
    progress.observe("running", "M 1", "aligning", 600.0)
    progress.observe("paused", "M 1", None, 610.0)
    _setup(progress, "M 1", 700.0, 31.0)
    _setup(progress, "NGC 1023", 800.0, 20.0)

    stored = json.loads((tmp_path / "session_setup_times.json").read_text())
    assert (stored["first"], stored["later"]) == ([500.0], [])
