"""Purpose: Test a mount that reports a declination past the pole.

Description: A parked mount does once a sync has moved its zero: a
declination of 90.47 is 89.53 on the other side, 12 hours of right
ascension on. The screens show that place. The motion checks keep the reported
one, which says how the axes stand. A value that is not a number gives no
position at all.
"""

import math
from pathlib import Path
from types import SimpleNamespace

import pytest
from astropy.time import Time

from astrometricslib import AppConfiguration
from wayfindinglib.drivers.indi.coordinate_utils import equatorial_place
from wayfindinglib.drivers.indi.property_readings import _read_property
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi
from wayfindinglib.drivers.indi.test import motion_gate_support as support
from wayfindinglib.observatory.control import hardware_operations

PLACES = [
    ((5.0, 90.47), (17.0, 89.53)),
    ((20.0, -90.2), (8.0, -89.8)),
    ((5.0, 40.0), (5.0, 40.0)),
    ((5.0, math.nan), None),
    ((math.nan, 40.0), None),
]


class _Coordinates(list):
    """The mount's coordinates, as the INDI library hands them on."""

    def __init__(self, ra_hours: float, dec_deg: float) -> None:
        super().__init__(_element(name, value) for name, value in (("RA", ra_hours), ("DEC", dec_deg)))
        self.getName = lambda: "EQUATORIAL_EOD_COORD"
        self.getState = lambda: PyIndi.IPS_OK


def _element(name: str, value: float) -> SimpleNamespace:
    """Make one element of a number property.

    Returns
    -------
    element : `types.SimpleNamespace`
        With the calls the reading makes.
    """
    return SimpleNamespace(getName=lambda: name, getValue=lambda: value, getMax=lambda: 360.0)


@pytest.mark.parametrize(("reported", "place"), PLACES)
def test_a_report_is_read_as_a_place_on_the_sky(
    reported: tuple[float, float], place: tuple[float, float] | None
) -> None:
    """The motion checks get what the mount reported."""
    found = equatorial_place(*reported)
    values = _read_property(_Coordinates(*reported)).values

    if place is None:
        assert found is None and "RA" not in values and "DEC" not in values
    else:
        assert found == pytest.approx(place)
        assert (values["RA"], values["DEC"]) == reported


@pytest.mark.parametrize(("reported", "place"), PLACES)
def test_the_gate_places_the_mount_or_says_it_cannot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reported: tuple, place: tuple | None
) -> None:
    """The watch asks the gate for the same position."""
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    config = AppConfiguration()
    config.update_config({
        "Observatory.Location": {
            "latitude": str(support.LATITUDE),
            "longitude": str(support.LONGITUDE),
            "elevation": "1500",
        }
    })
    mount = support.MadeUpMount(config)
    mount.readings.store(support.MOUNT, "EQUATORIAL_EOD_COORD", _read_property(_Coordinates(*reported)))

    position = mount.gate.last_known_position(support.MOUNT)

    if place is None:
        assert position is None
    else:
        assert position.dec_deg == pytest.approx(reported[1])
        mount.readings.store(support.MOUNT, "EQUATORIAL_EOD_COORD", _read_property(_Coordinates(*place)))
        assert position.altitude_deg == pytest.approx(
            mount.gate.last_known_position(support.MOUNT).altitude_deg, abs=0.1
        )


@pytest.mark.parametrize(("reported", "place"), PLACES)
def test_the_status_reads_the_same_place(reported: tuple, place: tuple | None) -> None:
    """One bad field gives an unknown position, not a failed status."""
    obstime = Time("2026-12-26T23:00:00", scale="utc")
    ra_text, dec_text = (str(value) for value in reported)

    found = hardware_operations.mount_position_to_icrs(ra_text, dec_text, obstime)

    if place is None:
        assert found == (None, None)
    else:
        assert found == pytest.approx(
            hardware_operations.mount_position_to_icrs(str(place[0]), str(place[1]), obstime)
        )


def test_a_mount_parked_past_the_pole_can_leave_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """As its place on the sky it would look turned far past the meridian."""
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    config = AppConfiguration()
    config.update_config(support.SITE_SETTINGS)
    mount = support.MadeUpMount(config)
    mount.track(False)
    mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False})
    parked = _read_property(_Coordinates(support.right_ascension(-5.4), 91.3))
    mount.report("EQUATORIAL_EOD_COORD", dict(parked.values))

    mount.gate.check(support.UNPARK)
    for hour_angle, dec_deg in ((-1.0, 39.0), (-2.0, 24.0), (2.3, 62.0)):
        mount.gate.check(support.slew(hour_angle, dec_deg))
