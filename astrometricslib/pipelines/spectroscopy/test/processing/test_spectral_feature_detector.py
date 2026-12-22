"""Purpose: Unit tests for named absorption-feature detection.

Description: Verifies detect_named_features against synthetic spectra
with a known, deliberately placed dip. A real Balmer-line-strength dip is
found and given a small p-value, a spectrum with no dip is not reported
as having features, noise alone is not called a detection, and features
the spectrum does not reach say so instead of being silently dropped.
The statistical calibration (false-positive rate and recovery of
injected dips over many random spectra) is checked in
validate_spectral_and_period_analysis.py; these tests only pin the behavior.
"""

import json
import pathlib

import numpy as np
import pytest
from scipy import stats

from astrometricslib.pipelines.spectroscopy.processing import spectral_feature_detector
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    CENTER_SEARCH_TOLERANCE_ANGSTROM,
    EMISSION_ONLY_FEATURES,
    FLAG_TOO_FEW_CONTROLS,
    INCONCLUSIVE_MINIMUM_DEPTH,
    INCONCLUSIVE_P_VALUE,
    MINIMUM_CONTROL_POSITIONS,
    MINIMUM_EMISSION_HEIGHT,
    NAMED_FEATURES,
    POSSIBLE_P_VALUE,
    VERDICT_DETECTED,
    VERDICT_INCONCLUSIVE,
    VERDICT_NOT_COVERED,
    VERDICT_NOT_DETECTED,
    VERDICT_NOT_MEASURABLE,
    VERDICT_POSSIBLE,
    _control_centers,
    _control_significances,
    _label_features_sharing_a_dip,
    _one_sided_p_value,
    _shoulder_edges,
    count_shared_dips_once,
    detect_named_features,
)


def _spectrum_with_dip(
    center: float, depth: float, half_width: float, noise_fraction: float = 0.005, seed: int = 1
) -> tuple[np.ndarray, np.ndarray]:
    """Build a flat continuum with one box-shaped dip at `center`.

    A box (rather than a narrow spike) fills the whole `half_width`
    window the detector reads its core from, the way a real,
    resolution-broadened absorption line would.

    Returns
    -------
    wavelength_angstrom, intensity : `tuple` [`np.ndarray`, `np.ndarray`]
        A synthetic spectrum spanning 3500-8000 A with a single feature.
    """
    wavelength = np.arange(3500.0, 8000.0, 5.0)
    intensity = np.full_like(wavelength, 1000.0)
    in_dip = np.abs(wavelength - center) <= half_width
    intensity = np.where(in_dip, intensity * (1.0 - depth), intensity)
    rng = np.random.default_rng(seed=seed)
    return wavelength, intensity * (1.0 + rng.normal(0.0, noise_fraction, size=intensity.size))


def _entry(features: list[dict[str, object]], name_part: str) -> dict[str, object]:
    """Pick the entry whose feature name contains `name_part`.

    Returns
    -------
    entry : `dict`
        The matching feature entry.
    """
    return next(entry for entry in features if name_part in str(entry["feature"]))


def test_a_clear_dip_at_a_named_wavelength_is_detected() -> None:
    """Verify a strong, clean dip at H-alpha is detected and measured."""
    h_alpha = next(f for f in NAMED_FEATURES if "H-alpha" in f["name"])
    wavelength, intensity = _spectrum_with_dip(
        center=h_alpha["wavelength_angstrom"], depth=0.3, half_width=h_alpha["window_angstrom"]
    )

    features = detect_named_features(wavelength, intensity)

    detected = _entry(features, "H-alpha")
    assert detected["verdict"] == VERDICT_DETECTED
    assert detected["depth"] > 0.2
    assert detected["p_value"] < 0.01
    assert abs(detected["measured_wavelength_angstrom"] - 6563.0) <= 30.0
    assert features[0] is detected  # most convincing first


def test_a_flat_noisy_spectrum_has_no_detections() -> None:
    """Verify noise alone is not called a feature."""
    rng = np.random.default_rng(seed=2)
    wavelength = np.arange(3500.0, 8000.0, 5.0)
    intensity = 1000.0 * (1.0 + rng.normal(0.0, 0.005, size=wavelength.size))

    features = detect_named_features(wavelength, intensity)

    assert all(entry["verdict"] != VERDICT_DETECTED for entry in features)


