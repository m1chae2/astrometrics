"""Tests for the seen test of catalog galaxies, nebulae and groups on a stack.

Everything is synthetic and offline: a fake SIMBAD driver answers the three
questions (the objects of the field, their common names and the members of
the groups), the extended detections are made up, and the images are noise
with or without a glow. The labels file is written and read back for version
2, and a version 1 file is read without objects.
"""

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.table import Table
from astropy.wcs import WCS

from astrometricslib._internal.drivers.local_catalogs import openngc_objects
from astrometricslib._internal.drivers.local_catalogs.test.test_openngc_objects import (
    HEADER as OPENNGC_HEADER,
)
from astrometricslib._internal.drivers.local_catalogs.test.test_openngc_objects import row as openngc_row
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.paths import catalog_cache_directory
from astrometricslib.models.stack_identification import NamedDetection, StackIdentification
from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.pipelines.astrometry.processing import field_objects, stack_identification
from astrometricslib.pipelines.astrometry.processing.field_objects import (
    METHOD_FILLS_FRAME,
    PixelEllipse,
    brightness_test,
    catalog_ellipse_in_pixels,
    count_test,
    find_field_objects,
    points_inside_ellipse,
)
from astrometricslib.utilities import stack_labels

# The field: 600 by 600 pixels at 6 arcseconds per pixel (a 60 arcminute
# square), centered on 339 degrees, +34 degrees.
FRAME_SIZE = 600
CENTER_RA, CENTER_DEC = 339.0, 34.0
PIXEL_SCALE_ARCSEC = 6.0


