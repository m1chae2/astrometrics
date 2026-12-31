"""Purpose: Keep each observation that was read until what it shows changes.

Description: Reading an observation reads its frames and works out how the
equipment did, which adds up over a long history. A change of tonight's plan
must not read the past again. So each observation is kept with a version of
what it really depends on: its own record, the other records of its night
(they share the night's frames), the night's order and darks, what is stored of
its target, and what every observation shares (the wayfinding records, the
equipment, the settings, the calibration library and the clock; see
`_observation_sources` in the planning context). So a new frame of one target
reads that target's observations only. What also depends on other targets is
kept beside the observation with its own version (`KeptObservations.add_on`).
"""

from collections.abc import Callable, Hashable
from datetime import datetime

from astrometricslib.drivers import VersionedCache
from wayfindinglib.drivers.butler import PlanRecords
from wayfindinglib.models.planning.observation import Observation
from wayfindinglib.models.planning.stored_plan import StoredObservation
from wayfindinglib.shared.remaining_time import TelescopeNight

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
    target_versions : `~collections.abc.Callable`
        Reads a version of each target, by id, or `None` when that cannot be
        told. Called once.
    """

    def __init__(
        self,
        cache: VersionedCache,
        shared_version: Callable[[], Hashable | None],
        target_versions: Callable[[], dict[str, str] | None],
    ) -> None:
        self._cache = cache
        self._read_targets = target_versions
        self._targets: tuple[dict[str, str] | None] | None = None
        self._versions: dict[str, Hashable] = {}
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
            schedule = records.schedule_for_night(night)
            order = () if schedule is None else tuple(schedule.observation_ids)
            darks = () if schedule is None else tuple(row.model_dump_json() for row in schedule.calibration)
            others = sorted(
                item.model_dump_json() for item in records.observations.values() if item.night == night
            )
            self._nights[night] = (order, darks, tuple(others))
        return self._nights[night]

    def _every_target(self) -> dict[str, str] | None:
        """Give the version of each target.

        Returns
        -------
        versions : `dict` [`str`, `str`] or `None`
            By id, read once.
        """
        if self._targets is None:
            self._targets = (self._read_targets(),)
        return self._targets[0]

    def target_version(self, target_id: str) -> Hashable | None:
        """Give the version of what is stored of one target.

        Parameters
        ----------
        target_id : `str`
            The target.

        Returns
        -------
        version : `~collections.abc.Hashable` or `None`
            That of every target when the library has none under this id,
            and `None` when it cannot be told.
        """
        versions = self._every_target()
        if versions is None:
            return None
        return versions.get(target_id) or tuple(sorted(versions.items()))

    def library_wide[Value](self, key: Hashable, build: Callable[[], Value]) -> Value:
        """Give a value worked out from every target, until any one changes.

        Parameters
        ----------
        key : `~collections.abc.Hashable`
            What is worked out.
        build : `~collections.abc.Callable`
            Works it out.

        Returns
        -------
        value : `object`
            The value.
        """
        versions = self._every_target()
        if versions is None:
            return build()
        together = tuple(sorted(versions.items()))
        return self._cache.get_or_build(key, together, build, copy_result=False)

    def add_on[Value](
        self, name: str, observation_id: str, also: Hashable, build: Callable[[], Value]
    ) -> Value:
        """Give a part of an observation that depends on more than the rest.

        Call it after `read` of the same observation.

        Parameters
        ----------
        name : `str`
            Which part.
        observation_id : `str`
            The observation.
        also : `~collections.abc.Hashable`
            What the part depends on besides the observation's own version.
            `None` when it cannot be told.
        build : `~collections.abc.Callable`
            Works it out.

        Returns
        -------
        value : `object`
            The part, the caller's own copy.
        """
        version = self._versions.get(observation_id)
        if version is None or also is None:
            return build()
        return self._cache.get_or_build((name, observation_id), (version, also), build)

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
        own = self.target_version(observation.target_id)
        if shared is None or own is None or any(run.is_open for run in observation.runs):
            self._versions.pop(observation.id, None)
            return build(observation)
        night = observation.night
        version = (
            shared,
            own,
            observation.model_dump_json(),
            None if night is None else self._night(records, night),
            tonight if night is None else night < tonight,
            repr(telescope) if telescope is not None and telescope.night == night else "",
            int(now.timestamp() // _LIVE_SECONDS) if night == tonight else 0,
        )
        self._versions[observation.id] = version
        kept = self._cache.get_or_build(
            observation.id, version, lambda: build(observation), copy_result=False
        )
        return kept.model_copy(update={"plan": kept.plan.model_copy(deep=True)})
