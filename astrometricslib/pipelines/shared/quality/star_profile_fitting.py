"""Finding the stars of a frame, and fitting the shape of one star.

Two jobs live here:

- `detect_stars_without_shape_cut` and `grid_candidates` find the stars of a
  frame and pick isolated, unsaturated ones spread over the field. The
  photometry pipeline and the choice of a star to blink use them.
- `explain_single_star_shape` fits one star with a Moffat profile (a bright
  core with slowly fading wings, closer to a real star than a Gaussian) and
  takes its elongation and direction from its second moments. The star profile
  a person opens by clicking a star uses it.

The star width and roundness of a whole frame or stack are not measured here:
they come from Siril (`star_shapes`).
"""

import logging
import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from astropy.stats import SigmaClip, sigma_clipped_stats
from photutils.background import Background2D, MedianBackground
from scipy import optimize

from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.camera_profile import CameraProfile
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.shared.neighbor_masking import nearest_neighbors
from astrometricslib.pipelines.shared.star_finding import find_sources_above_background
from astrometricslib.utilities.exceptions import DATA_ERRORS

logger = logging.getLogger(__name__)


# The number of grid cells over the field. One star is taken from each cell, so
# this is the largest sample (about 200 at most). 14 x 14 = 196
# cells give a star for each 0.5 percent of the frame area, which is
# enough to see a tilt or a coma pattern across the field and few enough that
# the fits finish in seconds.
MOFFAT_GRID_CELL_COUNT = TunedParameter(
    name="shared.moffat_grid_cell_count",
    default=196,
    unit="cells",
    description="Number of grid cells over the field, one star taken from each.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="AST-17",
)

# The most candidates tried in one cell before the cell is given up. The
# brightest star of a cell is tried first; when its fit is refused the next
# brightest is tried. Three keeps a cell with one odd star from being empty
# without letting a hopeless cell cost a dozen fits.
MOFFAT_CANDIDATES_PER_CELL = TunedParameter(
    name="shared.moffat_candidates_per_cell",
    default=3,
    unit="stars",
    description="Most candidate stars tried in one grid cell before the cell is given up.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="AST-17",
)