def _wcs(*, mirrored: bool = False) -> WCS:
    """Build the field's plate solution.

    Parameters
    ----------
    mirrored : `bool`, optional
        True for a picture where east is to the right (a mirrored image).

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        A tangent-plane solution.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [CENTER_RA, CENTER_DEC]
    wcs.wcs.crpix = [FRAME_SIZE / 2 + 0.5, FRAME_SIZE / 2 + 0.5]
    step = PIXEL_SCALE_ARCSEC / 3600.0
    wcs.wcs.cdelt = [step if mirrored else -step, step]
    return wcs


def _row(
    name: str,
    object_type: str,
    sky: tuple[float, float],
    major: float,
    minor: float | None,
    angle: float | None,
    number: int,
) -> dict[str, Any]:
    """Build one row of the fake footprint answer.

    Returns
    -------
    row : `dict`
        The columns of `build_footprint_query`.
    """
    return {
        "main_id": name,
        "ra": sky[0],
        "dec": sky[1],
        "otype": object_type,
        "major_axis": major,
        "minor_axis": minor if minor is not None else np.nan,
        "angle": angle if angle is not None else np.nan,
        "size_band": "V",
        "size_quality": "C",
        "oid": number,
        "mag_v": 13.0,
        "mag_b": np.nan,
        "mag_g": np.nan,
    }


def _offset(east_arcmin: float, north_arcmin: float) -> tuple[float, float]:
    """Give the sky position an offset from the field's center.

    Parameters
    ----------
    east_arcmin, north_arcmin : `float`
        The offset in arcminutes.

    Returns
    -------
    sky : `tuple` [`float`, `float`]
        Right ascension and declination in degrees.
    """
    return (
        CENTER_RA + east_arcmin / 60.0 / np.cos(np.radians(CENTER_DEC)),
        CENTER_DEC + north_arcmin / 60.0,
    )


class _FakeSimbad:
    """A SIMBAD driver that answers the three questions from tables."""

    def __init__(
        self,
        rows: list[dict[str, Any]],
        names: dict[int, str],
        members: dict[str, list[tuple[str, str]]] | None = None,
        *,
        fail: bool = False,
    ) -> None:
        """Keep the answers.

        Parameters
        ----------
        rows : `list` [`dict`]
            The objects of the field.
        names : `dict` [`int`, `str`]
            A common name by object number.
        members : `dict`, optional
            The ``(member id, member type)`` pairs by group id.
        fail : `bool`, optional
            True to raise `ExternalServiceError` for every question.
        """
        self.rows = rows
        self.names = names
        self.members = members or {}
        self.fail = fail
        self.questions = 0

    def query_tap(self, adql_query: str) -> Table:
        """Answer one question.

        Parameters
        ----------
        adql_query : `str`
            The ADQL text; its tables say which question it is.

        Returns
        -------
        table : `astropy.table.Table`
            The answer.

        Raises
        ------
        ExternalServiceError
            When the driver was told to fail.
        """
        self.questions += 1
        if self.fail:
            raise ExternalServiceError("SIMBAD is down")
        if "FROM ident" in adql_query:
            return Table(
                {"oidref": list(self.names), "id": list(self.names.values())}
                if self.names
                else {"oidref": [0], "id": [""]}
            )
        if "FROM h_link" in adql_query:
            pairs = [(group, member, kind) for group, items in self.members.items() for member, kind in items]
            return Table({
                "group_id": [p[0] for p in pairs],
                "member_id": [p[1] for p in pairs],
                "member_type": [p[2] for p in pairs],
            })
        return Table({key: [row[key] for row in self.rows] for key in self.rows[0]})


def _detections_in(
    wcs: WCS, sky: tuple[float, float], major: float, count: int, seed: int
) -> list[tuple[float, float]]:
    """Make detections inside an object's catalog outline.

    Parameters
    ----------
    wcs : `astropy.wcs.WCS`
        The plate solution.
    sky : `tuple` [`float`, `float`]
        The object's center.
    major : `float`
        The object's major axis in arcminutes.
    count : `int`
        How many detections to make.
    seed : `int`
        The random seed.

    Returns
    -------
    positions : `list` [`tuple` [`float`, `float`]]
        1-based pixel positions within a third of the major axis of the
        center, so they are inside whatever the angle is.
    """
    rng = np.random.default_rng(seed)
    column, row = (float(value) for value in wcs.world_to_pixel_values(*sky))
    radius_px = major / 3.0 * 60.0 / PIXEL_SCALE_ARCSEC * 0.5
    return [
        (column + 1.0 + float(dx), row + 1.0 + float(dy))
        for dx, dy in rng.uniform(-radius_px, radius_px, (count, 2)) * 0.7
    ]


def _background(count: int, seed: int) -> list[tuple[float, float]]:
    """Make chance detections spread over the whole frame.

    Parameters
    ----------
    count : `int`
        How many.
    seed : `int`
        The random seed.

    Returns
    -------
    positions : `list` [`tuple` [`float`, `float`]]
        1-based pixel positions.
    """
    rng = np.random.default_rng(seed)
    return [(float(x), float(y)) for x, y in rng.uniform(1.0, FRAME_SIZE, (count, 2))]


def _dropped(positions: list[tuple[float, float]]) -> list[dict[str, Any]]:
    """Write positions as the saved list of dropped detections.

    Returns
    -------
    dropped : `list` [`dict`]
        One record each, as `read_saved_dropped_detections` gives them.
    """
    return [{"x": x, "y": y, "flux": 1.0, "reason": "extended"} for x, y in positions]


def _quintet_field() -> tuple[_FakeSimbad, dict[str, tuple[float, float]]]:
    """Build a Stephan's-Quintet-like field of small galaxies and a group.

    Returns
    -------
    simbad : `_FakeSimbad`
        The fake driver. Three members hold detections; one galaxy does not.
    skies : `dict` [`str`, `tuple` [`float`, `float`]]
        Each object's sky position by its common name.
    """
    skies = {
        "NGC 7317": _offset(-6.0, 4.0),
        "NGC 7318": _offset(-4.0, 5.0),
        "NGC 7319": _offset(-2.5, 3.0),
        "NGC 7320": _offset(10.0, -12.0),
        "HCG 92": _offset(-4.0, 4.0),
    }
    rows = [
        _row("NGC  7317", "G", skies["NGC 7317"], 1.2, 0.8, 30.0, 1),
        _row("NGC  7318", "G", skies["NGC 7318"], 1.5, 0.7, 120.0, 2),
        _row("NGC  7319", "G", skies["NGC 7319"], 1.4, 1.0, 10.0, 3),
        _row("NGC  7320", "G", skies["NGC 7320"], 2.0, 1.0, 60.0, 4),
        _row("NAME Stephan's Quintet", "CGG", skies["HCG 92"], 4.5, 3.0, 0.0, 5),
    ]
    names = {1: "NGC  7317", 2: "NGC  7318", 3: "NGC  7319", 4: "NGC  7320", 5: "HCG  92"}
    members = {
        "NAME Stephan's Quintet": [
            ("NGC  7317", "G"),
            ("NGC  7318", "G"),
            ("NGC  7319", "G"),
            ("NGC  7320", "G"),
            ("[XYZ] HII region", "HII"),
        ]
    }
    return _FakeSimbad(rows, names, members), skies


def _search(simbad: _FakeSimbad, **overrides: Any) -> field_objects.FieldObjectSearch:
    """Run the search on the field with made-up detections.

    Parameters
    ----------
    simbad : `_FakeSimbad`
        The fake driver.
    **overrides : `Any`
        Arguments of `find_field_objects` to change.

    Returns
    -------
    search : `FieldObjectSearch`
        The result.
    """
    arguments: dict[str, Any] = {
        "dropped_detections": [],
        "unmatched_detections": [],
        "matched_stars": [],
        "kept_detection_count": 1000,
        "load_image": lambda: np.zeros((FRAME_SIZE, FRAME_SIZE)),
    }
    arguments.update(overrides)
    return find_field_objects(simbad, _wcs(), FRAME_SIZE, FRAME_SIZE, **arguments)  # type: ignore[arg-type]


def test_small_galaxies_with_extra_extended_detections_are_seen() -> None:
    """Extra extended detections in an outline over a sparse sky pass."""
    simbad, skies = _quintet_field()
    wcs = _wcs()
    detections = _background(60, 1)
    for number, name in enumerate(("NGC 7317", "NGC 7318", "NGC 7319")):
        detections += _detections_in(wcs, skies[name], 1.3, 4, 10 + number)

    search = _search(simbad, dropped_detections=_dropped(detections))

    assert search.status == "measured"
    seen = {result.name: result for result in search.seen_objects}
    assert {"NGC 7317", "NGC 7318", "NGC 7319"} <= set(seen)
    assert "NGC 7320" not in seen
    assert seen["NGC 7317"].method == "count"
    assert seen["NGC 7317"].numbers["small"] is True
    assert seen["NGC 7317"].numbers["count"]["count"] >= 4
    assert seen["NGC 7317"].numbers["count"]["probability"] < 0.01
    assert seen["NGC 7317"].numbers["brightness"]["passed"] is False
    assert seen["NGC 7317"].kind == "galaxy"
    assert seen["NGC 7317"].simbad_id == "NGC  7317"
    unseen = next(result for result in search.results if result.name == "NGC 7320")
    assert unseen.seen is False
    assert unseen.method == "none"
    assert unseen.numbers["count"]["probability"] >= 0.01


def test_a_group_is_seen_through_its_members() -> None:
    """The group is seen when a member is, and lists the seen members."""
    simbad, skies = _quintet_field()
    detections = _background(60, 2) + _detections_in(_wcs(), skies["NGC 7318"], 1.5, 4, 3)

    search = _search(simbad, dropped_detections=_dropped(detections))

    group = next(result for result in search.results if result.kind == "group")
    assert group.name == "HCG 92"
    assert group.method == "members"
    assert group.seen is True
    assert group.members == ["NGC 7318"]

    nothing = _search(simbad, dropped_detections=_dropped(_background(60, 2)))
    assert [result.seen for result in nothing.results if result.kind == "group"] == [False]


def test_one_chance_detection_does_not_make_a_small_object_seen() -> None:
    """A single extended detection in an outline is what chance predicts."""
    simbad, skies = _quintet_field()
    detections = _background(60, 4) + _detections_in(_wcs(), skies["NGC 7320"], 2.0, 1, 5)

    search = _search(simbad, dropped_detections=_dropped(detections))

    assert "NGC 7320" not in {result.name for result in search.seen_objects}


def test_a_color_stack_uses_the_unmatched_kept_detections_only() -> None:
    """With no dropped list, unmatched kept detections still count."""
    simbad, skies = _quintet_field()
    unmatched = _background(50, 6) + _detections_in(_wcs(), skies["NGC 7319"], 1.4, 4, 7)

    search = _search(simbad, dropped_detections=None, unmatched_detections=unmatched)

    assert [result.name for result in search.seen_objects if result.kind != "group"] == ["NGC 7319"]
    assert search.flags["dropped_list_available"] is False
    assert search.flags["unmatched_kept_detections"] == len(unmatched)
    assert search.flags["dropped_fraction"] == pytest.approx(0.0)


def test_a_high_dropped_fraction_is_flagged() -> None:
    """A field where most detections were dropped as extended is flagged."""
    simbad, _ = _quintet_field()

    high = _search(simbad, dropped_detections=_dropped(_background(80, 8)), kept_detection_count=20)
    low = _search(simbad, dropped_detections=_dropped(_background(20, 8)), kept_detection_count=1000)

    assert high.flags["dropped_fraction_high"] is True
    assert high.flags["dropped_fraction"] == pytest.approx(0.8)
    assert low.flags["dropped_fraction_high"] is False


def _large_galaxy_field() -> tuple[_FakeSimbad, tuple[float, float]]:
    """Build a field with one large galaxy at the center.

    Returns
    -------
    simbad : `_FakeSimbad`
        The fake driver, with a 20 by 8 arcminute galaxy.
    sky : `tuple` [`float`, `float`]
        The galaxy's center.
    """
    sky = _offset(0.0, 0.0)
    rows = [_row("M  31", "G", sky, 20.0, 8.0, 40.0, 1)]
    return _FakeSimbad(rows, {1: "M  31"}), sky


def _sky_image(*, glow: float, seed: int) -> np.ndarray:
    """Make a noisy sky, with an elliptical glow where the large galaxy is.

    Parameters
    ----------
    glow : `float`
        The glow's peak above the sky; 0 for none.
    seed : `int`
        The random seed.

    Returns
    -------
    data : `numpy.ndarray`
        The 600 by 600 image, noise sigma 1.
    """
    rng = np.random.default_rng(seed)
    data = rng.normal(100.0, 1.0, (FRAME_SIZE, FRAME_SIZE))
    ellipse = catalog_ellipse_in_pixels(*_offset(0.0, 0.0), 20.0, 8.0, 40.0, _wcs())
    rows, columns = np.mgrid[0:FRAME_SIZE, 0:FRAME_SIZE]
    angle = np.radians(ellipse.angle_deg)
    along = (columns + 1 - ellipse.x) * np.cos(angle) + (rows + 1 - ellipse.y) * np.sin(angle)
    across = -(columns + 1 - ellipse.x) * np.sin(angle) + (rows + 1 - ellipse.y) * np.cos(angle)
    radius_squared = (along / (0.5 * ellipse.major_axis_px)) ** 2 + (
        across / (0.5 * ellipse.minor_axis_px)
    ) ** 2
    return data + glow * np.exp(-radius_squared)


def test_a_large_galaxy_is_seen_by_its_light_not_by_its_detections() -> None:
    """Many chance detections in a big outline use the brightness method."""
    simbad, sky = _large_galaxy_field()
    chance = _background(150, 9) + _detections_in(_wcs(), sky, 20.0, 25, 10)
    calls: list[int] = []

    def load_image() -> np.ndarray:
        """Give the glowing image, noting the call.

        Returns
        -------
        data : `numpy.ndarray`
            The image.
        """
        calls.append(1)
        return _sky_image(glow=2.0, seed=11)

    search = _search(simbad, dropped_detections=_dropped(chance), load_image=load_image)

    result = search.results[0]
    assert result.method == "brightness"
    assert result.seen is True
    assert result.numbers["small"] is False
    assert result.numbers["brightness"]["measurable"] is True
    assert result.numbers["brightness"]["sigma"] > 20.0
    # The count is recorded too, but it does not count for a large object.
    assert result.numbers["count"]["count"] >= 25
    assert len(calls) == 1


def test_a_large_faint_ellipse_with_detections_but_no_light_is_not_seen() -> None:
    """The same detections with a flat sky do not make the object seen."""
    simbad, sky = _large_galaxy_field()
    chance = _background(150, 9) + _detections_in(_wcs(), sky, 20.0, 25, 10)

    search = _search(
        simbad, dropped_detections=_dropped(chance), load_image=lambda: _sky_image(glow=0.0, seed=12)
    )

    result = search.results[0]
    assert result.method == "none"
    assert result.seen is False
    assert abs(result.numbers["brightness"]["sigma"]) < 5.0
    assert search.seen_objects == []


def test_masked_matched_stars_do_not_make_a_faint_object_seen() -> None:
    """A matched star inside a flat outline, off its core, is masked out."""
    simbad, sky = _large_galaxy_field()
    ellipse = catalog_ellipse_in_pixels(*sky, 20.0, 8.0, 40.0, _wcs())
    data = _sky_image(glow=0.0, seed=13)
    # Three quarters of the way out along the major axis: off the core.
    reach = 0.375 * ellipse.major_axis_px
    star_x = ellipse.x + reach * np.cos(np.radians(ellipse.angle_deg))
    star_y = ellipse.y + reach * np.sin(np.radians(ellipse.angle_deg))
    column, row = round(star_x) - 1, round(star_y) - 1
    data[row - 3 : row + 4, column - 3 : column + 4] += 3000.0

    unmasked = _search(simbad, load_image=lambda: data)
    masked = _search(simbad, load_image=lambda: data, matched_stars=[(star_x, star_y)])

    assert unmasked.results[0].seen is True
    assert masked.results[0].seen is False
    assert masked.results[0].numbers["brightness"]["core_stars_unmasked"] == 0


def _compact_galaxy_field() -> tuple[_FakeSimbad, PixelEllipse, np.ndarray]:
    """Build a field with one small, bright, compact galaxy.

    Returns
    -------
    simbad : `_FakeSimbad`
        The fake driver, with a 0.8 by 0.5 arcminute galaxy.
    ellipse : `PixelEllipse`
        Its outline in pixels (8 by 5 pixels at 6 arcseconds per pixel).
    data : `numpy.ndarray`
        A noisy sky (sigma 1) with the galaxy's light: a peak of 30 falling
        off over the outline.
    """
    sky = _offset(5.0, -5.0)
    simbad = _FakeSimbad([_row("NGC  7317", "G", sky, 0.8, 0.5, 30.0, 1)], {1: "NGC  7317"})
    ellipse = catalog_ellipse_in_pixels(*sky, 0.8, 0.5, 30.0, _wcs())
    data = np.random.default_rng(21).normal(100.0, 1.0, (FRAME_SIZE, FRAME_SIZE))
    rows, columns = np.mgrid[0:FRAME_SIZE, 0:FRAME_SIZE]
    radius_squared = ((columns + 1 - ellipse.x) ** 2 + (rows + 1 - ellipse.y) ** 2) / 4.0
    return simbad, ellipse, data + 30.0 * np.exp(-radius_squared)


def test_a_compact_bright_galaxy_with_one_detection_is_seen_by_its_light() -> None:
    """One extended detection fails the count; the light passes.

    Gaia lists the galaxy's core as a star, so a matched star sits on the
    center. It is not masked (it is the galaxy), while a matched star off the
    galaxy still is.
    """
    simbad, ellipse, data = _compact_galaxy_field()
    chance = [*_background(150, 22), (ellipse.x + 0.5, ellipse.y - 0.5)]
    far_star = (ellipse.x + 60.0, ellipse.y + 60.0)

    search = _search(
        simbad,
        dropped_detections=_dropped(chance),
        matched_stars=[(ellipse.x, ellipse.y), far_star],
        load_image=lambda: data,
    )

    result = search.results[0]
    assert result.numbers["small"] is True
    assert result.numbers["count"]["count"] == 1
    assert result.numbers["count"]["passed"] is False
    assert result.numbers["brightness"]["core_stars_unmasked"] == 1
    assert result.numbers["brightness"]["sigma"] >= 5.0
    assert result.method == "brightness"
    assert result.seen is True


def test_a_small_object_passing_both_tests_says_both() -> None:
    """A bright compact galaxy with extra detections is seen by both."""
    simbad, ellipse, data = _compact_galaxy_field()
    detections = _background(60, 23) + [
        (ellipse.x + dx, ellipse.y + dy) for dx, dy in ((0, 0), (1, 0), (0, 1))
    ]

    search = _search(simbad, dropped_detections=_dropped(detections), load_image=lambda: data)

    assert search.results[0].method == "both"
    assert search.results[0].seen is True


def test_an_object_that_fills_the_frame_is_seen_as_filling_it() -> None:
    """An outline over the frame's center and larger than the frame is seen."""
    sky = _offset(0.0, 0.0)
    simbad = _FakeSimbad([_row("M  31", "G", sky, 150.0, 60.0, 40.0, 1)], {1: "M  31"})

    search = _search(simbad, load_image=lambda: _sky_image(glow=2.0, seed=14))

    result = search.results[0]
    assert result.method == METHOD_FILLS_FRAME == "fills the frame"
    assert result.numbers["brightness"]["measurable"] is False
    assert result.numbers["brightness"]["reason"]
    assert result.numbers["brightness"]["fills_frame"] is True
    assert result.seen is True
    assert search.seen_objects == [result]


