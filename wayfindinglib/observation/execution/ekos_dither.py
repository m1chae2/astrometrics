"""Purpose: Set Ekos to dither for a night, and give your settings back.

Description: A dither is a small move of the telescope between pictures.
Whether Ekos dithers, how far and how often are options of KStars for the
whole night. How often is also written on each row of the plan
(`drivers.ekos.plan_files`), but Ekos 3.8.6 reads it there only after the
first dither of a job: each job it starts, or starts again, counts down from
the option ``DitherFrames``. So that option is set too.

Your own values are kept in a file on the telescope computer while ours
stand. They are saved once: a second send or a restarted app must not take
our values for yours. A value is put back only while it still holds what was
set, so a change you made by hand meanwhile stays.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from astrometricslib import ObservatoryConfiguration
from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.drivers.ekos.dbus_client import Call, DBusTransport
from wayfindinglib.drivers.guide_pulses import arcsec_to_pulse_ms
from wayfindinglib.models.policy.delegation import ObservatoryCapability

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["apply", "guide_pixels", "restore_left", "settle_seconds"]

logger = logging.getLogger(__name__)

_KSTARS = ("org.kde.kstars", "/KStars", "org.kde.kstars")
_TYPES = {
    "DitherEnabled": "b",
    "DitherFrames": "u",
    "DitherPixels": "d",
    "DitherSettle": "u",
    "RememberJobProgress": "b",
}
"""The options, each with its D-Bus type."""

_SETTLE_EXPOSURES = 3
"""Guide pictures the guider gets to finish a dither: one to see the error and
two corrections."""

_LONGEST_SETTLE_SECONDS = 10
"""The longest settle time set for a night."""

_USUAL_GUIDE_EXPOSURE_SECONDS = 2.0
"""The guide exposure assumed when Ekos does not give one."""

_FILE_NAME = "dither.json"

_GUIDE_EXPOSURE = (
    "org.kde.kstars",
    "/KStars/Ekos/Guide",
    "org.freedesktop.DBus.Properties",
    ("org.kde.kstars.Ekos.Guide", "exposure"),
)


def guide_pixels(context: ControlContext, main_pixels: float) -> float | None:
    """Turn a dither size from main camera pixels into guide camera pixels.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the two telescopes and cameras.
    main_pixels : `float`
        The size in pixels of the main camera.

    Returns
    -------
    pixels : `float` or `None`
        The same move on the sky in pixels of the guide camera, which is what
        the guider counts in. `None` when a record is missing.
    """
    telescope, camera = context.active_telescope(), context.active_camera()
    if telescope is None or camera is None:
        return None
    try:
        main = ObservatoryConfiguration(telescope=telescope, camera=camera).plate_scale_arcsec_per_px
        guide = context.guider_plate_scale_arcsec_per_px()
    except (AstrometricsError, AttributeError, TypeError, ValueError) as error:
        logger.info("The dither size could not be converted for the guider: %s", error)
        return None
    if not main or not guide:
        return None
    return round(main_pixels * main / guide, 2)


def settle_seconds(context: ControlContext, transport: DBusTransport, main_pixels: float) -> int:
    """Give the time the guider should hold its new place after a dither.

    Ekos's default limit for "settled" is wider than a small dither, so
    without a time the next picture can start while the telescope still moves.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the main telescope and camera.
    transport : `DBusTransport`
        Reaches the telescope computer.
    main_pixels : `float`
        The size of the dither in main camera pixels.

    Returns
    -------
    seconds : `int`
        The mount's time for the move at its guide rate, and three guide
        exposures, at most ten seconds.
    """
    exposure = _USUAL_GUIDE_EXPOSURE_SECONDS
    reply = transport.run([Call(*_GUIDE_EXPOSURE[:3], "Get", "ss", _GUIDE_EXPOSURE[3])])[0]
    if reply.ok and isinstance(reply.value, int | float) and reply.value > 0:
        exposure = float(reply.value)
    move = 0.0
    telescope, camera = context.active_telescope(), context.active_camera()
    if telescope is not None and camera is not None:
        try:
            main = ObservatoryConfiguration(telescope=telescope, camera=camera).plate_scale_arcsec_per_px
            move = arcsec_to_pulse_ms(main_pixels * main) / 1000.0
        except (AstrometricsError, AttributeError, TypeError, ValueError) as error:
            logger.debug("The time of the dither's move is not known: %s", error)
    return min(math.ceil(_SETTLE_EXPOSURES * exposure + move), _LONGEST_SETTLE_SECONDS)


def _get(transport: DBusTransport, names: list[str]) -> dict[str, Any] | None:
    """Read options of KStars.

    Returns
    -------
    values : `dict` or `None`
        By name; `None` when one cannot be read.
    """
    replies = transport.run([Call(*_KSTARS, "getOption", "s", (name,)) for name in names])
    if not all(reply.ok and reply.value is not None for reply in replies):
        return None
    return {name: reply.value for name, reply in zip(names, replies, strict=True)}


def _set(transport: DBusTransport, values: dict[str, Any]) -> None:
    """Change options of KStars. It sends no answer back."""
    calls = []
    for name, value in values.items():
        text = str(value).lower() if isinstance(value, bool) else f"{value:g}"
        calls.append(Call(*_KSTARS, "setOption", "sv", (name, _TYPES[name], text), no_reply=True))
    transport.run(calls)


def _same(first: Any, second: Any) -> bool:
    """Say whether two option values are equal.

    Returns
    -------
    same : `bool`
        Numbers may differ by rounding.
    """
    if isinstance(first, bool) or isinstance(second, bool):
        return first is second
    return abs(float(first) - float(second)) < 1e-6


def _path(context: ControlContext) -> str:
    """Give the file that keeps your values on the telescope computer.

    Returns
    -------
    path : `str`
        The path.
    """
    pictures = context.config.get_remote_pictures_path().rstrip("/")
    return str(PurePosixPath(pictures) / ".astrometrics-plans" / _FILE_NAME)


def _kept(transport: DBusTransport, path: str) -> dict[str, dict[str, Any]]:
    """Read what was saved and set.

    Returns
    -------
    kept : `dict`
        ``yours`` and ``set``, or nothing.
    """
    try:
        kept = json.loads(transport.read_file(path))
        return kept if "yours" in kept and "set" in kept else {}
    except AstrometricsError, OSError, ValueError, KeyError, TypeError:
        return {}


def apply(
    context: ControlContext,
    transport: DBusTransport,
    pixels: float | None = None,
    settle_s: int | None = None,
    *,
    every_n_frames: int | None,
    count_saved: bool = False,
) -> bool:
    """Set how Ekos dithers for a night, or switch dithering off.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the pictures folder.
    transport : `DBusTransport`
        Reaches the telescope computer.
    pixels : `float`, optional
        The size in guide camera pixels. `None` keeps the size Ekos has.
    settle_s : `int`, optional
        The settle time in seconds. A longer one of your own is kept.
    every_n_frames : `int` or `None`
        Dither after this many pictures. `None` switches dithering off, and
        the size and settle time are then left alone.
    count_saved : `bool`, optional
        Whether a job is to count the pictures already saved ("Remember job
        progress"), which a copy of a job needs.

    Returns
    -------
    applied : `bool`
        `False` when the options could not be read or set. The night then
        starts all the same.
    """
    wanted: dict[str, Any] = {"DitherEnabled": every_n_frames is not None}
    if every_n_frames is None:
        settle_s = None
    else:
        wanted["DitherFrames"] = every_n_frames
        if pixels is not None:
            wanted["DitherPixels"] = pixels
    if count_saved:
        wanted["RememberJobProgress"] = True
    context.night_session.dither_checked = False
    try:
        current = _get(transport, list(_TYPES))
        if current is None:
            logger.warning("Ekos's dither settings could not be read, so they are left as they are.")
            return False
        path = _path(context)
        kept = _kept(transport, path)
        yours, ours = {}, {**wanted}
        for name in _TYPES:
            still_ours = name in kept.get("set", {}) and _same(current[name], kept["set"][name])
            yours[name] = kept["yours"][name] if still_ours else current[name]
            if still_ours:
                ours.setdefault(name, kept["set"][name])
        if settle_s is not None:
            wanted["DitherSettle"] = ours["DitherSettle"] = max(settle_s, int(yours["DitherSettle"]))
        # Written first, so that a lost connection cannot lose your values.
        transport.write_files({path: json.dumps({"yours": yours, "set": ours})})
        _set(transport, wanted)
        found = _get(transport, list(wanted))
    except (AstrometricsError, OSError) as error:
        logger.warning("Ekos could not be set to dither: %s", error)
        return False
    if found is None or not all(_same(found[name], value) for name, value in wanted.items()):
        logger.warning("Ekos did not take the dither settings.")
        return False
    return True


def restore_left(context: ControlContext, transport: DBusTransport) -> None:
    """Give your dither settings back, if ours still stand.

    It does nothing in monitor mode, or once it has found nothing left. A
    computer that does not answer is tried again at the next call.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the pictures folder.
    transport : `DBusTransport`
        Reaches the telescope computer.
    """
    memory = context.night_session
    # `ending` covers a skip, which stops the schedule to load it again.
    if memory.dither_checked or memory.dither_sending or memory.ending:
        return
    if not context.delegation_policy().is_authoritative(ObservatoryCapability.CAPTURE_ORCHESTRATION):
        return
    try:
        path = _path(context)
        kept = _kept(transport, path)
        if kept:
            current = _get(transport, list(kept["set"]))
            if current is None:
                return
            back = {
                name: kept["yours"][name]
                for name, value in kept["set"].items()
                if _same(current[name], value) and not _same(current[name], kept["yours"][name])
            }
            if back:
                _set(transport, back)
                found = _get(transport, list(back))
                if found is None or not all(_same(found[name], value) for name, value in back.items()):
                    return
            transport.write_files({path: "{}"})
    except (AstrometricsError, OSError) as error:
        logger.debug("The dither settings could not be given back yet: %s", error)
        return
    memory.dither_checked = True
