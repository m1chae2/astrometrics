"""Purpose: wayfindinglib's single storage path.

Description: `DiskButler` is the one place wayfindinglib reads and writes
its own records. It follows the Rubin Observatory Butler pattern that
astrometricslib uses: a small get/put/exists interface keyed by a dataset
type name. It implements astrometricslib's shared `AbstractButler` and
hands every call to astrometricslib's generic SQLite `Butler`, which keeps
one table per dataset type in wayfindinglib's own ``wayfinding.db`` file.
That file lives in wayfindinglib's own library folder, kept apart from
astrometricslib's library folder.

Each dataset type maps to a table and a pydantic model class in
`_DATASET_TYPES`. A record's key is its ``id`` field, except for
``calibration_stats``, whose key is ``camera_id``.

Observations and night schedules are changed together, in one transaction, with
`DiskButler.change_plan`.

The alignment, guiding and polar alignment records of each night are too
many, and are read back by time range, so they live in plain SQL tables of
the same ``wayfinding.db`` file. `DiskButler.control_records` gives the
`ControlRecordStore` that reads and writes them.
"""

import configparser
import contextlib
import json
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from astrometricslib.drivers import AbstractButler, DatasetSpec, bump_data_version, connect_db
from astrometricslib.drivers import Butler as _GenericButler
from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.drivers.control_record_store import ControlRecordStore
from wayfindinglib.models.equipment_and_site.calibration import CalibrationStats
from wayfindinglib.models.equipment_and_site.enclosure import Enclosure
from wayfindinglib.models.equipment_and_site.focus_model import FocusModel
from wayfindinglib.models.equipment_and_site.guider_calibration import GuiderCalibration
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.models.planning.stored_plan import StoredObservation, StoredSchedule
from wayfindinglib.models.policy.commissioning import CommissioningRun
from wayfindinglib.models.policy.delegation import DelegationPolicy
from wayfindinglib.models.policy.safety import SafetyRuleSet
from wayfindinglib.models.session.ekos_session import EkosSessionContext
from wayfindinglib.models.session.guiding_run import GuidingRunSummary
from wayfindinglib.models.session.telemetry import GuidingSpectrumAnalysis

_DATASET_TYPES: dict[str, tuple[str, type]] = {
    "observation": ("observations", StoredObservation),
    "observation_schedule": ("night_schedules", StoredSchedule),
    "site_profile": ("site_profiles", SiteProfile),
    "enclosure": ("enclosures", Enclosure),
    "guider_calibration": ("guider_calibrations", GuiderCalibration),
    "focus_model": ("focus_models", FocusModel),
    "calibration_stats": ("calibration_stats", CalibrationStats),
    "delegation_policy": ("delegation_policies", DelegationPolicy),
    "safety_rule_set": ("safety_rule_sets", SafetyRuleSet),
    "commissioning_run": ("commissioning_runs", CommissioningRun),
    "guiding_spectrum_analysis": ("guiding_spectrum_analyses", GuidingSpectrumAnalysis),
    "ekos_session_context": ("ekos_session_contexts", EkosSessionContext),
    "guiding_run": ("guiding_runs", GuidingRunSummary),
}
"""Maps a dataset_type string to its (table_name, model_class).

`calibration_stats` uses `camera_id` as its key, because one record
holds the calibration inventory of one camera
(`Wayfinding_Library_Architecture.md` Section 3.2).
"""

_ID_FIELD_FOR: dict[str, str] = {"calibration_stats": "camera_id"}
"""Overrides the primary-key field name for dataset types whose natural
key is not `id` -- everything else defaults to `id`."""


@dataclass(frozen=True)
class _PlanTable:
    """The statements for one table that `DiskButler.change_plan` writes."""

    model: type[StoredObservation] | type[StoredSchedule]
    create: str
    select: str
    store: str
    remove: str


_PLAN_TABLES = {
    "observations": _PlanTable(
        model=StoredObservation,
        create="CREATE TABLE IF NOT EXISTS observations (id TEXT PRIMARY KEY, data_json TEXT)",
        select="SELECT id, data_json FROM observations",
        store="INSERT OR REPLACE INTO observations (id, data_json) VALUES (?, ?)",
        remove="DELETE FROM observations WHERE id = ?",
    ),
    "night_schedules": _PlanTable(
        model=StoredSchedule,
        create="CREATE TABLE IF NOT EXISTS night_schedules (id TEXT PRIMARY KEY, data_json TEXT)",
        select="SELECT id, data_json FROM night_schedules",
        store="INSERT OR REPLACE INTO night_schedules (id, data_json) VALUES (?, ?)",
        remove="DELETE FROM night_schedules WHERE id = ?",
    ),
}
"""The tables of the plan. The generic butler reads the same ones."""


