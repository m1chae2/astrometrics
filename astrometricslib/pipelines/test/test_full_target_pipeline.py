"""Regression tests for run_full_pipeline's stage sequencing.

`stack_and_solve` (now folded into `tasks.py`) used to run its
own astrometry pass internally right after a successful standard
stack, in addition to `run_full_pipeline`'s own, separate
`_run_astrometry_stage` call immediately afterward -- silently
plate-solving and recording the same target's stars twice per run.
This test exercises the real stacking and analysis-dispatch code (only
the external Siril call is stubbed out) to pin that each stage now
runs exactly once.
"""

from pathlib import Path
from typing import Any

import pytest

from astrometricslib.models.target import FrameCapture, FrameRecord, Stack, Target, _detection_table
from astrometricslib.pipelines import tasks
from astrometricslib.pipelines.shared.stack_entries import stack_entry_for_path
from astrometricslib.pipelines.stacking import stage as stacking_stage


class _StubCatalogAccess:
    """Fake catalog_access that just remembers its last saved record."""

    def __init__(self) -> None:
        """Start with no saved records."""
        self.saved: list[tuple[Any, str, dict]] = []

    def put(self, record: Any, record_type: str, options: dict) -> None:
        """Remember one saved record."""
        self.saved.append((record, record_type, options))


class _StubConfig:
    """Fake config exposing only what the pipeline's stages read from it."""

    def __init__(self, library_path: Path) -> None:
        """Keep the library folder the stages may ask for."""
        self._library_path = library_path

    def get_max_concurrent_jobs(self) -> int:
        """Allow one analysis job at a time.

        Returns
        -------
        count : `int`
            Always 1.
        """
        return 1

    def get_library_path(self) -> Path:
        """Give the library folder.

        Returns
        -------
        library_path : `pathlib.Path`
            The folder given when the stub was made.
        """
        return self._library_path


def _record_stack(target: Target, stacked_path: str) -> None:
    """Record a stand-in stack on the target, as the stacking stage does.

    Parameters
    ----------
    target : `Target`
        The target.
    stacked_path : `str`
        The stack file.
    """
    target.stacks.append(
        Stack(configuration_id="TestCam@0mm", filter="Luminance", stacked_image=stacked_path)
    )


def _solved_astrometry(target: Target, path: str) -> dict[str, Any]:
    """Leave a solved astrometry result on the target, as a real run does.

    Photometry reads this result and is skipped without it, so a stand-in
    astrometry stage must record one.

    Parameters
    ----------
    target : `Target`
        The target the stand-in stage ran on.
    path : `str`
        The stack the stage ran on.

    Returns
    -------
    result : `dict` [`str`, `Any`]
        A stand-in astrometry result.
    """
    from datetime import UTC, datetime

    from astrometricslib.models.quality.quality_summary import (
        AstrometryPipelineQualityMetrics,
        AstrometryQualitySummary,
    )

    entry = stack_entry_for_path(target, path)
    if entry is not None:
        entry.quality.astrometry = AstrometryQualitySummary.model_construct(
            created_at=datetime.now(UTC),
            upstream_entity_id=None,
            astrometry_metrics=AstrometryPipelineQualityMetrics.model_construct(plate_solve_succeeded=True),
        )
    return {"wcs": object()}


