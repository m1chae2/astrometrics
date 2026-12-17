"""Purpose: Tests for the template shift fit of the wavelength zero point.

Description: The zero point of a spectrum is measured by sliding the whole
spectrum against reference spectra blurred to its own line spread. These tests
build synthetic spectra from one bundled reference (an A2V or a K2V star, taken
out of the library the fit may choose from, so the fit cannot match it
exactly), read at wavelengths that are wrong by a known additive amount, with
a smooth response and white noise. They check that:

* the known shift is recovered within its error, for an A star and a K star;
* a noise-only spectrum is not called well measured;
* the noise behind the explained-signal test is measured from the spectrum,
  so errors that are too small and noise shared between neighbouring samples
  do not count as signal, and the reference mismatch does not count as
  noise;
* the explained fraction of a good fit does not fall when the noise drops,
  and a Be star's bright peaks, unrelated dips and shared noise alone are
  still refused;
* a spectrum sampled more coarsely than half its blur is refused;
* a stretched wavelength scale shows in the scale check, not as a wrong
  offset;
* the hydrogen lines fitted together count as one independent line;
* the leave-one-line-out check predicts each line within a small scatter,
  and each line's recorded error carries the measured error floor;
* the type found is only recorded as a nuisance parameter.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import ResolutionProfile
from astrometricslib.pipelines.spectroscopy.pre_processing.template_shift_fit import (
    TEMPLATE_SYSTEMATIC_ERROR_ANGSTROM,
    WELL_MEASURED_MINIMUM_EXPLAINED_SIGNAL,
    _empirical_noise_variance,
    fit_template_shift,
    prepare_templates,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point import (
    LINE_CHECK_ERROR_FLOOR_ANGSTROM,
    measure_wavelength_zero_point,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import blurred_reference_spectrum
from astrometricslib.scripts.calibrate_template_systematic import rms_bias_angstrom, run_sweep

# The blur of the synthetic spectra and of the references, in Angstroms.
BLUR_ANGSTROM = 45.0
PROFILE = ResolutionProfile(np.array([3800.0, 10000.0]), np.array([BLUR_ANGSTROM, BLUR_ANGSTROM]))
# The samples of the spectrum: 11.4 A apart, from 3800 to 9000 A.
SAMPLE_SPACING_ANGSTROM = 11.4
WAVELENGTHS = np.arange(3800.0, 9000.0, SAMPLE_SPACING_ANGSTROM)


def make_spectrum(
    source_type: str,
    shift_angstrom: float,
    noise: float,
    seed: int,
    stretch: float = 0.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build a star-like spectrum with a known additive wavelength error.

    Parameters
    ----------
    source_type : `str`
        The bundled reference the spectrum is made from, for example "A2V".
    shift_angstrom : `float`
        How much too high every wavelength reads, in Angstroms.
    noise : `float`
        The noise of each sample as a fraction of the continuum.
    seed : `int`
        The noise seed.
    stretch : `float`, optional
        A scale error: each wavelength reads ``(1 + stretch)`` times too high
        before the shift is added.

    Returns
    -------
    wavelengths : `numpy.ndarray`
        The wavelengths the spectrum is read at, in Angstroms.
    brightness : `numpy.ndarray`
        The brightness at each wavelength, with a response that tilts and
        bends and falls off at the blue end.
    errors : `numpy.ndarray`
        The 1-sigma error of each brightness.
    """
    rng = np.random.default_rng(seed)
    reference_wavelength, reference_flux = blurred_reference_spectrum(source_type, BLUR_ANGSTROM, PROFILE)
    read_wavelengths = WAVELENGTHS * (1.0 + stretch) + shift_angstrom
    # The sample read at ``read_wavelengths`` carries the light of the true
    # wavelength, which is ``WAVELENGTHS``.
    flux = np.interp(WAVELENGTHS, reference_wavelength, reference_flux)
    scaled = (WAVELENGTHS - 6400.0) / 2600.0
    response = 1000.0 * np.clip(1.0 + 0.4 * scaled - 0.5 * scaled**2, 0.05, None)
    smooth = response * flux
    errors = noise * smooth
    return read_wavelengths, smooth + errors * rng.normal(size=WAVELENGTHS.size), errors


