"""Purpose: Take the dark signal and the flat field out of a raw frame.

Description: A raw pixel is ``raw = D + f * L``. ``L`` is the light that
reached the telescope, ``f`` is the share of it that the optics and the sensor
pass at that place, and ``D`` is the dark signal, which includes the camera's
bias level. `calibrate_pixels` gives back ``L = (raw - D) / f`` with the
arithmetic of Siril's ``calibrate`` command, on the master frames Siril
builds for stacking:

* ``D`` is the master dark, or the master bias when no dark fits, or the
  camera profile's bias level when neither does.
* ``f`` is the master flat divided by the mean of its middle third (across
  and down). On a color sensor the red and blue pixels of the flat are first
  scaled to the level of the green ones. A flat pixel that is not above zero
  gives a calibrated pixel of zero.

Negative values are kept. One calibrated ADU at a place stands for
``gain * f`` electrons, so a star's flux error uses that local gain (see
`frame_photometry.aperture_flux_error_adu`). Saturation and linearity are
judged on the raw pixels.

The dark current's noise is taken from how far the master dark's level sits
above the bias level. It is zero without a bias master or a profile bias
level, and near zero for a camera that takes its own dark level out, as the
Nikon D5300 does. On that camera's warm darks the missing noise made a faint
star's error on a dark sky about 10% too small at 30 s and 23% at 300 s;
under a bright sky it matters less.
"""

import functools
from dataclasses import dataclass

import numpy as np

from astrometricslib._internal.drivers.fits_access import read_data

__all__ = [
    "CalibratedFrame",
    "FrameCalibration",
    "calibrate_pixels",
    "clear_calibration_cache",
]

# Siril writes its 32-bit floating-point masters as the ADU divided by this.
_SIRIL_FULL_SCALE_ADU = 65535.0

# The dark current is the typical value of every 4th pixel each way, which
# is plenty for a median and 16 times quicker.
_DARK_CURRENT_PIXEL_STEP = 4


@dataclass(frozen=True)
class FrameCalibration:
    """Name what calibrates one frame.

    Attributes
    ----------
    dark_path, bias_path, flat_path : `str` or `None`
        The master files. `None` where none applies.
    bias_level_adu : `float` or `None`
        The camera profile's bias level at the frame's setting, used when
        there is neither a dark nor a bias master.
    bayer_pattern : `str` or `None`
        The color pattern of the sensor, such as ``"RGGB"``. `None` for a
        monochrome camera.
    """

    dark_path: str | None = None
    bias_path: str | None = None
    flat_path: str | None = None
    bias_level_adu: float | None = None
    bayer_pattern: str | None = None


@dataclass(frozen=True, eq=False)
class CalibratedFrame:
    """One frame with its calibration taken out.

    Attributes
    ----------
    pixels : `numpy.ndarray`
        The calibrated pixels, in ADU.
    flat : `numpy.ndarray` or `None`
        The share of light passed at each pixel, about 1 in the middle, or
        `None` when no flat was applied.
    dark_current_adu : `float`
        The dark signal above the bias level, in ADU per pixel over the
        exposure.
    """

    pixels: np.ndarray
    flat: np.ndarray | None
    dark_current_adu: float


def _read_master_adu(path: str) -> np.ndarray:
    """Read a master frame in ADU.

    Returns
    -------
    master : `numpy.ndarray`
        The pixels as 32-bit floats, in ADU.
    """
    data = np.asarray(read_data(path, first_hdu_only=True))
    if np.issubdtype(data.dtype, np.floating):
        return data.astype(np.float32) * np.float32(_SIRIL_FULL_SCALE_ADU)
    return data.astype(np.float32)


