"""Purpose: Build the one star list that a run measures in every frame.

Description: Photometry used to find and name the stars again for every
observing session. The stack's astrometry run has already done this work once:
its identification file lists every star the stack's finder detected, named
from the catalogs. This module reads that file and makes one list of stars for
the whole run, so every session measures the same stars under the same names.

The list holds the stack's matched stars and, on top of them, the Gaia stars
that lie on some frame but outside the area the stack kept (the stack is
trimmed to the part every frame shares, so the stars at the edges of single
frames are missing from its list). A frame's pixels are never used to place
a star. Each star is placed from its sky position (`ra_deg`, `dec_deg`)
through a frame's own sky map, because the stack's pixel numbers are 1-based
and may be turned a quarter turn from the frames.

Two choices decide which stars enter the list:

* Only the stack's `matched` stars are used. A `catalog_only` star is a Gaia
  star that the stack's finder did not detect: it is fainter than the stack's
  detection limit, and the stack is deeper than any single frame, so the
  frames cannot measure it. The file also caps that part of the list at 3,000
  stars for display, so it is not complete. An `unmatched` detection has no
  name, and the identification file does not say whether it is a star.
* Two Gaia sources closer than the aperture radius are one measurement. The
  brightest is kept and marked blended; its flux holds the light of both.

A Gaia star's position is for 2016.0. A star outside the stack's area moves
by its proper motion (its steady drift across the sky) between 2016 and the
night of each frame, so its position is moved to each frame's `DATE-OBS`.
"""

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
from astropy import units as astropy_units
from astropy.coordinates import SkyCoord, search_around_sky
from astropy.time import Time
from astropy.wcs import WCS
from astropy.wcs.utils import proj_plane_pixel_scales

from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.stack_identification import StackIdentification
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_matching import propagate_gaia_positions
from astrometricslib.pipelines.astrometry.processing.gaia_field_stars import (
    load_field_gaia_stars,
    tiles_under_image,
)
from astrometricslib.pipelines.photometry.pre_processing.frame_photometry import APERTURE_RADIUS_PX
from astrometricslib.utilities.gaia_record_ids import gaia_record_id
from astrometricslib.utilities.stack_labels import read_stack_wcs

__all__ = [
    "OUTSIDE_STAR_DEPTH_PERCENTILE",
    "RunStarList",
    "SeedProperMotion",
    "add_stars_outside_the_stack",
    "merge_blended_stars",
    "read_run_star_list",
    "seed_stars_for_session",
]

logger = logging.getLogger(__name__)

# How faint the Gaia stars outside the stack's area may be, as a percentile of
# the G magnitudes of the stack's own matched stars. At 90, the outside list
# is cut at the magnitude below which 90 percent of the stack's list lies, so
# it is not deeper than the stack's own list is. A star fainter than that has
# a signal-to-noise too low in one frame to reach the light-curve floor. Chosen
# in the issue 230 study on M 27 and M 13 (register entry PHO-D40, design
# estimate); it was not varied.
OUTSIDE_STAR_DEPTH_PERCENTILE = TunedParameter(
    name="photometry.outside_star_depth_percentile",
    default=90.0,
    unit="percentile",
    description="Percentile of the stack's star magnitudes that sets the faint limit outside it.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D40",
)

# A star outside the stack's area is listed only when it lies at least this far
# from every edge of some frame. The aperture's sky ring needs 13 px on the
# reference setup (the ring's outer radius, 12 px, plus 1), and 20 px leaves a
# margin for the frame map's error near the edge, where it is least certain.
OUTSIDE_STAR_EDGE_MARGIN_PX = TunedParameter(
    name="photometry.outside_star_edge_margin_px",
    default=20.0,
    unit="px",
    description="How far from a frame's edge an outside star must lie, on at least one frame, to be listed.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D40",
)

_NO_GAIA_MAGNITUDE = -99.0
"""The sort key of a star with no Gaia magnitude. The brightest stars are
missing from Gaia DR3, so a star with no magnitude sorts first."""


