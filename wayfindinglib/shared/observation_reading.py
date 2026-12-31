"""Purpose: Build observations and schedules from what is stored and captured.

Description: `ObservationReader` turns a stored observation into the
`Observation` a caller gets. It adds the observation's share of the frames
(`wayfindinglib.shared.frame_sharing`), counts them, says what is left and
how long it takes (`wayfindinglib.shared.remaining_time`), and names the
status:

* ``complete``: every planned exposure is there and was kept, or frames were
  taken without a plan.
* ``running``: the app is taking it, or a frame of it began less than
  `IMAGING_NOW_WINDOW_SECONDS` ago. While Ekos works through a schedule, only
  the observation with the newest frame runs.
* ``incomplete``: it was stopped, or its night is over, with something missing.
* ``planned``, ``suggested`` and ``dismissed`` otherwise, as stored.

A schedule's status follows from its observations. Nothing here is stored.

How the equipment did during an observation is worked out by a function that
the reader is given (`PerformanceMeasure`), because it reads the observatory's
records. It is left out while the observation is being taken.

`record_captured_observations` is the one function that writes. After new
frames arrive it gives each night of a target an observation: the user's
oldest plan for the target that has no night yet and needs one of the frames,
else a new observation with no plan.
"""

import logging
import uuid
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from functools import cached_property, partial
from statistics import median
from typing import Any

from astrometricslib import Astrometrics, CaptureSetting, FrameRecord
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.data_access import plan_store
from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.models.planning.observation import (
    CapturedFrames,
    ExposureRequest,
    FrameType,
    Observation,
    RemainingExposure,
    RemainingTime,
    Suggestion,
)
from wayfindinglib.models.planning.observation_schedule import ObservationSchedule
from wayfindinglib.models.planning.stored_plan import (
    StoredObservation,
    StoredSchedule,
    SuggestionRecord,
)
from wayfindinglib.models.session.equipment_performance import ObservationPerformance
from wayfindinglib.shared.calibration_matching import filter_name, missing_calibration, read_number
from wayfindinglib.shared.capture_history import normalize_name
from wayfindinglib.shared.capture_overheads import CaptureOverheads
from wayfindinglib.shared.data_versions import one_reading
from wayfindinglib.shared.frame_sharing import (
    TargetFrameReader,
    count_rows,
    frame_matches_request,
    frames_in_flight,
    missing_exposures,
    night_of_frame,
    run_is_live,
    share_frames,
)
from wayfindinglib.shared.kept_observations import KeptObservations
from wayfindinglib.shared.remaining_time import (
    OverheadLookup,
    TelescopeNight,
    remaining_time,
    with_telescope,
)

__all__ = [
    "IMAGING_NOW_WINDOW_SECONDS",
    "ObservationReader",
    "PerformanceMeasure",
    "camera_history",
    "current_night",
    "fold_target_id",
    "record_captured_observations",
]

logger = logging.getLogger(__name__)

#: The words for why the night gave a target up, by the end of the sentence
#: the telescope's software gives.
_LEFT_OUT_WORDS = {
    "could not be aligned": "Alignment failure",
    "could not be focused": "Focus failure",
    "could not be guided": "Guiding failure",
    "could not be photographed": "Failed",
    "stays outside the altitude limits": "Too low",
    "has no position": "No position",
}


_GIVEN_UP_REASONS = frozenset({*_LEFT_OUT_WORDS.values(), "No filter", "Left out"})
"""The reason of an observation the night gave up."""


def _left_out_word(why: str) -> str:
    """Give the short word for why a target was given up.

    Returns
    -------
    word : `str`
        ``"Left out"`` when the reason is none of the known ones.
    """
    if why.endswith(("which the filter wheel does not have", "and the wheel cannot be read")):
        return "No filter"
    return _LEFT_OUT_WORDS.get(why, "Left out")


IMAGING_NOW_WINDOW_SECONDS = 600.0
"""An observation is being taken when its newest frame began this recently.

600 s covers the longest sub-exposure the library plans for (300 s) plus the
download, dither settle and autofocus time that follows it (about 150 s, see
`wayfindinglib.shared.capture_overheads`), with a margin of
about one frame. Design estimate.
"""

type PerformanceMeasure = Callable[
    [str, str, Sequence[FrameRecord], Sequence[FrameRecord]], ObservationPerformance | None
]
"""Gives the performance of an observation from its night, its target, its
frames and the frames of the night's other observations."""


def current_night(now: datetime) -> str:
    """Name the observing night that contains a moment.

    Parameters
    ----------
    now : `datetime`
        The moment.

    Returns
    -------
    night : `str`
        The date the night began, ``YYYY-MM-DD`` (it changes at local noon).
    """
    return observing_night_id(now.timestamp())


def fold_target_id(name: str) -> str:
    """Fold a target id so spelling differences do not matter.

    Parameters
    ----------
    name : `str`
        The target id.

    Returns
    -------
    folded : `str`
        The id with underscores as spaces, in lower case.
    """
    return name.replace("_", " ").strip().casefold()


def _shown_suggestion(record: SuggestionRecord | None, exposure_s: float) -> Suggestion | None:
    """Give a stored suggestion the form a caller reads.

    Parameters
    ----------
    record : `SuggestionRecord` or `None`
        The stored suggestion.
    exposure_s : `float`
        The total exposure the suggestion's plan asks for, in seconds.

    Returns
    -------
    suggestion : `Suggestion` or `None`
        The suggestion, or `None` for an observation the user made.
    """
    if record is None:
        return None
    return Suggestion(
        reason=record.reason,
        confidence=record.confidence,
        exposure_s=exposure_s or None,
        limiting_magnitude_now=record.limiting_magnitude_now,
        limiting_magnitude_after=record.limiting_magnitude_after,
        noise_reduction_per_hour=record.noise_reduction_per_hour,
        use=record.use,
    )


