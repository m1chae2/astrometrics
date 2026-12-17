"""Purpose: Tests for the script that calibrates the class gap against noise.

Description: The script picks stored spectra of stars with a catalog type on
the O-to-M ladder. These tests save three stars into a throwaway library (one
with a ladder type, one with a type off the ladder, one with no catalog) and
check that only the first gives a sample, built from its stored spectrum.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from astrometricslib.api.test.star_library_support import (
    catalog_values,
    make_catalog,
    measured_star,
    save_stars,
)
from astrometricslib.models.stellar_spectrum import SpectrumExtraction, build_stellar_spectrum
from astrometricslib.scripts import calibrate_class_gap_against_snr as script


def test_only_a_star_with_a_ladder_type_gives_a_sample(
    tmp_path: Path, make_light_curve: Callable[..., Any]
) -> None:
    """A catalog type off the ladder, or none, leaves the star out."""
    catalog = make_catalog(tmp_path, ["M 27"])
    wavelength = np.linspace(4000.0, 7000.0, 50)
    generator = np.random.default_rng(1)
    spectrum = build_stellar_spectrum(
        wavelength,
        1.0 + generator.normal(0.0, 0.01, wavelength.size),
        None,
        target_id="M 27",
        configuration_id="setup-1",
        filter="Star Analyzer 200",
        job_id="job-1",
        extraction=SpectrumExtraction(resolution_element_angstrom=15.0),
    )

    def star(star_id: str, spectral_type: str | None) -> Any:
        """Build a star with a stored spectrum and the given catalog type.

        Returns
        -------
        star : `StellarObject`
            The star.
        """
        return measured_star(
            make_light_curve,
            star_id,
            299.9,
            22.7,
            target_ids=("M 27",),
            points=0,
            spectra=[spectrum],
            catalog=None
            if spectral_type is None
            else catalog_values(299.9, 22.7, spectral_type=spectral_type),
        )

    save_stars(catalog, [star("Vega", "A0V"), star("Odd", "DA"), star("Bare", None)])

    samples = script.select_samples(catalog._catalog_access, minimum_snr=-np.inf)

    assert [sample.star_id for sample in samples] == ["Vega"]
    assert samples[0].catalog_type == "A0V"
    assert samples[0].field_id == "M 27"
    assert samples[0].wavelength_angstrom == pytest.approx(wavelength)
    assert samples[0].resolution_element_angstrom == pytest.approx(15.0)
