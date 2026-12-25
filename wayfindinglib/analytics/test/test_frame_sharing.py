"""Purpose: Test which frames belong to which observation of a night.

Description: The worked example of the design is M 106, then M 57, then M 106
again in one night. The tests check each rule: a frame the app took belongs to
the observation that ran, a frame from Ekos fills the first observation that
needs one like it, a frame nobody needs stays with the frame before it, and a
frame that is set aside keeps its place. They also check the match of a frame
and a row, and what the app still has to take.
"""

import os
from datetime import timedelta

import pytest

from astrometricslib import FilterType, FrameRecord
from wayfindinglib.analytics.frame_sharing import (
    TargetFrameReader,
    count_rows,
    frame_matches_request,
    missing_exposures,
    normalize_filter,
    run_is_live,
    share_frames,
)
from wayfindinglib.analytics.test.frame_library_helpers import NIGHT_START, SETUP, FakeLibrary, make_frame
from wayfindinglib.models.planning.observation import ExposureRequest, FrameType, ObservationPlan
from wayfindinglib.models.planning.stored_plan import ObservationRun, StoredObservation

PLANNED_AT = NIGHT_START - timedelta(hours=5)
"""When the test observations were planned: the afternoon before."""


def _row(count: int = 20, **changes: object) -> ExposureRequest:
    """Build a row of 60 s luminance exposures.

    Returns
    -------
    row : `ExposureRequest`
        The row.
    """
    values = {"frame_type": FrameType.LIGHT, "filter": FilterType.L, "exposure_s": 60.0, "count": count}
    return ExposureRequest(**{**values, **changes})


def _observation(name: str, *rows: ExposureRequest, **changes: object) -> StoredObservation:
    """Build a planned observation of the night.

    Returns
    -------
    observation : `StoredObservation`
        The observation.
    """
    values = {
        "id": name,
        "target_id": "M 106",
        "configuration_id": SETUP,
        "night": "2026-10-24",
        "plan": ObservationPlan(exposures=list(rows)),
        "created_at": PLANNED_AT,
    }
    return StoredObservation(**{**values, **changes})


def _run(first_minute: int, last_minute: int, **changes: object) -> ObservationRun:
    """Build a finished run of the app, in minutes after the night's start.

    Returns
    -------
    run : `ObservationRun`
        The run.
    """
    values = {
        "started_at": NIGHT_START + timedelta(minutes=first_minute),
        "ended_at": NIGHT_START + timedelta(minutes=last_minute),
        "is_open": False,
        "process_id": os.getpid(),
    }
    return ObservationRun(**{**values, **changes})


def _minutes(frames: list[FrameRecord]) -> list[int]:
    """Give the minute each frame began, after the night's start.

    Returns
    -------
    minutes : `list` [`int`]
        The minutes.
    """
    return [round((frame.capture.started_at - NIGHT_START).total_seconds() / 60) for frame in frames]


def _frames(*minutes: int, **changes: object) -> list[FrameRecord]:
    """Build frames that began at these minutes.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The frames.
    """
    return [make_frame(minute, target_id="M 106", **changes) for minute in minutes]


def test_ekos_fills_the_first_visit_and_then_the_second() -> None:
    """The design's example: 20 frames, another target, then 12 more."""
    first, second = _observation("first", _row(20)), _observation("second", _row(20))
    frames = _frames(*range(20), *range(60, 72))

    shares = share_frames([first, second], frames)

    assert _minutes(shares["first"]) == list(range(20))
    assert _minutes(shares["second"]) == list(range(60, 72))


def test_an_observation_that_is_alone_gets_every_frame() -> None:
    """One visit takes all frames of the night, planned like that or not."""
    only = _observation("only", _row(2))
    frames = [*_frames(0, 1, 2), *_frames(3, filter_value=FilterType.Ha)]

    assert _minutes(share_frames([only], frames)["only"]) == [0, 1, 2, 3]


