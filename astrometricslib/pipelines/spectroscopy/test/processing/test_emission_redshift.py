"""Purpose: Unit tests for the emission-line redshift measurement.

Description: `emission_redshift.measure_emission_redshift` measures the
shift of an emission-line source's lines with specutils `template_correlate`,
checks it line by line, and adds the zero-point, extended-source and blend
errors. These tests build synthetic spectra at known redshifts and check that
the redshift comes back within its error bar, that a spectrum with no
emission line or with only one gives a reason and no number, that the sky
bands refuse nebula light, and that the error parts add up as documented.
"""

import math

import numpy as np
import pytest
from astropy import units as u
from astropy.nddata import StdDevUncertainty
from specutils import Spectrum

from astrometricslib.foundation.parameters import resolve
from astrometricslib.pipelines.spectroscopy.processing.emission_line_detector import (
    _box_profile,
    detect_emission_lines,
)
from astrometricslib.pipelines.spectroscopy.processing.emission_redshift import (
    DETECTION_SIGNIFICANCE,
    ZERO_ORDER_POSITION_ERROR_PX,
    measure_emission_redshift,
)

RESOLUTION_ELEMENT_ANGSTROM = 40.0
SAMPLE_SPACING_ANGSTROM = 11.2
# Nebula lines with the detector's own member weights ([O III] 1:3,
# [N II] 6548 : H-alpha : [N II] 6584 = 1:3:3), so the template's blend
# centers are the true ones.
NEBULA_LINES = (
    (4861.0, 1.0),
    (4959.0, 1.0),
    (5007.0, 3.0),
    (6548.0, 0.5),
    (6563.0, 1.5),
    (6584.0, 1.5),
)


