"""Purpose: Test the star list a run builds from the stack's astrometry.

Description: The run measures one list of stars in every session. It holds the
stack's matched stars, then the Gaia stars on a frame but outside the stack's
trimmed area (moved to each frame's date by their proper motion), and it
merges sources that sit closer together than the aperture radius. These tests
use a hand-made detections table, stand-in stored stars and stand-in catalog
and sky-map readers, so no file or network is read. They check which stars
enter the list and in what order, that a star is never placed from its
stack pixels, that fainter
neighbors are merged into the brightest source and flagged blended, that
each session gets its own positions, and that the stored catalog values
(magnitude, band, color, ambiguity and the variability listing) are read into
the list.
"""

from dataclasses import dataclass, field
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import Angle, SkyCoord
from astropy.table import QTable, Table
from astropy.time import Time
from astropy.wcs import WCS

from astrometricslib.models.catalog_values import CatalogMatch, CatalogValues, CatalogVariability
from astrometricslib.models.known_variability import KnownVariability
from astrometricslib.pipelines.astrometry.processing.gaia_field_stars import FieldGaiaStars
from astrometricslib.pipelines.photometry.pre_processing import stack_star_list
from astrometricslib.pipelines.photometry.pre_processing.stack_star_list import (
    add_stars_outside_the_stack,
    merge_blended_stars,
    read_run_star_list,
    seed_stars_for_session,
)

STACK_SIZE = 200
PIXEL_SCALE_DEG = 2.0 / 3600.0


