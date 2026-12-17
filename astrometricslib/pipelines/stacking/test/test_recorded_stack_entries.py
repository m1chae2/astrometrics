"""Tests for the stack entries the stacking stage records in `target.stacks`.

A target imaged through more than one camera or optic produces a stack per
configuration. Each is recorded in `target.stacks` with its own key. No stack
is marked as the main one, so the order in which passes run changes nothing.
A stack whose frames name no single setup is still recorded, with an empty
setup key, so the target does not lose it.
"""

import pytest

from astrometricslib.models.target import _detection_table
from astrometricslib.pipelines.stacking import stage as stacking_tasks
from astrometricslib.pipelines.stacking.stage import _record_configuration_stack

PRIMARY_CAMERA = "ZWO ASI533MM Pro"
PRIMARY_FOCAL_MM = 405.0


class _Frame:
    """A frame record stand-in carrying camera, optic and configuration."""

    def __init__(
        self, camera: str = PRIMARY_CAMERA, focal_length_mm: float | None = PRIMARY_FOCAL_MM
    ) -> None:
        self.camera = camera
        self.focal_length_mm = focal_length_mm
        self.configuration_id = f"{camera}@{focal_length_mm}"


class _Target:
    """A target stand-in holding per-configuration stacks."""

    def __init__(self) -> None:
        self.id = "RecordTestTarget"
        self.stacks = []


def _stack_for(target: _Target, configuration_key: str) -> object:
    """Find the recorded stack entry of a setup key.

    Parameters
    ----------
    target : `_Target`
        The stand-in target.
    configuration_key : `str`
        The setup key.

    Returns
    -------
    stack : `object`
        The entry with that ``configuration_key``.
    """
    return next(stack for stack in target.stacks if stack.configuration_key == configuration_key)


def test_each_configuration_gets_its_own_entry_in_any_order() -> None:
    """Two optics give two entries, and neither displaces the other."""
    target = _Target()

    _record_configuration_stack(target, [_Frame(focal_length_mm=300.0)], "/secondary.fits")
    _record_configuration_stack(target, [_Frame()], "/primary.fits")

    assert sorted(stack.stacked_image for stack in target.stacks) == ["/primary.fits", "/secondary.fits"]
    assert _record_configuration_stack(target, [_Frame()], "/primary.fits") is None
    assert len(target.stacks) == 2


def test_a_non_primary_camera_is_another_configuration() -> None:
    """Same optic on another camera is a different configuration."""
    target = _Target()
    _record_configuration_stack(target, [_Frame()], "/primary.fits")

    _record_configuration_stack(target, [_Frame(camera="Nikon DSLR DSC D5300")], "/other_camera.fits")

    assert len(target.stacks) == 2


def test_a_restack_replaces_the_entry_of_its_setup() -> None:
    """A new stack of the same setup and filter takes the old entry's place."""
    target = _Target()
    _record_configuration_stack(target, [_Frame()], "/first.fits")

    _record_configuration_stack(target, [_Frame()], "/second.fits")

    assert [stack.stacked_image for stack in target.stacks] == ["/second.fits"]


def test_a_blended_stack_is_recorded_with_no_setup_key() -> None:
    """A mixed-optic stack is not named after one of its optics."""
    target = _Target()
    frames = [_Frame(focal_length_mm=405.0), _Frame(focal_length_mm=300.0)]

    _record_configuration_stack(target, frames, "/blended.fits")

    (stack,) = target.stacks
    assert stack.stacked_image == "/blended.fits"
    assert stack.configuration_key == ""
    assert stack.configuration_id is None


def test_frames_without_a_focal_length_still_record_the_stack() -> None:
    """An unlabelled optic cannot be keyed, but the stack still exists."""
    target = _Target()

    _record_configuration_stack(target, [_Frame(focal_length_mm=None)], "/unknown.fits")

    assert [stack.stacked_image for stack in target.stacks] == ["/unknown.fits"]


def test_the_recorded_entry_carries_its_frame_count() -> None:
    """Frame count is how a reader judges which stack is worth using."""
    target = _Target()
    _record_configuration_stack(target, [_Frame() for _ in range(21)], "/primary.fits")

    assert _stack_for(target, "ZWO ASI533MM Pro@405mm").frames_stacked == 21


def test_an_entry_has_no_preferred_flag() -> None:
    """No stack is marked as the main one."""
    target = _Target()
    _record_configuration_stack(target, [_Frame()], "/primary.fits")

    assert not hasattr(target.stacks[0], "is_preferred")


def test_module_exposes_the_recorder() -> None:
    """Guards against the helper being renamed out from under these tests."""
    assert hasattr(stacking_tasks, "_record_configuration_stack")


@pytest.mark.parametrize("spectral", [False, True])
def test_a_spectral_stack_is_recorded_like_the_others(spectral: bool) -> None:
    """A spectral stack gets an entry too."""
    target = _Target()

    _record_configuration_stack(target, [_Frame()], "/stack.fits", spectral=spectral)

    assert [stack.stacked_image for stack in target.stacks] == ["/stack.fits"]


def test_an_unchanged_restack_keeps_the_stacks_detections() -> None:
    """A stack kept as it was still reads the stars detected on it.

    Astrometry skips a stack that has not changed, and photometry and
    spectroscopy read the stack's detections, so the new entry must read
    them as the earlier one did.
    """
    target = _Target()
    _record_configuration_stack(target, [_Frame()], "/primary.fits")
    detections = _detection_table(["HD 1", "HD 2"], [1.0, 5.0], [2.0, 6.0], [3.0, 7.0], [4.0, 8.0])
    target.stacks[0]._detection_reader = lambda: detections

    _record_configuration_stack(target, [_Frame()], "/primary.fits")

    (stack,) = target.stacks
    assert list(stack.detections["star_id"]) == ["HD 1", "HD 2"]
