"""Purpose: Unit tests for the "is there a spectrum at all" checks.

Description: A star too faint for the frames leaves only sky noise, and the
classifier and feature detector used to answer for it anyway (an M0V match
and a "possible" Mg b line on a magnitude-13.6 star, seen in the app). These
tests pin the two checks that stop that: a signal-to-noise gate in front of
the analysis, and a cap on the verdict of a feature measured too noisily
(it becomes not measurable, and is flagged noise limited).
"""

import numpy as np
import pytest

import astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector as feature_detector
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    apply_instrument_response,
    load_instrument_response,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    FLAG_NOISE_LIMITED,
    MAXIMUM_UNCERTAINTY_FOR_A_VERDICT,
    VERDICT_NOT_MEASURABLE,
    detect_named_features,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum
from astrometricslib.pipelines.spectroscopy.processing.spectrum_signal import (
    MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE,
    MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION,
    MINIMUM_SPECTRUM_SIGNAL_TO_NOISE,
    estimate_spectrum_signal_to_noise,
    estimate_usable_range_signal_to_noise,
)

WAVELENGTHS = np.arange(3800.0, 8000.0, 11.0)
RESPONSE = load_instrument_response("ZWO ASI 533MM Pro")


def _noise_only_spectrum(seed: int = 1) -> np.ndarray:
    """Sky noise after subtraction, floored at zero like a stored spectrum.

    Returns
    -------
    intensity : `numpy.ndarray`
        Mostly zeros with small positive spikes.
    """
    return np.clip(np.random.default_rng(seed).normal(0.0, 3e-5, WAVELENGTHS.size), 0.0, None)


def _star_spectrum(signal_to_noise: float, seed: int = 2) -> np.ndarray:
    """Build a smooth continuum with noise at a chosen signal-to-noise.

    Returns
    -------
    intensity : `numpy.ndarray`
        The continuum plus noise.
    """
    continuum = 1e-3 * (1.0 + 0.4 * np.sin((WAVELENGTHS - 3800.0) / 4200.0 * np.pi))
    noise = 1e-3 / signal_to_noise
    return continuum + np.random.default_rng(seed).normal(0.0, noise, WAVELENGTHS.size)


def test_a_noise_only_spectrum_has_no_signal() -> None:
    """Zero-floored sky noise scores far below the gate."""
    score = estimate_spectrum_signal_to_noise(WAVELENGTHS, _noise_only_spectrum(), 45.0)

    assert score is not None
    assert score < MINIMUM_SPECTRUM_SIGNAL_TO_NOISE.default


def test_a_real_continuum_scores_above_the_gate() -> None:
    """Even a modest signal-to-noise of 6 clears the gate comfortably."""
    score = estimate_spectrum_signal_to_noise(WAVELENGTHS, _star_spectrum(6.0), 45.0)

    assert score is not None
    assert score > 2 * MINIMUM_SPECTRUM_SIGNAL_TO_NOISE.default


def test_a_smooth_well_measured_spectrum_has_a_finite_score() -> None:
    """A bright star with a smoothly curved continuum is not scored infinite.

    The scatter used to be measured against a running median of five
    elements, which reproduces any steadily rising or falling stretch exactly,
    so the scatter came out zero and the score infinite. 23 of the 170 stored
    spectra scored that.
    """
    score = estimate_spectrum_signal_to_noise(WAVELENGTHS, _star_spectrum(300.0), 45.0)

    assert score is not None
    assert np.isfinite(score)
    assert score > 100.0


def test_the_score_follows_the_noise_level() -> None:
    """Doubling the noise halves the score; dips do not count as noise."""
    quiet = estimate_spectrum_signal_to_noise(WAVELENGTHS, _star_spectrum(60.0, seed=7), 45.0)
    noisy = estimate_spectrum_signal_to_noise(WAVELENGTHS, _star_spectrum(30.0, seed=7), 45.0)
    with_dips = _star_spectrum(60.0, seed=7)
    for centre in (4102.0, 4340.0, 4861.0, 6563.0):
        with_dips = with_dips - 3e-4 * np.exp(-0.5 * ((WAVELENGTHS - centre) / 20.0) ** 2)
    dipped = estimate_spectrum_signal_to_noise(WAVELENGTHS, with_dips, 45.0)

    assert quiet is not None
    assert noisy is not None
    assert dipped is not None
    assert quiet / noisy == pytest.approx(2.0, rel=0.25)
    assert dipped == pytest.approx(quiet, rel=0.35)