def _synthetic(
    redshift: float,
    half_width_angstrom: float,
    lines: tuple[tuple[float, float], ...] = NEBULA_LINES,
    noise: float = 0.02,
    seed: int = 1,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Make a spectrum with a curved continuum and boxed emission lines.

    Parameters
    ----------
    redshift : `float`
        Where the lines sit: each at its rest wavelength times ``1 + z``.
    half_width_angstrom : `float`
        Half the width of each line's box.
    lines : `tuple` [`tuple` [`float`, `float`], ...]
        (rest wavelength, height) of each line.
    noise : `float`
        The 1-sigma white noise added to every sample.
    seed : `int`
        The random seed.

    Returns
    -------
    wavelength, flux, flux_err : `numpy.ndarray`
        The spectrum.
    """
    wavelength = np.arange(3800.0, 8000.0, SAMPLE_SPACING_ANGSTROM)
    scaled = (wavelength - 5500.0) / 2000.0
    flux = 1.0 + 0.3 * scaled - 0.2 * scaled**2
    for rest, height in lines:
        flux += height * _box_profile(
            wavelength, rest * (1.0 + redshift), half_width_angstrom, RESOLUTION_ELEMENT_ANGSTROM / 2.355
        )
    flux += np.random.default_rng(seed).normal(0.0, noise, wavelength.size)
    return wavelength, flux, np.full(wavelength.size, noise)


def _spectrum(wavelength: np.ndarray, flux: np.ndarray, flux_err: np.ndarray | None) -> Spectrum:
    """Wrap arrays in a specutils spectrum.

    Parameters
    ----------
    wavelength, flux : `numpy.ndarray`
        The wavelengths in Angstroms and the brightness.
    flux_err : `numpy.ndarray` or `None`
        The 1-sigma error bars, or `None` for none.

    Returns
    -------
    spectrum : `specutils.Spectrum`
        The spectrum.
    """
    return Spectrum(
        spectral_axis=wavelength * u.AA,
        flux=flux * u.dimensionless_unscaled,
        uncertainty=None if flux_err is None else StdDevUncertainty(flux_err),
    )


def _measure(
    redshift: float, half_width_angstrom: float, **measure_options: object
) -> tuple[object, np.ndarray]:
    """Make a synthetic spectrum, detect its lines at rest and measure it.

    Parameters
    ----------
    redshift : `float`
        The true redshift.
    half_width_angstrom : `float`
        The box half-width.
    **measure_options : `object`
        Passed on to `measure_emission_redshift`.

    Returns
    -------
    result : `EmissionRedshift`
        The measurement.
    wavelength : `numpy.ndarray`
        The spectrum's wavelengths.
    """
    wavelength, flux, flux_err = _synthetic(redshift, half_width_angstrom)
    lines = detect_emission_lines(wavelength, flux, half_width_angstrom, RESOLUTION_ELEMENT_ANGSTROM)
    result = measure_emission_redshift(
        _spectrum(wavelength, flux, flux_err),
        lines,
        RESOLUTION_ELEMENT_ANGSTROM,
        half_width_angstrom,
        **measure_options,  # type: ignore[arg-type]
    )
    return result, wavelength


@pytest.mark.parametrize("true_redshift", [0.003, -0.002])
def test_a_point_source_redshift_is_recovered_within_its_error(true_redshift: float) -> None:
    """A point source's redshift comes back within its error bars."""
    result, _ = _measure(true_redshift, RESOLUTION_ELEMENT_ANGSTROM)

    assert result.reason is None
    assert result.redshift is not None and result.redshift_err is not None
    assert abs(result.redshift - true_redshift) <= result.redshift_err
    # The noise part alone also covers the difference: the method has no
    # bias worth the name at this noise level.
    assert abs(result.redshift - true_redshift) <= 5.0 * result.statistical_err
    assert result.methods_agree is True
    assert len(result.lines_used) >= 2
    assert result.extended_source_err == pytest.approx(0.0)


def test_an_extended_source_redshift_is_recovered_and_pays_for_its_size() -> None:
    """An extended source is measured too, with the extra error of its size."""
    result, _ = _measure(0.002, 200.0)

    assert result.reason is None
    assert result.redshift is not None and result.redshift_err is not None
    assert abs(result.redshift - 0.002) <= result.redshift_err
    assert abs(result.redshift - 0.002) <= 5.0 * result.statistical_err
    assert result.extended_source_err > result.zero_point_err


def test_the_error_parts_add_up_and_the_zero_point_defaults_to_the_zero_order_error() -> None:
    """The error is its parts in quadrature; the zero point is 1.5 samples."""
    result, wavelength = _measure(0.003, RESOLUTION_ELEMENT_ANGSTROM)

    parts = (result.statistical_err, result.zero_point_err, result.extended_source_err, result.blend_err)
    assert result.redshift_err == pytest.approx(math.sqrt(sum(part**2 for part in parts)))
    spacing = float(np.median(np.diff(wavelength)))
    assert result.zero_point_err * result.effective_wavelength_angstrom == pytest.approx(
        resolve(ZERO_ORDER_POSITION_ERROR_PX).value * spacing
    )
    assert 4861.0 <= result.effective_wavelength_angstrom <= 6584.0
    assert result.smallest_detectable_redshift == pytest.approx(
        resolve(DETECTION_SIGNIFICANCE).value * result.redshift_err
    )


def test_a_measured_zero_point_error_sets_the_detection_limit() -> None:
    """A small measured zero-point error lets z = 0.003 count as detected."""
    default, _ = _measure(0.003, RESOLUTION_ELEMENT_ANGSTROM)
    measured, _ = _measure(0.003, RESOLUTION_ELEMENT_ANGSTROM, zero_point_err_angstrom=2.0)

    # With the zero-order error of 1.5 pixels the limit is above 0.005, so
    # z = 0.003 is measured but not told apart from zero.
    assert default.smallest_detectable_redshift > 0.005
    assert default.is_detected is False
    assert measured.smallest_detectable_redshift < 0.003
    assert measured.is_detected is True


def test_no_emission_line_gives_a_reason_and_no_number() -> None:
    """A continuum with no emission lines is not measured."""
    wavelength, flux, flux_err = _synthetic(0.0, RESOLUTION_ELEMENT_ANGSTROM, lines=())
    lines = detect_emission_lines(wavelength, flux, RESOLUTION_ELEMENT_ANGSTROM, RESOLUTION_ELEMENT_ANGSTROM)

    result = measure_emission_redshift(
        _spectrum(wavelength, flux, flux_err), lines, RESOLUTION_ELEMENT_ANGSTROM, RESOLUTION_ELEMENT_ANGSTROM
    )

    assert result.redshift is None and result.redshift_err is None
    assert result.reason is not None and "no emission line" in result.reason


def test_a_single_line_is_refused() -> None:
    """One strong line alone is refused: it could be another line at rest."""
    wavelength, flux, flux_err = _synthetic(0.0, RESOLUTION_ELEMENT_ANGSTROM, lines=((6563.0, 3.0),))
    lines = detect_emission_lines(wavelength, flux, RESOLUTION_ELEMENT_ANGSTROM, RESOLUTION_ELEMENT_ANGSTROM)
    assert sum(entry["verdict"] == "detected" for entry in lines) == 1

    result = measure_emission_redshift(
        _spectrum(wavelength, flux, flux_err), lines, RESOLUTION_ELEMENT_ANGSTROM, RESOLUTION_ELEMENT_ANGSTROM
    )

    assert result.redshift is None
    assert result.reason is not None and "only one emission line" in result.reason


def test_a_spectrum_without_error_bars_gives_a_reason() -> None:
    """Without an uncertainty there is no error bar, so no redshift."""
    wavelength, flux, _ = _synthetic(0.0, RESOLUTION_ELEMENT_ANGSTROM)
    lines = detect_emission_lines(wavelength, flux, RESOLUTION_ELEMENT_ANGSTROM, RESOLUTION_ELEMENT_ANGSTROM)

    result = measure_emission_redshift(
        _spectrum(wavelength, flux, None), lines, RESOLUTION_ELEMENT_ANGSTROM, RESOLUTION_ELEMENT_ANGSTROM
    )

    assert result.redshift is None
    assert result.reason is not None and "uncertainty" in result.reason


def test_lines_the_sky_bands_show_too_are_refused_as_nebula_light() -> None:
    """Lines the sky bands show too are nebula light: no redshift."""
    wavelength, flux, flux_err = _synthetic(0.0, RESOLUTION_ELEMENT_ANGSTROM)
    _, band, _ = _synthetic(0.0, RESOLUTION_ELEMENT_ANGSTROM, seed=2)
    lines = detect_emission_lines(wavelength, flux, RESOLUTION_ELEMENT_ANGSTROM, RESOLUTION_ELEMENT_ANGSTROM)

    result = measure_emission_redshift(
        _spectrum(wavelength, flux, flux_err),
        lines,
        RESOLUTION_ELEMENT_ANGSTROM,
        RESOLUTION_ELEMENT_ANGSTROM,
        lower_band_level=band,
        upper_band_level=band,
    )

    assert result.redshift is None
    assert result.reason is not None and "nebula light" in result.reason
