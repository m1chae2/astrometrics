"""Purpose: Unit tests for judging a dip against its own spectrum's ripple.

Description: Builds control positions with a known ripple and noise and checks
the significance a dip gets, the false-alarm threshold derived from controls,
the line-shape check, the reading of a significance as a false-alarm rate, and
that a spectrum with a slow ripple lets a deep line through while the ripple
alone stays below the limit.
"""

import numpy as np
import pytest
from scipy.ndimage import gaussian_filter1d

from astrometricslib.foundation.parameters import resolve
from astrometricslib.pipelines.spectroscopy.processing.ripple_significance import (
    DETECTED_SIGNIFICANCE,
    MINIMUM_INCONCLUSIVE_SIGNIFICANCE,
    POSSIBLE_SIGNIFICANCE,
    ControlDips,
    DetectionLimits,
    false_alarm_rate,
    is_line_shaped,
    ripple_noise_significance,
    significance_for_false_alarm_rate,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    INCONCLUSIVE_MINIMUM_DEPTH,
    VERDICT_DETECTED,
    VERDICT_NOT_DETECTED,
    control_dips,
    detect_named_features,
)


def _controls(ripple: float, noise: float, seed: int = 0, count: int = 120) -> ControlDips:
    """Build line-shaped control dips with a given ripple and noise.

    Returns
    -------
    controls : `ControlDips`
        The controls, 30 A apart.
    """
    rng = np.random.default_rng(seed)
    depth = 0.01 + rng.normal(0.0, np.hypot(ripple, noise), count)
    return ControlDips(4300.0 + 30.0 * np.arange(count), depth, np.full(count, noise), np.full(count, 0.5))


def test_a_dip_is_judged_in_units_of_ripple_and_noise() -> None:
    """A dip 8 ripple-widths deep scores about 8, however small the noise."""
    controls = _controls(ripple=0.03, noise=0.004)

    result = ripple_noise_significance(0.01 + 0.24, 0.004, 5000.0, controls, minimum_controls=20)

    assert result is not None
    significance, ripple = result
    assert 6.0 < significance < 10.0
    assert abs(ripple - 0.03) < 0.01


def test_a_ripple_sized_dip_is_not_significant() -> None:
    """A dip as deep as the ripple scores about 1."""
    controls = _controls(ripple=0.04, noise=0.004)

    result = ripple_noise_significance(0.01 + 0.04, 0.004, 5000.0, controls, minimum_controls=20)

    assert result is not None and result[0] < 2.0


def test_too_few_controls_give_no_result() -> None:
    """Too few controls beyond the exclusion distance give `None`."""
    controls = _controls(ripple=0.03, noise=0.004, count=30)

    assert ripple_noise_significance(0.2, 0.004, 4300.0, controls, minimum_controls=25) is None


def test_the_derived_threshold_is_reached_by_the_goal_share_of_controls() -> None:
    """About 5% of Gaussian controls reach the 5% threshold (near 1.65)."""
    controls = [_controls(0.03, 0.004, seed=seed) for seed in range(8)]

    threshold = significance_for_false_alarm_rate(controls, 0.05, 0.0, minimum_controls=20)

    assert 1.3 < threshold < 2.1


def test_line_shape_check_refuses_a_spike_and_a_swell() -> None:
    """A dip that vanishes in a wider core, or deepens in it, is not a line."""
    assert is_line_shaped(0.5)
    assert not is_line_shaped(0.02)
    assert not is_line_shaped(3.0)
    assert not is_line_shaped(float("nan"))


def test_the_false_alarm_rate_passes_through_the_two_goals() -> None:
    """The rate is 1% at the detected limit and 2% at the possible limit."""
    detected = resolve(DETECTED_SIGNIFICANCE).value
    possible = resolve(POSSIBLE_SIGNIFICANCE).value

    assert abs(false_alarm_rate(detected, 0.01, 0.02) - 0.01) < 1e-9
    assert abs(false_alarm_rate(possible, 0.01, 0.02) - 0.02) < 1e-9
    assert false_alarm_rate(detected + 2.0, 0.01, 0.02) < 0.01


def test_controls_keep_clear_of_the_air() -> None:
    """No control lies where its window reaches the oxygen A band."""
    wavelength = np.arange(3800.0, 9000.0, 5.0)
    intensity = np.full_like(wavelength, 1000.0)

    controls = control_dips(wavelength, intensity, 20.0, 45.0, 60.0)

    assert controls.center_angstrom.size > 20
    assert not np.any((controls.center_angstrom > 7480.0) & (controls.center_angstrom < 7800.0))
    assert controls.center_angstrom.max() < 7800.0


