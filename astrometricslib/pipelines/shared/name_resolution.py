"""Purpose: Turn the name of a sky object into where it is.

Description: `resolve_name` is the owner of `TargetCatalog.resolve`. It looks
the name up in four places, in order, and stops at the first that knows it:

1. the library's targets, by id or common name (ignoring case), when the
   target has a position;
2. the library's stars, by id or name, when the star has a position;
3. the catalogs on the disk: OpenNGC, the IAU star names and the Bright Star
   Catalogue;
4. SIMBAD, which gives an ICRS position at epoch J2000.

The answer is one `Resolution` that says which place knew the name.

`look_up_new_target` finds the position of a target that is about to be made.
It asks the same catalogs on the disk first, and SIMBAD only for a name they
do not hold.
"""

import logging
from collections.abc import Callable, Iterable
from typing import Any

from astropy.coordinates import SkyCoord

from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.resolution import Resolution
from astrometricslib.models.target import TargetCatalogValues
from astrometricslib.pipelines.shared import target_records

logger = logging.getLogger(__name__)

__all__ = ["look_up_new_target", "look_up_on_disk", "resolve_name"]


def _target_resolution(catalog: Any, name: str) -> Resolution | None:
    """Look a name up among the library's targets.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog's state.
    name : `str`
        The name.

    Returns
    -------
    resolution : `Resolution` or `None`
        The target with that id or common name that has a position, or
        `None`.
    """
    wanted = name.strip().casefold()
    for target in target_records.list_targets(catalog):
        if target.id.casefold() != wanted and target.name.casefold() != wanted:
            continue
        if target.sky is None:
            continue
        return Resolution(
            name=target.id,
            ra_deg=float(target.sky.ra.deg),
            dec_deg=float(target.sky.dec.deg),
            source="target",
            target=target,
        )
    return None


def _catalog_sky(star: Any) -> Any:
    """Give the catalog's position of a star that has no position of ours.

    An older catalog-identified star holds only the catalog's position.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    sky : `astropy.coordinates.SkyCoord` or `None`
        The catalog position, `None` when the star has no catalog values.
    """
    return star.catalog.sky if star.catalog is not None else None


def _star_resolution(storage: Any, name: str) -> Resolution | None:
    """Look a name up among the library's stars.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    name : `str`
        The name.

    Returns
    -------
    resolution : `Resolution` or `None`
        The first star with that id or name that has a position, or `None`.
    """
    matching_ids = list(storage.find_star_ids_by_name(name.strip()))
    if name in matching_ids:
        matching_ids.remove(name)
        matching_ids.insert(0, name)
    by_id = {star.id: star for star in storage.get_by_ids("stellar_catalog", matching_ids)}
    for star_id in matching_ids:
        star = by_id.get(star_id)
        position = None if star is None else (star.sky if star.sky is not None else _catalog_sky(star))
        if position is None:
            continue
        ra_deg, dec_deg = float(position.ra.deg), float(position.dec.deg)
        if ra_deg == 0.0 and dec_deg == 0.0:  # ruff: ignore[float-equality-comparison] -- 0, 0 means unset
            continue
        return Resolution(name=star.name or star.id, ra_deg=ra_deg, dec_deg=dec_deg, source="star", star=star)
    return None


