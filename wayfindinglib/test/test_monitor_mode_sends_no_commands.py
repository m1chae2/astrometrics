"""Purpose: Prove that monitor mode sends no motion or capture command.

Description: In monitor mode every capability is `DELEGATED`: another
program, such as Ekos, runs the telescope, and the app watches and computes
but sends nothing. The owner decided on 2026-12-22 (issue #185) that this
includes the stops and every device setting (`set_device_property`).
Connecting only opens the connection to listen.

These tests go through the library's public facade, `Wayfinder`. The
drivers are replaced by recording stand-ins, so a command that got past
the guard would show up as a call. The list of commands comes from the
wayfindinglib-core manifest (see `monitor_mode_support`), so a new
command is covered the day it is added. The same guarantee is proved
through the backend (`backend/tests/test_monitor_mode_rpc.py`) and the
MCP tools (`mcp_servers/wayfinding_core/test/test_monitor_mode_tools.py`).
"""

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import PermissionDeniedError
from wayfindinglib import Wayfinder
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)
from wayfindinglib.test import monitor_mode_support as support


@pytest.fixture
def wayfinder() -> Wayfinder:
    """Build a `Wayfinder` in monitor mode, with recording drivers.

    Returns
    -------
    wayfinder : `Wayfinder`
        Its control context has recording drivers in `wayfinder.recording`.
    """
    wayfinder = Wayfinder(AppConfiguration())
    wayfinder.recording = support.RecordingDrivers(wayfinder.observatory._context)
    wayfinder.observatory.safety.set_mode("monitor", reason="test of monitor mode")
    return wayfinder


def test_the_manifest_lists_commands_and_each_refused_one_has_sample_arguments() -> None:
    """Every refused command has sample arguments, so none goes untested."""
    names = support.refused_tool_names()
    assert names, "The manifest lists no command tools."
    missing = [name for name in names if name not in support.SAMPLE_ARGUMENTS]
    assert missing == [], f"Add sample arguments to monitor_mode_support.SAMPLE_ARGUMENTS for: {missing}"


def test_the_allowed_list_names_only_real_commands() -> None:
    """The allowed and caller-supplied lists cannot hide a renamed tool."""
    commands = set(support.command_tool_names())
    assert support.ALLOWED_IN_MONITOR_MODE <= commands
    assert support.CALLER_SUPPLIED_STEP_TOOLS <= commands
    assert support.QUIET_BUT_NOT_REFUSED_TOOLS <= commands


