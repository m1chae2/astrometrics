"""Tells point sources (stars) from extended ones (cores, knots) in an image.

The star finder (DAOStarFinder) looks only for a bright, round blob. A
galaxy core, a bright knot of a spiral arm and a star all pass it. This
module takes the list of finder detections of one image and gives each a
probability of being a point source. It is the one place that decides it:
`find_unique_stars` and `find_run_stars` (on its viewing list) each call
`score_point_sources` once per search and drop the detections whose
probability is below `POINT_SOURCE_DROP_PROBABILITY`.

The method, in five steps:

1. Pick clean stars: bright, not saturated, far from any other detection and
   with the usual star concentration. They show what a point source looks
   like in this image.
2. Build the image's own star shape from them with photutils `EPSFBuilder`:
   one effective point-spread function (ePSF) for each cell of a 3 by 3 grid
   (the shape changes over the field), combined into a `GriddedPSFModel`.
   When a cell has too few clean stars, one ePSF for the whole image is
   used; when there are too few stars for that, nothing is tested.
3. Fit each detection with that shape (`PSFPhotometry`, one round, each
   detection on its own, so the cost grows in step with their number; a
   bright detection alone in its fit box and as concentrated as the clean
   stars passes without a fit, see `_clear_stars`). The fit gives ``qfit``
   (the fit residual, relative to the flux) and ``cfit`` (the residual of
   the central pixel, relative to the flux). A point source fits well, an
   extended source leaves a residual. The residual is not searched for more
   sources: on a bright star the small mismatch of the shape would be found
   as false sources inside the star itself.
4. Measure the signal-to-noise ratio of each detection in an aperture, with
   the background and the noise taken from a ring around the detection.
5. Turn ``qfit``, ``cfit`` and the signal-to-noise ratio into a probability
   with Bayes' rule, ``P = prior * L_star / (prior * L_star + (1 - prior) *
   L_ext)``, the same form the spectral line tests use.

How ``L_star`` and ``L_ext`` are built (both need no simulation on the
image itself):

- ``L_star`` is what a star measures. The noise alone sets it: ``qfit`` times
  the signal-to-noise ratio is about a constant, with a spread of its own, and
  ``cfit`` scatters by a constant over the signal-to-noise ratio (see
  `POINT_SOURCE_NOISE_QFIT_COEFFICIENT` and the two after it). The image's own
  clean stars add their star-to-star mismatch: how much worse than the noise
  predicts the shape of a clean star fits. It is the floor of ``qfit`` and the
  extra scatter of ``cfit``.
- ``L_ext`` is what a small galaxy measures. A fixed number of synthetic
  exponential disks, each the image's ePSF convolved with the disk, are put
  on a noise field and fitted by the same steps. The disk sizes run from
  `POINT_SOURCE_DISK_HALF_LIGHT_RADIUS_RANGE` of the star width, and the axis
  ratios from `POINT_SOURCE_DISK_MINIMUM_AXIS_RATIO` to 1. The mismatch floor
  is added the same way. This takes a few seconds on any image.

Each likelihood is a two-variable Student-t distribution (heavy tails, so a
point far from both lands on the nearer one) of ``log10(qfit)`` and
``cfit``, whose mean and covariance change with the signal-to-noise ratio.
A faint detection has noisy ``qfit`` and ``cfit``, so the two likelihoods
overlap and its probability stays near the prior, 0.5. A detection fainter
than `POINT_SOURCE_FIT_MINIMUM_SIGNAL_TO_NOISE` is therefore not fitted at
all: it keeps the prior and is marked untested. It still counts as a neighbor
when the clean stars and the star width are chosen.

A source whose pixels reach the saturation level is left out of the test: a
saturated core is cut flat, and the fit of a flat top says nothing about the
shape. When the flat top is wider than any star's (see
`POINT_SOURCE_SATURATED_PLATEAU_FWHM_LIMIT`) the source is an extended core
and is tested. When the saturation level is not known, no source is called
saturated and every source is tested.

Any failure of the star-shape build or of a fit keeps every detection
untested (probability 0.5), is logged at debug level and is returned as a
warning text, so the job can record it. Nothing raises, except
`RunAbandonedError` when the run was given up on: a cancel stops the shape
build, the fits and the wait for the workers.

The work can use several processor cores (the ``workers_per_job`` setting, see
`_worker_count`). The nine star-shape builds run one per process. Each long
list of fits is cut into blocks of the image, with a margin around each block
(see `_fit`), and each process fits one block at a time. The short list of
clean stars is cut into smaller blocks, so it too is spread over the processes.
The cut depends only on the detections, so the numbers are the same for one
worker and for many. With one worker, or when the caller is itself a worker
process, everything runs in this process. A caller that tests several lists, or
wants the processes started while it does other work, keeps one set of
processes for all its calls with `point_source_worker_pool`.
"""

import functools
import hashlib
import logging
import multiprocessing
import os
import threading
import time
import warnings
from collections import OrderedDict
from collections.abc import Callable, Generator, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from astropy.modeling.fitting import TRFLSQFitter
from astropy.nddata import NDData
from astropy.stats import SigmaClip
from astropy.table import Table
from photutils.aperture import ApertureStats, CircularAnnulus, CircularAperture, aperture_photometry
from photutils.background import LocalBackground, MedianBackground
from photutils.psf import (
    EPSFBuilder,
    GriddedPSFModel,
    ImagePSF,
    PSFPhotometry,
    extract_stars,
)
from scipy.ndimage import map_coordinates
from scipy.signal import fftconvolve
from scipy.spatial import cKDTree

from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_abandonment import CANCEL_POLL_SECONDS, raise_if_abandoned
from astrometricslib.foundation.system import lower_process_priority
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.quality.saturation import SATURATION_MASK_FRACTION_OF_CEILING
from astrometricslib.utilities.exceptions import DATA_ERRORS

logger = logging.getLogger(__name__)

__all__ = [
    "POINT_SOURCE_DROP_PROBABILITY",
    "STATUS_DROPPED",
    "STATUS_KEPT_BRIGHT_STAR",
    "STATUS_SATURATED",
    "STATUS_TESTED",
    "STATUS_UNTESTED",
    "PointSourceReport",
    "PointSourceScores",
    "measure_star_width",
    "point_source_settings",
    "point_source_worker_pool",
    "score_point_sources",
]

# What the test says about one detection.
STATUS_TESTED = "tested"
STATUS_SATURATED = "saturated"
STATUS_UNTESTED = "untested"
STATUS_DROPPED = "dropped"
# The test called it extended, but a bright catalog star sits on it, so it is
# kept (see `catalog_matching.keep_bright_star_detections`).
STATUS_KEPT_BRIGHT_STAR = "kept_bright_star"

_REGISTER_ENTRY = "AST-26"
# The targets the point-source test settings were partly measured on.
_MEASURED_ON = ("NGC 4438", "M 81", "M 13")


def _method_choice(
    name: str, default: Any, unit: str, description: str, role: ParameterRole, *, measured: bool = True
) -> TunedParameter:
    """Declare one value of the point-source test that is a method choice.

    Every value below was chosen from the NGC 4438 and M 81 studies; none is
    derived from the equipment, so each is a hardcoded method choice.

    Parameters
    ----------
    name : `str`
        The dotted name, ``astrometry.point_source_<what>``.
    default : `int`, `float` or `tuple`
        The value.
    unit : `str`
        Its unit.
    description : `str`
        One sentence saying what it does.
    role : `ParameterRole`
        What the value is used for.
    measured : `bool`, optional
        True when the studies set the value (partly measured on NGC 4438,
        M 81 and M 13); False when they only sanity-checked it, which leaves
        it a design estimate.

    Returns
    -------
    parameter : `TunedParameter`
        The declaration.
    """
    return TunedParameter(
        name=f"astrometry.point_source_{name}",
        default=default,
        unit=unit,
        description=description,
        role=role,
        source=ParameterSource.HARDCODED,
        kind=HardcodedKind.METHOD_CHOICE,
        register_entry=_REGISTER_ENTRY,
        status=EvidenceStatus.PARTLY_MEASURED if measured else EvidenceStatus.DESIGN_ESTIMATE,
        measured_on=_MEASURED_ON if measured else (),
    )


