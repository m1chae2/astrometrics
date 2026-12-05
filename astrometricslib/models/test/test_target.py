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
    TargetQualitySummaries,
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


def test_a_frame_stored_with_old_flat_measurement_fields_still_loads() -> None:
    """Check the pre-`FrameMeasurements` flat shape migrates on load."""
    old_shaped = {
        "path": "frame.fits",
        "backgroundLevel": 480.0,
        "registrationFwhmXPx": 2.6,
        "registrationDxPx": 1.2,
    }
    frame = FrameRecord.model_validate(old_shaped)
    assert frame.measurements.background_level == pytest.approx(480.0)
    assert frame.measurements.registration_fwhm_x_px == pytest.approx(2.6)
    assert frame.measurements.registration_dx_px == pytest.approx(1.2)


def test_a_frame_stored_with_the_removed_registration_fields_still_loads() -> None:
    """Check old rows holding the two removed registration fields load.

    The fields `registrationFwhmYPx` and `registrationRmse` no longer exist.
    A stored row that still has them, nested or in the old flat layout, must
    load with the kept values intact and the removed ones ignored.
    """
    nested = FrameRecord.model_validate({
        "path": "frame.fits",
        "measurements": {
            "backgroundLevel": 480.0,
            "registrationFwhmXPx": 2.6,
            "registrationFwhmYPx": 3.0,
            "registrationRmse": 0.02,
        },
    })
    assert nested.measurements.registration_fwhm_x_px == pytest.approx(2.6)
    assert not hasattr(nested.measurements, "registration_rmse")
    assert "registrationRmse" not in nested.measurements.model_dump(by_alias=True)

    flat = FrameRecord.model_validate({
        "path": "frame.fits",
        "backgroundLevel": 480.0,
        "registrationFwhmXPx": 2.6,
        "registrationFwhmYPx": 3.0,
        "registrationRmse": 0.02,
    })
    assert flat.measurements.background_level == pytest.approx(480.0)
    assert flat.measurements.registration_fwhm_x_px == pytest.approx(2.6)
    assert not hasattr(flat.measurements, "registration_fwhm_y_px")
    dumped = flat.model_dump(by_alias=True)
    assert "registrationRmse" not in dumped
    assert "registrationFwhmYPx" not in dumped


def test_a_frame_with_no_old_measurement_fields_gets_an_empty_measurements() -> None:
    """Check a plain frame with no flat or nested measurements still works."""
    frame = FrameRecord.model_validate({"path": "frame.fits"})
    assert frame.measurements.background_level is None


def test_target_results_default_to_empty_not_none() -> None:
    """Check every nested result group is always present, never `None`.

    A brand-new target has no stacks, and its quality summaries are `None`.
    It has no ``stacking`` or ``spectral_stacking`` attribute: a target's
    stacks are in ``target.stacks`` only.
    """
    target = Target(id="Fresh")
    assert target.stacks == []
    assert target.asteroid_detection.candidates == []
    assert target.quality.photometry is None
    assert not hasattr(target, "stacking")
    assert not hasattr(target, "spectral_stacking")
    assert set(TargetQualitySummaries.model_fields) == {"photometry"}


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
    assert "isPreferred" not in saved["stacks"][0]


def test_a_target_stored_with_old_flat_stacking_fields_still_loads() -> None:
    """Check a target from before the tiered reorganization loads.

    Old rows have `stackedImage`/`stackedSpectralTarget`
    as top-level siblings of `id`, not nested under `stacking`. The old main
    stack is gone, so these keys are dropped. The stacks the row lists in
    ``stacksByConfiguration`` are kept.
    """
    old_shaped = {
        "id": "M13",
        "stackedImage": "/library/M13/stack.fits",
        "stackedSpectralTarget": "/library/M13/spec.fits",
        "stacksByConfiguration": {"Cam@400mm": {"stackedImage": "/library/M13/stack.fits"}},
    }
    target = Target.model_validate(old_shaped)
    assert [(stack.configuration_key, stack.stacked_image) for stack in target.stacks] == [
        ("Cam@400mm", "/library/M13/stack.fits")
    ]
    assert not hasattr(target, "stacking")


def test_a_target_stored_with_old_flat_quality_summary_fields_still_loads() -> None:
    """Check an old flat astrometry summary loads and is dropped."""
    old_shaped = {
        "id": "M13",
        "astrometryQualitySummary": {"pipelineName": "astrometry", "targetId": "M13"},
        "photometryQualitySummary": None,
    }
    target = Target.model_validate(old_shaped)
    assert target.quality.photometry is None
    assert "astrometry" not in target.serialize()["quality"]


