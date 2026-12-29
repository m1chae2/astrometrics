"""Purpose: Unit tests for DiskButler's generic dataset-type recording.

Description: Verifies get/put/exists/get_all round-trip real SQLite
recording (not mocked) for the dataset types introduced by the
three-function redesign, that a genuinely unrecognized type still raises, that
a model with `datetime` and StrEnum fields survives a round trip through
model_dump(mode="json"), and that `change_plan` stores a change to the
observations and schedules as one step.
"""

import contextlib
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest

from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.drivers import butler
from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.models.equipment_and_site.enclosure import Enclosure, EnclosureType
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.models.planning.stored_plan import StoredObservation, StoredSchedule


@pytest.fixture
def isolated_butler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DiskButler:
    """Build a DiskButler backed by a fully isolated temporary database.

    Overrides `_find_config_file` directly via `monkeypatch.setattr`
    rather than the `ASTROMETRICS_CONFIG_PATH` env var, which
    `astrometricslib/conftest.py`'s session-scoped class-level override
    makes silently ineffective when this session also collects
    `astrometricslib/`.

    Returns
    -------
    butler : `DiskButler`
        The constructed, isolated butler.
    """
    from astrometricslib import AppConfiguration

    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return DiskButler(app_config=config)


def test_site_profile_round_trips(isolated_butler: DiskButler) -> None:
    """Verify a SiteProfile records and loads back with identical fields."""
    profile = SiteProfile(id="site1", name="Backyard", latitude_deg=39.7392, longitude_deg=-104.9903)
    isolated_butler.put(profile, "site_profile", {"id": "site1"})

    loaded = isolated_butler.get("site_profile", {"id": "site1"})
    assert loaded is not None
    assert loaded.name == "Backyard"
    assert loaded.latitude_deg == pytest.approx(39.7392)


def test_site_profile_exists_false_before_put(isolated_butler: DiskButler) -> None:
    """Verify exists() is False for a dataset that has not been written yet."""
    assert isolated_butler.exists("site_profile", {"id": "nonexistent"}) is False


def test_site_profile_exists_true_after_put(isolated_butler: DiskButler) -> None:
    """Verify exists() is True after a put()."""
    profile = SiteProfile(id="site1", name="Backyard", latitude_deg=39.7392, longitude_deg=-104.9903)
    isolated_butler.put(profile, "site_profile", {"id": "site1"})
    assert isolated_butler.exists("site_profile", {"id": "site1"}) is True


def test_enclosure_round_trips_enum_fields(isolated_butler: DiskButler) -> None:
    """Verify Enclosure's StrEnum field (enclosure_type) survives a round trip.

    StrEnum members serialize as plain strings via the standard json
    module without needing NumpyEncoder support, since they are str
    subclasses.
    """
    enclosure = Enclosure(
        id="roof1", enclosure_type=EnclosureType.ROLL_OFF_ROOF, park_azimuth_deg=180.0, park_altitude_deg=90.0
    )
    isolated_butler.put(enclosure, "enclosure", {"id": "roof1"})
    loaded = isolated_butler.get("enclosure", {"id": "roof1"})
    assert loaded.enclosure_type == EnclosureType.ROLL_OFF_ROOF


def test_disk_butler_implements_the_shared_abstract_butler(isolated_butler: DiskButler) -> None:
    """Verify DiskButler implements astrometricslib's shared AbstractButler."""
    from astrometricslib.drivers import AbstractButler

    assert isinstance(isolated_butler, AbstractButler)


def test_library_path_is_the_configured_folder(isolated_butler: DiskButler, tmp_path: object) -> None:
    """Verify library_path is the configured folder and holds the database."""
    isolated_butler.put(
        SiteProfile(id="site1", name="A", latitude_deg=1.0, longitude_deg=1.0),
        "site_profile",
        {"id": "site1"},
    )
    assert isolated_butler.library_path == tmp_path / "wayfinding_library"
    assert (isolated_butler.library_path / "wayfinding.db").is_file()


def test_get_all_returns_every_persisted_instance(isolated_butler: DiskButler) -> None:
    """Verify get_all() returns every row for a generic dataset type."""
    isolated_butler.put(
        SiteProfile(id="site1", name="A", latitude_deg=1.0, longitude_deg=1.0),
        "site_profile",
        {"id": "site1"},
    )
    isolated_butler.put(
        SiteProfile(id="site2", name="B", latitude_deg=2.0, longitude_deg=2.0),
        "site_profile",
        {"id": "site2"},
    )
    all_profiles = isolated_butler.get_all("site_profile")
    assert {p.id for p in all_profiles} == {"site1", "site2"}


def test_put_overwrites_existing_row_with_same_id(isolated_butler: DiskButler) -> None:
    """Verify a second put() with the same id overwrites the row."""
    isolated_butler.put(
        SiteProfile(id="site1", name="Original", latitude_deg=1.0, longitude_deg=1.0),
        "site_profile",
        {"id": "site1"},
    )
    isolated_butler.put(
        SiteProfile(id="site1", name="Updated", latitude_deg=2.0, longitude_deg=2.0),
        "site_profile",
        {"id": "site1"},
    )
    loaded = isolated_butler.get("site_profile", {"id": "site1"})
    assert loaded.name == "Updated"
    assert len(isolated_butler.get_all("site_profile")) == 1


