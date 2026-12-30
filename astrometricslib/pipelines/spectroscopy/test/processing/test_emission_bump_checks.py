"""Purpose: Verify the checks an emission bump must pass to be a finding.

Description: A star's emission lines come from the feature test's bump search.
These tests pin the checks added on 2026-12-20 after bumps were "detected" on
samples nobody could see, on spikes and at the edge of the search window: a
window that is mostly blank is not measurable, a bump whose center is the end
of the center search is only inconclusive, a spike narrower than a blurred line
is only inconclusive, a bump that is small next to the samples' own errors is
lowered a step, a trail that changes width at a bump is flagged, and the
neighbor-contamination windows are blank before any line test reads the
spectrum. A very strong H-alpha bump at the edge is followed to its peak when
the wavelength shift was borrowed, and only then (issue #303).

The last tests pin three faults seen on the night of 2026-12-29: a line a few
Angstroms from rest was called "at the edge" of a search only one sample wide,
a faint star's bump was read against a continuum that sagged under it, and a
bump no taller than the spectrum's ripple was detected.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.processing import spectral_feature_detector
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    EMISSION_ONLY_FEATURES,
    FLAG_EMISSION_AT_SEARCH_EDGE,
    FLAG_EMISSION_BELOW_HELIUM_GATE,
    FLAG_EMISSION_NEEDS_HOT_STAR,
    FLAG_EMISSION_NOT_SIGNIFICANT_BY_ERRORS,
    FLAG_EMISSION_ON_ABSORPTION_SHOULDER,
    FLAG_EMISSION_ON_NEIGHBOR_LIGHT,
    FLAG_EMISSION_SHIFT_DISAGREES,
    FLAG_EMISSION_TOO_NARROW,
    FLAG_EMISSION_WITHIN_SCATTER,
    FLAG_SAMPLES_BLANKED,
    FLAG_TRAIL_WIDTH_JUMP,
    MINIMUM_EMISSION_WIDTH_RESOLUTION_ELEMENTS,
    VERDICT_DETECTED,
    VERDICT_INCONCLUSIVE,
    VERDICT_NOT_MEASURABLE,
    VERDICT_POSSIBLE,
    _helium_emission_refusals,
    bump_error_uncertainty,
    bump_height_over_scatter,
    detect_named_features,
    measure_emission_shape,
    trail_width_jump,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
    analyze_spectrum,
    demote_helium_emission_on_cool_stars,
)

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


BORROWED_SHIFT_UNCERTAINTY_ANGSTROM = 17.0


def _line_spectrum(*lines: tuple[float, float]) -> tuple[np.ndarray, np.ndarray]:
    """Build a flat noisy continuum with blurred lines.

    Parameters
    ----------
    *lines : `tuple` [`float`, `float`]
        The center in Angstroms and the height (negative for a dip) of each.

    Returns
    -------
    wavelength_angstrom, intensity : `tuple` [`np.ndarray`, `np.ndarray`]
        The 5 Angstrom grid and the brightness on it.
    """
    intensity = np.full_like(GRID, 1000.0)
    for center, height in lines:
        intensity += 1000.0 * height * np.exp(-0.5 * ((GRID - center) / 17.0) ** 2)
    return GRID, intensity * (1.0 + np.random.default_rng(1).normal(0.0, 0.005, GRID.size))


def _entry_with_shift(
    lines: list[tuple[float, float]],
    shift_uncertainty: float | None = BORROWED_SHIFT_UNCERTAINTY_ANGSTROM,
    error: float = 1.0,
    line: str = "H-alpha",
) -> dict[str, object]:
    """Run the detector on blurred lines and pick one Balmer entry.

    Returns
    -------
    entry : `dict`
        The entry of the named line.
    """
    wavelength, intensity = _line_spectrum(*lines)
    features = detect_named_features(
        wavelength,
        intensity,
        errors=np.full_like(wavelength, error),
        zero_point_uncertainty_angstrom=shift_uncertainty,
        include_nebula_lines=False,
    )
    return next(entry for entry in features if line in str(entry["feature"]))


@pytest.mark.parametrize("offset", [-38.0, -32.0, 0.0, 32.0, 38.0])
def test_a_strong_h_alpha_bump_past_the_edge_is_followed_with_a_borrowed_shift(offset: float) -> None:
    """A real line stays found wherever the borrowed shift puts it."""
    entry = _entry_with_shift([(6563.0 + offset, 0.3)])

    assert entry["verdict"] == VERDICT_DETECTED
    assert FLAG_EMISSION_AT_SEARCH_EDGE not in entry["flags"]  # type: ignore[operator]
    assert entry["measured_wavelength_angstrom"] == pytest.approx(6563.0 + offset, abs=10.0)


def test_a_bump_that_is_weak_on_its_errors_is_not_followed() -> None:
    """The same bump with larger errors stays inconclusive at the edge."""
    entry = _entry_with_shift([(6525.0, 0.3)], error=10.0)

    assert entry["verdict"] == VERDICT_INCONCLUSIVE
    assert FLAG_EMISSION_AT_SEARCH_EDGE in entry["flags"]  # type: ignore[operator]


@pytest.mark.parametrize("shift_uncertainty", [None, 3.0])
def test_a_bump_is_not_followed_without_a_borrowed_shift(shift_uncertainty: float | None) -> None:
    """A spectrum with its own shift, or none, keeps the ordinary search."""
    entry = _entry_with_shift([(6525.0, 0.3)], shift_uncertainty=shift_uncertainty)

    assert entry["verdict"] not in (VERDICT_DETECTED, VERDICT_POSSIBLE)


def test_a_bump_past_three_uncertainties_is_not_h_alpha() -> None:
    """A peak outside the range the shift allows stays inconclusive."""
    entry = _entry_with_shift([(6563.0 - 60.0, 0.5)])

    assert entry["verdict"] == VERDICT_INCONCLUSIVE
    assert FLAG_EMISSION_AT_SEARCH_EDGE in entry["flags"]  # type: ignore[operator]


def test_a_followed_bump_must_agree_with_the_h_beta_dip() -> None:
    """H-beta at rest says the shift is right, so the bump is not H-alpha."""
    refused = _entry_with_shift([(6518.0, 0.3), (4861.0, -0.3)])
    agreeing = _entry_with_shift([(6525.0, 0.3), (4833.0, -0.3)])

    assert refused["verdict"] == VERDICT_INCONCLUSIVE
    assert FLAG_EMISSION_SHIFT_DISAGREES in refused["flags"]  # type: ignore[operator]
    assert agreeing["verdict"] == VERDICT_DETECTED


def test_a_bump_at_h_beta_is_not_followed() -> None:
    """H-beta alone past the edge is no reason to look further."""
    entry = _entry_with_shift([(4823.0, 0.3)], line="H-beta")

    assert entry["verdict"] == VERDICT_INCONCLUSIVE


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
    assert shape.middle_angstrom == pytest.approx(6563.0, abs=3.0)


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


def test_a_star_lists_only_the_emission_lines_the_feature_test_ran() -> None:
    """Nebula lines a point source is not tested for are not listed."""
    from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
        _emission_lines_from_features,
    )

    wavelength, intensity = _hump(6563.0, 0.25)
    features = detect_named_features(wavelength, intensity, include_nebula_lines=False)

    lines = _emission_lines_from_features(features, [])

    assert [line["line"] for line in lines] == ["H-beta", "H-alpha + [N II]"]


HELIUM = ("He I 5876", "He II 4686")


def _helium_spectrum(
    center: float,
    height: float,
    error_fraction: float,
    sodium_depth: float = 0.0,
    sigma: float = 15.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build a point-source spectrum with a helium bump and a sodium dip.

    Parameters
    ----------
    center : `float`
        Where the bump peaks, in Angstroms.
    height : `float`
        The bump's height as a fraction of the continuum.
    error_fraction : `float`
        Each sample's 1-sigma error as a fraction of the continuum; the
        scatter of the samples follows it.
    sodium_depth : `float`, optional
        The depth of a sodium D dip as a fraction of the continuum.
    sigma : `float`, optional
        The standard deviation of the bump and of the dip, in Angstroms (15
        is a full width of 35 Angstroms, a line blurred by this instrument).

    Returns
    -------
    spectrum : `tuple` [`np.ndarray`, `np.ndarray`, `np.ndarray`]
        The 5 Angstrom grid, the brightness and its errors, in that order.
    """
    shape = 1.0 + height * np.exp(-0.5 * ((GRID - center) / sigma) ** 2)
    shape = shape - sodium_depth * np.exp(-0.5 * ((GRID - 5893.0) / sigma) ** 2)
    noise = np.random.default_rng(1).normal(0.0, error_fraction, GRID.size)
    return GRID, 1000.0 * shape * (1.0 + noise), np.full_like(GRID, 1000.0 * error_fraction)


