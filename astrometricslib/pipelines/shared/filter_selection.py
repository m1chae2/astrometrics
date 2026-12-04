"""Keeps a stack to the frames of one filter.

Frames shot through different filters (luminance, red, a grating) cannot be
stacked together: each filter gives its own picture of the sky. A target's
stacks are made per camera, optic and filter, so a stack's frames must all
share one filter. This module does for filters what `optic_selection` does
for optics:

- `frame_filter_name` gives the name a frame's FITS header records.
- `split_frames_by_filter` groups frames by that name.
- `ensure_single_filter` refuses to go on if the frames come from more than
  one filter.
"""

from collections.abc import Sequence
from typing import Any

from astrometricslib.foundation.errors import ConflictError, InvalidArgumentError

__all__ = ["ensure_single_filter", "frame_filter_name", "split_frames_by_filter"]


def frame_filter_name(frame: Any) -> str:
    """Give the filter name a frame's FITS header records.

    Parameters
    ----------
    frame : `Any`
        A frame record with a ``filter`` (a `FilterType` or text).

    Returns
    -------
    name : `str`
        Such as ``Luminance``, ``Star Analyzer 200`` or ``None`` (the name
        of no filter). Empty when the frame has no filter at all.
    """
    value = getattr(frame, "filter", None)
    if value is None:
        return ""
    return str(getattr(value, "value", value))


def split_frames_by_filter(frames: Sequence[Any]) -> dict[str, list[Any]]:
    """Group frames by their filter.

    Parameters
    ----------
    frames : `Sequence`
        Frame records, each with a ``filter``.

    Returns
    -------
    frames_by_filter : `dict` [`str`, `list`]
        The filter name mapped to its frames, in the order the filters first
        appear.
    """
    groups: dict[str, list[Any]] = {}
    for frame in frames:
        groups.setdefault(frame_filter_name(frame), []).append(frame)
    return groups


def describe_filters(frames_by_filter: dict[str, list[Any]]) -> str:
    """Write the filters and their frame counts as one line.

    Parameters
    ----------
    frames_by_filter : `dict` [`str`, `list`]
        What `split_frames_by_filter` returns.

    Returns
    -------
    description : `str`
        Such as ``Luminance (60 frames), Red (21 frames)``.
    """
    return ", ".join(
        f"{name or 'no filter'} ({len(group)} frames)" for name, group in frames_by_filter.items()
    )


def ensure_single_filter(frames: Sequence[Any], *, target_id: str | None = None) -> None:
    """Refuse to go on if the frames come from more than one filter.

    It is used next to `ensure_single_optic`, by the same callers and in the
    same way. Internal steps give no target name, so a mixed set is a
    `ConflictError`. The public ``stack`` call gives the target's name, and its
    caller chose the frames, so a mixed set is an `InvalidArgumentError`.

    Parameters
    ----------
    frames : `Sequence`
        The frames about to be stacked.
    target_id : `str`, optional
        The target the frames belong to. Given by the public ``stack`` call.

    Raises
    ------
    ConflictError
        If the frames come from more than one filter and no ``target_id`` is
        given. The message names each filter and its frame count.
    InvalidArgumentError
        If the frames come from more than one filter and ``target_id`` is
        given. The message names each filter and its frame count.
    """
    frames_by_filter = split_frames_by_filter(frames)
    if len(frames_by_filter) <= 1:
        return
    if target_id is None:
        raise ConflictError(
            "These frames were shot through more than one filter, and frames of different filters "
            f"cannot be stacked together: {describe_filters(frames_by_filter)}. "
            "Choose the frames of one filter."
        )
    raise InvalidArgumentError(
        f"The selected frames of {target_id!r} were shot through more than one filter: "
        f"{describe_filters(frames_by_filter)}. Frames of different filters are never stacked together. "
        "Choose the frames of one filter.",
        details={
            "target": target_id,
            "filters": {name: len(group) for name, group in frames_by_filter.items()},
        },
    )