def test_a_deep_line_on_a_rippled_spectrum_is_detected_and_a_ripple_is_not() -> None:
    """A 14% H-beta dip on a 3% ripple is detected; the ripple is not."""
    wavelength = np.arange(3500.0, 8000.0, 5.0)
    ripple = 1.0 + 0.03 * np.sin(2.0 * np.pi * wavelength / 700.0)
    rng = np.random.default_rng(3)
    flat = 1000.0 * ripple * (1.0 + rng.normal(0.0, 0.003, wavelength.size))
    lined = flat * (1.0 - 0.14 * np.exp(-0.5 * ((wavelength - 4861.0) / 30.0) ** 2))

    with_line = next(f for f in detect_named_features(wavelength, lined, 45.0) if "H-beta" in f["feature"])
    without = next(f for f in detect_named_features(wavelength, flat, 45.0) if "H-beta" in f["feature"])

    assert with_line["verdict"] == VERDICT_DETECTED
    assert with_line["p_value_method"] == "ripple_noise_controls"
    assert without["verdict"] in (VERDICT_NOT_DETECTED, "inconclusive")


def _h_beta_on_a_rough_spectrum(dip: float) -> dict[str, object]:
    """Detect H-beta in a spectrum with a 15% random ripple and a given dip.

    Returns
    -------
    entry : `dict`
        The H-beta entry.
    """
    wavelength = np.arange(3500.0, 8000.0, 5.0)
    rng = np.random.default_rng(3)
    ripple = gaussian_filter1d(rng.normal(0.0, 1.0, wavelength.size), 12)
    flat = 1000.0 * (1.0 + 0.15 * ripple / ripple.std()) * (1.0 + rng.normal(0.0, 0.003, wavelength.size))
    lined = flat * (1.0 - dip * np.exp(-0.5 * ((wavelength - 4861.0) / 30.0) ** 2))
    return next(f for f in detect_named_features(wavelength, lined, 45.0) if "H-beta" in f["feature"])


def test_a_dip_under_one_sigma_is_not_detected_however_deep() -> None:
    """A dip over the old depth floor but at 0.9 sigma is not detected."""
    entry = _h_beta_on_a_rough_spectrum(0.15)

    assert entry["depth"] >= resolve(INCONCLUSIVE_MINIMUM_DEPTH).value
    assert entry["ripple_noise_significance"] < resolve(MINIMUM_INCONCLUSIVE_SIGNIFICANCE).value
    assert entry["verdict"] == VERDICT_NOT_DETECTED


def test_a_dip_between_one_sigma_and_the_possible_limit_is_inconclusive() -> None:
    """A dip at 2.2 sigma, over the depth floor, is inconclusive."""
    entry = _h_beta_on_a_rough_spectrum(0.2)

    assert resolve(MINIMUM_INCONCLUSIVE_SIGNIFICANCE).value <= entry["ripple_noise_significance"]
    assert entry["ripple_noise_significance"] < resolve(POSSIBLE_SIGNIFICANCE).value
    assert entry["verdict"] == "inconclusive"


def test_measured_limits_move_the_false_alarm_line() -> None:
    """The measured limits, not the defaults, pass through the two goals."""
    limits = DetectionLimits(detected_significance=2.8, possible_significance=2.2, version=3)

    assert abs(false_alarm_rate(2.8, 0.01, 0.02, limits) - 0.01) < 1e-9
    assert abs(false_alarm_rate(2.2, 0.01, 0.02, limits) - 0.02) < 1e-9
    # The default limit of 3.17 is no longer at 1%: it is rarer than that.
    assert false_alarm_rate(3.17, 0.01, 0.02, limits) < 0.01
    assert false_alarm_rate(3.17, 0.01, 0.02) == pytest.approx(0.01)


def test_a_lower_limit_calls_the_same_dip_detected() -> None:
    """Lower limits detect a dip that higher limits do not."""
    wavelength = np.arange(3800.0, 7500.0, 4.0)
    rng = np.random.default_rng(2)
    intensity = 1000.0 * (1.0 + 0.01 * np.sin(wavelength / 150.0)) + rng.normal(0.0, 4.0, wavelength.size)
    intensity = intensity * (1.0 - 0.06 * np.exp(-0.5 * ((wavelength - 4861.0) / 20.0) ** 2))

    def hbeta(limits: DetectionLimits | None) -> dict[str, object]:
        """Test the spectrum and give the H-beta entry.

        Returns
        -------
        entry : `dict`
            The H-beta result.
        """
        found = detect_named_features(
            wavelength, intensity, resolution_element_angstrom=40.0, detection_limits=limits
        )
        return next(entry for entry in found if "H-beta" in str(entry["feature"]))

    default_entry = hbeta(None)
    significance = float(default_entry["ripple_noise_significance"])
    assert significance > 1.0
    easy = DetectionLimits(significance - 0.05, significance - 0.3)
    hard = DetectionLimits(significance + 1.0, significance + 0.5)
    assert float(hbeta(easy)["p_value"]) < float(hbeta(hard)["p_value"])
    assert hbeta(easy)["verdict"] == VERDICT_DETECTED
    assert hbeta(hard)["verdict"] != VERDICT_DETECTED
