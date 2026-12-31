"""Purpose: Work out what to fill in on the telescope computer.

Description: What depends on your equipment comes from the equipment the app
knows: the guide camera, the guide scope and the filters. The names of the
devices come from the Ekos profile on the telescope computer. How PHD2 guides
is a choice kept here as tuned values; it goes into a PHD2 profile that the
app makes, never into one that is there.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from astrometricslib import FilterType
from astrometricslib.parameters import (
    EquipmentKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.drivers.guide_pulses import GUIDE_RATE_ARCSEC_PER_S
from wayfindinglib.drivers.phd2.calibration_step import calibration_step_milliseconds
from wayfindinglib.shared.camera_profiles import find_camera
from wayfindinglib.shared.frame_sharing import normalize_filter

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "PHD2_DEC_AGGRESSION",
    "PHD2_DEC_FAST_SWITCH",
    "PHD2_GUIDE_EXPOSURE_MS",
    "values",
]

PHD2_DEC_AGGRESSION = TunedParameter(
    name="wayfinding.phd2_dec_aggression",
    default=0.65,
    unit="fraction",
    description="Share of each declination error that PHD2 corrects, in a profile the app makes.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.MOUNT}),
)
"""Share of each declination error that PHD2 corrects (PHD2 shows 65 %).

The declination axis of the mount has play in its gears. With PHD2's 100 % a
correction overshoots across the play and the next one comes back. Set on
30 December 2026; not yet checked under the stars."""

PHD2_DEC_FAST_SWITCH = TunedParameter(
    name="wayfinding.phd2_dec_fast_switch",
    default=0,
    unit="1 on, 0 off",
    description="Whether PHD2 turns round at once after a large declination error.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.MOUNT}),
)
"""PHD2's "fast switch" for large declination errors, off for a mount with
play, for the same reason as `PHD2_DEC_AGGRESSION`."""

PHD2_GUIDE_EXPOSURE_MS = TunedParameter(
    name="wayfinding.phd2_guide_exposure_ms",
    default=2000,
    unit="ms",
    description="Exposure of a guide picture, in a PHD2 profile the app makes.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.TELESCOPE}),
)
"""Exposure of a guide picture. Long enough to average the seeing, which
otherwise moves the star faster than the mount can follow."""

_NO_DEVICE = (None, "", "--")
"""How Ekos says that a train has no device of a kind."""


def values(context: ControlContext, status: Mapping[str, Any]) -> dict[str, Any]:
    """Give the values to fill in, keeping those found before.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the equipment and the ports.
    status : `~collections.abc.Mapping`
        What the telescope computer holds (``pi_setup.py status``).

    Returns
    -------
    values : `dict`
        ``phd2`` and ``filters``, each only when it can be worked out, now or
        before.
    """
    found = dict(status.get("values") or {})
    phd2 = _phd2(context, status.get("trains") or [])
    if phd2:
        found["phd2"] = phd2
    filters = _filters(status.get("filters") or {})
    if filters:
        found["filters"] = filters
    return found


def _phd2(context: ControlContext, trains: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """Give the values of a PHD2 profile for the guide camera and the mount.

    Returns
    -------
    values : `dict` or `None`
        `None` without a guide camera, or without a train of Ekos that has it
        and a mount.
    """
    guide = context.active_guide_camera()
    optics = context.active_guide_scope() or context.active_telescope()
    if guide is None or optics is None:
        return None
    for train in trains:
        camera, mount = train.get("camera"), train.get("mount")
        if camera in _NO_DEVICE or mount in _NO_DEVICE:
            continue
        found = find_camera(context.astrometrics, camera)
        if found is None or found.name != guide.name:
            continue
        focal_length_mm = round(optics.focal_length_mm)
        scale_arcsec_per_px = 206.265 * guide.pixel_size_um / focal_length_mm
        guide_rate = resolve_parameter(GUIDE_RATE_ARCSEC_PER_S).value
        return {
            "name": optics.name,
            "camera": camera,
            "mount": mount,
            "focal_length_mm": focal_length_mm,
            "pixel_size_um": guide.pixel_size_um,
            "exposure_ms": int(resolve_parameter(PHD2_GUIDE_EXPOSURE_MS).value),
            # On the equator, where PHD2 is calibrated.
            "calibration_step_ms": calibration_step_milliseconds(guide_rate, scale_arcsec_per_px, 0.0),
            "dec_aggression": float(resolve_parameter(PHD2_DEC_AGGRESSION).value),
            "dec_fast_switch": int(resolve_parameter(PHD2_DEC_FAST_SWITCH).value),
            "indi_port": context.config.get_indi_port(),
            "phd2_port": context.config.get_phd2_remote_port(),
        }
    return None


def _filters(wheels: Mapping[str, Sequence[str]]) -> dict[str, Any] | None:
    """Give the grating slots of a filter wheel and its Luminance slot.

    Parameters
    ----------
    wheels : `~collections.abc.Mapping`
        The slot names of each wheel, as you named them in Ekos.

    Returns
    -------
    filters : `dict` or `None`
        ``wheel``, ``gratings`` and ``luminance``; `None` without a wheel that
        has both.
    """
    grating, clear = normalize_filter(FilterType.SPEC), normalize_filter(FilterType.L)
    for wheel, names in wheels.items():
        gratings = [name for name in names if name and normalize_filter(name) == grating]
        luminance = next((name for name in names if name and normalize_filter(name) == clear), None)
        if gratings and luminance:
            return {"wheel": wheel, "gratings": gratings, "luminance": luminance}
    return None
