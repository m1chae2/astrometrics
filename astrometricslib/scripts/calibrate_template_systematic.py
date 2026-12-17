"""Measure the systematic error of the template shift fit on synthetic stars.

The template shift fit (`pre_processing.template_shift_fit`) slides a spectrum
against bundled reference spectra. No library star is exactly the star being
measured, so the best offset is wrong by a little even with no noise. This
script measures how much, so the fit can add it to its error.

For each bundled reference in turn, a synthetic spectrum is made from it. It is
read at wavelengths wrong by a known shift, multiplied by a smooth response
and given white noise at a chosen level. The fit then runs with that
reference taken out of the library (leave one template out). The recovered
offset minus the known shift is the bias. The result is the root mean square
(RMS) of the biases of the fits that were well measured, in Angstroms.

Run::

    python -m astrometricslib.scripts.calibrate_template_systematic

Nothing is read from or written to the library or the network.
"""

import argparse
from dataclasses import dataclass

import numpy as np

from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import ResolutionProfile
from astrometricslib.pipelines.spectroscopy.pre_processing.template_shift_fit import (
    fit_template_shift,
    prepare_templates,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    GIANT_REFERENCE_SPECTRAL_TYPES,
    REFERENCE_SPECTRAL_TYPES,
    blurred_reference_spectrum,
)

# The blur of the synthetic spectra, in Angstroms: the typical measured line
# spread of a run (26 to 70 A).
BLUR_ANGSTROM = 45.0
# The samples: 11.4 A apart from 3800 to 9000 A, as the camera records them.
SAMPLE_SPACING_ANGSTROM = 11.4
# The noise levels, as a fraction of the continuum: about S/N 100, 300 and 100
# per sample at the bright end. They bracket the spectra that pass the
# pipeline's signal-to-noise limit.
NOISE_LEVELS = (0.01, 0.003)
# The known shifts, in Angstroms. They are not multiples of the search step
# (1.4 A), so the grid does not help.
SHIFTS_ANGSTROM = (-13.3, 7.7)


@dataclass(frozen=True)
class SweepResult:
    """The outcome of one leave-one-template-out fit.

    Attributes
    ----------
    source_type : `str`
        The reference the spectrum was made from.
    noise : `float`
        The noise as a fraction of the continuum.
    shift_angstrom : `float`
        The known shift, in Angstroms.
    bias_angstrom : `float` or `None`
        Recovered offset minus known shift, or `None` when no fit was made.
    error_angstrom : `float` or `None`
        The fit's own error, before any systematic term.
    is_well_measured : `bool`
        Whether the fit passed the well-measured rule.
    """

    source_type: str
    noise: float
    shift_angstrom: float
    bias_angstrom: float | None
    error_angstrom: float | None
    is_well_measured: bool


def run_sweep(source_types: tuple[str, ...] | None = None) -> list[SweepResult]:
    """Fit every chosen reference as the "true" star with itself left out.

    Parameters
    ----------
    source_types : `tuple` [`str`, ...], optional
        The references to use as the true star. All 90 by default.

    Returns
    -------
    results : `list` [`SweepResult`]
        One result per reference, noise level and shift.
    """
    profile = ResolutionProfile(np.array([3800.0, 10000.0]), np.array([BLUR_ANGSTROM, BLUR_ANGSTROM]))
    wavelengths = np.arange(3800.0, 9000.0, SAMPLE_SPACING_ANGSTROM)
    library = prepare_templates(BLUR_ANGSTROM, profile, (3800.0, 9000.0))
    types = source_types or (*REFERENCE_SPECTRAL_TYPES, *GIANT_REFERENCE_SPECTRAL_TYPES)
    scaled = (wavelengths - 6400.0) / 2600.0
    response = 1000.0 * np.clip(1.0 + 0.4 * scaled - 0.5 * scaled**2, 0.05, None)
    rng = np.random.default_rng(239)
    results = []
    for source_type in types:
        reference_wavelength, reference_flux = blurred_reference_spectrum(source_type, BLUR_ANGSTROM, profile)
        smooth = response * np.interp(wavelengths, reference_wavelength, reference_flux)
        others = [template for template in library if template.name != source_type]
        for noise in NOISE_LEVELS:
            for shift in SHIFTS_ANGSTROM:
                errors = noise * smooth
                brightness = smooth + errors * rng.normal(size=wavelengths.size)
                fit = fit_template_shift(wavelengths + shift, brightness, others, BLUR_ANGSTROM, errors)
                results.append(
                    SweepResult(
                        source_type,
                        noise,
                        shift,
                        None if fit is None else fit.offset_angstrom - shift,
                        None if fit is None else fit.offset_error_angstrom,
                        bool(fit is not None and fit.is_well_measured),
                    )
                )
    return results


def rms_bias_angstrom(results: list[SweepResult]) -> float | None:
    """Give the RMS bias of the well measured fits.

    Parameters
    ----------
    results : `list` [`SweepResult`]
        Sweep results.

    Returns
    -------
    rms : `float` or `None`
        The root mean square of the biases, in Angstroms. `None` when no fit
        was well measured.
    """
    biases = [r.bias_angstrom for r in results if r.is_well_measured and r.bias_angstrom is not None]
    return float(np.sqrt(np.mean(np.square(biases)))) if biases else None


def main() -> None:
    """Run the sweep and print the RMS bias by noise and spectral class."""
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args()
    results = run_sweep()
    print(f"{len(results)} fits, {sum(r.is_well_measured for r in results)} well measured")
    print(f"RMS bias, all well measured fits: {rms_bias_angstrom(results):.2f} A")
    for noise in NOISE_LEVELS:
        subset = [r for r in results if r.noise == noise]
        well = [r for r in subset if r.is_well_measured]
        print(f"  noise {noise}: {len(well)}/{len(subset)} well measured, RMS {rms_bias_angstrom(subset)} A")
    for letter in "OBAFGKM":
        subset = [r for r in results if r.source_type.startswith(letter)]
        if subset:
            well = sum(r.is_well_measured for r in subset)
            print(f"  class {letter}: {well}/{len(subset)} well measured, RMS {rms_bias_angstrom(subset)} A")
    pulls = [
        r.bias_angstrom / r.error_angstrom
        for r in results
        if r.is_well_measured and r.bias_angstrom is not None and r.error_angstrom
    ]
    print(f"RMS pull (bias / error without the systematic): {np.sqrt(np.mean(np.square(pulls))):.1f}")


if __name__ == "__main__":
    main()