def test_a_perfectly_straight_continuum_has_no_scatter() -> None:
    """A noiseless, exactly linear spectrum still scores infinite."""
    straight = 1e-3 + 1e-6 * (WAVELENGTHS - 3800.0)

    assert estimate_spectrum_signal_to_noise(WAVELENGTHS, straight, 45.0) == float("inf")


def test_too_few_resolution_elements_are_not_judged() -> None:
    """A tiny spectrum gets no score rather than a wrong one."""
    assert estimate_spectrum_signal_to_noise(WAVELENGTHS[:20], _star_spectrum(6.0)[:20], 45.0) is None


def test_a_noiseless_positive_spectrum_has_unlimited_signal() -> None:
    """No scatter at all means nothing to hide the signal."""
    flat = np.full(WAVELENGTHS.size, 1e-3)

    assert estimate_spectrum_signal_to_noise(WAVELENGTHS, flat, 45.0) == float("inf")


def test_the_analysis_declines_a_spectrum_that_is_only_noise() -> None:
    """No classification and no feature tests, and the reason says why."""
    analysis = analyze_spectrum(WAVELENGTHS, _noise_only_spectrum(), None)

    assert analysis.classification["spectral_type"] == "Unknown"
    assert "no measurable spectrum" in str(analysis.classification["reason"])
    assert analysis.features == []
    assert analysis.signal_to_noise is not None
    assert analysis.signal_to_noise < MINIMUM_SPECTRUM_SIGNAL_TO_NOISE.default


def test_the_analysis_still_runs_on_a_real_spectrum() -> None:
    """A spectrum with a continuum is analysed as before."""
    intensity = _star_spectrum(20.0)
    analysis = analyze_spectrum(
        WAVELENGTHS, intensity, apply_instrument_response(WAVELENGTHS, intensity, RESPONSE)
    )

    assert "no measurable spectrum" not in str(analysis.classification.get("reason"))
    assert analysis.features
    assert analysis.signal_to_noise is not None
    assert analysis.signal_to_noise >= MINIMUM_SPECTRUM_SIGNAL_TO_NOISE.default


def _spectrum_with_a_dip_in_noise() -> np.ndarray:
    """Build a flat continuum with a deep Mg b dip and 15% noise.

    Returns
    -------
    intensity : `numpy.ndarray`
        The spectrum. The dip is real but the depth is only known to about
        20%, so the detector's raw p-value is small.
    """
    # Seed 2 draws a depth uncertainty of 0.118, above the 0.11 cap. (Seed 4
    # did with the old, nearer continuum bands, and now gives 0.106.)
    rng = np.random.default_rng(2)
    spectrum = 1.0 + rng.normal(0.0, 0.15, WAVELENGTHS.size)
    return spectrum * (1.0 - 0.7 * np.exp(-0.5 * ((WAVELENGTHS - 5175.0) / 25.0) ** 2))


def _mg_b(intensity: np.ndarray) -> dict[str, object]:
    """Run the detector and pick out the Mg b entry.

    Returns
    -------
    entry : `dict`
        The Mg b result.
    """
    entries = detect_named_features(WAVELENGTHS, intensity, resolution_element_angstrom=45.0)
    return next(entry for entry in entries if entry["feature"] == "Magnesium b triplet")


def test_a_feature_measured_too_noisily_is_not_measurable() -> None:
    """A dip whose depth is uncertain to 20% cannot be called possible."""
    entry = _mg_b(_spectrum_with_a_dip_in_noise())

    assert float(entry["depth_uncertainty"]) > MAXIMUM_UNCERTAINTY_FOR_A_VERDICT.default
    assert FLAG_NOISE_LIMITED in entry["flags"]
    assert "limited_by_noise" not in entry
    assert entry["verdict"] == VERDICT_NOT_MEASURABLE