@dataclass
class SeedProperMotion:
    """What it takes to move the outside stars to the date of a frame.

    Attributes
    ----------
    indices : `numpy.ndarray`
        The positions of the outside stars in the run's star list.
    ra_deg, dec_deg : `numpy.ndarray`
        Their Gaia positions at epoch 2016.0, in degrees.
    pmra_mas_per_year, pmdec_mas_per_year : `numpy.ndarray`
        Their proper motions, in milliarcseconds per year (NaN when Gaia has
        none: such a star does not move).
    """

    indices: np.ndarray
    ra_deg: np.ndarray
    dec_deg: np.ndarray
    pmra_mas_per_year: np.ndarray
    pmdec_mas_per_year: np.ndarray

    def positions_at(self, observation_time: Time) -> tuple[np.ndarray, np.ndarray]:
        """Move the outside stars to the date of one frame.

        Parameters
        ----------
        observation_time : `astropy.time.Time`
            When the frame was taken.

        Returns
        -------
        ra_deg, dec_deg : `numpy.ndarray`
            The outside stars' positions at that date, in degrees.
        """
        return propagate_gaia_positions(
            self.ra_deg, self.dec_deg, self.pmra_mas_per_year, self.pmdec_mas_per_year, observation_time
        )


@dataclass
class RunStarList:
    """The stars one photometry run measures, one entry per star.

    Attributes
    ----------
    library_ids : `list` [`str`]
        The id each star's record is saved under.
    names : `list` [`str`]
        The most familiar name of each star.
    aliases : `list` [`list` [`str`]]
        The other familiar names of each star.
    gaia_source_ids : `list` [`int` or `None`]
        Each star's Gaia DR3 number, when it has one.
    g_mag : `numpy.ndarray`
        The Gaia G magnitude (NaN when the star has none).
    ra_deg, dec_deg : `numpy.ndarray`
        The sky position in degrees: at the date of the stack for a stack star,
        at 2016.0 for an outside star.
    outside_stack : `numpy.ndarray`
        `True` for a star outside the stack's trimmed area.
    pmra_mas_per_year, pmdec_mas_per_year : `numpy.ndarray`
        Proper motion of each star (NaN for a stack star: its position is
        already for the date of the stack).
    blended : `numpy.ndarray`
        `True` where a fainter Gaia source within the aperture radius was
        merged into the star.
    stars_outside_count, missing_gaia_tile_count : `int`
        How many outside stars were added, and how many Gaia tiles under the
        frames were not in the local cache (stars there are not listed).
    simbad_named_count : `int`
        How many of the stack's stars SIMBAD named.
    """

    library_ids: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    aliases: list[list[str]] = field(default_factory=list)
    gaia_source_ids: list[int | None] = field(default_factory=list)
    g_mag: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ra_deg: np.ndarray = field(default_factory=lambda: np.zeros(0))
    dec_deg: np.ndarray = field(default_factory=lambda: np.zeros(0))
    outside_stack: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    pmra_mas_per_year: np.ndarray = field(default_factory=lambda: np.zeros(0))
    pmdec_mas_per_year: np.ndarray = field(default_factory=lambda: np.zeros(0))
    blended: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    stars_outside_count: int = 0
    missing_gaia_tile_count: int = 0
    simbad_named_count: int = 0

    def __len__(self) -> int:
        """Count the stars.

        Returns
        -------
        count : `int`
            The number of stars in the list.
        """
        return len(self.library_ids)

    def proper_motion(self) -> SeedProperMotion | None:
        """Collect what moves the outside stars to a frame's date.

        Returns
        -------
        motion : `SeedProperMotion` or `None`
            The outside stars' 2016.0 positions and proper motions, or `None`
            when the list has no outside star.
        """
        indices = np.flatnonzero(self.outside_stack)
        if indices.size == 0:
            return None
        return SeedProperMotion(
            indices=indices,
            ra_deg=self.ra_deg[indices],
            dec_deg=self.dec_deg[indices],
            pmra_mas_per_year=self.pmra_mas_per_year[indices],
            pmdec_mas_per_year=self.pmdec_mas_per_year[indices],
        )


