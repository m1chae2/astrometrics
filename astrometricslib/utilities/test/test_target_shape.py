"""Purpose: Tests for the true shape of a target on the sky.

Description: Checks which catalog each kind of object takes its shape from,
that the three values are never mixed, and that the outline drawn on a stack
points the right way on a rotated and on a mirrored picture. The catalog files
are small ones made for the test, so nothing is downloaded.
"""

import math
import sqlite3
from pathlib import Path

import pytest
from astropy.coordinates import Angle, SkyCoord
from astropy.wcs import WCS

from astrometricslib._internal.drivers.local_catalogs import openngc_objects, stellarium_objects
from astrometricslib._internal.drivers.target_shape_fill import fill_target_shapes
from astrometricslib.models.target import Target
from astrometricslib.utilities.stack_labels import FieldObject
from astrometricslib.utilities.target_shape import TargetShape, fill_target_shape, target_shape

OPENNGC_ROWS = """Name;Type;RA;Dec;Const;MajAx;MinAx;PosAng;M
NGC5194;G;13:29:52.71;+47:11:42.6;CVn;13.71;11.67;163;051
NGC4449;G;12:28:11.10;+44:05:37.1;CVn;4.69;;;
NGC3079;G;10:01:57.80;+55:40:47.2;UMa;8.00;1.50;90;
NGC7000;HII;20:59:17.14;+44:31:43.6;Cyg;120.00;30.00;;
NGC6853;PN;19:59:36.38;+22:43:15.7;Vul;6.70;;;027
"""


def stellarium_row(object_type: str, major: str, minor: str, angle: str, ngc: str, messier: str = "0") -> str:
    """Write one row of Stellarium's file.

    Returns
    -------
    row : `str`
        The tab-separated row, up to the Messier number.
    """
    cells = ["1", "0", "0", "9", "9", object_type, "", major, minor, angle, "0", "0", "0", "0", "0", "0"]
    return "\t".join([*cells, ngc, "0", messier])


STELLARIUM_TEXT = "\n".join([
    *stellarium_objects.HEADER_LINES,
    stellarium_row("PN", "8", "5.6", "95", "6853", "27"),
    stellarium_row("HII", "120", "100", "0", "7000"),
    stellarium_row("GC", "20", "7.91", "150", "6205", "13"),
    stellarium_row("Gx", "11.2", "8.4", "57", "5194", "51"),
    stellarium_row("SNR", "8", "4", "90", "1952", "1"),
    stellarium_row("PN", "3", "2", "-1", "7009"),
    stellarium_row("PN", "2", "3", "40", "7662"),
    stellarium_row("HII", "20", "10", "30", "6888"),
    "a broken row",
])


@pytest.fixture
def catalogs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put small catalog files in the catalogs folder.

    Returns
    -------
    folder : `pathlib.Path`
        The catalogs folder.
    """
    for module, relative_path, text in (
        (openngc_objects, openngc_objects.OPENNGC_RELATIVE_PATH, OPENNGC_ROWS),
        (stellarium_objects, stellarium_objects.STELLARIUM_RELATIVE_PATH, STELLARIUM_TEXT),
    ):
        path = tmp_path / relative_path
        path.parent.mkdir()
        path.write_text(text, encoding="utf-8")
        monkeypatch.setattr(module, "catalog_cache_directory", lambda: tmp_path)
    return tmp_path


def _target(target_id: str, object_type: str) -> Target:
    """Build a target with a type and a SIMBAD length of 9 arcminutes.

    Returns
    -------
    target : `Target`
        The target.
    """
    return Target(id=target_id, catalog={"object_type": object_type, "major_axis": Angle(9.0, "arcmin")})


@pytest.mark.parametrize(
    ("target_id", "object_type", "expected"),
    [
        ("M 51", "Sy2", (13.71, 11.67, 163.0)),  # A galaxy: OpenNGC, not Stellarium.
        ("NGC 4449", "G", None),  # OpenNGC has no width.
        ("M 27", "PN", (8.0, 5.6, 95.0)),  # A nebula: Stellarium, not OpenNGC.
        ("NGC 7000", "Cl*", None),  # A nebula with an unknown angle.
        ("M 1", "SNR", None),  # Stellarium writes 90 for an unknown angle.
        ("NGC 7009", "PN", None),  # And -1.
        ("NGC 7662", "PN", None),  # The width is larger than the length.
        ("NGC 3079", "G", (8.0, 1.5, 90.0)),  # In OpenNGC 90 is a real angle.
        ("M 13", "GlC", None),  # A cluster is a circle, whatever a file says.
        ("Vega", "dS*", None),
    ],
)
@pytest.mark.usefixtures("catalogs")
def test_each_kind_takes_all_three_values_from_its_own_catalog(
    target_id: str, object_type: str, expected: tuple[float, float, float] | None
) -> None:
    """Galaxies use OpenNGC, nebulae Stellarium, and the rest are circles."""
    shape = _target(target_id, object_type)._shape
    found = shape and (shape.major_axis_arcmin, shape.minor_axis_arcmin, shape.position_angle_deg)
    assert found == expected


@pytest.mark.usefixtures("catalogs")
def test_filling_keeps_the_stored_length() -> None:
    """The width and the angle are stored; spectroscopy's length stays."""
    target = _target("M 51", "Sy2")
    assert fill_target_shape(target)
    assert target.catalog is not None
    assert target.catalog.major_axis.arcmin == pytest.approx(9.0)
    assert target.catalog.minor_axis.arcmin == pytest.approx(11.67)
    assert target.catalog.position_angle.deg == pytest.approx(163.0)
    assert not fill_target_shape(Target(id="M 51"))