def test_a_frame_the_app_took_belongs_to_the_visit_that_ran() -> None:
    """Rule 1: the second visit ran, though the first still needs frames."""
    first = _observation("first", _row(20), runs=[_run(0, 5)])
    second = _observation("second", _row(20), runs=[_run(60, 65)])

    shares = share_frames([first, second], _frames(1, 2, 61, 62))

    assert _minutes(shares["first"]) == [1, 2]
    assert _minutes(shares["second"]) == [61, 62]


def test_an_open_run_of_this_program_takes_the_frames_until_now() -> None:
    """A run that goes on has no end yet; one of a dead program does."""
    live = _observation("live", _row(5), runs=[_run(60, 60, is_open=True)])
    first = _observation("first", _row(20))
    assert _minutes(share_frames([first, live], _frames(1, 63))["live"]) == [63]

    crashed = _observation("live", _row(5), runs=[_run(60, 60, is_open=True, process_id=2**22 + 1)])
    assert not run_is_live(crashed.runs[0])
    assert _minutes(share_frames([first, crashed], _frames(1, 63))["first"]) == [1, 63]


def test_each_filter_goes_to_the_visit_that_asks_for_it() -> None:
    """Rule 2 looks at the settings, not only at the count."""
    luminance = _observation("luminance", _row(2))
    hydrogen = _observation("hydrogen", _row(2, filter=FilterType.Ha))
    frames = [*_frames(0, 2), *_frames(1, 3, filter_value=FilterType.Ha)]

    shares = share_frames([luminance, hydrogen], frames)

    assert _minutes(shares["luminance"]) == [0, 2]
    assert _minutes(shares["hydrogen"]) == [1, 3]


def test_a_frame_nobody_needs_goes_with_the_frame_before_it() -> None:
    """Rule 3, and the first observation when there is no frame before."""
    first, second = _observation("first", _row(1)), _observation("second", _row(1))
    frames = [*_frames(0, 4, filter_value=FilterType.R), *_frames(1, 2)]

    shares = share_frames([first, second], frames)

    assert _minutes(shares["first"]) == [0, 1]
    assert _minutes(shares["second"]) == [2, 4]


def test_setting_a_frame_aside_moves_no_other_frame() -> None:
    """Rule 4: the first visit keeps its 3 frames, one of them set aside."""
    first, second = _observation("first", _row(3)), _observation("second", _row(3))
    frames = [*_frames(0, 2, 60, 61), *_frames(1, excluded=True)]

    shares = share_frames([first, second], frames)

    assert _minutes(shares["first"]) == [0, 1, 2]
    assert _minutes(shares["second"]) == [60, 61]


def test_a_target_added_again_starts_empty() -> None:
    """A second visit planned after the frames came does not take them."""
    unplanned = _observation("unplanned")
    again = _observation("again", _row(20), created_at=NIGHT_START + timedelta(minutes=30))

    shares = share_frames([unplanned, again], _frames(*range(20), 40, 41))

    assert _minutes(shares["unplanned"]) == list(range(20))
    assert _minutes(shares["again"]) == [40, 41]


def test_a_frame_of_other_equipment_is_left_out() -> None:
    """Only frames of the planned equipment count; no equipment takes any."""
    planned = _observation("planned", _row(5))
    assert share_frames([planned], _frames(0, telescope="Other Scope"))["planned"] == []
    planned.configuration_id = None
    assert _minutes(share_frames([planned], _frames(0, telescope="Other Scope"))["planned"]) == [0]


@pytest.mark.parametrize(
    "changes",
    [
        {"filter_value": FilterType.Ha},
        {"exposure_s": 61.0},
        {"gain": 0},
        {"offset": 0},
        {"binning": 2},
    ],
)
def test_a_frame_that_differs_in_one_setting_does_not_match(changes: dict) -> None:
    """Each setting that the row names must be the frame's."""
    row = _row(gain=120, offset=10, binning=1)
    assert frame_matches_request(make_frame(0), row)
    assert not frame_matches_request(make_frame(0, **changes), row)