def test_every_named_feature_gets_an_entry_and_uncovered_ones_say_so() -> None:
    """Verify lines the spectrum does not reach are reported as such."""
    wavelength, intensity = _spectrum_with_dip(center=6563.0, depth=0.3, half_width=25.0)
    keep = wavelength >= 5300.0

    features = detect_named_features(wavelength[keep], intensity[keep])

    assert len(features) == len(NAMED_FEATURES) + len(EMISSION_ONLY_FEATURES)
    assert _entry(features, "H-beta")["verdict"] == VERDICT_NOT_COVERED
    assert _entry(features, "H-alpha")["verdict"] == VERDICT_DETECTED
    assert "p_value" not in _entry(features, "H-beta")


def test_too_narrow_a_wavelength_range_returns_nothing() -> None:
    """Verify a spectrum too short to measure anything is safe."""
    wavelength = np.array([5000.0, 5001.0, 5002.0])
    intensity = np.array([1.0, 0.9, 1.0])

    assert detect_named_features(wavelength, intensity) == []


def test_a_shallow_dip_is_not_reported_however_clean_the_spectrum() -> None:
    """Verify a dip under 1% of the continuum is never called a detection."""
    wavelength, intensity = _spectrum_with_dip(
        center=6563.0, depth=0.005, half_width=25.0, noise_fraction=0.0002
    )

    assert _entry(detect_named_features(wavelength, intensity), "H-alpha")["verdict"] != VERDICT_DETECTED


def test_a_line_carries_no_catalog_prior_and_no_per_line_reason() -> None:
    """A measured line holds the measurement, never a prior or a reason."""
    wavelength, intensity = _spectrum_with_dip(center=4861.0, depth=0.25, half_width=25.0)

    entry = _entry(detect_named_features(wavelength, intensity), "H-beta")

    for removed in (
        "expected_depth",
        "probability_present",
        "reason",
        "p_value_one_sided",
        "blend_owner",
        "limited_by_noise",
        "equivalent_width_window_half_width_angstrom",
    ):
        assert removed not in entry
    assert entry["p_value_method"] == "ripple_noise_controls"
    assert entry["significance"] == pytest.approx(entry["depth"] / entry["depth_uncertainty"])
    assert entry["flags"] == []


def test_a_dip_the_noise_could_hide_is_inconclusive() -> None:
    """Verify a dip too big to ignore but too weak to call is inconclusive.

    A 10% dip in 6% noise (seed 3) gives a significance between the
    "inconclusive" minimum (1 sigma) and the "possible" limit: too weak to
    call, too big to ignore. (The seed only fixes one draw: 9 of seeds 1 to 24
    are in that range with the ripple-and-noise test, 13 are below 1 sigma.)
    """
    h_alpha = next(f for f in NAMED_FEATURES if "H-alpha" in f["name"])
    wavelength, intensity = _spectrum_with_dip(
        center=h_alpha["wavelength_angstrom"],
        depth=0.10,
        half_width=h_alpha["window_angstrom"],
        noise_fraction=0.06,
        seed=3,
    )

    entry = _entry(detect_named_features(wavelength, intensity), "H-alpha")

    assert entry["verdict"] == VERDICT_INCONCLUSIVE
    assert POSSIBLE_P_VALUE.default < entry["p_value"] <= INCONCLUSIVE_P_VALUE.default
    assert entry["depth"] >= INCONCLUSIVE_MINIMUM_DEPTH.default


def test_a_quiet_spectrum_with_no_dip_has_no_inconclusive_features() -> None:
    """Verify a clean, featureless spectrum has no inconclusive features."""
    wavelength, intensity = _spectrum_with_dip(
        center=6563.0, depth=0.0, half_width=25.0, noise_fraction=0.002
    )

    features = detect_named_features(wavelength, intensity)

    assert all(entry["verdict"] != VERDICT_INCONCLUSIVE for entry in features)


