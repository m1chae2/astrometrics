r"""Find the focuser position that gives the sharpest spectra.

A grating (such as a Star Analyser) close to the camera spreads each star into
a spectrum. When the star itself is in focus, its spectrum comes to focus a few
tenths of a millimeter before the sensor, so the spectral lines are blurred.
Moving the focuser away from the star's best focus sharpens them.

This script measures how far to move it, from a focus sweep: spectral frames of
one field at several focuser positions. That distance, the offset, belongs to
the equipment, not to the star. After any later autofocus, move the focuser by
the offset before taking spectra.

Very blurred stars cause trouble too: the app then cannot line the frames up or
match the stars to the star list. So the script advises less than the sharpest
position when that is far from the star's focus. For an f/5.4 telescope with
3.76 micrometer pixels it advises about 100 steps.

On a night for spectra:

1. Take normal frames without the grating at the star's focus. The app finds
   the stars in them.
2. Put the grating in place, run the autofocus and center the target. Get the
   position for spectra, for example for an autofocus at 29931, and move there:

       python -m astrometricslib.scripts.spectral_focus_sweep --advice 29931

3. Take one test frame and check it. For a star field expose 10 seconds or
   more:

       python -m astrometricslib.scripts.spectral_focus_sweep \
           --star-focus 29931 --check test.fits

4. Take the spectra. Do not stack them with frames from another focus. The
   check warns about that when it gets several frames.
5. Run the autofocus again when the temperature has changed by the amount that
   ``--advice`` gives, and then move the focuser by the offset again. With
   ``--focus-temperature`` the check compares a frame with the temperature of
   the last autofocus.

To measure the sharpest position of your own equipment, take a sweep:

1. Point at a field with some bright stars, or at one bright star. Almost any
   type works. An O or B star has weak lines and needs more light. Put the
   grating in place, run the autofocus and write down the position it finds.
2. Turn guiding on. Choose an exposure that keeps the spectrum of the brightest
   star below about 70% of full scale. The star's own dot may be saturated.
3. Take the positions that ``--advice`` lists. In the Ekos focus tab, turn off
   autofocus and enter each position by hand. First go 100 steps above the
   highest one, then only move down. This keeps the slack in the gears (the
   backlash) out of the result.
4. At each position take one to three frames with the Ekos capture tab. Do not
   refocus, slew or change the exposure in between. Do not pause: the focus
   moves when the air cools.
5. Run:

       python -m astrometricslib.scripts.spectral_focus_sweep \
           --star-focus 29931 sweep_*.fits

Each frame must carry the header cards ``FOCUSPOS``, ``FOCALLEN`` and
``APTDIA``. Ekos writes them.

What it does with a sweep:

1. It finds the brightest stars and extracts their spectra from every frame
   with the spectroscopy pipeline. Nothing is saved to the catalog.
2. It removes the smooth shape of each spectrum. What is left is the pattern of
   the star's own lines. It compares each frame's pattern with that of the SAME
   star in the other frames, near H-beta (4861 A) or the wavelength of
   ``--wavelength``. A sharp spectrum has a strong pattern. No spectral type
   and no reference spectrum is needed.
3. It fits a hill-shaped curve of strength against focuser position. The top is
   the best position. Leaving out one position at a time gives the error.

It gives no position, and says why, when the sweep cannot support one. The top
of the hill is flat: 25 steps off costs a few percent of the line depth.
"""

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from astropy.convolution import Gaussian1DKernel, convolve
from astropy.io import fits
from astropy.stats import sigma_clipped_stats
from photutils.centroids import centroid_com, centroid_sources
from skimage.measure import profile_line
from skimage.registration import phase_cross_correlation
from skimage.transform import downscale_local_mean

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib._internal.drivers.siril.stacking.star_count import count_stars
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import AstrometricsError, ProcessingError
from astrometricslib.pipelines.shared.applied_camera_profile import build_applied_camera_profile
from astrometricslib.pipelines.shared.equipment import active_telescope_name
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
from astrometricslib.pipelines.spectroscopy.pre_processing.optics_physics import calculate_wavelength
from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import (
    build_zero_order_placements,
    find_zero_order_seeds,
)

# H-beta, in Angstroms: near the middle of the useful range.
DEFAULT_WAVELENGTH_ANGSTROM = 4861.0

# The part of the spectrum that is read, and how far from the wanted wavelength
# the lines may lie, in Angstroms. The window holds a few lines of every type.
SPECTRUM_RANGE_ANGSTROM = (4150.0, 7000.0)
WINDOW_HALF_WIDTH_ANGSTROM = 350.0

# The pattern is the spectrum smoothed lightly over the spectrum smoothed
# heavily, minus one. These Gaussian sigmas, in pixels, keep the size of
# blurred lines and drop pixel noise and the slow shape of the spectrum.
PATTERN_SIGMAS_PX = (1.0, 8.0)

# How far a spectrum may be moved to line up with the others, and how far it
# usually must be (one standard deviation): a defocused star's center is
# uncertain by about 2 pixels.
MAXIMUM_SHIFT_PX = 4.0
USUAL_SHIFT_PX = 1.5

# The curve has three unknowns, and one position may be lost to a cloud.
MINIMUM_POSITIONS = 6
RECOMMENDED_POSITIONS = 9

# How many stars are read, brightest first.
MAXIMUM_STARS = 12

