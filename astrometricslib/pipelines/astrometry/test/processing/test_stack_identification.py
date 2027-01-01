"""Purpose: Tests for naming the detected stars of a stack.

Description: A stack's detections are matched to the Gaia stars of its cache
tiles and, when online, to SIMBAD, whose most familiar name wins. Unmatched
detections are "Unnamed star", and bright Gaia stars with no detection are
listed too. These tests use a small made-up stack and stand-ins for the
detections, the tiles and SIMBAD, so no network is needed.
"""

import json
from pathlib import Path
from typing import Any, NoReturn

import numpy as np
import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.table import Table
from astropy.wcs import WCS

from astrometricslib._internal.drivers.catalog_cache import LiveLookupOffError
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.foundation.run_abandonment import RunAbandonedError
from astrometricslib.models.quality.detections import StarDetection
from astrometricslib.models.quality.image_measurements import FoundStars
from astrometricslib.pipelines.astrometry.processing import stack_identification as module
from astrometricslib.pipelines.astrometry.processing.field_objects import FieldObjectSearch
from astrometricslib.pipelines.astrometry.processing.gaia_field_stars import FieldGaiaStars
from astrometricslib.pipelines.shared.catalog_star_identity import SimbadStarNames
from astrometricslib.test.synthetic.sky_map import tan_sky_map
from astrometricslib.utilities.stack_labels import labels_path_for, read_field_stars, read_labels_record

SIZE = 200


