"""Purpose: List the galaxies, nebulae and groups the image stacks show.

Description: An astrometry run saves, beside each stack, the galaxies,
nebulae and groups of galaxies it saw on the stack (the stack's
``field_objects``). `DetectedFieldObjects` walks every image stack of the
library (spectra are left out), reads those objects and merges them into one
list with each object once, however many stacks show it. The Planetarium
draws the list on the sky and counts the galaxies in it. Each object's angle
is turned from the stack's pixel frame into a position angle on the sky
(degrees east of north), so the map can draw it at any zoom and rotation.
What each stack gave is kept until the stack's file changes, so only a new
or remade stack is read again.
"""

import logging
import math
import os
import threading
from collections.abc import Sequence
from typing import Any

from astrometricslib import Astrometrics
from astrometricslib.exceptions import AstrometricsError
from backend.services.data.stack_kinds import imaging_stacks, known_configurations

logger = logging.getLogger(__name__)

# How far, in pixels, to step along an object's major axis to find which way
# it points on the sky. A short step keeps the direction right where the
# plate solution bends.
_ANGLE_STEP_PX = 20.0

# The stack-read answer kept per stack file: the file's stamp, then the
# objects as plain dicts (without the list of stacks that saw them).
_StackAnswer = tuple[list[int] | None, list[dict[str, Any]]]


def _file_stamp(path: str) -> list[int] | None:
    """Describe a file by its size and modification time, to see a change.

    Parameters
    ----------
    path : `str`
        The file.

    Returns
    -------
    stamp : `list` [`int`] or `None`
        The size in bytes and the modification time in nanoseconds, or
        `None` when the file cannot be read. A stack made again changes it.
    """
    try:
        status = os.stat(path)
    except OSError:
        return None
    return [int(status.st_size), int(status.st_mtime_ns)]


def _sky_position_angle(wcs: Any, field_object: Any) -> float | None:
    """Turn an object's pixel-frame angle into a position angle on the sky.

    Parameters
    ----------
    wcs : `astropy.wcs.WCS` or `None`
        The stack's plate solution.
    field_object : `FieldObject`
        The object, with its center and its angle in the pixel frame.

    Returns
    -------
    angle_deg : `float` or `None`
        The direction of the major axis in degrees east of north, from 0 up
        to (not including) 180; `None` when there is no plate solution or the
        step cannot be placed on the sky.
    """
    if wcs is None:
        return None
    from astropy import units as u
    from astropy.coordinates import SkyCoord

    theta = math.radians(field_object.angle_deg)
    # The position is in 1-based pixels; the plate solution takes 0-based.
    center_x = field_object.x - 1.0
    center_y = field_object.y - 1.0
    try:
        start = wcs.pixel_to_world_values(center_x, center_y)
        end = wcs.pixel_to_world_values(
            center_x + _ANGLE_STEP_PX * math.cos(theta), center_y + _ANGLE_STEP_PX * math.sin(theta)
        )
        from_point = SkyCoord(float(start[0]) * u.deg, float(start[1]) * u.deg)
        to_point = SkyCoord(float(end[0]) * u.deg, float(end[1]) * u.deg)
        angle = float(from_point.position_angle(to_point).to_value(u.deg))
    except ValueError, TypeError:
        return None
    return angle % 180.0 if math.isfinite(angle) else None


