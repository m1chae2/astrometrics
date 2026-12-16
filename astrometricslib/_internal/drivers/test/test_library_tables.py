"""Tests for the version 3 tables of the library database.

They check that targets and stars read back exactly as saved (NaN, infinity,
`None` against an empty list, times without a zone, the set of fields given),
that a save writes only what changed so two programs that change different
frames or fields of one target both keep their change, that spectra round-trip
through their FITS files, that a missing spectrum file reads as empty arrays
with a warning, that a database in the old layout is refused, and that a
column the library no longer uses is dropped when the library opens. A star's
points and spectrum need frames and a spectral stack in the library, so the
star tests save a seeded target first. The rows of the version 3 layout (a
rerun, two stacks, detections) are checked in `test_library_star_rows.py`.
"""

import logging
import math
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from astrometricslib._internal.drivers.library_tables import (
    LibrarySchemaError,
    LightCurveFrame,
    StackReference,
    StarStore,
    TargetStore,
    attach_light_curve_frames,
    attach_spectrum_stack,
    forget_checked_databases,
    list_missing_spectrum_files,
    read_spectrum_file,
    resolve_spectrum_path,
    sweep_orphan_spectrum_files,
    unmapped_model_fields,
    write_spectrum_file,
)
from astrometricslib.models.stellar_source import PhotometryResult, SpectroscopyResult, StellarObject
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target


@pytest.fixture
def database(tmp_path: Path) -> str:
    """Give the path of a new, empty library database.

    Returns
    -------
    path : `str`
        The database file (not created yet).
    """
    forget_checked_databases()
    return str(tmp_path / "library" / "astrometrics.db")


@pytest.fixture
def stacks(tmp_path: Path) -> str:
    """Give an empty stacks folder.

    Returns
    -------
    path : `str`
        The folder.
    """
    folder = tmp_path / "stacks"
    folder.mkdir()
    return str(folder)


SPECTRAL_STACK = StackReference("M 27", "cam@405mm", "Star Analyzer 200")
"""The spectral stack of the seeded target."""


def _frame_paths(count: int = 4, target_id: str = "M 27") -> list[str]:
    """Give the frame paths `_target` makes.

    Returns
    -------
    paths : `list` [`str`]
        One path per frame.
    """
    return [f"/frames/{target_id}/light_{index}.fits" for index in range(count)]


@pytest.fixture
def library(database: str) -> str:
    """Give a library with target M 27: four frames and a spectral stack.

    Returns
    -------
    path : `str`
        The database file.
    """
    target = _target("M 27", frames=4)
    target.stacks.append(
        StackConfigurationResult(
            configuration_key="cam@405mm", filter="Star Analyzer 200", stacked_image="/s/spec.fits"
        )
    )
    TargetStore(database).save([target])
    return database


def _name_measurements(star: StellarObject, point_count: int) -> StellarObject:
    """Say which frames and which stack a test star's measurements belong to.

    Returns
    -------
    star : `StellarObject`
        The same star.
    """
    attach_light_curve_frames(star, [LightCurveFrame(frame_path=path) for path in _frame_paths(point_count)])
    attach_spectrum_stack(star, SPECTRAL_STACK)
    return star


def _same(first: object, second: object) -> bool:
    """Compare dumped values, with NaN equal to NaN.

    Returns
    -------
    same : `bool`
        `True` when the values are equal.
    """
    if isinstance(first, float) and isinstance(second, float):
        return (math.isnan(first) and math.isnan(second)) or first == second
    if isinstance(first, dict) and isinstance(second, dict):
        return first.keys() == second.keys() and all(_same(first[key], second[key]) for key in first)
    if isinstance(first, (list, tuple)) and isinstance(second, (list, tuple)):
        return len(first) == len(second) and all(_same(a, b) for a, b in zip(first, second, strict=True))
    return first == second


