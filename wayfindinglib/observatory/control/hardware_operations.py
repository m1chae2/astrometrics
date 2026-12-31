"""Purpose: Commands and reads for the observatory hardware.

Description: The mount, filter wheel, focuser, cameras and enclosure
operations behind `observatory.mount`, `observatory.imaging`,
`observatory.guiding`, `observatory.safety` and `observatory.equipment`. Each
function takes the shared `ControlContext`, which supplies the device drivers,
the configuration and the delegation policy.

A command first checks that the capability it belongs to is
`AUTHORITATIVE` in the delegation policy, so this app never moves
hardware it has not been given. A read makes no such check.

The device drivers are `async`. These functions run each driver call to
completion with `asyncio.run`, because the `observatory` methods are plain
synchronous calls.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import re
import threading
import time
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from astropy.coordinates import SkyCoord
from astropy.time import Time
from pydantic import ValidationError

from astrometricslib import FilterType, SkyPosition
from astrometricslib.exceptions import (
    AstrometricsError,
    ConfigurationError,
    HardwareError,
    InvalidArgumentError,
    NotFoundError,
    PermissionDeniedError,
)
from wayfindinglib.astronomy.coordinate_transforms import (
    current_epoch_to_icrs,
    earth_location,
    icrs_to_current_epoch,
)
from wayfindinglib.astronomy.solar_system import body_position, is_body, is_lost_body
from wayfindinglib.data_access.safety_policy_reader import get_safety_rule_set
from wayfindinglib.data_access.site_profile_reader import (
    configured_observer_location,
    require_observer_location,
)
from wayfindinglib.data_access.telescope_options import typed_filter_names, write_wheel_names
from wayfindinglib.drivers.indi.coordinate_utils import equatorial_place
from wayfindinglib.drivers.indi.pyindi_compatibility import INDI_ERRORS
from wayfindinglib.drivers.request_time import keeps_request_time
from wayfindinglib.drivers.unsafe_motion import MONITOR_MODE_REFUSAL
from wayfindinglib.models.control_status import MountControlStatus
from wayfindinglib.models.planning.star_values import star_position_degrees
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.shared.frame_sharing import normalize_filter

if TYPE_CHECKING:
    from astrometricslib import StellarObject, Target
    from wayfindinglib.drivers.interfaces.camera_driver import CameraCooling, CameraPicture
    from wayfindinglib.models.equipment_and_site.enclosure import EnclosureState
    from wayfindinglib.models.policy.safety import SafetyAssessment, SensorReadings
    from wayfindinglib.observatory.control.context import ControlContext

logger = logging.getLogger(__name__)

_LAST_GUIDE_PULSE_SECONDS = 3.0
"""Wait after guiding stops, before a park. PHD2's longest pulse is 2.5 s by
default."""

PULSE_DIRECTIONS = {
    "north": "N",
    "south": "S",
    "east": "E",
    "west": "W",
    "n": "N",
    "s": "S",
    "e": "E",
    "w": "W",
}
"""Guide pulse directions as callers name them, to the driver's initial."""