def test_the_cap_is_what_holds_the_verdict_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the cap lifted, the same dip is called possible or better."""
    lifted = MAXIMUM_UNCERTAINTY_FOR_A_VERDICT.model_copy(update={"default": 10.0})
    monkeypatch.setattr(feature_detector, "MAXIMUM_UNCERTAINTY_FOR_A_VERDICT", lifted)

    entry = _mg_b(_spectrum_with_a_dip_in_noise())

    assert entry["verdict"] in ("possible", "detected")


def test_a_precisely_measured_feature_is_not_capped() -> None:
    """Low noise leaves the detector's own verdict untouched."""
    rng = np.random.default_rng(4)
    spectrum = 1.0 + rng.normal(0.0, 0.01, WAVELENGTHS.size)
    spectrum *= 1.0 - 0.5 * np.exp(-0.5 * ((WAVELENGTHS - 5175.0) / 25.0) ** 2)

    entry = _mg_b(spectrum)

    assert float(entry["depth_uncertainty"]) < MAXIMUM_UNCERTAINTY_FOR_A_VERDICT.default
    assert FLAG_NOISE_LIMITED not in entry["flags"]
    assert entry["verdict"] == "detected"


def _faint_but_real_spectrum() -> tuple[np.ndarray, float]:
    """Build a continuum between the two limits, with a deep Mg b dip.

    Returns
    -------
    intensity : `numpy.ndarray`
        The spectrum.
    signal_to_noise : `float`
        Its measured signal-to-noise, between the continuum limit and the
        feature-analysis limit.
    """
    intensity = _star_spectrum(1.5)
    intensity = intensity * (1.0 - 0.7 * np.exp(-0.5 * ((WAVELENGTHS - 5175.0) / 25.0) ** 2))
    measured = estimate_usable_range_signal_to_noise(WAVELENGTHS, intensity, 45.0)
    assert measured is not None
    assert (
        MINIMUM_SPECTRUM_SIGNAL_TO_NOISE.default < measured < MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE.default
    )
    return intensity, measured


def test_a_spectrum_below_the_feature_limit_gets_no_feature_analysis() -> None:
    """The spectrum is kept; no absorption features, type or emission found."""
    intensity, measured = _faint_but_real_spectrum()

    analysis = analyze_spectrum(
        WAVELENGTHS, intensity, apply_instrument_response(WAVELENGTHS, intensity, RESPONSE)
    )

    assert analysis.classification["spectral_type"] == "Unknown"
    assert "without feature analysis" in str(analysis.classification["reason"])
    assert analysis.features == []
    assert analysis.response_corrected_intensity is None
    assert analysis.emission_lines
    assert not any(line["verdict"] == "detected" for line in analysis.emission_lines)
    assert analysis.is_emission_line_source is False
    assert analysis.signal_to_noise == pytest.approx(measured)


def test_strong_emission_lines_between_the_floors_make_the_spectrum_glowing_gas() -> None:
    """Between 1.5 and 7 two emission lines make the spectrum glowing gas."""
    intensity = _star_spectrum(3.0)
    # A narrow hump about one resolution element wide, 3 times the continuum.
    for centre in (6563.0, 4861.0):
        intensity = intensity + 3e-3 * np.exp(-0.5 * ((WAVELENGTHS - centre) / 20.0) ** 2)
    measured = estimate_usable_range_signal_to_noise(WAVELENGTHS, intensity, 45.0)
    assert measured is not None
    assert (
        MINIMUM_SPECTRUM_SIGNAL_TO_NOISE.default < measured < MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE.default
    )

    analysis = analyze_spectrum(
        WAVELENGTHS, intensity, apply_instrument_response(WAVELENGTHS, intensity, RESPONSE)
    )

    detected = [line for line in analysis.emission_lines if line["verdict"] == "detected"]
    assert detected
    assert analysis.is_emission_line_source is True
    assert analysis.features == []
    assert analysis.classification["spectral_type"] == "Unknown"
    assert "glowing gas" in str(analysis.classification["reason"])
    assert analysis.response_corrected_intensity is None


def test_a_spectrum_below_the_continuum_floor_gets_no_emission_test() -> None:
    """Below 1.5 nothing is tested, emission included."""
    analysis = analyze_spectrum(WAVELENGTHS, _noise_only_spectrum(), None)

    assert analysis.emission_lines == []
    assert analysis.is_emission_line_source is False


