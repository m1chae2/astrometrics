"""Purpose: Build and apply the three-layer equipment correction of a spectrum.

Description: A slitless spectrum carries the tilt, ripple and air bands of the
instrument and the night. This module measures them on stars whose true type
is known from a catalog, and removes them in three layers (issue #269):

1. The fixed shape: the colors the grating, optics and sensor favor. It is the
   median of many typed stars' spectra, divided by the matching blurred
   reference spectra, from every stack of one equipment setup. It changes only
   when the setup changes or when typed spectra have grown by about 20%.
2. The stack tilt: a straight-line correction from the other typed stars of
   the same stack (the night's air and focus). At least five others are
   needed (`MINIMUM_STARS_FOR_SCREEN`), because with three or four an odd star
   cannot be told from the rest, and at least three of them must agree.
3. The stack air bands: the oxygen and water bands, from at least three other
   A and B stars of the same stack.

A star never calibrates its own spectrum: each star's correction is built
from the other stars only (leave-one-out). The functions here are plain
numbers in and out. The library tables are in
`equipment_correction_store` (same folder), and the pipeline wiring is in
`pipeline.py` and `runner.py`.

Nothing here is public: the equipment correction is an internal detail of
spectroscopy and has no public name.
"""

import logging
import re
import warnings
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.polynomial import legendre
from scipy.ndimage import gaussian_filter1d
from scipy.stats import bootstrap

from astrometricslib.foundation.camera_names import normalize_camera_name
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_extinction import (
    extinction_correction_factor,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    line_skip_half_widths_angstrom,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FALLBACK_RESOLUTION_ELEMENT_ANGSTROM,
    ResolutionProfile,
)
from astrometricslib.pipelines.spectroscopy.processing.interstellar_extinction import redden_spectrum
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    REFERENCE_SPECTRAL_TYPES,
    blurred_reference_spectrum,
    nearest_reference_type,
)

logger = logging.getLogger(__name__)

__all__ = [
    "NO_GRATING",
    "REFERENCE_AIRMASS",
    "EquipmentSetup",
    "ScoreComparison",
    "ShapeFit",
    "StackCorrection",
    "StackSpectrum",
    "TypedSpectrum",
    "a_star_drift",
    "a_star_drift_with_reason",
    "build_shape",
    "compare_scores",
    "is_a_star_check_star",
    "is_calibration_star",
    "measure_tilt_and_ripple",
    "median_scores",
    "plan_stack_corrections",
    "should_rebuild",
]

_MEASURED_ON = ("199 stored spectra", "7 stacks", "2026-12-18")

# The airmass every library shape is stated at. A star's spectrum is scaled
# to it with the air's extinction curve before the shape is measured, and
# again, the other way, when the shape is applied to a star.
REFERENCE_AIRMASS = 1.0

# The share by which typed spectra must grow since the last build before the
# shape is built again. The user chose "about 20%" (2026-12-18).
REBUILD_GROWTH_FRACTION = TunedParameter(
    name="spectroscopy.equipment_rebuild_growth_fraction",
    default=0.2,
    unit="fraction",
    description="How much the count of typed spectra must grow before the fixed shape is rebuilt.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D55",
)

# A rebuilt shape is compared with the one in use on the same spectra. The
# median scores of a few dozen stars move by a fraction of a percent with one
# star more or less, so a plain "no worse" test refuses a clear gain in one
# score for noise in the other (version 4: tilt 12% better, ripple +0.16%).
# The noise is measured, by resampling the stars, and a loss within this many
# standard errors of the paired difference counts as no loss. Two is the usual
# rough 95% limit; it was chosen by judgment, not tuned on the library.
REBUILD_NOISE_ALLOWANCE_FACTOR = TunedParameter(
    name="spectroscopy.equipment_rebuild_noise_allowance_factor",
    default=2.0,
    unit="standard errors",
    description="How many standard errors of the paired score difference a rebuilt shape may be worse by.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
    status=EvidenceStatus.DESIGN_ESTIMATE,
)
# A standard error from resampling settles after about 100 draws; 200 keeps
# it steady to a few percent and costs well under a second for 100 stars.
REBUILD_BOOTSTRAP_DRAWS = TunedParameter(
    name="spectroscopy.equipment_rebuild_bootstrap_draws",
    default=200,
    unit="count",
    description="How many resamples of the scored stars measure the noise of a score difference.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
    status=EvidenceStatus.DESIGN_ESTIMATE,
)
# The resampling uses a fixed seed so the same spectra always give the same
# verdict. It is plumbing, not tuning.
_BOOTSTRAP_SEED = 269

# A typed star needs this signal-to-noise per resolution element to calibrate.
# Fainter stars add noise to the median faster than they add stars. The limit
# was 50 while the error bars were about half the real noise. When they were
# corrected (issue #297) it became 25, the value that keeps about the same
# number of calibration stars: 105 of 1,295 stored spectra passed 50 on the old
# error bars, and the 105th star reads 24.8 on the new ones (2026-12-21).
MINIMUM_CALIBRATION_SIGNAL_TO_NOISE = TunedParameter(
    name="spectroscopy.equipment_minimum_signal_to_noise",
    default=25.0,
    unit="ratio",
    description="The least signal-to-noise per resolution element of a star that calibrates the instrument.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("1,295 stored spectra", "15 stacks", "2026-12-21"),
)

# The fewest other typed stars a stack needs before its tilt or air bands are
# corrected. With one or two stars the median followed single stars' own
# ripple and the A band came out wrong (2026-12-18).
MINIMUM_STACK_STARS = TunedParameter(
    name="spectroscopy.equipment_minimum_stack_stars",
    default=3,
    unit="count",
    description="The fewest other typed stars a stack needs for its own tilt or air-band correction.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_MEASURED_ON,
)

# The degree of the polynomial under the fixed shape, and the width of the
# smoothing of what it leaves. Degree 6 with 15 A smoothing was the variant
# that cut the ripple by about 0.6 points in 4 of 7 stacks.
SHAPE_POLYNOMIAL_DEGREE = TunedParameter(
    name="spectroscopy.equipment_shape_polynomial_degree",
    default=6,
    unit="degree",
    description="The degree of the polynomial under the fixed equipment shape.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D55",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_MEASURED_ON,
)
SHAPE_SMOOTHING_ANGSTROM = TunedParameter(
    name="spectroscopy.equipment_shape_smoothing_angstrom",
    default=15.0,
    unit="Å",
    description="The width of the smoothing of what the polynomial leaves in the fixed shape (0 is none).",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D55",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_MEASURED_ON,
)

# The fewest typed stars a shape needs, and the fewest at a wavelength for the
# median there to count.
MINIMUM_SHAPE_STARS = TunedParameter(
    name="spectroscopy.equipment_minimum_shape_stars",
    default=5,
    unit="count",
    description="The fewest typed stars the fixed shape can be built from.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
)

# A drift notice needs enough recent A stars that the median tilt is not set
# by one or two of them, and an interval around that median that stays on one
# side of zero. The tilt limit equals the acceptance limit of the correction
# (0.03 per 1000 A); the ripple limit is above the 2-5% measured. A first
# study of the 8 checks in the library (2026-12-18) gave a false notice from
# three stars: Vega (a name the check must skip), a star with no known
# reddening and one blend (+0.47). The checks that stay valid lean both ways.
A_STAR_DRIFT_TILT_LIMIT = TunedParameter(
    name="spectroscopy.equipment_a_star_drift_tilt_limit",
    default=0.03,
    unit="per 1000 Å",
    description="The residual tilt of recent A stars, in the same direction, that raises a drift notice.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
)
A_STAR_DRIFT_RIPPLE_LIMIT = TunedParameter(
    name="spectroscopy.equipment_a_star_drift_ripple_limit",
    default=0.06,
    unit="fraction",
    description="The ripple of recent A stars that raises a drift notice when most of them exceed it.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
)
# Five is the fewest stars whose median needs three to agree: with four, a
# two-and-two split can move the median either way. With fewer than five the
# bootstrap interval of the median cannot be trusted either. Chosen from the
# eight real checks (2026-12-18), not tuned on them.
A_STAR_DRIFT_MINIMUM_STARS = TunedParameter(
    name="spectroscopy.equipment_a_star_drift_minimum_stars",
    default=5,
    unit="count",
    description="The fewest recent A stars that qualify as checks before a drift notice is possible.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("8 stored A-star checks", "2026-12-18"),
)
# The usual 95% two-sided interval; the notice needs the whole interval of the
# median tilt on one side of zero.
A_STAR_DRIFT_CONFIDENCE = TunedParameter(
    name="spectroscopy.equipment_a_star_drift_confidence",
    default=0.95,
    unit="fraction",
    description="The confidence of the interval of the median tilt that must exclude zero.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
)
A_STAR_RECENT_COUNT = TunedParameter(
    name="spectroscopy.equipment_a_star_recent_count",
    default=8,
    unit="count",
    description="How many of the setup's latest A-star checks are compared for a drift.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D55",
)

