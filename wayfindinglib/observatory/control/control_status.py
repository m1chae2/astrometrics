"""Purpose: The work behind `observatory.get_status`.

Description: One function reads each part of the observatory's status, and
`read_observatory_status` calls those of the parts asked for. A value that
comes from a device is read now; the others are saved records. No part
switches a device on, sends a command or writes to the database.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from astrometricslib.exceptions import (
    AstrometricsError,
    ConfigurationError,
    InvalidArgumentError,
    NotFoundError,
)
from wayfindinglib.data_access.telescope_options import read_wheel_names
from wayfindinglib.drivers.indi.pyindi_compatibility import INDI_ERRORS
from wayfindinglib.models.control_status import (
    EquipmentStatus,
    GuidingStatus,
    ImagingStatus,
    MountControlStatus,
    ObservatoryStatus,
    SafetyStatus,
)
from wayfindinglib.observatory.control import hardware_operations

if TYPE_CHECKING:
    from wayfindinglib.models.session.live_session_status import LiveSessionStatus
    from wayfindinglib.models.session.night_session import NightSessionState
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["STATUS_PARTS", "read_observatory_status"]

logger = logging.getLogger(__name__)

STATUS_PARTS = (
    "run",
    "mount",
    "imaging",
    "guiding",
    "safety",
    "equipment",
    "remote",
    "session",
    "device_properties",
)
"""The parts of the observatory's status."""


def _read_run(context: ControlContext) -> LiveSessionStatus | None:
    """Read how the session in progress goes, from the logs copied here.

    Returns
    -------
    status : `LiveSessionStatus` or `None`
        `None` when no readable log was copied yet.
    """
    from wayfindinglib.observatory.performance.nights.live_session_status_task import get_live_status

    try:
        return get_live_status(context)
    except NotFoundError:
        return None


def _read_mount(context: ControlContext) -> MountControlStatus:
    """Read the mount, with its polar alignment and newest alignment.

    Returns
    -------
    status : `MountControlStatus`
        The mount's reading.
    """
    from wayfindinglib.observatory.control.external_alignment import read_polar_alignment

    newest = context.records.newest_alignment_time()
    return hardware_operations.mount_status(context).model_copy(
        update={
            "polar_alignment": read_polar_alignment(context),
            "last_alignment_at": None if newest is None else datetime.fromtimestamp(newest, UTC),
        }
    )


def _known_filter_names(context: ControlContext) -> list[str] | None:
    """Read the wheel's slot names, or give those last read.

    Returns
    -------
    names : `list` [`str`] or `None`
        `None` when the wheel cannot be read and never was. Nothing is stored.
    """
    try:
        names = hardware_operations.filter_names(context)
    except (AstrometricsError, OSError, *INDI_ERRORS) as error:
        logger.debug("The filter wheel's names could not be read: %s", error)
        names = []
    if names:
        return names
    library = getattr(getattr(context, "butler", None), "library_path", None)
    return read_wheel_names(library) if isinstance(library, Path) else None


def _read_imaging(context: ControlContext) -> ImagingStatus:
    """Read the filter wheel, the focuser, the camera and the focus model.

    Returns
    -------
    status : `ImagingStatus`
        The reading.
    """
    temperature, camera_status = hardware_operations.camera_reading(context)
    return ImagingStatus(
        filter_names=_known_filter_names(context),
        current_filter=hardware_operations.current_filter(context),
        focuser_position=hardware_operations.focuser_position(context),
        temperature_change_since_focus_c=(
            None if context.temperature_change is None else context.temperature_change()
        ),
        camera_temperature=temperature,
        camera_status=camera_status,
        focus_model=context.active_focus_model(),
        capture_running=context.capture_runs.is_running(),
    )


def _read_guiding(context: ControlContext) -> GuidingStatus:
    """Read the saved guider models, and the guiding going on now.

    It first takes in what the guider measured since the last read
    (`live_guiding.poll`), and stores none of it.

    Returns
    -------
    status : `GuidingStatus`
        The reading.
    """
    from wayfindinglib.observatory.control import live_guiding

    live_guiding.poll(context)
    return GuidingStatus(
        calibration=context.active_guider_calibration(),
        spectrum_analysis=context.active_guiding_spectrum_analysis(),
        plate_scale_arcsec_per_px=context.guider_plate_scale_arcsec_per_px(),
        live=context.live_guiding.status(
            camera_gain=_value_or_none(lambda: hardware_operations.guide_camera_gain(context))
        ),
    )


