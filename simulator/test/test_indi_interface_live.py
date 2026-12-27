"""Purpose: Live tests of the INDI interface on the INDI simulators.

Description: The in-process `SimulatorIndiInterface` replaces the whole
INDI client, so it never runs the client's own protocol code. These tests
connect the real `IndiInterface` to an ``indiserver`` they start themselves,
with the telescope simulator (see `indi_server_support`). They check that a
command returns only after the driver has confirmed the change: park, unpark
and tracking once returned too early about half of the time.
"""

import time
from collections.abc import Iterator

import pytest
from astropy.time import Time

from astrometricslib import AppConfiguration
from simulator.test import indi_server_support as support
from wayfindinglib.astronomy.coordinate_transforms import earth_location, local_sidereal_time_hours
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi
from wayfindinglib.drivers.indi_interface import IndiInterface

CONVERGENCE_TIMEOUT_S = 20.0

pytestmark = support.needs_indi_simulators


def _switch_state(device: PyIndi.BaseDevice, property_name: str, fallback_name: str | None = None) -> dict:
    """Read all element name->state pairs for a switch property as a dict.

    Returns
    -------
    states : `dict`
        Mapping of switch element name to its current state.
    """
    property_vector = device.getSwitch(property_name)
    if property_vector is None and fallback_name:
        property_vector = device.getSwitch(fallback_name)
    assert property_vector is not None, f"Switch property {property_name} not found on device"
    return {property_vector[i].getName(): property_vector[i].getState() for i in range(len(property_vector))}


def _wait_for_switch_state(
    device: PyIndi.BaseDevice,
    property_name: str,
    element_name: str,
    expected_state: int,
    fallback_name: str | None = None,
    timeout: float = CONVERGENCE_TIMEOUT_S,
) -> dict:
    """Poll a switch property until an element reaches the expected state.

    INDI's client-server property protocol is asynchronous
    (sendNewSwitch submits a request; the driver validates and pushes
    the confirmed value back via updateProperty), so a caller cannot
    assume the local cached property reflects a command's effect
    immediately after the send call returns. Tests must poll.

    Returns
    -------
    states : `dict`
        The last-read element name->state mapping, whether or not
        the expected state was reached before the timeout.
    """
    deadline = time.time() + timeout
    state = {}
    while time.time() < deadline:
        state = _switch_state(device, property_name, fallback_name)
        if state.get(element_name) == expected_state:
            return state
        time.sleep(0.25)
    return state


@pytest.fixture(scope="module")
def live_interface(tmp_path_factory: pytest.TempPathFactory) -> Iterator[IndiInterface]:
    """Yield a real `IndiInterface` on a mount simulator of its own.

    The mount's site is set, and its park position is moved up from the
    horizon, because the app does not start to track there.

    Yields
    ------
    indi_interface : `IndiInterface`
        Connected, with the mount pointing high in the east.
    """
    root = tmp_path_factory.mktemp("interface")
    with (
        pytest.MonkeyPatch.context() as patch,
        support.running_simulators(root, support.MOUNT_DRIVER) as port,
    ):
        config_path = support.write_settings(root, port)
        patch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
        indi_interface = IndiInterface(config=AppConfiguration())
        indi_interface.connect_to_server()
        deadline = time.time() + 20.0
        while time.time() < deadline and indi_interface.status["CONNECTION_STATUS"] != "Connected":
            indi_interface.connect_to_telescope()
            time.sleep(0.5)
        assert indi_interface.status["CONNECTION_STATUS"] == "Connected"
        support.set_property(port, f"{support.MOUNT_DEVICE}.GEOGRAPHIC_COORD.LAT;LONG;ELEV=40.0;255.0;1500")
        support.set_property(port, f"{support.MOUNT_DEVICE}.TELESCOPE_PARK_POSITION.PARK_HA;PARK_DEC=-3;40")
        time.sleep(1.0)
        location = earth_location(40.0, -105.0, 1500.0)
        for declination in (support.NEAR_POLE_DEC, 40.0):
            right_ascension = (local_sidereal_time_hours(location, Time.now()) + 3.0) % 24.0
            assert indi_interface.slew(right_ascension, declination)
            time.sleep(1.0)
            while indi_interface.is_mount_slewing():
                time.sleep(0.5)
        yield indi_interface
        # The client's own thread reads the socket. Closed before Python takes
        # its objects apart, it cannot call into a half-deleted one.
        indi_interface.close_callbacks()
        indi_interface.disconnectServer()
        time.sleep(0.3)


@pytest.fixture()
def telescope(live_interface: IndiInterface) -> PyIndi.BaseDevice:
    """Return the mount simulator's device.

    Returns
    -------
    device : `PyIndi.BaseDevice`
        The mount.
    """
    device = live_interface.connect_to_telescope()
    assert device is not None
    return device


def _wait_until_parked(telescope: PyIndi.BaseDevice) -> None:
    """Wait until the mount is no longer on its way to the park position.

    INDI takes an unpark on the way there as "abort it", and answers with a
    refusal.

    Parameters
    ----------
    telescope : `PyIndi.BaseDevice`
        The simulated mount.
    """
    deadline = time.time() + CONVERGENCE_TIMEOUT_S
    while telescope.getSwitch("TELESCOPE_PARK").getState() == PyIndi.IPS_BUSY and time.time() < deadline:
        time.sleep(0.1)


