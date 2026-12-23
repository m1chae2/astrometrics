"""Tests for the Target and Frame information structures.

These tests make sure that when we save and load target information
(like from a file), all the details about its images are kept
correctly, and that a frame refuses a name it does not have.
"""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from astrometricslib.foundation.enums import FilterType
from astrometricslib.models.target import (
    FrameCapture,
    FrameExclusion,
    FrameRecord,
    Stack,
    Target,
)


def test_frame_quality_defaults_to_none_and_round_trips() -> None:
    """Check that image quality details start empty and can round-trip."""
    frame = FrameRecord(path="frame.fits")
    assert frame.quality.star_width_px is None
    assert frame.quality._registration_dx_px is None
    assert frame.quality.sky_level_adu is None
    assert frame.quality.saturated_fraction is None

    frame.quality.star_width_px = 2.6
    frame.quality.star_roundness = 0.9
    frame.quality.sky_level_adu = 480.0
    frame.quality.sky_glow = 1.5
    frame.quality.sensitivity_mag = 21.0
    frame.quality.saturated_fraction = 0.0

    target = Target(id="TestTarget", frames=[frame])
    reloaded = Target.model_validate(target.model_dump(by_alias=True))

    reloaded_frame = reloaded.frames[0]
    # Check that the loaded values exactly match what we put in
    # before saving.
    assert reloaded_frame.quality.star_width_px == pytest.approx(2.6)
    assert reloaded_frame.quality.sky_level_adu == pytest.approx(480.0)
    assert reloaded_frame.quality.sky_glow == pytest.approx(1.5)
    assert reloaded_frame.quality.sensitivity_mag == pytest.approx(21.0)
    assert reloaded_frame.quality.saturated_fraction == pytest.approx(0.0)


def test_a_new_frame_knows_only_its_path() -> None:
    """No setting is made up: what is not known is `None`."""
    frame = FrameRecord(path="frame.fits")
    capture = frame.capture.model_dump()
    assert capture.pop("filter") is FilterType.NONE
    assert set(capture.values()) == {None}
    assert set(frame.pointing.model_dump().values()) == {None}
    assert (frame.status, frame.exclusion, frame.is_spectral, frame.wcs) == ("included", None, False, None)
    assert Target(id="T", frames=[frame]).exposure_s == pytest.approx(0.0)


def test_a_name_a_frame_does_not_have_is_refused() -> None:
    """An old name such as ``telescope`` is an error, not a lost value."""
    with pytest.raises(ValidationError):
        FrameRecord.model_validate({"path": "frame.fits", "telescope": "Refractor"})
    with pytest.raises(ValidationError):
        FrameCapture.model_validate({"timestamp": 5.0})
    with pytest.raises(ValueError, match="timestamp"):
        FrameRecord(path="frame.fits").timestamp = 5.0


def test_the_start_time_is_kept_in_utc() -> None:
    """A local time is converted; a time with no zone is UTC."""
    local = datetime(2026, 10, 3, 22, 33, 33, tzinfo=timezone(timedelta(hours=-6)))
    for given in (local, datetime(2026, 10, 4, 4, 33, 33), 1791088413.0):
        started_at = FrameCapture(started_at=given).started_at
        assert started_at == datetime(2026, 10, 4, 4, 33, 33, tzinfo=UTC)
        assert started_at is not None and started_at.tzinfo is UTC


def test_a_frame_with_an_exclusion_is_excluded_and_a_target_names_its_frames() -> None:
    """The status follows the exclusion; the target fills in its id."""
    frame = FrameRecord(path="frame.fits", exclusion=FrameExclusion(kind="clouded", reason="few stars"))
    assert frame.status == "excluded"
    target = Target(id="M 57", frames=[FrameRecord(path="a.fits")])
    assert target.frames[0].target_id == "M 57"
    target.id = "NGC 6720"
    assert target.frames[0].target_id == "NGC 6720"


def test_target_results_default_to_empty_not_none() -> None:
    """Check every nested result group is always present, never `None`.

    A brand-new target has no stacks. It has no ``stacking``,
    ``spectral_stacking`` or ``quality`` attribute: a target's stacks are in
    ``target.stacks`` only, and each stack keeps its own quality summaries.
    """
    target = Target(id="Fresh")
    assert target.stacks == []
    assert not hasattr(target, "quality")
    assert not hasattr(target, "stacking")
    assert not hasattr(target, "spectral_stacking")


def test_target_nested_fields_round_trip_through_save_and_load() -> None:
    """Check the new tiered shape saves and reloads correctly."""
    target = Target(id="M13")
    target.stacks = [Stack(configuration_id="Cam@400mm", stacked_image="/library/M13/stack.fits")]

    saved = target.model_dump(by_alias=True)
    reloaded = Target.model_validate(saved)
    assert [stack.stacked_image for stack in reloaded.stacks] == ["/library/M13/stack.fits"]
    assert "stacking" not in saved and "spectralStacking" not in saved


def test_a_target_saves_its_unit_named_fields_and_loads_again() -> None:
    """A target saves exposure and gain under the JSON names and reloads."""
    target = Target.model_validate({
        "id": "M13",
        "frames": [
            {"path": "a.fits", "capture": {"gain": 100, "offset": 50, "exposureS": 300.0}},
            {"path": "b.fits", "capture": {"gain": 100, "offset": 50, "exposureS": 300.0}},
        ],
    })

    saved = target.model_dump(by_alias=True)
    assert saved["exposureS"] == pytest.approx(600.0)
    frame_keys = saved["frames"][0]["capture"]
    assert frame_keys["gain"] == 100
    assert frame_keys["offset"] == 50
    assert frame_keys["exposureS"] == pytest.approx(300.0)

    reloaded = Target.model_validate(saved)
    assert reloaded == target
    assert reloaded.exposure_s == pytest.approx(600.0)
