"""Purpose: Tests for the status line that follows Siril's work.

Description: A fake Siril output stream and a fake clock check that
`SirilProgressReporter` names the group, attempt, step and percent, that it
writes at most once a second, and that a new step is shown at once. A last
test checks that the stage tracker keeps its "Stage N of M" prefix.
"""

import logging

import pytest

from astrometricslib._internal.drivers.siril.core.progress import (
    SirilProgressReporter,
    active_progress_reporter,
    observe_siril_command,
    observe_siril_line,
)
from astrometricslib.foundation.work_progress import WorkLabel, work_label


class FakeClock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        """Start at time zero."""
        self.now = 0.0

    def __call__(self) -> float:
        """Give the current fake time.

        Returns
        -------
        now : `float`
            Seconds.
        """
        return self.now


def make_reporter(attempt: str | None = "relaxed") -> tuple[SirilProgressReporter, list, FakeClock]:
    """Build a reporter whose reports are collected in a list.

    Returns
    -------
    reporter : `SirilProgressReporter`
        The reporter.
    reports : `list`
        Receives ``(fraction, detail)`` for each report.
    clock : `FakeClock`
        The reporter's clock.
    """
    reports: list = []
    clock = FakeClock()
    reporter = SirilProgressReporter(
        "Vega",
        attempt=attempt,
        clock=clock,
        report=lambda fraction, detail: reports.append((fraction, detail)),
    )
    return reporter, reports, clock


def test_phrase_names_group_attempt_step_and_percent() -> None:
    """The phrase has the group, attempt, step and percent."""
    reporter, reports, clock = make_reporter()
    with work_label(WorkLabel("Stacking exposure group 3 of 9 (0.05 s)", start=0.2, span=0.1)):
        reporter.observe_command("register pp_light -transf=shift")
        clock.now += 2.0
        reporter.observe_line("progress: Registering, 45.20%\n")
    detail = reports[-1][1]
    assert detail == "Stacking exposure group 3 of 9 (0.05 s, relaxed retry): registering · 45%"
    assert 0.2 < reports[-1][0] < 0.3


def test_unlabelled_run_uses_the_run_name() -> None:
    """With no group label, the target name stands in."""
    reporter, reports, _ = make_reporter(attempt=None)
    reporter.observe_command("stack r_pp_light rej 3 3")
    assert reports[-1][1] == "Stacking Vega: stacking"


def test_reports_are_throttled_to_one_a_second() -> None:
    """Percent lines inside one second are not shown; one after it is."""
    reporter, reports, clock = make_reporter()
    reporter.observe_command("register x")
    for percent in (1, 2, 3, 4):
        clock.now += 0.2
        reporter.observe_line(f"progress: {percent}%")
    assert len(reports) == 1
    clock.now += 1.0
    reporter.observe_line("progress: 9%")
    assert len(reports) == 2
    assert reports[-1][1].endswith("registering · 9%")


def test_a_new_step_is_shown_inside_the_interval() -> None:
    """A step change is never held back by the throttle."""
    reporter, reports, _ = make_reporter()
    reporter.observe_command("calibrate x")
    reporter.observe_command("register x")
    assert [detail.rsplit(": ", 1)[1] for _, detail in reports] == ["calibrating", "registering"]


def test_each_report_writes_one_log_line(caplog: pytest.LogCaptureFixture) -> None:
    """The log gets the same phrase as the job, so the log tail moves too."""
    reporter, _, _ = make_reporter()
    with caplog.at_level(logging.INFO):
        reporter.observe_command("convert light")
    assert "Stacking Vega (relaxed retry): calibrating" in caplog.text


def test_session_hooks_feed_the_active_reporter_only() -> None:
    """The hooks do nothing without a run and feed the active one."""
    observe_siril_command("register x")
    observe_siril_line("progress: 50%")
    reporter, reports, _ = make_reporter()
    with active_progress_reporter(reporter):
        observe_siril_command("stack x")
        observe_siril_line("progress: 50%")
    assert reports[0][1].endswith("stacking")


def test_stage_tracker_keeps_the_stage_prefix() -> None:
    """The job card still says which stage runs while Siril reports."""
    from astrometricslib.foundation.work_progress import report_work_progress
    from astrometricslib.pipelines.stacking.stage_progress import STACKING_STAGE, begin_stage, track_stages

    class Job:
        """A job handle that records its marks."""

        reached_terminal_status = False

        def __init__(self) -> None:
            """Start with no marks."""
            self.marks: list = []

        def mark(self, status: str, progress_current: int = 100, *, message: str | None = None) -> None:
            """Record a mark."""
            self.marks.append((status, progress_current, message))

    job = Job()
    with track_stages(job):  # type: ignore[arg-type]
        begin_stage(STACKING_STAGE, "stacking")
        report_work_progress(0.5, "Stacking exposure group 3 of 9: registering · 45%")
    _status, progress, message = job.marks[-1]
    assert message == "Stage 4 of 7: Stacking exposure group 3 of 9: registering · 45%"
    assert progress > 30