def test_park_then_unpark_eventually_converges(
    live_interface: IndiInterface, telescope: PyIndi.BaseDevice
) -> None:
    """Verify park and unpark both eventually reach the correct switch state.

    This is the core functional safety net: regardless of the
    async-confirmation gap documented below, the commands must still
    work when the caller is willing to wait for the server's actual
    response.
    """
    live_interface.park()
    parked = _wait_for_switch_state(telescope, "TELESCOPE_PARK", "PARK", 1, fallback_name="PARK")
    assert parked.get("PARK") == 1, (
        f"Telescope did not reach PARK=1 within {CONVERGENCE_TIMEOUT_S}s: {parked}"
    )

    _wait_until_parked(telescope)
    live_interface.unpark()
    unparked = _wait_for_switch_state(telescope, "TELESCOPE_PARK", "UNPARK", 1, fallback_name="PARK")
    assert unparked.get("UNPARK") == 1, (
        f"Telescope did not reach UNPARK=1 within {CONVERGENCE_TIMEOUT_S}s: {unparked}"
    )


def test_set_tracking_eventually_converges(
    live_interface: IndiInterface, telescope: PyIndi.BaseDevice
) -> None:
    """Verify tracking on/off both eventually reach the correct state."""
    live_interface.set_tracking(True)
    on_state = _wait_for_switch_state(telescope, "TELESCOPE_TRACK_STATE", "TRACK_ON", 1)
    assert on_state.get("TRACK_ON") == 1, (
        f"Tracking did not turn on within {CONVERGENCE_TIMEOUT_S}s: {on_state}"
    )

    live_interface.set_tracking(False)
    off_state = _wait_for_switch_state(telescope, "TELESCOPE_TRACK_STATE", "TRACK_OFF", 1)
    assert off_state.get("TRACK_OFF") == 1, (
        f"Tracking did not turn off within {CONVERGENCE_TIMEOUT_S}s: {off_state}"
    )


def test_unpark_return_value_implies_confirmed_state(
    live_interface: IndiInterface, telescope: PyIndi.BaseDevice
) -> None:
    """Verify unpark() returning True means the device confirmed UNPARK=1.

    Previously (pre Phase 2) unpark() returned True as soon as
    sendNewSwitch() was called, without waiting for the driver's
    asynchronous confirmation -- roughly a coin flip whether the state
    had actually changed by the time this check ran.
    MountController.unpark() now polls via wait_for_switch_state()
    before returning.
    """
    live_interface.park()
    _wait_for_switch_state(telescope, "TELESCOPE_PARK", "PARK", 1, fallback_name="PARK")

    _wait_until_parked(telescope)
    result = live_interface.unpark()
    # No wait here on purpose: this is checking whether the return
    # value alone (without polling) can be trusted as an immediate
    # confirmation.
    immediate_state = _switch_state(telescope, "TELESCOPE_PARK", fallback_name="PARK")
    assert result is True
    assert immediate_state.get("UNPARK") == 1, (
        "unpark() returned True but the device had not yet confirmed UNPARK=1 "
        f"immediately afterward: {immediate_state}"
    )


def test_set_tracking_return_value_implies_confirmed_state(
    live_interface: IndiInterface, telescope: PyIndi.BaseDevice
) -> None:
    """Verify set_tracking() returning True means the change is confirmed."""
    live_interface.set_tracking(False)
    _wait_for_switch_state(telescope, "TELESCOPE_TRACK_STATE", "TRACK_OFF", 1)

    result = live_interface.set_tracking(True)
    immediate_state = _switch_state(telescope, "TELESCOPE_TRACK_STATE")
    assert result is True
    assert immediate_state.get("TRACK_ON") == 1, (
        "set_tracking(True) returned True but the device had not yet confirmed TRACK_ON=1 "
        f"immediately afterward: {immediate_state}"
    )


def test_park_unpark_repeated_trials_are_reliable(
    live_interface: IndiInterface, telescope: PyIndi.BaseDevice
) -> None:
    """Regression guard: repeated park/unpark cycles must be honest, not ~50%.

    This is the specific scenario that caught the pre-Phase-2
    async-confirmation bug (manual testing showed a consistent ~50%
    failure rate across repeated trials, not just an occasional flake)
    -- run enough trials here that reintroducing it would reliably
    fail this test rather than getting lucky.
    """
    for trial in range(6):
        park_result = live_interface.park()
        parked_state = _switch_state(telescope, "TELESCOPE_PARK", fallback_name="PARK")
        assert park_result is True and parked_state.get("PARK") == 1, (
            f"trial {trial}: park() returned {park_result} but state was {parked_state}"
        )
        _wait_until_parked(telescope)

        unpark_result = live_interface.unpark()
        unparked_state = _switch_state(telescope, "TELESCOPE_PARK", fallback_name="PARK")
        assert unpark_result is True and unparked_state.get("UNPARK") == 1, (
            f"trial {trial}: unpark() returned {unpark_result} but state was {unparked_state}"
        )


def test_is_server_responsive_matches_connection_manager(live_interface: IndiInterface) -> None:
    """Verify the inline responsiveness check and ConnectionManager's agree.

    These are two separate implementations of the same socket
    handshake (indi_interface.py's _is_server_responsive and
    drivers/indi/connection_manager.py's
    ConnectionManager.is_server_responsive); against a live, healthy
    server they must both report True.
    """
    assert live_interface._is_server_responsive() is True
    assert live_interface.connection_manager.is_server_responsive() is True
