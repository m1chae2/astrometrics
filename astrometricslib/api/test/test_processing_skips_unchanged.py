"""Tests that an analysis run on unchanged input does nothing.

Purpose: photometry, spectroscopy and the asteroid search are skipped when the
saved result for the stack is complete and nothing it depends on changed, and
run again with ``force=True`` or after any change. The processing steps are
faked: each fake only writes the quality summary a run would write. No Siril
and no network are used.
"""

import os
from collections.abc import Callable
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from astropy.io import fits

from astrometricslib import Astrometrics, FrameRecord, Target
from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib.foundation.storage import process_locks
from astrometricslib.models.quality.quality_summary import (
    AsteroidDetectionPipelineQualityMetrics,
    AsteroidDetectionQualitySummary,
    AstrometryPipelineQualityMetrics,
    AstrometryQualitySummary,
    PhotometryPipelineQualityMetrics,
    PhotometryQualitySummary,
    SpectroscopyPipelineQualityMetrics,
    SpectroscopyQualitySummary,
)
from astrometricslib.models.target import StackConfigurationResult
from astrometricslib.pipelines import pipeline_runs, tasks, unchanged_input
from astrometricslib.pipelines.pipeline_base import RERUN_REASON_KEY
from astrometricslib.pipelines.stacking.pre_processing import frame_set_aside

_PIPELINES = ("photometry", "spectroscopy", "asteroids")

_LABELS = {"photometry": "photometry", "spectroscopy": "spectroscopy", "asteroids": "asteroid search"}