def _captured(observation: StoredObservation, share: Sequence[FrameRecord]) -> CapturedFrames | None:
    """Count an observation's frames.

    Parameters
    ----------
    observation : `StoredObservation`
        The observation.
    share : `~collections.abc.Sequence` [`FrameRecord`]
        Its frames, oldest first.

    Returns
    -------
    captured : `CapturedFrames` or `None`
        The counts, or `None` with no frames.
    """
    times = [frame.capture.started_at for frame in share if frame.capture.started_at is not None]
    if not times:
        return None
    kept = [frame for frame in share if frame.exclusion is None]
    rows = [row for row in observation.plan.exposures if row.frame_type == FrameType.LIGHT]
    planned = sum(row.count for row in rows)
    return CapturedFrames(
        frame_count=len(share),
        frames_excluded=len(share) - len(kept),
        exposure_s=sum(frame.capture.exposure_s or 0.0 for frame in kept),
        planned_fraction=sum(count_rows(rows, kept)) / planned if planned else None,
        started_at=times[0],
        ended_at=times[-1] + timedelta(seconds=share[-1].capture.exposure_s or 0.0),
    )


def _sent_at(send_id: str) -> datetime | None:
    """Read the time of a send from its id.

    Returns
    -------
    sent : `datetime` or `None`
        The time; `None` for an id that does not start with one.
    """
    try:
        return datetime.strptime(send_id.split("_")[0], "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None


def _is_still_taken(observation: StoredObservation) -> bool:
    """Say whether pictures of an observation may still be taken.

    Parameters
    ----------
    observation : `StoredObservation`
        The observation.

    Returns
    -------
    is_still_taken : `bool`
        `False` once you skipped its target or marked it finished.
    """
    return observation.skipped_at is None and observation.finished_at is None


def _is_done(observation: StoredObservation, share: Sequence[FrameRecord]) -> bool:
    """Say whether every planned exposure is there and was kept.

    Parameters
    ----------
    observation : `StoredObservation`
        The observation.
    share : `~collections.abc.Sequence` [`FrameRecord`]
        Its frames.

    Returns
    -------
    done : `bool`
        `True` when the sky exposures are all kept. Calibration exposures
        never join the target, so they decide only for a plan that has
        nothing else; then the app's own count is used.
    """
    exposures = observation.plan.exposures
    if not exposures:
        return False
    kept = count_rows(exposures, (frame for frame in share if frame.exclusion is None))
    if any(row.frame_type == FrameType.LIGHT for row in exposures):
        return all(
            count >= row.count
            for row, count in zip(exposures, kept, strict=True)
            if row.frame_type == FrameType.LIGHT
        )
    taken = frames_in_flight(observation, share)
    return all(count >= row.count for row, count in zip(exposures, taken, strict=True))


def _whole(value: object) -> int | None:
    """Read a camera setting as a whole number.

    Returns
    -------
    number : `int` or `None`
        `None` when there is none, or it is below zero.
    """
    number = None if value is None else read_number(value)
    return None if number is None or number < 0 else int(number)


def camera_history(
    astrometrics: Astrometrics, cameras: Iterable[str]
) -> tuple[int | None, int | None, float | None]:
    """Say how a camera has taken its light frames: its usual settings.

    The planner does not command the camera, so what it is set to is taken
    from its newest light frame.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle, for the frames.
    cameras : `~collections.abc.Iterable` [`str`]
        Every name of the camera.

    Returns
    -------
    gain, offset : `int` or `None`
        Those of the newest light frame.
    temperature_c : `float` or `None`
        The median sensor temperature on the night of that frame. An older
        night may have been taken at another setting.
    """
    names = {normalize_name(name) for name in cameras}
    try:
        targets = astrometrics.targets.query().items
        captures = [
            frame.capture
            for target in targets
            for frame in target.frames
            if normalize_name(str(frame.capture.camera)) in names
        ]
    except (AttributeError, AstrometricsError, OSError) as error:
        logger.debug("The past frames of a camera could not be read: %s", error)
        captures = []
    dated = [capture for capture in captures if capture.started_at is not None]
    newest = max(dated, key=lambda capture: capture.started_at, default=None)
    night = None if newest is None else observing_night_id(newest.started_at.timestamp())
    temperatures = [
        capture.sensor_temperature_c
        for capture in dated
        if capture.sensor_temperature_c is not None
        and observing_night_id(capture.started_at.timestamp()) == night
    ]
    return (
        None if newest is None else _whole(newest.gain),
        None if newest is None else _whole(newest.offset),
        median(temperatures) if temperatures else None,
    )


def _light_counts(observation: Observation) -> tuple[int, int, float]:
    """Count the pictures of the sky of one observation.

    Darks are taken after all targets, so they count for no target's times.

    Returns
    -------
    planned, taken : `int`
        Pictures planned and taken.
    left_s : `float`
        The time the rest take; 0 for one skipped or left out, of which
        nothing more is taken.
    """
    planned = [row for row in observation.plan.exposures if str(row.frame_type) == "LIGHT"]
    frames = sum(row.count for row in planned)
    gone = observation.status == "incomplete" and (
        observation.reason == "Skipped" or observation.reason in _GIVEN_UP_REASONS
    )
    if observation.remaining is None:
        # Nothing is missing: every row has all its pictures.
        return frames, frames, 0.0
    rows = observation.remaining.exposures
    if not rows:
        return frames, 0, 0.0 if gone else observation.remaining.time_s
    light = [
        left
        for row, left in zip(observation.plan.exposures, rows, strict=False)
        if str(row.frame_type) == "LIGHT"
    ]
    taken = sum(min(left.frames_taken, left.frames_planned) for left in light)
    left_s = sum(left.time_s for left in light)
    return frames, taken, 0.0 if gone else left_s


class ObservationReader:
    """Read observations and schedules with their frames, counts and status.

    Each target's frames are read once, on first use. Make a new reader for
    each operation, so the answers are fresh.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records (`DiskButler.read_plan`).
    frames : `TargetFrameReader`
        Reads the frames of each target.
    now : `datetime`
        The moment to judge against.
    performance_version : `~collections.abc.Callable`, optional
        Reads the version of what `measure_performance` reads for a night.
    measure_performance : `~collections.abc.Callable`, optional
        Says how the equipment did during an observation
        (`PerformanceMeasure`). Observations have no performance without it.
    overheads : `~collections.abc.Callable`, optional
        Gives the time lost between exposures of a length (`OverheadLookup`).
        Without it the design estimates are used.
    telescope : `TelescopeNight`, optional
        The last reading of the night that the telescope runs by itself.
    """

    def __init__(
        self,
        records: PlanRecords,
        frames: TargetFrameReader,
        now: datetime,
        measure_performance: PerformanceMeasure | None = None,
        overheads: Callable[[float], CaptureOverheads] | None = None,
        telescope: TelescopeNight | None = None,
        kept: KeptObservations | None = None,
        performance_version: Callable[[str], Hashable | None] = lambda night: None,
    ) -> None:
        self._kept = kept
        self._performance_version = performance_version
        self.records = records
        self._frames = frames
        self._now = now
        self._measure_performance = measure_performance
        self._overheads = overheads or OverheadLookup(list)
        self._telescope = telescope
        self._shares: dict[tuple[str, str], dict[str, list[FrameRecord]]] = {}
        self._camera_names: dict[str | None, tuple[str, ...]] = {}
        self._histories: dict[tuple[str, ...], tuple[int | None, int | None, float | None]] = {}
        self._matches: dict[CaptureSetting, Any] = {}

    def share_of(self, observation: StoredObservation) -> list[FrameRecord]:
        """Give the frames that belong to an observation.

        Parameters
        ----------
        observation : `StoredObservation`
            The observation.

        Returns
        -------
        frames : `list` [`FrameRecord`]
            Its frames, oldest first, the set-aside ones included. Empty for
            an observation that is not planned or has no night.
        """
        if observation.state != "planned" or observation.night is None:
            return []
        target = fold_target_id(observation.target_id)
        key = (target, observation.night)
        if key not in self._shares:
            schedule = self.records.schedule_for_night(observation.night)
            order = schedule.observation_ids if schedule is not None else []
            siblings = [
                item
                for item in self.records.observations.values()
                if item.state == "planned"
                and item.night == observation.night
                and fold_target_id(item.target_id) == target
            ]
            # One outside the schedule was there before the schedule asked for
            # more, so it comes first.
            siblings.sort(
                key=lambda item: (order.index(item.id) if item.id in order else -1, item.created_at)
            )
            self._shares[key] = share_frames(
                siblings,
                (
                    frame
                    for frame in self._frames.read(observation.target_id).frames
                    if night_of_frame(frame) == observation.night
                ),
            )
        return self._shares[key].get(observation.id, [])

    def missing(self, observation: StoredObservation) -> dict[int, int]:
        """Say how many frames of each row are still to be taken.

        It is what a start sends. Of an observation marked finished, only
        calibration frames are left.

        Parameters
        ----------
        observation : `StoredObservation`
            The observation.

        Returns
        -------
        missing : `dict` [`int`, `int`]
            By the row's place in the plan.
        """
        missing = self._not_taken(observation)
        if observation.finished_at is None:
            return missing
        rows = observation.plan.exposures
        return {place: count for place, count in missing.items() if rows[place].frame_type != FrameType.LIGHT}

    def _not_taken(self, observation: StoredObservation) -> dict[int, int]:
        """Say how many planned frames of each row were not taken.

        It is what the card counts from.

        Parameters
        ----------
        observation : `StoredObservation`
            The observation.

        Returns
        -------
        missing : `dict` [`int`, `int`]
            By the row's place in the plan: from the library, and from what
            the telescope counted of frames the library does not hold yet.
        """
        missing = missing_exposures(observation, self.share_of(observation))
        if observation.night is not None:
            # Calibration frames never join a target: the calibration library
            # counts them.
            for index, row in enumerate(observation.plan.exposures):
                if row.frame_type != FrameType.LIGHT and index in missing:
                    taken = self._frames.calibration_taken(
                        observation.night, row, observation.configuration_id
                    )
                    left = min(missing[index], row.count - taken)
                    if left > 0:
                        missing[index] = left
                    else:
                        del missing[index]
        live = self._telescope
        if live is not None and observation.night != live.night:
            live = None
        counted = self._telescope_counted(observation, live)
        for index, have in counted.items():
            left = min(missing.get(index, 0), observation.plan.exposures[index].count - have)
            if left > 0:
                missing[index] = left
            else:
                missing.pop(index, None)
        if live is None or live.counts is not None:
            return missing
        schedule = self.records.schedule_for_night(observation.night)
        order = schedule.observation_ids if schedule is not None else []
        of_target = sorted(
            (
                item
                for item in self.records.observations.values()
                if item.state == "planned"
                and item.night == observation.night
                and item.target_id == observation.target_id
                and (_is_still_taken(item) or item.id == observation.id)
            ),
            key=lambda item: (order.index(item.id) if item.id in order else -1, item.created_at),
        )
        return with_telescope(missing, observation, of_target, live)

    def _telescope_counted(
        self, observation: StoredObservation, live: TelescopeNight | None
    ) -> dict[int, int]:
        """Give what the telescope counted for each row of an observation.

        A frame that came in and was set aside is taken off again, so that it
        can be taken once more. Once the send's download is complete, nothing
        is kept and the library alone counts.

        Returns
        -------
        counted : `dict` [`int`, `int`]
            Frames by the row's place in the plan.
        """
        if observation.night is None:
            return {}
        counted = dict(observation.telescope_rows or {})
        if live is not None and live.counts is not None:
            for index, have in live.counts.get(observation.id, {}).items():
                counted[index] = max(counted.get(index, 0), have)
        if not counted:
            return {}
        exposures = observation.plan.exposures
        sent = _sent_at(observation.telescope_send or (live.send_id if live is not None else ""))
        bad = count_rows(
            exposures,
            (
                frame
                for frame in self.share_of(observation)
                if frame.exclusion is not None
                and sent is not None
                and frame.capture.started_at is not None
                and frame.capture.started_at >= sent
            ),
        )
        return {
            index: max(min(have, exposures[index].count) - bad[index], 0)
            for index, have in counted.items()
            if index < len(exposures) and exposures[index].frame_type == FrameType.LIGHT
        }

    def _missing_pictures(self, observation: StoredObservation) -> list[int]:
        """List the rows of sky pictures with frames still to take.

        Parameters
        ----------
        observation : `StoredObservation`
            The observation.

        Returns
        -------
        rows : `list` [`int`]
            Their places in the plan. Darks, taken after the night's last
            target, are not among them.
        """
        rows = observation.plan.exposures
        return [index for index in self.missing(observation) if rows[index].frame_type == FrameType.LIGHT]

    def possible_statuses(self, observation: StoredObservation) -> set[str]:
        """List the statuses an observation may have, without its frames.

        Reading frames is the slow part of a list. A past night is over, so
        only the newest observations need their frames to be told apart.

        Parameters
        ----------
        observation : `StoredObservation`
            The observation.

        Returns
        -------
        statuses : `set` [`str`]
            The statuses that `read` may give it.
        """
        if observation.state != "planned":
            return {observation.state}
        if observation.night is None:
            return {"planned"}
        if any(run_is_live(run) for run in observation.runs):
            return {"running"}
        if observation.finished_at is not None:
            return {"complete"}
        if observation.night < current_night(self._now - timedelta(seconds=IMAGING_NOW_WINDOW_SECONDS)):
            return {"complete", "incomplete"}
        return {"planned", "running", "complete", "incomplete"}

    def is_locked(self, observation: StoredObservation) -> bool:
        """Say whether an observation's plan is fixed.

        Parameters
        ----------
        observation : `StoredObservation`
            The observation.

        Returns
        -------
        locked : `bool`
            `True` once it has pictures, in the library or still on the
            telescope computer, or while the app is taking it.
        """
        return any(run_is_live(run) or any(run.frames_taken) for run in observation.runs) or bool(
            self.share_of(observation)
        )

    def _is_the_newest(self, observation: StoredObservation, newest: datetime) -> bool:
        """Say whether no other observation of its schedule has a newer frame.

        Parameters
        ----------
        observation : `StoredObservation`
            The observation.
        newest : `datetime`
            When its newest frame began.

        Returns
        -------
        is_newest : `bool`
            `False` when the app is taking another one, or another one has a
            frame that began later.
        """
        schedule = self.records.schedules.get(observation.schedule_id or "")
        if schedule is None:
            return True
        for other_id in schedule.observation_ids:
            other = self.records.observations.get(other_id)
            if other is None or other.id == observation.id:
                continue
            if any(run_is_live(run) for run in other.runs):
                return False
            share = self.share_of(other)
            if share and share[-1].capture.started_at > newest:
                return False
        return True

    def _status(self, observation: StoredObservation, captured: CapturedFrames | None) -> tuple[str, str]:
        """Name an observation's status and say why.

        Parameters
        ----------
        observation : `StoredObservation`
            The observation.
        captured : `CapturedFrames` or `None`
            Its counts.

        Returns
        -------
        status, reason : `str`, `str`
            The status, and one sentence for the user (it may be empty for a
            plan that waits).
        """
        if observation.state != "planned":
            return observation.state, "" if observation.suggestion is None else observation.suggestion.reason
        if observation.night is None:
            return "planned", ""
        share = self.share_of(observation)
        if any(run_is_live(run) for run in observation.runs):
            return "running", "The app is taking it now."
        if observation.finished_at is not None:
            return "complete", ""
        if _is_done(observation, share):
            return "complete", "Every planned exposure was taken."
        if self._has_all_calibration(observation):
            are_darks = all(row.frame_type == FrameType.DARK for row in observation.plan.exposures)
            return "complete", f"Every {'dark' if are_darks else 'calibration'} frame was taken."
        if observation.skipped_at is not None:
            return "incomplete", "Skipped"
        telescope = self._telescope
        # What the telescope was sent, it counts itself.
        under_way = observation.telescope_send is not None
        if telescope is not None and observation.night == telescope.night:
            sent = telescope.sent_ids is None or observation.id in telescope.sent_ids
            # Darks alone are not taken with the sky pictures.
            lights = any(row.frame_type == FrameType.LIGHT for row in observation.plan.exposures)
            if sent and lights and not self._missing_pictures(observation):
                return "complete", "Every planned exposure was taken. Waiting for download."
            if telescope.current_ids is None:
                taken_now = observation.target_id == telescope.current_target_id
            else:
                taken_now = observation.id in telescope.current_ids
                under_way = under_way or (bool(telescope.current_ids) and not taken_now)
            if taken_now:
                return "running", "The telescope is taking it now."
            why = telescope.left_out.get(observation.target_id)
            of_this_send = sent or observation.target_id not in telescope.sent_targets
            # A skip is stored with the observation; a new one is not skipped.
            if why and why != "was skipped" and of_this_send:
                return "incomplete", _left_out_word(why)
        newest = share[-1].capture.started_at if share else None
        if (
            newest is not None
            and not under_way
            and (self._now - newest).total_seconds() <= IMAGING_NOW_WINDOW_SECONDS
            and self._is_the_newest(observation, newest)
        ):
            return "running", "A picture arrived a few minutes ago."
        exposures = observation.plan.exposures
        if captured is not None and not exposures:
            return "complete", "Taken without a plan."
        note = self._frames.read(observation.target_id).note
        planned = sum(row.count for row in exposures)
        coming = sum(frames_in_flight(observation, share))
        have = sum(count_rows(exposures, (frame for frame in share if frame.exclusion is None))) + coming
        if observation.telescope_rows:
            # The same count as the card's.
            have = planned - sum(self.missing(observation).values())
            lights = any(row.frame_type == FrameType.LIGHT for row in exposures)
            if lights and not self._missing_pictures(observation):
                return "complete", "Every planned exposure was taken. Waiting for download."
        stop_reason = observation.runs[-1].stop_reason if observation.runs else ""
        if stop_reason:
            return "incomplete", f"{stop_reason} {have} of {planned} exposures were taken."
        waiting = f"The app took {coming} pictures that are not in the library yet." if coming else ""
        if coming and have >= planned:
            # The app shows these first words in place of "Planned".
            waiting = f"Waiting for download. {waiting}"
        if observation.night < current_night(self._now):
            if note:
                return "incomplete", note
            if waiting:
                return "incomplete", waiting
            if have:
                return "incomplete", f"The night ended after {have} of {planned} exposures."
            return "incomplete", "No picture was taken that night."
        if not exposures:
            return "planned", ""
        return "planned", note or waiting

    def _performance(
        self, observation: StoredObservation, share: Sequence[FrameRecord]
    ) -> ObservationPerformance | None:
        """Say how the equipment did during an observation's exposures.

        Parameters
        ----------
        observation : `StoredObservation`
            The observation.
        share : `~collections.abc.Sequence` [`FrameRecord`]
            Its frames.

        Returns
        -------
        performance : `ObservationPerformance` or `None`
            The values, or `None` with no frames.
        """
        if self._measure_performance is None or observation.night is None or not share:
            return None
        others = [
            frame
            for other in self.records.observations.values()
            if other.night == observation.night and other.id != observation.id
            for frame in self.share_of(other)
        ]
        return self._measure_performance(observation.night, observation.target_id, share, others)

    @cached_property
    def _calibration(self) -> tuple[list[Any], list[Any]] | None:
        """The dark and flat sets that hold frames, or `None` when unread."""
        try:
            library = self._frames.astrometrics.calibration
            darks, flats = (
                [found for found in library.query(kind) if found.frame_count] for kind in ("dark", "flat")
            )
        except (AttributeError, AstrometricsError, OSError) as error:
            logger.warning("The calibration frames could not be read, so none is called missing: %s", error)
            return None
        return darks, flats

    def _cameras(self, configuration_id: str | None) -> tuple[str, ...]:
        """Give every name of the camera an observation is planned for.

        Returns
        -------
        names : `tuple` [`str`, ...]
            Empty when it is not known.
        """
        if configuration_id not in self._camera_names:
            try:
                equipment = self._frames.astrometrics.equipment
                setup = equipment.get(configuration_id) if configuration_id else equipment.get_default()
                camera = None if setup is None else setup.camera
                names = () if camera is None else (camera.name, *getattr(camera, "aliases", ()))
            except (AttributeError, AstrometricsError, OSError) as error:
                logger.debug("The camera of a plan could not be read: %s", error)
                names = ()
            self._camera_names[configuration_id] = names
        return self._camera_names[configuration_id]

    @cached_property
    def _flat_exposures(self) -> dict[str, list[float]]:
        """The exposures of the library's flats, by their filter."""
        found: dict[str, list[float]] = defaultdict(list)
        try:
            for frame in self._frames.astrometrics.calibration.frames.query(kind="flat"):
                exposure_s = frame.capture.exposure_s
                if exposure_s is not None and exposure_s > 0:
                    found[filter_name(frame.capture.filter)].append(float(exposure_s))
        except (AttributeError, AstrometricsError, OSError) as error:
            logger.debug("The flats could not be listed: %s", error)
        return dict(found)

    def _camera_history(self, cameras: tuple[str, ...]) -> tuple[int | None, int | None, float | None]:
        """Give `_read_camera_history`, kept until any target changes.

        Returns
        -------
        history : `tuple`
            As `_read_camera_history`.
        """
        if self._kept is None:
            return self._read_camera_history(cameras)
        return self._kept.library_wide(
            ("camera history", cameras), partial(self._read_camera_history, cameras)
        )

    def _read_camera_history(self, cameras: tuple[str, ...]) -> tuple[int | None, int | None, float | None]:
        """Say how a camera has taken its light frames.

        The planner does not command the camera, so what it is set to is taken
        from its newest light frame.

        Returns
        -------
        gain, offset : `int` or `None`
            Those of the newest light frame.
        temperature_c : `float` or `None`
            The median sensor temperature on the night of that frame. An
            older night may have been taken at another setting.
        """
        if cameras not in self._histories:
            self._histories[cameras] = camera_history(self._frames.astrometrics, cameras)
        return self._histories[cameras]

    def _match_settings(self, settings: list[CaptureSetting]) -> list[Any]:
        """Ask which calibration the stacker would use, each setting once.

        Returns
        -------
        answers : `list` [`CalibrationMatch`]
            In the order of `settings`.
        """
        new = list(dict.fromkeys(setting for setting in settings if setting not in self._matches))
        if new:
            found = self._frames.astrometrics.calibration.match(new)
            self._matches.update(zip(new, found, strict=True))
        return [self._matches[setting] for setting in settings]

    def _telescope_name(self, configuration_id: str | None) -> str | None:
        """Name the telescope an observation is planned for.

        Returns
        -------
        name : `str` or `None`
            `None` when it is not known.
        """
        try:
            equipment = self._frames.astrometrics.equipment
            setup = equipment.get(configuration_id) if configuration_id else equipment.get_default()
        except (AttributeError, AstrometricsError, OSError) as error:
            logger.debug("The telescope of a plan could not be read: %s", error)
            return None
        return getattr(getattr(setup, "telescope", None), "name", None)

    def _missing_calibration(self, observation: StoredObservation) -> list[ExposureRequest]:
        """List the dark and flat rows an observation lacks.

        Returns
        -------
        rows : `list` [`ExposureRequest`]
            Empty also when the library cannot be read or the camera is not
            known.
        """
        if not any(row.frame_type == FrameType.LIGHT for row in observation.plan.exposures):
            return []
        cameras = self._cameras(observation.configuration_id)
        if not cameras or self._calibration is None:
            return []
        config = getattr(self._frames.astrometrics, "config", None)
        if config is None:
            return []
        darks, flats = self._calibration
        gain, offset, temperature_c = self._camera_history(cameras)
        try:
            return self._missing_rows(observation, cameras, temperature_c, darks, flats, gain, offset, config)
        except (AttributeError, AstrometricsError, OSError) as error:
            logger.warning("The calibration could not be matched, so none is called missing: %s", error)
            return []

    def _has_all_calibration(self, observation: StoredObservation) -> bool:
        """Say whether an observation of calibration alone has all of it.

        Calibration frames never join the target, so the calibration library's
        frames of its night decide, by the same rule as for a night's own.

        Parameters
        ----------
        observation : `StoredObservation`
            The observation.

        Returns
        -------
        has_all : `bool`
            `False` also for a plan with any light row.
        """
        rows = observation.plan.exposures
        night = observation.night
        configuration_id = observation.configuration_id
        return (
            night is not None
            and bool(rows)
            and all(row.frame_type != FrameType.LIGHT for row in rows)
            and all(self._frames.calibration_taken(night, row, configuration_id) >= row.count for row in rows)
        )

    def _night_darks(self, observation: StoredObservation) -> list[ExposureRequest]:
        """Give the calibration rows of the observation's night itself.

        Returns
        -------
        rows : `list` [`ExposureRequest`]
            Empty for an observation that is in no schedule of its night.
        """
        if observation.night is None:
            return []
        schedule = self.records.schedule_for_night(observation.night)
        if schedule is None or observation.id not in schedule.observation_ids:
            return []
        return list(schedule.calibration)

    def _missing_rows(
        self,
        observation: StoredObservation,
        cameras: tuple[str, ...],
        temperature_c: float | None,
        darks: list[Any],
        flats: list[Any],
        gain: int | None,
        offset: int | None,
        config: Any,
    ) -> list[ExposureRequest]:
        """Ask the stacker's rule about each light row of an observation.

        Returns
        -------
        rows : `list` [`ExposureRequest`]
            The missing dark and flat rows.
        """
        return missing_calibration(
            [*observation.plan.exposures, *self._night_darks(observation)],
            cameras,
            temperature_c,
            self._match_settings,
            darks,
            flats,
            config.get_minimum_calibration_frames(),
            gain=gain,
            offset=offset,
            telescope=self._telescope_name(observation.configuration_id),
            flat_exposures_s=self._flat_exposures,
        )

    def read(self, observation: StoredObservation) -> Observation:
        """Give the observation a caller gets, from memory when unchanged.

        Parameters
        ----------
        observation : `StoredObservation`
            The stored observation.

        Returns
        -------
        observation : `Observation`
            The record with its frames, counts and status.
        """
        with one_reading():
            if self._kept is None:
                made = self._build(observation)
            else:
                tonight = current_night(self._now)
                made = self._kept.read(
                    self.records, observation, self._now, tonight, self._telescope, self._build
                )
            return self._complete(observation, made)

    def _complete(self, observation: StoredObservation, made: Observation) -> Observation:
        """Add what also depends on other targets.

        The calibration that is missing depends on the camera's newest frames,
        and the performance on the other targets of the night.

        Parameters
        ----------
        observation : `StoredObservation`
            The stored observation.
        made : `Observation`
            The rest of it, the caller's own copy.

        Returns
        -------
        observation : `Observation`
            The whole record.
        """
        calibration = partial(self._missing_calibration, observation)
        performance = partial(self._performance, observation, made.frames)
        is_measured = made.status != "running"
        if self._kept is None:
            made.missing_calibration = calibration()
            made.performance = performance() if is_measured else None
            return made
        made.missing_calibration = self._kept.add_on(
            "calibration",
            observation.id,
            self._camera_history(self._cameras(observation.configuration_id)),
            calibration,
        )
        if is_measured:
            night = None if observation.night is None else self._performance_version(observation.night)
            versions = tuple(
                self._kept.target_version(target_id)
                for target_id in sorted({
                    other.target_id
                    for other in self.records.observations.values()
                    if observation.night is not None and other.night == observation.night
                })
            )
            made.performance = self._kept.add_on(
                "performance",
                observation.id,
                None if night is None or None in versions else (night, versions),
                performance,
            )
        return made

    def _build(self, observation: StoredObservation) -> Observation:
        """Build the observation a caller gets.

        Parameters
        ----------
        observation : `StoredObservation`
            The stored observation.

        Returns
        -------
        observation : `Observation`
            The record with its frames, counts and status.
        """
        share = self.share_of(observation)
        captured = _captured(observation, share)
        status, reason = self._status(observation, captured)
        missing = self._not_taken(observation)
        remaining = remaining_time(observation, missing, self._overheads, self._now)
        telescope = self._telescope
        counted = observation.telescope_rows is not None or (
            telescope is not None and observation.night == telescope.night
        )
        has_all_calibration = self._has_all_calibration(observation)
        is_full = has_all_calibration or (
            observation.finished_at is None and not missing and counted and not _is_done(observation, share)
        )
        if is_full and observation.plan.exposures:
            # Status and counts come from the same reading: every row is full,
            # though the library does not hold the pictures yet, or files darks
            # apart from the target.
            rows = [
                RemainingExposure(
                    filter=row.filter,
                    exposure_s=row.exposure_s,
                    frames_taken=row.count,
                    frames_planned=row.count,
                    time_s=0.0,
                )
                for row in observation.plan.exposures
            ]
            remaining = RemainingTime(time_s=0.0, exposures=rows)
        if remaining is not None and not _is_still_taken(observation):
            # What was not taken is still counted, but takes no time tonight.
            rows = [row.model_copy(update={"time_s": 0.0}) for row in remaining.exposures]
            remaining = remaining.model_copy(update={"time_s": 0.0, "exposures": rows})
        made = Observation(
            id=observation.id,
            target_id=observation.target_id,
            configuration_id=observation.configuration_id,
            night=observation.night,
            status=status,
            reason=reason,
            plan=observation.plan.model_copy(deep=True),
            captured=captured,
            remaining=remaining,
            suggestion=_shown_suggestion(observation.suggestion, observation.plan.exposure_s),
            notes=observation.notes,
            job_id=observation.job_id,
            created_at=observation.created_at,
            revision=observation.revision,
            frames=share,
        )
        made.light_frames, made.light_frames_taken, made.light_left_s = _light_counts(made)
        return made

    def _own_darks_status(
        self, schedule: StoredSchedule, observations: Sequence[Observation], night_over: bool
    ) -> tuple[str, str] | None:
        """Name the status that a night has from its own calibration.

        It decides when no picture of the sky is planned: a night of
        calibration alone. With pictures planned the observations decide, as
        the calibration rows of a light observation do not change its status.

        Parameters
        ----------
        schedule : `StoredSchedule`
            The stored schedule.
        observations : `~collections.abc.Sequence` [`Observation`]
            Its observations, as read.
        night_over : `bool`
            Whether its night is past.

        Returns
        -------
        status : `tuple` [`str`, `str`] or `None`
            The status and its sentence. `None` when the observations decide,
            also once the night's calibration is taken and there are
            observations.
        """
        rows = [item.plan.exposures for item in observations]
        only_calibration = all(
            plan and all(row.frame_type != FrameType.LIGHT for row in plan) for plan in rows
        )
        if not schedule.calibration or not only_calibration:
            return None
        status, reason = self._darks_status(schedule, night_over)
        return None if status == "complete" and observations else (status, reason)

    def _darks_status(self, schedule: StoredSchedule, night_over: bool) -> tuple[str, str]:
        """Name the status of a night from the calibration that is there.

        Parameters
        ----------
        schedule : `StoredSchedule`
            The stored schedule.
        night_over : `bool`
            Whether its night is past.

        Returns
        -------
        status, reason : `str`, `str`
            The status, and one sentence for the user. Darks and biases that
            were not taken move to a later night, so a night is never
            incomplete for them. Flats do not move on.
        """
        taken = [self._frames.own_calibration_taken(schedule, row) for row in schedule.calibration]
        short = [row for row, have in zip(schedule.calibration, taken, strict=True) if have < row.count]
        if night_over and any(row.frame_type == FrameType.FLAT for row in short):
            return "incomplete", "Flats not taken do not move to a later night."
        kind = "dark" if self._is_about_darks(schedule) else "calibration"
        if schedule.calibration_moved_on:
            return "complete", f"{kind.capitalize()} frames not taken moved on to a later night."
        if not short:
            return "complete", f"Every {kind} frame was taken."
        return "planned", f"The {kind} frames not taken move on to the next night." if night_over else ""

    def _is_about_darks(self, schedule: StoredSchedule) -> bool:
        """Say whether a night's own calibration is, and was, darks alone.

        Parameters
        ----------
        schedule : `StoredSchedule`
            The stored schedule.

        Returns
        -------
        is_about_darks : `bool`
            `False` when it holds a flat or bias, or a bias that it did not
            take moved on to a later night.
        """
        moved = [
            item.row
            for other in self.records.schedules.values()
            if other.night > schedule.night
            for item in other.carried_calibration
            if item.since_night <= schedule.night
        ]
        return all(row.frame_type == FrameType.DARK for row in [*schedule.calibration, *moved])

    def read_schedule(self, schedule: StoredSchedule) -> ObservationSchedule:
        """Build the schedule a caller gets.

        Parameters
        ----------
        schedule : `StoredSchedule`
            The stored schedule.

        Returns
        -------
        schedule : `ObservationSchedule`
            The record with its observations and status.
        """
        with one_reading():
            observations = [
                self.read(self.records.observations[key])
                for key in schedule.observation_ids
                if key in self.records.observations
                and (schedule.state == "planned" or self.records.observations[key].state == "suggested")
            ]
        statuses = {observation.status for observation in observations}
        night_over = schedule.night < current_night(self._now)
        if schedule.state == "suggested":
            status, reason = "suggested", "These fit into the dark hours of the night."
        elif "running" in statuses:
            status, reason = "running", ""
        elif (own := self._own_darks_status(schedule, observations, night_over)) is not None:
            status, reason = own
        elif statuses == {"complete"}:
            status, reason = "complete", "Every observation is complete."
        elif schedule.calibration_moved_on and not observations:
            kind = "dark" if self._is_about_darks(schedule) else "calibration"
            status, reason = "complete", f"Its {kind} frames moved on to a later night."
        elif night_over and not observations:
            status, reason = "incomplete", "The night passed with nothing planned."
        elif night_over or "incomplete" in statuses:
            done = sum(observation.status == "complete" for observation in observations)
            status, reason = "incomplete", f"{done} of {len(observations)} observations are complete."
        else:
            status, reason = "planned", ""
        checklist = [item.model_copy(deep=True) for item in schedule.checklist]
        if not all(item.label for item in checklist):
            from wayfindinglib.shared.calibration_checklist import CHECKLIST_PURPOSES

            for item in checklist:
                item.label = item.label or CHECKLIST_PURPOSES.get(item.rule, item.rule)
        return ObservationSchedule(
            id=schedule.id,
            night=schedule.night,
            configuration_id=schedule.configuration_id,
            status=status,
            reason=(schedule.reason if status != "complete" else "") or reason,
            observations=observations,
            calibration=[row.model_copy() for row in schedule.calibration],
            checklist=checklist,
            weather=list(schedule.weather),
            faults=list(schedule.faults),
            job_id=schedule.job_id,
            created_at=schedule.created_at,
            revision=schedule.revision,
        )


def _needs_one_of(observation: StoredObservation, frames: Iterable[FrameRecord]) -> bool:
    """Say whether a plan asks for at least one of some frames.

    Parameters
    ----------
    observation : `StoredObservation`
        The planned observation.
    frames : `~collections.abc.Iterable` [`FrameRecord`]
        The frames.

    Returns
    -------
    needs : `bool`
        `True` when a frame that is newer than the observation has the
        settings of one of its rows.
    """
    return any(
        frame.capture.started_at is not None
        and frame.capture.started_at >= observation.created_at
        and frame_matches_request(frame, row)
        for frame in frames
        for row in observation.plan.exposures
    )


def record_captured_observations(
    butler: DiskButler, astrometrics: Astrometrics, target_ids: Iterable[str], now: datetime
) -> list[str]:
    """Give each night a target was photographed an observation.

    A night that has an observation of the target with that equipment is left
    alone. Otherwise the oldest planned observation of the target that has no
    night yet gets the night, if it needs one of the frames. Otherwise a new
    observation with no plan is stored. Calling it again changes nothing.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    astrometrics : `Astrometrics`
        The science library handle, for the frames.
    target_ids : `~collections.abc.Iterable` [`str`]
        The targets to look at.
    now : `datetime`
        The creation time of a new observation.

    Returns
    -------
    observation_ids : `list` [`str`]
        The observations that got a night or were added.
    """
    reader = TargetFrameReader(astrometrics)
    nights: dict[tuple[str, str, str | None], list[FrameRecord]] = defaultdict(list)
    for target_id in target_ids:
        for frame in reader.read(target_id).frames:
            night = night_of_frame(frame)
            if night is not None:
                nights[target_id, night, frame.configuration_id].append(frame)

    def without_observation(records: PlanRecords) -> list[tuple[str, str, str | None]]:
        """List the nights that no observation stands for.

        Returns
        -------
        keys : `list`
            The target, night and equipment of each, oldest night first.
        """
        held = {
            (fold_target_id(item.target_id), item.night, item.configuration_id)
            for item in records.observations.values()
            if item.state == "planned" and item.night is not None
        }
        return sorted(
            (
                key
                for key in nights
                if not {(fold_target_id(key[0]), key[1], key[2]), (fold_target_id(key[0]), key[1], None)}
                & held
            ),
            key=lambda key: (key[1], key[0], key[2] or ""),
        )

    if not without_observation(butler.read_plan()):
        return []

    def fill(records: PlanRecords) -> list[str]:
        """Give each of those nights an observation.

        Returns
        -------
        observation_ids : `list` [`str`]
            The changed and added observations.
        """
        written = []
        for target_id, night, configuration_id in without_observation(records):
            waiting = sorted(
                (
                    item
                    for item in records.observations.values()
                    if item.state == "planned"
                    and item.night is None
                    and fold_target_id(item.target_id) == fold_target_id(target_id)
                    and item.configuration_id in (configuration_id, None)
                ),
                key=lambda item: item.created_at,
            )
            chosen = next(
                (item for item in waiting if _needs_one_of(item, nights[target_id, night, configuration_id])),
                None,
            )
            if chosen is None:
                chosen = StoredObservation(id=str(uuid.uuid4()), target_id=target_id, created_at=now)
                records.observations[chosen.id] = chosen
            else:
                chosen.revision += 1
            chosen.night = night
            chosen.configuration_id = configuration_id
            written.append(chosen.id)
        return written

    return plan_store.change(butler, fill)