@pytest.fixture(autouse=True)
def _no_offline_object_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the offline object catalog unavailable unless a test changes it.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the availability check.
    """
    monkeypatch.setattr(module, "_offline_objects_available", lambda: False)


def _wcs() -> WCS:
    """Build a north-up solution of a 200-pixel stack at 2 arcsec per pixel.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        The solution.
    """
    wcs = tan_sky_map(100.0, 30.0, (SIZE / 2.0, SIZE / 2.0), degrees_per_pixel=2.0 / 3600.0)
    return wcs


def _stack(tmp_path: Path, frames: int = 20, solved: bool = True) -> str:
    """Write a small stack with a plate solution.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test folder.
    frames : `int`, optional
        The ``STACKCNT`` card.
    solved : `bool`, optional
        Mark the solution as a real plate solution.

    Returns
    -------
    path : `str`
        The file.
    """
    header = _wcs().to_header()
    header["STACKCNT"] = frames
    header["DATE-OBS"] = "2026-10-04T07:36:15"
    if solved:
        header["PLTSOLVD"] = True
    path = tmp_path / "Test_L_Stacked.fits"
    fits.PrimaryHDU(np.zeros((SIZE, SIZE), dtype=np.float32), header=header).writeto(path)
    return str(path)


def _sky(x: float, y: float) -> tuple[float, float]:
    """Turn a 0-based pixel into a sky position under the test solution.

    Parameters
    ----------
    x, y : `float`
        The pixel.

    Returns
    -------
    ra, dec : `float`
        Degrees.
    """
    ra, dec = _wcs().all_pix2world([x], [y], 0)
    return float(ra[0]), float(dec[0])


def _setup(
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    simbad: tuple[Any, list[SimbadStarNames], str] | None = None,
) -> None:
    """Stand in for the detections, the Gaia tiles and SIMBAD.

    Three detections at pixels (50, 50), (100, 100) and (150, 150). Gaia has
    stars at the first two and one bright star at (30, 170) with no
    detection.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the steps.
    path : `str`
        The stack.
    simbad : `tuple`, optional
        What the SIMBAD step returns; by default an offline note.
    """
    detections = [
        StarDetection(x=x + 1.0, y=x + 1.0, flux=1000.0 / (index + 1))
        for index, x in enumerate((50, 100, 150))
    ]
    monkeypatch.setattr(
        module,
        "measure_detections_in_file",
        lambda _path: FoundStars(
            finder="astrometry",
            sky_level=None,
            noise=1.0,
            threshold_sigma=5.0,
            stars=detections,
            star_count=3,
            kernel_fwhm_px=3.0,
        ),
    )
    positions = [_sky(50, 50), _sky(100, 100), _sky(30, 170)]
    table = Table({
        "source_id": ["11", "22", "33"],
        "ra": [p[0] for p in positions],
        "dec": [p[1] for p in positions],
        "phot_g_mean_mag": [12.0, 14.0, 10.0],
        "DESIGNATION": ["Gaia DR3 11", "Gaia DR3 22", "Gaia DR3 33"],
        "pmra": [0.0, 0.0, 0.0],
        "pmdec": [0.0, 0.0, 0.0],
    })
    coords = SkyCoord(ra=table["ra"] * u.deg, dec=table["dec"] * u.deg)
    monkeypatch.setattr(
        module,
        "load_field_gaia_stars",
        lambda config, tiles, depth, fetch, **_k: FieldGaiaStars(
            table=table, coords=coords, depth=depth, tiles=[1], complete_tiles=[1]
        ),
    )
    monkeypatch.setattr(module, "make_gaia_tile_fetcher", lambda: (None, "offline test"))
    monkeypatch.setattr(module, "tiles_under_image", lambda *_a, **_k: [1])
    monkeypatch.setattr(
        module,
        "_simbad_names",
        lambda *_a: simbad or (None, [], "Offline: the names come from Gaia only."),
    )
    monkeypatch.setattr(module, "_record_simbad_aliases", lambda *_a: 0)


def test_offline_every_detection_gets_a_gaia_name_or_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gaia names two detections, the third is unnamed, a missed star shows."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path)

    result = module.identify_stack_stars(path, config=None)

    names = [star.name for star in result.stars]
    kinds = [star.kind for star in result.stars]
    assert names[:3] == ["Gaia DR3 11", "Gaia DR3 22", module.UNNAMED_STAR]
    assert kinds == ["matched", "matched", "unmatched", "catalog_only"]
    assert result.stars[3].gaia_source_id == "33"
    assert [star.library_id for star in result.stars] == ["Gaia DR3 11", "Gaia DR3 22", None, "Gaia DR3 33"]
    assert result.solution_reused
    assert any("Gaia only" in note for note in result.notes)
    assert (result.matched_count, result.unmatched_count, result.catalog_only_count) == (2, 1, 1)


def test_a_simbad_name_wins_over_the_gaia_number(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SIMBAD's familiar name replaces the Gaia number of the same star."""
    path = _stack(tmp_path)
    ra, dec = _sky(50, 50)
    _setup(
        monkeypatch,
        path,
        (
            SkyCoord([ra] * u.deg, [dec] * u.deg),
            [SimbadStarNames("Gaia DR3 11", "Vega", 11, ["* alf Lyr", "HD 172167"])],
            "",
        ),
    )

    result = module.identify_stack_stars(path, config=None)

    assert result.stars[0].name == "Vega"
    assert result.stars[0].name_source == "simbad"
    assert result.stars[0].aliases == ["* alf Lyr", "HD 172167"]
    assert result.stars[0].library_id == "Gaia DR3 11"
    assert result.simbad_used
    assert result.notes == []


@pytest.mark.parametrize(
    ("skipped", "naming_stage"),
    [
        (False, "Asking SIMBAD for the stars' familiar names"),
        (True, "Naming the stars from the local catalogs"),
    ],
)
def test_each_stage_names_what_it_asks_simbad(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, skipped: bool, naming_stage: str
) -> None:
    """Each stage that asks SIMBAD says what it asks.

    The naming stage says whether SIMBAD is asked for star names, and the
    lookup of the objects in the field has its own stage after it.
    """
    path = _stack(tmp_path)
    ra, dec = _sky(50, 50)
    _setup(
        monkeypatch,
        path,
        (SkyCoord([ra] * u.deg, [dec] * u.deg), [SimbadStarNames("Gaia DR3 11", "Vega", 11, [])], ""),
    )
    monkeypatch.setattr(module, "_search_field_objects", lambda *_a: None)
    monkeypatch.setattr(module.StarIdentifier, "simbad_skipped_for_local_answers", skipped)
    stages: list[str] = []

    module.identify_stack_stars(path, config=None, progress=lambda _share, text: stages.append(text))

    assert naming_stage in stages
    assert stages.index(naming_stage) < stages.index("Looking for the objects in the field")
    assert skipped != any("familiar names" in stage for stage in stages)