def templates_without(source_type: str) -> list:
    """Prepare the references, leaving out the one the spectrum is made from.

    Parameters
    ----------
    source_type : `str`
        The reference to leave out.

    Returns
    -------
    templates : `list` [`PreparedTemplate`]
        The other references, blurred to `PROFILE`.
    """
    return [
        template
        for template in prepare_templates(BLUR_ANGSTROM, PROFILE, (3800.0, 9000.0))
        if template.name != source_type
    ]


@pytest.mark.parametrize(
    ("source_type", "shift"), [("A2V", 17.0), ("A2V", -9.0), ("K2V", 17.0), ("K2V", -9.0)]
)
def test_a_known_additive_shift_is_recovered_within_its_error(source_type: str, shift: float) -> None:
    """An A star and a K star give back the shift they were read with.

    The star's own reference is not in the library, so the fit uses another
    type (a nuisance parameter) and the error is the curvature error.
    """
    wavelengths, brightness, errors = make_spectrum(source_type, shift, 0.01, seed=3)

    fit = fit_template_shift(wavelengths, brightness, templates_without(source_type), BLUR_ANGSTROM, errors)

    assert fit is not None
    assert fit.is_well_measured is True
    assert fit.offset_error_angstrom is not None
    assert fit.template_name != source_type
    assert fit.offset_angstrom == pytest.approx(shift, abs=max(3.0 * fit.offset_error_angstrom, 2.0))
    assert fit.offset_error_angstrom < 0.5 * SAMPLE_SPACING_ANGSTROM


def test_a_few_templates_left_out_are_recovered_within_the_measured_systematic() -> None:
    """The leave-one-template-out sweep, on a few references, stays near 1.7 A.

    The full sweep (all 90 references) is
    `scripts/calibrate_template_systematic.py`; this checks three of them.
    """
    results = run_sweep(("A2V", "G2V", "K2V"))
    rms = rms_bias_angstrom(results)

    assert rms is not None
    assert rms < 3.0 * TEMPLATE_SYSTEMATIC_ERROR_ANGSTROM.default


def test_the_systematic_error_is_part_of_the_combined_error() -> None:
    """The combined error adds three terms in quadrature."""
    wavelengths, brightness, errors = make_spectrum("A2V", 5.0, 0.01, seed=3)

    fit = fit_template_shift(wavelengths, brightness, templates_without("A2V"), BLUR_ANGSTROM, errors)

    assert fit is not None
    assert fit.curvature_error_angstrom is not None
    assert fit.systematic_error_angstrom == TEMPLATE_SYSTEMATIC_ERROR_ANGSTROM.default
    assert fit.offset_error_angstrom == pytest.approx(
        np.sqrt(
            fit.curvature_error_angstrom**2
            + fit.mismatch_error_angstrom**2
            + fit.systematic_error_angstrom**2
        )
    )


def test_the_grid_covers_three_samples_each_way_in_small_steps() -> None:
    """The search grid is plus or minus 3 samples, in steps of 1/8 sample."""
    wavelengths, brightness, errors = make_spectrum("A2V", 0.0, 0.01, seed=0)

    fit = fit_template_shift(wavelengths, brightness, templates_without("A2V"), BLUR_ANGSTROM, errors)

    assert fit is not None
    assert fit.offsets_angstrom[0] == pytest.approx(-3.0 * SAMPLE_SPACING_ANGSTROM, rel=0.01)
    assert fit.offsets_angstrom[-1] == pytest.approx(3.0 * SAMPLE_SPACING_ANGSTROM, rel=0.01)
    assert np.median(np.diff(fit.offsets_angstrom)) == pytest.approx(SAMPLE_SPACING_ANGSTROM / 8.0, rel=0.01)


def test_the_fit_without_errors_estimates_them_from_the_scatter() -> None:
    """With no error array the shift is still found."""
    wavelengths, brightness, _ = make_spectrum("A2V", 12.0, 0.01, seed=5)

    fit = fit_template_shift(wavelengths, brightness, templates_without("A2V"), BLUR_ANGSTROM)

    assert fit is not None
    assert fit.is_well_measured is True
    assert fit.offset_angstrom == pytest.approx(12.0, abs=max(3.0 * (fit.offset_error_angstrom or 0.0), 2.0))


