"""Tests for the version 5 tables of the library database.

They check that targets and stars read back exactly as saved (NaN, a value
that is not finite, `None` against an empty list, times without a zone,
the set of fields given),
that a save writes only what changed so two programs that change different
frames or fields of one target both keep their change, that spectra round-trip
through their FITS files, that a missing spectrum file leaves the spectrum out
with a warning, that a database in the old layout is refused, and that a
column the library no longer uses is dropped when the library opens. A star's
points and spectrum need frames and a spectral stack in the library, so the
star tests save a seeded target first. Every record part, a rerun, two stacks
and detections are checked in `test_library_star_records.py`.
"""

import logging
import math
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from astropy.coordinates import Angle, SkyCoord

from astrometricslib._internal.drivers.fits_access import read_table_file
from astrometricslib._internal.drivers.library_tables import (
    LIBRARY_SCHEMA_VERSION,
    LibrarySchemaError,
    StarStore,
    TargetStore,
    forget_checked_databases,
    list_missing_spectrum_files,
    open_library_database,
    resolve_spectrum_path,
    sweep_orphan_spectrum_files,
    unmapped_model_fields,
    write_spectrum_file,
)
from astrometricslib.models.quality.quality_summary import (
    AstrometryPipelineQualityMetrics,
    AstrometryQualitySummary,
)
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import SpectrumClassification
from astrometricslib.models.target import FrameCapture, FramePointing, FrameRecord, Stack, Target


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
        Stack(configuration_id="cam@405mm", filter="Star Analyzer 200", stacked_image="/s/spec.fits")
    )
    TargetStore(database).save([target])
    return database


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
        name="Dumbbell",
        sky=SkyCoord("19h 59m 36s", "22° 43′ 16″", unit=("hourangle", "deg")),
        catalog={"major_axis": Angle(8.0, "arcmin")},
        frames=[
            FrameRecord(
                path=f"/frames/{target_id}/light_{index}.fits",
                capture=FrameCapture(
                    gain=100,
                    exposure_s=60.0,
                    started_at=1_700_000_000.0 + index,
                    camera="ZWO ASI533MM Pro",
                    focuser_position=1200,
                ),
                pointing=FramePointing(airmass=math.nan if index == 1 else 1.2),
            )
            for index in range(frames)
        ],
        stacks=[
            Stack(configuration_id="cam@405mm", filter="Luminance", stacked_image="/s/a.fits"),
            Stack(configuration_id="cam@405mm", filter="R", stacked_image="/s/b.fits"),
        ],
    )


def test_every_model_field_has_a_column_or_json() -> None:
    """Every field of the target, frame and stack models has a column."""
    assert unmapped_model_fields() == {"Target": [], "FrameRecord": [], "Stack": []}


def test_target_round_trip_is_exact(database: str) -> None:
    """A target reads back with the same values and the same set fields."""
    target = _target()
    TargetStore(database).save([target])
    (loaded,) = TargetStore(database).load()
    assert _same(loaded.model_dump(), target.model_dump())
    # A loaded target has every field set, as a full stored record gave.
    assert loaded.model_fields_set == set(Target.model_fields)
    assert loaded.frames[0].model_fields_set >= target.frames[0].model_fields_set
    assert math.isnan(loaded.frames[1].pointing.airmass)
    assert loaded.frames[0].capture.focuser_position == 1200


def test_a_stacks_job_and_time_are_saved_and_left_alone(database: str) -> None:
    """A stack keeps its job and time whatever else is saved on it."""
    target = _target()
    target.stacks[0].job_id = "job-1"
    target.stacks[0]._mid_exposure_timestamp = 1_700_000_100.5
    store = TargetStore(database)
    store.save([target])

    (loaded,) = store.load()
    assert [stack.job_id for stack in loaded.stacks] == ["job-1", None]

    # Another pipeline writes its summary on the stack.
    loaded.stacks[0].quality.astrometry = AstrometryQualitySummary(
        target_id=loaded.id,
        astrometry_metrics=AstrometryPipelineQualityMetrics(
            sources_detected=1, solve_attempted=True, plate_solve_succeeded=True, simbad_matched_count=0
        ),
    )
    store.save([loaded])
    assert [stack.job_id for stack in store.load()[0].stacks] == ["job-1", None]

    assert [stack._mid_exposure_timestamp for stack in store.load()[0].stacks] == [1_700_000_100.5, None]

    loaded.stacks[0].job_id = "job-2"
    store.save([loaded])
    assert [stack.job_id for stack in store.load()[0].stacks] == ["job-2", None]


