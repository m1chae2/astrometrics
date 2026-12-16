"""Purpose: Gather the stars and targets the Planetarium draws in a sky region.

Description: `ObservationPlanning.query_sources` calls these functions. They
turn the library's targets, the library's own stars, and the stars found by
online catalogs into `SkySource` records.

The rules applied here:

* A target is drawn with its stacked image. A target with no stack uses its
  longest LIGHT frame instead (or its longest frame of any kind when it has
  no LIGHT frames), so the map still has a picture to show.
* A target carries its catalog size (SIMBAD's major axis), when the library
  has one, so the map can draw the object at its true size.
* A target or star whose position cannot be read, or whose right ascension
  or declination is exactly zero (never set), is left out.
* A star with a real catalog magnitude fainter than ``limiting_magnitude``
  or brighter than ``magnitude_min`` is left out. A star with no catalog
  magnitude (missing, zero or instrumental) is kept only when
  ``include_stars_without_catalog_magnitude`` is `True` and no
  ``magnitude_min`` is given. Targets are never filtered by magnitude.

The library's own stars are read as indexed summary rows, never as full
records, because loading every star in a wide region in full takes seconds on
a large library.
"""

import logging
from datetime import UTC, datetime
from typing import Any

from astrometricslib import FilterType, StellarObject, Target
from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.models.planning.sky_source import SkySource
from wayfindinglib.models.planning.star_values import star_catalog_magnitude, star_position_degrees

logger = logging.getLogger(__name__)

__all__ = ["collect_sky_sources", "online_catalog_sources", "target_source"]


def _frame_seconds(frame: Any) -> float:
    """Read a frame's exposure time as a number.

    Returns
    -------
    float
        The exposure in seconds, or 0 when it is missing or not a number.
    """
    try:
        return float(getattr(frame, "exposure_s", 0) or 0.0)
    except ValueError, TypeError:
        return 0.0


def _is_spectrum(stack: Any) -> bool:
    """Say whether a stack is a spectrum, from its filter.

    Returns
    -------
    is_spectrum : `bool`
        `True` when the stack's filter is the library's spectroscopy filter.
    """
    return stack.filter.upper() in {FilterType.SPEC.value.upper(), FilterType.SPEC.name, "SPECTROSCOPY"}


def _newest_stack(target: Target, *, spectral: bool) -> Any | None:
    """Pick a target's newest stack of one kind that has a file.

    Parameters
    ----------
    target : `Target`
        The target.
    spectral : `bool`
        `True` for the spectral stacks, `False` for the image stacks.

    Returns
    -------
    stack : `StackConfigurationResult` or `None`
        The stack whose stacking summary is the latest (a stack with no
        summary counts as oldest, and of two equal ones the later entry
        wins), or `None` when there is none.
    """
    newest: Any = None
    newest_time = datetime.min.replace(tzinfo=UTC)
    for stack in target.stacks:
        if not stack.stacked_image or _is_spectrum(stack) != spectral:
            continue
        summary = stack.quality.stacking
        made_at = newest_time
        if summary is not None:
            made_at = summary.created_at
            if made_at.tzinfo is None:
                made_at = made_at.replace(tzinfo=UTC)
        if newest is None or made_at >= newest_time:
            newest, newest_time = stack, made_at
    return newest


def _display_image(target: Target) -> str | None:
    """Choose the image the map shows for a target.

    Returns
    -------
    path : `str` or `None`
        The newest image stack, else the longest LIGHT frame (or the longest
        frame of any kind when there are no LIGHT frames), else `None`.
    """
    stack = _newest_stack(target, spectral=False)
    if stack is not None:
        return stack.stacked_image
    if not target.frames:
        return None
    light_frames = [frame for frame in target.frames if frame.role == "LIGHT"]
    longest = max(light_frames or target.frames, key=_frame_seconds)
    return longest.path or None