def _helium_entry(features: list[dict[str, object]], name: str = "He I 5876") -> dict[str, object]:
    """Pick one helium entry.

    Returns
    -------
    entry : `dict`
        The feature entry named `name`.
    """
    return next(row for row in features if row["feature"] == name)


def _detect_helium(
    wavelength: np.ndarray, intensity: np.ndarray, errors: np.ndarray | None
) -> list[dict[str, object]]:
    """Run the point-source test with the helium lines on.

    Returns
    -------
    features : `list` [`dict`]
        The entries of `detect_named_features`.
    """
    return detect_named_features(
        wavelength, intensity, errors=errors, include_nebula_lines=False, helium_lines=HELIUM
    )


def test_a_strong_helium_bump_off_the_sodium_line_is_detected_on_a_point_source() -> None:
    """A bump over the error gate and nearer He I than sodium D is emission."""
    wavelength, intensity, errors = _helium_spectrum(5870.0, 0.15, 0.0015)

    entry = _helium_entry(_detect_helium(wavelength, intensity, errors))

    assert entry["verdict"] == VERDICT_DETECTED
    assert entry["flags"] == []


def test_a_helium_bump_below_the_error_gate_is_inconclusive() -> None:
    """The same bump with large errors is below the gate, so it is flagged."""
    wavelength, intensity, errors = _helium_spectrum(5870.0, 0.15, 0.0015)
    errors = errors * 10.0

    entry = _helium_entry(_detect_helium(wavelength, intensity, errors))

    assert entry["verdict"] == VERDICT_INCONCLUSIVE
    assert FLAG_EMISSION_BELOW_HELIUM_GATE in entry["flags"]  # type: ignore[operator]