def test_inconclusive_features_sort_between_possible_and_not_detected() -> None:
    """Verify the list runs most convincing first."""
    h_alpha = next(f for f in NAMED_FEATURES if "H-alpha" in f["name"])
    wavelength, intensity = _spectrum_with_dip(
        center=h_alpha["wavelength_angstrom"],
        depth=0.10,
        half_width=h_alpha["window_angstrom"],
        noise_fraction=0.06,
        seed=2,
    )
    order = [
        VERDICT_DETECTED,
        VERDICT_POSSIBLE,
        VERDICT_INCONCLUSIVE,
        VERDICT_NOT_DETECTED,
        VERDICT_NOT_COVERED,
    ]
    # Not measurable and inconclusive share a rank, so they sort together.
    verdict_positions = [
        order.index(VERDICT_INCONCLUSIVE if entry["verdict"] == VERDICT_NOT_MEASURABLE else entry["verdict"])
        for entry in detect_named_features(wavelength, intensity)
    ]

    assert verdict_positions == sorted(verdict_positions)


def test_no_feature_core_is_narrower_than_twenty_angstroms() -> None:
    """Verify every core is wide enough to keep the continuum off the dip.

    Na D was 15 A and missed a 28% dip at 5900 A on a real spectrum; see
    the comment on NAMED_FEATURES.
    """
    assert all(float(feature["window_angstrom"]) >= 20.0 for feature in NAMED_FEATURES)


def test_a_dip_shared_by_two_lines_is_detected_for_both_with_a_label() -> None:
    """A lone H-gamma dip is also reported for the G band, with a label.

    The G band (4300 A) is 40 A from H-gamma (4340 A), less than the
    instrument's resolution element, and each feature searches 30 A either
    side of its rest wavelength, so both find the same dip. The spectrum
    cannot say which line made it, so both stay detected and each names the
    other (issue 144).
    """
    wavelength, intensity = _spectrum_with_dip(center=4335.0, depth=0.3, half_width=20.0)

    features = detect_named_features(wavelength, intensity)

    h_gamma = _entry(features, "H-gamma")
    g_band = _entry(features, "G band")
    assert h_gamma["verdict"] == VERDICT_DETECTED
    assert g_band["verdict"] == VERDICT_DETECTED
    assert h_gamma["blended_with"] == g_band["feature"]
    assert g_band["blended_with"] == h_gamma["feature"]


def test_a_shared_dip_that_fails_the_p_value_stays_not_detected() -> None:
    """A dip that noise could make is not reported, and so is not labeled."""
    wavelength, intensity = _spectrum_with_dip(center=4335.0, depth=0.0, half_width=20.0)

    features = detect_named_features(wavelength, intensity)

    for name_part in ("H-gamma", "G band"):
        entry = _entry(features, name_part)
        assert entry["verdict"] in (VERDICT_NOT_DETECTED, VERDICT_INCONCLUSIVE, VERDICT_NOT_MEASURABLE)
        assert entry["blended_with"] is None


def test_a_reported_dip_and_one_that_fell_just_short_are_both_labeled_as_shared() -> None:
    """A reported dip and a partner that missed the cutoff still share one dip.

    The two features measure nearly the same dip with slightly different
    cores, so one can pass the p-value cutoff and the other just miss it. The
    label says the dip is shared; it must not depend on which side fell.
    Neither verdict changes.
    """
    entries = [
        {
            "feature": "A",
            "wavelength_angstrom": 4340.0,
            "verdict": VERDICT_DETECTED,
            "kind": "absorption",
            "measured_wavelength_angstrom": 4335.0,
            "blended_with": None,
        },
        {
            "feature": "B",
            "wavelength_angstrom": 4300.0,
            "verdict": VERDICT_NOT_DETECTED,
            "kind": "absorption",
            "measured_wavelength_angstrom": 4336.0,
            "blended_with": None,
        },
    ]

    _label_features_sharing_a_dip(entries, 50.0)

    assert entries[0]["blended_with"] == "B"
    assert entries[1]["blended_with"] == "A"
    assert [entry["verdict"] for entry in entries] == [VERDICT_DETECTED, VERDICT_NOT_DETECTED]


