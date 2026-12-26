"""Purpose: Read and write the settings of one set of equipment.

Description: `EquipmentSettings` is kept in the settings file, in the
sections that already describe the equipment: the mount section of the
telescope's setup (or the telescope's own section) and the camera's section.
The mount's safety check reads the same values from there before each
command, also in the process that talks to the devices, so a saved limit
counts at once. A section is never created: equipment the settings file does
not describe is refused, so what is written is what is read back.
"""

import json
from typing import Any

from pydantic import ValidationError

from astrometricslib import AppConfiguration, Camera, Telescope
from astrometricslib.exceptions import ConfigurationError, InvalidArgumentError
from wayfindinglib.data_access.equipment_catalog_reader import (
    camera_key,
    check_protocol,
    get_equipment_catalog,
    list_cameras,
    list_telescopes,
)
from wayfindinglib.data_access.telescope_options import read_flip_option
from wayfindinglib.drivers.butler import wayfinding_library_path
from wayfindinglib.models.equipment_and_site.equipment_settings import EquipmentSettings
from wayfindinglib.models.planning.visibility import HorizonZone

__all__ = ["active_horizon_zones", "read_equipment_settings", "write_equipment_settings"]

LIMIT_FIELDS = (
    "altitude_limits_enabled",
    "min_altitude_deg",
    "max_altitude_deg",
    "hour_angle_limits_enabled",
    "max_hour_angle_hours",
    "flip_hour_angle_deg",
)
"""The pointing limits. They are always written together, so a stored set is
complete and a global limit cannot mix with a limit of this telescope."""

PROTOCOL_FIELDS = ("mount_protocol", "focuser_protocol", "filter_wheel_protocol", "guiding_protocol")
"""The telescope's device protocols."""

CAMERA_KEYS = {
    "min_cooling_temperature_c": "min_cooling_temp_c",
    "max_cooling_rate_c_per_min": "max_cooling_ramp_c_per_min",
    "camera_protocol": "protocol",
}
"""Each camera field and its key in the camera's section."""

HORIZON_KEY = "horizon_zones"
"""The key that holds the blocked parts of the sky, as JSON text."""


def _camera_section(config: AppConfiguration, camera_name: str) -> str | None:
    """Find a camera's settings section, in any spelling of its name.

    Returns
    -------
    section_name : `str` or `None`
        The section, or `None` when the settings have none.
    """
    prefix = "Observatory.Camera."
    wanted = camera_key(camera_name)
    return next(
        (
            name
            for name in config.app_config.sections()
            if name.startswith(prefix) and camera_key(name.removeprefix(prefix)) == wanted
        ),
        None,
    )


def _read_horizon_zones(config: AppConfiguration, telescope_id: str) -> list[HorizonZone]:
    """Read the blocked parts of the sky of a telescope's setup.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.
    telescope_id : `str`
        The telescope.

    Returns
    -------
    zones : `list` [`HorizonZone`]
        Empty when none are saved.

    Raises
    ------
    ConfigurationError
        If the saved text cannot be read.
    """
    section = config.get_telescope_limits_section(telescope_id)
    text = config.get_value(section, HORIZON_KEY) if section is not None else None
    if not isinstance(text, str) or not text.strip():
        return []
    try:
        return [HorizonZone.model_validate(zone) for zone in json.loads(text)]
    except (TypeError, ValueError) as problem:
        raise ConfigurationError(f"The horizon zones in [{section}] cannot be read: {problem}") from problem


def active_horizon_zones(config: AppConfiguration) -> list[HorizonZone]:
    """Read the blocked parts of the sky of the equipment in use.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    zones : `list` [`HorizonZone`]
        Empty when none are saved or no telescope is active.
    """
    telescope = get_equipment_catalog(config).active_telescope()
    return _read_horizon_zones(config, telescope.id) if telescope is not None else []