def test_a_helium_bump_with_no_errors_cannot_pass_the_gate() -> None:
    """Without per-sample errors the gate cannot be met."""
    wavelength, intensity, _ = _helium_spectrum(5870.0, 0.15, 0.0015)

    entry = _helium_entry(_detect_helium(wavelength, intensity, None))

    assert entry["verdict"] == VERDICT_INCONCLUSIVE
    assert FLAG_EMISSION_BELOW_HELIUM_GATE in entry["flags"]  # type: ignore[operator]


def test_a_bump_nearer_the_sodium_line_than_helium_is_a_shoulder() -> None:
    """A bump near 5889 A is closer to sodium D (5893) than to He I (5876)."""
    wavelength, intensity, errors = _helium_spectrum(5889.0, 0.15, 0.0015)

    entry = _helium_entry(_detect_helium(wavelength, intensity, errors))

    assert entry["verdict"] == VERDICT_INCONCLUSIVE
    assert FLAG_EMISSION_ON_ABSORPTION_SHOULDER in entry["flags"]  # type: ignore[operator]


def test_a_helium_bump_beside_a_significant_sodium_dip_is_a_shoulder() -> None:
    """A sodium D dip that is detected makes the bump unsafe to call."""
    wavelength, intensity, errors = _helium_spectrum(5870.0, 0.15, 0.0015)
    sodium = {
        "feature": "Sodium D doublet",
        "wavelength_angstrom": 5893.0,
        "kind": "absorption",
        "verdict": VERDICT_DETECTED,
    }

    refusals = _helium_emission_refusals(
        5876.0, [sodium], wavelength, intensity, errors, 5868.0, 5868.0, 25.0, 0.15, 25.0, 30.0
    )
    quiet = _helium_emission_refusals(
        5876.0,
        [{**sodium, "verdict": "not_detected"}],
        wavelength,
        intensity,
        errors,
        5868.0,
        5868.0,
        25.0,
        0.15,
        25.0,
        30.0,
    )

    assert refusals == [FLAG_EMISSION_ON_ABSORPTION_SHOULDER]
    assert quiet == []


