"""Purpose: Give the true shape of a target on the sky, for drawing it.

Description: A shape is a length, a width and the direction of the length.
All three come from one row of one catalog. Catalogs measure an object to
different depths, so a mix breaks: M 51 is 9.0 arcminutes long in SIMBAD and
11.7 arcminutes wide in OpenNGC.

* A galaxy takes its shape from OpenNGC.
* A nebula takes its shape from Stellarium's catalog, because OpenNGC gives
  almost no nebula an angle.
* A star cluster, and an object whose catalog lacks one of the three values,
  has no shape. The screens draw it as a circle.

A target stores the width and the angle (`fill_target_shape`). Its stored
length stays SIMBAD's, because spectroscopy sizes its box from it. The length
that belongs to the width can differ, so it is read from the shape's own
catalog each time, together with the other two (`target_shape`).

A shape is for drawing only. No measurement may use it.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import Angle, SkyCoord

from astrometricslib.models.target import TargetCatalogValues
from astrometricslib.utilities.stack_labels import FieldObject
from astrometricslib.utilities.target_kind import KIND_NAMES
from astrometricslib.utilities.target_object_category import NEBULA_CODES

__all__ = ["TargetShape", "fill_target_shape", "target_shape"]

_NEBULA_KINDS = frozenset(KIND_NAMES[code] for code in NEBULA_CODES if code in KIND_NAMES)
"""The plain names of nebulae. SIMBAD types some nebulae as a star cluster,
and `target_kind` corrects the name, so the name is asked too."""


def _name_key(name: str) -> str:
    """Write a name so that spaces, underscores and case do not matter.

    Parameters
    ----------
    name : `str`
        The name, such as ``"M  27"``.

    Returns
    -------
    key : `str`
        The key, such as ``"M27"``.
    """
    return "".join(name.replace("_", " ").split()).upper()


@dataclass(frozen=True)
class TargetShape:
    """The ellipse of a target on the sky, all from one catalog.

    Attributes
    ----------
    target_id : `str`
        The target.
    category : `str`
        ``"galaxy"`` or ``"nebula"``.
    sky : `astropy.coordinates.SkyCoord` or `None`
        The target's catalog position, or `None` when it has none.
    major_axis_arcmin, minor_axis_arcmin : `float`
        The full length and the full width.
    position_angle_deg : `float`
        The direction of the length, from north toward east, from 0 up to
        (not including) 180.
    """

    target_id: str
    category: str
    sky: SkyCoord | None
    major_axis_arcmin: float
    minor_axis_arcmin: float
    position_angle_deg: float

    def draw_on(self, seen: Sequence[FieldObject], wcs: Any | None) -> list[FieldObject]:
        """Outline the target with this shape among the objects of a stack.

        The ellipse goes through the stack's plate solution, so it is right
        on a picture that is rotated or mirrored.

        Parameters
        ----------
        seen : `~collections.abc.Sequence` [`FieldObject`]
            The objects seen on the stack.
        wcs : `astropy.wcs.WCS` or `None`
            The stack's plate solution. Without one nothing changes.

        Returns
        -------
        objects : `list` [`FieldObject`]
            The same objects. The one that is the target has the new
            outline. A target that is not among them is added at the end
            when its center is on the stack.
        """
        objects = list(seen)
        if wcs is None:
            return objects
        key = _name_key(self.target_id)
        for index, item in enumerate(objects):
            if item.category != "group" and key in (_name_key(item.simbad_id), _name_key(item.name)):
                center = SkyCoord(item.ra_deg * u.deg, item.dec_deg * u.deg)
                outline = self._outline(center, wcs)
                # The center stays where astrometry put it.
                objects[index] = item.model_copy(update={**outline, "x": item.x, "y": item.y})
                return objects
        if self.sky is None or wcs.array_shape is None or not wcs.footprint_contains(self.sky):
            return objects
        added = FieldObject(
            name=self.target_id,
            simbad_id=self.target_id,
            category=self.category,
            source="OpenNGC" if self.category == "galaxy" else "Stellarium",
            ra_deg=float(self.sky.ra.deg),
            dec_deg=float(self.sky.dec.deg),
            **self._outline(self.sky, wcs),
        )
        return [*objects, added]

    def _outline(self, center: SkyCoord, wcs: Any) -> dict[str, Any]:
        """Turn the ellipse into pixels of a stack.

        Parameters
        ----------
        center : `astropy.coordinates.SkyCoord`
            Where the ellipse is centered.
        wcs : `astropy.wcs.WCS`
            The stack's plate solution.

        Returns
        -------
        values : `dict` [`str`, `Any`]
            The shape fields of a `FieldObject`, with 1-based pixels.
        """
        from photutils.aperture import SkyEllipticalAperture

        ellipse = SkyEllipticalAperture(
            center,
            a=0.5 * self.major_axis_arcmin * u.arcmin,
            b=0.5 * self.minor_axis_arcmin * u.arcmin,
            theta=self.position_angle_deg * u.deg,
        ).to_pixel(wcs)
        column, row = (float(value) for value in np.asarray(ellipse.positions).reshape(2))
        return {
            "x": column + 1.0,
            "y": row + 1.0,
            "major_axis_px": 2.0 * float(ellipse.a),
            "minor_axis_px": 2.0 * float(ellipse.b),
            "angle_deg": float(u.Quantity(ellipse.theta, u.deg).value) % 180.0,
            "major_axis_arcmin": self.major_axis_arcmin,
            "minor_axis_arcmin": self.minor_axis_arcmin,
            "shape_assumed": False,
        }


def target_shape(target: Any) -> TargetShape | None:
    """Look up the shape of a target in the offline catalogs.

    Parameters
    ----------
    target : `Target`
        The target. Its id and its catalog type are read.

    Returns
    -------
    shape : `TargetShape` or `None`
        The shape, or `None` for an object to draw as a circle: a star
        cluster, an object with an incomplete shape, and any object whose
        catalog file is not on the disk.
    """
    from astrometricslib._internal.drivers.local_catalogs.openngc_objects import get_openngc_catalog
    from astrometricslib._internal.drivers.local_catalogs.stellarium_objects import get_stellarium_nebulae

    row: Any = None
    category = "nebula"
    if target._category == "galaxy":
        category = "galaxy"
        galaxies = get_openngc_catalog()
        row = galaxies.find(target.id) if galaxies is not None else None
    elif target._category == "nebula" or target.kind in _NEBULA_KINDS:
        row = (get_stellarium_nebulae() or {}).get(_name_key(target.id))
    if row is None:
        return None
    major, minor, angle = row.major_axis_arcmin, row.minor_axis_arcmin, row.position_angle_deg
    if major is None or minor is None or angle is None or minor > major or not math.isfinite(angle):
        return None
    sky = None if target.sky_unverified else target.sky
    return TargetShape(target.id, category, sky, float(major), float(minor), float(angle) % 180.0)


def fill_target_shape(target: Any) -> bool:
    """Store the width and the angle of a target.

    The stored length is left as it is.

    Parameters
    ----------
    target : `Target`
        The target to change. It is not saved.

    Returns
    -------
    filled : `bool`
        True when the target has a shape.
    """
    shape = target_shape(target)
    if shape is None:
        return False
    target.catalog = (target.catalog or TargetCatalogValues()).model_copy(
        update={
            "minor_axis": Angle(shape.minor_axis_arcmin, u.arcmin),
            "position_angle": Angle(shape.position_angle_deg, u.deg),
        }
    )
    return True
