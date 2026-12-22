"""Tools to read the brightness of a spectral streak in an image.

This file provides two ways to measure a spectrum:
1. Basic: Draws a straight rectangular box over the spectrum and adds up
   all the light inside it.
2. Advanced (Traced): Carefully follows the exact center of the spectrum as
   it bends or widens. It sizes the box from the spectrum's width, smoothed
   over many steps so that fit noise does not make the box jump by a whole
   pixel from one step to the next (`traced_aperture_half_widths_px`). The
   box can end part-way through a pixel, and each edge pixel counts for the
   fraction of it inside the box (`box_pixel_weights`).

Pipeline stage: sky background subtraction
------------------------------------------
Purpose: the box we add up contains the star's light AND the glow of the
night sky (city lights, moonlight, airglow). If we leave the sky in, it
does two kinds of damage to the spectrum:

* It adds a flat pedestal under the whole spectrum. Dark absorption lines
  are measured against "star plus sky" instead of "star alone", so they
  look shallower than they really are.
* Sky glow has its own bright lines (for example sodium and mercury street
  lamps). These add fake bumps at exact wavelengths, including near real
  absorption lines such as the sodium D line.

So, at every step along the spectrum, every extraction method in this file
measures the sky in narrow "sky bands" just outside the box, on both sides
of the streak, and subtracts that sky level from the box total. The sky
level is the mean of the two bands' medians, or the lower-valued band's
median alone when the bands disagree by more than noise allows
(`measure_sky`). This stage runs BEFORE wavelength calibration, so the
calibrator and every later stage (feature detection, classification) only
ever see star light.

In a crowded field the "sky" beside a star is mostly the light of other
stars: their spectra overlap, and the glow around each one adds up. That
light is under our star's box as well, so subtracting it is right. On the
M 13 stack it was large: for stars of magnitude 8.5-9, 50-90% of the raw
spectrum was this background, growing toward the red, and K stars looked
like M stars until it was removed. The Vega
frame, by contrast,
is a bright star in a sparse field, and only 0.6% of its spectrum was sky.
Check a fainter star in a busier field before trusting a change to this
stage.

Per-sample uncertainty
----------------------
When the extractor has a `PixelNoiseModel`, every reading also gets a
variance (the square of its 1-sigma error), kept in
`last_diagnostics.sample_variance`. The variance is the photon and read
noise of the pixels in the box, with each edge pixel's fraction squared,
plus the variance of the sky level times the square of the box's total
weight. A sample between two columns blends two readings, and its variance
blends theirs with the squared weights. `intensity_variance` describes the
model and its limits.

What this stage does NOT do: it does not remove Earth's atmosphere
absorption (telluric lines from oxygen and water vapour). Those are dips
in the star's own light after it passes through the air, so they are not
part of the sky glow that we measure beside the streak.

Limits of adding up a box
-------------------------
Both methods here add up the light in a box. That is simple and works well
for a star whose streak looks the same at every colour. It gives a
distorted spectrum when the streak's blur changes with wavelength, because
the light of neighbouring wavelengths then lands in each other's boxes.
Neveu et al. (2024, Astronomy & Astrophysics 684, A21) describe this and
the alternative: model the whole 2D image, with a blur for every
wavelength, and fit it to the pixels. We do not do that.

The blur does change with wavelength in this setup. A grating placed in a
converging beam (the Star Analyzer 200 sits in front of the sensor) blurs
the redder light more, and that paper reports the same for a grating of
that kind. Measured on the stored spectra (2026-09-26, the fitted trail
width, in pixels): Vega 1.2 at 4200 A, 1.9 at 5000 A, 1.6 at 6600 A and
1.9 at 7400 A, and the other four stars checked show the same pattern. It
is not a steady rise, so we have no simple correction for it.

What this costs, as far as we know:

* Balmer lines look shallower than the reference spectra's, more so toward
  the red. On Vega, the observed depth as a fraction of the reference's
  (2026-09-26, blurring the reference with a width that grows with
  wavelength instead of one fixed width) went from 1.03 to 0.98 at
  H-gamma, 0.68 to 0.85 at H-beta and 0.23 to 0.65 at H-alpha. So part of
  the gap comes from the blur changing with colour, and part is still
  unexplained. Treat line depths, especially H-alpha, as understated.
* The zero-order star of a bright target is saturated, so its position
  comes from `find_zero_order_position`, not from a fit to the star.

Do not read this as a measured size of the error for any one star. It has
not been tested that a 2D fit would remove the gap.
"""