def read_run_star_list(identification: StackIdentification) -> RunStarList:
    """Make the run's star list from the stack's identification.

    Parameters
    ----------
    identification : `StackIdentification`
        The stack's saved identification (see `read_stack_identification`).

    Returns
    -------
    star_list : `RunStarList`
        The matched stars that have a library id, brightest first (a star with
        no Gaia magnitude comes first). The list has no outside stars yet.
    """
    matched = [star for star in identification.stars if star.kind == "matched" and star.library_id]
    g_mag = np.array([np.nan if star.g_mag is None else float(star.g_mag) for star in matched], dtype=float)
    order = np.argsort(np.where(np.isfinite(g_mag), g_mag, _NO_GAIA_MAGNITUDE), kind="stable")
    ordered = [matched[index] for index in order]
    count = len(ordered)
    return RunStarList(
        library_ids=[str(star.library_id) for star in ordered],
        names=[star.name for star in ordered],
        aliases=[list(star.aliases) for star in ordered],
        gaia_source_ids=[int(star.gaia_source_id) if star.gaia_source_id else None for star in ordered],
        g_mag=g_mag[order],
        ra_deg=np.array([star.ra_deg for star in ordered], dtype=float),
        dec_deg=np.array([star.dec_deg for star in ordered], dtype=float),
        outside_stack=np.zeros(count, dtype=bool),
        pmra_mas_per_year=np.full(count, np.nan),
        pmdec_mas_per_year=np.full(count, np.nan),
        blended=np.zeros(count, dtype=bool),
        simbad_named_count=sum(1 for star in ordered if star.name_source == "simbad"),
    )


def add_stars_outside_the_stack(
    star_list: RunStarList,
    identification: StackIdentification,
    stack_path: str,
    frame_maps: Mapping[str, tuple[WCS, int, int]],
) -> None:
    """Add the Gaia stars that lie on a frame but outside the stack's area.

    The Gaia stars come from the local cache only; nothing is downloaded. A
    tile that is not in the cache is counted in `missing_gaia_tile_count` and
    its stars are left out.

    Parameters
    ----------
    star_list : `RunStarList`
        The list to extend, in place. Its stars stay first, in their order.
    identification : `StackIdentification`
        The stack's identification: the size of the stack and the depth the
        Gaia tiles were read to.
    stack_path : `str`
        The stack, whose own sky map says what lies inside it.
    frame_maps : `Mapping` [`str`, `tuple`]
        Each frame's sky map, width and height, keyed by path.
    """
    stack_wcs = read_stack_wcs(stack_path)
    if stack_wcs is None or not frame_maps or not len(star_list):
        return
    finite_magnitudes = star_list.g_mag[np.isfinite(star_list.g_mag)]
    if finite_magnitudes.size == 0:
        return
    depth = float(np.percentile(finite_magnitudes, float(resolve(OUTSIDE_STAR_DEPTH_PERCENTILE).value)))
    tiles = sorted({
        tile for wcs, width, height in frame_maps.values() for tile in tiles_under_image(wcs, width, height)
    })
    gaia = load_field_gaia_stars(get_configuration(), tiles, float(identification.gaia_depth), None)
    star_list.missing_gaia_tile_count = len(gaia.missing_tiles)
    if gaia.table is None:
        return
    table = gaia.table
    ra = np.asarray(table["ra"], dtype=float)
    dec = np.asarray(table["dec"], dtype=float)
    magnitude = np.asarray(table["phot_g_mean_mag"], dtype=float)
    stack_x, stack_y = stack_wcs.all_world2pix(ra, dec, 0)
    inside_stack = (
        (stack_x >= 0)
        & (stack_x <= identification.width - 1)
        & (stack_y >= 0)
        & (stack_y <= identification.height - 1)
    )
    margin = float(resolve(OUTSIDE_STAR_EDGE_MARGIN_PX).value)
    # Only a star outside the stack and bright enough can be chosen, so the
    # slow sky-to-pixel inversion runs for those stars alone. Each star's
    # position is worked out on its own, so the answer is the same as for the
    # whole table.
    possible = np.flatnonzero(~inside_stack & (magnitude <= depth))
    on_a_frame = np.zeros(ra.size, dtype=bool)
    if possible.size:
        for wcs, width, height in frame_maps.values():
            frame_x, frame_y = wcs.all_world2pix(ra[possible], dec[possible], 0)
            on_a_frame[possible] |= (
                (frame_x > margin)
                & (frame_x < width - 1 - margin)
                & (frame_y > margin)
                & (frame_y < height - 1 - margin)
            )
    chosen = np.flatnonzero(~inside_stack & on_a_frame & (magnitude <= depth))
    if chosen.size == 0:
        return
    known_ids = set(star_list.library_ids)
    pm_ra = np.asarray(np.ma.filled(np.ma.asarray(table["pmra"], dtype=float), np.nan), dtype=float)
    pm_dec = np.asarray(np.ma.filled(np.ma.asarray(table["pmdec"], dtype=float), np.nan), dtype=float)
    source_ids = [int(value) for value in np.asarray(table["source_id"])]
    chosen = np.array(
        [index for index in chosen if gaia_record_id(source_ids[index]) not in known_ids], dtype=int
    )
    if chosen.size == 0:
        return
    chosen = chosen[np.argsort(magnitude[chosen], kind="stable")]
    star_list.library_ids.extend(gaia_record_id(source_ids[index]) for index in chosen)
    star_list.names.extend(gaia_record_id(source_ids[index]) for index in chosen)
    star_list.aliases.extend([] for _ in chosen)
    star_list.gaia_source_ids.extend(source_ids[index] for index in chosen)
    star_list.g_mag = np.concatenate([star_list.g_mag, magnitude[chosen]])
    star_list.ra_deg = np.concatenate([star_list.ra_deg, ra[chosen]])
    star_list.dec_deg = np.concatenate([star_list.dec_deg, dec[chosen]])
    star_list.outside_stack = np.concatenate([star_list.outside_stack, np.ones(chosen.size, dtype=bool)])
    star_list.pmra_mas_per_year = np.concatenate([star_list.pmra_mas_per_year, pm_ra[chosen]])
    star_list.pmdec_mas_per_year = np.concatenate([star_list.pmdec_mas_per_year, pm_dec[chosen]])
    star_list.blended = np.concatenate([star_list.blended, np.zeros(chosen.size, dtype=bool)])
    star_list.stars_outside_count = int(chosen.size)


