"""Purpose: Test the star list a run builds from the stack's astrometry.

Description: The run measures one list of stars in every session. It holds the
stack's matched stars, then the Gaia stars on a frame but outside the stack's
trimmed area (moved to each frame's date by their proper motion), and it
merges sources that sit closer together than the aperture radius. These tests
use a hand-made identification and stand-in catalog and sky-map readers, so no
file or network is read. They check which stars enter the list and in what
order, that a star is never placed from its stack pixels, that fainter
neighbors are merged into the brightest source and flagged blended, and that
each session gets its own fresh records.
"""

from datetime import datetime

import numpy as np
import pytest
from astropy.table import Table
from astropy.time import Time
from astropy.wcs import WCS

from astrometricslib.models.stack_identification import NamedDetection, StackIdentification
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


def _detection(
    index: int, kind: str, g_mag: float | None, ra_offset_px: float = 0.0, library_id: str | None = "auto"
) -> NamedDetection:
    """Build one star of an identification.

    Parameters
    ----------
    index : `int`
        The star's number, which gives its id and Gaia number.
    kind : `str`
        ``matched``, ``unmatched`` or ``catalog_only``.
    g_mag : `float` or `None`
        The Gaia magnitude.
    ra_offset_px : `float`, optional
        How far the star sits from the stack's middle along right ascension,
        in pixels.
    library_id : `str` or `None`, optional
        The record id. ``"auto"`` gives ``Gaia DR3 <number>``.

    Returns
    -------
    star : `NamedDetection`
        The star. Its stack pixel is a wrong number on purpose (-999): a run
        must place stars from their sky position.
    """
    wcs = _stack_wcs()
    ra, dec = wcs.all_pix2world(STACK_SIZE / 2.0 + ra_offset_px, STACK_SIZE / 2.0, 0)
    return NamedDetection(
        id=f"s{index}",
        name=f"Star {index}",
        kind=kind,
        x=-999.0,
        y=-999.0,
        ra_deg=float(ra),
        dec_deg=float(dec),
        g_mag=g_mag,
        gaia_source_id=str(1000 + index) if g_mag is not None else None,
        name_source="gaia" if g_mag is not None else "none",
        library_id=f"Gaia DR3 {1000 + index}" if library_id == "auto" else library_id,
    )


def _identification(stars: list[NamedDetection]) -> StackIdentification:
    """Wrap stars into an identification of the 200 by 200 stack.

    Returns
    -------
    identification : `StackIdentification`
        The record, with Gaia read to magnitude 18.
    """
    return StackIdentification(
        path="/stack.fits",
        width=STACK_SIZE,
        height=STACK_SIZE,
        solution_reused=True,
        stars=stars,
        matched_count=sum(star.kind == "matched" for star in stars),
        unmatched_count=sum(star.kind == "unmatched" for star in stars),
        catalog_only_count=sum(star.kind == "catalog_only" for star in stars),
        gaia_depth=18.0,
        catalog_only_limit=17.0,
    )


def test_the_list_holds_only_the_matched_stars_that_have_a_library_id_brightest_first() -> None:
    """Unmatched and catalog-only stars are skipped; no magnitude is first."""
    identification = _identification([
        _detection(1, "matched", 12.0, 10.0),
        _detection(2, "unmatched", None, 20.0, library_id=None),
        _detection(3, "catalog_only", 16.0, 30.0),
        _detection(4, "matched", None, 40.0),
        _detection(5, "matched", 9.5, 50.0),
        _detection(6, "matched", 11.0, 60.0, library_id=None),
    ])

    star_list = read_run_star_list(identification)

    assert star_list.library_ids == ["Gaia DR3 1004", "Gaia DR3 1005", "Gaia DR3 1001"]
    assert not star_list.outside_stack.any()
    assert np.isnan(star_list.g_mag[0])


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
    in_list = _detection(1, "matched", 14.0, 0.0)
    identification = _identification([in_list, _detection(2, "matched", 15.0, 20.0)])
    star_list = read_run_star_list(identification)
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
        star_list, identification, "/stack.fits", {"/f.fits": (widened, frame[1], frame[2])}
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
    identification = _identification([_detection(1, "matched", 14.0, 0.0)])
    star_list = read_run_star_list(identification)
    ra, dec = _star_at(-20.0, 100.0)
    _use_gaia_rows(monkeypatch, [(3002, ra, dec, 12.0, 0.0, 1000.0)])
    widened = _stack_wcs()
    widened.wcs.crpix = [widened.wcs.crpix[0] + 50, widened.wcs.crpix[1] + 50]
    add_stars_outside_the_stack(star_list, identification, "/stack.fits", {"/f.fits": (widened, 300, 300)})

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
    identification = _identification([
        _detection(1, "matched", 12.0, 0.0),
        _detection(2, "matched", 14.0, 2.5),
        _detection(3, "matched", 13.0, 10.0),
    ])
    star_list = read_run_star_list(identification)

    merged = merge_blended_stars(star_list, "/stack.fits")

    assert merged == 1
    assert star_list.library_ids == ["Gaia DR3 1001", "Gaia DR3 1003"]
    assert list(star_list.blended) == [True, False]


def test_each_session_gets_fresh_star_records_with_the_catalog_answers(stack_readers: None) -> None:
    """A session's records are its own, and copy the answers read once."""
    identification = _identification([
        _detection(1, "matched", 12.0, 0.0),
        _detection(2, "matched", 13.0, 30.0),
    ])
    star_list = read_run_star_list(identification)
    prototypes = seed_stars_for_session(star_list)
    prototypes[0].simbad_object_types = "*|EB*"
    prototypes[1].vsx_variability_type = "EA"

    first = seed_stars_for_session(star_list, prototypes, datetime(2026, 9, 24, 3, 0, 0))
    second = seed_stars_for_session(star_list, prototypes, datetime(2026, 9, 24, 3, 0, 0))

    assert [star.id for star in first] == ["Gaia DR3 1001", "Gaia DR3 1002"]
    assert first[0].simbad_object_types == "*|EB*"
    assert first[1].vsx_variability_type == "EA"
    assert first[0].is_catalog_identified
    assert first[0].magnitude == pytest.approx(12.0)
    assert first[0] is not second[0]
    assert first[0].photometry is not second[0].photometry
    # The stack's pixels (-999) never place a star; the catalog's sky
    # position does.
    assert first[0].right_ascension == pytest.approx(star_list.ra_deg[0])
