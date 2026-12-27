"""Purpose: Test that the mount's site is given with a longitude up to 180."""

from types import SimpleNamespace

import pytest

from wayfindinglib.drivers.indi_interface import IndiInterface


@pytest.mark.parametrize(("reported", "given"), [(255.0, -105.0), (15.0, 15.0), (-105.0, -105.0)])
def test_a_western_site_has_a_negative_longitude(reported: float, given: float) -> None:
    """INDI counts from 0 to 360 east."""
    values = [SimpleNamespace(value=number) for number in (40.0, reported, 1600.0)]
    device = SimpleNamespace(getNumber=lambda _name: values)
    interface = SimpleNamespace(
        _find_telescope_device=lambda: device, status={"CONNECTION_STATUS": "Connected"}
    )

    location = IndiInterface.get_observer_location(interface)

    assert location == (pytest.approx(40.0), pytest.approx(given), pytest.approx(1600.0))
