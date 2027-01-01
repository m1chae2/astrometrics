"""Luminance comes before spectra: the order of the jobs.

Each test builds a small library in a temporary folder: frame records, stack
files with real FITS headers, and a job list in its own database. The
library's pipelines are stand-ins that record what ran, in order.
"""

import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from astropy.io import fits
from astropy.table import QTable

from astrometricslib import FilterType, FrameRecord, Target
from astrometricslib.exceptions import InvalidArgumentError, ProcessingError
from astrometricslib.foundation.jobs.store import JobStore
from astrometricslib.models.target import FrameCapture, Stack
from backend.services.processing import image_processing_service as service_module
from backend.services.processing.image_processing_service import ImageProcessingService
from backend.services.processing.job_service import JobService
from backend.services.processing.luminance_first import spectra_outcome

CAMERA = "ZWO ASI 533MM Pro"
MADE_AT = datetime(2026, 12, 30, 2, 0, tzinfo=UTC)


def _frame(name: str, filter_name: str, *, camera: str = CAMERA, minutes: int = -60) -> FrameRecord:
    """Make a light frame record taken `minutes` after the stacks were made.

    Returns
    -------
    frame : `FrameRecord`
        The record.
    """
    return FrameRecord(
        path=f"/lights/M 42/{name}.fits",
        capture=FrameCapture(
            filter=filter_name,
            camera=camera,
            focal_length_mm=405.0,
            started_at=MADE_AT + timedelta(minutes=minutes),
            exposure_s=30.0,
        ),
    )


def _stack(folder: Path, name: str, filter_type: FilterType, *, solved: bool = False) -> Stack:
    """Make a stack whose file is on disk, plate solved or not.

    Returns
    -------
    stack : `Stack`
        The stack, made at `MADE_AT`.
    """
    path = folder / f"{name}.fits"
    header = fits.Header()
    if solved:
        for axis, kind, value in ((1, "RA---TAN", 83.8), (2, "DEC--TAN", -5.4)):
            header[f"CTYPE{axis}"] = kind
            header[f"CRVAL{axis}"] = value
            header[f"CRPIX{axis}"] = 8.0
            header[f"CDELT{axis}"] = 0.0003
        header["PLTSOLVD"] = True
    fits.PrimaryHDU(header=header).writeto(path, overwrite=True)
    stack = Stack(filter=filter_type, stacked_image=str(path))
    stack._runs = SimpleNamespace(
        stacking=SimpleNamespace(created_at=MADE_AT), astrometry=None, photometry=None, spectroscopy=None
    )
    if solved:
        stack._detections = QTable({"star_id": ["star-1"]})
    return stack