@dataclass
class PlanRecords:
    """Every stored observation and night schedule, by id.

    `DiskButler.change_plan` hands one to the code that changes the plan and
    stores what that code changed, added or took out.
    """

    observations: dict[str, StoredObservation] = field(default_factory=dict)
    schedules: dict[str, StoredSchedule] = field(default_factory=dict)

    def schedule_for_night(self, night: str) -> StoredSchedule | None:
        """Find the schedule the user planned for one night.

        Parameters
        ----------
        night : `str`
            The observing night, ``YYYY-MM-DD``.

        Returns
        -------
        schedule : `StoredSchedule` or `None`
            The night's schedule. A night has at most one. A suggested
            schedule does not count.
        """
        return next(
            (
                schedule
                for schedule in self.schedules.values()
                if schedule.night == night and schedule.state == "planned"
            ),
            None,
        )


def wayfinding_library_path(app_config: Any) -> Path:
    """Return wayfindinglib's own library folder, creating it if needed.

    The folder comes from the ``path`` option of the
    ``[Wayfinding Library]`` configuration section. A relative path is
    taken relative to the project root. Without that option the folder
    is ``wayfinding`` inside the user's data folder
    (``~/.local/share/astrometrics/wayfinding``).

    Parameters
    ----------
    app_config : `AppConfiguration`
        The application configuration.

    Returns
    -------
    path : `Path`
        Absolute path to the folder.
    """
    try:
        path = Path(app_config.app_config.get("Wayfinding Library", "path"))
        if not path.is_absolute():
            path = (app_config.get_project_root() / path).absolute()
    except configparser.NoSectionError, configparser.NoOptionError, KeyError:
        path = app_config.get_data_path() / "wayfinding"
    path.mkdir(parents=True, exist_ok=True)
    return path.absolute()


