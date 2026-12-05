"""Tests for the whole asteroid-finding pipeline.

We create some fake photos with a dot moving across them in a straight
line, and make sure the pipeline correctly finds it from start to finish.
"""

from pathlib import Path

import astropy.units as u
import numpy as np
import pytest
from astropy.io import fits
from astropy.modeling.models import Gaussian2D
from astropy.table import QTable
from pytest_mock import MockerFixture

from astrometricslib.foundation.errors import ConflictError
from astrometricslib.models.moving_object import CascadeStage
from astrometricslib.models.moving_object_config import MovingObjectConfig
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target
from astrometricslib.pipelines.asteroid_detection.pipeline import (
    AsteroidDetectionPipeline,
)

_STAR_PIXEL_POSITIONS = [(20.0, 20.0), (25.0, 23.0), (30.0, 26.0), (35.0, 29.0)]
_FRAME_TIMESTAMPS = [0.0, 600.0, 1200.0, 1800.0]


def _write_frame_fits(
    path,  # ruff: ignore[missing-type-function-argument]
    star_pixel_xy,  # ruff: ignore[missing-type-function-argument]
    right_ascension_deg=150.0,  # ruff: ignore[missing-type-function-argument]
    declination_deg=0.0,  # ruff: ignore[missing-type-function-argument]
    include_radec=True,  # ruff: ignore[missing-type-function-argument]
) -> None:
    """Create a fake, tiny photo with one dot in it."""
    rng = np.random.default_rng(0)
    data = rng.normal(100.0, 5.0, (64, 64)).astype(np.float32)
    yy, xx = np.mgrid[0:64, 0:64]
    data += Gaussian2D(5000.0, star_pixel_xy[0], star_pixel_xy[1], 2.0, 2.0)(xx, yy)
    header = fits.Header()
    if include_radec:
        header["RA"] = right_ascension_deg
        header["DEC"] = declination_deg
    fits.PrimaryHDU(data.astype(np.float32), header=header).writeto(path, overwrite=True)


def _write_stack_fits(path) -> None:  # ruff: ignore[missing-type-function-argument]
    """Create a fake stacked image with map coordinates."""
    header = fits.Header()
    header["NAXIS1"] = 64
    header["NAXIS2"] = 64
    header["CTYPE1"] = "RA---TAN"
    header["CTYPE2"] = "DEC--TAN"
    header["CRVAL1"] = 150.0
    header["CRVAL2"] = 0.0
    header["CRPIX1"] = 32.0
    header["CRPIX2"] = 32.0
    header["CD1_1"] = -0.0005
    header["CD1_2"] = 0.0
    header["CD2_1"] = 0.0
    header["CD2_2"] = 0.0005
    header["CUNIT1"] = "deg"
    header["CUNIT2"] = "deg"
    fits.PrimaryHDU(np.zeros((64, 64), dtype=np.float32), header=header).writeto(path, overwrite=True)


def _build_moving_target(tmp_path: Path, include_radec=True) -> Target:  # ruff: ignore[missing-type-function-argument]
    """Create a fake target with 4 photos showing a dot in a straight line.

    Returns
    -------
    Target
        Our fake target ready for testing.
    """
    frames = []
    zipped_frames = zip(_STAR_PIXEL_POSITIONS, _FRAME_TIMESTAMPS, strict=False)
    for index, (star_pixel, timestamp) in enumerate(zipped_frames):
        frame_path = tmp_path / f"frame{index}.fits"
        _write_frame_fits(frame_path, star_pixel, include_radec=include_radec)
        frames.append(FrameRecord(path=str(frame_path), timestamp=timestamp))

    stack_path = tmp_path / "stack.fits"
    _write_stack_fits(stack_path)

    target = Target(id="TestAsteroidTarget", frames=frames)
    target.stacks.append(StackConfigurationResult(configuration_key="main", stacked_image=str(stack_path)))
    return target


def _light_frames(target):  # ruff: ignore[missing-return-type-private-function, missing-type-function-argument]
    """Build the frame pairs `AsteroidDetectionPipeline.process` expects.

    Returns
    -------
    frames : `list` [`tuple` [`str`, `float`]]
        Each light frame's `(path, timestamp)`.
    """
    return [
        (frame.path, frame.timestamp)
        for frame in target.frames
        if frame.role == "LIGHT" and frame.timestamp is not None
    ]


