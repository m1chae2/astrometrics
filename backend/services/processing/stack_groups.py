"""Purpose: Give the rows of a stack's table of exposure groups.

Description: Each row is one exposure group of the stack: how many of its
pictures the stack used, and how many darks, flats and bias frames the stacker
would use for it today. The groups are those the stacking job kept. A stack
with none kept gets them from its own pictures. Nothing is made up: what is not
known is left empty.
"""

from typing import Any

from pydantic import BaseModel, Field

from astrometricslib.exceptions import AstrometricsError
from astrometricslib.reports import StackSummary
from backend.services.data.stack_pictures import frames_given_to, frames_in_stack

_SAME_EXPOSURE_S = 0.001
"""Two exposures closer than this are one, written with rounding errors."""


class GroupCalibration(BaseModel):
    """The calibration frames of one kind that fit one exposure group."""

    count: int = Field(description="How many the stacker would use; 0 when none fits.")
    near: bool = Field(
        default=False, description="Whether they were taken at another setting than the pictures."
    )


class StackGroupRow(BaseModel):
    """One exposure group of a stack, with its calibration."""

    exposure_s: float | None = Field(default=None, description="The exposure of one picture, in seconds.")
    frames_used: int | None = Field(default=None, description="How many of its pictures are in the stack.")
    frames_given: int | None = Field(default=None, description="How many pictures the group had.")
    darks: GroupCalibration | None = Field(default=None, description="`None` when not known.")
    flats: GroupCalibration | None = Field(default=None, description="`None` when not known.")
    bias: GroupCalibration | None = Field(default=None, description="`None` when not known.")


def _matches(astrometrics: Any, frames: list[Any]) -> list[Any]:
    """Ask the library which calibration fits pictures, by setting.

    Returns
    -------
    matches : `list` [`CalibrationMatch`]
        One for each setting of the pictures; empty when there are none, or
        the calibration library cannot be read.
    """
    if not frames:
        return []
    try:
        return list(astrometrics.calibration.match(frames))
    except AstrometricsError, OSError:
        return []


def _calibration_of(match: Any | None) -> dict[str, GroupCalibration | None]:
    """Give the calibration of one match, by the column it goes in.

    Returns
    -------
    cells : `dict`
        ``darks``, ``flats`` and ``bias``; each `None` with no match.
    """
    if match is None:
        return {"darks": None, "flats": None, "bias": None}
    parts = {"darks": match.dark, "flats": match.flat, "bias": match.bias}
    return {
        column: GroupCalibration(count=part.count, near=bool(part.fallbacks))
        for column, part in parts.items()
    }


def _match_of_group(matches: list[Any], exposure_s: float, frames_given: int) -> Any | None:
    """Find the calibration match of a group the stacking job kept.

    The job keeps each group's exposure and number of pictures, not its gain
    and offset. So a match of the same exposure serves: the one with that many
    pictures, else the only one, else one that all of them agree with.

    Returns
    -------
    match : `CalibrationMatch` or `None`
        `None` when no match of the exposure, or none that can be told apart,
        is found.
    """
    same = [m for m in matches if abs(m.exposure_s - exposure_s) < _SAME_EXPOSURE_S]
    exact = next((m for m in same if m.frame_count == frames_given), None)
    if exact is not None or not same:
        return exact
    cells = [_calibration_of(m) for m in same]
    return same[0] if all(cell == cells[0] for cell in cells) else None


def group_rows(astrometrics: Any, target: Any, stack: Any, summary: StackSummary) -> list[StackGroupRow]:
    """Give the table rows of one stack's exposure groups.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The stack's target.
    stack : `Stack`
        The stack.
    summary : `StackSummary`
        The stack's summary, with the groups its job kept.

    Returns
    -------
    rows : `list` [`StackGroupRow`]
        One for each group, the shortest exposure first. A stack whose
        pictures are not known has one row with what is known.
    """
    given = frames_given_to(astrometrics, target, stack)
    if summary.exposure_groups:
        matches = _matches(astrometrics, given)
        return [
            StackGroupRow(
                exposure_s=group["exposure_s"],
                frames_used=group["frames_stacked"],
                frames_given=group["frames_submitted"],
                **_calibration_of(_match_of_group(matches, group["exposure_s"], group["frames_submitted"])),
            )
            for group in sorted(summary.exposure_groups, key=lambda group: group["exposure_s"])
        ]
    pictures = frames_in_stack(astrometrics, target, stack)
    # An old stack stored no list of its pictures. When those taken before it
    # number what it holds, they are its pictures.
    if not pictures and len(given) == summary.frames_stacked:
        pictures = given
    matches = _matches(astrometrics, pictures)
    if matches:
        return [
            StackGroupRow(
                exposure_s=match.exposure_s or None, frames_used=match.frame_count, **_calibration_of(match)
            )
            for match in sorted(matches, key=lambda match: match.exposure_s)
        ]
    return [StackGroupRow(frames_used=summary.frames_stacked, frames_given=summary.frames_submitted)]
