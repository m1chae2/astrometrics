"""Tests for the rows of the version 3 layout that hold a star's measurements.

A star has one light-curve row for each frame, one spectrum row for each
stack and one detection row for each stack. The tests check that a rerun
replaces only its own rows, that two stacks give two spectra while the star
still reads in today's shape (its newest spectrum), that detection values go
to the stack they were found in (and stay in the star's record when no stack
is known), that a frame or stack that is still in a target keeps its key, and
that a measurement that cannot be tied to a frame or a stack is refused.
"""

import math
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from astrometricslib._internal.drivers.library_tables import (
    LightCurveFrame,
    StackReference,
    StarStore,
    TargetStore,
    attach_detection_stack,
    attach_light_curve_frames,
    attach_spectrum_stack,
    copy_write_context,
    forget_checked_databases,
)
from astrometricslib.foundation.errors import StorageError
from astrometricslib.models.stellar_source import PhotometryResult, SpectroscopyResult, StellarObject
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target

FRAME_START = datetime(2026, 10, 3, 4, 5, 6)
"""The time of the first frame of the test target."""


def _target(target_id: str = "M 27", stack_filters: tuple[str, ...] = ("L", "Star Analyzer 200")) -> Target:
    """Build a target with four frames and one stack for each filter.

    Returns
    -------
    target : `Target`
        The target.
    """
    return Target(
        id=target_id,
        common_name=target_id,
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
                configurationId="setup-1",
            )
            for index in range(4)
        ],
        stacks=[
            StackConfigurationResult(
                configuration_key="cam@405mm", filter=name, stacked_image=f"/s/{name.replace(' ', '_')}.fits"
            )
            for name in stack_filters
        ],
    )


@pytest.fixture
def library(tmp_path: Path) -> str:
    """Give a library that holds target M 27 (imaging and spectral stack).

    Returns
    -------
    path : `str`
        The database file.
    """
    forget_checked_databases()
    database = str(tmp_path / "library" / "astrometrics.db")
    TargetStore(database).save([_target()])
    return database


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


def _light_star(star_id: str, frame_indices: list[int], flux: float, job_id: str = "job-1") -> StellarObject:
    """Build a star with one point on each of the given frames of M 27.

    Returns
    -------
    star : `StellarObject`
        The star, with its frames named.
    """
    star = StellarObject(
        id=star_id,
        target_ids=["M 27"],
        photometry=PhotometryResult(
            timestamps=[FRAME_START + timedelta(seconds=index) for index in frame_indices],
            fluxes=[flux + index for index in frame_indices],
            time_bjd_tdb=[2460000.5 + index for index in frame_indices],
            is_saturated=[False] * len(frame_indices),
            generated_by_job_id=job_id,
        ),
    )
    attach_light_curve_frames(
        star,
        [
            LightCurveFrame(frame_path=f"/frames/M 27/light_{index}.fits", session_id="night-1", channel="G")
            for index in frame_indices
        ],
    )
    return star


