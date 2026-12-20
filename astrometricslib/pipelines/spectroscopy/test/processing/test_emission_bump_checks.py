"""Purpose: Verify the checks an emission bump must pass to be a finding.

Description: A star's emission lines come from the feature test's bump search.
These tests pin the checks added on 2026-12-20 after bumps were "detected" on
samples nobody could see, on spikes and at the edge of the search window: a
window that is mostly blank is not measurable, a bump whose center is the end
of the center search is only inconclusive, a spike narrower than a blurred line
is only inconclusive, a bump that is small next to the samples' own errors is
lowered a step, a trail that changes width at a bump is flagged, and the
neighbor-contamination windows are blank before any line test reads the
spectrum.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.processing import spectral_feature_detector
from astrometricslib.pipelines.spectroscopy.processing.assess_processing_quality import (
    assess_processing_quality,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    EMISSION_ONLY_FEATURES,
    FLAG_EMISSION_AT_SEARCH_EDGE,
    FLAG_EMISSION_NOT_SIGNIFICANT_BY_ERRORS,
    FLAG_EMISSION_ON_ABSORPTION_SHOULDER,
    FLAG_EMISSION_ON_NEIGHBOR_LIGHT,
    FLAG_EMISSION_TOO_NARROW,
    FLAG_SAMPLES_BLANKED,
    FLAG_TRAIL_WIDTH_JUMP,
    MINIMUM_EMISSION_WIDTH_RESOLUTION_ELEMENTS,
    VERDICT_DETECTED,
    VERDICT_INCONCLUSIVE,
    VERDICT_NOT_MEASURABLE,
    VERDICT_POSSIBLE,
    bump_error_uncertainty,
    detect_named_features,
    measure_emission_shape,
    trail_width_jump,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum

GRID = np.arange(3500.0, 8000.0, 5.0)


def _hump(
    center: float, height: float, half_width: float = 25.0, noise_fraction: float = 0.005
) -> tuple[np.ndarray, np.ndarray]:
    """Build a flat continuum with one box-shaped bump.

    Returns
    -------
    wavelength_angstrom, intensity : `tuple` [`np.ndarray`, `np.ndarray`]
        The 5 Angstrom grid and the brightness on it.
    """
    intensity = np.full_like(GRID, 1000.0)
    intensity = np.where(np.abs(GRID - center) <= half_width, intensity * (1.0 + height), intensity)
    noise = np.random.default_rng(1).normal(0.0, noise_fraction, GRID.size)
    return GRID, intensity * (1.0 + noise)


def _h_alpha(features: list[dict[str, object]]) -> dict[str, object]:
    """Pick the H-alpha entry.

    Returns
    -------
    entry : `dict`
        The H-alpha feature entry.
    """
    return next(entry for entry in features if "H-alpha" in str(entry["feature"]))


def test_a_window_with_most_samples_blank_is_not_measurable() -> None:
    """A bump in the few samples left of a blanked window is no finding."""
    wavelength, intensity = _hump(6563.0, 0.25)
    assert _h_alpha(detect_named_features(wavelength, intensity))["verdict"] == VERDICT_DETECTED
    intensity[(wavelength >= 6500.0) & (wavelength <= 6630.0)] = np.nan

    entry = _h_alpha(detect_named_features(wavelength, intensity))

    assert entry["verdict"] == VERDICT_NOT_MEASURABLE
    assert entry["flags"] == [FLAG_SAMPLES_BLANKED]


def test_a_window_with_a_small_blank_share_is_still_measured() -> None:
    """A small blank share of the window does not stop the test."""
    wavelength, intensity = _hump(6563.0, 0.25)
    intensity[(wavelength >= 6590.0) & (wavelength <= 6605.0)] = np.nan

    entry = _h_alpha(detect_named_features(wavelength, intensity))

    assert entry["verdict"] == VERDICT_DETECTED


def test_neighbor_contamination_windows_are_blank_before_the_line_tests() -> None:
    """Another star's light over H-alpha leaves no H-alpha finding."""
    wavelength, intensity = _hump(6563.0, 0.25)
    window = {
        "wavelength_low_angstrom": 6500.0,
        "wavelength_high_angstrom": 6630.0,
        "neighbor_flux_ratio": 1.0,
    }

    plain = analyze_spectrum(wavelength, intensity, intensity)
    masked = analyze_spectrum(wavelength, intensity, intensity, possible_neighbor_contamination=[window])

    assert _h_alpha(plain.features)["verdict"] == VERDICT_DETECTED
    entry = _h_alpha(masked.features)
    assert entry["verdict"] == VERDICT_NOT_MEASURABLE
    assert entry["flags"] == [FLAG_SAMPLES_BLANKED]


