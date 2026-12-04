"""Tests for the filter a stack records and one stack per filter.

A target keeps one stack per camera, optic and filter in ``target.stacks``,
images and spectra together. These tests cover the entry the stage records
(its filter, its spectrum kind), the one-filter rule for a stack's frames and
the batch loop that stacks each filter's frames separately.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib.foundation.errors import ConflictError, InvalidArgumentError
from astrometricslib.models.observatory_configuration import Filter
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.pipelines import tasks
from astrometricslib.pipelines.shared.filter_selection import (
    ensure_single_filter,
    frame_filter_name,
    split_frames_by_filter,
)
from astrometricslib.pipelines.shared.quality.frame_selection import FrameSelection
from astrometricslib.pipelines.shared.stack_entries import (
    imaging_stacks_of,
    spectral_stacks_of,
    stack_is_spectrum,
)
from astrometricslib.pipelines.stacking import stage as stacking_stage
from astrometricslib.pipelines.stacking.stack_request import choose_frames_to_stack

CAMERA = "ZWO ASI 533MM Pro"


@dataclass
class _Frame:
    """A frame record stand-in carrying camera, optic and filter."""

    filter: str = "Luminance"
    camera: str = CAMERA
    focal_length_mm: float = 405.0


def _light(path: str, filter_name: str) -> FrameRecord:
    """Make a light frame of the test camera.

    Returns
    -------
    frame : `FrameRecord`
        The frame.
    """
    return FrameRecord(
        path=path, camera=CAMERA, focalLengthMm=405.0, filter=filter_name, role="LIGHT", exposureS=10.0
    )


def test_each_filter_of_a_setup_gets_its_own_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Luminance and red stacks of one setup are two entries.

    A new red stack replaces the red one.
    """
    monkeypatch.setattr(stacking_stage, "_check_stack_filter", lambda *arguments: None)
    target = Target(id="M 1")

    stacking_stage._record_configuration_stack(target, [_Frame("Luminance")] * 3, "/l.fits")
    stacking_stage._record_configuration_stack(target, [_Frame("R")] * 2, "/r.fits")
    stacking_stage._record_configuration_stack(target, [_Frame("R")] * 4, "/r2.fits")

    assert [(stack.filter, stack.stacked_image, stack.frames_stacked) for stack in target.stacks] == [
        ("Luminance", "/l.fits", 3),
        ("R", "/r2.fits", 4),
    ]


def test_a_spectral_stack_gets_an_entry_with_its_grating_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    """A spectral stack is recorded like the others, never as preferred."""
    monkeypatch.setattr(stacking_stage, "_check_stack_filter", lambda *arguments: None)
    target = Target(id="Vega")

    stacking_stage._record_configuration_stack(target, [_Frame("Luminance")] * 3, "/l.fits")
    stacking_stage._record_configuration_stack(
        target, [_Frame("Star Analyzer 200")] * 5, "/spec.fits", spectral=True
    )

    image, spectrum = target.stacks
    assert (image.filter, spectrum.filter) == ("Luminance", "Star Analyzer 200")
    assert spectrum.configuration_key == image.configuration_key
    assert spectrum.frames_stacked == 5 and spectrum.is_preferred is False
    assert imaging_stacks_of(target) == [image]
    assert spectral_stacks_of(target) == [spectrum]