def test_target_parts_that_are_not_known_stay_none(database: str) -> None:
    """A target with no position and no catalog values reads back so."""
    store = TargetStore(database)
    store.save([Target(id="Odd"), Target(id="Sized", catalog={"minor_axis": Angle(90, "arcsec")})])
    odd, sized = store.load()
    assert (odd.sky, odd.catalog) == (None, None)
    assert (sized.catalog.minor_axis.arcmin, sized.catalog.object_type) == (1.5, None)

    odd.sky, odd.sky_unverified = SkyCoord(1.25, -2.5, unit="deg"), True
    odd.catalog = {"object_type": "G", "position_angle": Angle(35, "deg")}
    sized.catalog = None
    store.save([odd, sized])
    odd, sized = store.load()
    assert (odd.sky.ra.deg, odd.sky.dec.deg, odd.sky_unverified) == (1.25, -2.5, True)
    assert (odd.catalog.object_type, odd.catalog.position_angle.deg) == ("G", 35.0)
    assert sized.catalog is None


def test_a_kept_stack_that_learns_its_setup_keeps_its_row(database: str) -> None:
    """The row's key changes, not the row, so what points at it stays."""
    target = _target()
    target.stacks = [
        Stack(stacked_image="/s/a.fits", job_id="job-1"),
        Stack(configuration_id="cam", filter="R", stacked_image="/s/b.fits"),
    ]
    rows = "SELECT stack_key, stacked_image FROM stacks ORDER BY 1"
    store = TargetStore(database)
    store.save([target])
    with sqlite3.connect(database) as connection:
        before = connection.execute(rows).fetchall()

    (loaded,) = store.load()
    loaded.stacks[0].configuration_id, loaded.stacks[0].filter = "cam", "Luminance"
    store.save([loaded])
    store.save([loaded])

    with sqlite3.connect(database) as connection:
        assert connection.execute(rows).fetchall() == before
    assert [(stack.configuration_id, stack.filter) for stack in store.load()[0].stacks] == [
        ("cam", "Luminance"),
        ("cam", "R"),
    ]

    # A new stack over the same file, made by another job, is another stack.
    loaded.stacks[0].configuration_id, loaded.stacks[0].job_id = "other cam", "job-2"
    store.save([loaded])
    with sqlite3.connect(database) as connection:
        after = connection.execute(rows).fetchall()
    assert dict(after).keys() != dict(before).keys()


def test_disjoint_concurrent_frame_saves_both_survive(database: str) -> None:
    """Two programs changing different frames of a target keep both."""
    TargetStore(database).save([_target()])
    (first,) = TargetStore(database).load()
    (second,) = TargetStore(database).load()
    first.frames[0]._quality_measured_file_size = 111
    second.frames[2]._quality_measured_file_size = 333
    second.name = "Apple Core"
    TargetStore(database).save([second])
    TargetStore(database).save([first])
    (stored,) = TargetStore(database).load()
    assert stored.frames[0]._quality_measured_file_size == 111
    assert stored.frames[2]._quality_measured_file_size == 333
    assert stored.name == "Apple Core"