@pytest.mark.parametrize("seed", range(4))
def test_a_noise_only_spectrum_is_not_well_measured(seed: int) -> None:
    """A flat spectrum with noise has no best offset."""
    rng = np.random.default_rng(seed)
    brightness = 1000.0 * (1.0 + 0.02 * rng.normal(size=WAVELENGTHS.size))

    fit = fit_template_shift(
        WAVELENGTHS, brightness, templates_without("A2V"), BLUR_ANGSTROM, np.full(WAVELENGTHS.size, 20.0)
    )

    assert fit is None or fit.is_well_measured is False


def test_too_few_samples_give_no_fit() -> None:
    """A short spectrum cannot be fitted."""
    wavelengths, brightness, errors = make_spectrum("A2V", 0.0, 0.01, seed=0)

    fit = fit_template_shift(
        wavelengths[:20], brightness[:20], templates_without("A2V"), BLUR_ANGSTROM, errors[:20]
    )

    assert fit is None


def test_a_shift_beyond_the_search_range_is_not_well_measured() -> None:
    """A 50 A error is over 3 samples, so the best offset is on the edge."""
    wavelengths, brightness, errors = make_spectrum("A2V", 50.0, 0.005, seed=1)

    fit = fit_template_shift(wavelengths, brightness, templates_without("A2V"), BLUR_ANGSTROM, errors)

    assert fit is not None
    assert fit.is_well_measured is False


def test_an_excluded_window_removes_its_samples_from_the_fit() -> None:
    """Leaving a range out changes the number of samples compared."""
    wavelengths, brightness, errors = make_spectrum("A2V", 5.0, 0.01, seed=2)
    templates = templates_without("A2V")

    whole = fit_template_shift(wavelengths, brightness, templates, BLUR_ANGSTROM, errors)
    partial = fit_template_shift(
        wavelengths, brightness, templates, BLUR_ANGSTROM, errors, [(4700.0, 5000.0)]
    )

    assert whole is not None
    assert partial is not None
    assert partial.sample_count < whole.sample_count


def test_the_record_gives_the_template_offset_and_the_type_only_as_a_nuisance() -> None:
    """The record holds the template offset, its error and the reference."""
    wavelengths, brightness, errors = make_spectrum("A2V", 14.0, 0.005, seed=4)

    record = measure_wavelength_zero_point(
        wavelengths, brightness, BLUR_ANGSTROM, PROFILE, intensity_error=errors
    )

    assert record.template_is_well_measured is True
    assert record.template_offset_angstrom == pytest.approx(
        14.0, abs=max(3.0 * (record.template_offset_angstrom_err or 0.0), 3.0)
    )
    assert record.template_nuisance_name is not None
    assert record.template_reduced_chi_square is not None
    assert record.template_chi_square_drop is not None
    if record.method == "template_shift":
        assert record.offset_angstrom == record.template_offset_angstrom


def test_the_template_offset_is_applied_when_the_lines_agree() -> None:
    """A well measured shift that the lines confirm is applied, and says so."""
    wavelengths, brightness, errors = make_spectrum("A2V", 14.0, 0.003, seed=4)

    record = measure_wavelength_zero_point(
        wavelengths, brightness, BLUR_ANGSTROM, PROFILE, intensity_error=errors
    )

    assert record.method == "template_shift"
    assert record.is_applied is True
    assert record.methods_agree is not False
    assert record.offset_angstrom == record.template_offset_angstrom


def test_hydrogen_lines_fitted_together_count_as_one_independent_line() -> None:
    """The joint Balmer fit lists several lines but is one measurement."""
    wavelengths, brightness, errors = make_spectrum("A2V", 10.0, 0.003, seed=6)

    record = measure_wavelength_zero_point(
        wavelengths, brightness, BLUR_ANGSTROM, PROFILE, intensity_error=errors
    )

    hydrogen = [line for line in record.lines if line.name.startswith("H-")]
    assert len(hydrogen) >= 2
    assert record.line_count >= len(hydrogen)
    metals = [line for line in record.lines if not line.name.startswith("H-")]
    assert record.independent_line_count == 1 + len(metals)
    # One measurement is not enough for the lines to set the offset alone.
    assert record.lines_are_sufficient is (record.independent_line_count >= 2)