def _write_summary(target: Target, pipeline: str) -> None:
    """Write the quality summary a run of a pipeline leaves."""
    if pipeline == "asteroid_detection":
        target.asteroid_detection.quality_summary = AsteroidDetectionQualitySummary(
            target_id=target.id,
            asteroid_detection_metrics=AsteroidDetectionPipelineQualityMetrics(
                frames_with_wcs_estimate=1,
                frames_excluded_missing_pointing_metadata=0,
                candidates_detected=0,
                candidates_persistence_confirmed=0,
                candidates_rate_linearity_confirmed=0,
                candidates_ephemeris_matched=0,
            ),
        )
    elif pipeline == "photometry":
        target.stacks[0].quality.photometry = PhotometryQualitySummary(
            target_id=target.id,
            photometry_metrics=PhotometryPipelineQualityMetrics(
                stars_processed=0, stars_found=0, frames_processed=1, variable_candidate_count=0
            ),
        )
    else:
        target.stacks[1].quality.spectroscopy = SpectroscopyQualitySummary(
            target_id=target.id, spectroscopy_metrics=SpectroscopyPipelineQualityMetrics()
        )


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Fake the job slots and the stages, and note each stage that runs.

    Returns
    -------
    ran : `list` [`str`]
        The stages that ran, in order.
    """
    for module in (process_locks, pipeline_runs):
        monkeypatch.setattr(module, "acquire_resource_slot", lambda *_args, **_kwargs: nullcontext())
    stages: list[str] = []

    def stage(target: Target, _frames: Any, pipeline: str, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        """Stand in for one stage.

        Returns
        -------
        report : `dict`
            A completed report.
        """
        stages.append(pipeline)
        _write_summary(target, pipeline)
        return {"status": "completed"}

    monkeypatch.setattr(tasks, "_run_analysis_pipeline_match", stage)
    monkeypatch.setattr(tasks, "missing_astrometry_reason", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        unchanged_input,
        "resolve_spectral_stack_solution",
        lambda target, _path: SimpleNamespace(stack_path=target.stacks[0].stacked_image),
    )
    return stages


def _saved_target(tmp_path: Path) -> tuple[Astrometrics, Target]:
    """Put a target with a solved imaging stack and a spectral stack.

    Returns
    -------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The saved target, with one light frame on disk.
    """
    astrometrics = Astrometrics()
    # The test library is shared, so each test needs its own target.
    target = astrometrics.targets.create(f"Skip Test {uuid4().hex[:8]}")
    for key, filter_name in (("first", "Luminance"), ("second", "Star Analyzer 200")):
        path = tmp_path / f"{key}.fits"
        fits.PrimaryHDU().writeto(path)
        target.stacks.append(
            StackConfigurationResult(configuration_key=key, filter=filter_name, stacked_image=str(path))
        )
    target.stacks[0].quality.astrometry = AstrometryQualitySummary(
        target_id=target.id,
        astrometry_metrics=AstrometryPipelineQualityMetrics(
            sources_detected=1, solve_attempted=True, plate_solve_succeeded=True, simbad_matched_count=1
        ),
    )
    frame = tmp_path / "light.fits"
    fits.PrimaryHDU().writeto(frame)
    target.frames = [FrameRecord(path=str(frame), role="LIGHT", filter="Luminance", timestamp=1.7e9)]
    astrometrics.targets.update(target)
    return astrometrics, target


def _run(astrometrics: Astrometrics, target: Target, pipeline: str, **options: Any) -> Any:
    """Run one pipeline on its stack of the target.

    Returns
    -------
    result : `RunResult`
        The run's result.
    """
    stack = target.stacks[1 if pipeline == "spectroscopy" else 0]
    return getattr(astrometrics.processing, pipeline).run(target, stack, **options)


def _summary(target: Target, pipeline: str) -> Any:
    """Give the saved summary of a pipeline.

    Returns
    -------
    summary : `PipelineQualitySummaryBase`
        The summary.
    """
    if pipeline == "asteroids":
        return target.asteroid_detection.quality_summary
    return getattr(target.stacks[1 if pipeline == "spectroscopy" else 0].quality, pipeline)


@pytest.mark.parametrize("pipeline", _PIPELINES)
def test_a_second_run_is_skipped_and_writes_nothing(tmp_path: Path, ran: list[str], pipeline: str) -> None:
    """The second run says it is up to date; a forced run goes on."""
    astrometrics, target = _saved_target(tmp_path)
    assert _run(astrometrics, target, pipeline).outcome == "ran"
    stored = Astrometrics().targets.get(target.id)

    skipped = _run(Astrometrics(), stored, pipeline)

    assert (skipped.outcome, skipped.reason) == ("skipped", f"the {_LABELS[pipeline]} is already up to date")
    assert skipped.stack is stored.stacks[1 if pipeline == "spectroscopy" else 0]
    assert len(ran) == 1
    after = Astrometrics().targets.get(target.id)
    assert after.model_dump(mode="json") == stored.model_dump(mode="json")

    assert _run(astrometrics, target, pipeline, force=True).outcome == "ran"
    assert len(ran) == 2


def _new_stack_file(target: Target, pipeline: str, _monkeypatch: pytest.MonkeyPatch) -> None:
    """Write the stack file anew."""
    path = target.stacks[1 if pipeline == "spectroscopy" else 0].stacked_image
    os.utime(path, ns=(1, 1))


def _new_astrometry(target: Target, _pipeline: str, _monkeypatch: pytest.MonkeyPatch) -> None:
    """Solve the imaging stack again."""
    target.stacks[0].quality.astrometry.created_at -= timedelta(seconds=5)


def _new_setting(_target: Target, _pipeline: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Change a setting the results depend on."""
    monkeypatch.setattr(unchanged_input, "_settings_digest", lambda _config: "other settings")