def _read_session(context: ControlContext) -> NightSessionState:
    """Read the night that the telescope runs by itself.

    Returns
    -------
    state : `NightSessionState`
        ``offline`` when the telescope computer cannot be reached.

    Raises
    ------
    ConfigurationError
        For a context no `Observatory` set up.
    """
    if context.read_session is None:
        raise ConfigurationError("The night is read through an Observatory.")
    return context.read_session()


def _value_or_none(read: Callable[[], Any]) -> Any:
    """Read one device value, or give `None` when the device cannot answer.

    Returns
    -------
    value : `Any`
        The value.
    """
    try:
        return read()
    except (AstrometricsError, OSError, *hardware_operations.INDI_ERRORS) as error:
        logger.debug("A safety device did not answer: %s", error)
        return None


def _read_safety(context: ControlContext) -> SafetyStatus:
    """Read who may command, the safety rules, the weather and the enclosure.

    The screens ask this to know which buttons work, so a weather sensor or
    an enclosure that does not answer leaves only its own value empty.

    Returns
    -------
    status : `SafetyStatus`
        The reading.
    """
    from wayfindinglib.data_access.safety_policy_reader import get_safety_rule_set

    return SafetyStatus(
        rule_set=get_safety_rule_set(context.butler),
        assessment=_value_or_none(lambda: hardware_operations.refresh_safety_assessment(context)),
        enclosure=context.active_enclosure(),
        enclosure_state=_value_or_none(lambda: hardware_operations.enclosure_state(context)),
        delegation_policy=context.delegation_policy(),
    )


def _read_equipment(context: ControlContext) -> EquipmentStatus:
    """Read the equipment in use, the site and the connected devices.

    Returns
    -------
    status : `EquipmentStatus`
        The reading. ``indi_devices`` is empty when the active mount does
        not use INDI.
    """
    from wayfindinglib.observatory.control import equipment_activation

    diagnostics = context.indi_diagnostics
    return EquipmentStatus(
        telescope=context.active_telescope(),
        camera=context.active_camera(),
        guide_scope=context.active_guide_scope(),
        guide_camera=context.active_guide_camera(),
        camera_profiles=equipment_activation.list_camera_profiles(context.config, context.astrometrics),
        configuration=equipment_activation.get_equipment_configuration(context.config),
        observer_location=context.observer_location(),
        commissioning_runs=context.butler.get_all("commissioning_run"),
        indi_devices=diagnostics.get_devices() if diagnostics else [],
    )


def _read_device_properties(context: ControlContext) -> dict[str, dict[str, Any]]:
    """Read every raw value of every connected INDI device.

    Returns
    -------
    properties : `dict` [`str`, `dict`]
        Device name to its values. Empty when the active mount does not use
        INDI.
    """
    diagnostics = context.indi_diagnostics
    if diagnostics is None:
        return {}
    return {name: diagnostics.get_properties(name) for name in diagnostics.get_devices()}


def read_observatory_status(context: ControlContext, parts: Sequence[str] | None = None) -> ObservatoryStatus:
    """Read what is happening at the observatory now.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the drivers, the storage and the configuration.
    parts : `~collections.abc.Sequence` [`str`], optional
        The parts to read (`STATUS_PARTS`). Every part but
        ``device_properties`` when omitted.

    Returns
    -------
    status : `ObservatoryStatus`
        The parts read. The others are `None`.

    Raises
    ------
    InvalidArgumentError
        If `parts` names a part that does not exist.
    """
    from wayfindinglib.observatory.control.remote_sync import read_remote_status

    wanted = [part for part in STATUS_PARTS if part != "device_properties"] if parts is None else list(parts)
    unknown = [part for part in wanted if part not in STATUS_PARTS]
    if isinstance(parts, str) or unknown:
        raise InvalidArgumentError(f"parts may name: {', '.join(STATUS_PARTS)}.")
    readers: dict[str, Callable[[ControlContext], Any]] = {
        "run": _read_run,
        "mount": _read_mount,
        "imaging": _read_imaging,
        "guiding": _read_guiding,
        "safety": _read_safety,
        "equipment": _read_equipment,
        "remote": read_remote_status,
        "session": _read_session,
        "device_properties": _read_device_properties,
    }
    return ObservatoryStatus(**{part: readers[part](context) for part in wanted})
