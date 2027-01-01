"""Purpose: Say which frames belong to which observation of a night.

Description: A target may be photographed twice in one night, as two
observations. Each frame then counts for one of them only. `share_frames`
applies these rules, in this order:

1. A frame that began while the app was taking an observation belongs to that
   observation.
2. Any other frame, such as one from Ekos, goes in time order to the first
   observation that still needs a frame like it: a light frame with the row's
   filter, exposure, gain, offset and binning.
3. A frame that no observation needs goes with the frame before it, or with
   the first observation when there is none before it.
4. A frame that was set aside later keeps its place, so excluding a frame
   never moves another one.

An observation needs no frame that is older than the observation itself.
Otherwise a target added again, to take more of it, would be filled at once
with the frames that are already there.

`count_rows` says how much of a plan the frames of an observation fill, and
`missing_exposures` what the app still has to take. Everything here is a plain
calculation: `TargetFrameReader` is the one place that reads the library.
"""

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from typing import Any

import psutil

from astrometricslib import Astrometrics, FilterType, FrameRecord, Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError, NotFoundError
from astrometricslib.parameters import resolve_parameter
from wayfindinglib.models.planning.observation import ExposureRequest, FrameType
from wayfindinglib.models.planning.stored_plan import ObservationRun, StoredObservation, StoredSchedule
from wayfindinglib.shared.calibration_matching import same_calibration
from wayfindinglib.shared.capture_overheads import EXPOSURE_MATCH_SECONDS

__all__ = [
    "SetAsideFrames",
    "TargetFrameReader",
    "TargetFrames",
    "count_rows",
    "frame_matches_request",
    "frames_in_flight",
    "missing_exposures",
    "night_of_frame",
    "normalize_filter",
    "run_is_live",
    "share_frames",
]

logger = logging.getLogger(__name__)

_FLATS_AFTER_THE_NIGHT = timedelta(hours=6)
"""How long after an observing night ends its flats may still be taken. A night
ends at noon, so until six in the evening of the next day. Later ones belong to
the next night: the camera may have been turned by then."""


def normalize_filter(value: Any) -> str:
    """Name a filter the same way however it was spelled.

    "L", "Lum", "Luminance" and `FilterType.L` all give the same text.

    Parameters
    ----------
    value : `Any`
        A `FilterType`, or the filter's name or value as text.

    Returns
    -------
    filter_text : `str`
        The folded name of the matching `FilterType` value, or the folded
        text when no `FilterType` matches. ``"none"`` for no filter.
    """
    if value is None:
        return str(FilterType.NONE.value).casefold()
    if isinstance(value, FilterType):
        return str(value.value).casefold()
    text = str(value).strip()
    for lookup in (
        lambda: FilterType[text],
        lambda: FilterType(text),
        lambda: FilterType[text.upper()],
        lambda: FilterType(text.title()),
    ):
        try:
            return str(lookup().value).casefold()
        except KeyError, ValueError:
            continue
    # The names a frame's header may use, as the library reads them.
    try:
        return str(FrameRecord(path="", capture={"filter": text}).capture.filter.value).casefold()
    except ValueError:
        return text.casefold()


def _number(text: Any) -> float | None:
    """Read a number from a frame field kept as text.

    Parameters
    ----------
    text : `Any`
        The field, such as ``"120"`` or ``"120.0"``.

    Returns
    -------
    number : `float` or `None`
        The number, or `None` when the text is not one.
    """
    try:
        return float(str(text).strip())
    except TypeError, ValueError:
        return None


def frame_matches_request(frame: FrameRecord, request: ExposureRequest) -> bool:
    """Say whether a frame has the settings that a row of a plan asks for.

    A setting the frame does not record is unknown and matches; a recorded one
    that differs does not.

    Parameters
    ----------
    frame : `FrameRecord`
        The captured frame.
    request : `ExposureRequest`
        The row.

    Returns
    -------
    matches : `bool`
        `True` for a light row with the frame's filter and length (within
        `EXPOSURE_MATCH_SECONDS`), and with its gain, offset and binning
        where the row names them and the frame records them.
    """
    if request.frame_type != FrameType.LIGHT:
        return False
    if normalize_filter(frame.capture.filter) != normalize_filter(request.filter):
        return False
    length = _number(frame.capture.exposure_s)
    if length is None or abs(length - request.exposure_s) > resolve_parameter(EXPOSURE_MATCH_SECONDS).value:
        return False
    for wanted, found in (
        (request.gain, _number(frame.capture.gain)),
        (request.offset, _number(frame.capture.offset)),
        (request.binning, _number(frame.capture.binning)),
    ):
        if wanted is not None and found is not None and abs(found - wanted) > 1e-6:
            return False
    return True