class DiskButler(AbstractButler):
    """Local SQLite-backed Butler implementation for wayfindinglib."""

    def __init__(self, app_config: Any = None) -> None:
        """Initialize the Butler with an application configuration.

        Parameters
        ----------
        app_config : `AppConfiguration`, optional
            Application configuration object. If `None` (default), the
            process-wide singleton from `get_configuration` is used.
        """
        if app_config is None:
            from astrometricslib import get_configuration

            app_config = get_configuration()
        self.config = app_config
        self.__generic: _GenericButler | None = None
        self.__control_records: ControlRecordStore | None = None
        self.__control_records_lock = threading.Lock()

    @property
    def library_path(self) -> Path:
        """Wayfindinglib's own library folder, created if needed.

        Holds ``wayfinding.db`` and the files wayfindinglib keeps next to
        it, such as downloaded Ekos logs and the latest centering frame.
        """
        return wayfinding_library_path(self.config)

    @property
    def control_records(self) -> ControlRecordStore:
        """The store of alignment, guiding and polar alignment records.

        It keeps its tables in this butler's ``wayfinding.db`` file. It is
        built on first use.

        Returns
        -------
        records : `ControlRecordStore`
            The record store.
        """
        with self.__control_records_lock:
            if self.__control_records is None:
                self.__control_records = ControlRecordStore(str(self.library_path / "wayfinding.db"))
            return self.__control_records

    @property
    def _generic(self) -> _GenericButler:
        """Build the shared generic Butler on first use.

        Built here rather than in `__init__` so that a `DiskButler` made
        with a stand-in `config` (as some tests do, to check error paths
        without ever calling get or put) does not look up a real library
        folder.
        """
        if self.__generic is None:
            specs = {
                dataset_type: DatasetSpec(
                    table_name=table_name,
                    model_class=model_class,
                    id_field=_ID_FIELD_FOR.get(dataset_type, "id"),
                    serializer=lambda obj: obj.model_dump(mode="json", by_alias=True),
                    data_version_kind=table_name,
                )
                for dataset_type, (table_name, model_class) in _DATASET_TYPES.items()
            }
            self.__generic = _GenericButler(
                self.config, db_name="wayfinding.db", db_dir=str(self.library_path), specs=specs
            )
        return self.__generic

    def get(self, dataset_type: str, selector: dict[str, Any]) -> Any:
        """Retrieve the dataset a selector identifies.

        Parameters
        ----------
        dataset_type : `str`
            The dataset kind to read, one of the keys of `_DATASET_TYPES`.
        selector : `dict`
            Names the record: an ``"id"`` key (or the record's own key
            field, ``"camera_id"`` for ``"calibration_stats"``).

        Returns
        -------
        dataset : `Any`
            The record, or `None` if there is none.

        Raises
        ------
        InvalidArgumentError
            Raised if `dataset_type` is not recognized.
        """
        if dataset_type not in _DATASET_TYPES:
            raise InvalidArgumentError(f"Unknown dataset type: {dataset_type}")
        id_field = _ID_FIELD_FOR.get(dataset_type, "id")
        model_id = selector.get("id") or selector.get(id_field, "")
        return self._generic.get(dataset_type, {"id": model_id})

    def get_all(self, dataset_type: str) -> list[Any]:
        """Retrieve every recorded instance of a dataset type.

        Parameters
        ----------
        dataset_type : `str`
            The dataset kind to read, one of the keys of `_DATASET_TYPES`.

        Returns
        -------
        datasets : `list`
            Every recorded instance of that dataset type.

        Raises
        ------
        InvalidArgumentError
            Raised if `dataset_type` is not recognized.
        """
        if dataset_type not in _DATASET_TYPES:
            raise InvalidArgumentError(f"Unknown dataset type: {dataset_type}")
        return self._generic.get_all(dataset_type)

    def put(self, obj: Any, dataset_type: str, selector: dict[str, Any]) -> None:
        """Record a dataset under a given type.

        Parameters
        ----------
        obj : `Any`
            The model instance to record.
        dataset_type : `str`
            The dataset kind to write, one of the keys of `_DATASET_TYPES`.
        selector : `dict`
            Not used: the record's own key field (``obj.id``, or
            ``obj.camera_id`` for ``"calibration_stats"``) is its key.

        Raises
        ------
        InvalidArgumentError
            Raised if `dataset_type` is not recognized.
        """
        if dataset_type not in _DATASET_TYPES:
            raise InvalidArgumentError(f"Unknown dataset type: {dataset_type}")
        self._generic.put(obj, dataset_type)

    def exists(self, dataset_type: str, selector: dict[str, Any]) -> bool:
        """Check whether the dataset a selector identifies exists.

        Parameters
        ----------
        dataset_type : `str`
            The dataset kind to check.
        selector : `dict`
            Names the record, as for `get`.

        Returns
        -------
        exists : `bool`
            `True` if a matching record is found.

        Raises
        ------
        InvalidArgumentError
            Raised if `dataset_type` is not recognized.
        """
        if dataset_type not in _DATASET_TYPES:
            raise InvalidArgumentError(f"Unknown dataset type: {dataset_type}")
        return self.get(dataset_type, selector) is not None

    def _rename_old_table(self) -> None:
        """Give the table of the nights' schedules its name of today.

        It was ``night_packages``. A database that still has it keeps its rows.
        """
        path = self.library_path / "wayfinding.db"
        if not path.exists():
            return
        # Looked at read-only, so that reading claims no library.
        with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as look:
            names = {row[0] for row in look.execute("SELECT name FROM sqlite_master")}
        if "night_packages" not in names or "night_schedules" in names:
            return
        with contextlib.closing(connect_db(str(path))) as connection:
            # Several reads come at once after a start. Look again while no
            # other one can write: the first of them has done the rename.
            connection.execute("BEGIN IMMEDIATE")
            names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
            if "night_packages" in names:
                connection.execute("ALTER TABLE night_packages RENAME TO night_schedules")
            connection.commit()

    def read_plan(self) -> PlanRecords:
        """Read every stored observation and night schedule.

        Returns
        -------
        records : `PlanRecords`
            The records. Changing them stores nothing (see `change_plan`).
        """
        self._rename_old_table()
        return PlanRecords(
            {record.id: record for record in self.get_all("observation")},
            {record.id: record for record in self.get_all("observation_schedule")},
        )

    def change_plan[Result](self, change: Callable[[PlanRecords], Result]) -> Result:
        """Change the observations and schedules in one database transaction.

        The transaction holds the write lock from the read to the write, so
        two programs, or the planner and a run, cannot overwrite each other.
        `change` gets the records as they are stored now and edits them:
        replace or change a record, add one, or take one out of its
        dictionary. An error it raises stores nothing. Keep it short, and
        read no picture in it, because other writers wait for the lock.

        Parameters
        ----------
        change : `~collections.abc.Callable`
            Gets the `PlanRecords` and edits them in place.

        Returns
        -------
        result : `Result`
            What `change` returned.
        """
        self._rename_old_table()
        connection = connect_db(str(self.library_path / "wayfinding.db"))
        try:
            for table in _PLAN_TABLES.values():
                connection.execute(table.create)
            connection.commit()
            connection.execute("BEGIN IMMEDIATE")
            before = {
                name: {row["id"]: row["data_json"] for row in connection.execute(table.select)}
                for name, table in _PLAN_TABLES.items()
            }
            loaded = {
                name: {key: table.model.model_validate_json(text) for key, text in before[name].items()}
                for name, table in _PLAN_TABLES.items()
            }
            records = PlanRecords(loaded["observations"], loaded["night_schedules"])
            result = change(records)
            for name, kept in (
                ("observations", records.observations),
                ("night_schedules", records.schedules),
            ):
                texts = {
                    key: json.dumps(record.model_dump(mode="json", by_alias=True))
                    for key, record in kept.items()
                }
                changed = [(key, text) for key, text in texts.items() if before[name].get(key) != text]
                removed = [(key,) for key in before[name] if key not in texts]
                if not changed and not removed:
                    continue
                connection.executemany(_PLAN_TABLES[name].store, changed)
                connection.executemany(_PLAN_TABLES[name].remove, removed)
                bump_data_version(connection, name)
            connection.commit()
            return result
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