def test_a_large_object_that_only_partly_overlaps_the_frame_is_not_filling_it() -> None:
    """A long outline beside the frame's center does not fill the frame."""
    sky = _offset(25.0, 0.0)
    simbad = _FakeSimbad([_row("NGC 1", "G", sky, 150.0, 20.0, 0.0, 1)], {1: "NGC 1"})

    search = _search(simbad, load_image=lambda: np.full((FRAME_SIZE, FRAME_SIZE), 100.0))

    result = search.results[0]
    assert result.method != METHOD_FILLS_FRAME
    assert result.numbers["brightness"]["fills_frame"] is False
    assert result.seen is False


def test_an_outline_larger_than_the_frame_in_one_direction_does_not_fill_it() -> None:
    """An outline must exceed the frame both ways and cover its center."""
    assert field_objects._fills_frame(PixelEllipse(300.5, 300.5, 1500.0, 200.0, 0.0), (600, 600)) is False
    assert field_objects._fills_frame(PixelEllipse(300.5, 300.5, 1500.0, 900.0, 0.0), (600, 600)) is True
    assert field_objects._fills_frame(PixelEllipse(1200.0, 300.5, 1500.0, 900.0, 0.0), (600, 600)) is False


def test_the_image_is_loaded_once_for_every_object() -> None:
    """Every object gets the brightness test, from one read of the pixels."""
    simbad, _ = _quintet_field()
    calls: list[int] = []

    def load_image() -> np.ndarray:
        """Give a flat image, noting the call.

        Returns
        -------
        data : `numpy.ndarray`
            The image.
        """
        calls.append(1)
        return np.zeros((FRAME_SIZE, FRAME_SIZE))

    search = _search(simbad, load_image=load_image)

    assert len(calls) == 1
    assert all("brightness" in result.numbers for result in search.results if result.kind != "group")