def night_of_frame(frame: FrameRecord) -> str | None:
    """Name the observing night a frame was taken in.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame.

    Returns
    -------
    night : `str` or `None`
        The night, ``YYYY-MM-DD``, or `None` when the frame has no time.
    """
    started = frame.capture.started_at
    return None if started is None else observing_night_id(started.timestamp())


def run_is_live(run: ObservationRun) -> bool:
    """Say whether the app is taking an observation in this run now.

    Parameters
    ----------
    run : `ObservationRun`
        The run.

    Returns
    -------
    live : `bool`
        `True` for an open run whose program still exists. A run left open by
        a program that crashed has ended.
    """
    return run.is_open and psutil.pid_exists(run.process_id)


def _taken_during(run: ObservationRun, moment: datetime) -> bool:
    """Say whether a moment lies in a run.

    Parameters
    ----------
    run : `ObservationRun`
        The run.
    moment : `datetime`
        When a frame began.

    Returns
    -------
    during : `bool`
        `True` from the start of the run to its end, or to now while it goes
        on.
    """
    return run.started_at <= moment and (moment <= run.ended_at or run_is_live(run))


def share_frames(
    observations: Sequence[StoredObservation], frames: Iterable[FrameRecord]
) -> dict[str, list[FrameRecord]]:
    """Give each frame of one target and one night to one observation.

    Parameters
    ----------
    observations : `~collections.abc.Sequence` [`StoredObservation`]
        The target's planned observations of the night, in the order they are
        to be taken.
    frames : `~collections.abc.Iterable` [`FrameRecord`]
        The target's frames of that night, the set-aside ones included.

    Returns
    -------
    shares : `dict` [`str`, `list` [`FrameRecord`]]
        The frames of each observation, oldest first, by observation id. A
        frame taken with equipment that no observation is planned for is left
        out.
    """
    shares: dict[str, list[FrameRecord]] = {observation.id: [] for observation in observations}
    timed = sorted(
        ((frame.capture.started_at, frame) for frame in frames if frame.capture.started_at is not None),
        key=lambda pair: pair[0],
    )
    still_needed = {
        (observation.id, index): row.count
        for observation in observations
        for index, row in enumerate(observation.plan.exposures)
    }

    def needed_row(observation: StoredObservation, frame: FrameRecord) -> int | None:
        """Find the first row that still needs a frame like this one.

        Returns
        -------
        index : `int` or `None`
            The row's place in the plan, or `None`.
        """
        return next(
            (
                index
                for index, row in enumerate(observation.plan.exposures)
                if still_needed[observation.id, index] > 0 and frame_matches_request(frame, row)
            ),
            None,
        )

    previous: dict[str | None, StoredObservation] = {}
    for moment, frame in timed:
        setup = frame.configuration_id
        same_setup = [item for item in observations if item.configuration_id == setup] or [
            item for item in observations if item.configuration_id is None
        ]
        if not same_setup:
            continue
        owner = next(
            (item for item in same_setup if any(_taken_during(run, moment) for run in item.runs)), None
        )
        if owner is None:
            owner = next(
                (
                    item
                    for item in same_setup
                    if item.created_at <= moment
                    # A skipped observation takes nothing taken after the skip,
                    # and a finished one nothing taken after that.
                    and (item.skipped_at is None or moment <= item.skipped_at)
                    and (item.finished_at is None or moment <= item.finished_at)
                    and needed_row(item, frame) is not None
                ),
                None,
            )
        if owner is None:
            owner = previous.get(setup, same_setup[0])
        row = needed_row(owner, frame)
        if row is not None:
            still_needed[owner.id, row] -= 1
        shares[owner.id].append(frame)
        previous[setup] = owner
    return shares