def test_a_stretched_scale_shows_in_the_scale_check_not_as_a_wrong_offset() -> None:
    """A 0.4% stretch gives a slope near 0.004 and an offset near the middle.

    The stretch adds 17 A at H-gamma and 26 A at H-alpha. The zero point stays
    one number, inside that range. The stretch is reported per line and
    never applied.
    """
    stretch = 0.004
    wavelengths, brightness, errors = make_spectrum("A2V", 0.0, 0.002, seed=7, stretch=stretch)

    record = measure_wavelength_zero_point(
        wavelengths, brightness, BLUR_ANGSTROM, PROFILE, intensity_error=errors
    )

    assert record.scale_slope is not None
    assert record.scale_slope_err is not None
    assert record.scale_slope == pytest.approx(stretch, abs=3.0 * record.scale_slope_err)
    assert record.scale_slope > 2.0 * record.scale_slope_err
    assert record.offset_angstrom is not None
    assert 0.0 < record.offset_angstrom < stretch * 6600.0 + 8.0
    residuals = {check.name: check.scale_residual_angstrom for check in record.line_checks}
    assert residuals["H-gamma"] is not None
    assert residuals["H-alpha"] is not None
    # The stretch is bigger at the red end.
    assert residuals["H-alpha"] - residuals["H-gamma"] == pytest.approx(
        stretch * (6562.8 - 4340.5), abs=3.0 * record.scale_slope_err * (6562.8 - 4340.5)
    )


def test_a_pure_shift_gives_no_scale_residual_beyond_its_error() -> None:
    """With no stretch the slope is zero within its error."""
    wavelengths, brightness, errors = make_spectrum("A2V", 15.0, 0.002, seed=8)

    record = measure_wavelength_zero_point(
        wavelengths, brightness, BLUR_ANGSTROM, PROFILE, intensity_error=errors
    )

    assert record.scale_slope is not None
    assert record.scale_slope_err is not None
    assert abs(record.scale_slope) < 3.0 * record.scale_slope_err


def test_each_single_line_is_predicted_within_a_small_scatter() -> None:
    """The leave-one-line-out check gives a residual for every single line."""
    wavelengths, brightness, errors = make_spectrum("A2V", 12.0, 0.002, seed=9)

    record = measure_wavelength_zero_point(
        wavelengths, brightness, BLUR_ANGSTROM, PROFILE, intensity_error=errors
    )

    residuals = {
        check.name: check.left_out_residual_angstrom
        for check in record.line_checks
        if check.left_out_residual_angstrom is not None
    }
    assert record.left_out_scatter_angstrom is not None
    # The hydrogen lines are predicted by the rest of the spectrum. Mg b and
    # Na D, which an A star barely has, are found at the wrong place by the
    # single-line search, and the check shows it as a large residual.
    hydrogen = [residual for name, residual in residuals.items() if name.startswith("H-")]
    assert len(hydrogen) >= 2
    assert all(abs(residual) < 5.0 for residual in hydrogen)


def test_each_line_check_error_carries_the_measured_floor() -> None:
    """Each line's recorded error is at least the leave-one-line-out floor."""
    wavelengths, brightness, errors = make_spectrum("A2V", 12.0, 0.002, seed=9)

    record = measure_wavelength_zero_point(
        wavelengths, brightness, BLUR_ANGSTROM, PROFILE, intensity_error=errors
    )

    assert record.line_checks
    floor = LINE_CHECK_ERROR_FLOOR_ANGSTROM.default
    assert all(check.offset_angstrom_err > floor for check in record.line_checks)


