"""The master controller for processing spectra.

This ties all the other tools together. It takes a raw picture and a list
of stars, and returns the final, cleaned-up color data (spectra) for each star.
"""

import contextlib
import logging
import math
import os
import pickle  # ruff: ignore[suspicious-pickle-import] -- the pool's scratch files are written by this run
import tempfile
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.camera_profile_store import resolve_camera_profile
from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, read_data
from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib._internal.drivers.interfaces.gaia_xp_driver import GaiaXpDriver
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import ProcessingError
from astrometricslib.foundation.observatory_site import ObservatorySite
from astrometricslib.foundation.parameter_context import (
    current_equipment_key,
    current_parameter_context,
    forget_bases,
    worker_item_parameter_context,
)
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.quality.gaia_xp_comparison import GaiaXpComparison
from astrometricslib.models.spectrum_records import (
    DifferentialRefractionRecord,
    ExtinctionCorrectionRecord,
    SpectralExtractionDiagnostics,
)
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import (
    InstrumentResponseRecord,
    SpectrumCalibration,
    SpectrumExtraction,
    build_spectrum_data,
    build_stellar_spectrum,
)
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.shared.airmass import frame_airmass, stack_airmass
from astrometricslib.pipelines.shared.catalog_star_identity import gaia_dr3_source_id_of
from astrometricslib.pipelines.shared.quality.saturation import (
    compute_saturated_pixel_fraction,
    compute_stack_saturated_pixel_fraction,
    find_saturation_plateau_ceiling,
    is_normalised_stack_scale,
)
from astrometricslib.pipelines.shared.star_kinds import position_only_star_id
from astrometricslib.pipelines.shared.star_recording import name_position_only_stars_locally
from astrometricslib.pipelines.spectroscopy.post_processing.assess_output_quality import (
    output_quality_checkpoint,
)
from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_catalog import (
    classify_with_gaia_reddening_removed,
    compare_analysis_to_catalog,
    record_gaia_reddening,
)
from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp import (
    compare_to_gaia_xp,
    gaia_xp_precheck,
    gaia_xp_unavailable_record,
)
from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import (
    SpectrumRunRecord,
    build_classification,
    build_features_table,
    build_reference_spectra,
    build_spectrum_quality,
    extra_trail_arrays,
)
from astrometricslib.pipelines.spectroscopy.pre_processing import neighbor_wing_correction, sky_neighbor_mask
from astrometricslib.pipelines.spectroscopy.pre_processing.assess_input_quality import (
    assess_input_quality,
    input_quality_checkpoint,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.assess_raw_frame_quality import (
    assess_raw_frame_quality,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_extinction import (
    apply_extinction_correction,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_refraction import (
    AtmosphericConditions,
    load_atmospheric_conditions,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.differential_refraction import (
    DifferentialRefraction,
    correct_differential_refraction,
    local_dispersion_angstrom_per_px,
    mid_exposure_time,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.empty_sky_noise import add_empty_sky_noise
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction import (
    StackCorrection,
    StackSpectrum,
    is_a_star_check_star,
    measure_tilt_and_ripple,
    plan_stack_corrections,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.error_jump_samples import (
    ERROR_JUMP_FACTOR,
    find_error_jumps,
    window_length_samples,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.held_parameter_values import (
    held_value,
    hold_parameter_values,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    apply_instrument_response,
    load_instrument_response,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.intensity_scale import counts_per_second_factor
from astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance import (
    SIGNAL_TO_NOISE_MAXIMUM_WAVELENGTH_ANGSTROM,
    SIGNAL_TO_NOISE_MINIMUM_WAVELENGTH_ANGSTROM,
    PixelNoiseModel,
    build_pixel_noise_model,
    find_rejection_map,
    propagate_calibration_errors,
    summarize_spectrum_noise,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.measured_line_spread import (
    line_spread_checkpoint_items,
    measure_line_spread,
    to_resolution_profile,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction import (
    STATUS_APPLIED,
    STATUS_NOT_APPLIED_TURNED_OFF,
    STATUS_NOT_NEEDED,
    StoredCrossTrailBlur,
    box_half_widths_px,
    correct_neighbor_wings,
    estimate_neighbor_shares,
    load_cross_trail_blur,
    star_trace_from_result,
    zero_order_flux,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_zero_point import (
    NEIGHBOR_METHOD,
    NeighborStar,
    borrow_neighbor_shifts,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.other_dot_samples import (
    find_samples_under_other_dots,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.quantum_efficiency_correction import (
    apply_quantum_efficiency_correction,
    curve_from_profile_record,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.sky_neighbor_mask import (
    NeighborTrails,
    build_neighbor_trails,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import (
    CENTRAL_SOURCE,
    TARGET_SOURCE,
    SpectralPlacement,
    is_unnamed_placement,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FWHM_PER_SIGMA,
    load_line_spread_profile,
    record_measured_spectral_bases,
    resolve_resolution_element_angstrom,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectroscopy_instrument import (
    SpectroscopyInstrument,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_calibrator import SpectrumCalibrator
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import SpectrumExtractor
from astrometricslib.pipelines.spectroscopy.pre_processing.unlisted_dots import find_unlisted_dots
from astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point import (
    measure_wavelength_zero_point,
    shift_wavelengths,
)
from astrometricslib.pipelines.spectroscopy.processing.assess_processing_quality import (
    assess_processing_quality,
)
from astrometricslib.pipelines.spectroscopy.processing.detection_label_limits import (
    build_detection_label_limits,
)
from astrometricslib.pipelines.spectroscopy.processing.emission_redshift import (
    ZERO_ORDER_POSITION_ERROR_PX,
)
from astrometricslib.pipelines.spectroscopy.processing.line_signal_to_noise import (
    line_window_signal_to_noise,
)
from astrometricslib.pipelines.spectroscopy.processing.ripple_significance import DetectionLimits
from astrometricslib.pipelines.spectroscopy.processing.second_order_risk import (
    NEGATIVE_ORDER_FRACTION_OF_FIRST_ORDER,
    SECOND_ORDER_MAXIMUM_PLAUSIBLE_FRACTION,
    SECOND_ORDER_RISKY_SHARE_OF_BRIGHTNESS,
    compute_second_order_blue_to_red_ratio,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
    NEIGHBOR_CONTAMINATION_MINIMUM_FLUX_RATIO,
    _neighbor_contamination_windows,
    analyze_spectrum,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_signal import (
    MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE,
    estimate_usable_range_signal_to_noise,
)
from astrometricslib.pipelines.spectroscopy.processing.star_reddening import (
    look_up_star_reddening,
    prefetch_star_reddening,
)
from astrometricslib.utilities import SpectroscopyConfig
from astrometricslib.utilities.concurrency import resolve_worker_counts
from astrometricslib.utilities.exceptions import DATA_ERRORS
from astrometricslib.utilities.parallel_batch import WorkerPool, run_parallel_batch
from astrometricslib.utilities.robust_statistics import MAD_TO_SIGMA

logger = logging.getLogger(__name__)

# How far `detect_dispersion_angle` looks to each side of a star, across the
# dispersion axis, when it fits a line through the brightest pixels to
# measure the grating's tilt. Unvalidated beyond visual inspection of the
# streaks it was written for.
DISPERSION_ANGLE_ROI_HALF_WIDTH_PX = TunedParameter(
    name="spectroscopy.dispersion_angle_roi_half_width_px",
    default=20,
    unit="px",
    description="How far the dispersion-angle fit looks to each side of a star, across the dispersion axis.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({
        EquipmentKind.MOUNT,
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-D33",
)

# The least `DISPERSION_ANGLE_ROI_HALF_WIDTH_PX` is ever shrunk to, so a very
# close neighbour still leaves enough width to catch a few pixels per row.
# Below this, `detect_dispersion_angle`'s own "fewer than 10 bright pixels
# found" check already refuses cleanly instead of fitting noise.
DISPERSION_ANGLE_ROI_MINIMUM_HALF_WIDTH_PX = TunedParameter(
    name="spectroscopy.dispersion_angle_roi_minimum_half_width_px",
    default=3.0,
    unit="px",
    description="The least the dispersion-angle search half-width is shrunk to when a neighbour is close.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({
        EquipmentKind.MOUNT,
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-D33",
)

# Below this DAOStarFinder "sharpness" value, a detection is not compact
# enough to trust as a real point source. Found on real data: a bright
# star's own dispersed trail can contain a locally bright pixel (a strong
# spectral feature) that DAOStarFinder reports as a separate "star" sitting
# right on the trail. On Vega's master stack, two such trail-only
# detections measured sharpness 0.268 and 0.262, while every genuine field
# star detected in the same frame measured between 0.88 and 0.99, and
# Albireo's own real companion star -- only ~17px from its primary --
# measured 0.72. 0.5 sits roughly in the middle of that gap: comfortably
# above the trail artifacts seen so far, comfortably below every real star
# seen so far.
TRAIL_CONTAMINATION_MAXIMUM_SHARPNESS = TunedParameter(
    name="spectroscopy.trail_contamination_maximum_sharpness",
    default=0.5,
    unit="DAOStarFinder sharpness",
    description="Below this sharpness a detection is not compact enough to be a real point source.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({
        EquipmentKind.MOUNT,
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-D33",
)


# The steepest tilt, in degrees, the angle fit will accept. The strip that
# follows a streak can only reach this far from the star's own line, and a
# fit that wants more is following something other than the trail (a
# neighbour, or noise). Trails measured so far lean between 2 and 3 degrees
# (Vega 2.1, Albireo 2.7, M 57 about 2.5), so 10 leaves a wide margin.
# Not validated beyond those three stacks.
DISPERSION_ANGLE_MAXIMUM_TILT_DEGREES = TunedParameter(
    name="spectroscopy.dispersion_angle_maximum_tilt_degrees",
    default=10.0,
    unit="degrees",
    description="The steepest trail tilt the dispersion-angle fit accepts.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({
        EquipmentKind.MOUNT,
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-D33",
)

# How many times the angle fit re-centres its strip on the previous fit
# before stopping. The fit moves less each time; on the Albireo, Vega and
# M 57 stacks it settled within 3 rounds, so 8 is a safe upper limit.
DISPERSION_ANGLE_MAXIMUM_REFIT_COUNT = 8

# How many pixels along the trail each band spans when the streak's sideways
# position is measured. 40 rows average out pixel noise (a bright streak's
# centre moves by well under a pixel per band) while keeping about 15 bands
# along a 630 px trail so the tilt is well constrained. Chosen by judgement,
# then checked against direct centroids on the Albireo, Vega and M 57 stacks.
DISPERSION_ANGLE_BAND_LENGTH_PX = TunedParameter(
    name="spectroscopy.dispersion_angle_band_length_px",
    default=40,
    unit="px",
    description="How many pixels along the trail each band spans when the streak position is measured.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({
        EquipmentKind.MOUNT,
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-D33",
)

# The brightness, in noise sigmas of a band's averaged profile, its peak must
# reach for the band to count. Pure noise peaks at about 2 sigma across the
# few dozen pixels of a profile, so 3 keeps noise bands out. A judgement, not
# tuned on data.
DISPERSION_ANGLE_MINIMUM_BAND_SIGMA = TunedParameter(
    name="spectroscopy.dispersion_angle_minimum_band_sigma",
    default=3.0,
    unit="noise sigma",
    description="The brightness, in noise sigmas, a band's peak must reach for the band to count.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({
        EquipmentKind.MOUNT,
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-D33",
)

# How many candidate tilts the search tries before it starts following the
# trail. 41 across plus or minus 10 degrees is a step of 0.5 degrees, well
# inside what one strip half-width of 3 px can still follow over the first
# bands. Chosen by judgement.
DISPERSION_ANGLE_SEED_SLOPE_COUNT = TunedParameter(
    name="spectroscopy.dispersion_angle_seed_slope_count",
    default=41,
    unit="count",
    description="How many candidate tilts the search tries before it follows the trail.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({
        EquipmentKind.MOUNT,
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-D33",
)

# The fewest bands that must show the streak for an angle to be reported.
# Fewer than this and one odd band could set the whole slope.
DISPERSION_ANGLE_MINIMUM_BAND_COUNT = TunedParameter(
    name="spectroscopy.dispersion_angle_minimum_band_count",
    default=4,
    unit="count",
    description="The fewest bands that must show the streak for an angle to be reported.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({
        EquipmentKind.MOUNT,
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-D33",
)

# The change in slope (across-pixels per along-pixel) below which the fit
# counts as settled. 0.001 is 0.06 degrees, far below the 0.1 degree scatter
# seen between stars in the same stack. Chosen by judgement.
DISPERSION_ANGLE_REFIT_TOLERANCE = 0.001

# The least trail contrast, in noise sigmas, a star's angle measurement needs
# before the batch-wide dispersion angle will trust it. Contrast is the
# typical height of the streak above the background across the bands that
# show it, in units of the background noise of a band's averaged profile
# (see `DISPERSION_ANGLE_MINIMUM_BAND_SIGMA`, which a band must reach just
# to count, and which pure noise almost never does over four bands). On the
# Albireo stack the star the old first-in-the-list rule picked had no visible
# trail and scored 2.8 by the previous, differently defined contrast, while
# the star with a real trail scored 150 on that scale. On the current scale
# the trails on the Albireo, Vega and M 57 stacks score in the hundreds to
# thousands, and pure noise returns no measurement at all. 5.0 is a wide
# margin either way. Validated on those three stacks only.
DISPERSION_ANGLE_MINIMUM_TRAIL_CONTRAST_SIGMA = TunedParameter(
    name="spectroscopy.dispersion_angle_minimum_trail_contrast_sigma",
    default=5.0,
    unit="noise sigma",
    description=(
        "The least trail contrast a star's angle measurement needs before the batch-wide angle trusts it."
    ),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({
        EquipmentKind.MOUNT,
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-D33",
)

# How many of the clearest trails the batch-wide dispersion angle is the
# median of. One star's angle scatters by about 0.1 degree around the field's
# angle (robust spread of the 20 clearest trails on Navi, M 27, M 13: 0.07 to
# 0.11 degree), and the very clearest trail is sometimes two trails blended
# (Navi: a "24,000 sigma" trail that read 0.4 degree off). A median ignores
# such outliers. The count was chosen on the two angle passes of Navi, M 27,
# M 13 and Vega (eight star lists): with 30, removing any one star moved the
# median by at most 0.015 degree, where 20 gave 0.029 and 50 gave 0.034, and
# the median of the second pass stayed within 0.09 degree of the first (it
# moves 0.13 with 20 on M 27, and 0.4 with the single clearest trail on
# Navi). Chosen by judgement from those four
# stacks; a list with fewer than 30 usable stars uses all of them.
DISPERSION_ANGLE_TRAIL_COUNT = TunedParameter(
    name="spectroscopy.dispersion_angle_trail_count",
    default=30,
    unit="count",
    description="How many of the clearest trails the batch-wide dispersion angle is the median of.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({
        EquipmentKind.MOUNT,
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-43",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Navi", "M 27", "M 13", "M 57", "Vega"),
)

# The most the batch-wide angle may move when one star is added to or removed
# from the list, in degrees (see `DISPERSION_ANGLE_TRAIL_COUNT`). 0.03 degree
# is 0.3 px across a 630 px trail, a tenth of the 3 px aperture half-width,
# and twice the largest shift measured (0.015). Tests check it.
DISPERSION_ANGLE_DROP_ONE_TOLERANCE_DEGREES = 0.03


# The smallest extraction radius a star's aperture is ever shrunk to when a
# neighbour's trail runs alongside. Below this the aperture (2 * radius + 1
# wide) is too narrow to hold a trail whose own width is a few pixels.
# Not tuned beyond that geometric reasoning.
# It stands for under half a trail width (3 on the reference setup, 0.44 × the
# trail width of 6.81 px), so it follows the trail width the run measures.
# The aperture it gives (7 px wide) is about one trail width, the full width
# at half maximum. An earlier note said 0.77 × the trail width; that did not
# follow from 3 and 6.81 and its source is not recorded, so it was corrected.
EXTRACTION_RADIUS_MINIMUM_PX = TunedParameter(
    name="spectroscopy.extraction_radius_minimum_px",
    default=factor_for(3, RunBasis.TRAIL_WIDTH_PX),
    unit="× trail width",
    description=(
        "The smallest extraction radius a star's aperture is "
        "shrunk to when a neighbour's trail runs alongside."
    ),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-D35",
    basis=RunBasis.TRAIL_WIDTH_PX,
    reference_value=3,
)


# Star positions are good to about 0.1 px, so a separation that falls short of
# a whole box width by that much must not shrink the radius by a step.
# Albireo B sits 8.97 to 9.07 px across the trail from Albireo A, depending
# on a 0.014 degree change of the angle, and its radius flipped between 4
# and 3. Design estimate, set on 2026-12-18.
EXTRACTION_RADIUS_SEPARATION_TOLERANCE_PX = TunedParameter(
    name="spectroscopy.extraction_radius_separation_tolerance_px",
    default=0.1,
    unit="px",
    description=(
        "How far a neighbour's separation may fall short of a whole box width "
        "before the extraction radius is shrunk a step."
    ),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D67",
    status=EvidenceStatus.DESIGN_ESTIMATE,
)


def nearest_zero_order_separation_px(
    star_pos: tuple[float, float],
    star_identity: int,
    placed_positions: list[tuple[int, tuple[float, float]]],
) -> float | None:
    """Measure the plain distance to the nearest other star's zero order.

    Parameters
    ----------
    star_pos : `tuple` [`float`, `float`]
        The star's zero order, `(x, y)`, in pixels.
    star_identity : `int`
        The star's own identity (``id(star)``), to skip it.
    placed_positions : `list` [`tuple` [`int`, `tuple` [`float`, `float`]]]
        Every placed star, as its identity and zero-order position.

    Returns
    -------
    separation_px : `float` or `None`
        The smallest straight-line distance in pixels, or `None` when there
        is no other placed star.
    """
    distances = [
        math.hypot(position[0] - star_pos[0], position[1] - star_pos[1])
        for identity, position in placed_positions
        if identity != star_identity
    ]
    return min(distances) if distances else None


def _capped_extraction_radius_px(
    star_pos: tuple[float, float],
    neighbor_positions: list[tuple[float, float]],
    dispersion_vector: np.ndarray,
    trail_length_px: float,
    default_radius_px: int,
) -> int:
    """Shrink a star's extraction radius so its box cannot touch a neighbour's.

    Every star's box is `2 * radius + 1` pixels wide, laid along the same
    dispersion direction. Two stars whose trails run side by side closer
    than that width share pixels, so the brighter star's light leaks into
    the fainter star's spectrum (on Albireo, two stars 16.7 px apart with
    21 px boxes overlapped by about 4 px). Trails are parallel, so the
    distance between them is measured across the dispersion direction, and
    only a neighbour whose trail overlaps this one along the dispersion
    direction (closer than one trail length) can matter.

    Parameters
    ----------
    star_pos : `tuple` [`float`, `float`]
        The star being extracted, `(x, y)`.
    neighbor_positions : `list` [`tuple` [`float`, `float`]]
        Every other star extracted alongside it.
    dispersion_vector : `numpy.ndarray`
        Unit vector `(x, y)` along the dispersion direction.
    trail_length_px : `float`
        How long a dispersed trail is, along the dispersion direction.
    default_radius_px : `int`
        The configured radius, used when no neighbour is close enough.

    Returns
    -------
    radius_px : `int`
        `default_radius_px`, or less when a neighbour's trail is closer
        than the full box width, never below `EXTRACTION_RADIUS_MINIMUM_PX`.
        A box `2 * radius + 1` wide just fits when `2 * radius + 1` is at
        most the separation plus `EXTRACTION_RADIUS_SEPARATION_TOLERANCE_PX`.
    """
    along = np.asarray(dispersion_vector, dtype=float)
    across = np.array([-along[1], along[0]])
    nearest_separation = float("inf")
    for neighbor in neighbor_positions:
        offset = np.array([neighbor[0] - star_pos[0], neighbor[1] - star_pos[1]], dtype=float)
        if abs(float(offset @ along)) >= trail_length_px:
            continue
        nearest_separation = min(nearest_separation, abs(float(offset @ across)))
    if not np.isfinite(nearest_separation):
        return default_radius_px
    tolerance_px = resolve(EXTRACTION_RADIUS_SEPARATION_TOLERANCE_PX).value
    fitting_radius = int(np.floor((nearest_separation - 1.0) / 2.0 + tolerance_px))
    return max(resolve(EXTRACTION_RADIUS_MINIMUM_PX).value, min(default_radius_px, fitting_radius))


def _safe_dispersion_angle_roi_half_width_px(
    star_pos: tuple[float, float],
    neighbor_positions: list[tuple[float, float]],
    orientation: str,
    trail_length_px: float,
    default_half_width_px: float | None = None,
) -> float:
    """Shrink the angle-detection ROI so it can never reach a close neighbour.

    `detect_dispersion_angle` fits one straight line through the brightest
    pixels in a strip beside a star. If another star's own dispersed trail
    falls inside that strip, its pixels get mixed into the same fit and bias
    the angle. This was found on real data: Albireo's two components are
    only about 17 px apart on the sensor, well inside the previous fixed
    20 px half-width, and the shared angle it produced swung by several
    degrees between exposures instead of converging as more frames were
    stacked -- a sign the fit was measuring two overlapping streaks, not
    noise on one. Stopping the ROI at or before the midpoint to the nearest
    neighbour means it can never include that neighbour's own trail centre.

    Only a neighbour whose own dispersed trail could actually reach into
    this star's trail is a real contamination risk. Every star shares the
    same offset and length, so two trails can only overlap along the
    dispersion axis when the stars themselves are within one trail length
    of each other there -- the shared offset cancels out of that
    comparison entirely. An earlier version of this compared only the
    perpendicular-axis distance, treating any star at a similar x (for a
    vertical grating) as a contamination risk regardless of how far away
    it sat along y, which does not require its trail to go anywhere near
    this one. That unnecessarily narrowed the ROI (degrading the angle
    measurement) for a target with an unrelated field star nearby in
    projection but nowhere near its dispersed trail: a real reprocessing
    run measured a standard star's own angle at 2.11 degrees in isolation
    but only 0.92 degrees as part of a real multi-star batch, degrading
    its later spectral classification for no real contamination reason.

    Parameters
    ----------
    star_pos : `tuple` [`float`, `float`]
        The star the angle is about to be measured for, `(x, y)`.
    neighbor_positions : `list` [`tuple` [`float`, `float`]]
        Every other star being processed alongside it.
    orientation : `str`
        `config.dispersion_orientation`: "vertical" means the fixed
        half-width applies across the x axis, "horizontal" across y.
    trail_length_px : `float`
        How long a dispersed trail is, along the dispersion axis --
        `instrument.expected_length_px`. Two same-length trails can only
        overlap when the stars themselves are closer than this along
        that axis.
    default_half_width_px : `float`, optional
        The half-width to use when there is no close, relevant neighbour.

    Returns
    -------
    half_width_px : `float`
        `default_half_width_px`, or less when a relevant neighbour is
        closer than twice that, never below
        `DISPERSION_ANGLE_ROI_MINIMUM_HALF_WIDTH_PX`.
    """
    if default_half_width_px is None:
        default_half_width_px = resolve(DISPERSION_ANGLE_ROI_HALF_WIDTH_PX).value
    axis_index = 0 if orientation == "vertical" else 1
    dispersion_axis_index = 1 - axis_index
    relevant_neighbor_positions = [
        neighbor
        for neighbor in neighbor_positions
        if abs(neighbor[dispersion_axis_index] - star_pos[dispersion_axis_index]) < trail_length_px
    ]
    nearest_distance = min(
        (abs(star_pos[axis_index] - neighbor[axis_index]) for neighbor in relevant_neighbor_positions),
        default=float("inf"),
    )
    return max(
        resolve(DISPERSION_ANGLE_ROI_MINIMUM_HALF_WIDTH_PX).value,
        min(default_half_width_px, nearest_distance / 2.0),
    )


def _read_xy_source_position(source: Any) -> tuple[Any, Any]:
    """Read an `(x, y)` pixel position off a source, whatever form it's in.

    A source can be a photutils `SourceCatalog` row (attribute access), a
    plain dict (`.get` access), or a
    bare subscriptable record -- falling back between the
    `xcentroid`/`x_centroid` and `ycentroid`/`y_centroid` spellings
    throughout. Either coordinate can come back `None` if the source
    lacked one; callers decide whether that's fatal.

    Returns
    -------
    pos : `tuple`
        The `(x, y)` position, either coordinate possibly `None`.
    """
    if hasattr(source, "xcentroid"):
        return source.xcentroid, source.ycentroid
    if hasattr(source, "get"):
        return (
            source.get("xcentroid", source.get("x_centroid")),
            source.get("ycentroid", source.get("y_centroid")),
        )
    return source["xcentroid"], source["ycentroid"]


def _star_label(star: Any) -> str:
    """Give the name a log line uses for a star.

    Returns
    -------
    label : `str`
        The star id of a `SpectralPlacement` that has one, else the pixel
        position as ``(x, y)``.
    """
    if isinstance(star, SpectralPlacement):
        return star.label
    x, y = _star_pixel_position(star)[1]
    return f"({float(x):.1f}, {float(y):.1f})"


def _star_pixel_position(star: Any) -> tuple[bool, tuple[Any, Any]]:
    """Read a star's raw `(x, y)` pixel position, whatever form it's in.

    `target_stars` mixes three forms depending on the caller: a plain
    `(x, y)` tuple, a `SpectralPlacement`, or a photutils source-detection
    row/dict.

    Returns
    -------
    is_placement : `bool`
        Whether `star` is a `SpectralPlacement` -- callers use this afterward
        to decide whether to build a spectrum record for it.
    pos : `tuple`
        The `(x, y)` position, either coordinate possibly `None`.
    """
    if isinstance(star, tuple):
        return False, star
    if isinstance(star, SpectralPlacement):
        return True, star.position
    return False, _read_xy_source_position(star)


def _star_sharpness(star: Any) -> float | None:
    """Read a detected source's DAOStarFinder "sharpness" value, if it has one.

    A plain `(x, y)` tuple (a caller-supplied position with no detection
    metadata behind it) and a `SpectralPlacement` have no sharpness at all, so
    this returns `None` for them rather than guessing.

    Returns
    -------
    sharpness : `float` or `None`
        How compact and point-like the detection looked, or `None` if
        `star` carries no such measurement.
    """
    if isinstance(star, SpectralPlacement):
        return None
    sharpness = star.get("sharpness") if hasattr(star, "get") else None
    return float(sharpness) if sharpness is not None else None


def _project_onto_dispersion_axis(
    candidate_pos: tuple[float, float],
    origin_pos: tuple[float, float],
    dispersion_vector: np.ndarray,
) -> tuple[float, float]:
    """Split a position's offset from a point into along- and off-axis parts.

    Parameters
    ----------
    candidate_pos : `tuple` [`float`, `float`]
        The position being measured, `(x, y)`.
    origin_pos : `tuple` [`float`, `float`]
        The point to measure from, `(x, y)`.
    dispersion_vector : `numpy.ndarray`
        Unit vector `(x, y)` along the dispersion direction.

    Returns
    -------
    along_axis : `float`
        How far `candidate_pos` sits from `origin_pos`, measured along
        `dispersion_vector`. Negative means the opposite direction.
    off_axis : `float`
        How far `candidate_pos` sits from `origin_pos`, measured
        perpendicular to `dispersion_vector`. Always non-negative.
    """
    delta = np.array([candidate_pos[0] - origin_pos[0], candidate_pos[1] - origin_pos[1]])
    along_axis = float(np.dot(delta, dispersion_vector))
    off_axis = float(np.linalg.norm(delta - along_axis * dispersion_vector))
    return along_axis, off_axis


def _is_inside_dispersion_trail(
    candidate_pos: tuple[float, float],
    trail_owner_pos: tuple[float, float],
    dispersion_vector: np.ndarray,
    offset_px: float,
    length_px: float,
    perpendicular_tolerance_px: float,
) -> bool:
    """Check whether a position falls inside another star's own trail.

    A trail runs from `trail_owner_pos + offset_px * dispersion_vector` to
    `trail_owner_pos + (offset_px + length_px) * dispersion_vector` -- a
    thin rectangle `perpendicular_tolerance_px` wide on each side of that
    line. `candidate_pos` is projected onto the dispersion axis to get its
    position along the trail and its distance off to the side of it.

    Returns
    -------
    is_inside : `bool`
        Whether `candidate_pos` falls within that rectangle.
    """
    along_trail, off_trail = _project_onto_dispersion_axis(candidate_pos, trail_owner_pos, dispersion_vector)
    return offset_px <= along_trail <= offset_px + length_px and off_trail <= perpendicular_tolerance_px


def _star_flux(star: Any) -> float | None:
    """Read a detected source's instrumental flux, if it has one.

    A plain `(x, y)` tuple (a caller-supplied position with no detection
    metadata behind it) has no flux at all, so this returns `None` for it
    rather than guessing.

    Returns
    -------
    flux : `float` or `None`
        The source detector's own (uncalibrated) flux estimate, or `None`
        if `star` carries no such measurement.
    """
    if isinstance(star, SpectralPlacement):
        flux = star.flux
    else:
        flux = star.get("flux") if hasattr(star, "get") else None
    return float(flux) if flux is not None else None


def _star_brightness_for_comparison(star: Any) -> float | None:
    """Read the best available brightness for comparing two stars.

    Prefers the star's own calibrated photometry (its mean flux, measured
    across many frames by the photometry stage and set on the placement by
    the runner) over the spectral image's own single-frame, uncalibrated
    zero-order flux (`_star_flux`). Falls back to the latter only when no
    photometry is on file for this star -- for example a star seen for the
    first time in this spectroscopy frame.

    Returns
    -------
    brightness : `float` or `None`
        A brightness usable to compare two stars, or `None` when neither
        source has one.
    """
    if isinstance(star, SpectralPlacement) and star.brightness is not None:
        return float(star.brightness)
    return _star_flux(star)


def _neighbor_second_order_window(
    along_trail: float,
    flux_ratio: float | None,
    offset_px: float,
    length_px: float,
    instrument: Any,
) -> dict[str, Any] | None:
    """Find where a bright neighbour's second-order light lands in this box.

    A star on the same dispersion line as a much brighter one sits inside the
    brighter star's spectra. The grating's weak second diffraction order
    lands where the first order of twice the wavelength would, so it starts
    where the neighbour's trail starts and runs on along the line. It can
    outshine a faint star's whole spectrum: on Vega's stack, GAT 1160
    (magnitude 9.5, 558 px along Vega's line and 1 px across it) read 30 times
    its catalog brightness, and its extracted spectrum matched Vega's own at
    half the wavelength to within 20% at every sample, a constant 0.57% of it.

    Parameters
    ----------
    along_trail : `float`
        How far the neighbour's zero order is from this star's, along the
        dispersion direction, in pixels. Negative means before this star.
    flux_ratio : `float` or `None`
        The neighbour's brightness over this star's. `None` when either is
        unknown; nothing is flagged then, since the share cannot be judged.
    offset_px : `float`
        How far a trail starts from its star's zero order.
    length_px : `float`
        How long this star's trail runs.
    instrument : `SpectroscopyInstrument`
        Used to turn a pixel offset into a wavelength.

    Returns
    -------
    window : `dict` or `None`
        The part of this star's box the neighbour's second order reaches, with
        the keys of `find_neighbor_contamination_windows`, or `None` when it
        does not reach the box or the neighbour is too faint. The neighbour
        counts as bright enough when `SECOND_ORDER_MAXIMUM_PLAUSIBLE_FRACTION`
        of its brightness is at least `SECOND_ORDER_RISKY_SHARE_OF_BRIGHTNESS`
        of this star's.
    """
    if flux_ratio is None:
        return None
    risky_share = resolve(SECOND_ORDER_RISKY_SHARE_OF_BRIGHTNESS).value
    if resolve(SECOND_ORDER_MAXIMUM_PLAUSIBLE_FRACTION).value * flux_ratio < risky_share:
        return None
    low_px = max(offset_px, along_trail + offset_px)
    high_px = offset_px + length_px
    if low_px >= high_px:
        return None
    low_nm = instrument.wavelength_at_pixel_offset(low_px)
    high_nm = instrument.wavelength_at_pixel_offset(high_px)
    return {
        "wavelength_low_angstrom": min(low_nm, high_nm) * 10.0,
        "wavelength_high_angstrom": max(low_nm, high_nm) * 10.0,
        "neighbor_flux_ratio": flux_ratio,
    }


def _neighbor_negative_order_window(
    along_trail: float,
    flux_ratio: float | None,
    offset_px: float,
    length_px: float,
    instrument: Any,
) -> dict[str, Any] | None:
    """Find where a bright neighbour's negative first order lands in this box.

    A bright star has a weak negative first order on the other side of its
    zero order, a mirror of its spectrum. It runs from `offset_px` to
    `offset_px + length_px` before the neighbour. A star about twice that
    distance behind the neighbour (Deneb's field star Gaia DR3
    2070473028956855040 sits 894 px behind Deneb, which is 153 times
    brighter) has that light inside its own box.

    Parameters
    ----------
    along_trail : `float`
        How far the neighbour's zero order is from this star's, along the
        dispersion direction, in pixels. Positive means ahead of this star,
        the side the negative order reaches back from.
    flux_ratio : `float` or `None`
        The neighbour's brightness over this star's. `None` when either is
        unknown; nothing is flagged then, since the share cannot be judged.
    offset_px : `float`
        How far a trail starts from its star's zero order.
    length_px : `float`
        How long this star's trail runs.
    instrument : `SpectroscopyInstrument`
        Used to turn a pixel offset into a wavelength.

    Returns
    -------
    window : `dict` or `None`
        The part of this star's box the negative order reaches, with the keys
        of `find_neighbor_contamination_windows`, or `None` when it does not
        reach the box or the neighbour is too faint. The neighbour counts as
        bright enough when `NEGATIVE_ORDER_FRACTION_OF_FIRST_ORDER` of its
        brightness is at least `SECOND_ORDER_RISKY_SHARE_OF_BRIGHTNESS` of
        this star's.
    """
    if flux_ratio is None:
        return None
    if (
        resolve(NEGATIVE_ORDER_FRACTION_OF_FIRST_ORDER).value * flux_ratio
        < resolve(SECOND_ORDER_RISKY_SHARE_OF_BRIGHTNESS).value
    ):
        return None
    low_px = max(offset_px, along_trail - offset_px - length_px)
    high_px = min(offset_px + length_px, along_trail - offset_px)
    if low_px >= high_px:
        return None
    low_nm = instrument.wavelength_at_pixel_offset(low_px)
    high_nm = instrument.wavelength_at_pixel_offset(high_px)
    return {
        "wavelength_low_angstrom": min(low_nm, high_nm) * 10.0,
        "wavelength_high_angstrom": max(low_nm, high_nm) * 10.0,
        "neighbor_flux_ratio": flux_ratio,
    }


def find_neighbor_contamination_windows(
    star_pos: tuple[float, float],
    star_flux: float | None,
    neighbor_stars: list[Any],
    dispersion_vector: np.ndarray,
    offset_px: float,
    length_px: float,
    perpendicular_tolerance_px: float,
    instrument: Any,
) -> list[dict[str, Any]]:
    """Find wavelengths where another known star's position lands in this box.

    Two stars' trails run parallel (`_capped_extraction_radius_px` already
    keeps those apart), but a star sitting further along the *same*
    dispersion direction as this one is a different case: its own image
    (its zero order, or a bright point on its own trail) can fall inside
    this star's reading box at one specific position, adding light that
    belongs to a different star. This checks every other star astrometry
    already found and knows the position of -- it never guesses from the
    spectrum's own shape, so it can't mistake this star's own signal for a
    neighbour's the way a shape-based spike detector can (see
    `SpectroscopyConfig.reject_narrow_contaminants` for that failure).

    A neighbour's own image is treated as roughly as wide along the
    dispersion axis as this star's own box is across it
    (`perpendicular_tolerance_px`), since a star's image is close to
    circularly symmetric; there is no separate measurement of a neighbour's
    width to use instead.

    Parameters
    ----------
    star_pos : `tuple` [`float`, `float`]
        This star's own position, `(x, y)`.
    star_flux : `float`, optional
        This star's own brightness (see `_star_brightness_for_comparison`),
        for judging how much a neighbour's flux matters by comparison.
        `None` when unknown.
    neighbor_stars : `list`
        Every other star in the frame (not this one), in whatever form
        `_star_pixel_position` and `_star_brightness_for_comparison` accept.
    dispersion_vector : `numpy.ndarray`
        Unit vector `(x, y)` along the dispersion direction.
    offset_px : `float`
        How far this star's own trail starts from its position.
    length_px : `float`
        How long this star's own trail runs.
    perpendicular_tolerance_px : `float`
        This star's own box half-width, across the dispersion direction.
    instrument : `SpectroscopyInstrument`
        Used to turn a pixel offset into a wavelength
        (`wavelength_at_pixel_offset`).

    Returns
    -------
    windows : `list` [`dict`]
        One entry per neighbour whose position falls inside this box, and
        one per neighbour whose second-order light reaches it
        (`_neighbor_second_order_window`), and one per neighbour whose
        negative first order reaches it (`_neighbor_negative_order_window`):
        ``"wavelength_low_angstrom"``, ``"wavelength_high_angstrom"``
        (the window a neighbour's own image width could reach),
        ``"neighbor_flux_ratio"`` (neighbour flux / this star's flux, or
        `None` when either flux is unknown).
    """
    windows: list[dict[str, Any]] = []
    # A frame can hold hundreds of neighbors and almost all of them lie far
    # across the line. One pass over every position sets those aside; only
    # the few near the line are measured one by one below. The pass leaves a
    # little room (a millionth of a pixel) so that rounding can never set
    # aside a neighbor the exact measurement below would keep.
    located_neighbors: list[tuple[Any, tuple[float, float]]] = []
    for neighbor in neighbor_stars:
        _, neighbor_pos = _star_pixel_position(neighbor)
        if neighbor_pos[0] is None or neighbor_pos[1] is None:
            continue
        located_neighbors.append((neighbor, (float(neighbor_pos[0]), float(neighbor_pos[1]))))
    if not located_neighbors:
        return windows
    offsets = np.array([pos for _, pos in located_neighbors]) - np.asarray(star_pos, dtype=float)
    along_axis = offsets @ dispersion_vector
    off_axis = np.linalg.norm(offsets - along_axis[:, None] * dispersion_vector, axis=1)
    # `not (off > limit)` rather than `off <= limit`, so a position that is
    # not a number is kept for the exact measurement, as it always was.
    near_the_line = ~(off_axis > perpendicular_tolerance_px + 1e-6)
    for index in np.flatnonzero(near_the_line):
        neighbor, neighbor_pos = located_neighbors[int(index)]
        along_trail, off_trail = _project_onto_dispersion_axis(neighbor_pos, star_pos, dispersion_vector)
        if off_trail > perpendicular_tolerance_px:
            continue
        neighbor_flux = _star_brightness_for_comparison(neighbor)
        flux_ratio = neighbor_flux / star_flux if neighbor_flux is not None and star_flux else None
        second_order_window = _neighbor_second_order_window(
            along_trail, flux_ratio, offset_px, length_px, instrument
        )
        if second_order_window is not None:
            windows.append(second_order_window)
        negative_order_window = _neighbor_negative_order_window(
            along_trail, flux_ratio, offset_px, length_px, instrument
        )
        if negative_order_window is not None:
            windows.append(negative_order_window)
        if not (offset_px <= along_trail <= offset_px + length_px):
            continue
        low_wavelength_nm = instrument.wavelength_at_pixel_offset(along_trail - perpendicular_tolerance_px)
        high_wavelength_nm = instrument.wavelength_at_pixel_offset(along_trail + perpendicular_tolerance_px)
        windows.append({
            "wavelength_low_angstrom": min(low_wavelength_nm, high_wavelength_nm) * 10.0,
            "wavelength_high_angstrom": max(low_wavelength_nm, high_wavelength_nm) * 10.0,
            "neighbor_flux_ratio": flux_ratio,
        })
    return windows


def _drop_spurious_trail_detections(
    stars: list[Any],
    dispersion_vector: np.ndarray,
    offset_px: float,
    length_px: float,
    perpendicular_tolerance_px: float,
    maximum_sharpness: float | None = None,
) -> list[Any]:
    """Drop candidates that are just a bright point in a brighter star's trail.

    `stars` is checked brightest-first (its natural detection order), so a
    candidate is only ever compared against stars already accepted as
    real -- never against another candidate still waiting to be judged
    itself. A candidate is dropped only when both things are true: it
    isn't compact enough to trust as a real point source (see
    `TRAIL_CONTAMINATION_MAXIMUM_SHARPNESS`), and it sits inside an
    already-accepted star's own dispersed trail. Either fact alone is not
    enough -- a real, faint star can legitimately be less sharp than a
    bright one, and a real close binary companion (Albireo's, for
    instance) can legitimately sit inside its primary's trail region.

    Parameters
    ----------
    stars : `list`
        Candidate stars, brightest first.
    dispersion_vector : `numpy.ndarray`
        Unit vector `(x, y)` pointing along the grating's dispersion axis.
    offset_px : `float`
        How far a star's own trail starts from its position --
        `instrument.zero_order_offset_px`.
    length_px : `float`
        How long a trail runs from that start --
        `instrument.expected_length_px`.
    perpendicular_tolerance_px : `float`
        How far to each side of the trail's centre line still counts as
        part of it -- `config.extraction_radius`.
    maximum_sharpness : `float`, optional
        The sharpness floor below which a detection is treated as
        possibly spurious.

    Returns
    -------
    kept_stars : `list`
        `stars`, with spurious trail detections removed.
    """
    if maximum_sharpness is None:
        maximum_sharpness = resolve(TRAIL_CONTAMINATION_MAXIMUM_SHARPNESS).value
    kept: list[Any] = []
    kept_positions: list[tuple[float, float]] = []
    for star in stars:
        _, pos = _star_pixel_position(star)
        sharpness = _star_sharpness(star)
        if (
            pos[0] is not None
            and pos[1] is not None
            and sharpness is not None
            and sharpness < maximum_sharpness
            and any(
                _is_inside_dispersion_trail(
                    (float(pos[0]), float(pos[1])),
                    owner_pos,
                    dispersion_vector,
                    offset_px,
                    length_px,
                    perpendicular_tolerance_px,
                )
                for owner_pos in kept_positions
            )
        ):
            logger.info(
                "Dropping candidate star at (%.1f, %.1f): sharpness %.3f is below the real-star floor "
                "(%.2f) and it sits inside an already-accepted star's own dispersed trail -- likely a "
                "bright point on that trail, not a separate star.",
                pos[0],
                pos[1],
                sharpness,
                maximum_sharpness,
            )
            continue
        kept.append(star)
        if pos[0] is not None and pos[1] is not None:
            kept_positions.append((float(pos[0]), float(pos[1])))
    return kept


def keep_usable_samples(
    wavelengths_nm: np.ndarray,
    intensities: np.ndarray,
    minimum_wavelength_nm: float,
    maximum_wavelength_nm: float,
) -> np.ndarray:
    """Find which samples of an extracted spectrum hold real measurements.

    A sample is not usable when the spectrum trail ran off the edge of the
    picture there (the extractor marks those samples as NaN, "not a
    number"), or when its wavelength is outside the range the camera can
    actually see. Treating such samples as zero brightness would make the
    star look like it goes dark, which is not what was measured.

    Parameters
    ----------
    wavelengths_nm : `np.ndarray`
        The wavelength of each sample, in nanometers.
    intensities : `np.ndarray`
        The brightness of each sample, NaN where nothing was measured.
    minimum_wavelength_nm : `float`
        The shortest wavelength the camera can see, in nanometers.
    maximum_wavelength_nm : `float`
        The longest wavelength the camera can see, in nanometers.

    Returns
    -------
    usable : `np.ndarray`
        A boolean array, `True` for each sample worth keeping.
    """
    return (
        np.isfinite(wavelengths_nm)
        & np.isfinite(intensities)
        & (wavelengths_nm >= minimum_wavelength_nm)
        & (wavelengths_nm <= maximum_wavelength_nm)
    )


def count_trail_samples_on_frame(
    position: tuple[float, float],
    dispersion_vector: np.ndarray,
    zero_order_offset_px: float,
    expected_length_px: float,
    dispersion_offset_px: tuple[float, float],
    image_shape: tuple[int, int],
) -> int:
    """Count how many samples of a star's trail fall on the image.

    This repeats the on-image test of the line extraction
    (`SpectrumExtractor.extract_line`): the trail starts
    `zero_order_offset_px` from the star along the dispersion direction,
    takes one sample per pixel for `expected_length_px` pixels, and a sample
    counts when its position, cut down to whole pixels, is on the image. A
    star with a count of zero would fail with "No part of the spectrum trail
    is on the image", so it can be skipped before any work is done on it.

    Parameters
    ----------
    position : `tuple` [`float`, `float`]
        Where the star is, as ``(x, y)``.
    dispersion_vector : `numpy.ndarray`
        Unit vector ``(x, y)`` along the dispersion direction.
    zero_order_offset_px : `float`
        How far the trail starts from the star, in pixels.
    expected_length_px : `float`
        How long the trail runs, in pixels.
    dispersion_offset_px : `tuple` [`float`, `float`]
        The fine-tuning shift ``(x, y)`` that the extraction adds to the star's
        position (``dispersion_offset_x`` and ``dispersion_offset_y`` in the
        configuration).
    image_shape : `tuple` [`int`, `int`]
        The image's ``(height, width)``.

    Returns
    -------
    sample_count : `int`
        The number of trail samples on the image, 0 when none are.
    """
    height, width = image_shape
    start_x = position[0] + dispersion_offset_px[0] + zero_order_offset_px * dispersion_vector[0]
    start_y = position[1] + dispersion_offset_px[1] + zero_order_offset_px * dispersion_vector[1]
    steps = np.arange(int(expected_length_px), dtype=float)
    # `np.trunc` cuts toward zero, the same as the `int()` the extractor uses.
    whole_x = np.trunc(start_x + steps * dispersion_vector[0])
    whole_y = np.trunc(start_y + steps * dispersion_vector[1])
    on_image = (whole_x >= 0) & (whole_x < width) & (whole_y >= 0) & (whole_y < height)
    return int(on_image.sum())


@dataclass(frozen=True)
class SpectrumStarSelection:
    """Which candidate stars a run extracts, and which it left out.

    Attributes
    ----------
    stars : `list`
        The stars to extract, in the candidates' order (brightest first). It
        holds every star that gets a spectrum and every neighbor-only star.
    neighbor_only_stars : `list`
        The stars in `stars` that are extracted only so that their light can
        be taken out of their neighbors' spectra. One with a sky position and
        a strong enough spectrum is kept after all (see
        `SpectroscopyPipeline._keep_strong_unidentified_star`); the others are
        not returned as results.
    skipped_no_trail_count : `int`
        How many candidates had no part of their trail on the image.
    skipped_unidentified_count : `int`
        How many candidates had no catalog identity (and so would be dropped
        when the run is saved). Counted whether or not the star was kept as a
        neighbor.
    """

    stars: list[Any]
    neighbor_only_stars: list[Any]
    skipped_no_trail_count: int
    skipped_unidentified_count: int


# Where `_is_below_feature_limit` leaves the steps it already ran, so
# `_build_spectrum_record` does not repeat them.
_CORRECTED_SPECTRUM_KEY = "_corrected_spectrum"
# Where the parent leaves a star's refraction correction for a worker that
# corrects and analyzes the spectrum (see `_StarAnalysisJob`).
_REFRACTION_KEY = "_refraction_correction"
# Where a result keeps its stack tilt and air-band correction (layers 2 and 3
# of `pre_processing.equipment_correction`) until the spectrum is built.
_STACK_CORRECTION_KEY = "_stack_correction"


@dataclass(frozen=True)
class _CorrectedSpectrum:
    """One spectrum after the refraction, zero-point and efficiency steps.

    Attributes
    ----------
    rectangle : `list`
        The overlay rectangle of the extraction box.
    dispersion_angle : `float`
        The total rotated dispersion angle.
    differential_refraction : `DifferentialRefraction`
        The refraction shift that was removed.
    zero_point : `WavelengthZeroPoint`
        The wavelength zero point that was removed.
    corrected_wavelengths : `numpy.ndarray`
        The wavelengths in Angstroms after both shifts.
    quantum_efficiency_corrected_intensities : `list` or `None`
        The brightness after the quantum-efficiency correction, `None` when
        the camera has no curve.
    """

    rectangle: Any
    dispersion_angle: float
    differential_refraction: Any
    zero_point: Any
    corrected_wavelengths: np.ndarray
    quantum_efficiency_corrected_intensities: list[float] | None


@dataclass(frozen=True)
class _SpectrumParts:
    """What `SpectroscopyPipeline._compute_spectrum_parts` computes for a star.

    It is the computing part of a spectrum record: the corrections, the
    analysis and the catalog comparison. It reads no catalog service, so a
    worker process can make it; `SpectroscopyPipeline._build_spectrum_record`
    builds the record from it.

    Attributes
    ----------
    corrected : `_CorrectedSpectrum`
        The spectrum after the refraction, zero-point and efficiency steps.
    response_corrected_errors : `numpy.ndarray` or `None`
        The 1-sigma error of each response-corrected sample.
    measured_line_spread : `Any`
        This spectrum's own line spread (see `measure_line_spread`).
    analysis : `SpectrumAnalysis`
        The result of `analyze_spectrum`.
    catalog_comparison : `Any`
        The comparison of the measured type and color with the catalog's.
    input_quality : `Any`
        The input-quality assessment (`assess_input_quality`).
    noise_summary : `Any`
        The signal-to-noise summary, or `None` without errors.
    second_order_blue_to_red_ratio : `list` [`float`]
        The second-order blue-to-red ratio at each sample.
    """

    corrected: _CorrectedSpectrum
    response_corrected_errors: np.ndarray | None
    measured_line_spread: Any
    analysis: Any
    catalog_comparison: Any
    input_quality: Any
    noise_summary: Any
    second_order_blue_to_red_ratio: list[float]


# The `neighbor_wing_status` of a star stored with no catalog identity. Such a
# star is read as a neighbor only, so neighbors' light is neither looked for
# (no neighbor-share estimate is made) nor removed from its spectrum.
_NEIGHBORS_NOT_CHECKED_STATUS = "skipped: read as a neighbor only; neighbors' light not checked or removed"


def _image_airmass(
    image: Any,
    site: ObservatorySite | None,
    frame_headers: Sequence[Mapping[str, Any]] = (),
    frame_weights: Sequence[float] = (),
) -> float | None:
    """Give the airmass of the stack a spectrum was read from.

    Each frame's airmass comes from `frame_airmass` (its sky position, the
    middle of its exposure and the site, with the header's own numbers as the
    fallback). The stack's airmass is the mean of those, weighted by the
    weight each frame had in the stack. When the frames are not given, the
    stack's own header is read the same way. When no weights are given the
    frames count equally.

    Parameters
    ----------
    image : `AstrometricsImage`
        The stack the spectrum was extracted from.
    site : `ObservatorySite`, optional
        The configured observatory site, used when a header gives none.
    frame_headers : `Sequence` [`Mapping`], optional
        The header of each frame in the stack.
    frame_weights : `Sequence` [`float`], optional
        The weight of each of those frames in the stack, in the same order.
        Empty means equal weights.

    Returns
    -------
    airmass : `float` or `None`
        The airmass, or `None` when none is known, which skips the
        extinction correction.
    """
    if frame_headers:
        airmasses = []
        for header in frame_headers:
            frame_result = frame_airmass(header, site)
            airmasses.append(frame_result.airmass if frame_result is not None else None)
        weights = list(frame_weights) if frame_weights else [1.0] * len(airmasses)
        return stack_airmass(airmasses, weights)
    header = getattr(image, "header", None)
    if header is None:
        return None
    stack_result = frame_airmass(header, site)
    return stack_result.airmass if stack_result is not None else None


# The files of a pooled extraction run, in its scratch folder (see
# `SpectroscopyPipeline._extract_stars`).
# The bases `record_measured_spectral_bases` records from a call's spectra.
_SPECTRAL_RUN_BASES = (
    RunBasis.TRAIL_WIDTH_PX,
    RunBasis.DISPERSION_ANGSTROM_PER_PX,
    RunBasis.SPECTRAL_RESOLUTION_ANGSTROM,
)

_EXTRACTION_IMAGE_FILE = "image.npy"
_EXTRACTION_INPUTS_FILE = "inputs.pkl"
# The inputs file of a pooled analysis (see
# `SpectroscopyPipeline._analyze_stars_in_pool`).
_ANALYSIS_INPUTS_FILE = "analysis_inputs.pkl"


def _noise_assumptions(noise_model: PixelNoiseModel | None) -> str:
    """Say in words which camera numbers behind the error bars were assumed.

    Parameters
    ----------
    noise_model : `PixelNoiseModel` or `None`
        The camera noise the error bars used.

    Returns
    -------
    assumptions : `str`
        The assumptions joined by semicolons, or an empty string when none
        was made (or there are no error bars).
    """
    if noise_model is None:
        return ""
    assumed = []
    if noise_model.gain_is_assumed:
        assumed.append("gain assumed to be 1 electron per ADU")
    if noise_model.read_noise_is_assumed:
        assumed.append("read noise assumed to be zero")
    if noise_model.frames_are_assumed:
        assumed.append("one frame assumed in the stack")
    return "; ".join(assumed)


@dataclass(frozen=True)
class _StarExtractionJob:
    """Where one star is read, and with which aperture.

    Attributes
    ----------
    position : `tuple` [`float`, `float`]
        The star's zero order, `(x, y)`.
    extraction_radius : `int`
        This star's aperture radius, in pixels.
    reject_narrow_contaminants : `bool` or `None`
        The star's own setting for rejecting narrow contaminants, or `None`
        to use the configured one.
    """

    position: tuple[float, float]
    extraction_radius: int
    reject_narrow_contaminants: bool | None


@dataclass(frozen=True)
class _StarExtractionRun:
    """Everything a worker needs to read the stars of one run.

    It is written once to the run's scratch folder and read once by each
    worker. The image itself is written next to it.

    Attributes
    ----------
    config : `SpectroscopyConfig`
        The camera and grating settings, with the dispersion angle the run
        resolved.
    noise_model : `PixelNoiseModel`
        The camera noise of the image.
    saturation_is_normalised : `bool`
        Whether the image is a normalised stack.
    saturation_ceiling : `float` or `None`
        The stack's saturation plateau ceiling, if it has one.
    run_bases : `dict` [`RunBasis`, `float`]
        The bases the run had measured when the stars were handed out.
    jobs : `list` [`_StarExtractionJob`]
        The stars, in the order of the run.
    sky_mask : `NeighborTrails` or `None`
        The bright neighbors kept out of every star's sky bands.
    """

    config: SpectroscopyConfig
    noise_model: PixelNoiseModel
    saturation_is_normalised: bool
    saturation_ceiling: float | None
    run_bases: dict[RunBasis, float]
    jobs: list[_StarExtractionJob]
    sky_mask: NeighborTrails | None = None


# What a worker process keeps between stars: the pipeline it built, the
# image it read and the run's inputs, for the run folder it was started for.
_EXTRACTION_WORKER_STATE: dict[str, tuple[SpectroscopyPipeline, Any, _StarExtractionRun]] = {}


def _extraction_worker_state(run_directory: str) -> tuple[SpectroscopyPipeline, Any, _StarExtractionRun]:
    """Give a worker its pipeline, image and inputs, reading them once.

    Parameters
    ----------
    run_directory : `str`
        The run's scratch folder (see `SpectroscopyPipeline._extract_stars`).

    Returns
    -------
    pipeline, image, run_inputs : `tuple`
        A pipeline built from the run's configuration, a stand-in for the
        image that offers its pixels (the only part a reading uses), and the
        run's inputs. The camera noise and the saturation levels of the
        run are set on the pipeline, so they are not found again.
    """
    if run_directory not in _EXTRACTION_WORKER_STATE:
        with open(os.path.join(run_directory, _EXTRACTION_INPUTS_FILE), "rb") as inputs_file:
            run_inputs = pickle.load(inputs_file)  # ruff: ignore[suspicious-pickle-usage] -- written by the parent
        image = SimpleNamespace(data=np.load(os.path.join(run_directory, _EXTRACTION_IMAGE_FILE)))
        # A worker only reads spectra (`_process_single_star`). The Gaia XP
        # check and the reddening lookup run in the parent process, which
        # holds the caller's drivers, so a worker needs none and sends no
        # network request.
        pipeline = SpectroscopyPipeline(config=run_inputs.config, drivers=None)
        pipeline._noise_model_cache = (image, run_inputs.noise_model)
        pipeline._saturation_levels_cache = (
            image,
            run_inputs.saturation_is_normalised,
            run_inputs.saturation_ceiling,
        )
        _EXTRACTION_WORKER_STATE.clear()
        _EXTRACTION_WORKER_STATE[run_directory] = (pipeline, image, run_inputs)
    return _EXTRACTION_WORKER_STATE[run_directory]


def _read_star_in_worker(item_id: str, run_directory: str) -> dict[str, Any]:
    """Read one star of a pooled run, in a worker process.

    It runs in the worker the same code as a run in one process
    (`SpectroscopyPipeline._process_single_star`), in a parameter context for
    the run's equipment that holds the bases the run had measured.

    Parameters
    ----------
    item_id : `str`
        The index of the star in the run's jobs, as text.
    run_directory : `str`
        The run's scratch folder.

    Returns
    -------
    outcome : `dict`
        ``status`` is ``"success"`` with the extraction ``result``, or
        ``"skipped"`` with the ``error`` message when the star has no usable
        spectrum. ``notices`` lists the default-value notices the reading
        recorded, so the parent run can record them too.
    """
    pipeline, image, run_inputs = _extraction_worker_state(run_directory)
    job = run_inputs.jobs[int(item_id)]
    with worker_item_parameter_context() as context:
        if context is not None:
            context.bases.update(run_inputs.run_bases)
        try:
            # The tuned values are read once for the star, not at every step.
            with hold_parameter_values():
                result = pipeline._process_single_star(
                    image,
                    job.position,
                    auto_detect_angle=False,
                    extraction_radius=job.extraction_radius,
                    reject_narrow_contaminants=job.reject_narrow_contaminants,
                    sky_mask=run_inputs.sky_mask,
                )
        except ProcessingError as error:
            return {
                "status": "skipped",
                "error": str(error),
                "notices": list(context.notices) if context is not None else [],
            }
        return {
            "status": "success",
            "result": result,
            "notices": list(context.notices) if context is not None else [],
        }


@dataclass(frozen=True)
class _StarAnalysisJob:
    """One star whose spectrum a worker corrects and analyzes.

    Attributes
    ----------
    star : `SpectralPlacement`
        The star's dot.
    result : `dict`
        A copy of the star's extraction result, after the neighbor-wing
        step, with the refraction correction the parent made under
        `_REFRACTION_KEY` (the sky map it reads stays in the parent).
    applies_feature_limit : `bool`
        Whether the signal-to-noise limit is checked first
        (`SpectroscopyPipeline._is_below_feature_limit`). A star read only
        as a neighbor is analyzed without it.
    catalog_spectral_type : `str` or `None`
        The star's catalog type, compared with the measured one only.
    catalog_b_minus_v : `float` or `None`
        The star's catalog color, compared with the measured one only.
    """

    star: Any
    result: dict[str, Any]
    applies_feature_limit: bool
    catalog_spectral_type: str | None
    catalog_b_minus_v: float | None


@dataclass(frozen=True)
class _StarAnalysisRun:
    """Everything a worker needs to analyze the spectra of one run.

    The pipeline's settings are copied from the parent's pipeline, so a
    worker computes with exactly the values the parent would.

    Attributes
    ----------
    config : `SpectroscopyConfig`
        The camera and grating settings, with the run's dispersion angle.
    observatory_site : `ObservatorySite` or `None`
        Where the observatory is, for the refraction correction.
    atmospheric_conditions : `AtmosphericConditions` or `None`
        The air's pressure, temperature and humidity.
    use_measured_line_spread : `bool`
        Whether the classifier uses each spectrum's own line spread.
    quantum_efficiency_curve : `QuantumEfficiencyCurve` or `None`
        The camera's sensitivity curve.
    instrument_response : `InstrumentResponse` or `None`
        The stored instrument response.
    detection_limits : `DetectionLimits` or `None`
        The setup's measured "detected" and "possible" significances.
    line_spread_profile : `ResolutionProfile` or `None`
        The camera's stored line spread.
    drops_faint_spectra : `bool`
        Whether a spectrum below the feature-analysis limit is dropped.
    target_star_ids : `frozenset` [`str`]
        The stack's target stars, never dropped.
    extended_radii : `dict` [`str`, `int`]
        The extended objects of the run, never dropped.
    airmass : `float` or `None`
        The stack's airmass (`SpectroscopyPipeline._target_airmass`).
    run_bases : `dict` [`RunBasis`, `float`]
        The bases the run measured from its spectra.
    jobs : `list` [`_StarAnalysisJob`]
        The stars, in the order of the run.
    """

    config: SpectroscopyConfig
    observatory_site: ObservatorySite | None
    atmospheric_conditions: Any
    use_measured_line_spread: bool
    quantum_efficiency_curve: Any
    instrument_response: Any
    detection_limits: Any
    line_spread_profile: Any
    drops_faint_spectra: bool
    target_star_ids: frozenset[str]
    extended_radii: dict[str, int]
    airmass: float | None
    run_bases: dict[RunBasis, float]
    jobs: list[_StarAnalysisJob]


# What a worker process keeps between the stars of an analysis: the pipeline
# it built, a stand-in for the image and the run's inputs.
_ANALYSIS_WORKER_STATE: dict[str, tuple[SpectroscopyPipeline, Any, _StarAnalysisRun]] = {}


def _analysis_worker_state(run_directory: str) -> tuple[SpectroscopyPipeline, Any, _StarAnalysisRun]:
    """Give a worker its pipeline, image stand-in and analysis inputs.

    Parameters
    ----------
    run_directory : `str`
        The analysis's scratch folder (see
        `SpectroscopyPipeline._analyze_stars_in_pool`).

    Returns
    -------
    pipeline, image, run_inputs : `tuple`
        A pipeline with the parent's settings, a stand-in for the image (the
        analysis reads only its airmass, given here) and the inputs.
    """
    if run_directory not in _ANALYSIS_WORKER_STATE:
        with open(os.path.join(run_directory, _ANALYSIS_INPUTS_FILE), "rb") as inputs_file:
            run_inputs = pickle.load(inputs_file)  # ruff: ignore[suspicious-pickle-usage] -- written by the parent
        image = SimpleNamespace()
        pipeline = SpectroscopyPipeline(
            config=run_inputs.config,
            drivers=None,
            observatory_site=run_inputs.observatory_site,
            atmospheric_conditions=run_inputs.atmospheric_conditions,
            use_measured_line_spread=run_inputs.use_measured_line_spread,
        )
        pipeline.quantum_efficiency_curve = run_inputs.quantum_efficiency_curve
        pipeline.instrument_response = run_inputs.instrument_response
        pipeline.detection_limits = run_inputs.detection_limits
        pipeline.line_spread_profile = run_inputs.line_spread_profile
        pipeline.drops_faint_spectra = run_inputs.drops_faint_spectra
        pipeline.target_star_ids = run_inputs.target_star_ids
        pipeline._extended_radii = dict(run_inputs.extended_radii)
        pipeline._airmass_cache = (image, run_inputs.airmass)
        # The extraction's image is not needed any more.
        _EXTRACTION_WORKER_STATE.clear()
        _ANALYSIS_WORKER_STATE.clear()
        _ANALYSIS_WORKER_STATE[run_directory] = (pipeline, image, run_inputs)
    return _ANALYSIS_WORKER_STATE[run_directory]


def _correct_star_in_worker(item_id: str, run_directory: str) -> dict[str, Any]:
    """Correct one star's wavelengths, in a worker process (the first pass).

    It makes the signal-to-noise check and the wavelength corrections
    (`SpectroscopyPipeline._correct_wavelengths_and_efficiency`), which hold
    the star's own zero point. The analysis waits until the parent has given
    each star whose own zero point was refused the shift of its neighbors (see
    `SpectroscopyPipeline._apply_neighbor_zero_points`).

    Parameters
    ----------
    item_id : `str`
        The index of the star in the run's jobs, as text.
    run_directory : `str`
        The analysis's scratch folder.

    Returns
    -------
    outcome : `dict`
        ``status`` is ``"success"``. ``corrected`` holds the star's
        `_CorrectedSpectrum`, or `None` when its spectrum is below the
        feature-analysis limit. ``signal_to_noise`` is the value that check
        read (`None` when it made none). ``notices`` lists the default-value
        notices recorded.
    """
    pipeline, image, run_inputs = _analysis_worker_state(run_directory)
    job = run_inputs.jobs[int(item_id)]
    with worker_item_parameter_context() as context:
        if context is not None:
            context.bases.update(run_inputs.run_bases)
        corrected = None
        is_below_limit, signal_to_noise = (
            pipeline._check_feature_limit(job.star, job.result, image)
            if job.applies_feature_limit
            else (False, None)
        )
        if not is_below_limit:
            corrected = job.result.pop(_CORRECTED_SPECTRUM_KEY, None)
            if corrected is None:
                corrected = pipeline._correct_wavelengths_and_efficiency(job.result, image)
        return {
            "status": "success",
            "corrected": corrected,
            "signal_to_noise": signal_to_noise,
            "notices": list(context.notices) if context is not None else [],
        }


def _analyze_star_in_worker(item_id: str, run_directory: str) -> dict[str, Any]:
    """Correct and analyze one star's spectrum, in a worker process.

    It runs the same code as a run in one process: the signal-to-noise check
    (`SpectroscopyPipeline._is_below_feature_limit`), then the corrections
    and the analysis (`SpectroscopyPipeline._compute_spectrum_parts`), in a
    parameter context for the run's equipment that holds the bases the run
    measured. Catalog lookups and saving stay in the parent process.

    Parameters
    ----------
    item_id : `str`
        The index of the star in the run's jobs, as text.
    run_directory : `str`
        The analysis's scratch folder.

    Returns
    -------
    outcome : `dict`
        ``status`` is ``"success"``. ``parts`` holds the computed
        `_SpectrumParts`, or `None` when the spectrum is below the
        feature-analysis limit. ``notices`` lists the default-value notices
        recorded, so the parent run can record them too.
    """
    pipeline, image, run_inputs = _analysis_worker_state(run_directory)
    job = run_inputs.jobs[int(item_id)]
    with worker_item_parameter_context() as context:
        if context is not None:
            context.bases.update(run_inputs.run_bases)
        parts = None
        if not (job.applies_feature_limit and pipeline._is_below_feature_limit(job.star, job.result, image)):
            corrected = job.result.pop(_CORRECTED_SPECTRUM_KEY, None)
            if corrected is None:
                corrected = pipeline._correct_wavelengths_and_efficiency(job.result, image)
            parts = pipeline._compute_spectrum_parts(
                job.result, image, corrected, job.catalog_spectral_type, job.catalog_b_minus_v
            )
        return {
            "status": "success",
            "parts": parts,
            "notices": list(context.notices) if context is not None else [],
        }


@dataclass(frozen=True)
class SpectrumSource:
    """Which stack and job the spectra of a run belong to.

    Attributes
    ----------
    target_id : `str`
        The target whose stack was read.
    configuration_id : `str`
        The telescope and camera setup that took the frames.
    filter : `str`
        The filter in the light path (the grating), or an empty string.
    job_id : `str`
        The job that made the spectra.
    """

    target_id: str
    configuration_id: str
    filter: str
    job_id: str


class SpectroscopyPipeline:
    """The master controller for processing spectra.

    Attributes
    ----------
    config : `SpectroscopyConfig`
        The camera settings.
    instrument : `SpectroscopyInstrument`
        The math model of the camera.
    extractor : `SpectrumExtractor`
        The tool that reads brightness from the image.
    calibrator : `SpectrumCalibrator`
        The tool that turns pixel numbers into colors.
    observatory_site : `ObservatorySite` or `None`
        Where the observatory is. Without it, the refraction correction
        is not computed.
    atmospheric_conditions : `AtmosphericConditions` or `None`
        The air's pressure, temperature and humidity. `None` means the
        standard atmosphere at the site's elevation.
    reddening_driver : `ReddeningDriver`
        The catalog that gives a star's interstellar reddening, used to
        remove the reddening from a spectrum before it is classified.
    """

    def __init__(
        self,
        config: SpectroscopyConfig | None = None,
        drivers: Drivers | None = None,
        *,
        observatory_site: ObservatorySite | None = None,
        atmospheric_conditions: AtmosphericConditions | None = None,
        use_measured_line_spread: bool = False,
        camera_name: str | None = None,
    ) -> None:
        """Set up the master controller.

        Parameters
        ----------
        config : `SpectroscopyConfig`, optional
            The camera settings to use. If you leave this blank, they are
            loaded from the configuration for `camera_name`.
        drivers : `Drivers`, optional
            The outside services to use. Only its Gaia XP driver is used here,
            to check each spectrum against the star's Gaia XP spectrum, and
            its reddening source, to remove a star's catalog reddening before
            it is classified. A Gaia XP driver left out is the built-in one,
            built the first time a star with a known Gaia id needs it. A
            reddening source left out is the built-in one (Gaia DR3).
        observatory_site : `ObservatorySite`, optional
            Where the observatory is, for the atmospheric refraction
            correction. When `config` is left blank and this is too, it is
            read from the loaded configuration. Otherwise, with no site,
            the correction is not computed.
        atmospheric_conditions : `AtmosphericConditions`, optional
            The air's pressure, temperature and humidity. When left blank
            and the configuration is loaded here, they are read from the
            ``[Observatory.Location]`` section. Otherwise the standard
            atmosphere at the site's elevation is used.
        use_measured_line_spread : `bool`, optional
            Whether the classifier blurs its reference spectra with this
            spectrum's own measured line spread (see
            `pre_processing.measured_line_spread`) instead of the camera's
            stored line-spread profile. Default `False`. It applies only to
            a spectrum whose trail width gave a measured profile; any other
            spectrum keeps the stored profile. The instrument response was
            fitted with the stored profile and is not changed, so switching
            this on makes the classification blur and the response
            disagree. Do not switch it on until it has been checked on real
            spectra (see "Measured line spread" in the spectroscopy
            pre_processing README).
        camera_name : `str`, optional
            The camera of the image being analyzed, used when `config` is
            left blank. Left out too, the default observatory
            configuration's camera is used.
        """
        self.use_measured_line_spread = use_measured_line_spread
        if config is None:
            from astrometricslib.foundation.config import get_configuration
            from astrometricslib.utilities import ConfigLoader

            app_config = get_configuration()
            config = ConfigLoader.load_spectroscopy_config(app_config=app_config, camera_name=camera_name)
            if observatory_site is None:
                observatory_site = app_config.get_observatory_site()
                if observatory_site is not None and atmospheric_conditions is None:
                    atmospheric_conditions = load_atmospheric_conditions(
                        app_config, observatory_site.elevation_m
                    )
        self.config = config
        self.observatory_site = observatory_site
        self.atmospheric_conditions = atmospheric_conditions
        # The sky map `process` was given for this run
        # (see `_refraction_sky_map`).
        self._sky_map: Any | None = None
        # The catalog that gives each star's reddening. Built here but asked
        # only for a star that carries a Gaia DR3 id (see `star_reddening`).
        self.reddening_driver = (drivers or Drivers()).reddening_or_default()
        # What we know about this camera model (for example, the value at
        # which its pixels count as saturated), looked up once here.
        self.camera_profile = resolve_camera_profile(config.camera.name)
        self.quantum_efficiency_curve = (
            curve_from_profile_record(self.camera_profile.quantum_efficiency)
            if self.camera_profile.quantum_efficiency is not None
            else None
        )
        # The stored correction for this setup's grating and sensor, or
        # `None` when none has been derived. Read once here, not per star.
        self.instrument_response = load_instrument_response(config.camera.name)
        # The setup's measured "detected" and "possible" significances for the
        # absorption-line test, or `None` for the fixed defaults. The runner
        # sets it with the response (see `runner._choose_equipment_response`).
        self.detection_limits: DetectionLimits | None = None
        self.line_spread_profile = load_line_spread_profile(config.camera.name)
        # The stored blur of this camera's streaks, measured on an isolated
        # bright star, or `None` when none has been derived. It gives the
        # neighbor-share estimate, and the correction too when that is on
        # (`config.subtract_neighbor_wings` and
        # `neighbor_wing_correction.NEIGHBOR_WING_CORRECTION_IS_ON`).
        self.cross_trail_blur: StoredCrossTrailBlur | None = load_cross_trail_blur(config.camera.name)
        self.instrument = SpectroscopyInstrument(config)
        # The extractor also does the sky background subtraction stage:
        # each brightness reading has the night-sky glow (measured in strips
        # beside the streak) taken out of it, so everything after this point
        # in the pipeline sees the star's light only.
        self.extractor = SpectrumExtractor(
            radius=config.extraction_radius,
            subtract_sky_background=config.subtract_sky_background,
            reject_narrow_contaminants=config.reject_narrow_contaminants,
        )
        self.calibrator = SpectrumCalibrator(self.instrument)
        self._drivers = drivers or Drivers()
        self._gaia_xp_driver: GaiaXpDriver | None = None
        # The worker processes that read and analyze the stars, when a run
        # uses them (see `start_worker_pool`).
        self._worker_pool: WorkerPool | None = None
        # How many stars the latest run compared with Gaia XP from the cache.
        self._gaia_xp_cached_comparison_count = 0
        # The camera noise for the latest image, found once per image because
        # telling a stack from a raw frame scans every pixel. Holds the image
        # itself so a new image is never mistaken for the old one.
        self._noise_model_cache: tuple[Any, PixelNoiseModel] | None = None
        # What the zero-order saturation check needs from the whole image,
        # found once per image: whether it is a normalised stack, and the
        # stack's saturation plateau ceiling. Holds the image itself so a
        # new image is never mistaken for the old one.
        self._saturation_levels_cache: tuple[Any, bool, float | None] | None = None
        # Keeps track of how many stars were too bright (saturated) in the
        # center. We save this list so other parts of the program can check
        # the overall image quality later.
        self.last_run_zero_order_saturation_fractions: list[float] = []
        # The stars `process` was told are the stack's target; they are kept
        # even when their spectrum is below the feature-analysis limit.
        self.target_star_ids: frozenset[str] = frozenset()
        # Whether a spectrum below the feature-analysis limit is dropped. A
        # caller that must keep every chosen star's spectrum turns it off.
        self.drops_faint_spectra = True
        # The stack this run reads, named for the library. Every spectrum the
        # run builds carries it (its target, setup, filter and job), because
        # the library keeps one spectrum for each star and stack. `None`
        # leaves them empty, as a script that reads one frame does.
        self.spectrum_source: SpectrumSource | None = None
        # The star records of the latest run by id: the ones the caller passed
        # and the ones made for a dot with no record. A result is saved on
        # the record of its star.
        self._star_records: dict[str, StellarObject] = {}
        # The reading-box radius of each dot of the latest run whose trail was
        # measured as much wider than the other stars' (an extended object),
        # by star id. See `pre_processing.extended_trail`.
        self._extended_radii: dict[str, int] = {}
        # What the run-level checks read about each finished spectrum of the
        # latest run (see `SpectrumRunRecord`).
        self.last_run_records: list[SpectrumRunRecord] = []
        # What the latest run's equipment correction did that the user may
        # want to know: skipped layers and the A-star drift notice. Each is a
        # log level (``"info"`` or ``"warning"``) and a line; the runner logs
        # them in the job's log.
        self.last_run_notices: list[tuple[str, str]] = []
        # The two equipment-correction events a person must see (not only a
        # log line): why the recent A stars drift together, and what a
        # rebuild refused and kept the old version of. The runner reads them
        # for the run's quality notices.
        self.last_run_a_star_drift_reason: str | None = None
        self.last_run_equipment_rejection_reasons: list[str] = []
        # The A0 to A3 checks of the latest run, one dict for each spectrum
        # (see `_record_a_star_check`); the runner stores them in the library.
        self.last_run_a_star_checks: list[dict[str, Any]] = []
        # The header and stacking weight of each frame in that stack, in the
        # same order. They give the stack's airmass (`_image_airmass`). Left
        # empty, the stack's own header gives it; empty weights count the
        # frames equally.
        self.stack_frame_headers: Sequence[Mapping[str, Any]] = ()
        self.stack_frame_weights: Sequence[float] = ()
        # The stack airmass for the latest image. Holds the image itself so a
        # new image is never mistaken for the old one.
        self._airmass_cache: tuple[Any, float | None] | None = None
        # How many candidate stars the latest run left out before extraction,
        # how many spectra were dropped for a signal-to-noise below the
        # feature-analysis limit, and
        # how many stars had no Gaia XP comparison because the download failed
        # (always 0 while the Gaia XP download is turned off).
        # Read by the runner for the run's quality metrics.
        self.last_run_skipped_no_trail_count = 0
        self.last_run_skipped_unidentified_count = 0
        self.last_run_stored_unidentified_count = 0
        self.last_run_below_feature_limit_count = 0
        # The signal-to-noise each star of the latest worker pass was judged
        # by, by star index (for the log line of the stars dropped).
        self._pool_signal_to_noise: dict[int, float | None] = {}
        self.last_run_gaia_xp_download_failed_count = 0
        # How many stars had no catalog reddening because the Gaia lookup
        # failed. Read by the runner for the run's quality metrics.
        self.last_run_reddening_lookup_failed_count = 0

    def start_worker_pool(self) -> None:
        """Start the worker processes of a run now, before they are needed.

        A spawned worker takes seconds to start. A caller that has
        single-process work to do first (placing the stars) can start the
        pool before it, so the workers start meanwhile. `process` uses the
        pool for the star readings and the analysis, and the caller stops it
        with `close_worker_pool`. Nothing is started when the run would read
        its stars in this process (see `_extraction_worker_count`).
        """
        if self._worker_pool is not None:
            return
        worker_count = self._pool_worker_count()
        if worker_count > 1:
            self._worker_pool = self._new_worker_pool(worker_count)

    def close_worker_pool(self) -> None:
        """Stop the worker processes `start_worker_pool` started, if any."""
        if self._worker_pool is not None:
            self._worker_pool.close()
            self._worker_pool = None

    def _pool_worker_count(self) -> int:
        """Give how many worker processes a pooled run may use.

        Returns
        -------
        worker_count : `int`
            The configured number of workers per job, checked against this
            computer (`resolve_worker_counts`); 1 when the run must stay in
            this process (see `_extraction_worker_count`).
        """
        if current_parameter_context() is not None and current_equipment_key() is None:
            return 1
        return resolve_worker_counts("1", get_configuration().get_workers_per_job()).inner_worker_count

    def _new_worker_pool(self, worker_count: int) -> WorkerPool:
        """Start a pool of worker processes for this run's stars.

        Parameters
        ----------
        worker_count : `int`
            How many processes to start.

        Returns
        -------
        pool : `WorkerPool`
            The pool. Each worker imports this module as it starts.
        """
        return WorkerPool(
            worker_count,
            niceness=get_configuration().get_worker_niceness(),
            preload_modules=(__name__,),
        )

    @contextlib.contextmanager
    def _worker_pool_for_stars(self, star_count: int, auto_detect_angle: bool) -> Generator[None]:
        """Have a pool for the stars of one batch, started here if needed.

        The pool `start_worker_pool` started is used as it is. Otherwise,
        when the stars are read by workers, one pool is started for both the
        readings and the analysis and stopped at the end of the block.

        Parameters
        ----------
        star_count : `int`
            How many stars the batch reads.
        auto_detect_angle : `bool`
            Whether the camera tilt is measured for each star.

        Yields
        ------
        None
            The pool, if any, is in ``self._worker_pool``.
        """
        worker_count = self._extraction_worker_count(star_count, auto_detect_angle)
        if self._worker_pool is not None or worker_count <= 1:
            yield
            return
        self._worker_pool = self._new_worker_pool(worker_count)
        try:
            yield
        finally:
            self.close_worker_pool()

    def _target_airmass(self, image: Any) -> float | None:
        """Give the airmass of the stack being read, found once per image.

        Parameters
        ----------
        image : `AstrometricsImage`
            The stack being read.

        Returns
        -------
        airmass : `float` or `None`
            The airmass from `_image_airmass`, using this run's frame headers
            and weights when it was given them.
        """
        if self._airmass_cache is not None and self._airmass_cache[0] is image:
            return self._airmass_cache[1]
        airmass = _image_airmass(
            image, self.observatory_site, self.stack_frame_headers, self.stack_frame_weights
        )
        self._airmass_cache = (image, airmass)
        return airmass

    def _noise_model_for(self, image: Any) -> PixelNoiseModel:
        """Give the camera noise to use for the samples read from an image.

        Parameters
        ----------
        image : `AstrometricsImage`
            The frame being read.

        Returns
        -------
        model : `PixelNoiseModel`
            The model from `build_pixel_noise_model`, using the camera's
            profile and the image's header, with the noise it misses added
            from the image's empty sky (`add_empty_sky_noise`). The latest
            answer is kept, so the stars of one image share one model.
        """
        if self._noise_model_cache is not None and self._noise_model_cache[0] is image:
            return self._noise_model_cache[1]
        rejection_map = None
        map_path = find_rejection_map(getattr(image, "path", None))
        if map_path is not None:
            try:
                rejection_map = read_data(map_path)
            except FITS_READ_ERRORS:
                logger.warning(
                    "Could not read the rejection map %s; every pixel is taken to keep all frames.", map_path
                )
        model = build_pixel_noise_model(
            self.camera_profile, getattr(image, "header", None), image.data, rejection_map
        )
        model = add_empty_sky_noise(
            model, image.data, is_horizontal=self.config.dispersion_orientation == "horizontal"
        )
        self._noise_model_cache = (image, model)
        return model

    def process(
        self,
        image: AstrometricsImage,
        placements: list[SpectralPlacement],
        *,
        stars: Mapping[str, StellarObject] | None = None,
        limit: int | None = None,
        auto_detect_angle: bool = True,
        target_star_ids: Iterable[str] = (),
        sky_map: Any | None = None,
    ) -> list[StellarObject]:
        """Process all the stars we found in an image.

        Parameters
        ----------
        image : `AstrometricsImage`
            The spectral picture.
        placements : `list` [`SpectralPlacement`]
            The dots of the picture, brightest first (see
            `pre_processing.zero_order_placement`).
        stars : `~collections.abc.Mapping` [`str`, `StellarObject`], optional
            The library's records of the named stars, by id. A result is saved
            on the record of its star: its ``catalog`` gives the catalog
            type, color and Gaia number the checks read. A dot with no record
            gets a new one.
        limit : `int`, optional
            A cap on how many stars get a spectrum, counted after the stars
            with no trail on the image and the stars with no catalog identity
            are left out (see `select_stars_for_spectra`). Left at `None`
            (the default), every candidate that survived detection,
            `_drop_spurious_trail_detections` and those two filters is
            processed. A fixed count used to be the default here, which
            silently dropped real, fainter, already-identified stars once a
            field had more than that many detections; pass a number only to
            deliberately cap a run.
        auto_detect_angle : `bool`, optional
            Whether to try and figure out the exact tilt of the camera
            automatically (default is True).
        target_star_ids : `Iterable` [`str`], optional
            The ids of the stack's target star. A spectrum below
            `MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE` is dropped, except the
            target's, which is kept (flagged by its input quality).
        sky_map : `astropy.wcs.WCS`, optional
            A sky map (WCS) for this picture's pixels, used by the refraction
            correction when the picture's own header has none: the spectral
            stack's own plate solution, or the target's solved direct stack's
            solution moved onto this picture (see the spectroscopy runner).
            The picture's own sky map is always used first.

        Returns
        -------
        processed_stellar_objects : `list` [`StellarObject`]
            The stars that got a spectrum, each with the spectrum in its
            ``spectra``. The finished spectra of the run are also summarized
            in `last_run_records`.
        """
        self.target_star_ids = frozenset(target_star_ids)
        self._sky_map = sky_map
        self._star_records = dict(stars or {})
        self.last_run_records = []
        self.last_run_a_star_checks = []
        # A trail much wider than the other stars' marks an extended object (a
        # nebula or cluster). It is measured here, before any spectrum is read,
        # and it decides the reading box. No catalog object type is read.
        self._extended_radii = self._measure_extended_placements(image, placements)

        # Filter before slicing to `limit`: a spurious trail detection
        # sitting near the top of the brightness-sorted list would
        # otherwise take a slot a real, fainter star should have had.
        candidate_stars = _drop_spurious_trail_detections(
            placements,
            self.instrument.get_dispersion_vector(),
            self.instrument.zero_order_offset_px,
            self.instrument.expected_length_px,
            self.config.extraction_radius,
        )

        placed_star_positions = [
            (id(star), (float(position[0]), float(position[1])))
            for star in candidate_stars
            if (position := _star_pixel_position(star)[1])[0] is not None and position[1] is not None
        ]
        self._name_unidentified_stars_locally(candidate_stars)
        selection = self.select_stars_for_spectra(image, candidate_stars, limit)
        self.last_run_skipped_no_trail_count = selection.skipped_no_trail_count
        self.last_run_skipped_unidentified_count = selection.skipped_unidentified_count
        self.last_run_stored_unidentified_count = 0
        if selection.skipped_no_trail_count or selection.skipped_unidentified_count:
            logger.info(
                "Left out %d star(s) with no trail on the image and %d star(s) with no catalog identity "
                "before extraction; %d of the unidentified stars were kept only as neighbors.",
                selection.skipped_no_trail_count,
                selection.skipped_unidentified_count,
                len(selection.neighbor_only_stars),
            )
        if candidate_stars and len(selection.stars) == len(selection.neighbor_only_stars):
            logger.warning(
                "No star of this run has a catalog identity and a trail on the image, so only a strong "
                "spectrum with a known sky position can be saved."
            )
        results = self.process_image(
            image,
            target_stars=selection.stars,
            auto_detect_angle=auto_detect_angle,
            neighbor_only_stars=selection.neighbor_only_stars,
            placed_star_positions=placed_star_positions,
            placed_star_trail_signal_to_noise={
                id(star): float(star.trail_signal_to_noise)
                for star in candidate_stars
                if getattr(star, "trail_signal_to_noise", None) is not None
            },
            trail_width_px=self._typical_trail_width_px(image, candidate_stars),
        )
        self.last_run_skipped_unidentified_count -= self.last_run_stored_unidentified_count
        self.last_run_zero_order_saturation_fractions = [
            res["zero_order_saturated_pixel_fraction"]
            for res in results
            if "zero_order_saturated_pixel_fraction" in res
        ]
        return [self._star_with_spectrum(res, image) for res in results if "spectrum" in res]

    def _name_unidentified_stars_locally(self, placements: Sequence[Any]) -> None:
        """Give dots no catalog names the catalog data of the local files.

        A dot no catalog names may still be stored by its sky position (see
        `_can_store_unidentified_star`), and the save names such a star from
        the local Skiff and IAU catalogs only afterward. That is too late for
        the analysis: the comparison with the catalog type and the catalog
        reference curve are built while the spectrum is made. So the same
        local lookup is made here, before any spectrum is read, with no
        network call. A dot the files answer gets a record that holds the
        catalog type, magnitude and name, kept under the dot's own id (and
        with no sky position, which `_star_with_spectrum` sets as for any
        star). A dot they do not answer is left exactly as it was.

        Parameters
        ----------
        placements : `~collections.abc.Sequence`
            The candidate dots.
        """
        records: dict[str, StellarObject] = {}
        for placement in placements:
            if not isinstance(placement, SpectralPlacement) or not self._can_store_unidentified_star(
                placement
            ):
                continue
            right_ascension, declination = float(placement.right_ascension), float(placement.declination)
            position_id = position_only_star_id(right_ascension, declination)
            records[placement.star_id] = StellarObject(
                id=position_id,
                name=position_id,
                sky=SkyCoord(right_ascension * u.deg, declination * u.deg, frame="icrs"),
            )
        name_position_only_stars_locally(list(records.values()), keep_ids=True)
        for dot_id, record in records.items():
            if record.catalog is not None:
                record.sky = None
                self._star_records[dot_id] = record

    def _measure_extended_placements(
        self, image: AstrometricsImage, placements: Sequence[SpectralPlacement]
    ) -> dict[str, int]:
        """Find the dots whose trail is much wider than the other stars'.

        Parameters
        ----------
        image : `AstrometricsImage`
            The spectral picture.
        placements : `~collections.abc.Sequence` [`SpectralPlacement`]
            The run's dots.

        Returns
        -------
        radii : `dict` [`str`, `int`]
            The reading-box radius of each extended dot, by star id.
        """
        # Imported here: both modules import this one.
        from astrometricslib.pipelines.spectroscopy.pre_processing.extended_trail import (
            find_extended_placements,
        )
        from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import (
            DispersionGeometry,
            _clean_plane,
        )

        measurable = [placement for placement in placements if isinstance(placement, SpectralPlacement)]
        if len(measurable) < 2:
            return {}
        geometry = DispersionGeometry.from_configuration(self.config)
        return find_extended_placements(_clean_plane(image), measurable, geometry, self.target_star_ids)

    def _typical_trail_width_px(
        self, image: AstrometricsImage, placements: Sequence[SpectralPlacement]
    ) -> float | None:
        """Measure the typical trail width (FWHM) of the dots before reading.

        The neighbor mask is sized from it (see `sky_neighbor_mask`), and the
        run's own trail width is known only after the spectra are read.

        Parameters
        ----------
        image : `AstrometricsImage`
            The spectral picture.
        placements : `~collections.abc.Sequence` [`SpectralPlacement`]
            The run's dots.

        Returns
        -------
        width_px : `float` or `None`
            The median trail width as a FWHM in pixels, or `None` when no dot
            could be measured.
        """
        # Imported here: both modules import this one.
        from astrometricslib.pipelines.spectroscopy.pre_processing.extended_trail import (
            median_trail_width_px,
        )
        from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import (
            DispersionGeometry,
            _clean_plane,
        )

        measurable = [placement for placement in placements if isinstance(placement, SpectralPlacement)]
        if not measurable:
            return None
        sigma_px = median_trail_width_px(
            _clean_plane(image), measurable, DispersionGeometry.from_configuration(self.config)
        )
        return None if sigma_px is None else sigma_px * FWHM_PER_SIGMA

    def _record_for(self, placement: SpectralPlacement) -> StellarObject:
        """Give the star record a dot's result is saved on.

        Parameters
        ----------
        placement : `SpectralPlacement`
            The dot.

        Returns
        -------
        star : `StellarObject`
            The record the caller passed for the dot's star, or a new one
            (named by the dot's id, with the dot's sky position when it has
            one) that is kept for the rest of the run.
        """
        star = self._star_records.get(placement.star_id)
        if star is None:
            star = StellarObject(id=placement.star_id, name=placement.star_id)
            self._star_records[placement.star_id] = star
        return star

    def _star_with_spectrum(self, result: dict[str, Any], image: AstrometricsImage) -> StellarObject:
        """Put a finished spectrum on its star's record.

        Parameters
        ----------
        result : `dict`
            An extraction result that has a ``"spectrum"``.
        image : `AstrometricsImage`
            The picture the spectrum was read from. Its header gives the time
            of a new star's position.

        Returns
        -------
        star : `StellarObject`
            The star's record, with the spectrum as its only entry of
            ``spectra``. A star with no ``sky`` of its own, whose dot has a
            sky position, is given that position, measured at the time of the
            stack.
        """
        placement: SpectralPlacement = result["star_source"]
        star = self._record_for(placement)
        if star.sky is None and placement.right_ascension is not None and placement.declination is not None:
            observation_time = mid_exposure_time(getattr(image, "header", None))
            if observation_time is not None:
                star.sky = SkyCoord(
                    placement.right_ascension * u.deg,
                    placement.declination * u.deg,
                    frame="icrs",
                    obstime=observation_time,
                )
                star.sky_job_id = self.spectrum_source.job_id if self.spectrum_source is not None else ""
        star.spectra = [result["spectrum"]]
        return star

    def select_stars_for_spectra(
        self, image: AstrometricsImage, candidate_stars: list[Any], limit: int | None
    ) -> SpectrumStarSelection:
        """Choose which candidate stars are extracted, before any extraction.

        Two kinds of star are left out, because no usable result can come from
        them:

        * A star with no part of its trail on the image. Extraction would fail
          for it with "No part of the spectrum trail is on the image". The
          check uses the dispersion direction in the configuration at this
          point; extraction still stops a star that turns out to have no trail
          once the angle is measured. (Not applied with the flare-mask
          extraction, which reads a different region.)
        * A star with no catalog identity (still named ``Star_<number>``).
          `record_pipeline_stars` drops such a star when the run is saved. It
          gets no spectrum of its own unless its neighbor reading turns out
          strong enough to keep (see `_keep_strong_unidentified_star`). The
          extended target
          (a nebula or cluster) and a plain ``(x, y)`` position are never
          dropped for this reason.

        The limit is applied to the stars that remain. An unidentified star is
        still extracted when it comes before the last star that gets a
        spectrum (or always, with no limit), because its light reaches its
        neighbors' reading boxes and the neighbor-wing subtraction needs its
        trace. Such a star is extracted and used as a neighbor only: it is not
        corrected, analyzed or returned.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture the stars were found in.
        candidate_stars : `list`
            The candidates, brightest first.
        limit : `int`, optional
            How many stars may get a spectrum; `None` for all of them.

        Returns
        -------
        selection : `SpectrumStarSelection`
            The stars to extract, which of them are neighbors only, and how
            many candidates were left out for each reason.
        """
        vector = self.instrument.get_dispersion_vector()
        dispersion_offset = (self.config.dispersion_offset_x, self.config.dispersion_offset_y)
        eligible_indexes: list[int] = []
        unidentified_indexes: list[int] = []
        skipped_no_trail = 0
        for index, star in enumerate(candidate_stars):
            is_placement, position = _star_pixel_position(star)
            if (
                not self.config.use_flare_mask_extraction
                and position[0] is not None
                and position[1] is not None
                and count_trail_samples_on_frame(
                    (float(position[0]), float(position[1])),
                    vector,
                    self.instrument.zero_order_offset_px,
                    self.instrument.expected_length_px,
                    dispersion_offset,
                    image.data.shape,
                )
                == 0
            ):
                skipped_no_trail += 1
                continue
            is_extended = getattr(star, "star_id", None) in self._extended_radii
            if is_placement and not is_extended and is_unnamed_placement(star):
                unidentified_indexes.append(index)
            else:
                eligible_indexes.append(index)

        chosen_indexes = eligible_indexes if limit is None else eligible_indexes[:limit]
        if limit is None:
            neighbor_indexes = unidentified_indexes
        elif chosen_indexes:
            neighbor_indexes = [index for index in unidentified_indexes if index < chosen_indexes[-1]]
        else:
            neighbor_indexes = []
        extracted_indexes = sorted([*chosen_indexes, *neighbor_indexes])
        return SpectrumStarSelection(
            stars=[candidate_stars[index] for index in extracted_indexes],
            neighbor_only_stars=[candidate_stars[index] for index in neighbor_indexes],
            skipped_no_trail_count=skipped_no_trail,
            skipped_unidentified_count=len(unidentified_indexes),
        )

    def process_image(
        self,
        image: AstrometricsImage,
        target_stars: list[Any] | None = None,
        limit: int | None = None,
        auto_detect_angle: bool = True,
        neighbor_only_stars: list[Any] | None = None,
        placed_star_positions: list[tuple[int, tuple[float, float]]] | None = None,
        placed_star_trail_signal_to_noise: dict[int, float] | None = None,
        trail_width_px: float | None = None,
    ) -> list[dict[str, Any]]:
        """Process stars in an image at a lower level than `process`.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture to process.
        target_stars : `list`, optional
            A list of stars to process. These can be full data objects or
            just simple `(x, y)` coordinates.
        limit : `int`, optional
            A cap on how many of `target_stars` to process. `None` (the
            default) processes all of them; see `process` for why this
            is no longer a fixed count.
        auto_detect_angle : `bool`, optional
            Whether to automatically find the camera tilt.
        neighbor_only_stars : `list`, optional
            Members of `target_stars` that are read only so their light can be
            taken out of the other stars' spectra. They are left out of the
            results.
        placed_star_positions : `list` [`tuple`], optional
            Every placed star of the run as its identity (`id`) and zero-order
            position, for the blend check. `process` passes all the run's
            dots, also those that get no spectrum. Left out, the stars of this
            call are used. Nothing is kept on the pipeline between calls.
        placed_star_trail_signal_to_noise : `dict` [`int`, `float`], optional
            The trail signal-to-noise ratio of each placed star by its `id`
            (as in `placed_star_positions`). The bright ones are kept out of
            the sky bands of the other stars (see `sky_neighbor_mask`). Left
            out, the ratio each star of this call carries is used.
        trail_width_px : `float`, optional
            The typical trail width (FWHM) measured on the placed stars, in
            pixels, which sizes the strips kept out of the sky bands. Left
            out, the run's trail width (or the setup's) is used.

        Returns
        -------
        results : `list` [`dict`]
            A list of dictionaries containing the raw spectrum data for each
            star, without the neighbor-only stars.
        """
        # 1. Detect stars if no targets provided
        if target_stars is None:
            return []

        # 2. Globally auto-detect dispersion angle once if requested
        if auto_detect_angle and target_stars:
            self.resolve_global_dispersion_angle(image, target_stars)
            auto_detect_angle = False

        return self._process_target_stars(
            image,
            target_stars,
            limit,
            auto_detect_angle,
            neighbor_only_stars or [],
            placed_star_positions,
            placed_star_trail_signal_to_noise,
            trail_width_px,
        )

    def resolve_global_dispersion_angle(self, image: AstrometricsImage, target_stars: list[Any]) -> bool:
        """Auto-detect the grating dispersion angle once for a whole batch.

        Measures the streak angle from every target star whose full
        dispersion box fits inside the image (or from the first star if
        none do), keeps the `DISPERSION_ANGLE_TRAIL_COUNT` clearest
        streaks and takes the median of their angles, then updates
        `self.config` / `self.instrument.config` in place so every star in
        this batch uses the same angle. Choosing by streak contrast, not
        list order, matters: the first star in a list can have no visible
        trail at all (a real Albireo run picked such a star, fitted noise,
        and drew every box tilted the wrong way). Taking the median, not
        the single clearest streak, matters too: one star's angle scatters
        by about 0.1 degree and the clearest streak can be two trails
        blended, so a single star moved the angle by 0.15 to 0.4 degree
        whenever the star list changed. Adding or removing one star moves
        the median by less than `DISPERSION_ANGLE_DROP_ONE_TOLERANCE_DEGREES`.
        If no candidate shows a streak clearer than
        `DISPERSION_ANGLE_MINIMUM_TRAIL_CONTRAST_SIGMA`, the configured
        angle is left unchanged instead of adopting a noise fit.

        Returns
        -------
        adopted : `bool`
            True when a measured angle replaced the configured one. False
            when the configured angle was kept (no measurement, or no streak
            clear enough).
        """
        dispersion_angle_roi_half_width_px = resolve(DISPERSION_ANGLE_ROI_HALF_WIDTH_PX).value
        offset_px = self.instrument.zero_order_offset_px
        length_px = self.instrument.expected_length_px
        orient = self.config.dispersion_orientation
        direc = self.config.dispersion_direction
        h, w = image.data.shape

        # An extended object (a nebula or cluster, found by its wide trail) has
        # no single streak to measure -- its "trail" is a chain of ring images,
        # not one line -- so it is never itself a candidate for the angle fit
        # below, only ever a recipient of whatever angle the real stars in the
        # batch resolve to.
        all_positions: list[tuple[float, float]] = []
        for star in target_stars:
            if getattr(star, "star_id", None) in self._extended_radii:
                continue
            _, pos = _star_pixel_position(star)
            if pos[0] is not None and pos[1] is not None:
                all_positions.append((float(pos[0]), float(pos[1])))

        candidate_positions: list[tuple[float, float]] = []
        for x_star, y_star in all_positions:
            if orient == "vertical":
                if direc == "positive":
                    y_start = y_star + offset_px
                    y_end = y_start + length_px
                else:
                    y_start = y_star - offset_px - length_px
                    y_end = y_start + length_px

                if (
                    y_start >= 0
                    and y_end <= h
                    and x_star - dispersion_angle_roi_half_width_px >= 0
                    and x_star + dispersion_angle_roi_half_width_px <= w
                ):
                    candidate_positions.append((x_star, y_star))
            else:
                if direc == "positive":
                    x_start = x_star + offset_px
                    x_end = x_start + length_px
                else:
                    x_start = x_star - offset_px - length_px
                    x_end = x_start + length_px

                if (
                    x_start >= 0
                    and x_end <= w
                    and y_star - dispersion_angle_roi_half_width_px >= 0
                    and y_star + dispersion_angle_roi_half_width_px <= h
                ):
                    candidate_positions.append((x_star, y_star))

        if not candidate_positions:
            fallback_star = next(
                (star for star in target_stars if getattr(star, "star_id", None) not in self._extended_radii),
                target_stars[0],
            )
            _, fallback_pos = _star_pixel_position(fallback_star)
            if fallback_pos[0] is not None and fallback_pos[1] is not None:
                candidate_positions.append((float(fallback_pos[0]), float(fallback_pos[1])))

        measurements: list[tuple[float, float]] = []
        for candidate_pos in candidate_positions:
            neighbor_positions = [pos for pos in all_positions if pos != candidate_pos]
            roi_half_width_px = _safe_dispersion_angle_roi_half_width_px(
                candidate_pos, neighbor_positions, orient, length_px
            )
            angle, contrast_sigma = self.measure_dispersion_trail(image, candidate_pos, roi_half_width_px)
            measurements.append((contrast_sigma, angle))

        if not measurements:
            return False

        minimum_contrast_sigma = resolve(DISPERSION_ANGLE_MINIMUM_TRAIL_CONTRAST_SIGMA).value
        clear_measurements = sorted(
            (m for m in measurements if m[0] >= minimum_contrast_sigma), reverse=True
        )[: resolve(DISPERSION_ANGLE_TRAIL_COUNT).value]
        if not clear_measurements:
            logger.warning(
                "No star showed a clear dispersion streak (best contrast %.1f sigma < %.1f); "
                "keeping the configured angle %.2f degrees",
                max(contrast for contrast, _ in measurements),
                minimum_contrast_sigma,
                self.config.dispersion_angle_degrees,
            )
            return False
        clear_angles = np.array([angle for _, angle in clear_measurements])
        global_angle = float(np.median(clear_angles))
        logger.info(
            "Globally resolved grating dispersion angle: %.2f degrees (median of the %d clearest "
            "trails, spread %.2f degrees, clearest contrast %.1f sigma)",
            global_angle,
            clear_angles.size,
            float(clear_angles.max() - clear_angles.min()),
            clear_measurements[0][0],
        )
        self.config.dispersion_angle_degrees = global_angle
        self.instrument.config.dispersion_angle_degrees = global_angle
        return True

    def _process_target_stars(
        self,
        image: AstrometricsImage,
        target_stars: list[Any],
        limit: int | None,
        auto_detect_angle: bool,
        neighbor_only_stars: list[Any] | None = None,
        placed_star_positions: list[tuple[int, tuple[float, float]]] | None = None,
        placed_star_trail_signal_to_noise: dict[int, float] | None = None,
        trail_width_px: float | None = None,
    ) -> list[dict[str, Any]]:
        """Run single-star extraction over a batch of target stars.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture to read from.
        target_stars : `list`
            The stars to read.
        limit : `int`, optional
            A cap on how many of `target_stars` to read.
        auto_detect_angle : `bool`
            Whether to find the camera tilt for each star.
        neighbor_only_stars : `list`, optional
            Stars in the batch that are read only as neighbors: they take part
            in the extraction radius, contamination and wing steps of the
            other stars, but are not corrected, applied or returned.
        placed_star_positions : `list` [`tuple`], optional
            Every placed star of the run (see `process_image`).
        placed_star_trail_signal_to_noise : `dict` [`int`, `float`], optional
            Their trail signal-to-noise ratios (see `process_image`).
        trail_width_px : `float`, optional
            The typical trail width (see `process_image`).

        Returns
        -------
        results : `list` [`dict`]
            One result dict per successfully processed star, each also
            carrying its original `star_source` object.
        """
        # A direct call starts with no records of an earlier one.
        self.last_run_records = []
        # The run's typical trail width, dispersion and resolution are
        # measured from this call's own spectra. A value an earlier call in
        # the same run context recorded must not size this call's reading
        # boxes and sky bands, so each call starts from the setup's values.
        forget_bases(_SPECTRAL_RUN_BASES)
        star_count = len(target_stars) if limit is None else len(target_stars[:limit])
        with self._worker_pool_for_stars(star_count, auto_detect_angle):
            return self._read_and_analyze_target_stars(
                image,
                target_stars,
                limit,
                auto_detect_angle,
                neighbor_only_stars,
                placed_star_positions,
                placed_star_trail_signal_to_noise,
                trail_width_px,
            )

    def _read_and_analyze_target_stars(
        self,
        image: AstrometricsImage,
        target_stars: list[Any],
        limit: int | None,
        auto_detect_angle: bool,
        neighbor_only_stars: list[Any] | None,
        placed_star_positions: list[tuple[int, tuple[float, float]]] | None = None,
        placed_star_trail_signal_to_noise: dict[int, float] | None = None,
        trail_width_px: float | None = None,
    ) -> list[dict[str, Any]]:
        """Read, correct and analyze the stars (see `_process_target_stars`).

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture to read from.
        target_stars : `list`
            The stars to read.
        limit : `int`, optional
            A cap on how many of `target_stars` to read.
        auto_detect_angle : `bool`
            Whether to find the camera tilt for each star.
        neighbor_only_stars : `list`, optional
            Stars read only as neighbors.
        placed_star_positions : `list` [`tuple`], optional
            Every placed star of the run (see `process_image`).
        placed_star_trail_signal_to_noise : `dict` [`int`, `float`], optional
            Their trail signal-to-noise ratios (see `process_image`).
        trail_width_px : `float`, optional
            The typical trail width (see `process_image`).

        Returns
        -------
        results : `list` [`dict`]
            One result dict per successfully processed star.
        """
        self.last_run_below_feature_limit_count = 0
        self.last_run_gaia_xp_download_failed_count = 0
        self.last_run_reddening_lookup_failed_count = 0
        self._gaia_xp_cached_comparison_count = 0
        neighbor_only_ids = {id(star) for star in (neighbor_only_stars or [])}
        extracted: list[tuple[Any, bool, dict[str, Any]]] = []
        batch = target_stars if limit is None else target_stars[:limit]
        batch_positions = [_star_pixel_position(star)[1] for star in batch]
        # Every placed star counts for the blend check, also one that gets no
        # spectrum; a direct call without a run falls back to the batch.
        placed_positions = placed_star_positions or [
            (id(star), (float(position[0]), float(position[1])))
            for star, position in zip(batch, batch_positions, strict=True)
            if position[0] is not None and position[1] is not None
        ]
        dispersion_vector = self.instrument.get_dispersion_vector()
        sky_mask = self._neighbor_sky_mask(
            placed_positions,
            placed_star_trail_signal_to_noise
            if placed_star_trail_signal_to_noise is not None
            else {
                id(star): float(star.trail_signal_to_noise)
                for star in batch
                if getattr(star, "trail_signal_to_noise", None) is not None
            },
            trail_width_px,
        )
        jobs: list[_StarExtractionJob] = []
        for star_index, star in enumerate(batch):
            is_stellar_obj, pos = _star_pixel_position(star)

            neighbor_positions = [
                (float(other[0]), float(other[1]))
                for other_index, other in enumerate(batch_positions)
                if other_index != star_index and other[0] is not None and other[1] is not None
            ]
            is_extended = getattr(star, "star_id", None) in self._extended_radii
            if is_extended:
                # A nebula or cluster's own aperture is deliberately much
                # wider than a point source's (its trail width times
                # `EXTENDED_APERTURE_SIGMAS`); shrinking it for a nearby
                # real star, the way `_capped_extraction_radius_px` would,
                # defeats the whole point of asking for a wide aperture, so
                # it is never applied here.
                extraction_radius = int(self._extended_radii[star.star_id])
            else:
                extraction_radius = _capped_extraction_radius_px(
                    (float(pos[0]), float(pos[1])),
                    neighbor_positions,
                    dispersion_vector,
                    self.instrument.expected_length_px,
                    int(self.config.extraction_radius),
                )
            jobs.append(
                _StarExtractionJob(
                    position=pos,
                    extraction_radius=extraction_radius,
                    reject_narrow_contaminants=True if is_extended else None,
                )
            )

        # Each star is read on its own, so the readings may be made by a pool
        # of worker processes. Either way they come back in the order of
        # `batch`, and the steps that need every trace run after this loop.
        readings = self._extract_stars(image, jobs, auto_detect_angle, sky_mask)
        if sky_mask is not None:
            self._log_sky_mask_summary(readings)
        for star_index, (star, reading) in enumerate(zip(batch, readings, strict=True)):
            is_stellar_obj, pos = _star_pixel_position(star)
            extraction_radius = jobs[star_index].extraction_radius
            if isinstance(reading, str):
                # One star without a usable spectrum does not stop the rest.
                logger.info("Skipped the star at %s: %s", pos, reading)
                continue
            result = reading
            # Attach the original star object if possible for reference
            result["star_source"] = star
            result["nearest_zero_order_separation_px"] = nearest_zero_order_separation_px(
                (float(pos[0]), float(pos[1])), id(star), placed_positions
            )
            if id(star) in neighbor_only_ids:
                result["is_neighbor_only"] = True
                extracted.append((star, is_stellar_obj, result))
                continue
            neighbor_stars = [other for other_index, other in enumerate(batch) if other_index != star_index]
            result["possible_neighbor_contamination"] = find_neighbor_contamination_windows(
                (float(pos[0]), float(pos[1])),
                _star_brightness_for_comparison(star),
                neighbor_stars,
                dispersion_vector,
                self.instrument.zero_order_offset_px,
                self.instrument.expected_length_px,
                extraction_radius,
                self.instrument,
            )
            extracted.append((star, is_stellar_obj, result))

        # The run's typical trail width, dispersion and line spread are
        # measured from the spectra just read, before any star is applied,
        # classified or checked. The limits of those steps (the zero-point
        # offset, the refraction shift, the center search and the smoothing)
        # are multiples of the line spread, so they must not run before it
        # is known.
        # An extraction result keeps its wavelengths in nanometers, and the
        # bases are in Angstroms (1 nm is 10 Angstroms).
        record_measured_spectral_bases(
            (np.asarray(result.get("wavelengths") or [], dtype=float) * 10.0, result.get("trail_width_px"))
            for _, _, result in extracted
            if not result.get("is_neighbor_only")
        )

        # Every star is read first, so each one's neighbors can be found and
        # their share of the star's light estimated before the results are
        # applied. The estimate changes no spectrum.
        if len(extracted) > 1:
            self._subtract_neighbor_wings(image, [result for _, _, result in extracted])
        # A sample under another star's dot is left out of every later step.
        # This comes after the wing step, which reads the readings as they are.
        # The dots of stars the run did not place come from the offline Gaia
        # tiles, through the same sky map.
        unlisted_dots = find_unlisted_dots(
            image.data, self._sky_map, [position for _, position in placed_positions]
        )
        self._mask_samples_under_other_dots(
            extracted, placed_positions, dispersion_vector, image.data, unlisted_dots
        )
        # A sample whose error bar leaps over its neighbors' is spoiled in a
        # way the dot check did not see (the sky strip held something else).
        self._mask_error_jumps(extracted)

        # A spectrum below the feature-analysis limit is dropped here, after
        # the neighbor-wing step (which needs every trace) and before the
        # catalog lookups, the analysis and the save. It is only counted.
        # With a pool, the check and the computing part of each record
        # (the corrections and the analysis) are made by the workers, one
        # star each; the catalog lookups and the records are made here.
        analysis_indices = self._star_analysis_indices(extracted)
        analysis_worker_count = self._extraction_worker_count(len(analysis_indices), auto_detect_angle)
        parts_by_index: dict[int, _SpectrumParts] = {}
        dropped_below_limit: list[tuple[Any, float | None]] = []
        kept = []
        if analysis_worker_count > 1:
            # Two passes: the first corrects every star's wavelengths (the
            # signal-to-noise check, refraction, zero point); the parent then
            # gives each star whose own zero point was refused the shift of
            # its neighbors; the second analyzes the spectra.
            jobs = self._star_analysis_jobs(image, extracted, analysis_indices)
            corrected_by_index = self._analyze_stars_in_pool(
                image,
                jobs,
                analysis_worker_count,
                worker_function=_correct_star_in_worker,
                output_key="corrected",
            )
            first_pass_signal_to_noise = self._pool_signal_to_noise
            corrected_by_index = self._apply_neighbor_zero_points(extracted, corrected_by_index)
            stack_corrections = self._plan_stack_corrections(image, extracted, corrected_by_index)
            outcomes = self._analyze_stars_in_pool(
                image,
                [
                    (
                        index,
                        replace(
                            job,
                            result={
                                **job.result,
                                _CORRECTED_SPECTRUM_KEY: corrected_by_index[index],
                                _STACK_CORRECTION_KEY: stack_corrections.get(index),
                            },
                            applies_feature_limit=False,
                        ),
                    )
                    for index, job in jobs
                    if corrected_by_index[index] is not None
                ],
                analysis_worker_count,
            )
            for index, correction in stack_corrections.items():
                extracted[index][2][_STACK_CORRECTION_KEY] = correction
            for index, (star, is_stellar_obj, result) in enumerate(extracted):
                if index in corrected_by_index and corrected_by_index[index] is None:
                    self.last_run_below_feature_limit_count += 1
                    dropped_below_limit.append((star, first_pass_signal_to_noise.get(index)))
                    continue
                if outcomes.get(index) is not None:
                    parts_by_index[index] = outcomes[index]
                kept.append((index, star, is_stellar_obj, result))
        else:
            corrected_by_index = {}
            for index, (star, is_stellar_obj, result) in enumerate(extracted):
                is_below_limit, signal_to_noise = (
                    self._check_feature_limit(star, result, image)
                    if not result.get("is_neighbor_only") and is_stellar_obj
                    else (False, None)
                )
                if is_below_limit:
                    self.last_run_below_feature_limit_count += 1
                    dropped_below_limit.append((star, signal_to_noise))
                    continue
                kept.append((index, star, is_stellar_obj, result))
                if index in analysis_indices:
                    if _CORRECTED_SPECTRUM_KEY not in result:
                        result[_CORRECTED_SPECTRUM_KEY] = self._correct_wavelengths_and_efficiency(
                            result, image
                        )
                    corrected_by_index[index] = result[_CORRECTED_SPECTRUM_KEY]
            corrected_by_index = self._apply_neighbor_zero_points(extracted, corrected_by_index)
            for index, corrected in corrected_by_index.items():
                extracted[index][2][_CORRECTED_SPECTRUM_KEY] = corrected
            stack_corrections = self._plan_stack_corrections(image, extracted, corrected_by_index)
            for index, correction in stack_corrections.items():
                extracted[index][2][_STACK_CORRECTION_KEY] = correction
        self._log_dropped_below_feature_limit(len(extracted), dropped_below_limit)
        # The Gaia XP download (`GaiaXpDriver.prefetch_spectra`) used to be
        # called here. It is turned off until the download is fixed: the
        # Gaia archive builds each spectrum slowly, so a request for a whole
        # field always timed out. `_gaia_xp_comparison` uses the cache only.
        # One Gaia query for the whole run's reddening, for the stars that
        # stay. A failure costs one bounded wait and never stops the run.
        prefetch_star_reddening(
            (
                self._record_for(star)
                for _, star, is_stellar_obj, result in kept
                if is_stellar_obj and not result.get("is_neighbor_only")
            ),
            self.reddening_driver,
        )
        results = []
        for index, star, is_stellar_obj, result in kept:
            # The parts a worker computed, passed on only when there are some
            # (a run in this process computes them in the steps below).
            parts = {"parts": parts_by_index[index]} if index in parts_by_index else {}
            if result.get("is_neighbor_only"):
                # Read for its neighbors' sake. Its reading is reused, not
                # repeated, if it can be stored under its sky position.
                if is_stellar_obj and self._keep_strong_unidentified_star(star, result, image, **parts):
                    results.append(result)
                continue
            # A placement gets its spectrum record built from the result
            if is_stellar_obj:
                self._build_spectrum_record(star, result, image, **parts)
            results.append(result)

        logger.info(
            "Gaia XP downloads are turned off; %d star(s) were compared with Gaia XP from the cache.",
            self._gaia_xp_cached_comparison_count,
        )
        return results

    def _neighbor_sky_mask(
        self,
        placed_positions: list[tuple[int, tuple[float, float]]],
        trail_signal_to_noise: dict[int, float],
        trail_width_px: float | None = None,
    ) -> NeighborTrails | None:
        """Choose the bright neighbors to keep out of every star's sky bands.

        Parameters
        ----------
        placed_positions : `list` [`tuple`]
            Every placed star as its `id` and zero-order position.
        trail_signal_to_noise : `dict` [`int`, `float`]
            The trail signal-to-noise ratio of the placed stars that have one,
            by `id`.
        trail_width_px : `float`, optional
            The typical trail width (FWHM), in pixels. Left out, the run's (or
            the setup's) trail width is used.

        Returns
        -------
        sky_mask : `NeighborTrails` or `None`
            The neighbors bright enough to leave out of the sky bands (see
            `sky_neighbor_mask`), or `None` when there is none or the mask is
            switched off (`NEIGHBOR_SKY_MASK_IS_ON`), in which case nothing is
            built. A star's own
            trail is left in when it is read (the mask skips a trail inside
            the reading box), so one mask serves every star of the run.
        """
        if not sky_neighbor_mask.NEIGHBOR_SKY_MASK_IS_ON:
            return None
        # Imported here: that module imports this one.
        from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import (
            TRAIL_ESTIMATE_STEP_PX,
        )

        return build_neighbor_trails(
            ((position, trail_signal_to_noise.get(identity)) for identity, position in placed_positions),
            tuple(float(value) for value in self.instrument.get_dispersion_vector()),
            self.instrument.zero_order_offset_px,
            self.instrument.expected_length_px,
            (float(self.config.dispersion_offset_x), float(self.config.dispersion_offset_y)),
            float(self.config.extraction_radius),
            math.ceil(int(self.instrument.expected_length_px) / TRAIL_ESTIMATE_STEP_PX),
            trail_width_px,
        )

    @staticmethod
    def _log_sky_mask_summary(readings: list[dict[str, Any] | str]) -> None:
        """Write one line to the log saying what the neighbor sky mask did.

        Parameters
        ----------
        readings : `list` [`dict` or `str`]
            The readings of the run's stars (`_extract_stars`).
        """
        totals: dict[str, int] = {}
        for reading in readings:
            if isinstance(reading, str):
                continue
            for name, count in reading.get("sky_mask_counts", {}).items():
                totals[name] = totals.get(name, 0) + int(count)
        logger.info(
            "Neighbor sky mask: %d sky reads had pixels left out, %d sky bands were not used, "
            "%d reads fell back to the unmasked sky (%d of %d band pixels left out).",
            totals.get("masked_reads", 0),
            totals.get("dropped_band_reads", 0),
            totals.get("fallback_reads", 0),
            totals.get("masked_pixels", 0),
            totals.get("band_pixels", 0),
        )

    def _extract_stars(
        self,
        image: AstrometricsImage,
        jobs: list[_StarExtractionJob],
        auto_detect_angle: bool,
        sky_mask: NeighborTrails | None = None,
    ) -> list[dict[str, Any] | str]:
        """Read the spectrum of every star, in this process or in a pool.

        With one worker, or one star, the stars are read here one after
        another. With more, the stars are shared among worker processes
        (`run_parallel_batch`). A star is read the same way in both cases
        (`_process_single_star`), so the results are equal, and they are
        returned in the order of `jobs`.

        A run that measures the tilt of the trail for every star stays in
        this process: that measurement changes the shared settings, so a
        star would read the tilt the star before it set.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture to read from.
        jobs : `list` [`_StarExtractionJob`]
            Where each star is, with its own aperture.
        auto_detect_angle : `bool`
            Whether to measure the camera tilt for each star.
        sky_mask : `NeighborTrails`, optional
            The bright neighbors kept out of the sky bands, or `None` for
            none. A worker gets the same mask, so a pooled run and a run in
            this process read the same pixels.

        Returns
        -------
        readings : `list` [`dict` or `str`]
            For each job, its extraction result, or the reason the star has
            no usable spectrum (a `ProcessingError` message).

        Raises
        ------
        ProcessingError
            A worker failed with an error other than a star having no
            usable spectrum, or a worker process crashed.
        """
        worker_count = self._extraction_worker_count(len(jobs), auto_detect_angle)
        if worker_count <= 1:
            readings: list[dict[str, Any] | str] = []
            for job in jobs:
                try:
                    # The tuned values are read once for the star, not at
                    # every step.
                    with hold_parameter_values():
                        readings.append(
                            self._process_single_star(
                                image,
                                job.position,
                                auto_detect_angle=auto_detect_angle,
                                extraction_radius=job.extraction_radius,
                                reject_narrow_contaminants=job.reject_narrow_contaminants,
                                sky_mask=sky_mask,
                            )
                        )
                except ProcessingError as error:
                    readings.append(str(error))
            return readings

        saturation_is_normalised, saturation_ceiling = self._saturation_levels_for(image)
        parameter_context = current_parameter_context()
        run_inputs = _StarExtractionRun(
            config=self.config,
            noise_model=self._noise_model_for(image),
            saturation_is_normalised=saturation_is_normalised,
            saturation_ceiling=saturation_ceiling,
            run_bases=dict(parameter_context.bases) if parameter_context is not None else {},
            jobs=jobs,
            sky_mask=sky_mask,
        )
        with tempfile.TemporaryDirectory(prefix="spectroscopy_stars_") as run_directory:
            # The image and the run's inputs are written once; each worker
            # reads them once and then serves star after star.
            np.save(os.path.join(run_directory, _EXTRACTION_IMAGE_FILE), np.asarray(image.data))
            with open(os.path.join(run_directory, _EXTRACTION_INPUTS_FILE), "wb") as inputs_file:
                pickle.dump(run_inputs, inputs_file, protocol=pickle.HIGHEST_PROTOCOL)
            summary = run_parallel_batch(
                [str(index) for index in range(len(jobs))],
                _read_star_in_worker,
                (run_directory,),
                max_workers=worker_count,
                niceness=get_configuration().get_worker_niceness(),
                # One process serves every star; a new one would import the
                # libraries and read the image again.
                max_tasks_per_child=len(jobs) + 1,
                pool=self._worker_pool,
            )
        if summary.failed:
            first_item, first_error = summary.failed[0]
            raise ProcessingError(
                f"Reading the spectra of {len(summary.failed)} star(s) failed; the first, star "
                f"{first_item} of this run, with: {first_error}"
            )
        readings = []
        for index in range(len(jobs)):
            outcome = summary.results[str(index)]
            if parameter_context is not None:
                for notice in outcome["notices"]:
                    parameter_context.note(notice)
            readings.append(outcome["error"] if outcome["status"] == "skipped" else outcome["result"])
        return readings

    def _extraction_worker_count(self, star_count: int, auto_detect_angle: bool) -> int:
        """Give how many worker processes may read the stars of this run.

        Parameters
        ----------
        star_count : `int`
            How many stars are to be read.
        auto_detect_angle : `bool`
            Whether the camera tilt is measured for each star, which keeps
            the run in this process (see `_extract_stars`).

        Returns
        -------
        worker_count : `int`
            The configured number of workers per job, checked against this
            computer's CPUs and free memory (`resolve_worker_counts`), and
            never more than the stars. 1 when the stars are read here: a
            parameter context that a worker cannot rebuild from its
            equipment also keeps the run in this process.
        """
        if auto_detect_angle or star_count < 2:
            return 1
        if current_parameter_context() is not None and current_equipment_key() is None:
            return 1
        counts = resolve_worker_counts("1", get_configuration().get_workers_per_job())
        return min(counts.inner_worker_count, star_count)

    def _star_analysis_indices(self, extracted: list[tuple[Any, bool, dict[str, Any]]]) -> list[int]:
        """List the stars whose spectra are corrected and analyzed.

        These are the placements that are not read only as neighbors, and
        the neighbor-only placements that could be stored under their sky
        position (`_can_store_unidentified_star`).

        Parameters
        ----------
        extracted : `list` [`tuple`]
            Each read star, whether it is a placement, and its result.

        Returns
        -------
        indices : `list` [`int`]
            The index of each such star in `extracted`, in order.
        """
        return [
            index
            for index, (star, is_stellar_obj, result) in enumerate(extracted)
            if is_stellar_obj
            and (not result.get("is_neighbor_only") or self._can_store_unidentified_star(star))
        ]

    def _star_analysis_jobs(
        self,
        image: AstrometricsImage,
        extracted: list[tuple[Any, bool, dict[str, Any]]],
        indices: list[int],
    ) -> list[tuple[int, _StarAnalysisJob]]:
        """Build the work of each star a worker corrects and analyzes.

        Each job carries the star's catalog type and color, read here from
        its record, and its refraction correction, made here because it
        reads the sky map.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture the spectra were read from.
        extracted : `list` [`tuple`]
            Each read star, whether it is a placement, and its result.
        indices : `list` [`int`]
            The stars to analyze (`_star_analysis_indices`).

        Returns
        -------
        jobs : `list` [`tuple` [`int`, `_StarAnalysisJob`]]
            The index of each star in `extracted`, with its job, in order.
        """
        jobs = []
        for index in indices:
            star, _is_stellar_obj, result = extracted[index]
            is_neighbor_only = bool(result.get("is_neighbor_only"))
            record = self._star_records.get(star.star_id)
            catalog = record.catalog if record is not None else None
            _rectangle, dispersion_angle = self._dispersion_overlay_geometry(
                result["target_pos"],
                result.get("extraction_radius", self.config.extraction_radius),
                dispersion_angle_degrees=result["detected_angle"],
            )
            refraction = self._correct_differential_refraction(result, image, dispersion_angle)
            jobs.append((
                index,
                _StarAnalysisJob(
                    star=star,
                    result={**result, _REFRACTION_KEY: refraction},
                    applies_feature_limit=not is_neighbor_only,
                    catalog_spectral_type=catalog.spectral_type if catalog is not None else None,
                    catalog_b_minus_v=catalog.b_minus_v if catalog is not None else None,
                ),
            ))
        return jobs

    def _analyze_stars_in_pool(
        self,
        image: AstrometricsImage,
        jobs: list[tuple[int, _StarAnalysisJob]],
        worker_count: int,
        worker_function: Callable[[str, str], dict[str, Any]] = _analyze_star_in_worker,
        output_key: str = "parts",
    ) -> dict[int, Any]:
        """Check, correct and analyze the stars' spectra in worker processes.

        Each worker runs `_analyze_star_in_worker`: the same signal-to-noise
        check and the same computing steps a run in one process makes, with
        this pipeline's settings and the bases the run measured. The first of
        the run's two passes runs `_correct_star_in_worker` instead, which
        stops after the wavelength corrections.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture the spectra were read from (for its airmass).
        jobs : `list` [`tuple` [`int`, `_StarAnalysisJob`]]
            The stars, from `_star_analysis_jobs`.
        worker_count : `int`
            How many workers may run at once.
        worker_function : `Callable`, optional
            The function each worker runs.
        output_key : `str`, optional
            The key of the worker's outcome that holds the result.

        Returns
        -------
        outcomes : `dict` [`int`, `Any`]
            For each job's index, its parts (or, for the first pass, its
            corrected spectrum), or `None` when its spectrum is below the
            feature-analysis limit.

        Raises
        ------
        ProcessingError
            A worker failed, or a worker process crashed.
        """
        parameter_context = current_parameter_context()
        run_inputs = _StarAnalysisRun(
            config=self.config,
            observatory_site=self.observatory_site,
            atmospheric_conditions=self.atmospheric_conditions,
            use_measured_line_spread=self.use_measured_line_spread,
            quantum_efficiency_curve=self.quantum_efficiency_curve,
            instrument_response=self.instrument_response,
            detection_limits=self.detection_limits,
            line_spread_profile=self.line_spread_profile,
            drops_faint_spectra=self.drops_faint_spectra,
            target_star_ids=self.target_star_ids,
            extended_radii=dict(self._extended_radii),
            airmass=self._target_airmass(image),
            run_bases=dict(parameter_context.bases) if parameter_context is not None else {},
            jobs=[job for _, job in jobs],
        )
        with tempfile.TemporaryDirectory(prefix="spectroscopy_analysis_") as run_directory:
            with open(os.path.join(run_directory, _ANALYSIS_INPUTS_FILE), "wb") as inputs_file:
                pickle.dump(run_inputs, inputs_file, protocol=pickle.HIGHEST_PROTOCOL)
            summary = run_parallel_batch(
                [str(position) for position in range(len(jobs))],
                worker_function,
                (run_directory,),
                max_workers=worker_count,
                niceness=get_configuration().get_worker_niceness(),
                max_tasks_per_child=len(jobs) + 1,
                pool=self._worker_pool,
            )
        if summary.failed:
            first_item, first_error = summary.failed[0]
            raise ProcessingError(
                f"Analyzing the spectra of {len(summary.failed)} star(s) failed; the first, star "
                f"{first_item} of this run, with: {first_error}"
            )
        outcomes: dict[int, _SpectrumParts | None] = {}
        self._pool_signal_to_noise = {}
        for position, (index, _job) in enumerate(jobs):
            outcome = summary.results[str(position)]
            if parameter_context is not None:
                for notice in outcome["notices"]:
                    parameter_context.note(notice)
            outcomes[index] = outcome[output_key]
            self._pool_signal_to_noise[index] = outcome.get("signal_to_noise")
        return outcomes

    def _can_store_unidentified_star(self, star: SpectralPlacement) -> bool:
        """Say whether a neighbor-only star could be stored by sky position.

        Parameters
        ----------
        star : `SpectralPlacement`
            The neighbor-only dot.

        Returns
        -------
        can_store : `bool`
            `True` for a dot no catalog names, with a sky position, that is
            not an extended object. Whether it is stored then depends on its
            signal-to-noise (see `_keep_strong_unidentified_star`).
        """
        return (
            is_unnamed_placement(star)
            and star.right_ascension is not None
            and star.declination is not None
            and star.star_id not in self._extended_radii
        )

    def _keep_strong_unidentified_star(
        self,
        star: SpectralPlacement,
        result: dict[str, Any],
        image: AstrometricsImage,
        parts: _SpectrumParts | None = None,
    ) -> bool:
        """Keep a star no catalog names if its spectrum is strong enough.

        A star at `MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE` or above gets a
        position-based id, which `record_pipeline_stars` saves. The signal to
        noise is known only after the star's corrections, so the star goes
        through the same steps as any other, using the reading already made for
        it as a neighbor. A weaker star, or one with no sky position, is left
        exactly as it was and is not saved.

        A kept star has no catalog data, so the catalog comparison and the Gaia
        lookups have nothing to read. The stored record says what is not known:
        its ``possible_neighbor_contamination`` is `None` (never checked), and
        ``neighbor_wing_status`` says the neighbors' light was not checked or
        removed.

        Parameters
        ----------
        star : `SpectralPlacement`
            The neighbor-only dot.
        result : `dict`
            Its extraction result.
        image : `AstrometricsImage`
            The picture it was read from.
        parts : `_SpectrumParts`, optional
            The star's corrections and analysis, when a worker made them.

        Returns
        -------
        is_kept : `bool`
            `True` when the star now has a position-based id and a spectrum.
        """
        if not self._can_store_unidentified_star(star):
            return False
        earlier_position = star.position
        earlier_record_count = len(self.last_run_records)
        result["neighbor_wing_status"] = _NEIGHBORS_NOT_CHECKED_STATUS
        if parts is None:
            self._build_spectrum_record(star, result, image)
        else:
            self._build_spectrum_record(star, result, image, parts=parts)
        signal_to_noise = result["analysis_signal_to_noise"]
        if (
            signal_to_noise is None
            or signal_to_noise < resolve(MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE).value
        ):
            del self.last_run_records[earlier_record_count:]
            self._star_records.pop(star.star_id, None)
            result.pop("spectrum", None)
            star.x, star.y = earlier_position
            return False
        record = self._star_records.pop(star.star_id, None) or StellarObject()
        star.star_id = position_only_star_id(float(star.right_ascension), float(star.declination))
        record.id = record.name = star.star_id
        self._star_records[star.star_id] = record
        if len(self.last_run_records) > earlier_record_count:
            self.last_run_records[-1].star_id = self.last_run_records[-1].name = star.star_id
        self.last_run_stored_unidentified_count += 1
        return True

    def _subtract_neighbor_wings(self, image: AstrometricsImage, results: list[dict[str, Any]]) -> None:
        """Record each star's close neighbors; correct for them if turned on.

        Two stars close together give side-by-side streaks, and the bright
        one's blur reaches into the faint one's box (see
        `neighbor_trail_deblending`). For every star with such a neighbor the
        result gets a rough estimate of the neighbors' share of its box light
        (`neighbor_share_estimate`) and the count of neighbors. The spectrum
        is not changed: the correction is turned off
        (`NEIGHBOR_WING_CORRECTION_IS_ON`), and each
        such star's status says so. When both that constant and
        `config.subtract_neighbor_wings` are `True`, the stored blur is fitted
        to the pair instead and the neighbor's share is taken out of the
        star's intensities.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture the spectra were read from.
        results : `list` [`dict`]
            Every star's extraction result. Changed in place: every star with
            a neighbor gets ``"neighbor_wing_status"``,
            ``"neighbor_overlap_count"`` and, when the camera has a stored
            blur, ``"neighbor_share_estimate"``. With the correction on, a
            corrected star's ``"intensities"`` are replaced and it gets
            ``"neighbor_wing_fraction"``. An extended target (a nebula or
            cluster) is left out entirely, in both roles: its own spectrum
            gets nothing, and it is never treated as a "neighbor" -- the
            blur math here assumes a point source's narrow streak, which a
            diffuse, wide-aperture target does not have.
        """
        correctable = [
            result
            for result in results
            if getattr(result.get("star_source"), "star_id", None) not in self._extended_radii
        ]
        traces = [star_trace_from_result(result) for result in correctable]
        first_vector = next(
            (result["dispersion_vector"] for result in correctable if result.get("dispersion_vector")),
            None,
        )
        if first_vector is None:
            return
        dispersion_vector = (float(first_vector[0]), float(first_vector[1]))
        neighbor_only = [bool(result.get("is_neighbor_only")) for result in correctable]
        shares = estimate_neighbor_shares(
            image.data, traces, self.cross_trail_blur, dispersion_vector, neighbor_only=neighbor_only
        )
        is_correcting = (
            neighbor_wing_correction.NEIGHBOR_WING_CORRECTION_IS_ON and self.config.subtract_neighbor_wings
        )
        outcomes = (
            correct_neighbor_wings(
                image.data, traces, self.cross_trail_blur, dispersion_vector, neighbor_only=neighbor_only
            )
            if is_correcting
            else None
        )
        for index, (result, share) in enumerate(zip(correctable, shares, strict=True)):
            if share.overlap_count > 0:
                result["neighbor_overlap_count"] = share.overlap_count
                result["neighbor_share_estimate"] = share.share_estimate
            if outcomes is None:
                if share.overlap_count > 0:
                    result["neighbor_wing_status"] = STATUS_NOT_APPLIED_TURNED_OFF
                continue
            outcome = outcomes[index]
            if outcome.status == STATUS_NOT_NEEDED:
                continue
            result["neighbor_wing_status"] = outcome.status
            if (
                outcome.status == STATUS_APPLIED
                and outcome.corrected_flux is not None
                and outcome.wing_fraction is not None
            ):
                result["intensities"] = outcome.corrected_flux.tolist()
                result["neighbor_wing_fraction"] = outcome.wing_fraction.tolist()

    @staticmethod
    def _mask_samples_under_other_dots(
        extracted: list[tuple[Any, bool, dict[str, Any]]],
        placed_positions: list[tuple[int, tuple[float, float]]],
        dispersion_vector: np.ndarray,
        image_data: np.ndarray,
        unlisted_dots: Sequence[tuple[float, float, float]] = (),
    ) -> None:
        """Make the samples a bright other-star dot spoils not-a-number.

        A sample is spoiled when the dots of other placed stars near its box
        or sky strips add at least the neighbor-contamination flux ratio
        (`NEIGHBOR_CONTAMINATION_MINIMUM_FLUX_RATIO`, 5 percent) of the star's
        own light there (see `pre_processing.other_dot_samples` for the
        share). Its ``"intensities"`` and ``"intensity_errors"`` become NaN,
        so every later step (zero point, corrections, signal-to-noise,
        features, classification) skips it, and the stored brightness columns
        are blank there (the stacked image is the source of truth). A dot that
        was near but too faint is recorded, so the check is never silent. A
        star with no near dot is not changed.

        Parameters
        ----------
        extracted : `list` [`tuple`]
            Each read star, whether it is a placement, and its result. The
            result gets ``"masked_samples"`` (a list of what was masked and
            why, with each dot's share) when a dot was near a sample.
        placed_positions : `list` [`tuple`]
            Every placed star as its `id` and zero-order position.
        dispersion_vector : `numpy.ndarray`
            The unit vector along the trail.
        image_data : `numpy.ndarray`
            The image, to measure each dot's light.
        unlisted_dots : `Sequence` [`tuple`], optional
            The ``(x, y, flux)`` of the dots of stars the run did not place
            (see `unlisted_dots.find_unlisted_dots`).
        """
        vector = (float(dispersion_vector[0]), float(dispersion_vector[1]))
        share_limit = float(resolve(NEIGHBOR_CONTAMINATION_MINIMUM_FLUX_RATIO).value)
        dot_fluxes: dict[int, float] = {}
        for star, _is_stellar_obj, result in extracted:
            trace = star_trace_from_result(result)
            if trace is None:
                continue
            others = []
            for identity, (position_x, position_y) in placed_positions:
                if identity == id(star):
                    continue
                if identity not in dot_fluxes:
                    dot_fluxes[identity] = zero_order_flux(image_data, position_y, position_x)
                others.append((position_x, position_y, dot_fluxes[identity]))
            errors = result.get("intensity_errors")
            found = find_samples_under_other_dots(
                trace,
                vector,
                others,
                share_limit,
                image_data,
                unlisted_dots,
                np.asarray(errors, dtype=float)
                if errors is not None and len(errors) == trace.x_px.size
                else None,
                result.get("sample_correlation", ()),
            )
            if found.dots_below_limit:
                result.setdefault("masked_samples", []).append({
                    "reason": "another_star_dot_below_limit",
                    "sample_count": 0,
                    "share_limit": found.share_limit,
                    "dot_radius_px": found.dot_radius_px,
                    "dots": found.dots_below_limit,
                })
            if not found.is_bad.any():
                continue
            SpectroscopyPipeline._blank_samples(result, found.is_bad)
            result.setdefault("masked_samples", []).append({
                "reason": "another_star_dot",
                "sample_count": int(found.is_bad.sum()),
                "share_limit": found.share_limit,
                "dot_radius_px": found.dot_radius_px,
                "dots": found.dots,
            })

    @staticmethod
    def _blank_samples(result: dict[str, Any], is_bad: np.ndarray) -> None:
        """Make the flagged samples of one result not-a-number.

        Parameters
        ----------
        result : `dict`
            One star's extraction result. Its ``"intensities"`` and
            ``"intensity_errors"`` become NaN at the flagged samples.
        is_bad : `numpy.ndarray`
            Boolean, one value for each sample.
        """
        intensities = np.asarray(result["intensities"], dtype=float)
        result["intensities"] = np.where(is_bad, np.nan, intensities).tolist()
        errors = result.get("intensity_errors")
        if errors is not None and len(errors) == is_bad.size:
            result["intensity_errors"] = np.where(is_bad, np.nan, np.asarray(errors, dtype=float)).tolist()

    @staticmethod
    def _mask_error_jumps(extracted: list[tuple[Any, bool, dict[str, Any]]]) -> None:
        """Make the samples whose error bar leaps over their neighbors' blank.

        A sample whose error is more than `ERROR_JUMP_FACTOR` times the
        median error of the samples around it (see
        `pre_processing.error_jump_samples`) becomes NaN in ``"intensities"``
        and ``"intensity_errors"``, like a sample under another star's dot, so
        every later step skips it. The result's ``"masked_samples"`` gets an
        ``"error_jump"`` entry with the count and the wavelengths. A star with
        no jump is not changed.

        Parameters
        ----------
        extracted : `list` [`tuple`]
            Each read star, whether it is a placement, and its result.
        """
        for _star, _is_stellar_obj, result in extracted:
            errors = result.get("intensity_errors")
            wavelengths = np.asarray(result.get("wavelengths") or [], dtype=float) * 10.0
            if errors is None or wavelengths.size < 2 or len(errors) != wavelengths.size:
                continue
            resolution_element, _ = resolve_resolution_element_angstrom(
                wavelengths, result.get("trail_width_px")
            )
            window = window_length_samples(float(np.median(np.abs(np.diff(wavelengths)))), resolution_element)
            is_jump = find_error_jumps(
                np.asarray(result["intensities"], dtype=float), np.asarray(errors, dtype=float), window
            )
            if not is_jump.any():
                continue
            SpectroscopyPipeline._blank_samples(result, is_jump)
            result.setdefault("masked_samples", []).append({
                "reason": "error_jump",
                "sample_count": int(is_jump.sum()),
                "error_jump_factor": float(resolve(ERROR_JUMP_FACTOR).value),
                "wavelengths_angstrom": [float(value) for value in wavelengths[is_jump]],
            })

    def _gaia_xp_comparison(
        self,
        star: StellarObject,
        wavelengths_angstrom: list[float],
        analysis: Any,
        response_corrected_errors: np.ndarray | None = None,
    ) -> GaiaXpComparison:
        """Check one star's response-corrected spectrum against Gaia XP.

        The Gaia XP download is turned off: only a spectrum already in the
        driver's disk cache is used, and the network is never used.

        Parameters
        ----------
        star : `StellarObject`
            The star, for its Gaia id.
        wavelengths_angstrom : `list` [`float`]
            The spectrum's wavelengths, in Angstroms.
        analysis : `SpectrumAnalysis`
            The result of `analyze_spectrum`, for the response-corrected
            spectrum and the resolution.
        response_corrected_errors : `numpy.ndarray`, optional
            The 1-sigma error of each response-corrected sample (see
            `pre_processing.intensity_variance`). Without it the fit weights
            come from the XP errors and a 1% floor only.

        Returns
        -------
        comparison : `GaiaXpComparison`
            The comparison, or a ``not_checked`` record that says why not
            (a star not in the cache gets `REASON_XP_DOWNLOAD_OFF`).
        """
        source_id = gaia_dr3_source_id_of(star)
        response_corrected = analysis.response_corrected_intensity
        not_checked = gaia_xp_precheck(source_id, response_corrected)
        if not_checked is not None:
            return not_checked
        if self._gaia_xp_driver is None:
            self._gaia_xp_driver = self._drivers.gaia_xp_or_default()
        # The Gaia XP download is turned off until it is fixed (the archive
        # builds each spectrum too slowly): only a spectrum already in the
        # driver's disk cache is compared, and nothing is requested.
        if not self._gaia_xp_driver.has_cached_spectrum(source_id):
            return gaia_xp_unavailable_record(source_id)
        comparison = compare_to_gaia_xp(
            self._gaia_xp_driver,
            source_id,
            wavelengths_angstrom,
            response_corrected,
            intensity_errors=response_corrected_errors,
            line_spread=self.line_spread_profile,
            fallback_resolution_angstrom=analysis.resolution_element_angstrom,
        )
        self._gaia_xp_cached_comparison_count += 1
        return comparison

    def _count_reddening_failure(self, failure: Exception) -> None:
        """Count one star whose catalog reddening lookup failed.

        Parameters
        ----------
        failure : `Exception`
            The error the lookup raised. It is already logged; only the count
            is kept.
        """
        self.last_run_reddening_lookup_failed_count += 1

    def _build_spectrum_record(
        self,
        placement: SpectralPlacement,
        result: dict[str, Any],
        image: AstrometricsImage,
        parts: _SpectrumParts | None = None,
    ) -> None:
        """Build a single star's spectrum record from its extraction result.

        The finished `StellarSpectrum` is put in ``result["spectrum"]`` and
        the numbers the run-level checks read in `last_run_records`. Nothing
        is written onto the star record here; `_star_with_spectrum` does that.

        The steps run in this order, because each one reads the wavelengths
        the one before it left:

        1. Shift each wavelength back for atmospheric differential
           refraction, when the site, WCS and exposure time are known.
        2. Measure the wavelength zero point from known lines on the
           refraction-corrected scale and, when at least two lines agree,
           shift the wavelengths by it.
        3. Correct for the sensor's quantum efficiency (QE).
        4. Remove the instrument response, then rescale for the airmass.
        5. Classify the spectrum and build the four quality checkpoints.

        Steps 3 and 4 depend on wavelength, which is why steps 1 and 2 come
        first. Step 1 comes before step 2 so the zero point measures only
        the constant offset left after refraction.

        Parameters
        ----------
        placement : `SpectralPlacement`
            The star's dot. Its position is moved to the extracted one.
        result : `dict`
            The star's extraction result.
        image : `AstrometricsImage`
            The picture it was read from.
        parts : `_SpectrumParts`, optional
            The computing part of the record (steps 1 to 5 without the
            catalog lookups), when a worker made it. Left out, it is made
            here (`_compute_spectrum_parts`).

        "Quantum Efficiency" (QE) corrects for the fact that camera
        sensors see some colors of light better than others. If we
        know the camera's exact QE curve, we fix the data here. If we
        don't know the camera, we just skip this step.
        """
        star = self._record_for(placement)
        catalog = star.catalog
        catalog_spectral_type = catalog.spectral_type if catalog is not None else None
        catalog_b_minus_v = catalog.b_minus_v if catalog is not None else None
        intensities = result["intensities"]
        if parts is None:
            corrected = result.pop(_CORRECTED_SPECTRUM_KEY, None) or self._correct_wavelengths_and_efficiency(
                result, image
            )
            parts = self._compute_spectrum_parts(
                result, image, corrected, catalog_spectral_type, catalog_b_minus_v
            )
        corrected = parts.corrected
        rectangle = corrected.rectangle
        dispersion_angle = corrected.dispersion_angle
        differential_refraction = corrected.differential_refraction
        zero_point = corrected.zero_point
        wavelengths_angstrom = corrected.corrected_wavelengths.tolist()
        quantum_efficiency_corrected_intensities = corrected.quantum_efficiency_corrected_intensities
        response = self.instrument_response if quantum_efficiency_corrected_intensities is not None else None
        raw_errors = result.get("intensity_errors")
        response_corrected_errors = parts.response_corrected_errors
        measured_line_spread = parts.measured_line_spread
        analysis = parts.analysis
        catalog_comparison = parts.catalog_comparison
        input_quality = parts.input_quality
        noise_summary = parts.noise_summary
        second_order_blue_to_red_ratio = parts.second_order_blue_to_red_ratio

        # The star's catalog reddening, when it has a Gaia DR3 id. It is only
        # recorded beside the measured type, for the later comparison; the
        # analysis never sees it.
        reddening = look_up_star_reddening(
            star, self.reddening_driver, on_failure=self._count_reddening_failure
        )
        # Gaia's value is also kept with the star's catalog values, for the
        # check across all stars. The catalog type and colour were read
        # above, so nothing measured here reads it. A failed lookup or a
        # missing value changes nothing: a value stored before stays.
        if reddening is not None and star.catalog is not None:
            star.catalog = star.catalog.model_copy(update={"reddening_ebv": float(reddening.ebv)})
        classification = analysis.classification
        # Gaia's E(B-V) is also removed from a copy of the spectrum, which is
        # classified again for the record (one extra classification per star
        # with a catalog E(B-V)). The reported type stays the observed one.
        observed_template_types = classification.get("ranked_types") or []
        reddening_record = record_gaia_reddening(
            reddening,
            str(classification["spectral_type"]),
            observed_template_type=(
                str(observed_template_types[0]["spectral_type"]) if observed_template_types else None
            ),
            dereddened_template_type=classify_with_gaia_reddening_removed(
                reddening,
                classification,
                np.array(wavelengths_angstrom),
                analysis.response_corrected_intensity,
                analysis.resolution_element_angstrom,
                resolution_profile=(
                    to_resolution_profile(measured_line_spread)
                    if self.use_measured_line_spread
                    else self.line_spread_profile
                ),
                response_corrected_intensity_errors=response_corrected_errors,
            ),
        )
        probable_spectral_features = analysis.features
        gaia_xp_comparison = self._gaia_xp_comparison(
            star, wavelengths_angstrom, analysis, response_corrected_errors
        )
        noise_model_record = result.get("intensity_noise_model")
        noise_model = PixelNoiseModel(**noise_model_record) if noise_model_record is not None else None

        # The four quality checkpoints, in the order a spectrum passes them.
        # Checkpoint 0 reuses the numbers the extraction already measured for
        # this star. `frame_check` is the optional frame-level result of
        # `measure_spectral_frame_file`; the pipeline does not run it, so it
        # is normally absent.
        calibrated_spectrum_checkpoint = input_quality_checkpoint(
            input_quality, zero_point, noise_summary=noise_summary, noise_model=noise_model
        )
        line_spread_metrics, line_spread_flags = line_spread_checkpoint_items(
            wavelengths_angstrom, result.get("trail_width_px"), measured_line_spread, self.line_spread_profile
        )
        calibrated_spectrum_checkpoint.metrics.extend(line_spread_metrics)
        calibrated_spectrum_checkpoint.flags.extend(line_spread_flags)
        stage_quality = [
            assess_raw_frame_quality(
                zero_order_saturated_pixel_fraction=result.get("zero_order_saturated_pixel_fraction"),
                valid_fraction=result.get("valid_fraction"),
                trail_width_px=result.get("trail_width_px"),
                extraction_diagnostics=result.get("extraction_diagnostics"),
                frame_check=result.get("frame_check"),
                differential_refraction=differential_refraction,
            ),
            calibrated_spectrum_checkpoint,
            assess_processing_quality(
                classification=classification,
                features=probable_spectral_features,
                synthetic_b_minus_v=analysis.synthetic_b_minus_v,
                emission_lines=analysis.emission_lines,
                is_emission_line_source=analysis.is_emission_line_source,
                second_order_blue_to_red_ratio=second_order_blue_to_red_ratio,
                reddening=reddening_record,
            ),
            output_quality_checkpoint(
                classification,
                own_spectral_type=str(classification["spectral_type"]),
                catalog_spectral_type=catalog_spectral_type,
                catalog_comparison=catalog_comparison,
                gaia_xp_comparison=gaia_xp_comparison,
            ),
        ]

        is_response_corrected = analysis.response_corrected_intensity is not None
        # The catalog type is read here, once the star's record is final (a
        # star named late has its catalog values only now). It only picks
        # which reference to draw; no measured value changes.
        reference_spectra = build_reference_spectra(
            classification,
            np.array(wavelengths_angstrom),
            analysis.response_corrected_intensity,
            analysis.resolution_element_angstrom,
            catalog_spectral_type,
            resolution_profile=(
                to_resolution_profile(measured_line_spread)
                if self.use_measured_line_spread
                else self.line_spread_profile
            ),
        )
        flux = np.asarray(
            analysis.response_corrected_intensity if is_response_corrected else intensities, dtype=float
        )
        flux_errors = response_corrected_errors if is_response_corrected else raw_errors
        wavelengths_array = np.asarray(wavelengths_angstrom, dtype=float)
        flux_error_array = None if flux_errors is None else np.asarray(flux_errors, dtype=float)
        limits = build_detection_label_limits()
        # Stretches left out because the data there is bad (another star's
        # light in the box) are blank for the line analysis (see
        # `analyze_spectrum`), the line table and the stored arrays alike, so
        # no line is listed on samples nobody can see.
        windows = _neighbor_contamination_windows(result.get("possible_neighbor_contamination"))
        in_window = np.zeros(wavelengths_array.shape, dtype=bool)
        for window_low, window_high in windows:
            in_window |= (wavelengths_array >= window_low) & (wavelengths_array <= window_high)
        features = build_features_table(
            probable_spectral_features,
            analysis.emission_lines,
            limits,
            build_spectrum_data(
                wavelengths_array,
                np.where(in_window, np.nan, flux),
                None if flux_error_array is None else np.where(in_window, np.nan, flux_error_array),
                {},
            ),
            is_glowing_gas=analysis.is_emission_line_source,
        )
        stored_flux = flux
        stored_flux_error_array = flux_error_array
        raw_flux_column = np.asarray(intensities, dtype=float)
        raw_error_column = None if raw_errors is None else np.asarray(raw_errors, dtype=float)
        qe_flux_column = (
            None
            if quantum_efficiency_corrected_intensities is None
            else np.asarray(quantum_efficiency_corrected_intensities, dtype=float)
        )
        masked_samples = list(result.get("masked_samples") or [])
        if windows:
            newly_masked = in_window & np.isfinite(stored_flux)
            if newly_masked.any():
                # Every brightness and error column is blank in the window.
                raw_flux_column = np.where(in_window, np.nan, raw_flux_column)
                if raw_error_column is not None:
                    raw_error_column = np.where(in_window, np.nan, raw_error_column)
                if qe_flux_column is not None:
                    qe_flux_column = np.where(in_window, np.nan, qe_flux_column)
                stored_flux = np.where(in_window, np.nan, stored_flux)
                if stored_flux_error_array is not None:
                    stored_flux_error_array = np.where(in_window, np.nan, stored_flux_error_array)
                masked_samples.append({
                    "reason": "neighbor_contamination_window",
                    "sample_count": int(newly_masked.sum()),
                    "windows_angstrom": [[low, high] for low, high in windows],
                })
        source = self.spectrum_source or SpectrumSource("", "", "", "")
        headline = (
            noise_summary.median_snr_per_resolution_element
            if noise_summary is not None and noise_summary.median_snr_per_resolution_element is not None
            else analysis.signal_to_noise
        )
        self._record_a_star_check(
            placement.star_id,
            catalog_spectral_type,
            headline,
            wavelengths_array,
            flux if is_response_corrected else None,
            analysis.is_emission_line_source,
            None if reddening is None else float(reddening.ebv),
            star_name=star.name or "",
            is_zero_order_saturated="zero_order_saturated" in stage_quality[0].flags,
        )
        stack_correction = result.pop(_STACK_CORRECTION_KEY, None)
        quality = build_spectrum_quality(
            stage_quality,
            job_id=source.job_id,
            signal_to_noise=headline,
            signal_to_noise_assumptions=_noise_assumptions(noise_model),
            catalog_comparison=catalog_comparison,
            gaia_xp_comparison=gaia_xp_comparison,
        )
        extinction_record_model = (
            ExtinctionCorrectionRecord.model_validate(analysis.extinction_correction)
            if analysis.extinction_correction is not None
            else None
        )
        calibration = SpectrumCalibration(
            wavelength_zero_point=zero_point,
            extinction_correction=extinction_record_model,
            differential_refraction=DifferentialRefractionRecord.model_validate(
                differential_refraction.as_dict()
            ),
            instrument_response=InstrumentResponseRecord(
                is_applied=is_response_corrected,
                camera_name=None if response is None else response.camera_name,
                standard_star=None if response is None else response.reference_type,
                reference_source=None if response is None else response.source,
                reference_airmass=None if response is None else response.reference_airmass,
                version=None if response is None else response.version,
                detection_limits_version=(
                    None if self.detection_limits is None else self.detection_limits.version
                ),
                is_stack_tilt_applied=None
                if response is None
                else bool(stack_correction is not None and stack_correction.is_tilt_applied),
                is_stack_telluric_applied=None
                if response is None
                else bool(stack_correction is not None and stack_correction.is_telluric_applied),
            ),
        )
        extraction = SpectrumExtraction(
            star_position_px=[float(result["target_pos"][0]), float(result["target_pos"][1])],
            rectangle=rectangle,
            detected_angle_deg=result["detected_angle"],
            dispersion_angle_deg=dispersion_angle,
            extraction_radius_px=int(result.get("extraction_radius", self.config.extraction_radius)),
            extraction_diagnostics=(
                SpectralExtractionDiagnostics.model_validate(result["extraction_diagnostics"])
                if result.get("extraction_diagnostics") is not None
                else None
            ),
            measured_line_spread=measured_line_spread,
            resolution_element_angstrom=(
                analysis.resolution_element_angstrom if analysis.is_resolution_measured else None
            ),
            neighbor_wing_status=result.get("neighbor_wing_status"),
            neighbor_share_estimate=result.get("neighbor_share_estimate"),
            neighbor_overlap_count=result.get("neighbor_overlap_count", 0),
            nearest_zero_order_separation_px=result.get("nearest_zero_order_separation_px"),
            possible_neighbor_contamination=result.get("possible_neighbor_contamination"),
            valid_fraction=result.get("valid_fraction"),
            requested_wavelength_range_angstrom=(
                [float(value) * 10.0 for value in result["requested_wavelength_range_nm"]]
                if result.get("requested_wavelength_range_nm")
                else None
            ),
            counts_per_second_factor=counts_per_second_factor(getattr(image, "header", None)),
            masked_samples=masked_samples or None,
            sample_correlation=list(result.get("sample_correlation", ())) or None,
        )
        result["spectrum"] = build_stellar_spectrum(
            wavelengths_array,
            stored_flux,
            stored_flux_error_array,
            target_id=source.target_id,
            configuration_id=source.configuration_id,
            filter=source.filter,
            job_id=source.job_id,
            classification=build_classification(
                classification,
                is_emission_source=analysis.is_emission_line_source,
                emission_redshift=analysis.emission_redshift,
                neighbor_share=extraction.neighbor_share_estimate,
                nearest_zero_order_separation_px=extraction.nearest_zero_order_separation_px,
            ),
            features=features,
            calibration=calibration,
            extraction=extraction,
            quality=quality,
            reference_spectra=reference_spectra,
            is_response_corrected=is_response_corrected,
            extra_arrays=extra_trail_arrays(
                wavelengths_array.size,
                trail_centerline_px=result.get("trail_centerline_px"),
                trail_width_px=result.get("trail_width_px"),
                second_order_blue_to_red_ratio=second_order_blue_to_red_ratio,
                neighbor_wing_fraction=result.get("neighbor_wing_fraction"),
                extracted_flux=raw_flux_column,
                quantum_efficiency_corrected_flux=qe_flux_column,
                extracted_flux_err=raw_error_column,
            ),
        )
        result["analysis_signal_to_noise"] = analysis.signal_to_noise
        self.last_run_records.append(
            SpectrumRunRecord(
                star_id=placement.star_id,
                name=star.name,
                catalog_spectral_type=catalog_spectral_type,
                self_determined_spectral_type=str(classification["spectral_type"]),
                self_determined_spectral_type_rms=classification["classification_rms"],
                self_determined_spectral_type_candidates=list(classification["ranked_types"]),
                probable_spectral_features=probable_spectral_features,
                emission_lines=analysis.emission_lines,
                resolution_element_angstrom=extraction.resolution_element_angstrom,
                stage_quality=stage_quality,
                wavelength_zero_point=zero_point,
                gaia_xp_comparison=gaia_xp_comparison,
                catalog_comparison=catalog_comparison,
                input_quality=input_quality,
                reddening=reddening_record,
            )
        )
        placement.x = float(result["target_pos"][0])
        placement.y = float(result["target_pos"][1])

    def _compute_spectrum_parts(
        self,
        result: dict[str, Any],
        image: Any,
        corrected: _CorrectedSpectrum,
        catalog_spectral_type: str | None,
        catalog_b_minus_v: float | None,
    ) -> _SpectrumParts:
        """Compute the parts of a star's spectrum record that need no catalog.

        These are steps 4 and 5 of `_build_spectrum_record` without the
        lookups: the instrument response and airmass scaling, the error
        propagation, the analysis, the comparison with the catalog type and
        color, and the signal-to-noise summary. A worker process can make
        them (see `_analyze_star_in_worker`).

        Parameters
        ----------
        result : `dict`
            The star's extraction result.
        image : `AstrometricsImage`
            The picture it was read from (for its airmass).
        corrected : `_CorrectedSpectrum`
            The spectrum after steps 1 to 3
            (`_correct_wavelengths_and_efficiency`).
        catalog_spectral_type : `str` or `None`
            The star's catalog type, compared with the measured one only.
        catalog_b_minus_v : `float` or `None`
            The star's catalog color, compared with the measured one only.

        Returns
        -------
        parts : `_SpectrumParts`
            What was computed.
        """
        intensities = result["intensities"]
        rectangle = corrected.rectangle
        zero_point = corrected.zero_point
        wavelengths_angstrom = corrected.corrected_wavelengths.tolist()
        quantum_efficiency_corrected_intensities = corrected.quantum_efficiency_corrected_intensities

        # The instrument response was derived from QE-corrected spectra, so
        # it is only ever applied to one -- same rule the classifier used
        # to apply internally, now applied here alongside QE correction,
        # right next to it, as one coherent equipment-calibration step.
        best_available_intensity = (
            quantum_efficiency_corrected_intensities
            if quantum_efficiency_corrected_intensities is not None
            else intensities
        )
        response = self.instrument_response if quantum_efficiency_corrected_intensities is not None else None
        response_corrected_intensity = (
            apply_instrument_response(
                np.array(wavelengths_angstrom), np.array(best_available_intensity), response
            )
            if response is not None
            else None
        )
        # The response includes the air's dimming at the standard star's
        # airmass. Scale the spectrum to that airmass, using the airmass of
        # this frame, so a target observed higher or lower does not keep a
        # leftover blue-red tilt.
        extinction_record = None
        if response_corrected_intensity is not None and response is not None:
            response_corrected_intensity, extinction_record = apply_extinction_correction(
                np.array(wavelengths_angstrom),
                response_corrected_intensity,
                self._target_airmass(image),
                response.reference_airmass,
            )
            logger.debug("Extinction correction: %s", extinction_record.as_dict())

        # Layers 2 and 3 of the equipment correction (the stack's tilt and air
        # bands), measured on the other stars of the stack. They multiply the
        # brightness by a factor, and so the error by the same factor.
        stack_correction = result.get(_STACK_CORRECTION_KEY)
        stack_factor = None
        if stack_correction is not None and response_corrected_intensity is not None:
            stack_factor = stack_correction.factor_at(np.array(wavelengths_angstrom))
            response_corrected_intensity = response_corrected_intensity * stack_factor

        # The extraction errors go through the same corrections as the
        # brightness: each one multiplies the brightness by a factor and so
        # the error by the size of that factor.
        raw_errors = result.get("intensity_errors")
        propagated = (
            propagate_calibration_errors(
                np.array(wavelengths_angstrom),
                np.array(raw_errors),
                self.quantum_efficiency_curve,
                response,
                extinction_record,
            )
            if raw_errors is not None
            else None
        )
        best_available_errors = (
            None
            if propagated is None
            else (
                propagated.quantum_efficiency_corrected
                if propagated.quantum_efficiency_corrected is not None
                else np.array(raw_errors)
            )
        )
        response_corrected_errors = None if propagated is None else propagated.response_corrected
        if response_corrected_errors is not None and stack_factor is not None:
            response_corrected_errors = np.asarray(response_corrected_errors, dtype=float) * np.abs(
                stack_factor
            )

        # How wide the blur is at each wavelength, from this spectrum's own
        # trail width. Always measured and reported at checkpoint 1; it
        # reaches the classifier only when `use_measured_line_spread` is on.
        measured_line_spread = measure_line_spread(
            wavelengths_angstrom, result.get("trail_width_px"), result.get("sample_distances_px")
        )
        measured_resolution_profile = (
            to_resolution_profile(measured_line_spread) if self.use_measured_line_spread else None
        )

        # The sky bands beside the trail, for the nebula-light test of the
        # emission lines. Both are on the same grid as the wavelengths.
        sky_band_levels = result.get("sky_band_levels")
        sky_band_lower_level = (
            np.asarray(sky_band_levels["lower"], dtype=float) if sky_band_levels is not None else None
        )
        sky_band_upper_level = (
            np.asarray(sky_band_levels["upper"], dtype=float) if sky_band_levels is not None else None
        )

        # Classify and test features on the response-corrected spectrum
        # when available -- it better reflects the star's true color than
        # QE-corrected or raw sensor counts.
        analysis = analyze_spectrum(
            np.array(wavelengths_angstrom),
            np.array(best_available_intensity),
            response_corrected_intensity,
            trail_width_px=result.get("trail_width_px"),
            extraction_box_width_px=float(rectangle[3]) if rectangle is not None else None,
            resolution_profile=(
                measured_resolution_profile
                if measured_resolution_profile is not None
                else self.line_spread_profile
            ),
            possible_neighbor_contamination=result.get("possible_neighbor_contamination"),
            extinction_correction=extinction_record,
            intensity_errors=best_available_errors,
            response_corrected_intensity_errors=response_corrected_errors,
            valid_fraction=result.get("valid_fraction"),
            zero_point_uncertainty_angstrom=(
                zero_point.uncertainty_angstrom if zero_point.is_applied else None
            ),
            lower_band_level=sky_band_lower_level,
            upper_band_level=sky_band_upper_level,
            # A target measured as extended is glowing gas on one strong line
            # that is not hydrogen (issue #266).
            has_wide_trail=getattr(result.get("star_source"), "star_id", None) in self._extended_radii,
            detection_limits=self.detection_limits,
            neighbor_share=result.get("neighbor_share_estimate"),
            sample_correlation=result.get("sample_correlation", ()),
            # The redshift of an emission-line source is measured with the
            # zero-point shift undone (the fit slides lines to rest).
            # A shift borrowed from the neighbors is not from this star's own
            # lines, so it does not erase the redshift and stays applied.
            applied_zero_point_offset_angstrom=(
                zero_point.offset_angstrom
                if zero_point.is_applied
                and zero_point.offset_angstrom is not None
                and zero_point.method != NEIGHBOR_METHOD
                else None
            ),
        )
        # The catalog is read only now, after the analysis: its type and
        # colour are compared with the measured ones and recorded for quality.
        # Nothing here changes a measured value.
        catalog_comparison = compare_analysis_to_catalog(
            analysis,
            np.array(wavelengths_angstrom),
            catalog_spectral_type,
            catalog_b_minus_v,
            resolution_profile=(
                measured_resolution_profile
                if measured_resolution_profile is not None
                else self.line_spread_profile
            ),
            response_corrected_intensity_errors=response_corrected_errors,
        )
        input_quality = assess_input_quality(
            resolution_element_angstrom=analysis.resolution_element_angstrom,
            is_resolution_measured=analysis.is_resolution_measured,
            zero_order_saturated_pixel_fraction=result.get("zero_order_saturated_pixel_fraction"),
            valid_fraction=result.get("valid_fraction"),
            signal_to_noise=analysis.signal_to_noise,
        )
        # The signal-to-noise numbers from the per-sample errors use the same
        # brightness the post-hoc estimate saw (`best_available_intensity`).
        noise_summary = (
            summarize_spectrum_noise(
                np.array(wavelengths_angstrom),
                np.array(best_available_intensity),
                best_available_errors,
                analysis.resolution_element_angstrom,
                analysis.signal_to_noise,
                self.line_spread_profile,
                result.get("sample_correlation", ()),
            )
            if best_available_errors is not None
            else None
        )
        if noise_summary is not None:
            # The signal-to-noise where the classifying lines are measured,
            # with the measured line spread when there is one (else the stored
            # one).
            # A failure here leaves the number out (None) and never fails
            # the spectrum: it is a reported number with no limit.
            try:
                snr_at_lines = line_window_signal_to_noise(
                    np.array(wavelengths_angstrom),
                    np.array(best_available_intensity),
                    best_available_errors,
                    analysis.resolution_element_angstrom,
                    to_resolution_profile(measured_line_spread) or self.line_spread_profile,
                )
            except (AttributeError, *DATA_ERRORS):
                logger.exception("The signal-to-noise at the classifying lines could not be computed")
                snr_at_lines = None
            noise_summary = replace(noise_summary, snr_at_classifying_lines=snr_at_lines)
        second_order_blue_to_red_ratio = compute_second_order_blue_to_red_ratio(
            np.array(wavelengths_angstrom), np.array(intensities)
        ).tolist()

        return _SpectrumParts(
            corrected=corrected,
            response_corrected_errors=response_corrected_errors,
            measured_line_spread=measured_line_spread,
            analysis=analysis,
            catalog_comparison=catalog_comparison,
            input_quality=input_quality,
            noise_summary=noise_summary,
            second_order_blue_to_red_ratio=second_order_blue_to_red_ratio,
        )

    def _correct_wavelengths_and_efficiency(
        self, result: dict[str, Any], image: AstrometricsImage
    ) -> _CorrectedSpectrum:
        """Correct one star's wavelengths and sensor efficiency (steps 1 to 3).

        These are the first three steps of `_apply_result_to_stellar_object`:
        the refraction shift, the wavelength zero point and the quantum
        efficiency correction. They come first so the signal-to-noise can be
        read before the costly steps (the response, the catalog lookups, the
        classification) are spent on a spectrum that will be dropped.

        Parameters
        ----------
        result : `dict`
            The star's extraction result.
        image : `AstrometricsImage`
            The picture it was read from.

        Returns
        -------
        corrected : `_CorrectedSpectrum`
            The overlay geometry, the corrected wavelengths and the
            quantum-efficiency-corrected brightness (`None` without a curve).
        """
        intensities = result["intensities"]

        # Compute the visual overlay rectangle and total rotated
        # dispersion angle
        rectangle, dispersion_angle = self._dispersion_overlay_geometry(
            result["target_pos"],
            result.get("extraction_radius", self.config.extraction_radius),
            dispersion_angle_degrees=result["detected_angle"],
        )

        # Atmospheric differential refraction (DAR) comes first. The
        # wavelength scale is already computed (`_process_single_star`
        # calibrated every sample from its distance to the zero order). The
        # air has displaced each wavelength's light along the trail, by an
        # amount that changes with wavelength, so each sample's wavelength is
        # shifted back here. `result["wavelengths"]` keeps the unshifted scale.
        # A worker gets the correction the parent made (`_REFRACTION_KEY`),
        # because the sky map it reads stays in the parent process.
        refraction = result.get(_REFRACTION_KEY)
        refraction_corrected_angstrom, differential_refraction = (
            refraction
            if refraction is not None
            else self._correct_differential_refraction(result, image, dispersion_angle)
        )

        # The wavelength zero point comes next, measured on the
        # refraction-corrected scale, so it picks up only the constant offset
        # that is left (for example from a misplaced zero-order centroid) and
        # does not remove the refraction shift a second time. The
        # quantum-efficiency, instrument-response and extinction corrections
        # below all depend on wavelength, so each must see the corrected one.
        # The shift is measured from the whole spectrum against reference
        # spectra, with the known lines as a cross-check, and removed only
        # when it is measured well (see
        # `pre_processing.wavelength_zero_point`).
        blur_angstrom, _is_blur_measured = resolve_resolution_element_angstrom(
            refraction_corrected_angstrom, result.get("trail_width_px")
        )
        # Each line is fitted at this spectrum's own blur. The camera's stored
        # profile is wider than the blur of most runs, which moved the fitted
        # centres toward the red; it stands in only when the trail width gives
        # no profile.
        own_line_spread = to_resolution_profile(
            measure_line_spread(
                refraction_corrected_angstrom, result.get("trail_width_px"), result.get("sample_distances_px")
            )
        )
        # The template shift fit weights each sample by its own error.
        extraction_errors = result.get("intensity_errors")
        zero_point = measure_wavelength_zero_point(
            refraction_corrected_angstrom,
            np.array(intensities, dtype=float),
            blur_angstrom,
            own_line_spread or self.line_spread_profile,
            result.get("zero_order_saturated_pixel_fraction"),
            intensity_error=(
                np.array(extraction_errors, dtype=float)
                if extraction_errors is not None and len(extraction_errors) == len(intensities)
                else None
            ),
        )
        corrected_wavelengths = shift_wavelengths(refraction_corrected_angstrom, zero_point)

        quantum_efficiency_corrected_intensities = None
        if self.quantum_efficiency_curve is not None:
            quantum_efficiency_corrected_intensities = apply_quantum_efficiency_correction(
                wavelength_nm=corrected_wavelengths / 10.0,
                intensity=np.array(result["intensities"]),
                curve=self.quantum_efficiency_curve,
            ).tolist()

        return _CorrectedSpectrum(
            rectangle=rectangle,
            dispersion_angle=dispersion_angle,
            differential_refraction=differential_refraction,
            zero_point=zero_point,
            corrected_wavelengths=corrected_wavelengths,
            quantum_efficiency_corrected_intensities=quantum_efficiency_corrected_intensities,
        )

    def _plan_stack_corrections(
        self,
        image: AstrometricsImage,
        extracted: list[tuple[Any, bool, dict[str, Any]]],
        corrected_by_index: dict[int, _CorrectedSpectrum | None],
    ) -> dict[int, StackCorrection]:
        """Work out the stack tilt and air-band correction of every star.

        These are layers 2 and 3 of `pre_processing.equipment_correction`.
        They are measured on the stars of this stack that have a catalog
        type, after the fixed shape (layer 1) and the air's extinction. Each
        star's correction leaves its own spectrum out, so a star never
        calibrates itself. A layer is skipped, with a note in
        `last_run_notices`, when the stack has fewer than three other stars
        for it.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture the spectra were read from (for its airmass).
        extracted : `list` [`tuple`]
            Each read star, whether it is a placement, and its result.
        corrected_by_index : `dict` [`int`, `_CorrectedSpectrum` or `None`]
            Each star's wavelength corrections, by its index in `extracted`.

        Returns
        -------
        corrections : `dict` [`int`, `StackCorrection`]
            The correction of each star that got at least one layer, by its
            index in `extracted`. Empty without a response.
        """
        response = self.instrument_response
        if response is None or self.quantum_efficiency_curve is None:
            return {}
        airmass = self._target_airmass(image)
        stars: list[StackSpectrum] = []
        for index, corrected in corrected_by_index.items():
            if corrected is None or corrected.quantum_efficiency_corrected_intensities is None:
                continue
            star, _is_stellar_obj, result = extracted[index]
            record = self._star_records.get(getattr(star, "star_id", ""))
            catalog = record.catalog if record is not None else None
            wavelengths = np.asarray(corrected.corrected_wavelengths, dtype=float)
            brightness = np.asarray(corrected.quantum_efficiency_corrected_intensities, dtype=float)
            resolution_element_angstrom, _ = resolve_resolution_element_angstrom(
                wavelengths, result.get("trail_width_px")
            )
            flux, _record = apply_extinction_correction(
                wavelengths,
                apply_instrument_response(wavelengths, brightness, response),
                airmass,
                response.reference_airmass,
            )
            # The same headline signal-to-noise the stored spectrum will carry:
            # from the per-sample errors when they are known, else the
            # estimate from the brightness alone.
            signal_to_noise = estimate_usable_range_signal_to_noise(
                wavelengths, brightness, resolution_element_angstrom
            )
            raw_errors = result.get("intensity_errors")
            if raw_errors is not None:
                errors = propagate_calibration_errors(
                    wavelengths,
                    np.asarray(raw_errors, dtype=float),
                    self.quantum_efficiency_curve,
                    None,
                    None,
                ).quantum_efficiency_corrected
                summary = summarize_spectrum_noise(
                    wavelengths,
                    brightness,
                    errors,
                    resolution_element_angstrom,
                    signal_to_noise,
                    self.line_spread_profile,
                    result.get("sample_correlation", ()),
                )
                if summary is not None and summary.median_snr_per_resolution_element is not None:
                    signal_to_noise = summary.median_snr_per_resolution_element
            stars.append(
                StackSpectrum(
                    index=index,
                    catalog_type=catalog.spectral_type if catalog is not None else None,
                    signal_to_noise=signal_to_noise,
                    reddening_ebv=catalog.reddening_ebv if catalog is not None else None,
                    name=(record.name or "") if record is not None else "",
                    wavelength_angstrom=wavelengths,
                    flux=flux,
                )
            )
        corrections, notes = plan_stack_corrections(stars, self.line_spread_profile)
        for note in notes:
            logger.info("Equipment correction: %s.", note)
            self.last_run_notices.append(("info", f"Equipment correction: {note}."))
        return corrections

    def _record_a_star_check(
        self,
        star_id: str,
        catalog_spectral_type: str | None,
        signal_to_noise: float | None,
        wavelengths_angstrom: np.ndarray,
        flux: np.ndarray | None,
        is_emission_source: bool,
        reddening_ebv: float | None,
        star_name: str = "",
        is_zero_order_saturated: bool = False,
    ) -> None:
        """Measure how well the corrected spectrum of a catalog A star fits.

        Every A0 to A3 dwarf or subgiant with a good spectrum and a known
        reddening is checked against its blurred reference after all
        corrections. A star on the name exclusion list (Vega) and a star whose
        zero-order image is saturated (the raw-frame quality flag) are left
        out. The residual
        tilt and ripple go to `last_run_a_star_checks`; the runner stores them
        and looks for a drift (`equipment_correction.a_star_drift`).

        Parameters
        ----------
        star_id : `str`
            The star's id.
        catalog_spectral_type : `str` or `None`
            The catalog type.
        signal_to_noise : `float` or `None`
            The spectrum's headline signal-to-noise.
        wavelengths_angstrom : `numpy.ndarray`
            The spectrum's wavelengths, in Angstroms.
        flux : `numpy.ndarray` or `None`
            The corrected brightness, `None` when no response was applied.
        is_emission_source : `bool`
            Whether the spectrum shows the star's own emission lines.
        reddening_ebv : `float` or `None`
            Gaia's E(B-V) for the star, when known.
        star_name : `str`, optional
            The star's name.
        is_zero_order_saturated : `bool`, optional
            Whether the raw-frame checkpoint flagged the zero order as
            saturated.
        """
        if (
            flux is None
            or is_zero_order_saturated
            or not is_a_star_check_star(
                catalog_spectral_type, signal_to_noise, is_emission_source, star_name, reddening_ebv
            )
        ):
            return
        scores = measure_tilt_and_ripple(
            wavelengths_angstrom, flux, str(catalog_spectral_type), reddening_ebv, self.line_spread_profile
        )
        if scores is None:
            return
        source = self.spectrum_source
        self.last_run_a_star_checks.append({
            "star_id": star_id,
            "stack_id": ""
            if source is None
            else f"{source.target_id}/{source.configuration_id}/{source.filter}",
            "response_version": getattr(self.instrument_response, "version", None),
            "signal_to_noise": float(signal_to_noise),
            "tilt_per_1000_angstrom": scores[0],
            "ripple": scores[1],
        })

    def _apply_neighbor_zero_points(
        self,
        extracted: list[tuple[Any, bool, dict[str, Any]]],
        corrected_by_index: dict[int, _CorrectedSpectrum | None],
    ) -> dict[int, _CorrectedSpectrum | None]:
        """Give a star whose own zero point was refused its neighbors' shift.

        The shift of a star is a shared part (the dispersion setup of the whole
        stack) and the star's own zero-order position error. When a star's own
        shift cannot be used (an emission-line star, glowing gas, lines that
        disagree, nothing measured), the shift measured on the other stars
        of the stack is applied instead, before the feature test, the
        emission-line detector, the redshift and the classification see the
        spectrum. The rule, its limits and its evidence are in
        `pre_processing.neighbor_zero_point`. It needs every star's own zero
        point first, so it runs between the run's two passes. The user's
        decision (2026-12-17): the star's own emission line is never used to
        set its shift, because that is circular (it would hide a real shift or
        an asymmetry of the gas disc).

        Parameters
        ----------
        extracted : `list` [`tuple`]
            Each read star, whether it is a placement, and its result.
        corrected_by_index : `dict` [`int`, `_CorrectedSpectrum` or `None`]
            Each star's wavelength corrections, by its index in `extracted`;
            `None` for a star dropped below the feature limit; it takes no
            part.

        Returns
        -------
        corrected_by_index : `dict` [`int`, `_CorrectedSpectrum` or `None`]
            The same stars; those that borrowed a shift, or whose record now
            says why they could not, have a new `_CorrectedSpectrum`.
        """
        indices = [
            index
            for index, corrected in corrected_by_index.items()
            if corrected is not None and corrected.zero_point is not None
        ]
        stars: list[NeighborStar] = []
        for index in indices:
            star, _is_stellar_obj, result = extracted[index]
            corrected = corrected_by_index[index]
            wavelengths = np.asarray(corrected.corrected_wavelengths, dtype=float)
            spacing = float(np.median(np.abs(np.diff(wavelengths)))) if wavelengths.size > 1 else 0.0
            stars.append(
                NeighborStar(
                    y_pixel=float(result["target_pos"][1]),
                    record=corrected.zero_point,
                    is_extended_source=getattr(star, "star_id", None) in self._extended_radii,
                    zero_order_error_angstrom=resolve(ZERO_ORDER_POSITION_ERROR_PX).value * spacing,
                )
            )
        updated = dict(corrected_by_index)
        for index, record in zip(indices, borrow_neighbor_shifts(stars), strict=True):
            if record is None:
                continue
            corrected = corrected_by_index[index]
            wavelengths = corrected.corrected_wavelengths
            quantum_efficiency_corrected = corrected.quantum_efficiency_corrected_intensities
            if record.is_applied and record.offset_angstrom is not None:
                # The own shift was not applied, so these are the refraction-
                # corrected wavelengths; the neighbors' shift comes off them.
                wavelengths = shift_wavelengths(wavelengths, record)
                if self.quantum_efficiency_curve is not None:
                    quantum_efficiency_corrected = apply_quantum_efficiency_correction(
                        wavelength_nm=wavelengths / 10.0,
                        intensity=np.array(extracted[index][2]["intensities"]),
                        curve=self.quantum_efficiency_curve,
                    ).tolist()
            updated[index] = replace(
                corrected,
                zero_point=record,
                corrected_wavelengths=wavelengths,
                quantum_efficiency_corrected_intensities=quantum_efficiency_corrected,
            )
        return updated

    @staticmethod
    def _log_dropped_below_feature_limit(
        extracted_count: int, dropped: list[tuple[Any, float | None]]
    ) -> None:
        """Log which spectra the feature limit dropped, in one line.

        Nothing is logged when no spectrum was dropped. The weakest spectrum
        comes first.

        Parameters
        ----------
        extracted_count : `int`
            How many spectra the run extracted.
        dropped : `list` [`tuple` [`Any`, `float` or `None`]]
            Each dropped star and the signal-to-noise it was judged by.
        """
        if not dropped:
            return
        dropped.sort(key=lambda item: -1.0 if item[1] is None else item[1])
        names = ", ".join(
            f"{_star_label(star)} ({'unknown' if value is None else f'{value:.1f}'})"
            for star, value in dropped
        )
        logger.info(
            "Extracted %d spectra; %d were not kept because their signal-to-noise per resolution element "
            "over %s\u2013%s \u00c5 is below %g: %s.",
            extracted_count,
            len(dropped),
            f"{held_value(SIGNAL_TO_NOISE_MINIMUM_WAVELENGTH_ANGSTROM):,.0f}",
            f"{held_value(SIGNAL_TO_NOISE_MAXIMUM_WAVELENGTH_ANGSTROM):,.0f}",
            resolve(MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE).value,
            names,
        )

    def _is_below_feature_limit(self, star: Any, result: dict[str, Any], image: AstrometricsImage) -> bool:
        """Say whether a star's spectrum is too faint to keep.

        Parameters
        ----------
        star : `Any`
            The star, a `SpectralPlacement` or a position.
        result : `dict`
            The star's extraction result (see `_check_feature_limit`).
        image : `AstrometricsImage`
            The picture it was read from.

        Returns
        -------
        is_below_limit : `bool`
            `True` when the spectrum should be dropped.
        """
        return self._check_feature_limit(star, result, image)[0]

    def _check_feature_limit(
        self, star: Any, result: dict[str, Any], image: AstrometricsImage
    ) -> tuple[bool, float | None]:
        """Say whether a star's spectrum is too faint to keep, and by how much.

        A spectrum below `MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE` per
        resolution element, read over 4200 to 8000 A (the range of
        `estimate_usable_range_signal_to_noise`), is too faint for an
        absorption line to be found.
        It is dropped here, before analysis, classification and any catalog
        download. The signal-to-noise is read from the same wavelengths and
        brightness `analyze_spectrum` reads, so the two never disagree. The
        target star of the stack (`target_star_ids`, or the central star of a
        stack with no sky map) and an extended target are never dropped.

        Parameters
        ----------
        star : `Any`
            The star, a `SpectralPlacement` or a position.
        result : `dict`
            The star's extraction result. The corrections made here are kept
            in it for `_apply_result_to_stellar_object`.
        image : `AstrometricsImage`
            The picture it was read from.

        Returns
        -------
        is_below_limit : `bool`
            `True` when the spectrum should be dropped.
        signal_to_noise : `float` or `None`
            The signal-to-noise per resolution element it was judged by,
            or `None` when the star is exempt or the value is unknown.
        """
        is_placement = isinstance(star, SpectralPlacement)
        if (
            not self.drops_faint_spectra
            or (is_placement and star.star_id in self.target_star_ids)
            or (is_placement and star.position_source in (CENTRAL_SOURCE, TARGET_SOURCE))
            or (is_placement and star.star_id in self._extended_radii)
        ):
            return False, None
        corrected = self._correct_wavelengths_and_efficiency(result, image)
        result[_CORRECTED_SPECTRUM_KEY] = corrected
        brightness = (
            corrected.quantum_efficiency_corrected_intensities
            if corrected.quantum_efficiency_corrected_intensities is not None
            else result["intensities"]
        )
        resolution_element_angstrom, _ = resolve_resolution_element_angstrom(
            corrected.corrected_wavelengths, result.get("trail_width_px")
        )
        signal_to_noise = estimate_usable_range_signal_to_noise(
            corrected.corrected_wavelengths, np.asarray(brightness, dtype=float), resolution_element_angstrom
        )
        is_below_limit = (
            signal_to_noise is not None
            and signal_to_noise < resolve(MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE).value
        )
        return is_below_limit, signal_to_noise

    def _correct_differential_refraction(
        self, result: dict[str, Any], image: AstrometricsImage, dispersion_image_angle_degrees: float
    ) -> tuple[np.ndarray, DifferentialRefraction]:
        """Shift one star's wavelengths for atmospheric refraction.

        The correction needs the observatory site, the frame's WCS and the
        exposure time. When any is missing, or the star is below an
        altitude of 20 degrees, the wavelengths come back unchanged and the
        record says why. The zero order's effective wavelength is the mean
        wavelength of the raw counts. The counts already carry the
        camera's sensitivity and the star's spectrum, so no second
        weighting by the quantum efficiency curve is needed.

        Parameters
        ----------
        result : `dict`
            The star's extraction result from `_process_single_star`.
        image : `AstrometricsImage`
            The frame the spectrum was extracted from.
        dispersion_image_angle_degrees : `float`
            The image direction in which wavelength increases along the
            trail, from the +x axis toward the +y axis.

        Returns
        -------
        wavelengths_angstrom : `numpy.ndarray`
            The corrected wavelengths, in Angstroms.
        record : `DifferentialRefraction`
            What was computed and whether it was applied.
        """
        config = self.config

        def dispersion(wavelength_angstrom: np.ndarray) -> np.ndarray:
            """Give the Angstroms per pixel at some wavelengths.

            Parameters
            ----------
            wavelength_angstrom : `numpy.ndarray`
                The wavelengths, in Angstroms.

            Returns
            -------
            dispersion : `numpy.ndarray`
                The Angstroms per pixel along the trail.
            """
            return local_dispersion_angstrom_per_px(
                wavelength_angstrom,
                config.grating_distance_mm,
                config.grating_lines_per_mm,
                config.camera.pixel_size_um,
            )

        return correct_differential_refraction(
            np.asarray(result["wavelengths"], dtype=float) * 10.0,
            np.asarray(result["intensities"], dtype=float),
            header=getattr(image, "header", None),
            wcs=self._refraction_sky_map(image),
            target_pixel_xy=(float(result["target_pos"][0]), float(result["target_pos"][1])),
            dispersion_image_angle_degrees=dispersion_image_angle_degrees,
            site=self.observatory_site,
            conditions=self.atmospheric_conditions,
            dispersion_angstrom_per_px=dispersion,
        )

    def _refraction_sky_map(self, image: AstrometricsImage) -> Any | None:
        """Give the sky map (WCS) the refraction correction reads.

        A spectral stack's header seldom holds a sky map. The picture's own
        sky map is used when it has sky axes; otherwise the one `process`
        was given (the stack's plate solution or the direct stack's solution
        moved onto it).

        Parameters
        ----------
        image : `AstrometricsImage`
            The frame the spectrum was extracted from.

        Returns
        -------
        sky_map : `astropy.wcs.WCS` or `None`
            The sky map, or `None` when there is none (the refraction record
            then says so).
        """
        own = getattr(image, "wcs", None)
        if own is not None and getattr(own, "has_celestial", False):
            return own
        return self._sky_map if self._sky_map is not None else own

    def _process_single_star(
        self,
        image: AstrometricsImage,
        pos: tuple[float, float],
        auto_detect_angle: bool = True,
        extraction_radius: int | None = None,
        reject_narrow_contaminants: bool | None = None,
        sky_mask: NeighborTrails | None = None,
    ) -> dict[str, Any]:
        """Process just one star.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture to read from.
        pos : `tuple` [`float`, `float`]
            Where the star is `(x, y)`.
        auto_detect_angle : `bool`, optional
            Whether to automatically find the camera tilt.
        extraction_radius : `int`, optional
            This star's own aperture radius, in pixels, when it must be
            smaller than the configured one to keep clear of a neighbour's
            trail, or larger (for an extended target). Defaults to
            `config.extraction_radius`.
        reject_narrow_contaminants : `bool`, optional
            Overrides `config.reject_narrow_contaminants` for this one
            star, when given. An extended target's much wider box is more
            likely to catch a genuine narrow contaminant worth rejecting
            than an ordinary point source's is.
        sky_mask : `NeighborTrails`, optional
            The bright neighbors whose light is left out of the sky bands
            (see `sky_neighbor_mask`). `None` (the default) leaves nothing out.

        Returns
        -------
        result : `dict`
            A dictionary containing the color data (wavelengths and
            intensities)
            and other math details about the extraction. The key
            `sample_distances_px` holds the distance of each kept sample
            from the zero order, in pixels, measured along the dispersion
            direction. It has one value per wavelength. The key
            `intensity_errors` holds the 1-sigma error of each intensity (one
            per wavelength; see `intensity_variance`) and
            `intensity_noise_model` the camera numbers behind it.

        Raises
        ------
        ProcessingError
            The instrument model gives a spectrum of zero length, or no part
            of the trail is on the image and inside the camera's range.
        """
        radius = (
            int(extraction_radius) if extraction_radius is not None else int(self.config.extraction_radius)
        )
        extractor = self.extractor
        if radius != self.extractor.radius or reject_narrow_contaminants is not None:
            extractor = SpectrumExtractor(
                radius=radius,
                subtract_sky_background=self.config.subtract_sky_background,
                reject_narrow_contaminants=(
                    self.config.reject_narrow_contaminants
                    if reject_narrow_contaminants is None
                    else reject_narrow_contaminants
                ),
            )

        # Every reading also gets a variance from the camera noise. The
        # extractor object may be shared, so the model is set on every star.
        noise_model = self._noise_model_for(image)
        extractor.noise_model = noise_model
        extractor.neighbor_trails = sky_mask
        extractor.neighbor_own_candidates = (
            None
            if sky_mask is None
            else sky_mask.own_candidates(
                self.config.dispersion_orientation == "horizontal",
                (
                    float(pos[0]) + float(self.config.dispersion_offset_x),
                    float(pos[1]) + float(self.config.dispersion_offset_y),
                ),
                # Wide on purpose: only the neighbors that can lie in the box
                # are checked at every read, so a few extra cost little. It is
                # the box, the most a traced center strays from the straight
                # line, and the shift.
                radius + 12.0,
            )
        )

        # 1. Auto-detect angle if requested
        detected_angle = self.config.dispersion_angle_degrees
        if auto_detect_angle:
            detected_angle = self.detect_dispersion_angle(image, pos)
            # Temporarily update instrument config for this extraction
            self.instrument.config.dispersion_angle_degrees = detected_angle

        # 2. Check whether this setup wants flare-masked extraction
        use_flare_mask = self.config.use_flare_mask_extraction
        is_traced = self.config.extraction_method == "traced"

        if use_flare_mask:
            wavelengths, intensities, target_pos, trail_centerline_px, trail_width_px, sample_distances_px = (
                self._extract_via_flare_mask(image, pos, detected_angle, is_traced, extractor, radius)
            )
        else:
            wavelengths, intensities, target_pos, trail_centerline_px, trail_width_px, sample_distances_px = (
                self._extract_via_dispersion_line(image, pos, is_traced, extractor)
            )

        zero_order_saturated_pixel_fraction = self._measure_zero_order_saturation(image, target_pos)

        # Keep only the samples that were really measured: on the image and
        # inside the camera's sensitive range. The trail arrays line up with
        # the spectrum one-to-one, so they are trimmed the same way.
        wavelengths = np.asarray(wavelengths, dtype=float)
        intensities = np.asarray(intensities, dtype=float)
        if wavelengths.size == 0:
            raise ProcessingError(
                "The instrument model asked for a spectrum of zero length; check the camera config."
            )
        requested_wavelength_range_nm = [float(np.nanmin(wavelengths)), float(np.nanmax(wavelengths))]
        # `sample_distances_px` holds the distance of every sample from the
        # zero order, measured along the dispersion direction. The sample
        # arrays and the trail arrays are trimmed below with the same mask, so
        # a distance stays attached to its own sample.
        sample_distances_px = np.asarray(sample_distances_px, dtype=float)
        usable = keep_usable_samples(
            wavelengths,
            intensities,
            self.config.camera.sensor_min_wavelength,
            self.config.camera.sensor_max_wavelength,
        )
        if not usable.any():
            raise ProcessingError(
                "No part of the spectrum trail is on the image and inside the camera's range.",
                details={"position": [float(pos[0]), float(pos[1])]},
            )
        valid_fraction = float(usable.mean())
        # The extractor kept one variance per step. Dropping the unusable
        # samples from it with the same mask keeps each error attached to its
        # own sample.
        sample_variance = np.asarray(extractor.last_diagnostics.sample_variance, dtype=float)
        intensity_errors = np.sqrt(sample_variance[usable]) if sample_variance.shape == usable.shape else None
        # The sky bands beside the trail, one reading per step like the
        # variance above, are trimmed with the same mask. Their lower and
        # upper levels go to the nebula-light test of the emission lines.
        # Read now: the extractor replaces them at its next extraction.
        band_readings = np.asarray(extractor.last_diagnostics._sky_band_readings, dtype=float)
        sky_band_levels = (
            {"lower": band_readings[usable, 0].tolist(), "upper": band_readings[usable, 2].tolist()}
            if band_readings.shape == (usable.size, 4)
            else None
        )
        wavelengths = wavelengths[usable]
        intensities = intensities[usable]
        sample_distances_px = sample_distances_px[usable]
        if trail_centerline_px is not None and len(trail_centerline_px) == len(usable):
            trail_centerline_px = np.asarray(trail_centerline_px, dtype=float)[usable].tolist()
        if trail_width_px is not None and len(trail_width_px) == len(usable):
            trail_width_px = np.asarray(trail_width_px, dtype=float)[usable].tolist()

        return {
            "wavelengths": wavelengths.tolist(),
            "intensities": intensities.tolist(),
            # The 1-sigma error of each intensity, from the camera noise
            # model (see `intensity_variance`), and the model's numbers.
            "intensity_errors": intensity_errors.tolist() if intensity_errors is not None else None,
            "intensity_noise_model": noise_model.as_record() if intensity_errors is not None else None,
            # How much noise samples 1, 2, ... apart share.
            "sample_correlation": noise_model.sample_correlation,
            # The level of the sky band before and after the reading box at
            # each kept sample (ADU per pixel), or `None` when the extractor
            # kept none. For the nebula-light test of the emission lines.
            "sky_band_levels": sky_band_levels,
            "target_pos": target_pos,
            "detected_angle": detected_angle,
            "extraction_radius": radius,
            "config_summary": self.instrument.config.model_dump(),
            "zero_order_saturated_pixel_fraction": zero_order_saturated_pixel_fraction,
            "trail_centerline_px": trail_centerline_px,
            "trail_width_px": trail_width_px,
            "valid_fraction": valid_fraction,
            "requested_wavelength_range_nm": requested_wavelength_range_nm,
            # What the extractor did for this star: sky modes and the width of
            # the reading box. Taken now because the extractor resets it at
            # the start of its next extraction.
            "extraction_diagnostics": extractor.last_diagnostics.as_dict(),
            # Kept out of the stored record; the run logs the total.
            "sky_mask_counts": dict(extractor.last_diagnostics.sky_mask_counts),
            # Both extraction paths record this, so the calibration tuner can
            # place each sample on the physical model after leading samples
            # were dropped.
            "sample_distances_px": sample_distances_px.tolist(),
            # The neighbour-wing stage needs the plain dispersion-line
            # geometry to place every sample on the image again. The
            # flare-mask extraction reads a different path and records none.
            **(
                {}
                if use_flare_mask
                else {
                    "distances_from_zero_order_px": sample_distances_px.tolist(),
                    "base_position_px": (
                        float(pos[0]) + self.config.dispersion_offset_x,
                        float(pos[1]) + self.config.dispersion_offset_y,
                    ),
                    "dispersion_vector": tuple(float(v) for v in self.instrument.get_dispersion_vector()),
                    # Half the width of the box that measured each kept
                    # sample, for the neighbor-wing stage. It is computed
                    # here, with the star's reading, so that stage need not.
                    "box_half_widths_px": box_half_widths_px(
                        trail_width_px, int(radius or 0), sample_distances_px.size
                    ).tolist(),
                }
            ),
        }

    def _extract_via_flare_mask(
        self,
        image: AstrometricsImage,
        pos: tuple[float, float],
        detected_angle: float,
        is_traced: bool,
        extractor: SpectrumExtractor,
        extraction_radius: int,
    ) -> tuple[np.ndarray, np.ndarray, tuple[float, float], list | None, list | None, np.ndarray]:
        """Extract a spectrum using the flare-masking method.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture to read from.
        pos : `tuple` [`float`, `float`]
            Where the star is `(x, y)`.
        detected_angle : `float`
            The dispersion tilt to follow, in degrees.
        is_traced : `bool`
            Whether to use the traced extraction method.
        extractor : `SpectrumExtractor`
            The extractor to use, built for this star's aperture radius.
        extraction_radius : `int`
            This star's aperture radius, in pixels.

        Returns
        -------
        wavelengths, intensities : `numpy.ndarray`
            The calibrated spectrum.
        target_pos : `tuple` [`float`, `float`]
            The zero-order anchor position the spectrum was calibrated
            from.
        trail_centerline_px, trail_width_px : `list` or `None`
            The traced extraction's per-column centerline and width, or
            both `None` when using the untraced extraction method.
        sample_distances_px : `numpy.ndarray`
            The distance of each sample from the zero order, in pixels,
            measured along the dispersion direction. The extractor steps one
            pixel along the dispersion axis per sample, and a tilted trail
            is longer than that by a factor of 1 / cos(tilt). The distance
            of a sample is therefore its offset from the anchor along the
            axis, divided by the cosine of the detected tilt.
        """
        flare_offset_pixels = (
            self.config.dispersion_start_px if self.config.dispersion_start_px is not None else 120.0
        )
        # The instrument's expected_length_px already reflects any
        # configured max_extraction_length_px cap, so re-deriving the
        # absolute offset from it here keeps this in sync with that cap
        # instead of hardcoding a second copy of it.
        max_offset_pixels = flare_offset_pixels + self.instrument.expected_length_px

        # Apply fine-tuning offsets from config
        base_pos = (pos[0] + self.config.dispersion_offset_x, pos[1] + self.config.dispersion_offset_y)

        # extract_with_flare_mask[_traced]'s per-column tilt tracking
        # (slope = -tan(angle_deg)) is the negation of what
        # get_dispersion_vector() -- and therefore detect_dispersion_angle
        # -- uses for horizontal dispersion (they already agree for
        # vertical), so horizontal needs a sign flip here to actually
        # follow the star's real measured tilt instead of walking away
        # from it.
        flare_mask_angle = (
            -detected_angle if self.config.dispersion_orientation == "horizontal" else detected_angle
        )

        trail_centerline_px: list | None = None
        trail_width_px: list | None = None
        if is_traced:
            spectrum_1d, anchor_x, anchor_y, trail_centerline_px, trail_width_px = (
                extractor.extract_with_flare_mask_traced(
                    image,
                    base_pos,
                    flare_offset_pixels,
                    max_offset_pixels,
                    extraction_radius,
                    self.config.dispersion_orientation,
                    angle_deg=flare_mask_angle,
                    centerline_polynomial_degree=self.config.centerline_polynomial_degree,
                )
            )
        else:
            spectrum_1d, anchor_x, anchor_y = extractor.extract_with_flare_mask(
                image,
                base_pos,
                flare_offset_pixels,
                max_offset_pixels,
                extraction_radius,
                self.config.dispersion_orientation,
                angle_deg=flare_mask_angle,
            )

        # The extractor starts at the whole pixel nearest to
        # `anchor + flare_offset_pixels`, so the first sample is not exactly
        # `flare_offset_pixels` from the anchor. Take each sample's real
        # distance from the anchor along the dispersion direction, and
        # calibrate from that distance. The anchor is the extractor's
        # centroid of the zero order with the spectrum trail removed. A
        # centroid that kept the trail would sit about 0.06 to 0.09 pixel
        # toward it, and every recorded distance would be short by that much.
        anchor_along_axis = anchor_x if self.config.dispersion_orientation == "horizontal" else anchor_y
        first_step = round(anchor_along_axis + flare_offset_pixels)
        axis_offsets = first_step + np.arange(len(spectrum_1d), dtype=float) - anchor_along_axis
        sample_distances_px = axis_offsets / np.cos(np.radians(detected_angle))
        wavelengths, intensities = self.calibrator.calibrate_at_distances(spectrum_1d, sample_distances_px)

        return (
            wavelengths,
            intensities,
            (anchor_x, anchor_y),
            trail_centerline_px,
            trail_width_px,
            sample_distances_px,
        )

    def _extract_via_dispersion_line(
        self,
        image: AstrometricsImage,
        pos: tuple[float, float],
        is_traced: bool,
        extractor: SpectrumExtractor,
    ) -> tuple[np.ndarray, np.ndarray, tuple[float, float], list | None, list | None, np.ndarray]:
        """Extract a spectrum along the instrument's default dispersion line.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture to read from.
        pos : `tuple` [`float`, `float`]
            Where the star is `(x, y)`.
        is_traced : `bool`
            Whether to use the traced extraction method.
        extractor : `SpectrumExtractor`
            The extractor to use, built for this star's aperture radius.

        Returns
        -------
        wavelengths, intensities : `numpy.ndarray`
            The calibrated spectrum.
        target_pos : `tuple` [`float`, `float`]
            The star's own position (unchanged from `pos`).
        trail_centerline_px, trail_width_px : `list` or `None`
            The traced extraction's per-column centerline and width, or
            both `None` when using the untraced extraction method.
        sample_distances_px : `numpy.ndarray`
            The distance of each sample from the zero order, in pixels,
            measured along the dispersion direction. The extractor steps one
            pixel along the dispersion vector per sample, so this is
            `offset_px + i` for sample `i`.
        """
        # Default line extraction workflow
        vector = self.instrument.get_dispersion_vector()
        offset_px = self.instrument.zero_order_offset_px
        length = self.instrument.expected_length_px

        # Apply fine-tuning offsets from config
        base_pos = (pos[0] + self.config.dispersion_offset_x, pos[1] + self.config.dispersion_offset_y)

        # Calculate actual extraction start (at the edge of the
        # dispersion box)
        extraction_start = (base_pos[0] + offset_px * vector[0], base_pos[1] + offset_px * vector[1])

        trail_centerline_px: list | None = None
        trail_width_px: list | None = None
        # Extract only the dispersion region
        if is_traced:
            spectrum_1d, trail_centerline_px, trail_width_px = extractor.extract_line_traced(
                image,
                extraction_start,
                vector,
                length,
                centerline_polynomial_degree=self.config.centerline_polynomial_degree,
            )
        else:
            spectrum_1d = extractor.extract_line(image, extraction_start, vector, length)

        # We start from offset_px relative to zero order
        wavelengths, intensities = self.calibrator.calibrate(spectrum_1d, offset_px)
        sample_distances_px = offset_px + np.arange(len(spectrum_1d), dtype=float)

        return wavelengths, intensities, pos, trail_centerline_px, trail_width_px, sample_distances_px

    def _measure_zero_order_saturation(
        self, image: AstrometricsImage, target_pos: tuple[float, float]
    ) -> float:
        """Measure what fraction of the star's center is saturated (maxed out).

        We need to make sure the center of the star isn't completely
        maxed out (saturated). If the center is just a flat white
        blob, we won't know exactly where the star is, which ruins
        the calibration for the spectrum. We check just the small box
        around the star for this problem.

        Returns
        -------
        zero_order_saturated_pixel_fraction : `float`
            The fraction of pixels in that box that are saturated.
        """
        aperture_radius = int(self.config.extraction_radius)
        data = image.data
        height, width = data.shape
        x_center, y_center = round(target_pos[0]), round(target_pos[1])
        y_start, y_end = max(0, y_center - aperture_radius), min(height, y_center + aperture_radius + 1)
        x_start, x_end = max(0, x_center - aperture_radius), min(width, x_center + aperture_radius + 1)
        zero_order_cutout = np.asarray(data[y_start:y_end, x_start:x_end], dtype=float)
        is_normalised, plateau_ceiling = self._saturation_levels_for(image)
        if is_normalised:
            # Siril stacks run 0 to 1, below any ADU level. A stack with no
            # saturation plateau has no saturated pixels.
            if plateau_ceiling is None:
                return 0.0
            return compute_stack_saturated_pixel_fraction(data, zero_order_cutout, plateau_ceiling)
        return compute_saturated_pixel_fraction(
            zero_order_cutout, self.camera_profile.pixel_saturation_level_adu.value
        )

    def _saturation_levels_for(self, image: Any) -> tuple[bool, float | None]:
        """Give what the saturation check needs from the whole image.

        Both answers are properties of the image, not of a star, and finding
        them reads every pixel, so they are found once per image.

        Parameters
        ----------
        image : `AstrometricsImage`
            The frame being read.

        Returns
        -------
        is_normalised : `bool`
            Whether the image is a Siril stack with values from 0 to 1
            (`is_normalised_stack_scale`).
        plateau_ceiling : `float` or `None`
            The stack's saturation plateau ceiling
            (`find_saturation_plateau_ceiling`), or `None` when it has none.
            Always `None` for an image that is not a normalised stack.
        """
        if self._saturation_levels_cache is not None and self._saturation_levels_cache[0] is image:
            return self._saturation_levels_cache[1], self._saturation_levels_cache[2]
        is_normalised = is_normalised_stack_scale(getattr(image, "header", None))
        plateau_ceiling = find_saturation_plateau_ceiling(image.data) if is_normalised else None
        self._saturation_levels_cache = (image, is_normalised, plateau_ceiling)
        return is_normalised, plateau_ceiling

    def _dispersion_overlay_geometry(
        self,
        center: tuple[float, float],
        extraction_radius: float,
        dispersion_angle_degrees: float | None = None,
    ) -> tuple[tuple[float, float, float, int], float]:
        """Map a center point into its spectrum trace's overlay rectangle.

        Both a processed star and a synthesized extended-target object
        need the same overlay: a rectangle spanning the dispersion trace,
        and the trace's rotated angle in image space.

        Parameters
        ----------
        center : `tuple` [`float`, `float`]
            The `(x, y)` pixel the trace is anchored to.
        extraction_radius : `float`
            The extraction aperture radius, in pixels.
        dispersion_angle_degrees : `float`, optional
            Overrides the instrument's current dispersion angle for this
            one calculation (restored afterward). Used when a star's own
            per-star auto-detected angle differs from whatever the
            instrument is currently configured with; omit it to use the
            instrument's angle as-is.

        Returns
        -------
        rectangle : `tuple` [`float`, `float`, `float`, `int`]
            `(mid_x, mid_y, length_px, aperture_px)` for the overlay box.
        dispersion_angle_deg : `float`
            The dispersion trace's angle in image space, in degrees.
        """
        offset_px = self.instrument.zero_order_offset_px
        len_px = self.instrument.expected_length_px
        mid_dist = offset_px + len_px / 2.0
        aperture_px = 2 * extraction_radius + 1

        if dispersion_angle_degrees is None:
            vec = self.instrument.get_dispersion_vector()
        else:
            old_angle = self.instrument.config.dispersion_angle_degrees
            self.instrument.config.dispersion_angle_degrees = dispersion_angle_degrees
            vec = self.instrument.get_dispersion_vector()
            self.instrument.config.dispersion_angle_degrees = old_angle

        cx = center[0] + self.config.dispersion_offset_x
        cy = center[1] + self.config.dispersion_offset_y
        mid_x = cx + mid_dist * vec[0]
        mid_y = cy + mid_dist * vec[1]

        rectangle = (float(mid_x), float(mid_y), float(len_px), int(aperture_px))
        dispersion_angle_deg = float(np.degrees(np.arctan2(vec[1], vec[0])))
        return rectangle, dispersion_angle_deg

    def measure_dispersion_trail(
        self,
        image: AstrometricsImage,
        star_pos: tuple[float, float],
        roi_half_width_px: float | None = None,
    ) -> tuple[float, float]:
        """Measure the tilt of a star's spectrum streak and how clear it is.

        It looks at the bright streak of the spectrum and calculates its exact
        angle, plus a contrast score saying whether there was really a
        streak there to measure.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture to measure the streak in.
        star_pos : `tuple` [`float`, `float`]
            Where the star is, `(x, y)`.
        roi_half_width_px : `float`, optional
            How far to each side of `star_pos`, across the dispersion axis,
            the measuring strip reaches. Shrink this (see
            `_safe_dispersion_angle_roi_half_width_px`) when another star's
            own trail could otherwise fall inside the same strip and bias
            the fit.

        Returns
        -------
        angle_deg : `float`
            The tilt of the camera, in degrees (0.0 when it could not be
            measured).
        contrast_sigma : `float`
            The typical height of the streak above the background, in noise
            sigmas, across the bands along the trail that show it. A visible
            streak scores in the hundreds; 0.0 when no streak could be
            followed (pure noise returns 0.0).
        """
        dispersion_angle_band_length_px = resolve(DISPERSION_ANGLE_BAND_LENGTH_PX).value
        dispersion_angle_minimum_band_sigma = resolve(DISPERSION_ANGLE_MINIMUM_BAND_SIGMA).value
        dispersion_angle_minimum_band_count = resolve(DISPERSION_ANGLE_MINIMUM_BAND_COUNT).value
        if roi_half_width_px is None:
            roi_half_width_px = resolve(DISPERSION_ANGLE_ROI_HALF_WIDTH_PX).value
        data = image.data
        x_star, y_star = star_pos

        offset_px = self.instrument.zero_order_offset_px
        length_px = self.instrument.expected_length_px
        orient = self.config.dispersion_orientation
        direc = self.config.dispersion_direction

        # Work in "along the trail" and "across the trail" coordinates so the
        # vertical and horizontal cases share one code path: for a vertical
        # trail rows run along it, for a horizontal one the image is
        # transposed so its columns do.
        if orient == "vertical":
            image_array = data
            along_star, across_star = y_star, x_star
        else:
            image_array = data.T
            along_star, across_star = x_star, y_star
        along_start = int(along_star + (offset_px if direc == "positive" else -offset_px - length_px))
        along_end = int(along_start + length_px)

        along_start, along_end = max(0, along_start), min(image_array.shape[0], along_end)
        if along_end <= along_start:
            return 0.0, 0.0

        # The strip that follows the trail can wander this far from the star's
        # own line, so the pixel block is cut wide enough to hold any of them.
        maximum_slope = float(np.tan(np.radians(resolve(DISPERSION_ANGLE_MAXIMUM_TILT_DEGREES).value)))
        reach_px = int(np.ceil(roi_half_width_px + maximum_slope * length_px))
        across_start = max(0, int(across_star - reach_px))
        across_end = min(image_array.shape[1], int(across_star + reach_px) + 1)
        if across_end <= across_start:
            return 0.0, 0.0

        along_coordinates = np.arange(along_start, along_end)
        pixel_block = image_array[along_start:along_end, across_start:across_end]

        # Follow the streak with a line (across = slope * along + intercept).
        # The block is cut into bands along the trail; in each band the
        # streak's
        # sideways position is the brightness-weighted centre of the pixels
        # within `roi_half_width_px` of the current line, and the line is then
        # refitted through those centres and the strips re-centred on it, until
        # it stops moving. A strip fixed on the star's own vertical line loses
        # a leaning trail (on M 57 it gave 1.6 degrees where the trail leans
        # about 2.9), and picking the brightest 5% of pixels in a strip that
        # follows the trail is biased by which pixels happen to be brightest
        # (+0.2 to +0.4 degrees on the Albireo and Vega stacks).
        background_level = float(np.median(pixel_block))
        noise_sigma = float(np.median(np.abs(pixel_block - background_level))) * MAD_TO_SIGMA
        if noise_sigma <= 0.0:
            noise_sigma = float(np.std(pixel_block))
        if noise_sigma <= 0.0:
            return 0.0, 0.0

        band_edges = np.arange(0, along_coordinates.size, dispersion_angle_band_length_px)
        offsets = np.arange(-int(np.ceil(roi_half_width_px)), int(np.ceil(roi_half_width_px)) + 1)
        # A narrow strip can only follow a trail it already overlaps, so the
        # search starts from the best of a few lines through the star, one per
        # candidate tilt (a real trail leans about the star's zero order).
        candidate_slopes = np.linspace(
            -maximum_slope, maximum_slope, resolve(DISPERSION_ANGLE_SEED_SLOPE_COUNT).value
        )
        seed_offsets = np.arange(-1, 2)
        seed_scores = []
        for candidate_slope in candidate_slopes:
            seed_centre = np.rint(across_star + candidate_slope * (along_coordinates - along_star)).astype(
                int
            )
            seed_columns = seed_centre[:, None] + seed_offsets[None, :] - across_start
            is_seed_inside = ((seed_columns >= 0) & (seed_columns < pixel_block.shape[1])).all(axis=1)
            if is_seed_inside.sum() < along_coordinates.size // 2:
                seed_scores.append(-np.inf)
                continue
            seed_rows = np.arange(along_coordinates.size)[is_seed_inside]
            seed_scores.append(float(pixel_block[seed_rows[:, None], seed_columns[is_seed_inside]].mean()))
        slope = float(candidate_slopes[int(np.argmax(seed_scores))])
        intercept = float(across_star - slope * along_star)
        band_contrasts: list[float] = []
        for _ in range(DISPERSION_ANGLE_MAXIMUM_REFIT_COUNT):
            band_middles = []
            band_centres = []
            band_signals = []
            band_contrasts = []
            for band_start in band_edges:
                rows = np.arange(
                    band_start,
                    min(band_start + dispersion_angle_band_length_px, along_coordinates.size),
                )
                if rows.size < dispersion_angle_band_length_px // 2:
                    continue
                line_centre = np.rint(intercept + slope * along_coordinates[rows]).astype(int)
                columns = line_centre[:, None] + offsets[None, :] - across_start
                is_inside_block = (columns >= 0) & (columns < pixel_block.shape[1])
                if not is_inside_block.all():
                    continue
                profile = pixel_block[rows[:, None], columns].mean(axis=0) - background_level
                band_noise = noise_sigma / np.sqrt(rows.size)
                if profile.max() < dispersion_angle_minimum_band_sigma * band_noise:
                    continue
                weights = np.clip(profile, 0.0, None)
                sideways_position = float((offsets * weights).sum() / weights.sum())
                band_middles.append(float(along_coordinates[rows].mean()))
                band_centres.append(float(line_centre.mean() + sideways_position))
                band_signals.append(float(weights.sum()))
                band_contrasts.append(float(profile.max() / band_noise))
            if len(band_middles) < dispersion_angle_minimum_band_count:
                return 0.0, 0.0
            try:
                fitted_slope, fitted_intercept = np.polyfit(
                    band_middles, band_centres, 1, w=np.sqrt(band_signals)
                )
            except DATA_ERRORS:
                # A fit that does not converge gives no trail.
                return 0.0, 0.0
            fitted_slope = float(np.clip(fitted_slope, -maximum_slope, maximum_slope))
            middle = float(along_coordinates.mean())
            centre_shift = abs((fitted_slope * middle + fitted_intercept) - (slope * middle + intercept))
            has_converged = (
                abs(fitted_slope - slope) < DISPERSION_ANGLE_REFIT_TOLERANCE and centre_shift < 0.5
            )
            slope, intercept = fitted_slope, float(fitted_intercept)
            if has_converged:
                break

        contrast_sigma = float(np.median(band_contrasts)) if band_contrasts else 0.0

        if orient == "vertical":
            # Vertical: slope is dx/dy. get_dispersion_vector()'s
            # 90-degree base angle for "vertical" means a positive
            # measured dx/dy slope must map to a *negative* angle
            # to reproduce that same slope -- unlike the horizontal
            # case below, this negation is required, not a bug.
            angle = -np.degrees(np.arctan(slope))
        else:
            # Horizontal: slope is dy/dx, and get_dispersion_vector()'s
            # 0-degree base angle for "horizontal" means the angle
            # must equal +arctan(slope) (no negation) to reproduce
            # this same measured slope when fed back through it.
            angle = np.degrees(np.arctan(slope))
        logger.debug("Auto-detected angle for star at %s: %.2f degrees", star_pos, angle)
        return float(angle), contrast_sigma

    def detect_dispersion_angle(
        self,
        image: AstrometricsImage,
        star_pos: tuple[float, float],
        roi_half_width_px: float | None = None,
    ) -> float:
        """Figure out exactly how much the camera is tilted.

        Parameters
        ----------
        image : `AstrometricsImage`
            The picture to measure the streak in.
        star_pos : `tuple` [`float`, `float`]
            Where the star is, `(x, y)`.
        roi_half_width_px : `float`, optional
            How far to each side of `star_pos` the measuring strip reaches;
            see `measure_dispersion_trail`.

        Returns
        -------
        angle_deg : `float`
            The tilt of the camera, in degrees.
        """
        if roi_half_width_px is None:
            roi_half_width_px = resolve(DISPERSION_ANGLE_ROI_HALF_WIDTH_PX).value
        return self.measure_dispersion_trail(image, star_pos, roi_half_width_px)[0]