def test_the_spectrums_own_hydrogen_shift_moves_both_helium_and_sodium() -> None:
    """A bump that is 8 A blue of He I is He I when H-alpha is 8 A blue too."""
    wavelength, intensity, errors = _helium_spectrum(5868.0, 0.15, 0.0015)
    h_alpha = {
        "feature": "Hydrogen Balmer series (H-alpha)",
        "wavelength_angstrom": 6563.0,
        "measured_wavelength_angstrom": 6555.0,
        "kind": "emission",
        "verdict": VERDICT_DETECTED,
    }

    refusals = _helium_emission_refusals(
        5876.0, [h_alpha], wavelength, intensity, errors, 5868.0, 5868.0, 25.0, 0.15, 25.0, 30.0
    )

    assert refusals == []


def test_the_helium_lines_are_off_for_a_point_source_unless_asked() -> None:
    """With no helium lines named, a point source has no helium row."""
    wavelength, intensity, errors = _helium_spectrum(5870.0, 0.15, 0.0015)

    names = {
        str(row["feature"])
        for row in detect_named_features(wavelength, intensity, errors=errors, include_nebula_lines=False)
    }

    assert not names & set(HELIUM)
    assert names.isdisjoint({"[O III] 4959+5007", "[S II] 6717+6731"})


def _helium_features() -> list[dict[str, object]]:
    """Build a He I and a He II bump, both detected.

    Returns
    -------
    features : `list` [`dict`]
        Entries in the layout of `detect_named_features`.
    """
    return [
        {"feature": "He I 5876", "kind": "emission", "verdict": VERDICT_DETECTED, "flags": []},
        {"feature": "He II 4686", "kind": "emission", "verdict": VERDICT_DETECTED, "flags": []},
    ]


def _classification(best: str, ranked: dict[str, float]) -> dict[str, object]:
    """Build a classification with a best type and relative misfits.

    Returns
    -------
    classification : `dict`
        The fields the own-type rule reads.
    """
    return {
        "spectral_type": best,
        "ranked_types": [{"spectral_type": label, "rms": rms} for label, rms in ranked.items()],
    }


def test_helium_emission_on_a_cool_star_is_demoted_by_its_own_type() -> None:
    """A K star may not show He I or He II emission."""
    features = _helium_features()

    demote_helium_emission_on_cool_stars(features, _classification("K0V", {"K0V": 0.01, "K5V": 0.02}))

    for entry in features:
        assert entry["verdict"] == VERDICT_INCONCLUSIVE
        assert FLAG_EMISSION_NEEDS_HOT_STAR in entry["flags"]  # type: ignore[operator]


def test_helium_emission_on_an_a_star_keeps_he_i_but_not_he_ii() -> None:
    """He I is allowed on O, B and A stars, He II on O and B only."""
    features = _helium_features()

    demote_helium_emission_on_cool_stars(features, _classification("A0V", {"A0V": 0.01, "A2V": 0.011}))

    assert features[0]["verdict"] == VERDICT_DETECTED
    assert features[1]["verdict"] == VERDICT_INCONCLUSIVE


def test_helium_emission_on_a_b_star_is_kept() -> None:
    """A B star may show both lines."""
    features = _helium_features()

    demote_helium_emission_on_cool_stars(features, _classification("B1V", {"B1V": 0.01, "B3V": 0.011}))

    assert [entry["verdict"] for entry in features] == [VERDICT_DETECTED, VERDICT_DETECTED]


