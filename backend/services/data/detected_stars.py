"""Purpose: Count the distinct stars the library's image stacks have detected.

Description: An astrometry run saves, beside each image stack, every star its
star finder detected (``<stack>_identification.json``), each with its sky
position and, when a Gaia star matched, the Gaia number. `DetectedStars` walks
every image stack of the library (spectra are left out), reads those stars and
counts each star once, however many stacks show it. The Planetarium's Stars
chip shows the count.

The counting rules:

- Only detections count. A catalog star that no detection matched
  (``catalog_only``) is not a star the image shows, so it is left out.
- A detection with a Gaia number is the same star as any other detection with
  that number.
- A detection with no Gaia number (no catalog star was close, or only SIMBAD
  or the local catalogs named it) is a real detection too. It is the same star
  as another one within the match radius of it, and as a Gaia-numbered
  detection within that radius that comes from another stack. Two detections
  of one stack are never merged: the finder saw two stars.
- The file layout is read here, because the library has no public reader for
  it. The file counts only while the stack is unchanged (its saved size and
  modification time match the stack's), as the library's own reader does.

What each stack gave is kept until the stack's file or its identification
file changes, so only a new or remade stack is read again.
"""

import json
import logging
import os
import threading
from collections.abc import Sequence
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord, search_around_sky
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from astrometricslib import Astrometrics
from astrometricslib.exceptions import AstrometricsError
from backend.services.data.stack_kinds import imaging_stacks, known_configurations

logger = logging.getLogger(__name__)

# Two detections closer than this, in arcseconds, are one star. It is the
# library's catalog match radius (2 arcseconds): the same size of miss that
# lets a detection take a catalog star.
SAME_STAR_RADIUS_ARCSEC = 2.0

# The most scopes (sets of targets) whose last count is kept.
_MAXIMUM_KEPT_SCOPES = 32

# The saved layouts this reader understands. Version 4 keeps 1-based pixel
# positions and version 3 kept 0-based ones; the sky positions read here are
# the same in both.
_READABLE_VERSIONS = (3, 4)

# The detection kinds that count. A catalog-only star has no detection.
_DETECTED_KINDS = frozenset({"matched", "unmatched"})

# The saved sibling of a stack, after the stack's name without ``.fits``.
_IDENTIFICATION_SUFFIX = "_identification.json"