# The box around a star dot, in pixels. A star 250 steps out of focus makes a
# dot about 25 pixels wide.
DOT_BOX_SIZE_PX = 51

# The mean strength must be this many standard errors above zero.
MINIMUM_SIGNIFICANCE = 5.0

# Micrometers the focus moves per focuser step. A LOWER position moves the
# star's focus behind the sensor. The size was measured on 44 Ekos autofocus
# curves, the sign on frames of Sirius and M 13 taken 51 steps low.
FOCUS_MICROMETERS_PER_STEP = -2.05

# The half-width of the curve, as the diameter in pixels of a defocused star
# dot, and how far it may differ (standard deviation of the natural logarithm).
# The size is from a ray trace of an f/5.4 telescope with a 200 lines/mm
# grating. The tolerance answered most simulated sweeps and no bad one.
CURVE_HALF_WIDTH_DOT_PX = 17.0
CURVE_HALF_WIDTH_TOLERANCE = 0.25

# How much the seeing (the blur from the air) changes the strength of a frame.
SEEING_SCATTER = 0.05

# A position is left out when that improves the fit this many times more than
# leaving out a typical one. At most one position in five is.
OUTLIER_RATIO = 5.0

# How much worse, in chi-square, a curve with its top at the end of the sweep
# or beyond must fit. In simulated sweeps that missed the best focus the
# difference was at most about 5.
MINIMUM_TOP_EVIDENCE = 8.0

# The error of a position never counts as smaller than this many steps, because
# the simple curve and the traced one differ. Above this share of the curve's
# half-width the position is refused.
CURVE_SHAPE_ERROR_STEPS = 8.0
MAXIMUM_ERROR_SHARE = 0.25

# The telescope's own color error, in micrometers (one standard deviation), and
# how many standard deviations the offset may differ from the geometry's.
COLOR_FOCUS_TOLERANCE_MICROMETERS = 60.0
UNEXPECTED_OFFSET_SIGMA = 2.5

# The first and last advised position, as shares of the expected offset. The
# sweep starts above the star's focus and goes well past the expected offset.
ADVISED_RANGE = (-0.25, 2.2)

# How blurred the star dots may be for spectra, as the diameter in pixels of a
# defocused dot: the advised size, and the largest. They stand for 100 and 135
# steps on an f/5.4 telescope with 3.76 micrometer pixels. Simulated frames of
# the M 57 field went through the whole pipeline at 0, 51, 100, 135 and 170
# steps. 100 gave the most spectra (191 of a field, against 128 at the star's
# focus and 165 at 135), with lines almost as deep as at 135. At 170 the stars
# could not be matched to the star list.
ADVISED_DOT_PX = 10.1
LARGEST_DOT_PX = 13.6

# How much the dot size may differ between frames of one stack, in pixels: the
# width of the good range, 80 to 120 steps. In a simulated stack 2 sharp frames
# among 8 at 100 steps cut the spectra from 190 to 84. Smaller differences were
# not tested.
LARGEST_DOT_DIFFERENCE_PX = 4.0

# The fewest stars Siril must find in a frame to line it up with the others.
# Simulated frames with 49 stars lined up and frames with 9 did not. Real
# frames of single bright stars lined up with 10 to 21.
MINIMUM_FRAME_STARS = 20

# The shortest exposure for a star field, in seconds. At 100 steps simulated
# 3 second frames of a field did not line up, and 10 second frames did.
MINIMUM_FIELD_EXPOSURE_S = 10.0

# How the focus drifts, in steps per degree Celsius. Measured on 44 autofocus
# curves. It warns, and says after which change to run the autofocus again.
TYPICAL_STEPS_PER_DEGREE = 7.2


@dataclass(frozen=True)
class Sweep:
    """The spectra of the same stars at every focuser position.

    Attributes
    ----------
    names : `list` [`str`]
        The files' names.
    positions : `numpy.ndarray`
        The focuser position of each frame.
    focal_ratio : `float`
        The telescope's focal length divided by its aperture.
    wavelength_angstrom : `numpy.ndarray`
        The wavelength of each sample.
    intensity, error : `numpy.ndarray`
        The spectra and their 1-sigma errors, by star, frame and sample. NaN
        where there is none.
    warnings : `list` [`str`]
        Things the user should know.
    """

    names: list[str]
    positions: np.ndarray
    focal_ratio: float
    wavelength_angstrom: np.ndarray
    intensity: np.ndarray
    error: np.ndarray
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SpectrumFocus:
    """The best focus for spectra.

    Attributes
    ----------
    position, position_error : `float`
        The best focuser position and its error, in steps.
    half_width_steps : `float`
        How far from the best position the lines lose half their strength.
    left_out_positions : `list` [`float`]
        The positions that did not fit the curve.
    """

    position: float
    position_error: float
    half_width_steps: float
    left_out_positions: list[float]


