"""Purpose: The settings and the descriptions of the equipment in use.

Description: `get_settings` and `update_settings` are the work behind
`observatory.equipment`: how a set of equipment is operated, such as its
pointing limits and its meridian flip. Which set of equipment is in use is
the science library's choice (``astrometrics.equipment.set_default``).

`list_camera_profiles` and `get_equipment_configuration` read the same
equipment catalog and report it in the camelCase dictionary shapes the
frontend's `observatory:list_cameras` and
`observatory:get_equipment_configuration` RPC methods return.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from astrometricslib import Camera, ObservatoryConfiguration, Telescope
from astrometricslib.exceptions import ConfigurationError, NotFoundError
from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog, list_cameras
from wayfindinglib.data_access.equipment_settings_file import (
    read_equipment_settings,
    write_equipment_settings,
)
from wayfindinglib.models.equipment_and_site.camera_noise import (
    CameraNoiseSetting,
    CameraNoiseValue,
    NoiseEvidenceStatus,
)
from wayfindinglib.models.equipment_and_site.equipment_settings import EquipmentSettings
from wayfindinglib.shared.camera_profiles import profile_for_name

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

logger = logging.getLogger(__name__)


def _equipment_of(
    context: ControlContext, configuration: ObservatoryConfiguration | None
) -> tuple[Telescope, Camera, str]:
    """Give the telescope and camera whose settings are meant.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the active equipment and the stored configurations.
    configuration : `ObservatoryConfiguration` or `None`
        The configuration asked for, or `None` for the equipment in use.

    Returns
    -------
    telescope, camera, configuration_id : `tuple`
        The equipment, and the id of its configuration. The id is empty
        when the equipment in use has no default configuration.

    Raises
    ------
    ConfigurationError
        If the equipment in use is asked for and there is none.
    """
    if configuration is not None:
        return configuration.telescope, configuration.camera, configuration.id
    telescope, camera = context.active_telescope(), context.active_camera()
    if telescope is None or camera is None:
        raise ConfigurationError("No telescope and camera are in use, so there are no equipment settings.")
    default = context.astrometrics.equipment.get_default()
    is_default = default is not None and default.telescope.id == telescope.id
    return telescope, camera, default.id if is_default else ""


def get_settings(
    context: ControlContext, configuration: ObservatoryConfiguration | None = None
) -> EquipmentSettings:
    """Read how a set of equipment is operated.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the settings and the active equipment.
    configuration : `ObservatoryConfiguration`, optional
        The set of equipment. The one in use when omitted.

    Returns
    -------
    settings : `EquipmentSettings`
        Its settings.

    Notes
    -----
    Raises `ConfigurationError` if no equipment is in use.
    """
    return read_equipment_settings(context.config, *_equipment_of(context, configuration))


def update_settings(
    context: ControlContext, settings: EquipmentSettings, **changes: Any
) -> EquipmentSettings:
    """Change how a set of equipment is operated, and save it.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the settings and the active equipment.
    settings : `EquipmentSettings`
        The settings to change, from `get_settings`.
    **changes
        New values by field name.

    Returns
    -------
    updated : `EquipmentSettings`
        The saved settings.

    Raises
    ------
    NotFoundError
        If the configuration they belong to is not stored any more.

    Notes
    -----
    Raises `InvalidArgumentError`, and saves nothing, when a name is not a
    setting, a value is not valid, or the settings file does not describe
    the equipment.
    """
    configuration = None
    if settings.configuration_id:
        configuration = context.astrometrics.equipment.get(settings.configuration_id)
        if configuration is None:
            raise NotFoundError(f"No observatory configuration has the id {settings.configuration_id!r}.")
    telescope, camera, configuration_id = _equipment_of(context, configuration)
    current = read_equipment_settings(context.config, telescope, camera, configuration_id)
    write_equipment_settings(context.config, telescope, camera, current, changes)
    logger.info("Saved %s of the equipment settings of %r", ", ".join(sorted(changes)), telescope.name)
    return read_equipment_settings(context.config, telescope, camera, configuration_id)


def _camera_profile(camera: Camera) -> dict[str, Any]:
    """Report one camera's sensor in the frontend's camera-profile shape.

    Returns
    -------
    profile : `dict`
        ``name``, ``pixelSizeUm``, ``sensorWidthPx`` and ``sensorHeightPx``.
    """
    return {
        "name": camera.name,
        "pixelSizeUm": camera.pixel_size_um,
        "sensorWidthPx": camera.sensor_width_px,
        "sensorHeightPx": camera.sensor_height_px,
    }


def _noise_value(recorded: Any) -> CameraNoiseValue | None:
    """Turn one profile number into a noise value with its status word.

    Parameters
    ----------
    recorded : `ProvenancedValue` or `None`
        The profile's number, with a ``provenance`` that has a ``kind`` and a
        ``source``.

    Returns
    -------
    value : `CameraNoiseValue` or `None`
        The number with its status, or `None` when nothing is recorded. Only
        a number someone measured is "measured"; a datasheet or assumed
        number is a design estimate.
    """
    if recorded is None:
        return None
    kind = str(recorded.provenance.kind)
    status = NoiseEvidenceStatus.MEASURED if kind == "measured" else NoiseEvidenceStatus.DESIGN_ESTIMATE
    return CameraNoiseValue(value=recorded.value, status=status, kind=kind, source=recorded.provenance.source)


def _noise_status(values: list[CameraNoiseValue]) -> NoiseEvidenceStatus:
    """Summarize how well a setting's recorded numbers are backed.

    Parameters
    ----------
    values : `list` [`CameraNoiseValue`]
        The numbers recorded for one setting (one or two).

    Returns
    -------
    status : `NoiseEvidenceStatus`
        Measured if all are measured, partly measured if some are, otherwise
        a design estimate.
    """
    measured_count = sum(value.status == NoiseEvidenceStatus.MEASURED for value in values)
    if measured_count == len(values):
        return NoiseEvidenceStatus.MEASURED
    return NoiseEvidenceStatus.PARTLY_MEASURED if measured_count else NoiseEvidenceStatus.DESIGN_ESTIMATE


def list_camera_noise(astrometrics: Any, camera_name: str) -> list[CameraNoiseSetting]:
    """Return the gain and read noise recorded for a camera.

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``); it
        holds the camera profiles.
    camera_name : `str`
        The camera's name in the configuration.

    Returns
    -------
    settings : `list` [`CameraNoiseSetting`]
        One entry per gain setting, offset and binning in the camera's
        profile, in the order the profile lists them. Empty when the camera
        has no profile or no entries ("not measured").
    """
    try:
        profile = profile_for_name(astrometrics, camera_name)
    except ConfigurationError:
        logger.warning("Camera profiles could not be read for '%s'", camera_name, exc_info=True)
        return []
    if profile.is_generic_fallback:
        return []
    settings = []
    for entry in profile.sensor_noise:
        gain_e_per_adu = _noise_value(entry.gain_e_per_adu)
        read_noise = _noise_value(entry.read_noise_e)
        settings.append(
            CameraNoiseSetting(
                camera_name=camera_name,
                gain=entry.gain,
                offset=entry.offset,
                binning=entry.binning,
                temperature_c=entry.temperature_c,
                gain_e_per_adu=gain_e_per_adu,
                read_noise=read_noise,
                status=_noise_status([value for value in (gain_e_per_adu, read_noise) if value is not None]),
            )
        )
    return settings


def list_camera_profiles(config: Any, astrometrics: Any) -> list[dict[str, Any]]:
    """Return every configured camera's sensor profile and recorded noise.

    Parameters
    ----------
    config : `AppConfiguration`
        The application configuration.
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``); it
        holds the camera profiles.

    Returns
    -------
    profiles : `list` [`dict`]
        One camera profile per configured camera, in the shape
        `_camera_profile` gives, plus ``sensorNoise``: the camera's
        `CameraNoiseSetting` entries as dictionaries with camelCase keys
        (empty when nothing is recorded).
    """
    return [
        {
            **_camera_profile(camera),
            "sensorNoise": [
                setting.model_dump(by_alias=True, mode="json")
                for setting in list_camera_noise(astrometrics, camera.name)
            ],
        }
        for camera in list_cameras(config)
    ]


def get_equipment_configuration(config: Any) -> dict[str, Any] | None:
    """Return the active telescope and camera with their imaging geometry.

    Parameters
    ----------
    config : `AppConfiguration`
        The application configuration.

    Returns
    -------
    configuration : `dict` or `None`
        ``telescope`` (``name``, ``focalLengthMm``, ``focalRatio``),
        ``camera`` (a camera profile), ``plateScaleArcsecPerPx``,
        ``fovWidthDeg`` and ``fovHeightDeg``, or `None` if no telescope
        or no camera is configured.
    """
    catalog = get_equipment_catalog(config)
    telescope = catalog.active_telescope()
    camera = catalog.active_camera()
    if telescope is None or camera is None:
        return None
    configuration = ObservatoryConfiguration(telescope=telescope, camera=camera)
    return {
        "telescope": {
            "name": telescope.name,
            "focalLengthMm": telescope.focal_length_mm,
            "focalRatio": telescope.focal_ratio,
        },
        "camera": _camera_profile(camera),
        "plateScaleArcsecPerPx": round(configuration.plate_scale_arcsec_per_px, 4),
        "fovWidthDeg": round(configuration.fov_width_deg, 6),
        "fovHeightDeg": round(configuration.fov_height_deg, 6),
    }