def test_helium_emission_with_no_measured_type_is_demoted() -> None:
    """No type of its own means no helium emission is called."""
    features = _helium_features()

    demote_helium_emission_on_cool_stars(features, None)

    assert all(entry["verdict"] == VERDICT_INCONCLUSIVE for entry in features)


def test_a_star_showing_hydrogen_emission_has_its_type_range_widened_one_class() -> None:
    """An emission star reads cooler than it is, so its range is widened."""
    features = [
        {
            "feature": "Hydrogen Balmer series (H-alpha)",
            "kind": "emission",
            "verdict": VERDICT_DETECTED,
            "flags": [],
        },
        *_helium_features(),
    ]

    demote_helium_emission_on_cool_stars(features, _classification("A5V", {"A0V": 0.01, "A5V": 0.0105}))

    assert features[2]["verdict"] == VERDICT_DETECTED


def _raw_line(name: str, verdict: str) -> dict[str, object]:
    """Build one raw entry of `detect_emission_lines`.

    Returns
    -------
    entry : `dict`
        The entry with the given line name and verdict.
    """
    return {
        "line": name,
        "members": [name],
        "rest_wavelengths_angstrom": [6563.0],
        "is_blend": False,
        "second_order_ghost_angstrom": 8000.0,
        "verdict": verdict,
    }


@pytest.mark.parametrize(
    ("name", "wide", "share", "verdict", "flag"),
    [
        ("[Ar III] 7136", False, None, "inconclusive", "emission_needs_extended_source"),
        ("[O III] 4959+5007", False, None, "inconclusive", "emission_needs_extended_source"),
        ("He II 4686", False, None, "inconclusive", "emission_needs_hot_star"),
        ("[O I] 6300", False, None, "inconclusive", "emission_airglow"),
        ("[O I] 6300", True, None, "detected", "emission_airglow"),
        ("[Ar III] 7136", True, None, "detected", None),
        ("H-beta", False, None, "detected", None),
        ("H-beta", False, 0.9, "inconclusive", "emission_on_neighbor_light"),
    ],
)
def test_lines_of_a_spectrum_without_feature_analysis_get_the_star_rules(
    name: str, wide: bool, share: float | None, verdict: str, flag: str | None
) -> None:
    """The early-return lines are held back like a fully analyzed star's."""
    from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
        gate_emission_lines_without_feature_analysis,
    )

    raw = [_raw_line(name, "detected")]
    gated = gate_emission_lines_without_feature_analysis(raw, wide, share)

    assert gated[0]["verdict"] == verdict
    assert (flag in gated[0].get("flags", [])) if flag else not gated[0].get("flags")
    assert raw[0]["verdict"] == "detected"


# The sample spacing of the reference setup's spectra.
COARSE_GRID = np.arange(3900.0, 8000.0, 11.1)


def _coarse_h_alpha(intensity: np.ndarray, error: float, **arguments: float) -> dict[str, object]:
    """Run the point-source test on a spectrum of the reference sampling.

    Returns
    -------
    entry : `dict`
        The H-alpha feature entry.
    """
    features = detect_named_features(
        COARSE_GRID,
        intensity,
        errors=np.full_like(COARSE_GRID, error),
        include_nebula_lines=False,
        **arguments,
    )
    return _h_alpha(features)


def _gaussian(center: float, sigma: float) -> np.ndarray:
    """Give a unit-high blurred line on the coarse grid.

    Returns
    -------
    line : `numpy.ndarray`
        One value per sample.
    """
    return np.exp(-0.5 * ((COARSE_GRID - center) / sigma) ** 2)


