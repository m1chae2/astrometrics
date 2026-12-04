"""Purpose: Test that a stack entry keeps its own quality summaries.

Description: A stack entry of a target carries the file's path, when it was
made, and the summaries of the runs made on it. These tests check the
saved form (a record without the new fields still loads), that a stacking
step sets the path and time, that `run_pipeline` keeps an astrometry
summary on the entry of the stack it ran on (and only that one), and that
a photometry summary names the stacks it used.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib.models.quality.quality_summary import (
    AstrometryPipelineQualityMetrics,
    AstrometryQualitySummary,
    StackUsed,
)
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target
from astrometricslib.pipelines.astrometry.runner import AstrometryPipelineAdapter
from astrometricslib.pipelines.pipeline_base import PipelineRequest, Result, run_pipeline
from astrometricslib.pipelines.shared.stack_entries import stack_entry_for_path, stacks_used_of
from astrometricslib.pipelines.stacking import stage as stacking_stage


def _two_stack_target(tmp_path: Path) -> Target:
    """Make a target with two stack files, each with an entry.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The folder the stack files are made in.

    Returns
    -------
    target : `Target`
        The target. Its main stack is the first entry's file.
    """
    first, second = tmp_path / "first.fits", tmp_path / "second.fits"
    for path in (first, second):
        path.write_bytes(b"")
    target = Target(id="M 31")
    target.stacking.stacked_image = str(first)
    target.stacking.stacks = [
        StackConfigurationResult(
            configuration_key="CamA@300mm", configuration_id="a", stacked_image=str(first)
        ),
        StackConfigurationResult(
            configuration_key="CamB@400mm", configuration_id="b", stacked_image=str(second)
        ),
    ]
    return target


class _FakeAstrometry(AstrometryPipelineAdapter):
    """The astrometry adapter with a fixed summary and no science work."""

    def process_input(self, request: PipelineRequest) -> Result:
        """Say there is no work, so `run` is skipped.

        Parameters
        ----------
        request : `PipelineRequest`
            The run.

        Returns
        -------
        result : `Result`
            An empty result.
        """
        return Result(has_work=False)

    def validate_output(self, request: PipelineRequest, result: Result) -> AstrometryQualitySummary:
        """Build an empty summary for the target.

        Parameters
        ----------
        request : `PipelineRequest`
            The run.
        result : `Result`
            The result.

        Returns
        -------
        summary : `AstrometryQualitySummary`
            A summary with no measurements.
        """
        return AstrometryQualitySummary.model_construct(
            pipeline_name="astrometry",
            pipeline_version="test",
            target_id=request.target.id,
            gates=[],
            astrometry_metrics=AstrometryPipelineQualityMetrics.model_construct(),
        )

    def to_result_dict(self, request: PipelineRequest, result: Result, summary: object) -> dict:
        """Return an empty dict.

        Parameters
        ----------
        request : `PipelineRequest`
            The run.
        result : `Result`
            The result.
        summary : `object`
            The summary.

        Returns
        -------
        result_dict : `dict`
            Empty.
        """
        return {}


@pytest.fixture(autouse=True)
def _no_provenance(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep these tests from recording provenance in a real job store.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the recording calls.
    """
    module = "astrometricslib.pipelines.shared.provenance_recording"
    monkeypatch.setattr(f"{module}.record_pipeline_run", lambda **kwargs: None)
    monkeypatch.setattr(f"{module}.stamp_generated_by_job_id", lambda *args, **kwargs: None)


def test_new_stack_fields_round_trip_and_an_old_record_loads_with_them_empty() -> None:
    """The new fields survive a save; an old record has them empty."""
    entry = StackConfigurationResult(configuration_key="Cam@300mm", stacked_image="/s.fits")

    loaded = StackConfigurationResult.model_validate(entry.model_dump(by_alias=True, mode="json"))
    old = StackConfigurationResult.model_validate({
        "configurationKey": "Cam@300mm",
        "stackedImage": "/s.fits",
    })

    assert loaded.stacked_image == "/s.fits"
    assert "madeAt" not in entry.model_dump(by_alias=True, mode="json")
    assert loaded.quality.astrometry is None
    assert old.stacked_image == "/s.fits"
    assert old.quality.stacking is None and old.quality.spectroscopy is None


def test_an_old_record_with_made_at_still_loads() -> None:
    """An entry saved with ``madeAt`` still loads, without the key."""
    entry = StackConfigurationResult.model_validate({
        "configurationKey": "Cam@300mm",
        "path": "/s.fits",
        "stackedImage": "/s.fits",
        "madeAt": "2026-12-01T03:00:00+00:00",
    })

    assert entry.stacked_image == "/s.fits"
    assert not hasattr(entry, "path")
    assert "path" not in entry.model_dump(by_alias=True, mode="json")
    assert "madeAt" not in entry.model_dump(by_alias=True, mode="json")


def test_stacking_sets_the_entry_stacked_image(monkeypatch: pytest.MonkeyPatch) -> None:
    """A recorded stack has its file and no time of its own."""
    monkeypatch.setattr(
        "astrometricslib.foundation.config.get_configuration",
        lambda: SimpleNamespace(
            get_primary_camera_name=lambda: None, get_primary_focal_length_mm=lambda: None
        ),
    )
    target = Target(id="M 31")
    frames = [FrameRecord(path=f"/f{index}.fits", camera="Mono") for index in range(2)]
    for frame in frames:
        frame.focal_length_mm = 400.0

    stacking_stage._record_configuration_stack(target, frames, "/stack.fits")

    (entry,) = target.stacking.stacks
    assert entry.stacked_image == "/stack.fits"
    assert not hasattr(entry, "made_at")


def test_an_astrometry_run_fills_the_entry_and_the_target(tmp_path: Path) -> None:
    """A run on the main stack keeps its summary in both places."""
    target = _two_stack_target(tmp_path)
    request = PipelineRequest(target=target, catalog_access=None, path=target.stacking.stacked_image)

    run_pipeline(_FakeAstrometry(), request)

    first = target.stacking.stacks[0]
    assert first.quality.astrometry is not None
    assert first.quality.astrometry is target.quality.astrometry
    assert target.stacking.stacks[1].quality.astrometry is None


def test_a_run_on_a_second_stack_fills_only_its_own_entry(tmp_path: Path) -> None:
    """A run on another stack fills only that stack and not the target."""
    target = _two_stack_target(tmp_path)
    second_stack = target.stacking.stacks[1].stacked_image
    request = PipelineRequest(target=target, catalog_access=None, path=second_stack)

    run_pipeline(_FakeAstrometry(), request)

    assert target.stacking.stacks[1].quality.astrometry is not None
    assert target.stacking.stacks[0].quality.astrometry is None
    assert target.quality.astrometry is None


def test_a_photometry_summary_names_the_stacks_it_used(tmp_path: Path) -> None:
    """`stacks_used` lists each stack's configuration and file."""
    target = _two_stack_target(tmp_path)

    used = stacks_used_of(target.stacking)

    assert stack_entry_for_path(target.stacking, str(tmp_path / "second.fits")) is target.stacking.stacks[1]
    assert stack_entry_for_path(target.stacking, "/none.fits") is None
    assert used == [
        StackUsed(configuration_id="a", path=str(tmp_path / "first.fits")),
        StackUsed(configuration_id="b", path=str(tmp_path / "second.fits")),
    ]
