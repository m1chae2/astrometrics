"""Tests for giving each optic's stack its own file.

Splitting a target by optic runs the stacker once per configuration,
and every run wrote to the same ``<target>_<filter>_Stacked.fits``.
The second pass overwrote the first: M 27 finished with two recorded
configurations, 21 frames at 405mm and 105 at 300mm, both naming one
file that held only the 300mm result.
"""

from astrometricslib.models.target import FrameRecord
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.stacking.stage import _disambiguating_configuration_tag


def _frame(camera: str = "Nikon D5300", focal_length_mm: float | None = 300.0) -> FrameRecord:
    """Build a frame with a camera and an optic.

    Returns
    -------
    frame : `FrameRecord`
        The frame.
    """
    return make_frame(camera=camera, focal_length_mm=focal_length_mm)


class _Target:
    """A target stand-in exposing only the frames list."""

    def __init__(self, frames) -> None:  # ruff: ignore[missing-type-function-argument]
        self.id = "NamingTestTarget"
        self.frames = frames


def test_a_single_optic_target_keeps_its_existing_path() -> None:
    """Most targets must not be renamed, or their stacks are orphaned."""
    frames = [_frame() for _ in range(20)]

    assert _disambiguating_configuration_tag(_Target(frames), frames) == ""


def test_each_optic_of_a_two_optic_target_gets_its_own_tag() -> None:
    """The regression: two stacks must not share one filename."""
    at_300 = [_frame(focal_length_mm=300.0) for _ in range(105)]
    at_405 = [_frame(focal_length_mm=405.0) for _ in range(21)]
    target = _Target(at_300 + at_405)

    tag_300 = _disambiguating_configuration_tag(target, at_300)
    tag_405 = _disambiguating_configuration_tag(target, at_405)

    assert tag_300 and tag_405
    assert tag_300 != tag_405


def test_a_tag_is_filename_safe() -> None:
    """Camera names carry spaces, and configuration keys carry an '@'."""
    at_300 = [_frame(camera="Nikon DSLR DSC D5300", focal_length_mm=300.0)]
    at_405 = [_frame(camera="Nikon DSLR DSC D5300", focal_length_mm=405.0)]

    tag = _disambiguating_configuration_tag(_Target(at_300 + at_405), at_405)

    assert tag == "Nikon_DSLR_DSC_D5300_405mm"
    assert all(character.isalnum() or character == "_" for character in tag)


def test_two_cameras_at_one_focal_length_still_differ() -> None:
    """Tagging by focal length alone would collide here."""
    asi = [_frame(camera="ZWO ASI533MM Pro", focal_length_mm=405.0)]
    nikon = [_frame(camera="Nikon DSLR DSC D5300", focal_length_mm=405.0)]
    target = _Target(asi + nikon)

    assert _disambiguating_configuration_tag(target, asi) != _disambiguating_configuration_tag(target, nikon)


def test_a_blended_stack_is_not_named_after_one_optic() -> None:
    """Naming a blend after either optic would assert something untrue."""
    at_300 = [_frame(focal_length_mm=300.0)]
    at_405 = [_frame(focal_length_mm=405.0)]

    assert _disambiguating_configuration_tag(_Target(at_300 + at_405), at_300 + at_405) == ""


def test_frames_without_a_focal_length_are_not_tagged() -> None:
    """An unlabelled optic has no configuration to name."""
    unlabelled = [_frame(focal_length_mm=None)]
    at_405 = [_frame(focal_length_mm=405.0)]
    at_300 = [_frame(focal_length_mm=300.0)]

    assert _disambiguating_configuration_tag(_Target(unlabelled + at_405 + at_300), unlabelled) == ""
