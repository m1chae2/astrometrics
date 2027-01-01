"""Sharpens the bright parts of an extended object in the stack preview.

The telescope, the air and the guiding spread every point of light over a few
pixels. Richardson-Lucy deconvolution can take part of that spread back, when
the shape of the spread (the point spread function, here the "star shape") is
known. It also raises the noise, so it is used only where the signal is strong.
The preview (see `stack_preview`) runs this step after the background removal
and the color calibration, on the linear data, before the stretch:

1. *Stars.* StarNet, through Siril, splits the picture into stars and the
   rest (the "starless" picture). Stars are never sharpened.
2. *Star shape.* Siril finds the stars of the picture and saves their common
   round shape. A color stack is handled on its brightness, the mean of its
   three channels, for this and every step below.
3. *Number of steps.* The noise that deconvolution adds depends on the star
   shape and on how the stack's noise is spread over neighboring pixels, not
   on how bright a pixel is, as long as the noise is small next to the pixel's
   value (then each step is linear in the noise). So it is measured once, on a
   square of the emptiest sky of the starless picture: Siril deconvolves the
   square with 1, 2, ... steps, and the noise of each result (from the
   differences of pixels a few columns apart, `measure_sky_background`) is
   divided by the noise before. The largest number of steps that stays within
   `SHARPEN_NOISE_GAIN_LIMIT` is used.
4. *Deconvolution.* Siril deconvolves the starless picture.
5. *Blend by signal.* The smoothed starless picture says how far each pixel's
   surroundings stand above the sky, in units of the sky's noise. Below the
   first number of `SHARPEN_BLEND_SIGNAL_SIGMAS` the sharpened picture is not
   used at all, so the sky stays exactly as it was. Above the second it is
   used in full, with a smooth rise between them.
6. *Put back.* Only the change, weighted by the blend, is added to the
   picture, so the stars are the ones it had before. For a color stack the
   change of the brightness is split over the channels in proportion to the
   local color, so the color stays as it was.

A star, a body of the solar system, a globular cluster and a target of an
unknown kind are never sharpened (`sharpening_category`): there is nothing but
stars in them, or a disk with other rules. For every other target, such as a
nebula, a galaxy or an open cluster that may hold a nebula, the measured
signal decides. The step is skipped, with the reason in the preview's record,
when there is too little signal, StarNet is not set up, there are too few good
stars for the star shape, or the stack's values are not on Siril's 0 to 1
scale. A step that cannot run never costs the picture: the preview is made
without it. The stack itself is never changed.
"""

import logging
import os
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy import ndimage

from astrometricslib._internal.drivers.fits_access import read_data, read_header, write_image
from astrometricslib._internal.drivers.siril.core.output_parsing import parse_star_shape
from astrometricslib._internal.drivers.siril.core.script_run import last_siril_output, run_siril_script
from astrometricslib._internal.drivers.siril.preview.sharpen import (
    STAR_SHAPE_NAME,
    build_deconvolution_script,
    build_star_shape_script,
)
from astrometricslib._internal.drivers.siril.preview.starnet import (
    STARLESS_NAME,
    build_starnet_script,
    collect_starnet_outputs,
    starnet_is_set_up,
)
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_abandonment import RunAbandonedError, raise_if_abandoned
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.image_scaling import measure_sky_background
from astrometricslib.pipelines.shared.quality.saturation import is_normalised_stack_scale
from astrometricslib.utilities.target_kind import CLUSTER_WITH_NEBULA_TYPE, target_kind_code
from astrometricslib.utilities.target_object_category import target_object_category

logger = logging.getLogger(__name__)

GLOBULAR_CLUSTER_CODES = frozenset({"GlC", "Gl?"})
"""SIMBAD's codes of a globular cluster and of a candidate for one."""

# Why a kind (`sharpening_category`) is left alone, for the preview's record.
# The glow of a globular cluster is the light of its stars, too close together
# to be told apart, so there is no nebula in it to sharpen.
_SKIPPED_CATEGORY_REASONS = {
    "globular_cluster": "the target is a globular cluster",
    "star": "the target is a star",
    "solar_system": "the target is a planet, the Moon, the Sun or a comet",
}