def test_a_record_with_every_removed_key_loads_and_drops_them() -> None:
    """A saved target holding the removed fields loads without them.

    The old record kept the main stack (``stacking``, ``spectralStacking``),
    the target-level astrometry and spectroscopy summaries
    (``quality.astrometry``, ``quality.spectroscopy``), and ``isPreferred``
    and ``madeAt`` on each stack entry. Their summaries were moved onto the
    stacks, so they are dropped when the record loads and are not written
    again.
    """
    old_record = {
        "id": "M13",
        "stacking": {
            "stackedImage": "/a.fits",
            "qualitySummary": {"pipelineName": "stacking"},
            "stacks": [
                {
                    "configurationKey": "Cam@400mm",
                    "stackedImage": "/a.fits",
                    "isPreferred": True,
                    "madeAt": "2026-10-01T00:00:00+00:00",
                }
            ],
        },
        "spectralStacking": {"stackedImage": "/spec.fits", "qualitySummary": {"pipelineName": "stacking"}},
        "quality": {
            "astrometry": {"pipelineName": "astrometry"},
            "spectroscopy": {"pipelineName": "spectroscopy"},
            "photometry": None,
        },
    }
    target = Target.model_validate(old_record)
    assert [stack.stacked_image for stack in target.stacks] == ["/a.fits"]
    saved = target.serialize()
    assert not {"stacking", "spectralStacking"} & saved.keys()
    assert not {"astrometry", "spectroscopy"} & saved["quality"].keys()
    assert not {"isPreferred", "madeAt"} & saved["stacks"][0].keys()
    assert Target.model_validate(saved) == target


def test_a_snake_case_record_with_removed_keys_loads() -> None:
    """The removed keys are dropped in their snake_case spelling too."""
    target = Target.model_validate({
        "id": "M13",
        "spectral_stacking": {"stacked_image": "/spec.fits"},
        "quality": {"astrometry": None, "spectroscopy": None},
        "stacks": [{"configuration_key": "k", "stacked_image": "/a.fits", "is_preferred": True}],
    })
    assert [stack.stacked_image for stack in target.stacks] == ["/a.fits"]


def test_a_record_with_a_spectroscopy_variation_summary_loads_without_it() -> None:
    """An old record's spectroscopy variation summary is dropped on load.

    Both spellings, ``spectroscopyVariation`` and ``spectroscopy_variation``,
    are left out, and the photometry entry beside them still loads.
    """
    for key in ("spectroscopyVariation", "spectroscopy_variation"):
        target = Target.model_validate({
            "id": "M13",
            "quality": {key: {"pipelineName": "spectroscopy"}, "photometry": None},
        })
        assert not hasattr(target.quality, "spectroscopy_variation")
        assert target.quality.photometry is None
        saved = target.serialize()
        assert not {"spectroscopyVariation", "spectroscopy_variation"} & saved["quality"].keys()


def test_a_target_stored_with_old_flat_asteroid_fields_still_loads() -> None:
    """Check old `asteroidCandidates`/`asteroidDetectionQualitySummary`."""
    old_shaped = {"id": "M13", "asteroidCandidates": []}
    target = Target.model_validate(old_shaped)
    assert target.asteroid_detection.candidates == []


def test_a_target_already_in_the_new_shape_is_left_alone() -> None:
    """Check a target that already has its stacks is not changed on load."""
    new_shaped = {"id": "M13", "stacks": [{"configurationKey": "k", "stackedImage": "/a.fits"}]}
    target = Target.model_validate(new_shaped)
    assert [stack.stacked_image for stack in target.stacks] == ["/a.fits"]


def test_a_frame_stored_before_the_unit_name_rename_loads_with_numbers() -> None:
    """Check an old frame's text settings read as numbers."""
    old_frame = {
        "path": "/library/M13/light_001.fits",
        "iso": "800.0",
        "offset": "10",
        "exposure": "300",
        "altitudeDegrees": 61.5,
        "azimuthDegrees": 180.25,
    }
    frame = FrameRecord.model_validate(old_frame)
    assert frame.gain == 800
    assert frame.offset == 10
    assert frame.exposure_s == pytest.approx(300.0)
    assert frame.altitude_deg == pytest.approx(61.5)
    assert frame.azimuth_deg == pytest.approx(180.25)


def test_a_frame_whose_old_text_holds_no_number_keeps_a_stand_in() -> None:
    """Check text such as "Auto" gives an unknown gain and the stand-ins."""
    frame = FrameRecord.model_validate({"path": "a.fits", "iso": "Auto", "offset": "", "exposure": ""})
    assert frame.gain is None
    assert frame.offset == 0
    assert frame.exposure_s == pytest.approx(1.0)


def test_a_target_stored_before_the_rename_saves_under_the_new_names() -> None:
    """Check an old target loads, saves the new keys and loads again."""
    old_target = {
        "id": "M13",
        "exposureTime": 600.0,
        "frames": [
            {"path": "a.fits", "iso": "100", "offset": "50", "exposure": "300.0"},
            {"path": "b.fits", "iso": "100", "offset": "50", "exposure": "300.0"},
        ],
    }
    target = Target.model_validate(old_target)
    assert target.exposure_s == pytest.approx(600.0)

    saved = target.serialize()
    assert saved["exposureS"] == pytest.approx(600.0)
    assert "exposureTime" not in saved
    frame_keys = saved["frames"][0]
    assert frame_keys["gain"] == 100
    assert frame_keys["offset"] == 50
    assert frame_keys["exposureS"] == pytest.approx(300.0)
    assert not {"iso", "exposure", "altitudeDegrees", "azimuthDegrees"} & set(frame_keys)

    reloaded = Target.model_validate(saved)
    assert reloaded == target
    assert reloaded.recalculate_total_exposure() == pytest.approx(600.0)


def test_an_old_record_with_a_processed_image_key_loads_without_it() -> None:
    """The dropped ``processedImage`` key is ignored and not saved again."""
    nested = Target.model_validate({
        "id": "M13",
        "stacking": {"stackedImage": "/a.fits", "processedImage": "/a.png"},
    })
    assert "processedImage" not in str(nested.serialize())
