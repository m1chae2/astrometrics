"""Test the rows of a stack's table of exposure groups.

The groups are those the stacking job kept, else the stack's own pictures, and
each gets the calibration the stacker would use. What is not known is empty.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from backend.services.processing import stack_groups
from backend.services.processing.stack_groups import group_rows

MADE = datetime(2026, 11, 24, 3, 0, tzinfo=UTC)


def _part(count: int, near: bool = False) -> SimpleNamespace:
    """Make one kind of a calibration match.

    Returns
    -------
    part : `types.SimpleNamespace`
        With ``count`` and ``fallbacks``.
    """
    return SimpleNamespace(count=count, fallbacks=["another setting"] if near else [])


def _match(exposure_s: float, frame_count: int, dark: int = 30, flat: int = 30) -> SimpleNamespace:
    """Make a calibration match of one setting.

    Returns
    -------
    match : `types.SimpleNamespace`
        The parts of a `CalibrationMatch` the rows read.
    """
    return SimpleNamespace(
        exposure_s=exposure_s,
        frame_count=frame_count,
        dark=_part(dark),
        flat=_part(flat, near=True),
        bias=_part(0),
    )


def _rows(
    monkeypatch: pytest.MonkeyPatch,
    matches: list[Any],
    *,
    groups: list[dict[str, Any]] | None = None,
    pictures: int = 0,
    given: int = 0,
    stacked: int = 40,
) -> list[tuple]:
    """Give the rows of a stand-in stack.

    Returns
    -------
    rows : `list` [`tuple`]
        For each row: exposure, used, given, and the darks, flats and bias
        as ``(count, near)`` or `None`.
    """
    monkeypatch.setattr(stack_groups, "frames_given_to", lambda *_: ["given"] * given)
    monkeypatch.setattr(stack_groups, "frames_in_stack", lambda *_: ["in"] * pictures)
    library = SimpleNamespace(calibration=SimpleNamespace(match=lambda frames: matches))
    summary = SimpleNamespace(exposure_groups=groups or [], frames_stacked=stacked, frames_submitted=None)
    stack = SimpleNamespace(created_at=MADE)

    def cell(part: Any) -> tuple[int, bool] | None:
        """Write one calibration cell.

        Returns
        -------
        cell : `tuple` or `None`
            The count and whether it is only near.
        """
        return None if part is None else (part.count, part.near)

    return [
        (r.exposure_s, r.frames_used, r.frames_given, cell(r.darks), cell(r.flats), cell(r.bias))
        for r in group_rows(library, SimpleNamespace(), stack, summary)
    ]


def _group(exposure_s: float, used: int, given: int) -> dict[str, Any]:
    """Make an exposure group as the stacking job keeps it.

    Returns
    -------
    group : `dict`
        The group.
    """
    return {"exposure_s": exposure_s, "frames_stacked": used, "frames_submitted": given}


def test_the_jobs_groups_get_the_calibration_of_their_exposure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two groups of one exposure share its match; the shortest comes first."""
    rows = _rows(
        monkeypatch,
        [_match(0.2, 21, dark=60), _match(2.0, 60)],
        groups=[_group(2.0, 0, 20), _group(0.20000000000000004, 0, 21), _group(2.0, 40, 40)],
        given=81,
    )

    assert rows == [
        (0.20000000000000004, 0, 21, (60, False), (30, True), (0, False)),
        (2.0, 0, 20, (30, False), (30, True), (0, False)),
        (2.0, 40, 40, (30, False), (30, True), (0, False)),
    ]


def test_matches_of_one_exposure_are_told_apart_by_their_pictures(monkeypatch: pytest.MonkeyPatch) -> None:
    """With two settings of one exposure, the number of pictures decides."""
    matches = [_match(2.0, 20, dark=10), _match(2.0, 40, dark=30)]

    rows = _rows(monkeypatch, matches, groups=[_group(2.0, 0, 20), _group(2.0, 33, 33)], given=60)

    assert rows[0][3] == (10, False)
    # Neither match has 33 pictures and they disagree, so nothing is said.
    assert rows[1][3:] == (None, None, None)


def test_a_stack_with_no_kept_groups_is_read_from_its_pictures(monkeypatch: pytest.MonkeyPatch) -> None:
    """One row for each setting of the pictures in the stack."""
    rows = _rows(monkeypatch, [_match(0.25, 10, dark=100)], pictures=10, given=41)

    assert rows == [(0.25, 10, None, (100, False), (30, True), (0, False))]


def test_an_old_stack_takes_the_earlier_pictures_when_their_number_fits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no list of its pictures, a count that fits settles it."""
    fitting = _rows(monkeypatch, [_match(0.1, 21)], given=21, stacked=21)
    unknown = _rows(monkeypatch, [_match(0.1, 30)], given=30, stacked=21)

    assert fitting[0][:2] == (0.1, 21)
    assert unknown == [(None, 21, None, None, None, None)]
