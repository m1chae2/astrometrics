"""Purpose: Tests for naming a bright star whose core is clipped flat.

Description: The star finder can put the detection of a heavily overexposed
star near the edge of its flat top, too far from the catalog position to
match by distance. The clipped area under the detection decides instead. The
tests draw a small stack with flat tops, stand in for the local catalogs and
run both naming paths (a stack's own names and the astrometry run). Nothing
touches the network or the real catalogs.
"""

from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.table import Table
from astropy.wcs import WCS

from astrometricslib.models.quality.detections import StarDetection
from astrometricslib.models.quality.image_measurements import FoundStars
from astrometricslib.pipelines.astrometry.processing import catalog_matching
from astrometricslib.pipelines.astrometry.processing import stack_identification as module
from astrometricslib.pipelines.astrometry.processing.gaia_field_stars import FieldGaiaStars
from astrometricslib.pipelines.astrometry.test.gaia_field_fakes import use_field_stars
from astrometricslib.pipelines.astrometry.test.processing.test_star_identifier import (
    _make_star_identifier,
    _stars_at,
)
from astrometricslib.pipelines.shared.local_star_names import LocalStarAnswer
from astrometricslib.test.synthetic.sky_map import tan_sky_map

SIZE = 200
# The middle of the clipped star, and its radius. At 2 arcsec per pixel the
# detection 9 pixels away is 18 arcsec off, past the 10 arcsec match radius.
CORE_X, CORE_Y, CORE_RADIUS = 100.0, 100.0, 11.0
OFF_X, OFF_Y = 95.0, 108.0


def _wcs() -> WCS:
    """Build a north-up solution of a 200-pixel stack at 2 arcsec per pixel.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        The solution.
    """
    return tan_sky_map(100.0, 30.0, (SIZE / 2.0, SIZE / 2.0), degrees_per_pixel=2.0 / 3600.0)


def _image(*, clipped: bool = True) -> np.ndarray:
    """Draw a faint sky with one star, clipped flat or not.

    Parameters
    ----------
    clipped : `bool`, optional
        `True` for a flat top of radius `CORE_RADIUS`; `False` for a round
        star whose peak stands alone.

    Returns
    -------
    image : `numpy.ndarray`
        The picture, with 1.0 as full scale.
    """
    rows, columns = np.mgrid[0:SIZE, 0:SIZE]
    distance = np.hypot(columns - CORE_X, rows - CORE_Y)
    image = np.full((SIZE, SIZE), 0.005, dtype=np.float32)
    if clipped:
        image[distance <= CORE_RADIUS] = 1.0
    else:
        image += (0.8 * np.exp(-0.5 * (distance / 3.0) ** 2)).astype(np.float32)
    return image


def _star(name: str, x: float, y: float, magnitude: float | None) -> LocalStarAnswer:
    """Make the local catalogs' answer for a star at a pixel.

    Parameters
    ----------
    name : `str`
        The HD id of the star, such as ``HD 1``.
    x, y : `float`
        The 0-based pixel the star falls on.
    magnitude : `float` or `None`
        Its V magnitude.

    Returns
    -------
    answer : `LocalStarAnswer`
        The answer.
    """
    ra, dec = _wcs().all_pix2world([x], [y], 0)
    return LocalStarAnswer(
        identifiers=(name,),
        hd_id=name,
        ra_deg=float(ra[0]),
        dec_deg=float(dec[0]),
        magnitude=magnitude,
        magnitude_band="V",
        spectral_type="M2I",
        sources=("IAU WGSN",),
    )


def _use_catalog(monkeypatch: pytest.MonkeyPatch, *stars: LocalStarAnswer) -> None:
    """Make the clipped-core rule see these catalog stars, wherever it asks.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the local catalog listing.
    *stars : `LocalStarAnswer`
        The catalog.
    """
    monkeypatch.setattr(catalog_matching, "local_stars_in_circle", lambda *_a: list(stars))


def _found(image: np.ndarray, x: float, y: float) -> list:
    """Run the clipped-core rule for one detection.

    Parameters
    ----------
    image : `numpy.ndarray`
        The picture.
    x, y : `float`
        The detection, 0-based.

    Returns
    -------
    core_stars : `list` [`CoreStar`]
        What the rule found.
    """
    cores = catalog_matching.label_saturated_cores(image)
    return catalog_matching.bright_stars_in_cores(cores, [x], [y], _wcs())