def _target(target_id: str = "M 27", frames: int = 3) -> Target:
    """Build a target with frames and two stacks.

    Returns
    -------
    target : `Target`
        The target.
    """
    return Target(
        id=target_id,
        common_name="Dumbbell",
        ra="19h 59m 36s",
        dec="22° 43′ 16′′",
        major_axis_arcmin=8.0,
        frames=[
            FrameRecord(
                path=f"/frames/{target_id}/light_{index}.fits",
                gain=100,
                exposure_s=60.0,
                timestamp=1_700_000_000.0 + index,
                camera="ZWO ASI533MM Pro",
                airmass=math.nan if index == 1 else 1.2,
                focuserPosition=1200,
            )
            for index in range(frames)
        ],
        stacks=[
            StackConfigurationResult(configuration_key="cam@405mm", filter="L", stacked_image="/s/a.fits"),
            StackConfigurationResult(configuration_key="cam@405mm", filter="R", stacked_image="/s/b.fits"),
        ],
    )


def test_every_model_field_has_a_column_or_json() -> None:
    """Every field of the target, frame and stack models has a column."""
    assert unmapped_model_fields() == {"Target": [], "FrameRecord": [], "StackConfigurationResult": []}


def test_target_round_trip_is_exact(database: str) -> None:
    """A target reads back with the same values and the same set fields."""
    target = _target()
    TargetStore(database).save([target])
    (loaded,) = TargetStore(database).load()
    assert _same(loaded.model_dump(), target.model_dump())
    # A loaded target has every field set, as a full stored record gave.
    assert loaded.model_fields_set == set(Target.model_fields)
    assert loaded.frames[0].model_fields_set >= target.frames[0].model_fields_set
    assert math.isnan(loaded.frames[1].airmass)
    assert loaded.frames[0].focuser_position == 1200


def test_target_with_unreadable_position_saves(database: str) -> None:
    """A position that is not an angle is kept as text with no number."""
    target = Target(id="Odd", ra="nowhere", dec="also nowhere")
    TargetStore(database).save([target])
    (loaded,) = TargetStore(database).load()
    assert loaded.ra == "nowhere"
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT ra_deg FROM targets").fetchone()[0] is None


def test_disjoint_concurrent_frame_saves_both_survive(database: str) -> None:
    """Two programs changing different frames of a target keep both."""
    TargetStore(database).save([_target()])
    (first,) = TargetStore(database).load()
    (second,) = TargetStore(database).load()
    first.frames[0].quality_measured_file_size = 111
    second.frames[2].quality_measured_file_size = 333
    second.common_name = "Apple Core"
    TargetStore(database).save([second])
    TargetStore(database).save([first])
    (stored,) = TargetStore(database).load()
    assert stored.frames[0].quality_measured_file_size == 111
    assert stored.frames[2].quality_measured_file_size == 333
    assert stored.common_name == "Apple Core"


def test_concurrent_field_changes_combine_column_by_column(database: str) -> None:
    """Changes to different target fields by two programs both survive."""
    TargetStore(database).save([_target()])
    (first,) = TargetStore(database).load()
    (second,) = TargetStore(database).load()
    first.main_camera = "ASI533"
    second.simbad_object_type = "PN"
    TargetStore(database).save([first])
    TargetStore(database).save([second])
    (stored,) = TargetStore(database).load()
    assert (stored.main_camera, stored.simbad_object_type) == ("ASI533", "PN")


def test_concurrently_added_frames_are_kept(database: str) -> None:
    """A frame added by one program survives a save of a stale copy."""
    TargetStore(database).save([_target()])
    (first,) = TargetStore(database).load()
    (second,) = TargetStore(database).load()
    first.frames.append(FrameRecord(path="/frames/M 27/new_a.fits"))
    second.frames.append(FrameRecord(path="/frames/M 27/new_b.fits"))
    TargetStore(database).save([first])
    TargetStore(database).save([second])
    (stored,) = TargetStore(database).load()
    paths = [frame.path for frame in stored.frames]
    assert paths[:3] == [f"/frames/M 27/light_{index}.fits" for index in range(3)]
    assert set(paths[3:]) == {"/frames/M 27/new_a.fits", "/frames/M 27/new_b.fits"}


def test_reorder_add_and_remove_frames(database: str) -> None:
    """Reordering, adding and removing frames read back in the new order."""
    TargetStore(database).save([_target(frames=4)])
    (target,) = TargetStore(database).load()
    frames = list(target.frames)
    target.frames = [frames[3], FrameRecord(path="/frames/M 27/extra.fits"), frames[0], frames[2]]
    target.stacks = [target.stacks[1]]
    TargetStore(database).save([target])
    (stored,) = TargetStore(database).load()
    assert [frame.path for frame in stored.frames] == [frame.path for frame in target.frames]
    assert [stack.filter for stack in stored.stacks] == ["R"]


