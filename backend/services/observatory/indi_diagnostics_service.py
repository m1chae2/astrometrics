"""Backend service for raw INDI device and property inspection.

Serves the three raw INDI actions that `IndiStatusPanel` calls: the names of
the devices and their raw values are parts of `observatory.get_status`, and
`observatory.equipment.set_device_property` changes one value. Each returns an
empty answer (or `False`) when the active mount does not use INDI.
"""

from typing import Any

from astrometricslib.exceptions import ConfigurationError, NotFoundError


class IndiDiagnosticsService:
    """Expose raw INDI device/property inspection over the RPC layer."""

    def __init__(self, observatory_api: Any) -> None:
        """Keep the Wayfinder's `observatory`, which these calls serve."""
        self._observatory = observatory_api

    def get_devices(self) -> list[str]:
        """List connected INDI device names.

        Returns
        -------
        device_names : `list` [`str`]
            Names of the currently connected INDI devices, or an empty
            list if the active mount protocol isn't ``"indi"``.
        """
        return self._observatory.get_status(parts=["equipment"]).equipment.indi_devices or []

    def get_properties(self, device: str) -> dict[str, Any]:
        """List all registered properties for an INDI device.

        Returns
        -------
        properties : `dict`
            Mapping of property name to its details for the device, or
            an empty dict if the active mount protocol isn't ``"indi"``.
        """
        status = self._observatory.get_status(parts=["device_properties"])
        return (status.device_properties or {}).get(device, {})

    def set_property(self, device: str, name: str, value: Any, element: str | None = None) -> bool:
        """Modify a property element on an INDI device.

        A Connect of the guide camera or the mount also has PHD2 connect its
        equipment again, and raises `HardwareError`, to be shown to the user,
        when PHD2 does not.

        Returns
        -------
        success : `bool`
            `True` if the property element was updated, `False` if the
            active mount protocol isn't ``"indi"`` or the device, property
            or element is not there.
        """
        try:
            self._observatory.equipment.set_device_property(device, name, value, element=element)
        except ConfigurationError, NotFoundError:
            return False
        return True
