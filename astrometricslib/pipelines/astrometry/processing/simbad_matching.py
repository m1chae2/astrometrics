"""Names stars from the local catalogs, SIMBAD and Gaia.

This layer of `StarIdentifier` (see `star_identifier`) names each detected
star. `identify_stars_with_wcs` runs the whole naming and needs a plate
solution: a frame with none gets no names here. The position the mount
reported is never used in its place. It can be minutes of arc off, and the
nearest catalog entry is then often the wrong star. The order is:

1. **The local catalogs** (Skiff and the IAU list, on the disk, see
   `pipelines/shared/local_star_names.py`) are searched first for every star.
   Their answer decides the star's display name (an IAU proper name, then a
   Bayer name, then the HD number), its V magnitude and its comparison
   spectral type, and names the local catalog as the source of those values.
   A star with an HD number is saved as ``HD <number>`` unless Gaia matches
   it (then ``Gaia DR3 <number>``).
2. **SIMBAD** asks for the stars in the image area in one region query, keeps
   the single stars, and matches each detected star to its nearest entry. A
   star close to a brighter entry it cannot be told apart from takes that
   entry (`brightest_unresolved_entry_index`). SIMBAD still supplies object
   types and names for the stars the local catalogs lack, but the local
   values win for the name, magnitude and spectral type.
3. **Gaia DR3** names the stars SIMBAD did not. SIMBAD comes first because it
   knows a star's common names, which tell a reader more than a number.
4. **The position** names the rest (``FIELD_J...``).

After step 1, a bright star whose core is clipped flat is given to the
detection on that core, which moves to the middle of the clipped area (see
`catalog_matching.bright_stars_in_cores`). The finder cannot center such a
star, so the nearest-star distance alone can miss it.

SIMBAD is not asked at all (`_simbad_can_be_skipped`) when the local
catalogs found at least one star, the target is a star (its record gives a
non-extended object type, so no object type is needed from SIMBAD), and every
detected star that the local catalogs do not answer has a Gaia match. Then
the stars Gaia does not name are the ones the local catalogs name, so the
request would add nothing. With no local catalog on the disk, or any star that
neither answers, SIMBAD is asked as before.

SIMBAD is asked once per image. A run limits its total SIMBAD time
(`simbad_time_budget`, `SIMBAD_TIME_BUDGET_SECONDS`). When the question
fails or the time runs out, the stars are named from Gaia only and the
image's later steps do not ask SIMBAD again (`simbad_region_failed`).
"""

import contextlib
import logging
import math
from collections.abc import Generator
from dataclasses import dataclass
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.wcs import WCS
from astropy.wcs.utils import proj_plane_pixel_scales