def test_a_possible_dip_stays_possible_when_shared() -> None:
    """Sharing a dip changes the label, never the verdict."""
    entries = [
        {
            "feature": "A",
            "wavelength_angstrom": 4340.0,
            "verdict": VERDICT_POSSIBLE,
            "kind": "absorption",
            "measured_wavelength_angstrom": 4335.0,
            "blended_with": None,
        },
        {
            "feature": "B",
            "wavelength_angstrom": 4300.0,
            "verdict": VERDICT_DETECTED,
            "kind": "absorption",
            "measured_wavelength_angstrom": 4336.0,
            "blended_with": None,
        },
    ]

    _label_features_sharing_a_dip(entries, 50.0)

    assert [entry["verdict"] for entry in entries] == [VERDICT_POSSIBLE, VERDICT_DETECTED]
    assert [entry["blended_with"] for entry in entries] == ["B", "A"]


def test_a_shared_dip_is_counted_once() -> None:
    """Two names for one dip count as one; a lone dip counts as itself."""
    features = [
        {"feature": "A", "blended_with": "B"},
        {"feature": "B", "blended_with": "A"},
        {"feature": "C", "blended_with": None},
    ]

    assert [feature["feature"] for feature in count_shared_dips_once(features)] == ["A", "C"]


def test_a_real_g_band_away_from_h_gamma_is_still_detected() -> None:
    """A dip at the G band that H-gamma cannot also claim keeps its verdict."""
    wavelength, intensity = _spectrum_with_dip(center=4285.0, depth=0.3, half_width=20.0)

    features = detect_named_features(wavelength, intensity, resolution_element_angstrom=20.0)

    g_band = _entry(features, "G band")
    assert g_band["verdict"] == VERDICT_DETECTED
    assert g_band["blended_with"] is None


def test_a_feature_that_was_not_detected_is_never_marked_as_blended() -> None:
    """Only a feature that would have been reported can get a label."""
    wavelength, intensity = _spectrum_with_dip(center=6563.0, depth=0.3, half_width=25.0)

    features = detect_named_features(wavelength, intensity)

    assert all(entry.get("blended_with") is None for entry in features)


def _blurred_line_spectrum(
    depth: float, fwhm_angstrom: float, noise_fraction: float = 0.002, seed: int = 3
) -> tuple[np.ndarray, np.ndarray]:
    """Build a flat continuum with a blurred Gaussian H-beta dip.

    Returns
    -------
    wavelength_angstrom, intensity : `tuple` [`np.ndarray`, `np.ndarray`]
        A spectrum 3800-8000 A at 10.9 A spacing (the real sampling).
    """
    wavelength = np.arange(3800.0, 8000.0, 10.9)
    sigma = fwhm_angstrom / 2.355
    intensity = 1000.0 * (1.0 - depth * np.exp(-0.5 * ((wavelength - 4861.0) / sigma) ** 2))
    rng = np.random.default_rng(seed)
    return wavelength, intensity * (1.0 + rng.normal(0.0, noise_fraction, size=intensity.size))


def test_the_continuum_bands_start_beyond_the_wings_of_a_blurred_line() -> None:
    """Bands start 1.5 resolution elements out, or a half-window if more."""
    assert _shoulder_edges(25.0, 49.0) == (73.5, 148.5)
    assert _shoulder_edges(35.0, 45.0) == (67.5, 172.5)
    assert _shoulder_edges(25.0, 10.0) == (25.0, 100.0)


def test_a_line_blurred_to_the_instrument_resolution_reads_its_true_depth() -> None:
    """A 49 A wide dip of depth 0.20 reads as its core average.

    With continuum bands starting at the core's edge (25 A) the wings were
    fitted as continuum and this read about 0.09 instead.
    """
    wavelength, intensity = _blurred_line_spectrum(depth=0.20, fwhm_angstrom=49.0)
    sigma = 49.0 / 2.355
    core = np.abs(wavelength - 4861.0) <= 25.0
    true_core_depth = float(np.mean(0.20 * np.exp(-0.5 * ((wavelength[core] - 4861.0) / sigma) ** 2)))

    entry = _entry(detect_named_features(wavelength, intensity, resolution_element_angstrom=49.0), "H-beta")

    assert entry["depth"] == pytest.approx(true_core_depth, rel=0.08)