# A calibrating star whose own spectrum differs from the other stars' median
# by much more than the stars' usual spread is not trusted: a wrong catalog
# match, a blend or a crowded cluster field (Mirfak's field holds a cluster
# member with a tilt ten times the rest). The screen drops it before any
# median, from five stars up when the shape is built; with fewer, the spread
# is not known. A stack's tilt is screened from three calibrators up, because
# the median of three is already robust to one wild star.
OUTLIER_SIGMA = TunedParameter(
    name="spectroscopy.equipment_outlier_sigma",
    default=3.0,
    unit="robust sigma",
    description="How far above the usual spread a typed star's mismatch may be before it stops calibrating.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Mirfak stack", "2026-12-18"),
)
# A stack's tilt is the median line slope of its calibrators. It is applied
# only when it stands clear of the spread of those slopes: the standard error
# of the median is estimated from the agreeing calibrators, and a tilt within
# this many standard errors of zero is left alone, since correcting by noise
# adds noise. Two is the usual rough 95% limit, the same choice as
# `REBUILD_NOISE_ALLOWANCE_FACTOR`; it was chosen by judgment, not tuned.
STACK_TILT_NOISE_FACTOR = TunedParameter(
    name="spectroscopy.equipment_stack_tilt_noise_factor",
    default=2.0,
    unit="standard errors",
    description="How many standard errors from zero a stack's tilt must be before it is applied.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
    status=EvidenceStatus.DESIGN_ESTIMATE,
)
MINIMUM_STARS_FOR_SCREEN = TunedParameter(
    name="spectroscopy.equipment_minimum_stars_for_screen",
    default=5,
    unit="count",
    description="The fewest stars for the outlier screen; with fewer, every star is kept.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
)

# The strongest air band, whose depth tells whether a star's spectrum shows
# the air at all. A star whose depth is under 0.4 or over 2.5 times the median
# of the stars' depths is not taken for the air-band profile: a blended or
# misidentified spectrum shows none, and a very faint one shows noise.
_DEPTH_WINDOW_ANGSTROM = (7540.0, 7700.0)
DEPTH_RATIO_RANGE = TunedParameter(
    name="spectroscopy.equipment_air_band_depth_ratio_range",
    default=(0.4, 2.5),
    unit="× median depth",
    description="The oxygen A band depth, against the median star's, a star needs to shape the air bands.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Mirfak stack", "2026-12-18"),
)

# The farthest the air bands of one star may sit from another's, in Angstroms.
# Each star's wavelength scale is set from its own lines and is good to about
# 15 to 25 A, and the bands are fixed in the air.
MAXIMUM_BAND_SHIFT_ANGSTROM = TunedParameter(
    name="spectroscopy.equipment_maximum_band_shift_angstrom",
    default=48.0,
    unit="Å",
    description="The farthest the air bands of one star may sit from another's.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D55",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Mirfak stack", "2026-12-18"),
)

# The most scatter a star's flux may have about a straight line through the
# flanks of the oxygen A band (7400 to 7480 A and 7730 to 7800 A) and still
# shape the air-band correction. The A band is about 0.25 deep in log flux, so
# at a scatter of 0.15 or less the band stands out from the noise. Measured on
# the other hot stars of one stack, the bright ones scatter 0.02 to 0.13 and
# the faint ones 0.11 to 0.47, and a faint star's noise looks like a deep fake
# band (log -1.0 to -2.7). With this limit Navi's profile came out times 1.26
# at 7588 A instead of times 1.92 at 7632 A.
MAXIMUM_BAND_NOISE = TunedParameter(
    name="spectroscopy.equipment_maximum_band_noise",
    default=0.15,
    unit="log flux",
    description="The most scatter about the A band's flanks a star may have and still shape the air bands.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D68",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Navi stack", "Mirfak stack", "2026-12-19"),
)
_A_BAND_ANGSTROM = (7490.0, 7720.0)

# The wavelength grid the shape is stored and compared on, in Angstroms. The
# range is the response's own (4200 to 8000 A).
GRID_STEP_ANGSTROM = 4.0
_GRID_LOW_ANGSTROM = 4200.0
_GRID_HIGH_ANGSTROM = 8000.0

# The range the metrics are measured over: the response range, less 200 A at
# the red end where the second-order light and low sensitivity add noise.
_METRIC_LOW_ANGSTROM = 4200.0
_METRIC_HIGH_ANGSTROM = 7800.0

# The air bands the third layer corrects. Each is the band's own wavelengths
# and two flanks either side, from which the continuum under the band is read.
# The extents come from the Vega and Alcor measurements recorded in
# `atmospheric_mask`, widened for the water band that the mask leaves out.
_TELLURIC_BANDS: tuple[tuple[str, float, float, tuple[float, float], tuple[float, float]], ...] = (
    ("oxygen B band", 6860.0, 6960.0, (6760.0, 6850.0), (6970.0, 7050.0)),
    ("water band", 7160.0, 7340.0, (7060.0, 7150.0), (7350.0, 7390.0)),
    ("oxygen A band", 7490.0, 7720.0, (7400.0, 7480.0), (7730.0, 7800.0)),
)

# A gap in a spectrum wider than this is not interpolated across, in Angstroms.
_MAXIMUM_GAP_ANGSTROM = 25.0

_ROTATIONAL_OR_PECULIAR = re.compile(r"[epm]|Sh|Si|Sr|Cr|Eu|Hg")
# A subtype may be a decimal ("A1.5IV", "B8.5Ib-II"); the luminosity class
# follows it. An alternative type after a slash ("A8/F0III") is read too, so
# its own class is not lost.
_LUMINOSITY_CLASS = re.compile(r"^[\s\-/:]*(?:[OBAFGK]\d+(?:\.\d+)?)?[\s\-/:]*(Ia\+|Iab|Ia|Ib|III|II|IV|V|I)")
_TYPE_START = re.compile(r"^([OBAFGK])(\d+(?:\.\d+)?)")
_ALTERNATIVE_LETTER = re.compile(r"^[\s\-/:]*([OBAFGK])\d")
_A_CHECK_START = re.compile(r"^A([0-3])(?!\d)")
_EXCLUDED_NAMES = frozenset({"vega", "hd 172167"})
_TYPE_ORDER = "OBAFGK"


NO_GRATING = "no grating"
"""The grating part of a setup key when the stack names no grating."""

# The focal length is compared to this many millimeters, so a rounding
# difference in a stored value does not make a new setup.
_FOCAL_LENGTH_STEP_MM = 0.1


@dataclass(frozen=True)
class EquipmentSetup:
    """What makes two spectra come from the same equipment.

    A shape fitted for one camera does not fit the same camera behind another
    grating or on another telescope: the grating sets the colors that reach
    the sensor, the focal length sets how wide a star's trail is. A setup is
    therefore named by the camera, the grating and the focal length, all read
    from the stack that holds the spectrum (its camera, its filter, which is
    the grating on a spectral stack, and its focal length).

    Attributes
    ----------
    camera_name : `str`
        The camera's name.
    grating : `str`
        The grating's name as the stack records it, or an empty string when
        the stack names none.
    focal_length_mm : `float` or `None`
        The telescope focal length in millimeters, or `None` when the stack
        does not record it.
    """

    camera_name: str
    grating: str = ""
    focal_length_mm: float | None = None

    @property
    def grating_key(self) -> str:
        """Give the grating as it appears in the setup key.

        Returns
        -------
        grating : `str`
            The lower-case grating name with its spaces squeezed, or
            `NO_GRATING` when there is none (an empty name or ``"None"``).
        """
        name = " ".join(str(self.grating or "").lower().split())
        return NO_GRATING if name in ("", "none") else name

    @property
    def focal_length_key(self) -> str:
        """Give the focal length as it appears in the setup key.

        Returns
        -------
        focal_length : `str`
            The focal length in millimeters to the nearest 0.1, or
            ``"unknown focal length"`` when it is missing or not positive.
        """
        if self.focal_length_mm is None or not self.focal_length_mm > 0:
            return "unknown focal length"
        steps = round(float(self.focal_length_mm) / _FOCAL_LENGTH_STEP_MM)
        return f"{steps * _FOCAL_LENGTH_STEP_MM:.1f} mm"

    @property
    def key(self) -> str:
        """Name the setup, for the tables.

        Returns
        -------
        key : `str`
            The normalized camera name, the grating and the focal length,
            joined with ``" | "``. A change in any of the three is a
            different setup, with its own stored versions.
        """
        return " | ".join((normalize_camera_name(self.camera_name), self.grating_key, self.focal_length_key))

    def matches(self, camera_name: str, grating: str | None, focal_length_mm: float | None) -> bool:
        """Say whether a stack's equipment is this setup.

        Parameters
        ----------
        camera_name : `str`
            The stack's camera.
        grating : `str` or `None`
            The stack's filter (the grating on a spectral stack).
        focal_length_mm : `float` or `None`
            The stack's focal length.

        Returns
        -------
        is_match : `bool`
            `True` when the three give the same key as this setup.
        """
        return EquipmentSetup(camera_name, grating or "", focal_length_mm).key == self.key


