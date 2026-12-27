"""Purpose: Give each point of a light curve a brightness that compares.

Description: The instrumental magnitude of a picture depends on that night's
sky, so it cannot be compared with another night's. Adding the picture's
catalog zero point gives a magnitude on the Gaia G scale. Where a point has
no zero point, the whole star is shown as the change from each night's own
middle value instead, and the app does not join the nights. Both of the app's
light curve plots draw these values.
"""

import math
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

import numpy as np

GAIA_G = "gaia_g"
"""The values are Gaia G magnitudes."""

NIGHT_CHANGE = "night_change"
"""The values are the change from each night's middle value, in magnitudes."""


def zero_points_of_frames(frames: Iterable[Any], gain_of: Callable[[Any], float | None]) -> dict[str, float]:
    """Give the zero point of each picture that has one, keyed by its file.

    Photometry keeps each picture's zero point on the Gaia G scale as its
    ``sensitivity_mag``, counted in electrons. The brightness here is counted
    in camera units, so the camera's electrons for each unit are taken out
    again.

    Parameters
    ----------
    frames : `~collections.abc.Iterable` [`FrameRecord`]
        The pictures of a target.
    gain_of : callable
        Gives a frame's electrons for each camera unit, or `None`.

    Returns
    -------
    zero_points : `dict` [`str`, `float`]
        By the end of the picture's path, such as
        ``"Telescope/Camera/file.fits"``.
    """
    found = {}
    for frame in frames:
        sensitivity = frame.quality.sensitivity_mag
        gain = None if sensitivity is None else gain_of(frame)
        if sensitivity is not None and gain is not None and gain > 0:
            found["/".join(Path(frame.path).parts[-3:])] = sensitivity - 2.5 * math.log10(gain)
    return found


def _zero_point(path: str, zero_points: Mapping[str, float]) -> float | None:
    """Find the zero point of one picture.

    Returns
    -------
    zero_point : `float` or `None`
        `None` when the picture has none.
    """
    parts = Path(path).parts
    keys = ("/".join(parts[-count:]) for count in (3, 2, 1))
    return next((zero_points[key] for key in keys if key in zero_points), None)


def brightness_values(
    light_curve: Any, zero_points: Mapping[str, float]
) -> tuple[list[float | None], str | None]:
    """Give the brightness of each point of a light curve.

    Parameters
    ----------
    light_curve : `astropy.timeseries.TimeSeries`
        With the columns ``mag``, ``frame_path``, ``session_id`` and
        ``saturated``.
    zero_points : `~collections.abc.Mapping`
        From `zero_points_of_frames`.

    Returns
    -------
    values : `list` [`float` or `None`]
        One for each point, `None` where the point has no magnitude.
    kind : `str` or `None`
        `GAIA_G` when every point with a magnitude has a zero point,
        `NIGHT_CHANGE` otherwise, `None` when no point has a magnitude.
    """
    column = light_curve["mag"]
    magnitudes = np.ma.filled(np.ma.asarray(getattr(column, "value", column), dtype=float), np.nan)
    measured = np.isfinite(magnitudes)
    if not measured.any():
        return [], None
    offsets = [_zero_point(str(path), zero_points) for path in light_curve["frame_path"]]
    if all(offset is not None for offset, has in zip(offsets, measured, strict=True) if has):
        values = magnitudes + np.array([np.nan if offset is None else offset for offset in offsets])
        kind = GAIA_G
    else:
        nights = np.asarray([str(night) for night in light_curve["session_id"]])
        saturated = np.asarray(light_curve["saturated"]).astype(bool)
        values = np.full(len(magnitudes), np.nan)
        for night in set(nights.tolist()):
            of_night = (nights == night) & measured
            # A saturated point reads too faint, so it does not set the middle.
            usual = of_night & ~saturated if (of_night & ~saturated).any() else of_night
            if of_night.any():
                values[of_night] = magnitudes[of_night] - np.median(magnitudes[usual])
        kind = NIGHT_CHANGE
    return [None if not np.isfinite(value) else float(value) for value in values], kind