def test_a_bump_whose_center_is_the_end_of_the_search_is_inconclusive() -> None:
    """A line far from H-alpha only shows its near wing at the search edge."""
    wavelength, intensity = _hump(6515.0, 0.5)

    entry = _h_alpha(detect_named_features(wavelength, intensity))

    assert entry["verdict"] == VERDICT_INCONCLUSIVE
    assert FLAG_EMISSION_AT_SEARCH_EDGE in entry["flags"]  # type: ignore[operator]


def test_a_bump_at_the_rest_wavelength_is_not_at_the_edge() -> None:
    """A bump centered on the line has no edge flag."""
    wavelength, intensity = _hump(6563.0, 0.25)

    entry = _h_alpha(detect_named_features(wavelength, intensity))

    assert FLAG_EMISSION_AT_SEARCH_EDGE not in entry["flags"]  # type: ignore[operator]


def test_a_spike_narrower_than_a_blurred_line_is_inconclusive(monkeypatch: pytest.MonkeyPatch) -> None:
    """A three-sample spike is not a line blurred to the resolution element."""
    wavelength = GRID
    intensity = np.full_like(GRID, 1000.0)
    intensity[np.abs(GRID - 6563.0) <= 5.0] *= 2.0
    intensity = intensity * (1.0 + np.random.default_rng(1).normal(0.0, 0.003, GRID.size))

    entry = _h_alpha(detect_named_features(wavelength, intensity, resolution_element_angstrom=60.0))

    assert entry["verdict"] == VERDICT_INCONCLUSIVE
    assert FLAG_EMISSION_TOO_NARROW in entry["flags"]  # type: ignore[operator]
    monkeypatch.setattr(
        spectral_feature_detector,
        "MINIMUM_EMISSION_WIDTH_RESOLUTION_ELEMENTS",
        MINIMUM_EMISSION_WIDTH_RESOLUTION_ELEMENTS.model_copy(update={"default": 0.0}),
    )
    without_test = _h_alpha(detect_named_features(wavelength, intensity, resolution_element_angstrom=60.0))
    assert without_test["verdict"] == VERDICT_DETECTED


def test_the_measured_width_of_a_box_is_its_width() -> None:
    """A 50 Angstrom box measures about 50 Angstroms at half height."""
    wavelength, intensity = _hump(6563.0, 0.5, noise_fraction=0.0)

    shape = measure_emission_shape(wavelength, intensity, 6563.0, 25.0)

    assert shape is not None
    assert shape.width_angstrom == pytest.approx(50.0, abs=6.0)
    assert shape.peak_angstrom == pytest.approx(6563.0, abs=25.0)


def test_no_shape_is_measured_without_a_baseline_or_a_bump() -> None:
    """A flat spectrum or one that ends inside the baseline has no shape."""
    flat = np.full_like(GRID, 1000.0)
    assert measure_emission_shape(GRID, flat, 6563.0, 25.0) is None
    assert measure_emission_shape(GRID[GRID < 6580.0], flat[GRID < 6580.0], 6563.0, 25.0) is None


def test_a_bump_small_beside_the_samples_own_errors_is_lowered() -> None:
    """Large sample errors lower a bump the scatter alone calls detected."""
    wavelength, intensity = _hump(6563.0, 0.25)
    small_errors = np.full_like(wavelength, 5.0)
    large_errors = np.full_like(wavelength, 400.0)

    quiet = _h_alpha(detect_named_features(wavelength, intensity, errors=small_errors))
    noisy = _h_alpha(detect_named_features(wavelength, intensity, errors=large_errors))

    assert quiet["verdict"] == VERDICT_DETECTED
    assert FLAG_EMISSION_NOT_SIGNIFICANT_BY_ERRORS not in quiet["flags"]  # type: ignore[operator]
    assert noisy["verdict"] != VERDICT_DETECTED
    assert FLAG_EMISSION_NOT_SIGNIFICANT_BY_ERRORS in noisy["flags"]  # type: ignore[operator]
    assert float(noisy["significance"]) < float(quiet["significance"])  # type: ignore[arg-type]


def test_the_error_uncertainty_follows_the_errors() -> None:
    """The uncertainty scales with the errors and is None without any."""
    wavelength, intensity = _hump(6563.0, 0.25, noise_fraction=0.0)
    ones = np.full_like(wavelength, 10.0)

    low = bump_error_uncertainty(wavelength, intensity, ones, 6563.0, 25.0, 0.25, 50.0)
    high = bump_error_uncertainty(wavelength, intensity, 2.0 * ones, 6563.0, 25.0, 0.25, 50.0)
    none = bump_error_uncertainty(wavelength, intensity, np.full_like(ones, np.nan), 6563.0, 25.0, 0.25, 50.0)

    assert low is not None and high is not None
    assert high == pytest.approx(2.0 * low)
    assert none is None