def test_concurrent_field_changes_combine_column_by_column(database: str) -> None:
    """Changes to different target fields by two programs both survive."""
    TargetStore(database).save([_target()])
    (first,) = TargetStore(database).load()
    (second,) = TargetStore(database).load()
    first.name = "Dumbbell Nebula"
    second.catalog.object_type = "PN"
    TargetStore(database).save([first])
    TargetStore(database).save([second])
    (stored,) = TargetStore(database).load()
    assert (stored.name, stored.catalog.object_type) == ("Dumbbell Nebula", "PN")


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
    stale.frames[0]._quality_measured_file_size = 5

    def keep_stamp(existing: Target | None, updated: Target) -> Target:
        """Copy one stamp onto the stored target.

        Returns
        -------
        merged : `Target`
            The stored target with the stamp.
        """
        assert existing is not None
        existing.frames[0]._quality_measured_file_size = updated.frames[0]._quality_measured_file_size
        return existing

    TargetStore(database).save([stale], keep_stamp)
    (stored,) = TargetStore(database).load()
    assert stored.frames[0]._quality_measured_file_size == 5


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
    target.frames[0].capture.camera = "Nikon"
    TargetStore(database).save([target])
    after = TargetStore(database).signs()
    assert after["M 27"][0] == before["M 27"][0] + 1


def _star(
    make_star: Callable[..., Any], make_spectrum: Callable[..., Any], star_id: str = "Gaia DR3 1"
) -> StellarObject:
    """Build a star with a four-frame light curve and a spectrum.

    Parameters
    ----------
    make_star, make_spectrum : `~collections.abc.Callable`
        The conftest fixtures.
    star_id : `str`, optional
        The star's id.

    Returns
    -------
    star : `StellarObject`
        The star. The light curve holds a NaN and an infinity, and the
        spectrum names the one spectral stack of the seeded target.
    """
    star = make_star(
        star_id,
        frame_paths=_frame_paths(4),
        spectra=[make_spectrum(configuration_id="cam@405mm", spectral_type="G")],
    )
    star.name = "Test star"
    flux = star.light_curve["flux"]
    flux[1] = math.nan * flux.unit
    flux[2] = math.inf * flux.unit
    return star


