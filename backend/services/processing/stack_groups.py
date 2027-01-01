"""Purpose: Give the rows of a stack's table of exposure groups.

Description: Each row is one exposure group of the stack: how many of its
pictures the stack used, out of how many there were (those set aside too), and
how many darks, flats and bias frames the stacker would use for it today. The
groups are those the stacking job kept. A stack with none kept gets them from
its own pictures. Nothing is made up: what is not known is left empty.

A kept group has only its exposure and its number of pictures. Its setting
(gain, offset and length) is the one whose pictures have those numbers. A
group may hold a few pictures of another length, folded into it. Its
calibration is then that of the length most of its pictures have, as the
stacker chooses it.
"""

from collections import Counter
from itertools import combinations
from typing import Any

from pydantic import BaseModel, Field

from astrometricslib.exceptions import AstrometricsError
from astrometricslib.reports import StackSummary
from backend.services.data.stack_pictures import frames_given_to, frames_in_stack, frames_set_aside_from

_SAME_EXPOSURE_S = 0.001
"""Two exposures closer than this are one, written with rounding errors."""

_MOST_LENGTHS_TO_MIX = 12
"""A setting with more lengths than this is not searched for a mix of them:
each further length doubles the mixes to try."""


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


def _same_length(first: float, second: float) -> bool:
    """Say whether two exposures are one length.

    Returns
    -------
    same : `bool`
        `True` when they differ by rounding only.
    """
    return abs(first - second) < _SAME_EXPOSURE_S


def _setup_of(match: Any, *, of_one_setup: bool) -> tuple[Any, ...]:
    """Name the camera settings of a match, apart from its exposure.

    In a stack of one setup every picture has its camera and optic, so their
    spelling, which may differ in a set-aside picture, is not compared.

    Returns
    -------
    setup : `tuple`
        Filter, gain and offset, with camera and optic for a stack of no one
        setup.
    """
    optics = () if of_one_setup else (match.camera, match.focal_length_mm)
    return (*optics, match.filter_name, match.gain, match.offset)


def _setting_of(match: Any, *, of_one_setup: bool) -> tuple[Any, ...]:
    """Name the camera settings and the exposure of a match.

    Returns
    -------
    setting : `tuple`
        `_setup_of` with the exposure.
    """
    return (*_setup_of(match, of_one_setup=of_one_setup), round(match.exposure_s, 3))


def _mixed_settings(matches: list[Any], exposure_s: float, pictures: int, of_one_setup: bool) -> list[Any]:
    """Find the lengths of one setup that were stacked as one group.

    The stacker folds a length with few pictures into a near one of the same
    camera, gain and offset. The job then keeps the mean length of the group,
    or, for a stack of one group, the length the others were folded into.

    Returns
    -------
    found : `list` [`CalibrationMatch`]
        The matches that make up the group; empty when none or several mixes
        have its numbers.
    """
    by_setup: dict[tuple[Any, ...], list[Any]] = {}
    for match in matches:
        by_setup.setdefault(_setup_of(match, of_one_setup=of_one_setup), []).append(match)
    mixes = [
        mix
        for lengths in by_setup.values()
        if len(lengths) <= _MOST_LENGTHS_TO_MIX
        for size in range(2, len(lengths) + 1)
        for mix in combinations(lengths, size)
        if sum(match.frame_count for match in mix) == pictures
    ]
    by_mean = [
        mix
        for mix in mixes
        if _same_length(sum(match.exposure_s * match.frame_count for match in mix) / pictures, exposure_s)
    ]
    found = by_mean or [
        mix for mix in mixes if _same_length(max(mix, key=lambda m: m.frame_count).exposure_s, exposure_s)
    ]
    return list(found[0]) if len(found) == 1 else []


def _settings_of_group(matches: list[Any], exposure_s: float, pictures: int, of_one_setup: bool) -> list[Any]:
    """Find the matches whose pictures are those of one kept group.

    Returns
    -------
    found : `list` [`CalibrationMatch`]
        One match of the group's length, or one for each part of a mixed
        group; empty when none, or none that can be told apart, has its
        numbers.
    """
    exact = [m for m in matches if _same_length(m.exposure_s, exposure_s) and m.frame_count == pictures]
    if len(exact) == 1:
        return exact
    return [] if exact else _mixed_settings(matches, exposure_s, pictures, of_one_setup)


def _agreed_match(matches: list[Any], exposure_s: float) -> Any | None:
    """Pick a match for a group whose setting cannot be told.

    Returns
    -------
    match : `CalibrationMatch` or `None`
        One of the group's length when every match of that length has the
        same calibration.
    """
    same = [m for m in matches if _same_length(m.exposure_s, exposure_s)]
    cells = [_calibration_of(m) for m in same]
    return same[0] if same and all(cell == cells[0] for cell in cells) else None


def _kept_group_rows(astrometrics: Any, target: Any, stack: Any, groups: list[Any]) -> list[StackGroupRow]:
    """Give the rows of the groups the stacking job kept.

    Returns
    -------
    rows : `list` [`StackGroupRow`]
        One for each group, the shortest exposure first.
    """
    given = frames_given_to(astrometrics, target, stack)
    # The pictures in the stack tell a setting apart even after others were
    # put back. A spectrum, or an old stack, stored no list of them.
    in_stack = _matches(astrometrics, frames_in_stack(astrometrics, target, stack))
    before = _matches(astrometrics, given)
    try:
        aside = frames_set_aside_from(astrometrics, target, stack, given)
    except AstrometricsError, OSError:
        aside = []
    of_one_setup = bool(stack.configuration_id)
    taken: Counter[tuple[Any, ...]] = Counter()
    for match in [*before, *_matches(astrometrics, aside)]:
        taken[_setting_of(match, of_one_setup=of_one_setup)] += match.frame_count
    rows = []
    for group in sorted(groups, key=lambda group: group["exposure_s"]):
        exposure_s, submitted = group["exposure_s"], group["frames_submitted"]
        found = _settings_of_group(
            in_stack, exposure_s, group["frames_stacked"], of_one_setup
        ) or _settings_of_group(before, exposure_s, submitted, of_one_setup)
        match = max(found, key=lambda m: m.frame_count) if found else _agreed_match(before, exposure_s)
        settings = {_setting_of(m, of_one_setup=of_one_setup) for m in found}
        rows.append(
            StackGroupRow(
                exposure_s=exposure_s,
                frames_used=group["frames_stacked"],
                frames_given=max(submitted, sum(taken[setting] for setting in settings)),
                **_calibration_of(match),
            )
        )
    return rows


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
    if summary.exposure_groups:
        return _kept_group_rows(astrometrics, target, stack, summary.exposure_groups)
    pictures = frames_in_stack(astrometrics, target, stack)
    # An old stack stored no list of its pictures. When those taken before it
    # number what it holds, they are its pictures.
    if not pictures:
        given = frames_given_to(astrometrics, target, stack)
        pictures = given if len(given) == summary.frames_stacked else []
    matches = _matches(astrometrics, pictures)
    if matches:
        return [
            StackGroupRow(
                exposure_s=match.exposure_s or None, frames_used=match.frame_count, **_calibration_of(match)
            )
            for match in sorted(matches, key=lambda match: match.exposure_s)
        ]
    return [StackGroupRow(frames_used=summary.frames_stacked, frames_given=summary.frames_submitted)]