def test_simbad_unreachable_gives_no_objects_and_no_exception() -> None:
    """A SIMBAD failure is a status, and the search is not finished."""
    search = _search(_FakeSimbad([], {}, fail=True))

    assert search.status == "unreachable"
    assert search.results == []
    assert search.finished is False


def _install_openngc(*lines: str) -> None:
    """Put an OpenNGC file in the test's catalogs folder.

    Parameters
    ----------
    *lines : `str`
        The data rows of the file.
    """
    path = Path(catalog_cache_directory()) / openngc_objects.OPENNGC_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([OPENNGC_HEADER, *lines]) + "\n", encoding="utf-8")


def test_openngc_objects_are_tested_when_simbad_is_unreachable() -> None:
    """The result is measured, names OpenNGC as the source and notes SIMBAD."""
    _install_openngc(
        openngc_row(
            Name="NGC7331",
            Type="G",
            RA="22:36:00.00",
            Dec="+34:00:00.0",
            MajAx="10.0",
            MinAx="4.0",
            PosAng="80",
            V_Mag="10.4",
        )
    )
    search = _search(
        _FakeSimbad([], {}, fail=True), load_image=lambda: np.full((FRAME_SIZE, FRAME_SIZE), 5.0)
    )

    assert search.status == "measured" and search.finished
    assert search.flags["simbad_reached"] is False
    assert [(result.name, result.source) for result in search.results] == [("NGC 7331", "OpenNGC")]
    assert search.results[0].to_record()["source"] == "OpenNGC"


