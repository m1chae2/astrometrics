"""Purpose: Tests that `analyze_spectrum` measures a redshift.

Description: `spectrum_analysis.analyze_spectrum` calls
`emission_redshift.measure_emission_redshift` for an emission-line source,
on the wavelength scale set by the zero order alone: it adds back the
zero-point offset its caller removed. These tests check that an emission
source gets a redshift and an error, that an absorption star gets none, that
a removed offset is undone (a source at z = 0.003 still reads about 0.003),
and that the spectrum record stores the number and says in its reason
whether it is a detection or an upper bound.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import build_classification
from astrometricslib.pipelines.spectroscopy.processing.emission_line_detector import _box_profile
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum

# The fallback resolution `analyze_spectrum` uses when no trail width is given.
RESOLUTION_ELEMENT_ANGSTROM = 45.0
SAMPLE_SPACING_ANGSTROM = 11.2
NOISE = 0.02
# Nebula lines with the detector's own member weights.
NEBULA_LINES = (
    (4861.0, 1.0),
    (4959.0, 1.0),
    (5007.0, 3.0),
    (6548.0, 0.5),
    (6563.0, 1.5),
    (6584.0, 1.5),
)


def _nebula(redshift: float, seed: int = 3) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Make a point-source nebula spectrum on its zero-order wavelength scale.

    Parameters
    ----------
    redshift : `float`
        Where the lines sit: each at its rest wavelength times ``1 + z``.
    seed : `int`
        The random seed of the noise.

    Returns
    -------
    wavelength, flux, flux_err : `numpy.ndarray`
        The spectrum.
    """
    wavelength = np.arange(3800.0, 8000.0, SAMPLE_SPACING_ANGSTROM)
    scaled = (wavelength - 5500.0) / 2000.0
    flux = 1.0 + 0.3 * scaled - 0.2 * scaled**2
    for rest, height in NEBULA_LINES:
        flux += height * _box_profile(
            wavelength,
            rest * (1.0 + redshift),
            RESOLUTION_ELEMENT_ANGSTROM,
            RESOLUTION_ELEMENT_ANGSTROM / 2.355,
        )
    flux += np.random.default_rng(seed).normal(0.0, NOISE, wavelength.size)
    return wavelength, flux, np.full(wavelength.size, NOISE)


def test_an_emission_source_gets_a_redshift_and_its_error() -> None:
    """An emission source at rest gets a number and an error bar, stored."""
    wavelength, flux, flux_err = _nebula(0.0)

    analysis = analyze_spectrum(wavelength, flux, None, intensity_errors=flux_err)

    assert analysis.is_emission_line_source
    result = analysis.emission_redshift
    assert result is not None
    assert result.redshift is not None, result.reason
    assert result.redshift_err is not None and result.redshift_err > 0.0
    assert abs(result.redshift) < 3.0 * result.redshift_err
    record = build_classification(analysis.classification, is_emission_source=True, emission_redshift=result)
    assert record.redshift == pytest.approx(result.redshift)
    assert record.redshift_err == pytest.approx(result.redshift_err)
    assert "glowing gas" in str(record.reason)
    assert "upper bound" in str(record.reason)
    assert "smallest detectable" in str(record.reason)


def test_an_absorption_star_gets_no_redshift() -> None:
    """A star with no emission lines is not measured and stores no redshift."""
    wavelength = np.arange(3800.0, 8000.0, SAMPLE_SPACING_ANGSTROM)
    flux = 1.0 - 0.4 * _box_profile(wavelength, 6563.0, 20.0, RESOLUTION_ELEMENT_ANGSTROM / 2.355)
    flux += np.random.default_rng(5).normal(0.0, NOISE, wavelength.size)

    analysis = analyze_spectrum(wavelength, flux, None, intensity_errors=np.full(wavelength.size, NOISE))

    assert not analysis.is_emission_line_source
    assert analysis.emission_redshift is None
    record = build_classification(
        analysis.classification, is_emission_source=False, emission_redshift=analysis.emission_redshift
    )
    assert record.redshift is None
    assert record.redshift_err is None


def test_the_applied_zero_point_offset_is_undone() -> None:
    """A source at z = 0.003, slid to rest by a zero-point offset, reads 0.003.

    The zero-point fit would remove the shift; `analyze_spectrum` adds the
    offset back before measuring, so the redshift is not erased.
    """
    true_redshift = 0.003
    zero_order_wavelength, flux, flux_err = _nebula(true_redshift)
    # The offset that slides the lines to rest, as the zero-point fit would.
    offset = true_redshift * 5700.0
    shifted = zero_order_wavelength - offset

    undone = analyze_spectrum(
        shifted, flux, None, intensity_errors=flux_err, applied_zero_point_offset_angstrom=offset
    )
    left_in = analyze_spectrum(shifted, flux, None, intensity_errors=flux_err)

    assert undone.emission_redshift is not None and undone.emission_redshift.redshift is not None
    assert undone.emission_redshift.redshift == pytest.approx(true_redshift, abs=0.001)
    # Left in, the offset erases the shift: no number, or one near zero.
    assert left_in.emission_redshift is not None
    left_redshift = left_in.emission_redshift.redshift
    assert left_redshift is None or abs(left_redshift) < 0.001


def test_no_error_bars_gives_no_redshift_and_a_reason() -> None:
    """Without error bars there is no number; the reason says why."""
    wavelength, flux, _ = _nebula(0.0)

    analysis = analyze_spectrum(wavelength, flux, None)

    assert analysis.is_emission_line_source
    assert analysis.emission_redshift is not None
    assert analysis.emission_redshift.redshift is None
    record = build_classification(
        analysis.classification, is_emission_source=True, emission_redshift=analysis.emission_redshift
    )
    assert record.redshift is None
    assert "no redshift: the spectrum has no uncertainty" in str(record.reason)
