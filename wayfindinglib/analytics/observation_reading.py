"""Purpose: Build observations and packages from what is stored and captured.

Description: `ObservationReader` turns a stored observation into the
`Observation` a caller gets. It adds the observation's share of the frames
(`wayfindinglib.analytics.frame_sharing`), counts them, says what is left and
how long it takes (`wayfindinglib.analytics.remaining_time`), and names the
status:

* ``complete``: every planned exposure is there and was kept, or frames were
  taken without a plan.
* ``running``: the app is taking it, or a frame of it began less than
  `IMAGING_NOW_WINDOW_SECONDS` ago. While Ekos works through a package, only
  the observation with the newest frame runs.
* ``incomplete``: it was stopped, or its night is over, with something missing.
* ``planned``, ``suggested`` and ``dismissed`` otherwise, as stored.

A package's status follows from its observations. Nothing here is stored.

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
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from functools import cached_property
from statistics import median
from typing import Any

from astrometricslib import Astrometrics, FrameRecord
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.analytics.calibration_matching import filter_name, missing_calibration, read_number
from wayfindinglib.analytics.capture_history import normalize_name
from wayfindinglib.analytics.frame_sharing import (
    TargetFrameReader,
    count_rows,
    frame_matches_request,
    frames_in_flight,
    missing_exposures,
    night_of_frame,
    run_is_live,
    share_frames,
)
from wayfindinglib.analytics.kept_observations import KeptObservations
from wayfindinglib.analytics.remaining_time import (
    OverheadLookup,
    TelescopeNight,
    remaining_time,
    with_telescope,
)
from wayfindinglib.analytics.result_quality.capture_overheads import CaptureOverheads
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
from wayfindinglib.models.planning.observation_package import ObservationPackage
from wayfindinglib.models.planning.stored_plan import (
    StoredObservation,
    StoredPackage,
    SuggestionRecord,
)
from wayfindinglib.models.session.equipment_performance import ObservationPerformance

__all__ = [
    "IMAGING_NOW_WINDOW_SECONDS",
    "ObservationReader",
    "PerformanceMeasure",
    "current_night",
    "fold_target_id",
    "record_captured_observations",
]

logger = logging.getLogger(__name__)

IMAGING_NOW_WINDOW_SECONDS = 600.0
"""An observation is being taken when its newest frame began this recently.

600 s covers the longest sub-exposure the library plans for (300 s) plus the
download, dither settle and autofocus time that follows it (about 150 s, see
`wayfindinglib.analytics.result_quality.capture_overheads`), with a margin of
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