@pytest.fixture(autouse=True)
def the_stacks_have_detections(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every stack one detected star.

    Photometry and spectroscopy read the detections of the stack they name.
    These tests write stand-in stacks, so the table is replaced.
    """
    monkeypatch.setattr(
        Stack,
        "detections",
        property(lambda _stack: _detection_table(["HD 1"], [1.0], [2.0], [3.0], [4.0])),
    )


def test_run_full_pipeline_runs_astrometry_and_photometry_exactly_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A full pipeline run must not solve/record a target's stars twice.

    Regression test for the duplicate-astrometry bug: stacking used to
    trigger its own hidden astrometry call, on top of this pipeline's
    explicit one, for every standard-frame target. Only the actual
    Siril invocation is stubbed out -- stack_frames_with_timeout,
    analyze_target, and the pipeline dispatch table all run for real.
    """
    stacked_path = str(tmp_path / "stacked.fits")
    Path(stacked_path).touch()

    target = Target(
        id="RegressionTarget",
        frames=[
            FrameRecord(path="/fake/frame1.fits", capture=FrameCapture(camera="TestCam", filter="Luminance")),
            FrameRecord(path="/fake/frame2.fits", capture=FrameCapture(camera="TestCam", filter="Luminance")),
        ],
    )

    def _fake_stack_frames(
        target: Target,
        log_file: str | None = None,
        frames_to_stack: list[FrameRecord] | None = None,
        filter_type: Any = None,
        **kwargs: Any,
    ) -> str:
        """Pretend to stack the frames and record the stack's path.

        Returns
        -------
        stacked_path : `str`
            The path of the stand-in stack file.
        """
        _record_stack(target, stacked_path)
        return stacked_path

    monkeypatch.setattr(stacking_stage, "stack_frames", _fake_stack_frames)

    pipeline_type_calls: list[str] = []

    def _fake_run_analysis_pipeline_match(
        target: Target,
        frames: list[FrameRecord],
        pipeline_type: str,
        filter_type: Any,
        catalog_access: Any,
        path: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Return a canned result for each analysis stage.

        Returns
        -------
        result : `dict` [`str`, `Any`]
            A stand-in result for astrometry or photometry.

        Raises
        ------
        AssertionError
            If any other stage runs.
        """
        pipeline_type_calls.append(pipeline_type)
        if pipeline_type == "astrometry":
            return _solved_astrometry(target, path)
        if pipeline_type == "photometry":
            return {"starsFound": 0}
        raise AssertionError(f"Unexpected pipeline_type for this target: {pipeline_type}")

    monkeypatch.setattr(tasks, "_run_analysis_pipeline_match", _fake_run_analysis_pipeline_match)

    catalog_access = _StubCatalogAccess()

    stack_outputs = tasks.run_full_pipeline(
        target, catalog_access, _StubConfig(tmp_path), camera_name="TestCam"
    )

    assert stack_outputs == {"standard": stacked_path}
    assert pipeline_type_calls.count("astrometry") == 1
    assert pipeline_type_calls.count("photometry") == 1
    # One checkpoint save after each stage that ran here (stacking,
    # astrometry, photometry) -- not once at the end -- so a later
    # stage failing can never discard an earlier stage's results.
    assert len(catalog_access.saved) == 3


def test_a_later_stage_crashing_does_not_discard_an_earlier_stage_save(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression test for the M 13 incident.

    A photometry crash used to throw away that same run's
    freshly-recomputed, already-successful stacking and astrometry
    results, because the target's record was only ever saved once, at
    the very end of `run_full_pipeline`. A real run hit this when a
    stale frame path raised `FileNotFoundError` partway through
    photometry, silently discarding several minutes of completed Siril
    stacking work. Stacking and astrometry must now be checkpointed to
    the database before photometry ever runs, so a crash there loses
    only photometry's own results.
    """
    stacked_path = str(tmp_path / "stacked.fits")
    Path(stacked_path).touch()

    target = Target(
        id="RegressionTarget",
        frames=[
            FrameRecord(path="/fake/frame1.fits", capture=FrameCapture(camera="TestCam", filter="Luminance")),
            FrameRecord(path="/fake/frame2.fits", capture=FrameCapture(camera="TestCam", filter="Luminance")),
        ],
    )

    def _fake_stack_frames(
        target: Target,
        log_file: str | None = None,
        frames_to_stack: list[FrameRecord] | None = None,
        filter_type: Any = None,
        **kwargs: Any,
    ) -> str:
        """Pretend to stack the frames and record the stack's path.

        Returns
        -------
        stacked_path : `str`
            The path of the stand-in stack file.
        """
        _record_stack(target, stacked_path)
        return stacked_path

    monkeypatch.setattr(stacking_stage, "stack_frames", _fake_stack_frames)

    def _fake_run_analysis_pipeline_match(
        target: Target,
        frames: list[FrameRecord],
        pipeline_type: str,
        filter_type: Any,
        catalog_access: Any,
        path: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Return a canned result for astrometry, and fail photometry.

        Returns
        -------
        result : `dict` [`str`, `Any`]
            A stand-in astrometry result.

        Raises
        ------
        FileNotFoundError
            When photometry runs, as a stale frame path would.
        AssertionError
            If any other stage runs.
        """
        if pipeline_type == "astrometry":
            return _solved_astrometry(target, path)
        if pipeline_type == "photometry":
            raise FileNotFoundError("Image not found at /fake/stale/frame.fits")
        raise AssertionError(f"Unexpected pipeline_type for this target: {pipeline_type}")

    monkeypatch.setattr(tasks, "_run_analysis_pipeline_match", _fake_run_analysis_pipeline_match)

    catalog_access = _StubCatalogAccess()

    with pytest.raises(FileNotFoundError):
        tasks.run_full_pipeline(target, catalog_access, _StubConfig(tmp_path), camera_name="TestCam")

    # Stacking and astrometry each checkpointed their own success before
    # photometry ever ran and crashed -- their results are not lost.
    assert len(catalog_access.saved) == 2
    saved_target = catalog_access.saved[-1][0]
    assert [stack.stacked_image for stack in saved_target.stacks] == [stacked_path]


def test_frames_the_stacking_stage_removed_are_not_handed_to_photometry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Photometry gets only the frames the target still lists after stacking.

    The stacking stage moves frames with clouds or trailed stars out of the
    target. Photometry once received the list made before stacking and
    stopped on a file that had been moved.
    """
    stacked_path = str(tmp_path / "stacked.fits")
    Path(stacked_path).touch()
    target = Target(
        id="RegressionTarget",
        frames=[
            FrameRecord(path="/fake/frame1.fits", capture=FrameCapture(camera="TestCam", filter="Luminance")),
            FrameRecord(path="/fake/frame2.fits", capture=FrameCapture(camera="TestCam", filter="Luminance")),
            FrameRecord(path="/fake/frame3.fits", capture=FrameCapture(camera="TestCam", filter="Luminance")),
        ],
    )

    def _fake_stack_frames(target: Target, **kwargs: Any) -> str:
        """Pretend to stack, moving one frame out of the target.

        Returns
        -------
        stacked_path : `str`
            The path of the stand-in stack file.
        """
        target.frames = [frame for frame in target.frames if frame.path != "/fake/frame2.fits"]
        _record_stack(target, stacked_path)
        return stacked_path

    monkeypatch.setattr(stacking_stage, "stack_frames", _fake_stack_frames)
    frames_seen_by_photometry: list[list[str]] = []

    def _fake_run_analysis_pipeline_match(
        target: Target,
        frames: list[FrameRecord],
        pipeline_type: str,
        filter_type: Any,
        catalog_access: Any,
        path: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Record the frames photometry gets, and return canned results.

        Returns
        -------
        result : `dict` [`str`, `Any`]
            A stand-in result for the stage.
        """
        if pipeline_type == "photometry":
            frames_seen_by_photometry.append([frame.path for frame in frames])
            return {"starsFound": 0}
        return _solved_astrometry(target, path)

    monkeypatch.setattr(tasks, "_run_analysis_pipeline_match", _fake_run_analysis_pipeline_match)
    tasks.run_full_pipeline(target, _StubCatalogAccess(), _StubConfig(tmp_path), camera_name="TestCam")

    assert frames_seen_by_photometry == [["/fake/frame1.fits", "/fake/frame3.fits"]]
