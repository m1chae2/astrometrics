"""Tests that the astrometry run names a stack's stars as a guarded last step.

The step reuses the run's own plate solution, is skipped (with a reason, not an
error) for a single frame and for a pointing read from the header, and turns a
naming failure into a note so the run's own result stands. A run on a stack
other than the target's main stack keeps the target's astrometry summary.
"""

import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord
from astropy.table import QTable
from astroquery.exceptions import RemoteServiceError

from astrometricslib._internal.drivers import fits_access
from astrometricslib._internal.drivers.library_tables import StackReference
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.run_abandonment import RunAbandonedError
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.quality.quality_summary import (
    AstrometryPipelineQualityMetrics,
    AstrometryQualitySummary,
)
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.pipelines import tasks
from astrometricslib.pipelines.astrometry import pipeline as astrometry_pipeline
from astrometricslib.pipelines.astrometry import runner
from astrometricslib.pipelines.astrometry.processing import gaia_tile_queries, stack_identification
from astrometricslib.pipelines.pipeline_base import PipelineRequest, Result, run_pipeline
from astrometricslib.pipelines.shared import stored_variability

SOLVED_MAP = object()


def _context(*, wcs: object = SOLVED_MAP, fallback: bool = False) -> SimpleNamespace:
    """Build the little of a pipeline context the naming step reads.

    Parameters
    ----------
    wcs : `object`, optional
        The context's sky map.
    fallback : `bool`, optional
        The context's `wcs_is_header_fallback`.

    Returns
    -------
    context : `SimpleNamespace`
        The context.
    """
    return SimpleNamespace(stellar_objects=[], sources_detected=0, wcs=wcs, wcs_is_header_fallback=fallback)


def _request(**options: Any) -> PipelineRequest:
    """Build a run request for a target with no stack.

    Parameters
    ----------
    **options
        The run's options.

    Returns
    -------
    request : `PipelineRequest`
        The request.
    """
    return PipelineRequest(
        target=Target(id="Test Target"), catalog_access=None, path="stack.fits", options=options
    )