def test_unknown_dataset_type_raises_on_get(isolated_butler: DiskButler) -> None:
    """Verify an unrecognized dataset_type still raises."""
    with pytest.raises(InvalidArgumentError):
        isolated_butler.get("not_a_real_dataset_type", {"id": "x"})


def test_unknown_dataset_type_raises_on_put(isolated_butler: DiskButler) -> None:
    """Verify put() with an unrecognized dataset_type raises."""
    with pytest.raises(InvalidArgumentError):
        isolated_butler.put(object(), "not_a_real_dataset_type", {"id": "x"})


def _observation(name: str) -> StoredObservation:
    """Build a planned observation.

    Returns
    -------
    observation : `StoredObservation`
        The observation.
    """
    return StoredObservation(id=name, target_id="M 81", created_at=datetime(2026, 10, 24, tzinfo=UTC))


def test_a_plan_change_adds_edits_and_removes_in_one_step(isolated_butler: DiskButler) -> None:
    """What the change does to the records is what is stored."""

    def first(records: PlanRecords) -> None:
        """Add two observations and a schedule."""
        records.observations.update({name: _observation(name) for name in ("one", "two")})
        records.schedules["p"] = StoredSchedule(id="p", night="2026-10-24", configuration_id="c")

    def second(records: PlanRecords) -> int:
        """Edit one observation and take the other out.

        Returns
        -------
        count : `int`
            The observations left.
        """
        records.observations["one"].notes = "Windy."
        del records.observations["two"]
        return len(records.observations)

    isolated_butler.change_plan(first)
    assert isolated_butler.change_plan(second) == 1
    records = isolated_butler.read_plan()
    assert [(item.id, item.notes) for item in records.observations.values()] == [("one", "Windy.")]
    assert records.schedule_for_night("2026-10-24").id == "p"
    assert records.schedule_for_night("2026-10-25") is None


def test_a_plan_change_that_fails_stores_nothing(isolated_butler: DiskButler) -> None:
    """An error undoes the whole change."""

    def add_and_fail(records: PlanRecords) -> None:
        """Add an observation, then fail.

        Raises
        ------
        ValueError
            Always.
        """
        records.observations["one"] = _observation("one")
        raise ValueError("no")

    with pytest.raises(ValueError, match="no"):
        isolated_butler.change_plan(add_and_fail)
    assert isolated_butler.read_plan().observations == {}


def test_changes_made_at_once_are_all_kept(isolated_butler: DiskButler) -> None:
    """Each change reads what the one before it stored."""

    def add(name: str) -> None:
        """Add one observation."""

        def change(records: PlanRecords) -> None:
            """Add it to the records."""
            records.observations[name] = _observation(name)

        isolated_butler.change_plan(change)

    threads = [threading.Thread(target=add, args=(f"observation-{index}",)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(isolated_butler.read_plan().observations) == 8


def test_every_write_adds_one_to_the_table_counter(isolated_butler: DiskButler) -> None:
    """A put, an update in place and a delete of a record each count once.

    The counters are what a cache reads to learn that a record changed. Row
    counts miss an update in place and a row number used again.
    """
    records = isolated_butler.control_records
    profile = SiteProfile(id="site1", name="Backyard", latitude_deg=39.7, longitude_deg=-104.9)
    isolated_butler.put(profile, "site_profile", {"id": "site1"})
    assert records.data_versions(["site_profiles"]) == {"site_profiles": 1}

    profile.name = "Renamed"
    isolated_butler.put(profile, "site_profile", {"id": "site1"})
    assert records.data_versions(["site_profiles"]) == {"site_profiles": 2}

    def add(records: PlanRecords) -> None:
        """Add an observation."""
        records.observations["one"] = _observation("one")

    for _attempt in range(2):
        # The second time the same observation is stored: nothing changed.
        isolated_butler.change_plan(add)
        assert records.data_versions(["observations"]) == {"observations": 1}


def test_reads_at_the_same_time_rename_an_old_table_once(
    isolated_butler: DiskButler, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A read that finds the table already renamed carries on."""
    isolated_butler.change_plan(lambda records: None)
    path = isolated_butler.library_path / "wayfinding.db"
    with contextlib.closing(sqlite3.connect(path)) as database:
        database.execute("ALTER TABLE night_schedules RENAME TO night_packages")
        database.commit()
    # Both reads look at the names before either changes them.
    both_looked = threading.Barrier(2, timeout=10)
    connect = butler.connect_db

    def connect_together(database_path: str) -> sqlite3.Connection:
        """Wait for the other read, then connect.

        Returns
        -------
        connection : `sqlite3.Connection`
            The connection.
        """
        both_looked.wait()
        return connect(database_path)

    monkeypatch.setattr(butler, "connect_db", connect_together)
    with ThreadPoolExecutor(2) as pool:
        reads = [pool.submit(isolated_butler._rename_old_table) for _ in range(2)]
        for read in reads:
            read.result(timeout=20)
    with contextlib.closing(sqlite3.connect(path)) as database:
        names = {row[0] for row in database.execute("SELECT name FROM sqlite_master")}
    assert "night_schedules" in names
    assert "night_packages" not in names