def test_star_round_trip_is_exact(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """A star reads back equal, light curve and spectrum included."""
    star = _star(make_star, make_spectrum)
    StarStore(library, stacks).save([star])
    (loaded,) = StarStore(library, stacks).get_by_ids([star.id])
    assert loaded == star
    # A value that is not finite is stored as a gap and reads back as NaN.
    assert math.isnan(loaded.light_curve["flux"][1].value)
    assert math.isnan(loaded.light_curve["flux"][2].value)
    with sqlite3.connect(library) as connection:
        assert connection.execute("SELECT COUNT(*) FROM photometry_measurements").fetchone()[0] == 4


def test_a_star_with_nothing_measured_reads_back_empty(library: str, stacks: str) -> None:
    """No light curve reads as `None`, no spectrum as an empty list."""
    StarStore(library, stacks).save([StellarObject(id="A"), StellarObject(id="B", name="B")])
    loaded = {item.id: item for item in StarStore(library, stacks).get_by_ids(["A", "B"])}
    assert loaded["A"].light_curve is None and loaded["A"].spectra == []
    assert loaded["A"].sky is None and loaded["A"].catalog is None
    assert loaded["B"].name == "B"
    assert not loaded["B"]._holds_part("light_curve") and not loaded["B"]._holds_part("spectra")


def test_spectrum_file_rewritten_only_when_arrays_change(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """Saving unchanged arrays keeps the file; new arrays replace it."""
    star = _star(make_star, make_spectrum)
    StarStore(library, stacks).save([star])
    with sqlite3.connect(library) as connection:
        (first_path,) = connection.execute("SELECT file_path FROM spectra").fetchone()
    first_file = resolve_spectrum_path(first_path, stacks)
    modified = os.stat(first_file).st_mtime_ns
    star.spectra[0] = star.spectra[0].model_copy(
        update={"classification": SpectrumClassification(spectral_type="K")}
    )
    StarStore(library, stacks).save([star])
    assert os.stat(first_file).st_mtime_ns == modified
    changed = make_spectrum(configuration_id="cam@405mm", spectral_type="K")
    changed.data.flux[0] = 5.0 * changed.data.flux.unit
    star.spectra = [changed]
    StarStore(library, stacks).save([star])
    with sqlite3.connect(library) as connection:
        (second_path,) = connection.execute("SELECT file_path FROM spectra").fetchone()
    assert second_path != first_path
    assert not os.path.exists(first_file)
    (loaded,) = StarStore(library, stacks).get_by_ids([star.id])
    assert loaded.spectra[0].data.flux[0].value == pytest.approx(5.0)
    assert loaded.spectra[0].classification.spectral_type == "K"


def test_spectrum_fits_round_trip_is_bit_exact(tmp_path: Path) -> None:
    """The FITS writer and reader keep every value, NaN and infinity."""
    path = str(tmp_path / "spectrum.fits")
    values = [0.1, -0.0, math.nan, math.inf, 1e-300]
    write_spectrum_file(
        path,
        {"WAVELENGTH": values, "FLUX": [1.0] * 5},
        [],
        star_id="Vega",
        target_id="Vega",
        configuration_id=None,
        job_id="job-1",
    )
    _, columns = read_table_file(path, "SPECTRUM")
    assert [float(value).hex() for value in columns["WAVELENGTH"]] == [value.hex() for value in values]
    assert list(columns) == ["WAVELENGTH", "FLUX"]


def test_missing_spectrum_file_leaves_the_spectrum_out_with_a_warning(
    library: str,
    stacks: str,
    caplog: pytest.LogCaptureFixture,
    make_star: Callable[..., Any],
    make_spectrum: Callable[..., Any],
) -> None:
    """A missing file leaves the spectrum out; a save keeps its row."""
    StarStore(library, stacks).save([_star(make_star, make_spectrum)])
    with sqlite3.connect(library) as connection:
        (relative,) = connection.execute("SELECT file_path FROM spectra").fetchone()
    os.remove(resolve_spectrum_path(relative, stacks))
    assert list_missing_spectrum_files(library, stacks) == [("Gaia DR3 1", relative)]
    with caplog.at_level(logging.WARNING):
        (loaded,) = StarStore(library, stacks).get_by_ids(["Gaia DR3 1"])
        assert loaded.spectra == []
    assert "missing or unreadable" in caplog.text
    StarStore(library, stacks).save([loaded])
    with sqlite3.connect(library) as connection:
        row = connection.execute(
            "SELECT s.file_path, o.has_spectra FROM spectra s JOIN stellar_objects o USING (star_key)"
        ).fetchone()
    assert row == (relative, 1)


def test_delete_star_removes_points_and_file(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """Deleting a star removes its points, its spectrum row and its file."""
    StarStore(library, stacks).save([_star(make_star, make_spectrum)])
    with sqlite3.connect(library) as connection:
        (relative,) = connection.execute("SELECT file_path FROM spectra").fetchone()
    StarStore(library, stacks).delete(["Gaia DR3 1"])
    with sqlite3.connect(library) as connection:
        assert connection.execute("SELECT COUNT(*) FROM photometry_measurements").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM spectra").fetchone()[0] == 0
    assert not os.path.exists(resolve_spectrum_path(relative, stacks))


def test_orphan_sweep_deletes_only_old_unused_files(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """The sweep deletes an unused old file and keeps used and new ones."""
    StarStore(library, stacks).save([_star(make_star, make_spectrum)])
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


@pytest.mark.parametrize("for_read", [True, False])
def test_the_previous_layout_is_refused_with_the_script_name(database: str, for_read: bool) -> None:
    """A library that can be moved is refused, naming the script."""
    TargetStore(database).save([_target()])
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("UPDATE library_schema SET version = ?", (LIBRARY_SCHEMA_VERSION - 1,))
    forget_checked_databases()
    with pytest.raises(LibrarySchemaError, match=r"astrometricslib\.scripts\.migrate_library"):
        open_library_database(database, for_read=for_read)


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


def test_spectrum_row_stores_the_job_id_of_the_run(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """The spectrum row stores the job id its spectrum carries."""
    star = make_star("S", spectra=[make_spectrum(configuration_id="cam@405mm", job_id="job-7")])
    StarStore(library, stacks).save([star])
    with sqlite3.connect(library) as connection:
        (job_id,) = connection.execute("SELECT generated_by_job_id FROM spectra").fetchone()
    assert job_id == "job-7"