# How much the sharpening may raise the noise. Tried by hand on a copy of
# M 1 (2026-12-31): 4 Richardson-Lucy steps raised the noise of its starless
# sky 1.19 times and looked clean; 8 steps raised it 1.34 times and looked
# grainy; 15 steps, 1.54 times. The user approved "about 20 percent".
SHARPEN_NOISE_GAIN_LIMIT = TunedParameter(
    name="stacking.sharpen_noise_gain_limit",
    default=1.2,
    unit="ratio",
    description="Largest factor by which the sharpening may raise the sky noise.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 1",),
)

# The most Richardson-Lucy steps, however little the noise rises. Edges and
# the leftovers of removed stars start to ring as the steps add up, which the
# noise measurement does not see. On M 1 (2026-12-31) two stacks of 8 frames
# each, with no frame in common, were sharpened alike. Of the detail that each
# further step added, 88 percent (3rd), 84 percent (4th) and 79 percent (5th)
# showed up in both. The user chose 4.
SHARPEN_MAXIMUM_ITERATIONS = TunedParameter(
    name="stacking.sharpen_maximum_iterations",
    default=4,
    unit="steps",
    description="Most Richardson-Lucy steps the preview's sharpening takes.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 1",),
)

# How far the smoothed signal must stand above the sky, in units of the sky's
# pixel noise, for the sharpened picture to be used at all and in full. Below
# 6, a single pixel is not clearly signal, and the smoothed sky never gets
# near it. From the M 1 trial of 2026-12-31.
SHARPEN_BLEND_SIGNAL_SIGMAS = TunedParameter(
    name="stacking.sharpen_blend_signal_sigmas",
    default=(6.0, 30.0),
    unit="sigma",
    description="Smoothed signal above the sky where the sharpened picture starts and is used in full.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 1",),
)

# The width (the Gaussian's standard deviation) of the smoothing that says how
# strong the signal around a pixel is, as a multiple of the star width Siril
# measures in the same run. One star width evens out single noisy pixels and
# keeps the edges of a nebula's filaments. Design estimate.
_SHARPEN_SIGNAL_SMOOTHING = TunedParameter(
    name="stacking.sharpen_signal_smoothing",
    default=1.0,
    unit="× star width",
    description="Width of the smoothing that decides where the picture is sharpened.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
)