POINT_SOURCE_STAR_WIDTH_STAR_COUNT = _method_choice(
    "star_width_star_count",
    40,
    "stars",
    "How many of the brightest isolated, unsaturated detections give the star width.",
    ParameterRole.MEASUREMENT,
    measured=False,
)
POINT_SOURCE_STAR_WIDTH_ISOLATION_KERNELS = _method_choice(
    "star_width_isolation_kernels",
    3.5,
    "× finder kernel width",
    "A star used to measure the star width has no other detection closer than this.",
    ParameterRole.EXCLUSION_CRITERIA,
    measured=False,
)
# The first star width (brightest isolated detections) is replaced by the
# width of clean, star-like detections only when it is wider by more than this
# factor. Measured 2026-12-20 (first width / clean-star width): NGC 1499 1.02,
# M 13 1.01, NGC 7000 1.30 (6.2 px against 4.7 px, nebulosity widens the
# bright "isolated" detections). The limit sits between the two groups, so a
# normal field keeps its width and its test outcomes.
POINT_SOURCE_STAR_WIDTH_INFLATION_TOLERANCE = TunedParameter(
    name="astrometry.point_source_star_width_inflation_tolerance",
    default=1.1,
    unit="× clean-star width",
    description="Widest the first star width may be, against the clean stars' width, before that is used.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry=_REGISTER_ENTRY,
    status=EvidenceStatus.MEASURED,
    measured_on=("NGC 1499", "M 13", "NGC 7000"),
)
POINT_SOURCE_DROP_PROBABILITY = _method_choice(
    "drop_probability",
    0.05,
    "probability",
    "A detection is dropped as extended when its probability of being a point source is below this.",
    ParameterRole.EXCLUSION_CRITERIA,
)
POINT_SOURCE_PRIOR = _method_choice(
    "prior",
    0.5,
    "probability",
    "Probability that a detection is a point source before its shape is looked at.",
    ParameterRole.JUDGMENT,
)
POINT_SOURCE_GRID_CELLS_PER_SIDE = _method_choice(
    "grid_cells_per_side",
    3,
    "cells",
    "Cells along each side of the grid of star shapes (3 gives 3 by 3).",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_MINIMUM_STARS_PER_CELL = _method_choice(
    "minimum_stars_per_cell",
    25,
    "stars",
    "Fewest clean stars a grid cell needs for the grid to be used.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_MAXIMUM_STARS_PER_CELL = _method_choice(
    "maximum_stars_per_cell",
    40,
    "stars",
    "Most clean stars (the brightest) that build the star shape of one grid cell.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_MINIMUM_STARS_FOR_SINGLE_SHAPE = _method_choice(
    "minimum_stars_single_shape",
    40,
    "stars",
    "Fewest clean stars in the whole image for one star shape; below it nothing is tested.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_MAXIMUM_STARS_FOR_SINGLE_SHAPE = _method_choice(
    "maximum_stars_single_shape",
    150,
    "stars",
    "Most clean stars (the brightest) that build the one star shape of the whole image.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_CLEAN_MINIMUM_SIGNAL_TO_NOISE = _method_choice(
    "clean_minimum_signal_to_noise",
    40.0,
    "signal-to-noise",
    "Faintest detection (aperture signal-to-noise ratio) that counts as a clean star.",
    ParameterRole.EXCLUSION_CRITERIA,
    measured=False,
)
# A detection fainter than this aperture signal-to-noise ratio is not fitted:
# its probability is the prior and its status "untested". Such a detection
# has noisy qfit and cfit, so the two likelihoods overlap and its probability
# stays near the prior anyway. On the M 27 ZWO stack of 2026-12-16 nothing
# below 5 was dropped, in the separated list or the close-pair list (lowest
# probability 0.084 and 0.064, against the drop limit of 0.05); the first
# drops were at 5.3 and 5.7. There the floor skipped 7,959 of the 35,632
# detections of the close-pair list. The detection still counts as a
# neighbor when the clean stars and the star width are chosen.
POINT_SOURCE_FIT_MINIMUM_SIGNAL_TO_NOISE = TunedParameter(
    name="astrometry.point_source_fit_minimum_signal_to_noise",
    default=5.0,
    unit="signal-to-noise",
    description="Faintest detection (aperture signal-to-noise ratio) whose shape is fitted.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry=_REGISTER_ENTRY,
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)
POINT_SOURCE_CLEAN_ISOLATION_FWHM = _method_choice(
    "clean_isolation_fwhm",
    5.5,
    "× star width",
    "A clean star has no other detection closer than this many star widths.",
    ParameterRole.EXCLUSION_CRITERIA,
    measured=False,
)
POINT_SOURCE_CLEAN_MAXIMUM_PEAK_FRACTION = _method_choice(
    "clean_maximum_peak_fraction",
    0.5,
    "× saturation level",
    "A clean star's brightest pixel stays below this fraction of the saturation level.",
    ParameterRole.EXCLUSION_CRITERIA,
    measured=False,
)
POINT_SOURCE_CLEAN_CONCENTRATION_SIGMA = _method_choice(
    "clean_concentration_sigma",
    3.0,
    "σ",
    "A clean star's light concentration lies within this many robust σ of the median of the bright stars.",
    ParameterRole.EXCLUSION_CRITERIA,
    measured=False,
)
POINT_SOURCE_APERTURE_FWHM = _method_choice(
    "aperture_fwhm",
    2.5,
    "× star width",
    "Radius of the aperture of the signal-to-noise ratio.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_RING_FWHM_RANGE = _method_choice(
    "ring_fwhm_range",
    (3.5, 5.5),
    "× star width",
    "Inner and outer radius of the ring that gives the local background and noise.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_FIT_BOX_FWHM = _method_choice(
    "fit_box_fwhm",
    3.3,
    "× star width",
    "Side of the box of pixels the star-shape fit uses (rounded to an odd number of pixels).",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_FIT_APERTURE_FWHM = _method_choice(
    "fit_aperture_fwhm",
    1.1,
    "× star width",
    "Radius of the aperture that gives the fit its starting flux.",
    ParameterRole.MEASUREMENT,
)
# Cheap pre-pass: a detection that is bright, alone in its fit box and shaped
# like the clean stars is called a point source without a fit; the fit decides
# every other detection (see `_clear_stars`). The values were set on NGC 1499
# (Nikon) and M 13 (ZWO, 2026-12-20) against the fit of every detection. Among
# the isolated, tested detections with signal-to-noise 40 or more and a
# concentration within 1 robust sigma of the clean stars (NGC 1499: 594 of
# 5,456, M 13: 566 of 3,551), the fit would have dropped 0.17% and 0.35%
# (probability below the drop limit). With 2 sigma it was 1.1% and 0.5%, and
# with 3 sigma 2.7% and 0.8%, so 1 sigma it is. Their fit probabilities had
# medians of 0.89 and 0.99, so they get 0.9, under both.
POINT_SOURCE_PREPASS_MINIMUM_SIGNAL_TO_NOISE = TunedParameter(
    name="astrometry.point_source_prepass_minimum_signal_to_noise",
    default=40.0,
    unit="signal-to-noise",
    description="Faintest detection (signal-to-noise ratio) that can pass without a fit.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry=_REGISTER_ENTRY,
    status=EvidenceStatus.MEASURED,
    measured_on=("NGC 1499", "M 13"),
)
POINT_SOURCE_PREPASS_CONCENTRATION_SIGMA = TunedParameter(
    name="astrometry.point_source_prepass_concentration_sigma",
    default=1.0,
    unit="σ",
    description="Concentration distance from the clean stars (robust σ) that passes without a fit.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry=_REGISTER_ENTRY,
    status=EvidenceStatus.MEASURED,
    measured_on=("NGC 1499", "M 13"),
)
POINT_SOURCE_PREPASS_PROBABILITY = TunedParameter(
    name="astrometry.point_source_prepass_probability",
    default=0.9,
    unit="probability",
    description="The point-source probability given to a detection that passes without a fit.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry=_REGISTER_ENTRY,
    status=EvidenceStatus.MEASURED,
    measured_on=("NGC 1499", "M 13"),
)
# The backstop of the fit cost: when no block of fits finishes for this long,
# the blocks still running are stopped and their detections left untested.
# A normal block of about 150 detections takes about a second (NGC 1499 and
# M 13: 9,800 and 5,600 detections in 85 to 96 s on one core, including the
# star-shape build); 600 s is hundreds of times that, so only a stuck block
# meets it. A design estimate, not measured.
POINT_SOURCE_BLOCK_TIME_LIMIT = TunedParameter(
    name="astrometry.point_source_block_time_limit",
    default=600.0,
    unit="s",
    description="Longest wait for a block of fits; blocks still running after it are left untested.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry=_REGISTER_ENTRY,
    status=EvidenceStatus.DESIGN_ESTIMATE,
    measured_on=(),
)
POINT_SOURCE_LOCAL_BACKGROUND_FWHM_RANGE = _method_choice(
    "local_background_fwhm_range",
    (2.5, 4.5),
    "× star width",
    "Inner and outer radius of the ring whose median is the local background of each fit.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_SHAPE_STAMP_FWHM = _method_choice(
    "shape_stamp_fwhm",
    9.3,
    "× star width",
    "Side of the cutout of each clean star the star shape is built from (rounded to an odd number).",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_SHAPE_OVERSAMPLING = _method_choice(
    "shape_oversampling",
    4,
    "samples per pixel",
    "How finely the star shape is sampled across one pixel.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_SHAPE_MAXIMUM_ITERATIONS = _method_choice(
    "shape_maximum_iterations",
    12,
    "iterations",
    "Most rounds the star-shape builder runs.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_NOISE_QFIT_COEFFICIENT = _method_choice(
    "noise_qfit_coefficient",
    4.4,
    "qfit × signal-to-noise",
    "What the noise alone sets: a star's qfit times its signal-to-noise ratio.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_NOISE_LOG_QFIT_SCATTER = _method_choice(
    "noise_log_qfit_scatter",
    0.10,
    "dex",
    "Scatter of a star's log10(qfit) about the noise prediction.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_NOISE_CFIT_COEFFICIENT = _method_choice(
    "noise_cfit_coefficient",
    0.058,
    "× 1 / signal-to-noise",
    "Scatter of a star's cfit: this value over its signal-to-noise ratio.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_DISK_HALF_LIGHT_RADIUS_RANGE = _method_choice(
    "disk_half_light_radius_range",
    (0.1, 1.2),
    "× star width",
    "Range of half-light radii of the synthetic disks that stand for small galaxies.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_DISK_MINIMUM_AXIS_RATIO = _method_choice(
    "disk_minimum_axis_ratio",
    0.3,
    "ratio",
    "Flattest axis ratio of the synthetic disks.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_SYNTHETIC_DISK_COUNT = _method_choice(
    "synthetic_disk_count",
    1500,
    "disks",
    "How many synthetic disks make the extended likelihood.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_SATURATED_PLATEAU_FWHM_LIMIT = _method_choice(
    "saturated_plateau_fwhm_limit",
    4.0,
    "× star width",
    "A saturated source is exempt only when its flat top has a radius at most this; a wider one is tested.",
    ParameterRole.EXCLUSION_CRITERIA,
    measured=False,
)

POINT_SOURCE_STUDENT_DEGREES_OF_FREEDOM = _method_choice(
    "student_degrees_of_freedom",
    5.0,
    "degrees of freedom",
    "Tail weight of the Student-t likelihoods: fewer degrees give heavier tails.",
    ParameterRole.JUDGMENT,
)
POINT_SOURCE_SNR_KERNEL_WIDTH_DEX = _method_choice(
    "snr_kernel_width_dex",
    0.13,
    "dex",
    "Width of the window in log10 signal-to-noise that smooths the likelihood tables.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_MISMATCH_WINDOW_DEX = _method_choice(
    "mismatch_window_dex",
    0.12,
    "dex",
    "Clean stars this close in log10 signal-to-noise give a star's shape mismatch.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_MISMATCH_MINIMUM_SAMPLES = _method_choice(
    "mismatch_minimum_samples",
    8,
    "stars",
    "Fewest clean stars in a window before the nearest ones are used instead.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_MISMATCH_NEAREST_SAMPLES = _method_choice(
    "mismatch_nearest_samples",
    30,
    "stars",
    "How many of the nearest clean stars give the mismatch where a window is short.",
    ParameterRole.MEASUREMENT,
)
POINT_SOURCE_MINIMUM_NOISE_FRACTION = _method_choice(
    "minimum_noise_fraction",
    0.5,
    "× image noise",
    "Least local noise, as a share of the image's noise, so a blank border is not noiseless.",
    ParameterRole.MEASUREMENT,
)

# Structure of the method, not tuned values.
_LOG_SNR_GRID = np.arange(0.2, 2.95, 0.1)
_LOG_SNR_FLOOR = 0.3
_CFIT_FLOOR_WINDOW_DEX = 0.15
_CFIT_FLOOR_GRID = np.arange(0.4, 2.9, 0.2)
_SYNTHETIC_STAR_COUNT = 6000
_SYNTHETIC_LOG_SNR_RANGE = (0.2, 2.85)
_CONCENTRATION_INNER_FWHM = 1.0
_SIGMA_CLIP_ITERATIONS = 3
_RANDOM_SEED = 20261129
_CACHE_SIZE = 4
_STAR_WIDTH_MINIMUM_STARS = 5
# The second pass of the star width looks at this many times the star count
# of the brightest far-from-neighbor detections, then keeps the star-like ones.
_STAR_WIDTH_POOL_FACTOR = 3
# About how many detections one block of a fit holds. A list shorter than two
# blocks is fitted whole. The block count depends only on the list, never on
# the number of workers, so the numbers do not depend on it either.
_SOURCES_PER_BLOCK = 150
# About how many detections one block of the clean-star fit holds. The clean
# stars are a short list (a few hundred), so blocks of 150 would make only one
# to three blocks and leave most workers idle. Small blocks spread the list
# over the workers. As for `_SOURCES_PER_BLOCK`, the count depends only on the
# list, not on the number of workers, so the numbers do not depend on it.
# Smaller blocks change the image parts and the fit groups slightly: measured
# on M 27 (2026-12-16), the probabilities moved by a median of 1.4e-7 and one
# detection by 0.22, no detection changed between kept and dropped, and the
# star search took about 22 s less.
_CLEAN_SOURCES_PER_BLOCK = 20
# How often a worker process checks that its parent is alive, in seconds.
_PARENT_CHECK_SECONDS = 5.0


@dataclass(frozen=True)
class PointSourceScores:
    """The point-source scores of a list of detections.

    Parameters
    ----------
    probability : `numpy.ndarray`
        The probability that each detection is a point source (0.5 when it
        was not tested).
    qfit : `numpy.ndarray`
        The fit residual relative to the flux of each detection (NaN when
        not fitted).
    cfit : `numpy.ndarray`
        The central-pixel residual relative to the flux (NaN when not
        fitted).
    snr : `numpy.ndarray`
        The aperture signal-to-noise ratio (NaN when not measured).
    status : `list` [`str`]
        ``"tested"``, ``"saturated"`` (exempt) or ``"untested"``.
    method : `str`
        ``"grid"`` (star shape varying over a grid), ``"single"`` (one star
        shape) or ``"none"`` (no test was possible).
    warning : `str` or `None`
        A sentence for the job's warnings when the test fell back to one
        shape, could not run, or failed; `None` when it ran as designed.
    """

    probability: np.ndarray
    qfit: np.ndarray
    cfit: np.ndarray
    snr: np.ndarray
    status: list[str]
    method: str
    warning: str | None = None


@dataclass
class PointSourceReport:
    """What the point-source test did to one list of detections.

    Parameters
    ----------
    dropped : `list` [`dict`]
        The detections removed as extended, each with its
        ``point_source`` scores (status ``"dropped"``) and ``drop_reason``.
    warnings : `list` [`str`]
        Sentences for the job's warnings: a fallback, a failure, or the
        number of detections dropped.
    method : `str`
        ``"grid"``, ``"single"`` or ``"none"``.
    tested_count : `int`
        How many detections were tested (not saturated, not untested).
    """

    dropped: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    method: str = "none"
    tested_count: int = 0


@dataclass
class _Fixture:
    """What is built once for one image and reused: the shape, the likelihoods.

    Parameters
    ----------
    method : `str`
        ``"grid"``, ``"single"`` or ``"none"``.
    warning : `str` or `None`
        The warning of the build, if any.
    model : `object` or `None`
        The star shape to fit with.
    likelihoods : `_Likelihoods` or `None`
        The star and extended likelihoods.
    measured : `dict`
        The measurements already made, by rounded position.
    concentration_median, concentration_sigma : `float`
        The median and the robust spread (1.4826 times the median absolute
        deviation) of the light concentration of the clean stars; NaN when
        there are too few to say. The pre-pass compares with them.
    """

    method: str
    warning: str | None
    model: Any = None
    likelihoods: _Likelihoods | None = None
    concentration_median: float = np.nan
    concentration_sigma: float = np.nan
    measured: dict[tuple[float, float], tuple[float, float, float]] = field(default_factory=dict)


@dataclass
class _Likelihoods:
    """The two Gaussian descriptions of (log10 qfit, cfit) over log10 S/N.

    Parameters
    ----------
    mean : `dict` [`str`, `numpy.ndarray`]
        For ``"star"`` and ``"extended"``, the mean on `_LOG_SNR_GRID`,
        shape (grid, 2).
    covariance : `dict` [`str`, `numpy.ndarray`]
        The covariance on the grid, shape (grid, 2, 2).
    """

    mean: dict[str, np.ndarray]
    covariance: dict[str, np.ndarray]


_fixture_cache: OrderedDict[tuple, _Fixture] = OrderedDict()


def _worker_count() -> int:
    """Say how many worker processes the test may use.

    The setting is ``workers_per_job`` in ``[Processing.Parallelism]``: a
    whole number, or ``"auto"``. `resolve_worker_counts` holds the number
    within the processor cores and the free memory. 1 means no extra
    process. Inside a worker process (a batch job) the answer is always 1,
    so pools are never nested.

    Returns
    -------
    count : `int`
        The number of worker processes; 1 for the serial path.
    """
    if multiprocessing.parent_process() is not None:
        return 1
    from astrometricslib.foundation.config import get_configuration
    from astrometricslib.utilities.concurrency import resolve_worker_counts

    return resolve_worker_counts("1", get_configuration().get_workers_per_job()).inner_worker_count


class _WorkerPool:
    """Run tasks in worker processes, started when the first task needs them.

    Parameters
    ----------
    worker_count : `int`
        The number of worker processes. 1 means every task runs in this
        process and no pool is ever made.

    Notes
    -----
    The workers are started with "spawn", as `parallel_batch` does: a forked
    child inherits the native-library state of the parent, which does not
    always survive. A worker gets everything it needs in its task, never the
    settings or the configuration of the parent. A task that raises an error
    raises it here, like a task run in this process. A pool that cannot run
    at all falls back to this process.
    """

    def __init__(self, worker_count: int) -> None:
        """Remember the size; start nothing."""
        self.worker_count = worker_count
        self._executor: ProcessPoolExecutor | None = None
        self.timed_out_blocks = 0

    @property
    def parallel(self) -> bool:
        """Say whether tasks go to other processes."""
        return self.worker_count > 1

    def _new_executor(self) -> ProcessPoolExecutor:
        """Make the process pool; its processes start with the first tasks.

        Returns
        -------
        executor : `ProcessPoolExecutor`
            The pool.
        """
        from astrometricslib.foundation.config import get_configuration

        return ProcessPoolExecutor(
            max_workers=self.worker_count,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=_start_worker,
            initargs=(get_configuration().get_worker_niceness(), os.getpid()),
        )

    def start(self) -> None:
        """Start the worker processes now, without waiting for them.

        Each process loads this module (a few seconds each), so starting them
        while the caller still finds the stars saves that wait later. A
        process that cannot start makes the first `map` fall back to this
        process, as it would without the early start.
        """
        if not self.parallel or self._executor is not None:
            return
        self._executor = self._new_executor()
        try:
            for _ in range(self.worker_count):
                self._executor.submit(_warm_up)
        except (BrokenProcessPool, OSError, RuntimeError) as error:
            logger.debug("The point-source workers could not be started early: %s", error)

    def map(self, function: Callable[[Any], Any], tasks: list[Any]) -> list[Any]:
        """Run ``function`` on each task and give the results in task order.

        Parameters
        ----------
        function : `Callable`
            A module-level function of one argument.
        tasks : `list`
            The arguments, each small enough to send to a process.

        Returns
        -------
        results : `list`
            One result per task, in the order of ``tasks``; `None` for a task
            that did not finish (see Notes).

        Notes
        -----
        Tasks sent to other processes have a time limit,
        `POINT_SOURCE_BLOCK_TIME_LIMIT`: when no task finishes for that long,
        the tasks still running or waiting give `None`, and the worker
        processes are stopped (a new set starts with the next call). A task
        run in this process has no limit. The wait looks for a cancel every
        `CANCEL_POLL_SECONDS`, because a worker process cannot see it. When
        the wait ends with an error (for example a cancelled job), the
        workers are stopped, so no process is left running a long fit.
        """
        if not self.parallel or len(tasks) < 2:
            return [function(task) for task in tasks]
        if self._executor is None:
            self._executor = self._new_executor()
        executor = self._executor
        try:
            futures = [executor.submit(function, task) for task in tasks]
            pending: set[Future] = set(futures)
            limit = float(resolve(POINT_SOURCE_BLOCK_TIME_LIMIT).value)
            try:
                last_finished = time.monotonic()
                while pending:
                    raise_if_abandoned()
                    finished, pending = wait(
                        pending, timeout=min(limit, CANCEL_POLL_SECONDS), return_when=FIRST_COMPLETED
                    )
                    if finished:
                        last_finished = time.monotonic()
                    elif time.monotonic() - last_finished >= limit:
                        break
            except BaseException:
                self._stop_workers()
                raise
            if pending:
                logger.warning(
                    "No point-source block finished in %.0f s; %d of %d blocks are left untested.",
                    limit,
                    len(pending),
                    len(tasks),
                )
                self._stop_workers()
                self.timed_out_blocks += len(pending)
            return [None if future in pending else future.result() for future in futures]
        except (BrokenProcessPool, OSError) as error:
            # The workers could not start or died (for example a script with no
            # ``if __name__ == "__main__"`` guard, which a spawned worker
            # cannot import, or a worker killed for memory). The numbers do
            # not depend on where a task runs, so run them here.
            logger.warning(
                "The point-source test could not use worker processes (%s); using this one.", error
            )
            self.close()
            self.worker_count = 1
            return [function(task) for task in tasks]

    def _stop_workers(self) -> None:
        """Stop the worker processes now, even in the middle of a task."""
        if self._executor is not None:
            executor, self._executor = self._executor, None
            executor.terminate_workers()
            executor.shutdown(wait=False, cancel_futures=True)

    def close(self) -> None:
        """Stop the worker processes, if any were started."""
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=True)
            self._executor = None


def _start_worker(niceness: int, parent_process_id: int) -> None:
    """Prepare a worker process: lower its priority and tie it to its parent.

    A worker whose parent ends (a killed or restarted backend) would otherwise
    go on with its task, at full speed, with nobody to take the result. A
    small thread checks every few seconds that the parent is still the
    parent, and ends the worker when it is not.

    Parameters
    ----------
    niceness : `int`
        The priority to lower the worker to (`lower_process_priority`).
    parent_process_id : `int`
        The process id of the process that started the worker.
    """
    lower_process_priority(niceness)

    def watch() -> None:
        """End this process when its parent has gone."""
        while True:
            time.sleep(_PARENT_CHECK_SECONDS)
            if os.getppid() != parent_process_id:
                os._exit(1)

    threading.Thread(target=watch, daemon=True, name="parent-watch").start()


def _warm_up() -> int:
    """Do nothing in a worker process but load this module.

    Returns
    -------
    process_id : `int`
        The worker's process id.
    """
    return os.getpid()


# The pool of the `point_source_worker_pool` block the caller is in, if any.
_shared_pool: ContextVar[_WorkerPool | None] = ContextVar("point_source_worker_pool", default=None)


@contextmanager
def point_source_worker_pool(start: bool = True) -> Generator[None]:
    """Keep one set of worker processes for every test inside the block.

    Without it, each `score_point_sources` call starts its own processes and
    stops them at its end. Inside it, every call uses the block's processes,
    and the processes stop when the block ends, also when it ends with an
    error. A block inside another uses the outer block's processes.

    Parameters
    ----------
    start : `bool`, optional
        Start the processes at once (see `_WorkerPool.start`), so they are
        ready when the first test needs them. `False` starts them with the
        first test, if one comes.

    Yields
    ------
    None
        The block runs with the shared processes.
    """
    if _shared_pool.get() is not None:
        yield
        return
    pool = _WorkerPool(_worker_count())
    token = _shared_pool.set(pool)
    try:
        if start:
            pool.start()
        yield
    finally:
        _shared_pool.reset(token)
        pool.close()


def _crop(image: np.ndarray, points: np.ndarray, pad: float) -> tuple[np.ndarray, int, int]:
    """Cut the part of an image around some points, so a worker gets only that.

    Parameters
    ----------
    image : `numpy.ndarray`
        The image.
    points : `numpy.ndarray`
        Zero-based (x, y), shape (n, 2).
    pad : `float`
        How far around the outermost points to keep, in pixels.

    Returns
    -------
    crop : `numpy.ndarray`
        A copy of the pixels.
    left, bottom : `int`
        The image column and row of the crop's first pixel. Whole pixels, so
        subtracting them from a position changes no fraction of it.
    """
    left = max(0, int(np.floor(points[:, 0].min() - pad)))
    bottom = max(0, int(np.floor(points[:, 1].min() - pad)))
    right = min(image.shape[1], int(np.ceil(points[:, 0].max() + pad)) + 1)
    top = min(image.shape[0], int(np.ceil(points[:, 1].max() + pad)) + 1)
    return np.array(image[bottom:top, left:right]), left, bottom


def _split_into_blocks(positions: np.ndarray, block_count: int) -> list[np.ndarray]:
    """Cut the detections into blocks of about equal count.

    The block with the most detections is cut at the median of its wider
    direction, again and again, until there are ``block_count`` blocks.

    Parameters
    ----------
    positions : `numpy.ndarray`
        Zero-based (x, y), shape (n, 2).
    block_count : `int`
        How many blocks to make.

    Returns
    -------
    blocks : `list` [`numpy.ndarray`]
        The indices of each block's detections.
    """
    blocks = [np.arange(len(positions))]
    while len(blocks) < block_count:
        largest = max(range(len(blocks)), key=lambda index: len(blocks[index]))
        members = blocks.pop(largest)
        spread = np.ptp(positions[members], axis=0)
        ordered = members[np.argsort(positions[members, int(spread[1] > spread[0])], kind="stable")]
        blocks += [ordered[: len(ordered) // 2], ordered[len(ordered) // 2 :]]
    return blocks


def clear_point_source_cache() -> None:
    """Forget every image's built star shape and measurements."""
    _fixture_cache.clear()


def point_source_settings() -> dict[str, Any]:
    """List every value the test depends on, as plain data.

    A saved detection list is valid only for the settings it was made with
    (see `detections._finder_settings`), and the kept star shape is valid only
    for the same ones.

    Returns
    -------
    settings : `dict` [`str`, `object`]
        The parameter name and its resolved value, a list for a pair.
    """
    settings: dict[str, Any] = {}
    for name in sorted(globals()):
        parameter = globals()[name]
        if name.startswith("POINT_SOURCE_") and isinstance(parameter, TunedParameter):
            value = resolve(parameter).value
            settings[parameter.name] = list(value) if isinstance(value, tuple) else value
    return settings


def _settings_signature() -> tuple:
    """List every value the test depends on, as a cache key.

    Returns
    -------
    signature : `tuple`
        The resolved value of each parameter of this module.
    """
    return tuple(repr(value) for value in point_source_settings().values())


def _position_key(position: np.ndarray) -> tuple[float, float]:
    """Make the key a detection's measurement is kept under.

    Parameters
    ----------
    position : `numpy.ndarray`
        Zero-based (x, y).

    Returns
    -------
    key : `tuple` [`float`, `float`]
        The position rounded to a hundredth of a pixel.
    """
    return (round(float(position[0]), 2), round(float(position[1]), 2))


def _odd_pixels(value: float, minimum: int = 3) -> int:
    """Round a size in pixels to the nearest odd whole number.

    Parameters
    ----------
    value : `float`
        The size.
    minimum : `int`, optional
        The smallest result.

    Returns
    -------
    size : `int`
        An odd number of at least `minimum`.
    """
    size = round(value)
    if size % 2 == 0:
        size += 1
    return max(size, minimum)


def _positions(sources: Sequence[dict[str, Any]]) -> np.ndarray:
    """Read the zero-based (x, y) of each detection.

    Parameters
    ----------
    sources : `Sequence` [`dict`]
        The detections.

    Returns
    -------
    positions : `numpy.ndarray`
        Shape (n, 2).
    """
    return np.array(
        [
            [
                float(source.get("x_centroid", source.get("xcentroid"))),
                float(source.get("y_centroid", source.get("ycentroid"))),
            ]
            for source in sources
        ],
        dtype=float,
    ).reshape(-1, 2)


def _local_noise_map(image: np.ndarray, noise: float, box: int) -> np.ndarray:
    """Estimate how the pixel noise changes across the image.

    The noise is read from the difference between neighboring pixels, which
    removes a smooth sky gradient and the smooth light of a galaxy but keeps
    the noise, including the photon noise of a bright galaxy. The median of
    the absolute differences in each box of `box` pixels is scaled so that the
    median of the whole map equals `noise`, the image's own estimate of its
    background noise. That keeps the noise of a stack, whose neighboring
    pixels are correlated, on the scale `noise` has.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    noise : `float`
        The pixel noise of the image's background.
    box : `int`
        The side of one box of the map in pixels.

    Returns
    -------
    mesh : `numpy.ndarray`
        The noise of each box, shape (rows, columns). A box is never given
        less than `POINT_SOURCE_MINIMUM_NOISE_FRACTION` of `noise`, so a
        blank border does not read as noiseless.
    """
    differences = np.abs(np.diff(image, axis=1))
    rows, columns = differences.shape[0] // box, differences.shape[1] // box
    if rows < 1 or columns < 1:
        return np.full((1, 1), noise)
    trimmed = differences[: rows * box, : columns * box].reshape(rows, box, columns, box)
    mesh = np.median(trimmed, axis=(1, 3))
    middle = float(np.median(mesh))
    if not np.isfinite(middle) or middle <= 0:
        return np.full((rows, columns), noise)
    return np.clip(
        mesh * (noise / middle), float(resolve(POINT_SOURCE_MINIMUM_NOISE_FRACTION).value) * noise, None
    )


def _noise_at(mesh: np.ndarray, positions: np.ndarray, box: int) -> np.ndarray:
    """Read the noise map at positions, interpolating between box centers.

    Parameters
    ----------
    mesh : `numpy.ndarray`
        The map from `_local_noise_map`.
    positions : `numpy.ndarray`
        Zero-based (x, y), shape (n, 2).
    box : `int`
        The side of one box in pixels.

    Returns
    -------
    noise : `numpy.ndarray`
        The noise at each position.
    """
    coordinates = np.array([(positions[:, 1] - 0.5 * box) / box, (positions[:, 0] - 0.5 * box) / box])
    return map_coordinates(mesh, coordinates, order=1, mode="nearest")


def _ring_statistics(
    image: np.ndarray, positions: np.ndarray, width: float, noise: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Measure each detection's signal-to-noise ratio and its local noise.

    The signal is the sum in a circle of radius `POINT_SOURCE_APERTURE_FWHM`
    star widths, less the local background (the sigma-clipped median of the
    ring from `POINT_SOURCE_RING_FWHM_RANGE`) times the circle's pixel count.
    The pixel noise ``sigma`` is the local one (`_local_noise_map`), not one
    number for the whole image, so a detection on a bright galaxy has the
    larger noise it really has, while the galaxy's smooth light does not
    count as noise.
    The noise of the sum is ``sigma * sqrt(n * (1 + n / n_ring))`` for a circle
    of ``n`` pixels and a ring of ``n_ring`` pixels: the pixel noise over the
    circle plus the error of the background level.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    positions : `numpy.ndarray`
        Zero-based (x, y) of each detection, shape (n, 2).
    width : `float`
        The star width (FWHM) in pixels.
    noise : `float`
        The image's overall background noise, the scale of the local one.

    Returns
    -------
    snr : `numpy.ndarray`
        The signal-to-noise ratio.
    background : `numpy.ndarray`
        The local background level.
    local_noise : `numpy.ndarray`
        The local pixel noise.
    """
    aperture_radius = float(resolve(POINT_SOURCE_APERTURE_FWHM).value) * width
    ring_inner, ring_outer = (float(value) * width for value in resolve(POINT_SOURCE_RING_FWHM_RANGE).value)
    aperture = CircularAperture(positions, aperture_radius)
    ring = CircularAnnulus(positions, r_in=ring_inner, r_out=ring_outer)
    ring_stats = ApertureStats(image, ring, sigma_clip=SigmaClip(sigma=3.0, maxiters=5))
    background = np.nan_to_num(np.asarray(ring_stats.median, dtype=float), nan=0.0)
    box = max(round(ring_outer), 8)
    local_noise = _noise_at(_local_noise_map(image, noise, box), positions, box)
    total = np.asarray(aperture_photometry(image, aperture)["aperture_sum"], dtype=float)
    pixel_count = float(aperture.area)
    ring_pixels = float(ring.area)
    signal = total - background * pixel_count
    sum_noise = local_noise * np.sqrt(pixel_count * (1.0 + pixel_count / ring_pixels))
    return signal / sum_noise, background, local_noise


def _clean_star_indices(
    image: np.ndarray,
    positions: np.ndarray,
    snr: np.ndarray,
    width: float,
    saturation_level: float | None,
) -> np.ndarray:
    """Pick the clean stars: bright, unsaturated, isolated and star-like.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    positions : `numpy.ndarray`
        Zero-based (x, y) of each detection.
    snr : `numpy.ndarray`
        The signal-to-noise ratio of each detection.
    width : `float`
        The star width in pixels.
    saturation_level : `float` or `None`
        The level at which pixels saturate, or `None` when unknown.

    Returns
    -------
    indices : `numpy.ndarray`
        Indices into the detections, brightest first. A detection is clean when
        its signal-to-noise ratio reaches
        `POINT_SOURCE_CLEAN_MINIMUM_SIGNAL_TO_NOISE`, no other detection is
        within `POINT_SOURCE_CLEAN_ISOLATION_FWHM` star widths, its box stays
        below `POINT_SOURCE_CLEAN_MAXIMUM_PEAK_FRACTION` of the saturation
        level, it is far enough from the image edge to cut a stamp, and its
        concentration (the share of its light inside one star width of the
        light inside the aperture) lies within
        `POINT_SOURCE_CLEAN_CONCENTRATION_SIGMA` robust sigma of the median of
        the others.
    """
    height, width_px = image.shape
    margin = _odd_pixels(float(resolve(POINT_SOURCE_SHAPE_STAMP_FWHM).value) * width) // 2 + 2
    keep = (
        np.isfinite(snr)
        & (snr >= float(resolve(POINT_SOURCE_CLEAN_MINIMUM_SIGNAL_TO_NOISE).value))
        & (positions[:, 0] >= margin)
        & (positions[:, 0] <= width_px - 1 - margin)
        & (positions[:, 1] >= margin)
        & (positions[:, 1] <= height - 1 - margin)
    )
    if len(positions) > 1:
        nearest = cKDTree(positions).query(positions, k=2)[0][:, 1]
        keep &= nearest > float(resolve(POINT_SOURCE_CLEAN_ISOLATION_FWHM).value) * width
    candidates = np.flatnonzero(keep)
    if candidates.size == 0:
        return candidates
    if saturation_level is not None:
        limit = float(resolve(POINT_SOURCE_CLEAN_MAXIMUM_PEAK_FRACTION).value) * saturation_level
        half = max(round(width), 1)
        unsaturated = [
            candidate for candidate in candidates if _box_maximum(image, positions[candidate], half) < limit
        ]
        candidates = np.asarray(unsaturated, dtype=int)
        if candidates.size == 0:
            return candidates
    concentration = _concentration(image, positions[candidates], width)
    clipped = SigmaClip(
        sigma=float(resolve(POINT_SOURCE_CLEAN_CONCENTRATION_SIGMA).value), maxiters=_SIGMA_CLIP_ITERATIONS
    )(concentration)
    candidates = candidates[~np.ma.getmaskarray(clipped) & np.isfinite(concentration)]
    return candidates[np.argsort(-snr[candidates])]


def _box_maximum(image: np.ndarray, position: np.ndarray, half: int) -> float:
    """Give the brightest pixel in a box around a position.

    Parameters
    ----------
    image : `numpy.ndarray`
        The image.
    position : `numpy.ndarray`
        Zero-based (x, y).
    half : `int`
        Half the box side in pixels.

    Returns
    -------
    maximum : `float`
        The largest finite pixel of the box, `-inf` when there is none.
    """
    column, row = round(position[0]), round(position[1])
    box = image[max(row - half, 0) : row + half + 1, max(column - half, 0) : column + half + 1]
    finite = box[np.isfinite(box)]
    return float(finite.max()) if finite.size else -np.inf


def _concentration(image: np.ndarray, positions: np.ndarray, width: float) -> np.ndarray:
    """Measure how concentrated each detection's light is.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    positions : `numpy.ndarray`
        Zero-based (x, y), shape (n, 2).
    width : `float`
        The star width in pixels.

    Returns
    -------
    concentration : `numpy.ndarray`
        The sum inside one star width divided by the sum inside the
        signal-to-noise aperture. Stars all share nearly one value.
    """
    inner = aperture_photometry(image, CircularAperture(positions, _CONCENTRATION_INNER_FWHM * width))
    outer = aperture_photometry(
        image, CircularAperture(positions, float(resolve(POINT_SOURCE_APERTURE_FWHM).value) * width)
    )
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.asarray(inner["aperture_sum"], dtype=float) / np.asarray(outer["aperture_sum"], dtype=float)


def _build_epsf(image: np.ndarray, positions: np.ndarray, width: float) -> Any:
    """Build one effective point-spread function from clean stars.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    positions : `numpy.ndarray`
        Zero-based (x, y) of the clean stars.
    width : `float`
        The star width in pixels.

    Returns
    -------
    epsf : `photutils.psf.ImagePSF`
        The star shape.
    """
    return _build_epsf_from(
        image,
        positions,
        _odd_pixels(float(resolve(POINT_SOURCE_SHAPE_STAMP_FWHM).value) * width),
        int(resolve(POINT_SOURCE_SHAPE_OVERSAMPLING).value),
        int(resolve(POINT_SOURCE_SHAPE_MAXIMUM_ITERATIONS).value),
    )


class _StoppableFitter(TRFLSQFitter):
    """The fitter photutils uses by default, which also stops on a cancel.

    Building a shape and fitting the detections take thousands of small fits
    and can last minutes. The check before each one lets a cancel end them
    within a moment.
    """

    @functools.wraps(TRFLSQFitter.__call__)
    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        """Fit one star, unless the run was given up on.

        Returns
        -------
        fitted : `astropy.modeling.Model`
            The fitted model.
        """
        raise_if_abandoned()
        return super().__call__(*args, **kwargs)


class _StoppableBuilder(EPSFBuilder):
    """`EPSFBuilder`, which also stops on a cancel between its rounds.

    The builder's last rounds smooth the shape and fit no star, so the check
    in `_StoppableFitter` is not reached there. This adds one before each
    round. It overrides a private method of photutils, and a test fails if a
    new photutils no longer calls it.
    """

    def _build_epsf_step(self, *args: Any, **kwargs: Any) -> Any:
        """Make one round of the shape, unless the run was given up on.

        Returns
        -------
        epsf : `photutils.psf.ImagePSF`
            The shape after the round.
        """
        raise_if_abandoned()
        return super()._build_epsf_step(*args, **kwargs)


def _build_epsf_from(
    image: np.ndarray, positions: np.ndarray, stamp: int, oversampling: int, maximum_iterations: int
) -> Any:
    """Build one effective point-spread function with the settings given.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image, or a part of it that holds every
        star's whole stamp.
    positions : `numpy.ndarray`
        Zero-based (x, y) of the clean stars in ``image``.
    stamp : `int`
        The stamp width in pixels.
    oversampling : `int`
        Samples per pixel of the shape.
    maximum_iterations : `int`
        The most builder iterations.

    Returns
    -------
    epsf : `photutils.psf.ImagePSF`
        The star shape.
    """
    stars = extract_stars(NDData(image), Table({"x": positions[:, 0], "y": positions[:, 1]}), size=stamp)
    builder = _StoppableBuilder(
        oversampling=oversampling, maxiters=maximum_iterations, fitter=_StoppableFitter(), progress_bar=False
    )
    result = builder(stars)
    return result.epsf if hasattr(result, "epsf") else result[0]


def _epsf_task(task: tuple[np.ndarray, np.ndarray, int, int, int]) -> Any:
    """Build one shape in a worker process.

    Parameters
    ----------
    task : `tuple`
        The arguments of `_build_epsf_from`.

    Returns
    -------
    epsf : `photutils.psf.ImagePSF`
        The star shape.
    """
    return _build_epsf_from(*task)


def _build_cell_epsfs(
    image: np.ndarray, positions: np.ndarray, members: list[np.ndarray], width: float, pool: _WorkerPool
) -> list[Any]:
    """Build the star shape of each grid cell, one cell per worker task.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    positions : `numpy.ndarray`
        Zero-based (x, y) of every detection.
    members : `list` [`numpy.ndarray`]
        The clean stars of each cell.
    width : `float`
        The star width in pixels.
    pool : `_WorkerPool`
        Where to run the builds.

    Returns
    -------
    epsfs : `list`
        The star shape of each cell, in the order of ``members``.
    """
    if not pool.parallel:
        return [_build_epsf(image, positions[cell], width) for cell in members]
    stamp = _odd_pixels(float(resolve(POINT_SOURCE_SHAPE_STAMP_FWHM).value) * width)
    oversampling = int(resolve(POINT_SOURCE_SHAPE_OVERSAMPLING).value)
    iterations = int(resolve(POINT_SOURCE_SHAPE_MAXIMUM_ITERATIONS).value)
    tasks = []
    for cell in members:
        crop, left, bottom = _crop(image, positions[cell], stamp + 2)
        tasks.append((crop, positions[cell] - np.array([left, bottom]), stamp, oversampling, iterations))
    return pool.map(_epsf_task, tasks)


def _build_shape(
    image: np.ndarray,
    positions: np.ndarray,
    clean: np.ndarray,
    width: float,
    pool: _WorkerPool,
) -> tuple[str, Any, Any, str | None]:
    """Build the star shape: the 3 by 3 grid, else one shape, else none.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    positions : `numpy.ndarray`
        Zero-based (x, y) of every detection.
    clean : `numpy.ndarray`
        Indices of the clean stars, brightest first.
    width : `float`
        The star width in pixels.
    pool : `_WorkerPool`
        Where to run the cells' builds.

    Returns
    -------
    method : `str`
        ``"grid"``, ``"single"`` or ``"none"``.
    model : `object` or `None`
        The model to fit with.
    center_epsf : `object` or `None`
        The shape at the middle of the image, for the synthetic disks.
    warning : `str` or `None`
        The sentence to record when the grid was not used.
    """
    cells = int(resolve(POINT_SOURCE_GRID_CELLS_PER_SIDE).value)
    minimum_per_cell = int(resolve(POINT_SOURCE_MINIMUM_STARS_PER_CELL).value)
    maximum_per_cell = int(resolve(POINT_SOURCE_MAXIMUM_STARS_PER_CELL).value)
    height, width_px = image.shape
    column_edges = np.linspace(0, width_px, cells + 1)
    row_edges = np.linspace(0, height, cells + 1)
    clean_positions = positions[clean]
    members: list[np.ndarray] = []
    for row_index in range(cells):
        for column_index in range(cells):
            inside = (
                (clean_positions[:, 0] >= column_edges[column_index])
                & (clean_positions[:, 0] < column_edges[column_index + 1])
                & (clean_positions[:, 1] >= row_edges[row_index])
                & (clean_positions[:, 1] < row_edges[row_index + 1])
            )
            members.append(clean[inside][:maximum_per_cell])
    smallest_cell = min(len(cell) for cell in members)
    if smallest_cell >= minimum_per_cell:
        planes = []
        centers = []
        center_epsf = None
        best_distance = np.inf
        for index, epsf in enumerate(_build_cell_epsfs(image, positions, members, width, pool)):
            row_index, column_index = divmod(index, cells)
            center = (
                0.5 * (column_edges[column_index] + column_edges[column_index + 1]),
                0.5 * (row_edges[row_index] + row_edges[row_index + 1]),
            )
            planes.append(np.asarray(epsf.data, dtype=float))
            centers.append(center)
            distance = np.hypot(center[0] - width_px / 2, center[1] - height / 2)
            if distance < best_distance:
                best_distance, center_epsf = distance, epsf
        oversampling = int(resolve(POINT_SOURCE_SHAPE_OVERSAMPLING).value)
        model = GriddedPSFModel(
            NDData(np.array(planes), meta={"grid_xypos": centers, "oversampling": oversampling})
        )
        return "grid", model, center_epsf, None
    minimum_single = int(resolve(POINT_SOURCE_MINIMUM_STARS_FOR_SINGLE_SHAPE).value)
    if len(clean) >= minimum_single:
        use = clean[: int(resolve(POINT_SOURCE_MAXIMUM_STARS_FOR_SINGLE_SHAPE).value)]
        epsf = _build_epsf(image, positions[use], width)
        warning = (
            f"The star shape is the same over the whole image: {smallest_cell} clean stars in the "
            f"emptiest of the {cells * cells} grid cells, {minimum_per_cell} needed."
        )
        return "single", epsf, epsf, warning
    warning = (
        f"Detections were not tested as point sources: {len(clean)} clean stars found, "
        f"{minimum_single} needed."
    )
    return "none", None, None, warning


@dataclass(frozen=True)
class _FitSettings:
    """The numbers one fit needs, read once so a worker needs no settings.

    Parameters
    ----------
    box : `int`
        The fit box in pixels.
    background_inner, background_outer : `float`
        The ring of the local background, in pixels.
    aperture_radius : `float`
        The radius of the first flux estimate, in pixels.
    noise : `float`
        The pixel noise, the weight of the fit.
    """

    box: int
    background_inner: float
    background_outer: float
    aperture_radius: float
    noise: float


def _fit(
    image: np.ndarray,
    model: Any,
    positions: np.ndarray,
    width: float,
    noise: float,
    pool: _WorkerPool,
    sources_per_block: int | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Fit each position with the star shape and read ``qfit`` and ``cfit``.

    Each fit has its own local background (the median of a ring around the
    detection, which keeps the unresolved light of a crowded field out of the
    shape) and runs as photutils `PSFPhotometry`, in one round. Each
    detection is fitted on its own (no grouper), so the cost grows in step
    with the number of detections: joint fits of close detections chained
    into groups of hundreds in a dense field, and one such fit ran for hours.
    The light of a close neighbor inside the fit box stays in the residual.
    No sources are looked for in the residual: on a bright star a shape
    mismatch of 1% is already far above the noise, so a residual search found
    false sources inside the star's own profile and its ``qfit`` jumped (see
    the comment in `_fit_here`).

    A list of two blocks' worth of detections or more is cut into blocks
    (`_split_into_blocks`) of about ``sources_per_block`` detections, each
    fitted on its own part of the image; the ``pool`` runs them at once. The
    part reaches a margin past the block, the local background ring and the
    fit box, so a detection's ring and fit box are inside it. The blocks
    depend only on the positions, so one worker and many give the same numbers.
    (A fit is not exactly the same when the part's corner moves, so a block is
    the same part in both cases.)

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    model : `object`
        The star shape (`GriddedPSFModel` or `ImagePSF`).
    positions : `numpy.ndarray`
        Zero-based (x, y) to start from, shape (n, 2).
    width : `float`
        The star width in pixels.
    noise : `float`
        The pixel noise, the weight of the fit.
    pool : `_WorkerPool`
        Where to run the fits; one worker fits here, all at once.
    sources_per_block : `int`, optional
        About how many detections one block holds; `_SOURCES_PER_BLOCK` when
        not given. The short clean-star list uses `_CLEAN_SOURCES_PER_BLOCK`.

    Returns
    -------
    qfit : `numpy.ndarray`
        The fit residual relative to the flux.
    cfit : `numpy.ndarray`
        The central-pixel residual relative to the flux.
    """
    box = _odd_pixels(float(resolve(POINT_SOURCE_FIT_BOX_FWHM).value) * width)
    inner, outer = (float(value) * width for value in resolve(POINT_SOURCE_LOCAL_BACKGROUND_FWHM_RANGE).value)
    settings = _FitSettings(
        box=box,
        background_inner=inner,
        background_outer=outer,
        aperture_radius=float(resolve(POINT_SOURCE_FIT_APERTURE_FWHM).value) * width,
        noise=noise,
    )
    if sources_per_block is None:
        sources_per_block = _SOURCES_PER_BLOCK
    block_count = len(positions) // sources_per_block
    if block_count < 2:
        return _fit_here(image, model, positions, settings)
    pad = max(outer, box) + box
    tasks = []
    blocks = _split_into_blocks(positions, block_count)
    for owned in blocks:
        crop, left, bottom = _crop(image, positions[owned], pad)
        tasks.append((
            crop,
            _moved_model(model, left, bottom),
            positions[owned] - np.array([left, bottom]),
            len(owned),
            settings,
        ))
    qfit = np.empty(len(positions))
    cfit = np.empty(len(positions))
    for owned, outcome in zip(blocks, pool.map(_fit_task, tasks), strict=True):
        if outcome is None:
            # The block ran out of time (`_WorkerPool.map`): left untested.
            qfit[owned] = cfit[owned] = np.nan
        else:
            qfit[owned], cfit[owned] = outcome
    return qfit, cfit


def _moved_model(model: Any, left: int, bottom: int) -> Any:
    """Give the star shape for an image part whose corner is at (left, bottom).

    A grid of shapes names the image positions of its cells, so for a part of
    the image the cells must move with the part's corner. A single shape does
    not depend on the position.

    Parameters
    ----------
    model : `object`
        The star shape (`GriddedPSFModel` or `ImagePSF`).
    left, bottom : `int`
        The image column and row of the part's first pixel.

    Returns
    -------
    moved : `object`
        The shape to fit the part with.
    """
    if not isinstance(model, GriddedPSFModel):
        return model
    centers = [(float(x) - left, float(y) - bottom) for x, y in model.grid_xypos]
    return GriddedPSFModel(
        NDData(
            np.asarray(model.data), meta={"grid_xypos": centers, "oversampling": int(model.oversampling[0])}
        )
    )


def _fit_task(task: tuple[np.ndarray, Any, np.ndarray, int, _FitSettings]) -> tuple[np.ndarray, np.ndarray]:
    """Fit one block of an image in a worker process.

    Parameters
    ----------
    task : `tuple`
        The block's pixels, the star shape, the positions in the block (the
        block's own first, then the margin's), how many are the block's own,
        and the `_FitSettings`.

    Returns
    -------
    qfit, cfit : `numpy.ndarray`
        The measurements of the block's own detections.
    """
    image, model, positions, owned_count, settings = task
    qfit, cfit = _fit_here(image, model, positions, settings)
    return qfit[:owned_count], cfit[:owned_count]


def _fit_here(
    image: np.ndarray, model: Any, positions: np.ndarray, settings: _FitSettings
) -> tuple[np.ndarray, np.ndarray]:
    """Fit each position in this process; see `_fit`.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    model : `object`
        The star shape (`GriddedPSFModel` or `ImagePSF`).
    positions : `numpy.ndarray`
        Zero-based (x, y) to start from, shape (n, 2).
    settings : `_FitSettings`
        The numbers of the fit.

    Returns
    -------
    qfit : `numpy.ndarray`
        The fit residual relative to the flux.
    cfit : `numpy.ndarray`
        The central-pixel residual relative to the flux.
    """
    local_background = LocalBackground(
        settings.background_inner, settings.background_outer, bkg_estimator=MedianBackground()
    )
    # One round, with no search of the residual for missed sources. A second
    # round (photutils `IterativePSFPhotometry`, residual sources above 5 times
    # the pixel noise) split bright stars: a 1% shape mismatch leaves a
    # residual of about 10 times the noise, so it added false sources inside
    # the star's own profile. On the M 27 ZWO stack (2026-12-16), a slightly
    # different star shape then moved isolated bright stars from P 0.99 to
    # 0.06, and log10(qfit) by 0.49 dex (0.06 dex with one round). A close
    # neighbor's light inside the fit box stays in the residual.
    photometry = PSFPhotometry(
        model,
        (settings.box, settings.box),
        grouper=None,
        aperture_radius=settings.aperture_radius,
        local_bkg_estimator=local_background,
        fitter=_StoppableFitter(),
    )
    with warnings.catch_warnings():
        # Fits that do not converge, or touch the image edge, are expected for
        # some detections; their qfit is simply large.
        warnings.simplefilter("ignore")
        result = photometry(
            image,
            error=np.full(image.shape, settings.noise),
            init_params=Table({"x_init": positions[:, 0], "y_init": positions[:, 1]}),
        )
    result.sort("id")
    return np.asarray(result["qfit"], dtype=float), np.asarray(result["cfit"], dtype=float)


def _noise_prediction(
    count: int, generator: np.random.Generator
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Draw what stars measure when only noise matters.

    Parameters
    ----------
    count : `int`
        How many stars.
    generator : `numpy.random.Generator`
        The random source.

    Returns
    -------
    snr : `numpy.ndarray`
        Signal-to-noise ratios, even in log10.
    qfit : `numpy.ndarray`
        ``coefficient / snr`` with log-normal scatter.
    cfit : `numpy.ndarray`
        Normal with standard deviation ``coefficient / snr``.
    """
    low, high = _SYNTHETIC_LOG_SNR_RANGE
    snr = 10 ** generator.uniform(low, high, count)
    qfit = (
        float(resolve(POINT_SOURCE_NOISE_QFIT_COEFFICIENT).value)
        / snr
        * 10 ** generator.normal(0.0, float(resolve(POINT_SOURCE_NOISE_LOG_QFIT_SCATTER).value), count)
    )
    cfit = generator.normal(0.0, float(resolve(POINT_SOURCE_NOISE_CFIT_COEFFICIENT).value) / snr)
    return snr, qfit, cfit


@dataclass
class _MismatchFloor:
    """How much worse than the noise predicts the clean stars fit.

    Parameters
    ----------
    log_snr : `numpy.ndarray`
        log10 signal-to-noise of each clean star, sorted.
    excess_qfit : `numpy.ndarray`
        Each clean star's qfit beyond the noise term: the square root of
        ``max(q² - (a / S/N)², 0)``.
    cfit : `numpy.ndarray`
        Each clean star's cfit, in the same order.
    """

    log_snr: np.ndarray
    excess_qfit: np.ndarray
    cfit: np.ndarray


def _mismatch_floor(snr: np.ndarray, qfit: np.ndarray, cfit: np.ndarray) -> _MismatchFloor:
    """Measure the star-to-star mismatch of the clean stars.

    Parameters
    ----------
    snr, qfit, cfit : `numpy.ndarray`
        The measurements of the clean stars.

    Returns
    -------
    floor : `_MismatchFloor`
        The excess of qfit over the noise term, and the cfit values.
    """
    coefficient = float(resolve(POINT_SOURCE_NOISE_QFIT_COEFFICIENT).value)
    good = np.isfinite(snr) & np.isfinite(qfit) & np.isfinite(cfit) & (snr > 3)
    log_snr = np.log10(snr[good])
    excess = np.sqrt(np.clip(qfit[good] ** 2 - (coefficient / snr[good]) ** 2, 0.0, None))
    order = np.argsort(log_snr)
    return _MismatchFloor(log_snr[order], excess[order], cfit[good][order])


def _add_mismatch(
    snr: np.ndarray,
    qfit: np.ndarray,
    cfit: np.ndarray,
    floor: _MismatchFloor,
    extra_cfit_scatter: Any,
    generator: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    """Add the image's star mismatch to a table of noise-only measurements.

    ``qfit`` gets, in quadrature, the excess of a clean star of about the same
    signal-to-noise ratio; where fewer than
    `POINT_SOURCE_MISMATCH_MINIMUM_SAMPLES` clean stars are that close, the
    `POINT_SOURCE_MISMATCH_NEAREST_SAMPLES` nearest are used.
    ``cfit`` gets
    the extra normal scatter that the clean stars show beyond the noise.

    Parameters
    ----------
    snr, qfit, cfit : `numpy.ndarray`
        The noise-only measurements.
    floor : `_MismatchFloor`
        The clean stars' mismatch.
    extra_cfit_scatter : `callable`
        Gives the extra cfit scatter at a log10 signal-to-noise ratio.
    generator : `numpy.random.Generator`
        The random source.

    Returns
    -------
    qfit, cfit : `numpy.ndarray`
        The measurements with the mismatch added.
    """
    log_snr = np.log10(np.clip(snr, _LOG_SNR_FLOOR, None))
    window = float(resolve(POINT_SOURCE_MISMATCH_WINDOW_DEX).value)
    minimum = int(resolve(POINT_SOURCE_MISMATCH_MINIMUM_SAMPLES).value)
    nearest_count = int(resolve(POINT_SOURCE_MISMATCH_NEAREST_SAMPLES).value)
    low = np.searchsorted(floor.log_snr, log_snr - window)
    high = np.searchsorted(floor.log_snr, log_snr + window)
    count = len(floor.log_snr)
    nearest = np.clip(np.searchsorted(floor.log_snr, log_snr) - nearest_count // 2, 0, None)
    nearest = np.minimum(nearest, max(count - nearest_count, 0))
    use_nearest = (high - low) < minimum
    start = np.where(use_nearest, nearest, low)
    stop = np.where(use_nearest, np.minimum(nearest + nearest_count, count), high)
    picks = start + (generator.random(len(snr)) * np.maximum(stop - start, 1)).astype(int)
    excess = floor.excess_qfit[np.clip(picks, 0, count - 1)]
    scatter = np.array([extra_cfit_scatter(value) for value in log_snr])
    return np.sqrt(qfit**2 + excess**2), cfit + generator.normal(0.0, 1.0, len(snr)) * scatter


def _extra_cfit_scatter(floor: _MismatchFloor, star_snr: np.ndarray, star_cfit: np.ndarray) -> Any:
    """Find how much more the clean stars' cfit scatters than the noise does.

    Parameters
    ----------
    floor : `_MismatchFloor`
        The clean stars.
    star_snr, star_cfit : `numpy.ndarray`
        The noise-only star table.

    Returns
    -------
    scatter : `callable`
        ``scatter(log10 S/N)`` is ``sqrt(max(var_clean - var_noise, 0))`` over
        windows of log10 S/N; windows without enough clean stars take the value
        of the nearest window that has them (the mismatch is a share of the
        flux, so it carries to fainter stars).
    """
    grid = []
    values = []
    star_log_snr = np.log10(star_snr)
    minimum_samples = int(resolve(POINT_SOURCE_MISMATCH_MINIMUM_SAMPLES).value)
    for center in _CFIT_FLOOR_GRID:
        clean_window = np.abs(floor.log_snr - center) < _CFIT_FLOOR_WINDOW_DEX
        noise_window = np.abs(star_log_snr - center) < _CFIT_FLOOR_WINDOW_DEX
        if clean_window.sum() > minimum_samples and noise_window.sum() > minimum_samples:
            grid.append(center)
            values.append(
                np.sqrt(max(np.var(floor.cfit[clean_window]) - np.var(star_cfit[noise_window]), 0.0))
            )
    if not grid:
        return lambda log_snr: 0.0
    grid_array, values_array = np.array(grid), np.array(values)
    return lambda log_snr: float(np.interp(log_snr, grid_array, values_array))


def _local_gaussian(snr: np.ndarray, qfit: np.ndarray, cfit: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Describe (log10 qfit, cfit) by a mean and covariance at each log10 S/N.

    A Gaussian kernel of width `POINT_SOURCE_SNR_KERNEL_WIDTH_DEX` dex
    weights the table
    around each point of `_LOG_SNR_GRID`.

    Parameters
    ----------
    snr, qfit, cfit : `numpy.ndarray`
        The measurements.

    Returns
    -------
    mean : `numpy.ndarray`
        Shape (grid, 2).
    covariance : `numpy.ndarray`
        Shape (grid, 2, 2).
    """
    values = np.column_stack([np.log10(np.clip(qfit, 1e-4, None)), cfit])
    log_snr = np.log10(np.clip(snr, _LOG_SNR_FLOOR, None))
    means, covariances = [], []
    for center in _LOG_SNR_GRID:
        weight = np.exp(
            -0.5 * ((log_snr - center) / float(resolve(POINT_SOURCE_SNR_KERNEL_WIDTH_DEX).value)) ** 2
        )
        weight /= weight.sum()
        mean = weight @ values
        residual = values - mean
        means.append(mean)
        # The two variables are treated as independent: the correlation the
        # simulations show between them is not kept, because it made a source
        # that is far from both descriptions fall to whichever one is flatter.
        covariances.append(np.diag(np.diag((residual * weight[:, None]).T @ residual)))
    return np.array(means), np.array(covariances)


def _disk_table(
    epsf: Any, image_noise: float, width: float, generator: np.random.Generator, pool: _WorkerPool
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Measure synthetic small galaxies, without simulating the image itself.

    Each is the ePSF convolved with an exponential disk (half-light radius from
    `POINT_SOURCE_DISK_HALF_LIGHT_RADIUS_RANGE` of the star width, log-uniform;
    axis ratio from `POINT_SOURCE_DISK_MINIMUM_AXIS_RATIO` to 1; a random
    angle and sub-pixel position; signal-to-noise ratio log-uniform). They are
    laid on one tiled noise field and measured by the same steps as the real
    detections: the ring signal-to-noise ratio and the fit with the ePSF.

    Parameters
    ----------
    epsf : `photutils.psf.ImagePSF`
        The star shape the disks are made from and fitted with.
    image_noise : `float`
        The pixel noise of the image.
    width : `float`
        The star width in pixels.
    generator : `numpy.random.Generator`
        The random source.
    pool : `_WorkerPool`
        Where to run the fits.

    Returns
    -------
    snr, qfit, cfit : `numpy.ndarray`
        The measurements of the synthetic disks.
    """
    count = int(resolve(POINT_SOURCE_SYNTHETIC_DISK_COUNT).value)
    low, high = (float(value) for value in resolve(POINT_SOURCE_DISK_HALF_LIGHT_RADIUS_RANGE).value)
    ring_outer = float(resolve(POINT_SOURCE_RING_FWHM_RANGE).value[1]) * width
    oversampling = int(resolve(POINT_SOURCE_SHAPE_OVERSAMPLING).value)
    tile = _odd_pixels(np.ceil(2 * ring_outer) + 2)
    per_side = int(np.ceil(np.sqrt(count)))
    field_image = generator.normal(0.0, image_noise, (per_side * tile, per_side * tile))
    aperture_radius = float(resolve(POINT_SOURCE_APERTURE_FWHM).value) * width
    ring_inner = float(resolve(POINT_SOURCE_RING_FWHM_RANGE).value[0]) * width
    pixel_count = np.pi * aperture_radius**2
    ring_pixels = np.pi * (ring_outer**2 - ring_inner**2)
    flux_per_snr = image_noise * np.sqrt(pixel_count * (1.0 + pixel_count / ring_pixels))
    base = np.asarray(epsf.data, dtype=float)
    half_extent = max(int(np.ceil(5.0 * high * width)), 4)
    offsets = np.arange(-half_extent * oversampling, half_extent * oversampling + 1) / oversampling
    grid_y, grid_x = np.meshgrid(offsets, offsets, indexing="ij")
    pixel_y, pixel_x = np.mgrid[-(tile // 2) : tile // 2 + 1, -(tile // 2) : tile // 2 + 1].astype(float)
    positions = np.empty((count, 2))
    for index in range(count):
        # With a wide star shape each disk takes a while to make.
        raise_if_abandoned()
        half_light = width * np.exp(generator.uniform(np.log(low), np.log(high)))
        axis_ratio = generator.uniform(float(resolve(POINT_SOURCE_DISK_MINIMUM_AXIS_RATIO).value), 1.0)
        angle = generator.uniform(0.0, np.pi)
        scale_length = half_light / 1.678
        along = grid_x * np.cos(angle) + grid_y * np.sin(angle)
        across = (-grid_x * np.sin(angle) + grid_y * np.cos(angle)) / axis_ratio
        disk = np.exp(-np.hypot(along, across) / scale_length)
        disk /= disk.sum()
        convolved = fftconvolve(base, disk, mode="same")
        convolved *= base.sum() / convolved.sum()
        model = ImagePSF(convolved, oversampling=oversampling, origin=epsf.origin)
        snr_true = 10 ** generator.uniform(*_SYNTHETIC_LOG_SNR_RANGE)
        row, column = divmod(index, per_side)
        center_x = column * tile + tile // 2 + generator.uniform(-0.5, 0.5)
        center_y = row * tile + tile // 2 + generator.uniform(-0.5, 0.5)
        stamp_x, stamp_y = round(center_x), round(center_y)
        field_image[
            stamp_y - tile // 2 : stamp_y + tile // 2 + 1, stamp_x - tile // 2 : stamp_x + tile // 2 + 1
        ] += model.evaluate(pixel_x + stamp_x, pixel_y + stamp_y, snr_true * flux_per_snr, center_x, center_y)
        positions[index] = (center_x, center_y)
    snr, _, _ = _ring_statistics(field_image, positions, width, image_noise)
    qfit, cfit = _fit(field_image, epsf, positions, width, image_noise, pool)
    return snr, qfit, cfit


def _build_likelihoods(
    epsf: Any,
    clean_snr: np.ndarray,
    clean_qfit: np.ndarray,
    clean_cfit: np.ndarray,
    noise: float,
    width: float,
    pool: _WorkerPool,
) -> _Likelihoods:
    """Build the star and the extended likelihoods of one image.

    Parameters
    ----------
    epsf : `photutils.psf.ImagePSF`
        The star shape at the middle of the image.
    clean_snr, clean_qfit, clean_cfit : `numpy.ndarray`
        What the clean stars measured with the fitted model.
    noise : `float`
        The image's pixel noise.
    width : `float`
        The star width in pixels.
    pool : `_WorkerPool`
        Where to run the fits of the synthetic disks.

    Returns
    -------
    likelihoods : `_Likelihoods`
        Mean and covariance of each hypothesis over log10 S/N.
    """
    generator = np.random.default_rng(_RANDOM_SEED)
    floor = _mismatch_floor(clean_snr, clean_qfit, clean_cfit)
    star_snr, star_qfit, star_cfit = _noise_prediction(_SYNTHETIC_STAR_COUNT, generator)
    extra = _extra_cfit_scatter(floor, star_snr, star_cfit)
    star_qfit, star_cfit = _add_mismatch(star_snr, star_qfit, star_cfit, floor, extra, generator)
    disk_snr, disk_qfit, disk_cfit = _disk_table(epsf, noise, width, generator, pool)
    usable = np.isfinite(disk_snr) & np.isfinite(disk_qfit) & np.isfinite(disk_cfit)
    disk_qfit, disk_cfit = _add_mismatch(
        disk_snr[usable], disk_qfit[usable], disk_cfit[usable], floor, extra, generator
    )
    star_mean, star_covariance = _local_gaussian(star_snr, star_qfit, star_cfit)
    disk_mean, disk_covariance = _local_gaussian(disk_snr[usable], disk_qfit, disk_cfit)
    return _Likelihoods(
        mean={"star": star_mean, "extended": disk_mean},
        covariance={"star": star_covariance, "extended": disk_covariance},
    )


def _likelihood(
    likelihoods: _Likelihoods, which: str, qfit: np.ndarray, cfit: np.ndarray, snr: np.ndarray
) -> np.ndarray:
    """Evaluate a two-variable Student-t likelihood.

    Parameters
    ----------
    likelihoods : `_Likelihoods`
        The built likelihoods.
    which : `str`
        ``"star"`` or ``"extended"``.
    qfit, cfit, snr : `numpy.ndarray`
        The measurements of the detections.

    Returns
    -------
    density : `numpy.ndarray`
        The likelihood of each detection's (log10 qfit, cfit) at its S/N.
    """
    log_snr = np.clip(np.log10(np.clip(snr, _LOG_SNR_FLOOR, None)), _LOG_SNR_GRID[0], _LOG_SNR_GRID[-1])
    index = np.clip(np.searchsorted(_LOG_SNR_GRID, log_snr) - 1, 0, len(_LOG_SNR_GRID) - 2)
    blend = ((log_snr - _LOG_SNR_GRID[index]) / (_LOG_SNR_GRID[1] - _LOG_SNR_GRID[0]))[:, None]
    mean = likelihoods.mean[which][index] * (1 - blend) + likelihoods.mean[which][index + 1] * blend
    covariance = (
        likelihoods.covariance[which][index] * (1 - blend[:, :, None])
        + likelihoods.covariance[which][index + 1] * blend[:, :, None]
    )
    offset = np.column_stack([np.log10(np.clip(qfit, 1e-4, None)), cfit]) - mean
    determinant = np.clip(covariance[:, 0, 0] * covariance[:, 1, 1] - covariance[:, 0, 1] ** 2, 1e-14, None)
    inverse = (
        np.stack(
            [
                np.stack([covariance[:, 1, 1], -covariance[:, 0, 1]], axis=1),
                np.stack([-covariance[:, 0, 1], covariance[:, 0, 0]], axis=1),
            ],
            axis=1,
        )
        / determinant[:, None, None]
    )
    distance = np.einsum("ni,nij,nj->n", offset, inverse, offset)
    nu = float(resolve(POINT_SOURCE_STUDENT_DEGREES_OF_FREEDOM).value)
    return (1 + distance / nu) ** (-(nu + 2) / 2) / (np.pi * nu * np.sqrt(determinant))


def _saturated_flags(
    image: np.ndarray, positions: np.ndarray, width: float, saturation_level: float | None
) -> tuple[np.ndarray, np.ndarray]:
    """Tell which detections are saturated stars, exempt from the shape test.

    A detection is saturated when a pixel near it reaches
    `SATURATION_MASK_FRACTION_OF_CEILING` of the saturation level. It is exempt
    only when the flat top is the size a star can have: its radius, from the
    count of pixels at that level, at most
    `POINT_SOURCE_SATURATED_PLATEAU_FWHM_LIMIT` star widths. A wider flat top
    belongs to an extended core: it is not exempt, and it cannot be fitted (the
    ring around it is saturated too, so it has no signal-to-noise ratio), so it
    is given probability 0.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    positions : `numpy.ndarray`
        Zero-based (x, y) of the detections.
    width : `float`
        The star width in pixels.
    saturation_level : `float` or `None`
        The saturation level, or `None` when unknown (nothing is exempt).

    Returns
    -------
    exempt : `numpy.ndarray`
        `True` for each saturated star with a star-sized flat top.
    wide : `numpy.ndarray`
        `True` for each detection with a flat top wider than a star's.
    """
    exempt = np.zeros(len(positions), dtype=bool)
    wide = np.zeros(len(positions), dtype=bool)
    if saturation_level is None:
        return exempt, wide
    level = float(resolve(SATURATION_MASK_FRACTION_OF_CEILING).value) * saturation_level
    limit = float(resolve(POINT_SOURCE_SATURATED_PLATEAU_FWHM_LIMIT).value) * width
    half = int(np.ceil(limit)) + 2
    for index, position in enumerate(positions):
        column, row = round(position[0]), round(position[1])
        box = image[max(row - half, 0) : row + half + 1, max(column - half, 0) : column + half + 1]
        plateau_pixels = int(np.count_nonzero(box >= level))
        exempt[index] = 0 < plateau_pixels <= np.pi * limit**2
        wide[index] = plateau_pixels > np.pi * limit**2
    return exempt, wide


def _untested(count: int, warning: str | None, method: str = "none") -> PointSourceScores:
    """Give the scores of a list nothing could be said about.

    Parameters
    ----------
    count : `int`
        How many detections.
    warning : `str` or `None`
        The sentence for the job's warnings.
    method : `str`, optional
        The method name to report.

    Returns
    -------
    scores : `PointSourceScores`
        Probability 0.5 for each, status ``"untested"``.
    """
    return PointSourceScores(
        probability=np.full(count, 0.5),
        qfit=np.full(count, np.nan),
        cfit=np.full(count, np.nan),
        snr=np.full(count, np.nan),
        status=[STATUS_UNTESTED] * count,
        method=method,
        warning=warning,
    )


def _image_key(image: np.ndarray, noise: float, width: float, saturation_level: float | None) -> tuple:
    """Make the key that says two calls are for the same image.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    noise, width : `float`
        The pixel noise and the star width.
    saturation_level : `float` or `None`
        The saturation level.

    Returns
    -------
    key : `tuple`
        The shape, a digest of every third pixel in both directions, the
        numbers above and the settings of this module.
    """
    sample = np.ascontiguousarray(image[::3, ::3])
    digest = hashlib.blake2b(sample.tobytes(), digest_size=16).hexdigest()
    return (image.shape, digest, round(noise, 12), round(width, 6), saturation_level, _settings_signature())


def score_point_sources(
    image: np.ndarray,
    sources: Sequence[dict[str, Any]],
    noise: float,
    star_width_px: float,
    saturation_level: float | None = None,
) -> PointSourceScores:
    """Give each detection a probability that it is a point source.

    The star shape and the likelihoods are built from the image once and kept
    (the last two images), and each detection's measurement is kept by
    position, so a second call for the same image with another detection list
    (the run's separated list, then the viewer's list with close pairs) only
    measures the detections it has not seen.

    Parameters
    ----------
    image : `numpy.ndarray`
        The two-dimensional image with its background subtracted, as the star
        finder had it.
    sources : `Sequence` [`dict`]
        The detections, each with ``x_centroid`` and ``y_centroid`` (0-based)
        or ``xcentroid`` and ``ycentroid``.
    noise : `float`
        The pixel noise of the image's background, in the image's units.
    star_width_px : `float`
        The measured star width (FWHM) in pixels. It sizes the apertures, the
        fit box and the synthetic disks.
    saturation_level : `float`, optional
        The pixel level at which stars saturate. `None` (unknown) exempts no
        source.

    Returns
    -------
    scores : `PointSourceScores`
        One probability, ``qfit``, ``cfit``, signal-to-noise ratio and status
        for each detection, in the order given. A failure, or too few clean
        stars, gives probability 0.5 for all and a warning; only a cancelled
        run raises (`RunAbandonedError`).
    """
    count = len(sources)
    if count == 0:
        return _untested(0, None)
    if not (np.isfinite(star_width_px) and star_width_px > 0 and np.isfinite(noise) and noise > 0):
        return _untested(count, "Detections were not tested as point sources: no usable star width or noise.")
    shared = _shared_pool.get()
    pool = shared if shared is not None else _WorkerPool(_worker_count())
    try:
        return _score(image, sources, float(noise), float(star_width_px), saturation_level, pool)
    except DATA_ERRORS as error:
        logger.debug("The point-source test failed, keeping every detection: %s", error, exc_info=True)
        return _untested(
            count, f"Detections were not tested as point sources: the star-shape fit failed ({error})."
        )
    finally:
        if shared is None:
            pool.close()


def _clear_stars(
    image: np.ndarray,
    positions: np.ndarray,
    snr: np.ndarray,
    width: float,
    candidates: np.ndarray,
    fixture: _Fixture,
) -> np.ndarray:
    """Say which detections are clearly stars, so they need no fit.

    A detection is clear when it is bright
    (`POINT_SOURCE_PREPASS_MINIMUM_SIGNAL_TO_NOISE`), no other detection lies
    inside its fit box (so no neighbor's light is in it), and its light
    concentration is within `POINT_SOURCE_PREPASS_CONCENTRATION_SIGMA` robust
    sigma of the clean stars'. Nebulosity, a blend or a galaxy lowers the
    concentration, so those are left for the fit.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    positions : `numpy.ndarray`
        Zero-based (x, y) of every detection, shape (n, 2).
    snr : `numpy.ndarray`
        The signal-to-noise ratio of every detection.
    width : `float`
        The star width in pixels.
    candidates : `numpy.ndarray`
        Boolean, which detections may pass (not saturated, not faint, not
        already fitted).
    fixture : `_Fixture`
        Holds the concentration of the clean stars.

    Returns
    -------
    clear : `numpy.ndarray`
        Boolean, True for each detection that passes without a fit.
    """
    clear = np.zeros(len(positions), dtype=bool)
    if not np.isfinite(fixture.concentration_median) or not fixture.concentration_sigma > 0:
        return clear
    bright = candidates & (snr >= float(resolve(POINT_SOURCE_PREPASS_MINIMUM_SIGNAL_TO_NOISE).value))
    if len(positions) > 1:
        nearest = cKDTree(positions).query(positions, k=2)[0][:, 1]
        bright &= nearest > _odd_pixels(float(resolve(POINT_SOURCE_FIT_BOX_FWHM).value) * width)
    index = np.flatnonzero(bright)
    if index.size == 0:
        return clear
    concentration = _concentration(image, positions[index], width)
    spread = float(resolve(POINT_SOURCE_PREPASS_CONCENTRATION_SIGMA).value) * fixture.concentration_sigma
    clear[index] = np.abs(concentration - fixture.concentration_median) <= spread
    return clear


def _score(
    image: np.ndarray,
    sources: Sequence[dict[str, Any]],
    noise: float,
    width: float,
    saturation_level: float | None,
    pool: _WorkerPool,
) -> PointSourceScores:
    """Do the work of `score_point_sources`; any `DATA_ERRORS` error goes up.

    Parameters
    ----------
    image, sources, noise, width, saturation_level
        As `score_point_sources`.
    pool : `_WorkerPool`
        Where the star-shape builds and the fits run.

    Returns
    -------
    scores : `PointSourceScores`
        The scores.
    """
    positions = _positions(sources)
    inside = (
        (positions[:, 0] >= 0)
        & (positions[:, 0] <= image.shape[1] - 1)
        & (positions[:, 1] >= 0)
        & (positions[:, 1] <= image.shape[0] - 1)
    )
    key = _image_key(image, noise, width, saturation_level)
    fixture = _fixture_cache.get(key)
    snr, _, _ = _ring_statistics(image, positions, width, noise)
    snr = np.where(inside, snr, np.nan)
    if fixture is None:
        fixture = _make_fixture(image, positions, snr, noise, width, saturation_level, pool)
        _fixture_cache[key] = fixture
        while len(_fixture_cache) > _CACHE_SIZE:
            _fixture_cache.popitem(last=False)
    else:
        _fixture_cache.move_to_end(key)
    if fixture.method == "none":
        return _untested(len(sources), fixture.warning)
    exempt, wide = _saturated_flags(image, positions, width, saturation_level)
    keys = [_position_key(position) for position in positions]
    # Too faint to tell apart: not fitted, and left at the prior below.
    faint = ~(snr >= float(resolve(POINT_SOURCE_FIT_MINIMUM_SIGNAL_TO_NOISE).value))
    fittable = inside & ~exempt & ~wide & ~faint
    already = np.array([k in fixture.measured for k in keys], dtype=bool)
    clear = _clear_stars(image, positions, snr, width, fittable & ~already, fixture)
    todo = list(np.flatnonzero(fittable & ~already & ~clear))
    if todo:
        qfit_new, cfit_new = _fit(image, fixture.model, positions[todo], width, noise, pool)
        for i, q_value, c_value in zip(todo, qfit_new, cfit_new, strict=True):
            fixture.measured[keys[i]] = (float(q_value), float(c_value), float(snr[i]))
    qfit = np.full(len(sources), np.nan)
    cfit = np.full(len(sources), np.nan)
    for i, k in enumerate(keys):
        if k in fixture.measured and not exempt[i] and not wide[i] and not faint[i]:
            qfit[i], cfit[i], _ = fixture.measured[k]
    measured = np.isfinite(qfit) & np.isfinite(cfit) & np.isfinite(snr) & (snr > 0)
    prior = float(resolve(POINT_SOURCE_PRIOR).value)
    probability = np.full(len(sources), 0.5)
    probability[faint] = prior
    if measured.any():
        star = _likelihood(fixture.likelihoods, "star", qfit[measured], cfit[measured], snr[measured])
        extended = _likelihood(fixture.likelihoods, "extended", qfit[measured], cfit[measured], snr[measured])
        denominator = prior * star + (1.0 - prior) * extended
        probability[measured] = np.where(
            denominator > 0, prior * star / np.where(denominator > 0, denominator, 1.0), prior
        )
    probability[clear] = float(resolve(POINT_SOURCE_PREPASS_PROBABILITY).value)
    probability[wide] = 0.0
    status = [
        STATUS_SATURATED
        if exempt[i]
        else (STATUS_TESTED if measured[i] or wide[i] or clear[i] else STATUS_UNTESTED)
        for i in range(len(sources))
    ]
    # A detection that should have been fitted and was not: its block of
    # fits ran out of time (see `_fit`).
    unfitted = int(np.count_nonzero(fittable & ~clear & ~measured))
    warning = fixture.warning
    if unfitted:
        unfitted_warning = (
            f"{unfitted} detections were left untested as point sources: their block of fits ran out of time."
        )
        warning = unfitted_warning if warning is None else f"{warning} {unfitted_warning}"
    return PointSourceScores(
        probability=probability,
        qfit=qfit,
        cfit=cfit,
        snr=snr,
        status=status,
        method=fixture.method,
        warning=warning,
    )


def _make_fixture(
    image: np.ndarray,
    positions: np.ndarray,
    snr: np.ndarray,
    noise: float,
    width: float,
    saturation_level: float | None,
    pool: _WorkerPool,
) -> _Fixture:
    """Build the star shape and the likelihoods of an image.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    positions : `numpy.ndarray`
        Zero-based (x, y) of the detections.
    snr : `numpy.ndarray`
        The signal-to-noise ratio of each detection.
    noise, width : `float`
        The pixel noise and the star width.
    saturation_level : `float` or `None`
        The saturation level, or `None`.
    pool : `_WorkerPool`
        Where the star-shape builds and the fits run.

    Returns
    -------
    fixture : `_Fixture`
        With ``method`` ``"none"`` and a warning when the image has too few
        clean stars.
    """
    exempt, wide = _saturated_flags(image, positions, width, saturation_level)
    exempt = exempt | wide
    clean = _clean_star_indices(image, positions, np.where(exempt, np.nan, snr), width, saturation_level)
    method, model, center_epsf, warning = _build_shape(image, positions, clean, width, pool)
    if method == "none":
        return _Fixture(method=method, warning=warning)
    clean_qfit, clean_cfit = _fit(
        image, model, positions[clean], width, noise, pool, sources_per_block=_CLEAN_SOURCES_PER_BLOCK
    )
    likelihoods = _build_likelihoods(center_epsf, snr[clean], clean_qfit, clean_cfit, noise, width, pool)
    clean_concentration = _concentration(image, positions[clean], width)
    clean_concentration = clean_concentration[np.isfinite(clean_concentration)]
    fixture = _Fixture(method=method, warning=warning, model=model, likelihoods=likelihoods)
    if clean_concentration.size:
        fixture.concentration_median = float(np.median(clean_concentration))
        fixture.concentration_sigma = float(
            1.4826 * np.median(np.abs(clean_concentration - fixture.concentration_median))
        )
    for index, q_value, c_value in zip(clean, clean_qfit, clean_cfit, strict=True):
        fixture.measured[_position_key(positions[index])] = (
            float(q_value),
            float(c_value),
            float(snr[index]),
        )
    return fixture


def measure_star_width(
    image: np.ndarray,
    sources: Sequence[dict[str, Any]],
    kernel_width_px: float,
    saturation_level: float | None = None,
) -> float | None:
    """Measure the star width (FWHM) from the brightest clean detections.

    The width is the median of the Gaussian full widths that photutils
    `fit_fwhm` finds for the brightest `POINT_SOURCE_STAR_WIDTH_STAR_COUNT`
    detections that have no other detection near them
    (`POINT_SOURCE_STAR_WIDTH_ISOLATION_KERNELS` finder kernel widths) and stay
    below `POINT_SOURCE_CLEAN_MAXIMUM_PEAK_FRACTION` of the saturation level.
    A second pass replaces it with the median width of star-like detections
    (isolated, with the clean stars' light concentration) when the first is
    wider than `POINT_SOURCE_STAR_WIDTH_INFLATION_TOLERANCE` times that:
    nebulosity widens the bright detections of a dense nebular field. It is
    the width the apertures, the fit box and the synthetic disks scale
    with. Nothing is measured again from the file, so it is cheap.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    sources : `Sequence` [`dict`]
        The detections, brightest first.
    kernel_width_px : `float`
        The finder's kernel width in pixels; it sets the fit window and the
        isolation distance.
    saturation_level : `float`, optional
        The saturation level, or `None` when unknown.

    Returns
    -------
    width : `float` or `None`
        The median FWHM in pixels, or `None` when the image is not a 2-D
        array or fewer than five stars could be fitted.
    """
    if not isinstance(image, np.ndarray) or image.ndim != 2:
        return None
    if len(sources) < _STAR_WIDTH_MINIMUM_STARS:
        return None
    positions = _positions(sources)
    inside = (
        (positions[:, 0] >= 0)
        & (positions[:, 0] <= image.shape[1] - 1)
        & (positions[:, 1] >= 0)
        & (positions[:, 1] <= image.shape[0] - 1)
    )
    nearest = cKDTree(positions).query(positions, k=2)[0][:, 1]
    keep = inside & (
        nearest > float(resolve(POINT_SOURCE_STAR_WIDTH_ISOLATION_KERNELS).value) * kernel_width_px
    )
    candidates = np.flatnonzero(keep)
    if saturation_level is not None:
        limit = float(resolve(POINT_SOURCE_CLEAN_MAXIMUM_PEAK_FRACTION).value) * saturation_level
        half = max(round(kernel_width_px), 1)
        candidates = np.array(
            [index for index in candidates if _box_maximum(image, positions[index], half) < limit],
            dtype=int,
        )
    count = int(resolve(POINT_SOURCE_STAR_WIDTH_STAR_COUNT).value)
    first = _median_fwhm(image, positions[candidates[:count]], kernel_width_px)
    if first is None:
        return None
    # Second pass: nebulosity widens the bright "isolated" detections, and the
    # kernel (measured from the same image) is widened with them. Pick again,
    # now at the clean stars' isolation distance in star widths, and keep only
    # those whose light concentration is that of the stars (within
    # `POINT_SOURCE_CLEAN_CONCENTRATION_SIGMA` robust sigma of the median).
    # The width of the picked stars replaces the first only when the first is
    # wider by more than `POINT_SOURCE_STAR_WIDTH_INFLATION_TOLERANCE`, so a
    # normal field keeps the width it always had; when too few stars remain,
    # the first width stands.
    pool_size = _STAR_WIDTH_POOL_FACTOR * count
    far = candidates[nearest[candidates] > float(resolve(POINT_SOURCE_CLEAN_ISOLATION_FWHM).value) * first][
        :pool_size
    ]
    if far.size < _STAR_WIDTH_MINIMUM_STARS:
        return first
    concentration = _concentration(image, positions[far], first)
    # The robust spread (median absolute deviation) keeps a large share of
    # blobs from widening the limit.
    clipped = SigmaClip(
        sigma=float(resolve(POINT_SOURCE_CLEAN_CONCENTRATION_SIGMA).value),
        maxiters=_SIGMA_CLIP_ITERATIONS,
        stdfunc="mad_std",
    )(concentration)
    far = far[~np.ma.getmaskarray(clipped) & np.isfinite(concentration)][:count]
    second = _median_fwhm(image, positions[far], kernel_width_px)
    if second is None or first <= float(resolve(POINT_SOURCE_STAR_WIDTH_INFLATION_TOLERANCE).value) * second:
        return first
    return second


def _median_fwhm(image: np.ndarray, positions: np.ndarray, kernel_width_px: float) -> float | None:
    """Give the median Gaussian full width of some stars.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image.
    positions : `numpy.ndarray`
        Zero-based (x, y) of the stars, shape (n, 2).
    kernel_width_px : `float`
        The finder's kernel width in pixels; it sets the fit window.

    Returns
    -------
    width : `float` or `None`
        The median FWHM in pixels, or `None` when fewer than five stars
        could be fitted.
    """
    from photutils.psf import fit_fwhm

    if len(positions) < _STAR_WIDTH_MINIMUM_STARS:
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        widths = np.asarray(
            fit_fwhm(
                image,
                xypos=positions,
                fwhm=max(kernel_width_px / 1.7, 1.0),
                fit_shape=_odd_pixels(2.5 * kernel_width_px),
            ),
            dtype=float,
        )
    widths = widths[np.isfinite(widths) & (widths > 0)]
    if widths.size < _STAR_WIDTH_MINIMUM_STARS:
        return None
    return float(np.median(widths))