def test_a_group_from_openngc_is_not_seen_without_simbad_members() -> None:
    """A group needs SIMBAD's members, so the search is not finished."""
    _install_openngc(
        openngc_row(
            Name="NGC7317",
            Type="GGroup",
            RA="22:36:00.00",
            Dec="+34:00:00.0",
            MajAx="4.0",
            Common_names="Stephan's Quintet",
        )
    )
    search = _search(_FakeSimbad([], {}, fail=True))

    assert search.status == "members_unreachable" and not search.finished
    assert [result.seen for result in search.results] == [False]


def test_simbad_objects_record_their_source() -> None:
    """Objects from SIMBAD say so, and an old label file reads as SIMBAD."""
    simbad, _ = _quintet_field()
    search = _search(simbad)
    assert {result.source for result in search.results} == {"SIMBAD"}
    old_record = {key: value for key, value in search.results[0].to_record().items() if key != "source"}
    assert stack_labels.FieldObject.model_validate(old_record).source == "SIMBAD"


def test_a_spectral_stack_is_skipped_without_asking_simbad() -> None:
    """A grating stack is not searched; that is a finished search."""
    simbad, _ = _quintet_field()

    search = _search(simbad, is_spectrum=True)

    assert search.status == "skipped_spectrum"
    assert search.finished is True
    assert search.results == []
    assert simbad.questions == 0


