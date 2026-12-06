"""Purpose: Public names of the synthetic truth-known frame generators.

Description: Re-exports the generators that build artificial photometry
and spectroscopy frames with known answers, for use in tests. See the
README.md in this folder for what each one produces and how to extend it.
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
