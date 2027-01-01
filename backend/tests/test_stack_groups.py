"""Test the rows of a stack's table of exposure groups.

The groups are those the stacking job kept, else the stack's own pictures, and
each gets the calibration the stacker would use. What is not known is empty.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import FrameRecord, Target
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


def _match(
    exposure_s: float, frame_count: int, dark: int = 30, flat: int = 30, offset: str = "0"
) -> SimpleNamespace:
    """Make a calibration match of one setting.

    Returns
    -------
    match : `types.SimpleNamespace`
        The parts of a `CalibrationMatch` the rows read.
    """
    return SimpleNamespace(
        camera="Cam",
        focal_length_mm=400,
        filter_name="L",
        gain="0",
        offset=offset,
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
    monkeypatch.setattr(stack_groups, "frames_set_aside_from", lambda *_: [])
    library = SimpleNamespace(calibration=SimpleNamespace(match=lambda frames: matches))
    summary = SimpleNamespace(exposure_groups=groups or [], frames_stacked=stacked, frames_submitted=None)
    stack = SimpleNamespace(created_at=MADE, configuration_id="Cam@400mm")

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
    matches = [_match(2.0, 20, dark=10), _match(2.0, 40, dark=30, offset="10")]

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


def _picture(number: int, *, exposure_s: float = 300.0, offset: int = 10, day: int = 23) -> FrameRecord:
    """Make one picture of the stack's setup, taken on a day of November.

    Returns
    -------
    picture : `FrameRecord`
        At ``/l/<number>.fits``.
    """
    return FrameRecord.model_validate({
        "path": f"/l/{number}.fits",
        "capture": {
            "camera": "Cam",
            "filter": "Luminance",
            "exposure_s": exposure_s,
            "gain": 0,
            "offset": offset,
            "focal_length_mm": 400,
            "started_at": datetime(2026, 11, day, 1, 0, tzinfo=UTC),
        },
    })


def _set_aside(picture: FrameRecord) -> FrameRecord:
    """Give a picture as the library lists it once it is set aside.

    Returns
    -------
    picture : `FrameRecord`
        In the ``_excluded`` folder, with the place it was moved from.
    """
    moved = picture.model_copy(deep=True)
    moved.path = picture.path.replace("/l/", "/l/_excluded/")
    moved.exclusion = FrameRecord.model_validate({
        "path": moved.path,
        "exclusion": {"original_path": picture.path},
    }).exclusion
    return moved


def _rows_of_pictures(
    monkeypatch: pytest.MonkeyPatch,
    groups: list[dict[str, Any]],
    *,
    listed: list[FrameRecord],
    aside: list[FrameRecord],
    in_stack: list[FrameRecord],
) -> list[tuple]:
    """Give the rows of a stack over a small stand-in library.

    Its calibration match groups pictures by setting, as the library's does.
    A dark set of ``exposure`` frames fits each length, and as many flats as
    the offset plus 30.

    Returns
    -------
    rows : `list` [`tuple`]
        For each row: exposure, used, given, and the counts of darks and
        flats, or `None`.
    """

    def match(frames: list[FrameRecord]) -> list[SimpleNamespace]:
        """Group the pictures by gain, offset and exposure.

        Returns
        -------
        matches : `list` [`types.SimpleNamespace`]
            One for each setting.
        """
        counts: dict[tuple[int, float], int] = {}
        for frame in frames:
            key = (frame.capture.offset, frame.capture.exposure_s)
            counts[key] = counts.get(key, 0) + 1
        return [
            _match(exposure_s, count, dark=int(exposure_s), flat=offset + 30, offset=str(offset))
            for (offset, exposure_s), count in counts.items()
        ]

    monkeypatch.setattr(stack_groups, "frames_in_stack", lambda *_: in_stack)
    library = SimpleNamespace(
        calibration=SimpleNamespace(match=match),
        equipment=SimpleNamespace(query=list),
        targets=SimpleNamespace(
            frames=SimpleNamespace(query=lambda target, **_: SimpleNamespace(items=aside))
        ),
    )
    stack = SimpleNamespace(created_at=MADE, filter=None, configuration_id=None)
    summary = SimpleNamespace(exposure_groups=groups, frames_stacked=None, frames_submitted=None)
    target = Target(id="NGC 2403")
    target.frames = listed
    return [
        (r.exposure_s, r.frames_used, r.frames_given, r.darks and r.darks.count, r.flats and r.flats.count)
        for r in group_rows(library, target, stack, summary)
    ]


def test_pictures_set_aside_count_in_their_own_group(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both runs' set-aside pictures count, in the group of their offset."""
    offset_ten = [_picture(n) for n in range(23)]
    offset_zero = [_picture(n, offset=0) for n in range(100, 120)]
    # Three of the offset 10 pictures were set aside by an earlier run and
    # two by this one; five at offset 0 long before.
    listed = [*offset_ten[5:], *offset_zero[5:]]

    rows = _rows_of_pictures(
        monkeypatch,
        [_group(300.0, 15, 15), _group(300.0, 18, 18)],
        listed=listed,
        aside=[_set_aside(picture) for picture in [*offset_ten[:5], *offset_zero[:5]]],
        in_stack=listed,
    )

    assert sorted(rows, key=lambda row: row[1]) == [
        (300.0, 15, 20, 300, 30),
        (300.0, 18, 23, 300, 40),
    ]


