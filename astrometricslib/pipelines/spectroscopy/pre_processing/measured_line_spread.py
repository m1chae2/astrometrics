"""A spectrum's own blur against wavelength, measured from its trail width.

A slitless star is a small disc, and the grating turns that disc into a trail.
When the spectrum is in good focus, the disc is the same size across the
trail (the cross-dispersion direction) and along it (the dispersion
direction). So the width of the trail across the dispersion, measured at each
step, also tells how wide the blur is along it. That blur is the resolution
element: the smallest wavelength difference the spectrum can show.

`spectral_resolution` already turns the trail width into one resolution
element for the whole spectrum, or into a coarse profile with 700 A bands.
This module makes a finer profile: 400 A bands over 4200-8000 A, with the
scatter of each band.

Why the blur changes along the spectrum: a grating in a converging beam
(a focused telescope beam) does not put the first-order spectrum in a flat
plane. If the camera is focused on the zero order (the star's undispersed
image), the red end of the spectrum can sit away from focus. That is chromatic
defocus. It widens the trail in the red, and widens the red lines with it, so
it limits how well the classifier can tell spectral types apart there.

What the profile assumes:

* The star's image is round, so the blur along the dispersion equals the
  width across it. A trail with tracking errors or coma (a comet-shaped
  blur toward the edge of the field) breaks this, and the profile then
  understates the blur along the dispersion. So does the astigmatism of the
  grating, which makes the two differ with focus in either direction (see
  `spectral_resolution`).
* The trail-width fit measures the star only. Scattered light and a
  neighbouring star's wing widen the fit and so widen the profile.

The stored, camera-wide line-spread profile (`load_line_spread_profile`) was
fitted to line depths on other stars. It may include effects this measurement
does not see, such as scattered light. Nothing in the pipeline replaces one
with the other unless the pipeline is built with
`use_measured_line_spread=True`. That switch is off for a reason: the
instrument response was fitted with the stored profile, so with the switch on
the two blurs disagree. Do not turn it on before the types with and without it
have been compared on real stars of known type.
"""

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.measured_line_spread import MeasuredLineSpread
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FWHM_PER_SIGMA,
    MINIMUM_RESOLUTION_ELEMENT_PIXELS,
    ResolutionProfile,
)
from astrometricslib.utilities.robust_statistics import robust_sigma

# The bands of the profile. They start at 4200 A, where the instrument
# response is first usable, step by 400 A and stop at 8000 A, the longest
# wavelength the response is fitted to. The last band is cut off at 8000 A,
# so it is 200 A wide. A 400 A band holds about 35 samples at 11.4 A per
# pixel, enough for a steady median; 400 A is also about the width over which
# the stored profile changes by 10 A in the blue. Chosen by judgement.
PROFILE_START_ANGSTROM = TunedParameter(
    name="spectroscopy.profile_start_angstrom",
    default=4200.0,
    unit="Å",
    description="The short end of the wavelength profile of the line spread.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D31",
    allowed_range=(3800.0, 5000.0),
    # A sample is a stored star spectrum.
    minimum_sample=20,
)
PROFILE_END_ANGSTROM = TunedParameter(
    name="spectroscopy.profile_end_angstrom",
    default=8000.0,
    unit="Å",
    description="The long end of the wavelength profile of the line spread.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D31",
    allowed_range=(7000.0, 10000.0),
    # A sample is a stored star spectrum.
    minimum_sample=20,
)
PROFILE_BAND_ANGSTROM = TunedParameter(
    name="spectroscopy.profile_band_angstrom",
    default=400.0,
    unit="Å",
    description="Width of each wavelength band in the line spread profile.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D37",
)

# The fewest working width fits a band needs. A failed fit is stored as 0.0
# and is not counted. Fewer than this and a few noisy fits would set the
# band's median. About a third of a full band. Chosen by judgement.
MINIMUM_SAMPLES_PER_BAND = TunedParameter(
    name="spectroscopy.minimum_samples_per_band",
    default=10,
    unit="count",
    description="The fewest working width fits a profile band needs.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D37",
)

# The two windows whose widths are compared for the chromatic defocus check.
# Each is 800 A wide, about 70 samples, so the median is steady. The blue
# window sits in the Balmer-line region and the red one stays clear of the
# H-alpha line and of the oxygen band at 7600 A.
BLUE_WINDOW_ANGSTROM = TunedParameter(
    name="spectroscopy.blue_window_angstrom",
    default=(4200.0, 5000.0),
    unit="Å",
    description="The blue window whose width is compared in the chromatic defocus check.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D09",
    allowed_range=(3800.0, 10000.0),
    # A sample is a stored star spectrum.
    minimum_sample=20,
)
RED_WINDOW_ANGSTROM = TunedParameter(
    name="spectroscopy.red_window_angstrom",
    default=(6200.0, 7000.0),
    unit="Å",
    description="The red window whose width is compared in the chromatic defocus check.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D09",
    allowed_range=(3800.0, 10000.0),
    # A sample is a stored star spectrum.
    minimum_sample=20,
)