class ObservationReader:
    """Read observations and packages with their frames, counts and status.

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
    ) -> None:
        self._kept = kept
        self.records = records
        self._frames = frames
        self._now = now
        self._measure_performance = measure_performance
        self._overheads = overheads or OverheadLookup(list)
        self._telescope = telescope
        self._shares: dict[tuple[str, str], dict[str, list[FrameRecord]]] = {}
        self._camera_names: dict[str | None, tuple[str, ...]] = {}
        self._histories: dict[tuple[str, ...], tuple[int | None, int | None, float | None]] = {}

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
            package = self.records.package_for_night(observation.night)
            order = package.observation_ids if package is not None else []
            siblings = [
                item
                for item in self.records.observations.values()
                if item.state == "planned"
                and item.night == observation.night
                and fold_target_id(item.target_id) == target
            ]
            # One outside the package was there before the package asked for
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

        It is what the card shows and what a start sends.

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
            # Darks never join a target: the calibration library counts them.
            for index, row in enumerate(observation.plan.exposures):
                if row.frame_type == FrameType.DARK and index in missing:
                    left = min(missing[index], row.count - self._frames.darks_taken(observation.night, row))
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
        package = self.records.package_for_night(observation.night)
        order = package.observation_ids if package is not None else []
        of_target = sorted(
            (
                item
                for item in self.records.observations.values()
                if item.state == "planned"
                and item.night == observation.night
                and item.target_id == observation.target_id
                and (item.skipped_at is None or item.id == observation.id)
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
        """Say whether no other observation of its package has a newer frame.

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
        package = self.records.packages.get(observation.package_id or "")
        if package is None:
            return True
        for other_id in package.observation_ids:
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
        if _is_done(observation, share):
            return "complete", "Every planned exposure was taken."
        if observation.skipped_at is not None:
            rows = observation.plan.exposures
            missing = self.missing(observation)
            light = [index for index, row in enumerate(rows) if row.frame_type == FrameType.LIGHT]
            planned = sum(rows[index].count for index in light)
            have = planned - sum(missing.get(index, 0) for index in light)
            return "incomplete", f"Skipped by you after {have} of {planned} pictures."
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
                return "incomplete", f"Left out tonight: it {why}."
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
            names = {normalize_name(name) for name in cameras}
            try:
                targets = self._frames.astrometrics.targets.query().items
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
            self._histories[cameras] = (
                None if newest is None else _whole(newest.gain),
                None if newest is None else _whole(newest.offset),
                median(temperatures) if temperatures else None,
            )
        return self._histories[cameras]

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
        return missing_calibration(
            observation.plan.exposures,
            cameras,
            temperature_c,
            darks,
            flats,
            config.get_minimum_calibration_frames(),
            gain=gain,
            offset=offset,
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
        if self._kept is None:
            return self._build(observation)
        tonight = current_night(self._now)
        return self._kept.read(self.records, observation, self._now, tonight, self._telescope, self._build)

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
        missing = self.missing(observation)
        remaining = remaining_time(observation, missing, self._overheads, self._now)
        telescope = self._telescope
        counted = observation.telescope_rows is not None or (
            telescope is not None and observation.night == telescope.night
        )
        if not missing and counted and observation.plan.exposures and not _is_done(observation, share):
            # Status and counts come from the same reading: every row is full,
            # though the library does not hold the pictures yet.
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
        if remaining is not None and observation.skipped_at is not None:
            # What was not taken is still counted, but takes no time tonight.
            rows = [row.model_copy(update={"time_s": 0.0}) for row in remaining.exposures]
            remaining = remaining.model_copy(update={"time_s": 0.0, "exposures": rows})
        return Observation(
            id=observation.id,
            target_id=observation.target_id,
            configuration_id=observation.configuration_id,
            package_id=observation.package_id,
            night=observation.night,
            status=status,
            reason=reason,
            plan=observation.plan.model_copy(deep=True),
            captured=captured,
            remaining=remaining,
            missing_calibration=self._missing_calibration(observation),
            performance=None if status == "running" else self._performance(observation, share),
            suggestion=_shown_suggestion(observation.suggestion, observation.plan.exposure_s),
            notes=observation.notes,
            job_id=observation.job_id,
            created_at=observation.created_at,
            revision=observation.revision,
            frames=share,
        )

    def read_package(self, package: StoredPackage) -> ObservationPackage:
        """Build the package a caller gets.

        Parameters
        ----------
        package : `StoredPackage`
            The stored package.

        Returns
        -------
        package : `ObservationPackage`
            The record with its observations and status.
        """
        observations = [
            self.read(self.records.observations[key])
            for key in package.observation_ids
            if key in self.records.observations
            and (package.state == "planned" or self.records.observations[key].state == "suggested")
        ]
        statuses = {observation.status for observation in observations}
        night_over = package.night < current_night(self._now)
        if package.state == "suggested":
            status, reason = "suggested", "These fit into the dark hours of the night."
        elif "running" in statuses:
            status, reason = "running", ""
        elif statuses == {"complete"}:
            status, reason = "complete", "Every observation is complete."
        elif night_over and not observations:
            status, reason = "incomplete", "The night passed with nothing planned."
        elif night_over or "incomplete" in statuses:
            done = sum(observation.status == "complete" for observation in observations)
            status, reason = "incomplete", f"{done} of {len(observations)} observations are complete."
        else:
            status, reason = "planned", ""
        checklist = [item.model_copy(deep=True) for item in package.checklist]
        if not all(item.label for item in checklist):
            from wayfindinglib.analytics.calibration_checklist import CHECKLIST_PURPOSES

            for item in checklist:
                item.label = item.label or CHECKLIST_PURPOSES.get(item.rule, item.rule)
        return ObservationPackage(
            id=package.id,
            night=package.night,
            configuration_id=package.configuration_id,
            status=status,
            reason=(package.reason if status != "complete" else "") or reason,
            observations=observations,
            checklist=checklist,
            weather=list(package.weather),
            faults=list(package.faults),
            job_id=package.job_id,
            created_at=package.created_at,
            revision=package.revision,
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

    return butler.change_plan(fill)