def expected_offset(wavelength_angstrom: float, pipeline: SpectroscopyPipeline) -> float:
    """Give the offset from the star's focus that the grating's geometry gives.

    The light of one color leaves the grating at the angle ``t`` with
    ``sin(t) = wavelength * lines``. Along the spectrum it comes to focus after
    ``L * cos(t)**3`` instead of ``L``, the distance to the sensor.

    Parameters
    ----------
    wavelength_angstrom : `float`
        The wavelength.
    pipeline : `SpectroscopyPipeline`
        The pipeline, whose settings describe the grating.

    Returns
    -------
    offset : `float`
        The offset, in focuser steps.
    """
    sine = wavelength_angstrom * 1e-7 * pipeline.config.grating_lines_per_mm
    miss_micrometers = 1000.0 * pipeline.config.grating_distance_mm * (1.0 - (1.0 - sine**2) ** 1.5)
    return miss_micrometers / FOCUS_MICROMETERS_PER_STEP


def dot_steps(dot_px: float, focal_ratio: float, pipeline: SpectroscopyPipeline) -> float:
    """Give how many focuser steps blur a star into a dot of a given size.

    Parameters
    ----------
    dot_px : `float`
        The diameter of the dot, in pixels.
    focal_ratio : `float`
        The telescope's focal length divided by its aperture.
    pipeline : `SpectroscopyPipeline`
        The pipeline, whose settings describe the camera.

    Returns
    -------
    steps : `float`
        The distance from the star's focus, in steps. Always positive.
    """
    return dot_px * pipeline.config.camera.pixel_size_um * focal_ratio / abs(FOCUS_MICROMETERS_PER_STEP)


def refocus_after_degrees(focal_ratio: float, pipeline: SpectroscopyPipeline) -> float:
    """Give the change in temperature after which to run the autofocus again.

    It is the change that moves the focus from the advised position to the edge
    of the good range.

    Parameters
    ----------
    focal_ratio : `float`
        The telescope's focal length divided by its aperture.
    pipeline : `SpectroscopyPipeline`
        The pipeline, whose settings describe the camera.

    Returns
    -------
    degrees : `float`
        The change, in degrees Celsius.
    """
    return dot_steps(LARGEST_DOT_DIFFERENCE_PX / 2, focal_ratio, pipeline) / TYPICAL_STEPS_PER_DEGREE


def describe_night(star_focus: float, focal_ratio: float, pipeline: SpectroscopyPipeline) -> str:
    """Write where to take spectra and how, for a star focus.

    Parameters
    ----------
    star_focus : `float`
        The star's best focus, from an autofocus run.
    focal_ratio : `float`
        The telescope's focal length divided by its aperture.
    pipeline : `SpectroscopyPipeline`
        The pipeline, whose settings describe the camera.

    Returns
    -------
    text : `str`
        The advice, ready to print.
    """
    steps = dot_steps(ADVISED_DOT_PX, focal_ratio, pipeline)
    limit = star_focus - dot_steps(LARGEST_DOT_PX, focal_ratio, pipeline)
    return "\n".join([
        f"Take spectra at FOCUSPOS {star_focus - steps:.0f}, {steps:.0f} steps below the star's focus. "
        f"Do not go below {limit:.0f}.",
        "1. First take normal frames without the grating, at the star's focus.",
        "2. Add the grating, run the autofocus and center the target. If the star's focus changed, ask again "
        "with the new position. Then move the focuser.",
        f"3. Take one test frame and check it with --check. It needs {MINIMUM_FRAME_STARS} stars or more. "
        f"Expose a star field for {MINIMUM_FIELD_EXPOSURE_S:.0f} seconds or more.",
        "4. Do not stack these frames with sharp ones.",
        "5. Run the autofocus again when the temperature has changed by "
        f"{refocus_after_degrees(focal_ratio, pipeline):.1f} C or more, and then move the focuser again.",
    ])


def check_frames(
    paths: list[str],
    pipeline: SpectroscopyPipeline,
    star_focus: float,
    focus_temperature_c: float | None = None,
) -> list[str]:
    """Check test frames before a night of spectra is taken like them.

    Parameters
    ----------
    paths : `list` [`str`]
        The frames' FITS files.
    pipeline : `SpectroscopyPipeline`
        The pipeline, whose settings describe the camera.
    star_focus : `float`
        The star's best focus, from an autofocus run.
    focus_temperature_c : `float`, optional
        The focuser's temperature during that run. Left out, only the frames
        are compared with each other.

    Returns
    -------
    problems : `list` [`str`]
        One sentence for each thing to change. Empty when the frames are good.

    Raises
    ------
    ProcessingError
        If no frame is given or a header card is missing.
    """
    if not paths:
        raise ProcessingError("Give the test frame to check.")
    headers = [_read_header(AstrometricsImage(path)) for path in paths]
    focal_ratio = float(headers[0]["FOCALLEN"]) / float(headers[0]["APTDIA"])
    advised, limit, difference = (
        dot_steps(size, focal_ratio, pipeline)
        for size in (ADVISED_DOT_PX, LARGEST_DOT_PX, LARGEST_DOT_DIFFERENCE_PX)
    )
    counts = count_stars(paths, get_configuration().get_siril_executable() or "")
    problems = []
    for path, header, count in zip(paths, headers, counts, strict=True):
        name = Path(path).name
        below = star_focus - float(header["FOCUSPOS"])
        exposure_s = float(header.get("EXPTIME", header.get("EXPOSURE", 0.0)))
        print(f"{name}: {count} stars, {exposure_s:g} s, {below:.0f} steps below the star's focus")
        if below > limit:
            problems.append(
                f"{name}: the focus is too low. The app may not match the stars to the star list. Move to "
                f"{star_focus - advised:.0f}."
            )
        elif below < advised - difference / 2:
            problems.append(f"{name}: the lines are sharper lower down. Move to {star_focus - advised:.0f}.")
        if count < MINIMUM_FRAME_STARS:
            longer = max(MINIMUM_FIELD_EXPOSURE_S, 2.0 * exposure_s)
            problems.append(
                f"{name}: {count} stars are too few to line the frames up; {MINIMUM_FRAME_STARS} are needed. "
                f"Expose {longer:g} seconds or more. If the target is one bright star, keep its spectrum "
                "below about 70% of full scale instead."
            )
        elif 0.0 < exposure_s < MINIMUM_FIELD_EXPOSURE_S:
            problems.append(
                f"{name}: expose a star field for {MINIMUM_FIELD_EXPOSURE_S:.0f} seconds or more. One bright "
                "star may need less."
            )
    positions = [float(header["FOCUSPOS"]) for header in headers]
    if np.ptp(positions) > difference:
        problems.append(
            f"The frames were taken at different focuser positions, {min(positions):.0f} to "
            f"{max(positions):.0f}. Do not stack them together."
        )
    temperatures = [float(header["FOCUSTEM"]) for header in headers if "FOCUSTEM" in header]
    if focus_temperature_c is not None:
        temperatures.append(focus_temperature_c)
    if temperatures and np.ptp(temperatures) >= refocus_after_degrees(focal_ratio, pipeline):
        problems.append(
            f"The temperature has changed by {np.ptp(temperatures):.1f} C, which moves the focus by about "
            f"{TYPICAL_STEPS_PER_DEGREE * np.ptp(temperatures):.0f} steps. Run the autofocus again."
        )
    return problems


