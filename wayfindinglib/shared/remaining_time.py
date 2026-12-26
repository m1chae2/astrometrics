"""Purpose: Work out how long an observation still takes by the clock.

Description: `remaining_time` prices the frames that are still to take, row
by row (`wayfindinglib.shared.frame_sharing.missing_exposures`). For a row
with ``n`` frames left the time is

    n * (exposure + pause) + gaps * delay + dithers * settle

where ``pause`` is the download time per frame, ``gaps`` counts the waits of
``delay_s`` the capture code still makes (none before the first frame of the
row or after its last) and ``dithers`` counts the dithers the plan's own
cadence still asks for. The time already spent on the frame being taken is
subtracted.

``pause`` and ``settle`` come from the past Ekos sessions
(`wayfindinglib.shared.capture_overheads`). While the app is
taking the observation, the median of the pauses of this run replaces them
once there are `MINIMUM_PAUSES` of a kind; a median is not moved by one long
wait.

While the telescope takes a night by itself, its pictures are not in the
library yet. `with_telescope` counts them, from the last `TelescopeNight` that
was read, so that what is left is right during the night.

No autofocus time is counted. Nor are the slews and alignment between targets.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

from astrometricslib.parameters import (
    EquipmentKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.models.planning.observation import FrameType, RemainingExposure, RemainingTime
from wayfindinglib.models.planning.stored_plan import ObservationRun, StoredObservation
from wayfindinglib.models.session.ekos_session import EkosSessionContext
from wayfindinglib.shared.capture_overheads import (
    CaptureOverheads,
    estimate_capture_overheads,
)
from wayfindinglib.shared.frame_sharing import run_is_live

__all__ = ["MINIMUM_PAUSES", "OverheadLookup", "TelescopeNight", "remaining_time", "with_telescope"]

MINIMUM_PAUSES = TunedParameter(
    name="wayfinding.minimum_pauses",
    default=3,
    unit="pauses between frames of the run going on",
    description="Fewest pauses of the run going on that replace the download time of past nights.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.MOUNT, EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="WAY-D33",
)
"""Fewest pauses of the run going on that replace the past-night ones. Three is
the fewest for which a median ignores one long wait. Design choice."""


@dataclass(frozen=True)
class TelescopeNight:
    """What the telescope last reported of the night it runs by itself.

    Parameters
    ----------
    night : `str`
        The observing night of the plan that was sent.
    frames : `~collections.abc.Mapping`
        By target id, the frames the plan sent asked for and those taken of
        them. Empty once the night is over.
    current_target_id : `str` or `None`
        The target being taken now.
    left_out : `~collections.abc.Mapping`
        By target id, why the telescope gave a target up, as the end of a
        sentence such as ``"could not be aligned"``.

    Notes
    -----
    What says nothing of an observation that was not sent: its counts, that it
    is being taken, and why its target was left behind by that send.
    """

    night: str
    frames: Mapping[str, tuple[int, int]] = field(default_factory=dict)
    current_target_id: str | None = None
    left_out: Mapping[str, str] = field(default_factory=dict)
    miscounted: frozenset[str] = frozenset()
    """Targets whose pictures came in the wrong filter: the telescope's count
    of them is not used."""
    counts: Mapping[str, Mapping[int, int]] | None = None
    """By observation id, and by a row's place in its plan, the sky frames the
    row has. `None` when which observations were sent is not known; `frames`
    then serves."""
    send_id: str = ""
    """The id of the send."""
    sent_ids: frozenset[str] | None = None
    """The observations of the send, or `None` when not known."""
    sent_targets: frozenset[str] = frozenset()
    """The targets that have a job in the send."""
    current_ids: frozenset[str] | None = None
    """The observations of the job being taken, or `None` when not known."""
    job_starts: Mapping[str, datetime] = field(default_factory=dict)
    """By target id, when Ekos says the job still to come or under way starts.
    A target it gives no start for is not there."""


def with_telescope(
    missing: Mapping[int, int],
    observation: StoredObservation,
    of_target: Sequence[StoredObservation],
    telescope: TelescopeNight | None,
) -> dict[int, int]:
    """Take off the missing frames those the telescope says it has taken.

    The plan sent asked for the frames missing at that moment, so the target
    has the frames it had before plus those taken since. Each row counts the
    larger of this and what the library holds, so a picture that is downloaded
    is not counted twice.

    Parameters
    ----------
    missing : `~collections.abc.Mapping` [`int`, `int`]
        Frames missing by the library's count (`missing_exposures`).
    observation : `StoredObservation`
        The observation.
    of_target : `~collections.abc.Sequence` [`StoredObservation`]
        The planned observations of the same target and night, in the order
        they are taken, this one included.
    telescope : `TelescopeNight` or `None`
        The last reading.

    Returns
    -------
    missing : `dict` [`int`, `int`]
        The frames still missing, by the row's place in the plan.
    """
    result = dict(missing)
    if telescope is None or observation.night != telescope.night:
        return result
    if observation.target_id in telescope.miscounted:
        return result
    asked, taken = telescope.frames.get(observation.target_id, (0, 0))
    if not asked:
        return result

    def light(item: StoredObservation) -> int:
        """Count the sky frames an observation asks for.

        Returns
        -------
        count : `int`
            The frames.
        """
        return sum(row.count for row in item.plan.exposures if row.frame_type == FrameType.LIGHT)

    have = max(sum(map(light, of_target)) - asked, 0) + taken
    for item in of_target:
        if item.id == observation.id:
            break
        have -= min(have, light(item))
    for index, row in enumerate(observation.plan.exposures):
        if row.frame_type != FrameType.LIGHT:
            continue
        counted = min(max(have, 0), row.count)
        have -= counted
        left = min(result.get(index, 0), row.count - counted)
        if left:
            result[index] = left
        else:
            result.pop(index, None)
    return result


class OverheadLookup:
    """Give the overheads of past nights, reading the records at most once.

    Parameters
    ----------
    read_sessions : `~collections.abc.Callable`
        Reads the stored Ekos session records. Called on first use only.
    """

    def __init__(self, read_sessions: Callable[[], Sequence[EkosSessionContext]]) -> None:
        self._read_sessions = read_sessions
        self._sessions: Sequence[EkosSessionContext] | None = None
        self._by_length: dict[float, CaptureOverheads] = {}

    def __call__(self, exposure_s: float) -> CaptureOverheads:
        """Give the overheads for one exposure length.

        Parameters
        ----------
        exposure_s : `float`
            The length of one exposure, in seconds.

        Returns
        -------
        overheads : `CaptureOverheads`
            Measured from the sessions when there are enough, else the
            design estimates.
        """
        if exposure_s not in self._by_length:
            if self._sessions is None:
                self._sessions = self._read_sessions()
            self._by_length[exposure_s] = estimate_capture_overheads(self._sessions, exposure_s=exposure_s)
        return self._by_length[exposure_s]


def _tonight(pauses_s: Sequence[float]) -> float | None:
    """Give the usual pause of the run going on.

    Parameters
    ----------
    pauses_s : `~collections.abc.Sequence` [`float`]
        The pauses of one kind, in seconds.

    Returns
    -------
    pause_s : `float` or `None`
        Their median, or `None` with fewer than `MINIMUM_PAUSES`.
    """
    if len(pauses_s) < resolve_parameter(MINIMUM_PAUSES).value:
        return None
    return float(np.median(pauses_s))


def remaining_time(
    observation: StoredObservation,
    missing: Mapping[int, int],
    overheads: Callable[[float], CaptureOverheads],
    now: datetime,
) -> RemainingTime | None:
    """Work out what is left of an observation and how long it takes.

    Parameters
    ----------
    observation : `StoredObservation`
        The observation.
    missing : `~collections.abc.Mapping` [`int`, `int`]
        Frames still to take, by the row's place in the plan
        (`missing_exposures`).
    overheads : `~collections.abc.Callable`
        Gives the overheads for an exposure length (`OverheadLookup`).
    now : `datetime`
        The moment to judge against.

    Returns
    -------
    remaining : `RemainingTime` or `None`
        One entry for each row of the plan, or `None` when nothing is left.
    """
    if not missing:
        return None
    plan = observation.plan
    run: ObservationRun | None = None
    if observation.runs and run_is_live(observation.runs[-1]):
        run = observation.runs[-1]
    plain_s = None if run is None else _tonight(run.pauses_s)
    dithered_s = None if run is None else _tonight(run.dither_pauses_s)
    every = plan.dither.every_n_frames if plan.dither is not None and plan.dither.enabled else 0
    # The run takes the rows in plan order, so the first unfinished one is on.
    current = None if run is None else min(missing)

    rows = []
    for index, row in enumerate(plan.exposures):
        left = missing.get(index, 0)
        time_s = 0.0
        if left:
            past = overheads(row.exposure_s)
            pause_s = past.download_seconds if plain_s is None else plain_s
            settle_s = past.dither_settle_seconds if dithered_s is None else max(dithered_s - pause_s, 0.0)
            done = run.frames_taken[index] if run is not None and index < len(run.frames_taken) else 0
            # A wait follows frame m of the run's row, from the next one due
            # to the one before last.
            first_wait = max(done, 1)
            total = done + left
            waits = total - first_wait
            dithers = (total - 1) // every - (first_wait - 1) // every if every else 0
            time_s = left * (row.exposure_s + pause_s) + waits * row.delay_s + dithers * settle_s
            if index == current:
                anchor = run.ended_at if any(run.frames_taken) else run.capture_started_at
                if anchor is not None:
                    cycle_s = row.exposure_s + pause_s
                    if done:
                        cycle_s += row.delay_s
                        if every and done % every == 0:
                            cycle_s += settle_s
                    time_s -= min(max((now - anchor).total_seconds(), 0.0), cycle_s)
        rows.append(
            RemainingExposure(
                filter=row.filter,
                exposure_s=row.exposure_s,
                frames_taken=row.count - left,
                frames_planned=row.count,
                time_s=time_s,
            )
        )
    return RemainingTime(time_s=sum(item.time_s for item in rows), exposures=rows)
