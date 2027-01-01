"""Purpose: Answer where things are in the sky, for ``wayfinder.planner.sky``.

Description: The owner functions behind the sky object of planning:

* `get_visibility`: where objects are at one moment or over a span, with the
  night's twilight and Moon for a span (`visibility_report` does the sums).
* `get_panels`: the panel centers of a mosaic grid around an object
  (`mosaic_tasks`).

Nothing here is stored, and nothing talks to hardware.
"""

from collections.abc import Sequence
from typing import Any

from astropy.coordinates import EarthLocation
from astropy.time import Time
from pydantic import ValidationError

from astrometricslib import ObservatoryConfiguration, SkyPosition, StellarObject, Target
from astrometricslib.arguments import TimeInput, check_include
from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.astronomy.solar_system import body_position, is_body
from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog
from wayfindinglib.data_access.equipment_settings_file import active_horizon_zones
from wayfindinglib.models.planning.framing import MosaicPanel
from wayfindinglib.models.planning.sky_source import SkySource
from wayfindinglib.models.planning.visibility import HorizonZone, VisibilityReport
from wayfindinglib.observation.planning.planning_context import PlanningContext

__all__ = ["get_panels", "get_visibility"]


def _as_sky_object(
    item: Target | StellarObject | SkyPosition | dict[str, Any],
) -> Target | StellarObject | SkySource:
    """Stand a bare sky point in for a star, so it reads like the others.

    Parameters
    ----------
    item : `Target`, `StellarObject`, `SkyPosition` or `dict`
        An object asked about. A dictionary is a named point,
        ``{"id", "ra_deg", "dec_deg"}`` with ``"name"`` optional.

    Returns
    -------
    sky_object : `Target`, `StellarObject` or `SkySource`
        The item itself. A position becomes a sky source named by its
        coordinates; a dictionary becomes a sky source with its own id and
        name.
    """
    if isinstance(item, dict):
        from wayfindinglib.observation.planning.visibility_report import sky_source_at_point

        return sky_source_at_point(item)
    if not isinstance(item, SkyPosition):
        return item
    name = f"{item.ra_deg:.4f} {item.dec_deg:+.4f}"
    return SkySource(id=name, name=name, common_name=name, ra=item.ra_deg, dec=item.dec_deg, type="star")


def _where_it_is(
    item: Target | StellarObject | SkyPosition | dict[str, Any], location: EarthLocation, moment: Time
) -> Target | StellarObject | SkyPosition | SkySource | dict[str, Any]:
    """Give a moving body of the solar system its place at a moment.

    No library holds a lasting position for the Sun, the Moon or a planet, so
    a target of that name with none stands where the body is at `moment`, as
    a slew to it does.

    Parameters
    ----------
    item : `Target`, `StellarObject`, `SkyPosition` or `dict`
        An object asked about.
    location : `EarthLocation`
        The site.
    moment : `Time`
        The moment.

    Returns
    -------
    sky_object : `SkySource` or the item's own type
        The body as a sky source, or the item itself for anything else.
    """
    if not (isinstance(item, Target) and item.sky is None and is_body(item.id)):
        return item
    place = body_position(item.id, location, moment)
    name = item.name or item.id
    return SkySource(
        id=item.id, name=name, common_name=name, ra=place.ra_deg % 360.0, dec=place.dec_deg, type="target"
    )


def _check_objects(objects: Sequence[Target | StellarObject | SkyPosition | dict[str, Any]] | None) -> None:
    """Refuse anything but targets, stars, positions and points as sky objects.

    Parameters
    ----------
    objects : `Sequence` or `None`
        The objects asked about.

    Raises
    ------
    InvalidArgumentError
        If ``objects`` is text, or an item is not a `Target`,
        `StellarObject`, `SkyPosition` or point dictionary.
    """
    if objects is None:
        return
    if isinstance(objects, str) or not isinstance(objects, Sequence):
        raise InvalidArgumentError("objects must be a list of Target, StellarObject or SkyPosition objects.")
    wrong = [
        repr(item) for item in objects if not isinstance(item, Target | StellarObject | SkyPosition | dict)
    ]
    if wrong:
        raise InvalidArgumentError(
            "Each object must be a Target, a StellarObject or a SkyPosition; turn a name into one with "
            "astrometrics.targets.resolve(name).",
            details={"objects": wrong[:5]},
        )