class _Pipelines:
    """Stand-in processing pipelines that record each run in order.

    Parameters
    ----------
    folder : `pathlib.Path`
        Where the stacks are written.
    """

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.ran: list[str] = []
        self.solve_fails: set[str] = set()
        self.stack_fails: set[str] = set()
        self.hold: dict[str, threading.Event] = {}
        self.entered: dict[str, threading.Event] = {}
        self.stacking = SimpleNamespace(run=self._stack)
        self.astrometry = SimpleNamespace(run=self._solve)
        self.spectroscopy = SimpleNamespace(run=self._measure)
        self.enhancement = MagicMock()

    def _stack(self, target: Target, frames: list[FrameRecord], force: bool = False) -> Any:
        """Stack frames: one stack per kind.

        Returns
        -------
        result : `types.SimpleNamespace`
            With the new ``stack``.

        Raises
        ------
        ProcessingError
            For a kind listed in ``stack_fails``.
        """
        kind = "spectral" if frames[0].is_spectral else "luminance"
        if kind in self.entered:
            self.entered[kind].set()
        if kind in self.hold:
            assert self.hold[kind].wait(timeout=20)
        if kind in self.stack_fails:
            raise ProcessingError("no stack")
        self.ran.append(f"stack {kind}")
        filter_type = FilterType.SPEC if kind == "spectral" else FilterType.L
        stack = _stack(self.folder, kind, filter_type)
        target.stacks = [s for s in target.stacks if s.stacked_image != stack.stacked_image] + [stack]
        return SimpleNamespace(stack=stack)

    def _solve(self, stack: Stack) -> Any:
        """Plate solve a stack, unless its name is in ``solve_fails``.

        Returns
        -------
        result : `types.SimpleNamespace`
            With the ``stack``.
        """
        kind = Path(stack.stacked_image).stem
        self.ran.append(f"solve {kind}")
        if kind not in self.solve_fails:
            solved = _stack(self.folder, kind, stack.filter, solved=True)
            stack._detections = solved._detections
        return SimpleNamespace(stack=stack)

    def _measure(self, stack: Stack) -> Any:
        """Measure spectra, which needs a solved stack to read positions from.

        Returns
        -------
        result : `types.SimpleNamespace`
            As spectroscopy's ``RunResult``.
        """
        solved = any(
            fits.getheader(path).get("PLTSOLVD")
            for path in (self.folder / "luminance.fits", self.folder / "spectral.fits")
            if path.exists()
        )
        if not solved:
            return SimpleNamespace(outcome="skipped", reason="needs astrometry: no solution")
        self.ran.append("measure spectral")
        return SimpleNamespace(outcome="ran", reason="")


@pytest.fixture
def library(tmp_path: Path) -> Iterator[SimpleNamespace]:
    """Give a service over a temporary job list and stand-in pipelines.

    Yields
    ------
    library : `types.SimpleNamespace`
        ``service``, ``target``, ``pipelines``, ``jobs`` and ``folder``.
    """
    target = Target(id="M 42")
    target.frames = [
        _frame("lum_1", "Luminance"),
        _frame("lum_2", "Luminance"),
        _frame("spec_1", "Star Analyzer 200"),
        _frame("spec_2", "Star Analyzer 200"),
        _frame("other_camera", "Luminance", camera="Nikon D5300"),
    ]
    pipelines = _Pipelines(tmp_path)
    target_service = MagicMock()
    target_service.get_targets.return_value = target
    target_service.read_saved_target.return_value = target
    target_service.astrometrics.processing = pipelines
    target_service.astrometrics.equipment.query.return_value = []
    config = MagicMock()
    config.get_logs_path.return_value = tmp_path
    store = JobStore(str(tmp_path / "jobs.db"))
    service = ImageProcessingService(
        processing_api=MagicMock(),
        job_repository=store,
        target_service=target_service,
        config_service=config,
        notification_service=MagicMock(),
        job_service=JobService(store, logs_folder=tmp_path),
    )
    yield SimpleNamespace(
        service=service,
        target=target,
        pipelines=pipelines,
        jobs=store,
        folder=tmp_path,
    )
    for event in pipelines.hold.values():
        event.set()
    service._executor.shutdown(wait=True)


def _paths(library: SimpleNamespace, *names: str) -> list[str]:
    """Give the paths of the target's frames by name.

    Returns
    -------
    paths : `list` [`str`]
        One for each name.
    """
    return [f"/lights/M 42/{name}.fits" for name in names]


def _end(library: SimpleNamespace, job_id: str) -> Any:
    """Wait for a job's task to end and give its job record.

    Returns
    -------
    job : `ProcessingJob`
        The record.
    """
    library.service._jobs[job_id]["future"].result(timeout=20)
    return library.jobs.get_job(job_id)


