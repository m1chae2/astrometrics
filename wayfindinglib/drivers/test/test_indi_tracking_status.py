"""Purpose: Tests for how the mount's tracking status is decided.

Description: `IndiInterface._read_tracking_status` reads the park switch,
the state of the coordinates, the track-state switch and, as a last resort,
the SkyWatcher ``RASTATUS`` lights. The tests use a fake INDI device, so no
INDI server is needed.
"""

from types import SimpleNamespace

import pytest

from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi
from wayfindinglib.drivers.indi_interface import IndiInterface


class _Switches(list):
    """The elements of a switch property, with the state of the whole."""

    state = PyIndi.IPS_OK

    def get_state(self) -> int:
        """Return the property's state.

        Returns
        -------
        state : `int`
            "Ok" unless a test sets another.
        """
        return self.state


_Switches.getState = _Switches.get_state


def _fake_mount(
    switches: dict[str, list[tuple[str, bool]]],
    lights: dict[str, list[tuple[str, int]]] | None = None,
    coordinate_state: int | None = None,
) -> SimpleNamespace:
    """Build a fake INDI mount with fixed switch and light properties.

    Parameters
    ----------
    switches : `dict` [`str`, `list` [`tuple` [`str`, `bool`]]]
        Property name to its (element name, is on) pairs, in order.
    lights : `dict` [`str`, `list` [`tuple` [`str`, `int`]]], optional
        Property name to its (element name, ``IPS_*`` state) pairs.
    coordinate_state : `int`, optional
        The ``IPS_*`` state of the coordinates. `None` leaves them out.

    Returns
    -------
    mount : `types.SimpleNamespace`
        An object with INDI's ``getSwitch``, ``getLight`` and ``getNumber``
        lookups.
    """
    switch_properties = {
        name: _Switches([
            SimpleNamespace(
                getName=lambda element=element: element,
                getState=lambda on=on: PyIndi.ISS_ON if on else PyIndi.ISS_OFF,
            )
            for element, on in elements
        ])
        for name, elements in switches.items()
    }
    light_properties = {
        name: [
            SimpleNamespace(getName=lambda element=element: element, getState=lambda state=state: state)
            for element, state in elements
        ]
        for name, elements in (lights or {}).items()
    }
    number_properties = {}
    if coordinate_state is not None:
        number_properties["EQUATORIAL_EOD_COORD"] = SimpleNamespace(getState=lambda: coordinate_state)
    return SimpleNamespace(
        getSwitch=switch_properties.get, getLight=light_properties.get, getNumber=number_properties.get
    )


_STOPPED_LIGHTS = {"RASTATUS": [("RAInitialized", PyIndi.IPS_OK), ("RARunning", PyIndi.IPS_BUSY)]}
_RUNNING_LIGHTS = {"RASTATUS": [("RAInitialized", PyIndi.IPS_OK), ("RARunning", PyIndi.IPS_OK)]}


def test_track_off_beats_ra_status_lights() -> None:
    """TRACK_OFF on reads as Idle even when the lights say running."""
    mount = _fake_mount(
        {"TELESCOPE_TRACK_STATE": [("TRACK_ON", False), ("TRACK_OFF", True)]},
        _RUNNING_LIGHTS,
    )
    assert IndiInterface._read_tracking_status(mount) == "Idle"


def test_track_off_with_stopped_lights_is_idle() -> None:
    """The live GTi case: TRACK_OFF on and RARunning Busy reads as Idle."""
    mount = _fake_mount(
        {
            "TELESCOPE_TRACK_STATE": [("TRACK_ON", False), ("TRACK_OFF", True)],
            "TELESCOPE_PARK": [("PARK", False), ("UNPARK", True)],
        },
        _STOPPED_LIGHTS,
    )
    assert IndiInterface._read_tracking_status(mount) == "Idle"


def test_track_on_reads_as_tracking() -> None:
    """TRACK_ON on reads as Tracking."""
    mount = _fake_mount({"TELESCOPE_TRACK_STATE": [("TRACK_ON", True), ("TRACK_OFF", False)]})
    assert IndiInterface._read_tracking_status(mount) == "Tracking"