def _spectrum_star(star_id: str, stack: StackReference, wavelengths_shift: float = 0.0) -> StellarObject:
    """Build a star with a spectrum for the given stack.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    star = StellarObject(
        id=star_id,
        target_ids=["M 27"],
        spectroscopy=SpectroscopyResult(
            wavelengths_angstrom=[4000.0 + wavelengths_shift, 5000.0, 6000.0],
            intensities=[1.0, 2.0, 3.0],
            self_determined_spectral_type="G",
            generated_by_job_id="job-spec",
        ),
    )
    attach_spectrum_stack(star, stack)
    return star


def _rows(database: str, sql: str) -> list[tuple]:
    """Run a query on the database and give its rows.

    Returns
    -------
    rows : `list` [`tuple`]
        The rows.
    """
    with sqlite3.connect(database) as connection:
        return connection.execute(sql).fetchall()


def test_points_are_stored_one_row_per_frame(library: str, stacks: str) -> None:
    """Each point is a row of its frame, with the frame's and run's details."""
    StarStore(library, stacks).save([_light_star("A", [0, 1, 2], 10.0)])
    rows = _rows(
        library,
        "SELECT f.path, p.exposure_s, p.configuration_id, p.session_id, p.channel, p.job_id, p.time_bjd_tdb "
        "FROM photometry_measurements p JOIN frames f USING (frame_key) ORDER BY f.path",
    )
    assert rows == [
        (f"/frames/M 27/light_{index}.fits", 60.0, "setup-1", "night-1", "G", "job-1", 2460000.5 + index)
        for index in range(3)
    ]


def test_a_rerun_replaces_only_the_frames_it_measured(library: str, stacks: str) -> None:
    """A second run's points replace their frames' rows; other frames stay."""
    store = StarStore(library, stacks)
    store.save([_light_star("A", [0, 1, 2, 3], 10.0, job_id="first")])
    store.save([_light_star("A", [1, 2], 100.0, job_id="second")])
    (loaded,) = store.get_by_ids(["A"])
    assert loaded.photometry.fluxes == [10.0, 101.0, 102.0, 13.0]
    rows = _rows(library, "SELECT job_id FROM photometry_measurements ORDER BY time_us")
    assert rows == [("first",), ("second",), ("second",), ("first",)]


def test_saving_a_star_read_keeps_what_the_rows_hold(library: str, stacks: str) -> None:
    """A star read and saved again writes back what its rows held."""
    store = StarStore(library, stacks)
    store.save([_light_star("A", [0, 1], 10.0)])
    with sqlite3.connect(library) as connection:
        connection.execute("UPDATE photometry_measurements SET session_id = 'edited'")
    (loaded,) = store.get_by_ids(["A"])
    store.save([loaded])
    assert {row[0] for row in _rows(library, "SELECT session_id FROM photometry_measurements")} == {"edited"}
    (again,) = store.get_by_ids(["A"])
    assert again.photometry.fluxes == loaded.photometry.fluxes


def test_a_star_read_keeps_its_frames_when_saved_under_another_id(library: str, stacks: str) -> None:
    """The points of a renamed star land on the same frames."""
    store = StarStore(library, stacks)
    store.save([_light_star("OLD", [0, 1, 2], 10.0)])
    (loaded,) = store.get_by_ids(["OLD"])
    loaded.id = "NEW"
    store.save([loaded])
    old_frames = _rows(
        library,
        "SELECT frame_key FROM photometry_measurements JOIN stellar_objects USING (star_key) "
        "WHERE id = 'OLD' ORDER BY frame_key",
    )
    new_frames = _rows(
        library,
        "SELECT frame_key FROM photometry_measurements JOIN stellar_objects USING (star_key) "
        "WHERE id = 'NEW' ORDER BY frame_key",
    )
    assert old_frames == new_frames
    assert len(new_frames) == 3


def test_a_star_without_photometry_loses_its_points(library: str, stacks: str) -> None:
    """Saving `photometry=None` removes every light-curve row of the star."""
    store = StarStore(library, stacks)
    star = _light_star("A", [0, 1], 10.0)
    store.save([star])
    star.photometry = None
    store.save([star])
    assert _rows(library, "SELECT COUNT(*) FROM photometry_measurements") == [(0,)]
    assert _rows(library, "SELECT has_photometry, light_curve_points FROM stellar_objects") == [(0, 0)]


def test_a_point_with_no_frame_is_refused(library: str, stacks: str) -> None:
    """A star whose points name no frame of the library cannot be saved."""
    star = _light_star("A", [0, 1], 10.0)
    attach_light_curve_frames(star, [LightCurveFrame(frame_path="/frames/other.fits")] * 2)
    with pytest.raises(StorageError, match="no frame of the library"):
        StarStore(library, stacks).save([star])
    star = StellarObject(
        id="B", photometry=PhotometryResult(timestamps=[FRAME_START], fluxes=[1.0], time_bjd_tdb=[2460000.5])
    )
    with pytest.raises(StorageError, match="attach_light_curve_frames"):
        StarStore(library, stacks).save([star])
    assert _rows(library, "SELECT COUNT(*) FROM stellar_objects") == [(0,)]


def test_a_point_with_no_bjd_time_is_refused(library: str, stacks: str) -> None:
    """Every stored point needs its BJD_TDB time."""
    star = _light_star("A", [0], 10.0)
    star.photometry.time_bjd_tdb = []
    with pytest.raises(StorageError, match="time_bjd_tdb"):
        StarStore(library, stacks).save([star])


def test_lists_edited_after_a_read_are_written_by_their_own_times(library: str, stacks: str) -> None:
    """Points removed after a read still land on the frames of their times."""
    store = StarStore(library, stacks)
    store.save([_light_star("A", [0, 1, 2], 10.0)])
    (loaded,) = store.get_by_ids(["A"])
    loaded.photometry.timestamps = loaded.photometry.timestamps[1:]
    loaded.photometry.fluxes = [500.0, 600.0]
    loaded.photometry.time_bjd_tdb = loaded.photometry.time_bjd_tdb[1:]
    loaded.photometry.is_saturated = loaded.photometry.is_saturated[1:]
    store.save([loaded])
    rows = _rows(library, "SELECT flux FROM photometry_measurements ORDER BY time_us")
    assert rows == [(10.0,), (500.0,), (600.0,)]


def test_two_stacks_give_two_spectra_and_the_star_reads_its_newest(library: str, stacks: str) -> None:
    """Two stacks give two spectra rows; a read gives the newest."""
    with sqlite3.connect(library) as connection:
        connection.execute(
            "INSERT INTO stacks (target_key, position, configuration_key, filter, camera, frames_stacked, "
            "stacked_image, quality_json) SELECT target_key, 9, 'cam2@200mm', 'Star Analyzer 200', 'c', 1, "
            "'/s/b.fits', '{}' FROM targets"
        )
    store = StarStore(library, stacks)
    first = StackReference("M 27", "cam@405mm", "Star Analyzer 200")
    second = StackReference("M 27", "cam2@200mm", "Star Analyzer 200")
    store.save([_spectrum_star("A", first, 0.0)])
    store.save([_spectrum_star("A", second, 5.0)])
    rows = _rows(library, "SELECT stack_key FROM spectra ORDER BY stack_key")
    assert len(rows) == 2
    (loaded,) = store.get_by_ids(["A"])
    assert loaded.spectroscopy.wavelengths_angstrom[0] == pytest.approx(4005.0)
    assert loaded.has_spectra
    store.save([_spectrum_star("A", first, 1.0)])
    assert len(_rows(library, "SELECT * FROM spectra")) == 2
    (newest,) = store.get_by_ids(["A"])
    assert newest.spectroscopy.wavelengths_angstrom[0] == pytest.approx(4001.0)


def test_a_spectrum_rerun_replaces_its_own_row(library: str, stacks: str) -> None:
    """Saving the spectrum of one stack again leaves one row for it."""
    store = StarStore(library, stacks)
    reference = StackReference("M 27", "cam@405mm", "Star Analyzer 200")
    store.save([_spectrum_star("A", reference, 0.0)])
    store.save([_spectrum_star("A", reference, 2.0)])
    assert len(_rows(library, "SELECT * FROM spectra")) == 1
    (loaded,) = store.get_by_ids(["A"])
    assert loaded.spectroscopy.wavelengths_angstrom[0] == pytest.approx(4002.0)


def test_the_only_spectral_stack_of_the_last_target_is_used_without_a_mark(library: str, stacks: str) -> None:
    """With one spectral stack in the star's last target, no mark is needed."""
    star = _spectrum_star("A", StackReference("M 27", "cam@405mm", "Star Analyzer 200"))
    del star.__dict__["_spectrum_stack"]
    StarStore(library, stacks).save([star])
    assert _rows(library, "SELECT COUNT(*) FROM spectra") == [(1,)]


