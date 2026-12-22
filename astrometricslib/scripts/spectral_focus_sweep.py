r"""Find the focuser position that gives the sharpest spectra.

A grating (such as a Star Analyser) close to the camera spreads each star into
a spectrum. The light still narrows toward the camera when it meets the
grating. As a result, every color of the spectrum comes to focus a few tenths
of a millimeter before the sensor when the star itself is in focus. The lines
of the spectrum are then blurred. Moving the focuser away from the star's best
focus sharpens them.

This script measures that from a focus sweep: spectral frames of one field at
several focuser positions. It reports the best position for spectra and how far
it is from the star's best focus. That distance, the offset, belongs to the
equipment, not to the star. After any later autofocus, move the focuser by the
offset before taking spectra.

Use it at the telescope with Ekos:

1. Point at a field with some bright stars, or at one bright star. The star may
   be of almost any type. An O or B star, or a star with emission lines, has
   weak lines and needs more light. Put the grating in place and run the
   autofocus. Write down the position it finds.
2. Turn guiding on. Choose an exposure that keeps the spectrum of the brightest
   star below about 70% of full scale. The star's own dot may be saturated.
3. Take 9 positions, 35 steps apart, from 30 steps ABOVE the star's best focus
   to 250 steps BELOW it (`--advice POSITION` prints the list). In the Ekos
   focus tab, turn off autofocus and enter each position by hand. First go 100
   steps above the highest one, then only move down. Coming from one side keeps
   the slack in the gears (the backlash) out of the result.
4. At each position take one to three frames with the Ekos capture tab. Do not
   refocus, slew or change the exposure in between.
5. Run:

       python -m astrometricslib.scripts.spectral_focus_sweep \
           --star-focus 29931 sweep_*.fits

   ``--star-focus`` is the position the autofocus found. Without it, the script
   measures the star's best focus from the star images of the same frames.
6. Move the focuser to the position the script recommends and take spectra.

Each frame must carry the ``FOCUSPOS`` header card. Ekos writes it.

What it does:

1. It finds the stars in the frame with the most star dots, and finds the same
   stars in the other frames.
2. It extracts their spectra with the normal spectroscopy pipeline extractor.
   Nothing is saved to the catalog. A spectrum with saturated pixels is left
   out.
3. It removes the smooth shape of each spectrum. What is left is the pattern of
   the star's own lines and bands. It compares each frame's pattern with the
   mean pattern of the SAME star in the other frames. The result is one number
   per frame and wavelength region, the pattern strength. A sharp spectrum
   has a strong pattern. No spectral type and no reference spectrum is needed.
   A frame's noise does not add to its strength, because the noise of one frame
   does not look like the pattern in the others.
4. It combines the stars, weighted by their errors, and fits a hill-shaped
   curve of strength against position to each wavelength region.
5. It fits all regions together. Longer wavelengths focus at lower positions,
   by an amount that follows from the geometry of the grating. The telescope's
   own color error adds to that, and the fit leaves room for it. The position
   is reported for H-beta (4861 A), or for the wavelength of ``--wavelength``.
6. It estimates the error by leaving out one position at a time.

The script gives no position when the sweep cannot support one, and says why:
too few positions, no usable star, saturated spectra, a best focus outside the
sweep, a curve that is flat within the noise, or an offset that the geometry of
the grating rules out.

Limits of the method:

* The best position is the top of a flat hill. Being 25 steps off costs a few
  percent of the line depth.
* The focuser drifts with temperature. ``--steps-per-degree`` corrects the
  positions for it. Without it, the script warns when the drift matters.
* The seeing (the blur from the air) changes between frames. Take the frames
  close together in time.

For exact behavior, read the code.
"""

import argparse
import sys
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from astropy.convolution import Gaussian1DKernel, convolve
from scipy.ndimage import label, zoom
from scipy.optimize import least_squares
from scipy.stats import f as f_distribution
from skimage.registration import phase_cross_correlation

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.foundation.errors import AstrometricsError, ProcessingError
from astrometricslib.pipelines.shared.applied_camera_profile import build_applied_camera_profile
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import find_zero_order_seeds

# The wavelength the recommended position is for, in Angstroms: H-beta, the
# strongest line of the hot stars, near the middle of the useful range.
DEFAULT_WAVELENGTH_ANGSTROM = 4861.0

# The wavelength regions whose pattern strength is measured, in Angstroms. Each
# holds features of most spectral types: H-gamma and the G band; H-beta; the
# magnesium lines; sodium; H-alpha and titanium oxide; the oxygen B band of the
# air. The oxygen A band at 7600 A is left out: its best focus lies about 110
# steps below that of H-beta, at the edge of the advised sweep.
REGIONS_ANGSTROM = (
    (4150.0, 4600.0),
    (4600.0, 5050.0),
    (5050.0, 5500.0),
    (5500.0, 6100.0),
    (6100.0, 6780.0),
    (6780.0, 7000.0),
)

# The pattern is the spectrum smoothed lightly, divided by the spectrum
# smoothed heavily, minus one. The two smoothing widths are Gaussian sigmas in
# samples (one sample is one pixel). They keep the size of blurred lines (4 to
# 15 pixels) and drop pixel noise and the slow shape of the spectrum.
PATTERN_FINE_SIGMA_PX = 1.0
PATTERN_COARSE_SIGMA_PX = 8.0

# How far a spectrum may be moved to line up with the others, in pixels, and
# how far it usually has to be (one standard deviation). The center of a
# defocused star dot is uncertain by about 2 pixels. The usual move keeps the
# noise of a faint spectrum from choosing the shift.
MAXIMUM_PATTERN_SHIFT_PX = 4.0
USUAL_PATTERN_SHIFT_PX = 1.5

# The fewest focuser positions for a fit. The curve has three unknowns, and one
# position may be lost to a cloud. The advised sweep has 9.
MINIMUM_POSITIONS = 6
RECOMMENDED_POSITIONS = 9

# A star's region is used when its mean strength over all frames is this many
# standard errors above zero.
MINIMUM_PATTERN_SIGNIFICANCE = 5.0

# How many stars are read per frame, brightest first.
MAXIMUM_STARS = 12

# Micrometers the focus moves per focuser step. The minus sign says that a
# LOWER position moves the star's focus behind the sensor. The size was
# measured on 44 Ekos autofocus curves, the sign on frames of Sirius and M 13
# taken 51 steps low. It only places the other regions relative to H-beta, so
# an error of 20% moves the result by a few steps.
FOCUS_MICROMETERS_PER_STEP = -2.05

# How far a region's best focus may lie from the place the grating's geometry
# gives, relative to H-beta, in micrometers (one standard deviation). This is
# the telescope's own color error. On the Apertura 75Q it was 13 to 93.
COLOR_FOCUS_TOLERANCE_MICROMETERS = 60.0

# The half-width of the strength curve, as the diameter in pixels of a
# defocused star dot, and how far a region may differ from it (standard
# deviation of the natural logarithm). From a ray trace of an f/5.4 telescope
# with a 200 lines/mm grating.
CURVE_HALF_WIDTH_DOT_PX = 17.0
CURVE_HALF_WIDTH_TOLERANCE = 0.35

# A frame whose strength is this many robust standard deviations away from the
# curve of the other frames is left out. At most one frame in five is.
OUTLIER_SIGMA = 5.0

# The curve must fit better than a flat line at this chance level, and the
# position's error must be below this share of the curve's half-width.
MAXIMUM_FLAT_PROBABILITY = 0.01
MAXIMUM_POSITION_ERROR_SHARE = 0.25

# A best focus at the edge of the sweep or beyond must be ruled out by this
# many standard deviations. In simulated sweeps that missed the best focus,
# most of the wrong answers of single G and K stars passed at 3.
OUTSIDE_SIGMA = 4.0

# A result is refused when its offset from the star's focus differs from the
# one the geometry gives by more than this many standard deviations.
UNEXPECTED_OFFSET_SIGMA = 2.5

# The error of a position never counts as smaller than this, in micrometers:
# the simple curve and the traced one differ by up to this much.
CURVE_SHAPE_ERROR_MICROMETERS = 16.0

# The advised sweep: micrometers from the star's best focus to the far and near
# end. The ray trace puts the best focus of H-beta near 270, and the measured
# frames agree with its direction. The far end leaves room for a star focus
# that is off by 40 steps.
SWEEP_FAR_END_MICROMETERS = 510.0
SWEEP_NEAR_END_MICROMETERS = -60.0

