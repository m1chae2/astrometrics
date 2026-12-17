"""Tests for the one airmass rule shared by the pipelines."""

import math

import pytest
from astropy.io import fits

from astrometricslib.foundation.observatory_site import ObservatorySite
from astrometricslib.pipelines.shared.airmass import (
    SOURCE_COMPUTED,
    SOURCE_HEADER_AIRMASS,
    SOURCE_HEADER_ALTITUDE,
    airmass_from_altitude,
    computed_airmass,
    frame_airmass,
    stack_airmass,
)

# The site of the hand-checked cases. A star whose declination equals the
# site's latitude crosses the zenith at its upper culmination, so at that
# moment its airmass is 1.
_SITE = ObservatorySite(latitude_deg=45.68, longitude_deg=-111.04, elevation_m=1500.0)


def test_airmass_at_30_degrees_matches_a_hand_calculation() -> None:
    """Pickering's formula at 30 degrees gives 1.9932, not the flat-air 2.0.

    By hand: 244 / (165 + 47 * 30**1.1) = 0.11365 degrees, so the angle is
    30.11365 degrees, whose sine is 0.50172, and 1 / 0.50172 = 1.9932.
    """
    assert airmass_from_altitude(30.0) == pytest.approx(1.9932, abs=5e-4)


def test_airmass_at_the_zenith_is_one_and_at_the_horizon_is_finite() -> None:
    """The zenith gives 1, the horizon about 38, not infinity."""
    assert airmass_from_altitude(90.0) == pytest.approx(1.0, abs=1e-4)
    assert airmass_from_altitude(0.01) == pytest.approx(38.0, abs=1.0)


@pytest.mark.parametrize("altitude_deg", [0.0, -5.0, math.nan, math.inf, 91.0])
def test_no_airmass_at_or_below_the_horizon_or_for_a_bad_altitude(altitude_deg: float) -> None:
    """An altitude that is not above the horizon gives `None`."""
    assert airmass_from_altitude(altitude_deg) is None


def _zenith_header(**extra: object) -> fits.Header:
    """Build a header for a star near the zenith of the test site.

    Returns
    -------
    header : `astropy.io.fits.Header`
        A header whose position, time and site put the star within a degree
        of the zenith: the right ascension is the local sidereal time at the
        mid-exposure time, and the declination is the site's latitude.
    """
    from astropy import units
    from astropy.time import Time

    middle = Time("2026-10-01T05:00:30", scale="utc")
    sidereal = middle.sidereal_time("apparent", longitude=_SITE.longitude_deg * units.deg)
    header = fits.Header()
    header["DATE-OBS"] = "2026-10-01T05:00:00"
    header["EXPTIME"] = 60.0
    header["CRVAL1"] = sidereal.deg
    header["CRVAL2"] = _SITE.latitude_deg
    for key, value in extra.items():
        header[key] = value
    return header


def test_computed_airmass_near_the_zenith_is_one() -> None:
    """A star on the meridian at the site's latitude is at airmass 1."""
    value = computed_airmass(_zenith_header(), _SITE)

    assert value == pytest.approx(1.0, abs=0.01)


def test_the_header_site_wins_over_the_configured_site() -> None:
    """SITELAT and SITELONG say where the frame was taken."""
    elsewhere = ObservatorySite(latitude_deg=-30.0, longitude_deg=20.0)
    header = _zenith_header(SITELAT=_SITE.latitude_deg, SITELONG=_SITE.longitude_deg)

    assert computed_airmass(header, elsewhere) == pytest.approx(1.0, abs=0.01)


@pytest.mark.parametrize("missing", ["CRVAL1", "DATE-OBS", "EXPTIME"])
def test_no_computed_airmass_when_an_input_is_missing(missing: str) -> None:
    """A missing position or time gives `None`, never 1.0."""
    header = _zenith_header()
    del header[missing]

    assert computed_airmass(header, _SITE) is None


def test_no_computed_airmass_without_a_site() -> None:
    """With no site in the header and none configured the answer is `None`."""
    assert computed_airmass(_zenith_header(), None) is None


def test_frame_airmass_falls_back_to_the_header_and_says_so() -> None:
    """With no site the header's own card is used, and the source is named."""
    header = fits.Header()
    header["AIRMASS"] = 1.35

    result = frame_airmass(header, None)

    assert result is not None
    assert result.airmass == pytest.approx(1.35)
    assert result.source == SOURCE_HEADER_AIRMASS


def test_frame_airmass_falls_back_to_a_header_altitude() -> None:
    """An altitude card goes through the same formula."""
    header = fits.Header()
    header["ALTITUDE"] = 30.0

    result = frame_airmass(header, None)

    assert result is not None
    assert result.airmass == pytest.approx(airmass_from_altitude(30.0))
    assert result.source == SOURCE_HEADER_ALTITUDE


def test_frame_airmass_prefers_the_computed_value() -> None:
    """Position, time and site beat a header card."""
    result = frame_airmass(_zenith_header(AIRMASS=2.5), _SITE)

    assert result is not None
    assert result.source == SOURCE_COMPUTED
    assert result.airmass == pytest.approx(1.0, abs=0.01)


def test_frame_airmass_is_none_when_nothing_is_known() -> None:
    """An empty header gives `None`, not 1.0."""
    assert frame_airmass(fits.Header(), None) is None
    bad = fits.Header()
    bad["AIRMASS"] = 0.5
    assert frame_airmass(bad, None) is None


def test_stack_airmass_is_the_weighted_mean() -> None:
    """Weights 1 and 3 on airmasses 1.0 and 2.0 give 1.75."""
    assert stack_airmass([1.0, 2.0], [1.0, 3.0]) == pytest.approx(1.75)


def test_stack_airmass_leaves_out_frames_without_one() -> None:
    """A frame with no airmass or no weight does not count."""
    assert stack_airmass([1.0, None, 3.0, 9.0], [1.0, 5.0, 1.0, 0.0]) == pytest.approx(2.0)


def test_stack_airmass_is_none_when_no_frame_has_one() -> None:
    """All frames unknown gives `None`."""
    assert stack_airmass([None, None], [1.0, 1.0]) is None
    assert stack_airmass([], []) is None


def test_stack_airmass_rejects_mismatched_lengths() -> None:
    """Airmasses and weights must pair up."""
    with pytest.raises(ValueError, match="weights"):
        stack_airmass([1.0], [1.0, 2.0])