def count_rows(exposures: Sequence[ExposureRequest], frames: Iterable[FrameRecord]) -> list[int]:
    """Count the frames that fill each row of a plan.

    Parameters
    ----------
    exposures : `~collections.abc.Sequence` [`ExposureRequest`]
        The rows.
    frames : `~collections.abc.Iterable` [`FrameRecord`]
        The frames to count, oldest first.

    Returns
    -------
    counts : `list` [`int`]
        The frames for each row, never more than the row asks for. A frame
        counts for one row.
    """
    counts = [0] * len(exposures)
    for frame in frames:
        for index, row in enumerate(exposures):
            if counts[index] < row.count and frame_matches_request(frame, row):
                counts[index] += 1
                break
    return counts


def frames_in_flight(observation: StoredObservation, share: Sequence[FrameRecord]) -> list[int]:
    """Count the frames the app took that are not in the library yet.

    The camera is on the telescope computer, so its frames reach the library
    only after a download.

    Parameters
    ----------
    observation : `StoredObservation`
        The observation.
    share : `~collections.abc.Sequence` [`FrameRecord`]
        Its frames in the library, the set-aside ones included.

    Returns
    -------
    counts : `list` [`int`]
        The frames of each row still to come. A calibration frame never joins
        the target, so every one the app took is counted here.
    """
    taken = [
        sum(run.frames_taken[index] for run in observation.runs if index < len(run.frames_taken))
        for index in range(len(observation.plan.exposures))
    ]
    arrived = count_rows(observation.plan.exposures, share)
    return [max(took - came, 0) for took, came in zip(taken, arrived, strict=True)]


def missing_exposures(observation: StoredObservation, share: Sequence[FrameRecord]) -> dict[int, int]:
    """Say how many frames of each row the app still has to take.

    Parameters
    ----------
    observation : `StoredObservation`
        The observation.
    share : `~collections.abc.Sequence` [`FrameRecord`]
        Its frames in the library, the set-aside ones included.

    Returns
    -------
    missing : `dict` [`int`, `int`]
        The number of frames missing, by the row's place in the plan. Rows
        with nothing missing are left out.
    """
    kept = count_rows(observation.plan.exposures, (frame for frame in share if frame.exclusion is None))
    coming = frames_in_flight(observation, share)
    missing = {
        index: row.count - kept[index] - coming[index] for index, row in enumerate(observation.plan.exposures)
    }
    return {index: count for index, count in missing.items() if count > 0}


@dataclass
class TargetFrames:
    """One target's frames, the set-aside ones included.

    Parameters
    ----------
    frames : `list` [`FrameRecord`]
        The frames. One that was set aside has an ``exclusion``.
    note : `str`
        A plain sentence when the frames could not be read. Empty otherwise.
    """

    frames: list[FrameRecord] = field(default_factory=list)
    note: str = ""


class SetAsideFrames:
    """The set-aside frames of each target, with the equipment they name.

    Listing them reads the frame folders and the quality records, so a list is
    kept until what is stored of that target changes.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.
    """

    def __init__(self, astrometrics: Astrometrics) -> None:
        self._astrometrics = astrometrics
        self._kept: dict[str, tuple[str | None, list[FrameRecord]]] = {}

    def read(self, target: Target) -> list[FrameRecord]:
        """List a target's set-aside frames.

        The library does not say which equipment took a set-aside frame. It
        is worked out from the camera and the focal length: the equipment of
        the target's own frames with the same two, else the one in the
        library that has them.

        Parameters
        ----------
        target : `Target`
            The target.

        Returns
        -------
        frames : `list` [`FrameRecord`]
            The frames.
        """
        from wayfindinglib.shared.data_versions import read_once, target_record_versions

        versions = read_once("target versions", partial(target_record_versions, self._astrometrics))
        # A target with no version cannot say when a list is old.
        version = None if versions is None else versions.get(target.id)
        can_keep = version is not None
        kept = self._kept.get(target.id)
        if can_keep and kept is not None and kept[0] == version:
            return kept[1]
        frames = list(self._astrometrics.targets.frames.query(target, status="excluded"))
        if any(frame.configuration_id is None for frame in frames):
            known = {
                _equipment_key(item.camera.name, item.telescope.focal_length_mm): item.id
                for item in self._astrometrics.equipment.query()
            }
            known.update({
                _equipment_key(frame.capture.camera, frame.capture.focal_length_mm): frame.configuration_id
                for frame in target.frames
                if frame.configuration_id is not None
            })
            for frame in frames:
                if frame.configuration_id is None:
                    key = _equipment_key(frame.capture.camera, frame.capture.focal_length_mm)
                    frame.configuration_id = known.get(key)
        if can_keep:
            self._kept[target.id] = (version, frames)
        return frames


