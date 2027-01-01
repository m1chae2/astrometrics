"""Purpose: Say how much starlight a picture has, compared with clear ones.

Description: Thin cloud leaves stars sharp and only dims them, so counting
stars misses it. `measure_star_light` pairs the stars of each frame with the
same stars in the other frames of its night and setting, and gives the share
of the light that the clearest frames show. The share allows for the normal
dimming at a lower altitude (extinction, the light the air takes away).

It reads only the kept raw measurement (star positions and fluxes), so no
file is read again. The live check and the stacker both use it, through
`frame_set_aside.judge_batch_in_full`.
"""

from collections import defaultdict
from collections.abc import Sequence
from typing import Any

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.quality import raw_frame_check

__all__ = ["CLOUD_STAR_LIGHT_FRACTION", "light_inputs", "measure_star_light"]

CLOUD_STAR_LIGHT_FRACTION = TunedParameter(
    name="stacking.cloud_star_light_fraction",
    default=0.67,
    unit="× clearest",
    description="Share of the clearest frames' starlight below which a frame is called clouded.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 2403", "M 27", "M 31", "M 52", "M 57", "NGC 7331", "M 1", "M 45", "M 81"),
)
"""A frame with less of the starlight than this is called clouded.

Read-only run of 2026-12-30 over about 1,850 frames of both cameras. In the
night of NGC 2403 of 2026-12-29 pictures 1 to 19, which were clear, held
0.76 to 1.0 of the starlight, and the clouded pictures 20 to 23 held 0.57,
0.39, 0.40 and 0.12. Of 947 frames of the monochrome camera that were in the
library, 6 were below the limit and none lay between it and 0.75; all 6
belong to a run of dimming frames of NGC 2403, M 27 or M 57. The colour
camera's unguided nights spread more evenly: about 4% of its frames were
below the limit.

By calculation, adding the 0.57 frame of NGC 2403 to the night's 18 clear
ones changes the signal-to-noise ratio of an equal-weight stack by +0.2%,
and by at most +0.8% with ideal weights. A frame with still less light makes
an equal-weight stack worse, so nothing of value is lost below the limit.
"""

EXTINCTION_PER_AIRMASS = TunedParameter(
    name="stacking.extinction_mag_per_airmass",
    default=0.2,
    unit="mag per airmass",
    description="Normal dimming of starlight for each airmass, allowed for before frames are compared.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.PUBLISHED_CONSTANT,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 31", "M 57", "NGC 7331", "NGC 1893", "NGC 4438"),
)
"""Magnitudes of light lost for each airmass in a clear sky.

Airmass is how much air the light crosses: 1 straight up, about 2 at 30
degrees altitude. A usual value for broad-band visible light at a moderately
high site is 0.15 to 0.25. Long sessions of the named targets fitted 0.12 to
0.22.
"""

CLEAREST_FRAMES = TunedParameter(
    name="stacking.star_light_clearest_frames",
    default=3,
    unit="frames",
    description="The clearest frames whose middle value is the full starlight of a night.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)
"""The full light is the middle one of the best three, so that a single
unusually bright frame does not make every other frame look dim. A star also
counts only when it was found in this many frames."""


def light_inputs(frame: Any) -> dict[str, Any]:
    """Take from a frame record what the comparison of light needs.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame.

    Returns
    -------
    inputs : `dict`
        ``airmass`` (from the file, else from the altitude, else `None`),
        ``offset`` and ``binning``, to be added to the frame's measurement.
    """
    pointing = frame.pointing
    airmass = pointing.airmass
    if airmass is None and pointing.altitude_deg and pointing.altitude_deg > 0:
        airmass = float(1.0 / np.sin(np.radians(pointing.altitude_deg)))
    return {"airmass": airmass, "offset": frame.capture.offset, "binning": frame.capture.binning}


def measure_star_light(measurements: Sequence[dict[str, Any]], minimum_frames: int) -> list[float | None]:
    """Give each frame's share of the starlight of the clearest frames.

    Frames are compared only with frames of the same offset, binning and
    frame size. The caller passes frames of one night, camera, optic, filter,
    exposure and gain.

    Parameters
    ----------
    measurements : `Sequence` [`dict`]
        One entry per frame: ``_stars`` (rows from `detect_stars`),
        ``star_count``, ``width_px``, ``height_px``, and optionally
        ``airmass``, ``offset`` and ``binning`` (see `light_inputs`).
    minimum_frames : `int`
        Fewest comparable frames before anything is said.

    Returns
    -------
    shares : `list` [`float` or `None`]
        One per frame, 1.0 for the light of the clearest frames. `None` when
        there are too few frames or too few shared stars to say.
    """
    shares: list[float | None] = [None] * len(measurements)
    groups: dict[tuple[Any, ...], list[int]] = defaultdict(list)
    for index, measurement in enumerate(measurements):
        if measurement.get("_stars") is None:
            continue
        setting = tuple(measurement.get(key) for key in ("offset", "binning", "width_px", "height_px"))
        groups[setting].append(index)
    for members in groups.values():
        for index, share in _shares_of_group([measurements[i] for i in members], minimum_frames):
            shares[members[index]] = share
    return shares


def _shares_of_group(group: list[dict[str, Any]], minimum_frames: int) -> list[tuple[int, float]]:
    """Compare the frames of one setting with each other.

    Each star's light is set against its own middle value over the night, so
    that frames sharing different stars can still be compared.

    Returns
    -------
    shares : `list` [`tuple` [`int`, `float`]]
        Position in `group` and share, for each frame that can be judged.
    """
    fewest_stars = resolve(raw_frame_check.POINTING_MINIMUM_VOTES).value
    stars = [np.asarray(measurement["_stars"], float) for measurement in group]
    # The fifth column is the flux.
    usable = [index for index, found in enumerate(stars) if len(found) >= fewest_stars and found.shape[1] > 4]
    if len(usable) < minimum_frames:
        return []
    # The frame with the middle star count: neither clouded nor smeared.
    reference = sorted(usable, key=lambda index: group[index]["star_count"])[len(usable) // 2]
    shape = (group[reference]["height_px"], group[reference]["width_px"])
    light = np.full((len(usable), len(stars[reference])), np.nan)
    for row, index in enumerate(usable):
        if index == reference:
            pairs = (np.arange(len(stars[reference])),) * 2
        else:
            pairs = raw_frame_check.match_stars(stars[reference], stars[index], shape)
        if pairs is not None:
            reference_rows, rows = pairs
            light[row, reference_rows] = np.log(stars[index][rows, 4] / stars[reference][reference_rows, 4])
    clearest = resolve(CLEAREST_FRAMES).value
    light = light[:, np.sum(~np.isnan(light), axis=0) >= clearest]
    if not light.shape[1]:
        return []
    light = light - np.nanmedian(light, axis=0)

    airmasses = [group[index].get("airmass") for index in usable]
    known = [airmass for airmass in airmasses if airmass is not None]
    usual_airmass = float(np.median(known)) if known else 0.0
    extinction = resolve(EXTINCTION_PER_AIRMASS).value
    levels: dict[int, float] = {}
    for row, index in enumerate(usable):
        found = light[row][~np.isnan(light[row])]
        if len(found) < fewest_stars:
            continue
        air = 0.0 if airmasses[row] is None else airmasses[row] - usual_airmass
        levels[index] = float(np.exp(np.median(found)) * 10 ** (0.4 * extinction * air))
    if len(levels) < minimum_frames:
        return []
    full = float(np.median(sorted(levels.values())[-clearest:]))
    return [(index, level / full) for index, level in levels.items()]
