"""Purpose: Keep each observation that was read until what it shows changes.

Description: Reading an observation reads its frames and works out how the
equipment did, which adds up over a long history. A change of tonight's plan
must not read the past again. So each observation is kept with a version of
what it really depends on: its own record, the other records of its night
(they share the night's frames), the night's order, and what both libraries
and the settings held. The observations of past nights depend on nothing in
tonight's plan.
"""

from collections.abc import Callable, Hashable
from datetime import datetime

from astrometricslib.drivers import VersionedCache
from wayfindinglib.analytics.remaining_time import TelescopeNight
from wayfindinglib.drivers.butler import PlanRecords
from wayfindinglib.models.planning.observation import Observation
from wayfindinglib.models.planning.stored_plan import StoredObservation

__all__ = ["KeptObservations"]

_LIVE_SECONDS = 600
"""How long an observation of the night in progress may lag behind live guide
samples."""


class KeptObservations:
    """Give observations from memory while nothing they show has changed.

    Make one for each reading of the plan.

    Parameters
    ----------
    cache : `VersionedCache`
        Keeps the observations from one reading to the next.
    shared_version : `~collections.abc.Callable`
        Reads the version of what every observation depends on, or `None`
        when that cannot be told. Called once.
    """

    def __init__(self, cache: VersionedCache, shared_version: Callable[[], Hashable | None]) -> None:
        self._cache = cache
        self._read_shared = shared_version
        self._shared: tuple[Hashable | None] | None = None
        self._nights: dict[str, Hashable] = {}

    def _night(self, records: PlanRecords, night: str) -> Hashable:
        """Give the records and the order of one night.

        Returns
        -------
        version : `~collections.abc.Hashable`
            The same while the night's plan is.
        """
        if night not in self._nights:
            package = records.package_for_night(night)
            order = () if package is None else tuple(package.observation_ids)
            others = sorted(
                item.model_dump_json() for item in records.observations.values() if item.night == night
            )
            self._nights[night] = (order, tuple(others))
        return self._nights[night]

    def read(
        self,
        records: PlanRecords,
        observation: StoredObservation,
        now: datetime,
        tonight: str,
        telescope: TelescopeNight | None,
        build: Callable[[StoredObservation], Observation],
    ) -> Observation:
        """Give one observation, from memory when nothing of it changed.

        Parameters
        ----------
        records : `PlanRecords`
            The stored records.
        observation : `StoredObservation`
            The stored observation.
        now : `datetime`
            The moment it is read.
        tonight : `str`
            The observing night in progress or to come.
        telescope : `TelescopeNight` or `None`
            What the telescope last reported of its night.
        build : `~collections.abc.Callable`
            Reads it.

        Returns
        -------
        observation : `Observation`
            The record. Its plan is the caller's own copy.
        """
        if self._shared is None:
            self._shared = (self._read_shared(),)
        shared = self._shared[0]
        if shared is None or any(run.is_open for run in observation.runs):
            return build(observation)
        night = observation.night
        version = (
            shared,
            observation.model_dump_json(),
            None if night is None else self._night(records, night),
            tonight if night is None else night < tonight,
            repr(telescope) if telescope is not None and telescope.night == night else "",
            int(now.timestamp() // _LIVE_SECONDS) if night == tonight else 0,
        )
        kept = self._cache.get_or_build(
            observation.id, version, lambda: build(observation), copy_result=False
        )
        return kept.model_copy(update={"plan": kept.plan.model_copy(deep=True)})