def test_park_wins_whatever_the_element_order() -> None:
    """PARK on reads as Parked with PARK first or last."""
    track = {"TELESCOPE_TRACK_STATE": [("TRACK_ON", True), ("TRACK_OFF", False)]}
    for order in ([("PARK", True), ("UNPARK", False)], [("UNPARK", False), ("PARK", True)]):
        assert (
            IndiInterface._read_tracking_status(_fake_mount({**track, "TELESCOPE_PARK": order})) == "Parked"
        )
    unparked = [("UNPARK", True), ("PARK", False)]
    assert (
        IndiInterface._read_tracking_status(_fake_mount({**track, "TELESCOPE_PARK": unparked})) == "Tracking"
    )


def test_a_mount_on_its_way_to_park_is_not_parked_yet() -> None:
    """The switch stands on "park" from the first moment."""
    mount = _fake_mount({"TELESCOPE_PARK": [("PARK", True), ("UNPARK", False)]})
    mount.getSwitch("TELESCOPE_PARK").state = PyIndi.IPS_BUSY
    client = IndiInterface.__new__(IndiInterface)
    assert IndiInterface._read_tracking_status(mount) == "Parking"
    assert IndiInterface._read_mount_switches(client, mount)["PARKED"] is False


def test_busy_coordinates_read_as_slewing() -> None:
    """A mount on its way to a target slews, whatever its track switch says."""
    for track_on in (False, True):
        track = {"TELESCOPE_TRACK_STATE": [("TRACK_ON", track_on), ("TRACK_OFF", not track_on)]}
        busy = _fake_mount(track, coordinate_state=PyIndi.IPS_BUSY)
        assert IndiInterface._read_tracking_status(busy) == "Slewing"
        arrived = _fake_mount(track, coordinate_state=PyIndi.IPS_OK)
        assert IndiInterface._read_tracking_status(arrived) == ("Tracking" if track_on else "Idle")
    parked = _fake_mount({"TELESCOPE_PARK": [("PARK", True)]}, coordinate_state=PyIndi.IPS_BUSY)
    assert IndiInterface._read_tracking_status(parked) == "Parked"


def test_no_track_state_uses_running_light() -> None:
    """With no track-state switch, RARunning Ok reads as Tracking."""
    assert IndiInterface._read_tracking_status(_fake_mount({}, _RUNNING_LIGHTS)) == "Tracking"


def test_no_track_state_busy_light_is_idle() -> None:
    """With no track-state switch, RARunning Busy reads as Idle."""
    assert IndiInterface._read_tracking_status(_fake_mount({}, _STOPPED_LIGHTS)) == "Idle"


def test_no_track_state_and_no_lights_is_idle() -> None:
    """A mount that reports neither property reads as Idle."""
    assert IndiInterface._read_tracking_status(_fake_mount({})) == "Idle"


@pytest.mark.parametrize(
    ("stands", "word"),
    [(False, "Parked elsewhere"), (True, "Parked"), (None, "Parked")],
    ids=["motors elsewhere", "motors at park", "cannot be checked"],
)
def test_a_parked_mount_is_parked_only_at_its_park_position(
    monkeypatch: pytest.MonkeyPatch, stands: bool | None, word: str
) -> None:
    """The driver's switch alone does not say where the mount stands."""
    on = SimpleNamespace(getState=lambda: PyIndi.ISS_ON)
    device = SimpleNamespace(
        getDeviceName=lambda: "Mount",
        getSwitch=lambda name: [on] if name == "CONNECTION" else None,
        getNumber=lambda name: None,
    )
    client = IndiInterface.__new__(IndiInterface)
    client.status, client._has_initialized_defaults = {}, True
    client.motion_gate = SimpleNamespace(stands_at_park=lambda name: stands)
    monkeypatch.setattr(client, "_ensure_connection", lambda: None)
    monkeypatch.setattr(client, "isServerConnected", lambda: True)
    monkeypatch.setattr(client, "_find_telescope_device", lambda: device)
    monkeypatch.setattr(client, "_read_mount_switches", lambda device: {})
    monkeypatch.setattr(IndiInterface, "_read_tracking_status", staticmethod(lambda device: "Parked"))

    client.read_telescope()

    assert client.status["TRACKING_STATUS"] == word
