"""Purpose: Unit tests for the feature detector's depth bounds.

Description: A dip's depth is a fraction of the continuum, so it lies between 0
and 1. These tests check that a depth outside that range (the H-alpha
"detection" at depth 6.2 on HD 345471 came from a bump measured against a low
fitted continuum), or one that sits on the bound, is flagged and gets the
not-measurable verdict; that a dip deeper than any reference line can be is
flagged; and that a measured zero point narrows the center search. All spectra
are synthetic.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    CENTER_SEARCH_TOLERANCE_ANGSTROM,
    FLAG_CONTINUUM_NOT_SIGNIFICANT,
    FLAG_DEEPER_THAN_ANY_TEMPLATE,
    FLAG_DEPTH_ON_BOUND,
    FLAG_DEPTH_OUTSIDE_RANGE,
    TITANIUM_OXIDE_BAND_HEADS_ANGSTROM,
    VERDICT_DETECTED,
    VERDICT_NOT_MEASURABLE,
    VERDICT_POSSIBLE,
    _control_centers,
    _depth_bound_flags,
    center_search_tolerance_angstrom,
    deepest_template_depths,
    detect_named_features,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
    _emission_windows,
    _shows_emission,
)

WAVELENGTH = np.arange(3500.0, 8000.0, 5.0)


def _spectrum(
    center: float, depth: float, half_width: float, noise_fraction: float = 0.004, seed: int = 1
) -> np.ndarray:
    """Build a flat continuum of 1000 with one box dip (or bump if negative).

    Returns
    -------
    intensity : `numpy.ndarray`
        The brightness on `WAVELENGTH`.
    """
    intensity = np.full_like(WAVELENGTH, 1000.0)
    intensity = np.where(np.abs(WAVELENGTH - center) <= half_width, intensity * (1.0 - depth), intensity)
    return intensity * (1.0 + np.random.default_rng(seed).normal(0.0, noise_fraction, WAVELENGTH.size))


def _entry(features: list[dict[str, object]], name_part: str) -> dict[str, object]:
    """Pick the entry whose feature name contains `name_part`.

    Returns
    -------
    entry : `dict`
        The matching entry.
    """
    return next(entry for entry in features if name_part in str(entry["feature"]))


def test_a_bump_over_a_continuum_lost_in_noise_is_not_measurable() -> None:
    """The depth-6.2 H-alpha path: a bump over a near-zero continuum.

    A bump is measured as a fraction of the fitted continuum. When that
    continuum is no more than a few of its own errors above zero, the
    fraction (here 6.2) means nothing, so the feature is not measurable.
    """
    rng = np.random.default_rng(5)
    intensity = 1.0 + rng.normal(0.0, 0.5, WAVELENGTH.size)
    intensity = intensity + 6.2 * (np.abs(WAVELENGTH - 6563.0) <= 25.0)

    entry = _entry(detect_named_features(WAVELENGTH, intensity), "H-alpha")

    assert entry["verdict"] == VERDICT_NOT_MEASURABLE
    assert FLAG_CONTINUUM_NOT_SIGNIFICANT in entry["flags"]  # type: ignore[operator]


def test_a_strong_emission_line_over_a_good_continuum_is_still_detected() -> None:
    """Height 3 over a well-measured continuum is detected and unflagged.

    Its window is left out of the classification, and it can earn the "e".
    """
    intensity = _spectrum(6563.0, -3.0, 25.0)

    features = detect_named_features(WAVELENGTH, intensity)
    entry = _entry(features, "H-alpha")

    assert entry["kind"] == "emission"
    assert float(entry["depth"]) == pytest.approx(3.0, abs=0.5)  # type: ignore[arg-type]
    assert entry["verdict"] == VERDICT_DETECTED
    assert entry["flags"] == []
    windows, names = _emission_windows(features, 45.0)
    assert len(windows) == 1
    assert windows[0][0] < 6563.0 < windows[0][1]
    assert names == ["H-alpha"]
    assert _shows_emission(features) is True


def test_a_dip_that_takes_all_the_light_sits_on_the_bound() -> None:
    """A core with no light at all has depth 1: flagged, not measurable."""
    intensity = _spectrum(6563.0, 1.0, 60.0)

    entry = _entry(detect_named_features(WAVELENGTH, intensity), "H-alpha")

    assert float(entry["depth"]) == pytest.approx(1.0)  # type: ignore[arg-type]
    assert FLAG_DEPTH_ON_BOUND in entry["flags"]  # type: ignore[operator]
    assert entry["verdict"] == VERDICT_NOT_MEASURABLE


def test_a_depth_inside_the_bounds_is_not_flagged_and_keeps_its_verdict() -> None:
    """A 15% dip is a detection with no flag."""
    intensity = _spectrum(6563.0, 0.15, 25.0)

    entry = _entry(detect_named_features(WAVELENGTH, intensity), "H-alpha")

    assert entry["verdict"] == VERDICT_DETECTED
    assert 0.0 < float(entry["depth"]) < 1.0  # type: ignore[arg-type]
    assert entry["flags"] == []


def test_the_bound_flags_only_flag_what_was_claimed() -> None:
    """A negative depth is an absent line, flagged only when reported."""
    assert _depth_bound_flags(6.2, VERDICT_DETECTED) == [FLAG_DEPTH_OUTSIDE_RANGE]
    assert _depth_bound_flags(1.0, VERDICT_DETECTED) == [FLAG_DEPTH_ON_BOUND]
    assert _depth_bound_flags(0.3, VERDICT_DETECTED) == []
    assert _depth_bound_flags(-0.02, "not_detected") == []
    assert _depth_bound_flags(-0.02, VERDICT_POSSIBLE) == [FLAG_DEPTH_OUTSIDE_RANGE]
    assert _depth_bound_flags(6.2, VERDICT_DETECTED, "emission") == []


def test_a_dip_deeper_than_any_reference_line_is_flagged_but_keeps_its_verdict() -> None:
    """A 75% box dip at H-beta is deeper than any bundled star shows it."""
    deepest = deepest_template_depths(45.0)["Hydrogen Balmer series (H-beta)"]
    assert deepest < 0.7
    intensity = _spectrum(4861.0, 0.75, 25.0, noise_fraction=0.002)

    entry = _entry(detect_named_features(WAVELENGTH, intensity, resolution_element_angstrom=45.0), "H-beta")

    assert float(entry["depth"]) - float(entry["depth_uncertainty"]) > deepest  # type: ignore[arg-type]
    assert FLAG_DEEPER_THAN_ANY_TEMPLATE in entry["flags"]  # type: ignore[operator]
    assert entry["verdict"] == VERDICT_DETECTED


def test_a_dip_a_real_star_can_show_is_not_flagged_as_too_deep() -> None:
    """A 12% H-beta dip is well inside what the references show."""
    intensity = _spectrum(4861.0, 0.12, 25.0, noise_fraction=0.002)

    entry = _entry(detect_named_features(WAVELENGTH, intensity, resolution_element_angstrom=45.0), "H-beta")

    assert FLAG_DEEPER_THAN_ANY_TEMPLATE not in entry["flags"]  # type: ignore[operator]


def test_the_deepest_template_depth_is_kept_for_the_same_resolution() -> None:
    """The second call with the same resolution returns the stored answer."""
    first = deepest_template_depths(47.0)

    assert deepest_template_depths(47.0) is first
    assert all(0.0 <= depth <= 1.0 for depth in first.values())


def test_no_control_position_lies_on_a_titanium_oxide_band_head() -> None:
    """The bands are no lines to test, but their heads are not line-free."""
    centers = _control_centers(WAVELENGTH, 25.0, 30.0, 45.0)

    assert centers.size > 0
    for head in TITANIUM_OXIDE_BAND_HEADS_ANGSTROM:
        assert np.abs(centers - head).min() > 30.0 + 25.0


def test_the_search_keeps_today_s_width_with_no_zero_point() -> None:
    """Without an applied zero point the search stays as wide as before."""
    tolerance = center_search_tolerance_angstrom(WAVELENGTH, None)

    assert tolerance == pytest.approx(CENTER_SEARCH_TOLERANCE_ANGSTROM.reference_value)


def test_the_search_narrows_to_three_zero_point_uncertainties() -> None:
    """A zero point good to 5 A gives a 15 A search, never wider."""
    assert center_search_tolerance_angstrom(WAVELENGTH, 5.0) == pytest.approx(15.0)
    assert center_search_tolerance_angstrom(WAVELENGTH, 100.0) == pytest.approx(
        CENTER_SEARCH_TOLERANCE_ANGSTROM.reference_value
    )
    # Never narrower than one candidate step (5 A here).
    assert center_search_tolerance_angstrom(WAVELENGTH, 0.1) == pytest.approx(5.0)


def test_a_narrowed_search_finds_a_line_that_sits_where_the_zero_point_says() -> None:
    """A dip at its rest wavelength is still found by a narrow search."""
    intensity = _spectrum(6563.0, 0.3, 25.0)

    entry = _entry(
        detect_named_features(WAVELENGTH, intensity, zero_point_uncertainty_angstrom=4.0), "H-alpha"
    )

    assert entry["verdict"] == VERDICT_DETECTED
    assert abs(float(entry["measured_wavelength_angstrom"]) - 6563.0) <= 12.0  # type: ignore[arg-type]
