"""Purpose: Tests for the opaque text of each target's record.

Description: Checks that saving one target changes its text alone, and that a
library that cannot be read raises an error, so a caller keeps nothing.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from astrometricslib import AppConfiguration, Astrometrics, Target
from astrometricslib._internal.drivers.local_database import save_target
from astrometricslib._internal.drivers.quality_store import QualityStore
from astrometricslib.exceptions import StorageError
from astrometricslib.models.quality.measurement import (
    MeasurementOrigin,
    MeasurementStatus,
    QualityMeasurement,
    QualitySubject,
    SubjectLevel,
)


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppConfiguration:
    """Build a configuration whose library is an empty temporary folder.

    Returns
    -------
    config : `AppConfiguration`
        The configuration.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    library = tmp_path / "library"
    library.mkdir()
    configuration = AppConfiguration()
    configuration.update_config({"Image Library": {"path": str(library)}})
    return configuration


def test_a_saved_target_changes_its_own_text_only(config: AppConfiguration) -> None:
    """A text says nothing about how the library stores the record."""
    targets = Astrometrics(config).targets
    assert targets.get_record_versions().versions == {}
    save_target(config, Target(id="M 31"))
    save_target(config, Target(id="M 13"))
    before = targets.get_record_versions().versions
    save_target(config, Target(id="M 31", name="Andromeda"))
    after = targets.get_record_versions().versions

    assert set(before) == {"M 31", "M 13"}
    assert before["M 31"] != after["M 31"]
    assert before["M 13"] == after["M 13"]
    assert all(len(text) == 32 for text in after.values())


def test_an_unreadable_library_raises_a_storage_error(config: AppConfiguration) -> None:
    """A file that is not a database gives no text, so nothing is kept."""
    targets = Astrometrics(config).targets
    (Path(str(config.get_library_path())) / "astrometrics.db").write_text("not a database")
    with pytest.raises(StorageError):
        targets.get_record_versions()


def test_a_quality_measurement_changes_the_text_of_its_target(config: AppConfiguration) -> None:
    """A measurement of no target changes every text; its removal does too."""
    targets = Astrometrics(config).targets
    save_target(config, Target(id="M 31"))
    save_target(config, Target(id="M 13"))
    store = QualityStore(str(Path(str(config.get_library_path())) / "astrometrics.db"))

    def measure(frame: str, target_id: str | None) -> None:
        """Store one measurement of a frame."""
        store.write_measurements([
            QualityMeasurement(
                metric="frame.background_level_adu",
                definition_version=1,
                subject=QualitySubject(level=SubjectLevel.FRAME, subject_id=frame, target_id=target_id),
                status=MeasurementStatus.MEASURED,
                value=1.0,
                origin=MeasurementOrigin.MEASURED,
                run_id=frame,
                measured_at=datetime(2026, 12, 25, tzinfo=UTC),
            )
        ])

    before = targets.get_record_versions().versions
    measure("a", "M 31")
    measured = targets.get_record_versions().versions
    assert measured["M 31"] != before["M 31"]
    assert measured["M 13"] == before["M 13"]

    store.delete_frame_measurements(["a"])
    assert targets.get_record_versions().versions == before

    measure("dark", None)
    changed = targets.get_record_versions().versions
    assert all(changed[name] != before[name] for name in before)