def _run_sync(coroutine: Coroutine[Any, Any, Any]) -> Any:
    """Run an async driver call to completion from synchronous code.

    ``asyncio.run`` cannot start while this thread already runs an event loop,
    as it does in a Jupyter notebook. The call then runs on its own loop in a
    short-lived worker thread, and this thread waits for the result. The thread
    gets a copy of the context, which holds the time the command was given
    (`wayfindinglib.drivers.request_time`).

    Parameters
    ----------
    coroutine : `Coroutine`
        The driver call.

    Returns
    -------
    result : `Any`
        The call's result.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(contextvars.copy_context().run, asyncio.run, coroutine).result()


def require_authoritative(context: ControlContext, capability: ObservatoryCapability) -> None:
    """Refuse a command unless `capability` is `AUTHORITATIVE`.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the saved delegation policy.
    capability : `ObservatoryCapability`
        The capability the command belongs to.

    Raises
    ------
    PermissionDeniedError
        If `capability` is not currently `AUTHORITATIVE`.
    """
    if not context.delegation_policy().is_authoritative(capability):
        raise PermissionDeniedError(
            f"Command requires {capability.value} to be AUTHORITATIVE, but it is not. "
            "Promote this capability (or call observatory.safety.set_mode('control')) before "
            "commanding hardware."
        )


def _require_not_monitor_mode(context: ControlContext) -> None:
    """Refuse a write that belongs to no capability while the app only watches.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the saved delegation policy.

    Raises
    ------
    PermissionDeniedError
        If no capability at all is `AUTHORITATIVE`.
    """
    if not any(map(context.delegation_policy().is_authoritative, ObservatoryCapability)):
        raise PermissionDeniedError(MONITOR_MODE_REFUSAL)


def _require_accepted(accepted: object, command: str) -> None:
    """Refuse a device command that the driver did not accept.

    Parameters
    ----------
    accepted : `object`
        What the driver returned; a false value means it refused.
    command : `str`
        What was asked for, such as ``"park"``, for the message.

    Raises
    ------
    HardwareError
        If `accepted` is false.
    """
    if not accepted:
        raise HardwareError(f"The device did not accept the {command} command.")


def mount_status(context: ControlContext) -> MountControlStatus:
    """Read the mount's position and tracking. A read.

    There is no authority check for a read. The ambient temperature and
    humidity come with it, because the same session read refreshes them.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the drivers.

    Returns
    -------
    status : `MountControlStatus`
        The mount's reading.

    Notes
    -----
    ``ra_deg`` and ``dec_deg`` are ICRS (J2000), the frame of catalog
    stars, library targets and plate solutions, so they can be compared
    with them directly. The mount itself reports the current-epoch frame
    (JNow); `mount_position_to_icrs` converts it. A position or angle the
    mount does not know yet (such as ``"Unknown"``) is `None`.
    """
    mount = _run_sync(context.mount_driver.get_status())
    raw_status = getattr(context.driver, "status", {})
    ra_deg, dec_deg = mount_position_to_icrs(mount.ra, mount.dec, Time.now())
    return MountControlStatus(
        ra_deg=ra_deg,
        dec_deg=dec_deg,
        altitude_deg=_parse_mount_coordinate(mount.altitude),
        azimuth_deg=_parse_mount_coordinate(mount.azimuth),
        temperature=raw_status.get("TEMPERATURE", "-"),
        humidity=raw_status.get("HUMIDITY", "-"),
        tracking_status=mount.tracking_status,
        connection_status=mount.connection_status,
        target_name=mount.target_name,
        pier_side=mount.pier_side,
        track_mode=mount.track_mode,
    )


def current_filter(context: ControlContext) -> str | None:
    """Read the filter in the beam now. A read.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the filter wheel driver.

    Returns
    -------
    filter_name : `str` or `None`
        The filter's name; `None` when there is no wheel or it does not say.
    """
    return _run_sync(context.filter_wheel_driver.get_current_filter())


def camera_reading(context: ControlContext) -> tuple[str, str]:
    """Read the main camera's sensor temperature and activity. A read.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the camera driver and the session.

    Returns
    -------
    temperature, camera_status : `tuple` [`str`, `str`]
        The sensor temperature as text such as ``"-10.0°C"`` (``"-"`` if
        unknown), and what the camera is doing, such as ``"Idle"``.
    """
    temperature_c = _run_sync(context.camera_driver.get_sensor_temperature_c())
    raw_status = getattr(context.driver, "status", {})
    temperature = f"{temperature_c:.1f}°C" if temperature_c is not None else "-"
    return temperature, raw_status.get("CAMERA_STATUS", "Idle")


def mount_position_to_icrs(ra_text: str, dec_text: str, obstime: Time) -> tuple[float | None, float | None]:
    """Convert the position a mount reports from JNow to ICRS (J2000) degrees.

    Mount drivers report the current-epoch frame (JNow: the true equator
    and equinox of the date). Catalog stars, library targets and plate
    solutions use ICRS, which differs by the precession since 2000 (about
    0.36 degrees in 2026). Converting here lets everything downstream
    compare the mount with the catalog in one frame.

    Parameters
    ----------
    ra_text : `str`
        The reported Right Ascension in hours, as a plain number or as
        hours, minutes and seconds (``"5° 35′ 17.3″"`` or ``"5:35:17.3"``).
    dec_text : `str`
        The reported Declination in degrees, in the same forms.
    obstime : `Time`
        The time of the reading, which defines the current epoch.

    Returns
    -------
    ra_deg, dec_deg : `tuple` [`float` or `None`, `float` or `None`]
        The ICRS position in degrees. If either input cannot be read (for
        example ``"Unknown"``), both are `None`.
    """
    ra_hours = _parse_mount_coordinate(ra_text)
    dec_deg = _parse_mount_coordinate(dec_text)
    if ra_hours is None or dec_deg is None:
        return None, None
    # One bad field must not fail the whole status of the telescope.
    place = equatorial_place(ra_hours, dec_deg)
    if place is None:
        return None, None
    ra_hours, dec_deg = place
    icrs_ra_deg, icrs_dec_deg = current_epoch_to_icrs((ra_hours * 15.0) % 360.0, dec_deg, obstime)
    return float(icrs_ra_deg) % 360.0, float(icrs_dec_deg)


def _mount_frame_position(position: SkyPosition) -> tuple[float, float]:
    """Convert an ICRS (J2000) position to the frame mount drivers take.

    Parameters
    ----------
    position : `SkyPosition`
        An ICRS position, as catalogs, targets and plate solutions give it.

    Returns
    -------
    ra_hours, dec_deg : `tuple` [`float`, `float`]
        The current-epoch (JNow) position: Right Ascension in hours and
        Declination in degrees.
    """
    current_ra_deg, current_dec_deg = icrs_to_current_epoch(position.ra_deg, position.dec_deg, Time.now())
    return current_ra_deg / 15.0, current_dec_deg


def _parse_mount_coordinate(text: str | None) -> float | None:
    """Read a mount coordinate given as a plain number or as sexagesimal text.

    Parameters
    ----------
    text : `str` or `None`
        Such as ``"5.5"``, ``"5:30:00"`` or ``"5° 30′ 0.0″"``.

    Returns
    -------
    value : `float` or `None`
        The value in the text's own unit (hours or degrees), or `None` if
        it holds no number (for example ``"Unknown"`` or ``"-"``).
    """
    stripped = (text or "").strip()
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", stripped):
        return float(stripped)
    return _parse_dms_degrees(stripped)


def sky_position_from(value: SkyPosition | dict[str, Any]) -> SkyPosition:
    """Turn ``{"ra_deg": ..., "dec_deg": ...}`` into a `SkyPosition`.

    Parameters
    ----------
    value : `SkyPosition` or `dict`
        A position, or a dictionary with its fields.

    Returns
    -------
    position : `SkyPosition`
        The position.

    Raises
    ------
    InvalidArgumentError
        If the dictionary is not a valid position.
    """
    if isinstance(value, SkyPosition):
        return value
    try:
        return SkyPosition.model_validate(value)
    except ValidationError as error:
        raise InvalidArgumentError(
            f'{value!r} is not a sky position: use {{"ra_deg": ..., "dec_deg": ...}}. {error}'
        ) from error


def solar_system_body(destination: object) -> str | None:
    """Say which body of the solar system a destination names, if any.

    Parameters
    ----------
    destination : `object`
        As for `resolve_destination`.

    Returns
    -------
    name : `str` or `None`
        The id of a target, or the text itself, when it is the Sun, the Moon
        or a planet.
    """
    from astrometricslib import Target

    name = destination.id if isinstance(destination, Target) else destination
    return name if isinstance(name, str) and is_body(name) else None


def resolve_destination(
    context: ControlContext,
    destination: str | Target | StellarObject | SkyCoord | SkyPosition | dict[str, Any],
) -> SkyPosition:
    """Turn a slew destination into a sky position.

    The Sun, the Moon and the planets move, so their position is worked out
    for this moment. One that a library target has stored is not used.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the target catalog.
    destination : `Any`
        A library target, a star, a `SkyCoord` or `SkyPosition`, a target id
        (library code only) or ``{"ra_deg": ..., "dec_deg": ...}``.

    Returns
    -------
    position : `SkyPosition`
        Where to point.

    Raises
    ------
    NotFoundError
        If a target id names no library target.
    InvalidArgumentError
        If the target or star has no coordinates yet, or it is a moving body
        that `body_position` does not know, such as Pluto or a comet.

    Notes
    -----
    Raises `ConfigurationError` for a body of the solar system when the
    observatory's site is not set.
    """
    from astrometricslib import StellarObject

    body = solar_system_body(destination)
    if body is not None:
        site = require_observer_location(context.config)
        location = earth_location(site["latitude"], site["longitude"], site["elevation"])
        place = body_position(body, location, Time.now())
        return SkyPosition(ra_deg=place.ra_deg % 360.0, dec_deg=place.dec_deg)
    if isinstance(destination, SkyPosition):
        return destination
    if isinstance(destination, SkyCoord):
        sky = destination.icrs
        return SkyPosition(ra_deg=float(sky.ra.deg) % 360.0, dec_deg=float(sky.dec.deg))
    if isinstance(destination, dict):
        return sky_position_from(destination)
    if isinstance(destination, StellarObject):
        position = star_position_degrees(destination)
        if position is None:
            raise InvalidArgumentError(f"Star '{destination.id}' has no sky position yet.")
        return SkyPosition(ra_deg=position[0] % 360.0, dec_deg=position[1])
    target = destination
    if isinstance(destination, str):
        target = context.astrometrics.targets.get(destination)
        if target is None:
            raise NotFoundError(f"Target '{destination}' not found in library")

    if is_lost_body(target.id):
        raise InvalidArgumentError(
            f"Target '{target.id}' has no coordinates: it moves, and the app cannot work out where it is now."
        )
    if target.sky is None:
        raise InvalidArgumentError(
            f"Target '{target.id}' has no coordinates yet — it hasn't been plate-solved."
        )

    return SkyPosition(ra_deg=float(target.sky.ra.deg) % 360.0, dec_deg=float(target.sky.dec.deg))


@keeps_request_time
def slew(
    context: ControlContext,
    position: SkyPosition,
    *,
    solar_filter: bool = False,
    track_mode: str = "SIDEREAL",
) -> None:
    """Slew the mount to a sky position.

    Requires `MOUNT_CONTROL` to be `AUTHORITATIVE`. If this app has a
    capture run going, it is stopped and its exposure aborted first (see
    `stop_own_capture`).

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver and the policy.
    position : `SkyPosition`
        Where to point, in ICRS (J2000). It is converted to the mount's
        current-epoch frame (JNow) before it is sent.
    solar_filter : `bool`, optional
        Whether the person confirmed that a solar filter is attached.
    track_mode : `str`, optional
        How to follow the target, as for `MountDriver.slew`.

    Notes
    -----
    Raises `HardwareError` if the mount does not accept the slew, and
    `UnsafeMotionError` if it is not known to be safe.
    """
    require_authoritative(context, ObservatoryCapability.MOUNT_CONTROL)
    stop_own_capture(context)
    context.mount_commands += 1
    _require_accepted(
        _run_sync(
            context.mount_driver.slew(
                *_mount_frame_position(position), solar_filter=solar_filter, track_mode=track_mode
            )
        ),
        "slew",
    )


TRACK_MODES = {"sun": "SOLAR", "moon": "LUNAR"}
"""The bodies that mounts have a speed of their own for."""


@keeps_request_time
def slew_to(
    context: ControlContext,
    destination: Target | StellarObject | SkyCoord,
    *,
    solar_filter: bool = False,
) -> None:
    """Slew the mount to a destination, without centering it.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver, the policy and the target catalog.
    destination : `Target`, `StellarObject` or `SkyCoord`
        Where to point. A target named after the Sun, the Moon or a planet
        means its position now.
    solar_filter : `bool`, optional
        Whether the person confirmed that a solar filter is attached.
    """
    body = (solar_system_body(destination) or "").strip().lower()
    position = resolve_destination(context, destination)
    slew(context, position, solar_filter=solar_filter, track_mode=TRACK_MODES.get(body, "SIDEREAL"))


SLEW_WAIT_TIMEOUT_SECONDS = 300.0
"""The longest `wait_for_slew_end` waits for a slew to end, in seconds."""

SLEW_DONE_LOOKS = 2
"""Looks in a row that must find the mount not slewing."""

SLEW_POLL_SECONDS = 0.5
"""Seconds between two looks at the mount while a slew ends. The first look
comes this long after the command, so the mount has set itself to slewing."""


def wait_for_slew_end(
    context: ControlContext,
    timeout_s: float = SLEW_WAIT_TIMEOUT_SECONDS,
    stops_before: int | None = None,
    stop_flag: threading.Event | None = None,
) -> bool:
    """Wait until the mount says its slew is done.

    Looks at the mount every `SLEW_POLL_SECONDS`, and takes the slew as done
    when two looks in a row say so (a mount can drop out of slewing for a
    moment when a new command replaces the old one). A mount that never says
    done is a status, not an error: the wait ends after `timeout_s`, one
    warning is logged, and the caller goes on.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver and the count of stops.
    timeout_s : `float`, optional
        The longest wait, in seconds.
    stops_before : `int`, optional
        The count of stops when the slew began. A later one ends the wait.
        The count now when omitted.
    stop_flag : `threading.Event`, optional
        Ends the wait when it is set.

    Returns
    -------
    arrived : `bool`
        `True` when the mount reported the slew done. `False` on a timeout,
        when `observatory.mount.stop` was called or when `stop_flag` was set.
    """
    deadline = time.monotonic() + timeout_s
    still_looks = 0
    if stops_before is None:
        stops_before = context.motion_stop.count
    while not context.motion_stop.is_set(stops_before):
        if stop_flag is None:
            time.sleep(SLEW_POLL_SECONDS)
        elif stop_flag.wait(SLEW_POLL_SECONDS):
            return False
        still_looks = 0 if _run_sync(context.mount_driver.is_slewing()) else still_looks + 1
        if still_looks >= SLEW_DONE_LOOKS:
            return True
        if time.monotonic() >= deadline:
            logger.warning("The mount was still slewing after %.0f s; going on without waiting.", timeout_s)
            return False
    return False


def sync_mount(context: ControlContext, position: SkyPosition) -> None:
    """Tell the mount it is pointing at a plate-solved position.

    Gated on `PLATE_SOLVE_ALIGNMENT`, not `MOUNT_CONTROL`: a sync corrects
    the mount's own pointing model after a plate solve, which is the
    alignment capability's job.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver and the policy.
    position : `SkyPosition`
        The solved position, in ICRS (J2000). It is converted to the
        mount's current-epoch frame (JNow) before it is sent.

    Notes
    -----
    Raises `HardwareError` if the mount does not accept the sync.
    """
    require_authoritative(context, ObservatoryCapability.PLATE_SOLVE_ALIGNMENT)
    context.mount_commands += 1
    _require_accepted(_run_sync(context.mount_driver.sync(*_mount_frame_position(position))), "sync")


def _stop_guiding_for_park(context: ControlContext) -> None:
    """Stop PHD2 and let its last pulse end, so that it cannot spoil a park.

    A guide pulse that reaches the mount during a park can end the move of
    one axis, and the mount still calls itself parked. On 2026-12-29 that
    left the declination axis 29 degrees from home.

    When another program is in charge of the guiding, its guide loop is not
    the app's to stop. A guider that does not answer never holds up a park.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the guiding driver.
    """
    from wayfindinglib.drivers.phd2.guiding_driver import Phd2GuidingDriver

    if not context.delegation_policy().is_authoritative(ObservatoryCapability.AUTOGUIDING):
        return
    driver = context.guiding_driver if context.has_guiding_driver else None
    if not isinstance(driver, Phd2GuidingDriver):
        return
    try:
        # "" says that PHD2 answers and does not guide.
        was_guiding = driver.guiding_state() != ""
        if driver.stop_guiding() and was_guiding:
            time.sleep(_LAST_GUIDE_PULSE_SECONDS)
    except (AstrometricsError, OSError) as error:
        logger.warning("PHD2 did not stop guiding before the park: %s", error)


@keeps_request_time
def park(context: ControlContext) -> None:
    """Park the mount. Requires `MOUNT_CONTROL` to be `AUTHORITATIVE`.

    If this app has a capture run going, it is stopped and its exposure
    aborted first (see `stop_own_capture`). Guiding is stopped as well (see
    `_stop_guiding_for_park`). It returns once the mount has taken the park.
    `park_watch` follows it from there, and parks again when it fails on the
    way.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver and the policy.

    Notes
    -----
    Raises `HardwareError` if the mount does not accept the park command.
    """
    require_authoritative(context, ObservatoryCapability.MOUNT_CONTROL)
    stop_own_capture(context)
    _stop_guiding_for_park(context)
    context.motion_stop.set(by_park=True)
    context.mount_commands += 1
    _require_accepted(_run_sync(context.mount_driver.park()), "park")
    context.park_watch.begin(context)


@keeps_request_time
def unpark(context: ControlContext) -> None:
    """Unpark the mount. Requires `MOUNT_CONTROL` to be `AUTHORITATIVE`.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver and the policy.

    Notes
    -----
    Raises `HardwareError` if the mount does not accept the unpark command.
    """
    require_authoritative(context, ObservatoryCapability.MOUNT_CONTROL)
    context.mount_commands += 1
    _require_accepted(_run_sync(context.mount_driver.unpark()), "unpark")


@keeps_request_time
def set_tracking(context: ControlContext, on: bool) -> None:
    """Turn mount tracking on or off. Requires `MOUNT_CONTROL`.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver and the policy.
    on : `bool`
        `True` to track.

    Notes
    -----
    Raises `HardwareError` if the mount does not accept the tracking
    command.
    """
    require_authoritative(context, ObservatoryCapability.MOUNT_CONTROL)
    context.mount_commands += 1
    _require_accepted(_run_sync(context.mount_driver.set_tracking(on)), "tracking")


@keeps_request_time
def follow_the_stars(context: ControlContext) -> None:
    """Set the mount back to the pace of the stars, before Ekos takes over.

    After a look at the Sun or the Moon the mount keeps their pace, and Ekos
    does not change it. The app's own slews set the pace themselves. Nothing
    is sent to a mount that has the right pace or knows only one.

    Requires `MOUNT_CONTROL` to be `AUTHORITATIVE`.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver and the policy.

    Notes
    -----
    Raises `HardwareError` if the mount keeps the other pace, because every
    long exposure of the night would show trails.
    """
    require_authoritative(context, ObservatoryCapability.MOUNT_CONTROL)
    _require_accepted(_run_sync(context.mount_driver.follow_the_stars()), "sidereal tracking")


@keeps_request_time
def manual_move(context: ControlContext, direction: str, start: bool = True) -> None:
    """Start or stop a manual mount move. Requires `MOUNT_CONTROL`.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver and the policy.
    direction : `str`
        ``"north"``, ``"south"``, ``"east"`` or ``"west"``.
    start : `bool`, optional
        `True` to start moving, `False` to stop.

    Notes
    -----
    Raises `HardwareError` if the mount does not accept the move command.
    """
    require_authoritative(context, ObservatoryCapability.MOUNT_CONTROL)
    context.mount_commands += 1
    _require_accepted(_run_sync(context.mount_driver.move(direction, start)), "move")


@keeps_request_time
def stop_mount(context: ControlContext) -> None:
    """Stop all mount motion and any centering run. Needs `MOUNT_CONTROL`.

    The centering loop (``observatory.mount.slew(center=True)``) stops before
    its next step. Monitor mode refuses a stop too (user decision of
    2026-10-24, issue #95, decision U4), so the check comes before anything
    else, and a refused stop changes nothing.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver and the policy.

    Notes
    -----
    Raises `PermissionDeniedError` unless `MOUNT_CONTROL` is
    `AUTHORITATIVE`. Raises `HardwareError` if the mount does not accept
    the abort command.
    """
    require_authoritative(context, ObservatoryCapability.MOUNT_CONTROL)
    context.motion_stop.set()
    context.mount_commands += 1
    _require_accepted(_run_sync(context.mount_driver.abort_motion()), "stop")


def set_slew_rate(context: ControlContext, rate: int) -> None:
    """Choose the mount's slew rate. Requires `MOUNT_CONTROL`.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver and the policy.
    rate : `int`
        Index into the mount's list of slew rates.

    Notes
    -----
    Raises `HardwareError` if the mount does not accept the rate.
    """
    require_authoritative(context, ObservatoryCapability.MOUNT_CONTROL)
    _require_accepted(_run_sync(context.mount_driver.set_slew_rate(rate)), "slew rate")


def set_filter(context: ControlContext, filter_name: str) -> None:
    """Turn the filter wheel to a filter.

    Requires `CAPTURE_ORCHESTRATION`: changing filters is part of setting
    up a capture.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the filter wheel driver and the policy.
    filter_name : `str`
        The filter name, or a name the wheel can match to one.

    Raises
    ------
    NotFoundError
        If `filter_name` matches no filter on the wheel.
    HardwareError
        If the wheel fails to turn.
    """
    require_authoritative(context, ObservatoryCapability.CAPTURE_ORCHESTRATION)

    known_filters = _run_sync(context.filter_wheel_driver.get_names())
    resolved_name = _run_sync(context.filter_wheel_driver.resolve_name(filter_name))
    if known_filters and not resolved_name:
        resolved_name = equivalent_filter_name(filter_name, known_filters)

    if known_filters and not resolved_name:
        raise NotFoundError(f"Filter '{filter_name}' not recognized. Available: {known_filters}")

    final_name = resolved_name if resolved_name else filter_name
    success = _run_sync(context.filter_wheel_driver.set_position(final_name))
    if not success:
        raise HardwareError(f"Filter change to '{final_name}' failed at hardware level")


def equivalent_filter_name(filter_name: str, known_filters: list[str]) -> str | None:
    """Find the wheel slot that names the same filter in another spelling.

    The wheel driver matches a short name to a long one ("L" to
    "Luminance"). This covers the other direction ("Luminance" to a slot
    called "L"), using the library's one rule for filter spellings.

    Parameters
    ----------
    filter_name : `str`
        The requested filter.
    known_filters : `list` [`str`]
        The names the wheel reports.

    Returns
    -------
    name : `str` or `None`
        The wheel's own name for the filter, or `None` if no slot matches.
    """
    wanted = normalize_filter(filter_name)
    for known_filter in known_filters:
        if known_filter and normalize_filter(known_filter) == wanted:
            return known_filter
    return None


def wheel_slot(context: ControlContext, filter_type: FilterType, names: list[str]) -> str | None:
    """Find the wheel's own name for a planned filter.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the equipment's filter settings.
    filter_type : `FilterType`
        The planned filter.
    names : `list` [`str`]
        The names the wheel reports.

    Returns
    -------
    name : `str` or `None`
        The slot's name. With two slots for one filter, the one that the
        active equipment's filter settings name. `None` when the wheel has no
        such filter. Also for "no filter": KStars calls an empty slot
        ``None``, and a picture without a filter leaves the wheel alone.
    """
    if filter_type is FilterType.NONE:
        return None
    wanted = normalize_filter(filter_type)
    found = [name for name in names if name and normalize_filter(name) == wanted]
    if len(found) < 2:
        return found[0] if found else None
    setups = context.config.get_observatory_setups()
    setup = setups.setup_named(setups.active_setup_name or "")
    preferred = list(setup.filter_names) if setup is not None else []
    if not preferred:
        preferred = typed_filter_names(context.config)
    folded = [name.casefold() for name in preferred]
    return next((name for name in found if name.casefold() in folded), found[0])


def read_filter_names(context: ControlContext) -> list[str] | None:
    """Read the wheel's slot names, without failing, and keep them.

    The kept names serve while the telescope is off (`telescope_options`).
    Names of the built-in test telescope are not kept.

    Returns
    -------
    names : `list` [`str`] or `None`
        `None` when they cannot be read.
    """
    try:
        names = filter_names(context) or None
    except (AstrometricsError, OSError, *INDI_ERRORS) as error:
        logger.info("The filter wheel's names could not be read: %s", error)
        return None
    library = getattr(getattr(context, "butler", None), "library_path", None)
    if names and isinstance(library, Path) and not context.is_simulated:
        write_wheel_names(library, names)
    return names


def move_focuser(context: ControlContext, steps: int) -> None:
    """Move the focuser by a number of steps. Requires `AUTOFOCUS`.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the focuser driver and the policy.
    steps : `int`
        Steps to move; the sign gives the direction.

    Notes
    -----
    Raises `HardwareError` if the focuser does not accept the move.
    """
    require_authoritative(context, ObservatoryCapability.AUTOFOCUS)
    _require_accepted(_run_sync(context.focuser_driver.move_relative(steps)), "focuser move")


def filter_names(context: ControlContext) -> list[str]:
    """List the filter wheel's slot names. A read.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the filter wheel driver.

    Returns
    -------
    filter_names : `list` [`str`]
        The name of each slot, in order.
    """
    return _run_sync(context.filter_wheel_driver.get_names())


def focuser_position(context: ControlContext) -> int:
    """Read the focuser's position. A read.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the focuser driver.

    Returns
    -------
    position : `int`
        The focuser position in steps.
    """
    return _run_sync(context.focuser_driver.get_position())


def pulse(context: ControlContext, direction: str, duration_ms: float) -> bool:
    """Send one guide pulse to the mount.

    Gated on `AUTOGUIDING`, not `MOUNT_CONTROL`: whoever does the guiding
    owns the pulses, whoever owns slewing and parking.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver and the policy.
    direction : `str`
        ``"north"``, ``"south"``, ``"east"`` or ``"west"`` (or the
        initial, ``"N"``, ``"S"``, ``"E"``, ``"W"``). Sent to the mount
        driver as the initial.
    duration_ms : `float`
        Pulse length in milliseconds.

    Returns
    -------
    success : `bool`
        `True` if the pulse command was accepted.

    Raises
    ------
    InvalidArgumentError
        If `direction` is not one of the four directions.
    """
    require_authoritative(context, ObservatoryCapability.AUTOGUIDING)
    axis = PULSE_DIRECTIONS.get(direction.strip().lower())
    if axis is None:
        raise InvalidArgumentError(
            f"Unknown guide direction {direction!r}. Use north, south, east or west.",
            details={"direction": direction},
        )
    return _run_sync(context.mount_driver.pulse_guide(axis, duration_ms))


def capture_image(context: ControlContext, exposure_s: float) -> Any:
    """Take one exposure with the main camera.

    Requires `CAPTURE_ORCHESTRATION`.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the camera driver and the policy.
    exposure_s : `float`
        Exposure length in seconds.

    Returns
    -------
    result : `Any`
        The camera driver's exposure result.
    """
    require_authoritative(context, ObservatoryCapability.CAPTURE_ORCHESTRATION)
    return _run_sync(context.camera_driver.expose(exposure_s))


def abort_exposure(context: ControlContext) -> bool:
    """Cancel the exposure the main camera is taking.

    No authority check: callers use it only to end a run this app
    started (`stop_own_capture`, and a run that sees its own stop flag).

    Parameters
    ----------
    context : `ControlContext`
        Supplies the camera driver.

    Returns
    -------
    success : `bool`
        `True` if the abort command was sent.
    """
    return _run_sync(context.camera_driver.abort_exposure())


def stop_own_capture(context: ControlContext) -> bool:
    """Stop the capture run this app started.

    The run tells Ekos, which takes the pictures. A run started by another
    program (Ekos, for example) is never touched.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the list of runs.

    Returns
    -------
    stopped : `bool`
        `True` if a run was going and was asked to stop, `False` if none
        was going.
    """
    # The run tells Ekos, which would take an abort of the camera from
    # elsewhere for a fault.
    return context.capture_runs.request_stop()


def stop_capture(context: ControlContext) -> None:
    """Stop the capture run this app started. Requires `CAPTURE_ORCHESTRATION`.

    Monitor mode refuses a stop too, whether or not a run is going (the
    same rule as `stop_mount`, decision of 2026-10-24, issue #95), so the
    check comes before anything else. When no run is going nothing is sent
    to the camera.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the list of runs, the camera driver and the policy.

    Notes
    -----
    Raises `PermissionDeniedError` unless `CAPTURE_ORCHESTRATION` is
    `AUTHORITATIVE`.
    """
    require_authoritative(context, ObservatoryCapability.CAPTURE_ORCHESTRATION)
    stop_own_capture(context)


def check_camera_cooling_command(context: ControlContext) -> None:
    """Refuse a command of a camera's cooling while the app only watches.

    The cooling belongs to no capability, like the cooler settings of
    `set_device_property`: any capability that is `AUTHORITATIVE` allows it.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the delegation policy.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode.
    """
    _require_not_monitor_mode(context)


def camera_cooling(context: ControlContext, device: str | None = None) -> CameraCooling | None:
    """Read the cooling of the cooled camera. A read.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the camera driver.
    device : `str`, optional
        The camera. `None` picks the main cooled camera.

    Returns
    -------
    cooling : `CameraCooling` or `None`
        `None` when there is no cooled camera.
    """
    return _run_sync(context.camera_driver.read_cooling(device))


def set_camera_temperature(context: ControlContext, device: str, temperature_c: float) -> None:
    """Set the temperature a camera's cooler holds.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the camera driver and the policy.
    device : `str`
        The camera.
    temperature_c : `float`
        In degrees Celsius.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode and `HardwareError` if the
    camera does not take it.
    """
    check_camera_cooling_command(context)
    _require_accepted(
        _run_sync(context.camera_driver.set_temperature(device, temperature_c)), "set temperature"
    )


def set_camera_ramp_slope(context: ControlContext, device: str, slope_c_per_min: float) -> None:
    """Set how fast a camera's driver may change its temperature.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the camera driver and the policy.
    device : `str`
        The camera.
    slope_c_per_min : `float`
        Degrees Celsius per minute; 0 is as fast as possible.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode and `HardwareError` if the
    camera does not take it.
    """
    check_camera_cooling_command(context)
    _require_accepted(
        _run_sync(context.camera_driver.set_ramp_slope(device, slope_c_per_min)), "temperature ramp"
    )


def set_camera_cooler(context: ControlContext, device: str, on: bool) -> None:
    """Switch a camera's cooler on or off.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the camera driver and the policy.
    device : `str`
        The camera.
    on : `bool`
        `True` to switch it on.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode and `HardwareError` if the
    camera does not take it.
    """
    check_camera_cooling_command(context)
    _require_accepted(_run_sync(context.camera_driver.set_cooler(device, on)), "cooler")


def guide_expose(context: ControlContext, exposure_s: float, gain: float | None = None) -> Any:
    """Take one exposure with the guide camera.

    Requires `AUTOGUIDING`, like a guide pulse, because a guide exposure
    only matters as part of guiding.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the guide camera driver and the policy.
    exposure_s : `float`
        Exposure length in seconds.
    gain : `float`, optional
        Camera gain to set first. `None` leaves it alone.

    Returns
    -------
    result : `Any`
        The guide camera driver's exposure result.
    """
    require_authoritative(context, ObservatoryCapability.AUTOGUIDING)
    return _run_sync(context.guide_camera_driver.expose(exposure_s, gain=gain))


def capture_guide_frame(context: ControlContext, exposure_s: float, gain: float | None = None) -> None:
    """Take one guide camera exposure as a device action (`AUTOGUIDING`).

    Parameters
    ----------
    context : `ControlContext`
        Supplies the guide camera driver and the policy.
    exposure_s : `float`
        Exposure length in seconds.
    gain : `float`, optional
        Camera gain to set first. `None` leaves it alone.

    Notes
    -----
    Raises `HardwareError` if the guide camera does not start the exposure.
    """
    _require_accepted(guide_expose(context, exposure_s, gain=gain), "guide exposure")


def capture_guide_picture(
    context: ControlContext, exposure_s: float, gain: float | None, timeout_s: float
) -> CameraPicture:
    """Take one guide camera picture and bring it here (`AUTOGUIDING`).

    Parameters
    ----------
    context : `ControlContext`
        Supplies the guide camera driver and the policy.
    exposure_s : `float`
        Exposure length in seconds.
    gain : `float` or `None`
        Gain for this picture only. `None` keeps the camera's own.
    timeout_s : `float`
        The longest wait for the picture.

    Returns
    -------
    picture : `CameraPicture`
        The picture, in memory.

    Notes
    -----
    Raises `HardwareError` if the camera cannot be used or no picture
    arrives, and `ConflictError` if it is in use.
    """
    require_authoritative(context, ObservatoryCapability.AUTOGUIDING)
    return _run_sync(context.guide_camera_driver.capture_picture(exposure_s, gain, timeout_s))


def guide_image(context: ControlContext) -> Any:
    """Return the guide camera's last image. A read.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the guide camera driver.

    Returns
    -------
    image : `Any`
        The last image data the guide camera sent.
    """
    return _run_sync(context.guide_camera_driver.get_last_image())


def guide_camera_gain(context: ControlContext) -> float | None:
    """Read the gain the guide camera reports. A read.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver.

    Returns
    -------
    gain : `float` or `None`
        `None` when the driver cannot say or no guide camera reports a gain.
    """
    read = getattr(context.driver, "get_guide_camera_gain", None)
    return None if read is None else read()


def drain_external_pulses(context: ControlContext) -> list[dict[str, Any]]:
    """Return and clear the guide pulses another program sent.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the INDI session.

    Returns
    -------
    pulses : `list` [`dict`]
        Guide pulses seen since the last call, in the form
        `IndiInterface.drain_external_pulses` documents.
    """
    return context.driver.drain_external_pulses()


def connect(context: ControlContext) -> None:
    """Connect every device driver.

    The mount driver's `connect` opens the shared INDI session and switches
    on every device; the other drivers share that session, so their own
    `connect` only reports. Each driver connects on a best-effort basis. In
    monitor mode the session only listens and switches nothing on.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the drivers.
    """
    _run_sync(context.mount_driver.connect())
    _run_sync(context.focuser_driver.connect())
    _run_sync(context.filter_wheel_driver.connect())
    _run_sync(context.camera_driver.connect())
    _run_sync(context.guide_camera_driver.connect())
    _run_sync(context.enclosure_driver.connect())


def enclosure_state(context: ControlContext) -> EnclosureState:
    """Read the enclosure's motion state. A read.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the enclosure driver.

    Returns
    -------
    state : `EnclosureState`
        The current state (`UNKNOWN` if the driver cannot tell).
    """
    return _run_sync(context.enclosure_driver.get_state())


def _parse_dms_degrees(dms_string: str) -> float | None:
    """Read a degrees-minutes-seconds display string as decimal degrees.

    Parameters
    ----------
    dms_string : `str`
        A display value such as ``"45° 12′ 30.0″"``.

    Returns
    -------
    degrees : `float` or `None`
        The angle in degrees, or `None` if the string holds no three
        numbers (for example ``"Unknown"``).
    """
    numbers = re.findall(r"-?\d+(?:\.\d+)?", dms_string or "")
    if len(numbers) < 3:
        return None
    degrees, minutes, seconds = (float(number) for number in numbers[:3])
    sign = -1.0 if dms_string.strip().startswith("-") else 1.0
    return sign * (abs(degrees) + minutes / 60.0 + seconds / 3600.0)


def observer_location(context: ControlContext) -> dict[str, float] | None:
    """Return the observatory's location, from the mount or the configuration.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver and the configuration.

    Returns
    -------
    location : `dict` [`str`, `float`] or `None`
        ``latitude``, ``longitude`` and ``elevation``, or `None` if
        neither the mount nor the configuration gives one.
    """
    try:
        mount_location = _run_sync(context.mount_driver.get_observer_location())
    except (AstrometricsError, OSError, *INDI_ERRORS) as mount_error:
        logger.info("Mount did not report an observer location (%s); trying the configuration.", mount_error)
        mount_location = None
    if mount_location:
        return mount_location
    return configured_observer_location(context.config)


def assess_safety(
    context: ControlContext, readings: SensorReadings, now: datetime | None = None
) -> SafetyAssessment:
    """Judge sensor readings against the saved safety rules.

    The context's `SafetyMonitor` keeps the time of the last unsafe
    reading between calls, which is how a verdict waits before it turns
    safe again.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the saved rules and the safety monitor.
    readings : `SensorReadings`
        The weather readings.
    now : `datetime`, optional
        The time of the readings. Now when omitted.

    Returns
    -------
    assessment : `SafetyAssessment`
        The verdict, the rule that produced it, and how fresh it is.
    """
    rule_set = get_safety_rule_set(context.butler)
    return context.safety_monitor.evaluate(rule_set, readings, now or datetime.now(UTC))


def refresh_safety_assessment(context: ControlContext) -> SafetyAssessment:
    """Read the weather driver and judge the readings. A read.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the weather driver, the rules and the safety monitor.

    Returns
    -------
    assessment : `SafetyAssessment`
        The verdict for a fresh reading.
    """
    readings = _run_sync(context.weather_driver.get_readings())
    return assess_safety(context, readings)


@keeps_request_time
def set_device_property(
    context: ControlContext,
    device_name: str,
    property_name: str,
    value: Any = "On",
    element: str | None = None,
) -> None:
    """Set one raw INDI property element on a device, for diagnosis.

    Needs at least one capability to be `AUTHORITATIVE`. In monitor mode the
    app sends nothing (owner's decision of 2026-12-22, issue #185).

    Parameters
    ----------
    context : `ControlContext`
        Supplies the INDI session and the policy.
    device_name : `str`
        The INDI device.
    property_name : `str`
        The property to change.
    value : `Any`, optional
        The new value. ``"On"`` turns a switch element on.
    element : `str`, optional
        The element of the property to change.

    Raises
    ------
    ConfigurationError
        If the active mount does not use INDI. Its ``report`` is
        ``"status"``.
    NotFoundError
        If the device, the property or the element was not found.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode.
    """
    _require_not_monitor_mode(context)
    diagnostics = context.indi_diagnostics
    if diagnostics is None:
        raise ConfigurationError(
            "The active mount does not use INDI, so it has no INDI properties.", report="status"
        )
    # A new temperature or a cooler switch ends a warm-up before it is sent.
    context.camera_warm_up.before_device_write(context, device_name, property_name, value, element)
    if not diagnostics.set_property(device_name, property_name, value, element):
        raise NotFoundError(f"No element {element!r} of {property_name!r} on INDI device {device_name!r}.")
