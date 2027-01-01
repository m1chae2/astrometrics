"""Purpose: Tests for keeping the detections a bright catalog star sits on.

Description: The point-source test runs before the field is solved and drops
a detection whose shape is not a star's, which the image of a very bright
star often is not. Once solved, such a detection is put back. The tests check
when it is and when it is not (a faint star, a name that only Skiff lists, a
faint detection, a star already found), that the astrometry run and the saved
star list both take it, and that photometry never compares other stars with
it. Nothing touches the network or the real catalogs.
"""

from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import QTable
from astropy.wcs import WCS

from astrometricslib.pipelines.astrometry.processing import catalog_matching, detections
from astrometricslib.pipelines.astrometry.processing.point_source_test import PointSourceReport
from astrometricslib.pipelines.astrometry.processing.star_detection import ViewingStars
from astrometricslib.pipelines.astrometry.processing.star_identifier import FLAG_EXTENDED_DETECTIONS_DROPPED
from astrometricslib.pipelines.astrometry.test.processing.test_star_identifier import _make_star_identifier
from astrometricslib.pipelines.photometry.pre_processing.stack_star_list import read_extended_star_ids
from astrometricslib.pipelines.shared.local_star_names import LocalStarAnswer, without_unresolved_companions
from astrometricslib.test.synthetic.sky_map import tan_sky_map

SIZE = 200
# A bright star and, 2 pixels (4 arcsec) from it, the detection that was
# dropped.
STAR_X, STAR_Y = 100.0, 100.0
DROPPED_X, DROPPED_Y = 102.0, 100.0


def _wcs() -> WCS:
    """Build a north-up solution of a 200-pixel stack at 2 arcsec per pixel.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        The solution.
    """
    return tan_sky_map(100.0, 30.0, (SIZE / 2.0, SIZE / 2.0), degrees_per_pixel=2.0 / 3600.0)


def _source(x: float, y: float, flux: float, probability: float = 0.5) -> dict:
    """Make one detection as the point-source test leaves it.

    Parameters
    ----------
    x, y : `float`
        The 0-based position.
    flux : `float`
        The finder's flux.
    probability : `float`, optional
        The probability that it is a point source.

    Returns
    -------
    source : `dict`
        The detection.
    """
    score = {"probability": probability, "qfit": 0.7, "cfit": 0.0, "snr": 500.0, "status": "tested"}
    return {"x_centroid": x, "y_centroid": y, "flux": flux, "point_source": score}


def _dropped(x: float = DROPPED_X, y: float = DROPPED_Y, flux: float = 900.0) -> PointSourceReport:
    """Make the report of a test that dropped one detection.

    Parameters
    ----------
    x, y : `float`, optional
        Its 0-based position.
    flux : `float`, optional
        Its flux.

    Returns
    -------
    report : `PointSourceReport`
        The report.
    """
    source = _source(x, y, flux, probability=0.01)
    source["point_source"]["status"] = "dropped"
    source["drop_reason"] = "extended"
    return PointSourceReport(dropped=[source])


def _faint(count: int = 40) -> list[dict]:
    """Make kept detections far from the star, all fainter than it.

    Parameters
    ----------
    count : `int`, optional
        How many.

    Returns
    -------
    sources : `list` [`dict`]
        The detections, brightest first.
    """
    return [_source(10.0 + 4.0 * number, 20.0, 500.0 - number) for number in range(count)]


def _catalog(
    monkeypatch: pytest.MonkeyPatch, magnitude: float = 3.0, sources: tuple = ("Hipparcos I/239",)
) -> None:
    """Put one star at (`STAR_X`, `STAR_Y`) in the stand-in local catalogs.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the local catalog listing.
    magnitude : `float`, optional
        The star's V magnitude.
    sources : `tuple` [`str`], optional
        The catalogs that list it.
    """
    ra, dec = _wcs().all_pix2world([STAR_X], [STAR_Y], 0)
    star = LocalStarAnswer(
        identifiers=("HD 1",),
        hd_id="HD 1",
        ra_deg=float(ra[0]),
        dec_deg=float(dec[0]),
        magnitude=magnitude,
        magnitude_band="V",
        spectral_type="",
        sources=sources,
    )
    monkeypatch.setattr(catalog_matching, "local_stars_in_circle", lambda *_a: [star])


def _keep(kept: list[dict], report: PointSourceReport) -> tuple[list[dict], list[dict]]:
    """Run the rule on a solved 200-pixel stack.

    Parameters
    ----------
    kept : `list` [`dict`]
        The kept detections.
    report : `PointSourceReport`
        The test's report.

    Returns
    -------
    kept, returned : `list` [`dict`]
        What the rule gives.
    """
    return catalog_matching.keep_bright_star_detections(kept, report, _wcs(), SIZE, SIZE)


def test_a_dropped_detection_on_a_bright_star_comes_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """It joins the list as the brightest, with its scores kept as a note."""
    _catalog(monkeypatch)
    report = _dropped()

    kept, returned = _keep(_faint(), report)

    assert report.dropped == []
    assert kept[0] is returned[0]
    assert len(kept) == 41
    assert returned[0]["point_source"]["status"] == "kept_bright_star"
    assert returned[0]["point_source"]["probability"] == pytest.approx(0.01)
    assert "drop_reason" not in returned[0]


