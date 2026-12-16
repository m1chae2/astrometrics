"""Purpose: Test that merging sessions keeps flux errors and BJD_TDB times.

Description: A star seen on two nights gets one light curve made by
`_merge_light_curves`. The per-measurement errors and BJD_TDB times must be
joined and sorted the same way as the fluxes. A value that only one night
has stays NaN for the other night's points, so the errors of the merged
curve are not usable as a whole (`usable_errors` gives `None` and the
searches estimate the scatter from the values) and the points without a
time are taken out when the session is finished
(`VariabilityAnalyzer.drop_points_without_time`). The tests also check the
sky position used for the time correction and the merge of the "not judged"
reasons.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.photometry.batch import _field_position_deg, _merge_light_curves
from astrometricslib.pipelines.photometry.pre_processing.observation_times import (
    TIME_BASIS_BJD_TDB,
    TIME_BASIS_BJD_TDB_GEOCENTRIC,
)
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer
from astrometricslib.pipelines.photometry.test.state_helpers import make_curve
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState, usable_errors

FIRST_NIGHT = 0
SECOND_NIGHT = 1


def _night(
    day: int,
    count: int,
    *,
    with_errors: bool = True,
    with_times: bool = True,
    unit_gain: bool = True,
    basis: str = TIME_BASIS_BJD_TDB,
) -> StarRunState:
    """Build one night's star.

    Parameters
    ----------
    day : `int`
        The night, as days after the first night (`FIRST_NIGHT`).
    count : `int`
        The number of frames, a minute apart.
    with_errors : `bool`, optional
        Fill the error arrays. The flux error of frame ``i`` is ``i / 10``
        plus the night's offset, so each value says where it came from.
    with_times : `bool`, optional
        Fill the BJD_TDB times (otherwise they are NaN).
    unit_gain : `bool`, optional
        The value of `errors_assume_unit_gain` when errors are present.
    basis : `str`, optional
        The `time_basis` when times are present.

    Returns
    -------
    state : `StarRunState`
        The night's star.
    """
    offset = day - FIRST_NIGHT
    errors = np.array([offset + 0.1 * minute for minute in range(count)])
    curve = make_curve(
        np.full(count, 1.0 + offset),
        day_offset=float(day),
        minutes=1.0,
        flux=np.full(count, 100.0 + offset),
        flux_err=errors if with_errors else None,
        normalized_err=errors / 100.0 if with_errors else None,
        bjd=with_times,
    )
    return StarRunState(
        star_id="star",
        row=0,
        curve=curve,
        errors_assume_unit_gain=unit_gain if with_errors else None,
        errors_assume_zero_read_noise=True if with_errors else None,
        time_basis=basis if with_times else None,
    )


def test_errors_and_times_are_joined_and_sorted_with_the_fluxes() -> None:
    """The later night goes first; the merge still orders by time."""
    merged = _merge_light_curves(_night(SECOND_NIGHT, 3), _night(FIRST_NIGHT, 4))
    curve = merged.curve

    assert np.all(np.diff(curve.time_utc) >= 0)
    assert curve.flux_err == pytest.approx([0.0, 0.1, 0.2, 0.3, 1.0, 1.1, 1.2])
    assert curve.normalized_err == pytest.approx(curve.flux_err / 100.0)
    assert curve.detrended_err == pytest.approx(curve.normalized_err)
    assert np.all(np.diff(curve.time_bjd) >= 0)
    assert len(curve.time_bjd) == 7
    assert merged.time_basis == TIME_BASIS_BJD_TDB
    assert merged.errors_assume_unit_gain is True


def test_errors_that_only_one_night_has_stay_nan_for_the_other_and_are_not_usable() -> None:
    """Errors from one night cannot be paired with the other night's frames."""
    merged = _merge_light_curves(_night(FIRST_NIGHT, 4), _night(SECOND_NIGHT, 3, with_errors=False))
    curve = merged.curve

    assert len(curve) == 7
    assert curve.flux_err[:4] == pytest.approx([0.0, 0.1, 0.2, 0.3])
    assert np.isnan(curve.flux_err[4:]).all()
    assert np.isnan(curve.normalized_err[4:]).all()
    assert np.isnan(curve.detrended_err[4:]).all()
    assert usable_errors(curve.value_errors()) is None
    # The flags describe the night that has errors.
    assert merged.errors_assume_unit_gain is True


def test_a_merge_of_two_nights_without_errors_has_no_flags() -> None:
    """With no errors anywhere, the error assumptions are unknown."""
    merged = _merge_light_curves(
        _night(FIRST_NIGHT, 3, with_errors=False), _night(SECOND_NIGHT, 3, with_errors=False)
    )

    assert merged.errors_assume_unit_gain is None
    assert merged.errors_assume_zero_read_noise is None


