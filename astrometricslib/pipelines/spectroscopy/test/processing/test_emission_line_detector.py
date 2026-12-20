"""Tests for the emission-line detector used on glowing-gas targets."""

import numpy as np
import pytest
from scipy.ndimage import gaussian_filter1d

from astrometricslib.pipelines.spectroscopy.processing.emission_line_detector import (
    MAXIMUM_FITTED_WAVELENGTH_ANGSTROM,
    VERDICT_DETECTED,
    VERDICT_NEBULA_LIGHT,
    VERDICT_NOT_COVERED,
    VERDICT_NOT_SEEN,
    VERDICT_POSSIBLE,
    _box_profile,
    detect_emission_lines,
    is_emission_line_source,
    line_half_width_angstrom,
    mark_lines_within_resolution,
    refuse_nebula_light_lines,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum

HALF_WIDTH = 300.0
WAVELENGTHS = np.arange(4200.0, 9500.0, 11.0)


def _nebula_spectrum(noise: float, seed: int, oiii: float = 40.0, halpha: float = 25.0) -> np.ndarray:
    """Build a faint continuum plus [O III] and H-alpha boxes with noise.

    Returns
    -------
    spectrum : `numpy.ndarray`
        The synthetic brightness on `WAVELENGTHS`.
    """
    generator = np.random.default_rng(seed)
    continuum = 10.0 + 0.0005 * (WAVELENGTHS - 4200.0)
    spectrum = continuum + oiii * _box_profile(WAVELENGTHS, 4990.0, HALF_WIDTH, 15.0)
    spectrum += halpha * _box_profile(WAVELENGTHS, 6570.0, HALF_WIDTH, 15.0)
    return spectrum + generator.normal(0.0, noise, WAVELENGTHS.size)


def _by_member(lines: list[dict[str, object]], member: str) -> dict[str, object]:
    """Find the entry that contains a named line.

    Returns
    -------
    entry : `dict`
        The result entry whose members include the name.
    """
    return next(entry for entry in lines if member in entry["members"])  # type: ignore[operator]


def test_finds_the_two_humps_of_a_nebula() -> None:
    """A nebula-like spectrum gives detected [O III] and H-alpha blends."""
    lines = detect_emission_lines(WAVELENGTHS, _nebula_spectrum(1.0, 1), HALF_WIDTH)
    assert _by_member(lines, "[O III] 4959+5007")["verdict"] == VERDICT_DETECTED
    assert _by_member(lines, "H-alpha + [N II]")["verdict"] == VERDICT_DETECTED
    assert is_emission_line_source(lines)


def test_overlapping_boxes_are_reported_as_a_blend() -> None:
    """H-beta and [O III] are too alike at this width and are joined."""
    lines = detect_emission_lines(WAVELENGTHS, _nebula_spectrum(1.0, 2), HALF_WIDTH)
    blend = _by_member(lines, "[O III] 4959+5007")
    assert blend["is_blend"]
    assert "H-beta" in blend["members"]  # type: ignore[operator]


def test_amplitude_is_recovered() -> None:
    """The blend amplitude is close to what was put in."""
    lines = detect_emission_lines(WAVELENGTHS, _nebula_spectrum(0.5, 3, oiii=40.0), HALF_WIDTH)
    blend = _by_member(lines, "[O III] 4959+5007")
    assert abs(float(blend["amplitude"]) - 40.0) < 6.0  # type: ignore[arg-type]


def test_noise_only_spectrum_finds_nothing() -> None:
    """A spectrum with no lines is never called an emission source."""
    false_alarms = 0
    for seed in range(40):
        generator = np.random.default_rng(seed)
        spectrum = 10.0 + generator.normal(0.0, 1.0, WAVELENGTHS.size)
        lines = detect_emission_lines(WAVELENGTHS, spectrum, HALF_WIDTH)
        false_alarms += sum(1 for entry in lines if entry["verdict"] == VERDICT_DETECTED)
    assert false_alarms == 0


def test_smooth_star_with_dips_is_not_an_emission_source() -> None:
    """A cooling continuum with absorption dips has no detected humps."""
    spectrum = 100.0 * np.exp(-((WAVELENGTHS - 4500.0) / 3500.0)) + 20.0
    for center in (4861.0, 6563.0):
        spectrum -= 8.0 * np.exp(-0.5 * ((WAVELENGTHS - center) / 15.0) ** 2)
    spectrum += np.random.default_rng(5).normal(0.0, 0.5, WAVELENGTHS.size)
    assert not is_emission_line_source(detect_emission_lines(WAVELENGTHS, spectrum, HALF_WIDTH))


def test_light_above_the_limit_is_ignored() -> None:
    """A hump beyond 8000 A changes nothing, since that range is not fitted."""
    base = _nebula_spectrum(1.0, 6)
    boosted = base + 60.0 * _box_profile(WAVELENGTHS, 9000.0, HALF_WIDTH, 15.0)
    first = detect_emission_lines(WAVELENGTHS, base, HALF_WIDTH)
    second = detect_emission_lines(WAVELENGTHS, boosted, HALF_WIDTH)
    assert first == second
    assert MAXIMUM_FITTED_WAVELENGTH_ANGSTROM.default == pytest.approx(8000.0)


def test_lines_outside_the_spectrum_are_not_covered() -> None:
    """A blue-only spectrum reports the red lines as not covered."""
    blue = WAVELENGTHS < 5200.0
    lines = detect_emission_lines(WAVELENGTHS[blue], _nebula_spectrum(1.0, 7)[blue], HALF_WIDTH)
    assert _by_member(lines, "[S II] 6717+6731")["verdict"] == VERDICT_NOT_COVERED


def test_short_spectrum_returns_nothing() -> None:
    """Too few samples means no fit is attempted."""
    assert detect_emission_lines(WAVELENGTHS[:10], np.ones(10), HALF_WIDTH) == []


def test_second_order_ghost_is_listed() -> None:
    """Each entry says where its second-order copy would land."""
    lines = detect_emission_lines(WAVELENGTHS, _nebula_spectrum(1.0, 8), HALF_WIDTH)
    ghost = float(_by_member(lines, "He II 4686")["second_order_ghost_angstrom"])  # type: ignore[arg-type]
    assert ghost == pytest.approx(2 * 4686.0)


def test_half_width_comes_from_box_width_and_sampling() -> None:
    """The half-width is half the box width times Angstroms per pixel."""
    assert line_half_width_angstrom(WAVELENGTHS, 37.0) == pytest.approx(0.5 * 37.0 * 11.0)


def test_analysis_replaces_classification_for_a_spectrum_of_emission_lines() -> None:
    """A spectrum of emission lines is glowing gas with no stellar type.

    The spectrum alone decides: the analysis takes no catalog object kind.
    """
    analysis = analyze_spectrum(
        WAVELENGTHS,
        _nebula_spectrum(0.3, 9),
        None,
        extraction_box_width_px=2.0 * HALF_WIDTH / 11.0,
    )
    assert analysis.is_emission_line_source
    assert analysis.classification["spectral_type"] == "Unknown"
    assert "glowing gas" in str(analysis.classification["reason"])
    assert analysis.features == []


def test_analysis_does_not_call_a_featureless_spectrum_extended() -> None:
    """Without emission lines a spectrum is not extended."""
    rng = np.random.default_rng(11)
    analysis = analyze_spectrum(
        WAVELENGTHS,
        1.0 + 0.05 * rng.normal(size=WAVELENGTHS.size),
        None,
        extraction_box_width_px=2.0 * HALF_WIDTH / 11.0,
    )
    assert not analysis.is_emission_line_source
    assert "extended object" not in str(analysis.classification["reason"])
    assert "glowing gas" not in str(analysis.classification["reason"])
    assert analysis.features != []


# ---------------------------------------------------------- a Be-like star

BE_WAVELENGTHS = np.arange(3800.0, 10000.0, 11.0)
BE_RESOLUTION_ELEMENT = 27.6
BE_HALF_WIDTH = 38.7  # 7 pixel box times 11 A per pixel, halved


def _be_star_spectrum(
    halpha: float, hbeta: float, noise: float, seed: int, noise_correlation_samples: float = 1.5
) -> np.ndarray:
    """Build a hot star's spectrum with known emission and known noise.

    The continuum falls steeply to the red and is far from a quadratic over
    the whole range (a strong curve, as for gamma Cas). Emission is added as
    exact boxes of the detector's own shape, so the amplitudes put in are the
    amplitudes the detector should return. The noise is smoothed white noise
    (neighboring samples share it, as in a real extracted spectrum) scaled to
    the stated standard deviation.

    Parameters
    ----------
    halpha : `float`
        The H-alpha + [N II] box height, in the spectrum's units.
    hbeta : `float`
        The H-beta box height.
    noise : `float`
        The standard deviation of the noise, after smoothing.
    seed : `int`
        The seed of the random generator.
    noise_correlation_samples : `float`, optional
        The width, in samples, of the Gaussian that smooths the noise.

    Returns
    -------
    spectrum : `numpy.ndarray`
        The brightness on `BE_WAVELENGTHS`.
    """
    scaled = BE_WAVELENGTHS / 5500.0
    continuum = 1.0 * scaled**-4.0 + 0.3 * np.exp(-0.5 * ((BE_WAVELENGTHS - 4300.0) / 400.0) ** 2)
    blur_sigma = BE_RESOLUTION_ELEMENT / 2.355
    spectrum = continuum + halpha * _box_profile(BE_WAVELENGTHS, 6563.0, BE_HALF_WIDTH, blur_sigma)
    spectrum += hbeta * _box_profile(BE_WAVELENGTHS, 4861.0, BE_HALF_WIDTH, blur_sigma)
    white = np.random.default_rng(seed).normal(size=BE_WAVELENGTHS.size)
    smooth = gaussian_filter1d(white, noise_correlation_samples)
    return spectrum + noise * smooth / smooth.std()


def test_a_be_star_halpha_emission_is_found_with_the_right_amplitude_and_error() -> None:
    """H-alpha of a hot star on a strongly curved continuum is detected.

    The emission box is 0.3 high and the noise is 0.004 (smoothed). One
    quadratic over the whole spectrum cannot follow the curved continuum;
    its misfit (about 0.1) was read as noise, and the error came out near
    0.8 for every line. With a continuum fitted near each line, the error
    must be a few times the noise and the amplitude within three errors of
    the truth.
    """
    spectrum = _be_star_spectrum(halpha=0.3, hbeta=0.0, noise=0.004, seed=3)
    lines = detect_emission_lines(BE_WAVELENGTHS, spectrum, BE_HALF_WIDTH, BE_RESOLUTION_ELEMENT)
    entry = _by_member(lines, "H-alpha + [N II]")

    assert entry["verdict"] == VERDICT_DETECTED
    assert float(entry["amplitude_uncertainty"]) < 0.05  # type: ignore[arg-type]
    assert abs(float(entry["amplitude"]) - 0.3) < 3.0 * float(entry["amplitude_uncertainty"])  # type: ignore[arg-type]


def test_a_second_known_emission_line_of_a_be_star_is_found_too() -> None:
    """H-beta emission of 0.05 over noise of 0.004 is detected too."""
    spectrum = _be_star_spectrum(halpha=0.3, hbeta=0.05, noise=0.004, seed=4)
    lines = detect_emission_lines(BE_WAVELENGTHS, spectrum, BE_HALF_WIDTH, BE_RESOLUTION_ELEMENT)
    hbeta = _by_member(lines, "H-beta")

    assert hbeta["verdict"] == VERDICT_DETECTED
    assert abs(float(hbeta["amplitude"]) - 0.05) < 3.0 * float(hbeta["amplitude_uncertainty"])  # type: ignore[arg-type]
    assert is_emission_line_source(lines)


def test_a_curved_continuum_with_noise_only_has_no_detected_line() -> None:
    """A curved continuum with only noise gives no detected line."""
    detected = 0
    for seed in range(30):
        spectrum = _be_star_spectrum(0.0, 0.0, 0.004, 100 + seed)
        lines = detect_emission_lines(BE_WAVELENGTHS, spectrum, BE_HALF_WIDTH, BE_RESOLUTION_ELEMENT)
        detected += sum(1 for entry in lines if entry["verdict"] == VERDICT_DETECTED)
    assert detected == 0


def _band_spectrum(oiii: float, seed: int) -> np.ndarray:
    """Build a sky band spectrum: a flat level plus an optional [O III] box.

    Returns
    -------
    spectrum : `numpy.ndarray`
        The synthetic band level on `WAVELENGTHS`.
    """
    generator = np.random.default_rng(seed)
    level = 10.0 + oiii * _box_profile(WAVELENGTHS, 4990.0, HALF_WIDTH, 15.0)
    return level + generator.normal(0.0, 1.0, WAVELENGTHS.size)


def test_a_line_in_a_sky_band_and_in_the_star_is_refused_as_nebula_light() -> None:
    """Refuse the star's [O III] seen in one band; keep H-alpha."""
    star = _nebula_spectrum(1.0, 11)
    star_lines = detect_emission_lines(WAVELENGTHS, star, HALF_WIDTH)
    assert _by_member(star_lines, "[O III] 4959+5007")["verdict"] == VERDICT_DETECTED

    checked = refuse_nebula_light_lines(
        star_lines, WAVELENGTHS, _band_spectrum(15.0, 12), _band_spectrum(0.0, 13), HALF_WIDTH
    )

    oiii = _by_member(checked, "[O III] 4959+5007")
    assert oiii["verdict"] == VERDICT_NEBULA_LIGHT
    assert oiii["nebula_light_bands"] == ["lower"]
    assert float(oiii["nebula_light_significance"]) >= 3.0  # type: ignore[arg-type]
    assert _by_member(checked, "H-alpha + [N II]")["verdict"] == VERDICT_DETECTED


def test_either_band_is_enough_to_refuse_a_line() -> None:
    """A bump in the upper band alone refuses the line too."""
    star_lines = detect_emission_lines(WAVELENGTHS, _nebula_spectrum(1.0, 14), HALF_WIDTH)
    checked = refuse_nebula_light_lines(
        star_lines, WAVELENGTHS, _band_spectrum(0.0, 15), _band_spectrum(15.0, 16), HALF_WIDTH
    )
    oiii = _by_member(checked, "[O III] 4959+5007")
    assert oiii["verdict"] == VERDICT_NEBULA_LIGHT
    assert oiii["nebula_light_bands"] == ["upper"]


def test_a_real_stellar_line_absent_from_both_bands_is_kept() -> None:
    """Quiet bands leave every star line as it was."""
    star_lines = detect_emission_lines(WAVELENGTHS, _nebula_spectrum(1.0, 17), HALF_WIDTH)
    before = [dict(entry) for entry in star_lines]

    checked = refuse_nebula_light_lines(
        star_lines, WAVELENGTHS, _band_spectrum(0.0, 18), _band_spectrum(0.0, 19), HALF_WIDTH
    )

    assert checked == before
    assert star_lines == before


def test_bands_with_no_usable_pixels_refuse_nothing() -> None:
    """A band that is all NaN (too few sky pixels) cannot refuse a line."""
    star_lines = detect_emission_lines(WAVELENGTHS, _nebula_spectrum(1.0, 20), HALF_WIDTH)
    empty = np.full(WAVELENGTHS.size, np.nan)
    checked = refuse_nebula_light_lines(star_lines, WAVELENGTHS, empty, empty, HALF_WIDTH)
    assert checked == star_lines


# Sky bands beside a bright Be star: a flat sky pedestal plus a small part of
# the star's own light, H-alpha included, spilling out of the reading box.
_SPILL_FRACTION = 0.002
_PEDESTAL = 0.0005


def _spilled_band(star: np.ndarray, seed: int, nebula_halpha: float = 0.0) -> np.ndarray:
    """Build a band level: a pedestal, the star's spill and nebula H-alpha.

    Returns
    -------
    band : `numpy.ndarray`
        The band level on `BE_WAVELENGTHS`.
    """
    generator = np.random.default_rng(seed)
    blur_sigma = BE_RESOLUTION_ELEMENT / 2.355
    nebula = nebula_halpha * _box_profile(BE_WAVELENGTHS, 6563.0, BE_HALF_WIDTH, blur_sigma)
    return _PEDESTAL + _SPILL_FRACTION * star + nebula + generator.normal(0.0, 2e-6, BE_WAVELENGTHS.size)


def test_a_be_star_line_that_spills_into_the_bands_is_kept() -> None:
    """H-alpha in the bands that the star's spill explains is the star's own.

    Without the star's spectrum no spill is taken off, and the same band
    bump refuses the line: the gamma Cas case before the fix.
    """
    star = _be_star_spectrum(halpha=0.3, hbeta=0.0, noise=0.004, seed=5)
    star_lines = detect_emission_lines(BE_WAVELENGTHS, star, BE_HALF_WIDTH, BE_RESOLUTION_ELEMENT)
    lower, upper = _spilled_band(star, 6), _spilled_band(star, 7)

    kept = refuse_nebula_light_lines(
        star_lines, BE_WAVELENGTHS, lower, upper, BE_HALF_WIDTH, BE_RESOLUTION_ELEMENT, star_intensity=star
    )
    refused = refuse_nebula_light_lines(
        star_lines, BE_WAVELENGTHS, lower, upper, BE_HALF_WIDTH, BE_RESOLUTION_ELEMENT
    )

    assert _by_member(kept, "H-alpha + [N II]")["verdict"] == VERDICT_DETECTED
    assert _by_member(refused, "H-alpha + [N II]")["verdict"] == VERDICT_NEBULA_LIGHT


def test_nebula_light_beyond_the_spill_is_still_refused() -> None:
    """A band whose H-alpha is far above the star's spill refuses the line."""
    star = _be_star_spectrum(halpha=0.3, hbeta=0.0, noise=0.004, seed=8)
    star_lines = detect_emission_lines(BE_WAVELENGTHS, star, BE_HALF_WIDTH, BE_RESOLUTION_ELEMENT)
    # The spill alone puts about 0.0006 of H-alpha in a band; the nebula
    # adds 0.01.
    lower = _spilled_band(star, 9, nebula_halpha=0.01)
    upper = _spilled_band(star, 10)

    checked = refuse_nebula_light_lines(
        star_lines, BE_WAVELENGTHS, lower, upper, BE_HALF_WIDTH, BE_RESOLUTION_ELEMENT, star_intensity=star
    )

    entry = _by_member(checked, "H-alpha + [N II]")
    assert entry["verdict"] == VERDICT_NEBULA_LIGHT
    assert entry["nebula_light_bands"] == ["lower"]


def test_a_faint_star_behind_a_nebula_keeps_its_refusal_with_the_spill_test() -> None:
    """A faint star spills nothing, so a band's nebula line still refuses."""
    star = _nebula_spectrum(1.0, 11)
    star_lines = detect_emission_lines(WAVELENGTHS, star, HALF_WIDTH)
    checked = refuse_nebula_light_lines(
        star_lines,
        WAVELENGTHS,
        _band_spectrum(15.0, 12),
        _band_spectrum(0.0, 13),
        HALF_WIDTH,
        star_intensity=star,
    )
    assert _by_member(checked, "[O III] 4959+5007")["verdict"] == VERDICT_NEBULA_LIGHT


def _entry(members: list[str], verdict: str) -> dict[str, object]:
    """Make a minimal detector entry for the rule tests.

    Returns
    -------
    entry : `dict`
        An entry with the given members and verdict.
    """
    return {"line": " / ".join(members), "members": members, "verdict": verdict, "significance": 6.0}


def test_airglow_alone_does_not_make_glowing_gas() -> None:
    """[O I] 6300 and H-alpha are not enough; [O III] and H-alpha are."""
    assert not is_emission_line_source([
        _entry(["[O I] 6300"], VERDICT_DETECTED),
        _entry(["H-alpha + [N II]"], VERDICT_DETECTED),
    ])
    assert is_emission_line_source([
        _entry(["[O III] 4959+5007"], VERDICT_DETECTED),
        _entry(["H-alpha + [N II]"], VERDICT_DETECTED),
    ])
    assert is_emission_line_source([
        _entry(["[O I] 6300", "H-alpha + [N II]"], VERDICT_DETECTED),
        _entry(["[S II] 6717+6731"], VERDICT_DETECTED),
    ])


def test_an_extended_target_with_one_strong_oxygen_line_is_glowing_gas() -> None:
    """One detected [O III] line or blend is enough on a wide trail."""
    oiii = [_entry(["[O III] 4959+5007"], VERDICT_DETECTED)]
    blend = [_entry(["H-beta", "[O III] 4959+5007"], VERDICT_DETECTED)]
    assert is_emission_line_source(oiii, has_wide_trail=True)
    assert is_emission_line_source(blend, has_wide_trail=True)


def test_a_point_source_with_one_strong_oxygen_line_is_not_glowing_gas() -> None:
    """The two-line rule still holds for a point source."""
    assert not is_emission_line_source([_entry(["[O III] 4959+5007"], VERDICT_DETECTED)])
    assert not is_emission_line_source(
        [_entry(["[O III] 4959+5007"], VERDICT_DETECTED)], has_wide_trail=False
    )


def test_an_extended_target_with_only_hydrogen_or_airglow_is_not_glowing_gas() -> None:
    """Hydrogen and [O I] 6300 do not meet the one-line rule."""
    assert not is_emission_line_source([_entry(["H-alpha + [N II]"], VERDICT_DETECTED)], True)
    assert not is_emission_line_source([_entry(["H-beta"], VERDICT_DETECTED)], True)
    assert not is_emission_line_source([_entry(["[O I] 6300"], VERDICT_DETECTED)], True)


def test_an_extended_target_needs_the_oxygen_line_to_be_detected() -> None:
    """A possible [O III] line does not count, even on an extended target."""
    assert not is_emission_line_source([_entry(["[O III] 4959+5007"], VERDICT_POSSIBLE)], True)


def _helium_line(verdict: str = VERDICT_POSSIBLE, significance: float = 4.1) -> dict[str, object]:
    """Make a He I 5876 emission entry, at a given significance.

    Returns
    -------
    entry : `dict`
        The entry.
    """
    entry = _entry(["He I 5876"], verdict)
    entry.update({"line": "He I 5876", "rest_wavelengths_angstrom": [5876.0], "significance": significance})
    return entry


def _sodium_feature(verdict: str = "detected") -> dict[str, object]:
    """Make a Sodium D doublet entry like the absorption-feature test's.

    Returns
    -------
    feature : `dict`
        The entry.
    """
    return {
        "feature": "Sodium D doublet",
        "kind": "absorption",
        "wavelength_angstrom": 5893.0,
        "verdict": verdict,
        "blended_with": None,
    }


def test_a_possible_helium_line_keeps_its_verdict_and_is_marked_blended_with_sodium_d() -> None:
    """He I 5876, 17 A from Sodium D: both keep their fit, name each other."""
    sodium = _sodium_feature()

    checked = mark_lines_within_resolution([_helium_line()], [sodium], 30.0)

    assert checked[0]["verdict"] == VERDICT_POSSIBLE
    assert checked[0]["significance"] == pytest.approx(4.1)
    assert "not_a_star_line" not in checked[0]
    assert checked[0]["blended_with"] == "Sodium D doublet"
    assert sodium["blended_with"] == "He I 5876"


def test_a_line_is_marked_blended_whatever_the_partner_feature_verdict() -> None:
    """The two cannot be told apart even if the feature was not found."""
    for verdict in ("not_detected", "inconclusive", "not_measurable"):
        sodium = _sodium_feature(verdict)

        checked = mark_lines_within_resolution([_helium_line()], [sodium], 30.0)

        assert checked[0]["blended_with"] == "Sodium D doublet"
        assert sodium["blended_with"] == "He I 5876"


def test_a_line_farther_than_one_resolution_element_is_not_marked() -> None:
    """At 11 A per element, 17 A apart is resolved; far lines are alone."""
    sodium = _sodium_feature()
    far_line = _entry(["[S II] 6717+6731"], VERDICT_DETECTED)
    far_line["rest_wavelengths_angstrom"] = [6724.0]

    checked = mark_lines_within_resolution([_helium_line(), far_line], [sodium], 11.0)
    checked_far = mark_lines_within_resolution([far_line], [sodium], 30.0)

    assert "blended_with" not in checked[0]
    assert "blended_with" not in checked[1]
    assert "blended_with" not in checked_far[0]
    assert sodium["blended_with"] is None


def test_the_same_line_seen_as_absorption_and_emission_is_not_a_blend() -> None:
    """H-alpha emission over the H-alpha feature is one line, not two."""
    line = _entry(["H-alpha + [N II]"], VERDICT_DETECTED)
    line["rest_wavelengths_angstrom"] = [6563.0]
    feature = {
        "feature": "Hydrogen Balmer series (H-alpha)",
        "kind": "absorption",
        "wavelength_angstrom": 6563.0,
        "verdict": "detected",
    }

    checked = mark_lines_within_resolution([line], [feature], 30.0)

    assert "blended_with" not in checked[0]
    assert "blended_with" not in feature


def test_a_not_seen_line_is_never_marked() -> None:
    """Only a detected or possible line has anything to tell apart."""
    checked = mark_lines_within_resolution([_helium_line(VERDICT_NOT_SEEN, 1.0)], [_sodium_feature()], 30.0)

    assert "blended_with" not in checked[0]


def test_analysis_does_not_test_a_forbidden_line_on_a_star_and_gives_no_e() -> None:
    """A [S II] bump on a star is not tested: no row, no "e"."""
    blur_sigma = BE_RESOLUTION_ELEMENT / 2.355
    star = _be_star_spectrum(halpha=0.0, hbeta=0.0, noise=0.004, seed=22)
    star = star + 0.1 * _box_profile(BE_WAVELENGTHS, 6724.0, BE_HALF_WIDTH, blur_sigma)
    own_verdict = _by_member(
        detect_emission_lines(BE_WAVELENGTHS, star, BE_HALF_WIDTH, BE_RESOLUTION_ELEMENT), "[S II] 6717+6731"
    )["verdict"]
    assert own_verdict in (VERDICT_DETECTED, VERDICT_POSSIBLE)

    analysis = analyze_spectrum(BE_WAVELENGTHS, star, None, extraction_box_width_px=7.0)

    assert all("[S II] 6717+6731" not in line["members"] for line in analysis.emission_lines)  # type: ignore[operator]
    assert not any("[S II]" in str(feature["feature"]) for feature in analysis.features)
    assert not analysis.is_emission_line_source
    assert not analysis.classification.get("is_emission_line_star")
    assert not str(analysis.classification["spectral_type"]).endswith("e")


def test_each_fitted_line_reports_the_continuum_under_it() -> None:
    """The fitted continuum is on the spectrum's own scale, under the line."""
    spectrum = _be_star_spectrum(halpha=0.3, hbeta=0.0, noise=0.004, seed=23)
    lines = detect_emission_lines(BE_WAVELENGTHS, spectrum, BE_HALF_WIDTH, BE_RESOLUTION_ELEMENT)
    entry = _by_member(lines, "H-alpha + [N II]")
    expected = (6563.0 / 5500.0) ** -4.0
    assert float(entry["continuum"]) == pytest.approx(expected, rel=0.02)  # type: ignore[arg-type]