def test_a_spectrum_with_no_stack_is_refused(library: str, stacks: str) -> None:
    """A spectrum with no stack to choose is refused."""
    star = _spectrum_star("A", StackReference("M 27", "cam@405mm", "Star Analyzer 200"))
    del star.__dict__["_spectrum_stack"]
    star.target_ids = ["No such target"]
    with pytest.raises(StorageError, match="attach_spectrum_stack"):
        StarStore(library, stacks).save([star])
    star.__dict__["_spectrum_stack"] = StackReference("M 27", "cam@405mm", "Nothing")
    with pytest.raises(StorageError, match="no such stack"):
        StarStore(library, stacks).save([star])


def test_the_merge_gives_the_stack_to_the_stored_star(library: str, stacks: str) -> None:
    """`copy_write_context` carries a new spectrum's stack across."""
    store = StarStore(library, stacks)
    reference = StackReference("M 27", "cam@405mm", "Star Analyzer 200")
    store.save([_spectrum_star("A", reference, 0.0)])
    new = _spectrum_star("A", reference, 3.0)

    def merge(existing: StellarObject | None, updated: StellarObject) -> StellarObject:
        """Take the update's spectrum and its stack.

        Returns
        -------
        merged : `StellarObject`
            The stored star with the new spectrum.
        """
        existing.spectroscopy = updated.spectroscopy
        copy_write_context(updated, existing, ["spectrum"])
        return existing

    store.save([new], merge)
    assert len(_rows(library, "SELECT * FROM spectra")) == 1
    (loaded,) = store.get_by_ids(["A"])
    assert loaded.spectroscopy.wavelengths_angstrom[0] == pytest.approx(4003.0)


