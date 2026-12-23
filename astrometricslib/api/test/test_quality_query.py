"""Tests for the stored-measurement reads, ``astrometrics.quality.records``.

`QualityMeasurements.query` and `get` read what earlier runs stored,
`get_paths` finds the picture behind a row, and `get_metrics` and
`get_metric` read the declared metrics. The tests use a temporary library
folder, so no real database is touched.
"""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib._internal.drivers.quality_store import QualityStore, quality_database_path
from astrometricslib.api.quality import QualityMeasurements
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.quality.measurement import (
    MeasurementOrigin,
    MeasurementStatus,
    QualityMeasurement,
    QualitySubject,
    SubjectLevel,
)
from astrometricslib.models.target import Target

BASE_TIME = datetime(2026, 10, 1, 3, 0, 0, tzinfo=UTC)


def _measurement(run_id: str, measured_at: datetime, **overrides: object) -> QualityMeasurement:
    """Build a measured frame measurement.

    Returns
    -------
    measurement : `QualityMeasurement`
        A valid measurement, with any field replaced.
    """
    fields: dict = {
        "metric": "frame.star_width_moffat_arcsec",
        "definition_version": 1,
        "subject": QualitySubject(level=SubjectLevel.FRAME, subject_id="M31/a.fits", target_id="M31"),
        "status": MeasurementStatus.MEASURED,
        "value": 2.5,
        "origin": MeasurementOrigin.MEASURED,
        "run_id": run_id,
        "measured_at": measured_at,
    }
    fields.update(overrides)
    return QualityMeasurement(**fields)


@pytest.fixture
def quality(tmp_path: Path) -> QualityMeasurements:
    """Make the stored-measurement reads on a temporary library folder.

    Returns
    -------
    quality : `QualityMeasurements`
        An instance whose library path is empty.
    """
    configuration = SimpleNamespace(get_library_path=lambda: tmp_path)
    return QualityMeasurements(configuration)


def test_a_library_with_no_database_gives_an_empty_list_and_creates_nothing(
    quality: QualityMeasurements, tmp_path: Path
) -> None:
    """Asking before anything is stored creates no file."""
    assert list(quality.query()) == []
    assert list(tmp_path.iterdir()) == []


def test_a_database_without_the_quality_table_is_left_alone(
    quality: QualityMeasurements, tmp_path: Path
) -> None:
    """A database that lacks the quality table gets none from a read."""
    database = tmp_path / "astrometrics.db"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE other (x INTEGER)")
    connection.close()

    assert list(quality.query()) == []

    with sqlite3.connect(database) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
    connection.close()
    assert tables == {"other"}


def test_stored_measurements_come_back_filtered(quality: QualityMeasurements, tmp_path: Path) -> None:
    """The filters narrow the rows, and the newest row wins."""
    store = QualityStore(str(tmp_path / "astrometrics.db"))
    store.write_measurements([
        _measurement("run-1", BASE_TIME),
        _measurement("run-2", BASE_TIME + timedelta(hours=1), value=3.0),
        _measurement(
            "run-1",
            BASE_TIME,
            subject=QualitySubject(level=SubjectLevel.STACK, subject_id="stack-1", target_id="M13"),
        ),
    ])

    latest = quality.query(level="frame")
    assert [measurement.value for measurement in latest] == [3.0]
    assert [m.subject.subject_id for m in quality.query(target=Target(id="M13"))] == ["stack-1"]
    assert list(quality.query(target=Target(id="nobody"))) == []


def test_bad_arguments_are_refused(quality: QualityMeasurements) -> None:
    """An unknown level raises `InvalidArgumentError`."""
    with pytest.raises(InvalidArgumentError):
        quality.query(level="galaxy")


def test_an_unregistered_metric_name_is_refused(quality: QualityMeasurements) -> None:
    """`query(metric=...)` lists the registered names when it is wrong."""
    with pytest.raises(InvalidArgumentError, match=r"frame\.background_level_adu"):
        quality.query(metric="frame.no_such_metric")
    assert list(quality.query(metric="frame.background_level_adu")) == []