def _stack_wcs() -> WCS:
    """Build the stack's sky map: 2 arcseconds per pixel, north up.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        A TAN map whose reference pixel is the middle of the stack.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [150.0, 30.0]
    wcs.wcs.crpix = [STACK_SIZE / 2.0 + 0.5, STACK_SIZE / 2.0 + 0.5]
    wcs.wcs.cdelt = [-PIXEL_SCALE_DEG, PIXEL_SCALE_DEG]
    return wcs


@dataclass
class _Field:
    """A hand-made stack field: its detections and its stored stars.

    Attributes
    ----------
    detections : `astropy.table.QTable`
        The stack's ``detections`` table (the ``star_id`` column).
    stored : `dict` [`str`, `types.SimpleNamespace`]
        The stored star records, by id.
    requests : `list` [`list` [`str`]]
        The ids of each request made to `get_by_ids`.
    """

    detections: QTable
    stored: dict[str, SimpleNamespace]
    requests: list[list[str]] = field(default_factory=list)

    def get_by_ids(self, table: str, identifiers: list[str]) -> list[SimpleNamespace]:
        """Give the stored stars among the requested ids.

        Parameters
        ----------
        table : `str`
            The table asked for.
        identifiers : `list` [`str`]
            The star ids requested.

        Returns
        -------
        stars : `list` [`types.SimpleNamespace`]
            The stored records among the ids.
        """
        assert table == "stellar_catalog"
        self.requests.append(list(identifiers))
        return [self.stored[identifier] for identifier in identifiers if identifier in self.stored]


def _values(
    g_mag: float | None,
    *,
    mag: float | None = None,
    band: str | None = None,
    b_minus_v: float | None = None,
    verdict: KnownVariability | None = None,
    ambiguous: bool = False,
    index: int = 0,
) -> CatalogValues | None:
    """Build the catalog values a stored star holds.

    Parameters
    ----------
    g_mag : `float` or `None`
        The Gaia G magnitude. With `None` and no `mag`, the star has no
        catalog values.
    mag : `float`, optional
        A magnitude in another band, used when `g_mag` is `None`.
    band : `str`, optional
        The band of `mag`.
    b_minus_v : `float`, optional
        The catalog color.
    verdict : `KnownVariability`, optional
        What the catalogs say about variability.
    ambiguous : `bool`, optional
        Whether the catalog match is flagged ambiguous.
    index : `int`, optional
        The star's number, which gives its Gaia number.

    Returns
    -------
    values : `CatalogValues` or `None`
        The synthetic record.
    """
    if g_mag is None and mag is None:
        return None
    return CatalogValues(
        source="Gaia DR3" if g_mag is not None else "SIMBAD",
        job_id="job-1",
        sky=SkyCoord(150.0 * u.deg, 30.0 * u.deg),
        mag=g_mag if g_mag is not None else mag,
        band="G" if g_mag is not None else band,
        b_minus_v=b_minus_v,
        gaia_source_id=1000 + index if g_mag is not None else None,
        variability=None if verdict is None else CatalogVariability(verdict=verdict),
        quality=CatalogMatch(separation=Angle(1.0, u.arcsec), is_ambiguous=ambiguous),
    )


def _field(*stars: tuple[str, CatalogValues | None, float]) -> _Field:
    """Build a field from stars given as id, catalog values and x offset.

    Parameters
    ----------
    *stars : `tuple`
        Each star's id, its catalog values (or `None`) and how far it sits
        from the stack's middle along right ascension, in pixels. An id that
        starts with ``Star_`` has no stored record.

    Returns
    -------
    field : `_Field`
        The detections and the stored stars.
    """
    wcs = _stack_wcs()
    stored: dict[str, SimpleNamespace] = {}
    for star_id, values, offset_px in stars:
        if star_id.startswith("Star_"):
            continue
        ra, dec = wcs.all_pix2world(STACK_SIZE / 2.0 + offset_px, STACK_SIZE / 2.0, 0)
        stored[star_id] = SimpleNamespace(
            id=star_id,
            name=f"Name of {star_id}",
            sky=SkyCoord(float(ra) * u.deg, float(dec) * u.deg),
            catalog=values,
        )
    detections = QTable({
        "star_id": [star_id for star_id, _values_, _offset in stars],
        "xcentroid": [-999.0] * len(stars) * u.pix,
        "ycentroid": [-999.0] * len(stars) * u.pix,
    })
    return _Field(detections, stored)


def _matched(
    index: int, g_mag: float | None, offset_px: float = 0.0
) -> tuple[str, CatalogValues | None, float]:
    """Build one named star of a field.

    Parameters
    ----------
    index : `int`
        The star's number, which gives its id ``Gaia DR3 <1000 + index>``.
    g_mag : `float` or `None`
        The Gaia magnitude.
    offset_px : `float`, optional
        Its distance from the stack's middle along right ascension, in pixels.

    Returns
    -------
    star : `tuple`
        The star as `_field` takes it.
    """
    return (f"Gaia DR3 {1000 + index}", _values(g_mag, index=index), offset_px)


def _read(field: _Field) -> Any:
    """Read the star list of a field.

    Parameters
    ----------
    field : `_Field`
        The field.

    Returns
    -------
    star_list : `RunStarList`
        The run's star list.
    """
    return read_run_star_list(field.detections, field)


def test_the_list_holds_only_the_named_stars_the_library_holds_brightest_first() -> None:
    """Unnamed and unstored stars are skipped; no magnitude is first."""
    field = _field(
        _matched(1, 12.0, 10.0),
        ("Star_7", None, 20.0),
        _matched(4, None, 40.0),
        _matched(5, 9.5, 50.0),
        ("Gaia DR3 1099", _values(11.0, index=99), 60.0),
    )
    del field.stored["Gaia DR3 1099"]

    star_list = _read(field)

    assert star_list.library_ids == ["Gaia DR3 1004", "Gaia DR3 1005", "Gaia DR3 1001"]
    assert not star_list.outside_stack.any()
    assert np.isnan(star_list.g_mag[0])
    assert star_list.names[2] == "Name of Gaia DR3 1001"
    assert star_list.gaia_source_ids[2] == 1001
    assert star_list.ra_deg[2] == pytest.approx(_star_at(STACK_SIZE / 2.0 + 10.0, STACK_SIZE / 2.0)[0])


def _gaia_table(rows: list[tuple[int, float, float, float, float, float]]) -> Table:
    """Build the Gaia star table the cache gives.

    Parameters
    ----------
    rows : `list` [`tuple`]
        Each star's source id, right ascension and declination (degrees), G
        magnitude, and proper motion in right ascension and declination
        (mas per year).

    Returns
    -------
    table : `astropy.table.Table`
        The table, with the columns `load_field_gaia_stars` makes.
    """
    columns = list(zip(*rows, strict=True))
    return Table(
        [
            list(columns[0]),
            *(np.array(column, dtype=float) for column in columns[1:4]),
            np.array(columns[4]),
            np.array(columns[5]),
        ],
        names=["source_id", "ra", "dec", "phot_g_mean_mag", "pmra", "pmdec"],
    )


@pytest.fixture
def stack_readers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the stack's sky-map reader and the Gaia tile readers.

    The Gaia stars are set by each test through ``stack_star_list.GAIA_ROWS``.
    """
    wcs = _stack_wcs()
    monkeypatch.setattr(stack_star_list, "read_stack_wcs", lambda _path: wcs)
    monkeypatch.setattr(stack_star_list, "tiles_under_image", lambda *_arguments: [1])