@pytest.mark.parametrize("mirrored", [False, True])
def test_the_outline_follows_the_plate_solution_including_a_mirror(mirrored: bool) -> None:
    """A mirrored picture turns the angle the other way; inside agrees."""
    wcs = _wcs(mirrored=mirrored)
    sky = SkyCoord(ra=CENTER_RA * u.deg, dec=CENTER_DEC * u.deg)
    major, minor, position_angle = 10.0, 4.0, 30.0

    ellipse = catalog_ellipse_in_pixels(CENTER_RA, CENTER_DEC, major, minor, position_angle, wcs)

    # North is +y in both pictures; east is -x normally and +x when mirrored.
    assert ellipse.angle_deg == pytest.approx(60.0 if mirrored else 120.0, abs=0.1)
    assert ellipse.major_axis_px == pytest.approx(major * 60.0 / PIXEL_SCALE_ARCSEC, rel=1e-3)
    assert ellipse.minor_axis_px == pytest.approx(minor * 60.0 / PIXEL_SCALE_ARCSEC, rel=1e-3)
    assert (ellipse.x, ellipse.y) == pytest.approx((FRAME_SIZE / 2 + 0.5,) * 2, abs=0.01)

    def inside(angle: float, arcmin: float) -> bool:
        """Say whether the point at a sky angle and distance is inside.

        Returns
        -------
        inside : `bool`
            The inside test at that point.
        """
        point = sky.directional_offset_by(angle * u.deg, arcmin * u.arcmin)
        column, row = (float(value) for value in wcs.world_to_pixel_values(point.ra.deg, point.dec.deg))
        return bool(points_inside_ellipse(ellipse, np.array([column + 1.0]), np.array([row + 1.0]))[0])

    assert inside(position_angle, 0.9 * major / 2)
    assert not inside(position_angle, 1.1 * major / 2)
    assert inside(position_angle + 90.0, 0.9 * minor / 2)
    assert not inside(position_angle + 90.0, 1.1 * minor / 2)
    # Along the minor axis, the major axis's reach is far outside.
    assert not inside(position_angle + 90.0, 0.9 * major / 2)