def target_source(target: Target, is_global: bool = False) -> SkySource | None:
    """Describe a target as a sky source.

    Parameters
    ----------
    target : `Target`
        The target.
    is_global : `bool`, optional
        Whether it came from an online catalog rather than the library.

    Returns
    -------
    source : `SkySource` or `None`
        The target, or `None` when its coordinates cannot be read or are
        not set.
    """
    if not target.ra or not target.dec:
        return None
    try:
        ra_deg = target.ra_deg
        dec_deg = target.dec_deg
    except (InvalidArgumentError, ValueError, TypeError) as error:
        logger.warning("Failed to parse coordinates for target '%s': %s", target.id, error)
        return None
    stacked_image = _display_image(target)
    name = target.common_name or target.id
    return SkySource(
        id=target.id,
        ra=ra_deg,
        dec=dec_deg,
        name=name,
        common_name=name,
        has_spectra=_newest_stack(target, spectral=True) is not None,
        has_photometry=bool(stacked_image),
        type="target",
        is_global=is_global,
        stacked_image=stacked_image,
        field_of_view=target.field_of_view,
        major_axis_arcmin=target.major_axis_arcmin,
    )


def _keeps_star(
    magnitude: float | None,
    known_magnitude: bool,
    limiting_magnitude: float | None,
    include_stars_without_catalog_magnitude: bool,
    magnitude_min: float | None = None,
) -> bool:
    """Apply the magnitude limits to one star.

    Returns
    -------
    bool
        `True` when the star should be drawn.
    """
    if known_magnitude:
        if magnitude_min is not None and magnitude < magnitude_min:
            return False
        return limiting_magnitude is None or magnitude <= limiting_magnitude
    # A star with no real magnitude cannot pass a lower magnitude limit.
    return include_stars_without_catalog_magnitude and magnitude_min is None


def _library_star_sources(
    sky: Any,
    ra_deg: float,
    dec_deg: float,
    radius_deg: float,
    limiting_magnitude: float | None,
    include_stars_without_catalog_magnitude: bool,
    magnitude_min: float | None = None,
) -> list[SkySource]:
    """Read the library's own stars in a region as sky sources.

    Returns
    -------
    sources : `list` [`SkySource`]
        The stars that pass the magnitude limits. Single-frame photometry
        detections are never included.
    """
    only_catalog_magnitudes = not include_stars_without_catalog_magnitude
    stars = sky._astrometrics.stars.query(
        ra_deg=ra_deg,
        dec_deg=dec_deg,
        radius_deg=radius_deg,
        # Without uncataloged stars, the database can skip every star that
        # is too faint or has no catalog magnitude.
        magnitude_max=limiting_magnitude if only_catalog_magnitudes else None,
        has_catalog_magnitude=True if only_catalog_magnitudes else None,
    )
    sources = []
    for star in stars:
        # A star with either coordinate exactly zero has no position saved
        # yet, so there is nowhere to draw it.
        position = star_position_degrees(star)
        if position is None:
            continue
        magnitude = star_catalog_magnitude(star)
        if not _keeps_star(
            magnitude,
            magnitude is not None,
            limiting_magnitude,
            include_stars_without_catalog_magnitude,
            magnitude_min,
        ):
            continue
        name = star.name or star.id
        sources.append(
            SkySource(
                id=star.id,
                ra=position[0],
                dec=position[1],
                name=name,
                common_name=name,
                spectral_type=(star.catalog.spectral_type if star.catalog is not None else None) or "",
                magnitude=magnitude,
                has_spectra=bool(star.spectra),
                has_photometry=star.light_curve is not None,
                type="star",
            )
        )
    return sources


