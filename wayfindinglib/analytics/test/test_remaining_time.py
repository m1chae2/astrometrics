"""Purpose: Test how long an observation still takes by the clock.

Description: Checks the frames taken and the time of each row of a plan:
rows of one filter with different lengths, frames on their way, frames set
aside, dithering, the pace of the run going on, the frame being taken, stored
records from before the pace was kept, and nights with no session records.
"""

import os
from datetime import timedelta

import pytest

from astrometricslib import FilterType, FrameRecord
from wayfindinglib.analytics.frame_sharing import missing_exposures
from wayfindinglib.analytics.observation_reading import ObservationReader
from wayfindinglib.analytics.remaining_time import OverheadLookup, remaining_time
from wayfindinglib.analytics.result_quality.capture_overheads import CaptureOverheads
from wayfindinglib.analytics.test.frame_library_helpers import NIGHT_START, SETUP, make_frame
from wayfindinglib.models.planning.observation import (
    DitherConfig,
    ExposureRequest,
    FrameType,
    ObservationPlan,
    RemainingTime,
)
from wayfindinglib.models.planning.stored_plan import ObservationRun, StoredObservation

DOWNLOAD_S = 5.0
"""The download time of the stand-in past nights."""

SETTLE_S = 20.0
"""The dither settle time of the stand-in past nights."""


def _past(_exposure_s: float) -> CaptureOverheads:
    """Give the same past-night overheads for every length.

    Returns
    -------
    overheads : `CaptureOverheads`
        `DOWNLOAD_S` and `SETTLE_S`.
    """
    return CaptureOverheads(
        download_seconds=DOWNLOAD_S,
        dither_settle_seconds=SETTLE_S,
        autofocus_seconds=120.0,
        download_from_records=True,
        dither_from_records=True,
        autofocus_from_records=True,
        gaps_used=20,
    )


def _row(exposure_s: float, count: int, delay_s: float = 0.0) -> ExposureRequest:
    """Build one luminance row.

    Returns
    -------
    row : `ExposureRequest`
        The row.
    """
    return ExposureRequest(
        frame_type=FrameType.LIGHT, filter=FilterType.L, exposure_s=exposure_s, count=count, delay_s=delay_s
    )


def _observation(
    *rows: ExposureRequest, dither: DitherConfig | None = None, runs: list[ObservationRun] | None = None
) -> StoredObservation:
    """Build a planned observation.

    Returns
    -------
    observation : `StoredObservation`
        The observation.
    """
    return StoredObservation(
        id="o",
        target_id="M 81",
        configuration_id=SETUP,
        night="2026-10-24",
        created_at=NIGHT_START - timedelta(hours=1),
        plan=ObservationPlan(exposures=list(rows), dither=dither),
        runs=runs or [],
    )


def _open_run(taken: list[int], **changes: object) -> ObservationRun:
    """Build a run of this program that goes on.

    Returns
    -------
    run : `ObservationRun`
        The run.
    """
    values = {
        "started_at": NIGHT_START,
        "ended_at": NIGHT_START + timedelta(minutes=10),
        "process_id": os.getpid(),
        "frames_taken": taken,
    }
    return ObservationRun(**(values | changes))


def _left(
    observation: StoredObservation, share: list[FrameRecord] | None = None, after_s: float = 0.0
) -> RemainingTime | None:
    """Work out what is left, `after_s` after the run's last frame.

    Returns
    -------
    remaining : `RemainingTime` or `None`
        The answer.
    """
    now = NIGHT_START + timedelta(minutes=10, seconds=after_s)
    return remaining_time(observation, missing_exposures(observation, share or []), _past, now)


def test_rows_of_one_filter_and_two_lengths_are_told_apart() -> None:
    """Ten 30 s frames and five 60 s frames each get their own count."""
    frames = [make_frame(index, exposure_s=30.0) for index in range(4)]
    frames += [make_frame(10, exposure_s=60.0)]
    found = _left(_observation(_row(30.0, 10), _row(60.0, 5)), frames)

    assert [(row.exposure_s, row.frames_taken, row.frames_planned) for row in found.exposures] == [
        (30.0, 4, 10),
        (60.0, 1, 5),
    ]
    assert [row.time_s for row in found.exposures] == [6 * 35.0, 4 * 65.0]
    assert found.time_s == pytest.approx(6 * 35.0 + 4 * 65.0)


def test_frames_on_their_way_count_and_set_aside_ones_do_not() -> None:
    """A frame not downloaded yet is taken; one set aside is taken again."""
    run = _open_run([3], is_open=False)
    observation = _observation(_row(60.0, 5), runs=[run])
    frames = [make_frame(0, taken=NIGHT_START + timedelta(minutes=1), excluded=True)]
    # Three taken by the app: one is here (and set aside), two are coming.
    assert _left(observation, frames).exposures[0].frames_taken == 2


