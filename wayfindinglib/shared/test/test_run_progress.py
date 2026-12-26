"""Tests for what is noted of a night that runs."""

from wayfindinglib.shared.run_progress import RunProgress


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