def collect_sky_sources(
    sky: Any,
    ra_deg: float,
    dec_deg: float,
    radius_deg: float,
    include_stars: bool,
    include_online: bool,
    limiting_magnitude: float | None,
    include_stars_without_catalog_magnitude: bool,
    include_targets: bool = True,
    magnitude_min: float | None = None,
) -> list[SkySource]:
    """Gather the targets, and optionally stars, inside a sky region.

    Parameters
    ----------
    sky : `SkyEngine`
        The sky engine, which holds the `Astrometrics` handle.
    ra_deg, dec_deg : `float`
        The region's center, in degrees.
    radius_deg : `float`
        The region's radius, in degrees.
    include_stars : `bool`
        Add the library's own stars.
    include_online : `bool`
        Add SIMBAD's objects in the region that the library does not hold.
    limiting_magnitude : `float` or `None`
        Faintest catalog magnitude to keep. `None` keeps every star.
    include_stars_without_catalog_magnitude : `bool`
        Keep stars that have no real catalog magnitude.
    include_targets : `bool`, optional
        List the library's targets. Defaults to `True`.
    magnitude_min : `float` or `None`, optional
        Brightest catalog magnitude to keep. Stars with no catalog
        magnitude are then left out.

    Returns
    -------
    sources : `list` [`SkySource`]
        Library targets first, then library stars, then online objects
        (marked ``is_global``).
    """
    from wayfindinglib.tasks.planning_tasks import resolution_operations

    found = resolution_operations.get_sources(
        sky, ra_deg, dec_deg, radius_deg, include_catalog=include_online, include_stars=False
    )
    local_target_ids = (
        {target.id for target in sky._astrometrics.targets.query(include_empty=True).items}
        if include_online
        else set()
    )

    targets: list[SkySource] = []
    online: list[Any] = []
    for item in found:
        if isinstance(item, Target) and (not include_online or item.id in local_target_ids):
            source = target_source(item) if include_targets else None
            if source is not None:
                targets.append(source)
        else:
            online.append(item)

    stars = (
        _library_star_sources(
            sky,
            ra_deg,
            dec_deg,
            radius_deg,
            limiting_magnitude,
            include_stars_without_catalog_magnitude,
            magnitude_min,
        )
        if include_stars
        else []
    )

    known_ids = {source.id for source in targets} | {source.id for source in stars}
    online_sources: list[SkySource] = []
    for item in online:
        if item.id in known_ids:
            continue
        if isinstance(item, Target):
            source = target_source(item, is_global=True)
        else:
            source = _online_star_source(item, None)
            if source is not None and not _keeps_star(
                item.magnitude,
                item.has_catalog_magnitude,
                limiting_magnitude,
                include_stars_without_catalog_magnitude,
                magnitude_min,
            ):
                source = None
        if source is not None:
            online_sources.append(source)
    return [*targets, *stars, *online_sources]


def _online_star_source(star: StellarObject, catalog_source: str | None) -> SkySource | None:
    """Describe a star from an online catalog as a sky source.

    Returns
    -------
    source : `SkySource` or `None`
        The star, marked global, or `None` when it has no position.
    """
    try:
        position = star_position_degrees(star)
    except ValueError, TypeError:
        logger.warning("Online catalog star %s has an unreadable position", star.id)
        return None
    if position is None:
        return None
    ra_deg, dec_deg = position
    name = star.name or star.id
    return SkySource(
        id=star.id,
        ra=ra_deg,
        dec=dec_deg,
        name=name,
        common_name=name,
        spectral_type=star.spectral_type,
        magnitude=star.magnitude if isinstance(star.magnitude, int | float) else None,
        type="star",
        is_global=True,
        catalog_source=catalog_source,
    )


def online_catalog_sources(
    sky: Any,
    ra_deg: float,
    dec_deg: float,
    radius_deg: float,
    enabled_driver_names: list[str],
    magnitude_limit: float | None,
) -> tuple[list[SkySource], bool, list[str]]:
    """Ask the enabled online catalog drivers for the stars in a region.

    Parameters
    ----------
    sky : `SkyEngine`
        The sky engine, which holds the catalog drivers.
    ra_deg, dec_deg : `float`
        The region's center, in degrees.
    radius_deg : `float`
        The region's radius, in degrees.
    enabled_driver_names : `list` [`str`]
        The drivers to ask, such as ``["deep_stars"]``.
    magnitude_limit : `float` or `None`
        Faintest magnitude wanted. Drivers that can use it fetch fewer
        stars.

    Returns
    -------
    sources : `list` [`SkySource`]
        One global source per star found, with ``catalog_source`` naming
        the driver. Nothing is saved to the library.
    truncated : `bool`
        True when a driver left stars out of its answer, so the list may be
        missing the faintest stars in the region.
    failed_catalogs : `list` [`str`]
        Names of the drivers whose query failed, so an empty list of
        sources is not mistaken for empty sky.
    """
    from wayfindinglib.tasks.planning_tasks import resolution_operations

    tagged, truncated, failed_catalogs = resolution_operations.get_online_catalog_sources(
        sky, ra_deg, dec_deg, radius_deg, enabled_driver_names, magnitude_limit
    )
    sources = []
    for driver_name, star in tagged:
        source = _online_star_source(star, driver_name)
        if source is not None:
            sources.append(source)
    return sources, truncated, failed_catalogs