# How the focus drifts with temperature when the user gives no value, in steps
# per degree Celsius. Measured on 44 autofocus curves. Used only to warn.
TYPICAL_STEPS_PER_DEGREE = 7.2

# The header cards that can hold the focuser's temperature, best first.
TEMPERATURE_CARDS = ("FOCUSTEM", "AMBTEMP")

# Half the side of the square of pixels kept around a star dot. A star 250
# steps out of focus makes a dot about 25 pixels wide.
DOT_HALF_SIZE_PX = 24

# The extra error of a star focus measured on saturated dots, in micrometers.
# In simulated sweeps it came out 10 to 16 steps too high.
SATURATED_DOT_ERROR_MICROMETERS = 30.0

# How far from the center of another star's dot a spectrum is left out, in
# pixels, along the spectrum. This is the radius of that widest dot, plus the
# blur from the air.
OTHER_DOT_HALF_SIZE_PX = 16.0

# A dot this close to the middle of a spectrum counts as another star only if
# the spectrum is brighter there than beside it, by this share. The share is
# the one the pipeline uses for light from a neighbor.
ON_SPECTRUM_PX = 6.0
MINIMUM_DOT_EXCESS = 0.05

# How much a frame is shrunk to find its shift from the others.
SHRINK_FACTOR = 4


@dataclass(frozen=True)
class SweepOptics:
    """The numbers that turn focuser steps into focus along the spectrum.

    Attributes
    ----------
    grating_distance_mm : `float`
        The distance from the grating to the sensor.
    grating_lines_per_mm : `float`
        The lines per millimeter of the grating.
    pixel_size_um : `float`
        The size of a camera pixel, in micrometers.
    focal_ratio : `float`
        The telescope's focal length divided by its aperture.
    micrometers_per_step : `float`
        How far one step up moves the focus. Negative when a lower position
        puts the star's focus behind the sensor.
    """

    grating_distance_mm: float
    grating_lines_per_mm: float
    pixel_size_um: float
    focal_ratio: float
    micrometers_per_step: float = FOCUS_MICROMETERS_PER_STEP

    def focus_miss_micrometers(self, wavelength_angstrom: float) -> float:
        """Say how far before the sensor a color focuses, along the spectrum.

        The light of one color leaves the grating at the angle ``t`` with
        ``sin(t) = wavelength * lines``. Along the spectrum it comes to focus
        after ``L * cos(t)**3`` instead of ``L``, the grating distance.

        Parameters
        ----------
        wavelength_angstrom : `float`
            The wavelength.

        Returns
        -------
        miss : `float`
            The distance ``L * (1 - cos(t)**3)``, in micrometers.
        """
        sine = wavelength_angstrom * 1e-7 * self.grating_lines_per_mm
        return 1000.0 * self.grating_distance_mm * (1.0 - (1.0 - sine**2) ** 1.5)

    def steps_between(self, wavelength_angstrom: float, reference_angstrom: float) -> float:
        """Give the best position of one color relative to another.

        Parameters
        ----------
        wavelength_angstrom, reference_angstrom : `float`
            The two wavelengths.

        Returns
        -------
        steps : `float`
            How many steps the first color's best position lies above the
            second's.
        """
        difference = self.focus_miss_micrometers(wavelength_angstrom) - self.focus_miss_micrometers(
            reference_angstrom
        )
        return difference / self.micrometers_per_step

    @property
    def curve_half_width_steps(self) -> float:
        """Give the expected half-width of the strength curve.

        Returns
        -------
        half_width : `float`
            The half-width, in focuser steps.
        """
        defocus = CURVE_HALF_WIDTH_DOT_PX * self.pixel_size_um * self.focal_ratio
        return defocus / abs(self.micrometers_per_step)


@dataclass(frozen=True)
class StarReading:
    """One star's spectrum and dot in one frame.

    Attributes
    ----------
    wavelength_angstrom, intensity, error : `numpy.ndarray`
        The extracted spectrum.
    sample_correlation : `tuple` [`float`, ...]
        How the noise of samples 1, 2, ... apart is correlated.
    dot : `numpy.ndarray`
        The pixels around the star's undispersed image.
    is_trail_saturated : `bool`
        Whether a pixel of the spectrum reached the saturation level.
    """

    wavelength_angstrom: np.ndarray
    intensity: np.ndarray
    error: np.ndarray
    sample_correlation: tuple[float, ...]
    dot: np.ndarray
    is_trail_saturated: bool


@dataclass(frozen=True)
class SweepFrame:
    """One frame of the sweep.

    Attributes
    ----------
    name : `str`
        The file's name.
    position : `float`
        The focuser position.
    temperature_c : `float` or `None`
        The focuser's temperature.
    stars : `dict` [`int`, `StarReading`]
        The readings, by the star's number in the reference frame.
    """

    name: str
    position: float
    temperature_c: float | None
    stars: dict[int, StarReading] = field(default_factory=dict)


@dataclass(frozen=True)
class RegionStrength:
    """The pattern strength of one wavelength region in every frame.

    Attributes
    ----------
    wavelength_angstrom : `float`
        Where the region's pattern lies, on average.
    strength, error : `numpy.ndarray`
        One value per frame, all stars combined. The mean is near 1. NaN marks
        a frame with no measurement.
    star_count : `int`
        How many stars were combined.
    """

    wavelength_angstrom: float
    strength: np.ndarray
    error: np.ndarray
    star_count: int


@dataclass(frozen=True)
class RegionFocus:
    """The fitted curve of one wavelength region.

    Attributes
    ----------
    wavelength_angstrom : `float`
        Where the region's pattern lies.
    best_position : `float`
        The position of the top of the curve.
    half_width_steps : `float`
        The distance from the top to half the strength.
    star_count : `int`
        How many stars were combined.
    """

    wavelength_angstrom: float
    best_position: float
    half_width_steps: float
    star_count: int

    def relative_strength(self, position: float) -> float:
        """Give the strength at a position as a share of the best.

        Parameters
        ----------
        position : `float`
            The focuser position.

        Returns
        -------
        share : `float`
            1 at the best position.
        """
        return float(_curve((position - self.best_position) / self.half_width_steps))


@dataclass(frozen=True)
class SpectrumFocus:
    """The best focus for spectra.

    Attributes
    ----------
    wavelength_angstrom : `float`
        The wavelength the position is for.
    position, position_error : `float`
        The best focuser position and its error, in steps.
    regions : `list` [`RegionFocus`]
        The curve of every region.
    left_out_frames : `list` [`int`]
        The indices of frames that did not fit the curve.
    """

    wavelength_angstrom: float
    position: float
    position_error: float
    regions: list[RegionFocus]
    left_out_frames: list[int]


def _curve(offset: np.ndarray | float) -> np.ndarray | float:
    """Give the hill-shaped strength curve.

    Defocus widens a line in proportion to the distance from best focus, and a
    wider line is shallower. The traced curves of all spectral types follow
    ``1 / (1 + x**2)`` within about 2%.

    Parameters
    ----------
    offset : `numpy.ndarray` or `float`
        The distance from the best position, in half-widths.

    Returns
    -------
    strength : `numpy.ndarray` or `float`
        The strength, 1 at the top.
    """
    return 1.0 / (1.0 + np.square(offset))