@pytest.fixture
def stack_header(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Make every header read give a stack of five frames.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces `fits_access.read_header`.

    Returns
    -------
    header : `dict`
        The header the tests may change (for example ``STACKCNT``).
    """
    header: dict[str, Any] = {"STACKCNT": 5}
    monkeypatch.setattr(fits_access, "read_header", lambda *_args, **_keywords: header)
    return header


def test_the_run_names_the_stack_with_its_own_solution(
    monkeypatch: pytest.MonkeyPatch, stack_header: dict[str, Any]
) -> None:
    """The names are made from the run's sky map, the job id and the time."""
    taken: dict[str, Any] = {}

    def fake_identify(path: str, **keywords: Any) -> SimpleNamespace:
        """Record the call and give a finished result.

        Returns
        -------
        identification : `SimpleNamespace`
            A result with the fields the step reads.
        """
        taken.update(keywords, path=path)
        return SimpleNamespace(matched_count=7, simbad_used=True, gaia_tiles_missing=0, notes=["a note"])

    monkeypatch.setattr(stack_identification, "identify_stack_stars", fake_identify)
    measured_at = datetime(2026, 12, 4, tzinfo=UTC)

    outcome = runner._name_stack_stars(
        "stack.fits", _context(), _request(job_id="job-1", measured_at=measured_at)
    )

    assert outcome == {"status": "named", "matched_count": 7, "complete": True, "notes": ["a note"]}
    assert taken["wcs"] is SOLVED_MAP
    assert taken["wcs_solved_this_run"] is True
    assert taken["job_id"] == "job-1"
    assert taken["queried_at"] == measured_at


def test_a_step_moves_the_running_jobs_bar(monkeypatch: pytest.MonkeyPatch) -> None:
    """A step becomes the job's stage as a percent; outside a job, nothing."""
    from astrometricslib.foundation.jobs import runner as job_runner

    staged: list[tuple[int, str]] = []
    job = SimpleNamespace(stage=lambda percent, message: staged.append((percent, message)))
    monkeypatch.setattr(job_runner, "get_current_job", lambda: job)
    runner._report_step(0.355, "Solving the field")
    assert staged == [(36, "Solving the field")]

    monkeypatch.setattr(job_runner, "get_current_job", lambda: None)
    runner._report_step(0.5, "Not seen")
    assert staged == [(36, "Solving the field")]


def test_the_naming_steps_fill_the_end_of_the_bar(
    monkeypatch: pytest.MonkeyPatch, stack_header: dict[str, Any]
) -> None:
    """The naming step's own shares land between 80% and 98% of the run."""
    from astrometricslib.foundation.jobs import runner as job_runner

    staged: list[int] = []
    job = SimpleNamespace(stage=lambda percent, _message: staged.append(percent))
    monkeypatch.setattr(job_runner, "get_current_job", lambda: job)

    def fake_identify(_path: str, **keywords: Any) -> SimpleNamespace:
        """Report the start and the end of the naming, then finish.

        Returns
        -------
        identification : `SimpleNamespace`
            A result with the fields the step reads.
        """
        keywords["progress"](0.0, "Checking the stack's plate solution")
        keywords["progress"](1.0, "Done")
        return SimpleNamespace(matched_count=1, simbad_used=True, gaia_tiles_missing=0, notes=[])

    monkeypatch.setattr(stack_identification, "identify_stack_stars", fake_identify)

    runner._name_stack_stars("stack.fits", _context(), _request())

    assert staged == [80, 98]


def test_a_run_without_missing_pieces_is_not_complete(
    monkeypatch: pytest.MonkeyPatch, stack_header: dict[str, Any]
) -> None:
    """An offline SIMBAD makes the outcome incomplete."""
    monkeypatch.setattr(
        stack_identification,
        "identify_stack_stars",
        lambda *_args, **_keywords: SimpleNamespace(
            matched_count=1, simbad_used=False, gaia_tiles_missing=0, notes=[]
        ),
    )

    assert runner._name_stack_stars("stack.fits", _context(), _request())["complete"] is False


@pytest.mark.parametrize(
    ("context", "reason"),
    [
        (_context(wcs=None), "no plate solution"),
        (_context(fallback=True), "no plate solution"),
    ],
)
def test_no_plate_solution_skips_the_step_with_a_reason(
    monkeypatch: pytest.MonkeyPatch, stack_header: dict[str, Any], context: SimpleNamespace, reason: str
) -> None:
    """An unsolved image and a header pointing are never named."""
    monkeypatch.setattr(stack_identification, "identify_stack_stars", pytest.fail)

    assert runner._name_stack_stars("stack.fits", context, _request()) == {
        "status": "skipped",
        "reason": reason,
    }


def test_a_single_frame_is_skipped_not_failed(
    monkeypatch: pytest.MonkeyPatch, stack_header: dict[str, Any]
) -> None:
    """A frame with `STACKCNT` of 1 or less gets a skip entry and no error."""
    stack_header["STACKCNT"] = 1
    monkeypatch.setattr(stack_identification, "identify_stack_stars", pytest.fail)

    outcome = runner._name_stack_stars("stack.fits", _context(), _request())

    assert outcome["status"] == "skipped"


@pytest.mark.parametrize("error", [ExternalServiceError("SIMBAD is down"), OSError("disk full")])
def test_a_naming_failure_becomes_a_note(
    monkeypatch: pytest.MonkeyPatch, stack_header: dict[str, Any], error: Exception
) -> None:
    """The step never raises for a library or file error."""

    def failing(*_args: Any, **_keywords: Any) -> None:
        """Fail the way the naming can."""
        raise error

    monkeypatch.setattr(stack_identification, "identify_stack_stars", failing)

    outcome = runner._name_stack_stars("stack.fits", _context(), _request())

    assert outcome["status"] == "failed"
    assert str(error) in outcome["reason"]


def test_an_abandoned_run_is_not_turned_into_a_note(
    monkeypatch: pytest.MonkeyPatch, stack_header: dict[str, Any]
) -> None:
    """A cancelled run stops; it is not a naming failure."""

    def abandoned(*_args: Any, **_keywords: Any) -> None:
        """Stop as a cancelled run does.

        Raises
        ------
        RunAbandonedError
            Always.
        """
        raise RunAbandonedError("stopped")

    monkeypatch.setattr(stack_identification, "identify_stack_stars", abandoned)

    with pytest.raises(RunAbandonedError):
        runner._name_stack_stars("stack.fits", _context(), _request())


def test_naming_is_the_last_step_of_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """The header write, detections and star records come before naming."""
    calls: list[str] = []
    context = _context()
    context.stellar_objects = [SimpleNamespace(catalog=SimpleNamespace(spectral_type="A0V"))]

    class FakePipeline:
        """Stand-in pipeline that returns a fixed context, reading no image."""

        def __init__(self, drivers: object = None) -> None:
            """Accept the drivers the runner passes."""

        def process(self, *args: Any, **kwargs: Any) -> SimpleNamespace:
            """Return the canned context.

            Returns
            -------
            context : `SimpleNamespace`
                The pre-built context.
            """
            return context

    def recorder(name: str, value: Any = None) -> Any:
        """Make a stand-in that notes its call.

        Parameters
        ----------
        name : `str`
            What to note.
        value : `Any`, optional
            What the stand-in returns.

        Returns
        -------
        stand_in : `Callable`
            The function to patch in.
        """

        def stand_in(*_args: Any, **_keywords: Any) -> Any:
            """Note the call.

            Returns
            -------
            value : `Any`
                The value given to `recorder`.
            """
            calls.append(name)
            return value

        return stand_in

    monkeypatch.setattr(astrometry_pipeline, "AstrometryPipeline", FakePipeline)
    monkeypatch.setattr(runner, "drop_unresolved_stars", lambda stars, **_: (stars, None))
    monkeypatch.setattr(runner, "_fill_target_position", recorder("position"))
    monkeypatch.setattr(runner, "_write_solved_wcs_to_fits_header", recorder("header"))
    monkeypatch.setattr(runner, "_save_stack_detections", recorder("detections"))
    monkeypatch.setattr(runner, "fill_known_variability", recorder("variability"))
    monkeypatch.setattr(runner, "_stamp_job_id", recorder("stamp"))
    monkeypatch.setattr(runner, "record_pipeline_stars", recorder("save", ([], None)))
    monkeypatch.setattr(runner, "_write_stack_detections", recorder("stack_detections"))
    monkeypatch.setattr(runner, "_name_stack_stars", recorder("naming", {"status": "named"}))
    monkeypatch.setattr(gaia_tile_queries, "get_gaia_query_statistics", lambda: {})
    monkeypatch.setattr(gaia_tile_queries, "reset_gaia_query_statistics", lambda: None)

    result = runner.AstrometryPipelineAdapter().run(_request(), None)

    assert calls[-1] == "naming"
    assert calls.index("header") < calls.index("detections")
    # A detection names a saved star, so it is written after the save.
    assert calls.index("stamp") < calls.index("save") < calls.index("stack_detections")
    # The catalog's variability answers are filled before the stars are saved.
    assert calls.index("variability") < calls.index("save")
    assert result.payload["identification"] == {"status": "named"}


def test_the_run_stamps_its_job_id_on_the_stars_before_they_are_saved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each star reaches the save already naming the job that made it.

    The star's row records the job id the star holds when it is saved, so a
    stamp placed after the save leaves the stored column empty.
    """
    star = StellarObject(
        id="Gaia DR3 11",
        name="Gaia DR3 11",
        sky=SkyCoord(10.0 * u.deg, 20.0 * u.deg),
        catalog=CatalogValues(source="SIMBAD", job_id="", sky=SkyCoord(10.0 * u.deg, 20.0 * u.deg)),
    )
    context = _context()
    context.stellar_objects = [star]
    saved_job_ids: list[tuple[str, str]] = []

    class FakePipeline:
        """Stand-in pipeline that returns a fixed context, reading no image."""

        def __init__(self, drivers: object = None) -> None:
            """Accept the drivers the runner passes."""

        def process(self, *args: Any, **kwargs: Any) -> SimpleNamespace:
            """Return the canned context.

            Returns
            -------
            context : `SimpleNamespace`
                The pre-built context.
            """
            return context

    def save(stars: list, **_keywords: Any) -> tuple[list, None]:
        """Note the job id each star holds when it is saved.

        Returns
        -------
        saved : `tuple`
            The stars and no breakdown.
        """
        saved_job_ids.extend((item.sky_job_id, item.catalog.job_id) for item in stars)
        return stars, None

    monkeypatch.setattr(astrometry_pipeline, "AstrometryPipeline", FakePipeline)
    monkeypatch.setattr(runner, "drop_unresolved_stars", lambda stars, **_: (stars, None))
    monkeypatch.setattr(runner, "_fill_target_position", lambda *_args, **_keywords: None)
    monkeypatch.setattr(runner, "_write_solved_wcs_to_fits_header", lambda *_args, **_keywords: None)
    monkeypatch.setattr(runner, "_save_stack_detections", lambda *_args, **_keywords: None)
    monkeypatch.setattr(runner, "_write_stack_detections", lambda *_args, **_keywords: None)
    filled: list[list] = []
    monkeypatch.setattr(
        runner, "fill_known_variability", lambda stars, *_args, **_keywords: filled.append(list(stars))
    )
    monkeypatch.setattr(runner, "record_pipeline_stars", save)
    monkeypatch.setattr(runner, "_name_stack_stars", lambda *_args, **_keywords: {"status": "named"})
    monkeypatch.setattr(gaia_tile_queries, "get_gaia_query_statistics", lambda: {})
    monkeypatch.setattr(gaia_tile_queries, "reset_gaia_query_statistics", lambda: None)

    runner.AstrometryPipelineAdapter().run(_request(job_id="job-9"), None)

    assert saved_job_ids == [("job-9", "job-9")]
    # Only the stars a catalog named are given to the variability fill.
    assert filled == [[star]]


def test_the_run_completes_when_the_variability_catalog_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A VizieR variability lookup that fails does not fail the run.

    The real fill runs; its VSX lookup raises astroquery's service error, and
    the stars are still saved.
    """
    star = StellarObject(
        id="Gaia DR3 11",
        name="Gaia DR3 11",
        sky=SkyCoord(10.0 * u.deg, 20.0 * u.deg),
        catalog=CatalogValues(source="SIMBAD", job_id="", sky=SkyCoord(10.0 * u.deg, 20.0 * u.deg)),
    )
    context = _context()
    context.stellar_objects = [star]
    saved_job_ids: list[tuple[str, str]] = []

    class FakePipeline:
        """Stand-in pipeline that returns a fixed context, reading no image."""

        def __init__(self, drivers: object = None) -> None:
            """Accept the drivers the runner passes."""

        def process(self, *args: Any, **kwargs: Any) -> SimpleNamespace:
            """Return the canned context.

            Returns
            -------
            context : `SimpleNamespace`
                The pre-built context.
            """
            return context

    def save(stars: list, **_keywords: Any) -> tuple[list, None]:
        """Note the job id each star holds when it is saved.

        Returns
        -------
        saved : `tuple`
            The stars and no breakdown.
        """
        saved_job_ids.extend((item.sky_job_id, item.catalog.job_id) for item in stars)
        return stars, None

    monkeypatch.setattr(astrometry_pipeline, "AstrometryPipeline", FakePipeline)
    monkeypatch.setattr(runner, "drop_unresolved_stars", lambda stars, **_: (stars, None))
    monkeypatch.setattr(runner, "_fill_target_position", lambda *_args, **_keywords: None)
    monkeypatch.setattr(runner, "_write_solved_wcs_to_fits_header", lambda *_args, **_keywords: None)
    monkeypatch.setattr(runner, "_save_stack_detections", lambda *_args, **_keywords: None)
    monkeypatch.setattr(runner, "_write_stack_detections", lambda *_args, **_keywords: None)

    def unreachable(_positions: object) -> None:
        """Fail as VizieR does when the mirror is down.

        Raises
        ------
        RemoteServiceError
            Always.
        """
        raise RemoteServiceError("The database is not currently reachable")

    monkeypatch.setattr(stored_variability, "look_up_vsx", unreachable)
    monkeypatch.setattr(stored_variability, "look_up_gaia_classes", lambda _positions: {})
    monkeypatch.setattr(runner, "record_pipeline_stars", save)
    monkeypatch.setattr(runner, "_name_stack_stars", lambda *_args, **_keywords: {"status": "named"})
    monkeypatch.setattr(gaia_tile_queries, "get_gaia_query_statistics", lambda: {})
    monkeypatch.setattr(gaia_tile_queries, "reset_gaia_query_statistics", lambda: None)

    runner.AstrometryPipelineAdapter().run(_request(job_id="job-9"), None)

    assert saved_job_ids == [("job-9", "job-9")]


def _stack_target(tmp_path: Path) -> tuple[Target, str, str]:
    """Make a target with a main stack and a second stack on disk.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The folder for the files.

    Returns
    -------
    target : `Target`
        The target, holding a current astrometry summary.
    main_stack, other_stack : `str`
        The two stack paths.
    """
    main_stack = tmp_path / "main_stacked.fits"
    other_stack = tmp_path / "other_stacked.fits"
    main_stack.write_bytes(b"main")
    other_stack.write_bytes(b"other")
    old_time = datetime(2000, 1, 1, tzinfo=UTC).timestamp()
    os.utime(main_stack, (old_time, old_time))
    target = Target(id="Test Target")
    target.stacks = [
        StackConfigurationResult(configurationKey="Main@300mm", stackedImage=str(main_stack)),
        StackConfigurationResult(configurationKey="Other@800mm", stackedImage=str(other_stack)),
    ]
    target.stacks[0].quality.astrometry = _summary()
    return target, str(main_stack), str(other_stack)


def _summary() -> AstrometryQualitySummary:
    """Build an astrometry summary for a solved image.

    Returns
    -------
    summary : `AstrometryQualitySummary`
        A summary made now.
    """
    return AstrometryQualitySummary(
        target_id="Test Target",
        astrometry_metrics=AstrometryPipelineQualityMetrics(
            sources_detected=10, solve_attempted=True, plate_solve_succeeded=True, simbad_matched_count=3
        ),
    )


class _StubAdapter(runner.AstrometryPipelineAdapter):
    """The astrometry adapter with its science work replaced."""

    def process_input(self, request: PipelineRequest) -> Result:
        """Say there is work.

        Returns
        -------
        result : `Result`
            An empty result with work to do.
        """
        return Result()

    def run(self, request: PipelineRequest, result: Result) -> Result:
        """Do no work.

        Returns
        -------
        result : `Result`
            The result as it came.
        """
        return result

    def validate_output(self, request: PipelineRequest, result: Result) -> AstrometryQualitySummary:
        """Give a new summary, different from the target's saved one.

        Returns
        -------
        summary : `AstrometryQualitySummary`
            A new summary.
        """
        return _summary()

    def to_result_dict(
        self, request: PipelineRequest, result: Result, summary: AstrometryQualitySummary
    ) -> dict[str, Any]:
        """Give an empty result dictionary.

        Returns
        -------
        result_dict : `dict`
            Empty.
        """
        return {}


def test_a_run_on_another_stack_leaves_the_first_stacks_summary_alone(tmp_path: Path) -> None:
    """Each run keeps its summary on the stack it named."""
    target, main_stack, other_stack = _stack_target(tmp_path)
    saved_summary = target.stacks[0].quality.astrometry
    assert tasks.stage_staleness_reason(target, "astrometry", main_stack) is None
    assert tasks.stage_staleness_reason(target, "astrometry", other_stack) == "its result is missing"

    run_pipeline(_StubAdapter(), PipelineRequest(target=target, catalog_access=None, path=other_stack))

    assert target.stacks[0].quality.astrometry is saved_summary
    assert target.stacks[1].quality.astrometry is not None
    assert tasks.stage_staleness_reason(target, "astrometry", main_stack) is None
    assert tasks.stage_staleness_reason(target, "astrometry", other_stack) is None


def test_a_run_on_the_first_stack_replaces_its_summary(tmp_path: Path) -> None:
    """A run on a stack replaces that stack's summary."""
    target, main_stack, _ = _stack_target(tmp_path)
    saved_summary = target.stacks[0].quality.astrometry

    run_pipeline(_StubAdapter(), PipelineRequest(target=target, catalog_access=None, path=main_stack))

    assert target.stacks[0].quality.astrometry is not saved_summary
    assert target.stacks[1].quality.astrometry is None


def test_an_image_that_is_no_stack_of_the_target_keeps_no_summary() -> None:
    """An image the target does not record keeps its summary nowhere."""
    target = Target(id="Test Target")

    run_pipeline(_StubAdapter(), PipelineRequest(target=target, catalog_access=None, path="frame.fits"))

    assert target.stacks == []
    assert not hasattr(target, "quality")


class _FakeAccess:
    """Stands in for the run's catalog access; keeps the detections."""

    def __init__(self) -> None:
        """Start with nothing written."""
        self.written: list[tuple[StackReference, QTable]] = []

    def write_stack_detections(self, stack: StackReference, table: QTable) -> int:
        """Keep one write.

        Parameters
        ----------
        stack : `StackReference`
            The stack the rows belong to.
        table : `astropy.table.QTable`
            The rows.

        Returns
        -------
        row_count : `int`
            The number of rows.
        """
        self.written.append((stack, table))
        return len(table)


class _FakeIdentifier:
    """Stands in for the run's identifier and makes a table of the stars."""

    def detection_table(self, stars: list[StellarObject]) -> QTable:
        """Make a table with one row for each star.

        Parameters
        ----------
        stars : `list` [`StellarObject`]
            The stars.

        Returns
        -------
        table : `astropy.table.QTable`
            The star ids.
        """
        return QTable({"star_id": [star.id for star in stars]})


def _detection_request(target: Target, access: Any, path: str) -> PipelineRequest:
    """Build a request on a target with the given catalog access.

    Parameters
    ----------
    target : `Target`
        The target.
    access : `Any`
        The catalog access.
    path : `str`
        The image path.

    Returns
    -------
    request : `PipelineRequest`
        The request.
    """
    return PipelineRequest(target=target, catalog_access=access, path=path, options={})


def test_the_detections_are_written_once_for_the_stack_the_run_solved(tmp_path: Path) -> None:
    """One write, to the solved stack, with the saved star ids."""
    target, main_stack, _other_stack = _stack_target(tmp_path)
    target.stacks[0].filter = "Luminance"
    access = _FakeAccess()
    stars = [StellarObject(id="Gaia DR3 1", name="a"), StellarObject(id="Gaia DR3 2", name="b")]

    count = runner._write_stack_detections(
        _detection_request(target, access, main_stack), stars, _FakeIdentifier(), main_stack
    )

    assert count == 2
    assert len(access.written) == 1
    stack, table = access.written[0]
    assert stack == StackReference("Test Target", "Main@300mm", "Luminance")
    assert list(table["star_id"]) == ["Gaia DR3 1", "Gaia DR3 2"]


def test_a_file_that_is_no_stack_uses_the_targets_only_imaging_stack(tmp_path: Path) -> None:
    """A frame of a target with one imaging stack goes to that stack."""
    target = Target(id="Test Target")
    target.stacks = [StackConfigurationResult(configurationKey="Main@300mm", filter="Luminance")]
    access = _FakeAccess()

    count = runner._write_stack_detections(
        _detection_request(target, access, "frame.fits"), [], _FakeIdentifier(), "frame.fits"
    )

    assert count == 0
    assert access.written[0][0] == StackReference("Test Target", "Main@300mm", "Luminance")


def test_nothing_is_written_when_the_file_names_no_single_stack(tmp_path: Path) -> None:
    """With two imaging stacks and an unknown file, no stack is guessed."""
    target, _main_stack, _other_stack = _stack_target(tmp_path)
    access = _FakeAccess()

    count = runner._write_stack_detections(
        _detection_request(target, access, "frame.fits"), [], _FakeIdentifier(), "frame.fits"
    )

    assert count is None
    assert access.written == []


def test_nothing_is_written_without_a_star_store_or_an_identifier(tmp_path: Path) -> None:
    """No star store, or no identifier, writes nothing."""
    target, main_stack, _other_stack = _stack_target(tmp_path)

    no_store = runner._write_stack_detections(
        _detection_request(target, None, main_stack), [], _FakeIdentifier(), main_stack
    )
    no_identifier = runner._write_stack_detections(
        _detection_request(target, _FakeAccess(), main_stack), [], None, main_stack
    )

    assert no_store is None
    assert no_identifier is None
