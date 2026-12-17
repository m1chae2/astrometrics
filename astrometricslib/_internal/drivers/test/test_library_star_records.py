"""Purpose: Test that the library stores and reads back a star's new records.

Description: A star is stored in its row (position, catalog values, photometry
summary, variability), its light-curve rows, its spectra and its stacks'
detection tables. These tests write each record and read it back for equality,
check that a rerun replaces only its own frames, stacks and rows, check the
columnar writers.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.table import QTable
from astropy.time import Time

from astrometricslib._internal.drivers.library_tables import (
    StackReference,
    StarStore,
    TargetStore,
    forget_checked_databases,
    open_library_database,
)
from astrometricslib.foundation.errors import StorageError
from astrometricslib.models.catalog_values import _GAIA_EPOCH, CatalogValues, _catalog_sky
from astrometricslib.models.light_curve import PhotometrySummary, SessionPhotometry, Variability
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target

_FRAME_PATHS = [f"/frames/M 27/light_{index}.fits" for index in range(6)]
_IMAGING_STACK = StackReference("M 27", "cam@405mm", "L")
_SPECTRAL_STACK = StackReference("M 27", "cam@405mm", "Star Analyzer 200")


@pytest.fixture
def library(tmp_path: Path) -> str:
    """Give a library with target M 27, six frames and two stacks.

    Returns
    -------
    path : `str`
        The database file.
    """
    forget_checked_databases()
    database = str(tmp_path / "library" / "astrometrics.db")
    target = Target(
        id="M 27",
        common_name="M 27",
        ra="19h 59m 36s",
        dec="22° 43′ 16′′",
        major_axis_arcmin=8.0,
        frames=[
            FrameRecord(
                path=path,
                exposure_s=60.0,
                timestamp=1_700_000_000.0 + 100.0 * index,
                camera="cam",
                configurationId="setup-1",
                filter="Luminance",
            )
            for index, path in enumerate(_FRAME_PATHS)
        ],
        stacks=[
            StackConfigurationResult(
                configuration_key="cam@405mm",
                configuration_id="setup-1",
                camera="cam",
                filter=name,
                stacked_image=f"/s/{name.replace(' ', '_')}.fits",
            )
            for name in ("L", "Star Analyzer 200")
        ],
    )
    TargetStore(database).save([target])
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


def _full_star(make_star: Callable[..., Any], make_spectrum: Callable[..., Any]) -> StellarObject:
    """Build a star that fills every record part.

    Parameters
    ----------
    make_star, make_spectrum : `~collections.abc.Callable`
        The conftest fixtures.

    Returns
    -------
    star : `StellarObject`
        A star with a catalog, a light curve of three frames, a photometry
        summary, a variability record and one spectrum.
    """
    star = make_star(
        "A", with_catalog=True, frame_paths=_FRAME_PATHS[:3], spectra=[make_spectrum(signal_to_noise=30.0)]
    )
    star.photometry = PhotometrySummary(
        sessions=[SessionPhotometry(session_id="night-1", point_count=3, tie_err=0.01)],
        mean_flux=1001.0 * u.adu / u.s,
        notes=["The gain was assumed."],
        job_id="job-1",
    )
    star.variability = [
        Variability(configuration_id="setup-1", filter="L", point_count=3, score=0.4, p_value=0.2)
    ]
    return star


def test_every_record_part_round_trips(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """A star written and read back equals the star, part by part."""
    store = StarStore(library, stacks)
    star = _full_star(make_star, make_spectrum)
    store.save([star])
    (read,) = store.get_by_ids(["A"])

    assert read == star
    assert read.sky.ra.deg == pytest.approx(299.9)
    assert read.sky_err.to_value(u.arcsec) == pytest.approx(0.3)
    assert read.sky_job_id == "job-astrometry"
    assert read.catalog.aliases == ["A alias"]
    assert read.photometry.notes == ["The gain was assumed."]
    assert read.variability[0].p_value == pytest.approx(0.2)
    assert len(read.light_curve) == 3
    assert read.light_curve.meta["time_site"] == "test site"
    assert read.light_curve["saturated"].dtype == bool
    assert read.spectrum is read.spectra[0]
    assert read.spectra[0].data.meta["extra_arrays"]["TRAIL_Y"][0] == pytest.approx(100.0)


def test_a_read_star_loads_light_curve_and_spectra_late(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """Position and catalog values are at hand; heavy parts load on use."""
    store = StarStore(library, stacks)
    store.save([_full_star(make_star, make_spectrum)])
    (read,) = store.get_by_ids(["A"])
    assert "light_curve" not in read.__dict__
    assert "spectra" not in read.__dict__
    assert read._holds_part("light_curve") and read._holds_part("spectra")
    assert "light_curve" not in read.__dict__
    assert len(read.light_curve) == 3
    assert len(read.spectra) == 1


def test_the_query_columns_come_from_the_new_records(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """The query columns are filled from the records."""
    store = StarStore(library, stacks)
    star = _full_star(make_star, make_spectrum)
    store.save([star])
    connection = open_library_database(library, read_only=True)
    try:
        row = connection.execute("SELECT * FROM stellar_objects WHERE id = 'A'").fetchone()
    finally:
        connection.close()
    assert row["ra"] == pytest.approx(299.9)
    assert row["dec"] == pytest.approx(22.7)
    assert row["magnitude"] == pytest.approx(5.5)
    assert row["has_photometry"] == 1
    assert row["has_spectra"] == 1
    assert row["light_curve_points"] == 3
    assert row["spectral_type"] == "A0"
    assert row["target_id"] == "M 27"


def test_a_rerun_replaces_only_its_own_frames(
    library: str, stacks: str, make_light_curve: Callable[..., Any]
) -> None:
    """Rows of frames the new light curve holds are replaced; others stay."""
    store = StarStore(library, stacks)
    star = StellarObject(id="B", name="B", target_ids=["M 27"], sky=SkyCoord(1 * u.deg, 2 * u.deg))
    star.light_curve = make_light_curve(_FRAME_PATHS[:3], base_flux=1000.0)
    store.save([star])

    rerun = StellarObject(id="B", name="B", target_ids=["M 27"], sky=SkyCoord(1 * u.deg, 2 * u.deg))
    rerun.light_curve = make_light_curve(_FRAME_PATHS[2:5], base_flux=5000.0, first_jd=2460000.52)
    store.save([rerun], lambda existing, updated: _merge_light_curve(existing, updated))
    (read,) = store.get_by_ids(["B"])
    fluxes = {
        path: flux.value
        for path, flux in zip(read.light_curve["frame_path"], read.light_curve["flux"], strict=True)
    }
    assert set(fluxes) == set(_FRAME_PATHS[:5])
    assert fluxes[_FRAME_PATHS[0]] == pytest.approx(1000.0)
    assert fluxes[_FRAME_PATHS[2]] == pytest.approx(5000.0)
    assert fluxes[_FRAME_PATHS[4]] == pytest.approx(5002.0)


def _merge_light_curve(existing: Any, updated: Any) -> Any:
    """Merge a rerun's light curve into the stored star, the rerun winning.

    Parameters
    ----------
    existing : `StellarObject` or `None`
        The stored star.
    updated : `StellarObject`
        The rerun's star.

    Returns
    -------
    merged : `StellarObject`
        The stored star with the merged light curve.
    """
    from astrometricslib.pipelines.shared.star_recording import merge_photometry_stellar_object

    return merge_photometry_stellar_object(existing, updated)


def test_a_light_curve_set_to_none_removes_its_rows(
    library: str, stacks: str, make_star: Callable[..., Any]
) -> None:
    """Assigning None to a loaded light curve deletes the star's rows."""
    store = StarStore(library, stacks)
    store.save([make_star("C", frame_paths=_FRAME_PATHS[:2])])
    (read,) = store.get_by_ids(["C"])
    read.light_curve = None
    store.save([read])
    (again,) = store.get_by_ids(["C"])
    assert again.light_curve is None
    assert not again._holds_part("light_curve")