def test_a_bright_star_in_the_core_belongs_to_the_off_center_detection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The star is found and placed at the middle of the flat top."""
    _use_catalog(monkeypatch, _star("HD 1", CORE_X + 1.0, CORE_Y, 0.5))

    [core] = _found(_image(), OFF_X, OFF_Y)

    assert core.answer.hd_id == "HD 1"
    assert core.members == (0,)
    assert (core.x, core.y) == pytest.approx((CORE_X, CORE_Y), abs=0.1)
    assert core.answer.separation_arcsec == pytest.approx(2.0, abs=0.3)


def test_a_faint_star_in_the_same_core_is_not_chosen(monkeypatch: pytest.MonkeyPatch) -> None:
    """The bright star wins even when the detection sits on the faint one."""
    _use_catalog(monkeypatch, _star("HD 2", OFF_X, OFF_Y, 9.0), _star("HD 1", CORE_X, CORE_Y, 0.5))

    [core] = _found(_image(), OFF_X, OFF_Y)

    assert core.answer.hd_id == "HD 1"


def test_two_comparable_stars_in_one_core_are_left_to_the_ordinary_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neither of two similar stars that can be told apart takes the core."""
    _use_catalog(
        monkeypatch, _star("HD 1", CORE_X - 6.0, CORE_Y, 2.0), _star("HD 2", CORE_X + 6.0, CORE_Y, 2.5)
    )

    assert _found(_image(), OFF_X, OFF_Y) == []


def test_two_stars_too_close_to_tell_apart_are_named_after_the_brighter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A close double (under the unresolved radius) takes the brighter name."""
    _use_catalog(
        monkeypatch, _star("HD 2", CORE_X + 0.5, CORE_Y, 2.5), _star("HD 1", CORE_X - 0.5, CORE_Y, 2.0)
    )

    [core] = _found(_image(), OFF_X, OFF_Y)

    assert core.answer.hd_id == "HD 1"


def test_only_a_clipped_area_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    """A round star and a detection off the flat top are left alone."""
    _use_catalog(monkeypatch, _star("HD 1", CORE_X, CORE_Y, 0.5))

    assert catalog_matching.label_saturated_cores(_image(clipped=False)) is None
    assert _found(_image(clipped=False), OFF_X, OFF_Y) == []
    assert _found(_image(), CORE_X + CORE_RADIUS + 4.0, CORE_Y) == []


def _gaia(*stars: tuple[float, float, float]) -> tuple[Table, SkyCoord]:
    """Make a Gaia table of stars given by pixel and G magnitude.

    Parameters
    ----------
    *stars : `tuple` [`float`, `float`, `float`]
        The 0-based column, row and G magnitude of each star. The first is
        ``Gaia DR3 1``, the next ``Gaia DR3 2``, and so on.

    Returns
    -------
    table : `astropy.table.Table`
        The rows.
    coords : `astropy.coordinates.SkyCoord`
        Their positions.
    """
    ra, dec = _wcs().all_pix2world([star[0] for star in stars], [star[1] for star in stars], 0)
    table = Table({
        "source_id": [str(number + 1) for number in range(len(stars))],
        "ra": ra,
        "dec": dec,
        "phot_g_mean_mag": [star[2] for star in stars],
        "pmra": [0.0] * len(stars),
        "pmdec": [0.0] * len(stars),
    })
    return table, SkyCoord(ra * u.deg, dec * u.deg)


def _identify(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    image: np.ndarray,
    band: str = "L",
    gaia: tuple[Table, SkyCoord] | None = None,
) -> module.StackIdentification:
    """Name a stack with one detection 9 pixels off the star's middle.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test folder.
    monkeypatch : `pytest.MonkeyPatch`
        Stands in for the detections, the Gaia tiles and SIMBAD.
    image : `numpy.ndarray`
        The stack's pixels.
    band : `str`, optional
        The ``FILTER`` card.
    gaia : `tuple`, optional
        The Gaia table and positions (see `_gaia`); none by default.

    Returns
    -------
    identification : `StackIdentification`
        The names.
    """
    header = _wcs().to_header()
    header["STACKCNT"] = 5
    header["FILTER"] = band
    header["PLTSOLVD"] = True
    path = tmp_path / "Test_Stacked.fits"
    fits.PrimaryHDU(image, header=header).writeto(path)
    detection = StarDetection(x=OFF_X + 1.0, y=OFF_Y + 1.0, flux=1000.0)
    monkeypatch.setattr(
        module,
        "measure_detections_in_file",
        lambda _path: FoundStars(
            finder="astrometry",
            sky_level=None,
            noise=1.0,
            threshold_sigma=5.0,
            stars=[detection],
            star_count=1,
            kernel_fwhm_px=3.0,
        ),
    )
    table, coords = gaia if gaia is not None else (None, None)
    monkeypatch.setattr(
        module,
        "load_field_gaia_stars",
        lambda config, tiles, depth, fetch, **_k: FieldGaiaStars(
            table=table, coords=coords, depth=depth, tiles=[1], complete_tiles=[1]
        ),
    )
    monkeypatch.setattr(module, "make_gaia_tile_fetcher", lambda: (None, "offline test"))
    monkeypatch.setattr(module, "tiles_under_image", lambda *_a, **_k: [1])
    monkeypatch.setattr(module, "_simbad_names", lambda *_a: (None, [], "Offline."))
    monkeypatch.setattr(module, "_record_simbad_aliases", lambda *_a: 0)
    monkeypatch.setattr(module, "_offline_objects_available", lambda: False)
    return module.identify_stack_stars(str(path), config=None)


def test_a_stack_names_its_clipped_star_and_moves_the_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stack's own names give the detection the star and its middle."""
    star = _star("HD 1", CORE_X, CORE_Y, 0.5)
    _use_catalog(monkeypatch, star)

    result = _identify(tmp_path, monkeypatch, _image())

    [named] = result.stars
    assert (named.name, named.kind, named.name_source) == ("HD 1", "matched", "local")
    assert named.library_id == "HD 1"
    assert (named.x, named.y) == pytest.approx((CORE_X + 1.0, CORE_Y + 1.0), abs=0.1)
    assert (named.ra_deg, named.dec_deg) == pytest.approx((star.ra_deg, star.dec_deg))
    assert result.matched_count == 1


