"""Purpose: Name a frame and tell whether it is a spectroscopy frame.

Description: Two small rules about a frame record that both the models and the
pipelines need. `frame_subject_id` gives the id that the frame's quality rows
carry. `frame_is_spectral` says whether a frame's filter is the spectroscopy
grating, and `filter_is_spectral` says it for a filter's name. They live here,
below the models and the pipelines, so a model can use them without importing
a pipeline.
"""

import os
from collections.abc import Iterable
from typing import Any

from astrometricslib.foundation.enums import FilterType

__all__ = ["filter_is_spectral", "frame_is_spectral", "frame_subject_id", "mid_exposure_timestamp"]


def frame_subject_id(path: str, target_id: str) -> str:
    """Name a frame by its target and its place in the target's lights folder.

    The library keeps frames at ``<frames root>/lights/<target>/<telescope>/
    <camera>/<file>``. The id keeps what follows the target folder, so it does
    not change when the frames root moves to another mount.

    Parameters
    ----------
    path : `str`
        The frame's path.
    target_id : `str`
        The target's id.

    Returns
    -------
    subject_id : `str`
        ``"<target_id>/<path below the target's lights folder>"``. A path with
        no ``lights`` folder above a target folder gives the target id and the
        file name only, never the full path.
    """
    parts = os.path.normpath(path).split(os.sep)
    lights_positions = [
        index for index, part in enumerate(parts) if part.lower() == "lights" and index + 2 < len(parts)
    ]
    relative_parts = parts[lights_positions[-1] + 2 :] if lights_positions else parts[-1:]
    return "/".join([target_id, *relative_parts])


def frame_is_spectral(frame: Any) -> bool:
    """Decide whether a frame is a spectroscopy frame.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame record.

    Returns
    -------
    is_spectral : `bool`
        True if the frame is a spectroscopy frame.
    """
    return filter_is_spectral(frame.capture.filter)


def filter_is_spectral(frame_filter: Any) -> bool:
    """Decide whether a filter is the spectroscopy grating.

    A filter can show up as an already-normalized `FilterType`
    member, a bare string that skipped normalization, or the catalog
    value itself ("Star Analyzer 200") rather than the "SPEC" alias --
    checking all three keeps spectral frames recognized the same way
    everywhere they're classified, instead of each caller growing its
    own slightly different test.

    Parameters
    ----------
    frame_filter : `Any`
        The `FilterType`, or the filter's name or value as text.

    Returns
    -------
    is_spectral : `bool`
        True if the filter is the grating.
    """
    return (
        frame_filter == FilterType.SPEC
        or getattr(frame_filter, "name", None) == "SPEC"
        or str(frame_filter).upper() in ("SPEC", "STAR ANALYZER 200", "SPECTROSCOPY")
    )


def mid_exposure_timestamp(frames: Iterable[tuple[float | None, float | None]]) -> float | None:
    """Give the time a set of frames was taken, as one moment.

    Each frame counts at the middle of its exposure (its start time plus half
    its length), and a longer exposure counts for more.

    Parameters
    ----------
    frames : `Iterable` [`tuple`]
        (start time in Unix seconds, exposure in seconds) of each frame.

    Returns
    -------
    timestamp : `float` or `None`
        Unix seconds (UTC), or `None` when there are no frames or a frame's
        start time or exposure length is not known. A missing value is never
        guessed.
    """
    known = list(frames)
    if not known or any(start is None or not exposure or exposure <= 0 for start, exposure in known):
        return None
    total = sum(exposure for _, exposure in known)
    return sum((start + exposure / 2) * exposure for start, exposure in known) / total
