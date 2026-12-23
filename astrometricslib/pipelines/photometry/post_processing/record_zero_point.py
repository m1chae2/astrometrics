"""Put the sensitivity a photometry run found on the records of its frames.

The photometry analyzer finds a zero point for every frame it measures (see
`processing/catalog_zero_point.py`): the magnitude of a star that gives one
ADU per second. The frame's sensitivity is the same number counted in
electrons, so frames taken at different gains can be compared.
"""

import math
from collections.abc import Sequence

from astrometricslib.models.target import FrameRecord
from astrometricslib.pipelines.photometry.processing.catalog_zero_point import (
    CatalogBand,
    SessionZeroPoints,
)


def sensitivity_mag(zero_point_mag: float, gain_e_per_adu: float) -> float:
    """Turn a zero point counted in ADU into one counted in electrons.

    A star of magnitude ``m`` that gives ``f`` ADU per second gives
    ``gain * f`` electrons per second, so the magnitude of a star that gives
    one electron per second is the zero point plus ``2.5 log10(gain)``.

    Parameters
    ----------
    zero_point_mag : `float`
        The magnitude of a star that gives one ADU per second.
    gain_e_per_adu : `float`
        The camera's gain, in electrons per ADU. Above zero.

    Returns
    -------
    sensitivity : `float`
        The magnitude of a star that gives one electron per second.
    """
    return zero_point_mag + 2.5 * math.log10(gain_e_per_adu)


def keep_sensitivities(sessions: Sequence[SessionZeroPoints], frames: Sequence[FrameRecord]) -> None:
    """Put the sensitivity a run found on the records of its frames.

    Only frames whose zero point is tied to Gaia G are set. One whose zero
    point was not found, or whose camera gain is not known, has none.

    Parameters
    ----------
    sessions : `Sequence` [`SessionZeroPoints`]
        The zero points of each session, from the analyzer.
    frames : `Sequence` [`FrameRecord`]
        The target's frame records. They are changed in place.
    """
    record_of = {frame.path: frame for frame in frames}
    for session in sessions:
        if session.band is CatalogBand.SIMBAD_V:
            continue
        for measured in session.frames:
            record = record_of.get(measured.frame_path or "")
            if record is None:
                continue
            zero_point = measured.estimate.zero_point_mag
            if zero_point is None or session.gain_e_per_adu is None:
                record.quality.sensitivity_mag = None
            else:
                record.quality.sensitivity_mag = sensitivity_mag(zero_point, session.gain_e_per_adu)
