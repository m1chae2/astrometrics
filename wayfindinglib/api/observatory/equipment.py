"""Purpose: `observatory.equipment`, device connections and equipment settings.

Description: Connects the devices, reads and changes how a set of equipment
is operated (pointing limits, meridian flip, cooling limits, device
protocols and blocked sky), and gives raw access to INDI device properties
for finding a fault. The equipment itself, with its optics and sensor, is
``astrometrics.equipment``; what is connected now is the ``equipment`` part
of `observatory.get_status`.
"""

from collections.abc import Callable
from typing import Any

from astrometricslib import ObservatoryConfiguration
from wayfindinglib.models.equipment_and_site.equipment_settings import EquipmentSettings
from wayfindinglib.models.policy.commissioning import CommissioningRun
from wayfindinglib.observatory.control.context import ControlChild

__all__ = ["EquipmentControl"]


class EquipmentControl(ControlChild):
    """Connect the devices and change how the equipment is operated."""

    def connect(self) -> None:
        """Switch on every device, each on a best-effort basis.

        A status read never does this. In monitor mode another program runs
        the telescope, so this only connects to the server and listens.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.connect
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.connect(self._context)

    def computer_setup_command(self) -> str | None:
        """Give the command of a setup step that needs your password.

        A new telescope computer needs two steps that ask for a password:
        letting this computer log in, and setting its clock up. The command
        explains itself in the terminal and waits before it does anything.
        This call runs nothing. It asks the telescope computer, which can
        take a few seconds.

        Owner:
            wayfindinglib.observatory.control.computer_setup.setup_command

        Returns
        -------
        command : `str` or `None`
            A line to run in a terminal on this computer. `None` when nothing
            is missing, on the simulator, or when it cannot be told.
        """
        from wayfindinglib.observatory.control.computer_setup import setup_command

        return setup_command(self._context)

    def connect_after_start(self, *, on_connecting: Callable[[], None] | None = None) -> None:
        """Connect the devices and PHD2, once for each start of KStars.

        KStars starts by itself on the telescope computer, but Ekos connects
        its devices only when told to. This opens Ekos, starts it and waits
        for the devices, then connects PHD2's camera and mount. It only
        connects: nothing moves, parks or unparks, and no picture is taken.

        Call it as often as you like. It does nothing once the devices were
        connected in this start of KStars, by this call or by hand, so a
        disconnect of yours is never undone. It also does nothing without
        Ekos, in monitor mode, while a night runs or is being started, or
        when you pressed Start in Ekos yourself.

        It also finishes a camera warm-up that was cut off when the app
        closed: once the camera is connected, its ramp setting is put back,
        and its cooler goes off if it stands at the warm-up's target.

        While the app may command the telescope, it also sets the telescope
        computer up a step at a time, without waiting for it: its health
        recorder, and what is missing in PHD2, Ekos and the clock.

        Owner:
            wayfindinglib.observation.execution.ekos_auto_connect.connect_after_start

        Parameters
        ----------
        on_connecting : callable, optional
            Called when a try begins, which can take a minute or more.

        Notes
        -----
        A try that fails is made again after a longer pause, a few times in
        all. Raises `HardwareError`, to be shown as a status, after a failed
        try and at each later call until the devices are connected. Its
        ``details`` hold ``part`` (``"devices"``, ``"clock"`` when the
        telescope computer's clock is wrong, or ``"guider"``), ``missing``
        and ``gave_up``. Raises `ExternalServiceError` when the telescope
        computer cannot be reached.
        """
        from wayfindinglib.observation.execution import ekos_auto_connect, ekos_warm_up

        ekos_warm_up.finish_left_over(self._context)
        ekos_auto_connect.connect_after_start(self._context, on_connecting=on_connecting)

    def get_settings(self, configuration: ObservatoryConfiguration | None = None) -> EquipmentSettings:
        """Read how a set of equipment is operated.

        Owner:
            wayfindinglib.observatory.control.equipment_activation.get_settings

        Parameters
        ----------
        configuration : `ObservatoryConfiguration`, optional
            The set of equipment, from ``astrometrics.equipment``. The one
            in use when omitted.

        Returns
        -------
        settings : `EquipmentSettings`
            The pointing limits, the meridian flip, the cooling limits, how
            each device is reached and the blocked parts of the sky.

        Notes
        -----
        Raises `ConfigurationError` if no equipment is in use.
        """
        from wayfindinglib.observatory.control.equipment_activation import get_settings

        return get_settings(self._context, configuration)

    def update_settings(self, settings: EquipmentSettings, **changes: Any) -> EquipmentSettings:
        """Change how a set of equipment is operated, and save it.

        A new pointing limit counts from the next command. A changed
        protocol counts after the program starts again. Nothing is sent to
        a device.

        Owner:
            wayfindinglib.observatory.control.equipment_activation.update_settings

        Parameters
        ----------
        settings : `EquipmentSettings`
            The settings to change, from `get_settings`.
        **changes
            New values for any of its fields but ``configuration_id``, such
            as ``min_altitude_deg=25.0``.

        Returns
        -------
        updated : `EquipmentSettings`
            The saved settings.

        Notes
        -----
        The meridian flip is set in Ekos, so a changed value is refused.
        Raises `InvalidArgumentError`, and saves nothing, when a name is not
        a setting, a value is not valid (such as a lowest altitude above the
        highest), or the settings file does not describe the equipment, and
        `NotFoundError` when the configuration is not stored any more.
        """
        from wayfindinglib.observatory.control.equipment_activation import update_settings

        return update_settings(self._context, settings, **changes)

    def set_device_property(
        self, device: str, name: str, value: Any = "On", *, element: str | None = None
    ) -> None:
        """Set one raw INDI property element on a device, for diagnosis.

        A Connect of the camera that guides, or of the mount, also gives PHD2
        its equipment back: this waits for the device, and when PHD2 says its
        equipment is not connected and both are, has PHD2 connect it. It
        starts no guiding and moves nothing.

        Owner:
            wayfindinglib.observation.execution.ekos_auto_connect.set_device_property

        Parameters
        ----------
        device : `str`
            The INDI device.
        name : `str`
            The property to change.
        value : `Any`, optional
            The new value. ``"On"`` (the default) turns a switch element on.
        element : `str`, optional
            The element of the property to change.

        Notes
        -----
        Raises `PermissionDeniedError` in monitor mode, in which the app
        sends nothing, `ConfigurationError` (a status) when the active
        mount does not use INDI, `NotFoundError` when the device, property or
        element is not there, and `UnsafeMotionError`, with the reason in
        ``details``, when the write is not known to be safe for the telescope.
        Raises `HardwareError` when the guide camera or the mount connects and
        PHD2 does not connect to it.
        """
        from wayfindinglib.observation.execution import ekos_auto_connect

        ekos_auto_connect.set_device_property(self._context, device, name, value, element)

    def _save_commissioning_run(self, run: CommissioningRun) -> None:
        """Save one commissioning drill.

        Saving again under the same id replaces the record, so give each
        drill a new id.

        Parameters
        ----------
        run : `CommissioningRun`
            The drill and its results.
        """
        self._context.butler.put(run, "commissioning_run", {"id": run.id})