@dataclass(frozen=True)
class TypedSpectrum:
    """One stored spectrum of a star with a catalog type, before the response.

    Attributes
    ----------
    star_id : `str`
        The star's id.
    name : `str`
        The star's name.
    stack_key : `int`
        The stack the spectrum came from.
    night : `str`
        The night's date, as text, or an empty string.
    catalog_type : `str`
        The catalog spectral type.
    signal_to_noise : `float`
        The headline signal-to-noise per resolution element.
    is_emission : `bool`
        Whether the spectrum shows the star's own emission lines.
    reddening_ebv : `float` or `None`
        Gaia's E(B-V) for the star, when stored.
    airmass : `float`
        The stack's airmass.
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.
    flux : `numpy.ndarray`
        The brightness after the quantum-efficiency correction only.
    resolution_element_angstrom : `float` or `None`
        The spectrum's own resolution element, as the extraction recorded it,
        or `None` when the record has none. The detection limits use it.
    zero_point_uncertainty_angstrom : `float` or `None`
        The uncertainty of the wavelength zero-point shift applied to the
        spectrum, or `None` when no shift was applied.
    """

    star_id: str
    name: str
    stack_key: int
    night: str
    catalog_type: str
    signal_to_noise: float
    is_emission: bool
    reddening_ebv: float | None
    airmass: float
    wavelength_angstrom: np.ndarray
    flux: np.ndarray
    resolution_element_angstrom: float | None = None
    zero_point_uncertainty_angstrom: float | None = None


@dataclass(frozen=True)
class ShapeFit:
    """The fixed equipment shape that `build_shape` fitted.

    Attributes
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The grid the shape is sampled on.
    log_shape : `numpy.ndarray`
        The natural log of the shape on that grid. A spectrum divided by the
        exponential of it is flat for a star that matches its reference.
    star_ids : `tuple` [`str`, ...]
        The stars that built it.
    night_count : `int`
        How many different nights those stars came from.
    """

    wavelength_angstrom: np.ndarray
    log_shape: np.ndarray
    star_ids: tuple[str, ...]
    night_count: int


@dataclass(frozen=True)
class StackSpectrum:
    """One star of a stack, after the fixed shape and the air's extinction.

    Attributes
    ----------
    index : `int`
        The star's place in the run.
    catalog_type : `str` or `None`
        The catalog type, `None` when the star has none.
    signal_to_noise : `float` or `None`
        The estimated signal-to-noise per resolution element.
    reddening_ebv : `float` or `None`
        Gaia's E(B-V), when stored.
    name : `str`
        The star's name, for the exclusion of stars that cannot calibrate.
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.
    flux : `numpy.ndarray`
        The brightness after layer 1 and the extinction scaling.
    """

    index: int
    catalog_type: str | None
    signal_to_noise: float | None
    reddening_ebv: float | None
    name: str
    wavelength_angstrom: np.ndarray
    flux: np.ndarray


@dataclass(frozen=True)
class StackCorrection:
    """What layers 2 and 3 do to one star's spectrum.

    Attributes
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The grid the correction is sampled on.
    log_divisor : `numpy.ndarray`
        The natural log of what the spectrum is divided by.
    is_tilt_applied : `bool`
        Whether layer 2 was applied.
    is_telluric_applied : `bool`
        Whether layer 3 was applied.
    """

    wavelength_angstrom: np.ndarray
    log_divisor: np.ndarray
    is_tilt_applied: bool
    is_telluric_applied: bool

    def factor_at(self, wavelength_angstrom: np.ndarray) -> np.ndarray:
        """Give what the spectrum is multiplied by.

        Parameters
        ----------
        wavelength_angstrom : `numpy.ndarray`
            The wavelengths, in Angstroms. Outside the grid the nearest
            value holds.

        Returns
        -------
        factor : `numpy.ndarray`
            One over the divisor at each wavelength.
        """
        return np.exp(-np.interp(wavelength_angstrom, self.wavelength_angstrom, self.log_divisor))


def _grid() -> np.ndarray:
    """Give the wavelength grid.

    Returns
    -------
    grid : `numpy.ndarray`
        The grid, in Angstroms.
    """
    return np.arange(_GRID_LOW_ANGSTROM, _GRID_HIGH_ANGSTROM + 0.5 * GRID_STEP_ANGSTROM, GRID_STEP_ANGSTROM)