def test_a_choice_of_both_kinds_runs_the_luminance_first(library: SimpleNamespace) -> None:
    """Two jobs: the Luminance stack, then solve, stack and measure."""
    frames = _paths(library, "spec_1", "lum_1", "spec_2", "lum_2")

    answer = library.service.stack_target("M 42", frames)
    luminance = _end(library, answer["job_id"])
    spectra = _end(library, answer["spectra_job_id"])

    assert library.pipelines.ran == [
        "stack luminance",
        "solve luminance",
        "stack spectral",
        "measure spectral",
    ]
    assert (luminance.status, spectra.status) == ("completed", "completed")
    assert spectra.message == "The spectra are stacked and measured."
    assert luminance.input_metrics == {"stack_kinds": ["imaging"], "order_note": "before the spectra"}
    assert spectra.input_metrics == {"stack_kinds": ["spectral"], "order_note": "after the Luminance stack"}
    assert luminance.log_file_path != spectra.log_file_path


def test_spectral_frames_alone_are_one_plain_stack_job(library: SimpleNamespace) -> None:
    """Choosing only spectra stacks only spectra."""
    answer = library.service.stack_target("M 42", _paths(library, "spec_1", "spec_2"))
    _end(library, answer["job_id"])

    assert "spectra_job_id" not in answer
    assert library.pipelines.ran == ["stack spectral"]


def test_both_kinds_from_two_cameras_are_refused(library: SimpleNamespace) -> None:
    """Spectra cannot take positions from another camera's Luminance."""
    frames = _paths(library, "other_camera", "spec_1")

    with pytest.raises(InvalidArgumentError, match="different cameras or optics"):
        library.service.stack_target("M 42", frames)


def test_a_luminance_that_cannot_be_solved_leaves_the_spectra_to_their_own_positions(
    library: SimpleNamespace,
) -> None:
    """The spectra are still measured, and the job says what they used."""
    library.pipelines.solve_fails = {"luminance"}

    answer = library.service.stack_target("M 42", _paths(library, "lum_1", "spec_1"))
    spectra = _end(library, answer["spectra_job_id"])

    assert library.pipelines.ran == [
        "stack luminance",
        "solve luminance",
        "stack spectral",
        "solve spectral",
        "measure spectral",
    ]
    warning = "The Luminance could not be solved. The spectra used their own star positions."
    assert spectra.status == "completed"
    assert spectra.output_metrics["user_warning"] == warning
    assert spectra.input_metrics["outcome_note"] == warning


def test_a_luminance_that_cannot_be_stacked_does_not_stop_the_spectra(library: SimpleNamespace) -> None:
    """The first job fails; the second still stacks and measures."""
    library.pipelines.stack_fails = {"luminance"}

    answer = library.service.stack_target("M 42", _paths(library, "lum_1", "spec_1"))
    assert _end(library, answer["job_id"]).status == "failed"
    spectra = _end(library, answer["spectra_job_id"])

    assert spectra.status == "completed"
    assert spectra.output_metrics["user_warning"] == (
        "The Luminance stack was not made. The spectra used their own star positions."
    )


def test_cancel_of_the_first_job_cancels_the_spectra(library: SimpleNamespace) -> None:
    """No spectra are stacked after a cancelled Luminance job."""
    library.pipelines.hold["luminance"] = threading.Event()
    library.pipelines.entered["luminance"] = threading.Event()
    answer = library.service.stack_target("M 42", _paths(library, "lum_1", "spec_1"))
    assert library.pipelines.entered["luminance"].wait(timeout=20)

    service_module.abandon_stacking_job(answer["job_id"])
    library.service._job_service.update_job(answer["job_id"], status="cancelled")
    spectra = _end(library, answer["spectra_job_id"])

    assert spectra.status == "cancelled"
    assert spectra.message == "Not started: the stack it waited for was cancelled."
    assert spectra.input_metrics["outcome_note"] == spectra.message
    assert "stack spectral" not in library.pipelines.ran