def _equipment_key(camera: str | None, focal_length_mm: float | None) -> tuple[str, int | None]:
    """Name a camera and a focal length so spelling differences do not matter.

    Parameters
    ----------
    camera : `str` or `None`
        The camera's name.
    focal_length_mm : `float` or `None`
        The focal length.

    Returns
    -------
    key : `tuple`
        The camera in lower case, and the focal length in whole millimeters.
    """
    name = (camera or "").replace("_", " ").strip().casefold()
    return name, None if focal_length_mm is None else round(focal_length_mm)


class TargetFrameReader:
    """Read each target's frames from the science library once.

    Make a new reader for each operation, so the frames are fresh.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.
    set_aside : `SetAsideFrames`, optional
        Keeps the set-aside frames from one reader to the next. Without it
        they are listed each time, about 0.1 s for a target that has some.
    """

    def __init__(self, astrometrics: Astrometrics, set_aside: SetAsideFrames | None = None) -> None:
        self._astrometrics = astrometrics
        self._set_aside = set_aside or SetAsideFrames(astrometrics)
        self._cache: dict[str, TargetFrames] = {}
        self._calibration: dict[tuple[str, str | None], list[Any]] = {}

    @property
    def astrometrics(self) -> Astrometrics:
        """The science library handle."""
        return self._astrometrics

    def list_calibration(self, kind: str = "dark", configuration_id: str | None = None) -> list[Any]:
        """List the library's calibration frames of a kind, once per reader.

        Parameters
        ----------
        kind : {"dark", "flat", "bias"}, optional
            The kind.
        configuration_id : `str`, optional
            The equipment. Only flats use it: a flat of another telescope or
            camera does not count. `None` takes the default equipment.

        Returns
        -------
        frames : `list` [`CalibrationFrame`]
            The frames.

        Notes
        -----
        Raises what the library raises when they cannot be listed, so that a
        caller who must not take "none" for an answer can tell.
        """
        key = (kind, configuration_id if kind == "flat" else None)
        if key not in self._calibration:
            frames = self._astrometrics.calibration.frames
            setup = self._setup(configuration_id) if kind == "flat" else None
            found = frames.query(kind=kind) if setup is None else frames.query(kind=kind, configuration=setup)
            self._calibration[key] = list(found)
        return self._calibration[key]

    def _setup(self, configuration_id: str | None) -> Any:
        """Give the equipment of a configuration.

        Returns
        -------
        configuration : `ObservatoryConfiguration` or `None`
            `None` when it cannot be read.
        """
        try:
            equipment = self._astrometrics.equipment
            return equipment.get(configuration_id) if configuration_id else equipment.get_default()
        except (AttributeError, AstrometricsError, OSError) as error:
            logger.debug("The equipment of the flats could not be read: %s", error)
            return None

    def own_calibration_taken(self, schedule: StoredSchedule, row: ExposureRequest) -> int:
        """Count the frames taken of a row of a night's own calibration.

        Flats are always counted from the flats of that night: they are never
        moved to another one. Of darks and biases, a night whose rows were
        dealt with keeps what it took. A row carried over from earlier nights
        counts the frames since the first of them, without those they kept, so
        also ones that are downloaded late. Any other row counts as a row of a
        plan does.

        Parameters
        ----------
        schedule : `StoredSchedule`
            The night's stored schedule.
        row : `ExposureRequest`
            A row of its ``calibration``.

        Returns
        -------
        count : `int`
            The frames, at most the row's count.
        """
        if row.frame_type == FrameType.FLAT:
            taken = self.calibration_taken(schedule.night, row, schedule.configuration_id)
            return min(taken, row.count)
        if schedule.calibration_moved_on is not None:
            return row.count
        carried = next(
            (item for item in schedule.carried_calibration if same_calibration(item.row, row)), None
        )
        if carried is None:
            return min(self.calibration_taken(schedule.night, row), row.count)
        taken = self.calibration_taken(carried.since_night, row)
        return min(max(taken - carried.credited, 0), row.count)

    def calibration_taken(self, night: str, row: ExposureRequest, configuration_id: str | None = None) -> int:
        """Count the library frames that fill a calibration row of a night.

        Parameters
        ----------
        night : `str`
            The observing night.
        row : `ExposureRequest`
            A dark, flat or bias row of a plan.
        configuration_id : `str`, optional
            The equipment of the row, which flats must fit.

        Returns
        -------
        count : `int`
            The frames at the row's gain, offset and binning, where both the
            row and the frame name them. Darks and biases taken that night or
            later count (you may take them the next day), darks at the row's
            exposure. Flats count when they were taken that night or by the
            following evening, through the row's filter, and at its exposure
            when the row names one.
        """
        kind = str(row.frame_type.value).lower()
        try:
            frames = self.list_calibration(kind, configuration_id)
        except (AttributeError, AstrometricsError, OSError) as error:
            logger.debug("The calibration frames could not be listed: %s", error)
            frames = self._calibration[kind, configuration_id if kind == "flat" else None] = []
        count = 0
        for frame in frames:
            capture = frame.capture
            taken_on = night_of_frame(frame)
            if taken_on is None:
                continue
            if kind == "flat":
                if normalize_filter(capture.filter) != normalize_filter(row.filter):
                    continue
                earlier = observing_night_id((capture.started_at - _FLATS_AFTER_THE_NIGHT).timestamp())
                if night not in (taken_on, earlier):
                    continue
            elif taken_on < night:
                continue
            # A bias is taken with the shortest exposure, whatever is asked.
            if kind != "bias" and row.exposure_s is not None:
                length = _number(capture.exposure_s)
                if length is None:
                    continue
                if abs(length - row.exposure_s) > resolve_parameter(EXPOSURE_MATCH_SECONDS).value:
                    continue
            wanted = ((row.gain, capture.gain), (row.offset, capture.offset), (row.binning, capture.binning))
            # What the frame does not record is unknown, and matches.
            values = ((want, _number(found)) for want, found in wanted)
            if all(want is None or found is None or found == want for want, found in values):
                count += 1
        return count

    def read(self, target_id: str) -> TargetFrames:
        """Read one target's frames.

        Parameters
        ----------
        target_id : `str`
            The target.

        Returns
        -------
        target_frames : `TargetFrames`
            The frames. When the target is missing or a read fails, the list
            is empty and ``note`` says why, so "could not read" is never
            taken for "no frames".
        """
        if target_id not in self._cache:
            self._cache[target_id] = self._read_uncached(target_id)
        return self._cache[target_id]

    def _read_uncached(self, target_id: str) -> TargetFrames:
        """Read the frames without using the cache.

        Parameters
        ----------
        target_id : `str`
            The target.

        Returns
        -------
        target_frames : `TargetFrames`
            See `read`.
        """
        targets = self._astrometrics.targets
        try:
            target = targets.get(target_id)
        except NotFoundError:
            target = None
        except (AstrometricsError, OSError) as error:
            logger.warning("Could not read the frames of %s: %s", target_id, error)
            return TargetFrames(note=f"The frames of {target_id} could not be read: {error}")
        if target is None:
            return TargetFrames(note=f"No target {target_id!r} in the library.")
        try:
            excluded = self._set_aside.read(target)
        except (AstrometricsError, OSError) as error:
            logger.warning("Could not read the set-aside frames of %s: %s", target_id, error)
            excluded = []
        return TargetFrames(frames=[*target.frames, *excluded])