def test_target_without_baseline_replaces_stored(database: str) -> None:
    """A target made in memory replaces the stored one with its id."""
    TargetStore(database).save([_target(frames=4)])
    replacement = _target(frames=1)
    TargetStore(database).save([replacement])
    (stored,) = TargetStore(database).load()
    assert len(stored.frames) == 1


def test_merge_function_sees_stored_target(database: str) -> None:
    """A merge rule receives the stored target and its result is saved."""
    TargetStore(database).save([_target()])
    stale = _target()
    stale.frames[0].quality_measured_file_size = 5

    def keep_stamp(existing: Target | None, updated: Target) -> Target:
        """Copy one stamp onto the stored target.

        Returns
        -------
        merged : `Target`
            The stored target with the stamp.
        """
        assert existing is not None
        existing.frames[0].quality_measured_file_size = updated.frames[0].quality_measured_file_size
        return existing

    TargetStore(database).save([stale], keep_stamp)
    (stored,) = TargetStore(database).load()
    assert stored.frames[0].quality_measured_file_size == 5


def test_delete_removes_children(database: str) -> None:
    """Deleting a target deletes its frames and stacks."""
    TargetStore(database).save([_target(), _target("M 57")])
    TargetStore(database).delete(["M 27"])
    assert [target.id for target in TargetStore(database).load()] == ["M 57"]
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM frames").fetchone()[0] == 3


def test_revision_signs_change_on_save(database: str) -> None:
    """Every save of a target moves its sign."""
    TargetStore(database).save([_target()])
    before = TargetStore(database).signs()
    (target,) = TargetStore(database).load()
    target.frames[0].camera = "Nikon"
    TargetStore(database).save([target])
    after = TargetStore(database).signs()
    assert after["M 27"][0] == before["M 27"][0] + 1