def spectrum_pattern(intensity: np.ndarray, error: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Remove the smooth shape of a spectrum and keep its lines and bands.

    Parameters
    ----------
    intensity, error : `numpy.ndarray`
        The spectrum and its 1-sigma errors.

    Returns
    -------
    pattern : `numpy.ndarray`
        The lightly smoothed spectrum over the heavily smoothed one, minus 1.
        NaN where it cannot be measured.
    relative_error : `numpy.ndarray`
        The error of each sample as a share of the smooth spectrum.
    """
    usable = np.isfinite(intensity) & np.isfinite(error) & (error > 0)
    values = np.where(usable, intensity, np.nan)
    if usable.sum() < 2:
        return np.full(values.shape, np.nan), np.full(values.shape, np.nan)
    fine, coarse = (
        convolve(values, Gaussian1DKernel(sigma), boundary="extend", preserve_nan=True)
        for sigma in (PATTERN_FINE_SIGMA_PX, PATTERN_COARSE_SIGMA_PX)
    )
    # A smooth level lost in the noise gives no fraction worth using.
    is_measured = usable & (coarse > error)
    with np.errstate(divide="ignore", invalid="ignore"):
        pattern = np.where(is_measured, fine / coarse - 1.0, np.nan)
        relative_error = np.where(is_measured, error / coarse, np.nan)
    return pattern, relative_error


def _shifted(values: np.ndarray, shift_px: float) -> np.ndarray:
    """Read an array at places moved by a part of a sample.

    Parameters
    ----------
    values : `numpy.ndarray`
        The array.
    shift_px : `float`
        The move, in samples.

    Returns
    -------
    shifted : `numpy.ndarray`
        The values at ``index + shift_px``.
    """
    index = np.arange(values.size, dtype=float)
    return np.interp(index + shift_px, index, values)


def _line_up_patterns(patterns: np.ndarray, weights: np.ndarray, in_range: np.ndarray) -> np.ndarray:
    """Find the small shift that lines up each frame's pattern with the rest.

    Parameters
    ----------
    patterns : `numpy.ndarray`
        One pattern per row, without NaN.
    weights : `numpy.ndarray`
        One weight per row.
    in_range : `numpy.ndarray`
        Which samples to compare.

    Returns
    -------
    shifts : `numpy.ndarray`
        The shift of each row, in samples. Their weighted mean is 0.
    """
    trial_shifts = np.arange(-MAXIMUM_PATTERN_SHIFT_PX, MAXIMUM_PATTERN_SHIFT_PX + 0.01, 0.25)
    shifts = np.zeros(len(patterns))
    trials = np.array([[_shifted(row, shift)[in_range] for shift in trial_shifts] for row in patterns])
    reference = patterns[int(np.argmax(weights))][in_range]
    for is_first_pass in (True, False, False):
        lined_up = np.array([
            _shifted(row, shift)[in_range] for row, shift in zip(patterns, shifts, strict=True)
        ])
        total = weights @ lined_up
        for row in range(len(patterns)):
            others = reference
            if not is_first_pass:
                rest = max(float(weights.sum() - weights[row]), 1e-300)
                others = (total - weights[row] * lined_up[row]) / rest
            # The logarithm of the likelihood of each shift.
            match = weights[row] * (trials[row] @ others)
            match -= 0.5 * np.square(trial_shifts / USUAL_PATTERN_SHIFT_PX)
            best = int(np.argmax(match))
            shifts[row] = trial_shifts[best]
            if 0 < best < match.size - 1:
                left, middle, right = match[best - 1 : best + 2]
                shifts[row] += 0.125 * (left - right) / (left - 2.0 * middle + right)
        shifts -= np.average(shifts, weights=weights)
    return shifts


def _strength_error(
    reference: np.ndarray, relative_error: np.ndarray, correlation: tuple[float, ...]
) -> float:
    """Give the noise of one pattern strength.

    The strength is a weighted sum of the spectrum's samples. The weights are
    the reference pattern run through the same two smoothings.

    Parameters
    ----------
    reference : `numpy.ndarray`
        The reference pattern, 0 outside the region.
    relative_error : `numpy.ndarray`
        The sample errors as a share of the smooth spectrum.
    correlation : `tuple` [`float`, ...]
        The correlation of samples 1, 2, ... apart.

    Returns
    -------
    error : `float`
        The 1-sigma error of the strength.
    """
    kernels = [Gaussian1DKernel(sigma) for sigma in (PATTERN_FINE_SIGMA_PX, PATTERN_COARSE_SIGMA_PX)]
    fine, coarse = (convolve(reference, kernel, boundary="fill", fill_value=0.0) for kernel in kernels)
    weights = (fine - coarse) * np.nan_to_num(relative_error)
    variance = float(weights @ weights)
    for lag, value in enumerate(correlation, start=1):
        variance += 2.0 * value * float(weights[lag:] @ weights[:-lag])
    return float(np.sqrt(max(variance, 0.0)) / (reference @ reference))


def measure_star_strengths(readings: list[StarReading | None]) -> dict[int, RegionStrength]:
    """Measure one star's pattern strength in every frame and region.

    Parameters
    ----------
    readings : `list` [`StarReading` or `None`]
        The star's reading in each frame. `None` where there is none.

    Returns
    -------
    strengths : `dict` [`int`, `RegionStrength`]
        The strengths of the regions where the star's pattern stands out from
        the noise, by the region's place in `REGIONS_ANGSTROM`.
    """
    frames = [index for index, reading in enumerate(readings) if reading is not None]
    if len(frames) < MINIMUM_POSITIONS:
        return {}
    present = [readings[index] for index in frames]
    size = min(reading.intensity.size for reading in present)
    with warnings.catch_warnings():
        # A step that no frame read has no wavelength and is not used.
        warnings.simplefilter("ignore", RuntimeWarning)
        wavelength = np.nanmedian([reading.wavelength_angstrom[:size] for reading in present], axis=0)
    measured = [spectrum_pattern(reading.intensity[:size], reading.error[:size]) for reading in present]
    in_range = (wavelength >= REGIONS_ANGSTROM[0][0]) & (wavelength < REGIONS_ANGSTROM[-1][1])
    noise = np.array([
        np.median(relative[in_range & np.isfinite(relative)])
        if (in_range & np.isfinite(relative)).sum() > in_range.sum() / 2
        else np.inf
        for _, relative in measured
    ])
    weights = np.where(np.isfinite(noise), 1.0 / np.square(noise), 0.0)
    if (weights > 0).sum() < MINIMUM_POSITIONS:
        return {}
    patterns = np.nan_to_num(np.array([pattern for pattern, _ in measured]))
    shifts = _line_up_patterns(patterns, weights, in_range)
    patterns = np.array([_shifted(row, shift) for row, shift in zip(patterns, shifts, strict=True)])
    # A sample next to a masked one is masked too, so a gap never moves.
    errors = np.array([_shifted(row, shift) for (_, row), shift in zip(measured, shifts, strict=True)])
    patterns = np.where(np.isfinite(errors), patterns, 0.0)
    total, weight_sum = weights @ patterns, float(weights.sum())

    strengths = {}
    for number, (low, high) in enumerate(REGIONS_ANGSTROM):
        in_region = (wavelength >= low) & (wavelength < high)
        strength = np.full(len(readings), np.nan)
        error = np.full(len(readings), np.nan)
        for row, frame in enumerate(frames):
            others = (total - weights[row] * patterns[row]) / (weight_sum - weights[row])
            reference = np.where(in_region & np.isfinite(errors[row]), others, 0.0)
            power = float(reference @ reference)
            if weights[row] == 0 or power <= 0:
                continue
            ratio = float(reference @ patterns[row]) / power
            ratio_error = _strength_error(reference, errors[row], present[row].sample_correlation)
            # The reference leaves the frame out, so a sharp frame meets a
            # softer reference. This turns the ratio to the others into the
            # ratio to all frames.
            share = weights[row] / weight_sum
            scale = 1.0 - share + share * ratio
            if scale <= 0:
                continue
            strength[frame] = ratio / scale
            error[frame] = ratio_error * (1.0 - share) / scale**2
        is_measured = np.isfinite(strength) & (error > 0)
        if is_measured.sum() < MINIMUM_POSITIONS:
            continue
        inverse_variance = 1.0 / np.square(error[is_measured])
        significance = (strength[is_measured] @ inverse_variance) / np.sqrt(inverse_variance.sum())
        if significance < MINIMUM_PATTERN_SIGNIFICANCE:
            continue
        power = np.square(total) * in_region
        strengths[number] = RegionStrength(
            float(power @ np.nan_to_num(wavelength) / power.sum()), strength, error, 1
        )
    return strengths


def combine_stars(stars: list[dict[int, RegionStrength]]) -> dict[int, RegionStrength]:
    """Combine the strengths of all stars, region by region.

    Every star's curve has the same shape and its own height. The height of a
    star is fitted against the mean curve in turns, so a star that misses a
    frame does not tilt the mean.

    Parameters
    ----------
    stars : `list` [`dict` [`int`, `RegionStrength`]]
        The strengths of each star.

    Returns
    -------
    combined : `dict` [`int`, `RegionStrength`]
        One curve per region that any star has.
    """
    combined = {}
    for number in range(len(REGIONS_ANGSTROM)):
        members = [star[number] for star in stars if number in star]
        if not members:
            continue
        values = np.array([member.strength for member in members])
        errors = np.array([member.error for member in members])
        weight = np.where(np.isfinite(values) & (errors > 0), 1.0 / np.square(errors), 0.0)
        values = np.nan_to_num(values)
        height = np.ones(len(members))
        for _ in range(10):
            norm = np.square(height) @ weight
            with np.errstate(divide="ignore", invalid="ignore"):
                mean = np.where(norm > 0, (height @ (weight * values)) / norm, np.nan)
            filled = np.nan_to_num(mean)
            height = ((weight * values) @ filled) / np.maximum(weight @ np.square(filled), 1e-300)
            height /= np.mean(height)
        with np.errstate(divide="ignore"):
            error = np.where(norm > 0, 1.0 / np.sqrt(norm), np.nan)
        star_weight = weight.sum(axis=1)
        combined[number] = RegionStrength(
            float(np.average([member.wavelength_angstrom for member in members], weights=star_weight)),
            mean,
            error,
            len(members),
        )
    return combined


def _region_of(wavelength_angstrom: float) -> int:
    """Find the region a wavelength lies in.

    Parameters
    ----------
    wavelength_angstrom : `float`
        The wavelength.

    Returns
    -------
    number : `int`
        Its place in `REGIONS_ANGSTROM`.

    Raises
    ------
    ProcessingError
        If no region holds the wavelength.
    """
    for number, (low, high) in enumerate(REGIONS_ANGSTROM):
        if low <= wavelength_angstrom < high:
            return number
    raise ProcessingError(
        f"The wavelength must lie between {REGIONS_ANGSTROM[0][0]:.0f} and "
        f"{REGIONS_ANGSTROM[-1][1]:.0f} A; got {wavelength_angstrom:.0f}."
    )


@dataclass(frozen=True)
class _CurveFit:
    """One joint fit of all regions.

    Attributes
    ----------
    position, position_error : `float`
        The best position at the wavelength asked for, and its error from the
        noise and from the two allowances (color error and curve width).
    regions : `list` [`RegionFocus`]
        The curves.
    residuals : `numpy.ndarray`
        Measured minus fitted strength over the fitted height, one row per
        region and one column per frame.
    chi_square, flat_chi_square : `float`
        The misfit of the curve and of a flat line.
    value_count : `int`
        How many strengths were fitted.
    """

    position: float
    position_error: float
    regions: list[RegionFocus]
    residuals: np.ndarray
    chi_square: float
    flat_chi_square: float
    value_count: int


def _fit_curves(
    positions: np.ndarray,
    strengths: dict[int, RegionStrength],
    errors: np.ndarray,
    optics: SweepOptics,
    wavelength_angstrom: float,
    limits: tuple[float, float] | None = None,
) -> _CurveFit:
    """Fit one curve per region, tied together by the grating's geometry.

    Parameters
    ----------
    positions : `numpy.ndarray`
        The focuser position of each frame.
    strengths : `dict` [`int`, `RegionStrength`]
        The combined strengths.
    errors : `numpy.ndarray`
        The error to use for each region (row) and frame (column). NaN leaves a
        value out.
    optics : `SweepOptics`
        The equipment.
    wavelength_angstrom : `float`
        The wavelength the position is for.
    limits : `tuple` [`float`, `float`], optional
        The lowest and highest best position to allow. Two curve widths beyond
        the sweep when left out.

    Returns
    -------
    fit : `_CurveFit`
        The best fit.
    """
    numbers = list(strengths)
    values = np.array([strengths[number].strength for number in numbers])
    weight = np.where(np.isfinite(errors) & np.isfinite(values), 1.0 / errors, 0.0)
    values = np.nan_to_num(values)
    places = np.array([
        optics.steps_between(strengths[number].wavelength_angstrom, wavelength_angstrom) for number in numbers
    ])
    own_region = _region_of(wavelength_angstrom)
    # The region that holds the wavelength sits exactly at its place. The
    # others may be moved by the telescope's color error.
    is_free = np.array([number != own_region for number in numbers])
    tolerance = COLOR_FOCUS_TOLERANCE_MICROMETERS / abs(optics.micrometers_per_step)
    expected_width = optics.curve_half_width_steps

    def unpack(parameters: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Turn the fit's parameters into the tops and widths of the curves.

        Returns
        -------
        tops, widths : `tuple` [`numpy.ndarray`, `numpy.ndarray`]
            One value per region.
        """
        count = len(numbers)
        moves = np.where(is_free, parameters[1 : 1 + count], 0.0) * tolerance
        widths = expected_width * np.exp(parameters[1 + count :] * CURVE_HALF_WIDTH_TOLERANCE)
        return parameters[0] * expected_width + places + moves, widths

    def misfit(parameters: np.ndarray) -> np.ndarray:
        """Give the weighted misfits and the pull of the two allowances.

        Returns
        -------
        misfits : `numpy.ndarray`
            One value per strength and per allowance.
        """
        tops, widths = unpack(parameters)
        shape = _curve((positions[None, :] - tops[:, None]) / widths[:, None])
        return np.concatenate([((values - heights(shape)[:, None] * shape) * weight).ravel(), parameters[1:]])

    def heights(shape: np.ndarray) -> np.ndarray:
        """Give the height of each region's curve by least squares.

        Returns
        -------
        height : `numpy.ndarray`
            One value per region.
        """
        squares = np.square(weight)
        return np.maximum((squares * values * shape).sum(axis=1), 0.0) / np.maximum(
            (squares * np.square(shape)).sum(axis=1), 1e-300
        )

    margin = 2.0 * expected_width
    low, high = limits or (float(positions.min()) - margin, float(positions.max()) + margin)
    lower = np.full(1 + 2 * len(numbers), -4.0)
    upper = -lower
    lower[0], upper[0] = low / expected_width, high / expected_width
    best = None
    for start in np.linspace(low, high, 7)[1:-1]:
        first = np.zeros(lower.size)
        first[0] = start / expected_width
        solution = least_squares(misfit, first, bounds=(lower, upper))
        if best is None or solution.cost < best.cost:
            best = solution
    tops, widths = unpack(best.x)
    shape = _curve((positions[None, :] - tops[:, None]) / widths[:, None])
    height = heights(shape)
    residuals = np.where(weight > 0, values / np.maximum(height, 1e-12)[:, None] - shape, np.nan)
    flat = heights(np.ones_like(shape))[:, None]
    return _CurveFit(
        position=float(best.x[0] * expected_width),
        position_error=float(np.sqrt(np.linalg.pinv(best.jac.T @ best.jac)[0, 0]) * expected_width),
        regions=[
            RegionFocus(
                strengths[number].wavelength_angstrom, float(top), float(width), strengths[number].star_count
            )
            for number, top, width in zip(numbers, tops, widths, strict=True)
        ],
        residuals=residuals,
        chi_square=float(np.square(misfit(best.x)).sum()),
        flat_chi_square=float(np.square((values - flat) * weight).sum()),
        value_count=int((weight > 0).sum()),
    )


def _frame_scatter(residuals: np.ndarray, weight: np.ndarray) -> np.ndarray:
    """Average the misfit of each frame over the regions.

    Parameters
    ----------
    residuals : `numpy.ndarray`
        One row per region, one column per frame, NaN where there is none.
    weight : `numpy.ndarray`
        The weights, the same shape.

    Returns
    -------
    mean : `numpy.ndarray`
        One value per frame. NaN for a frame with no value.
    """
    weight = np.where(np.isfinite(residuals), weight, 0.0)
    total = weight.sum(axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(total > 0, (weight * np.nan_to_num(residuals)).sum(axis=0) / total, np.nan)


def fit_spectrum_focus(
    positions: np.ndarray | list[float],
    strengths: dict[int, RegionStrength],
    optics: SweepOptics,
    wavelength_angstrom: float = DEFAULT_WAVELENGTH_ANGSTROM,
) -> SpectrumFocus:
    """Find the focuser position with the sharpest spectrum.

    Parameters
    ----------
    positions : `numpy.ndarray` or `list` [`float`]
        The focuser position of each frame.
    strengths : `dict` [`int`, `RegionStrength`]
        The strengths of `combine_stars`.
    optics : `SweepOptics`
        The equipment.
    wavelength_angstrom : `float`, optional
        The wavelength the position is for.

    Returns
    -------
    focus : `SpectrumFocus`
        The best position with its error.

    Raises
    ------
    ProcessingError
        If the sweep cannot support a position: too few positions, nothing to
        measure, a flat curve, or a best focus outside the sweep.
    """
    positions = np.asarray(positions, dtype=float)
    _region_of(wavelength_angstrom)
    if np.unique(positions).size < MINIMUM_POSITIONS:
        raise ProcessingError(
            f"A focus sweep needs frames at {MINIMUM_POSITIONS} or more focuser positions; got "
            f"{np.unique(positions).size}. {RECOMMENDED_POSITIONS} are advised."
        )
    if not strengths:
        raise ProcessingError(
            "No star of this field has lines that stand out from the noise. Use a brighter star or a longer "
            "exposure. A star of type A, F, G, K or M works better than a hot O or B star."
        )

    noise = np.array([region.error for region in strengths.values()])
    noise = np.where(noise > 0, noise, np.nan)
    keep = np.isfinite(noise).any(axis=0)
    # Seeing changes all regions and stars of a frame together. This extra
    # scatter is found from the misfit of the frames and added to the noise, so
    # a bright star does not make the result look more certain than it is.
    seeing_scatter = 0.0
    left_out: list[int] = []
    allowed = int(keep.sum()) // 5
    fit = None
    for _ in range(4 + allowed):
        errors = np.where(keep, np.hypot(noise, seeing_scatter), np.nan)
        fit = _fit_curves(positions, strengths, errors, optics, wavelength_angstrom)
        frame_misfit = _frame_scatter(fit.residuals, 1.0 / np.square(errors))
        with np.errstate(divide="ignore"):
            frame_noise = 1.0 / np.sqrt(np.nansum(1.0 / np.square(np.where(keep, noise, np.nan)), axis=0))
        used = np.flatnonzero(keep)
        spread = 1.4826 * float(np.median(np.abs(frame_misfit[used])))
        size = np.abs(frame_misfit[used]) / np.hypot(frame_noise[used], max(spread, 0.01))
        worst = int(np.argmax(size))
        if size[worst] > OUTLIER_SIGMA and len(left_out) < allowed:
            left_out.append(int(used[worst]))
            keep[used[worst]] = False
            continue
        extra = float(np.mean(np.square(frame_misfit[used]) - np.square(frame_noise[used])))
        seeing_scatter = float(np.sqrt(max(extra, 0.0)))
    if np.unique(positions[keep]).size < MINIMUM_POSITIONS:
        raise ProcessingError(
            "Too few positions are left after the frames that do not fit. Repeat the sweep under a clear sky."
        )

    low, high = float(positions[keep].min()), float(positions[keep].max())
    # How much better a curve is than a flat line, by the F-test. The curve
    # adds the shared position and width. The noise of each region counts on
    # its own, but the seeing moves all regions of a frame together, so where
    # the seeing dominates, the regions count as one.
    freedom = int(np.unique(positions[keep]).size) - 3
    typical_noise = float(np.nanmedian(noise[:, keep]))
    shared = seeing_scatter**2 / (seeing_scatter**2 + typical_noise**2)
    gain = max(fit.flat_chi_square - fit.chi_square, 0.0) / 2.0
    gain /= 1.0 + (len(strengths) - 1) * shared
    scale = max(fit.chi_square / max(fit.value_count - 3, 1), 1.0)
    chance = float(f_distribution.sf(gain / scale, 2, freedom))
    if chance > MAXIMUM_FLAT_PROBABILITY:
        raise ProcessingError(
            "The strength of the spectrum's lines does not change with the focuser position by more than the "
            "noise. Use a brighter star or a longer exposure, and cover the advised range of positions. "
            "A hot O or B star has weak lines; types A to M work better."
        )
    step = (high - low) / max(np.unique(positions[keep]).size - 1, 1)
    if not low + 0.5 * step <= fit.position <= high - 0.5 * step:
        is_low = fit.position < low + 0.5 * step
        raise ProcessingError(
            f"The best focus for {wavelength_angstrom:.0f} A is not inside the sweep "
            f"({low:.0f} to {high:.0f}). Add positions {'below' if is_low else 'above'} "
            f"{low if is_low else high:.0f}, {step:.0f} steps apart, and run it again."
        )
    # The hill's far side must be seen. If a curve that peaks at the edge or
    # beyond fits almost as well, the best focus may lie outside.
    margin = 2.0 * optics.curve_half_width_steps
    for side, limits in (
        ("below", (low - margin, low + 0.5 * step)),
        ("above", (high - 0.5 * step, high + margin)),
    ):
        outside = _fit_curves(positions, strengths, errors, optics, wavelength_angstrom, limits)
        excess = (outside.chi_square - fit.chi_square) / scale / (1.0 + (len(strengths) - 1) * shared)
        if excess < OUTSIDE_SIGMA**2:
            raise ProcessingError(
                f"The best focus for {wavelength_angstrom:.0f} A may lie outside the sweep ({low:.0f} to "
                f"{high:.0f}). Add positions {side} {low if side == 'below' else high:.0f}, {step:.0f} steps "
                "apart, or use a brighter star, and run it again."
            )

    # The error: leave out one position at a time (the jackknife).
    without_one = []
    for position in np.unique(positions[keep]):
        subset = np.where(positions == position, np.nan, errors)
        without_one.append(_fit_curves(positions, strengths, subset, optics, wavelength_angstrom).position)
    count = len(without_one)
    jackknife = np.sqrt((count - 1) / count * np.sum(np.square(without_one - np.mean(without_one))))
    shape_error = CURVE_SHAPE_ERROR_MICROMETERS / abs(optics.micrometers_per_step)
    # The jackknife sees the scatter of the frames. The fit's own error also
    # holds the unknown color error, which counts when the region asked for is
    # noisy and the others stand in for it.
    error = float(np.hypot(max(jackknife, fit.position_error), shape_error))
    if error > MAXIMUM_POSITION_ERROR_SHARE * optics.curve_half_width_steps:
        raise ProcessingError(
            f"The best focus is too uncertain: {fit.position:.0f} +- {error:.0f} steps. Use a brighter star "
            f"or more light per position, and at least {RECOMMENDED_POSITIONS} positions."
        )
    return SpectrumFocus(wavelength_angstrom, fit.position, error, fit.regions, sorted(left_out))


def _dot_sizes(dots: list[np.ndarray], saturation_adu: float) -> tuple[np.ndarray, bool]:
    """Measure how wide one star's undispersed image is in every frame.

    The size is the width of a round area as large as the part of the dot that
    lies above a level. For an unsaturated star the level is half of each dot's
    own peak, which gives the usual full width at half maximum. A saturated dot
    has no known peak, so one fixed level is used in all frames: a quarter of
    the lowest peak.

    Parameters
    ----------
    dots : `list` [`numpy.ndarray`]
        The pixels around the star, one array per frame.
    saturation_adu : `float`
        The level at which a pixel counts as saturated.

    Returns
    -------
    sizes : `numpy.ndarray`
        One diameter per frame, in pixels. NaN where it cannot be measured.
    is_saturated : `bool`
        Whether the dot is saturated in any frame.
    """
    sizes = np.full(len(dots), np.nan)
    skies = np.array([np.median(dot) for dot in dots])
    peaks = np.array([dot.max() for dot in dots]) - skies
    noises = np.array([1.4826 * np.median(np.abs(dot - sky)) for dot, sky in zip(dots, skies, strict=True)])
    is_saturated = any(dot.max() >= saturation_adu for dot in dots)
    levels = np.full(len(dots), 0.25 * peaks.min()) if is_saturated else 0.5 * peaks
    for index, dot in enumerate(dots):
        # A level in the noise would count sky pixels as part of the star.
        if levels[index] <= 5.0 * noises[index]:
            continue
        # Reading the dot on a finer grid counts parts of pixels.
        fine = zoom(dot - skies[index], 4, order=1)
        labels, _ = label(fine > levels[index])
        middle = np.array(fine.shape) // 2
        near = labels[middle[0] - 12 : middle[0] + 13, middle[1] - 12 : middle[1] + 13]
        number = np.bincount(near[near > 0]).argmax() if (near > 0).any() else 0
        if number:
            area = float((labels == number).sum()) * (dot.size / fine.size)
            sizes[index] = np.sqrt(4.0 * area / np.pi)
    return sizes, is_saturated


def fit_star_focus(
    positions: np.ndarray | list[float], star_sizes: list[np.ndarray]
) -> tuple[float, float] | None:
    """Find the star's best focus from the sizes of the star dots.

    The square of a defocused dot's width is a parabola in the focuser
    position. Its lowest point is the best focus. Each star is fitted by
    itself with a fit that a single bad frame cannot pull far, and the median
    of the stars is taken.

    Parameters
    ----------
    positions : `numpy.ndarray` or `list` [`float`]
        The focuser position of each frame.
    star_sizes : `list` [`numpy.ndarray`]
        The sizes of each star, one value per frame.

    Returns
    -------
    focus : `tuple` [`float`, `float`] or `None`
        The position and its error, or `None` when no star gives a parabola
        whose lowest point lies inside the sweep.
    """
    positions = np.asarray(positions, dtype=float)
    middle, span = float(positions.mean()), max(float(np.ptp(positions)), 1.0)

    def lowest_point(x: np.ndarray, squares: np.ndarray) -> float:
        """Fit the parabola and give the place of its lowest point.

        Returns
        -------
        place : `float`
            The place, in spans from the middle. NaN without a lowest point.
        """
        first = np.polyfit(x, squares, 2)
        scale = max(1.4826 * float(np.median(np.abs(squares - np.polyval(first, x)))), 1e-3)
        a, b, _ = least_squares(lambda c: (np.polyval(c, x) - squares) / scale, first, loss="soft_l1").x
        return -b / (2.0 * a) if a > 0 else np.nan

    places, errors = [], []
    for sizes in star_sizes:
        is_measured = np.isfinite(sizes)
        if np.unique(positions[is_measured]).size < MINIMUM_POSITIONS:
            continue
        x, squares = (positions[is_measured] - middle) / span, np.square(sizes[is_measured])
        place = lowest_point(x, squares)
        if not (x.min() <= place <= x.max()):
            continue
        without_one = np.array([lowest_point(np.delete(x, i), np.delete(squares, i)) for i in range(x.size)])
        places.append(place)
        errors.append(float(np.sqrt((x.size - 1) * np.var(without_one))))
    usable = np.isfinite(errors)
    if not usable.any():
        return None
    places, errors = np.array(places)[usable], np.array(errors)[usable]
    # Seeing moves the dots of all stars together, so more stars do not make
    # the error smaller than that of a typical star.
    error = float(max(np.median(errors), 1.4826 * np.median(np.abs(places - np.median(places)))))
    return float(np.median(places) * span + middle), error * span


def _header_number(image: AstrometricsImage, *names: str) -> float | None:
    """Read the first of some header cards that holds a number.

    Parameters
    ----------
    image : `AstrometricsImage`
        The frame.
    *names : `str`
        The cards to try, in order.

    Returns
    -------
    value : `float` or `None`
        The number, or `None` when no card has one.
    """
    for name in names:
        try:
            return float(image.header.get(name))
        except TypeError, ValueError:
            continue
    return None


def read_focuser_position(path: str) -> float:
    """Read the ``FOCUSPOS`` card of a frame.

    Parameters
    ----------
    path : `str`
        The frame's FITS file.

    Returns
    -------
    position : `float`
        The focuser position.

    Raises
    ------
    ProcessingError
        If the frame has no usable ``FOCUSPOS`` card.
    """
    position = _header_number(AstrometricsImage(path), "FOCUSPOS")
    if position is None:
        raise ProcessingError(f"{path} has no usable FOCUSPOS header card.")
    return position


def read_optics(image: AstrometricsImage, pipeline: SpectroscopyPipeline) -> SweepOptics:
    """Collect the equipment numbers from the settings and the frame.

    Parameters
    ----------
    image : `AstrometricsImage`
        A frame of the sweep.
    pipeline : `SpectroscopyPipeline`
        The pipeline, whose settings hold the grating and the camera.

    Returns
    -------
    optics : `SweepOptics`
        The numbers.

    Raises
    ------
    ProcessingError
        If the frame does not say the focal length and the aperture.
    """
    focal_length, aperture = _header_number(image, "FOCALLEN"), _header_number(image, "APTDIA")
    if not focal_length or not aperture:
        raise ProcessingError(
            f"{image.path} does not give the telescope's focal length and aperture (FOCALLEN and APTDIA)."
        )
    config = pipeline.config
    return SweepOptics(
        grating_distance_mm=config.grating_distance_mm,
        grating_lines_per_mm=config.grating_lines_per_mm,
        pixel_size_um=config.camera.pixel_size_um,
        focal_ratio=focal_length / aperture,
    )


def advised_positions(
    star_focus: float, micrometers_per_step: float = FOCUS_MICROMETERS_PER_STEP
) -> list[int]:
    """List the focuser positions of the advised sweep.

    Parameters
    ----------
    star_focus : `float`
        The star's best focus, from an autofocus run.
    micrometers_per_step : `float`, optional
        How far one step up moves the focus.

    Returns
    -------
    positions : `list` [`int`]
        The positions, in the order to take them.
    """
    ends = np.array([SWEEP_NEAR_END_MICROMETERS, SWEEP_FAR_END_MICROMETERS]) / micrometers_per_step
    return [round(star_focus + step) for step in np.linspace(ends[0], ends[1], RECOMMENDED_POSITIONS)]


def _choose_stars(dots: np.ndarray, pipeline: SpectroscopyPipeline) -> np.ndarray:
    """Pick the brightest stars whose dot is not on a brighter star's spectrum.

    Parameters
    ----------
    dots : `numpy.ndarray`
        The ``(x, y)`` rows of the star dots, brightest first.
    pipeline : `SpectroscopyPipeline`
        The pipeline, for the direction and length of the spectra.

    Returns
    -------
    stars : `numpy.ndarray`
        The ``(x, y)`` rows of at most `MAXIMUM_STARS` stars.
    """
    along = pipeline.instrument.get_dispersion_vector()
    across = np.array([-along[1], along[0]])
    reach = pipeline.instrument.zero_order_offset_px + pipeline.instrument.expected_length_px
    kept: list[np.ndarray] = []
    for dot in dots:
        # The camera may be turned by a few degrees, so the strip that counts
        # as the spectrum widens along it.
        is_on_spectrum = any(
            DOT_HALF_SIZE_PX < (dot - owner) @ along < reach
            and abs((dot - owner) @ across) < DOT_HALF_SIZE_PX + 0.1 * (dot - owner) @ along
            for owner in kept
        )
        if not is_on_spectrum:
            kept.append(dot)
        if len(kept) == MAXIMUM_STARS:
            break
    return np.array(kept)


def _small_picture(data: np.ndarray) -> np.ndarray:
    """Make a small picture for finding the shift between two frames.

    Clipping keeps one bright star from deciding the shift. Shrinking makes a
    defocused dot look like a focused one.

    Parameters
    ----------
    data : `numpy.ndarray`
        The frame's pixels.

    Returns
    -------
    picture : `numpy.ndarray`
        The mean of each 4 by 4 block of pixels, without the sky.
    """
    height, width = (size // SHRINK_FACTOR * SHRINK_FACTOR for size in data.shape)
    blocks = data[:height, :width].reshape(height // SHRINK_FACTOR, SHRINK_FACTOR, -1, SHRINK_FACTOR)
    small = blocks.mean(axis=(1, 3))
    small -= np.median(small)
    noise = max(1.4826 * float(np.median(np.abs(small))), 1e-6)
    return np.clip(small, 0.0, 50.0 * noise) * (small > 3.0 * noise)


def measure_frames(
    paths: list[str], pipeline: SpectroscopyPipeline, star_position: tuple[float, float] | None = None
) -> list[SweepFrame]:
    """Extract the spectra of the same stars from every frame.

    Parameters
    ----------
    paths : `list` [`str`]
        The frames' FITS files.
    pipeline : `SpectroscopyPipeline`
        The pipeline whose extractor reads the frames.
    star_position : `tuple` [`float`, `float`], optional
        Read only the star at this ``(x, y)`` pixel position of the first
        frame. By default the brightest stars of the field are read.

    Returns
    -------
    frames : `list` [`SweepFrame`]
        The readings, in the order of `paths`.

    Raises
    ------
    ProcessingError
        If a frame has no focuser position or no frame shows a star.
    """
    settings = []
    for path in paths:
        image = AstrometricsImage(path)
        settings.append((read_focuser_position(path), _header_number(image, *TEMPERATURE_CARDS)))
    seeds = [find_zero_order_seeds(AstrometricsImage(path), pipeline.config) for path in paths]
    # Defocused dots are faint, so the frame with the most dots is nearest to
    # the star's focus and shows the field best.
    reference = 0 if star_position is not None else int(np.argmax([len(found) for found in seeds]))
    dots = np.array([(seed.x, seed.y) for seed in seeds[reference]]).reshape(-1, 2)
    stars = _choose_stars(dots, pipeline) if star_position is None else np.array([star_position], dtype=float)
    if not len(stars):
        raise ProcessingError("No star was found in the frames.")
    saturation_adu = build_applied_camera_profile(pipeline.config.camera.name).saturation_threshold_adu
    reference_picture = _small_picture(AstrometricsImage(paths[reference]).data)

    frames = []
    for path, (position, temperature_c) in zip(paths, settings, strict=True):
        image = AstrometricsImage(path)
        height, width = image.data.shape
        move, _, _ = phase_cross_correlation(
            _small_picture(image.data),
            reference_picture,
            upsample_factor=2 * SHRINK_FACTOR,
            normalization=None,
        )
        offset = SHRINK_FACTOR * np.array([move[1], move[0]])
        places = {
            (float(place[0]), float(place[1])): number
            for number, place in enumerate(stars + offset)
            if 0 <= place[0] < width and 0 <= place[1] < height
        }
        readings: dict[int, StarReading] = {}
        for result in pipeline.process_image(image, target_stars=list(places)) if places else []:
            number = places[tuple(result["star_source"])]
            # The extractor has turned this direction to the spectra's tilt.
            along = pipeline.instrument.get_dispersion_vector()
            readings[number] = _read_star(image.data, result, along, saturation_adu)
        frames.append(SweepFrame(Path(path).name, position, temperature_c, readings))
    along = pipeline.instrument.get_dispersion_vector()
    for number, star in enumerate(stars):
        if number in frames[reference].stars:
            _blank_other_dots(frames, reference, number, dots - star, along)
    return frames


def _blank_other_dots(
    frames: list[SweepFrame], reference: int, number: int, apart: np.ndarray, along: np.ndarray
) -> None:
    """Leave out the parts of a star's spectrum that another star's dot spoils.

    Such a dot also blurs and sharpens with the focuser, but at the star's own
    best focus, so it would pull the result there. The same steps are left out
    of every frame.

    Parameters
    ----------
    frames : `list` [`SweepFrame`]
        The frames. The star's readings are changed in place.
    reference : `int`
        The frame the dots were found in.
    number : `int`
        The star's number.
    apart : `numpy.ndarray`
        Where each dot lies from the star, as ``(x, y)`` rows.
    along : `numpy.ndarray`
        The unit vector ``(x, y)`` along the spectrum.
    """
    across = np.array([-along[1], along[0]])
    intensity = frames[reference].stars[number].intensity
    steps = np.arange(intensity.size) + 0.5
    spoiled = np.zeros(intensity.size, dtype=bool)
    for distance, side in zip(apart @ along, np.abs(apart @ across), strict=True):
        if side >= DOT_HALF_SIZE_PX or not DOT_HALF_SIZE_PX < distance < intensity.size:
            continue
        gap = np.abs(steps - distance)
        if side < ON_SPECTRUM_PX:
            # The star finder also marks bright pieces of the spectrum itself.
            # A real dot stands out from the spectrum on both sides of it.
            here, beside = intensity[gap < 2.0], intensity[(gap > 8.0) & (gap < 12.0)]
            if not np.isfinite(here).any() or not np.isfinite(beside).any():
                continue
            if np.nanmean(here) < (1.0 + MINIMUM_DOT_EXCESS) * np.nanmean(beside):
                continue
        spoiled |= gap < OTHER_DOT_HALF_SIZE_PX
    for frame in frames:
        reading = frame.stars.get(number)
        if reading is not None:
            size = min(reading.intensity.size, spoiled.size)
            reading.intensity[:size][spoiled[:size]] = np.nan


def _read_star(
    data: np.ndarray, result: dict[str, Any], along: np.ndarray, saturation_adu: float
) -> StarReading:
    """Keep what the sweep needs from one extraction result.

    Parameters
    ----------
    data : `numpy.ndarray`
        The frame's pixels.
    result : `dict` [`str`, `Any`]
        One result of the extractor.
    along : `numpy.ndarray`
        The unit vector ``(x, y)`` along the spectrum.
    saturation_adu : `float`
        The level at which a pixel counts as saturated.

    Returns
    -------
    reading : `StarReading`
        The spectrum, on whole steps along the trail, and the star's dot.
    """
    # The extractor drops steps outside the picture or without a sky, so the
    # same place in two lists can be two colors. Reading every spectrum at the
    # same distances from the star lets the frames be compared step by step.
    distances = np.asarray(result["sample_distances_px"], dtype=float)
    grid = np.arange(0.5, distances[-1] + 0.5)
    nearest = distances[np.clip(np.searchsorted(distances, grid - 1e-6), 0, distances.size - 1)]
    is_read = (grid >= distances[0] - 1e-6) & (np.abs(nearest - grid) < 1.1)
    wavelength, intensity, error = (
        np.where(is_read, np.interp(grid, distances, scale * np.asarray(result[name], dtype=float)), np.nan)
        for name, scale in (("wavelengths", 10.0), ("intensities", 1.0), ("intensity_errors", 1.0))
    )

    x, y = result["target_pos"]
    across = np.array([-along[1], along[0]])
    in_use = is_read & (wavelength >= REGIONS_ANGSTROM[0][0]) & (wavelength < REGIONS_ANGSTROM[-1][1])
    trail = (np.array([x, y]) + grid[in_use][:, None] * along)[:, None, :]
    pixels = np.rint(trail + np.arange(-4, 5)[None, :, None] * across).astype(int)
    height, width = data.shape
    column, row = np.clip(pixels[..., 0], 0, width - 1), np.clip(pixels[..., 1], 0, height - 1)
    column_middle, row_middle = round(x), round(y)
    half = DOT_HALF_SIZE_PX
    is_whole = half <= column_middle < width - half and half <= row_middle < height - half
    dot = data[row_middle - half : row_middle + half + 1, column_middle - half : column_middle + half + 1]
    return StarReading(
        wavelength_angstrom=wavelength,
        intensity=intensity,
        error=error,
        sample_correlation=tuple(result.get("sample_correlation") or ()),
        dot=np.array(dot, dtype=float) if is_whole else np.zeros((1, 1)),
        is_trail_saturated=bool(in_use.any() and data[row, column].max() >= saturation_adu),
    )


@dataclass(frozen=True)
class SweepReport:
    """What a sweep says.

    Attributes
    ----------
    focus : `SpectrumFocus`
        The best focus for spectra.
    star_focus, star_focus_error : `float` or `None`
        The star's best focus and its error, in steps. The error is `None` when
        the user gave the position.
    warnings : `list` [`str`]
        Things the user should know.
    """

    focus: SpectrumFocus
    star_focus: float | None
    star_focus_error: float | None
    warnings: list[str]


def analyze_sweep(
    frames: list[SweepFrame],
    optics: SweepOptics,
    saturation_adu: float,
    wavelength_angstrom: float = DEFAULT_WAVELENGTH_ANGSTROM,
    star_focus: float | None = None,
    steps_per_degree: float | None = None,
) -> SweepReport:
    """Find the best focus for spectra and its offset from the star's focus.

    Parameters
    ----------
    frames : `list` [`SweepFrame`]
        The measured frames.
    optics : `SweepOptics`
        The equipment.
    saturation_adu : `float`
        The level at which a pixel counts as saturated.
    wavelength_angstrom : `float`, optional
        The wavelength the position is for.
    star_focus : `float`, optional
        The star's best focus from an autofocus run. Measured from the star
        dots when left out.
    steps_per_degree : `float`, optional
        How the focus drifts with temperature. Corrects the positions to the
        mean temperature of the sweep.

    Returns
    -------
    report : `SweepReport`
        The result.

    Raises
    ------
    ProcessingError
        If the sweep cannot support a position.
    """
    positions = np.array([frame.position for frame in frames])
    temperatures = np.array([np.nan if f.temperature_c is None else f.temperature_c for f in frames])
    notes = []
    if steps_per_degree is not None and np.isfinite(temperatures).all():
        # A warmer telescope focuses at a higher position, so a frame taken
        # warm sits lower, compared with its own best focus.
        positions = positions - steps_per_degree * (temperatures - temperatures.mean())

    numbers = sorted({number for frame in frames for number in frame.stars})
    readings = {number: [frame.stars.get(number) for frame in frames] for number in numbers}
    clean = {
        number: [None if reading is None or reading.is_trail_saturated else reading for reading in star]
        for number, star in readings.items()
    }
    strengths = combine_stars([measure_star_strengths(star) for star in clean.values()])
    saturated = [number for number in numbers if any(r and r.is_trail_saturated for r in readings[number])]
    if not strengths and saturated:
        raise ProcessingError(
            "The spectra of the bright stars are saturated, and the others are too faint. "
            "Take the sweep again with a shorter exposure."
        )
    if saturated:
        notes.append(f"{len(saturated)} star(s) have saturated spectra in some frames; those were left out.")
    focus = fit_spectrum_focus(positions, strengths, optics, wavelength_angstrom)
    if focus.left_out_frames:
        names = ", ".join(frames[index].name for index in focus.left_out_frames)
        notes.append(f"Left out because it does not fit the others (cloud, wind or bad seeing): {names}")

    star_focus_error = None
    if star_focus is None:
        sizes = [
            _dot_sizes([reading.dot for reading in star], saturation_adu)
            for star in readings.values()
            if all(reading is not None and reading.dot.size > 1 for reading in star)
        ]
        # A saturated dot gives a rougher answer, so it only stands in.
        measured = fit_star_focus(positions, [size for size, is_saturated in sizes if not is_saturated])
        if measured is None:
            measured = fit_star_focus(positions, [size for size, _ in sizes])
            if measured is not None:
                extra = SATURATED_DOT_ERROR_MICROMETERS / optics.micrometers_per_step
                measured = measured[0], float(np.hypot(measured[1], extra))
        if measured is None:
            notes.append(
                "The star's best focus could not be measured from the star images. Give the position of an "
                "autofocus run with --star-focus to get the offset."
            )
        else:
            star_focus, star_focus_error = measured
    if star_focus is not None:
        expected = optics.focus_miss_micrometers(wavelength_angstrom) / optics.micrometers_per_step
        tolerance = COLOR_FOCUS_TOLERANCE_MICROMETERS / optics.micrometers_per_step
        spread = float(np.linalg.norm([focus.position_error, star_focus_error or 0.0, tolerance]))
        if abs(focus.position - star_focus - expected) > UNEXPECTED_OFFSET_SIGMA * spread:
            raise ProcessingError(
                f"The offset from the star's focus is unexpected: the sweep points to "
                f"{focus.position - star_focus:+.0f} steps, but the grating's geometry gives about "
                f"{expected:+.0f}. Check the star's focus and the grating distance in the settings, and "
                "repeat the sweep with more light over the advised range."
            )

    if steps_per_degree is None and np.isfinite(temperatures).any():
        drift = TYPICAL_STEPS_PER_DEGREE * float(np.nanmax(temperatures) - np.nanmin(temperatures))
        if drift > focus.position_error:
            notes.append(
                f"The temperature changed by {np.nanmax(temperatures) - np.nanmin(temperatures):.1f} C in "
                f"the sweep, which can move the focus by about {drift:.0f} steps. Run again with "
                "--steps-per-degree, or repeat the sweep when the temperature is steady."
            )
    return SweepReport(focus, star_focus, star_focus_error, notes)


def format_report(frames: list[SweepFrame], report: SweepReport) -> str:
    """Write the result as text.

    Parameters
    ----------
    frames : `list` [`SweepFrame`]
        The measured frames.
    report : `SweepReport`
        The result.

    Returns
    -------
    text : `str`
        The report, ready to print.
    """
    focus = report.focus
    lines = [f"  FOCUSPOS {frame.position:>8.0f}  {frame.name}" for frame in sorted(frames, key=_position_of)]
    lines = ["Frames:", *lines, ""]
    lines.append(
        f"  {'wavelength (A)':>15}  {'best FOCUSPOS':>14}  {'stars':>5}  line strength at the position below"
    )
    for region in focus.regions:
        lines.append(
            f"  {region.wavelength_angstrom:>15.0f}  {region.best_position:>14.0f}  {region.star_count:>5}  "
            f"{100.0 * region.relative_strength(focus.position):.0f}% of its best"
        )
    lines += [
        "",
        f"Best focus for spectra at {focus.wavelength_angstrom:.0f} A: "
        f"FOCUSPOS {focus.position:.0f} +- {focus.position_error:.0f}",
    ]
    if report.star_focus is not None:
        source = "given" if report.star_focus_error is None else f"+- {report.star_focus_error:.0f}, measured"
        offset = focus.position - report.star_focus
        offset_error = float(np.hypot(focus.position_error, report.star_focus_error or 0.0))
        nearest = min(focus.regions, key=lambda r: abs(r.wavelength_angstrom - focus.wavelength_angstrom))
        gain = nearest.relative_strength(focus.position) / nearest.relative_strength(report.star_focus) - 1.0
        lines += [
            f"Best focus for stars: FOCUSPOS {report.star_focus:.0f} ({source})",
            f"OFFSET FROM STAR FOCUS: {offset:+.0f} +- {offset_error:.0f} steps",
            "  After any autofocus, move the focuser by this many steps before you take spectra.",
            f"  Lines near {nearest.wavelength_angstrom:.0f} A become about {100.0 * gain:.0f}% deeper than "
            "at star focus.",
        ]
    lines += [f"WARNING: {note}" for note in report.warnings]
    return "\n".join(lines)


def _position_of(frame: SweepFrame) -> float:
    """Give the focuser position of a frame, for sorting.

    Parameters
    ----------
    frame : `SweepFrame`
        The frame.

    Returns
    -------
    position : `float`
        Its focuser position.
    """
    return frame.position


def run_focus_sweep(
    paths: list[str],
    pipeline: SpectroscopyPipeline,
    star_position: tuple[float, float] | None = None,
    wavelength_angstrom: float = DEFAULT_WAVELENGTH_ANGSTROM,
    star_focus: float | None = None,
    steps_per_degree: float | None = None,
) -> tuple[list[SweepFrame], SweepReport]:
    """Measure every frame and find the best focus.

    Parameters
    ----------
    paths : `list` [`str`]
        The frames, each with a ``FOCUSPOS`` card.
    pipeline : `SpectroscopyPipeline`
        The pipeline whose extractor reads the frames.
    star_position : `tuple` [`float`, `float`], optional
        Read only the star at this pixel position of the first frame.
    wavelength_angstrom, star_focus, steps_per_degree : `float`, optional
        See `analyze_sweep`.

    Returns
    -------
    frames : `list` [`SweepFrame`]
        The measured frames.
    report : `SweepReport`
        The result.

    Raises
    ------
    ProcessingError
        If there are too few positions or the sweep cannot support a result.
    """
    count = len({read_focuser_position(path) for path in paths})
    if count < MINIMUM_POSITIONS:
        raise ProcessingError(
            f"A focus sweep needs frames at {MINIMUM_POSITIONS} or more focuser positions; got {count}. "
            f"{RECOMMENDED_POSITIONS} are advised."
        )
    optics = read_optics(AstrometricsImage(paths[0]), pipeline)
    saturation_adu = build_applied_camera_profile(pipeline.config.camera.name).saturation_threshold_adu
    frames = measure_frames(paths, pipeline, star_position)
    return frames, analyze_sweep(
        frames, optics, saturation_adu, wavelength_angstrom, star_focus, steps_per_degree
    )


def run_script(argv: list[str] | None = None) -> int:
    """Run the focus sweep from the command line.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments; taken from `sys.argv` when omitted.

    Returns
    -------
    exit_code : `int`
        0 when a best focus was found, 1 when the sweep cannot support one.
    """
    parser = argparse.ArgumentParser(description="Find the focuser position that gives the sharpest spectra.")
    parser.add_argument(
        "frames", nargs="*", help="Spectral frames of one field at different FOCUSPOS values."
    )
    parser.add_argument(
        "--advice",
        type=float,
        metavar="POSITION",
        help="Print the positions to take, given the star's best focus, and stop.",
    )
    parser.add_argument(
        "--star-focus", type=float, metavar="POSITION", help="The star's best focus from an autofocus run."
    )
    parser.add_argument(
        "--wavelength",
        type=float,
        default=DEFAULT_WAVELENGTH_ANGSTROM,
        help="The wavelength to focus for, in Angstroms: 4861 for H-beta (default), 6563 for H-alpha.",
    )
    parser.add_argument(
        "--steps-per-degree",
        type=float,
        help="How far the best focus moves up per degree Celsius. Corrects for cooling during the sweep.",
    )
    parser.add_argument(
        "--star-position",
        type=float,
        nargs=2,
        metavar=("X", "Y"),
        help="Read only the star at this pixel position of the first frame. By default all bright stars.",
    )
    arguments = parser.parse_args(argv)
    if arguments.advice is not None:
        print("Take these focuser positions in this order:")
        print("  " + " ".join(str(position) for position in advised_positions(arguments.advice)))
        return 0
    try:
        frames, report = run_focus_sweep(
            arguments.frames,
            SpectroscopyPipeline(),
            tuple(arguments.star_position) if arguments.star_position else None,
            arguments.wavelength,
            arguments.star_focus,
            arguments.steps_per_degree,
        )
    except AstrometricsError as error:
        print(f"No best focus: {error}")
        if arguments.star_focus is not None:
            advice = " ".join(str(position) for position in advised_positions(arguments.star_focus))
            print(f"Advised positions for this star focus: {advice}")
        return 1
    print(format_report(frames, report))
    return 0


if __name__ == "__main__":
    sys.exit(run_script())