from astrometricslib._internal.drivers import outside_services
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.astrometry.post_processing.assess_match_quality import assess_match_quality
from astrometricslib.pipelines.astrometry.processing.catalog_matching import (
    ADDED_CORE_STAR,
    bright_stars_in_cores,
    pixels_to_sky,
)
from astrometricslib.pipelines.astrometry.processing.extended_catalog_entry import (
    is_extended_object_type,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_matching import (
    GaiaFieldMatching,
    read_catalog_magnitude,
)
from astrometricslib.pipelines.astrometry.processing.gaia_match import record_plate_scale
from astrometricslib.pipelines.shared.catalog_star_identity import (
    CATALOG_MATCH_RADIUS_ARCSEC,
    name_simbad_star,
)
from astrometricslib.pipelines.shared.catalog_values_from_rows import catalog_values_from_simbad
from astrometricslib.pipelines.shared.local_star_names import (
    UNRESOLVED_COMPANION_RADIUS_ARCSEC,
    LocalStarAnswer,
    apply_local_answer,
    epoch_of,
    look_up_local_star,
)
from astrometricslib.pipelines.shared.simbad_object_types import (
    STAR_REGION_VOTABLE_FIELDS,
    simbad_row_identifiers,
)
from astrometricslib.pipelines.shared.stored_variability import catalog_variability_from_answers
from astrometricslib.utilities.exceptions import DATA_ERRORS

logger = logging.getLogger(__name__)


# `UNRESOLVED_COMPANION_RADIUS_ARCSEC` is declared in
# `pipelines/shared/local_star_names.py`, which the local naming also uses.


# The longest one astrometry run may wait on SIMBAD in all: every request,
# and its tiles count. On M 27 (2026-12-16) a
# run took 881 s, 766 s of them waiting on SIMBAD, against 171 s when SIMBAD
# answered quickly. A chosen limit, not a measured one: about one slow
# region question. Past it, the stars are named from Gaia only, with a note.
SIMBAD_TIME_BUDGET_SECONDS = TunedParameter(
    name="astrometry.simbad_time_budget_seconds",
    default=60.0,
    unit="s",
    description="The total time one astrometry run may spend waiting on SIMBAD.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)


# A detected star that the local catalogs name by position takes a Gaia match
# only when the Gaia star is not much fainter than the catalog's V magnitude.
# Gaia's G differs from V by about 0.1 mag for a sun-like star and up to 2
# mag for a very red one, so 3 mag separates "the same star in another band"
# from "a faint neighbor inside the match radius" (a bright star's neighbors
# are 10 or more magnitudes fainter). A design estimate, not yet measured.
LOCAL_GAIA_MAGNITUDE_TOLERANCE = TunedParameter(
    name="astrometry.local_gaia_magnitude_tolerance",
    default=3.0,
    unit="mag",
    description="Largest amount a Gaia match may be fainter than the local catalogs' magnitude of the star.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)


@contextlib.contextmanager
def simbad_time_budget() -> Generator[None]:
    """Limit the total SIMBAD time of the work inside a ``with`` block.

    Every SIMBAD request inside the block shares `SIMBAD_TIME_BUDGET_SECONDS`.
    A block inside another one shares the outer block's time.

    Yields
    ------
    None
    """
    seconds = float(resolve(SIMBAD_TIME_BUDGET_SECONDS).value)
    with outside_services.service_time_budget(outside_services.SIMBAD, seconds):
        yield


def brightest_unresolved_entry_index(
    star_coord: SkyCoord, nearest_index: int, simbad_coords: SkyCoord, result_table: Any
) -> int:
    """Pick the brightest catalog entry that a star cannot be told from.

    Parameters
    ----------
    star_coord : `astropy.coordinates.SkyCoord`
        Where the detected star is on the sky.
    nearest_index : `int`
        The index of the nearest catalog entry.
    simbad_coords : `astropy.coordinates.SkyCoord`
        The positions of every catalog entry, lined up with `result_table`.
    result_table : `astropy.table.Table`
        The catalog rows.

    Returns
    -------
    index : `int`
        The index of the brightest entry (lowest V magnitude) within
        `UNRESOLVED_COMPANION_RADIUS_ARCSEC` of the star, or
        `nearest_index` when there is only one, or none has a magnitude.
        An entry with no magnitude is treated as the faintest.
    """
    separations = star_coord.separation(simbad_coords).arcsec
    candidates = np.flatnonzero(separations <= resolve(UNRESOLVED_COMPANION_RADIUS_ARCSEC).value)
    if candidates.size < 2:
        return nearest_index
    magnitudes = [
        read_catalog_magnitude(result_table[int(index)], ["V", "FLUX_V", "flux_v", "flux(V)"])
        for index in candidates
    ]
    if all(magnitude is None for magnitude in magnitudes):
        return nearest_index
    brightest = min(
        range(len(candidates)),
        key=lambda position: math.inf if magnitudes[position] is None else magnitudes[position],
    )
    return int(candidates[brightest])


def _is_unresolved_match(star_coord: SkyCoord, simbad_coords: SkyCoord) -> bool:
    """Check whether a star's SIMBAD match was ambiguous.

    Shares `UNRESOLVED_COMPANION_RADIUS_ARCSEC` with
    `brightest_unresolved_entry_index`, which is the function that
    actually resolves the ambiguity by picking the brightest candidate;
    this only reports whether that resolution happened, so a caller can
    record it on `CatalogMatchQuality.is_ambiguous`.

    Returns
    -------
    is_ambiguous : `bool`
        True if two or more catalog entries sat within
        `UNRESOLVED_COMPANION_RADIUS_ARCSEC` of the star.
    """
    separations = star_coord.separation(simbad_coords).arcsec
    return int(np.count_nonzero(separations <= resolve(UNRESOLVED_COMPANION_RADIUS_ARCSEC).value)) >= 2


def naming_circle(wcs: WCS, width: int, height: int) -> tuple[float, float, float]:
    """Give the sky circle the naming of a stack asks SIMBAD about.

    The circle is centered on the image and reaches its corners, plus 2%.

    Parameters
    ----------
    wcs : `astropy.wcs.WCS`
        The image's plate solution.
    width, height : `int`
        The image size in pixels.

    Returns
    -------
    ra_deg, dec_deg, radius_deg : `float`
        The center and radius, in degrees.
    """
    center = wcs.pixel_to_world(width / 2.0, height / 2.0)
    corner = wcs.pixel_to_world(0.0, 0.0)
    return float(center.ra.deg), float(center.dec.deg), float(center.separation(corner).deg) * 1.02


@dataclass(frozen=True)
class SimbadRegionAnswer:
    """The stars SIMBAD gave for one circle of sky, and the circle asked.

    Attributes
    ----------
    ra_deg, dec_deg : `float`
        The center of the circle, in degrees.
    radius_deg : `float`
        The radius of the circle, in degrees.
    table : `astropy.table.Table`
        The single-star rows SIMBAD gave.
    coords : `astropy.coordinates.SkyCoord`
        The positions of `table`, in the same order.
    """

    ra_deg: float
    dec_deg: float
    radius_deg: float
    table: Any
    coords: SkyCoord


class SimbadMatching(GaiaFieldMatching):
    """The SIMBAD matching layer of `StarIdentifier`."""

    # The last SIMBAD answer, so the naming of the same image can reuse it
    # (see `_simbad_region_for`). `None` before the first answer.
    simbad_region_answer: SimbadRegionAnswer | None = None
    # Whether the image is a stack, which is named after the run (set by
    # `use_image_header`).
    image_is_stack: bool = False
    # Whether SIMBAD failed (or the run's SIMBAD time ran out) for this
    # image, so later steps name from Gaia only and do not ask again.
    simbad_region_failed: bool = False
    # The folder of the downloaded catalogs; `None` is the app's folder (tests
    # point it at a small folder).
    local_catalog_folder: str | None = None
    # Whether the target may be an extended object whose SIMBAD object type
    # the run needs. Set by the pipeline from the target record; `True` (ask
    # SIMBAD) when the record says nothing.
    target_may_need_object_types: bool = True
    # How many stars of the last image the local catalogs answered, and whether
    # SIMBAD was left unasked because they did (read by the run's summary).
    local_answer_count: int = 0
    simbad_skipped_for_local_answers: bool = False
    # The numbered clipped star cores of the imaging stack being named (see
    # `catalog_matching.label_saturated_cores`); `None` when it has none.
    saturated_cores: np.ndarray | None = None

    def _simbad_region_for(
        self, ra_center: float, dec_center: float, radius_deg: float, wcs: WCS | None, width: int, height: int
    ) -> tuple[Any, SkyCoord] | tuple[None, None]:
        """Give the SIMBAD stars of a circle, asking SIMBAD only when needed.

        The kept answer is used when its circle holds the wanted circle. Its
        rows are then cut to the wanted circle, so the answer is the one a
        new query would give. When SIMBAD already failed for this image
        (`simbad_region_failed`), it is not asked again. Otherwise SIMBAD is
        asked once for the wanted circle, and that answer is kept.

        Parameters
        ----------
        ra_center, dec_center : `float`
            The center of the wanted circle, in degrees.
        radius_deg : `float`
            The radius of the wanted circle, in degrees.
        wcs : `astropy.wcs.WCS` or `None`
            The image's plate solution.
        width, height : `int`
            The image size in pixels.

        Returns
        -------
        result_table, simbad_coords : `astropy.table.Table`, `SkyCoord`
            The stars and their positions, or `None` for both when SIMBAD
            had none or could not be asked.
        """
        kept = self.simbad_region_answer
        if kept is not None:
            wanted = SkyCoord(ra_center * u.deg, dec_center * u.deg)
            kept_center = SkyCoord(kept.ra_deg * u.deg, kept.dec_deg * u.deg)
            if float(kept_center.separation(wanted).deg) + radius_deg <= kept.radius_deg:
                inside = np.asarray(kept.coords.separation(wanted).deg <= radius_deg)
                if not inside.any():
                    return None, None
                if inside.all():
                    return kept.table, kept.coords
                return kept.table[inside], kept.coords[inside]
        if self.simbad_region_failed:
            logger.info("SIMBAD failed earlier for this image, so it is not asked again.")
            return None, None
        return self._query_simbad_region(
            ra_center, dec_center, wcs, width, height, radius_deg_override=radius_deg
        )

    def _query_simbad_region(
        self,
        ra_center: float,
        dec_center: float,
        wcs: WCS | None,
        width: int,
        height: int,
        radius_deg_override: float | None = None,
    ) -> tuple[Any, SkyCoord] | tuple[None, None]:
        """Download a chunk of the SIMBAD database for our specific image area.

        We filter out galaxies and nebulae because our algorithm only
        cares about stars.

        Returns
        -------
        result_table, simbad_coords : `astropy.table.Table`, `SkyCoord`
            The list of known stars and their coordinates, or None if the
            download failed.
        """
        # Calculate a reasonable radius based on image size (if
        # WCS is available)
        radius_deg = 0.2  # default 12 arcmin
        if radius_deg_override is not None:
            radius_deg = radius_deg_override
        elif wcs and width and height:
            try:
                pixel_scales = proj_plane_pixel_scales(wcs)  # in degrees
                fov_x = pixel_scales[0] * width
                fov_y = pixel_scales[1] * height
                radius_deg = max(fov_x, fov_y) / 2.0 * 1.1  # 10% buffer
            except DATA_ERRORS as e:
                logger.warning("Failed to calculate FOV from WCS: %s", e)

        logger.info(
            "Querying SIMBAD bulk region at %.4f, %.4f with %.3f degree radius...",
            ra_center,
            dec_center,
            radius_deg,
        )
        try:
            coord = SkyCoord(ra_center * u.deg, dec_center * u.deg)
            result_table = self.simbad.query_region(
                coord,
                radius=f"{radius_deg}d",
                # "ids" carries the common names used to label a star.
                # "alltypes" lists every object type, not just the main one:
                # the main type of the eclipsing binary Algol is "SB*".
                votable_fields=STAR_REGION_VOTABLE_FIELDS,
                row_limit=5000,  # Prevent massive result sets
            )
        except (ExternalServiceError, ValueError) as simbad_error:
            # A SIMBAD that was left off by the user's choice is information.
            logger.log(getattr(simbad_error, "log_level_number", logging.WARNING), "%s", simbad_error)
            self.simbad_region_failed = True
            return None, None

        if result_table is None or len(result_table) == 0:
            logger.info("No SIMBAD results for this region.")
            return None, None

        logger.info("  Found %s potential matches in SIMBAD.", len(result_table))

        # Exclude non-stellar SIMBAD entries (galaxies, nebulae,
        # clusters, etc). A detected point source can never
        # legitimately be a galaxy, no matter how close the catalog
        # position is, so these must be dropped before any nearest-
        # neighbor matching is done below - otherwise a coincidentally
        # nearby (or arbitrarily first-listed) extended object can be
        # mistaken for the star.
        result_table = self._filter_stellar_rows(result_table)
        if result_table is None or len(result_table) == 0:
            message = (
                "No stellar-type SIMBAD entries found in field (only non-stellar catalog objects, "
                "e.g. galaxies, were nearby); leaving detected star(s) with generic 'Star N' labels."
            )
            logger.warning(message)
            return None, None

        logger.info("SIMBAD table columns: %s", result_table.colnames)
        logger.info("Creating SkyCoord for SIMBAD matches...")
        try:
            # Use actual column names from SIMBAD response
            ra_col = next((c for c in ["ra", "RA_d", "RA"] if c in result_table.colnames), "ra")
            dec_col = next((c for c in ["dec", "DEC_d", "DEC"] if c in result_table.colnames), "dec")

            # Check if columns already have units
            ra_vals = result_table[ra_col]
            dec_vals = result_table[dec_col]

            if not hasattr(ra_vals, "unit") or ra_vals.unit is None:
                ra_vals = ra_vals * u.deg
            if not hasattr(dec_vals, "unit") or dec_vals.unit is None:
                dec_vals = dec_vals * u.deg

            simbad_coords = SkyCoord(ra=ra_vals, dec=dec_vals)
        except DATA_ERRORS:
            logger.exception("SkyCoord creation failed")
            return None, None

        self.simbad_region_answer = SimbadRegionAnswer(
            float(ra_center), float(dec_center), float(radius_deg), result_table, simbad_coords
        )
        return result_table, simbad_coords

    def identify_stars_with_wcs(
        self,
        stellar_objects: list[StellarObject],
        wcs: WCS,
        width: int,
        height: int,
    ) -> list[StellarObject]:
        """Name every detected star, local catalogs first.

        Here is the order we follow to name a star:

        1. **Local catalogs**: The Skiff and IAU files on the disk are searched
           first. Where they know a star, their name, V magnitude and
           comparison spectral type win, and a star with an HD number is
           saved as ``HD <number>`` unless Gaia matches it.
        2. **SIMBAD**: We check SIMBAD because it has the most famous
           stars, and for the object types. It is left out when the local
           catalogs and Gaia name every star (see `_simbad_can_be_skipped`).
        3. **Gaia DR3**: If SIMBAD doesn't know the star, we check Gaia, which
           has over a billion faint stars.
        4. **Position**: If no database knows the star, we name it based
           on its coordinates (like `FIELD_J123.4+45.6`). This gives the star
           a permanent name without making up a fake one.

        Parameters
        ----------
        stellar_objects : `list` [`StellarObject`]
            The stars we want to name.
        wcs : `astropy.wcs.WCS`
            The map data that tells us where in the sky we are looking.
        width, height : `int`
            The size of the image, which helps us know how big an area to
            search.

        Returns
        -------
        stellar_objects : `list` [`StellarObject`]
            The updated list of named stars.
        """
        self._nearest_catalog_by_star = {}
        self.field_catalog_density_per_square_degree = None
        if not stellar_objects:
            return stellar_objects

        record_plate_scale(wcs)
        logger.info("Starting SIMBAD identification for %s sources...", len(stellar_objects))

        try:
            ra_center = wcs.wcs.crval[0]
            dec_center = wcs.wcs.crval[1]
        except DATA_ERRORS:
            logger.warning("Could not determine field center from WCS; skipping SIMBAD identification.")
            return stellar_objects

        sky_positions, ra_center, dec_center, query_radius_deg = self._project_stars_to_sky(
            stellar_objects, wcs, ra_center, dec_center
        )

        local_answers = self._look_up_local_catalogs(stellar_objects, sky_positions)
        self._name_saturated_cores(stellar_objects, sky_positions, local_answers, wcs)
        self.local_answer_count = len(local_answers)
        self.simbad_skipped_for_local_answers = False

        if self._simbad_can_be_skipped(stellar_objects, sky_positions, local_answers, wcs, width, height):
            self.simbad_skipped_for_local_answers = True
            logger.info(
                "SIMBAD is not asked: the local catalogs answer %s stars and Gaia names the others.",
                len(local_answers),
            )
            unmatched_after_simbad = list(stellar_objects)
        else:
            unmatched_after_simbad = self._match_stars_against_simbad(
                stellar_objects, sky_positions, ra_center, dec_center, wcs, width, height, query_radius_deg
            )

        if unmatched_after_simbad:
            still_unmatched = self._match_stars_against_gaia(
                unmatched_after_simbad, sky_positions, wcs, width, height
            )
            self._check_query_depth(stellar_objects)
            still_unmatched.extend(
                self._reject_mismatched_gaia_matches(unmatched_after_simbad, local_answers)
            )
            self._assign_field_ids(still_unmatched, sky_positions)

        for stellar_object in stellar_objects:
            answer = local_answers.get(id(stellar_object))
            if answer is not None:
                apply_local_answer(stellar_object, answer)
        return stellar_objects

    def _look_up_local_catalogs(
        self,
        stellar_objects: list[StellarObject],
        sky_positions: dict[int, tuple[float, float]],
    ) -> dict[int, LocalStarAnswer]:
        """Search the local catalogs for every detected star.

        Parameters
        ----------
        stellar_objects : `list` [`StellarObject`]
            The detected stars.
        sky_positions : `dict`
            Maps `id(stellar_object)` to its `(ra, dec)` in degrees.

        Returns
        -------
        answers : `dict` [`int`, `LocalStarAnswer`]
            For each star the catalogs know, by `id(stellar_object)`. Each
            star takes the nearest catalog star within
            `CATALOG_MATCH_RADIUS_ARCSEC`; a catalog star that is nearest to
            two detections answers the closer one only.
        """
        radius_arcsec = float(resolve(CATALOG_MATCH_RADIUS_ARCSEC).value)
        found: list[tuple[StellarObject, LocalStarAnswer, float]] = []
        for stellar_object in stellar_objects:
            position = sky_positions.get(id(stellar_object))
            if position is None:
                continue
            answer = look_up_local_star(
                position[0], position[1], radius_arcsec, self.local_catalog_folder, self._picture_epoch()
            )
            if answer is not None:
                found.append((stellar_object, answer, answer.separation_arcsec))
        # A catalog star names one detection: the closest.
        best: dict[tuple[float, float], tuple[StellarObject, LocalStarAnswer, float]] = {}
        for entry in found:
            key = (round(entry[1].ra_deg, 6), round(entry[1].dec_deg, 6))
            if key not in best or entry[2] < best[key][2]:
                best[key] = entry
        answers = {id(star): answer for star, answer, _ in best.values()}
        if answers:
            logger.info("The local catalogs answer %s of %s stars.", len(answers), len(stellar_objects))
        return answers

    def _name_saturated_cores(
        self,
        stellar_objects: list[StellarObject],
        sky_positions: dict[int, tuple[float, float]],
        local_answers: dict[int, LocalStarAnswer],
        wcs: WCS,
    ) -> None:
        """Give each clipped star core its bright catalog star.

        When no detection on a core took its bright star by distance (see
        `catalog_matching.bright_stars_in_cores`), the brightest detection of
        the core takes it and moves to the middle of the core: its pixel
        position, its sky position and its row of the detections table. A
        detection off the core that had taken the star loses it. When the core
        holds no detection, the one that had taken the star moves in; with
        none at all, a star is added at the middle of the core.

        Parameters
        ----------
        stellar_objects : `list` [`StellarObject`]
            The detected stars, brightest first. A star added here goes to the
            front, as the brightest.
        sky_positions : `dict`
            Maps `id(stellar_object)` to its `(ra, dec)` in degrees. Updated
            for a star that moves.
        local_answers : `dict` [`int`, `LocalStarAnswer`]
            The local catalogs' answers by `id(stellar_object)`. Updated.
        wcs : `astropy.wcs.WCS`
            The solved sky map.
        """
        if self.saturated_cores is None:
            return
        placed = [star for star in stellar_objects if id(star) in sky_positions]
        sources = [self._source_of(star) for star in placed]
        added: list[StellarObject] = []
        for core in bright_stars_in_cores(
            self.saturated_cores,
            [source.get("x_centroid", source.get("xcentroid")) for source in sources],
            [source.get("y_centroid", source.get("ycentroid")) for source in sources],
            wcs,
            self.local_catalog_folder,
            self._picture_epoch(),
        ):
            names = set(core.answer.identifiers)
            holders = [
                index
                for index, other in enumerate(placed)
                if id(other) in local_answers and names & set(local_answers[id(other)].identifiers)
            ]
            if set(holders) & set(core.members):
                continue
            for index in holders:
                del local_answers[id(placed[index])]
            movable = [*core.members, *holders]
            if movable:
                stellar_object, source = placed[movable[0]], sources[movable[0]]
                for key, value in (("x", core.x), ("y", core.y)):
                    for column in (f"{key}_centroid", f"{key}centroid"):
                        if column in source:
                            source[column] = value
                done = "its detection is moved to the middle"
            else:
                stellar_object = self._make_core_star(core.x, core.y)
                added.append(stellar_object)
                done = "nothing was detected there, so it is added at the middle"
            ra, dec = pixels_to_sky(wcs, core.x, core.y)
            sky_positions[id(stellar_object)] = (float(ra[0]), float(dec[0]))
            self._set_measured_sky(stellar_object, *sky_positions[id(stellar_object)])
            local_answers[id(stellar_object)] = core.answer
            star_name = core.answer.identifiers[0]
            logger.info("The bright star %s lies in a clipped star core; %s.", star_name, done)
        stellar_objects[:0] = added

    def _picture_epoch(self) -> float | None:
        """Give the date of the picture, for the catalogs' star positions.

        Returns
        -------
        epoch : `float` or `None`
            The Julian year of the middle of the exposure, else of its start;
            `None` when the header gives no date.
        """
        return epoch_of(self.stack_mid_time or self.observation_time)

    def _make_core_star(self, x: float, y: float) -> StellarObject:
        """Make the entry of a clipped core that holds no detection.

        It has a position, the middle of the core, and no flux or width: a
        clipped star's cannot be measured, and nothing was detected.

        Parameters
        ----------
        x, y : `float`
            The middle of the core, 0-based.

        Returns
        -------
        stellar_object : `StellarObject`
            With a placeholder id, to be named.
        """
        placeholder = f"Star_{len(self._sources_by_star) + 1}"
        stellar_object = StellarObject(id=placeholder, name=placeholder)
        source = {"xcentroid": float(x), "ycentroid": float(y), ADDED_CORE_STAR: True}
        self._sources_by_star[id(stellar_object)] = (stellar_object, source)
        return stellar_object

    def _reject_mismatched_gaia_matches(
        self,
        stars: list[StellarObject],
        local_answers: dict[int, LocalStarAnswer],
    ) -> list[StellarObject]:
        """Undo a Gaia match that cannot be the star the local catalogs name.

        A bright star Gaia does not list (Vega, gamma Cassiopeiae) can have a
        faint Gaia star inside the match radius. The nearest Gaia star would
        then give the bright star a faint star's id. A star with a local V
        magnitude whose Gaia match is fainter than that by more than
        `LOCAL_GAIA_MAGNITUDE_TOLERANCE` loses the Gaia match.

        Parameters
        ----------
        stars : `list` [`StellarObject`]
            The stars the Gaia matching ran on.
        local_answers : `dict` [`int`, `LocalStarAnswer`]
            The local catalogs' answers.

        Returns
        -------
        rejected : `list` [`StellarObject`]
            The stars whose Gaia match was undone; they have no catalog
            values or id, so the caller names them from the position.
        """
        tolerance = float(resolve(LOCAL_GAIA_MAGNITUDE_TOLERANCE).value)
        rejected: list[StellarObject] = []
        for stellar_object in stars:
            answer = local_answers.get(id(stellar_object))
            catalog = stellar_object.catalog
            if (
                answer is None
                or answer.magnitude is None
                or catalog is None
                or catalog.band != "G"
                or catalog.mag is None
                or catalog.mag - answer.magnitude <= tolerance
            ):
                continue
            logger.info(
                "  Gaia match %s (G %.1f) is much fainter than the local star (%.1f); not the same star.",
                stellar_object.id,
                catalog.mag,
                answer.magnitude,
            )
            stellar_object.catalog = None
            rejected.append(stellar_object)
        return rejected

    def _simbad_can_be_skipped(
        self,
        stellar_objects: list[StellarObject],
        sky_positions: dict[int, tuple[float, float]],
        local_answers: dict[int, LocalStarAnswer],
        wcs: WCS,
        width: int,
        height: int,
    ) -> bool:
        """Say whether the SIMBAD region question can be left out.

        It can when the local catalogs answered at least one star, the target
        does not need an object type from SIMBAD, and every placed star the
        local catalogs did not answer has a Gaia match. Gaia's answer is only
        read here; the matching itself runs later.

        Parameters
        ----------
        stellar_objects : `list` [`StellarObject`]
            The detected stars.
        sky_positions : `dict`
            Maps `id(stellar_object)` to its `(ra, dec)` in degrees.
        local_answers : `dict` [`int`, `LocalStarAnswer`]
            The local catalogs' answers.
        wcs : `astropy.wcs.WCS`
            The solved sky map.
        width, height : `int`
            The image size in pixels.

        Returns
        -------
        can_skip : `bool`
            `True` when SIMBAD need not be asked.
        """
        if not local_answers or self.target_may_need_object_types:
            return False
        unanswered = [
            star for star in stellar_objects if id(star) in sky_positions and id(star) not in local_answers
        ]
        if not unanswered:
            return True
        try:
            field = self._prepare_field_gaia_stars(wcs, width, height)
        except DATA_ERRORS:
            return False
        if field.table is None or field.coords is None or field.missing_tiles:
            return False
        gaia_coords = self._move_gaia_coords_to_observation_epoch(field.table, field.coords)
        nearest = self._nearest_entries(unanswered, sky_positions, gaia_coords)
        match_radius_arcsec = resolve(CATALOG_MATCH_RADIUS_ARCSEC).value
        return all(nearest.get(id(star), (0, math.inf))[1] < match_radius_arcsec for star in unanswered)

    def _match_stars_against_simbad(
        self,
        stellar_objects: list[StellarObject],
        sky_positions: dict[int, tuple[float, float]],
        ra_center: float,
        dec_center: float,
        wcs: WCS,
        width: int,
        height: int,
        query_radius_deg: float | None,
    ) -> list[StellarObject]:
        """Match every detected star against a bulk SIMBAD region query.

        A star within `CATALOG_MATCH_RADIUS_ARCSEC` of a SIMBAD entry
        is identified from that match; every other star is left with
        its sky position recorded and deferred to the Gaia fallback.

        Returns
        -------
        unmatched_after_simbad : `list` [`StellarObject`]
            The stars SIMBAD could not identify.
        """
        if self.image_is_stack and query_radius_deg is not None and wcs is not None and width and height:
            # A stack is named after this run from this answer, so ask for a
            # circle that holds both the detections and the naming circle.
            try:
                name_ra, name_dec, name_radius = naming_circle(wcs, width, height)
                offset = float(
                    SkyCoord(name_ra * u.deg, name_dec * u.deg)
                    .separation(SkyCoord(ra_center * u.deg, dec_center * u.deg))
                    .deg
                )
                ra_center, dec_center = name_ra, name_dec
                query_radius_deg = max(name_radius, offset + query_radius_deg)
            except DATA_ERRORS as error:
                logger.warning(
                    "The naming circle could not be found, so SIMBAD gets the detections' circle: %s", error
                )
        result_table, simbad_coords = self._query_simbad_region(
            ra_center, dec_center, wcs, width, height, radius_deg_override=query_radius_deg
        )

        unmatched_after_simbad: list[StellarObject] = []
        match_radius_arcsec = resolve(CATALOG_MATCH_RADIUS_ARCSEC).value

        logger.info(
            "Matching %s detected stars against %s SIMBAD entries...",
            len(stellar_objects),
            len(simbad_coords) if simbad_coords is not None else 0,
        )
        nearest = self._nearest_entries(
            stellar_objects, sky_positions, simbad_coords if result_table is not None else None
        )
        for stellar_object in stellar_objects:
            position = sky_positions.get(id(stellar_object))
            if position is None:
                logger.warning("Star %s has no centroid; skipping.", stellar_object.name)
                unmatched_after_simbad.append(stellar_object)
                continue
            ra, dec = position
            index, separation_arcsec = nearest.get(id(stellar_object), (0, math.inf))
            if separation_arcsec < match_radius_arcsec:
                star_coord = SkyCoord(ra * u.deg, dec * u.deg)
                is_ambiguous = _is_unresolved_match(star_coord, simbad_coords)
                index = brightest_unresolved_entry_index(star_coord, index, simbad_coords, result_table)
                self._apply_simbad_match(
                    stellar_object,
                    result_table[index],
                    float(simbad_coords[index].ra.deg),
                    float(simbad_coords[index].dec.deg),
                    separation_arcsec,
                    is_ambiguous=is_ambiguous,
                )
                # The separation between where the solved WCS put this star
                # and where the catalog says it is, which is the only direct
                # measure of how good the solution is.
                self._note_match_separation(stellar_object, separation_arcsec)
                logger.info("  SIMBAD match: %s at (%.4f, %.4f)", stellar_object.name, ra, dec)
                continue

            # SIMBAD had no match; the star keeps its measured position
            # (`sky`) and goes to the Gaia fallback.
            unmatched_after_simbad.append(stellar_object)

        simbad_match_count = len(stellar_objects) - len(unmatched_after_simbad)
        logger.info(
            "SIMBAD matched %s / %s stars; %s deferred to Gaia DR3 fallback.",
            simbad_match_count,
            len(stellar_objects),
            len(unmatched_after_simbad),
        )

        return unmatched_after_simbad

    @staticmethod
    def _filter_stellar_rows(result_table):  # ruff: ignore[missing-return-annotation-for-static-method, unannotated-parameter]
        """Filter the SIMBAD results to only include individual stars.

        This removes galaxies, nebulae, and star clusters. Our algorithm only
        looks for small dots of light, so it won't find a whole galaxy anyway.

        Returns
        -------
        result_table : `astropy.table.Table`
            The list with only single stars included.
        """
        otype_col = next((c for c in ["OTYPE", "otype"] if c in result_table.colnames), None)
        sp_type_col = next((c for c in ["SP_TYPE", "sp_type"] if c in result_table.colnames), None)

        if otype_col is None:
            logger.warning("SIMBAD result has no OTYPE column; cannot exclude non-stellar catalog matches.")
            return result_table

        def _is_masked(value):  # ruff: ignore[missing-return-annotation-for-private-function, unannotated-parameter]
            return value is None or (hasattr(value, "mask") and bool(value.mask))

        stellar_mask = []
        for row in result_table:
            otype_val = row[otype_col]
            otype = "" if _is_masked(otype_val) else str(otype_val).strip().upper()
            if not _is_masked(otype_val) and is_extended_object_type(str(otype_val).strip()):
                # An extended object is never the star at the frame centre,
                # even when SIMBAD gives it a spectral type (M 57 has one).
                stellar_mask.append(False)
                continue

            spectral_type_val = row[sp_type_col] if sp_type_col else None
            has_spectral_type = not _is_masked(spectral_type_val) and str(spectral_type_val).strip() != ""

            # In SIMBAD, codes for individual stars end in '*' (like 'V*' or
            # 'WD*').
            # The code 'Cl*' stands for a star cluster, which is a group of
            # stars,
            # so we want to filter those out.
            is_individual_star = otype.endswith("*") and "CL" not in otype
            stellar_mask.append(is_individual_star or "STAR" in otype or has_spectral_type)

        stellar_mask = np.array(stellar_mask, dtype=bool)
        return result_table[stellar_mask]

    def _apply_simbad_match(
        self,
        stellar_object: StellarObject,
        match: Any,
        ra: float,
        dec: float,
        separation_arcsec: float,
        *,
        is_ambiguous: bool = False,
    ) -> None:
        """Copy the star details from SIMBAD into our star object.

        The id, name and aliases come from the naming step both
        identification paths share (`catalog_star_identity.name_simbad_star`).
        SIMBAD's position (and its proper motion, when the answer has one) go
        into the star's `catalog` values, with the match quality and what
        SIMBAD's object types say about variability. The star keeps the
        position we measured through the plate solution (``sky``, set when
        the stars were placed on the sky), so a later check can compare the
        two.

        Parameters
        ----------
        stellar_object : `StellarObject`
            The star. Changed in place.
        match : `astropy.table.Row`
            The SIMBAD row.
        ra, dec : `float`
            SIMBAD's position for the star, in degrees (epoch J2000.0).
        separation_arcsec : `float`
            How far our measured position is from SIMBAD's, in arcseconds.
        is_ambiguous : `bool`, optional
            Whether another entry lay too close to tell apart and the
            brightest was taken.
        """
        main_id, identifiers = simbad_row_identifiers(match)
        names = name_simbad_star(main_id or "Unknown", identifiers)
        # The astrometry run stamps its job on the record (see the runner).
        catalog = catalog_values_from_simbad(match, "", ra_deg=ra, dec_deg=dec)
        stellar_object.name = names.name
        stellar_object.id = names.record_id
        stellar_object.catalog = catalog.model_copy(
            update={
                "variability": catalog_variability_from_answers(catalog.object_types, None, None),
                "quality": assess_match_quality("simbad", separation_arcsec, is_ambiguous=is_ambiguous),
            }
        )
        magnitude_text = f"{catalog.mag:.2f}" if catalog.mag is not None else "unknown"
        logger.info(
            "  Identified: %s (%s, mag: %s) at %.4f, %.4f",
            stellar_object.name,
            catalog.spectral_type or "Unknown",
            magnitude_text,
            ra,
            dec,
        )
