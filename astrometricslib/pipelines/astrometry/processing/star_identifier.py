"""Detect stars, map them to the sky, and identify their names.

This follows a step-by-step process to give every detected star a permanent
name:
  1. Search the SIMBAD database (matching stars within 10 arcseconds).
  2. If SIMBAD fails, search the Gaia DR3 database (matching within 10
  arcseconds).
  3. If both fail, name the star based on its coordinates (e.g.,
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
from astrometricslib.pipelines.astrometry.processing.gaia_depth import (
    GaiaDepthPrediction,
    predict_gaia_depth_from_header,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_matching import (
    FLAG_EXTENDED_DETECTIONS_DROPPED,
    FLAG_POINT_SOURCE_TEST_LIMITED,
    read_observation_time,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_stars import (
    FieldGaiaStars,
)
from astrometricslib.pipelines.astrometry.processing.gaia_match import GaiaMatch, record_plate_scale
from astrometricslib.pipelines.astrometry.processing.plate_solution_steps import PlateSolutionSteps
from astrometricslib.pipelines.astrometry.processing.point_source_test import PointSourceReport
from astrometricslib.pipelines.astrometry.processing.simbad_matching import SimbadRegionAnswer
from astrometricslib.pipelines.astrometry.processing.star_detection import find_unique_stars
from astrometricslib.utilities.exceptions import PlateSolveFailedError

logger = logging.getLogger(__name__)


# SIMBAD's client configuration, request timeout and thread lock live in
# drivers/astroquery_simbad_driver.py, alongside every other external-service
# driver, rather than here: they describe how to talk to astroquery, not
# how this pipeline identifies a star.

# --- Gaia connection health -------------------------------------------------
#
# When a Gaia service keeps failing, the outside-service gateway pauses its
# host (see `_internal/drivers/outside_services`), and every later tile
# request fails at once with no network use. The pause is shared by every
# process and ends on its own. This run only records that it happened (see
# `_GaiaRunState.circuit_open`), so the quality summary can say so. Locally
# cached Gaia data is still used; SIMBAD identification is unaffected.

# The maximum number of stars to send to the plate solver (which figures out
# where the telescope is pointing). The solver only needs the brightest stars
# to work. Sending every faint star makes the math take much longer without
# helping the solve succeed. This limit only applies to solving the image;
# we still measure the brightness of every star later.
MAXIMUM_PLATE_SOLVE_SOURCES = 100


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
        self.sources_detected: int = 0
        # The stars the last `process_image` call found, every one of them
        # (before the cap on how many are named). The astrometry run saves
        # them next to a stack for the viewer's Detections overlay.
        self.detected_unique_sources: list[dict] = []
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
        # The peak over the background noise of each star the Gaia match
        # used, and why there is none (see `_record_match_star_signal`). The
        # expected position error is found from them.
        self.gaia_match_peak_over_noise: tuple[float, ...] = ()
        self.gaia_match_signal_reason: str = "no Gaia match was made"
        self._detected_on_binned_copy = False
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
        # Whether the last image header was a stack's (STACKCNT above 1).
        self.image_is_stack: bool = False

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
        self.field_gaia_stars = None
        self.simbad_region_answer = None
        try:
            self.image_is_stack = header is not None and int(header.get("STACKCNT", 0) or 0) > 1
        except TypeError, ValueError:
            self.image_is_stack = False

    @staticmethod
    def _build_stellar_objects_from_sources(sources: list[dict]) -> list[StellarObject]:
        """Create a `StellarObject` for each dot of light found.

        Every star is given a temporary name like "Star_1", "Star_2".
        Later, an attempt is made to replace these with real database names.

        Returns
        -------
        stellar_objects : `list` [`StellarObject`]
            The list of star objects ready for identification.
        """
        stellar_objects = []
        for i, src in enumerate(sources):
            obj = StellarObject()

            # Convert numpy scalars to native Python types for
            # serialization safety
            cleaned_src = {}
            if isinstance(src, dict):
                for k, v in src.items():
                    if hasattr(v, "item"):
                        cleaned_src[k] = v.item()
                    else:
                        cleaned_src[k] = v
            else:
                cleaned_src = src

            obj.star_data = cleaned_src
            radius_px = cleaned_src.get("radius_px") if isinstance(cleaned_src, dict) else None
            obj.radius_px = float(radius_px) if radius_px is not None else None
            obj.flux = float(cleaned_src.get("flux", 0.0)) if isinstance(cleaned_src, dict) else 0.0
            # Give every object a unique, non-empty placeholder id so
            # it is addressable before catalog identification runs.
            # The underscore format matches VariabilityAnalyzer's own
            # blind-detection id scheme (Star_N), keeping naming
            # consistent across both code paths.
            obj.id = f"Star_{i + 1}"
            obj.name = f"Star_{i + 1}"
            stellar_objects.append(obj)
        return stellar_objects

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
        """
        return find_unique_stars(self.detector, data, is_color_frame=is_color_frame)

    def find_stars_in_image(
        self, image_data_or_path: Any, maximum_identified_stars: int | None = None
    ) -> list[StellarObject]:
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
        """
        stellar_objects, _wcs = self._run(
            image_data_or_path, False, None, None, maximum_identified_stars, False
        )
        return stellar_objects

    def process_image(
        self,
        image_data_or_path: Any,
        center_ra: float | None = None,
        center_dec: float | None = None,
        maximum_identified_stars: int | None = None,
        solve_only: bool = False,
        on_step: Callable[[float, str], None] | None = None,
    ) -> tuple[list[StellarObject], WCS | None]:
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
    ) -> tuple[list[StellarObject], WCS | None]:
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
        sources, unique_sources = self.detect_stars(data, is_color_frame=is_color_frame)
        logger.debug("Detected %s sources, %s unique.", len(sources), len(unique_sources))
        self.sources_detected = len(unique_sources)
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
        self.gaia_match_peak_over_noise = ()
        self.gaia_match_signal_reason = "no Gaia match was made"
        self._detected_on_binned_copy = is_color_frame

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

        self.stellar_objects = self._build_stellar_objects_from_sources(unique_sources)
        self.solve_attempted = False

        if not self.stellar_objects:
            return [], None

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
                        return self.stellar_objects, wcs
                    step(0.55, "Checking the solution against Gaia")
                    self._measure_wcs_against_gaia(wcs, all_detected_sources, h, w)
                    step(0.7, "Naming the stars with SIMBAD and Gaia")
                    self.identify_stars_with_wcs(self.stellar_objects, wcs, w, h)
                else:
                    reason = solve_failure_reason(self.solver) or "could not solve field"
                    logger.error("Could not solve field: %s", reason)
                    raise PlateSolveFailedError(f"Plate solving failed: {reason}.")

        return self.stellar_objects, wcs

        # If we never got a sky position (centroid projection failed),
        # keep the Star_N placeholder id from
        # _build_stellar_objects_from_sources -- it is at least unique
        # and non-empty.


def solve_image(image_path: str, *, config: Any = None, drivers: Any = None) -> PlateSolution | None:
    """Plate solve one image in memory and describe the solution.

    This is the owner of `processing.astrometry.solve`. Nothing is written:
    neither the image nor the catalog.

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
    from astrometricslib.pipelines.shared.header_wcs import describe_plate_solution

    _, wcs = StarIdentifier(config=config, drivers=drivers).process_image(image_path)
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
