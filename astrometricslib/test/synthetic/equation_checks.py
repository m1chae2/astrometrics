"""Purpose: Compare the gold field's starlight with outside values.

Description: The rows the validation notebook quotes: the Balmer wavelengths
the generator uses beside laboratory ones, and the color of its model A star
beside a published spectrum. The reference spectrum of an A2V star (Pickles
1998) judges the model atmosphere and never builds it. The pipeline's
classifier compares with spectra of the same library, so that row is about
how lifelike the made-up star is, not about the pipeline.
"""

from pathlib import Path

import numpy as np
from astropy.table import Table

from astrometricslib.test.synthetic.stellar_models import BALMER_LINES_A, stellar_flux

__all__ = ["NIST_BALMER_AIR_A", "equation_checks"]

# The Balmer lines in air, in angstroms: Ritz wavelengths of the NIST Atomic
# Spectra Database (read 2026-12-31, air wavelengths, H I).
NIST_BALMER_AIR_A = {"H-alpha": 6562.819, "H-beta": 4861.333, "H-gamma": 4340.471}

_PICKLES_A2V = Path(__file__).resolve().parents[2] / "pipelines" / "spectroscopy" / "data" / "a2v.txt"


def _band_ratio(wavelength_a: np.ndarray, flux: np.ndarray, center_a: float) -> float:
    """Give the mean flux in a 150 A band over that from 5450 to 5550 A.

    Returns
    -------
    ratio : `float`
        The band's mean flux over the visual band's.
    """
    band = np.abs(wavelength_a - center_a) <= 75.0
    visual = (wavelength_a >= 5450.0) & (wavelength_a <= 5550.0)
    return float(np.mean(flux[band]) / np.mean(flux[visual]))


def equation_checks() -> Table:
    """Run the comparisons.

    Returns
    -------
    checks : `astropy.table.Table`
        Columns ``check``, ``expected``, ``from_where`` and ``found``.
    """
    rows = [
        (f"{name} wavelength in air", laboratory, "NIST Atomic Spectra Database", BALMER_LINES_A[name])
        for name, laboratory in NIST_BALMER_AIR_A.items()
    ]
    wavelength, pickles = np.loadtxt(_PICKLES_A2V, delimiter=",", skiprows=1, unpack=True)
    model = stellar_flux(wavelength, 8913.0, hydrogen_atmosphere=True)
    rows.append((
        "A star continuum, 4600 A over 5500 A",
        _band_ratio(wavelength, pickles, 4600.0),
        "Pickles 1998 A2V spectrum (realism only)",
        _band_ratio(wavelength, model, 4600.0),
    ))
    return Table(rows=rows, names=("check", "expected", "from_where", "found"))