def test_an_entry_without_a_filter_is_taken_over_by_the_next_image_stack(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stack saved before filters were kept gets its filter on a restack."""
    monkeypatch.setattr(stacking_stage, "_check_stack_filter", lambda *arguments: None)
    target = Target.model_validate({
        "id": "M 1",
        "stacks": [{"configurationKey": "ZWO ASI 533MM Pro@405mm", "stackedImage": "/old.fits"}],
    })

    stacking_stage._record_configuration_stack(target, [_Frame("Luminance")], "/new.fits")

    assert [(stack.filter, stack.stacked_image) for stack in target.stacks] == [("Luminance", "/new.fits")]


def test_a_filter_the_configuration_does_not_list_is_noted_or_warned(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """No listed filters is a note; a listed set without it is a warning."""
    configuration = SimpleNamespace(id="c1", name="ASI533", filters=())
    monkeypatch.setattr(
        "astrometricslib._internal.drivers.observatory_configuration_store.ObservatoryConfigurationStore",
        lambda config: SimpleNamespace(get=lambda configuration_id: configuration),
    )
    monkeypatch.setattr(stacking_stage, "get_configuration", lambda: None)

    with caplog.at_level(logging.INFO, logger=stacking_stage.logger.name):
        stacking_stage._check_stack_filter("M 1", "c1", "Luminance")
    assert [record.levelno for record in caplog.records] == [logging.INFO]
    assert "lists no filters yet" in caplog.records[0].getMessage()

    caplog.clear()
    configuration.filters = (Filter(name="R"),)
    with caplog.at_level(logging.INFO, logger=stacking_stage.logger.name):
        stacking_stage._check_stack_filter("M 1", "c1", "Luminance")
        stacking_stage._check_stack_filter("M 1", "c1", "R")
    assert [record.levelno for record in caplog.records] == [logging.WARNING]


def test_a_configurations_grating_flag_decides_whether_a_stack_is_a_spectrum() -> None:
    """The configuration's flag wins; without one the filter's name decides."""
    configuration = SimpleNamespace(
        id="c1", filters=(Filter(name="Blue Grating", grating=True), Filter(name="Star Analyzer 200"))
    )
    grating = SimpleNamespace(filter="Blue Grating", configuration_id="c1")
    odd = SimpleNamespace(filter="Star Analyzer 200", configuration_id="c1")
    plain = SimpleNamespace(filter="Luminance", configuration_id="c1")

    assert stack_is_spectrum(grating, configuration) is True
    assert stack_is_spectrum(odd, configuration) is False
    assert stack_is_spectrum(plain, configuration) is False
    assert stack_is_spectrum(SimpleNamespace(filter="Star Analyzer 200")) is True
    assert stack_is_spectrum(SimpleNamespace(filter="")) is False


def test_frames_are_grouped_and_checked_by_filter() -> None:
    """Frames of two filters are two groups and cannot be one stack."""
    frames = [_Frame("Luminance"), _Frame("R"), _Frame("Luminance")]

    assert {name: len(group) for name, group in split_frames_by_filter(frames).items()} == {
        "Luminance": 2,
        "R": 1,
    }
    assert frame_filter_name(_light("/a.fits", "Luminance")) == "Luminance"
    ensure_single_filter(frames[:1] + frames[2:])
    with pytest.raises(ConflictError, match="Luminance \\(2 frames\\), R \\(1 frames\\)"):
        ensure_single_filter(frames)
    with pytest.raises(InvalidArgumentError, match="'M 1'"):
        ensure_single_filter(frames, target_id="M 1")


def test_choosing_frames_for_a_stack_refuses_two_filters_unless_one_is_chosen() -> None:
    """A filter choice gives one stack's frames; two filters are refused."""
    target = Target(id="M 1", frames=[_light("/a.fits", "Luminance"), _light("/b.fits", "R")])

    with pytest.raises(InvalidArgumentError, match="more than one filter"):
        choose_frames_to_stack(target, "imaging", FrameSelection(), None)
    chosen = choose_frames_to_stack(target, "imaging", FrameSelection(filter_name="R"), None)
    assert [frame.path for frame in chosen] == ["/b.fits"]


def test_the_batch_stacks_each_filter_separately_and_the_largest_group_last(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Each filter is one stack; the filter with most frames goes last."""
    stacked: list[list[str]] = []

    def fake_stack(target: Target, frames: list[FrameRecord], **options: object) -> str:
        """Pretend to stack.

        Returns
        -------
        path : `str`
            A file that exists.
        """
        stacked.append([frame.path for frame in frames])
        path = tmp_path / f"stack{len(stacked)}.fits"
        path.write_text("x")
        return str(path)

    monkeypatch.setattr(tasks, "stack_frames_with_timeout", fake_stack)
    target = Target(id="M 1")
    frames = [_light("/l1.fits", "Luminance"), _light("/l2.fits", "Luminance"), _light("/r1.fits", "R")]

    outputs = tasks._stack_camera_frames(target, CAMERA, frames, [])

    assert stacked == [["/r1.fits"], ["/l1.fits", "/l2.fits"]]
    assert outputs == {"standard": str(tmp_path / "stack2.fits")}