def test_a_setting_the_row_leaves_open_matches_any() -> None:
    """A row with no gain, offset or binning takes every value of them."""
    assert frame_matches_request(make_frame(0, gain=999, offset=77, binning=4), _row())
    assert frame_matches_request(make_frame(0, exposure_s=60.5), _row())
    assert not frame_matches_request(make_frame(0), _row(frame_type=FrameType.DARK))


@pytest.mark.parametrize("spelling", ["L", "Lum", "luminance", "LUMINANCE", FilterType.L])
def test_luminance_is_one_filter_however_it_is_spelled(spelling: object) -> None:
    """The filter names compare equal after normalizing."""
    assert normalize_filter(spelling) == normalize_filter(FilterType.L)


def test_a_frame_counts_for_one_row_only() -> None:
    """Two rows alike are filled one after the other."""
    assert count_rows([_row(2), _row(3)], _frames(0, 1, 2)) == [2, 1]


def test_the_app_takes_only_what_is_missing() -> None:
    """Frames kept and frames still on their way are not taken again."""
    observation = _observation(
        "one", _row(10), _row(4, filter=FilterType.Ha), runs=[_run(0, 9, frames_taken=[8, 4])]
    )
    share = [*_frames(0, 1, 2, 3, 4), *_frames(5, excluded=True)]

    # Of the 8 taken, 6 arrived and 1 was set aside: 5 kept, 2 on their way.
    assert missing_exposures(observation, share) == {0: 3}


def test_calibration_exposures_count_as_the_app_took_them() -> None:
    """A dark frame never joins the target, so the run's count is used."""
    observation = _observation(
        "darks", _row(10, frame_type=FrameType.DARK), runs=[_run(0, 9, frames_taken=[6])]
    )
    assert missing_exposures(observation, []) == {0: 4}


def test_the_reader_reads_a_target_once_with_the_frames_set_aside() -> None:
    """Both kinds of frames come, and a failed read says why."""
    library = FakeLibrary({"M 106": [*_frames(0), *_frames(1, excluded=True)], "M 57": []})
    library.read_failures.add("M 57")
    reader = TargetFrameReader(library)

    assert [frame.exclusion is None for frame in reader.read("M 106").frames] == [True, False]
    assert reader.read("M 106") is reader.read("M 106")
    assert "could not be read" in reader.read("M 57").note
    assert "No target" in reader.read("M 1").note


def test_a_frame_with_no_time_is_left_out() -> None:
    """A frame that does not say when it began cannot be placed."""
    frame = make_frame(0)
    frame.capture.started_at = None
    assert share_frames([_observation("one", _row(1))], [frame])["one"] == []


def test_a_set_aside_frame_gets_the_equipment_of_its_neighbors() -> None:
    """The library leaves it out, so the camera and focal length name it."""
    kept, excluded, other = _frames(0)[0], _frames(1, excluded=True)[0], _frames(2, excluded=True)[0]
    excluded.configuration_id = other.configuration_id = None
    kept.capture.focal_length_mm = excluded.capture.focal_length_mm = 405.0
    other.capture.camera = "Another Camera"

    frames = TargetFrameReader(FakeLibrary({"M 106": [kept, excluded, other]})).read("M 106").frames

    assert [frame.configuration_id for frame in frames] == [SETUP, SETUP, None]


def test_a_setting_the_frame_does_not_record_matches() -> None:
    """Unknown is not another value; a recorded one that differs is."""
    row = _row().model_copy(update={"offset": 10, "gain": 120, "binning": 1})
    silent = make_frame(0)
    silent.capture.offset = silent.capture.gain = silent.capture.binning = None

    assert frame_matches_request(silent, row)
    assert not frame_matches_request(make_frame(0, offset=0), row)