def merge_blended_stars(star_list: RunStarList, stack_path: str) -> int:
    """Merge the sources that sit closer together than the aperture radius.

    Two sources that close fall in one measuring circle, so their light cannot
    be told apart. The brightest of a group is kept and marked `blended`; the
    others are removed from the list. The aperture radius is turned into an
    angle with the stack's pixel scale.

    Parameters
    ----------
    star_list : `RunStarList`
        The list, changed in place.
    stack_path : `str`
        The stack, whose sky map gives the pixel scale.

    Returns
    -------
    merged_count : `int`
        How many sources were removed.
    """
    stack_wcs = read_stack_wcs(stack_path)
    if stack_wcs is None or len(star_list) < 2:
        return 0
    pixel_scale_deg = float(np.mean(proj_plane_pixel_scales(stack_wcs.celestial)))
    radius_arcsec = float(resolve(APERTURE_RADIUS_PX).value) * pixel_scale_deg * 3600.0
    # Compare positions at one date. An outside star's 2016.0 position and a
    # stack star's position at the stack's date differ by years of motion at
    # most, far below the aperture radius for all but a few fast stars.
    coordinates = SkyCoord(ra=star_list.ra_deg * astropy_units.deg, dec=star_list.dec_deg * astropy_units.deg)
    first, second, _separation, _ = search_around_sky(
        coordinates, coordinates, radius_arcsec * astropy_units.arcsec
    )
    keep = np.ones(len(star_list), dtype=bool)
    # The list is in order of brightness, so the lower index is the brighter
    # star. A removed star never claims another: only kept stars absorb.
    for brighter, fainter in sorted(zip(first.tolist(), second.tolist(), strict=True)):
        if brighter >= fainter or not keep[brighter]:
            continue
        keep[fainter] = False
        star_list.blended[brighter] = True
    removed = int((~keep).sum())
    if removed:
        _keep_only(star_list, keep)
    return removed


