"""Detect stars, map them to the sky, and identify their names.

This follows a step-by-step process to give every detected star a permanent
name:
  1. Search the star-name catalogs on the disk (see `simbad_matching`).
  2. Search the SIMBAD database (matching stars within 10 arcseconds).
  3. If SIMBAD has no match, search the Gaia DR3 database (matching within 10
  arcseconds).
  4. If all fail, name the star based on its coordinates (e.g.,
  ``FIELD_J{ra:.4f}{dec:+.4f}``).

This makes sure every star gets a stable, consistent name before it is saved to
the database, replacing temporary labels so duplicates are not saved.

`StarIdentifier` runs the steps for one image (`process_image`) and holds the
run's results. It builds on three layers, each in its own module, and each
may use the layers below it: `gaia_field_matching` (the run's state and the
Gaia naming), `simbad_matching` (the SIMBAD naming)
and `plate_solution_steps` (the solver's scale hints and the Gaia match). The
detection is in `star_detection` and the Gaia downloads in
`gaia_tile_queries`.
"""

import logging
import math
import warnings
from collections.abc import Callable
from typing import Any

import numpy as np
from astropy import units as u
from astropy.table import QTable
from astropy.time import Time
from astropy.wcs import WCS, FITSFixedWarning

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.drivers.fits_access import collapse_to_2d
from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib._internal.drivers.interfaces.plate_solve_driver import (
    PlateSolveDriver,
    read_fit_statistics,
    solve_failure_reason,
)
from astrometricslib._internal.drivers.interfaces.simbad_driver import SimbadDriver
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.plate_solution import PlateSolution
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.astrometry.pre_processing.source_detection import SourceDetector
from astrometricslib.pipelines.astrometry.processing.catalog_matching import (
    ADDED_CORE_STAR,
    keep_bright_star_detections,
    label_saturated_cores,
)
from astrometricslib.pipelines.astrometry.processing.detection_widths import measure_detection_widths
from astrometricslib.pipelines.astrometry.processing.gaia_depth import (
    GaiaDepthPrediction,
    predict_gaia_depth_from_header,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_matching import (
    FLAG_EXTENDED_DETECTIONS_DROPPED,
    FLAG_POINT_SOURCE_TEST_LIMITED,
    read_observation_time,
    read_stack_mid_time,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_stars import (
    FieldGaiaStars,
)
from astrometricslib.pipelines.astrometry.processing.gaia_match import GaiaMatch, record_plate_scale
from astrometricslib.pipelines.astrometry.processing.plate_solution_steps import PlateSolutionSteps
from astrometricslib.pipelines.astrometry.processing.point_source_test import (
    PointSourceReport,
    point_source_worker_pool,
)
from astrometricslib.pipelines.astrometry.processing.simbad_matching import SimbadRegionAnswer
from astrometricslib.pipelines.astrometry.processing.star_detection import (
    ViewingStars,
    find_run_stars,
    find_unique_stars,
)
from astrometricslib.utilities.exceptions import PlateSolveFailedError
from astrometricslib.utilities.frame_identity import filter_is_spectral

logger = logging.getLogger(__name__)


# SIMBAD's client configuration, request timeout and thread lock live in
# drivers/astroquery_simbad_driver.py, alongside every other external-service
# driver, rather than here: they describe how to talk to astroquery, not
# how this pipeline identifies a star.

# --- Gaia connection health -------------------------------------------------
#
# When a Gaia service fails, the outside-service gateway asks it no more in
# the run (see `_internal/drivers/outside_services`), and every later tile
# request fails at once with no network use. A later run tries once again.
# This run only records that it happened (see
# `_GaiaRunState.circuit_open`), so the quality summary can say so. Locally
# cached Gaia data is still used; SIMBAD identification is unaffected.

# The maximum number of stars to send to the plate solver (which figures out
# where the telescope is pointing). The solver only needs the brightest stars
# to work. Sending every faint star makes the math take much longer without
# helping the solve succeed. This limit only applies to solving the image;
# we still measure the brightness of every star later.
MAXIMUM_PLATE_SOLVE_SOURCES = 100


_DETECTION_COLUMNS = (
    ("xcentroid", u.pix),
    ("ycentroid", u.pix),
    ("flux", u.adu),
    ("fwhm", u.pix),
    ("radius_px", u.pix),
)
"""The measured columns of a stack's ``detections`` table and their units."""


def detection_table_from_rows(rows: dict[str, tuple[float, float, float, float, float]]) -> QTable:
    """Build a ``detections`` table from the star finder's rows.

    Parameters
    ----------
    rows : `dict` [`str`, `tuple`]
        For each star id, ``(xcentroid, ycentroid, flux, radius_px, fwhm)``:
        the pixel position (counted from 0), the flux in ADU, the radius in
        pixels and the full width at half maximum in pixels. NaN marks a
        missing number.

    Returns
    -------
    detections : `astropy.table.QTable`
        The table with ``star_id`` and the columns of `_DETECTION_COLUMNS`.
    """
    star_ids = list(rows)
    columns = {
        "star_id": np.array(star_ids, dtype=str),
        "xcentroid": [row[0] for row in rows.values()],
        "ycentroid": [row[1] for row in rows.values()],
        "flux": [row[2] for row in rows.values()],
        "fwhm": [row[4] for row in rows.values()],
        "radius_px": [row[3] for row in rows.values()],
    }
    table = QTable()
    table["star_id"] = columns["star_id"]
    for name, unit in _DETECTION_COLUMNS:
        table[name] = u.Quantity(np.asarray(columns[name], dtype=float), unit)
    return table


def empty_detection_table() -> QTable:
    """Give a ``detections`` table with no rows.

    Returns
    -------
    detections : `astropy.table.QTable`
        The table with the right columns and units and no stars.
    """
    return detection_table_from_rows({})


class StarIdentifier(PlateSolutionSteps):
    """The main tool for finding stars, mapping the image, and naming them."""

    def __init__(self, config: AppConfiguration | None = None, *, drivers: Drivers | None = None) -> None:
        """Set up the tools.

        Parameters
        ----------
        config : `AppConfiguration`, optional
            The system settings.
        drivers : `Drivers`, optional
            The plate solver and SIMBAD driver to use. Any left out is the
            built-in one (Astrometry.net, astroquery).
        """
        if config is None:
            from astrometricslib.foundation.config import get_configuration

            config = get_configuration()

        self.config = config
        self.detector = SourceDetector()

        # Extract API key for solver
        api_key = config.get_value(
            "Processing.Astrometry.Online Solver", "api_key", config.get_value("Astrometry", "api_key")
        )
        if api_key is not None and not isinstance(api_key, str) and hasattr(api_key, "_mock_methods"):
            api_key = "mock-api-key"
        drivers = drivers or Drivers()
        self.solver: PlateSolveDriver = drivers.plate_solve_or_default(api_key)
        self.simbad: SimbadDriver = drivers.simbad_or_default()
        self.stellar_objects: list[StellarObject] = []
        # The star finder's own row of each star this identifier made (see
        # `_build_stellar_objects_from_sources`), keyed by `id(star)`. The
        # pixel position, flux and radius are not kept on the star: they
        # belong to the stack, and `detection_table` writes them as its
        # ``detections`` table. The star is kept beside its row so its `id`
        # cannot be reused by another object.
        self._sources_by_star: dict[int, tuple[StellarObject, dict]] = {}
        # The stars of the last `process_image` call as the stack's
        # ``detections`` table (see `detection_table`).
        self.detections: QTable = empty_detection_table()
        self.sources_detected: int = 0
        # The stars the last `process_image` call found, every one of them
        # (before the cap on how many are named). The astrometry run saves
        # them next to a stack for the viewer's Detections overlay.
        self.detected_unique_sources: list[dict] = []
        # Whether `detect_stars` also finds the viewing list (close pairs
        # kept), from the same search and the same point-source test (see
        # `find_run_stars`). The astrometry run of a stack sets it, because it
        # saves that list next to the stack; other callers need only the
        # solving list.
        self.find_viewing_stars: bool = False
        # The viewing list of the last `detect_stars` call, when
        # `find_viewing_stars` is set; otherwise `None`.
        self.viewing_stars: ViewingStars | None = None
        # How many detections the point-source test dropped as extended in the
        # last image, and the sentences it wants recorded as job warnings (a
        # fallback to one star shape, no test, a failure). Both are read by the
        # run's quality summary. The dropped detections themselves are in the
        # saved detection list, not here.
        self.extended_detections_dropped_count: int = 0
        self.point_source_warnings: list[str] = []
        self.solve_attempted: bool = False
        # The distance between where we calculated a star is and where the
        # database says it should be (measured in arcseconds). We use this
        # to figure out how accurate our image alignment is.
        self.catalog_match_separations_arcsec: list[float] = []
        # For each star with a sky position in the last
        # `identify_stars_with_wcs` call, keyed by `id(star)`: the distance,
        # in arcseconds, to its nearest SIMBAD or Gaia entry, whether or not
        # that entry is close enough to count as a match. The plate solution
        # check reads it through `nearest_catalog_separations_arcsec`.
        self._nearest_catalog_by_star: dict[int, float] = {}
        # The Gaia stars per square degree over the last image, counted in
        # `identify_stars_with_wcs` when Gaia was searched with every tile
        # under the image complete (see `field_catalog_density`). The plate
        # solution check sets its chance share from it. `None` otherwise.
        self.field_catalog_density_per_square_degree: float | None = None
        # The plate solver's own fit residual (RMS, arcseconds) and matched
        # star count for the last solve. `None` when the solver gave none.
        self.plate_solve_fit_residual_rms_arcsec: float | None = None
        self.plate_solve_matched_star_count: int | None = None
        # When the last image was taken (from DATE-OBS), or `None`. Gaia
        # positions are moved to this time.
        self.observation_time: Time | None = None
        # The middle of the last image's exposure (or of a stack's). It is the
        # time of every measured star position (``StellarObject.sky``).
        self.stack_mid_time: Time | None = None
        # Stable keys for conditions that limit the last run's results; see
        # the ``FLAG_*`` constants.
        self.astrometry_flags: list[str] = []
        # What matching the detections to Gaia found for the last image (see
        # `_measure_wcs_against_gaia`), or `None` before one was tried.
        self.gaia_match: GaiaMatch | None = None
        # One plain sentence saying what happened to the Gaia match of the
        # last image: it was measured, it found no cached Gaia stars, or it
        # was not tried. Empty before any image.
        self.gaia_match_note: str = ""
        # The predicted Gaia query depth of the last image (from its header),
        # or `None` when no image header was read. A caller that names stars
        # of another image may set it before `identify_stars_with_wcs`.
        self.gaia_depth_prediction: GaiaDepthPrediction | None = None
        # The Gaia stars of the last image's tiles, and the tiles behind them
        # (see `_prepare_field_gaia_stars`). `None` before the first field.
        self.field_gaia_stars: FieldGaiaStars | None = None
        # The last SIMBAD answer and the circle asked for it, kept so the
        # naming of the same image does not ask again (`_simbad_region_for`).
        self.simbad_region_answer: SimbadRegionAnswer | None = None
        # Whether SIMBAD failed for the last image, so it is not asked again.
        self.simbad_region_failed: bool = False
        # Whether the last image header was a stack's (STACKCNT above 1).
        self.image_is_stack: bool = False
        # Whether the last image header named the grating. The point-source
        # test is not run on such an image: its stars are streaks.
        self.image_is_spectral: bool = False

    def use_image_header(self, header: Any) -> None:
        """Set the Gaia query depth and observation time from an image header.

        The observation time (``DATE-OBS``) is what moves Gaia positions from
        epoch 2016.0 to the night of the image. It is reset here too, so a
        header with no usable ``DATE-OBS`` never keeps the last image's time.

        `process_image` does this itself. A caller that names the stars of
        another image with `identify_stars_with_wcs` calls it first.

        Parameters
        ----------
        header : `Any`
            The image's FITS header, or `None` for the default depth.
        """
        self.gaia_depth_prediction = (
            None if header is None else predict_gaia_depth_from_header(header, self.config)
        )
        self.observation_time = read_observation_time(header)
        self.stack_mid_time = read_stack_mid_time(header)
        self.field_gaia_stars = None
        self.simbad_region_answer = None
        self.simbad_region_failed = False
        self.saturated_cores = None
        try:
            self.image_is_stack = header is not None and int(header.get("STACKCNT", 0) or 0) > 1
        except TypeError, ValueError:
            self.image_is_stack = False
        self.image_is_spectral = header is not None and filter_is_spectral(header.get("FILTER"))

    def _build_stellar_objects_from_sources(self, sources: list[dict]) -> list[StellarObject]:
        """Create a `StellarObject` for each dot of light found.

        Every star is given a temporary name like "Star_1", "Star_2".
        Later, an attempt is made to replace these with real database names.
        The star finder's row of each source (pixel position, flux, radius)
        is kept by the identifier, not on the star: the stack's
        ``detections`` table holds it (see `detection_table`).

        Parameters
        ----------
        sources : `list` [`dict`]
            The star finder's rows, one per detected source.

        Returns
        -------
        stellar_objects : `list` [`StellarObject`]
            The list of star objects ready for identification.
        """
        stellar_objects = []
        for i, src in enumerate(sources):
            # Give every object a unique, non-empty placeholder id so
            # it is addressable before catalog identification runs.
            # The underscore format matches VariabilityAnalyzer's own
            # blind-detection id scheme (Star_N), keeping naming
            # consistent across both code paths.
            obj = StellarObject(id=f"Star_{i + 1}", name=f"Star_{i + 1}")

            # Convert numpy scalars to native Python types for
            # serialization safety
            cleaned_src: dict = {}
            if isinstance(src, dict):
                for k, v in src.items():
                    cleaned_src[k] = v.item() if hasattr(v, "item") else v
            self._sources_by_star[id(obj)] = (obj, cleaned_src)
            stellar_objects.append(obj)
        return stellar_objects

    def _keep_bright_stars(
        self, report: PointSourceReport | None, wcs: WCS, width: int, height: int, is_color_frame: bool
    ) -> None:
        """Put back the dropped detections that a bright catalog star sits on.

        The point-source test runs before the field is solved, so it cannot
        know that a detection is a bright star's (see
        `keep_bright_star_detections`). The ones that come back join the run's
        stars, ahead of the others, and the viewing list saved for the stack.

        Parameters
        ----------
        report : `PointSourceReport` or `None`
            What the test did to the run's list.
        wcs : `astropy.wcs.WCS`
            The solved sky map.
        width, height : `int`
            The image's size.
        is_color_frame : `bool`
            Whether the image was a color frame.
        """
        if not isinstance(report, PointSourceReport):
            return
        epoch = self._picture_epoch()
        folder = self.local_catalog_folder
        viewing = self.viewing_stars
        if viewing is not None:
            viewing.sources, _ = keep_bright_star_detections(
                viewing.sources, viewing.report, wcs, width, height, folder, epoch
            )
        self.detected_unique_sources, returned = keep_bright_star_detections(
            self.detected_unique_sources, report, wcs, width, height, folder, epoch
        )
        if not returned:
            return
        self._measure_widths(returned, is_color_frame)
        first_free = len(self._sources_by_star) + 1
        added = self._build_stellar_objects_from_sources(returned)
        # Placeholder names that no other star of this image holds.
        for number, star in enumerate(added, start=first_free):
            star.id = star.name = f"Star_{number}"
        self.stellar_objects[:0] = added
        self.sources_detected = len(self.detected_unique_sources)
        self.extended_detections_dropped_count = len(report.dropped)
        if not report.dropped and FLAG_EXTENDED_DETECTIONS_DROPPED in self.astrometry_flags:
            self.astrometry_flags.remove(FLAG_EXTENDED_DETECTIONS_DROPPED)

    def _measure_widths(self, unique_sources: list[dict], is_color_frame: bool) -> None:
        """Give each detection its width in pixels, for the detections table.

        The width (``fwhm``) is measured on the background-subtracted image
        the finder worked on (see `measure_detection_widths`). A color frame
        was searched on a binned copy, so its stars keep no width.

        Parameters
        ----------
        unique_sources : `list` [`dict`]
            The detections; each gets a ``fwhm`` entry in place.
        is_color_frame : `bool`
            Whether the frame was searched on its binned copy.
        """
        if is_color_frame or not unique_sources:
            return
        widths = measure_detection_widths(
            self.detector.last_background_subtracted, unique_sources, float(self.detector.fwhm)
        )
        for source, width in zip(unique_sources, widths.tolist(), strict=True):
            if math.isfinite(width):
                source["fwhm"] = width

    def detection_table(self, stellar_objects: list[StellarObject]) -> QTable:
        """Give the stars' pixel measurements as the stack's detections.

        The rows are the stars this identifier made that have a pixel
        position, named by the star's id as it is now. When two stars have
        the same id (two detections the catalogs named as one star), the
        brighter detection keeps the row, so the table has one row per star.
        A star added at the middle of a clipped core keeps its row over any
        detection, and its flux and width are NaN.

        Parameters
        ----------
        stellar_objects : `list` [`StellarObject`]
            The stars, normally the run's final list.

        Returns
        -------
        detections : `astropy.table.QTable`
            ``star_id``, ``xcentroid`` and ``ycentroid`` (pixels, counted
            from 0), ``flux`` (ADU), ``fwhm`` (pixels, measured from the
            star's pixels, NaN when it could not be) and ``radius_px`` (pixels,
            NaN when it could not be measured).
        """
        best: dict[str, tuple[float, float, float, float, float]] = {}
        core_ids: set[str] = set()
        for star in stellar_objects:
            source = self._source_of(star)
            x = source.get("xcentroid", source.get("x_centroid"))
            y = source.get("ycentroid", source.get("y_centroid"))
            if x is None or y is None:
                continue
            flux = source.get("flux")
            radius = source.get("radius_px")
            width = source.get("fwhm")
            row = (
                float(x),
                float(y),
                float("nan") if flux is None else float(flux),
                float("nan") if radius is None else float(radius),
                float("nan") if width is None else float(width),
            )
            if star.id in core_ids:
                continue
            if source.get(ADDED_CORE_STAR):
                core_ids.add(star.id)
                best[star.id] = row
                continue
            kept = best.get(star.id)
            if kept is None or (math.isfinite(row[2]) and (not math.isfinite(kept[2]) or row[2] > kept[2])):
                best[star.id] = row
        return detection_table_from_rows(best)

    def get_catalog_match_separation_rms_arcsec(self) -> float | None:
        """Measure how far detected stars sit from their catalog matches.

        This is the root mean square (RMS) of the distance from each detected
        star to its nearest SIMBAD or Gaia star. It is not the plate-solve fit
        residual. Only stars within `CATALOG_MATCH_RADIUS_ARCSEC` of a catalog
        star count, so the number cannot exceed that radius. A wrong match,
        and SIMBAD's uneven position precision, make it larger.

        Returns
        -------
        separation_rms_arcsec : `float` or `None`
            The RMS separation in arcseconds, or `None` if no star was
            matched.
        """
        separations = self.catalog_match_separations_arcsec
        if not separations:
            return None
        return round(math.sqrt(sum(value**2 for value in separations) / len(separations)), 4)

    def detect_stars(self, data: np.ndarray, is_color_frame: bool = False) -> tuple[list[dict], list[dict]]:
        """Find all the dots of light in the image and remove duplicates.

        This uses different tricks depending on whether it's a color image
        or a black-and-white (monochrome) image.

        Parameters
        ----------
        data : `numpy.ndarray`
            The image to search.
        is_color_frame : `bool`, optional
            True if this started as a color image. We handle color images
            differently to avoid false detections from debayering noise.

        Returns
        -------
        sources : `list` [`dict`]
            Everything we found that looks like a star.
        unique_sources : `list` [`dict`]
            The same list, but with duplicates removed.

        Notes
        -----
        With `find_viewing_stars` set, one search gives both this list and
        the viewing list, which is kept as `viewing_stars` (see
        `find_run_stars`).

        On a spectrum image (see `use_image_header`, which the caller calls
        first) no detection is tested as a point source or dropped.
        """
        self.viewing_stars = None
        test = not self.image_is_spectral
        if not self.find_viewing_stars:
            return find_unique_stars(
                self.detector, data, is_color_frame=is_color_frame, test_point_sources=test
            )
        found = find_run_stars(self.detector, data, is_color_frame=is_color_frame, test_point_sources=test)
        self.viewing_stars = found.viewing
        return found.sources, found.unique_sources

    def find_stars_in_image(
        self, image_data_or_path: Any, maximum_identified_stars: int | None = None
    ) -> tuple[list[StellarObject], QTable]:
        """Find the stars of an image and name none of them.

        Nothing is solved and no catalog is asked: a star is named only with
        a plate solution (see `process_image`). The stars keep their
        ``Star_<n>`` ids. The run's detection state (`sources_detected`,
        `detected_unique_sources`) is set as `process_image` sets it.

        Parameters
        ----------
        image_data_or_path : `AstrometricsImage`, `numpy.ndarray`, or `str`
            The image to search.
        maximum_identified_stars : `int`, optional
            A cap on how many stars to keep, brightest first. `None` takes
            the configured cap, and 0 means no cap.

        Returns
        -------
        stellar_objects : `list` [`StellarObject`]
            The detected stars, brightest first.
        detections : `astropy.table.QTable`
            The stars' pixel measurements (see `detection_table`).
        """
        stellar_objects, _wcs, detections = self._run(
            image_data_or_path, False, None, None, maximum_identified_stars, False
        )
        return stellar_objects, detections

    def solve_from_file(self, image_path: str) -> WCS:
        """Solve an image the solver can read by itself.

        No star is looked for or named here.

        Parameters
        ----------
        image_path : `str`
            A FITS file whose header gives what the solver needs.

        Returns
        -------
        wcs : `astropy.wcs.WCS`
            The solution.

        Raises
        ------
        PlateSolveFailedError
            If the field cannot be solved.
        """
        solved_header = self.solver.solve(image_path=image_path, radius=2.0, solve_timeout=300)
        if not solved_header:
            reason = solve_failure_reason(self.solver) or "could not solve field"
            raise PlateSolveFailedError(f"Plate solving failed: {reason}.")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FITSFixedWarning)
            wcs = WCS(solved_header, naxis=2)
        record_plate_scale(wcs)
        return wcs

    def process_image(
        self,
        image_data_or_path: Any,
        center_ra: float | None = None,
        center_dec: float | None = None,
        maximum_identified_stars: int | None = None,
        solve_only: bool = False,
        on_step: Callable[[float, str], None] | None = None,
    ) -> tuple[list[StellarObject], WCS | None, QTable]:
        """Run the full process: find the stars, map the image, and name them.

        With `solve_only`, the process stops as soon as the solver has
        answered: no SIMBAD or Gaia naming, no Gaia match and no online query
        of any kind. A field the solver cannot solve raises
        `PlateSolveFailedError`.

        Parameters
        ----------
        image_data_or_path : `AstrometricsImage`, `numpy.ndarray`, or `str`
            The image we are analyzing.
        center_ra, center_dec : `float`, optional
            Hints about where the telescope was pointing.
        maximum_identified_stars : `int`, optional
            A cap on how many stars we look up in the database.
        solve_only : `bool`, optional
            If True, return the solver's solution as it is and skip every
            step that asks an online catalog. The stars come back unnamed.
        on_step : `Callable`, optional
            Called with the share of this process done (0 to 1) and a short
            sentence as each step starts, so a job can show how far it is.
            Left out, nothing is reported (the identifier also runs inside
            other jobs, whose progress it must not move).

        Returns
        -------
        stellar_objects : `list` [`StellarObject`]
            The final list of named stars (unnamed when `solve_only`).
        wcs : `astropy.wcs.WCS` or `None`
            The map data.
        detections : `astropy.table.QTable`
            The stars' pixel measurements (see `detection_table`), with the
            names the stars have now.
        """
        return self._run(
            image_data_or_path, True, center_ra, center_dec, maximum_identified_stars, solve_only, on_step
        )

    def _run(
        self,
        image_data_or_path: Any,
        attempt_plate_solving: bool,
        center_ra: float | None,
        center_dec: float | None,
        maximum_identified_stars: int | None,
        solve_only: bool,
        on_step: Callable[[float, str], None] | None = None,
    ) -> tuple[list[StellarObject], WCS | None, QTable]:
        """Detect the stars and, when asked, solve the field and name them.

        The one body behind `process_image` and `find_stars_in_image`.

        Parameters
        ----------
        image_data_or_path : `AstrometricsImage`, `numpy.ndarray`, or `str`
            The image.
        attempt_plate_solving : `bool`
            Whether to solve the field and name the stars with the solution.
        center_ra, center_dec : `float` or `None`
            Hints about where the telescope was pointing.
        maximum_identified_stars : `int` or `None`
            A cap on how many stars to keep.
        solve_only : `bool`
            Whether to stop right after the solver has answered.
        on_step : `Callable`, optional
            Takes the share done (0 to 1) and a sentence as each step starts.

        Returns
        -------
        stellar_objects : `list` [`StellarObject`]
            The stars, named only when the field was solved and not
            `solve_only`.
        wcs : `astropy.wcs.WCS` or `None`
            The solution, or `None` when none was made.
        detections : `astropy.table.QTable`
            The stars' pixel measurements, kept as `detections` too.

        Raises
        ------
        PlateSolveFailedError
            If the field cannot be solved.
        """
        # 1. Load Image
        header = None
        if isinstance(image_data_or_path, str):
            img = AstrometricsImage(image_data_or_path)
            data = img.data
            path = image_data_or_path
            header = img.header
        elif isinstance(image_data_or_path, AstrometricsImage):
            data = image_data_or_path.data
            path = image_data_or_path.path
            header = image_data_or_path.header
        else:
            data = image_data_or_path
            path = None
        self.observation_time = read_observation_time(header)
        self.use_image_header(header)

        is_color_frame = data is not None and data.ndim == 3
        if is_color_frame:
            data = collapse_to_2d(data)

        def step(share: float, message: str) -> None:
            """Tell the caller a step has started, when it asked.

            Parameters
            ----------
            share : `float`
                The share of the process done, 0 to 1.
            message : `str`
                What the step does.
            """
            if on_step is not None:
                on_step(share, message)

        # 2. Detect Stars
        step(0.05, "Finding the stars")
        logger.info("Detecting stars...")
        # The point-source test's worker processes start now, while the stars
        # are found, and stop when the step ends (also on an error), so they
        # do not sit idle through the plate solve and the catalog queries.
        with point_source_worker_pool(start=not (is_color_frame or self.image_is_spectral)):
            sources, unique_sources = self.detect_stars(data, is_color_frame=is_color_frame)
        logger.debug("Detected %s sources, %s unique.", len(sources), len(unique_sources))
        self.sources_detected = len(unique_sources)
        self._measure_widths(unique_sources, is_color_frame)
        self.detected_unique_sources = list(unique_sources)
        report = self.detector.last_point_source_report
        self.extended_detections_dropped_count = (
            len(report.dropped) if isinstance(report, PointSourceReport) else 0
        )
        self.point_source_warnings = (
            [warning for warning in report.warnings if "dropped as extended" not in warning]
            if isinstance(report, PointSourceReport)
            else []
        )
        self.catalog_match_separations_arcsec = []
        self._nearest_catalog_by_star = {}
        self.plate_solve_fit_residual_rms_arcsec = None
        self.plate_solve_matched_star_count = None
        self.astrometry_flags = []
        if self.extended_detections_dropped_count:
            self._add_flag(FLAG_EXTENDED_DETECTIONS_DROPPED)
        if self.point_source_warnings:
            self._add_flag(FLAG_POINT_SOURCE_TEST_LIMITED)
        self.gaia_match = None
        self.gaia_match_note = "not measured: it was not tried"

        # We limit how many stars we send to the plate solver because it
        # only needs the brightest ones to figure out where the image is
        # pointing. Sending too many faint stars just slows it down.
        # However, the rest of the program wants as many stars as possible
        # for analysis, so we keep the full list for them.
        #
        # We take the stars from the beginning of the list because they
        # are already sorted from brightest to dimmest.
        solver_sources = unique_sources[:MAXIMUM_PLATE_SOLVE_SOURCES]
        # Every detection, kept for the Gaia match of the solution. The
        # identification limit below keeps the brightest stars, which in a
        # globular cluster such as M 13 are the unresolved core, where Gaia
        # has no star to match.
        all_detected_sources = unique_sources

        # An explicit argument wins over configuration, and an explicit
        # 0 means "no limit" so a caller can override a configured cap
        # without having to read the configuration first.
        identification_limit = maximum_identified_stars
        if identification_limit is None:
            identification_limit = self.config.get_maximum_identified_stars()
        if isinstance(identification_limit, int) and identification_limit > 0:
            if len(unique_sources) > identification_limit:
                logger.info(
                    "Identifying the brightest %s of %s detected sources, per the configured limit.",
                    identification_limit,
                    len(unique_sources),
                )
            unique_sources = unique_sources[:identification_limit]

        self._sources_by_star = {}
        self.stellar_objects = self._build_stellar_objects_from_sources(unique_sources)
        self.detections = self.detection_table(self.stellar_objects)
        self.solve_attempted = False

        if not self.stellar_objects:
            return [], None, self.detections

        # 3. Plate Solve
        wcs = None
        if attempt_plate_solving:
            # Gated on solver_sources (built from unique_sources before the
            # maximum_identified_stars truncation), not on self.stellar_objects
            # (built after it) -- maximum_identified_stars is documented as
            # only capping database lookups, so a low value must not also
            # silently disable a solve that would otherwise succeed.
            self.solve_attempted = len(solver_sources) >= 4
            if not self.solve_attempted:
                logger.info("Skipping plate solve: only %s sources detected.", len(solver_sources))
            else:
                logger.info(
                    "Solving field with %s of %s sources...", len(solver_sources), len(unique_sources)
                )
                step(0.4, "Solving the field")
                h, w = data.shape

                # Determine scale hints dynamically. Siril uses them only to
                # work out a focal length when the header has none; the
                # online service takes the window as it is.
                scale_lower, scale_upper = self._calculate_scale_hints(image_data_or_path)

                solved_header = self.solver.solve(
                    image_path=path,
                    sources=solver_sources,
                    image_width=w,
                    image_height=h,
                    center_ra=center_ra,
                    center_dec=center_dec,
                    radius=2.0,
                    scale_units="arcsecperpix",
                    scale_lower=scale_lower,
                    scale_upper=scale_upper,
                    solve_timeout=300,
                )

                if solved_header:
                    logger.info("Field solved!" if solve_only else "Field solved! Querying SIMBAD...")
                    # The solver's own fit statistics, when it gave any. They
                    # are the residual the quality gate judges; the catalog
                    # match separation stays a separate, weaker number.
                    (
                        self.plate_solve_fit_residual_rms_arcsec,
                        self.plate_solve_matched_star_count,
                    ) = read_fit_statistics(solved_header)
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", FITSFixedWarning)
                        wcs = WCS(solved_header, naxis=2)
                    record_plate_scale(wcs)
                    if solve_only:
                        return self.stellar_objects, wcs, self.detections
                    self._keep_bright_stars(report, wcs, w, h, is_color_frame)
                    step(0.55, "Checking the solution against Gaia")
                    self._measure_wcs_against_gaia(wcs, all_detected_sources, h, w)
                    step(0.7, "Naming the stars with SIMBAD and Gaia")
                    # A spectrum image's clipped areas are streaks, not stars.
                    if self.image_is_stack and not self.image_is_spectral:
                        self.saturated_cores = label_saturated_cores(data)
                    self.identify_stars_with_wcs(self.stellar_objects, wcs, w, h)
                else:
                    reason = solve_failure_reason(self.solver) or "could not solve field"
                    logger.error("Could not solve field: %s", reason)
                    raise PlateSolveFailedError(f"Plate solving failed: {reason}.")

        # A star the catalogs could not name and that has no sky position
        # (the centroid projection failed) keeps the Star_N placeholder id
        # from _build_stellar_objects_from_sources -- it is at least unique
        # and non-empty. The table follows the names the stars have now.
        self.detections = self.detection_table(self.stellar_objects)
        return self.stellar_objects, wcs, self.detections


def solve_image(image_path: str, *, config: Any = None, drivers: Any = None) -> PlateSolution | None:
    """Plate solve one image in memory and describe the solution.

    This is the owner of `processing.astrometry.solve`. Nothing is written:
    neither the image nor the catalog. Only the position is worked out; no
    star is named and no catalog is asked about one.

    Parameters
    ----------
    image_path : `str`
        The FITS file to solve.
    config : `AppConfiguration`, optional
        The settings.
    drivers : `Drivers`, optional
        The plate solver and SIMBAD driver.

    Returns
    -------
    solution : `PlateSolution` or `None`
        The image center, pixel scale, rotation and the sky map's header
        cards. `None` when the image cannot be read or too few stars are
        found to try a solve. A solve that is tried and fails raises
        `PlateSolveFailedError`.
    """
    from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, read_header
    from astrometricslib._internal.drivers.siril.astrometry.plate_solve import read_inputs
    from astrometricslib.pipelines.shared.header_wcs import describe_plate_solution

    identifier = StarIdentifier(config=config, drivers=drivers)
    try:
        header = read_header(image_path, first_hdu_only=True)
    except FITS_READ_ERRORS:
        header = None
    if header is not None and read_inputs(header, {}) is not None:
        # The solver finds its own stars in the file, so none are looked for
        # here: that takes far longer than the solve.
        try:
            wcs = identifier.solve_from_file(image_path)
        except PlateSolveFailedError:
            # Looking for the stars tells a frame with too few to try (`None`)
            # from a pattern that cannot be matched (the error).
            wcs = identifier.process_image(image_path, solve_only=True)[1]
    else:
        # The online solver is asked with the stars found here, and no star
        # is named: only the position is wanted.
        wcs = identifier.process_image(image_path, solve_only=True)[1]
    if wcs is None:
        return None
    if wcs.pixel_shape:
        width, height = wcs.pixel_shape
    else:
        try:
            header = read_header(image_path, first_hdu_only=True)
        except FITS_READ_ERRORS:
            return None
        width, height = int(header.get("NAXIS1", 0)), int(header.get("NAXIS2", 0))
    return describe_plate_solution(image_path, wcs, int(width), int(height))