# The fewest working width fits a window needs for its median to be used.
MINIMUM_SAMPLES_PER_WINDOW = TunedParameter(
    name="spectroscopy.minimum_samples_per_window",
    default=20,
    unit="count",
    description="The fewest working width fits a window needs for its median to be used.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D09",
    allowed_range=(3, 60),
    # A sample is a stored star spectrum.
    minimum_sample=20,
)

# The red-to-blue width ratio above which the spectrum is flagged for
# chromatic defocus. DESIGNED, NOT MEASURED. A spectrum that is in focus
# end to end changes width only through the seeing (the blur from the air),
# which varies roughly as wavelength to the power -0.2. From the middle of the
# blue window (4600 A) to the middle of the red one (6600 A) that gives a
# red-to-blue ratio of about 0.92: the red end is slightly sharper. A ratio of
# 1.3 means the red end is 30 percent wider than the blue, 40 percent more than
# an in-focus spectrum would show. It is a round number chosen well clear of
# the in-focus value, not fitted to any observed spectra. It needs to be
# checked against real focus sweeps (`scripts/spectral_focus_sweep.py`).
CHROMATIC_DEFOCUS_RATIO_LIMIT = TunedParameter(
    name="spectroscopy.chromatic_defocus_ratio_limit",
    default=1.3,
    unit="ratio",
    description="The red-to-blue width ratio above which the spectrum is flagged for chromatic defocus.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D09",
    allowed_range=(1.05, 2.0),
    # A sample is a stored star spectrum.
    minimum_sample=20,
)


def _local_dispersion_angstrom_per_step(
    wavelength_angstrom: np.ndarray, sample_distances_px: np.ndarray | None
) -> np.ndarray:
    """Find how many Angstroms one step along the trail covers, at each step.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelength of each step, in Angstroms.
    sample_distances_px : `numpy.ndarray` or `None`
        The distance of each step from the zero order, in pixels, measured
        along the trail. When given, the result is Angstroms per pixel of
        that distance. When `None`, the steps are taken to be one pixel
        apart, which is how the extractor spaces them.

    Returns
    -------
    dispersion : `numpy.ndarray`
        The local dispersion (Angstroms per pixel), always positive. It is
        NaN where it cannot be found.
    """
    change_in_wavelength = np.gradient(wavelength_angstrom)
    if sample_distances_px is None:
        step = np.ones_like(change_in_wavelength)
    else:
        step = np.gradient(sample_distances_px)
    with np.errstate(divide="ignore", invalid="ignore"):
        dispersion = np.abs(change_in_wavelength / step)
    return np.where(np.isfinite(dispersion) & (dispersion > 0), dispersion, np.nan)