def test_a_picture_put_back_since_still_counts_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """It is listed again but not in the stack, and the total stays."""
    pictures = [_picture(n) for n in range(23)]

    rows = _rows_of_pictures(
        monkeypatch,
        [_group(300.0, 18, 18)],
        listed=pictures[4:],
        aside=[_set_aside(picture) for picture in pictures[:4]],
        in_stack=pictures[5:],
    )

    assert rows == [(300.0, 18, 23, 300, 40)]


def test_a_put_back_picture_does_not_hide_which_setting_a_group_is(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pictures in the stack tell two groups of one length apart."""
    offset_ten = [_picture(n) for n in range(19)]
    offset_zero = [_picture(n, offset=0) for n in range(100, 115)]

    rows = _rows_of_pictures(
        monkeypatch,
        [_group(300.0, 15, 15), _group(300.0, 18, 18)],
        listed=[*offset_ten, *offset_zero],
        aside=[],
        in_stack=[*offset_ten[1:], *offset_zero],
    )

    assert sorted(rows, key=lambda row: row[1]) == [
        (300.0, 15, 15, 300, 30),
        (300.0, 18, 19, 300, 40),
    ]


def test_a_picture_listed_and_set_aside_counts_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """A record whose removal was not saved is not counted again."""
    pictures = [_picture(n) for n in range(20)]

    rows = _rows_of_pictures(
        monkeypatch,
        [_group(300.0, 18, 18)],
        listed=pictures,
        aside=[_set_aside(pictures[0]), _set_aside(pictures[1]), _set_aside(pictures[1])],
        in_stack=pictures[2:],
    )

    assert rows == [(300.0, 18, 20, 300, 40)]


def test_pictures_taken_after_the_stack_do_not_count(monkeypatch: pytest.MonkeyPatch) -> None:
    """A picture set aside from a later night was never the stack's."""
    pictures = [_picture(n) for n in range(18)]
    later = _picture(50, day=25)

    rows = _rows_of_pictures(
        monkeypatch,
        [_group(300.0, 18, 18)],
        listed=pictures,
        aside=[_set_aside(later)],
        in_stack=pictures,
    )

    assert rows == [(300.0, 18, 18, 300, 40)]


@pytest.mark.parametrize("kept_length", [58.0, 60.0])
def test_a_group_with_a_folded_length_gets_the_calibration_of_most_pictures(
    monkeypatch: pytest.MonkeyPatch, kept_length: float
) -> None:
    """14 pictures of 60 s and one of 30 s share the dark of 60 s.

    The job keeps the mean length, or the longer one for a stack of one group.
    """
    pictures = [_picture(n, exposure_s=60.0, offset=0) for n in range(14)]
    pictures.append(_picture(14, exposure_s=30.0, offset=0))
    longer = [_picture(n, offset=0) for n in range(20, 35)]

    rows = _rows_of_pictures(
        monkeypatch,
        [_group(kept_length, 15, 15), _group(300.0, 15, 15)],
        listed=[*pictures, *longer],
        aside=[],
        in_stack=[*pictures, *longer],
    )

    assert rows == [(kept_length, 15, 15, 60, 30), (300.0, 15, 15, 300, 30)]


def test_a_group_of_mixed_lengths_with_no_stored_pictures_uses_those_taken_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A spectrum stores no list, so the earlier pictures serve."""
    pictures = [_picture(n, exposure_s=2.0) for n in range(9)] + [_picture(9, exposure_s=1.0)]

    rows = _rows_of_pictures(monkeypatch, [_group(1.9, 10, 10)], listed=pictures, aside=[], in_stack=[])

    assert rows == [(1.9, 10, 10, 2, 40)]
