"""Tests for acquisition conditions captured from FITS headers at index time.

These describe the sky and equipment state a frame was taken under. They
were previously discarded, leaving no way to tell "the mount misbehaved"
from "the target was low" when a later analysis flagged a frame.
"""

from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib.models.target import FrameCapture
from astrometricslib.pipelines.shared.frame_scanning import create_frame_record_from_fits


def _write_frame(path, **header_cards) -> str:  # ruff: ignore[missing-type-function-argument, missing-type-kwargs]
    """Write a small FITS frame carrying the given header cards.

    Returns
    -------
    path : `str`
        The path just written.
    """
    header = fits.Header()
    header["EXPTIME"] = 30.0
    for key, value in header_cards.items():
        header[key.replace("_", "-")] = value
    fits.PrimaryHDU(np.zeros((8, 8), dtype=np.float32), header=header).writeto(path)
    return str(path)


def test_captures_pier_side(tmp_path: Path) -> None:
    """Pier side is what separates a meridian flip from a tracking fault."""
    record = create_frame_record_from_fits(_write_frame(tmp_path / "a.fits", PIERSIDE="WEST"))

    assert record.pointing.pier_side == "WEST"


def test_captures_sky_position_and_airmass(tmp_path: Path) -> None:
    """Altitude and airmass explain seeing and background variation."""
    record = create_frame_record_from_fits(
        _write_frame(tmp_path / "a.fits", AIRMASS=1.21, OBJCTALT=55.9, OBJCTAZ=160.8)
    )

    assert record.pointing.airmass == pytest.approx(1.21)
    assert record.pointing.altitude_deg == pytest.approx(55.9)
    assert record.pointing.azimuth_deg == pytest.approx(160.8)


def test_captures_pixel_scale_and_binning(tmp_path: Path) -> None:
    """Pixel scale is what makes a FWHM in pixels comparable across setups."""
    record = create_frame_record_from_fits(_write_frame(tmp_path / "a.fits", SECPIX1=1.915, XBINNING=2))

    assert record.capture.pixel_scale_arcsec == pytest.approx(1.915)
    assert record.capture.binning == 2


def test_falls_back_to_scale_when_secpix_absent(tmp_path: Path) -> None:
    """Different writers spell the same quantity differently."""
    record = create_frame_record_from_fits(_write_frame(tmp_path / "a.fits", SCALE=2.04))

    assert record.capture.pixel_scale_arcsec == pytest.approx(2.04)


def test_captures_cooled_camera_telemetry(tmp_path: Path) -> None:
    """Sensor and focuser telemetry enable focus-drift analysis."""
    record = create_frame_record_from_fits(
        _write_frame(tmp_path / "a.fits", CCD_TEMP=5.6, FOCUSPOS=29936, FOCUSTEM=13.29)
    )

    assert record.capture.sensor_temperature_c == pytest.approx(5.6)
    assert record.capture.focuser_position == 29936
    assert record.capture.focuser_temperature_c == pytest.approx(13.29)


def test_absent_keys_leave_fields_unset(tmp_path: Path) -> None:
    """A DSLR writes no cooling telemetry; that is not an error."""
    record = create_frame_record_from_fits(_write_frame(tmp_path / "a.fits"))

    assert record.capture.sensor_temperature_c is None
    assert record.capture.focuser_position is None
    assert record.pointing.pier_side is None


def test_non_numeric_header_value_does_not_raise(tmp_path: Path) -> None:
    """A malformed value yields None rather than aborting the whole scan."""
    record = create_frame_record_from_fits(_write_frame(tmp_path / "a.fits", AIRMASS="N/A"))

    assert record.pointing.airmass is None
    # The rest of the record must still be populated.
    assert record.capture.exposure_s == pytest.approx(30.0)