class DetectedFieldObjects:
    """Merge the objects every image stack of the library shows.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library.
    """

    def __init__(self, astrometrics: Astrometrics) -> None:
        """Keep the library and start with nothing remembered."""
        self._astrometrics = astrometrics
        self._lock = threading.Lock()
        # What each stack file gave last time, by the file's path.
        self._by_stack_path: dict[str, _StackAnswer] = {}

    def _read_stack(self, stack: Any) -> list[dict[str, Any]]:
        """Read one stack's objects, from memory while the file is unchanged.

        Parameters
        ----------
        stack : `StackConfigurationResult`
            The stack entry.

        Returns
        -------
        objects : `list` [`dict`]
            The stack's objects as plain values, each with its
            ``position_angle_deg``.
        """
        path = stack.stacked_image
        stamp = _file_stamp(path)
        with self._lock:
            kept = self._by_stack_path.get(path)
        if kept is not None and kept[0] == stamp:
            return kept[1]
        field_objects = stack.field_objects
        wcs = stack.wcs if field_objects else None
        rows = [
            {
                "name": entry.name,
                "simbad_id": entry.simbad_id,
                "kind": entry.kind,
                "ra_deg": float(entry.ra_deg),
                "dec_deg": float(entry.dec_deg),
                "major_axis_arcmin": float(entry.major_axis_arcmin),
                "minor_axis_arcmin": float(entry.minor_axis_arcmin),
                "position_angle_deg": _sky_position_angle(wcs, entry),
                "shape_assumed": bool(entry.shape_assumed),
                "members": list(entry.members),
            }
            for entry in field_objects
        ]
        with self._lock:
            self._by_stack_path[path] = (stamp, rows)
        return rows

    def read(self, target_id: str | None = None, target_ids: Sequence[str] | None = None) -> dict[str, Any]:
        """List the objects the image stacks show, each once.

        Parameters
        ----------
        target_id : `str`, optional
            Only this target's stacks are read. Left out, every target is.
        target_ids : `~collections.abc.Sequence` [`str`], optional
            Only these targets' stacks are read. An empty list reads no
            stacks. Used instead of ``target_id`` when given.

        Returns
        -------
        answer : `dict` [`str`, `Any`]
            ``objects``: one entry per distinct object (matched by its
            SIMBAD id, or its name when it has none) with ``name``,
            ``simbad_id``, ``kind`` (``galaxy``, ``nebula`` or ``group``),
            ``ra_deg``, ``dec_deg``, ``major_axis_arcmin``,
            ``minor_axis_arcmin``, ``position_angle_deg`` (east of north,
            `None` when unknown), ``shape_assumed``, ``members`` and
            ``seen_in`` (the ``target_id`` of each target that shows it).
            ``galaxy_count`` counts the distinct galaxies, a group's members
            included once each (a member that is also listed as a galaxy
            counts once). ``group_count`` and ``nebula_count`` count the
            others. ``stacks_without_objects`` lists the image stacks with
            no saved objects (``target_id`` and ``stack``), such as one whose
            astrometry run came before the object search.
        """
        astrometrics = self._astrometrics
        configurations = known_configurations(astrometrics)
        if target_ids is not None:
            known = (astrometrics.targets.get(name) for name in sorted(set(target_ids)))
            targets = [target for target in known if target is not None]
        elif target_id:
            target = astrometrics.targets.get(target_id)
            targets = [] if target is None else [target]
        else:
            targets = list(astrometrics.targets.query(include_empty=True))
        merged: dict[str, dict[str, Any]] = {}
        missing: list[dict[str, str]] = []
        for target in targets:
            try:
                stacks = imaging_stacks(target, configurations)
            except AstrometricsError:
                logger.debug("Could not read the stacks of %s", target.id, exc_info=True)
                continue
            for stack in stacks:
                if not stack.stacked_image or not os.path.isfile(stack.stacked_image):
                    continue
                rows = self._read_stack(stack)
                if not rows:
                    missing.append({"target_id": target.id, "stack": os.path.basename(stack.stacked_image)})
                    continue
                for row in rows:
                    key = row["simbad_id"] or row["name"]
                    kept = merged.get(key)
                    if kept is None:
                        merged[key] = {**row, "seen_in": [target.id]}
                        continue
                    if target.id not in kept["seen_in"]:
                        kept["seen_in"].append(target.id)
                    if kept["shape_assumed"] and not row["shape_assumed"]:
                        # A stack that knows the shape draws it better.
                        kept.update(
                            major_axis_arcmin=row["major_axis_arcmin"],
                            minor_axis_arcmin=row["minor_axis_arcmin"],
                            position_angle_deg=row["position_angle_deg"],
                            shape_assumed=False,
                        )
        objects = sorted(merged.values(), key=lambda item: (item["kind"], item["name"]))
        return {
            "objects": objects,
            "galaxy_count": self._count_galaxies(objects),
            "group_count": sum(1 for item in objects if item["kind"] == "group"),
            "nebula_count": sum(1 for item in objects if item["kind"] == "nebula"),
            "stacks_without_objects": missing,
        }

    @staticmethod
    def _count_galaxies(objects: list[dict[str, Any]]) -> int:
        """Count the distinct galaxies, members of groups included.

        A group is not a galaxy, so it is not counted here. Its members are:
        a member that is also listed as a galaxy in its own right is the same
        galaxy and counts once (matched by name).

        Parameters
        ----------
        objects : `list` [`dict`]
            The merged objects.

        Returns
        -------
        count : `int`
            The number of distinct galaxies.
        """
        names = {item["name"] for item in objects if item["kind"] == "galaxy"}
        for item in objects:
            if item["kind"] == "group":
                names.update(item["members"])
        return len(names)