def test_a_finished_row_stays_in_the_list_with_no_time() -> None:
    """A done row has its counts and a time of 0."""
    frames = [make_frame(index, exposure_s=30.0) for index in range(2)]
    found = _left(_observation(_row(30.0, 2), _row(60.0, 1)), frames)
    assert [(row.frames_taken, row.time_s) for row in found.exposures] == [(2, 0.0), (0, 65.0)]


def test_nothing_left_gives_none() -> None:
    """A full plan, and a plan with no rows, have nothing left."""
    assert _left(_observation(_row(60.0, 1)), [make_frame(0)]) is None
    assert _left(_observation()) is None


@pytest.mark.parametrize(
    ("dither", "dithers"),
    [(None, 0), (DitherConfig(enabled=False), 0), (DitherConfig(enabled=True, every_n_frames=3), 3)],
)
def test_dithers_are_counted_at_the_plans_own_cadence(dither: DitherConfig | None, dithers: int) -> None:
    """Ten frames with a dither every three hold three dithers."""
    found = _left(_observation(_row(60.0, 10), dither=dither))
    assert found.time_s == pytest.approx(10 * 65.0 + dithers * SETTLE_S)


def test_the_delay_is_counted_between_frames_only() -> None:
    """Four frames have three waits."""
    assert _left(_observation(_row(60.0, 4, delay_s=10.0))).time_s == pytest.approx(4 * 65.0 + 3 * 10.0)


def test_the_pace_of_the_run_replaces_the_past_pace() -> None:
    """The median pause is used, so one long wait does not move it."""
    run = _open_run([4], pauses_s=[1.0, 900.0, 2.0])
    found = _left(_observation(_row(60.0, 10), runs=[run]))
    assert found.time_s == pytest.approx(6 * 62.0)


def test_a_run_with_too_few_pauses_uses_the_past_pace() -> None:
    """Two pauses are not enough."""
    run = _open_run([3], pauses_s=[1.0, 2.0])
    assert _left(_observation(_row(60.0, 10), runs=[run])).time_s == pytest.approx(7 * 65.0)


def test_the_pace_of_the_run_also_prices_its_dithers() -> None:
    """A dithered pause of 12 s on a pace of 2 s costs 10 s for each dither."""
    run = _open_run([9], pauses_s=[2.0] * 6, dither_pauses_s=[12.0] * 3)
    observation = _observation(_row(60.0, 12), dither=DitherConfig(enabled=True), runs=[run])
    # Of the three frames left, only frame 9 is followed by a dither.
    assert _left(observation).time_s == pytest.approx(3 * 62.0 + 10.0)


def test_a_closed_run_does_not_set_the_pace() -> None:
    """Only the run going on gives tonight's pace."""
    run = _open_run([4], pauses_s=[1.0] * 3, is_open=False)
    assert _left(_observation(_row(60.0, 10), runs=[run])).time_s == pytest.approx(6 * 65.0)


@pytest.mark.parametrize(("after_s", "gone_s"), [(0.0, 0.0), (40.0, 40.0), (5000.0, 65.0)])
def test_the_time_spent_on_the_frame_being_taken_is_subtracted(after_s: float, gone_s: float) -> None:
    """Never more than that one frame is taken off."""
    observation = _observation(_row(60.0, 10), runs=[_open_run([4])])
    assert _left(observation, after_s=after_s).time_s == pytest.approx(6 * 65.0 - gone_s)


def test_the_first_frame_counts_from_when_the_exposure_began() -> None:
    """The slew before it is not counted as time spent exposing."""
    observation = _observation(_row(60.0, 2), runs=[_open_run([0])])
    assert _left(observation, after_s=30.0).time_s == pytest.approx(2 * 65.0)
    observation.runs[0].capture_started_at = NIGHT_START + timedelta(minutes=10)
    assert _left(observation, after_s=30.0).time_s == pytest.approx(2 * 65.0 - 30.0)


def test_a_run_stored_without_the_new_fields_still_loads() -> None:
    """A record from an older version has no pace."""
    stored = _observation(_row(60.0, 2), runs=[_open_run([1])]).model_dump(mode="json")
    for name in ("capture_started_at", "pauses_s", "dither_pauses_s"):
        del stored["runs"][0][name]
    loaded = StoredObservation.model_validate(stored)
    assert loaded.runs[0].pauses_s == []
    assert loaded.runs[0].capture_started_at is None


def test_no_session_records_fall_back_on_the_defaults() -> None:
    """The design estimates price the frames, and records are read once."""
    reads = []

    def read() -> list:
        """Count a read.

        Returns
        -------
        sessions : `list`
            None.
        """
        reads.append(1)
        return []

    lookup = OverheadLookup(read)
    assert (lookup(60.0).download_seconds, lookup(30.0).dither_settle_seconds) == (5.0, 20.0)
    assert len(reads) == 1


def test_a_suggestion_with_a_plan_has_its_whole_plan_left() -> None:
    """A suggestion has no frames, so every row is still to take."""
    suggestion = _observation(_row(60.0, 2))
    suggestion.state = "suggested"
    reader = ObservationReader(None, None, NIGHT_START)
    assert reader.read(suggestion).remaining.time_s == pytest.approx(2 * 65.0)