def test_refresh_populates_an_already_indexed_frame(tmp_path: Path) -> None:
    """Fields added after a frame was indexed must still reach it.

    scan_target_directory only builds records for files it has not seen,
    so without an explicit refresh a newly added FrameRecord field stays
    None on every existing record forever.
    """
    from astrometricslib.pipelines.shared.frame_scanning import refresh_acquisition_conditions

    path = _write_frame(tmp_path / "a.fits", PIERSIDE="EAST", AIRMASS=1.4)
    record = create_frame_record_from_fits(path)
    # Simulate a record indexed before these fields existed.
    record.pointing.pier_side = None
    record.pointing.airmass = None

    assert refresh_acquisition_conditions(record) is True
    assert record.pointing.pier_side == "EAST"
    assert record.pointing.airmass == pytest.approx(1.4)


def test_refresh_preserves_measured_values(tmp_path: Path) -> None:
    """A header refresh must not discard anything a pipeline measured.

    Registration facts and pixel measurements come from stacking and
    dedicated measurement passes, not the header; re-deriving them would
    cost orders of magnitude more than the ~10ms header read.
    """
    from astrometricslib.pipelines.shared.frame_scanning import refresh_acquisition_conditions

    record = create_frame_record_from_fits(_write_frame(tmp_path / "a.fits", PIERSIDE="WEST"))
    record.quality.sky_level_adu = 4456.0
    record.quality.star_width_px = 2.48
    record.quality._registration_dx_px = 6.32

    refresh_acquisition_conditions(record)

    assert record.quality.sky_level_adu == pytest.approx(4456.0)
    assert record.quality.star_width_px == pytest.approx(2.48)
    assert record.quality._registration_dx_px == pytest.approx(6.32)


def test_refresh_of_a_missing_file_reports_failure(tmp_path: Path) -> None:
    """A deleted frame cannot be refreshed, and says so rather than raising."""
    from astrometricslib.models.target import FrameRecord
    from astrometricslib.pipelines.shared.frame_scanning import refresh_acquisition_conditions

    record = FrameRecord(path=str(tmp_path / "gone.fits"), capture=FrameCapture(exposure_s=30.0))

    assert refresh_acquisition_conditions(record) is False


def test_refresh_replaces_the_stand_in_iso_with_the_header_value(tmp_path: Path) -> None:
    """A stand-in ISO 800 is replaced by the real ISOSPEED on refresh."""
    from astrometricslib.pipelines.shared.frame_scanning import (
        HEADER_FIELDS_VERSION,
        refresh_acquisition_conditions,
    )

    record = create_frame_record_from_fits(_write_frame(tmp_path / "a.fits", ISOSPEED=200.0))
    record.capture.gain = 800
    record._header_fields_version = None

    assert refresh_acquisition_conditions(record) is True
    assert record.capture.gain == 200
    assert record._header_fields_version == HEADER_FIELDS_VERSION


def test_refresh_keeps_the_stored_iso_when_the_header_has_none(tmp_path: Path) -> None:
    """A header with no ISO or gain leaves the stored value alone."""
    from astrometricslib.pipelines.shared.frame_scanning import refresh_acquisition_conditions

    record = create_frame_record_from_fits(_write_frame(tmp_path / "a.fits"))
    record.capture.gain = 400

    assert refresh_acquisition_conditions(record) is True
    assert record.capture.gain == 400


def test_airmass_is_none_when_the_header_gives_nothing(tmp_path: Path) -> None:
    """A frame with nothing to go on records no airmass, not 1.0."""
    record = create_frame_record_from_fits(_write_frame(tmp_path / "a.fits"))

    assert record.pointing.airmass is None


def test_airmass_is_computed_from_position_time_and_site(tmp_path: Path) -> None:
    """A star at the zenith is recorded at airmass 1, not the card's 2.5."""
    from astropy import units
    from astropy.time import Time

    middle = Time("2026-10-01T05:00:30", scale="utc")
    sidereal_deg = middle.sidereal_time("apparent", longitude=-111.04 * units.deg).deg
    record = create_frame_record_from_fits(
        _write_frame(
            tmp_path / "a.fits",
            DATE_OBS="2026-10-01T05:00:00",
            EXPTIME=60.0,
            CRVAL1=sidereal_deg,
            CRVAL2=45.68,
            SITELAT=45.68,
            SITELONG=-111.04,
            AIRMASS=2.5,
        )
    )

    assert record.pointing.airmass == pytest.approx(1.0, abs=0.01)