def _usable_samples(
    wavelength_angstrom: np.ndarray | list[float] | None,
    trail_width_px: np.ndarray | list[float] | None,
    sample_distances_px: np.ndarray | list[float] | None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Pick out the steps with a wavelength, a working fit and a dispersion.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray` or `list` [`float`] or `None`
        The wavelength of each step, in Angstroms.
    trail_width_px : `numpy.ndarray` or `list` [`float`] or `None`
        The trail's sigma in pixels at each step. `0.0` marks a failed fit.
    sample_distances_px : `numpy.ndarray` or `list` [`float`] or `None`
        The distance of each step from the zero order, in pixels, if known.

    Returns
    -------
    samples : `tuple` or `None`
        The wavelengths, the FWHM in pixels (2.355 times sigma) and the local
        dispersion in Angstroms per pixel, for the usable steps only. `None`
        when the inputs are missing, do not line up, or leave no usable step.
    """
    if wavelength_angstrom is None or trail_width_px is None:
        return None
    wavelengths = np.asarray(wavelength_angstrom, dtype=float)
    widths = np.asarray(trail_width_px, dtype=float)
    if wavelengths.ndim != 1 or widths.shape != wavelengths.shape or wavelengths.size < 3:
        return None
    distances = None
    if sample_distances_px is not None:
        distances = np.asarray(sample_distances_px, dtype=float)
        if distances.shape != wavelengths.shape:
            distances = None
    dispersion = _local_dispersion_angstrom_per_step(wavelengths, distances)
    usable = np.isfinite(wavelengths) & np.isfinite(widths) & (widths > 0) & np.isfinite(dispersion)
    if not usable.any():
        return None
    return wavelengths[usable], FWHM_PER_SIGMA * widths[usable], dispersion[usable]


def measure_line_spread(
    wavelength_angstrom: np.ndarray | list[float] | None,
    trail_width_px: np.ndarray | list[float] | None,
    sample_distances_px: np.ndarray | list[float] | None = None,
) -> MeasuredLineSpread | None:
    """Measure a spectrum's blur against wavelength from its trail width.

    The steps are sorted into bands of `PROFILE_BAND_ANGSTROM` from
    `PROFILE_START_ANGSTROM` to `PROFILE_END_ANGSTROM`. In each band the
    median trail sigma becomes a FWHM in pixels (times 2.355). The FWHM in
    Angstroms is that FWHM times the band's median local dispersion, so a
    pixel counts for fewer Angstroms in the blue than in the red. The scatter
    of a band is 1.4826 times the median absolute deviation of its per-step
    FWHM values, which a few bad fits cannot inflate.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray` or `list` [`float`]
        The spectrum's wavelengths, in Angstroms, one per step along the
        trail.
    trail_width_px : `numpy.ndarray` or `list` [`float`]
        The trail's sigma in pixels at each step, lined up one to one with
        the wavelengths. `0.0` marks a step whose fit failed.
    sample_distances_px : `numpy.ndarray` or `list` [`float`], optional
        Each step's distance from the zero order, in pixels, measured along
        the trail. It makes the local dispersion exact when the steps are
        not one pixel apart. Without it the steps are taken to be one pixel
        apart.

    Returns
    -------
    profile : `MeasuredLineSpread` or `None`
        The profile. `None` when the widths are missing or do not line up
        with the wavelengths, or when fewer than two bands have
        `MINIMUM_SAMPLES_PER_BAND` working fits.
    """
    profile_start_angstrom = resolve(PROFILE_START_ANGSTROM).value
    profile_end_angstrom = resolve(PROFILE_END_ANGSTROM).value
    profile_band_angstrom = resolve(PROFILE_BAND_ANGSTROM).value
    minimum_samples_per_band = resolve(MINIMUM_SAMPLES_PER_BAND).value
    samples = _usable_samples(wavelength_angstrom, trail_width_px, sample_distances_px)
    if samples is None:
        return None
    wavelengths, fwhm_px, dispersion = samples

    centres: list[float] = []
    fwhm_angstrom: list[float] = []
    fwhm_pixels: list[float] = []
    scatter: list[float] = []
    counts: list[int] = []
    for low in np.arange(
        profile_start_angstrom,
        profile_end_angstrom,
        profile_band_angstrom,
    ):
        high = min(float(low) + profile_band_angstrom, profile_end_angstrom)
        in_band = (wavelengths >= low) & (wavelengths < high)
        if int(in_band.sum()) < minimum_samples_per_band:
            continue
        band_fwhm = fwhm_px[in_band]
        median_fwhm = float(np.median(band_fwhm))
        centres.append(0.5 * (float(low) + high))
        fwhm_pixels.append(median_fwhm)
        fwhm_angstrom.append(median_fwhm * float(np.median(dispersion[in_band])))
        scatter.append(float(robust_sigma(band_fwhm)))
        counts.append(int(in_band.sum()))
    if len(centres) < 2:
        return None
    return MeasuredLineSpread(
        wavelength_angstrom=centres,
        fwhm_angstrom=fwhm_angstrom,
        fwhm_px=fwhm_pixels,
        scatter_px=scatter,
        sample_count=counts,
    )


def to_resolution_profile(profile: MeasuredLineSpread | None) -> ResolutionProfile | None:
    """Turn a measured profile into the form the classifier blurs with.

    The classifier and the response fit take a `ResolutionProfile`, a set of
    band centres with a resolution element (a FWHM, in Angstroms) at each.
    The measured FWHM is raised to `MINIMUM_RESOLUTION_ELEMENT_PIXELS` before
    it is converted, because a spectrum sampled once per pixel cannot show
    anything sharper than that, whatever a noisy fit says.

    Parameters
    ----------
    profile : `MeasuredLineSpread` or `None`
        The measured profile.

    Returns
    -------
    resolution_profile : `ResolutionProfile` or `None`
        The profile in Angstroms, or `None` when there is no profile.
    """
    if profile is None or len(profile.wavelength_angstrom) < 2:
        return None
    fwhm_angstrom = np.array(profile.fwhm_angstrom, dtype=float)
    fwhm_px = np.array(profile.fwhm_px, dtype=float)
    # Raise any band narrower than the sampling limit by the same factor in
    # pixels and Angstroms, so the pixel size of the band stays consistent.
    raised = np.maximum(fwhm_px, MINIMUM_RESOLUTION_ELEMENT_PIXELS) / fwhm_px
    return ResolutionProfile(np.array(profile.wavelength_angstrom, dtype=float), fwhm_angstrom * raised)
