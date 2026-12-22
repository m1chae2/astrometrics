"""Tests for `calibration.frames`: query, add, reindex, delete and restore.

Calibration frames are captured files, so these tests also prove that only
`delete`, with the token of its list, removes one, and that nothing moves or
changes one that is in the library.
"""

import os
from pathlib import Path

import pytest

from astrometricslib import Camera, ObservatoryConfiguration, Telescope
from astrometricslib.api.calibration import CalibrationCatalog
from astrometricslib.api.test.calibration_library_support import (
    CAMERA,
    files_on_disk,
    flat_folder,
    make_catalog,
    write_bias,
    write_dark,
    write_flat,
)
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.errors import ConflictError, InvalidArgumentError, NotFoundError
from astrometricslib.models.quality.measurement import SubjectLevel
from astrometricslib.models.target import FrameRecord
from astrometricslib.pipelines.stacking import calibration_changes


@pytest.fixture
def catalog(tmp_path: Path) -> CalibrationCatalog:
    """Make a measured library of 3 darks, 3 biases and 3 flats.

    Returns
    -------
    catalog : `CalibrationCatalog`
        The catalog.
    """
    for index in range(3):
        write_dark(tmp_path / "frames" / "darks" / f"Dark_{index}.fits", 100 + index)
        write_bias(tmp_path / "frames" / "biases" / f"Bias_{index}.fits", index)
        write_flat(flat_folder(tmp_path) / f"Flat_{index}.fits", 200 + index)
    catalog = make_catalog(tmp_path)
    catalog.frames.reindex()
    return catalog


def _leave_out(catalog: CalibrationCatalog, path: str) -> None:
    """Mark a dark the way the defect check does."""
    library = catalog._calibration_library
    library.replace_dark_defect_verdicts([path], {path: {"verdict": "omit", "reason": "a bright line"}})
    library.save_library()


def test_query_lists_the_files_with_their_settings(catalog: CalibrationCatalog) -> None:
    """Every file is listed once, with what the library files it under."""
    frames = catalog.frames.query()
    assert [frame.kind for frame in frames] == ["dark"] * 3 + ["bias"] * 3 + ["flat"] * 3
    dark, flat = frames[0], frames[-1]
    assert (dark.capture.camera, dark.capture.gain, dark.capture.offset, dark.capture.binning) == (
        CAMERA,
        0,
        10,
        1,
    )
    assert (dark.capture.exposure_s, dark.capture.sensor_temperature_c) == (30.0, -9.0)
    assert (dark.status, dark.exclusion) == ("included", None)
    assert flat.capture.filter is FilterType.L
    assert catalog.frames.query("bias", limit=2).next_offset == 2
    assert catalog.frames.query(limit=0).total == 9


def test_query_narrows_by_filter_and_refuses_unknown_choices(catalog: CalibrationCatalog) -> None:
    """A filter picks flats only, because no other kind has one."""
    assert [frame.kind for frame in catalog.frames.query(filter="l")] == ["flat"] * 3
    assert catalog.frames.query(filter="Ha").total == 0
    with pytest.raises(InvalidArgumentError):
        catalog.frames.query("lamp")  # ty: ignore[invalid-argument-type]
    with pytest.raises(InvalidArgumentError):
        catalog.frames.query(status="lost")  # ty: ignore[invalid-argument-type]


def test_reads_and_reindexes_leave_every_file_as_it_was(catalog: CalibrationCatalog, tmp_path: Path) -> None:
    """No read, reindex or restore moves, changes or removes a frame."""
    before = files_on_disk(tmp_path)
    dark = catalog.frames.query("dark")[0]
    _leave_out(catalog, dark.path)
    catalog.query()
    catalog.frames.restore(catalog.frames.query(status="excluded"))
    catalog.frames.reindex(prune_missing=True)
    catalog.frames.delete(catalog.frames.query())
    assert files_on_disk(tmp_path) == before


def test_reindex_reports_what_is_new_measured_and_gone(catalog: CalibrationCatalog, tmp_path: Path) -> None:
    """A second run finds nothing. A missing file is dropped on request."""
    again = catalog.frames.reindex()
    assert (again.added, again.updated, again.removed) == ([], [], [])
    assert again.job.job_type == "reindex"

    new = write_dark(tmp_path / "frames" / "darks" / "Dark_new.fits", 7)
    gone = tmp_path / "frames" / "biases" / "Bias_0.fits"
    gone.unlink()
    report = catalog.frames.reindex()
    assert (report.added, report.removed) == ([new], [])
    assert catalog.query("dark")[0].measured_frame_count == 4
    assert catalog.frames.reindex(prune_missing=True).removed == [str(gone)]
    with pytest.raises(InvalidArgumentError):
        catalog.frames.reindex("lamp")  # ty: ignore[invalid-argument-type]


def test_add_moves_measures_and_returns_the_new_frames(catalog: CalibrationCatalog, tmp_path: Path) -> None:
    """A flat goes under the configuration's telescope and is measured."""
    incoming = tmp_path / "incoming"
    write_flat(incoming / "a.fits", 1, "Ha")
    write_bias(incoming / "b.fits", 2)
    configuration = ObservatoryConfiguration(
        name="test",
        telescope=Telescope(id="lens", name="Lens", focal_length_mm=300),
        camera=Camera(id="c", name=CAMERA, pixel_size_um=3.76, sensor_width_px=3008, sensor_height_px=3008),
    )
    added = catalog.frames.add([incoming], configuration=configuration)

    assert [frame.kind for frame in added] == ["bias", "flat"]
    assert all(os.path.exists(frame.path) for frame in added)
    assert "Lens" in Path(added[1].path).parts
    (flat,) = catalog.query("flat", configuration=configuration)
    assert flat.measured_frame_count == 1
    assert catalog.query("bias")[0].measured_frame_count == 4
    assert not list(incoming.glob("*.fits"))