def test_the_continuum_limit_keeps_its_meaning() -> None:
    """Below 1.5 the reason is still "no measurable spectrum"."""
    analysis = analyze_spectrum(WAVELENGTHS, _noise_only_spectrum(), None)

    assert "no measurable spectrum" in str(analysis.classification["reason"])
    assert MINIMUM_SPECTRUM_SIGNAL_TO_NOISE.default < MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE.default


def _glowing_gas_spectrum() -> np.ndarray:
    """Build a faint spectrum with two strong emission lines.

    Returns
    -------
    intensity : `numpy.ndarray`
        A continuum between the two signal-to-noise limits plus H-alpha and
        H-beta humps.
    """
    intensity = _star_spectrum(3.0)
    for centre in (6563.0, 4861.0):
        intensity = intensity + 3e-3 * np.exp(-0.5 * ((WAVELENGTHS - centre) / 20.0) ** 2)
    return intensity


def test_a_spectrum_above_the_feature_limit_is_analyzed_as_before() -> None:
    """A star above the limit gets its feature tests."""
    intensity = _star_spectrum(40.0)
    measured = estimate_usable_range_signal_to_noise(WAVELENGTHS, intensity, 45.0)
    assert measured is not None
    assert measured > MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE.default

    analysis = analyze_spectrum(
        WAVELENGTHS, intensity, apply_instrument_response(WAVELENGTHS, intensity, RESPONSE)
    )

    assert "without feature analysis" not in str(analysis.classification.get("reason"))
    assert analysis.features


def test_a_spectrum_with_too_few_usable_samples_skips_the_feature_tests() -> None:
    """A thin spectrum keeps its emission lines but gets no feature tests."""
    intensity = _star_spectrum(20.0)
    thin = MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION.default - 0.01

    corrected = apply_instrument_response(WAVELENGTHS, intensity, RESPONSE)

    analysis = analyze_spectrum(WAVELENGTHS, intensity, corrected, valid_fraction=thin)

    assert analysis.classification["spectral_type"] == "Unknown"
    assert "were usable" in str(analysis.classification["reason"])
    assert analysis.features == []
    assert analysis.response_applied is False
    assert analysis.signal_to_noise is not None


def test_a_spectrum_at_the_usable_share_limit_or_with_no_share_is_analyzed() -> None:
    """The limit is inclusive, and an unknown share skips nothing."""
    intensity = _star_spectrum(20.0)
    corrected = apply_instrument_response(WAVELENGTHS, intensity, RESPONSE)

    for share in (MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION.default, 1.0, None):
        analysis = analyze_spectrum(WAVELENGTHS, intensity, corrected, valid_fraction=share)

        assert analysis.features, share
        assert "were usable" not in str(analysis.classification.get("reason"))


def test_glowing_gas_is_not_held_to_the_usable_share_limit() -> None:
    """A spectrum of emission lines has no features; its own branch answers."""
    analysis = analyze_spectrum(WAVELENGTHS, _glowing_gas_spectrum(), None, valid_fraction=0.05)

    assert "were usable" not in str(analysis.classification["reason"])
    assert "glowing gas" in str(analysis.classification["reason"])


def _pure_emission_spectrum(seed: int = 5) -> np.ndarray:
    """Build a spectrum that is only emission lines, with a median near zero.

    This is what a planetary nebula gives: strong [O III] and H-alpha lines
    and no continuum, so the signal-to-noise estimate (which takes the
    median as the signal) falls below the cut.

    Returns
    -------
    intensity : `numpy.ndarray`
        Small noise around zero plus narrow humps at 4959, 5007 and 6563 A.
    """
    intensity = np.random.default_rng(seed).normal(0.0, 3e-5, WAVELENGTHS.size)
    for centre, height in ((4959.0, 1.5e-3), (5007.0, 4e-3), (6563.0, 3e-3)):
        intensity = intensity + height * np.exp(-0.5 * ((WAVELENGTHS - centre) / 20.0) ** 2)
    return intensity


def test_a_pure_emission_spectrum_below_the_cut_is_still_glowing_gas() -> None:
    """The emission test runs before the cut, so a nebula is not "no spectrum".

    On the copy of the real library (2026-12-17) M 27 read 0.92 and M 57 read
    0.6, and neither was ever tested for emission lines.
    """
    intensity = _pure_emission_spectrum()
    measured = estimate_usable_range_signal_to_noise(WAVELENGTHS, intensity, 45.0)
    assert measured is not None
    assert measured < MINIMUM_SPECTRUM_SIGNAL_TO_NOISE.default

    analysis = analyze_spectrum(WAVELENGTHS, intensity, None)

    assert analysis.is_emission_line_source is True
    assert "glowing gas" in str(analysis.classification["reason"])
    assert "no measurable spectrum" not in str(analysis.classification["reason"])
    assert analysis.features == []
    assert analysis.signal_to_noise == pytest.approx(measured)