def test_the_wings_of_a_line_do_not_inflate_its_uncertainty() -> None:
    """A line's depth uncertainty stays that of the noise.

    The uncertainty comes from how the continuum band samples scatter about
    the fitted curve. With the bands on the wings that scatter included the
    dip itself, and the same line read 0.031 against 0.017 in two spectra of
    Vega.
    """
    wavelength, without_line = _blurred_line_spectrum(depth=0.0, fwhm_angstrom=49.0)
    _, with_line = _blurred_line_spectrum(depth=0.20, fwhm_angstrom=49.0)

    quiet = _entry(
        detect_named_features(wavelength, without_line, resolution_element_angstrom=49.0), "H-beta"
    )
    lined = _entry(detect_named_features(wavelength, with_line, resolution_element_angstrom=49.0), "H-beta")

    assert lined["depth_uncertainty"] < 1.5 * quiet["depth_uncertainty"]
    assert lined["verdict"] == VERDICT_DETECTED


def test_controls_cover_the_blue_but_never_reach_a_feature_core() -> None:
    """Controls lie in the blue too, and clear of every named feature's core.

    With continuum bands kept fully clear of features no control lay below
    4558 A, so the crowded blue features (Ca H & K, H-delta) were tested
    against controls from a different part of the spectrum and came out at
    5-6% "detected" in pure noise.
    """
    wavelength = np.arange(3800.0, 8000.0, 10.9)

    controls = _control_centers(wavelength, 25.0, CENTER_SEARCH_TOLERANCE_ANGSTROM.reference_value, 45.0)

    assert controls.min() < 4400.0
    for feature in NAMED_FEATURES:
        rest = float(feature["wavelength_angstrom"])
        window = float(feature["window_angstrom"])
        assert np.all(
            np.abs(controls - rest) > CENTER_SEARCH_TOLERANCE_ANGSTROM.reference_value + 25.0 + window
        )


def test_a_p_value_is_the_gumbel_tail_of_the_controls() -> None:
    """With enough controls the p-value is the fitted Gumbel tail."""
    controls = list(np.random.default_rng(4).gumbel(1.0, 0.5, size=60))
    location, width = stats.gumbel_r.fit(np.array(controls))

    p_value = _one_sided_p_value(3.0, controls)

    assert p_value == pytest.approx(stats.gumbel_r.sf(3.0, loc=location, scale=width))


def test_a_feature_with_too_few_controls_gets_no_verdict_and_no_gaussian_p_value() -> None:
    """Too few controls leave a dip not measurable, with no Gaussian p-value.

    The Gaussian p-value assumed independent noise and over-stated the
    significance 4 to 5 times on correlated noise, so it is gone: the feature
    is not measurable, flagged too few controls, and has no p-value.
    """
    wavelength = np.arange(4500.0, 5150.0, 10.9)
    intensity = 1000.0 * (1.0 - 0.3 * np.exp(-0.5 * ((wavelength - 4861.0) / 15.0) ** 2))
    intensity = intensity * (1.0 + np.random.default_rng(2).normal(0.0, 0.002, size=wavelength.size))
    controls_found = _control_significances(wavelength, intensity, 20.0, 20.0)[0]
    assert len(controls_found) < MINIMUM_CONTROL_POSITIONS.default

    entry = _entry(detect_named_features(wavelength, intensity, resolution_element_angstrom=20.0), "H-beta")

    assert entry["verdict"] == VERDICT_NOT_MEASURABLE
    assert entry["flags"] == [FLAG_TOO_FEW_CONTROLS]
    assert "reason" not in entry
    assert "p_value" not in entry


def _spectrum_with_hump(
    center: float, height: float, half_width: float, noise_fraction: float = 0.005, seed: int = 1
) -> tuple[np.ndarray, np.ndarray]:
    """Build a flat continuum with one box-shaped bump (emission) at `center`.

    Returns
    -------
    wavelength_angstrom, intensity : `tuple` [`np.ndarray`, `np.ndarray`]
        A synthetic spectrum spanning 3500-8000 A with a single bump.
    """
    return _spectrum_with_dip(center, -height, half_width, noise_fraction, seed)