def test_a_stack_takes_the_gaia_star_at_the_middle_of_the_core(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A detection on a faint companion takes the bright star and Gaia id."""
    _use_catalog(monkeypatch, _star("HD 1", CORE_X, CORE_Y, 5.0), _star("HD 2", OFF_X, OFF_Y, 10.0))

    result = _identify(
        tmp_path, monkeypatch, _image(), gaia=_gaia((CORE_X, CORE_Y, 5.0), (OFF_X, OFF_Y, 10.0))
    )

    named = result.stars[0]
    assert (named.name, named.gaia_source_id, named.library_id) == ("HD 1", "1", "Gaia DR3 1")
    assert (named.x, named.y) == pytest.approx((CORE_X + 1.0, CORE_Y + 1.0), abs=0.1)


@pytest.mark.parametrize(
    "make",
    [
        pytest.param(lambda: (_image(clipped=False), "L"), id="not clipped"),
        pytest.param(lambda: (_image(), "Star Analyzer 200"), id="spectrum stack"),
    ],
)
def test_a_stack_without_a_clipped_star_keeps_the_match_radius(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make: Callable[[], tuple[np.ndarray, str]]
) -> None:
    """An unclipped star 9 pixels off, or a spectrum stack, stays unnamed."""
    _use_catalog(monkeypatch, _star("HD 1", CORE_X, CORE_Y, 0.5))
    image, band = make()

    result = _identify(tmp_path, monkeypatch, image, band)

    assert [(star.name, star.library_id) for star in result.stars] == [(module.UNNAMED_STAR, None)]


def test_the_astrometry_run_moves_the_detection_and_names_the_star(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run's star takes the HD id, the core's middle and a new row."""
    _use_catalog(monkeypatch, _star("HD 1", CORE_X, CORE_Y, 0.5))
    use_field_stars(monkeypatch, table=None)
    identifier = _make_star_identifier()
    identifier.local_catalog_folder = str(tmp_path)
    identifier.saturated_cores = catalog_matching.label_saturated_cores(_image())
    monkeypatch.setattr(identifier.simbad, "query_region", MagicMock(return_value=None))
    stars = _stars_at(identifier, [(OFF_X, OFF_Y)])

    identifier.identify_stars_with_wcs(stars, _wcs(), width=SIZE, height=SIZE)

    assert stars[0].id == "HD 1"
    ra, dec = _wcs().all_pix2world([CORE_X], [CORE_Y], 0)
    assert stars[0].sky.separation(SkyCoord(ra[0] * u.deg, dec[0] * u.deg)).arcsec < 0.2
    [row] = identifier.detection_table(stars)
    assert str(row["star_id"]) == "HD 1"
    assert (row["xcentroid"].value, row["ycentroid"].value) == pytest.approx((CORE_X, CORE_Y), abs=0.1)