def test_a_trail_that_changes_width_at_a_bump_is_flagged_but_kept() -> None:
    """Another object's light has its own trail width; the verdict stays."""
    wavelength, intensity = _hump(6563.0, 0.25)
    steady = np.full_like(wavelength, 2.4)
    changed = np.where(np.abs(wavelength - 6563.0) <= 25.0, 1.3, 2.4)

    plain = _h_alpha(detect_named_features(wavelength, intensity, trail_width_px=steady))
    flagged = _h_alpha(detect_named_features(wavelength, intensity, trail_width_px=changed))

    assert FLAG_TRAIL_WIDTH_JUMP not in plain["flags"]  # type: ignore[operator]
    assert FLAG_TRAIL_WIDTH_JUMP in flagged["flags"]  # type: ignore[operator]
    assert flagged["verdict"] == VERDICT_DETECTED


def test_the_trail_width_jump_is_the_size_of_the_change() -> None:
    """A trail 1.3 against 2.4 pixels changes by about 46%."""
    changed = np.where(np.abs(GRID - 6563.0) <= 25.0, 1.3, 2.4)

    assert trail_width_jump(GRID, changed, 6563.0, 25.0) == pytest.approx(1.0 - 1.3 / 2.4)
    assert trail_width_jump(GRID, np.full_like(GRID, np.nan), 6563.0, 25.0) is None


def test_a_flagged_emission_line_reaches_the_stars_warnings() -> None:
    """The processing checkpoint raises ``emission_trail_width_jump``."""
    features = [
        {"feature": "Hydrogen Balmer series (H-alpha)", "kind": "emission", "verdict": "detected"},
    ]
    flagged = [{**features[0], "flags": [FLAG_TRAIL_WIDTH_JUMP]}]
    classification = {"spectral_type": "Unknown"}
    common = {
        "classification": classification,
        "synthetic_b_minus_v": None,
        "emission_lines": [],
        "is_emission_line_source": False,
        "second_order_blue_to_red_ratio": None,
    }

    assert "emission_trail_width_jump" in assess_processing_quality(features=flagged, **common).flags
    assert "emission_trail_width_jump" not in assess_processing_quality(features=features, **common).flags


def test_a_bump_only_the_feature_test_found_is_compared_with_the_sky_bands() -> None:
    """Nebula light in a line the emission-line detector missed is refused."""
    from astrometricslib.pipelines.spectroscopy.processing.emission_line_detector import (
        VERDICT_NEBULA_LIGHT,
        detect_emission_lines,
    )
    from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
        _refuse_nebula_light_on_feature_bumps,
    )

    wavelength = np.arange(4300.0, 8000.0, 11.0)
    rng = np.random.default_rng(2)
    line = np.exp(-0.5 * ((wavelength - 6563.0) / 20.0) ** 2)
    star = 1000.0 + rng.normal(0.0, 5.0, wavelength.size) + 8.0 * line
    band = 100.0 + rng.normal(0.0, 2.0, wavelength.size) + 60.0 * line
    quiet_band = 100.0 + rng.normal(0.0, 2.0, wavelength.size)
    detector_lines = detect_emission_lines(wavelength, star, 25.0, resolution_element_angstrom=50.0)
    h_alpha_line = next(row for row in detector_lines if row["line"] == "H-alpha + [N II]")
    assert h_alpha_line["verdict"] not in ("detected", "possible")
    features = [
        {"feature": "Hydrogen Balmer series (H-alpha)", "kind": "emission", "verdict": VERDICT_DETECTED}
    ]

    refused = _refuse_nebula_light_on_feature_bumps(
        detector_lines, features, wavelength, band, band, 25.0, 50.0, star
    )
    kept = _refuse_nebula_light_on_feature_bumps(
        detector_lines, features, wavelength, quiet_band, quiet_band, 25.0, 50.0, star
    )

    assert (
        next(row for row in refused if row["line"] == "H-alpha + [N II]")["verdict"] == VERDICT_NEBULA_LIGHT
    )
    assert (
        next(row for row in kept if row["line"] == "H-alpha + [N II]")["verdict"] == h_alpha_line["verdict"]
    )


def test_a_point_source_is_tested_for_hydrogen_emission_only() -> None:
    """With the nebula lines off, no forbidden or helium row is listed."""
    wavelength, intensity = _hump(6563.0, 0.25)

    everything = detect_named_features(wavelength, intensity)
    star = detect_named_features(wavelength, intensity, include_nebula_lines=False)

    nebula_names = {str(feature["name"]) for feature in EMISSION_ONLY_FEATURES}
    assert nebula_names <= {str(entry["feature"]) for entry in everything}
    assert not nebula_names & {str(entry["feature"]) for entry in star}
    assert _h_alpha(star)["verdict"] == VERDICT_DETECTED