def _star(star_id: str = "Gaia DR3 1") -> StellarObject:
    """Build a star with a light curve (NaN and infinity in it) and a spectrum.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    start = datetime(2026, 10, 3, 4, 5, 6, 123456)
    star = StellarObject(
        id=star_id,
        name="Test star",
        ra=10.5,
        dec=-3.25,
        magnitude=12.0,
        targetIds=["M 27"],
        photometry=PhotometryResult(
            timestamps=[start + timedelta(seconds=30 * index) for index in range(4)],
            fluxes=[1.0, math.nan, math.inf, -math.inf],
            fluxes_normalized=[1.0, 1.1, 0.9, 1.0],
            is_saturated=[False, True, False, False],
            time_bjd_tdb=[2460000.5 + index for index in range(4)],
            rms_mag=0.01,
        ),
        spectroscopy=SpectroscopyResult(
            wavelengths_angstrom=[4000.0, 4001.5, 4003.0],
            intensities=[1.0, math.nan, 3.0],
            intensity_errors=[],
            trail_width_px=[2.0, 2.1, 2.2],
            self_determined_spectral_type="G",
            valid_fraction=0.9,
        ),
    )
    return _name_measurements(star, 4)


def test_star_round_trip_is_exact(library: str, stacks: str) -> None:
    """A star reads back equal, light curve and spectrum included."""
    star = _star()
    StarStore(library, stacks).save([star])
    (loaded,) = StarStore(library, stacks).get_by_ids([star.id])
    assert _same(loaded.model_dump(), star.model_dump())
    assert loaded.photometry.timestamps[0].tzinfo is None
    assert math.isinf(loaded.photometry.fluxes[2])
    assert loaded.spectroscopy.intensity_errors == []
    assert loaded.spectroscopy.quantum_efficiency_corrected_intensities is None
    with sqlite3.connect(library) as connection:
        assert connection.execute("SELECT COUNT(*) FROM photometry_measurements").fetchone()[0] == 4


def test_star_none_and_default_sections(library: str, stacks: str) -> None:
    """`None` sections read back as `None`, default ones as defaults."""
    star = StellarObject(id="A", photometry=None, spectroscopy=None, aliases=[])
    other = StellarObject(id="B")
    StarStore(library, stacks).save([star, other])
    loaded = {item.id: item for item in StarStore(library, stacks).get_by_ids(["A", "B"])}
    assert loaded["A"].photometry is None and loaded["A"].spectroscopy is None
    assert loaded["B"].photometry == PhotometryResult()
    assert loaded["B"].spectroscopy == SpectroscopyResult()


def test_aware_timestamps_read_back_in_utc(library: str, stacks: str) -> None:
    """Times with a zone are kept in UTC and read back aware."""
    moment = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    star = _name_measurements(
        StellarObject(
            id="Z", photometry=PhotometryResult(timestamps=[moment], fluxes=[1.0], time_bjd_tdb=[2460000.5])
        ),
        1,
    )
    StarStore(library, stacks).save([star])
    (loaded,) = StarStore(library, stacks).get_by_ids(["Z"])
    assert loaded.photometry.timestamps == [moment]


def test_unequal_list_lengths_round_trip(library: str, stacks: str) -> None:
    """Lists of different lengths keep their own lengths."""
    star = _name_measurements(
        StellarObject(
            id="U",
            photometry=PhotometryResult(
                fluxes=[1.0, 2.0, 3.0], magnitudes=[10.0], time_bjd_tdb=[2460000.5, 2460001.5, 2460002.5]
            ),
        ),
        3,
    )
    StarStore(library, stacks).save([star])
    (loaded,) = StarStore(library, stacks).get_by_ids(["U"])
    assert loaded.photometry.fluxes == [1.0, 2.0, 3.0]
    assert loaded.photometry.magnitudes == [10.0]


def test_star_without_light_curve_keeps_lengths(library: str, stacks: str) -> None:
    """A star read without its points still knows how many it has."""
    StarStore(library, stacks).save([_star()])
    (loaded,) = StarStore(library, stacks).get_by_ids(["Gaia DR3 1"], light_curves=False)
    assert not loaded.light_curves_included
    assert loaded.photometry.fluxes == []
    assert loaded.has_photometry
    assert loaded.photometry.rms_mag == pytest.approx(0.01)


def test_spectrum_file_rewritten_only_when_arrays_change(library: str, stacks: str) -> None:
    """Saving unchanged arrays keeps the file; new arrays replace it."""
    star = _star()
    StarStore(library, stacks).save([star])
    with sqlite3.connect(library) as connection:
        (first_path,) = connection.execute("SELECT file_path FROM spectra").fetchone()
    first_file = resolve_spectrum_path(first_path, stacks)
    modified = os.stat(first_file).st_mtime_ns
    star.spectroscopy.self_determined_spectral_type = "K"
    StarStore(library, stacks).save([star])
    assert os.stat(first_file).st_mtime_ns == modified
    star.spectroscopy.intensities = [5.0, 6.0, 7.0]
    StarStore(library, stacks).save([star])
    with sqlite3.connect(library) as connection:
        (second_path,) = connection.execute("SELECT file_path FROM spectra").fetchone()
    assert second_path != first_path
    assert not os.path.exists(first_file)
    (loaded,) = StarStore(library, stacks).get_by_ids([star.id])
    assert loaded.spectroscopy.intensities == [5.0, 6.0, 7.0]
    assert loaded.spectroscopy.self_determined_spectral_type == "K"


def test_spectrum_fits_round_trip_is_bit_exact(tmp_path: Path) -> None:
    """The FITS writer and reader keep every value, NaN and empty arrays."""
    path = str(tmp_path / "spectrum.fits")
    values = [0.1, -0.0, math.nan, math.inf, 1e-300]
    write_spectrum_file(
        path,
        {"WAVELENGTH": values, "FLUX": [1.0] * 5},
        ["FLUX_ERR"],
        star_id="Vega",
        target_id="Vega",
        configuration_key=None,
        job_id="job-1",
    )
    arrays = read_spectrum_file(path)
    assert [value.hex() for value in arrays["wavelengthsAngstrom"]] == [value.hex() for value in values]
    assert arrays["intensityErrors"] == []


def test_missing_spectrum_file_reads_empty_with_warning(
    library: str, stacks: str, caplog: pytest.LogCaptureFixture
) -> None:
    """A missing file gives empty arrays and a warning; a save keeps it."""
    StarStore(library, stacks).save([_star()])
    with sqlite3.connect(library) as connection:
        (relative,) = connection.execute("SELECT file_path FROM spectra").fetchone()
    os.remove(resolve_spectrum_path(relative, stacks))
    assert list_missing_spectrum_files(library, stacks) == [("Gaia DR3 1", relative)]
    with caplog.at_level(logging.WARNING):
        (loaded,) = StarStore(library, stacks).get_by_ids(["Gaia DR3 1"])
    assert "missing or unreadable" in caplog.text
    assert loaded.spectroscopy.wavelengths_angstrom == []
    assert loaded.spectroscopy.self_determined_spectral_type == "G"
    StarStore(library, stacks).save([loaded])
    with sqlite3.connect(library) as connection:
        row = connection.execute(
            "SELECT s.file_path, o.has_spectra FROM spectra s JOIN stellar_objects o USING (star_key)"
        ).fetchone()
    assert row == (relative, 1)


def test_delete_star_removes_points_and_file(library: str, stacks: str) -> None:
    """Deleting a star removes its points, its spectrum row and its file."""
    StarStore(library, stacks).save([_star()])
    with sqlite3.connect(library) as connection:
        (relative,) = connection.execute("SELECT file_path FROM spectra").fetchone()
    StarStore(library, stacks).delete(["Gaia DR3 1"])
    with sqlite3.connect(library) as connection:
        assert connection.execute("SELECT COUNT(*) FROM photometry_measurements").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM spectra").fetchone()[0] == 0
    assert not os.path.exists(resolve_spectrum_path(relative, stacks))


def test_orphan_sweep_deletes_only_old_unused_files(library: str, stacks: str) -> None:
    """The sweep deletes an unused old file and keeps used and new ones."""
    StarStore(library, stacks).save([_star()])
    folder = Path(stacks) / "lights" / "M 27" / "spectra"
    orphan = folder / "old__000000000000.fits"
    orphan.write_bytes(b"x")
    os.utime(orphan, (1, 1))
    fresh = folder / "new__000000000000.fits"
    fresh.write_bytes(b"x")
    deleted = sweep_orphan_spectrum_files(library, stacks)
    assert deleted == [os.path.normpath(str(orphan))]
    assert fresh.exists()
    assert len(list(folder.glob("Gaia*"))) == 1


def test_old_layout_is_refused(database: str) -> None:
    """A database in the old layout is refused."""
    os.makedirs(os.path.dirname(database), exist_ok=True)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE targets (id TEXT PRIMARY KEY, name TEXT, ra TEXT, dec TEXT, data_json TEXT)"
        )
    with pytest.raises(LibrarySchemaError, match="layout version 1"):
        TargetStore(database).save([_target()])
    with pytest.raises(LibrarySchemaError):
        StarStore(database, None).get_by_ids(["x"])


def test_removed_bright_object_column_is_dropped(database: str) -> None:
    """A library with the old choice column opens and takes a new target."""
    TargetStore(database).save([_target("M 27")])
    with sqlite3.connect(database) as connection:
        connection.execute(
            "ALTER TABLE targets ADD COLUMN preview_bright_object_json TEXT NOT NULL DEFAULT '{}'"
        )
        # SQLite adds a NOT NULL column to rows that exist only with a default;
        # the old layout had none, which is why the column must go.
    forget_checked_databases()
    TargetStore(database).save([_target("M 57")])
    with sqlite3.connect(database) as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(targets)")]
    assert "preview_bright_object_json" not in columns
    assert sorted(target.id for target in TargetStore(database).load()) == ["M 27", "M 57"]


def test_spectrum_row_stores_the_job_id_of_the_run(library: str, stacks: str) -> None:
    """The spectrum row stores the job id its star carries."""
    star = _star()
    star.spectroscopy.generated_by_job_id = "job-7"
    StarStore(library, stacks).save([star])
    with sqlite3.connect(library) as connection:
        (job_id,) = connection.execute("SELECT generated_by_job_id FROM spectra").fetchone()
    assert job_id == "job-7"