def _normalized_flat(flat: np.ndarray, bayer_pattern: str | None) -> np.ndarray:
    """Scale a master flat the way Siril's ``calibrate`` uses it.

    Parameters
    ----------
    flat : `numpy.ndarray`
        The master flat. It is changed in place.
    bayer_pattern : `str` or `None`
        The color pattern of the sensor.

    Returns
    -------
    flat : `numpy.ndarray`
        The share of light passed, 1 as the mean of the middle third. A pixel
        that was not above zero is infinite, so dividing by it gives zero.
    """
    height, width = flat.shape
    top, left = height // 3, width // 3
    middle = flat[top : 2 * top, left : 2 * left]
    if bayer_pattern is not None and len(bayer_pattern) == 4:
        # The four places of the color pattern, each with its mean level in
        # the middle third.
        places = {}
        for index, color in enumerate(bayer_pattern.upper()):
            row, column = divmod(index, 2)
            level = middle[(row - top) % 2 :: 2, (column - left) % 2 :: 2].mean(dtype=np.float64)
            places[row, column] = (color, float(level))
        greens = [level for color, level in places.values() if color == "G"]
        if greens and all(level > 0.0 for _, level in places.values()):
            green = float(np.mean(greens))
            for (row, column), (color, level) in places.items():
                if color != "G":
                    flat[row::2, column::2] *= np.float32(green / level)
    level = float(middle.mean(dtype=np.float64))
    if not level > 0.0:
        return np.ones_like(flat)
    flat /= np.float32(level)
    flat[~(flat > 0.0)] = np.inf
    return flat


# One calibration is kept per process: on a 24 megapixel camera it takes
# about 200 MB, and a night's frames share it one batch after the other.
@functools.lru_cache(maxsize=1)
def _read_planes(
    calibration: FrameCalibration,
) -> tuple[np.ndarray | float, np.ndarray | None, float]:
    """Read what one calibration takes out of a frame.

    The answer is kept, so a process reads a master once for all the frames
    that share it.

    Returns
    -------
    dark_signal : `numpy.ndarray` or `float`
        What is subtracted from each pixel, in ADU.
    flat : `numpy.ndarray` or `None`
        What each pixel is divided by.
    dark_current_adu : `float`
        The dark signal above the bias level.
    """
    dark = None if calibration.dark_path is None else _read_master_adu(calibration.dark_path)
    bias = None if calibration.bias_path is None else _read_master_adu(calibration.bias_path)
    dark_current_adu = 0.0
    if dark is not None:
        level = bias if bias is not None else calibration.bias_level_adu
        if level is not None:
            step = _DARK_CURRENT_PIXEL_STEP
            above = dark[::step, ::step] - (level[::step, ::step] if bias is not None else level)
            dark_current_adu = max(float(np.median(above)), 0.0)
        signal: np.ndarray | float = dark
    elif bias is not None:
        signal = bias
    else:
        signal = calibration.bias_level_adu or 0.0
    flat = None
    if calibration.flat_path is not None:
        flat = _normalized_flat(_read_master_adu(calibration.flat_path), calibration.bayer_pattern)
    return signal, flat, dark_current_adu


def clear_calibration_cache() -> None:
    """Drop the master frames this process holds."""
    _read_planes.cache_clear()


def calibrate_pixels(
    raw: np.ndarray, calibration: FrameCalibration | None, dtype: type[np.floating] = np.float64
) -> CalibratedFrame:
    """Take the dark signal and the flat field out of one raw frame.

    Every pass of a photometry run, on the CPU and on the card, gets its
    pixels here.

    Parameters
    ----------
    raw : `numpy.ndarray`
        The raw frame, shape ``(ny, nx)``, in ADU. It is not changed.
    calibration : `FrameCalibration` or `None`
        What calibrates the frame. `None` leaves the pixels as they are.
    dtype : `type`, optional
        The type of the calibrated pixels.

    Returns
    -------
    frame : `CalibratedFrame`
        The calibrated pixels, the flat that was applied and the dark current.
    """
    pixels = np.array(raw, dtype=dtype)
    if calibration is None:
        return CalibratedFrame(pixels, None, 0.0)
    signal, flat, dark_current_adu = _read_planes(calibration)
    pixels -= signal
    if flat is not None:
        pixels /= flat
    return CalibratedFrame(pixels, flat, dark_current_adu)
