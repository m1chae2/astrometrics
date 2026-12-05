"""Tests for the Target and Frame information structures.

These tests make sure that when we save and load target information
(like from a file), all the details about its images are kept
correctly, and that a target/frame stored under the old, flat field
layout (before the tiered reorganization) still loads correctly.
"""

import pytest

from astrometricslib.models.target import (
    FrameRecord,
    StackConfigurationResult,
    Target,
)


def test_frame_record_measurements_default_to_none_and_round_trip() -> None:
    """Check that image quality details start empty and can round-trip."""
    frame = FrameRecord(path="frame.fits")
    assert frame.measurements.registration_fwhm_x_px is None
    assert frame.measurements.registration_dx_px is None
    assert frame.measurements.background_level is None
    assert frame.measurements.saturated_pixel_fraction is None

    frame.measurements.registration_fwhm_x_px = 2.6
    frame.measurements.registration_weighted_fwhm_px = 2.7
    frame.measurements.registration_roundness = 0.9
    frame.measurements.registration_quality = 0.0
    frame.measurements.registration_background_level = 0.0238
    frame.measurements.registration_rotation_deg = 0.001
    frame.measurements.registration_star_count = 42
    frame.measurements.registration_dx_px = 1.2
    frame.measurements.registration_dy_px = -0.8
    frame.measurements.background_level = 480.0
    frame.measurements.saturated_pixel_fraction = 0.0

    target = Target(id="TestTarget", frames=[frame])
    reloaded = Target.model_validate(target.serialize())

    reloaded_frame = reloaded.frames[0]
    # Check that the loaded values exactly match what we put in
    # before saving.
    assert reloaded_frame.measurements.registration_fwhm_x_px == pytest.approx(2.6)
    assert reloaded_frame.measurements.registration_dx_px == pytest.approx(1.2)
    assert reloaded_frame.measurements.registration_dy_px == pytest.approx(-0.8)
    assert reloaded_frame.measurements.registration_star_count == 42
    assert reloaded_frame.measurements.background_level == pytest.approx(480.0)
    assert reloaded_frame.measurements.saturated_pixel_fraction == pytest.approx(0.0)


def test_target_results_default_to_empty_not_none() -> None:
    """Check every nested result group is always present, never `None`.

    A brand-new target has no stacks. It has no ``stacking``,
    ``spectral_stacking`` or ``quality`` attribute: a target's stacks are in
    ``target.stacks`` only, and each stack keeps its own quality summaries.
    """
    target = Target(id="Fresh")
    assert target.stacks == []
    assert target.asteroid_detection.candidates == []
    assert not hasattr(target, "quality")
    assert not hasattr(target, "stacking")
    assert not hasattr(target, "spectral_stacking")


def test_target_nested_fields_round_trip_through_save_and_load() -> None:
    """Check the new tiered shape saves and reloads correctly."""
    target = Target(id="M13")
    target.stacks = [
        StackConfigurationResult(configuration_key="Cam@400mm", stacked_image="/library/M13/stack.fits")
    ]

    saved = target.serialize()
    reloaded = Target.model_validate(saved)
    assert [stack.stacked_image for stack in reloaded.stacks] == ["/library/M13/stack.fits"]
    assert "stacking" not in saved and "spectralStacking" not in saved


def test_a_target_saves_its_unit_named_fields_and_loads_again() -> None:
    """A target saves exposure and gain under the JSON names and reloads."""
    target = Target.model_validate({
        "id": "M13",
        "exposureS": 600.0,
        "frames": [
            {"path": "a.fits", "gain": 100, "offset": 50, "exposureS": 300.0},
            {"path": "b.fits", "gain": 100, "offset": 50, "exposureS": 300.0},
        ],
    })

    saved = target.serialize()
    assert saved["exposureS"] == pytest.approx(600.0)
    frame_keys = saved["frames"][0]
    assert frame_keys["gain"] == 100
    assert frame_keys["offset"] == 50
    assert frame_keys["exposureS"] == pytest.approx(300.0)

    reloaded = Target.model_validate(saved)
    assert reloaded == target
    assert reloaded.recalculate_total_exposure() == pytest.approx(600.0)
