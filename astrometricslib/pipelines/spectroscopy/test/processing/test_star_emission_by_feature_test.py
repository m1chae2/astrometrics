"""Purpose: Verify a star's emission lines are measured by the feature test.

Description: On a star's spectrum (not glowing gas) every emission line the
emission-line detector names is measured as a bump with the absorption-feature
test's method: side-band local continuum, the spectrum's own control bumps and
a minimum height. These tests check that a cool star's natural hump is not
called emission, that a real bump is, that glowing gas is still handled by the
emission-line detector, and that the stored table holds one row per line.
"""

import numpy as np

from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import build_features_table
from astrometricslib.pipelines.spectroscopy.processing.emission_line_detector import (
    NEBULA_LINE_GROUPS,
    VERDICT_NEBULA_LIGHT,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import blurred_reference_spectrum
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    EMISSION_ONLY_FEATURES,
    FLAG_IN_AIR_BAND,
    FLAG_SAMPLES_BLANKED,
    NAMED_FEATURES,
    VERDICT_NOT_MEASURABLE,
    detect_named_features,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
    _emission_lines_from_features,
    analyze_spectrum,
)

RESOLUTION_ANGSTROM = 50.0


def _line(rows: list[dict[str, object]], name: str) -> dict[str, object]:
    """Pick one emission line or feature by name.

    Returns
    -------
    row : `dict`
        The entry whose ``"line"`` or ``"feature"`` is `name`.
    """
    return next(row for row in rows if name in (row.get("line"), row.get("feature")))


def _reference_with_noise(
    spectral_type: str, seed: int, noise_fraction: float
) -> tuple[np.ndarray, np.ndarray]:
    """Blur a bundled reference spectrum to the instrument and add noise.

    Returns
    -------
    wavelength_angstrom, intensity : `tuple` [`np.ndarray`, `np.ndarray`]
        The spectrum on an 11 Angstrom grid from 4300 to 8000 Angstroms.
    """
    template_wavelength, template_flux = blurred_reference_spectrum(spectral_type, RESOLUTION_ANGSTROM)
    wavelength = np.arange(4300.0, 8000.0, 11.0)
    flux = np.interp(wavelength, template_wavelength, template_flux)
    flux = flux / np.median(flux) * 1000.0
    noise = np.random.default_rng(seed).normal(0.0, noise_fraction * 1000.0, wavelength.size)
    return wavelength, flux + noise


def test_a_k_stars_own_hump_near_he_ii_4686_is_not_emission() -> None:
    """A K star with no emission is never found at He II 4686."""
    for seed in range(5):
        wavelength, intensity = _reference_with_noise("K0V", seed, 0.004)

        # An extended target is tested for the nebula lines; a star is not.
        analysis = analyze_spectrum(
            wavelength, intensity, intensity, resolution_profile=None, has_wide_trail=True
        )

        line = _line(analysis.emission_lines, "He II 4686")
        assert line["verdict"] not in ("detected", "possible"), seed
        assert line["source"] == "feature_test"
        assert not analysis.is_emission_line_source


def test_a_real_forbidden_line_bump_on_a_smooth_continuum_is_found() -> None:
    """A 10% [S II] bump on a smooth continuum is detected or possible."""
    wavelength = np.arange(4300.0, 8000.0, 11.0)
    continuum = 1000.0 * (1.0 + 0.00004 * (wavelength - 4300.0))
    sigma = RESOLUTION_ANGSTROM / 2.355
    bump = 100.0 * np.exp(-0.5 * ((wavelength - 6724.0) / sigma) ** 2)
    noise = np.random.default_rng(3).normal(0.0, 3.0, wavelength.size)

    features = detect_named_features(
        wavelength, continuum + bump + noise, resolution_element_angstrom=RESOLUTION_ANGSTROM
    )

    entry = _line(features, "[S II] 6717+6731")
    assert entry["kind"] == "emission"
    assert entry["verdict"] in ("detected", "possible")
    assert float(entry["depth"]) > 0.05  # type: ignore[arg-type]
    quiet = _line(features, "[O I] 6300")
    assert quiet["verdict"] not in ("detected", "possible")


def test_every_emission_line_of_the_detector_has_one_feature_test_entry() -> None:
    """Each detector group is a Balmer feature or an emission-only entry."""
    wavelength, intensity = _reference_with_noise("A0V", 1, 0.003)

    features = detect_named_features(wavelength, intensity, resolution_element_angstrom=RESOLUTION_ANGSTROM)
    lines = _emission_lines_from_features(features, [])

    assert [line["line"] for line in lines] == [name for name, _ in NEBULA_LINE_GROUPS]
    assert len({str(entry["feature"]) for entry in features}) == len(features)
    assert {str(feature["name"]) for feature in EMISSION_ONLY_FEATURES} <= {
        str(entry["feature"]) for entry in features
    }


def test_a_line_in_the_air_band_is_not_measurable_not_dropped() -> None:
    """[Ar III] 7136 sits against the water band: it says so."""
    wavelength, intensity = _reference_with_noise("A0V", 2, 0.003)

    features = detect_named_features(wavelength, intensity, resolution_element_angstrom=RESOLUTION_ANGSTROM)

    entry = _line(features, "[Ar III] 7136")
    assert entry["verdict"] == VERDICT_NOT_MEASURABLE
    assert entry["flags"] == [FLAG_IN_AIR_BAND]
    assert _line(_emission_lines_from_features(features, []), "[Ar III] 7136")["verdict"] == "not_measurable"