def read_equipment_settings(
    config: AppConfiguration, telescope: Telescope, camera: Camera, configuration_id: str
) -> EquipmentSettings:
    """Read the settings of a telescope and a camera.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.
    telescope, camera : `Telescope`, `Camera`
        The equipment. A piece the settings file describes is read from
        there; the record's own values are used for another.
    configuration_id : `str`
        The observatory configuration they belong to.

    Returns
    -------
    settings : `EquipmentSettings`
        The settings.
    """
    telescope = next((known for known in list_telescopes(config) if known.id == telescope.id), telescope)
    camera = next(
        (known for known in list_cameras(config) if camera_key(known.name) == camera_key(camera.name)), camera
    )
    section = _camera_section(config, camera.name)

    def cooling(field: str, default: float) -> float:
        """Read one cooling limit.

        Returns
        -------
        limit : `float`
            The saved limit, or the camera's own when none is saved.
        """
        saved = config.get_value(section, CAMERA_KEYS[field]) if section is not None else None
        return default if saved in (None, "") else float(saved)

    ekos = read_flip_option(wayfinding_library_path(config))
    values = {name: getattr(telescope, name) for name in (*LIMIT_FIELDS, *PROTOCOL_FIELDS)}
    if ekos is not None:
        values["flip_hour_angle_deg"] = ekos.offset_deg
    return EquipmentSettings(
        configuration_id=configuration_id,
        **values,
        min_cooling_temperature_c=cooling("min_cooling_temperature_c", camera.min_cooling_temp_c),
        max_cooling_rate_c_per_min=cooling("max_cooling_rate_c_per_min", camera.max_cooling_ramp_c_per_min),
        camera_protocol=camera.protocol,
        horizon_zones=_read_horizon_zones(config, telescope.id),
    )


def write_equipment_settings(
    config: AppConfiguration,
    telescope: Telescope,
    camera: Camera,
    settings: EquipmentSettings,
    changes: dict[str, Any],
) -> None:
    """Check changed settings and save them.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings to change.
    telescope, camera : `Telescope`, `Camera`
        The equipment the settings belong to.
    settings : `EquipmentSettings`
        The settings as they are now.
    changes : `dict` [`str`, `Any`]
        New values by field name.

    Raises
    ------
    InvalidArgumentError
        If a name is not a setting, a value is not valid, the meridian flip
        would change, or the settings file has no section for the equipment.
        Nothing is saved then.
    """
    unknown = sorted(set(changes) - (set(EquipmentSettings.model_fields) - {"configuration_id"}))
    if unknown:
        raise InvalidArgumentError(f"Not equipment settings: {', '.join(unknown)}")
    try:
        merged = EquipmentSettings.model_validate({**settings.model_dump(), **changes})
        if abs(merged.flip_hour_angle_deg - settings.flip_hour_angle_deg) > 1e-6:
            raise InvalidArgumentError("The meridian flip is set in Ekos. Change it there.")
        for name in changes:
            if name in PROTOCOL_FIELDS:
                check_protocol("Telescope", telescope.name, name, getattr(merged, name))
            if name == "camera_protocol":
                check_protocol("Camera", camera.name, "protocol", merged.camera_protocol)
    except (ValidationError, ConfigurationError) as problem:
        raise InvalidArgumentError(str(problem)) from None

    telescope_values: dict[str, str] = {}
    if set(changes) & set(LIMIT_FIELDS):
        telescope_values |= {name: str(getattr(merged, name)) for name in LIMIT_FIELDS}
        # Ekos's value is only shown; the stored one stays as it is.
        stored = next((known for known in list_telescopes(config) if known.id == telescope.id), telescope)
        telescope_values["flip_hour_angle_deg"] = str(stored.flip_hour_angle_deg)
    telescope_values |= {name: getattr(merged, name) for name in changes if name in PROTOCOL_FIELDS}
    if "horizon_zones" in changes:
        telescope_values[HORIZON_KEY] = json.dumps([zone.model_dump() for zone in merged.horizon_zones])
    camera_values = {CAMERA_KEYS[name]: str(getattr(merged, name)) for name in changes if name in CAMERA_KEYS}

    is_listed = telescope.id in {known.id for known in list_telescopes(config)}
    update: dict[str, dict[str, str]] = {}
    for section, name, values in (
        (
            config.get_telescope_limits_section(telescope.id) if is_listed else None,
            telescope.name,
            telescope_values,
        ),
        (_camera_section(config, camera.name), camera.name, camera_values),
    ):
        if values and section is None:
            raise InvalidArgumentError(
                f"The settings file has no section for {name!r}, so its settings cannot be saved."
            )
        if values and section is not None:
            update[section] = values
    if update:
        config.update_config(update)