def test_a_bump_at_a_named_wavelength_is_detected_as_emission() -> None:
    """A Be star's H-alpha emission is reported, with its height."""
    wavelength, intensity = _spectrum_with_hump(6563.0, 0.25, 25.0)

    features = detect_named_features(wavelength, intensity)

    h_alpha = _entry(features, "H-alpha")
    assert h_alpha["kind"] == "emission"
    assert h_alpha["verdict"] == VERDICT_DETECTED
    assert h_alpha["depth"] == pytest.approx(0.25, abs=0.05)
    assert h_alpha["p_value"] < 0.01
    assert features[0] is h_alpha


def test_a_dip_is_still_reported_as_absorption() -> None:
    """Every measured feature says which way it points."""
    wavelength, intensity = _spectrum_with_dip(6563.0, 0.3, 25.0)

    features = detect_named_features(wavelength, intensity)

    assert _entry(features, "H-alpha")["kind"] == "absorption"
    assert all(
        entry["kind"] in ("absorption", "band")
        for entry in features
        if "kind" in entry and entry["feature"] not in {str(f["name"]) for f in EMISSION_ONLY_FEATURES}
    )


def test_a_low_bump_on_a_quiet_spectrum_is_not_emission(monkeypatch: pytest.MonkeyPatch) -> None:
    """A bump below the emission floor is ripple, however significant.

    Schedar, a K giant with no emission, showed a 3.5% bump at H-alpha at
    14.7 sigma because its noise is only 0.1% of the continuum. The same bump
    here is called emission when the floor is switched off, so the floor is
    what refuses it.
    """
    wavelength, intensity = _spectrum_with_hump(6563.0, 0.035, 25.0, noise_fraction=0.001)
    assert 0.035 < MINIMUM_EMISSION_HEIGHT.default

    h_alpha = _entry(detect_named_features(wavelength, intensity), "H-alpha")

    assert h_alpha["kind"] == "absorption"
    assert h_alpha["verdict"] == VERDICT_NOT_DETECTED
    monkeypatch.setattr(
        spectral_feature_detector,
        "MINIMUM_EMISSION_HEIGHT",
        MINIMUM_EMISSION_HEIGHT.model_copy(update={"default": 0.0}),
    )
    without_floor = _entry(detect_named_features(wavelength, intensity), "H-alpha")
    assert without_floor["kind"] == "emission"
    assert without_floor["verdict"] == VERDICT_DETECTED


def test_a_bump_just_above_the_emission_floor_is_still_emission() -> None:
    """A bump a little above the floor on a quiet spectrum is emission."""
    height = MINIMUM_EMISSION_HEIGHT.default + 0.02
    wavelength, intensity = _spectrum_with_hump(6563.0, height, 25.0, noise_fraction=0.001)

    h_alpha = _entry(detect_named_features(wavelength, intensity), "H-alpha")

    assert h_alpha["kind"] == "emission"
    assert h_alpha["verdict"] == VERDICT_DETECTED
    assert h_alpha["depth"] == pytest.approx(height, abs=0.01)


def test_a_flat_spectrum_has_no_emission_either() -> None:
    """Testing both directions does not make noise look like emission."""
    wavelength, intensity = _spectrum_with_hump(6563.0, 0.0, 25.0, noise_fraction=0.005)

    features = detect_named_features(wavelength, intensity)

    assert all(entry["verdict"] != VERDICT_DETECTED for entry in features)


def test_a_p_value_is_a_probability_and_names_its_method() -> None:
    """The p-value lies in (0, 1] and names its method."""
    wavelength, intensity = _spectrum_with_dip(6563.0, 0.06, 25.0, noise_fraction=0.02, seed=3)

    entry = _entry(detect_named_features(wavelength, intensity), "H-alpha")

    assert 0.0 < entry["p_value"] <= 1.0
    assert entry["p_value_method"] == "ripple_noise_controls"