def _use_gaia_rows(
    monkeypatch: pytest.MonkeyPatch, rows: list[tuple[int, float, float, float, float, float]]
) -> None:
    """Make the cache hold the given Gaia stars.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the tile reader.
    rows : `list` [`tuple`]
        The stars, as `_gaia_table` takes them.
    """
    field = FieldGaiaStars(table=_gaia_table(rows), coords=None, depth=18.0, missing_tiles=[7])
    monkeypatch.setattr(stack_star_list, "load_field_gaia_stars", lambda *_arguments: field)


def _star_at(pixel_x: float, pixel_y: float) -> tuple[float, float]:
    """Give the sky position of a stack pixel.

    Returns
    -------
    ra_deg, dec_deg : `tuple` [`float`, `float`]
        The position in degrees.
    """
    ra, dec = _stack_wcs().all_pix2world(pixel_x, pixel_y, 0)
    return float(ra), float(dec)


def test_gaia_stars_outside_the_stack_but_on_a_frame_are_added(
    monkeypatch: pytest.MonkeyPatch, stack_readers: None
) -> None:
    """A star beyond the stack's edge is listed; others are not.

    The frame is the stack's grid widened by 50 pixels on every side, so it
    holds stars the trimmed stack does not.
    """
    star_list = _read(_field(_matched(1, 14.0, 0.0), _matched(2, 15.0, 20.0)))
    inside = (3001, *_star_at(100.0, 100.0), 13.0, 5.0, -3.0)
    outside_bright = (3002, *_star_at(-20.0, 100.0), 12.0, 10.0, 20.0)
    outside_faint = (3003, *_star_at(-27.0, 120.0), 14.5, np.nan, np.nan)
    too_faint = (3004, *_star_at(-25.0, 90.0), 17.9, 0.0, 0.0)
    off_every_frame = (3005, *_star_at(-300.0, 100.0), 12.5, 0.0, 0.0)
    already_listed = (1001, *_star_at(-40.0, 100.0), 14.0, 0.0, 0.0)
    _use_gaia_rows(
        monkeypatch, [inside, outside_bright, outside_faint, too_faint, off_every_frame, already_listed]
    )
    frame = (_stack_wcs(), STACK_SIZE + 100, STACK_SIZE + 100)
    widened = _stack_wcs()
    widened.wcs.crpix = [widened.wcs.crpix[0] + 50, widened.wcs.crpix[1] + 50]

    add_stars_outside_the_stack(
        star_list,
        "/stack.fits",
        (STACK_SIZE, STACK_SIZE),
        18.0,
        {"/f.fits": (widened, frame[1], frame[2])},
    )

    assert star_list.library_ids[2:] == ["Gaia DR3 3002", "Gaia DR3 3003"]
    assert list(star_list.outside_stack) == [False, False, True, True]
    assert star_list.stars_outside_count == 2
    assert star_list.missing_gaia_tile_count == 1
    assert np.isnan(star_list.pmra_mas_per_year[0])
    assert star_list.pmra_mas_per_year[2] == pytest.approx(10.0)


def test_an_outside_star_moves_with_its_proper_motion_to_the_date_of_a_frame(
    monkeypatch: pytest.MonkeyPatch, stack_readers: None
) -> None:
    """A star of 1 arcsecond a year has moved 10 arcseconds after ten years."""
    star_list = _read(_field(_matched(1, 14.0, 0.0)))
    ra, dec = _star_at(-20.0, 100.0)
    _use_gaia_rows(monkeypatch, [(3002, ra, dec, 12.0, 0.0, 1000.0)])
    widened = _stack_wcs()
    widened.wcs.crpix = [widened.wcs.crpix[0] + 50, widened.wcs.crpix[1] + 50]
    add_stars_outside_the_stack(
        star_list, "/stack.fits", (STACK_SIZE, STACK_SIZE), 18.0, {"/f.fits": (widened, 300, 300)}
    )

    motion = star_list.proper_motion()
    assert motion is not None
    moved_ra, moved_dec = motion.positions_at(Time("2026.0", format="decimalyear", scale="utc"))

    assert motion.indices.tolist() == [1]
    assert (moved_dec[0] - dec) * 3600.0 == pytest.approx(10.0, abs=0.05)
    assert (moved_ra[0] - ra) * 3600.0 == pytest.approx(0.0, abs=0.01)


