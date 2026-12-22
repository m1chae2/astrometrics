"""Purpose: List the library's targets, for `TargetCatalog.query`.

Description: `query_targets` gives the targets that pass the filters, as a
page. `angular_separation_deg` is its distance on the sky.

Everything here only reads. Nothing is marked as changed, so a later save
never writes a target because it was looked at.
"""

from datetime import UTC, datetime
from typing import Any

from astrometricslib.foundation.errors import InvalidArgumentError


def _iso(timestamp: float | None) -> str | None:
    """Write a Unix time as an ISO 8601 UTC string.

    Returns
    -------
    text : `str` or `None`
        The time, or `None` if there is none.
    """
    return datetime.fromtimestamp(timestamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if timestamp else None


def angular_separation_deg(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    """Give the angle between two sky positions, in degrees.

    Parameters
    ----------
    ra1, dec1, ra2, dec2 : `float`
        The two positions, in degrees.

    Returns
    -------
    separation : `float`
        The great-circle angle between them.
    """
    import math

    first, second = math.radians(dec1), math.radians(dec2)
    delta = math.radians(ra1 - ra2)
    cosine = math.sin(first) * math.sin(second) + math.cos(first) * math.cos(second) * math.cos(delta)
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


TARGET_ORDERS = ("newest", "name", "separation")
"""The orders `query_targets` sorts by, besides the stored order."""


def query_targets(
    targets: list[Any],
    config: Any,
    *,
    text: str | None = None,
    configuration: Any = None,
    near: Any = None,
    radius: Any = None,
    has_frames: bool | None = None,
    order_by: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> Any:
    """Pick the targets that pass every filter, as a page.

    Parameters
    ----------
    targets : `list` [`Target`]
        Every target, in stored order.
    config : `AppConfiguration`
        The settings, for the camera profiles.
    text : `str`, optional
        Keep targets whose id or common name contains this text, ignoring
        case.
    configuration : `ObservatoryConfiguration`, optional
        Keep targets with light frames taken with this equipment.
    near : `~astropy.coordinates.SkyCoord` or `object`, optional
        The center of a circle on the sky: a position, or a target or star
        that has one. Targets with no position are left out.
    radius : `~astropy.units.Quantity`, optional
        The circle's radius, an angle. Given with ``near``.
    has_frames : `bool`, optional
        Keep only the targets that do (or do not) have frames.
    order_by : `str`, optional
        ``"newest"`` (by the last light frame taken), ``"name"`` or
        ``"separation"`` (nearest the circle's center first). Left out,
        the stored order.
    limit : `int` or `None`, optional
        The most targets to return. `None` returns every match, and 0 none,
        only the ``total``.
    offset : `int`, optional
        How many matches to skip first.

    Returns
    -------
    targets : `Page` [`Target`]
        The matching targets.

    Raises
    ------
    InvalidArgumentError
        If a circle is incomplete, ``order_by="separation"`` has no circle,
        ``order_by`` is unknown, or ``limit`` or ``offset`` is out of range.
    """
    from astrometricslib.foundation.arguments import check_choice, check_limit
    from astrometricslib.models.page import Page
    from astrometricslib.pipelines.shared.equipment import frame_matches
    from astrometricslib.pipelines.shared.star_catalog_queries import sky_circle

    check_limit(limit, 0, None)
    check_limit(offset, 0, None, name="offset", allow_none=False)
    if order_by is not None:
        check_choice("order_by", order_by, TARGET_ORDERS)
    circle = sky_circle(near, radius)
    if order_by == "separation" and circle is None:
        raise InvalidArgumentError("order_by='separation' needs near and radius.")
    kept: list[tuple[Any, float, str]] = []
    for target in targets:
        if text and text.lower() not in f"{target.id} {target.name}".lower():
            continue
        if has_frames is not None and bool(target.frames) != has_frames:
            continue
        lights = list(target.frames)
        if configuration is not None and not any(
            frame_matches(frame, configuration, config) for frame in lights
        ):
            continue
        separation = 0.0
        if circle is not None:
            if target.sky is None:
                continue
            separation = angular_separation_deg(
                circle[0], circle[1], float(target.sky.ra.deg), float(target.sky.dec.deg)
            )
            if separation > circle[2]:
                continue
        stamps = [frame.capture._started_unix for frame in lights if frame.capture._started_unix]
        kept.append((target, separation, _iso(max(stamps)) or "" if stamps else ""))
    if order_by == "name":
        kept.sort(key=lambda item: item[0].id.lower())
    elif order_by == "separation":
        kept.sort(key=lambda item: item[1])
    elif order_by == "newest":
        kept.sort(key=lambda item: item[2], reverse=True)
    return Page.of([item[0] for item in kept], offset=offset, limit=limit)