def test_times_that_only_one_night_has_stay_nan_and_the_basis_reads_the_less_exact_one() -> None:
    """A half-filled BJD_TDB column keeps NaN; the basis turns geocentric."""
    merged = _merge_light_curves(_night(FIRST_NIGHT, 4), _night(SECOND_NIGHT, 3, with_times=False))

    assert np.isfinite(merged.curve.time_bjd[:4]).all()
    assert np.isnan(merged.curve.time_bjd[4:]).all()
    assert merged.time_basis == TIME_BASIS_BJD_TDB_GEOCENTRIC


def test_the_points_without_a_time_are_dropped_when_the_session_is_finished() -> None:
    """The merged points that have no BJD_TDB time do not reach the store."""
    merged = _merge_light_curves(_night(FIRST_NIGHT, 4), _night(SECOND_NIGHT, 3, with_times=False))
    analyzer = VariabilityAnalyzer()
    analyzer.states = [merged]

    analyzer.drop_points_without_time()

    assert len(merged.curve) == 4
    assert np.isfinite(merged.curve.time_bjd).all()


def test_two_nights_without_times_have_no_time_basis() -> None:
    """With no BJD_TDB time anywhere, the merged star has no time basis."""
    merged = _merge_light_curves(
        _night(FIRST_NIGHT, 3, with_times=False), _night(SECOND_NIGHT, 3, with_times=False)
    )

    assert merged.time_basis is None


def test_the_merged_flags_are_true_if_either_night_assumed() -> None:
    """A night with a known gain does not clear the other's assumption."""
    merged = _merge_light_curves(
        _night(FIRST_NIGHT, 3, unit_gain=False), _night(SECOND_NIGHT, 3, unit_gain=True)
    )

    assert merged.errors_assume_unit_gain is True


def test_nights_with_different_time_bases_merge_to_the_less_exact_one() -> None:
    """A site-corrected night merged with a geocentric one reads geocentric."""
    merged = _merge_light_curves(
        _night(FIRST_NIGHT, 3), _night(SECOND_NIGHT, 3, basis=TIME_BASIS_BJD_TDB_GEOCENTRIC)
    )

    assert merged.time_basis == TIME_BASIS_BJD_TDB_GEOCENTRIC
    assert (
        _merge_light_curves(_night(FIRST_NIGHT, 3), _night(SECOND_NIGHT, 3)).time_basis == TIME_BASIS_BJD_TDB
    )


class _FakeTarget:
    """A stand-in target with a right ascension and declination."""

    def __init__(self, ra: str, dec: str) -> None:
        """Store the coordinates.

        Parameters
        ----------
        ra, dec : `str`
            The target's right ascension and declination.
        """
        self.ra = ra
        self.dec = dec


def test_the_field_position_is_the_targets_own_position_when_it_has_one() -> None:
    """A target at 16h41m +36d28m gives about (250.25, 36.47) degrees."""
    position = _field_position_deg(_FakeTarget("16h 41m 00s", "+36d 28m 00s"), None)

    assert position == pytest.approx((250.25, 36.4667), abs=1e-3)


def test_the_field_position_falls_back_to_the_reference_sky_map_then_to_none() -> None:
    """With the placeholder position, the reference sky map gives it."""
    from astropy.wcs import WCS

    wcs = WCS(naxis=2)
    wcs.wcs.crval = [83.8, -5.4]
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]

    placeholder = _FakeTarget("0h 0m 0s", "0d 0m 0s")

    assert _field_position_deg(placeholder, wcs) == pytest.approx((83.8, -5.4))
    assert _field_position_deg(placeholder, None) is None
    assert _field_position_deg(None, None) is None


def test_merging_sessions_keeps_the_not_judged_reasons() -> None:
    """A reason from either session, or both once each, survives the merge."""

    def night(day: int, reason: str | None) -> StarRunState:
        """Build a three-point night with a "not judged" reason.

        Parameters
        ----------
        day : `int`
            The night, as days after the first night.
        reason : `str` or `None`
            The reason the night was not judged.

        Returns
        -------
        state : `StarRunState`
            The night's star (new every call, because a merge changes the
            first star it is given).
        """
        state = _night(day, 3)
        state.not_judged_reason = reason
        return state

    saturated = "saturated in most frames"
    assert _merge_light_curves(night(0, saturated), night(1, None)).not_judged_reason == saturated
    assert _merge_light_curves(night(1, None), night(0, saturated)).not_judged_reason == saturated
    merged = _merge_light_curves(night(0, saturated), night(1, "near the edge"))
    assert merged.not_judged_reason == "saturated in most frames; near the edge"
    assert _merge_light_curves(night(0, saturated), night(1, saturated)).not_judged_reason == saturated
    assert _merge_light_curves(night(0, None), night(1, None)).not_judged_reason is None
