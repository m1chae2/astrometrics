"""Purpose: Public names of the synthetic truth-known frame generators.

Description: Re-exports the generators that build artificial photometry
and spectroscopy frames with known answers, for use in tests.

Rules for every generator, also a new one:

* It takes an integer ``seed`` and builds one ``numpy.random.default_rng``
  from it, so the same arguments always give the same array. In an image the
  Poisson draw (photon counting) comes first and the read noise second.
* It has an ``add_noise`` switch, to test a measurement's bias without noise.
* Its docstring gives the unit of every quantity, and a test in
  ``test_synthetic_generators.py`` recovers the truth that went in.
"""

from astrometricslib.test.synthetic.frame_solutions import drifted_frame_solves
from astrometricslib.test.synthetic.frame_worker import measure_reference_stars
from astrometricslib.test.synthetic.photometry_frame import (
    SyntheticStar,
    drifted_stars,
    make_drifted_sequence,
    make_photometry_fits,
    make_photometry_frame,
    render_stars,
    star_flux_multipliers,
)
from astrometricslib.test.synthetic.spectral_frame import (
    LINE_FWHM_PX,
    SyntheticSpectralFrame,
    make_spectral_frame,
)
from astrometricslib.test.synthetic.variability_field import (
    InjectedVariable,
    SyntheticVariabilityField,
    make_variability_field,
)

__all__ = [
    "LINE_FWHM_PX",
    "InjectedVariable",
    "SyntheticSpectralFrame",
    "SyntheticStar",
    "SyntheticVariabilityField",
    "drifted_frame_solves",
    "drifted_stars",
    "make_drifted_sequence",
    "make_photometry_fits",
    "make_photometry_frame",
    "make_spectral_frame",
    "make_variability_field",
    "measure_reference_stars",
    "render_stars",
    "star_flux_multipliers",
]