def test_add_refuses_text_and_a_missing_path(catalog: CalibrationCatalog, tmp_path: Path) -> None:
    """A wrong path is an error, not an empty answer."""
    with pytest.raises(InvalidArgumentError):
        catalog.frames.add(str(tmp_path))
    with pytest.raises(NotFoundError):
        catalog.frames.add([tmp_path / "nothing"])


def test_add_never_replaces_a_frame_of_the_same_name(catalog: CalibrationCatalog, tmp_path: Path) -> None:
    """The library's frame stays, and so does the new file."""
    first = write_dark(tmp_path / "one" / "Dark_001.fits", 1)
    (held,) = catalog.frames.add([first])
    content = Path(held.path).read_bytes()
    second = Path(write_dark(tmp_path / "two" / "Dark_001.fits", 2))
    other = second.read_bytes()

    assert len(catalog.frames.add([second.parent])) == 0
    assert Path(held.path).read_bytes() == content
    assert second.read_bytes() == other


def test_a_failed_measurement_does_not_fail_the_add(
    catalog: CalibrationCatalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The frames are in the library all the same."""

    def broken(*_: object, **__: object) -> None:
        """Fail like a broken measurement.

        Raises
        ------
        OSError
            Always.
        """
        raise OSError("broken")

    monkeypatch.setattr(calibration_changes, "_measure", broken)
    assert len(catalog.frames.add([write_bias(tmp_path / "in" / "new.fits", 5)])) == 1


def test_delete_asks_first_then_removes_the_files_and_all_that_is_stored(
    catalog: CalibrationCatalog, tmp_path: Path
) -> None:
    """Only the chosen files go, with their entries and their numbers."""
    from astrometricslib._internal.drivers.quality_store import QualityStore, quality_database_path

    chosen = [catalog.frames.query(kind)[0] for kind in ("dark", "bias", "flat")]
    before = files_on_disk(tmp_path)
    answer = catalog.frames.delete(chosen)
    assert answer.outcome == "needs_token"
    assert [(item.kind, item.name) for item in answer.items] == [("frame", frame.path) for frame in chosen]
    assert files_on_disk(tmp_path) == before

    result = catalog.frames.delete(chosen, token=answer.token)
    assert (result.outcome, result.failed, result.job is None) == ("deleted", [], False)
    assert set(before) - set(files_on_disk(tmp_path)) == {frame.path for frame in chosen}

    reread = make_catalog(tmp_path)
    assert reread.frames.query(limit=0).total == 6
    assert {row.kind: row.frame_count for row in reread.query()} == {"dark": 2, "bias": 2, "flat": 2}
    assert "frames were added or removed" in reread.query("flat")[0].checks[0].detail
    store = QualityStore(quality_database_path(catalog._config))
    subjects = {row.subject.subject_id for row in store.query(level=SubjectLevel.FRAME)}
    assert len(subjects) == 4
    assert f"calibration/dark/{Path(chosen[0].path).name}" not in subjects
    # Made again, the call finds the files gone and has nothing to do.
    again = catalog.frames.delete(chosen)
    assert catalog.frames.delete(chosen, token=again.token).failed == []


def test_delete_refuses_an_old_token_and_anything_not_in_the_library(
    catalog: CalibrationCatalog, tmp_path: Path
) -> None:
    """Nothing is deleted when the list changed or names another file."""
    dark, other = catalog.frames.query("dark")[:2]
    token = catalog.frames.delete([dark]).token
    before = files_on_disk(tmp_path)
    with pytest.raises(ConflictError):
        catalog.frames.delete([dark, other], token=token)
    with pytest.raises(ConflictError):
        catalog.frames.delete([dark], token=token[::-1])
    os.utime(dark.path, ns=(1, 1))
    with pytest.raises(ConflictError):
        catalog.frames.delete([dark], token=token)

    light = Path(write_dark(tmp_path / "frames" / "lights" / "M 1" / "light.fits", 9))
    with pytest.raises(InvalidArgumentError):
        catalog.frames.delete([dark.model_copy(update={"path": str(light)})])
    with pytest.raises(InvalidArgumentError):
        catalog.frames.delete([dark.path])  # ty: ignore[invalid-argument-type]
    with pytest.raises(InvalidArgumentError):
        catalog.frames.delete([FrameRecord(path=dark.path)])  # ty: ignore[invalid-argument-type]
    with pytest.raises(InvalidArgumentError):
        catalog.frames.delete(catalog.frames.query(limit=1))
    assert set(before) <= set(files_on_disk(tmp_path))


def test_restore_uses_a_left_out_dark_for_good(catalog: CalibrationCatalog, tmp_path: Path) -> None:
    """The defect check may warn about it later, but not leave it out."""
    dark = catalog.frames.query("dark")[0]
    _leave_out(catalog, dark.path)
    (excluded,) = catalog.frames.query(status="excluded")
    assert (excluded.path, excluded.status, excluded.exclusion.kind) == (dark.path, "excluded", "defect")
    assert excluded.exclusion.reason == "a bright line"
    assert catalog.frames.query("dark").total == 2

    (restored,) = catalog.frames.restore([excluded])
    assert (restored.path, restored.status) == (dark.path, "included")
    reread = make_catalog(tmp_path)
    _leave_out(reread, dark.path)
    assert reread.frames.query("dark").total == 3
    assert reread._calibration_library.dark_defect_verdicts[dark.path]["verdict"] == "warn"
    with pytest.raises(NotFoundError):
        catalog.frames.restore([restored])