def test_the_cancel_button_stops_both_jobs(library: SimpleNamespace) -> None:
    """Cancel of the target stops the running job and the waiting one."""
    library.pipelines.hold["luminance"] = threading.Event()
    library.pipelines.entered["luminance"] = threading.Event()
    answer = library.service.stack_target("M 42", _paths(library, "lum_1", "spec_1"))
    assert library.pipelines.entered["luminance"].wait(timeout=20)

    assert library.service.cancel_processing_jobs("M 42")["status"] == "cancelled"
    spectra = _end(library, answer["spectra_job_id"])
    library.pipelines.hold["luminance"].set()
    luminance = _end(library, answer["job_id"])

    assert (luminance.status, spectra.status) == ("cancelled", "cancelled")
    assert "stack spectral" not in library.pipelines.ran


def test_luminance_asked_after_the_spectra_still_ends_with_its_positions(
    library: SimpleNamespace,
) -> None:
    """Queued in the wrong order: the spectra are measured again after it."""
    library.pipelines.hold["spectral"] = threading.Event()
    library.pipelines.entered["spectral"] = threading.Event()
    first = library.service.stack_target("M 42", _paths(library, "spec_1", "spec_2"))
    assert library.pipelines.entered["spectral"].wait(timeout=20)

    second = library.service.stack_target("M 42", _paths(library, "lum_1", "lum_2"))
    assert second["status"] == "started"
    _end(library, second["job_id"])
    assert "solve luminance" not in library.pipelines.ran  # It waits for the first spectra job.
    library.pipelines.hold["spectral"].set()
    _end(library, first["job_id"])
    _end(library, second["spectra_job_id"])

    assert library.pipelines.ran == [
        "stack luminance",
        "stack spectral",
        "solve luminance",
        "stack spectral",
        "measure spectral",
    ]


def test_spectra_asked_while_the_luminance_runs_wait_for_it(library: SimpleNamespace) -> None:
    """A spectral request is queued after a running Luminance."""
    library.pipelines.hold["luminance"] = threading.Event()
    library.pipelines.entered["luminance"] = threading.Event()
    first = library.service.stack_target("M 42", _paths(library, "lum_1", "lum_2"))
    assert library.pipelines.entered["luminance"].wait(timeout=20)

    second = library.service.stack_target("M 42", _paths(library, "spec_1", "spec_2"))
    again = library.service.stack_target("M 42", _paths(library, "spec_1", "spec_2"))
    library.pipelines.hold["luminance"].set()
    _end(library, first["job_id"])
    _end(library, second["job_id"])

    assert second["status"] == "started"
    assert (again["status"], again["job_id"]) == ("already_running", second["job_id"])
    assert library.pipelines.ran == [
        "stack luminance",
        "solve luminance",
        "stack spectral",
        "measure spectral",
    ]


def test_the_same_kind_asked_twice_is_already_running(library: SimpleNamespace) -> None:
    """A second Luminance stack of a target starts no job."""
    library.pipelines.hold["luminance"] = threading.Event()
    library.pipelines.entered["luminance"] = threading.Event()
    first = library.service.stack_target("M 42", _paths(library, "lum_1"))
    assert library.pipelines.entered["luminance"].wait(timeout=20)

    again = library.service.stack_target("M 42", _paths(library, "lum_1"))

    assert (again["status"], again["job_id"]) == ("already_running", first["job_id"])


@pytest.mark.parametrize(
    ("made", "solved", "earlier", "measured", "expected"),
    [
        (True, True, False, True, None),
        (True, True, False, False, "The spectra were stacked but not measured. The job log says why."),
        (
            True,
            False,
            True,
            True,
            "The Luminance could not be solved. The spectra used the star positions of an earlier "
            "Luminance stack.",
        ),
        (
            False,
            False,
            False,
            False,
            "The Luminance stack was not made. The spectra were stacked but not measured, because there "
            "are no star positions.",
        ),
    ],
)
def test_the_words_for_how_the_spectra_were_measured(
    made: bool, solved: bool, earlier: bool, measured: bool, expected: str | None
) -> None:
    """The user hears only about positions that are not the new Luminance's."""
    assert (
        spectra_outcome(
            luminance_made=made, luminance_solved=solved, earlier_solved=earlier, measured=measured
        )
        == expected
    )