def test_a_simbad_only_star_takes_simbads_position_not_its_centroid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A SIMBAD-only star (saturated) gets SIMBAD's position."""
    path = _stack(tmp_path)
    ra, dec = _sky(150, 150)
    catalog_ra, catalog_dec = ra + 1.0 / 3600.0, dec  # 1 arcsecond from the detection
    _setup(
        monkeypatch,
        path,
        (
            SkyCoord([catalog_ra] * u.deg, [catalog_dec] * u.deg),
            [SimbadStarNames("* gam Cas", "* gam Cas", None, [])],
            "",
        ),
    )

    result = module.identify_stack_stars(path, config=None)

    assert result.stars[2].name_source == "simbad"
    assert result.stars[2].ra_deg == pytest.approx(catalog_ra)
    assert result.stars[2].dec_deg == pytest.approx(catalog_dec)


def test_a_simbad_neighbor_with_another_gaia_number_does_not_name_the_star(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SIMBAD's nearest star lists a different Gaia number, so Gaia names it.

    This is the M 27 case: the Gaia match is 1827049542664196608 but SIMBAD's
    star by position is Gaia DR3 1827049542677545856, another star.
    """
    path = _stack(tmp_path)
    ra, dec = _sky(50, 50)
    _setup(
        monkeypatch,
        path,
        (
            SkyCoord([ra] * u.deg, [dec] * u.deg),
            [
                SimbadStarNames(
                    "Gaia DR3 1827049542677545856", "Gaia DR3 1827049542677545856", 1827049542677545856, []
                )
            ],
            "",
        ),
    )

    result = module.identify_stack_stars(path, config=None)

    star = result.stars[0]
    assert (star.name, star.name_source, star.library_id) == ("Gaia DR3 11", "gaia", "Gaia DR3 11")
    assert star.aliases == []


def test_the_result_is_saved_and_read_back_until_the_stack_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The saved names are read until the stack changes."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path)
    result = module.identify_stack_stars(path, config=None)

    assert module.read_stack_identification(path) == result
    with fits.open(path, mode="update", memmap=False) as hdul:
        hdul[0].header["NEWCARD"] = 1
    assert module.read_stack_identification(path) is None


def test_star_positions_are_one_based_pixels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Detections keep their 1-based pixels; missed catalog stars get them."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path)

    result = module.identify_stack_stars(path, config=None)

    assert (result.stars[0].x, result.stars[0].y) == pytest.approx((51.0, 51.0))
    assert (result.stars[3].x, result.stars[3].y) == pytest.approx((31.0, 171.0), abs=1e-6)


def test_a_file_of_the_zero_based_layout_is_moved_to_one_based_pixels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A version 3 file, which kept 0-based positions, reads as 1-based."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path)
    result = module.identify_stack_stars(path, config=None)
    old = result.model_copy(deep=True)
    for star in old.stars:
        star.x -= 1.0
        star.y -= 1.0
    module.write_stamped_record(
        module.sidecar_path(path, module.IDENTIFICATION_SIDECAR_SUFFIX),
        path,
        3,
        module._STAMP_KEY,
        {"identification": old.model_dump()},
    )

    read = module.read_stack_identification(path)

    assert [star.x for star in read.stars] == pytest.approx([star.x for star in result.stars])
    assert [star.y for star in read.stars] == pytest.approx([star.y for star in result.stars])


def test_a_single_frame_is_refused(tmp_path: Path) -> None:
    """Raw frames never get this treatment."""
    path = _stack(tmp_path, frames=1)

    with pytest.raises(InvalidArgumentError, match="stacks only"):
        module.identify_stack_stars(path, config=None)


def test_a_stop_request_stops_the_work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stop asked for before the matching ends the call with an error."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path)

    with pytest.raises(RunAbandonedError):
        module.identify_stack_stars(path, config=None, should_stop=lambda: True)
    assert module.read_stack_identification(path) is None


class _FakeSimbadIdentifier:
    """Stand in for the star identifier, answering a SIMBAD table."""

    # No local catalog folder, and SIMBAD is asked (a run with no local files).
    local_catalog_folder: str | None = None
    simbad_skipped_for_local_answers: bool = False
    # A picture with no date: the local catalogs are asked for J2000 places.
    stack_mid_time = None
    observation_time = None

    def __init__(self, rows: list[tuple[str, float]]) -> None:
        """Remember the rows.

        Parameters
        ----------
        rows : `list` [`tuple` [`str`, `float`]]
            The ``|``-separated identifiers and the declination of each row.
        """
        self.rows = rows

    def _simbad_region_for(self, *_args: Any, **_kwargs: Any) -> tuple[Table, SkyCoord]:
        """Give the table and the positions of the rows.

        Returns
        -------
        table, coords : `Table`, `SkyCoord`
            The rows, all at one right ascension.
        """
        table = Table({"ids": [ids for ids, _ in self.rows]})
        return table, SkyCoord(ra=[10.0] * len(self.rows) * u.deg, dec=[dec for _, dec in self.rows] * u.deg)


def _simbad_answer(rows: list[tuple[str, float]]) -> tuple[Any, ...]:
    """Run the SIMBAD step on made-up rows.

    Parameters
    ----------
    rows : `list` [`tuple` [`str`, `float`]]
        The identifiers and declination of each row.

    Returns
    -------
    answer : `tuple`
        What `_simbad_names` returns.
    """
    return module._simbad_names(_FakeSimbadIdentifier(rows), _wcs(), SIZE, SIZE)


def test_one_name_per_star_whatever_the_order_of_simbad_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two rows of one Gaia star give one star, in either row order."""
    monkeypatch.setattr(module, "network_is_offline", lambda: False)
    rows = [
        ("TYC 2743-1974-1|Gaia DR3 1903910765541999872", 34.4100),
        ("HD 214181|HIP 111500|Gaia DR2 1903910765541999872|Gaia DR3 1903910765541999872", 34.4101),
    ]
    first = _simbad_answer(rows)
    second = _simbad_answer(rows[::-1])

    assert first[1] == second[1]
    names = first[1][0]
    assert (names.name, names.record_id) == ("HD 214181", "Gaia DR3 1903910765541999872")
    assert names.gaia_source_id == 1903910765541999872
    assert names.aliases == ["HIP 111500"]


def test_equal_names_of_one_kind_are_picked_alphabetically(monkeypatch: pytest.MonkeyPatch) -> None:
    """Of two Henry Draper numbers, the same one is chosen always."""
    monkeypatch.setattr(module, "network_is_offline", lambda: False)
    one = _simbad_answer([("HD 2|HD 1|Gaia DR3 5", 34.0)])
    other = _simbad_answer([("HD 1|HD 2|Gaia DR3 5", 34.0)])

    assert one[1][0].name == other[1][0].name == "HD 1"


def test_the_local_catalogs_name_the_stars_when_simbad_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With SIMBAD unasked, the stack's names come from the local files."""
    from astrometricslib._internal.drivers.local_catalogs import iau_star_names, skiff_types
    from astrometricslib._internal.drivers.local_catalogs.test.test_local_catalog_readers import (
        IAU_TEXT,
        skiff_line,
        write_skiff,
    )

    skiff_types._loaded.clear()
    iau_star_names._loaded.clear()
    write_skiff(
        tmp_path, [skiff_line("1978rmsa.book.....M", "alf Lyr", "18 36 56.34", "+38 47 01.3", "A0Va")]
    )
    iau_path = tmp_path / iau_star_names.IAU_RELATIVE_PATH
    iau_path.parent.mkdir(parents=True)
    iau_path.write_text(IAU_TEXT, encoding="utf-8")
    identifier = _FakeSimbadIdentifier([])
    identifier.local_catalog_folder = str(tmp_path)
    identifier.simbad_skipped_for_local_answers = True
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [279.2347, 38.7837]
    wcs.wcs.crpix = [50.0, 50.0]
    wcs.wcs.cdelt = [-0.0005, 0.0005]

    coords, names, note = module._simbad_names(identifier, wcs, 100, 100)

    assert note == ""
    assert len(names) == 1
    assert (names[0].name, names[0].record_id) == ("Vega", "HD 172167")
    assert len(coords) == 1


class _FakeCatalogAccess:
    """A star catalog in memory that follows the real merge rule."""

    def __init__(self, records: list[Any]) -> None:
        """Hold the records.

        Parameters
        ----------
        records : `list` [`StellarObject`]
            The saved stars.
        """
        self.records = {record.id: record for record in records}

    def get_by_ids(self, _dataset: str, ids: list[str]) -> list[Any]:
        """Give the saved records among the ids.

        Parameters
        ----------
        _dataset : `str`
            Ignored.
        ids : `list` [`str`]
            The wanted ids.

        Returns
        -------
        records : `list` [`StellarObject`]
            The ones that exist.
        """
        return [self.records[star_id].model_copy(deep=True) for star_id in ids if star_id in self.records]

    def merge_and_record(self, _dataset: str, objects: list[Any], merge: Any) -> None:
        """Save each object through the merge rule.

        Parameters
        ----------
        _dataset : `str`
            Ignored.
        objects : `list` [`StellarObject`]
            The records to merge in.
        merge : `Callable`
            The merge rule.
        """
        for record in objects:
            self.records[record.id] = merge(self.records.get(record.id), record)


def test_simbad_names_are_added_to_saved_records_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing aliases are added to a saved record and nothing else."""
    from astrometricslib._internal.drivers import catalog_access as catalog_module
    from astrometricslib.models.catalog_values import CatalogValues
    from astrometricslib.models.stack_identification import NamedDetection
    from astrometricslib.models.stellar_source import StellarObject

    saved = StellarObject(
        id="Gaia DR3 11",
        name="Gaia DR3 11",
        catalog=CatalogValues(
            source="Gaia DR3",
            job_id="",
            sky=SkyCoord(0.0 * u.deg, 0.0 * u.deg),
            aliases=["HIP 5"],
            mag=7.5,
            band="G",
        ),
    )
    no_catalog = StellarObject(id="Gaia DR3 22", name="Gaia DR3 22")
    fake = _FakeCatalogAccess([saved, no_catalog])
    monkeypatch.setattr(catalog_module, "CatalogAccess", lambda _config: fake)

    def star(gaia: str, name: str, aliases: list[str]) -> NamedDetection:
        """Make a matched star.

        Parameters
        ----------
        gaia : `str`
            Its Gaia number.
        name, aliases : `str`, `list` [`str`]
            Its SIMBAD name and aliases.

        Returns
        -------
        star : `NamedDetection`
            The star.
        """
        return NamedDetection(
            id=f"detection-{gaia}", name=name, kind="matched", x=0.0, y=0.0, ra_deg=0.0, dec_deg=0.0,
            gaia_source_id=gaia, name_source="simbad", aliases=aliases,
        )  # fmt: skip

    stars = [
        star("11", "HD 214181", ["HIP 5", "TYC 2743-1974-1"]),
        star("22", "HD 9", ["TYC 1-1-1"]),  # a record with no catalog values: nowhere to keep names
        star("33", "HD 7", ["TYC 7-7-7"]),  # Gaia number SIMBAD does not list: not trusted
    ]
    listed = [SimbadStarNames(f"Gaia DR3 {gaia}", "", int(gaia), []) for gaia in ("11", "22")]
    updated = module._record_simbad_aliases(None, stars, listed)

    assert updated == 1
    record = fake.records["Gaia DR3 11"]
    assert record.catalog.aliases == ["HIP 5", "HD 214181", "TYC 2743-1974-1"]
    assert (record.id, record.name, record.catalog.mag) == ("Gaia DR3 11", "Gaia DR3 11", 7.5)
    assert set(fake.records) == {"Gaia DR3 11", "Gaia DR3 22"}
    assert fake.records["Gaia DR3 22"].catalog is None
    # A second run finds nothing to add.
    assert module._record_simbad_aliases(None, stars, listed) == 0
    assert fake.records["Gaia DR3 11"].catalog.aliases == ["HIP 5", "HD 214181", "TYC 2743-1974-1"]


def test_a_file_saved_before_library_ids_gets_them_when_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An old file's stars get a library id from a Gaia number or name."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path)
    result = module.identify_stack_stars(path, config=None)
    for star in result.stars:
        star.library_id = None
    result.stars[2].name_source, result.stars[2].name, result.stars[2].kind = "simbad", "HD 5", "matched"
    module._save(path, result)

    read = module.read_stack_identification(path)

    assert [star.library_id for star in read.stars] == ["Gaia DR3 11", "Gaia DR3 22", "HD 5", "Gaia DR3 33"]


def test_a_given_solution_is_used_as_it_is_and_the_run_facts_are_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A given sky map is used as it is, and the run facts are saved."""
    from datetime import UTC, datetime

    from astrometricslib.utilities.stack_labels import read_field_stars

    path = _stack(tmp_path)
    _setup(monkeypatch, path)

    def fail(*_args: Any, **_keywords: Any) -> None:
        """Fail if the saved or a new solution is looked for.

        Raises
        ------
        AssertionError
            Always.
        """
        raise AssertionError("the stack's solution was looked for")

    monkeypatch.setattr(module, "_read_solution", fail)
    queried_at = datetime(2026, 12, 4, 6, 30, tzinfo=UTC)

    result = module.identify_stack_stars(
        path,
        config=None,
        wcs=_wcs(),
        wcs_solved_this_run=True,
        job_id="job-7",
        queried_at=queried_at,
    )

    assert result.wcs_source == "solved in this run"
    assert not result.solution_reused
    assert result.job_id == "job-7"
    assert result.gaia_release == "DR3"
    assert result.match_radius_arcsec == pytest.approx(10.0, rel=0.5)
    assert result.chance_match_share is not None
    assert 0.0 < result.chance_match_share <= 1.0
    # SIMBAD was offline here: no query time, and the run is incomplete.
    assert result.simbad_queried_at is None
    assert not module.labels_are_current(path)
    assert [star.name for star in read_field_stars(path)] == ["Gaia DR3 11", "Gaia DR3 22"]


def _detections_near_one_gaia_star(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the detections with two near Gaia star 11 and one at star 22.

    The farther of the two near star 11 (4 px, 8 arcsec off) comes first in
    the list and the closer (1 px, 2 arcsec) second, so the rule cannot be
    met by taking the earlier detection.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the detection step.
    """
    pixels = [54.0, 51.0, 100.0]
    rows = (50, 50, 100)
    detections = [StarDetection(x=x + 1.0, y=y + 1.0, flux=100.0) for x, y in zip(pixels, rows, strict=True)]
    monkeypatch.setattr(
        module,
        "measure_detections_in_file",
        lambda _path: FoundStars(
            finder="astrometry",
            sky_level=None,
            noise=1.0,
            threshold_sigma=5.0,
            stars=detections,
            star_count=3,
            kernel_fwhm_px=3.0,
        ),
    )


def test_a_catalog_star_names_only_its_closest_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Of two detections near one Gaia star, only the closer is named."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path)
    _detections_near_one_gaia_star(monkeypatch)

    result = module.identify_stack_stars(path, config=None)

    far, near, other = result.stars[:3]
    assert (far.kind, far.name, far.library_id, far.gaia_source_id) == (
        "unmatched",
        module.UNNAMED_STAR,
        None,
        None,
    )
    assert (near.kind, near.name, near.library_id) == ("matched", "Gaia DR3 11", "Gaia DR3 11")
    assert other.name == "Gaia DR3 22"
    assert (result.matched_count, result.unmatched_count) == (2, 1)
    # Star 11 is named by the closer detection; only star 33 is catalog-only.
    assert [star.gaia_source_id for star in result.stars if star.kind == "catalog_only"] == ["33"]
    assert len({star.library_id for star in result.stars if star.library_id}) == 3


def test_a_catalog_star_names_only_its_closest_detection_when_simbad_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rule holds for a SIMBAD-named star too."""
    path = _stack(tmp_path)
    ra, dec = _sky(50, 50)
    _setup(
        monkeypatch,
        path,
        (SkyCoord([ra] * u.deg, [dec] * u.deg), [SimbadStarNames("Gaia DR3 11", "Vega", 11, [])], ""),
    )
    _detections_near_one_gaia_star(monkeypatch)

    result = module.identify_stack_stars(path, config=None)

    assert [star.name for star in result.stars[:2]] == [module.UNNAMED_STAR, "Vega"]


def test_the_labels_file_never_holds_one_star_id_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A saved identification with duplicate matches gives unique labels."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path)
    _detections_near_one_gaia_star(monkeypatch)
    result = module.identify_stack_stars(path, config=None)
    # Rebuild the duplicates an older file could hold: both detections matched.
    ra, dec = _sky(50, 50)
    for star, pixel in zip(result.stars[:2], (54.0, 51.0), strict=True):
        star.kind, star.name, star.library_id, star.gaia_source_id = (
            "matched",
            "Gaia DR3 11",
            "Gaia DR3 11",
            "11",
        )
        star.x, star.ra_deg, star.dec_deg = pixel + 1.0, ra, dec

    module._save_labels(path, result)

    labels = read_field_stars(path)
    ids = [star.star_id for star in labels]
    assert ids.count("Gaia DR3 11") == 1 and len(ids) == len(set(ids))
    assert [star.x for star in labels if star.star_id == "Gaia DR3 11"] == [52.0]


@pytest.mark.parametrize("solved_this_run", [True, False])
def test_a_solution_made_this_run_replaces_the_viewer_copys_older_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, solved_this_run: bool
) -> None:
    """A new solution replaces the viewer copy's; a reused one does not."""
    from astrometricslib.pipelines.stacking import stage

    path = _stack(tmp_path)
    _setup(monkeypatch, path)
    seen: list[bool] = []
    monkeypatch.setattr(
        stage, "save_solution_in_viewer_copy", lambda _path, _wcs, *, replace: seen.append(replace)
    )

    module.identify_stack_stars(path, config=None, wcs=_wcs(), wcs_solved_this_run=solved_this_run)

    assert seen == [solved_this_run]


def _vega_answer() -> tuple[Any, list[SimbadStarNames], str]:
    """Build a SIMBAD answer that names the first Gaia star Vega.

    Returns
    -------
    answer : `tuple`
        The SIMBAD step's result.
    """
    ra, dec = _sky(50, 50)
    return (
        SkyCoord([ra] * u.deg, [dec] * u.deg),
        [SimbadStarNames("Gaia DR3 11", "Vega", 11, ["HD 172167"])],
        "",
    )


def test_a_rerun_without_simbad_keeps_the_names_of_the_earlier_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Earlier SIMBAD names stay when SIMBAD is down, after a stack change."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path, _vega_answer())
    monkeypatch.setattr(module, "_search_field_objects", lambda *_a: None)
    module.identify_stack_stars(path, config=None)
    with fits.open(path, mode="update", memmap=False) as hdul:
        hdul[0].header["NEWCARD"] = 1
    _setup(monkeypatch, path)

    result = module.identify_stack_stars(path, config=None)

    assert result.stars[0].name == "Vega"
    assert result.stars[0].name_source == "simbad"
    assert result.stars[0].aliases == ["HD 172167"]
    assert result.stars[0].library_id == "Gaia DR3 11"
    assert result.stars[1].name == "Gaia DR3 22"
    assert not result.simbad_used
    assert "1 names kept from the earlier run because SIMBAD was not reached." in result.notes
    assert not read_labels_record(path)["complete"]


def test_a_rerun_without_an_earlier_file_adds_no_kept_names_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With nothing saved before, the offline result is as before."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path)

    result = module.identify_stack_stars(path, config=None)

    assert result.stars[0].name == "Gaia DR3 11"
    assert not any("kept" in note for note in result.notes)


def test_an_earlier_name_that_is_not_more_familiar_does_not_replace_a_new_one() -> None:
    """A stored Gaia-style name never beats an equal or better new name."""
    stored = module.NamedDetection(
        id="a", name="Gaia DR3 11", kind="matched", x=1, y=1, ra_deg=10.0, dec_deg=10.0,
        gaia_source_id="11", name_source="simbad", library_id="Gaia DR3 11",
    )  # fmt: skip
    new = stored.model_copy(
        update={"id": "b", "name": "HD 172167", "name_source": "gaia", "library_id": None}
    )

    kept = module._carry_over_stored_names([new], [stored], 1.0)

    assert kept == 0
    assert new.name == "HD 172167"


def test_the_earlier_objects_stay_when_every_source_was_out_of_reach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unreachable sources keep the old objects; an empty search clears."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path)
    result = module.identify_stack_stars(path, config=None)
    labels = labels_path_for(path)
    with open(labels, encoding="utf-8") as handle:
        record = json.load(handle)
    record["objects"] = [{"name": "M 31"}]
    with open(labels, "w", encoding="utf-8") as handle:
        json.dump(record, handle)

    module._save_labels(path, result, FieldObjectSearch("unreachable"))
    kept = read_labels_record(path)["objects"]
    module._save_labels(path, result, FieldObjectSearch("measured"))
    cleared = read_labels_record(path)["objects"]

    assert kept == [{"name": "M 31"}]
    assert cleared == []


@pytest.mark.parametrize("offline_available", [True, False])
def test_the_objects_are_searched_without_simbad_only_when_the_offline_catalog_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline_available: bool
) -> None:
    """Without SIMBAD the offline catalog runs the search; labels say so."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path)
    monkeypatch.setattr(module, "_offline_objects_available", lambda: offline_available)
    calls: list[int] = []

    def search(*_args: Any) -> FieldObjectSearch:
        """Record the call.

        Returns
        -------
        search : `FieldObjectSearch`
            An empty finished search.
        """
        calls.append(1)
        return FieldObjectSearch("measured")

    monkeypatch.setattr(module, "_search_field_objects", search)

    module.identify_stack_stars(path, config=None)

    assert bool(calls) is offline_available
    assert read_labels_record(path).get("stars_named_without_simbad", False) is offline_available


def test_live_simbad_off_with_nothing_stored_says_what_happened(monkeypatch: pytest.MonkeyPatch) -> None:
    """Live SIMBAD off, nothing stored: the note names the setting."""
    monkeypatch.setattr(module, "network_is_offline", lambda: False)
    monkeypatch.setattr(module, "live_simbad_is_off", lambda: True)
    missing = LiveLookupOffError("SIMBAD was not asked (live lookups are off) and has no stored results")

    class _NothingStored:
        """An identifier whose SIMBAD question finds no stored answer."""

        def _simbad_region_for(self, *_arguments: Any) -> NoReturn:
            """Fail as the stored-answers-only driver does."""
            raise missing

    coords, names, note = module._asked_simbad_names(_NothingStored(), _wcs(), SIZE, SIZE)  # type: ignore[arg-type]

    assert (coords, names) == (None, [])
    assert note == module.LIVE_SIMBAD_OFF_NOTE
    assert "Live SIMBAD is off" in note
    assert "did not answer" not in note


def test_live_simbad_off_keeps_earlier_names_and_the_labels_stay_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Earlier names carry over with live SIMBAD off."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path, _vega_answer())
    monkeypatch.setattr(module, "_search_field_objects", lambda *_a: None)
    module.identify_stack_stars(path, config=None)
    with fits.open(path, mode="update", memmap=False) as hdul:
        hdul[0].header["NEWCARD"] = 1
    _setup(monkeypatch, path, (None, [], module.LIVE_SIMBAD_OFF_NOTE))
    monkeypatch.setattr(module, "live_simbad_is_off", lambda: True)

    result = module.identify_stack_stars(path, config=None)

    assert result.stars[0].name == "Vega"
    assert not result.simbad_used
    assert "1 names kept from the earlier run because live SIMBAD is off." in result.notes
    assert read_labels_record(path)["complete"]


def test_live_simbad_on_and_unanswered_still_says_simbad_did_not_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With live SIMBAD on, a failure leaves the labels incomplete."""
    path = _stack(tmp_path)
    _setup(monkeypatch, path)
    monkeypatch.setattr(module, "live_simbad_is_off", lambda: False)

    module.identify_stack_stars(path, config=None)

    assert not read_labels_record(path)["complete"]