@pytest.mark.parametrize("tool_name", support.refused_tool_names())
def test_every_command_in_the_manifest_is_refused_or_quiet_in_monitor_mode(
    wayfinder: Wayfinder, tool_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A command is refused with `PermissionDeniedError` and sends nothing.

    The one command that records instead of refusing (`execution.run`)
    must still send nothing.
    """
    wayfinder.recording.make_guide_exposure_test_reachable(monkeypatch)
    method = support.resolve_tool(wayfinder, tool_name)
    arguments = support.sample_arguments(tool_name)
    if tool_name in support.QUIET_BUT_NOT_REFUSED_TOOLS:
        _run_quiet_command(wayfinder, method, arguments, monkeypatch)
    else:
        with pytest.raises(PermissionDeniedError):
            method(**arguments)
    assert wayfinder.recording.commands_sent() == []


def _run_quiet_command(
    wayfinder: Wayfinder, method: object, arguments: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run `execution.run` on a package with one observation in monitor mode.

    The safety verdict is forced to safe, so the cycle reaches the slew
    and the capture.

    Parameters
    ----------
    wayfinder : `Wayfinder`
        Supplies the storage and the control sub-API.
    method : `Callable`
        The bound `execution.run`.
    arguments : `dict`
        Sample arguments; ``package`` is the stored package.
    monkeypatch : `pytest.MonkeyPatch`
        Undoes the forced verdict.
    """
    package = support.make_night_package(wayfinder)
    support.force_safe_assessment(wayfinder, monkeypatch)
    result = method(**{**arguments, "package": package})
    assert result.observations[0].status == "incomplete"
    assert "Capture stopped" in result.observations[0].reason


def test_connect_is_not_refused(wayfinder: Wayfinder) -> None:
    """Connect reaches the drivers, whose session only listens.

    The recording drivers see the call, so the "no command" results above are
    not a broken test rig.
    """
    assert wayfinder.observatory.equipment.connect() is None
    assert wayfinder.recording.calls_to("connect") > 0
    assert wayfinder.recording.commands_sent() == []


@pytest.mark.parametrize("capability", list(ObservatoryCapability))
def test_a_device_setting_needs_any_one_capability(
    wayfinder: Wayfinder, capability: ObservatoryCapability
) -> None:
    """With the camera or the focuser alone, the app may still set a device."""
    context = wayfinder.observatory._context
    entry = CapabilityDelegation(capability=capability, state=DelegationState.AUTHORITATIVE)
    context.butler.put(
        DelegationPolicy(id="default", capability_delegations=[entry]), "delegation_policy", {"id": "default"}
    )
    arguments = support.sample_arguments("observatory_equipment_set_device_property")
    wayfinder.observatory.equipment.set_device_property(**arguments)
    assert wayfinder.recording.commands_sent() == ["session.set_property"]


def test_the_same_command_is_sent_once_the_capability_is_authoritative(wayfinder: Wayfinder) -> None:
    """The rig sees a command once it is allowed.

    Promoting `MOUNT_CONTROL` lets `park` through to the mount driver.
    """
    wayfinder.observatory.safety.set_mode("control", capabilities=["MOUNT_CONTROL"])

    wayfinder.observatory.mount.park()

    assert wayfinder.recording.commands_sent() == ["mount.park"]


def test_caller_supplied_steps_list_matches_the_manifest() -> None:
    """The commands that run caller-supplied steps are real commands.

    These run callables the caller supplies and never touch a driver, so
    the delegation guard cannot apply to them. They are reported to the
    systems engineer (issue #95, batch 5).
    """
    assert support.CALLER_SUPPLIED_STEP_TOOLS <= set(support.command_tool_names())


def test_the_two_stops_are_refused_in_monitor_mode_and_change_nothing(wayfinder: Wayfinder) -> None:
    """Decision U4: stopping a guide loop or a centering run is refused too.

    No stop reaches the guide loop or the centering loop, and no driver
    command is sent.
    """
    with pytest.raises(PermissionDeniedError):
        wayfinder.observatory.guiding.stop()

    with pytest.raises(PermissionDeniedError):
        wayfinder.observatory.mount.stop()
    assert wayfinder.observatory._context.motion_stop.count == 0
    assert wayfinder.recording.commands_sent() == []


def test_control_mode_lets_a_slew_through_and_monitor_mode_refuses_it(wayfinder: Wayfinder) -> None:
    """Control mode lets a slew through; monitor mode still refuses.

    The backend runs ``set_mode("control")`` only when its source is the
    simulator, so the real telescope stays in monitor mode and refuses.
    """
    from astrometricslib import SkyPosition

    position = SkyPosition(ra_deg=10.0, dec_deg=20.0)
    with pytest.raises(PermissionDeniedError, match="MOUNT_CONTROL"):
        wayfinder.observatory.mount.slew(position)
    assert wayfinder.recording.commands_sent() == []

    wayfinder.observatory.safety.set_mode("control", reason="simulator source")
    wayfinder.observatory.mount.slew(position)
    assert wayfinder.recording.commands_sent() == ["mount.slew"]


def test_simulator_takes_command_from_the_real_starting_policy(wayfinder: Wayfinder) -> None:
    """From the user's real policy, the mount and plate solving are taken.

    The real policy holds one row: ``MOUNT_CONTROL`` ``DELEGATED``, every
    other capability at its default. After ``set_mode("shadow")`` the rules'
    shadow step is done, so the mount, safety and plate solving become
    `AUTHORITATIVE` and a slew goes through. Autoguiding and autofocus stay
    off because the rules need a guider calibration and a focus model, and
    capture stays off because it depends on both.
    """
    real_policy = DelegationPolicy(
        id="default",
        capability_delegations=[
            CapabilityDelegation(
                capability=ObservatoryCapability.MOUNT_CONTROL, state=DelegationState.DELEGATED
            )
        ],
    )
    wayfinder.observatory._context.butler.put(real_policy, "delegation_policy", {"id": "default"})

    shadowed = wayfinder.observatory.safety.set_mode("shadow", reason="simulator")
    outcome = wayfinder.observatory.safety.set_mode("control", reason="simulator")

    allowed = {capability.value for capability in outcome.applied}
    assert {"OBSERVATORY_SAFETY", "MOUNT_CONTROL", "PLATE_SOLVE_ALIGNMENT"} <= allowed
    assert "GuiderCalibration" in shadowed.rejected["AUTOGUIDING"]
    assert "FocusModel" in shadowed.rejected["AUTOFOCUS"]
    assert {"AUTOGUIDING", "AUTOFOCUS", "CAPTURE_ORCHESTRATION"} == set(outcome.rejected)
    from astrometricslib import SkyPosition

    wayfinder.observatory.mount.slew(SkyPosition(ra_deg=10.0, dec_deg=20.0))
    assert wayfinder.recording.commands_sent() == ["mount.slew"]