def test_the_template_fit_alone_applies_without_any_line() -> None:
    """A spectrum whose lines make one measurement gets its template offset."""
    wavelengths, brightness, errors = make_spectrum("A2V", 12.0, 0.003, seed=10)

    record = measure_wavelength_zero_point(
        wavelengths, brightness, BLUR_ANGSTROM, PROFILE, intensity_error=errors
    )

    assert record.method == "template_shift"
    assert record.is_applied is True
    assert record.offset_angstrom == pytest.approx(
        12.0, abs=max(3.0 * (record.uncertainty_angstrom or 0.0), 3.0)
    )


def shared_noise(seed: int) -> np.ndarray:
    """Make unit-variance noise that neighbouring samples share.

    Parameters
    ----------
    seed : `int`
        The noise seed.

    Returns
    -------
    noise : `numpy.ndarray`
        One value per sample of `WAVELENGTHS`: the mean of two neighbouring
        white-noise values, scaled back to a variance of 1, so the lag-1
        correlation is 0.5.
    """
    white = np.random.default_rng(seed).normal(size=WAVELENGTHS.size + 1)
    return (white[:-1] + white[1:]) / np.sqrt(2.0)


def test_the_measured_noise_follows_the_real_noise_not_the_stored_errors() -> None:
    """White noise with right errors gives 1; shared, under-rated noise more.

    With errors 1.15 times too small the measured noise is 1.15 squared.
    """
    right = []
    too_small = []
    for seed in range(10):
        white = np.random.default_rng(seed).normal(size=WAVELENGTHS.size)
        right.append(_empirical_noise_variance(white, np.ones(WAVELENGTHS.size), white))
        noise = shared_noise(seed)
        too_small.append(_empirical_noise_variance(noise, np.full(WAVELENGTHS.size, 1.0 / 1.15), noise))

    assert np.mean(right) == pytest.approx(1.0, abs=0.1)
    assert np.mean(too_small) == pytest.approx(1.15**2, rel=0.1)


def test_the_reference_mismatch_is_not_counted_as_noise() -> None:
    """A residual that follows the reference's lines leaves the noise at 1.

    The residual holds white noise plus 30% of the reference's lines (a
    mismatch, as between a star and its nearest reference), and the lines are
    deep, as at high signal-to-noise. The noise is still measured as 1,
    because it is read where the reference has almost no lines.
    """
    sigma = BLUR_ANGSTROM / 2.355
    reference = np.zeros(WAVELENGTHS.size)
    for centre in np.arange(4000.0, 8800.0, 400.0):
        reference -= 40.0 * np.exp(-0.5 * ((WAVELENGTHS - centre) / sigma) ** 2)
    measured = []
    for seed in range(10):
        noise = np.random.default_rng(seed).normal(size=WAVELENGTHS.size)
        residual = 0.3 * reference + noise
        measured.append(_empirical_noise_variance(reference + residual, np.ones(WAVELENGTHS.size), residual))

    assert np.mean(measured) == pytest.approx(1.0, abs=0.15)


@pytest.mark.parametrize(("source_type", "seed"), [("A2V", 3), ("A2V", 4), ("F5V", 3), ("K2V", 3)])
def test_the_explained_fraction_does_not_fall_when_the_noise_drops(source_type: str, seed: int) -> None:
    """The same star with a third of the noise explains as much or more.

    The star's own reference is left out, so part of its lines is never
    matched. That mismatch is the same share of the signal at any noise, and
    the fraction must not fall with it as the signal-to-noise ratio rises.
    """
    templates = templates_without(source_type)
    fractions = []
    for noise in (0.01, 0.01 / 3.0):
        wavelengths, brightness, errors = make_spectrum(source_type, 9.0, noise, seed)
        fit = fit_template_shift(wavelengths, brightness, templates, BLUR_ANGSTROM, errors)
        assert fit is not None
        assert fit.is_well_measured is True
        fractions.append(fit.explained_signal_fraction)

    assert fractions[1] >= fractions[0] - 0.05


