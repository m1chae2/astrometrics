"""Purpose: Unit tests for the feature detector's continuum and blend rules.

Description: Checks that a dip depth is always a physical fraction (0 to 1),
that a continuum too faint to measure gives a not-measurable verdict with a
flag instead of a huge depth, that such positions stay out of the control
noise that sets the p-values, and that a dip shared by the G band and H-gamma
is labeled as shared. No star type decides which of the two owns the dip.
"""

import numpy as np

from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    FLAG_CONTINUUM_NOT_MEASURABLE,
    VERDICT_NOT_MEASURABLE,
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
    unmeasurable = [entry for entry in features if FLAG_CONTINUUM_NOT_MEASURABLE in entry.get("flags", [])]
    assert unmeasurable, "a feature in the faint blue end must be reported as not measurable"
    for entry in unmeasurable:
        assert entry["verdict"] == VERDICT_NOT_MEASURABLE
        assert "depth" not in entry
        assert "reason" not in entry
        assert "limited_by_noise" not in entry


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


def _blend_entries(g_verdict: str, h_verdict: str) -> list[dict[str, object]]:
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
            "blended_with": None,
        },
        {
            "feature": "H-gamma",
            "wavelength_angstrom": 4340.0,
            "verdict": h_verdict,
            "kind": "absorption",
            "measured_wavelength_angstrom": 4315.0,
            "blended_with": None,
        },
    ]


def test_a_shared_dip_is_labeled_on_both_lines_whichever_one_was_reported() -> None:
    """Both lines name each other, and neither is given the dip."""
    for verdicts in (
        ("possible", "not_detected"),
        ("not_detected", "detected"),
        ("detected", "inconclusive"),
    ):
        entries = _blend_entries(*verdicts)

        _label_features_sharing_a_dip(entries, 50.0)

        assert [entry["blended_with"] for entry in entries] == ["H-gamma", "G band"]
        assert all("blend_owner" not in entry for entry in entries)


def test_two_lines_that_are_not_reported_are_not_labeled() -> None:
    """A dip neither line reports is not a shared dip."""
    entries = _blend_entries("not_detected", "inconclusive")

    _label_features_sharing_a_dip(entries, 50.0)

    assert [entry["blended_with"] for entry in entries] == [None, None]