def test_a_missing_shape_assumes_a_circle_and_says_so() -> None:
    """With no minor axis or angle the outline is a circle."""
    ellipse = catalog_ellipse_in_pixels(CENTER_RA, CENTER_DEC, 2.0, None, 45.0, _wcs())
    simbad = _FakeSimbad([_row("NGC  1", "G", _offset(0.0, 0.0), 2.0, None, None, 1)], {1: "NGC  1"})
    result = _search(simbad).results[0]

    assert ellipse.major_axis_px == pytest.approx(ellipse.minor_axis_px)
    assert result.shape_assumed is True
    assert result.minor_axis_arcmin == pytest.approx(result.major_axis_arcmin)
    assert result.major_axis_arcmin == pytest.approx(2.0)


def test_the_count_test_uses_the_whole_frame_when_the_ring_is_sparse() -> None:
    """A ring with too few detections falls back to the frame's density."""
    ellipse = PixelEllipse(300.0, 300.0, 20.0, 10.0, 0.0)
    x = np.array([300.0, 301.0, 299.0, 50.0, 500.0])
    y = np.array([300.0, 300.0, 301.0, 50.0, 500.0])

    result = count_test(ellipse, x, y, (FRAME_SIZE, FRAME_SIZE))

    assert result.density_source == "frame"
    assert result.count == 3
    assert result.expected == pytest.approx(5 / FRAME_SIZE**2 * np.pi * 10.0 * 5.0, rel=0.02)
    assert result.seen is True


def test_the_brightness_test_measures_the_part_of_an_outline_inside_the_frame() -> None:
    """An object across the frame edge is measured on its pixels."""
    data = np.random.default_rng(15).normal(100.0, 1.0, (FRAME_SIZE, FRAME_SIZE))
    ellipse = PixelEllipse(1.0, 300.0, 120.0, 60.0, 0.0)
    rows, columns = np.mgrid[0:FRAME_SIZE, 0:FRAME_SIZE]
    data += 3.0 * (((columns + 1 - 1.0) / 60.0) ** 2 + ((rows + 1 - 300.0) / 30.0) ** 2 <= 1.0)

    result = brightness_test(data, ellipse, np.array([]), np.array([]))

    assert result.measurable is True
    assert result.seen is True
    assert result.excess == pytest.approx(3.0, abs=0.3)


def _stack_with_labels(tmp_path: Path) -> str:
    """Write a small plate-solved stack.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The folder.

    Returns
    -------
    path : `str`
        The stack's path.
    """
    header = _wcs().to_header()
    header["STACKCNT"] = 5
    header["PLTSOLVD"] = True
    path = tmp_path / "target_stacked.fits"
    fits.PrimaryHDU(data=np.zeros((20, 20), dtype=np.float32), header=header).writeto(path)
    return str(path)


def _identification(path: str) -> StackIdentification:
    """Build a small complete identification.

    Returns
    -------
    identification : `StackIdentification`
        One matched star; SIMBAD answered; no tile missing.
    """
    return StackIdentification(
        path=path,
        width=20,
        height=20,
        solution_reused=True,
        stars=[
            NamedDetection(
                id="s1",
                name="Name 1",
                kind="matched",
                x=5.0,
                y=6.0,
                ra_deg=1.0,
                dec_deg=2.0,
                library_id="Gaia DR3 1",
            )
        ],
        matched_count=1,
        unmatched_count=0,
        catalog_only_count=0,
        gaia_depth=19.0,
        catalog_only_limit=18.0,
        gaia_tiles_missing=0,
        simbad_used=True,
    )


def test_labels_version_two_keeps_the_seen_objects_and_the_entry_reads_them(tmp_path: Path) -> None:
    """The file holds the seen objects; `field_objects` reads them."""
    simbad, skies = _quintet_field()
    detections = _background(60, 16) + _detections_in(_wcs(), skies["NGC 7318"], 1.5, 4, 17)
    search = _search(simbad, dropped_detections=_dropped(detections))
    stack = _stack_with_labels(tmp_path)

    stack_identification._save_labels(stack, _identification(stack), search)

    record = json.loads(Path(stack_labels.labels_path_for(stack)).read_text())
    assert record["version"] == stack_labels.LABELS_FILE_VERSION == 2
    assert record["complete"] is True
    assert record["object_search"]["status"] == "measured"
    assert "astrometry.field_object_chance_probability" in record["object_search"]["parameters"]
    assert sorted([entry["name"] for entry in record["objects"]]) == ["HCG 92", "NGC 7318"]
    assert stack_identification.labels_are_current(stack) is True

    target = Target(id="Test")
    target.stacks = [StackConfigurationResult(configurationKey="A@300mm", stackedImage=stack)]
    entry = target.stacks[0]
    objects = {item.name: item for item in entry.field_objects}
    assert set(objects) == {"NGC 7318", "HCG 92"}
    assert objects["NGC 7318"].kind == "galaxy"
    assert objects["HCG 92"].members == ["NGC 7318"]
    assert objects["NGC 7318"].major_axis_px > objects["NGC 7318"].minor_axis_px > 0.0
    assert "field_objects" not in entry.__dict__
    assert [star.name for star in entry.field_stars] == ["Name 1"]