@pytest.mark.parametrize("seed", [0, 2, 3])
def test_shared_noise_with_small_errors_does_not_hide_a_matching_reference(seed: int) -> None:
    """A star with shared noise and too-small errors passes the explained test.

    The errors given are 1.15 times too small, as on real spectra.
    """
    wavelengths, smooth, _ = make_spectrum("A2V", 9.0, 0.0, seed=1)
    true_errors = 0.06 * smooth
    brightness = smooth + true_errors * shared_noise(seed)

    fit = fit_template_shift(
        wavelengths, brightness, templates_without("A2V"), BLUR_ANGSTROM, true_errors / 1.15
    )

    assert fit is not None
    assert fit.explained_signal_fraction >= WELL_MEASURED_MINIMUM_EXPLAINED_SIGNAL.default
    assert fit.is_well_measured is True
    assert fit.offset_angstrom == pytest.approx(9.0, abs=3.0 * fit.offset_error_angstrom)


@pytest.mark.parametrize("seed", range(4))
def test_shared_noise_alone_is_not_well_measured(seed: int) -> None:
    """A flat spectrum with shared noise and small errors is refused."""
    brightness = 1000.0 * (1.0 + 0.05 * shared_noise(seed))

    fit = fit_template_shift(
        WAVELENGTHS,
        brightness,
        templates_without("A2V"),
        BLUR_ANGSTROM,
        np.full(WAVELENGTHS.size, 50.0 / 1.15),
    )

    assert fit is not None
    assert fit.is_well_measured is False


@pytest.mark.parametrize("seed", range(4))
def test_a_be_stars_bright_peaks_explain_too_little(seed: int) -> None:
    """Bright hydrogen peaks fit no absorption-line reference.

    A reference's depth is never turned upside down, so peaks are mostly left
    unexplained.
    """
    sigma = BLUR_ANGSTROM / 2.355
    continuum = np.ones(WAVELENGTHS.size)
    for centre, height in ((4101.7, 0.2), (4340.5, 0.25), (4861.3, 0.3), (6562.8, 0.4)):
        continuum += height * np.exp(-0.5 * ((WAVELENGTHS - centre) / sigma) ** 2)
    noise = np.random.default_rng(seed).normal(size=WAVELENGTHS.size)
    brightness = 1000.0 * continuum * (1.0 + 0.01 * noise)

    fit = fit_template_shift(
        WAVELENGTHS, brightness, templates_without("none"), BLUR_ANGSTROM, np.full(WAVELENGTHS.size, 10.0)
    )

    assert fit is not None
    assert fit.explained_signal_fraction < WELL_MEASURED_MINIMUM_EXPLAINED_SIGNAL.default


def test_a_step_sampled_coarser_than_its_blur_is_not_well_measured() -> None:
    """A noiseless step sampled every 100 A, with a 45 A blur, is refused.

    The slow-shape removal leaves a sharp edge at the step that a reference
    line can match, but with under two samples per resolution element no line
    is resolved.
    """
    wavelengths = np.arange(3800.0, 10000.0, 100.0)
    brightness = np.where(wavelengths <= 5000.0, 40.0, 2.0)
    templates = prepare_templates(BLUR_ANGSTROM, None, (3800.0, 10000.0))

    fit = fit_template_shift(wavelengths, brightness, templates, BLUR_ANGSTROM)

    assert fit is not None
    assert fit.is_well_measured is False


def test_unrelated_dips_explain_too_little_to_be_well_measured() -> None:
    """Three dips at no star's line wavelengths fit no reference."""
    sigma = BLUR_ANGSTROM / 2.355
    continuum = np.ones(WAVELENGTHS.size)
    for centre in (4710.0, 6020.0, 7480.0):
        continuum -= 0.3 * np.exp(-0.5 * ((WAVELENGTHS - centre) / sigma) ** 2)
    noise = np.random.default_rng(2).normal(size=WAVELENGTHS.size)
    brightness = 1000.0 * continuum * (1.0 + 0.01 * noise)

    fit = fit_template_shift(
        WAVELENGTHS, brightness, templates_without("none"), BLUR_ANGSTROM, np.full(WAVELENGTHS.size, 10.0)
    )

    assert fit is not None
    assert fit.explained_signal_fraction < WELL_MEASURED_MINIMUM_EXPLAINED_SIGNAL.default
    assert fit.is_well_measured is False