# Half the side, in pixels, of the box a star is fitted in (a 21 x 21 box). The
# box must hold the core and the start of the wings: 10 px is about 1.4 FWHM of
# a 7 px star and 3.3 FWHM of a 3 px star. A constant background in the fit
# absorbs the wings beyond the box, so a star wider than about 7 px reads a
# little narrow. It matches `FWHM_FIT_BOX_RADIUS_PX` of the Gaussian fit in
# `astrometry/pre_processing/fwhm.py`.
# Stands for the half width of the star fit box. It follows the star width:
# the value is a factor times the star width the run measured (10 on the
# reference setup).
MOFFAT_FIT_BOX_HALF_WIDTH_PX = TunedParameter(
    name="shared.moffat_fit_box_half_width_px",
    default=factor_for(10, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Half the side of the box a star is fitted in.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=10,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="AST-17",
)

# A star is isolated when no other detected source lies within this many pixels
# of it. The fit box reaches 10 px (14 px along its diagonal), and a neighbor
# just outside would still add its wing to the box corners. 14 px puts every
# neighbor's core beyond the corner of the box.
# Stands for the distance within which a neighbor counts as crowding. It
# follows the star width: the value is a factor times the star width the run
# measured (14.0 on the reference setup).
MOFFAT_ISOLATION_RADIUS_PX = TunedParameter(
    name="shared.moffat_isolation_radius_px",
    default=factor_for(14.0, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Radius within which no other source may lie for a star to count as isolated.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=14.0,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="AST-17",
)

# A star is skipped when any pixel of its fit box reaches this fraction of the
# camera's usable top level (the smaller of the saturation threshold and the
# photometric linearity limit). Near the top the sensor stops responding in
# proportion to the light and the core flattens, which widens the fit. 0.9
# leaves a 10 percent margin; `FWHM_SATURATION_FRACTION` in `fwhm.py` uses 0.95
# on a stack, and a raw frame needs more room because a bright pixel's noise
# can push it over the line.
MOFFAT_SATURATION_MARGIN_FRACTION = TunedParameter(
    name="shared.moffat_saturation_margin_fraction",
    default=0.9,
    unit="fraction",
    description="Fraction of the camera's usable top level at which a star is skipped as near saturation.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="AST-17",
)

# Each pixel is modeled as the average of this many by this many sub-samples of
# the continuous profile, which stands in for integrating the profile over the
# pixel's area. With 3 x 3 the model error on the fitted width is below 1
# percent for stars of 2 px FWHM and above (checked on synthetic stars, see the
# tests); 1 x 1 reads 2 px stars about 5 percent wide.
MOFFAT_SUBPIXEL_FACTOR = TunedParameter(
    name="shared.moffat_subpixel_factor",
    default=3,
    unit="sub-samples per side",
    description="Sub-samples per pixel side used to integrate the profile over a pixel.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="AST-17",
)

# The Moffat power index beta. A first pass fits it for every star; the median
# of those values is then held fixed for a second pass. Beta and the scale
# radius trade off against each other, so a free beta makes a faint star's
# width noisy; a shared beta removes that noise and still lets the frame's own
# wing shape decide the value. The limits keep a fit from wandering. The total
# flux of a Moffat profile, proportional to 1 / (beta - 1), grows without bound
# as beta falls to 1 and is infinite at beta <= 1, so beta must stay above 1.
# The lower limit of 1.2 is not that mathematical edge: it keeps the profile's
# wings from carrying five times the light of a beta of 2 (same amplitude and
# scale radius), which a 21 x 21 px fit box can hardly tell apart from the sky
# background because its constant background term absorbs the wings. It is a
# design choice, not a measured value. Above 8 the profile is a Gaussian to
# within the fit's noise.
MOFFAT_BETA_MINIMUM = TunedParameter(
    name="shared.moffat_beta_minimum",
    default=1.2,
    unit="dimensionless",
    description="Lowest Moffat power index a fit may use.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="AST-17",
)

MOFFAT_BETA_MAXIMUM = TunedParameter(
    name="shared.moffat_beta_maximum",
    default=8.0,
    unit="dimensionless",
    description="Highest Moffat power index a fit may use.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="AST-17",
)

MOFFAT_BETA_START = 3.0

# A fit is kept only if it explains this fraction of the variance in its box (R
# squared). Same value as `FWHM_MINIMUM_FIT_R_SQUARED` in `fwhm.py`, which was
# chosen on the Bubble Nebula stack. It rejects stars with a bright neighbor
# or a cosmic ray in the box.
MOFFAT_MINIMUM_R_SQUARED = TunedParameter(
    name="shared.moffat_minimum_r_squared",
    default=0.8,
    unit="fraction",
    description="Smallest share of the variance in the fit box that a Moffat fit must explain.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="AST-17",
)

# The fitted center must stay within this many pixels of the detected one; a
# fit that wanders further has locked onto a neighbor. Same as
# `FWHM_MAXIMUM_CENTRE_SHIFT_PX` in `fwhm.py`.
# Stands for the farthest the fitted center may move. It follows the star
# width: the value is a factor times the star width the run measured (2.5 on
# the reference setup).
MOFFAT_MAXIMUM_CENTER_SHIFT_PX = TunedParameter(
    name="shared.moffat_maximum_center_shift_px",
    default=factor_for(2.5, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Farthest the fitted center may move from the detected one.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=2.5,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="AST-17",
)

# A fitted width outside this range (in pixels, FWHM) is a fit gone wrong, not
# a star: a cosmic ray or hot pixel is narrower than 0.8 px, and a width above
# 25 px does not fit in the box at all.
MOFFAT_MINIMUM_FWHM_PX = TunedParameter(
    name="shared.moffat_minimum_fwhm_px",
    default=0.8,
    unit="pixels",
    description="Narrowest fitted width accepted as a star.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="AST-17",
)

MOFFAT_MAXIMUM_FWHM_PX = TunedParameter(
    name="shared.moffat_maximum_fwhm_px",
    default=25.0,
    unit="pixels",
    description="Widest fitted width accepted as a star.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="AST-17",
)

# The aperture the second moments are taken in, as a multiple of the star's
# fitted FWHM, and its limits in pixels. 1.5 FWHM holds about 90 percent of the
# light of a Moffat star with beta = 3 and is small enough to keep neighbors
# out. The window is elliptical, following the star's first-pass shape (see
# `_measure_second_moments`), so a trailed star is not cut short.
MOMENT_APERTURE_FWHM_MULTIPLE = TunedParameter(
    name="shared.moment_aperture_fwhm_multiple",
    default=1.5,
    unit="× FWHM",
    description="Size of the window the second moments are taken in, as a multiple of the fitted width.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    register_entry="AST-17",
)

MOMENT_APERTURE_MINIMUM_RADIUS_PX = TunedParameter(
    name="shared.moment_aperture_minimum_radius_px",
    default=3.0,
    unit="pixels",
    description="Smallest radius of the window the second moments are taken in.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="AST-17",
)

# The side, in pixels, of the repeating cell of a Bayer color filter array: one
# red, two green and one blue pixel in a 2 x 2 block. The star shape metrics of
# a raw color mosaic are measured on blocks of this size summed into single
# super-pixels. The cell is 2 x 2 for every common Bayer order (RGGB, BGGR,
# GRBG, GBRG), so the factor does not depend on the header's BAYERPAT text.
BAYER_CELL_SIZE_PX = 2


@dataclass
class _FitResult:
    """One accepted Moffat fit of one star."""

    center_x: float
    center_y: float
    fwhm_major_px: float
    fwhm_minor_px: float
    angle_rad: float
    beta: float
    background: float
    r_squared: float


def usable_top_level_adu(camera_profile: CameraProfile | None) -> float | None:
    """Find the pixel value above which the sensor can no longer be trusted.

    Parameters
    ----------
    camera_profile : `CameraProfile` or `None`
        The camera's profile.

    Returns
    -------
    level_adu : `float` or `None`
        The smaller of the saturation threshold (or the clip ceiling, when the
        threshold lies above it and no pixel could reach it) and the
        photometric linearity limit. `None` without a profile.
    """
    if camera_profile is None:
        return None
    return float(camera_profile.usable_peak_level_adu.value)


def plateau_saturation_level_adu(plane: np.ndarray) -> float | None:
    """Guess a plane's saturation level from its own pixels.

    The brightest value counts as the saturation level only when at least
    three pixels sit at it, the flat top that clipped cores make. A single hot
    pixel does not count. This is the rule `measure_fwhm_from_data` uses, and
    it is the fallback when the frame has no camera profile.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D pixels.

    Returns
    -------
    level_adu : `float` or `None`
        The brightest value, or `None` when it is not a plateau.
    """
    brightest = float(np.nanmax(plane))
    return brightest if np.count_nonzero(plane >= brightest) >= 3 else None


def _moffat_fwhm_px(alpha: float, beta: float) -> float:
    """Convert a Moffat scale radius to a full width at half maximum.

    Parameters
    ----------
    alpha : `float`
        The scale radius, in pixels.
    beta : `float`
        The power index.

    Returns
    -------
    fwhm_px : `float`
        ``2 * alpha * sqrt(2 ** (1 / beta) - 1)``.
    """
    return 2.0 * alpha * math.sqrt(2.0 ** (1.0 / beta) - 1.0)


# The fit starts with the minor axis this much wider than the major axis. With
# equal axes at the start the model is a circle, and the angle has no effect on
# it, so the exact derivative with respect to the angle is zero and the solver
# cannot turn the ellipse (the old finite-difference step hid this by rounding
# noise). A 5 percent split gives the angle a real derivative. On 12 real
# Nikon D5300 frames the frame elongation stayed within 0.003 and the width
# within 0.4 percent of the old finite-difference fits.
_MINOR_AXIS_START_RATIO = 1.05


@dataclass
class _SubpixelGrid:
    """The sub-pixel sample positions of one fit box.

    Attributes
    ----------
    fine_x : `numpy.ndarray`
        Sample columns, shape ``(1, size * factor)``.
    fine_y : `numpy.ndarray`
        Sample rows, shape ``(size * factor, 1)``.
    size : `int`
        The side of the box, in pixels.
    factor : `int`
        Sub-samples per pixel side.
    average : `numpy.ndarray`
        Matrix of shape ``(size, size * factor)`` whose row ``i`` holds
        ``1 / factor`` over the sub-samples of pixel ``i``. Multiplying
        ``average @ fine @ average.T`` averages each pixel's sub-samples.
    """

    fine_x: np.ndarray
    fine_y: np.ndarray
    size: int
    factor: int
    average: np.ndarray


@dataclass
class _MoffatTerms:
    """The parts of the Moffat model that its value and derivatives share.

    Attributes
    ----------
    along : `numpy.ndarray`
        Offset of each sub-sample along the major axis, in pixels.
    across : `numpy.ndarray`
        Offset across the major axis, in pixels.
    one_plus_r2 : `numpy.ndarray`
        ``1 + (along / alpha_major) ** 2 + (across / alpha_minor) ** 2``.
    profile : `numpy.ndarray`
        ``one_plus_r2 ** -beta``, the profile for an amplitude of one.
    """

    along: np.ndarray
    across: np.ndarray
    one_plus_r2: np.ndarray
    profile: np.ndarray


def _subpixel_grid(size: int) -> _SubpixelGrid:
    """Build the positions at which the profile is sampled inside each pixel.

    Parameters
    ----------
    size : `int`
        The side of the box, in pixels.

    Returns
    -------
    grid : `_SubpixelGrid`
        Pixel-center coordinates of every sub-sample along one axis. Pixel
        ``i`` spans ``i - 0.5`` to ``i + 0.5``.
    """
    factor = resolve(MOFFAT_SUBPIXEL_FACTOR).value
    offsets = (np.arange(factor) + 0.5) / factor - 0.5
    axis = (np.arange(size)[:, None] + offsets[None, :]).ravel()
    average = np.kron(np.eye(size), np.full((1, factor), 1.0 / factor))
    return _SubpixelGrid(
        fine_x=axis[None, :], fine_y=axis[:, None], size=size, factor=factor, average=average
    )


def _average_over_pixels(fine: np.ndarray, grid: _SubpixelGrid) -> np.ndarray:
    """Average sub-sampled values over each pixel.

    Parameters
    ----------
    fine : `numpy.ndarray`
        Values on the sub-pixel grid, shape ``(..., size * factor,
        size * factor)``.
    grid : `_SubpixelGrid`
        The sample positions.

    Returns
    -------
    pixels : `numpy.ndarray`
        The mean over each pixel's sub-samples, shape ``(..., size, size)``.
    """
    return grid.average @ fine @ grid.average.T


def _moffat_terms(parameters: np.ndarray, grid: _SubpixelGrid) -> _MoffatTerms:
    """Evaluate the parts the Moffat model and its derivatives share.

    Parameters
    ----------
    parameters : `numpy.ndarray`
        The parameter vector, as for `_moffat_model`.
    grid : `_SubpixelGrid`
        The sample positions.

    Returns
    -------
    terms : `_MoffatTerms`
        The offsets, ``1 + r2`` and the profile on the sub-pixel grid.
    """
    _, center_x, center_y, alpha_major, alpha_minor, angle, beta, _ = parameters
    delta_x = grid.fine_x - center_x
    delta_y = grid.fine_y - center_y
    cosine, sine = math.cos(angle), math.sin(angle)
    along = delta_x * cosine + delta_y * sine
    across = delta_y * cosine - delta_x * sine
    along_scaled = along / alpha_major
    across_scaled = across / alpha_minor
    one_plus_r2 = 1.0 + along_scaled * along_scaled + across_scaled * across_scaled
    return _MoffatTerms(along, across, one_plus_r2, one_plus_r2 ** (-beta))


def _moffat_model(
    parameters: np.ndarray, grid: _SubpixelGrid, terms: _MoffatTerms | None = None
) -> np.ndarray:
    """Evaluate the pixel-integrated elliptical Moffat profile on a box.

    The profile is sampled on a sub-pixel grid and averaged over each pixel.

    Parameters
    ----------
    parameters : `numpy.ndarray`
        ``[amplitude, center_x, center_y, alpha_major, alpha_minor, angle,
        beta, background]``, with ``beta`` the power index.
    grid : `_SubpixelGrid`
        The sample positions.
    terms : `_MoffatTerms` or `None`, optional
        The shared parts already evaluated at `parameters`, to save the work.

    Returns
    -------
    model : `numpy.ndarray`
        The model pixel values, shape ``(size, size)``.
    """
    if terms is None:
        terms = _moffat_terms(parameters, grid)
    amplitude, background = parameters[0], parameters[-1]
    return _average_over_pixels(amplitude * terms.profile, grid) + background


def _moffat_jacobian(
    parameters: np.ndarray, grid: _SubpixelGrid, terms: _MoffatTerms | None = None
) -> np.ndarray:
    """Give the exact partial derivatives of the Moffat model.

    Writing ``u`` and ``v`` for the offsets along and across the major axis,
    the profile is ``A * (1 + r2) ** -beta`` with ``r2 = (u / a) ** 2 +
    (v / b) ** 2``. Each partial is ``dfine/dr2`` times the partial of ``r2``,
    averaged over the pixel like the model itself. The columns follow the
    order of `_moffat_model`'s parameters.

    Parameters
    ----------
    parameters : `numpy.ndarray`
        The parameter vector, as for `_moffat_model`.
    grid : `_SubpixelGrid`
        The sample positions.
    terms : `_MoffatTerms` or `None`, optional
        The shared parts already evaluated at `parameters`, to save the work.

    Returns
    -------
    jacobian : `numpy.ndarray`
        Shape ``(size * size, len(parameters))``: row ``k`` is the flattened
        pixel, column ``j`` is the derivative with respect to parameter ``j``.
    """
    if terms is None:
        terms = _moffat_terms(parameters, grid)
    amplitude, _, _, alpha_major, alpha_minor, angle, beta, _ = parameters
    cosine, sine = math.cos(angle), math.sin(angle)
    along, across = terms.along, terms.across
    along_term = 2.0 * along / alpha_major**2
    across_term = 2.0 * across / alpha_minor**2
    # d(fine) / d(r2); every geometric partial is this times a partial of r2.
    slope = (-beta * amplitude) * terms.profile / terms.one_plus_r2
    columns = [
        terms.profile,
        slope * (-along_term * cosine + across_term * sine),
        slope * (-along_term * sine - across_term * cosine),
        slope * (-along_term * along / alpha_major),
        slope * (-across_term * across / alpha_minor),
        slope * (along_term * across - across_term * along),
        -amplitude * terms.profile * np.log(terms.one_plus_r2),
    ]
    averaged = _average_over_pixels(np.stack(columns), grid).reshape(len(columns), -1).T
    return np.column_stack([averaged, np.ones(averaged.shape[0])])


def _fit_moffat(cutout: np.ndarray, grid: _SubpixelGrid) -> tuple[_FitResult | None, str | None]:
    """Fit one star with a pixel-integrated elliptical Moffat profile.

    Parameters
    ----------
    cutout : `numpy.ndarray`
        The square box of pixels, with the star near its center.
    grid : `_SubpixelGrid`
        The sub-pixel sample positions for that box size.

    Returns
    -------
    fit : `_FitResult` or `None`
        The accepted fit, or `None` when the fit failed or was refused (see the
        ``MOFFAT_*`` limits above).
    reason : `str` or `None`
        Which check refused the fit, in plain words, or `None` when it held.
    """
    beta_minimum = resolve(MOFFAT_BETA_MINIMUM).value
    beta_maximum = resolve(MOFFAT_BETA_MAXIMUM).value
    minimum_r_squared = resolve(MOFFAT_MINIMUM_R_SQUARED).value
    maximum_center_shift_px = resolve(MOFFAT_MAXIMUM_CENTER_SHIFT_PX).value
    minimum_fwhm_px = resolve(MOFFAT_MINIMUM_FWHM_PX).value
    maximum_fwhm_px = resolve(MOFFAT_MAXIMUM_FWHM_PX).value
    size = cutout.shape[0]
    half = size // 2
    background_start = float(np.median(cutout))
    peak = float(cutout[half - 2 : half + 3, half - 2 : half + 3].max()) - background_start
    if not math.isfinite(peak) or peak <= 0.0:
        return None, "the star has no peak above its background"
    alpha_start = 2.5
    start = [
        peak,
        half,
        half,
        alpha_start,
        alpha_start * _MINOR_AXIS_START_RATIO,
        0.0,
        MOFFAT_BETA_START,
        background_start,
    ]
    lower = [0.0, half - 3.0, half - 3.0, 0.3, 0.3, -math.pi, beta_minimum, -np.inf]
    upper = [np.inf, half + 3.0, half + 3.0, size / 2.0, size / 2.0, math.pi, beta_maximum, np.inf]

    # The solver asks for the residuals and then the derivatives at the same
    # parameters, so the shared parts are kept from the first call.
    latest: dict[str, Any] = {}

    def residuals(parameters: np.ndarray) -> np.ndarray:
        """Give model minus data for the least-squares solver.

        Returns
        -------
        residual : `numpy.ndarray`
            The flattened difference.
        """
        terms = _moffat_terms(parameters, grid)
        latest["parameters"], latest["terms"] = parameters.copy(), terms
        return (_moffat_model(parameters, grid, terms) - cutout).ravel()

    def jacobian(parameters: np.ndarray) -> np.ndarray:
        """Give the exact derivatives of the residuals.

        Returns
        -------
        jacobian : `numpy.ndarray`
            One row per pixel, one column per fitted parameter.
        """
        same_point = "parameters" in latest and np.array_equal(latest["parameters"], parameters)
        return _moffat_jacobian(parameters, grid, latest["terms"] if same_point else None)

    try:
        result = optimize.least_squares(
            residuals, np.array(start), jac=jacobian, bounds=(lower, upper), max_nfev=200
        )
    except ValueError, FloatingPointError:
        return None, "the fit did not hold"
    if not result.success:
        return None, "the fit did not hold"
    total_variance = float(np.sum((cutout - cutout.mean()) ** 2))
    if total_variance <= 0.0:
        return None, "the star has no peak above its background"
    r_squared = 1.0 - float(np.sum(result.fun**2)) / total_variance
    if r_squared < minimum_r_squared:
        return None, "the star does not follow a smooth star profile"
    parameters = result.x
    beta, background = parameters[6], parameters[7]
    center_shift = math.hypot(parameters[1] - half, parameters[2] - half)
    if center_shift > maximum_center_shift_px:
        return None, "the fit moved off the star"
    fwhm_a = _moffat_fwhm_px(parameters[3], beta)
    fwhm_b = _moffat_fwhm_px(parameters[4], beta)
    fwhm_major, fwhm_minor = max(fwhm_a, fwhm_b), min(fwhm_a, fwhm_b)
    if not (minimum_fwhm_px <= fwhm_minor and fwhm_major <= maximum_fwhm_px):
        return None, "the fitted width is outside the allowed range"
    angle = parameters[5] if fwhm_a >= fwhm_b else parameters[5] + math.pi / 2.0
    return _FitResult(
        center_x=float(parameters[1]),
        center_y=float(parameters[2]),
        fwhm_major_px=float(fwhm_major),
        fwhm_minor_px=float(fwhm_minor),
        angle_rad=float(angle),
        beta=float(beta),
        background=float(background),
        r_squared=float(r_squared),
    ), None


def _measure_second_moments(cutout: np.ndarray, fit: _FitResult) -> tuple[float, float, float] | None:
    """Measure a star's elongation and ellipticity from second moments.

    The pixels are weighted by their light above the fitted background
    (negative values count as zero), inside an elliptical window that follows
    the fitted star. The window is a multiple of the fitted FWHM
    (`MOMENT_APERTURE_FWHM_MULTIPLE`) along each fitted axis. A circular window
    would cut a trailed star short and read it too round.

    Parameters
    ----------
    cutout : `numpy.ndarray`
        The box of pixels around the star.
    fit : `_FitResult`
        The star's accepted Moffat fit.

    Returns
    -------
    shape : `tuple` [`float`, `float`, `float`] or `None`
        ``(elongation, first ellipticity component, second ellipticity
        component)``. The components are ``(Ixx - Iyy) / (Ixx + Iyy)`` and
        ``2 Ixy / (Ixx + Iyy)`` of the second moments ``I``. Their length is
        ``(a**2 - b**2) / (a**2 + b**2)`` for long and short axes ``a`` and
        ``b``, and the long axis points along half the angle of the vector.
        `None` when the weights sum to nothing.
    """
    aperture_multiple = resolve(MOMENT_APERTURE_FWHM_MULTIPLE).value
    aperture_minimum_px = resolve(MOMENT_APERTURE_MINIMUM_RADIUS_PX).value
    size = cutout.shape[0]
    rows, columns = np.mgrid[:size, :size]
    delta_x = columns - fit.center_x
    delta_y = rows - fit.center_y
    cosine, sine = math.cos(fit.angle_rad), math.sin(fit.angle_rad)
    along = delta_x * cosine + delta_y * sine
    across = -delta_x * sine + delta_y * cosine
    semi_major = max(aperture_multiple * fit.fwhm_major_px, aperture_minimum_px)
    semi_minor = max(aperture_multiple * fit.fwhm_minor_px, aperture_minimum_px)
    inside = (along / semi_major) ** 2 + (across / semi_minor) ** 2 <= 1.0
    weights = np.where(inside, np.clip(cutout - fit.background, 0.0, None), 0.0)
    total = float(weights.sum())
    if total <= 0.0:
        return None
    mean_x = float((weights * columns).sum() / total)
    mean_y = float((weights * rows).sum() / total)
    variance_x = float((weights * (columns - mean_x) ** 2).sum() / total)
    variance_y = float((weights * (rows - mean_y) ** 2).sum() / total)
    covariance = float((weights * (columns - mean_x) * (rows - mean_y)).sum() / total)
    spread = math.hypot((variance_x - variance_y) / 2.0, covariance)
    mean_variance = (variance_x + variance_y) / 2.0
    largest, smallest = mean_variance + spread, mean_variance - spread
    if smallest <= 0.0:
        return None
    elongation = math.sqrt(largest / smallest)
    trace = variance_x + variance_y
    return elongation, (variance_x - variance_y) / trace, 2.0 * covariance / trace


@dataclass(frozen=True)
class SingleStarShape:
    """The elongation and stretch direction of one star.

    Attributes
    ----------
    elongation : `float`
        Long axis divided by short axis of the star's second moments, at least
        1 (1 is round). The same number the frame's median elongation
        (`frame.star_elongation`) is made from.
    angle_deg : `float`
        The direction of the long axis, from 0 up to but not including 180
        degrees, measured from the x axis (increasing column) toward the y axis
        (increasing row) of the array. A round star's angle is set by noise.
    """

    elongation: float
    angle_deg: float


def explain_single_star_shape(cutout: np.ndarray) -> tuple[SingleStarShape | None, str | None]:
    """Measure one star's shape and say which check refused it, if any.

    The star is fitted with the pixel-integrated elliptical Moffat profile
    (`_fit_moffat`), and `_measure_second_moments` takes the shape from the
    light inside the fitted ellipse. It serves the star profile a person opens
    by clicking one star. The width and roundness of a whole frame or stack
    come from Siril (`star_shapes`).

    Parameters
    ----------
    cutout : `numpy.ndarray`
        A square box of raw pixels (sky not subtracted) with the star near its
        center. Its side is odd. The usual side is
        ``2 * MOFFAT_FIT_BOX_HALF_WIDTH_PX + 1``.

    Returns
    -------
    shape : `SingleStarShape` or `None`
        The shape, or `None` when it was refused.
    reason : `str` or `None`
        Plain words for the refusing check (for example "the fit moved off
        the star"), or `None` when the shape was measured.
    """
    fit, reason = _fit_moffat(cutout, _subpixel_grid(cutout.shape[0]))
    if fit is None:
        return None, reason
    moments = _measure_second_moments(cutout, fit)
    if moments is None:
        return None, "the light inside the fit could not be measured"
    angle_deg = (math.degrees(math.atan2(moments[2], moments[1])) / 2.0) % 180.0
    return SingleStarShape(elongation=float(moments[0]), angle_deg=float(angle_deg)), None


# The star finder's settings. The expected width (4 px) and the 5 sigma
# threshold are the defaults of `SourceDetector`, which finds stars for the
# astrometry stage. Its roundness cut is the one setting that is not copied:
# see `detect_stars_without_shape_cut`.
STAR_FINDER_EXPECTED_FWHM_PX = TunedParameter(
    name="shared.star_finder_expected_fwhm_px",
    default=4.0,
    unit="pixels",
    description="Star width the star finder expects.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="AST-D01",
)

STAR_FINDER_THRESHOLD_SIGMA = TunedParameter(
    name="shared.star_finder_threshold_sigma",
    default=5.0,
    unit="sigma",
    description="Detection threshold above the noise for the star finder.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="AST-D01",
)

# The background map for the star finder uses boxes of this fraction of the
# shorter side of the plane, limited to this range in pixels. The same numbers
# as `SourceDetector`: boxes much larger than a star, small enough to follow
# nebula-sized glow. Below three boxes per axis the map is not usable and one
# global value is used instead.
STAR_FINDER_BOX_FRACTION = TunedParameter(
    name="shared.star_finder_box_fraction",
    default=1.0 / 20.0,
    unit="× short side",
    description="Size of the star finder's background box as a fraction of the frame's short side.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="AST-16",
)

# Stands for the smallest background box of the star finder. It follows the
# star width: the value is a factor times the star width the run measured
# (20 on the reference setup).
STAR_FINDER_BOX_MINIMUM_PX = TunedParameter(
    name="shared.star_finder_box_minimum_px",
    default=factor_for(20, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Smallest size of the star finder's background box.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=20,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="AST-16",
)

# Stands for the largest background box of the star finder. It follows the
# image size: the value is a factor times the image size the run measured
# (200 on the reference setup).
STAR_FINDER_BOX_MAXIMUM_PX = TunedParameter(
    name="shared.star_finder_box_maximum_px",
    default=factor_for(200, RunBasis.IMAGE_SHORT_SIDE_PX),
    unit="× image size",
    description="Largest size of the star finder's background box.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.IMAGE_SHORT_SIDE_PX,
    reference_value=200,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="AST-16",
)

STAR_FINDER_MINIMUM_BOXES_PER_AXIS = TunedParameter(
    name="shared.star_finder_minimum_boxes_per_axis",
    default=3,
    unit="boxes",
    description="Fewest background boxes per axis for the star finder to use a background map.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="AST-16",
)


def detect_stars_without_shape_cut(
    plane: np.ndarray, expected_fwhm_px: float | None = None, min_separation: float | None = None
) -> list[dict]:
    """Find the stars of a plane without refusing the stretched ones.

    `SourceDetector` keeps only sources whose DAOStarFinder roundness lies in
    (-0.6, 0.6), which suits matching stars to a catalog. A star stretched to
    1.5 times as long as it is wide already fails that test, and on synthetic
    frames of 3 px stars the detector finds 4 sources at an elongation of 1.6
    where 294 exist. A width and elongation metric with no elongation cut needs
    those stars, so this function estimates the background the way
    `SourceDetector` does and runs the same star finder core
    (`pipelines/shared/star_finding.py`) with the roundness range left open.
    The sharpness range (0.2 to 1.0) still removes hot pixels and broad glow.
    This module sits in a layer below the astrometry pipeline and may not
    import `SourceDetector` in any case.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D pixels.
    expected_fwhm_px : `float`, optional
        How wide a star is expected to be, in the plane's own pixels. Defaults
        to `STAR_FINDER_EXPECTED_FWHM_PX`. A plane of 2 x 2 super-pixels needs
        half that.
    min_separation : `float`, optional
        The closest two sources may lie, in pixels. `None` keeps the finder's
        own value (2.5 star widths), as the astrometry stage does.

    Returns
    -------
    sources : `list` of `dict`
        The detected sources, brightest first, with ``x_centroid``,
        ``y_centroid`` and ``flux``.
    """
    if expected_fwhm_px is None:
        expected_fwhm_px = resolve(STAR_FINDER_EXPECTED_FWHM_PX).value
    box_size = int(
        np.clip(
            min(plane.shape) * resolve(STAR_FINDER_BOX_FRACTION).value,
            resolve(STAR_FINDER_BOX_MINIMUM_PX).value,
            resolve(STAR_FINDER_BOX_MAXIMUM_PX).value,
        )
    )
    background: np.ndarray | float | None = None
    noise = 0.0
    if min(plane.shape) >= box_size * resolve(STAR_FINDER_MINIMUM_BOXES_PER_AXIS).value:
        try:
            estimate = Background2D(
                plane,
                box_size=box_size,
                sigma_clip=SigmaClip(sigma=3.0),
                bkg_estimator=MedianBackground(),
            )
            background = estimate.background
            noise = float(estimate.background_rms_median)
        except DATA_ERRORS as error:
            logger.warning("Background2D failed for the star finder, using one global value: %s", error)
            background = None
    if background is None:
        _, background, noise = sigma_clipped_stats(plane, sigma=3.0)
    return find_sources_above_background(
        plane - background,
        noise=noise,
        expected_fwhm_px=expected_fwhm_px,
        threshold_sigma=resolve(STAR_FINDER_THRESHOLD_SIGMA).value,
        roundness_range=None,
        min_separation=min_separation,
    )


def grid_candidates(
    sources: list[dict], shape: tuple[int, int], plane: np.ndarray, top_level_adu: float | None
) -> list[list[tuple[float, float]]]:
    """Pick the candidate stars of each grid cell.

    A candidate is isolated (no other detected source within
    `MOFFAT_ISOLATION_RADIUS_PX`), has its whole fit box inside the frame, and
    keeps every pixel of the box below `MOFFAT_SATURATION_MARGIN_FRACTION` of
    the top level. The cells are about square and number about
    `MOFFAT_GRID_CELL_COUNT`.

    Parameters
    ----------
    sources : `list` of `dict`
        Detected sources, brightest first, with ``x_centroid`` and
        ``y_centroid``.
    shape : `tuple` [`int`, `int`]
        The plane's ``(rows, columns)``.
    plane : `numpy.ndarray`
        The plane's pixels.
    top_level_adu : `float` or `None`
        The level above which a pixel is not trusted. `None` means no star is
        refused for saturation.

    Returns
    -------
    cells : `list` of `list`
        For each occupied cell, up to `MOFFAT_CANDIDATES_PER_CELL` ``(x, y)``
        centers, brightest first.
    """
    rows, columns = shape
    cell_count = resolve(MOFFAT_GRID_CELL_COUNT).value
    candidates_per_cell = resolve(MOFFAT_CANDIDATES_PER_CELL).value
    isolation_radius_px = resolve(MOFFAT_ISOLATION_RADIUS_PX).value
    saturation_margin = resolve(MOFFAT_SATURATION_MARGIN_FRACTION).value
    cell_side = math.sqrt(rows * columns / cell_count)
    cells_x = max(round(columns / cell_side), 1)
    cells_y = max(round(rows / cell_side), 1)
    positions = np.array([[source["x_centroid"], source["y_centroid"]] for source in sources], dtype=float)
    neighbor_counts = nearest_neighbors(positions, None, isolation_radius_px).count
    half = resolve(MOFFAT_FIT_BOX_HALF_WIDTH_PX).value
    cell_lists: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for index, (x, y) in enumerate(positions):
        center_x, center_y = round(x), round(y)
        if center_x < half or center_y < half or center_x + half >= columns or center_y + half >= rows:
            continue
        if neighbor_counts[index] > 0:
            continue
        if top_level_adu is not None:
            box = plane[center_y - half : center_y + half + 1, center_x - half : center_x + half + 1]
            if box.max() >= saturation_margin * top_level_adu:
                continue
        key = (min(int(x / columns * cells_x), cells_x - 1), min(int(y / rows * cells_y), cells_y - 1))
        cell = cell_lists.setdefault(key, [])
        if len(cell) < candidates_per_cell:
            cell.append((float(x), float(y)))
    return list(cell_lists.values())


def sum_bayer_cells(plane: np.ndarray) -> np.ndarray:
    """Add up each 2 x 2 cell of a raw color mosaic into one super-pixel.

    A one-shot-color sensor puts a red, two green and a blue filter over every
    2 x 2 block of pixels (the Bayer pattern, named for its inventor). The four
    pixels of a block see the same star through different filters, so the
    pixel-to-pixel pattern of the mosaic adds a fixed 2-pixel ripple to every
    star. That ripple bends the star's second moments and its fitted angle.
    Summing each block removes the ripple, because every block holds one of
    each color, whatever the pattern order (RGGB, BGGR and so on).

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D raw mosaic.

    Returns
    -------
    super_pixels : `numpy.ndarray`
        The plane with an odd last row or column dropped, then every 2 x 2
        block summed. Its sides are half those of the input.
    """
    rows, columns = plane.shape
    trimmed = plane[: rows - rows % 2, : columns - columns % 2]
    return trimmed.reshape(rows // 2, 2, columns // 2, 2).sum(axis=(1, 3))