def test_sources_closer_than_the_aperture_radius_become_one_blended_star(
    stack_readers: None,
) -> None:
    """Of two stars 5 arcseconds apart, the brighter stays, flagged blended.

    The aperture radius is 4 pixels, 8 arcseconds at 2 arcseconds a pixel. A
    third star 20 arcseconds away is untouched.
    """
    star_list = _read(_field(_matched(1, 12.0, 0.0), _matched(2, 14.0, 2.5), _matched(3, 13.0, 10.0)))

    merged = merge_blended_stars(star_list, "/stack.fits")

    assert merged == 1
    assert star_list.library_ids == ["Gaia DR3 1001", "Gaia DR3 1003"]
    assert list(star_list.blended) == [True, False]


def test_each_session_gets_its_own_positions_and_the_list_columns(stack_readers: None) -> None:
    """A session gets its own positions and the list's columns."""
    star_list = _read(_field(_matched(1, 12.0, 0.0), _matched(2, 13.0, 30.0)))

    first = seed_stars_for_session(star_list, datetime(2026, 9, 24, 3, 0, 0))
    second = seed_stars_for_session(star_list, datetime(2026, 9, 24, 3, 0, 0))

    assert first.ids == ["Gaia DR3 1001", "Gaia DR3 1002"]
    assert first.names == ["Name of Gaia DR3 1001", "Name of Gaia DR3 1002"]
    assert first.catalog_mag[0] == pytest.approx(12.0)
    assert first.catalog_band == ["G", "G"]
    assert first.ra_deg is not second.ra_deg
    first.ra_deg[0] = 0.0
    assert second.ra_deg[0] == pytest.approx(star_list.ra_deg[0])
    # The stack's pixels (-999) never place a star; the catalog's sky
    # position does.
    assert first.ra_deg[1] == pytest.approx(star_list.ra_deg[1])
    assert first.dec_deg[1] == pytest.approx(star_list.dec_deg[1])


def test_stored_catalog_values_fill_magnitude_band_color_ambiguity_and_the_variable_listing() -> None:
    """The list takes the stored values; no values count as not listed."""
    field = _field(
        (
            "Gaia DR3 1001",
            _values(None, mag=11.5, band="V", b_minus_v=0.65, verdict=KnownVariability.KNOWN_VARIABLE),
            0.0,
        ),
        ("Gaia DR3 1002", _values(13.2, ambiguous=True, verdict=KnownVariability.NOT_LISTED, index=2), 20.0),
        (
            "Gaia DR3 1003",
            _values(14.0, b_minus_v=0.4, verdict=KnownVariability.SUSPECTED_VARIABLE, index=3),
            40.0,
        ),
        ("Gaia DR3 1004", None, 60.0),
    )

    star_list = read_run_star_list(field.detections, field, chunk_size=3)

    assert [len(request) for request in field.requests] == [3, 1]
    order = {library_id: row for row, library_id in enumerate(star_list.library_ids)}
    first, second, third, fourth = (order[f"Gaia DR3 {1000 + index}"] for index in range(1, 5))
    assert star_list.catalog_mag[first] == pytest.approx(11.5)
    assert star_list.catalog_band[first] == "V"
    assert star_list.b_minus_v[first] == pytest.approx(0.65)
    assert np.isnan(star_list.g_mag[first])
    assert star_list.catalog_mag[second] == pytest.approx(13.2)
    assert star_list.ambiguous[second]
    assert not star_list.ambiguous[first]
    assert np.isnan(star_list.b_minus_v[second])
    assert star_list.catalog_band[third] == "G"
    assert star_list.b_minus_v[third] == pytest.approx(0.4)
    assert [bool(star_list.listed_variable[row]) for row in (first, second, third, fourth)] == [
        True,
        False,
        True,
        False,
    ]
    assert star_list.catalog[first] is field.stored["Gaia DR3 1001"].catalog
    assert star_list.catalog[fourth] is None
    assert star_list.simbad_named_count == 1
