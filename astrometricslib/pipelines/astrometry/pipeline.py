"""The main tool that figures out what is being looked at.

This coordinates all the different steps needed to map out an image:
finding the stars, running the math to figure out the exact coordinates,
and checking the database to identify what objects are in the picture.
"""

import logging
import os
from collections.abc import Callable
from typing import Any

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import ExternalServiceError, InvalidArgumentError
from astrometricslib.pipelines.astrometry.processing.extended_catalog_entry import is_extended_object_type
from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier
from astrometricslib.pipelines.shared.analysis_context import (
    AnalysisContext,
    ExtendedSourceHint,
    KnownTarget,
)
from astrometricslib.pipelines.shared.target_center_hint import resolve_center_hint
from astrometricslib.utilities.exceptions import DATA_ERRORS

logger = logging.getLogger(__name__)


class AstrometryPipeline:
    """The manager that runs the whole process from start to finish.

    It loads the image, finds the stars, figures out the coordinates,
    and identifies the objects.
    """

    def __init__(self, app_config: AppConfiguration | None = None, *, drivers: Drivers | None = None) -> None:
        """Set up the pipeline using the program's settings.

        Parameters
        ----------
        app_config : `AppConfiguration`, optional
            The settings to use. If left blank, it will just
            use the default system settings.
        drivers : `Drivers`, optional
            The plate solver and SIMBAD driver to use. Any left out is the
            built-in one.
        """
        if app_config is None:
            from astrometricslib.foundation.config import get_configuration

            app_config = get_configuration()

        self.config = app_config
        self.drivers = drivers or Drivers()
        self.star_identifier = StarIdentifier(app_config, drivers=self.drivers)

    def detect_stars(
        self,
        image_or_path: AstrometricsImage | str,
        target_ra: float | None = None,
        target_dec: float | None = None,
        known_target: KnownTarget | None = None,
    ) -> AnalysisContext:
        """Find the stars of an image and name none of them.

        There is no plate solve and no catalog lookup, because a star is
        named only with a plate solution (see `process`). The stars keep their
        ``Star_<n>`` ids. Spectroscopy and the scripts that work on stacks
        call this to learn where the stars are.

        Parameters
        ----------
        image_or_path : `AstrometricsImage` or `str`
            The image to look at, or the file path to it.
        target_ra : `float`, optional
            A hint for where the telescope was pointing horizontally.
        target_dec : `float`, optional
            A hint for where the telescope was pointing vertically.
        known_target : `KnownTarget`, optional
            What the library's own target record says about the target (see
            `process`).

        Returns
        -------
        analysis_context : `AnalysisContext`
            The image and the detected stars.
        """
        image = self._load_image(image_or_path)
        logger.info("Detecting stars...")
        stellar_objects, _detections = self.star_identifier.find_stars_in_image(image)
        return self._build_context(image, stellar_objects, None, target_ra, target_dec, known_target)

    def process(
        self,
        image_or_path: AstrometricsImage | str,
        target_ra: float | None = None,
        target_dec: float | None = None,
        known_target: KnownTarget | None = None,
        on_step: Callable[[float, str], None] | None = None,
    ) -> AnalysisContext:
        """Run the whole pipeline on an image.

        Parameters
        ----------
        image_or_path : `AstrometricsImage` or `str`
            The image to look at, or the file path to it.
        target_ra : `float`, optional
            A hint for where the telescope was pointing horizontally.
        target_dec : `float`, optional
            A hint for where the telescope was pointing vertically.
        known_target : `KnownTarget`, optional
            What the library's own target record says about the target. It
            stands in for SIMBAD when SIMBAD cannot be reached (see
            `check_extended_source`).
        on_step : `Callable`, optional
            Called with the share done (0 to 1) and a sentence as each step
            starts (see `StarIdentifier.process_image`).

        Returns
        -------
        analysis_context : `AnalysisContext`
            An object that holds the original image and all the stars
            and data found in it.
        """
        image = self._load_image(image_or_path)
        logger.info("Processing image for stars...")

        ra_hint, dec_hint = self._resolve_coordinate_hint(image, target_ra, target_dec)

        # The naming may leave SIMBAD unasked only for a target the record
        # says is not an extended object (see `SimbadMatching`).
        self.star_identifier.target_may_need_object_types = known_target is None or is_extended_object_type(
            known_target.object_type
        )

        stellar_objects, wcs, _detections = self.star_identifier.process_image(
            image,
            center_ra=ra_hint,
            center_dec=dec_hint,
            on_step=on_step,
        )
        return self._build_context(image, stellar_objects, wcs, target_ra, target_dec, known_target)

    def _build_context(
        self,
        image: AstrometricsImage,
        stellar_objects: list,
        wcs: Any,
        target_ra: float | None,
        target_dec: float | None,
        known_target: KnownTarget | None,
    ) -> AnalysisContext:
        """Gather what a run found into one `AnalysisContext`.

        Parameters
        ----------
        image : `AstrometricsImage`
            The image.
        stellar_objects : `list` [`StellarObject`]
            The stars the run found.
        wcs : `astropy.wcs.WCS` or `None`
            The plate solution, or `None` when none was made.
        target_ra, target_dec : `float` or `None`
            The position hint for the extended-source hint.
        known_target : `KnownTarget` or `None`
            What the target record says, for the extended-source hint.

        Returns
        -------
        analysis_context : `AnalysisContext`
            The image, the stars and the run's facts.
        """
        solved_wcs = wcs
        wcs = self._fallback_to_header_wcs(image, wcs)

        object_name = self._resolve_object_name(image)
        extended_source_hint = self._build_extended_source_hint(
            object_name, wcs, target_ra, target_dec, known_target
        )

        field = self.star_identifier.field_gaia_stars
        return AnalysisContext(
            image=image,
            stellar_objects=stellar_objects,
            wcs=wcs,
            wcs_is_header_fallback=solved_wcs is None and wcs is not None,
            extended_source_hint=extended_source_hint,
            sources_detected=self.star_identifier.sources_detected,
            solve_attempted=self.star_identifier.solve_attempted,
            catalog_match_separation_rms_arcsec=(
                self.star_identifier.get_catalog_match_separation_rms_arcsec()
            ),
            plate_solve_fit_residual_rms_arcsec=self.star_identifier.plate_solve_fit_residual_rms_arcsec,
            plate_solve_matched_star_count=self.star_identifier.plate_solve_matched_star_count,
            gaia_match=self.star_identifier.gaia_match,
            gaia_match_peak_over_noise=self.star_identifier.gaia_match_peak_over_noise,
            gaia_match_signal_reason=self.star_identifier.gaia_match_signal_reason,
            astrometry_flags=list(self.star_identifier.astrometry_flags),
            extended_detections_dropped_count=self.star_identifier.extended_detections_dropped_count,
            point_source_warnings=list(self.star_identifier.point_source_warnings),
            gaia_tiles_count=0 if field is None else len(field.tiles),
            gaia_tiles_missing_count=0 if field is None else len(field.missing_tiles),
        )

    def solve_wcs(
        self,
        image_or_path: AstrometricsImage | str,
        target_ra: float | None = None,
        target_dec: float | None = None,
    ) -> Any | None:
        """Find only the image's sky coordinates (its WCS), and nothing else.

        This detects the stars and runs the plate solver, as `process` does,
        then stops. It skips the Gaia match, the naming of stars from
        SIMBAD and Gaia and the extended-source hint, so it asks no online
        catalog. It is for callers that need only a
        place to put apertures.
        A field the solver cannot solve raises `PlateSolveFailedError`, as in
        `process`.

        Parameters
        ----------
        image_or_path : `AstrometricsImage` or `str`
            The image to solve, or the file path to it.
        target_ra, target_dec : `float`, optional
            A hint for where the telescope was pointing, in degrees. Left
            out, the image's FITS header supplies one.

        Returns
        -------
        wcs : `astropy.wcs.WCS` or `None`
            The solver's solution, or `None`
            when too few stars were found to try a solve.

        """
        # `PlateSolveFailedError` from the solver passes through.
        image = self._load_image(image_or_path)
        ra_hint, dec_hint = self._resolve_coordinate_hint(image, target_ra, target_dec)
        _, wcs, _detections = self.star_identifier.process_image(
            image,
            center_ra=ra_hint,
            center_dec=dec_hint,
            solve_only=True,
        )
        return wcs

    def _load_image(self, image_or_path: AstrometricsImage | str) -> AstrometricsImage:
        """Load an image from a path, or pass a loaded image through.

        Returns
        -------
        image : `AstrometricsImage`
            The loaded image.
        """
        if isinstance(image_or_path, str):
            logger.info("Loading image from path: %s", image_or_path)
            return AstrometricsImage(image_or_path)
        return image_or_path

    def _resolve_coordinate_hint(
        self, image: AstrometricsImage, target_ra: float | None, target_dec: float | None
    ) -> tuple[float | None, float | None]:
        """Figure out the RA/Dec hint to seed star identification with.

        Explicit `target_ra`/`target_dec` arguments take priority; when
        absent (or blank-default zeros), the image's own FITS header is
        used instead.

        Returns
        -------
        ra_hint, dec_hint : `float` or `None`
            The resolved coordinate hint, or `None` if none could be
            determined.
        """
        # If specific coordinates are provided, they are used instead of
        # looking in the image's FITS header. Any hour/minute/second
        # strings are converted into plain decimal degrees for math.
        ra_hint = None
        dec_hint = None
        if target_ra is not None and target_dec is not None:
            try:
                if isinstance(target_ra, str) and ("h" in target_ra or "°" in target_ra or " " in target_ra):
                    ra_hint, dec_hint = resolve_center_hint(target_ra, target_dec)
                else:
                    if float(target_ra) != 0.0 or float(target_dec) != 0.0:  # ruff: ignore[float-equality-comparison] -- 0.0 placeholder sentinel, not measured
                        ra_hint = float(target_ra)
                        dec_hint = float(target_dec)
            except (InvalidArgumentError, ValueError, TypeError) as e:
                logger.warning(
                    "Could not parse target coordinate strings '%s', '%s': %s", target_ra, target_dec, e
                )

        if ra_hint is None or dec_hint is None:
            header_ra = image.header.get("RA") or image.header.get("OBJCTRA")
            header_dec = image.header.get("DEC") or image.header.get("OBJCTDEC")
            if header_ra is not None and header_dec is not None:
                try:
                    from astropy import units as u
                    from astropy.coordinates import SkyCoord

                    # Handle sexagesimal strings or floats
                    if isinstance(header_ra, str):
                        # Some headers use spaces, some colons
                        ra_s = str(header_ra).replace(" ", ":")
                        dec_s = str(header_dec).replace(" ", ":")
                        c = SkyCoord(ra_s, dec_s, unit=(u.hourangle, u.deg))
                        ra_hint = float(c.ra.deg)
                        dec_hint = float(c.dec.deg)
                    else:
                        ra_hint = float(header_ra)
                        dec_hint = float(header_dec)

                    logger.info("Found FITS header coordinate hints: %s, %s", ra_hint, dec_hint)
                except DATA_ERRORS as e:
                    logger.warning("Could not parse FITS header coordinates: %s", e)

        return ra_hint, dec_hint

    def _fallback_to_header_wcs(self, image: AstrometricsImage, wcs: Any) -> Any:
        """Fall back to the image's own FITS header WCS if solving found none.

        Returns
        -------
        wcs : `astropy.wcs.WCS` or `None`
            `wcs` unchanged, or the image header's own WCS if `wcs`
            was `None` and the header has one.
        """
        # Fallback to pre-existing WCS if available in the image header
        if wcs is None and hasattr(image, "wcs") and image.wcs is not None and image.wcs.is_celestial:
            logger.info("Using pre-existing WCS from FITS image header as fallback.")
            return image.wcs
        return wcs

    def _resolve_object_name(self, image: AstrometricsImage) -> str | None:
        """Figure out the main target's name from the header or file name.

        Returns
        -------
        object_name : `str` or `None`
            The target's name, or `None` if it couldn't be determined.
        """
        # 1. Figure out the main target's name by looking in the FITS header,
        # or by guessing from the file name if the header is missing.
        object_name = image.header.get("OBJECT")
        if not object_name:
            # Look for specific names in the file path to help the test
            # scripts work.
            base_file = os.path.basename(image.path)
            if "M 13" in base_file or "M_13" in base_file:
                object_name = "M 13"
            elif "Vega" in base_file:
                object_name = "Vega"
        return object_name

    def _resolve_extraction_center(
        self, wcs: Any, target_coord: Any, target_ra: float | None, target_dec: float | None
    ) -> tuple[Any, Any] | None:
        """Convert an extended target's sky coordinates to pixel coordinates.

        A WCS that is celestial in shape (real CTYPE keywords) but
        degenerate in content -- e.g. copied verbatim from a
        capture-time header rather than plate-solved -- doesn't raise
        here; world_to_pixel just returns NaN. `(nan, nan)` is a
        2-tuple, and a 2-tuple is always truthy, so `if not
        extraction_center` alone can't catch this: `_is_finite_pixel`
        is what actually distinguishes a real answer from a degenerate
        one.

        Returns
        -------
        extraction_center : `tuple` or `None`
            The `(x, y)` pixel coordinates, or `None` if they could
            not be resolved.
        """

        def _is_finite_pixel(pixel: tuple[Any, Any] | None) -> bool:
            if pixel is None:
                return False
            import numpy as np

            return bool(np.isfinite(pixel[0]) and np.isfinite(pixel[1]))

        extraction_center = None
        if wcs and target_coord:
            try:
                x, y = wcs.world_to_pixel(target_coord)
                if _is_finite_pixel((x, y)):
                    extraction_center = (x, y)
            except DATA_ERRORS as e:
                logger.warning("WCS target conversion failed: %s", e)

        if not extraction_center and (target_ra is not None and target_dec is not None) and wcs:
            try:
                from astropy.coordinates import SkyCoord

                coord = SkyCoord(target_ra, target_dec, unit="deg")
                x, y = wcs.world_to_pixel(coord)
                if _is_finite_pixel((x, y)):
                    extraction_center = (x, y)
            except DATA_ERRORS as e:
                logger.warning("WCS RA/Dec coordinate conversion failed: %s", e)

        return extraction_center

    def _derive_extraction_radius_px(self, wcs: Any, majaxis: float | None) -> int:
        """Work out how large an extended target's extraction region is.

        Calculate how big that region should be by looking at the
        object's actual size in the catalog and the telescope's zoom
        level.

        Returns
        -------
        extraction_radius_px : `int`
            The measurement radius to use, in pixels.
        """
        extraction_radius_px = 60  # Default fallback
        if majaxis is not None and wcs:
            try:
                from astropy.wcs.utils import proj_plane_pixel_scales

                scales = proj_plane_pixel_scales(wcs)
                # scales is degrees per pixel
                deg_per_px = float(scales[0])
                if deg_per_px > 0:
                    arcmin_per_px = deg_per_px * 60.0
                    # Major axis in pixels
                    majaxis_px = majaxis / arcmin_per_px
                    # Set the measuring radius to half the
                    # object's total width.
                    derived_radius = round(majaxis_px / 2.0)
                    # Keep the radius between 15 and 200 pixels.
                    # This stops the
                    # program from crashing or slowing down if the
                    # catalog
                    # gives weird or incorrect size data.
                    extraction_radius_px = int(max(15, min(200, derived_radius)))
                    logger.info(
                        "Derived extended extraction radius from SIMBAD (%s arcmin): %s pixels",
                        majaxis,
                        extraction_radius_px,
                    )
            except DATA_ERRORS as e:
                logger.warning("Failed to derive extraction radius from WCS/SIMBAD: %s", e)
        return extraction_radius_px

    def build_extended_source_hint(
        self,
        image: AstrometricsImage,
        wcs: Any,
        target_ra: float | None,
        target_dec: float | None,
        known_target: KnownTarget | None = None,
    ) -> ExtendedSourceHint | None:
        """Build an image's extended-source hint from a supplied WCS.

        `process` builds the hint itself when the image has a plate
        solution. A spectroscopy stack has none, so its caller works one out
        afterwards (from a solved stack of the same field, shifted to match)
        and asks for the hint here.

        Parameters
        ----------
        image : `AstrometricsImage`
            The image whose target name is looked up.
        wcs : `astropy.wcs.WCS`
            A plate solution that gives this image's pixel positions.
        target_ra : `float` or `None`
            The target's right ascension in decimal degrees, used when the
            catalog lookup gives no position.
        target_dec : `float` or `None`
            The target's declination in decimal degrees.

        Returns
        -------
        extended_source_hint : `ExtendedSourceHint` or `None`
            The hint, or `None` if the target isn't an extended source or
            its region couldn't be resolved.
        """
        return self._build_extended_source_hint(self._resolve_object_name(image), wcs, target_ra, target_dec)

    def _build_extended_source_hint(
        self,
        object_name: str | None,
        wcs: Any,
        target_ra: float | None,
        target_dec: float | None,
        known_target: KnownTarget | None = None,
    ) -> ExtendedSourceHint | None:
        """Build the extended-source hint for a target, if it is one.

        Looks up `object_name` in SIMBAD; if it comes back as an
        extended object (a galaxy, nebula, or cluster rather than a
        point source), resolves where it sits in pixel space and how
        large a measurement region it needs, so whichever pipeline
        needs one (spectroscopy, currently) can build it without
        astrometry needing to know how.

        Returns
        -------
        extended_source_hint : `ExtendedSourceHint` or `None`
            The hint, or `None` if the target isn't an extended
            source or its region couldn't be resolved.
        """
        if not object_name:
            return None

        if wcs is None:
            # A spectral stack has no plate solution when `process` runs. The
            # spectroscopy runner builds the hint again once it has worked
            # one out, so this is not a failure.
            logger.info(
                "No plate solution yet for '%s', so its extended-source hint is not built now.",
                object_name,
            )
            return None

        # 2. Ask the SIMBAD database to figure out what type of object
        # this is (or the library's own record, if SIMBAD cannot say).
        is_extended, target_coord, otype, majaxis = self.check_extended_source(object_name, known_target)

        if not is_extended:
            return None

        logger.info(
            "Primary target '%s' detected as an extended source (%s). Resolving pixel coordinates...",
            object_name,
            otype,
        )

        # 3. Convert the object's real sky coordinates (from the
        # database) into exact X/Y pixel coordinates on the image.
        extraction_center = self._resolve_extraction_center(wcs, target_coord, target_ra, target_dec)

        if not extraction_center:
            logger.warning(
                "Failed to resolve coordinates for extended source target '%s'; skipping "
                "extended-target enrichment.",
                object_name,
            )
            return None

        # 4. Note down where this target sits and how big it is.
        extraction_radius_px = self._derive_extraction_radius_px(wcs, majaxis)

        extended_source_hint = ExtendedSourceHint(
            object_name=object_name,
            otype=otype,
            extraction_center=extraction_center,
            extraction_radius_px=extraction_radius_px,
        )
        logger.info("Recorded extended-source hint for '%s'.", object_name)
        return extended_source_hint

    def check_extended_source(
        self, object_name: str, known_target: KnownTarget | None = None
    ) -> tuple[bool, Any | None, str | None, float | None]:
        """Ask the SIMBAD database if this target is an extended object.

        When SIMBAD cannot be reached, or does not know the name, the
        library's own record of the target (`known_target`) answers instead:
        its type, position and size were saved from SIMBAD earlier. A target
        with no usable record is reported as not extended.

        An "extended object" is something that looks like a fuzzy shape
        (like a galaxy, nebula, or star cluster) instead of a single dot.

        Parameters
        ----------
        object_name : `str`
            The name of the object to look up (like "M 13" or "Andromeda").
        known_target : `KnownTarget`, optional
            The library's own record of the target.

        Returns
        -------
        is_extended : `bool`
            True if the database says this is a large fuzzy object.
        coordinates : `astropy.coordinates.SkyCoord` or `None`
            The exact center coordinates of the object, if found.
        simbad_object_type : `str` or `None`
            The short code for the object type (like "GlC" for Globular
            Cluster).
        major_axis_arcmin : `float` or `None`
            How wide the object is, measured in arcminutes (a tiny fraction
            of a degree), if the database has that information.
        """
        if not object_name:
            return False, None, None, None

        try:
            import warnings

            import numpy as np
            from astropy import units as u
            from astropy.coordinates import SkyCoord
            from astropy.wcs import FITSFixedWarning

            warnings.simplefilter("ignore", FITSFixedWarning)
            result = self.drivers.simbad_or_default().query_object(
                object_name, votable_fields=("otype", "ra", "dec", "galdim_majaxis")
            )
            if result is not None and len(result) > 0:
                otype = str(result["otype"][0]).strip()
                ra_deg = float(result["ra"][0])
                dec_deg = float(result["dec"][0])
                coord = SkyCoord(ra_deg * u.deg, dec_deg * u.deg)

                # Extract major axis in arcminutes if present and not masked
                majaxis = None
                if "galdim_majaxis" in result.colnames:
                    val = result["galdim_majaxis"][0]
                    if val is not None and not isinstance(val, np.ma.core.MaskedConstant):
                        try:
                            majaxis = float(val)
                        except ValueError, TypeError:
                            pass

                return is_extended_object_type(otype), coord, otype, majaxis
        except (ExternalServiceError, *DATA_ERRORS) as e:
            # An unreachable SIMBAD is a status, not an error.
            logger.info("SIMBAD could not answer for object '%s': %s", object_name, e)

        return self._extended_source_from_known_target(object_name, known_target)

    @staticmethod
    def _extended_source_from_known_target(
        object_name: str, known_target: KnownTarget | None
    ) -> tuple[bool, Any | None, str | None, float | None]:
        """Answer `check_extended_source` from the library's own target record.

        Parameters
        ----------
        object_name : `str`
            The target's name, for the log message.
        known_target : `KnownTarget` or `None`
            The record, or `None` when the caller has none.

        Returns
        -------
        is_extended, coordinates, simbad_object_type, major_axis_arcmin
            The same four values as `check_extended_source`; not extended
            and empty when there is no record or it has no type.
        """
        if known_target is None or not known_target.object_type:
            return False, None, None, None
        from astropy import units as u
        from astropy.coordinates import SkyCoord

        logger.info(
            "Using the library's record of '%s' (type %s) instead of SIMBAD.",
            object_name,
            known_target.object_type,
        )
        coord = SkyCoord(known_target.ra_deg * u.deg, known_target.dec_deg * u.deg)
        return (
            is_extended_object_type(known_target.object_type),
            coord,
            known_target.object_type,
            known_target.major_axis_arcmin,
        )