def test_missing_files_mean_a_circle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the catalog files there is no shape and no error."""
    monkeypatch.setattr(openngc_objects, "catalog_cache_directory", lambda: tmp_path)
    monkeypatch.setattr(stellarium_objects, "catalog_cache_directory", lambda: tmp_path)
    assert target_shape(_target("M 27", "PN")) is None
    assert target_shape(_target("M 51", "G")) is None


@pytest.mark.usefixtures("catalogs")
def test_the_migration_call_fills_only_the_two_columns() -> None:
    """Existing targets get their shape, and a second call changes nothing."""
    connection = sqlite3.connect(":memory:")
    connection.execute(
        "CREATE TABLE targets (id TEXT, simbad_object_type TEXT, major_axis_arcmin REAL, "
        "minor_axis_arcmin REAL, position_angle_deg REAL)"
    )
    connection.executemany(
        "INSERT INTO targets (id, simbad_object_type, major_axis_arcmin) VALUES (?, ?, ?)",
        [("M 27", "PN", 6.7), ("M 13", "GlC", 33.0), ("Jupiter", None, None)],
    )
    for _ in range(2):
        assert fill_target_shapes(connection) == 1
        assert connection.execute("SELECT * FROM targets").fetchall() == [
            ("M 27", "PN", 6.7, 5.6, 95.0),
            ("M 13", "GlC", 33.0, None, None),
            ("Jupiter", None, None, None, None),
        ]


def _wcs(turn_deg: float, mirrored: bool) -> WCS:
    """Build a plate solution of 2 arcseconds per pixel.

    Parameters
    ----------
    turn_deg : `float`
        How far the picture is turned.
    mirrored : `bool`
        True when east is to the right of north and not to the left.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        The solution of a picture of 1000 by 800 pixels.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [150.0, 40.0]
    wcs.wcs.crpix = [500.0, 400.0]
    scale, turn = 2.0 / 3600.0, math.radians(turn_deg)
    east = scale if mirrored else -scale
    wcs.wcs.cd = [
        [east * math.cos(turn), -east * math.sin(turn)],
        [scale * math.sin(turn), scale * math.cos(turn)],
    ]
    wcs.pixel_shape = (1000, 800)
    return wcs


SHAPE = TargetShape("M 27", "nebula", SkyCoord(150.0, 40.0, unit="deg"), 8.0, 4.0, 30.0)


@pytest.mark.parametrize("mirrored", [False, True])
@pytest.mark.parametrize("turn_deg", [0.0, 25.0, 170.0])
def test_the_outline_points_from_north_toward_east(turn_deg: float, mirrored: bool) -> None:
    """The long axis in pixels leads to the catalog's angle on the sky."""
    wcs = _wcs(turn_deg, mirrored)
    (drawn,) = SHAPE.draw_on([], wcs)
    assert (drawn.x, drawn.y) == (pytest.approx(500.0), pytest.approx(400.0))
    assert (drawn.major_axis_px, drawn.minor_axis_px) == (
        pytest.approx(240.0, rel=1e-3),
        pytest.approx(120.0, rel=1e-3),
    )
    angle = math.radians(drawn.angle_deg)
    end = wcs.pixel_to_world(drawn.x - 1 + 50 * math.cos(angle), drawn.y - 1 + 50 * math.sin(angle))
    assert SkyCoord(150.0, 40.0, unit="deg").position_angle(end).deg % 180.0 == pytest.approx(30.0, abs=0.1)


def test_an_upright_picture_has_east_on_the_left() -> None:
    """With north up, 30 degrees toward east leans to the left."""
    (drawn,) = SHAPE.draw_on([], _wcs(0.0, False))
    assert drawn.angle_deg == pytest.approx(120.0, abs=0.1)


def test_only_the_targets_own_object_is_redrawn() -> None:
    """Astrometry's center and the other objects stay as they are."""
    seen = FieldObject(
        name="Dumbbell Nebula", simbad_id="M  27", category="nebula", x=480.0, y=410.0,
        major_axis_px=200.0, minor_axis_px=200.0, angle_deg=0.0, ra_deg=150.0, dec_deg=40.0,
        major_axis_arcmin=6.7, minor_axis_arcmin=6.7, shape_assumed=True,
    )  # fmt: skip
    other = seen.model_copy(update={"name": "NGC 1", "simbad_id": "NGC 1"})
    first, second = SHAPE.draw_on([other, seen], _wcs(0.0, False))
    assert first == other
    assert (second.x, second.y, second.name) == (480.0, 410.0, "Dumbbell Nebula")
    assert (second.major_axis_arcmin, second.minor_axis_arcmin, second.shape_assumed) == (8.0, 4.0, False)
    assert SHAPE.draw_on([seen], None) == [seen]


def test_a_target_off_the_stack_is_not_added() -> None:
    """A target the picture does not hold gets no outline."""
    far = TargetShape("M 27", "nebula", SkyCoord(160.0, 40.0, unit="deg"), 8.0, 4.0, 30.0)
    assert far.draw_on([], _wcs(0.0, False)) == []
    assert TargetShape("M 27", "nebula", None, 8.0, 4.0, 30.0).draw_on([], _wcs(0.0, False)) == []