@pytest.mark.parametrize(
    ("magnitude", "sources", "position", "flux"),
    [
        (7.0, ("Hipparcos I/239",), (DROPPED_X, DROPPED_Y), 900.0),  # too faint a star
        (3.4, ("Skiff B/mk",), (DROPPED_X, DROPPED_Y), 900.0),  # a galaxy, listed by Skiff only
        (3.0, ("Hipparcos I/239",), (108.0, STAR_Y), 900.0),  # 16 arcsec off
        (3.0, ("Hipparcos I/239",), (DROPPED_X, DROPPED_Y), 1.0),  # faint in the picture
    ],
)
def test_other_dropped_detections_stay_dropped(
    monkeypatch: pytest.MonkeyPatch, magnitude: float, sources: tuple, position: tuple, flux: float
) -> None:
    """A galaxy core, a knot or a faint find gets no star's name."""
    _catalog(monkeypatch, magnitude, sources)
    report = _dropped(*position, flux)

    kept, returned = _keep(_faint(), report)

    assert returned == []
    assert len(kept) == 40
    assert len(report.dropped) == 1


def test_nothing_comes_back_for_a_star_that_already_has_a_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    """A bright kept detection on the star is the star."""
    _catalog(monkeypatch)
    report = _dropped()

    _, returned = _keep([_source(STAR_X, STAR_Y, 1000.0), *_faint()], report)

    assert returned == []


def test_a_kept_companion_beside_the_star_does_not_stand_in_for_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """The dropped detection nearer the star is its own, and comes back."""
    _catalog(monkeypatch)
    report = _dropped()

    kept, returned = _keep([_source(STAR_X - 4.0, STAR_Y, 800.0), *_faint()], report)

    assert [source["x_centroid"] for source in returned] == [DROPPED_X]
    assert len(kept) == 42


def test_the_astrometry_run_takes_the_star_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """It gets a star entry with its own placeholder, and the flag goes."""
    _catalog(monkeypatch)
    identifier = _make_star_identifier()
    identifier.detector = MagicMock(last_background_subtracted=None, last_background_noise=None)
    identifier.detected_unique_sources = _faint(3)
    identifier.stellar_objects = identifier._build_stellar_objects_from_sources(
        identifier.detected_unique_sources
    )
    identifier.astrometry_flags = [FLAG_EXTENDED_DETECTIONS_DROPPED]
    identifier.extended_detections_dropped_count = 1
    monkeypatch.setattr(identifier, "_measure_widths", lambda *_args: None)

    identifier._keep_bright_stars(_dropped(), _wcs(), SIZE, SIZE, is_color_frame=False)

    assert len(identifier.stellar_objects) == 4
    assert identifier.stellar_objects[0].id == "Star_4"
    assert identifier._source_of(identifier.stellar_objects[0])["x_centroid"] == pytest.approx(DROPPED_X)
    assert identifier.extended_detections_dropped_count == 0
    assert identifier.astrometry_flags == []


def test_the_saved_list_says_which_star_is_extended(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The stack's list keeps the star, and photometry finds its table row."""
    _catalog(monkeypatch)
    header = _wcs().to_header()
    header["STACKCNT"] = 10
    header["PLTSOLVD"] = True
    stack = str(tmp_path / "stack.fits")
    fits.PrimaryHDU(data=np.full((SIZE, SIZE), 0.01, dtype=np.float32), header=header).writeto(stack)
    kept, _ = _keep([_source(30.0, 30.0, 500.0)], _dropped())
    viewing = ViewingStars(
        sources=kept,
        report=PointSourceReport(),
        kernel_fwhm_px=3.0,
        noise=0.001,
        threshold_sigma=5.0,
        binned_on_color=False,
    )
    assert detections.save_run_detections(stack, viewing)

    positions = detections.read_kept_extended_positions(stack)
    # "beside" stands for a row the run placed a little off the saved spot.
    table = QTable({
        "star_id": ["faint", "bright", "beside"],
        "xcentroid": [30.0, STAR_X, DROPPED_X + 3.9],
        "ycentroid": [30.0, STAR_Y, DROPPED_Y],
    })

    assert positions == [pytest.approx((DROPPED_X, DROPPED_Y))]
    assert read_extended_star_ids(table, stack) == {"bright", "beside"}


def test_of_two_inseparable_entries_only_the_brighter_names_a_star() -> None:
    """A close companion never takes the label; a star apart keeps its own."""
    step = 1.0 / 3600.0
    stars = [
        LocalStarAnswer((name,), name, 100.0, 30.0 + arcsec * step, magnitude, "V", "", ("Skiff B/mk",))
        for name, arcsec, magnitude in (("HD 2", 0.4, 5.2), ("HD 1", 0.0, 3.4), ("HD 3", 20.0, 8.0))
    ]

    assert [star.hd_id for star in without_unresolved_companions(stars)] == ["HD 1", "HD 3"]