def get_visibility(
    context: PlanningContext,
    objects: Sequence[Target | StellarObject | SkyPosition | dict[str, Any]] | None = None,
    time: TimeInput | None = None,
    until: TimeInput | None = None,
    step_min: float | None = None,
    include: Sequence[str] = (),
    minimum_altitude_deg: float = 0.0,
    horizon_zones: Sequence[HorizonZone] = (),
    clear_only: bool = False,
) -> VisibilityReport:
    """Say where objects are in the sky, at one moment or over a span.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    objects : `Sequence`, optional
        Each a `Target`, `StellarObject`, `SkyPosition` or point `dict`.
        Every library target, highest first, when omitted. A `Target` with no
        position that names the Sun, the Moon or a planet stands where the
        body is at ``time``.
    time : `TimeInput`, optional
        The moment, or the start of the span. Now when omitted.
    until : `TimeInput`, optional
        The end of the span. Omit it for one moment.
    step_min : `float`, optional
        Minutes between rows of a span, at least 1. Defaults to 30.
    include : `Sequence` [`str`], optional
        ``"meridian"`` and, for a span, ``"samples"``.
    minimum_altitude_deg : `float`, optional
        The lowest altitude that counts as clear.
    horizon_zones : `Sequence` [`HorizonZone`], optional
        Blocked parts of the sky. Those saved for the equipment in use when
        omitted.
    clear_only : `bool`, optional
        Keep only the objects clear of the horizon limit at ``time``.

    Returns
    -------
    report : `VisibilityReport`
        The site, the horizon limit, one entry per object, and for a span
        the night itself. Times are UTC.

    Raises
    ------
    InvalidArgumentError
        If an object is not a target or star, a time cannot be read, a
        span-only argument comes without ``until``, a zone is not valid, or
        the span is too long or too crowded.
    """
    from wayfindinglib.observation.planning import visibility_report

    _check_objects(objects)
    sections = check_include(include, visibility_report.INCLUDE_SECTIONS)
    try:
        zones = [
            HorizonZone.model_validate(zone) for zone in horizon_zones or active_horizon_zones(context.config)
        ]
    except ValidationError as error:
        raise InvalidArgumentError(
            "Each horizon zone needs azimuth_start_deg, azimuth_end_deg and min_clear_altitude_deg.",
            details={"error": str(error)},
        ) from error
    start = visibility_report.to_astropy_time(time, "time")
    end = visibility_report.to_astropy_time(until, "until") if until is not None else None
    if objects is not None:
        location = context.sky_engine.location
        objects = [_where_it_is(item, location, start) for item in objects]
    resolved = visibility_report.resolve_sky_objects(
        context.sky_engine, None if objects is None else [_as_sky_object(item) for item in objects]
    )
    report = visibility_report.build_visibility_report(
        context.sky_engine,
        resolved,
        start,
        end,
        step_min,
        sections,
        minimum_altitude_deg,
        zones,
        0.0,
        get_equipment_catalog(context.config).active_telescope(),
    )
    if clear_only:
        report.objects = [entry for entry in report.objects if entry.clear]
    if objects is None:
        report.objects.sort(key=lambda entry: entry.altitude_deg, reverse=True)
    return report


def get_panels(
    context: PlanningContext,
    center: Target | StellarObject | SkyPosition | dict[str, Any],
    rows: int = 1,
    cols: int = 1,
    overlap_pct: float = 0.0,
    rotation_deg: float = 0.0,
    configuration: ObservatoryConfiguration | None = None,
) -> list[MosaicPanel]:
    """Work out the center of each panel of a mosaic grid.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    center : `Target`, `StellarObject`, `SkyPosition` or `dict`
        The object, position or named point at the grid center.
    rows, cols : `int`, optional
        The grid size.
    overlap_pct : `float`, optional
        How much neighboring panels overlap, from 0 to under 100.
    rotation_deg : `float`, optional
        How far the camera is turned, in degrees east of north.
    configuration : `ObservatoryConfiguration`, optional
        The equipment whose field of view sets the spacing. The configured
        sensor and focal length when omitted.

    Returns
    -------
    panels : `list` [`MosaicPanel`]
        One panel per grid cell, row by row.

    Raises
    ------
    InvalidArgumentError
        If the center has no position, or the grid, overlap or rotation is
        out of range.
    """
    from wayfindinglib.observation.planning.mosaic_tasks import calculate_panels
    from wayfindinglib.observation.planning.visibility_report import _object_coordinates

    _check_objects([center])
    center = _as_sky_object(center)
    coordinates = _object_coordinates(center)
    if coordinates is None:
        raise InvalidArgumentError(f"{center.id} has no sky position.", details={"center": center.id})
    ra_deg, dec_deg = coordinates
    return calculate_panels(
        context.config, ra_deg, dec_deg, rows, cols, overlap_pct, configuration, rotation_deg
    )