def resolve_name(catalog: Any, storage: Any, name: str, simbad: Any) -> Resolution | None:
    """Find where a named object is: a target, a star, a catalog or SIMBAD.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog's state.
    storage : `AbstractCatalogAccess`
        The catalog storage, for the stars.
    name : `str`
        A target id or common name, a star name, or any name SIMBAD knows.
    simbad : `SimbadDriver`
        The SIMBAD driver to ask when nothing on the disk knows the name.

    Returns
    -------
    resolution : `Resolution` or `None`
        Where the object is and who knew the name, or `None` when neither the
        library nor SIMBAD knows it (or SIMBAD cannot be reached, which logs a
        warning).

    Raises
    ------
    InvalidArgumentError
        If ``name`` is empty.
    """
    from astrometricslib.pipelines.shared.target_position import (
        has_no_fixed_position,
        resolve_catalog_position,
    )

    if not isinstance(name, str) or not name.strip():
        raise InvalidArgumentError("resolve needs a non-empty name.")
    found = _target_resolution(catalog, name) or _star_resolution(storage, name)
    if found is not None:
        return found
    offline = None if has_no_fixed_position(name) else _offline_object(name)
    if offline is not None:
        return Resolution(
            name=name.replace("_", " ").strip(),
            ra_deg=float(offline.ra_deg),
            dec_deg=float(offline.dec_deg),
            source="catalog",
            object_type=getattr(offline, "object_type", None),
        )
    position = resolve_catalog_position(name, simbad)
    if position is None:
        return None
    return Resolution(
        name=name.replace("_", " ").strip(),
        ra_deg=float(position.coordinate.ra.deg),
        dec_deg=float(position.coordinate.dec.deg),
        source="simbad",
        object_type=position.object_type,
    )


def _offline_object(name: str) -> Any:
    """Look a name up in the catalogs on the disk.

    Parameters
    ----------
    name : `str`
        The name.

    Returns
    -------
    found : `OpenNgcObject`, `IauStarName`, `BrightStar` or `None`
        The object, with its J2000 position in ``ra_deg`` and ``dec_deg``,
        or `None` when no catalog on the disk has the name.
    """
    from astrometricslib._internal.drivers.local_catalogs.bright_star_names import get_bright_star_catalog
    from astrometricslib._internal.drivers.local_catalogs.iau_star_names import get_iau_star_names
    from astrometricslib._internal.drivers.local_catalogs.openngc_objects import get_openngc_catalog

    for get_catalog in (get_openngc_catalog, get_iau_star_names, get_bright_star_catalog):
        catalog = get_catalog()
        found = catalog.find(name) if catalog is not None else None
        if found is not None:
            return found
    return None


def look_up_on_disk(names: Iterable[str]) -> list[tuple[str, Any]]:
    """Give the names the catalogs on the disk hold, with their objects.

    Parameters
    ----------
    names : `Iterable` [`str`]
        The names to look up.

    Returns
    -------
    found : `list` [`tuple`]
        Each name that is held, with its `OpenNgcObject`, `IauStarName` or
        `BrightStar`, in the order given.
    """
    hits = ((name, _offline_object(name)) for name in names)
    return [(name, hit) for name, hit in hits if hit is not None]


def look_up_new_target(
    name: str, simbad: Callable[[], Any]
) -> tuple[SkyCoord | None, TargetCatalogValues | None]:
    """Find the position of a target that is about to be made.

    Only the position is taken from the offline catalogs. The object type and
    the size come from SIMBAD, which the pipelines rely on; astrometry fills
    them in when they are missing.

    Parameters
    ----------
    name : `str`
        The target's name.
    simbad : `Callable`
        Gives the SIMBAD driver. It is called only when the offline catalogs
        do not know the name.

    Returns
    -------
    sky : `astropy.coordinates.SkyCoord` or `None`
        The position. `None` when nobody knows the name, SIMBAD cannot be
        reached (which logs a warning), or the object moves across the sky,
        like a planet.
    values : `TargetCatalogValues` or `None`
        What SIMBAD says about the object, when it was asked.
    """
    from astrometricslib.pipelines.shared.target_position import (
        catalog_values,
        has_no_fixed_position,
        resolve_catalog_position,
    )

    if has_no_fixed_position(name):
        return None, None
    offline = _offline_object(name)
    if offline is not None:
        return SkyCoord(offline.ra_deg, offline.dec_deg, unit="deg"), None
    position = resolve_catalog_position(name, simbad())
    if position is None:
        return None, None
    return position.coordinate, catalog_values(position)