def advised_positions(star_focus: float, offset: float) -> list[int]:
    """List the focuser positions of the advised sweep.

    Parameters
    ----------
    star_focus : `float`
        The star's best focus, from an autofocus run.
    offset : `float`
        The offset of `expected_offset`.

    Returns
    -------
    positions : `list` [`int`]
        The positions, in the order to take them.
    """
    shares = np.linspace(*ADVISED_RANGE, RECOMMENDED_POSITIONS)
    return [round(star_focus + share * offset) for share in shares]


def _find_patterns(intensity: np.ndarray, error: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Keep the lines of one star's spectra and line them up between frames.

    Parameters
    ----------
    intensity, error : `numpy.ndarray`
        The star's spectra, one row per frame.

    Returns
    -------
    patterns : `numpy.ndarray`
        The lines as a share of the smooth spectrum. A sample that any frame
        lacks is 0 in all of them.
    noise : `numpy.ndarray`
        The typical noise of each frame's pattern. Infinite without a spectrum.
    """
    has_spectrum = np.isfinite(intensity).any(axis=1)
    is_read = np.isfinite(intensity[has_spectrum]).all(axis=0)
    fine, coarse = (
        convolve(
            np.where(is_read, intensity, np.nan),
            Gaussian1DKernel(sigma).array[None, :],
            boundary="extend",
            preserve_nan=True,
        )
        for sigma in PATTERN_SIGMAS_PX
    )
    level = np.where(coarse > error, coarse, np.nan)
    noise = np.full(len(intensity), np.inf)
    for frame in np.flatnonzero(has_spectrum):
        # A frame whose light is mostly lost in the noise is not used.
        if np.isfinite(level[frame]).sum() > is_read.sum() / 2:
            noise[frame] = np.nanmedian(error[frame] / level[frame])
    patterns = np.where(np.isfinite(noise)[:, None], np.nan_to_num(fine / level - 1.0), 0.0)

    weights = 1.0 / np.square(noise)
    total = weights @ patterns
    samples = np.arange(patterns.shape[1])
    shifts = np.arange(-MAXIMUM_SHIFT_PX, MAXIMUM_SHIFT_PX + 0.01, 0.25)
    for row, weight in zip(patterns, weights, strict=True):
        moved = np.array([np.interp(samples + shift, samples, row) for shift in shifts])
        # The logarithm of the likelihood of each shift, from the other frames.
        others = (total - weight * row) / max(weights.sum(), 1e-300)
        match = weight * (moved @ others) - 0.5 * np.square(shifts / USUAL_SHIFT_PX)
        row[:] = moved[np.argmax(match)]
    return patterns, noise


def measure_strengths(sweep: Sweep, wavelength_angstrom: float) -> tuple[np.ndarray, np.ndarray, float]:
    """Measure how strong the lines near a wavelength are in every frame.

    Parameters
    ----------
    sweep : `Sweep`
        The spectra.
    wavelength_angstrom : `float`
        The wavelength.

    Returns
    -------
    strength, error : `numpy.ndarray`
        One value per frame, all stars combined. The mean is 1. The error of a
        frame that cannot be used is infinite.
    pattern_wavelength : `float`
        Where the measured lines lie, on average.

    Raises
    ------
    ProcessingError
        If no star shows lines.
    """
    measured = [_find_patterns(*spectra) for spectra in zip(sweep.intensity, sweep.error, strict=True)]
    patterns = np.array([pattern for pattern, _ in measured])
    noise = np.array([star_noise for _, star_noise in measured])
    # Keep the frames that half of the stars or more can use, and the stars
    # that all of these frames show.
    stars = np.isfinite(noise).sum(axis=1) >= MINIMUM_POSITIONS
    frames = np.isfinite(noise[stars]).sum(axis=0) >= max(stars.sum() / 2, 1)
    stars = np.isfinite(noise[:, frames]).all(axis=1)
    if np.unique(sweep.positions[frames]).size < MINIMUM_POSITIONS or not stars.any():
        raise ProcessingError(
            "No star has a usable spectrum at enough positions. "
            + " ".join(sweep.warnings or ["Use a brighter star or a longer exposure."])
        )
    # Each star counts by its own noise. What is left is how much noisier each
    # frame is than the others, such as behind a cloud.
    star_noise = np.median(noise[np.ix_(stars, frames)], axis=1)
    frame_noise = np.median(noise[np.ix_(stars, frames)] / star_noise[:, None], axis=0)
    in_window = np.abs(sweep.wavelength_angstrom - wavelength_angstrom) <= WINDOW_HALF_WIDTH_ANGSTROM
    lines = patterns[np.ix_(stars, frames, in_window)] / star_noise[:, None, None] / frame_noise[:, None]

    # Two frames agree by the product of their strengths. A frame is never
    # compared with itself, because its own noise would add to its strength.
    agreement = np.einsum("sfw,sgw->fg", lines, lines)
    np.fill_diagonal(agreement, 0.0)
    ratio = np.sqrt(max(agreement.sum(), 1.0)) / (1.0 / frame_noise).sum() / frame_noise
    for _ in range(10):
        ratio = 0.5 * (ratio + agreement @ ratio / (ratio @ ratio - np.square(ratio)))
    weights = 1.0 / np.square(frame_noise)
    mean = float(np.average(ratio * frame_noise, weights=weights))
    if not mean * np.sqrt(weights.sum()) > MINIMUM_SIGNIFICANCE:
        raise ProcessingError(
            "No star of this field has lines that stand out from the noise. Use a brighter star or a longer "
            "exposure. A star of type A, F, G, K or M works better than a hot O or B star."
        )
    power = np.square(np.einsum("f,sfw->sw", ratio, lines)).sum(axis=0)
    strength, error = np.ones(frames.size), np.full(frames.size, np.inf)
    strength[frames], error[frames] = ratio * frame_noise / mean, frame_noise / mean
    return strength, error, float(np.average(sweep.wavelength_angstrom[in_window], weights=power))


def fit_spectrum_focus(
    positions: np.ndarray, strength: np.ndarray, error: np.ndarray, half_width_steps: float
) -> SpectrumFocus:
    """Fit the curve of strength against position and find its top.

    Defocus widens a line in proportion to the distance from best focus, and a
    wider line is shallower. The curve is ``1 / (1 + x**2)``, with ``x`` the
    distance from the top in half-widths. Every top and width of a grid is
    tried, which also shows how well a top outside the sweep would fit.

    Parameters
    ----------
    positions, strength, error : `numpy.ndarray`
        The focuser position, strength and error of each frame.
    half_width_steps : `float`
        The expected half-width of the curve.

    Returns
    -------
    focus : `SpectrumFocus`
        The best position.

    Raises
    ------
    ProcessingError
        If the curve has no clear top inside the sweep.
    """
    margin = 2.0 * half_width_steps
    tops = np.arange(positions.min() - margin, positions.max() + margin, 2.0)
    stretch = np.linspace(-3.0, 3.0, 13)
    widths = half_width_steps * np.exp(CURVE_HALF_WIDTH_TOLERANCE * stretch)
    curves = 1.0 / (1.0 + np.square((positions - tops[:, None, None]) / widths[:, None]))

    def misfits(weights: np.ndarray) -> np.ndarray:
        """Give the chi-square of every top and width, at the best height.

        Returns
        -------
        chi_square : `numpy.ndarray`
            One row per top, one column per width.
        """
        overlap = np.maximum(curves @ (weights * strength), 0.0)
        explained = np.square(overlap) / np.maximum(np.square(curves) @ weights, 1e-300)
        return weights @ np.square(strength) - explained + np.square(stretch)

    weights = 1.0 / (np.square(error) + SEEING_SCATTER**2)
    used = np.unique(positions[weights > 0])
    left_out: list[float] = []
    for allowed in range(used.size // 5, -1, -1):
        misfit = misfits(weights)
        without_one = np.array([misfits(weights * (positions != position)) for position in used])
        gain = misfit.min() - without_one.min(axis=(1, 2))
        worst = int(np.argmax(gain))
        if not allowed or gain[worst] <= OUTLIER_RATIO * max(float(np.median(gain)), 1.0):
            break
        left_out.append(float(used[worst]))
        weights = weights * (positions != used[worst])
        used = np.delete(used, worst)
    if used.size < MINIMUM_POSITIONS:
        raise ProcessingError("Too few positions fit together. Repeat the sweep under a clear sky.")

    best_misfit = misfit.min(axis=1)
    top = float(tops[np.argmin(best_misfit)])
    step = float(np.ptp(used)) / (used.size - 1)
    level = np.average(strength, weights=weights)
    if weights @ np.square(strength - level) <= best_misfit.min():
        raise ProcessingError(
            "The strength of the lines does not change with the focuser position by more than the noise. Use "
            "a brighter star or a longer exposure, and cover the advised positions."
        )
    is_outside = (tops <= used[0] + 0.5 * step) | (tops >= used[-1] - 0.5 * step)
    scale = max(float(best_misfit.min()) / (used.size - 3), 1.0)
    if best_misfit[is_outside].min() - best_misfit.min() < MINIMUM_TOP_EVIDENCE * scale:
        is_low = tops[is_outside][np.argmin(best_misfit[is_outside])] < used.mean()
        side, end = ("below", used[0]) if is_low else ("above", used[-1])
        raise ProcessingError(
            f"The strength of the lines has no clear top inside the sweep ({used[0]:.0f} to {used[-1]:.0f}). "
            f"Add positions {side} {end:.0f}, {step:.0f} steps apart, or use a brighter star."
        )
    tops_without_one = tops[np.argmin(without_one.min(axis=2), axis=1)]
    spread = np.sqrt((used.size - 1) * np.var(tops_without_one))
    position_error = float(np.hypot(spread, CURVE_SHAPE_ERROR_STEPS))
    if position_error > MAXIMUM_ERROR_SHARE * half_width_steps:
        raise ProcessingError(
            f"The best focus is too uncertain: {top:.0f} +- {position_error:.0f} steps. Use a brighter star "
            f"or more light per position, and at least {RECOMMENDED_POSITIONS} positions."
        )
    width = float(widths[np.argmin(misfit[np.argmin(best_misfit)])])
    return SpectrumFocus(top, position_error, width, left_out)


def _star_light(image: AstrometricsImage) -> np.ndarray:
    """Keep the bright pixels of a frame, for finding its shift.

    Parameters
    ----------
    image : `AstrometricsImage`
        The frame.

    Returns
    -------
    light : `numpy.ndarray`
        The light above the sky, in units of the sky's noise. Faint pixels are
        0, and clipping keeps one bright star from deciding the shift.
    """
    _, sky, noise = sigma_clipped_stats(image.data[::4, ::4])
    return np.clip((image.data - sky) / noise - 5.0, 0.0, 50.0)


def _find_centers(light: np.ndarray, dots: np.ndarray) -> np.ndarray:
    """Find the centers of the star dots, sharp or blurred.

    Parameters
    ----------
    light : `numpy.ndarray`
        The light of `_star_light`.
    dots : `numpy.ndarray`
        The rough pixel positions, one ``(x, y)`` row per star.

    Returns
    -------
    centers : `numpy.ndarray`
        The centers. NaN for a dot outside the frame or lost in the noise.
    """
    centers = np.full(dots.shape, np.nan)
    is_inside = ((dots >= 0) & (dots < light.shape[::-1])).all(axis=1)
    if is_inside.any():
        centers[is_inside] = np.transpose(
            centroid_sources(light, *dots[is_inside].T, box_size=DOT_BOX_SIZE_PX, centroid_func=centroid_com)
        )
    return centers


def _read_header(image: AstrometricsImage) -> fits.Header:
    """Read a frame's header and check the cards this script needs.

    Parameters
    ----------
    image : `AstrometricsImage`
        The frame.

    Returns
    -------
    header : `astropy.io.fits.Header`
        The header.

    Raises
    ------
    ProcessingError
        If a header card is missing.
    """
    for card in ("FOCUSPOS", "FOCALLEN", "APTDIA"):
        if not image.header.get(card):
            raise ProcessingError(f"{image.path} has no {card} header card.")
    return image.header


def read_sweep(paths: list[str], pipeline: SpectroscopyPipeline, star_focus: float) -> Sweep:
    """Extract the spectra of the same stars from every frame.

    Parameters
    ----------
    paths : `list` [`str`]
        The frames' FITS files.
    pipeline : `SpectroscopyPipeline`
        The pipeline whose extractor reads the frames.
    star_focus : `float`
        The star's best focus. The stars are looked for in the frame nearest to
        it.

    Returns
    -------
    sweep : `Sweep`
        The spectra.

    Raises
    ------
    ProcessingError
        If a header card is missing, there are too few positions or no star is
        found.
    """
    images = [AstrometricsImage(path) for path in paths]
    positions = np.array([float(_read_header(image)["FOCUSPOS"]) for image in images])
    if np.unique(positions).size < MINIMUM_POSITIONS:
        raise ProcessingError(
            f"A focus sweep needs frames at {MINIMUM_POSITIONS} or more focuser positions; got "
            f"{np.unique(positions).size}. {RECOMMENDED_POSITIONS} are advised."
        )
    reference = images[int(np.argmin(np.abs(positions - star_focus)))]
    # The tilt of the spectra must be known first. Without it, bright pieces of
    # a spectrum are taken for stars.
    seeds = [(dot.x, dot.y) for dot in find_zero_order_seeds(reference, pipeline.config)]
    if seeds:
        pipeline.resolve_global_dispersion_angle(reference, seeds[:MAXIMUM_STARS])
    dots = [(dot.x, dot.y) for dot in build_zero_order_placements(reference, pipeline.config)]
    if not dots:
        raise ProcessingError("No star was found in the frame nearest to the star's focus.")

    config = pipeline.config
    distance = np.arange(0.5, np.hypot(*reference.data.shape))
    wavelength = 10.0 * np.asarray(
        calculate_wavelength(
            distance, config.grating_distance_mm, config.grating_lines_per_mm, config.camera.pixel_size_um
        )
    )
    is_read = (wavelength > SPECTRUM_RANGE_ANGSTROM[0]) & (wavelength < SPECTRUM_RANGE_ANGSTROM[1])
    distance, wavelength = distance[is_read], wavelength[is_read]
    saturation_adu = build_applied_camera_profile(config.camera.name).saturation_threshold_adu
    reference_light = _star_light(reference)
    bright_dots = _find_centers(reference_light, np.array(dots[:MAXIMUM_STARS]))
    spectra = np.full((2, min(len(dots), MAXIMUM_STARS), len(images), distance.size), np.nan)
    saturated = set()
    for frame, image in enumerate(images):
        height, width = image.data.shape
        light = _star_light(image)
        # The blurred spectra fool this first shift by a few pixels. The
        # centers of the dots then correct it.
        shift, _, _ = phase_cross_correlation(
            *(downscale_local_mean(picture, (4, 4)) for picture in (light, reference_light)),
            normalization=None,
        )
        move = 4.0 * shift[::-1]
        dot_errors = _find_centers(light, bright_dots + move) - bright_dots - move
        if np.isfinite(dot_errors).any():
            move += np.nanmedian(dot_errors, axis=0)
        places = [(x + move[0], y + move[1]) for x, y in dots]
        stars = {id(place): star for star, place in enumerate(places[:MAXIMUM_STARS])}
        inside = [place for place in places if 0 <= place[0] < width and 0 <= place[1] < height]
        targets = [place for place in inside if id(place) in stars]
        if not targets:
            continue
        # The pipeline blanks the samples under the dots of the other stars.
        results = pipeline.process_image(
            image, target_stars=targets, placed_star_positions=[(id(place), place) for place in inside]
        )
        along = pipeline.instrument.get_dispersion_vector()[::-1]
        for result in results:
            star = stars[id(result["star_source"])]
            start, end = (np.array(result["target_pos"])[::-1] + distance[edge] * along for edge in (0, -1))
            trail = profile_line(image.data, start, end, linewidth=9, reduce_func=np.max)
            if trail.max() >= saturation_adu:
                saturated.add(star)
                continue
            for kind, name in enumerate(("intensities", "intensity_errors")):
                values = np.asarray(result[name], dtype=float)
                spectra[kind, star, frame] = np.interp(
                    distance, result["sample_distances_px"], values, left=np.nan, right=np.nan
                )
    notes = []
    if saturated:
        notes.append(f"{len(saturated)} star(s) have saturated spectra. Take a shorter exposure.")
    temperature_range = np.ptp([float(image.header.get("FOCUSTEM", np.nan)) for image in images])
    drift = TYPICAL_STEPS_PER_DEGREE * float(temperature_range)
    if drift > CURVE_SHAPE_ERROR_STEPS:
        notes.append(
            f"The temperature changed by {temperature_range:.1f} C, which can move the focus by about "
            f"{drift:.0f} steps. Repeat the sweep when it is steady."
        )
    focal_ratio = float(reference.header["FOCALLEN"]) / float(reference.header["APTDIA"])
    names = [Path(path).name for path in paths]
    return Sweep(names, positions, focal_ratio, wavelength, *spectra, notes)


def find_spectrum_focus(
    sweep: Sweep,
    pipeline: SpectroscopyPipeline,
    star_focus: float,
    wavelength_angstrom: float = DEFAULT_WAVELENGTH_ANGSTROM,
) -> SpectrumFocus:
    """Find the best focus for spectra.

    Parameters
    ----------
    sweep : `Sweep`
        The spectra.
    pipeline : `SpectroscopyPipeline`
        The pipeline, whose settings describe the grating and the camera.
    star_focus : `float`
        The star's best focus, from an autofocus run.
    wavelength_angstrom : `float`, optional
        The wavelength the position is for.

    Returns
    -------
    focus : `SpectrumFocus`
        The best position.

    Raises
    ------
    ProcessingError
        If the sweep cannot support a position.
    """
    low, high = np.array(SPECTRUM_RANGE_ANGSTROM) + np.array([1.0, -1.0]) * WINDOW_HALF_WIDTH_ANGSTROM
    if not low <= wavelength_angstrom <= high:
        raise ProcessingError(
            f"The wavelength must lie between {low:.0f} and {high:.0f} A; got {wavelength_angstrom:.0f}."
        )
    strength, error, pattern_wavelength = measure_strengths(sweep, wavelength_angstrom)
    defocus_micrometers = CURVE_HALF_WIDTH_DOT_PX * pipeline.config.camera.pixel_size_um * sweep.focal_ratio
    half_width = defocus_micrometers / abs(FOCUS_MICROMETERS_PER_STEP)
    focus = fit_spectrum_focus(sweep.positions, strength, error, half_width)
    # The lines lie a little beside the wanted wavelength.
    expected = expected_offset(wavelength_angstrom, pipeline)
    position = focus.position + expected - expected_offset(pattern_wavelength, pipeline)
    tolerance = np.hypot(focus.position_error, COLOR_FOCUS_TOLERANCE_MICROMETERS / FOCUS_MICROMETERS_PER_STEP)
    if abs(position - star_focus - expected) > UNEXPECTED_OFFSET_SIGMA * tolerance:
        raise ProcessingError(
            "The offset from the star's focus is unexpected: the sweep points to "
            f"{position - star_focus:+.0f} steps, but the grating's geometry gives about {expected:+.0f}. "
            "Check the star's focus and the grating distance in the settings, and repeat the sweep with "
            "more light."
        )
    return SpectrumFocus(position, focus.position_error, focus.half_width_steps, focus.left_out_positions)


def format_report(
    sweep: Sweep,
    focus: SpectrumFocus,
    pipeline: SpectroscopyPipeline,
    star_focus: float,
    wavelength_angstrom: float,
) -> str:
    """Write the result as text.

    Parameters
    ----------
    sweep : `Sweep`
        The spectra.
    focus : `SpectrumFocus`
        The best position.
    pipeline : `SpectroscopyPipeline`
        The pipeline, whose settings describe the camera.
    star_focus : `float`
        The star's best focus.
    wavelength_angstrom : `float`
        The wavelength the position is for.

    Returns
    -------
    text : `str`
        The report, ready to print.
    """
    sharpest = focus.position - star_focus
    offset = max(sharpest, -dot_steps(ADVISED_DOT_PX, sweep.focal_ratio, pipeline))
    at_star, at_offset = (
        1.0 / (1.0 + ((place - sharpest) / focus.half_width_steps) ** 2) for place in (0.0, offset)
    )
    lines = [
        f"Sharpest lines at {wavelength_angstrom:.0f} A: "
        f"FOCUSPOS {focus.position:.0f} +- {focus.position_error:.0f}, "
        f"{sharpest:+.0f} steps from the star's focus",
        f"TAKE SPECTRA AT: FOCUSPOS {star_focus + offset:.0f}",
        f"OFFSET FROM STAR FOCUS: {offset:+.0f} steps",
        "  After any autofocus, move the focuser by this many steps before you take spectra.",
        f"  The lines become about {100.0 * (at_offset / at_star - 1.0):.0f}% deeper than at star focus.",
    ]
    if offset > sharpest:
        lines.append(
            "  This is less than the sharpest position. Lower down the stars are too blurred for the app to "
            "line the frames up safely."
        )
    lines += [f"WARNING: {warning}" for warning in sweep.warnings]
    for name, position in zip(sweep.names, sweep.positions, strict=True):
        if position in focus.left_out_positions:
            lines.append(f"WARNING: left out {name}: it does not fit the others (cloud, wind or bad seeing).")
    return "\n".join(lines)


def run_script(argv: list[str] | None = None) -> int:
    """Run the focus sweep from the command line.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments; taken from `sys.argv` when omitted.

    Returns
    -------
    exit_code : `int`
        0 when a best focus was found or the checked frames are good, 1
        otherwise.
    """
    parser = argparse.ArgumentParser(description="Find the focuser position that gives the sharpest spectra.")
    parser.add_argument(
        "frames", nargs="*", help="Spectral frames of one field at different FOCUSPOS values."
    )
    focus_group = parser.add_mutually_exclusive_group(required=True)
    focus_group.add_argument(
        "--advice", type=float, metavar="POSITION", help="Print the positions to take for this star focus."
    )
    focus_group.add_argument(
        "--star-focus", type=float, metavar="POSITION", help="The star's best focus from an autofocus run."
    )
    parser.add_argument(
        "--check", action="store_true", help="Check test frames instead of a sweep. Needs --star-focus."
    )
    parser.add_argument(
        "--focus-temperature",
        type=float,
        metavar="CELSIUS",
        help="With --check: the focuser's temperature when the autofocus ran.",
    )
    parser.add_argument(
        "--wavelength",
        type=float,
        default=DEFAULT_WAVELENGTH_ANGSTROM,
        help="The wavelength to focus for, in Angstroms: 4861 for H-beta (default), 6563 for H-alpha.",
    )
    arguments = parser.parse_args(argv)
    pipeline = SpectroscopyPipeline()
    star_focus = arguments.star_focus if arguments.advice is None else arguments.advice
    advice = advised_positions(star_focus, expected_offset(arguments.wavelength, pipeline))
    advice_text = f"Take these focuser positions in this order: {' '.join(map(str, advice))}"
    if arguments.advice is not None:
        telescopes = {telescope.name: telescope for telescope in get_configuration().get_telescopes()}
        telescope = telescopes.get(active_telescope_name(get_configuration()) or "")
        if telescope is not None and telescope.focal_ratio:
            print(describe_night(star_focus, telescope.focal_ratio, pipeline))
        else:
            print("The settings give no focal ratio for the telescope in use, so no position can be advised.")
        print(f"To measure the sharpest position yourself: {advice_text[0].lower()}{advice_text[1:]}")
        return 0
    try:
        if arguments.check:
            problems = check_frames(arguments.frames, pipeline, star_focus, arguments.focus_temperature)
            print(
                "\n".join(f"WARNING: {problem}" for problem in problems) or "The frames are good for spectra."
            )
            return int(bool(problems))
        sweep = read_sweep(arguments.frames, pipeline, star_focus)
        focus = find_spectrum_focus(sweep, pipeline, star_focus, arguments.wavelength)
    except AstrometricsError as error:
        print(
            f"The frames could not be checked: {error}"
            if arguments.check
            else f"No best focus: {error}\n{advice_text}"
        )
        return 1
    print(format_report(sweep, focus, pipeline, star_focus, arguments.wavelength))
    return 0


if __name__ == "__main__":
    sys.exit(run_script())