import logging
import math
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
from scipy.ndimage import binary_dilation, median_filter

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.foundation.errors import ConfigurationError, InvalidArgumentError
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.shared.neighbor_masking import clipped_median_and_sigma
from astrometricslib.pipelines.spectroscopy.pre_processing.held_parameter_values import held_value
from astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance import (
    PixelNoiseModel,
    combine_neighbour_variances,
    median_variance_factor,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.sky_neighbor_mask import (
    SKY_MASKED_FRACTION_LIMIT,
    NeighborTrails,
)
from astrometricslib.utilities.robust_statistics import robust_sigma

logger = logging.getLogger(__name__)

try:
    # pyrefly: ignore[missing-import] -- compiled from _extractor_c.c by
    # build/linux/setup_venv.sh. Only the source is tracked, so a static
    # checker cannot introspect the .so.
    #
    # The compiled fit is required, not optional. This function runs once
    # per pixel column along a spectrum, about 416 calls per star and 10+
    # stars per frame. Measured 2026-08-27: ~2.7 microseconds per call in C
    # versus ~890 microseconds for an astropy fit, about 3.7 seconds per
    # frame. The import is allowed to fail here so the package still
    # imports; `fit_cross_section_gaussian` raises when the module is
    # missing.
    from astrometricslib.pipelines.spectroscopy.pre_processing._extractor_c import (
        fit_cross_section_gaussian_c as _fit_cross_section_c,
    )

    HAS_C_EXTENSION = True
except ImportError:
    _fit_cross_section_c = None
    HAS_C_EXTENSION = False

# The minimum number of pixels we need to confidently find the center of
# the spectrum line. If the line is too thin, the math will fail, so we
# give up on that step. The compiled fit in _extractor_c.c applies this
# same value (5); this entry is its record in the parameter register.
_MINIMUM_CROSS_SECTION_SAMPLES = TunedParameter(
    name="spectroscopy.minimum_cross_section_samples",
    default=5,
    unit="px",
    description="The fewest pixels needed to find the centre of the spectrum line.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D35",
)

# How wide to make the reading box, compared to the measured width of the
# spectrum. A value of 2.5 is wide enough to capture almost all (99%) of
# the star's light without accidentally including too much empty black sky.
APERTURE_SIGMA_MULTIPLIER = TunedParameter(
    name="spectroscopy.aperture_sigma_multiplier",
    default=2.5,
    unit="× sigma",
    description="How wide to make the reading box, as a multiple of the measured spectrum width.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-04",
)

# How many neighbouring steps the width is smoothed over before it sets the
# box size. The width is fitted again at every step and each fit is noisy
# (about 0.01 px on a bright star, several times more on a faint one). A box
# that follows each fit directly changes size from step to step, and every
# change shows up in the spectrum as a step in brightness that the star did
# not cause. The real width changes over hundreds of steps (Vega: 1.2 px at
# 4200 A to 1.9 px at 5000 A, 400 or so steps), so a median over 61 steps
# removes the noise and still follows the change. 61 steps is about a tenth
# of a typical trail (Vega's has 563). Chosen by judgement, not tuned.
APERTURE_SIGMA_SMOOTHING_STEPS = TunedParameter(
    name="spectroscopy.aperture_sigma_smoothing_steps",
    default=61,
    unit="steps",
    description="How many neighbouring steps the width is smoothed over before it sets the box size.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-04",
)

# The smallest box half-width the traced extraction will use, in pixels.
_MINIMUM_APERTURE_HALF_WIDTH_PX = TunedParameter(
    name="spectroscopy.minimum_aperture_half_width_px",
    default=1.0,
    unit="px",
    description="The smallest box half-width the traced extraction uses.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D35",
)

# The narrowest line width (in pixels) we'll accept as a real measurement,
# not a math mistake. A Gaussian fit needs a handful of pixels spread
# across its width to tell a real line from noise; if the fitter reports
# something narrower than half a pixel, it isn't describing the star --
# it has locked onto a single noisy sample and shrunk the curve down to
# fit that one point almost exactly, the same way you could draw a
# "curve" through just one dot on a graph. This exact failure was found
# empirically while testing this file's C extension against its Python
# fallback: on a noisy, barely-resolved line, one solver's fit collapsed
# to a sigma of about 1e-38, which is far below anything a real spectral
# line could be, but was still being accepted because the only existing
# check was "greater than zero".
_MINIMUM_FIT_SIGMA_PX = TunedParameter(
    name="spectroscopy.minimum_fit_sigma_px",
    default=0.5,
    unit="px",
    description="The narrowest line width accepted as a real measurement.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D35",
)

# --- Sky background subtraction (see the module docstring) ---------------
# The sky is measured in two strips ("sky bands"), one on each side of the
# reading box, like this (top-down view across the streak):
#
#     | sky band | gap | reading box (the star) | gap | sky band |
#
# The gap keeps the sky bands away from the star's own faint outer glow (its
# "wings"), which stretches past the reading box. If a band touches the
# wings, we would subtract some of the star's real light and call it sky.
# gap = 6 px: swept on a real frame (Vega, ASI533MM Pro + 405 mm, 2026-09-19).
# Moving the bands out from a 2 px gap to a 6 px gap dropped the amount
# "removed" from 2.05% to 0.57% of
# the total flux, which is the wings leaving the band. Past 6 px the drop is
# slower (0.46% at 8 px, 0.17% at 30 px), so the extra distance gains little
# but risks reaching a neighbouring star's spectrum. That sweep is a
# one-frame result on a sparse field. The same 6 px gap was later used on the
# crowded M 13 stack, where it gave K0V for a K0 star and correct-side types
# for most of the others),
# but no sweep of the gap was run there.
# It stands for a gap of about one and a half trail widths (6 on the
# reference setup, 1.5 × the trail width), so it follows the trail width the
# run measures.
SKY_BAND_GAP_PX = TunedParameter(
    name="spectroscopy.sky_band_gap_px",
    default=factor_for(6, RunBasis.TRAIL_WIDTH_PX),
    unit="× trail width",
    description="The gap between the reading box and each sky band.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-01",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Vega",),
    basis=RunBasis.TRAIL_WIDTH_PX,
    reference_value=6,
)

# Wider bands give a steadier median (more pixels, less noise). Narrower
# bands follow a changing sky better. 10 px gives 20 sky pixels per step,
# enough that a few odd pixels cannot move the median, while the bands stay
# close to the star. Chosen in the same Vega sweep as the gap above (gap 6,
# width 10). Line depths (Na D, H-beta, H-gamma) moved by less than 0.002
# across all the widths tried, so this is not a sensitive setting on that
# frame. Same one-frame caveat as the gap.
SKY_BAND_WIDTH_PX = TunedParameter(
    name="spectroscopy.sky_band_width_px",
    default=10,
    unit="px",
    description="The width of each sky band.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-01",
)

# The fewest sky pixels we will trust in one band. Near the edge of the image
# a band can be cut off. If fewer than this many pixels are left in a band,
# one or two noisy pixels would decide its sky level, so that band is not
# used. If neither band has enough, we skip the subtraction for that step
# instead of guessing.
SKY_BAND_MINIMUM_SAMPLE_COUNT = TunedParameter(
    name="spectroscopy.sky_band_minimum_sample_count",
    default=4,
    unit="count",
    description="The fewest sky pixels trusted in one band.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D04",
)


def fit_cross_section_gaussian(
    data: np.ndarray,
    center: tuple[float, float],
    perpendicular_vector: tuple[float, float],
    search_radius: float,
) -> tuple[float, float] | None:
    """Look sideways across the spectrum to find its exact center and width.

    Parameters
    ----------
    data : `numpy.ndarray`
        The picture data.
    center : `tuple[float, float]`
        Where we think the center is `(x, y)`.
    perpendicular_vector : `tuple[float, float]`
        An arrow pointing exactly sideways across the spectrum.
    search_radius : `float`
        How many pixels sideways to look.

    Returns
    -------
    fit_result : `tuple[float, float]` or `None`
        How far off our guess was (offset) and how wide the line is (sigma).
        Returns None if we couldn't find a clear line.

    Raises
    ------
    InvalidArgumentError
        If `data` is not a 2-D array.
    ConfigurationError
        If the compiled `_extractor_c` module is missing.
    """
    if _fit_cross_section_c is None:
        raise ConfigurationError(
            "The compiled spectrum fit module `_extractor_c` is missing. "
            "Build it by running build/linux/setup_venv.sh (Linux) or "
            "build/packaging/build_extractor_c.py (Windows)."
        )
    if data.ndim != 2:
        raise InvalidArgumentError(f"Cross-section fitting needs a 2-D image, got {data.ndim} dimensions.")

    # The C path reads float64 pixels directly out of the array
    # buffer, so hand it exactly that. This is free on the hot path:
    # AstrometricsImage.data is already contiguous float64, and
    # ascontiguousarray returns that same object untouched rather
    # than copying (measured at 0.3 microseconds for a 4000x6000
    # frame). Only an unusual dtype or a strided view pays a copy,
    # and those would otherwise be the cases the C path got wrong.
    # A column the C fit rejects stays rejected: a second try with
    # astropy found a fit in 0.8% of the C fit's rejections on M 13
    # (1,323 of 162,782 columns) and cost about half of the run time
    # (issue #236).
    c_input = np.ascontiguousarray(data, dtype=np.float64)
    return _fit_cross_section_c(c_input, center, perpendicular_vector, float(search_radius))


def fit_trail_centerline_polynomial(raw_centers: list[float | None], degree: int) -> list[float]:
    """Draw a smooth curve through all the center points we found.

    Sometimes we can't find the center perfectly because a pixel is too dark
    or completely blown out (white). This fits a smooth curve through the
    points we *did* find, so we can guess where the center should have been
    in the bad spots.

    Parameters
    ----------
    raw_centers : `List[Optional[float]]`
        One entry per step along the dispersion axis; `None` where the
        per-position Gaussian fit failed.
    degree : `int`
        Polynomial degree to fit.

    Returns
    -------
    smoothed_centers : `List[float]`
        One smoothed centerline value per step, same length as
        `raw_centers`. Falls back to all-zero (no correction) if too few
        steps produced a valid fit to constrain the requested degree.

    """
    valid_indices = [index for index, center in enumerate(raw_centers) if center is not None]
    if len(valid_indices) < degree + 1:
        return [0.0] * len(raw_centers)

    valid_values = [raw_centers[index] for index in valid_indices]
    coefficients = np.polyfit(valid_indices, valid_values, deg=degree)
    all_indices = np.arange(len(raw_centers))
    return [float(value) for value in np.polyval(coefficients, all_indices)]


# A line of pixels across a nebula's box is smooth on the scale of tens of
# pixels, but another star's trail crossing it is a narrow spike. To tell them
# apart, each line is compared with a median-smoothed copy of itself. A
# running median ignores anything narrower than half its window, so the window
# must be wider than twice a trail and narrower than the nebula's own
# structure. Measured on the M 27 spectral stack (2026-09-24), the flagged
# spikes were a median 7 pixels wide (5-11 for the middle 80%, including the
# dilation below), so 31 pixels is comfortably wide enough. It is a first
# choice, checked only on M 27 and M 57 and not tuned.
# It stands for about eight trail widths (31 on the reference setup, 7.9 ×
# the trail width), so it follows the trail width the run measures.
CONTAMINANT_BASELINE_WIDTH_PX = TunedParameter(
    name="spectroscopy.contaminant_baseline_width_px",
    default=factor_for(31, RunBasis.TRAIL_WIDTH_PX),
    unit="× trail width",
    description="Width of the smoothing that separates a narrow contaminating spike from a smooth box.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-D34",
    basis=RunBasis.TRAIL_WIDTH_PX,
    reference_value=31,
)

# A pixel counts as part of a contaminating spike when it stands this many
# noise-widths above the smoothed copy. 4 is the usual "clearly not noise"
# cut: with Gaussian noise fewer than 1 pixel in 15,000 passes by chance.
CONTAMINANT_THRESHOLD_SIGMA = TunedParameter(
    name="spectroscopy.contaminant_threshold_sigma",
    default=4.0,
    unit="noise sigma",
    description="A pixel is part of a contaminating spike when it stands this far above the smoothed copy.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D34",
)

# Each side of a flagged spike is also replaced, because a trail's faint
# edges sit below the threshold but still carry its light. Two pixels is a
# judgement, not a measurement: on M 27 it leaves 5.9% of the box replaced.
# It stands for about half a trail width (2 on the reference setup, 0.51 ×
# the trail width), so it follows the trail width the run measures.
CONTAMINANT_DILATION_PX = TunedParameter(
    name="spectroscopy.contaminant_dilation_px",
    default=factor_for(2, RunBasis.TRAIL_WIDTH_PX),
    unit="× trail width",
    description="How many pixels each side of a flagged spike are also replaced.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-D34",
    basis=RunBasis.TRAIL_WIDTH_PX,
    reference_value=2,
)

# The box cut around the zero-order star when its position is refined is
# 21 pixels wide (10 on each side of the middle). It must hold the whole star
# image and its faint wings but stay small enough that the trail of the
# spectrum and neighbors fill little of it. 10 px is 4.3 star widths on the
# reference setup. It was chosen by judgment, and no sweep was run on it.
# It stands for about four star widths (10 on the reference setup, 4.29 × the
# star width), so it follows the star width the run measures.
CENTROID_BOX_HALF_WIDTH_PX = TunedParameter(
    name="spectroscopy.centroid_box_half_width_px",
    default=factor_for(10, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Half the width of the box cut around the zero-order star to refine its position.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-D57",
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=10,
)

# The window that is moved onto the star inside the box above. It must stay
# smaller than the box, so the window never reaches the box edge, and wide
# enough to hold the star's wings. 8 px is 80% of the box half-width, and on
# the reference setup 3.4 star widths. It was chosen by judgment, not tuned.
# Because the box above scales with the same basis, the window stays inside
# the box on any setup.
# It stands for about three and a half star widths (8 on the reference
# setup, 3.43 × the star width), so it follows the star width the run
# measures.
CENTROID_WINDOW_HALF_WIDTH_PX = TunedParameter(
    name="spectroscopy.centroid_window_half_width_px",
    default=factor_for(8.0, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Half the width of the window that is moved onto the zero-order star to refine its position.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-D57",
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=8.0,
)


def replace_narrow_spikes(cross_section: np.ndarray) -> np.ndarray:
    """Swap narrow bright spikes in one line of pixels for the smooth level.

    This is the measuring half of the contaminant rejection stage. It is
    meant for a nebula's wide reading box, where the trails and zero-order
    points of ordinary stars cross the box and would otherwise be added to
    the nebula's spectrum as fake bumps (on M 27 the strongest, near 6100
    Angstroms, was 0.32 in units where the nebula's hump is 0.1). Turning
    this on for ordinary point-source extraction was tried on 2026-09-27,
    after a star (HD 5747, a G8III) showed the same kind of narrow spike
    (near 5170 Angstroms) in its own raw spectrum, and reverted the same
    day: a star's own reading box is itself narrower than
    `CONTAMINANT_BASELINE_WIDTH_PX`, so its own real trace reads as a
    "spike" against that wider baseline and gets erased. See
    `SpectroscopyConfig.reject_narrow_contaminants` for the regression this
    caused and what would need to change before trying again.

    Steps:
    1. Smooth the line with a running median. A median ignores a spike
       that is narrower than half the window, so the result follows the
       nebula and the sky but not the trails.
    2. Subtract the smoothed line. What is left is noise plus the spikes.
    3. Measure the noise from the middle value of the leftovers' distance
       from their own middle (the median absolute deviation, times 1.4826 to
       match a Gaussian's spread). Spikes are too few to move it.
    4. Any pixel more than `CONTAMINANT_THRESHOLD_SIGMA` noise-widths above
       the smoothed line is a spike (on a line with no noise at all, any
       excess is a spike). It and its neighbours within
       `CONTAMINANT_DILATION_PX` are replaced by the smoothed value.

    Only bright spikes are replaced. A dark dip (a dead pixel, a gap) is
    left alone because other stars can only add light, never remove it.

    Parameters
    ----------
    cross_section : `numpy.ndarray`
        One line of pixels across the box.

    Returns
    -------
    cleaned : `numpy.ndarray`
        A copy of the line with spikes replaced. The input is not changed.
        A line shorter than the smoothing window comes back unchanged.
    """
    values = np.asarray(cross_section, dtype=float)
    if values.size < held_value(CONTAMINANT_BASELINE_WIDTH_PX):
        return values.copy()
    finite = np.isfinite(values)
    if not finite.all():
        return values.copy()
    baseline = median_filter(values, size=held_value(CONTAMINANT_BASELINE_WIDTH_PX), mode="nearest")
    residual = values - baseline
    noise_width = robust_sigma(residual)
    is_spike = residual > held_value(CONTAMINANT_THRESHOLD_SIGMA) * noise_width
    if not is_spike.any():
        return values.copy()
    is_spike = binary_dilation(is_spike, iterations=held_value(CONTAMINANT_DILATION_PX))
    return np.where(is_spike, baseline, values)


# Each sky band is cleaned before its median is taken: pixels further than
# this many sigma from the band's median are dropped, and the median and
# sigma are found again, until nothing more is dropped. Three sigma drops a
# hot pixel, a cosmic ray or the edge of a faint passing trail, and keeps
# 99.7 percent of plain sky noise, so it leaves the median unbiased.
SKY_CLIP_SIGMA = TunedParameter(
    name="spectroscopy.sky_clip_sigma",
    default=3.0,
    unit="sigma",
    description="Pixels further than this many sigma from a sky band's median are dropped.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D03",
)

# The most clipping passes per band. Three or four passes settle on a typical
# band of 10 pixels; the cap only stops a pathological band from looping.
SKY_CLIP_MAX_PASSES = TunedParameter(
    name="spectroscopy.sky_clip_max_passes",
    default=5,
    unit="count",
    description="The most clipping passes per sky band.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D03",
)

# How many times the noise of the difference between the two band medians
# the bands may differ before the pipeline treats the higher one as
# contaminated (a neighbour's trail or glow in it) and uses only the
# lower-valued band. A false alarm costs little: the answer then falls back
# to that band alone, which reads about half a band-median noise low.
# Measured 2026-12-19 on 370 clean rows of the Alcor spectral stack (the star's
# own trail, before the dot): with the camera-noise floor (see
# `_sky_from_band_statistics`) the difference of the two band medians in noise
# units had a standard deviation of 1.19 and 1.4 percent of rows passed 3;
# with the pooled floor of 0.75 it had 1.76 and 8.4 percent. One field.
SKY_CONTAMINATION_SIGMA = TunedParameter(
    name="spectroscopy.sky_contamination_sigma",
    default=3.0,
    unit="sigma",
    description=(
        "How many noise units the two sky band medians may differ before the higher is called contaminated."
    ),
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-03",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Alcor",),
)

# The noise used to judge whether the two band medians differ is the lower
# of the two bands' pixel scatter, but never below the camera model's noise at
# the sky level (`PixelNoiseModel`). Only when there is no camera model, the
# floor is this fraction of the scatter of both bands pooled. With only 10
# pixels per band, the lower of
# two scatter estimates is often well below the true scatter, and with the
# lower one alone about 11 percent of steps on plain sky noise were flagged
# as contaminated; with this floor about 4 percent are, while a band half
# filled by a neighbour's trail is still flagged in most cases (simulated
# 2026-10-10: 10-pixel bands of normal noise, clean sky bias -0.30 ADU at 13
# ADU of noise per pixel, against -2.6 ADU for taking the lower median).
# Chosen by simulation, not from real frames.
SKY_POOLED_NOISE_FLOOR = TunedParameter(
    name="spectroscopy.sky_pooled_noise_floor",
    default=0.75,
    unit="fraction",
    description="The fraction of the pooled scatter below which the band noise is never taken.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-03",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Vega", "M 13", "M 27", "M 57"),
)

# The standard error of a median of normal data is this many times the
# data's sigma divided by the square root of the sample count:
# sqrt(pi / 2) = 1.2533.
MEDIAN_STANDARD_ERROR_FACTOR = 1.2533

# A step's sky band reading when nothing was measured: NaN for the level and
# variance of each of the two bands (see `ExtractionDiagnostics`).
_EMPTY_BAND_READING = (np.nan, np.nan, np.nan, np.nan)

# The labels for how a sky level was found; see `SkyMeasurement`.
SKY_MODE_BOTH_BANDS = "both_bands"
SKY_MODE_LOWER_BAND_CONTAMINATED = "lower_band_contaminated"
SKY_MODE_UPPER_BAND_CONTAMINATED = "upper_band_contaminated"
SKY_MODE_SINGLE_BAND = "single_band"
SKY_MODE_NO_SKY = "no_sky"


@dataclass(frozen=True)
class SkyMeasurement:
    """The sky level at one step along the spectrum and how it was found.

    Attributes
    ----------
    level_per_pixel : `float`
        The sky brightness of a single pixel, in ADU (the camera's counts).
        `0.0` when no sky could be measured.
    mode : `str`
        How the level was found. `"both_bands"`: the mean of the two band
        medians. `"lower_band_contaminated"`: the band on the low-index
        side of the trail was the brighter of the two and differed from the
        other by more than `SKY_CONTAMINATION_SIGMA` times the noise, so
        only the other band was used. `"upper_band_contaminated"`: the same
        for the band on the high-index side. `"single_band"`: only one band
        had enough pixels on the image. `"no_sky"`: neither had.
    level_variance : `float`
        The variance of `level_per_pixel` (the square of its 1-sigma
        error), in ADU squared. Each band's median has a variance of about
        ``(pi / 2) * s**2 / (n + 1.4)`` for `n` pixels with scatter `s` (see
        `median_variance_factor`); the mean of two bands has a quarter of
        the sum of their two variances. `0.0` when no sky could be measured.
    masked_pixel_count : `int`
        How many band pixels the neighbor mask left out of the two bands
        (0 when no mask was given).
    band_pixel_count : `int`
        How many pixels the two bands held on the image before any were left
        out (0 when no mask was given).
    dropped_band_count : `int`
        How many bands were not used because too much of them was left out
        (0, 1 or 2). With 2, `used_unmasked_fallback` is `True`.
    used_unmasked_fallback : `bool`
        `True` when no band was left to use and the sky was measured with
        nothing left out, as it is without a mask.
    """

    level_per_pixel: float
    mode: str
    level_variance: float = 0.0
    masked_pixel_count: int = 0
    band_pixel_count: int = 0
    dropped_band_count: int = 0
    used_unmasked_fallback: bool = False


@dataclass
class ExtractionDiagnostics:
    """What the extractor did during its latest extraction.

    The extractor resets this at the start of every `extract_*` call.

    Attributes
    ----------
    aperture_half_width_px : `list` [`float`]
        The half-width of the reading box at each step of a traced
        extraction, in pixels. A box reaches this far each side of its
        centre. Empty for the untraced methods, which use the same fixed
        radius at every step.
    sky_mode_counts : `dict` [`str`, `int`]
        How many sky readings used each `SkyMeasurement.mode`. Each step
        makes one reading, and a step between two columns makes two.
    sky_mask_counts : `dict` [`str`, `int`]
        How the neighbor mask treated the sky readings, empty when the
        extractor has no neighbors to keep out. ``masked_reads``: readings
        with at least one band pixel left out. ``masked_pixels`` and
        ``band_pixels``: the pixels left out and the pixels of the two bands
        before that, summed over the readings. ``dropped_band_reads``:
        readings that did not use one band (or both) because more than
        `SKY_MASKED_FRACTION_LIMIT` of it was left out, or fewer than
        `SKY_BAND_MINIMUM_SAMPLE_COUNT` pixels were left.
        ``fallback_reads``: readings where that was true of both bands, so
        the sky was measured with nothing left out. Like `sky_mode_counts`,
        a step between two columns makes two readings.
    sample_variance : `list` [`float`]
        The variance of each step's reading (the square of its 1-sigma
        error), in the image's units squared, one value per step in the same
        order as the profile the `extract_*` call returned. NaN for a step
        that is off the image. Empty when the extractor has no
        `PixelNoiseModel`. The summary from `as_dict` leaves it out.
    _sky_band_readings : `list` [`tuple` [`float`, `float`, `float`, `float`]]
        Private. One entry per step, in the same order as the profile the
        `extract_*` call returned: the level and variance of the sky band
        before the reading box, then the level and variance of the band
        after it, as ``(lower_level, lower_variance, upper_level,
        upper_variance)``. Levels are in ADU per pixel and variances are
        in ADU squared. Each is the band's own clipped median and the
        variance of that median (see `_sky_level_variance`), kept apart so
        a nebula line in one band can be told from a star line. NaN for a
        band with too few pixels, for a step off the image, and for every
        step when sky subtraction is off. A step between two columns blends
        the two columns' readings the way the flux is blended. Reading the
        bands does not change the flux or its variance.
    """

    aperture_half_width_px: list[float] = field(default_factory=list)
    sky_mode_counts: dict[str, int] = field(default_factory=dict)
    sky_mask_counts: dict[str, int] = field(default_factory=dict)
    sample_variance: list[float] = field(default_factory=list)
    _sky_band_readings: list[tuple[float, float, float, float]] = field(default_factory=list)

    @property
    def dominant_sky_mode(self) -> str | None:
        """Give the sky mode used by the most readings.

        Returns
        -------
        mode : `str` or `None`
            The most common `SkyMeasurement.mode`, or `None` when no sky
            was read.
        """
        if not self.sky_mode_counts:
            return None
        return max(self.sky_mode_counts, key=lambda mode: self.sky_mode_counts[mode])

    @property
    def contaminated_sky_fraction(self) -> float:
        """Give the fraction of sky readings that had to drop a band.

        Returns
        -------
        fraction : `float`
            The share of readings in either "contaminated" mode, 0 to 1.
            `0.0` when no sky was read.
        """
        total = sum(self.sky_mode_counts.values())
        if total == 0:
            return 0.0
        contaminated = self.sky_mode_counts.get(SKY_MODE_LOWER_BAND_CONTAMINATED, 0) + (
            self.sky_mode_counts.get(SKY_MODE_UPPER_BAND_CONTAMINATED, 0)
        )
        return contaminated / total

    def as_dict(self) -> dict[str, object]:
        """Give a short summary of the extraction as plain values.

        The summary is what the pipeline saves on the star's spectroscopy
        result. The list of half-widths is boiled down to its median and its
        spread, so a long trace does not bloat the saved record.

        Returns
        -------
        summary : `dict`
            ``sky_mode_counts`` (`dict` [`str`, `int`]),
            ``dominant_sky_mode`` (`str` or `None`),
            ``contaminated_sky_fraction`` (`float`),
            ``aperture_half_width_median_px`` (`float` or `None`) and
            ``aperture_half_width_spread_px`` (`float` or `None`, the
            standard deviation). Both half-width values are `None` for the
            untraced methods, which keep no half-widths.
        """
        half_widths = np.asarray(self.aperture_half_width_px, dtype=float)
        has_widths = half_widths.size > 0
        return {
            "sky_mode_counts": {mode: int(count) for mode, count in self.sky_mode_counts.items()},
            "dominant_sky_mode": self.dominant_sky_mode,
            "contaminated_sky_fraction": float(self.contaminated_sky_fraction),
            "aperture_half_width_median_px": float(np.median(half_widths)) if has_widths else None,
            "aperture_half_width_spread_px": float(np.std(half_widths)) if has_widths else None,
        }


def _clipped_band_statistics(band: np.ndarray) -> tuple[float, float, int] | None:
    """Find a sky band's median and noise after clipping outlying pixels.

    Parameters
    ----------
    band : `numpy.ndarray`
        The pixels of one sky band, in ADU. Non-finite values are ignored.

    Returns
    -------
    statistics : `tuple` [`float`, `float`, `int`] or `None`
        The median, the standard deviation of one pixel, and the number of
        pixels kept, or `None` when fewer than `SKY_BAND_MINIMUM_SAMPLE_COUNT`
        finite pixels exist.
    """
    return clipped_median_and_sigma(
        band,
        minimum_count=held_value(SKY_BAND_MINIMUM_SAMPLE_COUNT),
        maximum_passes=held_value(SKY_CLIP_MAX_PASSES),
        clip_sigma=held_value(SKY_CLIP_SIGMA),
    )


def _sky_level_variance(bands: list[tuple[float, float, int]], noise_model: PixelNoiseModel | None) -> float:
    """Give the variance of the sky level made from one or two bands.

    Each band's median has a variance of ``s**2 * median_variance_factor(n)``
    for `n` kept pixels with pixel variance ``s**2``. The sky level is the
    mean of the medians of the bands in use, so its variance is the sum of
    those over the square of the band count.

    The pixel variance `s**2` is the scatter of the bands' pixels about their
    medians, pooled over the bands in use (``n - 1`` degrees of freedom
    each). A band of ten pixels gives a noisy scatter, and the 3-sigma
    clipping in `_clipped_band_statistics` reads it about 12 percent low in
    variance on plain noise. So when a noise model is given, `s**2` is never
    taken below what the camera model predicts for pixels at the sky level
    (``a * level + b``, see `PixelNoiseModel`): sky pixels cannot scatter
    less than their photon and read noise. The noise the model misses, measured
    on the image's empty sky (`PixelNoiseModel.excess_variance`), is part of
    that floor. A larger measured scatter (a
    neighbour's light in the band, flat-field residue) still counts in full.

    Parameters
    ----------
    bands : `list` [`tuple` [`float`, `float`, `int`]]
        The median, pixel scatter and kept-pixel count of each band in use,
        as `_clipped_band_statistics` returns them. One or two entries.
    noise_model : `PixelNoiseModel` or `None`
        The camera noise, or `None` to use the measured scatter alone.

    Returns
    -------
    variance : `float`
        The variance of the sky level per pixel, in the image's units
        squared.
    """
    degrees_of_freedom = sum(count - 1 for _, _, count in bands)
    pixel_variance = (
        sum((count - 1) * noise**2 for _, noise, count in bands) / degrees_of_freedom
        if degrees_of_freedom > 0
        else 0.0
    )
    if noise_model is not None:
        level = max(sum(median for median, _, _ in bands) / len(bands), 0.0)
        pixel_variance = max(
            pixel_variance,
            noise_model.poisson_coefficient * level + noise_model.read_variance + noise_model.excess_variance,
        )
    return pixel_variance * sum(median_variance_factor(count) for _, _, count in bands) / len(bands) ** 2


def _blend_band_readings(
    lower_reading: tuple[float, float, float, float],
    upper_reading: tuple[float, float, float, float],
    upper_weight: float,
) -> tuple[float, float, float, float]:
    """Blend the sky band readings of two neighbouring columns.

    This follows the way the flux of the two columns is blended (see
    `SpectrumExtractor._measure_aperture_at_position`): the level is the
    weighted mean and the variance is that of a blend of two independent
    readings. A band that has a number in only one column keeps that
    column's numbers.

    Parameters
    ----------
    lower_reading, upper_reading : `tuple` [`float`, `float`, `float`, `float`]
        The lower band's level and variance, then the upper band's, for the
        column below and the column above the step.
    upper_weight : `float`
        The weight of the upper column, 0 to 1.

    Returns
    -------
    reading : `tuple` [`float`, `float`, `float`, `float`]
        The blended reading of the step, in the same layout.
    """
    blended: list[float] = []
    for band_start in (0, 2):
        level_below, variance_below = lower_reading[band_start : band_start + 2]
        level_above, variance_above = upper_reading[band_start : band_start + 2]
        if np.isnan(level_above):
            blended.extend((level_below, variance_below))
        elif np.isnan(level_below):
            blended.extend((level_above, variance_above))
        else:
            blended.append((1.0 - upper_weight) * level_below + upper_weight * level_above)
            blended.append(combine_neighbour_variances(variance_below, variance_above, upper_weight))
    return (blended[0], blended[1], blended[2], blended[3])


def sky_band_ranges(
    line_length: int, aperture_center: float, aperture_half_width: float
) -> tuple[tuple[int, int], tuple[int, int]]:
    """Give the pixel ranges of the two sky bands on one line.

    The bands start `SKY_BAND_GAP_PX` beyond the reading box and are
    `SKY_BAND_WIDTH_PX` wide. A band that runs off the image is shorter, or
    empty.

    Parameters
    ----------
    line_length : `int`
        How many pixels the line across the spectrum has.
    aperture_center : `float`
        Index on the line of the middle of the reading box. A fractional
        value is rounded to the nearest pixel.
    aperture_half_width : `float`
        How many pixels the reading box reaches on each side of its middle.
        A fractional value is rounded up, so the bands never overlap the box.

    Returns
    -------
    lower_range, upper_range : `tuple` [`int`, `int`]
        The first pixel index of the band before the box and one past its
        last, then the same for the band after the box.
    """
    centre = round(aperture_center)
    nearest_band_edge = math.ceil(aperture_half_width) + held_value(SKY_BAND_GAP_PX)
    farthest_band_edge = nearest_band_edge + held_value(SKY_BAND_WIDTH_PX)
    return (
        (max(0, centre - farthest_band_edge), max(0, centre - nearest_band_edge)),
        (
            min(line_length, centre + nearest_band_edge + 1),
            min(line_length, centre + farthest_band_edge + 1),
        ),
    )


def sky_bands(
    cross_section: np.ndarray, aperture_center: float, aperture_half_width: float
) -> tuple[np.ndarray, np.ndarray]:
    """Cut the two sky bands out of one line of pixels across a spectrum.

    The bands start `SKY_BAND_GAP_PX` beyond the reading box and are
    `SKY_BAND_WIDTH_PX` wide. A band that runs off the image is shorter, or
    empty.

    Parameters
    ----------
    cross_section : `numpy.ndarray`
        One line of pixels running across the spectrum.
    aperture_center : `float`
        Index in `cross_section` of the middle of the reading box. A
        fractional value is rounded to the nearest pixel.
    aperture_half_width : `float`
        How many pixels the reading box reaches on each side of its middle.
        A fractional value is rounded up, so the bands never overlap the box.

    Returns
    -------
    lower_band, upper_band : `numpy.ndarray`
        The pixels of the band before the box and of the band after it.
    """
    (lower_start, lower_end), (upper_start, upper_end) = sky_band_ranges(
        cross_section.size, aperture_center, aperture_half_width
    )
    return cross_section[lower_start:lower_end], cross_section[upper_start:upper_end]


def _interval_flags(first_index: int, size: int, blocked_intervals: np.ndarray) -> np.ndarray:
    """Say which pixels of a band lie in any of the blocked stretches.

    Parameters
    ----------
    first_index : `int`
        The index on the line of the band's first pixel.
    size : `int`
        How many pixels the band has.
    blocked_intervals : `numpy.ndarray`
        Shape ``(count, 2)``: the lowest and highest pixel index each
        neighbor covers, both included (`NeighborTrails.blocked_intervals`).

    Returns
    -------
    is_blocked : `numpy.ndarray`
        Boolean, one value for each pixel of the band.
    """
    indices = np.arange(first_index, first_index + size)
    is_blocked = np.zeros(size, dtype=bool)
    for lowest, highest in blocked_intervals:
        is_blocked |= (indices >= lowest) & (indices <= highest)
    return is_blocked


def _unblocked_band_statistics(
    band: np.ndarray, is_blocked: np.ndarray
) -> tuple[tuple[float, float, int] | None, int, bool]:
    """Find a sky band's statistics with the pixels of neighbors left out.

    Parameters
    ----------
    band : `numpy.ndarray`
        The pixels of one sky band.
    is_blocked : `numpy.ndarray`
        Boolean, `True` for each pixel of the band that a neighbor covers.

    Returns
    -------
    statistics : `tuple` [`float`, `float`, `int`] or `None`
        The band's statistics as `_clipped_band_statistics` gives them from
        the pixels not left out, or `None` when the band is not used.
    masked_count : `int`
        How many pixels of the band were left out.
    is_dropped : `bool`
        `True` when the band would have been used with nothing left out but
        is not, because more than `SKY_MASKED_FRACTION_LIMIT` of it was left
        out or fewer than `SKY_BAND_MINIMUM_SAMPLE_COUNT` pixels remain.
    """
    if band.size == 0:
        return _clipped_band_statistics(band), 0, False
    masked_count = int(is_blocked.sum())
    if masked_count == 0:
        return _clipped_band_statistics(band), 0, False
    remaining = band[~is_blocked]
    if masked_count > held_value(SKY_MASKED_FRACTION_LIMIT) * band.size or remaining.size < held_value(
        SKY_BAND_MINIMUM_SAMPLE_COUNT
    ):
        return None, masked_count, band.size >= held_value(SKY_BAND_MINIMUM_SAMPLE_COUNT)
    return _clipped_band_statistics(remaining), masked_count, False


def measure_sky(
    cross_section: np.ndarray,
    aperture_center: float,
    aperture_half_width: float,
    noise_model: PixelNoiseModel | None = None,
    band_statistics: list[tuple[float, float, int] | None] | None = None,
    blocked_intervals: np.ndarray | None = None,
    blocked_flags: tuple[np.ndarray, np.ndarray] | None = None,
) -> SkyMeasurement:
    """Measure how bright the night sky is beside the spectrum.

    This is the measuring half of the sky background subtraction stage
    (see the module docstring). It looks at one line of pixels running
    straight across the streak, ignores the reading box and the gap next
    to it, and measures the two sky bands beyond.

    Each band is cleaned first: a pixel far from the band's median (a hot
    pixel, a cosmic ray, the edge of a passing trail) is dropped, and the
    band's typical value is the median of what is left. A median is the
    middle number once the pixels are sorted, so a few bright pixels cannot
    pull it up.

    The two band values are then combined:

    * When both agree to within noise, the sky level is their mean. Each
      median is a noisy estimate of the same sky, so their mean is the best
      estimate. Taking the lower of the two instead is biased low by about
      0.2 of one pixel's noise for 10-pixel bands, because the minimum of
      two noisy numbers sits below their true value. That under-subtracts
      the sky from every reading.
    * When the bands differ by more than `SKY_CONTAMINATION_SIGMA` times the
      noise of their difference, one band holds light that is not sky (the
      trail or glow of a neighbouring star, as in a star cluster). Light
      can only add to a band, so the band with the lower median is used
      alone. The noise used is set by the cleaner (lower-scatter) band,
      which has no neighbour in it.
    * When only one band has enough pixels on the image, that band is used.

    When `blocked_intervals` is given, the pixels in them are left out of
    the bands first (the light of bright neighbors, see `sky_neighbor_mask`).
    A band with more than `SKY_MASKED_FRACTION_LIMIT` of its pixels left out,
    or fewer than `SKY_BAND_MINIMUM_SAMPLE_COUNT` pixels left, is not used,
    and the other band is used alone. If neither band can be used, the sky is
    measured with nothing left out, as without a mask, and the result says
    so.

    Parameters
    ----------
    cross_section : `numpy.ndarray`
        One line of pixels running across the spectrum: a column of the
        image when the spectrum runs left to right, or a row when it runs top
        to bottom.
    aperture_center : `float`
        Index in `cross_section` of the middle of the reading box. A
        fractional value is rounded to the nearest pixel to place the bands.
    aperture_half_width : `float`
        How many pixels the reading box reaches on each side of its middle.
        A fractional value is rounded up, so the bands never overlap the
        box.
    noise_model : `PixelNoiseModel`, optional
        The camera noise. It sets a floor under the pixel scatter that the
        variance of the sky level uses (see `_sky_level_variance`). Without
        it, the measured scatter alone is used.
    band_statistics : `list`, optional
        When given, the statistics of the band before and of the band after
        the reading box (each as `_clipped_band_statistics` gives them, or
        `None`) are appended to it, so a caller that wants them need not
        clean the bands again. The sky level is the same either way.
    blocked_intervals : `numpy.ndarray`, optional
        Shape ``(count, 2)``: the lowest and highest pixel index of each
        stretch of the line to leave out of the bands, both included
        (`NeighborTrails.blocked_intervals`). Left out, no pixel is left out.
    blocked_flags : `tuple` [`numpy.ndarray`, `numpy.ndarray`], optional
        The same thing as one boolean array for each band, `True` for a pixel
        to leave out (`NeighborTrails.band_flags`). It is used when
        `blocked_intervals` is not given.

    Returns
    -------
    measurement : `SkyMeasurement`
        The sky level per pixel, in ADU, how it was found, and the variance
        of that level.
    """
    (lower_start, lower_end), (upper_start, upper_end) = sky_band_ranges(
        cross_section.size, aperture_center, aperture_half_width
    )
    lower_band, upper_band = cross_section[lower_start:lower_end], cross_section[upper_start:upper_end]
    if blocked_intervals is not None:
        blocked_flags = (
            _interval_flags(lower_start, lower_band.size, blocked_intervals),
            _interval_flags(upper_start, upper_band.size, blocked_intervals),
        )
    if blocked_flags is None:
        lower = _clipped_band_statistics(lower_band)
        upper = _clipped_band_statistics(upper_band)
        if band_statistics is not None:
            band_statistics.extend((lower, upper))
        return _sky_from_band_statistics(lower, upper, noise_model)

    lower, lower_masked, lower_dropped = _unblocked_band_statistics(lower_band, blocked_flags[0])
    upper, upper_masked, upper_dropped = _unblocked_band_statistics(upper_band, blocked_flags[1])
    dropped_count = int(lower_dropped) + int(upper_dropped)
    used_fallback = lower is None and upper is None and dropped_count > 0
    if used_fallback:
        lower = _clipped_band_statistics(lower_band)
        upper = _clipped_band_statistics(upper_band)
    if band_statistics is not None:
        band_statistics.extend((lower, upper))
    return replace(
        _sky_from_band_statistics(lower, upper, noise_model),
        masked_pixel_count=lower_masked + upper_masked,
        band_pixel_count=int(lower_band.size + upper_band.size),
        dropped_band_count=dropped_count,
        used_unmasked_fallback=used_fallback,
    )


def _sky_from_band_statistics(
    lower: tuple[float, float, int] | None,
    upper: tuple[float, float, int] | None,
    noise_model: PixelNoiseModel | None = None,
) -> SkyMeasurement:
    """Combine the statistics of the two sky bands into one sky level.

    This is the second half of `measure_sky` (read it for the rules). It is
    separate so a caller that has already cleaned the two bands, to read
    their scatter, need not clean them again.

    Parameters
    ----------
    lower, upper : `tuple` [`float`, `float`, `int`] or `None`
        The median, pixel scatter and kept-pixel count of the band before
        and of the band after the reading box, as `_clipped_band_statistics`
        gives them, or `None` for a band with too few pixels.
    noise_model : `PixelNoiseModel`, optional
        The camera noise (see `measure_sky`).

    Returns
    -------
    measurement : `SkyMeasurement`
        The sky level per pixel, in ADU, how it was found, and the variance
        of that level.
    """
    if lower is None and upper is None:
        return SkyMeasurement(0.0, SKY_MODE_NO_SKY)
    if lower is None or upper is None:
        only = upper if lower is None else lower
        return SkyMeasurement(only[0], SKY_MODE_SINGLE_BAND, _sky_level_variance([only], noise_model))

    lower_median, lower_noise, lower_count = lower
    upper_median, upper_noise, upper_count = upper
    # The lower of two noisy scatter estimates reads low on average, which
    # would flag clean sky as contaminated, so it needs a floor. Pooling both
    # bands for the floor reads high when one band holds a neighbour: a
    # bright dot in one band raised its scatter about 15 times and hid the
    # contamination (the Alcor field, 2026-12-19). So when the camera noise is
    # known, the floor is what the camera model predicts for the sky level
    # (photon and read noise, `PixelNoiseModel`), which no neighbour can
    # raise. Without a model, the floor is `SKY_POOLED_NOISE_FLOOR` of the
    # pooled scatter.
    if noise_model is not None:
        sky_level = max(min(lower_median, upper_median), 0.0)
        noise_floor = math.sqrt(noise_model.poisson_coefficient * sky_level + noise_model.read_variance)
    else:
        pooled_noise = math.sqrt(0.5 * (lower_noise**2 + upper_noise**2))
        noise_floor = held_value(SKY_POOLED_NOISE_FLOOR) * pooled_noise
    reference_noise = max(min(lower_noise, upper_noise), noise_floor)
    difference_noise = (
        MEDIAN_STANDARD_ERROR_FACTOR * reference_noise * math.sqrt(1.0 / lower_count + 1.0 / upper_count)
    )
    if abs(upper_median - lower_median) > held_value(SKY_CONTAMINATION_SIGMA) * difference_noise:
        if upper_median > lower_median:
            return SkyMeasurement(
                lower_median, SKY_MODE_UPPER_BAND_CONTAMINATED, _sky_level_variance([lower], noise_model)
            )
        return SkyMeasurement(
            upper_median, SKY_MODE_LOWER_BAND_CONTAMINATED, _sky_level_variance([upper], noise_model)
        )
    return SkyMeasurement(
        0.5 * (lower_median + upper_median),
        SKY_MODE_BOTH_BANDS,
        _sky_level_variance([lower, upper], noise_model),
    )


def measure_sky_level_per_pixel(
    cross_section: np.ndarray, aperture_center: float, aperture_half_width: float
) -> float:
    """Measure how bright the night sky is beside the spectrum.

    This gives only the number from `measure_sky`. Use `measure_sky` when
    the way the level was found matters.

    Parameters
    ----------
    cross_section : `numpy.ndarray`
        One line of pixels running across the spectrum.
    aperture_center : `float`
        Index in `cross_section` of the middle of the reading box.
    aperture_half_width : `float`
        How many pixels the reading box reaches on each side of its middle.

    Returns
    -------
    sky_level_per_pixel : `float`
        The typical sky brightness of a single pixel, in ADU. `0.0` when
        neither band has enough pixels on the image to measure it (subtract
        nothing).
    """
    return measure_sky(cross_section, aperture_center, aperture_half_width).level_per_pixel


def smooth_aperture_sigmas(sigma_px: list[float | None] | np.ndarray) -> np.ndarray:
    """Smooth the per-step trail width so the reading box changes slowly.

    Each step's width fit is noisy. A box sized straight from it would grow
    and shrink from step to step, and the extracted flux would jump with it.
    This takes a running median over `APERTURE_SIGMA_SMOOTHING_STEPS` steps,
    skipping steps whose fit failed. The median follows the slow change of
    the real width along the trail and ignores the fit noise.

    Parameters
    ----------
    sigma_px : `list` [`float` or `None`] or `numpy.ndarray`
        The fitted trail width at each step, in pixels. `None`, `NaN` or a
        value of 0 or less marks a step whose fit failed.

    Returns
    -------
    smoothed_sigma_px : `numpy.ndarray`
        The smoothed width at each step, in pixels. `NaN` where no fit
        exists anywhere in the window.
    """
    values = np.array([np.nan if value is None else value for value in sigma_px], dtype=float)
    values[~(values > 0)] = np.nan
    if values.size == 0:
        return values
    half_window = held_value(APERTURE_SIGMA_SMOOTHING_STEPS) // 2
    # Every window at once: the steps padded with gaps at both ends, so a
    # window cut short by an end holds the same values as before, plus gaps
    # that the median skips. Sorting puts the gaps last; the median is the
    # middle value, or the mean of the two middle values, of what is left,
    # exactly as `numpy.nanmedian` gives it.
    padding = np.full(half_window, np.nan)
    windows = np.sort(
        np.lib.stride_tricks.sliding_window_view(
            np.concatenate([padding, values, padding]), 2 * half_window + 1
        ),
        axis=1,
    )
    present_count = (~np.isnan(windows)).sum(axis=1)
    rows = np.arange(values.size)
    lower_middle = windows[rows, np.maximum(present_count - 1, 0) // 2]
    upper_middle = windows[rows, present_count // 2]
    smoothed = (lower_middle + upper_middle) / 2.0
    # A window with no finite width gets no value.
    smoothed[~np.isfinite(windows).any(axis=1)] = np.nan
    return smoothed


def traced_aperture_half_widths_px(
    sigma_px: list[float | None] | np.ndarray, fallback_half_width_px: float
) -> np.ndarray:
    """Give the reading-box half-width at every step of a traced extraction.

    The half-width is `APERTURE_SIGMA_MULTIPLIER` times the smoothed trail
    width (see `smooth_aperture_sigmas`), and at least one pixel. It can
    be a fraction of a pixel: the reading box weights each edge pixel by the
    fraction of it the box covers. A step whose own fit failed (the fit
    collapsed to a spike or left its window, which is most steps on a faint
    trail) is counted at the median fitted width over the whole trail before
    the smoothing, so its reading is as tight as the steps that did fit.
    Only when no step fit at all does every step use the fallback, which is
    the fixed box the extractor reads there.

    Parameters
    ----------
    sigma_px : `list` [`float` or `None`] or `numpy.ndarray`
        The fitted trail width at each step, in pixels. `None`, `NaN` or a
        value of 0 or less marks a step whose fit failed.
    fallback_half_width_px : `float`
        The half-width, in pixels, for every step when no step's fit worked.

    Returns
    -------
    half_widths_px : `numpy.ndarray`
        The half-width at each step, in pixels.
    """
    raw = np.array([np.nan if value is None else value for value in sigma_px], dtype=float)
    fitted = np.isfinite(raw) & (raw > 0)
    if not fitted.any():
        return np.full(raw.size, float(fallback_half_width_px))
    # A failed step is given the median fitted width before the smoothing, so
    # a stretch where most fits failed still gets a steady box.
    filled = np.where(fitted, raw, float(np.median(raw[fitted])))
    smoothed = smooth_aperture_sigmas(filled)
    return np.maximum(
        held_value(_MINIMUM_APERTURE_HALF_WIDTH_PX), held_value(APERTURE_SIGMA_MULTIPLIER) * smoothed
    )


def box_pixel_weights(
    line_length: int, aperture_center: float, aperture_half_width: float
) -> tuple[np.ndarray, np.ndarray]:
    """Give the pixels a reading box touches and how much of each it covers.

    A pixel at index `i` spans `i - 0.5` to `i + 0.5`. A box with half-width
    `h` centred on `c` reaches `h` pixels beyond the centre pixel, so its
    edges sit at `c - h - 0.5` and `c + h + 0.5`. Each pixel's weight is the
    fraction of it inside the box, 0 to 1. A whole-number centre and
    half-width give a weight of 1 to every pixel from `c - h` to `c + h`,
    which is the box the extractor always read. A fractional half-width
    gives the edge pixels a weight between 0 and 1, so the reading grows
    smoothly as the box grows.

    Parameters
    ----------
    line_length : `int`
        The number of pixels in the line across the spectrum.
    aperture_center : `float`
        Where the middle of the box is, as a pixel index (may be fractional).
    aperture_half_width : `float`
        How far the box reaches each side of its middle, in pixels.

    Returns
    -------
    indices : `numpy.ndarray`
        The indices of the pixels with a weight above zero, on the image.
    weights : `numpy.ndarray`
        The fraction of each of those pixels the box covers.
    """
    low_edge = aperture_center - aperture_half_width - 0.5
    high_edge = aperture_center + aperture_half_width + 0.5
    first = max(0, math.floor(low_edge - 0.5))
    last = min(line_length, math.ceil(high_edge + 0.5) + 1)
    if first >= last:
        return np.array([], dtype=int), np.array([], dtype=float)
    indices = np.arange(first, last)
    weights = np.clip(np.minimum(indices + 0.5, high_edge) - np.maximum(indices - 0.5, low_edge), 0.0, 1.0)
    covered = weights > 0.0
    return indices[covered], weights[covered]


def _window_weights(line_length: int, centre: float, half_width: float) -> np.ndarray:
    """Give every pixel of a line its share inside a window.

    A pixel at index `i` spans `i - 0.5` to `i + 0.5`. The window spans
    `centre - half_width` to `centre + half_width`.

    Parameters
    ----------
    line_length : `int`
        The number of pixels in the line.
    centre : `float`
        The middle of the window, as a pixel index (may be fractional).
    half_width : `float`
        How far the window reaches each side of its middle, in pixels.

    Returns
    -------
    weights : `numpy.ndarray`
        The fraction of each pixel inside the window, 0 to 1.
    """
    indices = np.arange(line_length)
    low_edge = centre - half_width
    high_edge = centre + half_width
    return np.clip(np.minimum(indices + 0.5, high_edge) - np.maximum(indices - 0.5, low_edge), 0.0, 1.0)


class SpectrumExtractor:
    """Reads the brightness of a spectrum from an image.

    Each brightness reading is the light inside the reading box minus the
    night-sky glow measured beside it (the sky background subtraction
    stage described in the module docstring).

    Attributes
    ----------
    radius : `int`
        How wide of a box to draw around the spectrum (in pixels).
    subtract_sky_background : `bool`
        Whether each reading has the sky glow taken out of it.
    reject_narrow_contaminants : `bool`
        Whether narrow bright spikes in the reading box (other stars'
        trails) are replaced by the smooth level before adding up.
    last_diagnostics : `ExtractionDiagnostics`
        What the latest `extract_*` call did: the box half-width at each
        step and how the sky was found. Replaced at the start of every
        `extract_*` call.
    noise_model : `PixelNoiseModel` or `None`
        The camera noise used to give each reading a variance. `None` skips
        the variance, and `last_diagnostics.sample_variance` stays empty.
    neighbor_trails : `NeighborTrails` or `None`
        The bright neighbors kept out of the sky bands, or `None` for none.
    """

    def __init__(
        self,
        radius: int,
        subtract_sky_background: bool = True,
        reject_narrow_contaminants: bool = False,
        noise_model: PixelNoiseModel | None = None,
        neighbor_trails: NeighborTrails | None = None,
    ) -> None:
        """Set up the extractor.

        Parameters
        ----------
        radius : `int`
            How wide of a box to use, in pixels. The pipeline passes
            `SpectroscopyConfig.extraction_radius`, which is declared as
            `EXTRACTION_RADIUS_PX` and follows the trail width.
        subtract_sky_background : `bool`, optional
            Take the night-sky glow out of every reading (default is
            `True`). Turn this off only to compare against the raw,
            un-subtracted spectrum.
        reject_narrow_contaminants : `bool`, optional
            Replace narrow bright spikes in the box by the smooth level
            (see `replace_narrow_spikes`), default `False`. Meant for a
            nebula's wide box; a star's own narrow box loses its own real
            trace to this instead (see `replace_narrow_spikes` for the
            2026-09-27 regression that confirmed it).
        noise_model : `PixelNoiseModel`, optional
            The camera noise. When given, every reading also gets a
            variance (see `intensity_variance`), kept in
            `last_diagnostics.sample_variance`. The default `None` computes
            no variance.
        neighbor_trails : `NeighborTrails`, optional
            Bright neighbors whose light is left out of the sky bands (see
            `sky_neighbor_mask`). The default `None` leaves nothing out.
        """
        self.radius = radius
        self.subtract_sky_background = subtract_sky_background
        self.reject_narrow_contaminants = reject_narrow_contaminants
        self.noise_model = noise_model
        self.neighbor_trails = neighbor_trails
        # The neighbors that can lie inside this star's own box (see
        # `NeighborTrails.own_candidates`). `None` checks every neighbor.
        self.neighbor_own_candidates: np.ndarray | None = None
        self.last_diagnostics = ExtractionDiagnostics()
        # The sky levels measured during the extraction in progress, so a
        # line read again with the same bands is not measured again (see
        # `_sky_beside_box`). Tied to the image, the noise model and the
        # extraction it was made for.
        self._sky_memo: dict[
            tuple[bool, int, int, int], tuple[SkyMeasurement, tuple[float, float, float, float]]
        ] = {}
        # The two bands' own levels and variances of the latest sky reading,
        # for `_measure_aperture` to record (see
        # `ExtractionDiagnostics._sky_band_readings`).
        self._latest_band_reading: tuple[float, float, float, float] = _EMPTY_BAND_READING
        self._sky_memo_owner: tuple[Any, Any, Any, Any] | None = None

    def _sky_beside_box(
        self,
        data: np.ndarray,
        line_index: int,
        cross_section: np.ndarray,
        aperture_center: float,
        aperture_half_width: float,
        is_horizontal: bool,
    ) -> SkyMeasurement:
        """Measure the sky beside a reading box, once for each set of bands.

        `measure_sky` cuts its bands from the line with `sky_bands`, which
        uses only the rounded box center and the box half-width rounded up.
        Two readings of the same line with the same two numbers use the same
        pixels and so have the same sky. A traced extraction reads each line
        twice (once for the sample before it and once for the sample after
        it), and the box center moves by a fraction of a pixel from step to
        step, so most lines are asked for the same sky again. The first
        answer is kept for the rest of the extraction.

        Parameters
        ----------
        data : `numpy.ndarray`
            The 2-D image.
        line_index : `int`
            Which line of `data` `cross_section` is.
        cross_section : `numpy.ndarray`
            The line of pixels across the spectrum.
        aperture_center : `float`
            Where the middle of the reading box is, across the spectrum.
        aperture_half_width : `float`
            How many pixels the box reaches on each side of its middle.
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.

        Returns
        -------
        sky : `SkyMeasurement`
            What `measure_sky` gives for this line and box.
        """
        owner = (data, self.noise_model, self.last_diagnostics, self.neighbor_trails)
        if self._sky_memo_owner is None or any(
            kept is not current for kept, current in zip(self._sky_memo_owner, owner, strict=True)
        ):
            self._sky_memo = {}
            self._sky_memo_owner = owner
        key = (is_horizontal, line_index, round(aperture_center), math.ceil(aperture_half_width))
        kept = self._sky_memo.get(key)
        if kept is None:
            band_statistics: list[tuple[float, float, int] | None] = []
            sky = self._measure_sky_with_mask(
                cross_section,
                data.shape,
                line_index,
                aperture_center,
                aperture_half_width,
                is_horizontal,
                band_statistics,
            )
            kept = (sky, self._band_reading(band_statistics[0], band_statistics[1]))
            self._sky_memo[key] = kept
        self._latest_band_reading = kept[1]
        return kept[0]

    def _measure_sky_with_mask(
        self,
        cross_section: np.ndarray,
        image_shape: tuple[int, int],
        line_index: int,
        aperture_center: float,
        aperture_half_width: float,
        is_horizontal: bool,
        band_statistics: list[tuple[float, float, int] | None],
    ) -> SkyMeasurement:
        """Measure the sky of one line, leaving out the neighbors' pixels.

        Most lines have no neighbor inside the box, and their covered pixels
        are read from the raster of the frame (`NeighborTrails.band_flags`).
        A line where a neighbor is inside the box is worked out the plain way
        (`NeighborTrails.blocked_intervals`), which skips that neighbor.

        Parameters
        ----------
        cross_section : `numpy.ndarray`
            The line of pixels across the spectrum.
        image_shape : `tuple` [`int`, `int`]
            The image's ``(rows, columns)``.
        line_index : `int`
            Which line of the image `cross_section` is.
        aperture_center : `float`
            Where the middle of the reading box is, across the spectrum.
        aperture_half_width : `float`
            How many pixels the box reaches on each side of its middle.
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.
        band_statistics : `list`
            Filled with the two bands' statistics (see `measure_sky`).

        Returns
        -------
        sky : `SkyMeasurement`
            What `measure_sky` gives for this line and box.
        """
        trails = self.neighbor_trails
        if trails is None:
            return measure_sky(
                cross_section, aperture_center, aperture_half_width, self.noise_model, band_statistics
            )
        center = round(aperture_center)
        half_width = math.ceil(aperture_half_width)
        if trails.has_own_trail_on_line(
            is_horizontal, line_index, center, half_width, self.neighbor_own_candidates
        ):
            intervals = trails.blocked_intervals(is_horizontal, line_index, center, half_width)
            return measure_sky(
                cross_section,
                aperture_center,
                aperture_half_width,
                self.noise_model,
                band_statistics,
                blocked_intervals=intervals,
            )
        flags = trails.band_flags(
            is_horizontal,
            image_shape,
            line_index,
            half_width,
            sky_band_ranges(cross_section.size, aperture_center, aperture_half_width),
        )
        return measure_sky(
            cross_section,
            aperture_center,
            aperture_half_width,
            self.noise_model,
            band_statistics,
            blocked_flags=flags,
        )

    def _count_sky_mask(self, sky: SkyMeasurement) -> None:
        """Add one sky reading to the neighbor mask counts of the extraction.

        Parameters
        ----------
        sky : `SkyMeasurement`
            The sky reading just used.
        """
        counts = self.last_diagnostics.sky_mask_counts
        for name, amount in (
            ("masked_reads", int(sky.masked_pixel_count > 0)),
            ("masked_pixels", sky.masked_pixel_count),
            ("band_pixels", sky.band_pixel_count),
            ("dropped_band_reads", int(sky.dropped_band_count > 0)),
            ("fallback_reads", int(sky.used_unmasked_fallback)),
        ):
            counts[name] = counts.get(name, 0) + amount

    def _band_reading(
        self,
        lower: tuple[float, float, int] | None,
        upper: tuple[float, float, int] | None,
    ) -> tuple[float, float, float, float]:
        """Give each sky band's own level and variance.

        Parameters
        ----------
        lower, upper : `tuple` [`float`, `float`, `int`] or `None`
            The statistics of the band before and of the band after the
            reading box, as `_clipped_band_statistics` gives them.

        Returns
        -------
        reading : `tuple` [`float`, `float`, `float`, `float`]
            The lower band's level and variance, then the upper band's. A
            band with too few pixels gives NaN for both its numbers.
        """
        numbers: list[float] = []
        for band in (lower, upper):
            if band is None:
                numbers.extend((np.nan, np.nan))
            else:
                numbers.extend((band[0], _sky_level_variance([band], self.noise_model)))
        return (numbers[0], numbers[1], numbers[2], numbers[3])

    def _measure_aperture(
        self,
        data: np.ndarray,
        line_index: int,
        aperture_center: float,
        aperture_half_width: float,
        is_horizontal: bool,
    ) -> tuple[float, float]:
        """Add up the star's light in one reading box, without the sky.

        Every extraction method in this class reads its brightness through
        this one method (directly or through `_sum_aperture_minus_sky`), so
        the sky background subtraction stage cannot be skipped by accident
        in one of them.

        The box can start and end part-way through a pixel. Each pixel at
        the edge counts for the fraction of it inside the box (see
        `box_pixel_weights`), and the sky is subtracted for the same
        number of pixel-areas. A box that changes size in whole pixels
        would add a step to the spectrum each time; weighting the edge
        pixels makes the reading change smoothly with the box size.

        Parameters
        ----------
        data : `numpy.ndarray`
            The 2-D image.
        line_index : `int`
            Which position along the spectrum to read: the column when the
            spectrum runs left to right, or the row when it runs top to
            bottom.
        aperture_center : `float`
            Where the middle of the reading box is, across the spectrum, as
            a pixel index. A fraction places the box between pixels.
        aperture_half_width : `float`
            How many pixels the box reaches on each side of its middle. A
            fraction makes the edge pixels count in part.
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.

        Returns
        -------
        flux : `float`
            The total light in the box minus the sky glow, in ADU, or `NaN`
            when the box is not on the image.
        variance : `float`
            The variance of `flux`, in the image's units squared: the box's
            Poisson and read variance (`PixelNoiseModel.box_variance`) plus
            the sky level's variance times the squared total pixel weight.
            `NaN` when the box is not on the image or the extractor has no
            noise model.
        """
        # One band reading is recorded for every call, empty unless the sky
        # is measured below.
        band_readings = self.last_diagnostics._sky_band_readings
        band_readings.append(_EMPTY_BAND_READING)
        height, width = data.shape
        if is_horizontal:
            if not 0 <= line_index < width:
                return np.nan, np.nan
            cross_section = data[:, line_index]
        else:
            if not 0 <= line_index < height:
                return np.nan, np.nan
            cross_section = data[line_index, :]

        box_indices, box_weights = box_pixel_weights(cross_section.size, aperture_center, aperture_half_width)
        if box_indices.size == 0:
            return np.nan, np.nan

        box_pixels = cross_section[box_indices]
        if self.reject_narrow_contaminants:
            # Clean with a margin of real pixels beyond each box edge, so a
            # trail at the edge still has neighbours to be compared with.
            margin_start = max(0, int(box_indices[0]) - held_value(CONTAMINANT_BASELINE_WIDTH_PX))
            margin_end = min(
                cross_section.size, int(box_indices[-1]) + 1 + held_value(CONTAMINANT_BASELINE_WIDTH_PX)
            )
            cleaned_with_margin = replace_narrow_spikes(cross_section[margin_start:margin_end])
            box_pixels = cleaned_with_margin[box_indices - margin_start]
        box_total = float(np.sum(box_weights * box_pixels))
        # The box's own variance does not depend on the sky estimate: the raw
        # pixels already hold source and sky together. Pixels where the
        # stacker rejected frames are noisier, and the model's rejection map
        # (when it has one) says by how much.
        variance = np.nan
        if self.noise_model is not None:
            pixel_scale = None
            scale_image = self.noise_model.variance_scale
            if scale_image is not None and scale_image.shape == data.shape:
                scale_line = scale_image[:, line_index] if is_horizontal else scale_image[line_index, :]
                pixel_scale = scale_line[box_indices]
            variance = self.noise_model.box_variance(box_pixels, box_weights, pixel_scale)
        if not self.subtract_sky_background:
            return box_total, variance

        sky = self._sky_beside_box(
            data, line_index, cross_section, aperture_center, aperture_half_width, is_horizontal
        )
        band_readings[-1] = self._latest_band_reading
        counts = self.last_diagnostics.sky_mode_counts
        counts[sky.mode] = counts.get(sky.mode, 0) + 1
        if self.neighbor_trails is not None:
            self._count_sky_mask(sky)
        total_weight = float(np.sum(box_weights))
        # The sky level is subtracted once for each pixel-area of the box, so
        # its error is multiplied by the total weight, and its variance by the
        # square of it. The band pixels are not in the box, so this term is
        # independent of the box's own.
        variance += total_weight**2 * sky.level_variance
        return box_total - sky.level_per_pixel * total_weight, variance

    def _sum_aperture_minus_sky(
        self,
        data: np.ndarray,
        line_index: int,
        aperture_center: float,
        aperture_half_width: float,
        is_horizontal: bool,
    ) -> float:
        """Add up the star's light in one reading box, without the sky.

        This gives only the flux from `_measure_aperture`; read that method
        for how the box, the edge pixels and the sky are handled.

        Parameters
        ----------
        data : `numpy.ndarray`
            The 2-D image.
        line_index : `int`
            Which position along the spectrum to read: the column when the
            spectrum runs left to right, or the row when it runs top to
            bottom.
        aperture_center : `float`
            Where the middle of the reading box is, across the spectrum.
        aperture_half_width : `float`
            How many pixels the box reaches on each side of its middle.
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.

        Returns
        -------
        flux : `float`
            The total light in the box minus the sky glow, in ADU, or `NaN`
            when the box is not on the image.
        """
        return self._measure_aperture(data, line_index, aperture_center, aperture_half_width, is_horizontal)[
            0
        ]

    def _measure_aperture_at_position(
        self,
        data: np.ndarray,
        along_position: float,
        aperture_center: float,
        aperture_half_width: float,
        is_horizontal: bool,
    ) -> tuple[float, float]:
        """Read the box at a position along the spectrum, whole pixel or not.

        A sample is meant to sit at one exact distance from the zero-order
        star, because the wavelength given to it comes from that distance.
        Reading the whole pixel that contains the position (`int()` rounds
        down) puts the light up to a pixel too close to the star: about
        half a pixel on average, so every wavelength came out about 5 A too
        long, by an amount that changed with where the star's centre fell
        within its pixel (0 to 11 A for a star measured to a fraction of a
        pixel). The reading here is the reading of the two whole pixels on
        either side of the position, weighted by how near each is, so it is
        the reading at the position itself.

        The blend has the variance of `combine_neighbour_variances` for an
        upper weight `u`. The two readings use different pixels (their sky
        bands too), but in a stack neighboring lines share noise, which
        `PixelNoiseModel.row_correlation` gives. The next position along the
        spectrum shares one of the two readings, so neighbouring samples
        have correlated errors. The variance returned here is the sample's
        own and does not hold that covariance.

        Parameters
        ----------
        data : `numpy.ndarray`
            The 2-D image.
        along_position : `float`
            The position along the spectrum, in pixels: the column when the
            spectrum runs left to right, or the row when it runs top to
            bottom. A whole number is the middle of that pixel.
        aperture_center : `float`
            Where the middle of the reading box is, across the spectrum.
        aperture_half_width : `float`
            How many pixels the box reaches on each side of its middle.
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.

        Returns
        -------
        flux : `float`
            The light in the box minus the sky glow, in ADU, or `NaN` when
            the position is not on the image.
        variance : `float`
            The variance of `flux` (see `_measure_aperture`), `NaN` when the
            position is off the image or the extractor has no noise model.
        """
        lower_index = math.floor(along_position)
        upper_weight = along_position - lower_index
        band_readings = self.last_diagnostics._sky_band_readings
        first_reading = len(band_readings)
        lower, lower_variance = self._measure_aperture(
            data, lower_index, aperture_center, aperture_half_width, is_horizontal
        )
        if upper_weight <= 0.0:
            return lower, lower_variance
        upper, upper_variance = self._measure_aperture(
            data, lower_index + 1, aperture_center, aperture_half_width, is_horizontal
        )
        # The two columns' band readings become the one reading of this step.
        lower_reading, upper_reading = band_readings[first_reading:]
        del band_readings[first_reading:]
        band_readings.append(_blend_band_readings(lower_reading, upper_reading, upper_weight))
        if np.isnan(upper):
            return lower, lower_variance
        if np.isnan(lower):
            return upper, upper_variance
        return (
            (1.0 - upper_weight) * lower + upper_weight * upper,
            combine_neighbour_variances(
                lower_variance,
                upper_variance,
                upper_weight,
                self.noise_model.row_correlation[0]
                if self.noise_model is not None and self.noise_model.row_correlation
                else 0.0,
            ),
        )

    def _sum_aperture_at_position(
        self,
        data: np.ndarray,
        along_position: float,
        aperture_center: float,
        aperture_half_width: float,
        is_horizontal: bool,
    ) -> float:
        """Read the box at a position along the spectrum, flux only.

        Parameters
        ----------
        data : `numpy.ndarray`
            The 2-D image.
        along_position : `float`
            The position along the spectrum, in pixels.
        aperture_center : `float`
            Where the middle of the reading box is, across the spectrum.
        aperture_half_width : `float`
            How many pixels the box reaches on each side of its middle.
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.

        Returns
        -------
        flux : `float`
            The light in the box minus the sky glow, in ADU, or `NaN` when
            the position is not on the image.
        """
        return self._measure_aperture_at_position(
            data, along_position, aperture_center, aperture_half_width, is_horizontal
        )[0]

    def _store_sample_variance(self, variances: list[float]) -> None:
        """Keep the per-step variances of the latest extraction.

        Parameters
        ----------
        variances : `list` [`float`]
            The variance of each step, in order. Dropped (the stored list
            stays empty) when the extractor has no noise model.
        """
        if self.noise_model is not None:
            self.last_diagnostics.sample_variance = [float(value) for value in variances]

    def extract_line(
        self, image: AstrometricsImage, start_pos: tuple[float, float], vector: np.ndarray, length: float
    ) -> np.ndarray:
        """Read a straight line across the image.

        This draws a straight box and adds up all the light inside it.
        It assumes the spectrum is perfectly straight.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture to read from.
        start_pos : `Tuple[float, float]`
            Where the line starts `(x, y)`.
        vector : `np.ndarray`
            Which direction the line goes.
        length : `float`
            How long the line is (in pixels).

        Returns
        -------
        profile : `np.ndarray`
            The total brightness at each step along the line.
        """
        self.last_diagnostics = ExtractionDiagnostics()
        data = image.data
        h, w = data.shape
        x0, y0 = start_pos
        vx, vy = vector

        # Simple extraction for now:
        # If horizontal/vertical, use slice. If diagonal, use profiling
        # (future). Assuming horizontal/vertical for now as per config.

        pixels = []
        variances = []
        for i in range(int(length)):
            exact_x = x0 + i * vx
            exact_y = y0 + i * vy
            curr_x = int(exact_x)
            curr_y = int(exact_y)

            if 0 <= curr_x < w and 0 <= curr_y < h:
                # Sum over radius, minus the sky glow measured beside it, at
                # the exact position along the spectrum (see
                # `_measure_aperture_at_position`).
                if abs(vx) > abs(vy):  # Horizontal-ish
                    val, variance = self._measure_aperture_at_position(
                        data, exact_x, curr_y, self.radius, True
                    )
                else:  # Vertical-ish
                    val, variance = self._measure_aperture_at_position(
                        data, exact_y, curr_x, self.radius, False
                    )
                pixels.append(val)
                variances.append(variance)
            else:
                pixels.append(np.nan)
                variances.append(np.nan)
                self.last_diagnostics._sky_band_readings.append(_EMPTY_BAND_READING)

        self._store_sample_variance(variances)
        return np.array(pixels)

    def extract_line_traced(
        self,
        image: AstrometricsImage,
        start_pos: tuple[float, float],
        vector: np.ndarray,
        length: float,
        centerline_polynomial_degree: int,
    ) -> tuple[np.ndarray, list[float], list[float]]:
        """Advanced version of extract_line that follows curves.

        Instead of assuming the spectrum is perfectly straight, this checks the
        true center at every step along the line. It draws a smooth curve
        through
        those centers, and widens or narrows its reading box with the
        spectrum's width, smoothed over many steps (see
        `traced_aperture_half_widths_px`). If it loses the trail for a
        moment, it reads a fixed-size box there until it finds it again.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture to read from.
        start_pos : `Tuple[float, float]`
            Where to start looking.
        vector : `np.ndarray`
            Which direction to go.
        length : `float`
            How long the spectrum is.
        centerline_polynomial_degree : `int`
            How flexible the curve should be (2 means a simple curve). The
            pipeline passes `SpectroscopyConfig.centerline_polynomial_degree`.

        Returns
        -------
        profile : `np.ndarray`
            The brightness at each step.
        trail_centerline_px : `List[float]`
            How far the actual center was from the straight line we guessed.
        trail_width_px : `List[float]`
            How wide the spectrum was at each step.
        """
        self.last_diagnostics = ExtractionDiagnostics()
        data = image.data
        height, width = data.shape
        x0, y0 = start_pos
        vx, vy = vector
        perpendicular_vector = (-vy, vx)

        raw_centers: list[float | None] = []
        raw_sigmas: list[float | None] = []
        for i in range(int(length)):
            curr_x = x0 + i * vx
            curr_y = y0 + i * vy
            fit_result = fit_cross_section_gaussian(data, (curr_x, curr_y), perpendicular_vector, self.radius)
            if fit_result is None:
                raw_centers.append(None)
                raw_sigmas.append(None)
            else:
                center_offset, sigma = fit_result
                raw_centers.append(center_offset)
                raw_sigmas.append(sigma)

        smoothed_centerline = fit_trail_centerline_polynomial(raw_centers, centerline_polynomial_degree)
        fitted_sigmas = [sigma for sigma in raw_sigmas if sigma is not None]

        aperture_half_widths = traced_aperture_half_widths_px(raw_sigmas, float(self.radius))
        pixels = []
        variances = []
        trail_width_px: list[float] = []
        for i in range(int(length)):
            curr_x = x0 + i * vx
            curr_y = y0 + i * vy
            int_x, int_y = int(curr_x), int(curr_y)

            if raw_centers[i] is None and not fitted_sigmas:
                # No column of this trail fit, so there is no centerline or
                # width to follow: draw a standard fixed-size box exactly
                # where we expected the line to be.
                if 0 <= int_x < width and 0 <= int_y < height:
                    if abs(vx) > abs(vy):
                        val, variance = self._measure_aperture_at_position(
                            data, curr_x, int_y, self.radius, True
                        )
                    else:
                        val, variance = self._measure_aperture_at_position(
                            data, curr_y, int_x, self.radius, False
                        )
                    pixels.append(val)
                    variances.append(variance)
                else:
                    pixels.append(np.nan)
                    variances.append(np.nan)
                    self.last_diagnostics._sky_band_readings.append(_EMPTY_BAND_READING)
                trail_width_px.append(0.0)
                self.last_diagnostics.aperture_half_width_px.append(float(self.radius))
                continue

            # A column whose own fit was rejected is read at the smoothed
            # centerline with the median-width box (see
            # `traced_aperture_half_widths_px`), and its width is recorded as
            # 0.0 so that it still counts as not fitted.
            sigma = raw_sigmas[i] if raw_sigmas[i] is not None else 0.0
            aperture_radius = float(aperture_half_widths[i])
            true_center_x = curr_x + perpendicular_vector[0] * smoothed_centerline[i]
            true_center_y = curr_y + perpendicular_vector[1] * smoothed_centerline[i]

            if abs(vx) > abs(vy):
                val, variance = self._measure_aperture_at_position(
                    data, curr_x, true_center_y, aperture_radius, True
                )
            else:
                val, variance = self._measure_aperture_at_position(
                    data, curr_y, true_center_x, aperture_radius, False
                )
            pixels.append(val)
            variances.append(variance)
            trail_width_px.append(sigma)
            self.last_diagnostics.aperture_half_width_px.append(aperture_radius)

        self._store_sample_variance(variances)
        return np.array(pixels), smoothed_centerline, trail_width_px

    def extract_with_flare_mask(
        self,
        image: AstrometricsImage,
        start_pos: tuple[float, float],
        flare_offset_pixels: float,
        max_offset_pixels: float,
        radius: int,
        orientation: str = "vertical",
        angle_deg: float = 0.0,
    ) -> tuple[np.ndarray, float, float]:
        """Measure a spectrum while ignoring the bright star flare.

        First, this finds the exact center of the star using a 21x21 pixel box.
        Then, it starts measuring the spectrum a few pixels away to avoid the
        bright flare from the star itself. It tracks any tilt in the image and
        adds up the light inside a tight box.

        Parameters
        ----------
        image : `AstrometricsImage`
            The 2D image data.
        start_pos : `Tuple[float, float]`
            Rough coordinates of the zero-order star (x, y).
        flare_offset_pixels : `float`
            Starting pixel offset relative to the anchor to avoid the
            astigmatism flare.
        max_offset_pixels : `float`
            Ending pixel offset relative to the anchor to define the
            bounding box.
        radius : `int`
            Half-width of the extraction window.
        orientation : `str`, optional
            Orientation of the dispersion, "horizontal" or "vertical"
            (default "vertical").
        angle_deg : `float`, optional
            Rotation/tilt angle of the dispersion streak in degrees
            (default 0.0).

        Returns
        -------
        profile : `np.ndarray`
            1D array of summed intensities.
        anchor_x : `float`
            Sub-pixel zero-order anchor X coordinate.
        anchor_y : `float`
            Sub-pixel zero-order anchor Y coordinate.

        """
        self.last_diagnostics = ExtractionDiagnostics()
        data = image.data

        # 1. Centroid Anchor (21x21 subgrid around rough start position)
        trail_side = 1 if flare_offset_pixels + max_offset_pixels >= 0 else -1
        anchor_x, anchor_y = self._compute_centroid_reference_point(
            data, start_pos, orientation, angle_deg, trail_side
        )

        # 2. Bounding Box & Profile Extraction with Dynamic Tilt Tracking
        profile = []
        variances = []
        slope = -np.tan(np.radians(angle_deg))

        if orientation == "horizontal":
            start_x = round(anchor_x + flare_offset_pixels)
            end_x = round(anchor_x + max_offset_pixels)

            for x in range(start_x, end_x):
                # Calculate dynamically tilted y center
                y_center = anchor_y + slope * (x - anchor_x)
                iy_center = round(y_center)
                value, variance = self._measure_aperture(data, x, iy_center, radius, True)
                profile.append(value)
                variances.append(variance)
        else:  # vertical
            # Vertical dispersion: from anchor_y + flare_offset_pixels to
            # anchor_y + max_offset_pixels
            start_y = round(anchor_y + flare_offset_pixels)
            end_y = round(anchor_y + max_offset_pixels)

            for y in range(start_y, end_y):
                # Calculate dynamically tilted x center
                x_center = anchor_x + slope * (y - anchor_y)
                ix_center = round(x_center)
                # Sum rows horizontally in the bounding box centered
                # around the tilted x center
                value, variance = self._measure_aperture(data, y, ix_center, radius, False)
                profile.append(value)
                variances.append(variance)

        self._store_sample_variance(variances)
        return np.array(profile), anchor_x, anchor_y

    def _compute_centroid_reference_point(
        self,
        data: np.ndarray,
        start_pos: tuple[float, float],
        orientation: str | None = None,
        angle_deg: float = 0.0,
        trail_side: int = 1,
    ) -> tuple[float, float]:
        """Find the sub-pixel centroid of a star in a 21x21 pixel box.

        The centroid is the brightness-weighted average position. The
        spectrum trail that leaves the star puts light on one side of it,
        and that light drags a plain centroid toward the trail: about 0.06
        pixel for a trail of 3000 ADU per column beside a 2 million ADU
        star. When the caller gives the dispersion orientation, this method
        removes the trail first (see `_subtract_trail_from_box`).

        Parameters
        ----------
        data : `numpy.ndarray`
            The 2-D image.
        start_pos : `tuple` [`float`, `float`]
            Rough star position `(x, y)`.
        orientation : `str`, optional
            `"horizontal"` or `"vertical"`, the direction the trail runs.
            `None` skips the trail removal and gives the plain centroid.
        angle_deg : `float`, optional
            The tilt of the trail, in the same convention as
            `extract_with_flare_mask` (the trail centre moves by
            `-tan(angle)` across for each step along).
        trail_side : `int`, optional
            `1` when the trail leaves toward larger pixel indices along the
            dispersion axis, `-1` when it leaves toward smaller ones.

        Returns
        -------
        anchor_x, anchor_y : `float`
            The sub-pixel zero-order anchor coordinates.
        """
        h, w = data.shape
        x0, y0 = start_pos
        ix0, iy0 = round(x0), round(y0)
        box_half_width = round(held_value(CENTROID_BOX_HALF_WIDTH_PX))
        y_start = max(0, iy0 - box_half_width)
        y_end = min(h, iy0 + box_half_width + 1)
        x_start = max(0, ix0 - box_half_width)
        x_end = min(w, ix0 + box_half_width + 1)

        subgrid = data[y_start:y_end, x_start:x_end]
        total_mass = np.sum(subgrid)
        if total_mass <= 0:
            return x0, y0

        y_indices, x_indices = np.indices(subgrid.shape)
        anchor_x = np.sum(subgrid * x_indices) / total_mass
        anchor_y = np.sum(subgrid * y_indices) / total_mass

        if orientation is not None:
            # Clean the box around the latest centre, then measure again.
            # The cleaning needs the centre and the centre needs the
            # cleaning, so a few rounds settle both.
            is_vertical = orientation == "vertical"
            slope = -np.tan(np.radians(angle_deg))
            for _ in range(4):
                if is_vertical:
                    cleaned = self._subtract_trail_from_box(subgrid.T, slope, trail_side, anchor_y).T
                else:
                    cleaned = self._subtract_trail_from_box(subgrid, slope, trail_side, anchor_x)
                if np.sum(cleaned) <= 0:
                    break
                anchor_x, anchor_y = self._recentre_centroid_window(cleaned, anchor_x, anchor_y)
        return x_start + anchor_x, y_start + anchor_y

    @staticmethod
    def _recentre_centroid_window(
        box: np.ndarray,
        centre_x: float,
        centre_y: float,
        half_width: float | None = None,
        iterations: int = 100,
    ) -> tuple[float, float]:
        """Refine a centroid with a window that stays centred on the star.

        The box around the star is centred on a whole pixel, so a star
        between pixels has more of one side of its faint wings inside the
        box than the other. That pulls the centroid by up to 0.03 pixel.
        This method averages inside a smaller window instead, and moves the
        window to the latest centroid each time. A pixel at the window edge
        counts for the fraction of it inside the window (see
        `box_pixel_weights`).

        Parameters
        ----------
        box : `numpy.ndarray`
            The pixels around the star, with the trail and background
            already removed.
        centre_x, centre_y : `float`
            The first centroid, in the box's own pixel indices.
        half_width : `float`, optional
            How far the window reaches each side of its middle, in pixels.
            It must be smaller than half the box, so the window stays
            inside the box. The default `None` takes the value of
            `CENTROID_WINDOW_HALF_WIDTH_PX`.
        iterations : `int`, optional
            The most times to recentre the window. The loop stops early
            once the centre moves by less than 0.0001 pixel. Each step
            closes only a small part of the gap, so it needs many steps.

        Returns
        -------
        centre_x, centre_y : `float`
            The refined centroid, in the box's own pixel indices.
        """
        if half_width is None:
            half_width = float(held_value(CENTROID_WINDOW_HALF_WIDTH_PX))
        n_rows, n_cols = box.shape
        for _ in range(iterations):
            weights_x = _window_weights(n_cols, centre_x, half_width)
            weights_y = _window_weights(n_rows, centre_y, half_width)
            weighted = box * np.outer(weights_y, weights_x)
            mass = np.sum(weighted)
            if mass <= 0:
                break
            new_x = float(np.sum(weighted.sum(axis=0) * np.arange(n_cols)) / mass)
            new_y = float(np.sum(weighted.sum(axis=1) * np.arange(n_rows)) / mass)
            moved = max(abs(new_x - centre_x), abs(new_y - centre_y))
            centre_x, centre_y = new_x, new_y
            if moved < 1e-4:
                break
        return centre_x, centre_y

    @staticmethod
    def _subtract_trail_from_box(box: np.ndarray, slope: float, trail_side: int, centre: float) -> np.ndarray:
        """Remove the trail and the background from a box around a star.

        The method reads two cross-sections (one value per row, from the
        average of three nearby lines) at equal distances either side of the
        star's centre, near the box edge. The one away from the trail shows
        the sky and a faint wing of the star. The one on the trail side
        shows those two plus the trail. Equal distances from the centre
        give the star's wing the same size at both, so their difference is
        the trail's cross-section alone.

        Every line loses the away-side cross-section, which is the same
        background for each line. That leaves the star balanced around its
        centre. Every line on the trail side of the centre also loses the
        trail's cross-section, slid along the tilted trail to that line. The
        centroid then has no pull toward the trail.

        Parameters
        ----------
        box : `numpy.ndarray`
            The pixels around the star, with the dispersion axis along the
            columns.
        slope : `float`
            How many rows the trail centre moves for each column along.
        trail_side : `int`
            `1` when the trail leaves toward larger column numbers, `-1`
            when toward smaller ones.
        centre : `float`
            The star's centre along the dispersion axis, in the box's own
            column numbers.

        Returns
        -------
        cleaned : `numpy.ndarray`
            The box with the trail and background subtracted.
        """
        n_rows, n_cols = box.shape
        if n_cols < 8:
            return box
        rows = np.arange(n_rows, dtype=float)
        distances = (8.0, 8.5, 9.0)
        reference = float(np.clip(centre + trail_side * 8.5, 0.0, n_cols - 1.0))

        def read_line(position: float) -> np.ndarray:
            """Read one cross-section at a fractional column position.

            Parameters
            ----------
            position : `float`
                The column position, clamped to the box.

            Returns
            -------
            section : `numpy.ndarray`
                The interpolated value of each row.
            """
            left = min(int(np.floor(position)), n_cols - 2)
            share = position - left
            return (1.0 - share) * box[:, left] + share * box[:, left + 1]

        trail_section = np.zeros(n_rows)
        background = np.zeros(n_rows)
        for distance in distances:
            trail_position = float(np.clip(centre + trail_side * distance, 0.0, n_cols - 1.0))
            background_position = float(np.clip(centre - trail_side * distance, 0.0, n_cols - 1.0))
            # Slide the trail's line onto the reference column along the trail.
            trail_section += np.interp(
                rows + slope * (trail_position - reference),
                rows,
                read_line(trail_position),
                left=0.0,
                right=0.0,
            )
            background += read_line(background_position)
        background /= len(distances)
        trail_section = trail_section / len(distances) - background

        cleaned = box.astype(float) - background[:, np.newaxis]
        for column in np.arange(n_cols)[(np.arange(n_cols) - centre) * trail_side > 0]:
            cleaned[:, column] -= np.interp(
                rows - slope * (column - reference), rows, trail_section, left=0.0, right=0.0
            )
        return cleaned

    def extract_with_flare_mask_traced(
        self,
        image: AstrometricsImage,
        start_pos: tuple[float, float],
        flare_offset_pixels: float,
        max_offset_pixels: float,
        radius: int,
        orientation: str = "vertical",
        angle_deg: float = 0.0,
        *,
        centerline_polynomial_degree: int,
    ) -> tuple[np.ndarray, float, float, list[float], list[float]]:
        """Smart version of extract_with_flare_mask that follows curves.

        Like extract_with_flare_mask, this avoids the bright star flare.
        Like extract_line_traced, it also tracks the exact center of the
        spectrum as it bends and changes width.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture to read from.
        start_pos : `Tuple[float, float]`
            Where we think the star is `(x, y)`.
        flare_offset_pixels : `float`
            How far away to start reading, so we don't blind ourselves.
        max_offset_pixels : `float`
            Where to stop reading.
        radius : `int`
            How wide to look for the center.
        orientation : `str`, optional
            "horizontal" or "vertical".
        angle_deg : `float`, optional
            Any overall tilt to the picture.
        centerline_polynomial_degree : `int`
            How flexible the curve tracking should be. Keyword only; the
            pipeline passes `SpectroscopyConfig.centerline_polynomial_degree`.

        Returns
        -------
        profile : `np.ndarray`
            The brightness at each step.
        anchor_x : `float`
            The exact `x` center of the star.
        anchor_y : `float`
            The exact `y` center of the star.
        trail_centerline_px : `List[float]`
            How far the spectrum drifted from straight.
        trail_width_px : `List[float]`
            How fat the spectrum was at each step.
        """
        self.last_diagnostics = ExtractionDiagnostics()
        data = image.data
        trail_side = 1 if flare_offset_pixels + max_offset_pixels >= 0 else -1
        anchor_x, anchor_y = self._compute_centroid_reference_point(
            data, start_pos, orientation, angle_deg, trail_side
        )

        steps, nominal_centers, perpendicular_vector = self._nominal_trace_centers(
            anchor_x, anchor_y, flare_offset_pixels, max_offset_pixels, orientation, angle_deg
        )

        raw_centers, raw_sigmas, smoothed_centerline = self._fit_trace_centerline(
            data, nominal_centers, perpendicular_vector, radius, centerline_polynomial_degree
        )

        profile, trail_width_px = self._build_traced_flare_profile(
            data,
            steps,
            nominal_centers,
            perpendicular_vector,
            raw_centers,
            raw_sigmas,
            smoothed_centerline,
            orientation,
            radius,
        )

        return profile, anchor_x, anchor_y, smoothed_centerline, trail_width_px

    def _nominal_trace_centers(
        self,
        anchor_x: float,
        anchor_y: float,
        flare_offset_pixels: float,
        max_offset_pixels: float,
        orientation: str,
        angle_deg: float,
    ) -> tuple[list[int], list[tuple[float, float]], tuple[float, float]]:
        """Compute the straight-line trace steps and their nominal centers.

        Returns
        -------
        steps : `list` [`int`]
            The pixel coordinate along the dispersion axis for each
            step.
        nominal_centers : `list` [`tuple`]
            The `(x, y)` position the trace would be at, ignoring any
            curvature, at each step.
        perpendicular_vector : `tuple` [`float`, `float`]
            The unit vector pointing sideways across the dispersion axis.
        """
        slope = -np.tan(np.radians(angle_deg))
        is_horizontal = orientation == "horizontal"

        if is_horizontal:
            steps = list(range(round(anchor_x + flare_offset_pixels), round(anchor_x + max_offset_pixels)))
            perpendicular_vector = (0.0, 1.0)
        else:
            steps = list(range(round(anchor_y + flare_offset_pixels), round(anchor_y + max_offset_pixels)))
            perpendicular_vector = (1.0, 0.0)

        nominal_centers = []
        for step in steps:
            if is_horizontal:
                nominal_centers.append((float(step), anchor_y + slope * (step - anchor_x)))
            else:
                nominal_centers.append((anchor_x + slope * (step - anchor_y), float(step)))

        return steps, nominal_centers, perpendicular_vector

    def _fit_trace_centerline(
        self,
        data: np.ndarray,
        nominal_centers: list[tuple[float, float]],
        perpendicular_vector: tuple[float, float],
        radius: float,
        centerline_polynomial_degree: int,
    ) -> tuple[list[float | None], list[float | None], list[float]]:
        """Fit the true center and width at every nominal trace position.

        Returns
        -------
        raw_centers, raw_sigmas : `list` [`float` or `None`]
            The per-step fit results; `None` where the fit failed.
        smoothed_centerline : `list` [`float`]
            `raw_centers` with gaps filled by a polynomial fit.
        """
        raw_centers: list[float | None] = []
        raw_sigmas: list[float | None] = []
        for center in nominal_centers:
            fit_result = fit_cross_section_gaussian(data, center, perpendicular_vector, radius)
            if fit_result is None:
                raw_centers.append(None)
                raw_sigmas.append(None)
            else:
                center_offset, sigma = fit_result
                raw_centers.append(center_offset)
                raw_sigmas.append(sigma)

        smoothed_centerline = fit_trail_centerline_polynomial(raw_centers, centerline_polynomial_degree)

        return raw_centers, raw_sigmas, smoothed_centerline

    def _build_traced_flare_profile(
        self,
        data: np.ndarray,
        steps: list[int],
        nominal_centers: list[tuple[float, float]],
        perpendicular_vector: tuple[float, float],
        raw_centers: list[float | None],
        raw_sigmas: list[float | None],
        smoothed_centerline: list[float],
        orientation: str,
        radius: float,
    ) -> tuple[np.ndarray, list[float]]:
        """Sum intensities along a traced trail, widening the box by sigma.

        Returns
        -------
        profile : `numpy.ndarray`
            The summed intensity at each step.
        trail_width_px : `list` [`float`]
            The fitted trail sigma at each step, in pixels (0.0 where the
            fit failed). The box half-width is not this step's value; it
            comes from the widths smoothed over many steps (see
            `traced_aperture_half_widths_px`) and is recorded in
            `last_diagnostics`.
        """
        is_horizontal = orientation == "horizontal"

        aperture_half_widths = traced_aperture_half_widths_px(raw_sigmas, float(radius))
        profile = []
        variances = []
        trail_width_px: list[float] = []
        for index, step in enumerate(steps):
            nominal_x, nominal_y = nominal_centers[index]
            int_step_x, int_step_y = (step, round(nominal_y)) if is_horizontal else (round(nominal_x), step)

            if raw_centers[index] is None and not any(center is not None for center in raw_centers):
                # No column of this trail fit, so read a plain fixed-size
                # box where the line should be (still with the sky taken
                # out).
                if is_horizontal:
                    val, variance = self._measure_aperture(data, step, int_step_y, radius, True)
                else:
                    val, variance = self._measure_aperture(data, step, int_step_x, radius, False)
                profile.append(val)
                variances.append(variance)
                trail_width_px.append(0.0)
                self.last_diagnostics.aperture_half_width_px.append(float(radius))
                continue

            # A rejected column is read at the smoothed centerline with the
            # median-width box and recorded with width 0.0 (not fitted).
            sigma = raw_sigmas[index] if raw_sigmas[index] is not None else 0.0
            aperture_radius = float(aperture_half_widths[index])
            true_x = nominal_x + perpendicular_vector[0] * smoothed_centerline[index]
            true_y = nominal_y + perpendicular_vector[1] * smoothed_centerline[index]

            if is_horizontal:
                val, variance = self._measure_aperture(data, step, true_y, aperture_radius, True)
            else:
                val, variance = self._measure_aperture(data, step, true_x, aperture_radius, False)
            profile.append(val)
            variances.append(variance)
            trail_width_px.append(sigma)
            self.last_diagnostics.aperture_half_width_px.append(aperture_radius)

        self._store_sample_variance(variances)
        return np.array(profile), trail_width_px