def _new_camera_profile(_target: Target, _pipeline: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Change the camera profile."""
    monkeypatch.setattr(unchanged_input, "_camera_digest", lambda *_args: "other profile")


def _new_pipeline_version(_target: Target, pipeline: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Release a new version of the pipeline."""
    check = {
        "photometry": unchanged_input.PhotometryCheck,
        "spectroscopy": unchanged_input.SpectroscopyCheck,
        "asteroids": unchanged_input.AsteroidCheck,
    }[pipeline]
    monkeypatch.setattr(check, "version", "999.0.0")


def _rerun_noted(target: Target, pipeline: str, _monkeypatch: pytest.MonkeyPatch) -> None:
    """Mark the saved result as one a new run could improve."""
    _summary(target, pipeline).resolved_parameters[RERUN_REASON_KEY] = "a catalog did not answer"


def _no_saved_inputs(target: Target, pipeline: str, _monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a summary from before inputs were saved."""
    _summary(target, pipeline).resolved_parameters.clear()


@pytest.mark.parametrize("pipeline", _PIPELINES)
@pytest.mark.parametrize(
    "change",
    [
        _new_stack_file,
        _new_astrometry,
        _new_setting,
        _new_camera_profile,
        _new_pipeline_version,
        _rerun_noted,
        _no_saved_inputs,
    ],
)
def test_a_change_makes_it_run_again(
    tmp_path: Path,
    ran: list[str],
    monkeypatch: pytest.MonkeyPatch,
    pipeline: str,
    change: Callable[[Target, str, pytest.MonkeyPatch], None],
) -> None:
    """Each dependency changed alone makes the next run go on."""
    astrometrics, target = _saved_target(tmp_path)
    _run(astrometrics, target, pipeline)

    change(target, pipeline, monkeypatch)

    assert _run(astrometrics, target, pipeline).outcome == "ran"
    assert len(ran) == 2


@pytest.mark.parametrize("pipeline", ["photometry", "asteroids"])
@pytest.mark.parametrize("change", ["added", "set aside", "rewritten", "missing"])
def test_a_change_of_the_frames_makes_it_run_again(
    tmp_path: Path, ran: list[str], monkeypatch: pytest.MonkeyPatch, pipeline: str, change: str
) -> None:
    """A new, set-aside, rewritten or lost frame makes the next run go on."""
    astrometrics, target = _saved_target(tmp_path)
    _run(astrometrics, target, pipeline)
    frame = target.frames[0]

    if change == "added":
        path = tmp_path / "later.fits"
        fits.PrimaryHDU().writeto(path)
        target.frames.append(frame.model_copy(update={"path": str(path)}))
        astrometrics.targets.update(target)
    elif change == "set aside":
        monkeypatch.setattr(frame_set_aside, "find_frames_already_set_aside", lambda *_args: [frame])
    elif change == "rewritten":
        os.utime(frame.path, ns=(1, 1))
    else:
        os.remove(frame.path)

    assert _run(astrometrics, target, pipeline).outcome == "ran"
    assert len(ran) == 2


def test_another_star_limit_makes_spectroscopy_run_again(tmp_path: Path, ran: list[str]) -> None:
    """A different ``max_stars`` runs; the same one is skipped."""
    astrometrics, target = _saved_target(tmp_path)
    _run(astrometrics, target, "spectroscopy", max_stars=5)

    assert _run(astrometrics, target, "spectroscopy", max_stars=5).outcome == "skipped"
    assert _run(astrometrics, target, "spectroscopy").outcome == "ran"
    assert len(ran) == 2


def test_a_new_equipment_correction_makes_spectroscopy_run_again(
    tmp_path: Path, ran: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A newer equipment correction in force makes the next run go on."""
    astrometrics, target = _saved_target(tmp_path)
    _run(astrometrics, target, "spectroscopy")
    from astrometricslib.pipelines.spectroscopy.pre_processing import equipment_correction_store

    store = SimpleNamespace(
        current_shape=lambda _key: SimpleNamespace(version=7), current_detection_limits=lambda _key: None
    )
    monkeypatch.setattr(equipment_correction_store, "store_for_catalog_access", lambda _access: store)

    assert _run(astrometrics, target, "spectroscopy").outcome == "ran"
    assert len(ran) == 2


@pytest.mark.parametrize(
    ("pipeline", "method"),
    [("photometry", "count_light_curve_stars"), ("spectroscopy", "count_spectra_of_job")],
)
def test_lost_results_make_it_run_again(
    tmp_path: Path, ran: list[str], monkeypatch: pytest.MonkeyPatch, pipeline: str, method: str
) -> None:
    """A run goes on when fewer results are saved than the last one made."""
    astrometrics, target = _saved_target(tmp_path)
    monkeypatch.setattr(CatalogAccess, method, lambda *_args: 3)
    _run(astrometrics, target, pipeline)

    monkeypatch.setattr(CatalogAccess, method, lambda *_args: 2)

    assert _run(astrometrics, target, pipeline).outcome == "ran"
    assert len(ran) == 2


def test_another_cameras_run_leaves_this_one_up_to_date(tmp_path: Path, ran: list[str]) -> None:
    """A later photometry of another stack does not ask for this one again."""
    astrometrics, target = _saved_target(tmp_path)
    _run(astrometrics, target, "photometry")
    later = target.stacks[0].quality.photometry.model_copy(deep=True)
    later.created_at += timedelta(hours=1)
    target.stacks[1].quality.photometry = later
    astrometrics.targets.update(target)

    assert _run(astrometrics, target, "photometry").outcome == "skipped"