def test_a_line_the_sky_bands_show_too_stays_nebula_light() -> None:
    """The nebula-light refusal is carried onto the feature row and line."""
    wavelength = np.arange(4300.0, 8000.0, 11.0)
    sigma = RESOLUTION_ANGSTROM / 2.355
    bump = 150.0 * np.exp(-0.5 * ((wavelength - 6724.0) / sigma) ** 2)
    noise = np.random.default_rng(4).normal(0.0, 3.0, wavelength.size)
    features = detect_named_features(
        wavelength, 1000.0 + bump + noise, resolution_element_angstrom=RESOLUTION_ANGSTROM
    )
    refused = [
        {
            "line": "[S II] 6717+6731",
            "members": ["[S II] 6717+6731"],
            "verdict": VERDICT_NEBULA_LIGHT,
            "nebula_light_bands": ["lower"],
            "nebula_light_significance": 6.0,
        }
    ]

    lines = _emission_lines_from_features(features, refused)

    assert _line(lines, "[S II] 6717+6731")["verdict"] == VERDICT_NEBULA_LIGHT
    assert _line(features, "[S II] 6717+6731")["verdict"] == VERDICT_NEBULA_LIGHT
    table = build_features_table(features, lines, None, is_glowing_gas=False)
    rows = [row for row in table if str(row["name"]) == "[S II] 6717+6731"]
    assert len(rows) == 1
    assert "nebula_light" in str(rows[0]["_flags"])


def test_a_star_has_one_table_row_per_emission_line() -> None:
    """The table holds each star line once, from the feature test."""
    wavelength, intensity = _reference_with_noise("G2V", 6, 0.003)

    analysis = analyze_spectrum(wavelength, intensity, intensity)
    extended = analyze_spectrum(wavelength, intensity, intensity, has_wide_trail=True)
    table = build_features_table(analysis.features, analysis.emission_lines, None, is_glowing_gas=False)
    extended_table = build_features_table(
        extended.features, extended.emission_lines, None, is_glowing_gas=False
    )

    names = [str(name) for name in table["name"]]
    assert len(names) == len(set(names))
    # A star is tested for hydrogen and helium emission; an extended target for
    # all, forbidden lines included.
    assert "He II 4686" in names
    assert "[O III] 4959+5007" not in names
    assert "Hydrogen Balmer series (H-alpha)" in names
    assert "[O III] 4959+5007" in [str(name) for name in extended_table["name"]]
    assert not any(" / " in name or "+" in name for name in names if name.startswith("H-"))


def test_glowing_gas_still_uses_the_emission_line_detector() -> None:
    """Emission lines alone keep the detector's entries and no features."""
    wavelength = np.arange(4300.0, 8000.0, 11.0)
    sigma = RESOLUTION_ANGSTROM / 2.355
    flux = 20.0 + np.random.default_rng(7).normal(0.0, 1.0, wavelength.size)
    for center, height in ((4861.0, 300.0), (4959.0, 250.0), (5007.0, 750.0), (6563.0, 400.0)):
        flux += height * np.exp(-0.5 * ((wavelength - center) / sigma) ** 2)

    analysis = analyze_spectrum(wavelength, flux, None)

    assert analysis.is_emission_line_source is True
    assert analysis.features == []
    assert all("source" not in line for line in analysis.emission_lines)
    assert any(line["verdict"] == "detected" for line in analysis.emission_lines)


def test_blanked_samples_in_a_window_keep_the_feature_as_not_measurable() -> None:
    """Blank samples leave He I 5876 and Sodium D listed and flagged."""
    wavelength, intensity = _reference_with_noise("A0V", 5, 0.003)
    intensity = intensity.copy()
    intensity[(wavelength >= 5780.0) & (wavelength <= 5990.0)] = np.nan

    features = detect_named_features(wavelength, intensity, resolution_element_angstrom=RESOLUTION_ANGSTROM)

    expected = {str(feature["name"]) for feature in (*NAMED_FEATURES, *EMISSION_ONLY_FEATURES)}
    assert expected == {str(entry["feature"]) for entry in features}
    for name in ("He I 5876", "Sodium D doublet"):
        entry = _line(features, name)
        assert entry["verdict"] == VERDICT_NOT_MEASURABLE, name
        assert entry["flags"] == [FLAG_SAMPLES_BLANKED], name
    lines = _emission_lines_from_features(features, [])
    assert [line["line"] for line in lines] == [name for name, _ in NEBULA_LINE_GROUPS]
    assert _line(lines, "He I 5876")["verdict"] == VERDICT_NOT_MEASURABLE
    analysis = analyze_spectrum(wavelength, intensity, intensity, has_wide_trail=True)
    table = build_features_table(analysis.features, analysis.emission_lines, None, is_glowing_gas=False)
    rows = dict(zip((str(name) for name in table["name"]), table["verdict"], strict=True))
    for name in ("He I 5876", "Sodium D doublet"):
        assert rows[name] == VERDICT_NOT_MEASURABLE