@pytest.mark.parametrize("center", [6567.0, 6569.0])
def test_a_line_a_few_angstroms_from_rest_is_not_at_the_edge_of_a_narrow_search(center: float) -> None:
    """With its own zero point the search is one sample wide either side.

    The candidate beside rest often scores highest, and Zeta Tauri's H-alpha
    was refused for it. The line's own middle says where it is.
    """
    offset = (COARSE_GRID - 6563.0) / 1000.0
    intensity = 1000.0 * (1.0 - 0.6 * offset + offset**2) * (1.0 + 0.3 * _gaussian(center, 21.0))
    intensity = intensity * (1.0 + np.random.default_rng(1).normal(0.0, 0.002, COARSE_GRID.size))

    entry = _coarse_h_alpha(
        intensity, 2.0, zero_point_uncertainty_angstrom=1.9, resolution_element_angstrom=29.0
    )

    assert entry["verdict"] == VERDICT_DETECTED
    assert FLAG_EMISSION_AT_SEARCH_EDGE not in entry["flags"]  # type: ignore[operator]
    assert entry["measured_wavelength_angstrom"] == pytest.approx(center, abs=2.0)


def test_a_faint_bump_between_two_dips_is_not_emission() -> None:
    """The quadratic continuum sags between the dips and doubles the height.

    A star by Betelgeuse had a bump 29% high read as 105%, at 4.5 sigma, and
    listed as an emission star.
    """
    intensity = 1000.0 * (
        1.0 + 0.3 * _gaussian(6575.0, 25.0) - 0.25 * (_gaussian(6450.0, 45.0) + _gaussian(6725.0, 45.0))
    )
    intensity = intensity + 1000.0 * np.random.default_rng(3).normal(0.0, 0.04, COARSE_GRID.size)

    entry = _coarse_h_alpha(
        intensity, 100.0, zero_point_uncertainty_angstrom=17.0, resolution_element_angstrom=68.0
    )

    assert entry["depth"] > 0.5  # type: ignore[operator]
    assert entry["verdict"] == VERDICT_INCONCLUSIVE
    assert FLAG_EMISSION_NOT_SIGNIFICANT_BY_ERRORS in entry["flags"]  # type: ignore[operator]


def test_a_bump_no_taller_than_the_spectrums_ripple_is_not_emission() -> None:
    """Small sample errors do not make a ripple crest a line."""
    kernel = np.exp(-0.5 * (np.arange(-6, 7) * 11.1 / 20.0) ** 2)
    kernel /= np.sqrt(np.sum(kernel**2))
    noise = np.random.default_rng(7).normal(0.0, 0.08, COARSE_GRID.size + 12)
    intensity = 1000.0 * (1.0 + np.convolve(noise, kernel, "valid") + 0.25 * _gaussian(6563.0, 25.0))

    entry = _coarse_h_alpha(
        intensity, 10.0, zero_point_uncertainty_angstrom=17.0, resolution_element_angstrom=45.0
    )

    assert entry["significance"] > 10.0  # type: ignore[operator]
    assert entry["verdict"] == VERDICT_INCONCLUSIVE
    assert FLAG_EMISSION_WITHIN_SCATTER in entry["flags"]  # type: ignore[operator]


def test_the_height_over_scatter_tells_a_line_from_ripple() -> None:
    """A line on a quiet spectrum is many scatters high; a crest is few."""
    noise = np.random.default_rng(1).normal(0.0, 0.01, COARSE_GRID.size)
    line = 1000.0 * (1.0 + 0.3 * _gaussian(6563.0, 21.0) + noise)
    ripple = 1000.0 * (1.0 + 0.15 * np.cos(2.0 * np.pi * (COARSE_GRID - 6563.0) / 250.0) + noise)

    of_line = bump_height_over_scatter(COARSE_GRID, line, 6563.0, 25.0, 45.0)
    of_ripple = bump_height_over_scatter(COARSE_GRID, ripple, 6563.0, 25.0, 45.0)

    assert of_line is not None and of_ripple is not None
    assert of_line > 10.0
    assert of_ripple < 5.5
    # With no samples on one side of the bump there is nothing to compare with.
    assert bump_height_over_scatter(COARSE_GRID, line, COARSE_GRID[-1], 25.0, 45.0) is None