def test_features_of_opposite_kinds_are_not_blended_into_one_dip() -> None:
    """A bump and a dip close together are two features."""
    entries = [
        {
            "feature": "Hydrogen Balmer series (H-gamma)",
            "wavelength_angstrom": 4340.0,
            "verdict": VERDICT_DETECTED,
            "kind": "emission",
            "measured_wavelength_angstrom": 4335.0,
            "blended_with": None,
        },
        {
            "feature": "G band (CH)",
            "wavelength_angstrom": 4300.0,
            "verdict": VERDICT_DETECTED,
            "kind": "absorption",
            "measured_wavelength_angstrom": 4320.0,
            "blended_with": None,
        },
    ]

    _label_features_sharing_a_dip(entries, 50.0)

    assert entries[1]["blended_with"] is None
    assert entries[1]["verdict"] == VERDICT_DETECTED


def test_only_h_alpha_and_h_beta_are_tested_for_emission() -> None:
    """A bump at H-gamma is not called emission (blanketed spectra)."""
    wavelength, intensity = _spectrum_with_hump(4340.0, 0.25, 20.0)

    features = detect_named_features(wavelength, intensity)

    h_gamma = _entry(features, "H-gamma")
    assert h_gamma["kind"] == "absorption"
    assert h_gamma["verdict"] == VERDICT_NOT_DETECTED
    h_beta_wavelength, h_beta_intensity = _spectrum_with_hump(4861.0, 0.25, 25.0)
    assert _entry(detect_named_features(h_beta_wavelength, h_beta_intensity), "H-beta")["kind"] == "emission"


def _assert_same_entries(actual: object, expected: object, path: str = "") -> None:
    """Compare two detector results, floats to a relative 1e-12.

    Parameters
    ----------
    actual, expected : `object`
        Nested lists, dicts and values from `detect_named_features`.
    path : `str`
        Where in the result the comparison is, for the failure message.
    """
    if isinstance(expected, dict):
        assert isinstance(actual, dict) and actual.keys() == expected.keys(), path
        for key, value in expected.items():
            _assert_same_entries(actual[key], value, f"{path}.{key}")
    elif isinstance(expected, list):
        assert isinstance(actual, list) and len(actual) == len(expected), path
        for index, value in enumerate(expected):
            _assert_same_entries(actual[index], value, f"{path}[{index}]")
    elif isinstance(expected, float):
        assert isinstance(actual, float), path
        assert actual == pytest.approx(expected, rel=1e-12, abs=0.0), path
    else:
        assert actual == expected, path


@pytest.mark.parametrize("tag", ["a", "b"])
def test_detector_matches_outputs_stored_from_real_m13_spectra(tag: str) -> None:
    """Two real M 13 spectra give the entries stored from the current detector.

    The spectra were extracted from the M 13 stack. The expected entries were
    stored again when the depth became a share of the mean continuum (it was
    the average of per-sample ratios): depths moved by 0.02 at most on these
    two spectra (Ca H & K, where the best center also moved 11 A) and no
    verdict changed. They were stored again for #239 step 4: no catalog type
    goes in, the per-line `reason`, expected depth, probability and
    one-sided p-value are gone, `flags` and the titanium oxide bands are new,
    and the p-values moved a little because the new bands take control
    positions away. The five titanium oxide rows were dropped for #286 and no
    other number moved. The comparison is to a relative 1e-12.
    """
    data_directory = pathlib.Path(__file__).parent / "data"
    spectra = np.load(data_directory / "feature_detector_m13_spectra.npz")
    expected = json.loads((data_directory / "feature_detector_m13_expected.json").read_text())[tag]

    actual = detect_named_features(
        spectra[f"{tag}_wavelength"],
        spectra[f"{tag}_intensity"],
        resolution_element_angstrom=float(spectra[f"{tag}_resolution"]),
        errors=spectra[f"{tag}_errors"],
    )

    # The bump-only lines are new; the named features are as stored.
    bump_only_names = {str(feature["name"]) for feature in EMISSION_ONLY_FEATURES}
    _assert_same_entries(
        [entry for entry in actual if entry["feature"] not in bump_only_names], expected["features"]
    )