def test_an_unfinished_search_leaves_the_labels_not_current(tmp_path: Path) -> None:
    """SIMBAD not answering for the objects leaves the file incomplete."""
    stack = _stack_with_labels(tmp_path)
    search = _search(_FakeSimbad([], {}, fail=True))

    stack_identification._save_labels(stack, _identification(stack), search)

    record = json.loads(Path(stack_labels.labels_path_for(stack)).read_text())
    assert record["complete"] is False
    assert record["objects"] == []
    assert record["object_search"]["status"] == "unreachable"
    assert stack_identification.labels_are_current(stack) is False


def test_a_version_one_file_reads_without_objects_and_is_not_current(tmp_path: Path) -> None:
    """A version 1 file gives its stars, no objects, and is not current."""
    stack = _stack_with_labels(tmp_path)
    stack_identification._save_labels(stack, _identification(stack))
    path = Path(stack_labels.labels_path_for(stack))
    record = json.loads(path.read_text())
    record["version"] = 1
    del record["objects"]
    path.write_text(json.dumps(record))

    assert [star.name for star in stack_labels.read_field_stars(stack)] == ["Name 1"]
    assert stack_labels.read_field_objects(stack) == []
    assert stack_identification.labels_are_current(stack) is False


def _gradient_image(*, glow: float, seed: int, slope: float) -> np.ndarray:
    """Make a noisy sky with a strong straight-line gradient and a round glow.

    Parameters
    ----------
    glow : `float`
        The glow's peak above the sky at the frame's center; 0 for none.
    seed : `int`
        The random seed.
    slope : `float`
        The sky's rise per pixel across the frame, along x.

    Returns
    -------
    data : `numpy.ndarray`
        The 600 by 600 image, noise sigma 1.
    """
    rng = np.random.default_rng(seed)
    rows, columns = np.mgrid[0:FRAME_SIZE, 0:FRAME_SIZE]
    data = rng.normal(100.0, 1.0, (FRAME_SIZE, FRAME_SIZE)) + slope * columns
    radius_squared = ((columns + 1 - 300.5) ** 2 + (rows + 1 - 300.5) ** 2) / 30.0**2
    return data + glow * np.exp(-radius_squared)


def test_a_sky_gradient_does_not_inflate_the_noise_and_an_empty_aperture_is_not_seen() -> None:
    """The ring takes the gradient out of the object and of each empty one."""
    ellipse = PixelEllipse(300.5, 300.5, 60.0, 40.0, 30.0)
    star_x = star_y = np.array([])

    flat = brightness_test(_gradient_image(glow=0.6, seed=21, slope=0.0), ellipse, star_x, star_y)
    sloped = brightness_test(_gradient_image(glow=0.6, seed=21, slope=0.02), ellipse, star_x, star_y)

    # A rise of 12 across the frame is 12 times the pixel noise; the scatter of
    # the raw empty means (the old noise) would be over 3, 100 times the
    # aperture noise, and would hide the glow.
    assert sloped.measurable is True
    assert sloped.noise < 2.0 * flat.noise
    assert sloped.sigma > 5.0
    assert sloped.seen is True

    empty_data = _gradient_image(glow=0.0, seed=22, slope=0.02)
    mask = np.zeros(empty_data.shape, dtype=bool)
    excesses = field_objects._empty_aperture_excesses(empty_data, ellipse, mask, np.random.default_rng(3))
    assert excesses is not None
    assert len(excesses) >= 10
    assert np.max(excesses) < 5.0 * sloped.noise
    assert not brightness_test(empty_data, ellipse, star_x, star_y).seen


def test_a_flat_frame_noise_is_the_ring_corrected_pixel_noise() -> None:
    """On a flat sky the noise is the pixel noise over the area."""
    ellipse = PixelEllipse(300.5, 300.5, 60.0, 40.0, 30.0)

    result = brightness_test(
        _gradient_image(glow=0.0, seed=23, slope=0.0), ellipse, np.array([]), np.array([])
    )

    area = np.pi * 30.0 * 20.0
    # Pixel noise 1: the aperture mean has 1/sqrt(area); the ring median adds
    # about 1.25**2 / 1.8 of the aperture's variance, so about 1.37 times more.
    assert 0.7 / np.sqrt(area) < result.noise < 2.0 / np.sqrt(area)
    assert result.seen is False
    assert result.empty_apertures >= 10