def test_detections_go_to_their_stack_and_read_back(library: str, stacks: str) -> None:
    """A star's pixel values are one row of the stack they were found in."""
    store = StarStore(library, stacks)
    star = StellarObject(
        id="A",
        target_ids=["M 27"],
        star_data={"xcentroid": 10.5, "ycentroid": 20.25, "sharpness": 0.4},
        flux=1234.5,
        radius_px=3.5,
        photometry=None,
        spectroscopy=None,
    )
    attach_detection_stack(star, StackReference("M 27", "cam@405mm", "L"))
    store.save([star])
    assert _rows(library, "SELECT xcentroid, ycentroid, flux, radius_px FROM stack_detections") == [
        (10.5, 20.25, 1234.5, 3.5)
    ]
    assert "starData" not in _rows(library, "SELECT data_json FROM stellar_objects")[0][0]
    (loaded,) = store.get_by_ids(["A"])
    assert loaded.star_data == {"xcentroid": 10.5, "ycentroid": 20.25, "sharpness": 0.4}
    assert loaded.flux == pytest.approx(1234.5)
    assert loaded.radius_px == pytest.approx(3.5)
    (for_other_target,) = store.get_by_ids(["A"], target_id="Another")
    assert for_other_target.star_data == {}


def test_detections_stay_in_the_record_when_no_stack_is_known(library: str, stacks: str) -> None:
    """With two imaging stacks and no mark, the values stay in the record."""
    with sqlite3.connect(library) as connection:
        connection.execute(
            "INSERT INTO stacks (target_key, position, configuration_key, filter, camera, frames_stacked, "
            "stacked_image, quality_json) SELECT target_key, 9, 'cam@405mm', 'R', 'c', 1, '/s/r.fits', '{}' "
            "FROM targets"
        )
    store = StarStore(library, stacks)
    star = StellarObject(
        id="A",
        target_ids=["M 27"],
        star_data={"xcentroid": 1.0},
        flux=5.0,
        photometry=None,
        spectroscopy=None,
    )
    store.save([star])
    assert _rows(library, "SELECT COUNT(*) FROM stack_detections") == [(0,)]
    (loaded,) = store.get_by_ids(["A"])
    assert loaded.star_data == {"xcentroid": 1.0}
    assert loaded.flux == pytest.approx(5.0)


def test_frames_and_stacks_that_remain_keep_their_keys(library: str, stacks: str) -> None:
    """Saving a target made in memory again keeps rows tied to its frames."""
    store = StarStore(library, stacks)
    store.save([_light_star("A", [0, 1, 2, 3], 10.0)])
    store.save([_spectrum_star("A", StackReference("M 27", "cam@405mm", "Star Analyzer 200"))])
    TargetStore(library).save([_target()])
    assert _rows(library, "SELECT COUNT(*) FROM photometry_measurements") == [(4,)]
    assert _rows(library, "SELECT COUNT(*) FROM spectra") == [(1,)]
    smaller = _target()
    smaller.frames = smaller.frames[:2]
    TargetStore(library).save([smaller])
    assert _rows(library, "SELECT COUNT(*) FROM photometry_measurements") == [(2,)]


def test_the_public_shape_is_unchanged(library: str, stacks: str) -> None:
    """A star reads as it was saved: lists, spectrum and no extra fields."""
    star = _light_star("A", [0, 1, 2], 10.0)
    star.spectroscopy = SpectroscopyResult(
        wavelengths_angstrom=[4000.0, 5000.0], intensities=[1.0, math.nan], self_determined_spectral_type="K"
    )
    attach_spectrum_stack(star, StackReference("M 27", "cam@405mm", "Star Analyzer 200"))
    StarStore(library, stacks).save([star])
    (loaded,) = StarStore(library, stacks).get_by_ids(["A"])
    expected = star.model_dump()
    actual = loaded.model_dump()
    assert actual.keys() == expected.keys()
    assert loaded.photometry.fluxes == star.photometry.fluxes
    assert loaded.photometry.time_bjd_tdb == star.photometry.time_bjd_tdb
    assert loaded.photometry.timestamps == star.photometry.timestamps
    assert loaded.spectroscopy.self_determined_spectral_type == "K"
    assert math.isnan(loaded.spectroscopy.intensities[1])
