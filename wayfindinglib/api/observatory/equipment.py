"""Purpose: `observatory.equipment`, device connections and equipment settings.

Description: Connects the devices, reads and changes how a set of equipment
is operated (pointing limits, meridian flip, cooling limits, device
protocols and blocked sky), and gives raw access to INDI device properties
for finding a fault. The equipment itself, with its optics and sensor, is
``astrometrics.equipment``; what is connected now is the ``equipment`` part
of `observatory.get_status`.
"""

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

        Owner:
            wayfindinglib.observatory.control.hardware_operations.set_device_property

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
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.set_device_property(self._context, device, name, value, element)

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
