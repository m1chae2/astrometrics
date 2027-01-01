"""Purpose: Process a target's Luminance before its spectra.

Description: Spectroscopy takes the star positions from a solved Luminance
stack of the same camera and optic when there is one. So spectra wait for the
Luminance: the Luminance is stacked and solved first, then the spectra are
stacked and measured. This module holds the rules and the words of that order:
which frames are which, and what to tell the user when the Luminance could not
give the positions. It reads only; the jobs are in `image_processing_service`.
"""

import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from astrometricslib import FilterType, FrameRecord, Target
from backend.services.data.stack_kinds import is_spectrum, stack_setup
from backend.services.data.target_camera_index import camera_identity

__all__ = [
    "AFTER_THE_LUMINANCE",
    "BEFORE_THE_SPECTRA",
    "CANCELLED_BEFORE_IT",
    "Equipment",
    "frames_equipment",
    "imaging_stacks",
    "is_solved",
    "spectra_outcome",
    "split_by_kind",
]

AFTER_THE_LUMINANCE = "after the Luminance stack"
"""The job list's words for a job of spectra that waits for the Luminance."""

BEFORE_THE_SPECTRA = "before the spectra"
"""The job list's words for a Luminance job that the spectra wait for."""

CANCELLED_BEFORE_IT = "Not started: the Luminance stack before it was cancelled."
"""Why spectra are not stacked when their Luminance job was cancelled."""

#: A camera with no filter wheel records no filter; such frames are its
#: Luminance.
_LUMINANCE_FILTERS = (FilterType.L, FilterType.NONE)


@dataclass(frozen=True)
class Equipment:
    """The camera and optic of frames or of a stack.

    Attributes
    ----------
    camera : `str`
        The camera's identity (`camera_identity`), or empty when not known.
    focal_length_mm : `int` or `None`
        The optic's focal length in whole millimeters, or `None`.
    """

    camera: str
    focal_length_mm: int | None

    def fits(self, other: Equipment) -> bool:
        """Say whether two can share one set of star positions.

        Parameters
        ----------
        other : `Equipment`
            The other camera and optic.

        Returns
        -------
        fits : `bool`
            `False` only when a known camera or a known focal length differs.
        """
        cameras_differ = bool(self.camera and other.camera) and self.camera != other.camera
        optics_differ = (
            self.focal_length_mm is not None
            and other.focal_length_mm is not None
            and self.focal_length_mm != other.focal_length_mm
        )
        return not (cameras_differ or optics_differ)


def frames_equipment(frames: Sequence[FrameRecord]) -> Equipment:
    """Give the camera and optic of frames that share one.

    Parameters
    ----------
    frames : `Sequence` [`FrameRecord`]
        Frames of one camera and one optic.

    Returns
    -------
    equipment : `Equipment`
        The first camera and focal length the frames record.
    """
    camera = next((camera_identity(f.capture.camera) for f in frames if f.capture.camera), "")
    focal = next((f.capture.focal_length_mm for f in frames if f.capture.focal_length_mm), None)
    return Equipment(camera, None if focal is None else round(float(focal)))


def split_by_kind(frames: Sequence[FrameRecord]) -> tuple[list[FrameRecord], list[FrameRecord]]:
    """Split frames into image frames and spectral frames.

    Parameters
    ----------
    frames : `Sequence` [`FrameRecord`]
        The frames.

    Returns
    -------
    imaging, spectral : `tuple` [`list`, `list`]
        Each kind, in the order given.
    """
    return (
        [frame for frame in frames if not frame.is_spectral],
        [frame for frame in frames if frame.is_spectral],
    )


def _stack_equipment(stack: Any, configurations: Sequence[Any]) -> Equipment:
    """Give the camera and optic a stack was made with.

    Returns
    -------
    equipment : `Equipment`
        Unknown parts for a stack that names no stored setup.
    """
    setup = stack_setup(stack, configurations)
    focal = setup.focal_length_mm
    return Equipment(
        camera_identity(setup.camera) if setup.camera else "",
        None if focal is None else round(float(focal)),
    )


def _has_file(stack: Any) -> bool:
    """Say whether a stack's file is on disk.

    Returns
    -------
    has_file : `bool`
        `True` when it is.
    """
    return bool(stack.stacked_image) and os.path.isfile(stack.stacked_image)


def _made(stack: Any) -> float:
    """Give when a stack was made, for sorting.

    Returns
    -------
    seconds : `float`
        Unix seconds, or minus infinity when it is not known.
    """
    return float("-inf") if stack.created_at is None else stack.created_at.timestamp()


def imaging_stacks(target: Target, equipment: Equipment, configurations: Sequence[Any]) -> list[Any]:
    """List the image stacks that could give spectra their star positions.

    Parameters
    ----------
    target : `Target`
        The target.
    equipment : `Equipment`
        The camera and optic of the spectra.
    configurations : `Sequence` [`ObservatoryConfiguration`]
        The stored configurations, which name each stack's equipment.

    Returns
    -------
    stacks : `list` [`Stack`]
        The stacks of that camera and optic whose files exist: Luminance
        before color filters, and the newest first.
    """
    found = [
        stack
        for stack in target.stacks
        if _has_file(stack)
        and not is_spectrum(stack, configurations)
        and _stack_equipment(stack, configurations).fits(equipment)
    ]
    return sorted(found, key=lambda s: (s.filter in (None, *_LUMINANCE_FILTERS), _made(s)), reverse=True)


def is_solved(stack: Any) -> bool:
    """Say whether a stack has the star positions spectroscopy reads.

    Parameters
    ----------
    stack : `Stack`
        An image stack.

    Returns
    -------
    solved : `bool`
        `True` when astrometry solved it and saved its detected stars.
    """
    return stack.wcs is not None and len(stack.detections) > 0


def spectra_outcome(
    *, luminance_made: bool, luminance_solved: bool, earlier_solved: bool, measured: bool
) -> str | None:
    """Say what the user must know about spectra that were just processed.

    Parameters
    ----------
    luminance_made : `bool`
        Whether the Luminance stack before them was made.
    luminance_solved : `bool`
        Whether that stack was plate solved.
    earlier_solved : `bool`
        Whether an earlier solved Luminance stack is there to borrow from.
    measured : `bool`
        Whether the spectra were measured.

    Returns
    -------
    sentence : `str` or `None`
        `None` when the spectra were measured with the positions of the new
        Luminance stack.
    """
    if luminance_made and luminance_solved:
        return None if measured else "The spectra were stacked but not measured. The job log says why."
    problem = "The Luminance could not be solved." if luminance_made else "The Luminance stack was not made."
    if not measured:
        return f"{problem} The spectra were stacked but not measured, because there are no star positions."
    if earlier_solved:
        return f"{problem} The spectra used the star positions of an earlier Luminance stack."
    return f"{problem} The spectra used their own star positions."