# What one stack gave: the Gaia numbers, then the sky positions (degrees) of
# the detections with no Gaia number, as two lists, and the Gaia detections'
# own positions in the order of the numbers.
_StackStars = tuple[list[str], list[float], list[float], list[float], list[float]]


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
        `None` when the file cannot be read.
    """
    try:
        status = os.stat(path)
    except OSError:
        return None
    return [int(status.st_size), int(status.st_mtime_ns)]


def identification_path(stack_path: str) -> str:
    """Name the identification file that sits beside a stack.

    Parameters
    ----------
    stack_path : `str`
        The stack's FITS file.

    Returns
    -------
    path : `str`
        The file's path (the stack's name without ``.fits``, then
        ``_identification.json``).
    """
    base, extension = os.path.splitext(stack_path)
    if extension.lower() == ".gz":
        base = os.path.splitext(base)[0]
    return base + _IDENTIFICATION_SUFFIX


def _read_identification_stars(stack_path: str, stack_stamp: list[int] | None) -> _StackStars | None:
    """Read the detected stars of one stack's saved identification.

    Parameters
    ----------
    stack_path : `str`
        The stack's FITS file.
    stack_stamp : `list` [`int`] or `None`
        The stack's size and modification time now.

    Returns
    -------
    stars : `tuple` or `None`
        ``(gaia_ids, gaia_ra, gaia_dec, other_ra, other_dec)``: the Gaia
        number and sky position of each detection with a Gaia star, then the
        positions of the other detections. `None` when there is no readable
        file, its layout is not known, or the stack changed since it was
        written.
    """
    saved = identification_path(stack_path)
    if stack_stamp is None or not os.path.isfile(saved):
        return None
    try:
        with open(saved, encoding="utf-8") as handle:
            record = json.load(handle)
        if record.get("version") not in _READABLE_VERSIONS or record.get("stack_stamp") != stack_stamp:
            return None
        stars = record["identification"]["stars"]
        gaia_ids: list[str] = []
        gaia_ra: list[float] = []
        gaia_dec: list[float] = []
        other_ra: list[float] = []
        other_dec: list[float] = []
        for star in stars:
            if star.get("kind") not in _DETECTED_KINDS:
                continue
            gaia_id = star.get("gaia_source_id")
            if gaia_id:
                gaia_ids.append(str(gaia_id))
                gaia_ra.append(float(star["ra_deg"]))
                gaia_dec.append(float(star["dec_deg"]))
            else:
                other_ra.append(float(star["ra_deg"]))
                other_dec.append(float(star["dec_deg"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        logger.debug("Could not read the saved identification %s: %s", saved, error)
        return None
    return gaia_ids, gaia_ra, gaia_dec, other_ra, other_dec


def count_distinct_stars(stacks: list[_StackStars]) -> int:
    """Count the distinct stars over the stacks' detections.

    Parameters
    ----------
    stacks : `list` [`tuple`]
        What each stack gave (see `_read_identification_stars`).

    Returns
    -------
    count : `int`
        The Gaia numbers seen, plus the other detections that are not within
        `SAME_STAR_RADIUS_ARCSEC` of a Gaia-numbered detection from another
        stack, with detections of different stacks within that radius of each
        other counted once.
    """
    gaia_position: dict[str, tuple[float, float]] = {}
    gaia_stacks: dict[str, set[int]] = {}
    other_ra: list[float] = []
    other_dec: list[float] = []
    other_stack: list[int] = []
    for index, (ids, ras, decs, plain_ra, plain_dec) in enumerate(stacks):
        for gaia_id, ra, dec in zip(ids, ras, decs, strict=True):
            gaia_position.setdefault(gaia_id, (ra, dec))
            gaia_stacks.setdefault(gaia_id, set()).add(index)
        other_ra.extend(plain_ra)
        other_dec.extend(plain_dec)
        other_stack.extend([index] * len(plain_ra))
    if not other_ra:
        return len(gaia_position)
    keep = np.ones(len(other_ra), dtype=bool)
    radius = SAME_STAR_RADIUS_ARCSEC * u.arcsec
    others = SkyCoord(np.asarray(other_ra) * u.deg, np.asarray(other_dec) * u.deg)
    stack_of = np.asarray(other_stack)
    if gaia_position:
        gaia_ids = list(gaia_position)
        gaia_sky = SkyCoord(
            np.asarray([gaia_position[key][0] for key in gaia_ids]) * u.deg,
            np.asarray([gaia_position[key][1] for key in gaia_ids]) * u.deg,
        )
        near_other, near_gaia, _, _ = search_around_sky(others, gaia_sky, radius)
        for other_index, gaia_index in zip(near_other.tolist(), near_gaia.tolist(), strict=True):
            # The same stack's own detection is a different star.
            if int(stack_of[other_index]) not in gaia_stacks[gaia_ids[gaia_index]]:
                keep[other_index] = False
    kept_sky = others[keep]
    kept_stack = stack_of[keep]
    if len(kept_sky) == 0:
        return len(gaia_position)
    first, second, _, _ = search_around_sky(kept_sky, kept_sky, radius)
    different = kept_stack[first] != kept_stack[second]
    size = len(kept_sky)
    graph = coo_matrix(
        (np.ones(int(different.sum())), (first[different], second[different])), shape=(size, size)
    )
    count, label = connected_components(graph, directed=False)
    # A star seen once in each of several stacks is one star, but two
    # detections of one stack in a cluster are two stars.
    width = len(stacks)
    per_stack = np.bincount(label * width + kept_stack, minlength=count * width).reshape(count, width)
    return len(gaia_position) + int(per_stack.max(axis=1).sum())


class DetectedStars:
    """Count the distinct stars every image stack of the library detected.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library.
    """

    def __init__(self, astrometrics: Astrometrics) -> None:
        """Keep the library and start with nothing remembered."""
        self._astrometrics = astrometrics
        self._lock = threading.Lock()
        # What each stack gave last time, by the stack's path, with the stack's
        # and the identification file's stamps it was read at.
        self._by_stack_path: dict[str, tuple[Any, Any, _StackStars | None]] = {}
        # The last count for each scope (the sorted target ids, or `None` for
        # the library), with the stamps of the stacks it used and of their
        # identification files. The oldest scope is dropped past
        # `_MAXIMUM_KEPT_SCOPES`.
        self._counts: dict[tuple[str, ...] | None, tuple[tuple[Any, ...], int]] = {}

    def _read_stack(self, stack_path: str) -> _StackStars | None:
        """Read one stack's detected stars, kept while its files are unchanged.

        Parameters
        ----------
        stack_path : `str`
            The stack's FITS file.

        Returns
        -------
        stars : `tuple` or `None`
            The stack's detections, or `None` when it has no current saved
            identification.
        """
        stack_stamp = _file_stamp(stack_path)
        saved_stamp = _file_stamp(identification_path(stack_path))
        with self._lock:
            kept = self._by_stack_path.get(stack_path)
        if kept is not None and kept[0] == stack_stamp and kept[1] == saved_stamp:
            return kept[2]
        stars = _read_identification_stars(stack_path, stack_stamp)
        with self._lock:
            self._by_stack_path[stack_path] = (stack_stamp, saved_stamp, stars)
        return stars

    def read(self, target_id: str | None = None, target_ids: Sequence[str] | None = None) -> dict[str, Any]:
        """Count the distinct stars the image stacks detected.

        Parameters
        ----------
        target_id : `str`, optional
            Only this target's stacks are read. Left out, every target is.
        target_ids : `~collections.abc.Sequence` [`str`], optional
            Only these targets' stacks are read, and a star the stacks of
            two of them both show counts once. An empty list reads no
            stacks. Used instead of ``target_id`` when given.

        Returns
        -------
        answer : `dict` [`str`, `Any`]
            ``star_count``: the distinct detected stars (see the module
            description for the rules). ``stacks_without_identification``
            lists the image stacks with no current saved identification
            (``target_id`` and ``stack``), such as one whose astrometry run
            is still to come, or that was made again since.
        """
        astrometrics = self._astrometrics
        configurations = known_configurations(astrometrics)
        scope: tuple[str, ...] | None
        if target_ids is not None:
            scope = tuple(sorted(set(target_ids)))
            known = (astrometrics.targets.get(name) for name in scope)
            targets = [target for target in known if target is not None]
        elif target_id:
            scope = (target_id,)
            target = astrometrics.targets.get(target_id)
            targets = [] if target is None else [target]
        else:
            scope = None
            targets = list(astrometrics.targets.query(include_empty=True))
        seen: set[str] = set()
        found: list[_StackStars] = []
        keys: list[Any] = []
        missing: list[dict[str, str]] = []
        for target in targets:
            try:
                stacks = imaging_stacks(target, configurations)
            except AstrometricsError:
                logger.debug("Could not read the stacks of %s", target.id, exc_info=True)
                continue
            for stack in stacks:
                path = stack.stacked_image
                if not path or not os.path.isfile(path):
                    continue
                stars = self._read_stack(path)
                if stars is None:
                    missing.append({"target_id": target.id, "stack": os.path.basename(path)})
                    continue
                if path in seen:
                    continue
                seen.add(path)
                found.append(stars)
                keys.append((path, _file_stamp(path), _file_stamp(identification_path(path))))
        signature = tuple(keys)
        with self._lock:
            kept = self._counts.get(scope)
        if kept is not None and kept[0] == signature:
            count = kept[1]
        else:
            count = count_distinct_stars(found)
            with self._lock:
                self._counts.pop(scope, None)
                self._counts[scope] = (signature, count)
                while len(self._counts) > _MAXIMUM_KEPT_SCOPES:
                    del self._counts[next(iter(self._counts))]
        return {"star_count": count, "stacks_without_identification": missing}