def _keep_only(star_list: RunStarList, keep: np.ndarray) -> None:
    """Keep the stars flagged in `keep`, in order.

    Parameters
    ----------
    star_list : `RunStarList`
        The list, changed in place.
    keep : `numpy.ndarray`
        One boolean per star.
    """
    positions = np.flatnonzero(keep)
    star_list.library_ids = [star_list.library_ids[index] for index in positions]
    star_list.names = [star_list.names[index] for index in positions]
    star_list.aliases = [star_list.aliases[index] for index in positions]
    star_list.gaia_source_ids = [star_list.gaia_source_ids[index] for index in positions]
    for name in (
        "g_mag",
        "ra_deg",
        "dec_deg",
        "outside_stack",
        "pmra_mas_per_year",
        "pmdec_mas_per_year",
        "blended",
    ):
        setattr(star_list, name, getattr(star_list, name)[positions])


def seed_stars_for_session(
    star_list: RunStarList,
    catalog_prototypes: Sequence[StellarObject] | None = None,
    reference_time: datetime | None = None,
) -> list[StellarObject]:
    """Make fresh star records for one session, in the list's order.

    Each session gets its own records, because a session's measurements are
    kept on them. An outside star's position is moved to the date of the
    session's reference frame.

    Parameters
    ----------
    star_list : `RunStarList`
        The run's star list.
    catalog_prototypes : `Sequence` [`StellarObject`], optional
        The run's records after the catalog's variability answers were read
        into them once (see `batch.fill_catalog_variability`). Each new record
        copies the answers of the prototype at the same place. Left out, the
        new records have no answers (the call that makes the prototypes).
    reference_time : `datetime`, optional
        When the session's reference frame was taken (UTC). Without it an
        outside star stays at its 2016.0 position.

    Returns
    -------
    stars : `list` [`StellarObject`]
        One record per star: id, name, aliases, sky position, Gaia number and
        magnitude, with `is_catalog_identified` set. They hold no
        measurement yet.
    """
    ra = star_list.ra_deg.copy()
    dec = star_list.dec_deg.copy()
    motion = star_list.proper_motion()
    if motion is not None and reference_time is not None:
        moved_ra, moved_dec = motion.positions_at(Time(reference_time, scale="utc"))
        ra[motion.indices] = moved_ra
        dec[motion.indices] = moved_dec
    # Every field goes into the constructor in one call: setting a field on
    # the finished record runs the model's checks again, which costs more than
    # making the record (the list holds tens of thousands of stars).
    right_ascensions = ra.tolist()
    declinations = dec.tolist()
    magnitudes = star_list.g_mag.tolist()
    stars = []
    for index in range(len(star_list)):
        fields: dict[str, Any] = {
            "id": star_list.library_ids[index],
            "name": star_list.names[index],
            "aliases": list(star_list.aliases[index]),
            "right_ascension": right_ascensions[index],
            "declination": declinations[index],
            "is_catalog_identified": True,
            "gaia_dr3_source_id": star_list.gaia_source_ids[index],
        }
        if math.isfinite(magnitudes[index]):
            fields["magnitude"] = magnitudes[index]
        if catalog_prototypes is not None:
            prototype = catalog_prototypes[index]
            fields["simbad_object_types"] = prototype.simbad_object_types
            fields["vsx_variability_type"] = prototype.vsx_variability_type
            fields["gaia_variable_flag"] = prototype.gaia_variable_flag
        stars.append(StellarObject(**fields))
    return stars


def log_star_list(star_list: RunStarList, merged_count: int, target_id: str) -> None:
    """Say in the log what the run's star list holds.

    Parameters
    ----------
    star_list : `RunStarList`
        The run's star list.
    merged_count : `int`
        How many blended sources were merged into a brighter star.
    target_id : `str`
        The target, for the log.
    """
    logger.info(
        "[%s] The run's star list holds %s stars: %s from the stack and %s outside its area "
        "(%s blended sources merged; %s Gaia tiles not in the cache).",
        target_id,
        len(star_list),
        len(star_list) - star_list.stars_outside_count,
        star_list.stars_outside_count,
        merged_count,
        star_list.missing_gaia_tile_count,
    )