def test_a_faint_star_with_no_emission_still_has_no_measurable_spectrum() -> None:
    """Noise below the cut with no emission source keeps the old answer."""
    analysis = analyze_spectrum(WAVELENGTHS, _noise_only_spectrum(seed=3), None)

    assert analysis.is_emission_line_source is False
    assert analysis.emission_lines == []
    assert "no measurable spectrum" in str(analysis.classification["reason"])


def _raw_emission_lines() -> list[dict[str, object]]:
    """Build raw detector lines: a forbidden line, the sky's glow and H-beta.

    Returns
    -------
    lines : `list` [`dict`]
        Entries like `detect_emission_lines` gives; only one is detected
        and not airglow, so the spectrum is not glowing gas.
    """
    return [
        {
            "line": name,
            "members": [name],
            "rest_wavelengths_angstrom": [rest],
            "is_blend": False,
            "second_order_ghost_angstrom": 2.0 * rest,
            "verdict": verdict,
        }
        for name, rest, verdict in (
            ("[Ar III] 7136", 7136.0, "detected"),
            ("[O I] 6300", 6300.0, "detected"),
            ("H-beta", 4861.0, "possible"),
        )
    ]


@pytest.mark.parametrize("branch", ["faint", "thin"])
def test_the_lines_of_a_spectrum_with_no_feature_analysis_follow_the_star_rules(
    monkeypatch: pytest.MonkeyPatch, branch: str
) -> None:
    """Both early returns hold back forbidden lines and airglow on a star.

    Hydrogen stays possible. A target measured as extended keeps its
    forbidden line.
    """
    import astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis as analysis_module

    monkeypatch.setattr(analysis_module, "detect_emission_lines", lambda *_, **__: _raw_emission_lines())
    if branch == "faint":
        intensity, _ = _faint_but_real_spectrum()
        extra: dict[str, object] = {}
    else:
        intensity = _star_spectrum(20.0)
        extra = {"valid_fraction": MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION.default - 0.01}
    corrected = apply_instrument_response(WAVELENGTHS, intensity, RESPONSE)

    point = analyze_spectrum(WAVELENGTHS, intensity, corrected, **extra)
    extended = analyze_spectrum(WAVELENGTHS, intensity, corrected, has_wide_trail=True, **extra)
    near_neighbor = analyze_spectrum(WAVELENGTHS, intensity, corrected, neighbor_share=0.9, **extra)

    assert point.features == []
    verdicts = {line["line"]: line["verdict"] for line in point.emission_lines}
    assert verdicts == {"[Ar III] 7136": "inconclusive", "[O I] 6300": "inconclusive", "H-beta": "possible"}
    assert {line["line"]: line["verdict"] for line in extended.emission_lines}["[Ar III] 7136"] == "detected"
    assert {line["line"]: line["verdict"] for line in near_neighbor.emission_lines}[
        "H-beta"
    ] == "inconclusive"


def test_an_extended_target_with_a_forbidden_line_stays_glowing_gas_with_its_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A nebula keeps its detected lines and its glowing-gas flag.

    The star rules of the early returns do not touch it: one detected
    forbidden line on an extended target makes it glowing gas, which takes
    the glowing-gas branch before the early returns.
    """
    import astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis as analysis_module

    monkeypatch.setattr(analysis_module, "detect_emission_lines", lambda *_, **__: _raw_emission_lines())
    intensity, _ = _faint_but_real_spectrum()
    corrected = apply_instrument_response(WAVELENGTHS, intensity, RESPONSE)

    analysis = analyze_spectrum(WAVELENGTHS, intensity, corrected, has_wide_trail=True)

    verdicts = {line["line"]: line["verdict"] for line in analysis.emission_lines}
    assert analysis.is_emission_line_source is True
    assert verdicts["[Ar III] 7136"] == "detected"