def _nanmedian(values: np.ndarray, axis: int | None = None) -> np.ndarray | float:
    """Take a median that ignores NaN and stays quiet for all-NaN columns.

    Parameters
    ----------
    values : `numpy.ndarray`
        The values.
    axis : `int`, optional
        The axis to take the median along.

    Returns
    -------
    median : `numpy.ndarray` or `float`
        The median, NaN where nothing is finite.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(values, axis=axis)


_TEMPLATE_CACHE: dict[tuple[str, int], tuple[np.ndarray, np.ndarray]] = {}


def _template(label: str, profile: ResolutionProfile | None) -> tuple[np.ndarray, np.ndarray]:
    """Give a bundled reference spectrum, blurred like the instrument.

    Parameters
    ----------
    label : `str`
        A label of `REFERENCE_SPECTRAL_TYPES`.
    profile : `ResolutionProfile` or `None`
        The instrument's line spread.

    Returns
    -------
    template : `tuple` [`numpy.ndarray`, `numpy.ndarray`]
        The wavelengths and brightness, cached for the run.
    """
    key = (label, id(profile))
    if key not in _TEMPLATE_CACHE:
        _TEMPLATE_CACHE[key] = blurred_reference_spectrum(
            label, resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value, profile
        )
    return _TEMPLATE_CACHE[key]


def _reference_on(
    wavelength_angstrom: np.ndarray, label: str, ebv: float | None, profile: ResolutionProfile | None
) -> np.ndarray:
    """Give a blurred, reddened reference at some wavelengths.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.
    label : `str`
        The reference's label.
    ebv : `float` or `None`
        The star's reddening; `None` or zero adds none.
    profile : `ResolutionProfile` or `None`
        The instrument's line spread.

    Returns
    -------
    reference : `numpy.ndarray`
        The reference brightness, interpolated to the wavelengths.
    """
    template_wavelength, template_flux = _template(label, profile)
    reference = np.interp(wavelength_angstrom, template_wavelength, template_flux)
    if ebv:
        reference = redden_spectrum(wavelength_angstrom, reference, float(ebv))
    return reference


def _parse_type(catalog_type: str | None) -> tuple[str, str] | None:
    """Split a catalog type into its letter-and-digit start and the rest.

    Parameters
    ----------
    catalog_type : `str` or `None`
        A catalog spectral type.

    Returns
    -------
    parts : `tuple` [`str`, `str`] or `None`
        The first letter and the text after the digit, or `None` when the
        text does not begin with a letter and a digit.
    """
    if not catalog_type:
        return None
    match = _TYPE_START.match(catalog_type.strip())
    if match is None:
        return None
    return match.group(1), catalog_type.strip()[match.end() :]


def _luminosity_class(rest: str) -> tuple[str, str]:
    """Read the luminosity class after a type's digit.

    Parameters
    ----------
    rest : `str`
        The text after the digit.

    Returns
    -------
    class_and_suffix : `tuple` [`str`, `str`]
        The class (empty when none is written) and what follows it.
    """
    match = _LUMINOSITY_CLASS.match(rest)
    if match is None:
        return "", rest
    return match.group(1), rest[match.end() :]


def is_calibration_star(
    catalog_type: str | None, signal_to_noise: float | None, is_emission: bool, name: str = ""
) -> bool:
    """Say whether a star may calibrate the instrument.

    A star qualifies with a catalog type that has a letter and a digit, a
    signal-to-noise of at least `MINIMUM_CALIBRATION_SIGNAL_TO_NOISE`, and no
    emission lines. Supergiants, bright giants, peculiar stars, F to K giants,
    K stars and Vega are left out: their spectra differ from the nearest
    main-sequence reference by more than the instrument does.

    Parameters
    ----------
    catalog_type : `str` or `None`
        The catalog spectral type.
    signal_to_noise : `float` or `None`
        The signal-to-noise per resolution element.
    is_emission : `bool`
        Whether the spectrum shows emission lines.
    name : `str`, optional
        The star's name.

    Returns
    -------
    qualifies : `bool`
        `True` when the star may calibrate.
    """
    parts = _parse_type(catalog_type)
    if parts is None or is_emission or name.strip().lower() in _EXCLUDED_NAMES:
        return False
    if signal_to_noise is None or signal_to_noise < resolve(MINIMUM_CALIBRATION_SIGNAL_TO_NOISE).value:
        return False
    letter, rest = parts
    alternative = _ALTERNATIVE_LETTER.match(rest)
    # A type written as two ("A8/F0III") is as cool as its cooler half.
    letters = letter if alternative is None else max(letter, alternative.group(1), key=_TYPE_ORDER.index)
    if letters == "K":
        return False
    luminosity, suffix = _luminosity_class(rest)
    if luminosity in {"I", "Ia", "Iab", "Ib", "Ia+", "II"}:
        return False
    if luminosity == "III" and letters in "FGK":
        return False
    return _ROTATIONAL_OR_PECULIAR.search(suffix) is None


def is_a_star_check_star(
    catalog_type: str | None,
    signal_to_noise: float | None,
    is_emission: bool,
    name: str = "",
    reddening_ebv: float | None = None,
) -> bool:
    """Say whether a star is an A0 to A3 dwarf or subgiant, well observed.

    The check compares the star with an unreddened reference that is then
    reddened by the star's catalog E(B-V), so a star with no known E(B-V) is
    left out: dust alone tilts a spectrum by about 0.06 per 1000 Angstroms
    for E(B-V) = 0.1. A star on the name exclusion list (Vega) is left out.

    Parameters
    ----------
    catalog_type : `str` or `None`
        The catalog spectral type.
    signal_to_noise : `float` or `None`
        The signal-to-noise per resolution element.
    is_emission : `bool`
        Whether the spectrum shows emission lines.
    name : `str`, optional
        The star's name.
    reddening_ebv : `float` or `None`, optional
        The catalog E(B-V). `None` means it is not known.

    Returns
    -------
    qualifies : `bool`
        `True` for a dwarf or subgiant (class V or IV written in the type) of
        type A0 to A3 that passes `is_calibration_star` and has a known
        E(B-V).
    """
    if reddening_ebv is None or not np.isfinite(reddening_ebv):
        return False
    if not is_calibration_star(catalog_type, signal_to_noise, is_emission, name):
        return False
    if _A_CHECK_START.match((catalog_type or "").strip()) is None:
        return False
    _, rest = _parse_type(catalog_type) or ("", "")
    luminosity, _ = _luminosity_class(rest)
    return luminosity in {"V", "IV"}


def _on_grid(wavelength_angstrom: np.ndarray, flux: np.ndarray) -> np.ndarray:
    """Resample a spectrum onto the grid, leaving gaps empty.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.
    flux : `numpy.ndarray`
        The brightness; NaN and non-positive values are left out.

    Returns
    -------
    on_grid : `numpy.ndarray`
        The brightness on the grid, NaN outside the data and across gaps.
    """
    wavelength_angstrom = np.asarray(wavelength_angstrom, dtype=float)
    flux = np.asarray(flux, dtype=float)
    usable = np.isfinite(wavelength_angstrom) & np.isfinite(flux) & (flux > 0)
    grid = _grid()
    if usable.sum() < 10:
        return np.full(grid.size, np.nan)
    w = wavelength_angstrom[usable]
    f = flux[usable]
    order = np.argsort(w)
    w, f = w[order], f[order]
    values = np.interp(grid, w, f, left=np.nan, right=np.nan)
    gap = np.interp(grid, w, np.r_[np.diff(w), 0.0]) > _MAXIMUM_GAP_ANGSTROM
    values[gap] = np.nan
    return values


def _line_and_air_mask(profile: ResolutionProfile | None) -> np.ndarray:
    """Mark the grid points near strong hydrogen lines or inside air bands.

    Parameters
    ----------
    profile : `ResolutionProfile` or `None`
        The instrument's line spread, which sets how wide each line's band is.

    Returns
    -------
    is_masked : `numpy.ndarray`
        `True` where a grid point is left out of the fits.
    """
    grid = _grid()
    masked = np.zeros(grid.size, dtype=bool)
    lines = (3970.0, 4102.0, 4340.0, 4861.0, 6563.0)
    half_widths = line_skip_half_widths_angstrom(profile, resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value)
    for line, half_width in zip(lines, half_widths, strict=True):
        masked |= np.abs(grid - line) <= half_width
    masked |= _air_band_mask(grid)
    return masked


def _air_band_mask(wavelength_angstrom: np.ndarray) -> np.ndarray:
    """Mark wavelengths inside the three air bands.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.

    Returns
    -------
    is_in_band : `numpy.ndarray`
        `True` inside a band.
    """
    inside = np.zeros(np.shape(wavelength_angstrom), dtype=bool)
    for _name, low, high, _flank_low, _flank_high in _TELLURIC_BANDS:
        inside |= (wavelength_angstrom >= low) & (wavelength_angstrom <= high)
    return inside


def _log_ratio_on_grid(
    wavelength_angstrom: np.ndarray,
    flux: np.ndarray,
    catalog_type: str,
    ebv: float | None,
    profile: ResolutionProfile | None,
) -> np.ndarray | None:
    """Divide a star's spectrum by its blurred reference, in log space.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.
    flux : `numpy.ndarray`
        The brightness.
    catalog_type : `str`
        The catalog type, which picks the nearest main-sequence reference.
    ebv : `float` or `None`
        The star's reddening, applied to the reference.
    profile : `ResolutionProfile` or `None`
        The instrument's line spread.

    Returns
    -------
    log_ratio : `numpy.ndarray` or `None`
        The log of spectrum over reference, less its median, or `None` when
        no reference matches or too little of the spectrum is usable.
    """
    label = nearest_reference_type(catalog_type)
    if label is None:
        return None
    values = _on_grid(wavelength_angstrom, flux)
    if np.isfinite(values).sum() < 0.5 * values.size:
        return None
    ratio = np.log(values / _reference_on(_grid(), label, ebv, profile))
    return ratio - _nanmedian(ratio)


def _agreeing(rows: np.ndarray, masked: np.ndarray) -> np.ndarray:
    """Pick the rows whose shape agrees with the others'.

    Each row's mismatch is the RMS of its difference from the median row over
    the points outside `masked`. A row whose mismatch is above the median
    mismatch by more than `OUTLIER_SIGMA` robust sigmas is left out. Fewer
    than `MINIMUM_STARS_FOR_SCREEN` rows are all kept: with three or four
    rows the robust spread (the median of the gaps) is too small to tell an
    outlier from the rest.

    Parameters
    ----------
    rows : `numpy.ndarray`
        One log ratio per row, on the grid.
    masked : `numpy.ndarray`
        Grid points the comparison skips.

    Returns
    -------
    keep : `numpy.ndarray`
        `True` for each row to keep.
    """
    keep = np.ones(len(rows), dtype=bool)
    if len(rows) < int(resolve(MINIMUM_STARS_FOR_SCREEN).value):
        return keep
    median = _nanmedian(rows, axis=0)
    points = np.isfinite(median) & ~masked
    mismatch = np.array([
        np.sqrt(np.nanmean((row[points] - median[points]) ** 2)) if np.isfinite(row[points]).any() else np.inf
        for row in rows
    ])
    centre = np.median(mismatch[np.isfinite(mismatch)])
    spread = 1.4826 * np.median(np.abs(mismatch[np.isfinite(mismatch)] - centre))
    limit = centre + float(resolve(OUTLIER_SIGMA).value) * max(spread, 1e-6)
    return mismatch <= limit


def _depth_consistent(depths: np.ndarray) -> np.ndarray:
    """Pick the stars whose strongest air band has a typical depth.

    Parameters
    ----------
    depths : `numpy.ndarray`
        One row per star: the log depth of the air bands on the grid, as
        `_band_profile` gives it.

    Returns
    -------
    keep : `numpy.ndarray`
        `True` for a star whose oxygen A band depth is within
        `DEPTH_RATIO_RANGE` times the median depth. All stars are kept when
        the median star shows no band.
    """
    grid = _grid()
    window = (grid >= _DEPTH_WINDOW_ANGSTROM[0]) & (grid <= _DEPTH_WINDOW_ANGSTROM[1])
    deepest = np.array([
        -np.nanmin(row[window]) if np.isfinite(row[window]).any() else np.nan for row in depths
    ])
    median = np.nanmedian(deepest) if np.isfinite(deepest).any() else np.nan
    if not np.isfinite(median) or median <= 0.0:
        return np.ones(len(depths), dtype=bool)
    low, high = resolve(DEPTH_RATIO_RANGE).value
    return np.isfinite(deepest) & (deepest >= low * median) & (deepest <= high * median)


def build_shape(
    spectra: Sequence[TypedSpectrum],
    profile: ResolutionProfile | None,
    normalize_to: tuple[np.ndarray, np.ndarray] | None = None,
) -> ShapeFit | None:
    """Fit the fixed equipment shape from many typed stars.

    Each star's quantum-efficiency-corrected spectrum is scaled to
    `REFERENCE_AIRMASS`, divided by its blurred reference (with the star's
    reddening put on the reference), and turned to log space. The median over
    stars at each grid point is fitted with a Legendre polynomial that leaves
    out the hydrogen lines and the air bands, plus the smoothed remainder
    outside them. Inside the air bands the polynomial alone is used.

    Parameters
    ----------
    spectra : `Sequence` [`TypedSpectrum`]
        The typed spectra. The caller chooses them with `is_calibration_star`.
    profile : `ResolutionProfile` or `None`
        The instrument's line spread.
    normalize_to : `tuple` [`numpy.ndarray`, `numpy.ndarray`], optional
        A wavelength grid and the log of an earlier response on it. The
        shape is shifted so that its median matches that response's, which
        keeps the flux scale of existing spectra.

    Returns
    -------
    shape : `ShapeFit` or `None`
        The shape, or `None` with fewer than `MINIMUM_SHAPE_STARS` usable
        stars.
    """
    grid = _grid()
    rows: list[np.ndarray] = []
    used: list[TypedSpectrum] = []
    for spectrum in spectra:
        scaled = np.asarray(spectrum.flux, dtype=float) * extinction_correction_factor(
            spectrum.wavelength_angstrom, spectrum.airmass, REFERENCE_AIRMASS
        )
        row = _log_ratio_on_grid(
            spectrum.wavelength_angstrom, scaled, spectrum.catalog_type, spectrum.reddening_ebv, profile
        )
        if row is not None:
            rows.append(row)
            used.append(spectrum)
    if len(rows) < resolve(MINIMUM_SHAPE_STARS).value:
        return None
    masked = _line_and_air_mask(profile)
    stacked = np.array(rows)
    keep = _agreeing(stacked, masked)
    stacked = stacked[keep]
    used = [spectrum for spectrum, kept in zip(used, keep, strict=True) if kept]
    enough = np.isfinite(stacked).sum(axis=0) >= resolve(MINIMUM_SHAPE_STARS).value
    median = np.where(enough, _nanmedian(np.where(np.isfinite(stacked), stacked, np.nan), axis=0), np.nan)
    fit_points = np.isfinite(median) & ~masked
    scaled_x = (grid - 6000.0) / 1800.0
    coefficients = legendre.legfit(
        scaled_x[fit_points], median[fit_points], int(resolve(SHAPE_POLYNOMIAL_DEGREE).value)
    )
    log_shape = legendre.legval(scaled_x, coefficients)
    smoothing = float(resolve(SHAPE_SMOOTHING_ANGSTROM).value)
    if smoothing > 0:
        weights = fit_points.astype(float)
        residual = np.where(fit_points, median - log_shape, 0.0)
        sigma = smoothing / 2.3548 / GRID_STEP_ANGSTROM
        smooth = gaussian_filter1d(residual, sigma, mode="constant") / np.maximum(
            gaussian_filter1d(weights, sigma, mode="constant"), 1e-6
        )
        log_shape = log_shape + np.where(masked, 0.0, np.nan_to_num(smooth))
    if normalize_to is not None:
        log_shape = log_shape + float(
            np.median(np.interp(grid, normalize_to[0], normalize_to[1]) - log_shape)
        )
    nights = {spectrum.night for spectrum in used if spectrum.night}
    return ShapeFit(
        wavelength_angstrom=grid,
        log_shape=log_shape,
        star_ids=tuple(sorted({spectrum.star_id for spectrum in used})),
        night_count=len(nights),
    )


def _bandpass(wavelength_angstrom: np.ndarray, values: np.ndarray) -> np.ndarray:
    """Keep the ripple between about 50 and 300 Angstroms.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.
    values : `numpy.ndarray`
        The values to filter, one per wavelength.

    Returns
    -------
    filtered : `numpy.ndarray`
        A 50 A smoothing less a 300 A smoothing, so smooth tilt and single
        noisy samples both fall out.
    """
    step = float(np.median(np.diff(wavelength_angstrom)))
    grid = np.arange(wavelength_angstrom.min(), wavelength_angstrom.max() + step, step)
    index = np.rint((wavelength_angstrom - wavelength_angstrom.min()) / step).astype(int)
    summed = np.zeros(grid.size)
    counted = np.zeros(grid.size)
    summed[index] = values
    counted[index] = 1.0

    def smoothed(width_angstrom: float) -> np.ndarray:
        """Smooth the filled grid by a Gaussian of this width (FWHM).

        Parameters
        ----------
        width_angstrom : `float`
            The width, in Angstroms.

        Returns
        -------
        smoothed : `numpy.ndarray`
            The smoothed values, normalized by the smoothed count.
        """
        sigma = width_angstrom / 2.3548 / step
        return gaussian_filter1d(summed, sigma, mode="constant") / np.maximum(
            gaussian_filter1d(counted, sigma, mode="constant"), 1e-6
        )

    return (smoothed(50.0) - smoothed(300.0))[index]


def measure_tilt_and_ripple(
    wavelength_angstrom: np.ndarray,
    flux: np.ndarray,
    catalog_type: str,
    ebv: float | None,
    profile: ResolutionProfile | None,
) -> tuple[float, float] | None:
    """Measure how far a corrected spectrum is from its blurred reference.

    The tilt is the slope, per 1000 Angstroms, of the log of spectrum over
    reference, with the hydrogen lines and air bands left out. The ripple is
    the RMS of the 50 to 300 A structure left after a cubic fit, taken against
    the best of the nearest type and its two neighbors on the ladder.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.
    flux : `numpy.ndarray`
        The corrected brightness.
    catalog_type : `str`
        The catalog type.
    ebv : `float` or `None`
        The star's reddening.
    profile : `ResolutionProfile` or `None`
        The instrument's line spread.

    Returns
    -------
    scores : `tuple` [`float`, `float`] or `None`
        The tilt and the ripple (a fraction), or `None` when the type has no
        reference or too few samples are usable.
    """
    label = nearest_reference_type(catalog_type)
    if label is None:
        return None
    wavelength_angstrom = np.asarray(wavelength_angstrom, dtype=float)
    flux = np.asarray(flux, dtype=float)
    usable = (
        np.isfinite(flux)
        & (flux > 0)
        & (wavelength_angstrom >= _METRIC_LOW_ANGSTROM)
        & (wavelength_angstrom <= _METRIC_HIGH_ANGSTROM)
        & ~_air_band_mask(wavelength_angstrom)
    )
    if usable.sum() < 100:
        return None
    x = wavelength_angstrom[usable]
    y = flux[usable]
    position = REFERENCE_SPECTRAL_TYPES.index(label)
    best_ripple: float | None = None
    for neighbor in range(max(0, position - 1), min(len(REFERENCE_SPECTRAL_TYPES), position + 2)):
        ratio = y / _reference_on(x, REFERENCE_SPECTRAL_TYPES[neighbor], ebv, profile)
        ratio = ratio / np.median(ratio)
        scaled = (x - x.mean()) / (x.max() - x.min()) * 2.0
        remainder = ratio - legendre.legval(scaled, legendre.legfit(scaled, ratio, 3))
        ripple = float(np.sqrt(np.mean(_bandpass(x, remainder) ** 2)))
        if best_ripple is None or ripple < best_ripple:
            best_ripple = ripple
    line_free = ~_line_and_air_mask_at(x, profile)
    log_ratio = np.log(y[line_free] / _reference_on(x[line_free], label, ebv, profile))
    tilt = float(np.polyfit((x[line_free] - 6000.0) / 1000.0, log_ratio, 1)[0])
    return tilt, float(best_ripple)


def _line_and_air_mask_at(wavelength_angstrom: np.ndarray, profile: ResolutionProfile | None) -> np.ndarray:
    """Mark wavelengths near strong hydrogen lines or inside air bands.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.
    profile : `ResolutionProfile` or `None`
        The instrument's line spread.

    Returns
    -------
    is_masked : `numpy.ndarray`
        `True` where a wavelength is left out.
    """
    masked = _air_band_mask(wavelength_angstrom)
    lines = (3970.0, 4102.0, 4340.0, 4861.0, 6563.0)
    half_widths = line_skip_half_widths_angstrom(profile, resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value)
    for line, half_width in zip(lines, half_widths, strict=True):
        masked |= np.abs(wavelength_angstrom - line) <= half_width
    return masked


def median_scores(scores: Sequence[tuple[float, float]]) -> tuple[float, float] | None:
    """Give the median residual tilt size and ripple of some spectra.

    Parameters
    ----------
    scores : `Sequence` [`tuple` [`float`, `float`]]
        Each spectrum's tilt and ripple from `measure_tilt_and_ripple`.

    Returns
    -------
    medians : `tuple` [`float`, `float`] or `None`
        The median of the tilt's size and of the ripple, or `None` when
        there are no scores.
    """
    if not scores:
        return None
    array = np.asarray(scores, dtype=float)
    return float(np.median(np.abs(array[:, 0]))), float(np.median(array[:, 1]))


@dataclass(frozen=True)
class ScoreComparison:
    """How a rebuilt shape's scores compare with the shape in use.

    Attributes
    ----------
    new_medians : `tuple` [`float`, `float`]
        The candidate's median tilt size and median ripple.
    old_medians : `tuple` [`float`, `float`]
        The same medians for the version in use.
    differences : `tuple` [`float`, `float`]
        Candidate minus in use, for the tilt and the ripple. Negative is
        better.
    allowances : `tuple` [`float`, `float`]
        The noise allowance of each difference: the factor times the
        standard error of the paired difference.
    is_better : `bool`
        `True` when the candidate is accepted.
    spectrum_count : `int`
        How many spectra were scored with both responses.
    """

    new_medians: tuple[float, float]
    old_medians: tuple[float, float]
    differences: tuple[float, float]
    allowances: tuple[float, float]
    is_better: bool
    spectrum_count: int

    def describe(self) -> str:
        """Say the comparison in plain words.

        Returns
        -------
        sentence : `str`
            The two differences, as percentages of the version in use, and
            the noise allowance of each.
        """

        def part(name: str, index: int) -> str:
            """Give one score's clause.

            Parameters
            ----------
            name : `str`
                The score's name.
            index : `int`
                0 for the tilt, 1 for the ripple.

            Returns
            -------
            clause : `str`
                The clause for the sentence.
            """
            old = self.old_medians[index]
            change = 100.0 * self.differences[index] / old if old else float("nan")
            word = "better" if self.differences[index] < 0 else "worse"
            return (
                f"{name} {abs(change):.2f}% {word} ({self.new_medians[index]:.4f} against {old:.4f}; "
                f"noise allowance {self.allowances[index]:.4f})"
            )

        return (
            f"{part('median tilt', 0)}, {part('median ripple', 1)}, over {self.spectrum_count} stars; "
            "a score may be worse by no more than its noise allowance and at least one must be better"
        )


def compare_scores(
    new_scores: Sequence[tuple[float, float] | None], old_scores: Sequence[tuple[float, float] | None]
) -> ScoreComparison | None:
    """Decide whether a rebuilt shape is better than the one in use.

    Both versions are scored on the same stars, so the stars are resampled
    together (with replacement, fixed seed) and the spread of the difference
    of the two medians gives the noise of each comparison. The candidate is
    accepted when neither median is worse than the version in use by more
    than the allowance (a factor times that spread) and at least one is
    better.

    Parameters
    ----------
    new_scores : `Sequence` [`tuple` [`float`, `float`] or `None`]
        The candidate's tilt and ripple of each star, `None` for a star that
        could not be scored.
    old_scores : `Sequence` [`tuple` [`float`, `float`] or `None`]
        The same for the version in use, in the same order.

    Returns
    -------
    comparison : `ScoreComparison` or `None`
        The comparison, or `None` when no star was scored with both.
    """
    pairs = [(new, old) for new, old in zip(new_scores, old_scores, strict=True) if new and old]
    if not pairs:
        return None
    new = np.abs(np.asarray([pair[0] for pair in pairs], dtype=float))
    old = np.abs(np.asarray([pair[1] for pair in pairs], dtype=float))
    # Only the tilt's size matters, not its sign.
    new_medians = np.median(new, axis=0)
    old_medians = np.median(old, axis=0)
    differences = new_medians - old_medians
    count = len(pairs)
    if count < 2:
        spread = np.zeros(2)
    else:
        draws = int(resolve(REBUILD_BOOTSTRAP_DRAWS).value)
        chosen = np.random.default_rng(_BOOTSTRAP_SEED).integers(0, count, size=(draws, count))
        resampled = np.median(new[chosen], axis=1) - np.median(old[chosen], axis=1)
        spread = resampled.std(axis=0, ddof=1)
    allowances = resolve(REBUILD_NOISE_ALLOWANCE_FACTOR).value * spread
    not_worse = bool(np.all(differences <= allowances))
    is_better = not_worse and bool(np.any(differences < 0))
    return ScoreComparison(
        (float(new_medians[0]), float(new_medians[1])),
        (float(old_medians[0]), float(old_medians[1])),
        (float(differences[0]), float(differences[1])),
        (float(allowances[0]), float(allowances[1])),
        is_better,
        count,
    )


def should_rebuild(
    last_typed_count: int | None, typed_count: int, last_fingerprint: str | None, fingerprint: str
) -> str | None:
    """Decide whether the fixed shape is built again.

    Parameters
    ----------
    last_typed_count : `int` or `None`
        How many typed spectra the latest attempt (accepted or rejected) was
        built from, or `None` when there was none.
    typed_count : `int`
        How many typed spectra the library has now.
    last_fingerprint : `str` or `None`
        The setup fingerprint of the latest attempt.
    fingerprint : `str`
        The setup's fingerprint now.

    Returns
    -------
    reason : `str` or `None`
        Why to build (a short phrase for the log), or `None` to keep the
        current version.
    """
    if last_typed_count is None:
        return "the setup has no version yet"
    if last_fingerprint != fingerprint:
        return "the setup changed"
    growth = resolve(REBUILD_GROWTH_FRACTION).value
    if typed_count >= last_typed_count * (1.0 + growth) and typed_count > last_typed_count:
        return f"typed spectra grew from {last_typed_count} to {typed_count}"
    return None


def _spectrum_ratio(star: StackSpectrum, profile: ResolutionProfile | None) -> np.ndarray | None:
    """Give a stack star's log ratio on the grid.

    Parameters
    ----------
    star : `StackSpectrum`
        The star.
    profile : `ResolutionProfile` or `None`
        The instrument's line spread.

    Returns
    -------
    log_ratio : `numpy.ndarray` or `None`
        See `_log_ratio_on_grid`, or `None` for a star with no type.
    """
    if star.catalog_type is None:
        return None
    return _log_ratio_on_grid(
        star.wavelength_angstrom, star.flux, star.catalog_type, star.reddening_ebv, profile
    )


def _tilt_decision(rows: np.ndarray, masked: np.ndarray) -> tuple[np.ndarray | None, np.ndarray, str | None]:
    """Decide whether a set of calibrators gives a tilt worth applying.

    The calibrators are screened against each other only (`_agreeing`), and
    that screen needs `MINIMUM_STARS_FOR_SCREEN` of them: with fewer it cannot
    tell an outlier from the rest, so no tilt is applied. The count is of the
    set given, so a star in a stack of exactly that many calibrators, whose
    own set is one short, gets no tilt. After the screen at least
    `MINIMUM_STACK_STARS` calibrators must agree. The tilt is the median of
    their line slopes. Its noise is the standard error of that median, taken
    from the spread of the agreeing slopes. The tilt is applied only when it is
    more than `STACK_TILT_NOISE_FACTOR` standard errors from zero.

    Parameters
    ----------
    rows : `numpy.ndarray`
        The calibrators' log ratios, one row each, on the grid.
    masked : `numpy.ndarray`
        Grid points left out of the fits.

    Returns
    -------
    curve, keep, reason : `tuple`
        The tilt line (`None` when it is not applied), `True` for each row
        that agrees, and a plain sentence saying why no tilt is applied
        (`None` when it is).
    """
    screen_minimum = int(resolve(MINIMUM_STARS_FOR_SCREEN).value)
    if len(rows) < screen_minimum:
        return (
            None,
            np.ones(len(rows), dtype=bool),
            f"{len(rows)} calibrator(s), {screen_minimum} needed to screen them against each other",
        )
    keep = _agreeing(rows, masked)
    agreeing = rows[keep]
    agree_minimum = int(resolve(MINIMUM_STACK_STARS).value)
    if len(agreeing) < agree_minimum:
        return None, keep, f"{len(agreeing)} calibrator(s) agree, {agree_minimum} needed"
    grid = _grid()
    slopes = []
    for row in agreeing:
        points = np.isfinite(row) & ~masked
        slopes.append(np.polynomial.polynomial.polyfit((grid[points] - 6000.0) / 1000.0, row[points], 1)[1])
    tilt = float(np.median(slopes))
    # The standard error of a median is about 1.25 times that of the mean.
    allowance = (
        float(resolve(STACK_TILT_NOISE_FACTOR).value) * 1.2533 * np.std(slopes, ddof=1) / np.sqrt(len(slopes))
    )
    if abs(tilt) <= allowance:
        return (
            None,
            keep,
            f"tilt {100 * tilt:+.1f}% per 1000 Angstroms is within its noise "
            f"allowance {100 * allowance:.1f}%",
        )
    return _tilt_curve(agreeing, masked), keep, None


def _tilt_curve(others: np.ndarray, masked: np.ndarray) -> np.ndarray:
    """Fit a straight line to the median of other stars' log ratios.

    Parameters
    ----------
    others : `numpy.ndarray`
        The other stars' log ratios, one row each, on the grid.
    masked : `numpy.ndarray`
        Grid points left out of the fit.

    Returns
    -------
    curve : `numpy.ndarray`
        The line, on the grid, with its median removed.
    """
    grid = _grid()
    median = _nanmedian(others, axis=0)
    fit_points = np.isfinite(median) & ~masked
    line = np.polynomial.polynomial.polyfit((grid[fit_points] - 6000.0) / 1000.0, median[fit_points], 1)
    curve = np.polynomial.polynomial.polyval((grid - 6000.0) / 1000.0, line)
    return curve - np.median(curve)


def _band_profile(log_ratio: np.ndarray, tilt: np.ndarray) -> np.ndarray:
    """Read the log depth of the air bands in one log ratio.

    Parameters
    ----------
    log_ratio : `numpy.ndarray`
        A star's log ratio on the grid.
    tilt : `numpy.ndarray`
        The tilt already removed by layer 2, on the grid.

    Returns
    -------
    depth : `numpy.ndarray`
        The log of the star's brightness against a straight line through the
        band's flanks, inside each band (zero elsewhere, NaN when the flanks
        have no data).
    """
    grid = _grid()
    ratio = log_ratio - tilt
    depth = np.zeros(grid.size)
    for _name, low, high, flank_low, flank_high in _TELLURIC_BANDS:
        flanks = ((grid >= flank_low[0]) & (grid <= flank_low[1])) | (
            (grid >= flank_high[0]) & (grid <= flank_high[1])
        )
        inside = (grid >= low) & (grid <= high)
        usable = flanks & np.isfinite(ratio)
        if usable.sum() < 6 or not np.isfinite(ratio[inside]).any():
            depth[inside] = np.nan
            continue
        line = np.polynomial.polynomial.polyfit(grid[usable], ratio[usable], 1)
        depth[inside] = ratio[inside] - np.polynomial.polynomial.polyval(grid[inside], line)
    return depth


def _band_noise(
    log_ratio: np.ndarray, flank_low: tuple[float, float], flank_high: tuple[float, float]
) -> float:
    """Measure how noisy a star is around one air band.

    Parameters
    ----------
    log_ratio : `numpy.ndarray`
        A star's log ratio on the grid.
    flank_low, flank_high : `tuple` [`float`, `float`]
        The wavelength ranges, in Angstroms, on either side of the band.

    Returns
    -------
    noise : `float`
        The standard deviation of the log flux about a straight line through
        the band's two flanks, or infinity when fewer than six flank points
        have data.
    """
    grid = _grid()
    flanks = ((grid >= flank_low[0]) & (grid <= flank_low[1])) | (
        (grid >= flank_high[0]) & (grid <= flank_high[1])
    )
    usable = flanks & np.isfinite(log_ratio)
    if usable.sum() < 6:
        return float("inf")
    line = np.polynomial.polynomial.polyfit(grid[usable], log_ratio[usable], 1)
    residual = log_ratio[usable] - np.polynomial.polynomial.polyval(grid[usable], line)
    return float(np.std(residual))


def _all_band_noises(log_ratio: np.ndarray) -> np.ndarray:
    """Measure a star's noise at each of the three air bands.

    Parameters
    ----------
    log_ratio : `numpy.ndarray`
        A star's log ratio on the grid.

    Returns
    -------
    noises : `numpy.ndarray`
        One noise per entry of `_TELLURIC_BANDS`, in the same order.
    """
    return np.array([_band_noise(log_ratio, band[3], band[4]) for band in _TELLURIC_BANDS])


def _shift_profile(profile: np.ndarray, steps: int) -> np.ndarray:
    """Move a band profile along the grid, filling with zero.

    Parameters
    ----------
    profile : `numpy.ndarray`
        The profile on the grid.
    steps : `int`
        How many grid steps to move it to the red (negative to the blue).

    Returns
    -------
    shifted : `numpy.ndarray`
        The moved profile.
    """
    moved = np.zeros_like(profile)
    if steps >= 0:
        moved[steps:] = profile[: profile.size - steps] if steps else profile
    else:
        moved[:steps] = profile[-steps:]
    return np.nan_to_num(moved)


def _strongest_band_dips(profile: np.ndarray) -> np.ndarray:
    """Keep only the dips of the strongest air band (the oxygen A band).

    Parameters
    ----------
    profile : `numpy.ndarray`
        A band profile on the grid.

    Returns
    -------
    dips : `numpy.ndarray`
        The profile inside the oxygen A band with every rise set to zero, and
        zero elsewhere. Lining up on this part alone keeps the noise of the
        weaker bands from moving the fit.
    """
    grid = _grid()
    inside = (grid >= _A_BAND_ANGSTROM[0]) & (grid <= _A_BAND_ANGSTROM[1])
    return np.where(inside, np.minimum(np.nan_to_num(profile), 0.0), 0.0)


def _best_shift(profile: np.ndarray, reference: np.ndarray) -> int:
    """Find how far a band profile must move to line up with a reference.

    Parameters
    ----------
    profile : `numpy.ndarray`
        A star's band profile on the grid.
    reference : `numpy.ndarray`
        The profile to line up with.

    Returns
    -------
    steps : `int`
        The shift, in grid steps and within `MAXIMUM_BAND_SHIFT_ANGSTROM`,
        that makes the two A-band dips overlap most.
    """
    limit = round(resolve(MAXIMUM_BAND_SHIFT_ANGSTROM).value / GRID_STEP_ANGSTROM)
    own = _strongest_band_dips(profile)
    target = _strongest_band_dips(reference)
    scores = [float(np.dot(_shift_profile(own, steps), target)) for steps in range(-limit, limit + 1)]
    return np.argmax(scores).item() - limit


def _weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    """Find the weighted median of some values.

    Parameters
    ----------
    values : `numpy.ndarray`
        The values (all finite).
    weights : `numpy.ndarray`
        One weight above zero for each value.

    Returns
    -------
    median : `float`
        The first value, in order, where the running weight reaches half the
        total weight.
    """
    order = np.argsort(values)
    cumulative = np.cumsum(weights[order])
    return float(values[order][np.searchsorted(cumulative, 0.5 * cumulative[-1])])


def _weighted_band_profile(
    profiles: np.ndarray, noises: np.ndarray, own_profile: np.ndarray | None, own_noise: float
) -> np.ndarray:
    """Combine the quiet stars' air-band profiles with a weighted median.

    Each band is combined on its own. At each sample inside the band, the
    result is the weighted median of the stars' profiles, where a star's
    weight is one over its noise in that band squared, so a star twice as
    noisy counts a quarter as much. A star with no data at a sample, or no
    finite noise in that band, is left out of that sample. A median, unlike a
    mean, cannot be pulled by one star's fake dip in one band. Outside the
    bands the profile is zero. The result is then moved to where the star's
    own bands are (each star's wavelength scale is set from its own lines and
    is good to about 15 to 25 A, and the bands are fixed in the air), but only
    when the star's own band noise is within `MAXIMUM_BAND_NOISE`.

    Parameters
    ----------
    profiles : `numpy.ndarray`
        The quiet stars' profiles, one row each.
    noises : `numpy.ndarray`
        Each star's noise at each band, one row per star and one column per
        entry of `_TELLURIC_BANDS`.
    own_profile : `numpy.ndarray` or `None`
        The star's own band profile, or `None` when it has none.
    own_noise : `float`
        The star's own noise at the oxygen A band.

    Returns
    -------
    profile : `numpy.ndarray`
        The weighted median profile, zero outside the bands and where nobody
        has data.
    """
    grid = _grid()
    combined = np.zeros(grid.size)
    for column, (_name, low, high, _flank_low, _flank_high) in enumerate(_TELLURIC_BANDS):
        weights = 1.0 / np.maximum(noises[:, column], 1e-3) ** 2
        usable = np.isfinite(noises[:, column])
        for sample in np.flatnonzero((grid >= low) & (grid <= high)):
            present = usable & np.isfinite(profiles[:, sample])
            if present.any():
                combined[sample] = _weighted_median(profiles[present, sample], weights[present])
    if (
        own_profile is not None
        and own_noise <= resolve(MAXIMUM_BAND_NOISE).value
        and np.isfinite(own_profile).any()
    ):
        combined = _shift_profile(combined, _best_shift(combined, own_profile))
    return combined


def plan_stack_corrections(
    stars: Sequence[StackSpectrum],
    profile: ResolutionProfile | None,
) -> tuple[dict[int, StackCorrection], list[str]]:
    """Work out layers 2 and 3 for every star of one stack.

    Each star's correction uses only the other stars, so a star never
    calibrates its own spectrum. A star gets no tilt when its other
    typed stars number fewer than `MINIMUM_STARS_FOR_SCREEN` (a calibrator in a
    stack of exactly that many gets none), nor when its agreeing calibrators
    give a tilt within its noise (`_tilt_decision`).
    Fewer than that many other A and B stars quiet enough at the oxygen A band
    (`MAXIMUM_BAND_NOISE`) gets no air-band correction.

    Parameters
    ----------
    stars : `Sequence` [`StackSpectrum`]
        Every analyzed star of the stack, after layer 1.
    profile : `ResolutionProfile` or `None`
        The instrument's line spread.

    Returns
    -------
    corrections, notes : `tuple`
        A correction for each star index that got at least one layer, and
        a log line saying why a layer was skipped when it was.
    """
    grid = _grid()
    masked = _line_and_air_mask(profile)
    minimum = int(resolve(MINIMUM_STACK_STARS).value)
    screen_minimum = int(resolve(MINIMUM_STARS_FOR_SCREEN).value)
    flat = np.zeros(grid.size)
    own_profiles: dict[int, np.ndarray] = {}
    band_noises: dict[int, np.ndarray] = {}
    for star in stars:
        values = _on_grid(star.wavelength_angstrom, star.flux)
        if np.isfinite(values).sum() >= 0.5 * values.size:
            own_profiles[star.index] = _band_profile(np.log(values), flat)
            band_noises[star.index] = _all_band_noises(np.log(values))
    noise_limit = resolve(MAXIMUM_BAND_NOISE).value
    # Each calibrator: star index, log ratio and whether it is O, B or A.
    calibrators: list[tuple[int, np.ndarray, bool]] = []
    for star in stars:
        if not is_calibration_star(star.catalog_type, star.signal_to_noise, False, star.name):
            continue
        row = _spectrum_ratio(star, profile)
        if row is not None:
            letter = (_parse_type(star.catalog_type) or ("", ""))[0]
            calibrators.append((star.index, row, letter in "OBA"))
    stars_by_index = {star.index: star for star in stars}
    notes: list[str] = []
    typed_total = len(calibrators)
    hot_total = sum(
        1
        for index, _, is_hot in calibrators
        if is_hot and index in band_noises and band_noises[index][-1] <= noise_limit
    )
    if typed_total < screen_minimum:
        notes.append(
            f"stack tilt not applied: {typed_total} calibrator(s), {screen_minimum} needed to screen them "
            "against each other"
        )
    else:
        _, everyone, reason = _tilt_decision(np.array([row for _, row, _ in calibrators]), masked)
        left_out = [
            stars_by_index[index].name or str(index)
            for (index, _, _), kept in zip(calibrators, everyone, strict=True)
            if not kept
        ]
        if left_out:
            notes.append(
                f"stack tilt: calibrator(s) {', '.join(left_out)} disagree with the rest and were left out"
            )
        if reason is not None:
            notes.append(f"stack tilt not applied: {reason}")
    if hot_total < minimum:
        notes.append(
            f"stack air-band correction skipped: {hot_total} A or B star(s) quiet enough at the A band, "
            f"{minimum} needed"
        )
    corrections: dict[int, StackCorrection] = {}
    for star in stars:
        others = [item for item in calibrators if item[0] != star.index]
        divisor = np.zeros(grid.size)
        has_tilt = False
        if others:
            tilt, keep, _reason = _tilt_decision(np.array([row for _, row, _ in others]), masked)
            others = [item for item, kept in zip(others, keep, strict=True) if kept]
            if tilt is not None:
                divisor += tilt
                has_tilt = True
        hot_others = [
            index
            for index, _, hot in others
            if hot and index in own_profiles and band_noises[index][-1] <= noise_limit
        ]
        has_bands = len(hot_others) >= minimum
        if has_bands:
            depths = np.array([own_profiles[index] for index in hot_others])
            noises = np.array([band_noises[index] for index in hot_others])
            consistent = _depth_consistent(depths)
            depths, noises = depths[consistent], noises[consistent]
            if len(depths) >= minimum:
                band = _weighted_band_profile(
                    depths,
                    noises,
                    own_profiles.get(star.index),
                    float(band_noises[star.index][-1]) if star.index in band_noises else float("inf"),
                )
                divisor += np.minimum(band, 0.0)
            else:
                has_bands = False
        if has_tilt or has_bands:
            corrections[star.index] = StackCorrection(grid, divisor, has_tilt, has_bands)
    return corrections, notes


def _median_interval(values: np.ndarray, confidence: float) -> tuple[float, float]:
    """Give a bootstrap interval of the median of some values.

    Parameters
    ----------
    values : `numpy.ndarray`
        The values.
    confidence : `float`
        The confidence level, between 0 and 1.

    Returns
    -------
    interval : `tuple` [`float`, `float`]
        The low and high end of the percentile interval. The random draw is
        fixed, so the same values always give the same interval.
    """
    if np.isclose(np.ptp(values), 0.0):
        return float(values[0]), float(values[0])
    result = bootstrap(
        (values,),
        np.median,
        confidence_level=confidence,
        method="percentile",
        n_resamples=2000,
        random_state=np.random.default_rng(0),
    )
    return float(result.confidence_interval.low), float(result.confidence_interval.high)


def a_star_drift_with_reason(
    checks: Sequence[tuple[float, float]], recent_count: int | None = None
) -> tuple[str, str] | None:
    """Say whether recent A-star checks drift the same way, in two wordings.

    Parameters
    ----------
    checks : `Sequence` [`tuple` [`float`, `float`]]
        The setup's A-star checks that pass `is_a_star_check_star`, newest
        first: each one's residual tilt per 1000 Angstroms and ripple.
    recent_count : `int`, optional
        How many of the newest to read. Defaults to `A_STAR_RECENT_COUNT`.

    Returns
    -------
    drift : `tuple` [`str`, `str`] or `None`
        `None` when nothing drifts, and always when fewer than
        `A_STAR_DRIFT_MINIMUM_STARS` checks are recent (logged at info).
        Otherwise a log line with the numbers and a plain sentence for the
        person (the notice of the run). It drifts when the median tilt of the
        recent stars is beyond the limit and its bootstrap interval
        (`A_STAR_DRIFT_CONFIDENCE`) is wholly on that side of zero, or when
        the median ripple is above its limit. One odd star never gives a
        result.
    """
    count = int(resolve(A_STAR_RECENT_COUNT).value) if recent_count is None else recent_count
    recent = list(checks)[:count]
    minimum = int(resolve(A_STAR_DRIFT_MINIMUM_STARS).value)
    if len(recent) < minimum:
        logger.info("A-star drift check skipped: %d usable check(s), %d needed.", len(recent), minimum)
        return None
    tilts = np.array([tilt for tilt, _ in recent])
    ripples = np.array([ripple for _, ripple in recent])
    tilt_limit = float(resolve(A_STAR_DRIFT_TILT_LIMIT).value)
    ripple_limit = float(resolve(A_STAR_DRIFT_RIPPLE_LIMIT).value)
    median_tilt = float(np.median(tilts))
    low, high = _median_interval(tilts, float(resolve(A_STAR_DRIFT_CONFIDENCE).value))
    for sign, word in ((1.0, "red"), (-1.0, "blue")):
        interval_edge = low if sign > 0 else -high
        if sign * median_tilt > tilt_limit and interval_edge > 0.0:
            beyond = int(np.sum(sign * tilts > tilt_limit))
            return (
                f"{beyond} of the last {len(recent)} A stars lean {word}: median tilt "
                f"{median_tilt:+.3f} per 1000 A (limit {tilt_limit:.3f}, interval {low:+.3f} to {high:+.3f})",
                f"Several A-type stars now look tilted toward the {word} end of the spectrum, all the same "
                "way, compared with the stored equipment correction, so the correction may be out of date.",
            )
    high_ripple = int(np.sum(ripples > ripple_limit))
    if high_ripple >= minimum and float(np.median(ripples)) > ripple_limit:
        return (
            f"{high_ripple} of the last {len(recent)} A stars have a ripple above {ripple_limit:.0%}: "
            f"median {np.median(ripples):.1%}",
            "Several A-type stars now show more wave-like ripple in their spectra than the stored equipment "
            "correction should leave, so the correction may be out of date.",
        )
    return None


def a_star_drift(checks: Sequence[tuple[float, float]], recent_count: int | None = None) -> str | None:
    """Say whether recent A-star checks drift the same way beyond the limits.

    Parameters
    ----------
    checks : `Sequence` [`tuple` [`float`, `float`]]
        The setup's A-star checks, newest first: each one's residual tilt per
        1000 Angstroms and ripple.
    recent_count : `int`, optional
        How many of the newest to read. Defaults to `A_STAR_RECENT_COUNT`.

    Returns
    -------
    notice : `str` or `None`
        The log line of `a_star_drift_with_reason`, or `None` when nothing
        drifts.
    """
    drift = a_star_drift_with_reason(checks, recent_count)
    return None if drift is None else drift[0]
