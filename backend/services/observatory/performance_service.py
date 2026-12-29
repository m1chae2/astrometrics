"""Purpose: Serve how the equipment did on past nights, and its limits.

Description: The app's night pickers, the guiding summary of a night, the
alignments on the sky map and the tracking risk map all read
``wayfinder.observatory.performance``. This service gives each read its own
method, so each RPC reply has one type.

A list of nights leaves out the measured points of each alignment, because a
night can have ten thousand of them and a list only names the nights. The
library's records are shared by every reader, so they are copied here and
never changed.

Each guiding run also says the error of both axes together, whether that is
good, and which target it was guiding on. A run of a few seconds has no
measured error and is left out.
"""

import logging
import math
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Any

from astrometricslib.arguments import check_limit
from astrometricslib.exceptions import AstrometricsError
from backend.rpc_answers import LimitsAnswer, NightAlignmentAnswer, NightAnswer
from backend.services.observatory.guiding_judgment import judge

logger = logging.getLogger(__name__)

MAXIMUM_NIGHTS = 50
"""Most nights one list holds."""


def _both_axes(per_axis: float | None) -> float | None:
    """Give the error of both axes from the typical error of each.

    Returns
    -------
    total : `float` or `None`
        The per-axis value times the square root of 2.
    """
    return None if per_axis is None else per_axis * math.sqrt(2.0)


def _target_during(
    spans: list[tuple[str, datetime, datetime]], started: datetime, ended: datetime | None
) -> str | None:
    """Say which target had the most picture time during a run.

    Returns
    -------
    target_id : `str` or `None`
        `None` when no picture was taken during it.
    """
    seconds: dict[str, float] = {}
    for target_id, begin, finish in spans:
        shared = (min(finish, ended or finish) - max(begin, started)).total_seconds()
        if shared > 0:
            seconds[target_id] = seconds.get(target_id, 0.0) + shared
    return max(seconds, key=seconds.__getitem__) if seconds else None


class PerformanceService:
    """Read how the equipment did from the wayfinding library."""

    def __init__(
        self,
        observatory_api: Any,
        guiding_limit: Callable[[], float | None] = lambda: None,
        observations: Callable[[str], Sequence[Any]] = lambda night: (),
    ) -> None:
        """Keep the part of the library that does the work.

        Parameters
        ----------
        observatory_api : `Any`
            The Wayfinder's `observatory`.
        guiding_limit : `~collections.abc.Callable`, optional
            Gives the largest good total guiding error in arcseconds.
        observations : `~collections.abc.Callable`, optional
            Gives a night's observations, which say what was photographed
            when.
        """
        self._performance = observatory_api.performance
        self._guiding_limit = guiding_limit
        self._observations = observations

    def _judged(self, night: Any) -> dict[str, Any]:
        """Add the night's total guiding error and its judgment.

        Returns
        -------
        night : `dict`
            The night's fields with those of `GuidingVerdict`.
        """
        limit = self._guiding_limit()
        verdict = judge(_both_axes(night.guiding_rms_arcsec), limit)
        return {
            **night.model_dump(mode="json"),
            **verdict.model_dump(),
            "guiding_runs": self._judged_runs(night, limit),
        }

    def _judged_runs(self, night: Any, limit: float | None) -> list[dict[str, Any]]:
        """Give the night's guiding runs that have a measured error.

        Returns
        -------
        runs : `list` [`dict`]
            Each run's fields with ``guiding_rms_total``, ``guiding_level`` and
            ``target_id`` (`None` when unknown).
        """
        measured = [
            run for run in night.guiding_runs if round(_both_axes(run.guiding_rms_arcsec) or 0.0, 2) > 0
        ]
        if not measured:
            return []
        spans = self._target_spans(night.night)
        starts = sorted(run.started_at for run in night.guiding_runs)
        judged = []
        for run in measured:
            # A log that stops early says no end: the next run is one.
            end = run.ended_at or next((start for start in starts if start > run.started_at), None)
            verdict = judge(_both_axes(run.guiding_rms_arcsec), limit)
            judged.append({
                **run.model_dump(mode="json"),
                "guiding_rms_total": verdict.guiding_rms_total,
                "guiding_level": verdict.guiding_level,
                "target_id": _target_during(spans, run.started_at, end),
            })
        return judged

    def _target_spans(self, night: str) -> list[tuple[str, datetime, datetime]]:
        """List when each target was photographed in a night.

        Returns
        -------
        spans : `list` [`tuple`]
            Target, start and end of each of its pictures.
        """
        try:
            observations = self._observations(night)
        except (AstrometricsError, OSError) as error:
            logger.debug("The night's observations could not be read: %s", error)
            return []
        return [
            (
                observation.target_id,
                frame.capture.started_at,
                frame.capture.started_at + timedelta(seconds=frame.capture.exposure_s or 0.0),
            )
            for observation in observations
            for frame in observation.frames
            if frame.capture.started_at is not None
        ]

    def query(self, limit: int = 10) -> list[NightAnswer]:
        """List the newest nights, without the points of their alignments.

        Parameters
        ----------
        limit : `int`, optional
            The most nights to return.

        Returns
        -------
        nights : `list` [`dict`]
            The nights, newest first, each with its guiding judgment.
        """
        check_limit(limit, 1, MAXIMUM_NIGHTS, allow_none=False)
        return [
            self._judged(
                night.model_copy(
                    update={
                        "alignments": [
                            alignment.model_copy(update={"time_series": []}) for alignment in night.alignments
                        ]
                    }
                )
            )
            for night in self._performance.query(limit=limit)
        ]

    def get(self, night: str) -> NightAnswer | None:
        """Read one night.

        Parameters
        ----------
        night : `str`
            The local date on which the night began.

        Returns
        -------
        performance : `dict` or `None`
            The night with its guiding judgment, or `None` when nothing is
            recorded for it.
        """
        found = self._performance.get(night)
        return None if found is None else self._judged(found)

    def query_newest_alignments(
        self,
    ) -> list[NightAlignmentAnswer]:
        """Read the newest alignment of each target, from every night.

        Returns
        -------
        alignments : `list` [`Alignment`]
            One for each target, the newest first. Its ``id`` starts with its
            night, because two nights may use the same id.
        """
        newest: dict[str, Any] = {}
        for night in self._performance.query():
            for alignment in night.alignments:
                name = alignment.target_name.replace("_", " ").casefold()
                if name not in newest:
                    newest[name] = alignment.model_copy(update={"id": f"{night.night}/{alignment.id}"})
        return list(newest.values())

    def get_limits(self) -> LimitsAnswer | None:
        """Read what the equipment normally manages.

        Returns
        -------
        limits : `EquipmentLimits` or `None`
            The limits with the tracking risk map, or `None` when no telescope
            and camera are chosen.
        """
        return self._performance.get_limits()