def test_process_raises_when_target_has_no_stacked_image() -> None:
    """Test that we stop and complain if the target hasn't been stacked yet."""
    target = Target(id="NoStackTarget", frames=[])
    pipeline = AsteroidDetectionPipeline(MovingObjectConfig())
    with pytest.raises(ConflictError, match="stacked_image"):
        pipeline.process(target.id, "", _light_frames(target))


def test_process_confirms_a_moving_source_with_no_ephemeris_match(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Test that we find a moving object even if it's not in the database."""
    mocker.patch("astroquery.imcce.Skybot.cone_search", return_value=None)

    target = _build_moving_target(tmp_path)
    pipeline = AsteroidDetectionPipeline(MovingObjectConfig())

    candidates = pipeline.process(target.id, target.stacks[0].stacked_image, _light_frames(target))

    assert len(candidates) == 1
    assert candidates[0].cascade_stage == CascadeStage.RATE_LINEARITY_CONFIRMED
    assert candidates[0].track is not None
    assert candidates[0].track.total_rate_arcsec_per_hour == pytest.approx(62.98, rel=0.01)
    assert pipeline.last_run_metrics["frames_with_wcs_estimate"] == 4
    assert pipeline.last_run_metrics["frames_excluded_missing_pointing_metadata"] == 0
    assert pipeline.last_run_metrics["candidates_rate_linearity_confirmed"] == 1
    assert pipeline.last_run_metrics["candidates_ephemeris_matched"] == 0
    for detection in candidates[0].frame_detections:
        assert detection.brightness is not None
        assert detection.brightness > 0
        assert detection.picture_brightness_level is not None
        assert detection.picture_brightness_level > 0


def test_process_matches_a_moving_source_against_a_known_body(tmp_path: Path, mocker: MockerFixture) -> None:
    """Test that we match a moving object to an asteroid in the database.

    The fake service moves the known asteroid along with the dot, the way
    the real one gives a different position for each moment asked about.
    """

    def moving_asteroid(coordinate: object, radius: object, epoch: object, **keywords: object) -> QTable:
        """Place a known asteroid on the dot's path at the asked moment.

        Returns
        -------
        table : `astropy.table.QTable`
            One asteroid, 2 arcsec off the dot's true position.
        """
        hours = float(epoch.unix) / 3600.0
        return QTable({
            "Number": [-1],
            "Name": ["2003 XY99"],
            "RA": [150.006 - 54.0 * hours / 3600.0 + 2.0 / 3600.0] * u.deg,
            "DEC": [-0.006 + 32.4 * hours / 3600.0] * u.deg,
            "V": [15.0],
            "RA_rate": [-54.0] * (u.arcsec / u.hour),
            "DEC_rate": [32.0] * (u.arcsec / u.hour),
        })

    mocker.patch("astroquery.imcce.Skybot.cone_search", side_effect=moving_asteroid)

    target = _build_moving_target(tmp_path)
    pipeline = AsteroidDetectionPipeline(MovingObjectConfig())

    candidates = pipeline.process(target.id, target.stacks[0].stacked_image, _light_frames(target))

    assert len(candidates) == 1
    assert candidates[0].cascade_stage == CascadeStage.EPHEMERIS_MATCHED
    assert candidates[0].ephemeris_match is not None
    assert candidates[0].ephemeris_match.designation == "2003 XY99"
    assert candidates[0].ephemeris_match.first_detection_separation_arcsec is not None
    assert candidates[0].ephemeris_match.last_detection_separation_arcsec is not None
    assert pipeline.last_run_metrics["candidates_ephemeris_matched"] == 1
    assert pipeline.last_run_metrics["ephemeris_queries_attempted"] == 2


def test_process_excludes_frames_missing_pointing_metadata(tmp_path: Path, mocker: MockerFixture) -> None:
    """Test that we safely ignore any photos that are missing location data."""
    mocker.patch("astroquery.imcce.Skybot.cone_search", return_value=None)

    target = _build_moving_target(tmp_path, include_radec=False)
    pipeline = AsteroidDetectionPipeline(MovingObjectConfig())

    candidates = pipeline.process(target.id, target.stacks[0].stacked_image, _light_frames(target))

    assert candidates == []
    assert pipeline.last_run_metrics["frames_with_wcs_estimate"] == 0
    assert pipeline.last_run_metrics["frames_excluded_missing_pointing_metadata"] == 4
