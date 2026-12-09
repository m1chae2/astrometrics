"""Purpose: Unit tests for the feature detector's continuum and blend rules.

Description: Checks that a dip depth is always a physical fraction (0 to 1),
that a continuum too faint to measure gives an inconclusive verdict with a
reason instead of a huge depth, that such positions stay out of the control
noise that sets the p-values, and that a dip shared by the G band and H-gamma
is labeled as shared and attributed from the star's type.
"""

import numpy as np

from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    VERDICT_INCONCLUSIVE,
    _control_significances,
    _label_features_sharing_a_dip,
    _measure_dip,
    detect_named_features,
    measure_local_dip_depth,
)

_RESOLUTION_ELEMENT = 26.0


def _red_star_spectrum(seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """Build a red star's spectrum whose blue end is as faint as its noise.

    Returns
    -------
    wavelength_angstrom, intensity : `tuple` [`np.ndarray`, `np.ndarray`]
        The flux is zero up to 4650 A, rises to 1 at 5150 A and stays there,
        with noise of 0.01, and has a 30% dip at H-alpha. Every named feature
        in the blue sits where the flux is as small as the noise.
    """
    wavelength = np.arange(3800.0, 8000.0, 5.0)
    flux = np.clip((wavelength - 4650.0) / 500.0, 0.0, 1.0)
    rng = np.random.default_rng(seed)
    flux = flux + rng.normal(0.0, 0.01, wavelength.size)
    flux[np.abs(wavelength - 6563.0) <= 20.0] -= 0.3
    return wavelength, flux


def test_a_continuum_that_nears_zero_inside_the_core_gives_a_depth_below_one() -> None:
    """The depth is a share of the mean continuum, not an average of ratios.

    The continuum is a bend that dips to 1e-4 at the center of the core and
    rises to 0.01 at its edges. The core holds 90% of it, with one sample
    0.002 lower. Dividing each sample by its own continuum value made that
    one sample count 20 times over and gave a depth of 1.43; the share of the
    mean continuum is about 0.13.
    """
    wavelength = np.arange(3800.0, 4400.0, 5.0)
    offsets = wavelength - 4000.0
    continuum = 0.01 * (offsets / 35.0) ** 2 + 1e-4
    intensity = continuum.copy()
    in_core = np.abs(offsets) <= 35.0
    intensity[in_core] = 0.9 * continuum[in_core]
    intensity[np.abs(offsets) <= 2.5] -= 0.002

    measurement = _measure_dip(wavelength, intensity, 4000.0, 35.0, _RESOLUTION_ELEMENT)

    assert measurement is not None
    assert measurement.continuum_measurable
    assert 0.1 < measurement.depth < 0.2


def test_a_core_with_no_light_is_not_a_measurable_continuum() -> None:
    """A core whose mean flux is below zero has no fractional depth."""
    wavelength = np.arange(3800.0, 4400.0, 5.0)
    intensity = np.full_like(wavelength, 1.0)
    intensity[np.abs(wavelength - 4000.0) <= 35.0] = -0.5

    measurement = _measure_dip(wavelength, intensity, 4000.0, 35.0, _RESOLUTION_ELEMENT)

    assert measurement is not None
    assert not measurement.continuum_measurable
    assert measure_local_dip_depth(wavelength, intensity, 4000.0, 35.0, _RESOLUTION_ELEMENT) is None


def test_no_dip_depth_is_above_one_where_the_spectrum_is_as_faint_as_its_noise() -> None:
    """Every reported dip is a fraction from 0 to 1, or says why it is not."""
    wavelength, intensity = _red_star_spectrum()

    features = detect_named_features(wavelength, intensity, resolution_element_angstrom=_RESOLUTION_ELEMENT)

    for entry in features:
        if entry.get("kind") == "absorption":
            assert 0.0 <= float(entry["depth"]) <= 1.0  # type: ignore[arg-type]
    unmeasurable = [entry for entry in features if entry.get("reason")]
    assert unmeasurable, "a feature in the faint blue end must be reported as not measurable"
    for entry in unmeasurable:
        assert entry["verdict"] == VERDICT_INCONCLUSIVE
        assert entry["limited_by_noise"] is True
        assert "depth" not in entry


def test_unmeasurable_positions_do_not_widen_the_noise_that_sets_the_p_values() -> None:
    """Controls where the flux nears zero give no fake large significances.

    Their per-sample ratios used to blow up and give significances of 16 and
    more in a spectrum with noise-only controls (the largest honest one is
    about 3), which widened the noise curve and made real dips look
    insignificant.
    """
    wavelength, intensity = _red_star_spectrum()

    dip_significances, _ = _control_significances(wavelength, intensity, 20.0, _RESOLUTION_ELEMENT)

    assert dip_significances
    assert max(dip_significances) < 6.0


def _blend_entries(
    g_verdict: str, h_verdict: str, g_expected: float | None, h_expected: float | None
) -> list[dict[str, object]]:
    """Build a G band entry and an H-gamma entry that found one dip.

    Returns
    -------
    entries : `list` [`dict`]
        The G band entry, then the H-gamma entry.
    """
    return [
        {
            "feature": "G band",
            "wavelength_angstrom": 4300.0,
            "verdict": g_verdict,
            "kind": "absorption",
            "measured_wavelength_angstrom": 4310.0,
            "expected_depth": g_expected,
            "blended_with": None,
        },
        {
            "feature": "H-gamma",
            "wavelength_angstrom": 4340.0,
            "verdict": h_verdict,
            "kind": "absorption",
            "measured_wavelength_angstrom": 4315.0,
            "expected_depth": h_expected,
            "blended_with": None,
        },
    ]


def test_a_hot_stars_shared_dip_belongs_to_h_gamma() -> None:
    """The G band is not expected in a B star, so the dip is H-gamma's.

    Both lines are labeled as sharing the dip, whichever one was reported.
    """
    entries = _blend_entries("possible", "not_detected", 0.0, 0.05)

    _label_features_sharing_a_dip(entries, 50.0)

    assert [entry["blended_with"] for entry in entries] == ["H-gamma", "G band"]
    assert [entry["blend_owner"] for entry in entries] == ["H-gamma", "H-gamma"]


def test_a_cool_stars_shared_dip_belongs_to_the_g_band() -> None:
    """H-gamma is not expected in a K star, so the dip is the G band's."""
    entries = _blend_entries("detected", "not_detected", 0.1, 0.0)

    _label_features_sharing_a_dip(entries, 50.0)

    assert [entry["blend_owner"] for entry in entries] == ["G band", "G band"]


def test_a_shared_dip_is_not_attributed_when_the_type_allows_both_or_is_unknown() -> None:
    """With both lines allowed, or no type, the dip stays unattributed."""
    for expected in ((0.2, 0.25), (None, None), (0.0, 0.0)):
        entries = _blend_entries("detected", "inconclusive", *expected)

        _label_features_sharing_a_dip(entries, 50.0)

        assert [entry["blended_with"] for entry in entries] == ["H-gamma", "G band"]
        assert all(entry.get("blend_owner") is None for entry in entries)