def test_a_bump_of_a_nebula_line_is_still_found_when_the_nebula_lines_are_on() -> None:
    """An extended target keeps the forbidden-line test."""
    wavelength, intensity = _hump(6724.0, 0.25)

    entry = next(
        row
        for row in detect_named_features(wavelength, intensity)
        if str(row["feature"]).startswith("[S II]")
    )

    assert entry["verdict"] == VERDICT_DETECTED


def test_a_helium_bump_on_the_sodium_d_shoulder_is_only_inconclusive() -> None:
    """He I 5876 is 17 A from Na D, too close to tell apart."""
    wavelength, intensity = _hump(5876.0, 0.25)

    entry = next(row for row in detect_named_features(wavelength, intensity) if row["feature"] == "He I 5876")

    assert entry["verdict"] == VERDICT_INCONCLUSIVE
    assert FLAG_EMISSION_ON_ABSORPTION_SHOULDER in entry["flags"]  # type: ignore[operator]


def test_a_hydrogen_bump_is_not_held_to_the_absorption_shoulder_rule() -> None:
    """H-alpha sits over its own absorption line and keeps its verdict."""
    wavelength, intensity = _hump(6563.0, 0.25)

    entry = _h_alpha(detect_named_features(wavelength, intensity))

    assert FLAG_EMISSION_ON_ABSORPTION_SHOULDER not in entry["flags"]  # type: ignore[operator]


def _bump_entries() -> list[dict[str, object]]:
    """Build two emission entries, one detected and one possible, and one dip.

    Returns
    -------
    features : `list` [`dict`]
        Entries in the layout of `detect_named_features`.
    """
    return [
        {
            "feature": "Hydrogen Balmer series (H-alpha)",
            "kind": "emission",
            "verdict": "detected",
            "flags": [],
        },
        {"feature": "He II 4686", "kind": "emission", "verdict": VERDICT_POSSIBLE},
        {"feature": "Ca II K", "kind": "absorption", "verdict": "detected", "flags": []},
    ]


def test_emission_on_a_neighbor_dominated_spectrum_is_held_back_and_flagged() -> None:
    """At the neighbor-share limit a bump becomes inconclusive, flagged."""
    from astrometricslib.foundation.parameters import resolve
    from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import NEIGHBOR_DOMINATED_SHARE
    from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
        hold_back_emission_on_neighbor_light,
    )

    features = _bump_entries()

    hold_back_emission_on_neighbor_light(features, resolve(NEIGHBOR_DOMINATED_SHARE).value)

    assert [entry["verdict"] for entry in features] == [
        VERDICT_INCONCLUSIVE,
        VERDICT_INCONCLUSIVE,
        "detected",
    ]
    assert FLAG_EMISSION_ON_NEIGHBOR_LIGHT in features[0]["flags"]  # type: ignore[operator]
    assert FLAG_EMISSION_ON_NEIGHBOR_LIGHT in features[1]["flags"]  # type: ignore[operator]
    assert features[2]["flags"] == []


def test_emission_on_a_star_with_a_small_or_unknown_neighbor_share_is_kept() -> None:
    """Below the limit, or with no estimate, nothing is held back."""
    from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
        hold_back_emission_on_neighbor_light,
    )

    for share in (0.1, None):
        features = _bump_entries()
        hold_back_emission_on_neighbor_light(features, share)
        assert [entry["verdict"] for entry in features] == ["detected", VERDICT_POSSIBLE, "detected"]


def test_a_held_back_emission_reaches_the_stars_warnings() -> None:
    """The checkpoint raises ``emission_on_neighbor_light``."""
    features = [
        {
            "feature": "Hydrogen Balmer series (H-alpha)",
            "kind": "emission",
            "verdict": VERDICT_INCONCLUSIVE,
            "flags": [FLAG_EMISSION_ON_NEIGHBOR_LIGHT],
        },
    ]
    common = {
        "classification": {"spectral_type": "Unknown"},
        "synthetic_b_minus_v": None,
        "emission_lines": [],
        "is_emission_line_source": False,
        "second_order_blue_to_red_ratio": None,
    }

    assert "emission_on_neighbor_light" in assess_processing_quality(features=features, **common).flags


def test_a_star_lists_only_the_emission_lines_the_feature_test_ran() -> None:
    """Nebula lines a point source is not tested for are not listed."""
    from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
        _emission_lines_from_features,
    )

    wavelength, intensity = _hump(6563.0, 0.25)
    features = detect_named_features(wavelength, intensity, include_nebula_lines=False)

    lines = _emission_lines_from_features(features, [])

    assert [line["line"] for line in lines] == ["H-beta", "H-alpha + [N II]"]