def test_query_fills_each_row_with_its_metric_unit(quality: QualityMeasurements, tmp_path: Path) -> None:
    """A row read back carries the unit of its metric."""
    QualityStore(quality_database_path(quality._config)).write_measurements([_measurement("run", BASE_TIME)])

    [row] = quality.query()

    assert row.unit == "arcsec"


def test_the_aperture_set_identity_row_is_read_back_through_the_public_query(
    quality: QualityMeasurements, tmp_path: Path
) -> None:
    """A stored identity row is read back and turned into its text."""
    from astrometricslib._internal.stacking import aperture_identity_from_number, aperture_identity_to_number

    store = QualityStore(str(tmp_path / "astrometrics.db"))
    subject = QualitySubject(level=SubjectLevel.STACK, subject_id="M13/M13_Stacked.fits", target_id="M13")
    store.write_measurements([
        _measurement(
            "run-1",
            BASE_TIME,
            metric="stacking.aperture_set_number",
            subject=subject,
            value=aperture_identity_to_number("v3-156104df543d"),
        )
    ])
    rows = quality.query(metric="stacking.aperture_set_number", target=Target(id="M13"))
    assert [aperture_identity_from_number(row.value) for row in rows] == ["v3-156104df543d"]


def _frame_measurement(
    subject_id: str, run_id: str = "run-1", metric: str = "frame.star_width_moffat_arcsec"
) -> QualityMeasurement:
    """Build a measured measurement about one frame.

    Returns
    -------
    measurement : `QualityMeasurement`
        A measurement whose subject is the given frame.
    """
    return _measurement(
        run_id,
        BASE_TIME,
        metric=metric,
        subject=QualitySubject(level=SubjectLevel.FRAME, subject_id=subject_id, target_id="M31"),
    )


def test_deleting_frame_measurements_removes_only_the_given_frames(
    quality: QualityMeasurements, tmp_path: Path
) -> None:
    """A deleted frame loses its rows and subset weights; the rest stay."""
    store = QualityStore(str(tmp_path / "astrometrics.db"))
    store.write_measurements([
        _frame_measurement("M31/a.fits"),
        _frame_measurement("M31/a.fits", metric="frame.elongation"),
        _frame_measurement("M31/a.fits#odd", run_id="run-2"),
        _frame_measurement("M31/ab.fits"),
        _frame_measurement("M31/b.fits"),
        _measurement(
            "run-1",
            BASE_TIME,
            subject=QualitySubject(level=SubjectLevel.STACK, subject_id="M31/a.fits", target_id="M31"),
        ),
    ])

    assert store.delete_frame_measurements(["M31/a.fits", "M31/missing.fits", ""]) == 3

    remaining = {(row.subject.level.value, row.subject.subject_id) for row in quality.query()}
    assert remaining == {("frame", "M31/ab.fits"), ("frame", "M31/b.fits"), ("stack", "M31/a.fits")}


def test_deleting_measurements_with_no_database_creates_nothing(tmp_path: Path) -> None:
    """Deleting where nothing is stored is a no-op that creates no file."""
    store = QualityStore(str(tmp_path / "astrometrics.db"))
    assert store.delete_frame_measurements(["M31/a.fits"]) == 0
    assert store.delete_frame_measurements([]) == 0
    assert list(tmp_path.iterdir()) == []


def test_a_stored_row_of_a_removed_metric_reads_back_as_unregistered(
    quality: QualityMeasurements, tmp_path: Path
) -> None:
    """A library's old rows stay readable, with no unit."""
    removed = "stacking.background_tilt_fraction"
    QualityStore(quality_database_path(quality._config)).write_measurements([
        _measurement("run", BASE_TIME, metric=removed)
    ])

    [row] = quality.query()

    assert (row.metric, row.unit) == (removed, None)