# The fewest stars the star shape may be built from. The same number as for
# the star width matching: a shape from fewer is moved about by single stars.
# M 1 gave 1,182. Design estimate.
SHARPEN_MINIMUM_STARS = TunedParameter(
    name="stacking.sharpen_minimum_stars",
    default=30,
    unit="stars",
    description="Fewest good stars for the star shape the preview is sharpened with.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)

# The fewest pixels' worth of blend weight for the step to run. Less than
# this, about a 22 by 22 pixel patch, has no structure a person could see
# change. Design estimate.
SHARPEN_MINIMUM_AREA_PIXELS = TunedParameter(
    name="stacking.sharpen_minimum_area_pixels",
    default=500,
    unit="pixels",
    description="Fewest pixels, counted with their blend weight, for the preview to be sharpened.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)

# The side of the square of empty sky that the noise rise is measured on. It
# holds about 260,000 pixels, plenty for a noise measurement, and Siril
# deconvolves it in seconds where a whole frame takes minutes.
_NOISE_SQUARE_PIXELS = 512

# The share of a square's pixels that must hold data (not blank borders) for
# the noise to be measured there.
_NOISE_SQUARE_DATA_SHARE = 0.99

# The longest StarNet and one deconvolution script may run, in seconds. On the
# M 1 stack (3004 x 3004 pixels) StarNet took 28 seconds on the GPU, and 4
# Richardson-Lucy steps took 20 seconds on 4 processors. Fifteen minutes
# leaves room for a much larger stack and for StarNet without a GPU.
STARNET_TIMEOUT_SECONDS = 900
DECONVOLUTION_TIMEOUT_SECONDS = 900


@dataclass(frozen=True)
class SharpenOutcome:
    """What the sharpening did, or why it did nothing.

    Attributes
    ----------
    applied : `bool`
        Whether the sharpened picture was written.
    reason : `str`
        Why not, or an empty string.
    failed : `bool`
        `True` when something that should have worked did not, so the caller
        stores a notice. A skip by the rules is not a failure.
    iterations : `int` or `None`
        The Richardson-Lucy steps taken.
    noise_gain : `float` or `None`
        The factor by which those steps raised the noise of the empty sky.
    star_count : `int` or `None`
        The stars the star shape was built from.
    star_width_pixels : `float` or `None`
        The stars' full width at half maximum, as Siril measured it.
    sharpened_area_pixels : `int` or `None`
        The pixels counted with their blend weight.
    """

    applied: bool
    reason: str = ""
    failed: bool = False
    iterations: int | None = None
    noise_gain: float | None = None
    star_count: int | None = None
    star_width_pixels: float | None = None
    sharpened_area_pixels: int | None = None

    def record(self) -> dict[str, Any]:
        """Give what goes into the preview's record.

        Returns
        -------
        record : `dict`
            ``ran`` and ``reason``, and the measurements that were made.
        """
        measured = {
            "iterations": self.iterations,
            "noise_gain": None if self.noise_gain is None else round(self.noise_gain, 3),
            "star_count": self.star_count,
            "star_width_pixels": self.star_width_pixels,
            "sharpened_area_pixels": self.sharpened_area_pixels,
        }
        return {"ran": self.applied, "reason": self.reason} | {
            name: value for name, value in measured.items() if value is not None
        }

    def step_sentence(self) -> str:
        """Give the sentence for the list of the preview's steps.

        Returns
        -------
        sentence : `str`
            Whether the step ran, with its numbers or the reason.
        """
        if not self.applied:
            return f"Sharpening not used ({self.reason})"
        return (
            f"Bright parts sharpened ({self.iterations} Richardson-Lucy steps, "
            f"sky noise gain {self.noise_gain:.2f})"
        )


def sharpening_category(target: Any) -> str | None:
    """Sort a target for the choice whether its picture is sharpened.

    The app's plain kind of the target decides, not SIMBAD's code alone:
    SIMBAD lists the Crescent Nebula NGC 6888 as the star that lights it.

    Parameters
    ----------
    target : `Target`
        The target.

    Returns
    -------
    category : `str` or `None`
        ``"globular_cluster"``, or the target's broad kind
        (`target_object_category`). `None` when the kind is not known.
    """
    code = target_kind_code(target)
    if code in GLOBULAR_CLUSTER_CODES:
        return "globular_cluster"
    if code == CLUSTER_WITH_NEBULA_TYPE:
        return "cluster"
    return target_object_category(code, target.id)


def sharpening_skip_reason(
    enabled: bool, chosen_for_this_run: bool | None, category: str | None
) -> str | None:
    """Say why a preview is not sharpened, before any pixel is read.

    Parameters
    ----------
    enabled : `bool`
        Whether sharpening is on for this run.
    chosen_for_this_run : `bool` or `None`
        The run's own choice, or `None` when the setting decides.
    category : `str` or `None`
        The target's kind (`sharpening_category`). `None` for a kind that is
        not known, a star field, or a spectrum.

    Returns
    -------
    reason : `str` or `None`
        Why the step is skipped, or `None` when the picture can be tried.
    """
    if not enabled:
        return "off for this run" if chosen_for_this_run is False else "the setting is off"
    if category is None:
        return "the target's kind is not known"
    return _SKIPPED_CATEGORY_REASONS.get(category)


def blend_weight(smoothed: np.ndarray, sky_level: float, noise: float) -> np.ndarray:
    """Work out how much of the sharpened picture each pixel takes.

    Parameters
    ----------
    smoothed : `numpy.ndarray`
        The starless picture, smoothed.
    sky_level : `float`
        The level of the empty sky.
    noise : `float`
        The pixel noise of the empty sky.

    Returns
    -------
    weight : `numpy.ndarray`
        0 where the signal is at most the first number of
        `SHARPEN_BLEND_SIGNAL_SIGMAS` noise widths above the sky, 1 where it
        is at least the second, and a smooth rise between them.
    """
    low, high = (float(value) for value in resolve(SHARPEN_BLEND_SIGNAL_SIGMAS).value)
    ramp = np.clip(((smoothed - sky_level) / noise - low) / (high - low), 0.0, 1.0)
    return (ramp * ramp * (3.0 - 2.0 * ramp)).astype(np.float32)


def emptiest_square(smoothed: np.ndarray, has_data: np.ndarray, side: int) -> tuple[slice, slice] | None:
    """Find the square of the picture with the darkest sky.

    Parameters
    ----------
    smoothed : `numpy.ndarray`
        The starless picture, smoothed.
    has_data : `numpy.ndarray`
        `True` where the picture holds data, not a blank border.
    side : `int`
        The square's side in pixels. A smaller picture is taken whole along
        that direction.

    Returns
    -------
    window : `tuple` [`slice`, `slice`] or `None`
        The rows and columns of the square with the lowest median among those
        that are nearly all data, on a grid of half a side. `None` when none
        is.
    """
    rows, columns = smoothed.shape
    height, width = min(side, rows), min(side, columns)
    best: tuple[float, tuple[slice, slice]] | None = None
    for row in sorted({*range(0, rows - height + 1, max(1, height // 2)), rows - height}):
        for column in sorted({*range(0, columns - width + 1, max(1, width // 2)), columns - width}):
            window = (slice(row, row + height), slice(column, column + width))
            if has_data[window].mean() < _NOISE_SQUARE_DATA_SHARE:
                continue
            level = float(np.median(smoothed[window]))
            if best is None or level < best[0]:
                best = (level, window)
    return None if best is None else best[1]


def choose_iterations(noise_gains: list[float], limit: float) -> int:
    """Choose how many Richardson-Lucy steps the noise allows.

    Parameters
    ----------
    noise_gains : `list` [`float`]
        The factor by which 1, 2, ... steps raise the noise, in that order.
    limit : `float`
        The largest factor allowed.

    Returns
    -------
    steps : `int`
        The number of steps before the first one that goes over the limit;
        0 when the first step already does.
    """
    steps = 0
    for gain in noise_gains:
        if not gain <= limit:
            break
        steps += 1
    return steps


def add_detail_in_local_color(data: np.ndarray, detail: np.ndarray, smoothing_pixels: float) -> np.ndarray:
    """Add a change of brightness to a color picture without changing colors.

    Each channel gets the change in proportion to its share of the local
    light above the sky. The three shares average 1, so the brightness gets
    the whole change.

    Parameters
    ----------
    data : `numpy.ndarray`
        The linear color picture, channels first.
    detail : `numpy.ndarray`
        The change of the brightness (the mean of the channels), 2-D.
    smoothing_pixels : `float`
        The width of the smoothing that reads the local color.

    Returns
    -------
    result : `numpy.ndarray`
        The changed picture. Where `detail` is zero it equals `data`.
    """
    above = []
    for channel in data:
        sky = measure_sky_background(channel)
        level = sky[0] if sky is not None else float(np.nanmedian(channel))
        above.append(
            ndimage.gaussian_filter(np.where(np.isfinite(channel), channel - level, 0.0), smoothing_pixels)
        )
    shares = np.clip(np.stack(above), 0.0, None)
    mean = shares.mean(axis=0)
    shares = np.divide(shares, mean, out=np.ones_like(shares), where=mean > 0.0)
    return data + detail * shares


def _run_siril(folder: str, commands: list[str], siril_executable: str, timeout_seconds: float) -> bool:
    """Run one Siril script of the sharpening, unless the job was cancelled.

    Returns
    -------
    succeeded : `bool`
        Whether Siril exited without an error.
    """
    raise_if_abandoned()
    succeeded = run_siril_script(folder, commands, siril_executable, timeout_seconds)
    raise_if_abandoned()
    return succeeded


def _read_result(folder: str, name: str, shape: tuple[int, ...]) -> np.ndarray | None:
    """Read a picture Siril saved, if it is there and the size is right.

    Returns
    -------
    data : `numpy.ndarray` or `None`
        The pixels as 32-bit floats, or `None`.
    """
    path = os.path.join(folder, name)
    if not os.path.isfile(path):
        return None
    data = read_data(path)
    if data is None or data.shape != shape:
        return None
    return np.asarray(data, dtype=np.float32)


def _noise_gains(folder: str, square: np.ndarray, siril_executable: str) -> list[float] | None:
    """Measure how much 1, 2, ... Richardson-Lucy steps raise the noise.

    Parameters
    ----------
    folder : `str`
        The folder with the star shape.
    square : `numpy.ndarray`
        The square of empty sky, as Siril reads it.
    siril_executable : `str`
        The command that starts Siril.

    Returns
    -------
    gains : `list` [`float`] or `None`
        One factor per number of steps up to `SHARPEN_MAXIMUM_ITERATIONS`, or
        `None` when the noise or a result could not be had.
    """
    before = measure_sky_background(square)
    if before is None:
        return None
    write_image(os.path.join(folder, "sky.fits"), square)
    most = int(resolve(SHARPEN_MAXIMUM_ITERATIONS).value)
    outputs = [(steps, f"sky_{steps}") for steps in range(1, most + 1)]
    script = build_deconvolution_script("sky.fits", outputs)
    if not _run_siril(folder, script, siril_executable, DECONVOLUTION_TIMEOUT_SECONDS):
        return None
    gains = []
    for _, stem in outputs:
        result = _read_result(folder, f"{stem}.fits", square.shape)
        after = None if result is None else measure_sky_background(result)
        if after is None:
            return None
        gains.append(after[1] / before[1])
    return gains


def _sharpen(input_path: str, output_path: str, folder: str, siril_executable: str) -> SharpenOutcome:
    """Do the steps of `sharpen_bright_parts`.

    Returns
    -------
    outcome : `SharpenOutcome`
        What was done.
    """
    if not starnet_is_set_up(siril_executable):
        return SharpenOutcome(False, "StarNet is not set up in Siril")
    header = read_header(input_path)
    data = read_data(input_path)
    if data is None or not (data.ndim == 2 or (data.ndim == 3 and data.shape[0] == 3)):
        return SharpenOutcome(False, "the stack is not a one-channel or three-channel picture")
    data = np.asarray(data, dtype=np.float32)
    brightness = data if data.ndim == 2 else data.mean(axis=0)
    sky = measure_sky_background(brightness)
    if sky is None:
        return SharpenOutcome(False, "the sky could not be measured")
    if not is_normalised_stack_scale(header) or sky[0] > 1.0:
        return SharpenOutcome(False, "the stack's values are not on Siril's 0 to 1 scale")

    # Siril and StarNet work on values from 0 to 1: a negative value is lifted
    # and a bright star above 1 is scaled down, and both are undone below.
    filled = np.where(np.isfinite(brightness), brightness, np.float32(sky[0]))
    pedestal = max(0.0, -float(filled.min()))
    scale = max(1.0, float(filled.max()) + pedestal)
    os.makedirs(folder, exist_ok=True)
    write_image(os.path.join(folder, "linear.fits"), ((filled + pedestal) / scale).astype(np.float32))

    succeeded = _run_siril(
        folder, build_star_shape_script("linear.fits"), siril_executable, DECONVOLUTION_TIMEOUT_SECONDS
    )
    star_count, star_width = parse_star_shape(last_siril_output())
    fewest = int(resolve(SHARPEN_MINIMUM_STARS).value)
    if star_count is not None and star_count < fewest:
        return SharpenOutcome(
            False,
            f"too few good stars for the star shape: {star_count}, at least {fewest} are needed",
            star_count=star_count,
        )
    if not succeeded or star_width is None or not os.path.isfile(os.path.join(folder, STAR_SHAPE_NAME)):
        return SharpenOutcome(False, "Siril could not measure the star shape", failed=True)

    split = _run_siril(
        folder,
        build_starnet_script("linear.fits", stretch=True),
        siril_executable,
        STARNET_TIMEOUT_SECONDS,
    )
    starless_scaled = None
    if split and collect_starnet_outputs(folder):
        starless_scaled = _read_result(folder, STARLESS_NAME, brightness.shape)
    if starless_scaled is None:
        return SharpenOutcome(False, "StarNet gave no starless picture", failed=True)

    starless = starless_scaled * scale - pedestal
    starless_sky = measure_sky_background(starless)
    if starless_sky is None:
        return SharpenOutcome(False, "the sky could not be measured")
    smoothing_pixels = float(resolve(_SHARPEN_SIGNAL_SMOOTHING).value) * star_width
    smoothed = ndimage.gaussian_filter(starless, smoothing_pixels)
    # A blank border is exactly zero.
    has_data = np.isfinite(brightness) & brightness.astype(bool)
    weight = blend_weight(smoothed, *starless_sky)
    weight[~has_data] = 0.0
    area = round(float(weight.sum()))
    measured: dict[str, Any] = {
        "star_count": star_count,
        "star_width_pixels": star_width,
        "sharpened_area_pixels": area,
    }
    if area < resolve(SHARPEN_MINIMUM_AREA_PIXELS).value:
        return SharpenOutcome(
            False, "too little signal: hardly anything stands clearly above the sky", **measured
        )

    window = emptiest_square(smoothed, has_data, _NOISE_SQUARE_PIXELS)
    if window is None:
        return SharpenOutcome(False, "there is no empty sky to measure the noise on", **measured)
    gains = _noise_gains(folder, starless_scaled[window], siril_executable)
    if gains is None:
        return SharpenOutcome(False, "Siril could not measure the noise it adds", failed=True, **measured)
    limit = float(resolve(SHARPEN_NOISE_GAIN_LIMIT).value)
    iterations = choose_iterations(gains, limit)
    if iterations == 0:
        return SharpenOutcome(
            False,
            f"even one step would raise the sky noise {gains[0]:.2f} times, more than {limit:.2f}",
            **measured,
        )

    deconvolved = _run_siril(
        folder,
        build_deconvolution_script(STARLESS_NAME, [(iterations, "sharpened_starless")]),
        siril_executable,
        DECONVOLUTION_TIMEOUT_SECONDS,
    )
    sharp = _read_result(folder, "sharpened_starless.fits", brightness.shape) if deconvolved else None
    if sharp is None:
        return SharpenOutcome(False, "the deconvolution did not finish", failed=True, **measured)

    # Only the change is added, so the stars stay as they were, and a pixel
    # with no weight keeps its exact value.
    detail = np.nan_to_num((sharp - starless_scaled) * np.float32(scale), posinf=0.0, neginf=0.0) * weight
    result = data + detail if data.ndim == 2 else add_detail_in_local_color(data, detail, smoothing_pixels)
    write_image(output_path, result.astype(np.float32), header)
    return SharpenOutcome(True, iterations=iterations, noise_gain=gains[iterations - 1], **measured)


def sharpen_bright_parts(
    input_path: str, output_path: str, work_folder: str, siril_executable: str
) -> SharpenOutcome:
    """Sharpen the bright parts of a linear picture and save the result.

    Parameters
    ----------
    input_path : `str`
        The linear picture, after the background removal and the color
        calibration, one channel or three (channels first). It is not
        changed.
    output_path : `str`
        Where to write the sharpened picture, with the input's header. Nothing
        is written when the step does not apply.
    work_folder : `str`
        A scratch folder for StarNet's and Siril's files.
    siril_executable : `str`
        The command that starts Siril.

    Returns
    -------
    outcome : `SharpenOutcome`
        Whether the picture was written, with the measurements, or why not.
        No error is raised: the preview is made without the step.

    Raises
    ------
    RunAbandonedError
        If the job was cancelled.
    """
    try:
        return _sharpen(input_path, output_path, work_folder, siril_executable)
    except RunAbandonedError:
        raise
    except Exception as error:  # the picture is made without the step
        logger.exception("The preview could not be sharpened")
        return SharpenOutcome(False, f"it could not run ({error})", failed=True)