def test_saving_an_untouched_read_star_keeps_its_parts(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """A star read and saved again, with nothing loaded, loses nothing."""
    store = StarStore(library, stacks)
    star = _full_star(make_star, make_spectrum)
    store.save([star])
    (read,) = store.get_by_ids(["A"])
    read.name = "Renamed"
    store.save([read])
    (again,) = store.get_by_ids(["A"])
    assert again.name == "Renamed"
    assert len(again.light_curve) == 3
    assert len(again.spectra) == 1


def test_write_light_curve_rows_takes_plain_columns(
    library: str, stacks: str, make_star: Callable[..., Any]
) -> None:
    """The columnar writer needs no TimeSeries and fills the frame's setup."""
    store = StarStore(library, stacks)
    store.save([make_star("D")])
    count = store.write_light_curve_rows(
        "D",
        {
            "time": np.array([2460000.5, 2460000.51]),
            "flux": np.array([100.0, -5.0]),
            "flux_err": np.array([1.0, 1.0]),
            "frame_path": _FRAME_PATHS[:2],
            "target_id": ["M 27", "M 27"],
            "saturated": np.array([False, True]),
        },
        light_curve_meta={"time_basis": "BJD_TDB", "time_site": "site"},
    )
    assert count == 2
    (read,) = store.get_by_ids(["D"])
    series = read.light_curve
    assert series["exposure"][0].value == pytest.approx(60.0)
    assert series["configuration_id"][0] == "setup-1"
    assert series["filter"][0] == "Luminance"
    assert series["mag"][0].value == pytest.approx(-5.0)
    assert np.isnan(series["mag"][1].value)
    assert bool(series["saturated"][1])
    assert series.meta["time_site"] == "site"
    with pytest.raises(StorageError, match="no frame"):
        store.write_light_curve_rows(
            "D", {"time": np.array([2460000.6]), "flux": np.array([1.0]), "frame_path": ["/no/such.fits"]}
        )
    with pytest.raises(StorageError, match="not saved"):
        store.write_light_curve_rows(
            "missing", {"time": np.array([1.0]), "flux": np.array([1.0]), "frame_path": ["x"]}
        )


def test_each_stack_has_its_own_spectrum_row(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """A spectrum names its stack; a spectrum no longer listed is removed."""
    store = StarStore(library, stacks)
    star = make_star("E", spectra=[make_spectrum(spectral_type="G2", signal_to_noise=12.0)])
    store.save([star])
    (read,) = store.get_by_ids(["E"])
    assert read.spectra[0].classification.spectral_type == "G2"
    assert read.spectra[0].configuration_id == "setup-1"
    read.spectra = []
    store.save([read])
    (again,) = store.get_by_ids(["E"])
    assert again.spectra == []
    assert not again._holds_part("spectra")
    with pytest.raises(StorageError, match="no stack"):
        store.save([make_star("F", spectra=[make_spectrum(filter_name="Not a grating")])])


def test_a_stack_saved_in_this_session_reads_its_later_detections(
    library: str, stacks: str, make_star: Callable[..., Any]
) -> None:
    """A new stack reads the stars detected on it after its first save.

    Stacking adds the stack and saves the target, then astrometry writes the
    detections. The same target object must see them without being read
    again, or photometry and spectroscopy would find them missing.
    """
    (target,) = TargetStore(library).load(["M 27"])
    new_stack = StackConfigurationResult(
        configuration_key="other@300mm", camera="other", filter="L", stacked_image="/s/other_L.fits"
    )
    target.stacks.append(new_stack)
    assert len(new_stack.detections) == 0
    TargetStore(library).save([target])
    store = StarStore(library, stacks)
    store.save([make_star("G1")])

    store.write_stack_detections(
        StackReference("M 27", "other@300mm", "L"),
        QTable({
            "star_id": ["G1"],
            "xcentroid": [1.0] * u.pix,
            "ycentroid": [2.0] * u.pix,
            "flux": [3.0] * u.adu,
            "fwhm": [4.0] * u.pix,
            "radius_px": [5.0] * u.pix,
        }),
    )

    assert list(new_stack.detections["star_id"]) == ["G1"]


def test_write_stack_detections_replaces_one_stack(
    library: str, stacks: str, make_star: Callable[..., Any]
) -> None:
    """The stack's earlier rows go; the other stack's rows stay."""
    store = StarStore(library, stacks)
    store.save([make_star("G1"), make_star("G2"), make_star("G3")])

    def table(ids: list[str], x: float) -> QTable:
        """Build a detection table.

        Parameters
        ----------
        ids : `list` [`str`]
            The star ids.
        x : `float`
            The x position of the first star.

        Returns
        -------
        table : `astropy.table.QTable`
            The table.
        """
        count = len(ids)
        return QTable({
            "star_id": ids,
            "xcentroid": (x + np.arange(count)) * u.pix,
            "ycentroid": np.full(count, 7.0) * u.pix,
            "flux": np.full(count, 900.0) * u.adu,
            "fwhm": np.full(count, 3.0) * u.pix,
            "radius_px": np.full(count, 4.0) * u.pix,
        })

    assert store.write_stack_detections(_IMAGING_STACK, table(["G1", "G2"], 10.0)) == 2
    store.write_stack_detections(_SPECTRAL_STACK, table(["G1"], 99.0))
    store.write_stack_detections(_IMAGING_STACK, table(["G2", "G3"], 20.0))

    (target,) = TargetStore(library).load(["M 27"])
    imaging, spectral = target.stacks
    assert list(imaging.detections["star_id"]) == ["G2", "G3"]
    assert imaging.detections["xcentroid"][0].value == pytest.approx(20.0)
    assert imaging.detections["flux"].unit == u.adu
    assert list(spectral.detections["star_id"]) == ["G1"]
    connection = open_library_database(library, read_only=True)
    try:
        radius = connection.execute(
            "SELECT d.radius_px FROM stack_detections d JOIN stellar_objects o USING (star_key) "
            "WHERE o.id = 'G2' AND d.stack_key = ?",
            (connection.execute("SELECT stack_key FROM stacks WHERE filter = 'L'").fetchone()[0],),
        ).fetchone()[0]
    finally:
        connection.close()
    assert radius == pytest.approx(4.0)
    with pytest.raises(StorageError, match="not saved"):
        store.write_stack_detections(_IMAGING_STACK, table(["unknown star"], 1.0))
    with pytest.raises(StorageError, match="no stack"):
        store.write_stack_detections(StackReference("M 27", "cam@405mm", "R"), table(["G1"], 1.0))


def test_a_catalog_with_proper_motion_survives_a_save(
    library: str, stacks: str, make_star: Callable[..., Any]
) -> None:
    """The star keeps our position; the catalog keeps its epoch and motion."""
    store = StarStore(library, stacks)
    star = make_star("Gaia DR3 1")
    star.catalog = CatalogValues(
        source="Gaia DR3",
        job_id="job-astrometry",
        sky=_catalog_sky(299.90003, 22.70002, _GAIA_EPOCH, 100.0, -50.0),
        mag=11.0,
        band="G",
    )
    store.save([star])
    (read,) = store.get_by_ids(["Gaia DR3 1"])
    assert read.sky.ra.deg == pytest.approx(299.9)
    assert read.catalog.sky.ra.deg == pytest.approx(299.90003)
    assert read.catalog.sky.pm_ra_cosdec.to_value(u.mas / u.yr) == pytest.approx(100.0)
    assert read.catalog.sky.obstime == Time(2016.0, format="jyear")


def test_a_star_saved_under_another_id_brings_its_light_curve_and_spectra(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """A renamed star keeps the parts nobody loaded."""
    store = StarStore(library, stacks)
    store.save([_full_star(make_star, make_spectrum)])
    (read,) = store.get_by_ids(["A"])
    read.id = "A renamed"
    store.save([read])
    (again,) = store.get_by_ids(["A renamed"])
    assert len(again.light_curve) == 3
    assert len(again.spectra) == 1


def test_two_stacks_give_two_spectra(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """Two stacks give two rows; `spectrum` is the best signal-to-noise."""
    target = TargetStore(library).load(["M 27"])[0]
    target.stacks.append(
        StackConfigurationResult(
            configuration_key="cam@405mm",
            configuration_id="setup-1",
            camera="cam",
            filter="Star Analyzer 100",
            stacked_image="/s/second.fits",
        )
    )
    TargetStore(library).save([target])
    store = StarStore(library, stacks)
    weak = make_spectrum(spectral_type="K0", signal_to_noise=5.0)
    strong = make_spectrum(filter_name="Star Analyzer 100", spectral_type="G0", signal_to_noise=50.0)
    store.save([make_star("T", spectra=[weak, strong])])
    (read,) = store.get_by_ids(["T"])
    assert {spectrum.filter for spectrum in read.spectra} == {"Star Analyzer 200", "Star Analyzer 100"}
    assert read.spectrum.classification.spectral_type == "G0"
    connection = open_library_database(library, read_only=True)
    try:
        assert (
            connection.execute("SELECT spectral_type FROM stellar_objects WHERE id = 'T'").fetchone()[0]
            == "G0"
        )
    finally:
        connection.close()


def test_a_spectrum_with_no_setup_and_no_filter_uses_the_targets_one_spectral_stack(
    library: str, stacks: str, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """A spectrum naming no stack goes to the target's one spectral stack."""
    store = StarStore(library, stacks)
    spectrum = make_spectrum(configuration_id="", filter_name="")
    store.save([make_star("U", spectra=[spectrum])])
    (read,) = store.get_by_ids(["U"])
    assert len(read.spectra) == 1


def test_deleting_frames_removes_their_light_curve_rows(
    library: str, stacks: str, make_star: Callable[..., Any]
) -> None:
    """A target saved with fewer frames loses the dropped frames' rows."""
    store = StarStore(library, stacks)
    store.save([make_star("V", frame_paths=_FRAME_PATHS[:4])])
    (target,) = TargetStore(library).load(["M 27"])
    target.frames = target.frames[:2]
    TargetStore(library).save([target])
    (read,) = store.get_by_ids(["V"])
    assert list(read.light_curve["frame_path"]) == _FRAME_PATHS[:2]


def test_the_catalog_reads_radius_alias_and_known_variability(
    library: str, stacks: str, tmp_path: Path, make_star: Callable[..., Any]
) -> None:
    """CatalogAccess answers radius, alias and variability questions."""
    from astrometricslib._internal.drivers import CatalogAccess
    from astrometricslib.foundation.config import AppConfiguration
    from astrometricslib.models.catalog_values import CatalogVariability
    from astrometricslib.models.known_variability import KnownVariability

    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(tmp_path / "library")}})
    catalog_access = CatalogAccess(config=config)
    store = StarStore(library, stacks)
    star = make_star("W", with_catalog=True)
    star.name = "Albireo"
    star.catalog = star.catalog.model_copy(
        update={
            "aliases": ["HD 183912"],
            "variability": CatalogVariability(verdict=KnownVariability.KNOWN_VARIABLE, catalogs=["SIMBAD"]),
        }
    )
    store.save([star, make_star("X")])
    table = QTable({
        "star_id": ["W"],
        "xcentroid": [1.0] * u.pix,
        "ycentroid": [2.0] * u.pix,
        "flux": [3.0] * u.adu,
        "fwhm": [4.0] * u.pix,
        "radius_px": [4.5] * u.pix,
    })
    store.write_stack_detections(_IMAGING_STACK, table)
    assert catalog_access.read_star_radii(["W", "X", "missing"]) == {"W": 4.5, "X": None}
    assert catalog_access.find_star_ids_by_name("hd 183912") == ["W"]
    assert catalog_access.find_star_ids_by_name("Albireo") == ["W"]
    answers = catalog_access.read_star_known_variability(["W", "X"])
    assert answers == {"W": KnownVariability.KNOWN_VARIABLE, "X": KnownVariability.UNKNOWN}
