"""Tools for running spectroscopy processing on many images at once.

This file connects the specific spectroscopy tasks to the general
parallel processing system (which handles running multiple tasks
at the same time). It groups images by the observing session they
belong to, identifies the stars in one reference image, and then
uses those same stars for all the other images in the session.
"""

import logging
import math
from collections.abc import Callable
from datetime import datetime
from typing import Any

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib.foundation.parameter_context import note_default_notices, worker_item_parameter_context
from astrometricslib.models.quality.quality_summary import SPECTROSCOPY_PIPELINE_VERSION
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.shared.stack_entries import stacks_used_of
from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp import (
    gaia_xp_gate,
    gaia_xp_rows,
    summarize_gaia_xp,
)
from astrometricslib.pipelines.spectroscopy.post_processing.record_quality import (
    merge_spectrum_facts,
    record_spectroscopy_quality,
    spectroscopy_run_gates,
    spectrum_facts,
    stage_quality_labels,
    stage_quality_rows,
    summarize_stage_quality,
)
from astrometricslib.pipelines.spectroscopy.post_processing.wavelength_scale import (
    summarize_wavelength_scale,
)
from astrometricslib.utilities import parallel_batch
from astrometricslib.utilities.concurrency import resolve_worker_counts
from astrometricslib.utilities.exceptions import DATA_ERRORS

logger = logging.getLogger(__name__)

# The most stars followed in each raw frame. Following the spectrum of a
# star over time only needs the target itself and a few well-known
# reference stars, and every extra star is one more spectrum to extract
# from every frame of every night. This cap is separate from the star
# selection of a spectroscopy run on a stack, which now processes every
# usable identified star unless the caller passes `options["limit"]`
# (see `spectrum_star_limit` in runner.py).
MAXIMUM_TRACKED_STARS_PER_FRAME = 10

# A change over time needs at least two frames of a session to compare.
# With one frame there is nothing to follow, so the session is skipped and
# the reason is recorded.
MINIMUM_FRAMES_PER_SESSION_FOR_VARIATION = 2

# A magnitude below this is an instrument reading, not a catalog
# magnitude. Must match _BRIGHTEST_CATALOG_MAGNITUDE in
# backend/services/data/stellar_service.py.
_BRIGHTEST_CATALOG_MAGNITUDE = -2.0

# Prefix of the id given to a star that was found in an image but never
# matched to a catalog. Must match POSITION_ONLY_STAR_ID_PREFIX in
# astrometricslib/_internal/drivers/catalog_access.py.
_POSITION_ONLY_STAR_ID_PREFIX = "FIELD_J"


def _is_named(star: StellarObject) -> bool:
    """Say whether a star has a catalog name (not just a position name).

    Parameters
    ----------
    star : `StellarObject`
        The star to check.

    Returns
    -------
    is_named : `bool`
        `True` for a catalog match, `False` for a ``FIELD_J`` position name.
    """
    return bool(star.is_catalog_identified) and not star.id.startswith(_POSITION_ONLY_STAR_ID_PREFIX)


def _is_verified_catalog_star(star: StellarObject) -> bool:
    """Say whether a star's identity and properties are known from a catalog.

    A star counts as verified when it was matched to a catalog entry (for
    example SIMBAD or Gaia) and that entry gave both a real magnitude and
    a spectral type. A star found only by its position in an image, or
    matched but with no spectral type on record, is not verified.

    Parameters
    ----------
    star : `StellarObject`
        The star to check.

    Returns
    -------
    is_verified : `bool`
        `True` when the star is a catalog match with a magnitude and a
        spectral type.
    """
    if not star.is_catalog_identified or star.id.startswith(_POSITION_ONLY_STAR_ID_PREFIX):
        return False
    magnitude = star.magnitude
    has_magnitude = (
        isinstance(magnitude, int | float)
        and not isinstance(magnitude, bool)
        and math.isfinite(magnitude)
        and magnitude >= _BRIGHTEST_CATALOG_MAGNITUDE
    )
    spectral_type = (star.spectral_type or "").strip()
    return has_magnitude and spectral_type not in ("", "Unknown")


def select_temporal_tracking_stars(
    stellar_objects: list[StellarObject],
    center_ra: float | None,
    center_dec: float | None,
    limit: int = MAXIMUM_TRACKED_STARS_PER_FRAME,
) -> list[StellarObject]:
    """Choose the few stars whose spectra are followed across raw frames.

    A noisy raw frame can show over a hundred detections, and most of them
    are faint, unnamed, or not real stars. Extracting a spectrum for each
    would cost a lot of time and mostly record noise. Following how a
    spectrum changes over time only needs:

    1. The primary target star: the identified star closest to the
       target's coordinates.
    2. Verified catalog stars (see `_is_verified_catalog_star`), brightest
       first.

    Stars known only by their position (ids starting with ``FIELD_J``)
    are never chosen.

    Parameters
    ----------
    stellar_objects : `list` [`StellarObject`]
        The stars identified in the session's reference image.
    center_ra : `float` or `None`
        The target's right ascension in degrees, if known.
    center_dec : `float` or `None`
        The target's declination in degrees, if known.
    limit : `int`, optional
        The most stars to return.

    Returns
    -------
    tracked_stars : `list` [`StellarObject`]
        The primary target star first (when it can be found), then
        verified catalog stars by increasing magnitude, at most `limit`.
    """
    candidates = [
        star
        for star in stellar_objects
        if star.is_catalog_identified
        and not star.id.startswith(_POSITION_ONLY_STAR_ID_PREFIX)
        and star.right_ascension not in (None, "")
        and star.declination not in (None, "")
    ]

    primary_star = None
    if center_ra is not None and center_dec is not None and candidates:
        primary_star = min(
            candidates,
            key=lambda star: _angular_separation_degrees(
                float(star.right_ascension), float(star.declination), center_ra, center_dec
            ),
        )

    verified_stars = sorted(
        (star for star in candidates if star is not primary_star and _is_verified_catalog_star(star)),
        key=lambda star: float(star.magnitude),
    )
    tracked_stars = ([primary_star] if primary_star is not None else []) + verified_stars
    return tracked_stars[:limit]


def select_brightest_stars(
    stellar_objects: list[StellarObject], limit: int = MAXIMUM_TRACKED_STARS_PER_FRAME
) -> list[StellarObject]:
    """Choose the brightest detected stars of a session to follow.

    The spectral variation stage uses this rule. A star is ranked by the
    flux of its detection in the session's reference frame (its peak when
    the flux is missing), so a star the catalog cannot name is still
    followed. A star with no sky position is left out, because it cannot be
    placed on the other frames.

    Parameters
    ----------
    stellar_objects : `list` [`StellarObject`]
        The stars identified in the session's reference image.
    limit : `int`, optional
        The most stars to return.

    Returns
    -------
    brightest : `list` [`StellarObject`]
        The brightest stars first, at most `limit`.
    """

    def _brightness(star: StellarObject) -> float:
        """Rank one star by its detection flux, then its peak.

        Returns
        -------
        brightness : `float`
            The flux, the peak, or minus infinity when neither is known.
        """
        flux = getattr(star, "flux", None)
        if isinstance(flux, int | float) and math.isfinite(flux) and flux > 0:
            return float(flux)
        peak = (star.star_data or {}).get("peak") if isinstance(star.star_data, dict) else None
        if isinstance(peak, int | float) and math.isfinite(peak):
            return float(peak)
        return -math.inf

    placed = [
        star
        for star in stellar_objects
        if star.right_ascension not in (None, "") and star.declination not in (None, "")
    ]
    return sorted(placed, key=_brightness, reverse=True)[:limit]


def _angular_separation_degrees(
    ra_first: float, dec_first: float, ra_second: float, dec_second: float
) -> float:
    """Measure the angle between two points on the sky.

    Parameters
    ----------
    ra_first, dec_first : `float`
        The first point's right ascension and declination, in degrees.
    ra_second, dec_second : `float`
        The second point's right ascension and declination, in degrees.

    Returns
    -------
    separation : `float`
        The angle between the points, in degrees.
    """
    ra_first_rad, dec_first_rad = math.radians(ra_first), math.radians(dec_first)
    ra_second_rad, dec_second_rad = math.radians(ra_second), math.radians(dec_second)
    # The haversine formula stays accurate for very small angles, where a
    # plain arccos of a dot product would lose precision.
    half_delta_dec = math.sin((dec_second_rad - dec_first_rad) / 2.0)
    half_delta_ra = math.sin((ra_second_rad - ra_first_rad) / 2.0)
    haversine = half_delta_dec**2 + math.cos(dec_first_rad) * math.cos(dec_second_rad) * half_delta_ra**2
    return math.degrees(2.0 * math.asin(min(1.0, math.sqrt(haversine))))


def _fallback_independent_frame_analysis(
    catalog_access: Any, target_id: str, path: str, result: dict
) -> dict:
    """Analyze a single frame when session grouping fails.

    This is a backup plan. If we can't figure out the star coordinates
    for the whole session (e.g., if plate solving failed), we fall back
    to treating this image independently and just trying to find whatever
    bright stars we can. The run is recorded in the job list, like any
    other single-image analysis.

    Returns
    -------
    result : `dict`
        The same `result` dictionary that was passed in, updated with
        success/failure details.
    """
    from astrometricslib.foundation.jobs.runner import registered_job
    from astrometricslib.pipelines.shared.target_records import find_stored_target
    from astrometricslib.pipelines.spectroscopy.runner import run_spectroscopy_analysis

    target = find_stored_target(catalog_access, target_id)
    if target is None:
        result["error"] = "Target not found in catalog"
        return result

    with registered_job(
        job_type="analysis",
        target_id=target.id,
        completed_message=f"[{target.id}] Analysis completed successfully.",
        failed_message=f"[{target.id}] Analysis failed.",
    ) as job:
        job.info(
            f"[{target.id}] Analysis job started for {target.id} (type: spectroscopy, Job: {job.job_id})"
        )
        analysis_outcome = run_spectroscopy_analysis(
            target, [FrameRecord(path=path)], None, catalog_access, path, job_id=job.job_id
        )
    fallback_stars = analysis_outcome.get("stellar_objects") or []
    result["stars_processed"] = len(fallback_stars)
    result["spectrum_facts"] = spectrum_facts(fallback_stars)
    result["stage_quality"] = stage_quality_rows(fallback_stars)
    result["stage_quality_labels"] = stage_quality_labels(fallback_stars)
    result["gaia_xp"] = gaia_xp_rows(fallback_stars)
    result["status"] = "success"
    return result


def _project_session_stars_to_frame_pixels(
    session_stars: list[StellarObject], wcs: Any
) -> list[StellarObject]:
    """Calculate where the session's stars appear in this specific image.

    This takes the real-world sky coordinates (RA/Dec) of the stars and
    uses the image's coordinate mapping (WCS) to find their exact X/Y
    pixel locations in this particular picture.

    Returns
    -------
    projected_stars : `list` of `StellarObject`
        A new list of star objects with their X/Y positions updated for
        this specific image. Stars that couldn't be mapped are skipped.
    """
    from astropy import units as astropy_units
    from astropy.coordinates import SkyCoord

    projected_stars = []
    for star in session_stars:
        if not star.right_ascension or not star.declination:
            continue
        try:
            coord = SkyCoord(
                ra=float(star.right_ascension) * astropy_units.deg,
                dec=float(star.declination) * astropy_units.deg,
            )
            x, y = wcs.world_to_pixel(coord)
        except DATA_ERRORS as exc:
            logger.debug("Skipping star projection for one identified star: %s", exc)
            continue

        projected = star.model_copy(deep=True)
        star_data = dict(projected.star_data) if isinstance(projected.star_data, dict) else {}
        star_data["xcentroid"] = float(x)
        star_data["ycentroid"] = float(y)
        projected.star_data = star_data
        projected_stars.append(projected)

    return projected_stars


def _process_single_spectroscopy_frame_worker_v2(
    path: str,
    target_id: str,
    session_stars: list[StellarObject],
    session_wcs_header: dict | None,
    follow_only: bool = False,
    camera_name: str | None = None,
) -> dict:
    """Extract spectra for one image, in a parameter context of its own.

    The worker process is bound to the run's camera and optic when the pool
    starts (`run_parallel_batch`). Each frame then gets a fresh context for
    that equipment, so the trail width, dispersion and line spread this frame
    measures are used for this frame only and never carry into the next one
    the same process handles. The parameters that fell back to a default are
    sent back as ``parameter_defaults``, because a worker cannot reach the
    job that started it.

    Returns
    -------
    result : `dict`
        What `_extract_frame_spectra` returns, plus ``parameter_defaults``.
    """
    with worker_item_parameter_context() as item_context:
        result = _extract_frame_spectra(
            path, target_id, session_stars, session_wcs_header, follow_only, camera_name
        )
        result["parameter_defaults"] = [] if item_context is None else list(item_context.notices)
    return result


def _extract_frame_spectra(
    path: str,
    target_id: str,
    session_stars: list[StellarObject],
    session_wcs_header: dict | None,
    follow_only: bool = False,
    camera_name: str | None = None,
) -> dict:
    """Extract spectra for one image, using the session's known stars.

    With ``follow_only`` (the spectral variation stage), the frame is
    measured but nothing is saved to the star catalog, so the spectra of the
    master stack stay as they are, and a frame that cannot be tied to the
    session's stars is skipped instead of analyzed on its own.

    This tries to map the known stars from the observing session onto
    this specific image. If this image has its own coordinate mapping (WCS),
    it uses that. Otherwise, it uses the session's mapping. If all else
    fails, it uses the fallback independent analysis.

    The spectroscopy settings are those of ``camera_name``, the camera of
    the run's frames. Left out, the frame's own header names the camera.

    Returns
    -------
    result : `dict`
        A dictionary containing the success/failure status, error messages,
        number of stars processed, and data about the quality of the
        extracted spectra (like dispersion angle and trail width).
    """
    result = {
        "status": "failed",
        "error": None,
        "stars_processed": 0,
        "dispersion_angles": [],
        "trail_widths": [],
        "zero_order_saturation_fractions": [],
        "spectral_classification_concerns": [],
        "spectrum_facts": {},
        "stage_quality": [],
        "stage_quality_labels": [],
        "gaia_xp": [],
    }
    try:
        from astrometricslib._internal.drivers.catalog_access import CatalogAccess
        from astrometricslib._internal.drivers.image import AstrometricsImage

        catalog_access = CatalogAccess()

        if not session_stars:
            return _fallback_or_skip(catalog_access, target_id, path, result, follow_only)

        frame_image = AstrometricsImage(path)
        wcs = frame_image.wcs if frame_image.wcs is not None and frame_image.wcs.is_celestial else None

        if wcs is None and session_wcs_header is not None:
            from astrometricslib.pipelines.shared.header_wcs import celestial_wcs

            wcs = celestial_wcs(session_wcs_header)

        if wcs is None:
            return _fallback_or_skip(catalog_access, target_id, path, result, follow_only)

        projected_stars = _project_session_stars_to_frame_pixels(session_stars, wcs)
        if not projected_stars:
            return _fallback_or_skip(catalog_access, target_id, path, result, follow_only)

        from astrometricslib.pipelines.shared.analysis_configuration import (
            analyzed_camera_name,
            configured_camera_name,
        )
        from astrometricslib.pipelines.spectroscopy.pipeline import (
            SpectroscopyPipeline,
        )

        spectroscopy = SpectroscopyPipeline(
            camera_name=configured_camera_name(camera_name) or analyzed_camera_name(path)
        )
        # The same star is followed in every frame, so no frame may drop out.
        spectroscopy.drops_faint_spectra = False
        extraction_results = spectroscopy.process_image(
            frame_image, target_stars=projected_stars, limit=len(projected_stars)
        )
        stellar_objects = [res["star_source"] for res in extraction_results if "error" not in res]

        from astrometricslib.pipelines.spectroscopy.record_and_flag_spectroscopy_stars import (
            record_and_flag_spectroscopy_stars,
        )

        if follow_only:
            from astrometricslib.pipelines.spectroscopy.post_processing.assess_output_quality import (
                build_spectral_classification_concerns,
            )

            result["spectral_classification_concerns"] = build_spectral_classification_concerns(
                stellar_objects
            )
        else:
            stellar_objects, _breakdown, result["spectral_classification_concerns"] = (
                record_and_flag_spectroscopy_stars(
                    stellar_objects, catalog_access=catalog_access, target_id=target_id
                )
            )

        result["stars_processed"] = len(stellar_objects)
        result["spectrum_facts"] = spectrum_facts(stellar_objects)
        result["stage_quality"] = stage_quality_rows(stellar_objects)
        result["stage_quality_labels"] = stage_quality_labels(stellar_objects)
        result["gaia_xp"] = gaia_xp_rows(stellar_objects)
        result["dispersion_angles"] = [
            obj.spectroscopy.dispersion_angle
            for obj in stellar_objects
            if obj.spectroscopy and obj.spectroscopy.dispersion_angle is not None
        ]
        result["trail_widths"] = [
            width
            for obj in stellar_objects
            if obj.spectroscopy and obj.spectroscopy.trail_width_px
            for width in obj.spectroscopy.trail_width_px
            if width > 0.0  # 0.0 marks a per-position fixed-box fallback, not a real fit
        ]
        result["zero_order_saturation_fractions"] = [
            res["zero_order_saturated_pixel_fraction"]
            for res in extraction_results
            if "zero_order_saturated_pixel_fraction" in res
        ]

        result["status"] = "success"
    except Exception as processing_error:
        # This runs in a worker process, so it is the last place that can
        # catch an error from one frame. The traceback is logged and the
        # frame is recorded as failed, so the rest of the batch goes on.
        logger.exception("Spectroscopy analysis failed for frame %s", path)
        result["error"] = str(processing_error)

    return result


def _fallback_or_skip(
    catalog_access: Any, target_id: str, path: str, result: dict, follow_only: bool
) -> dict:
    """Analyze a frame on its own, or skip it when only following stars.

    Parameters
    ----------
    catalog_access : `Any`
        The star catalog.
    target_id : `str`
        The target.
    path : `str`
        The frame.
    result : `dict`
        The worker's result so far.
    follow_only : `bool`
        `True` for the spectral variation stage, which never analyzes a frame
        on its own because that would replace the master stack's spectra.

    Returns
    -------
    result : `dict`
        The updated result. A skipped frame has status ``"skipped"`` and the
        reason in ``"error"``.
    """
    if follow_only:
        result["status"] = "skipped"
        result["error"] = "the session's stars could not be placed on this frame"
        return result
    return _fallback_independent_frame_analysis(catalog_access, target_id, path, result)


def _merge_batch_summaries(summaries: list[parallel_batch.BatchRunSummary]) -> parallel_batch.BatchRunSummary:
    """Combine the results from multiple batch processing runs into one.

    Returns
    -------
    merged : `BatchRunSummary`
        A single summary containing all the successes and failures.
    """
    merged = parallel_batch.BatchRunSummary()
    for summary in summaries:
        merged.succeeded.extend(summary.succeeded)
        merged.failed.extend(summary.failed)
        merged.skipped.extend(summary.skipped)
        merged.results.update(summary.results)
    return merged


def process_spectroscopy_frames_by_session(
    config: Any,
    target: Target,
    frame_records: list[FrameRecord],
    max_workers: int | None = None,
    on_item_complete: Callable[[str, dict, int, int], None] | None = None,
    job_id: str | None = None,
    drivers: Drivers | None = None,
    measured_at: datetime | None = None,
    follow_only: bool = False,
) -> tuple[parallel_batch.BatchRunSummary, list]:
    """Process a target's spectroscopy images, grouped by observing session.

    Images taken at different times (different sessions) might have the
    telescope pointing slightly differently. By grouping images into sessions,
    we can find the stars once in a 'reference image' for that session, and
    then reliably track those exact same stars across all other images taken
    that night.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings, for the worker counts.
    target : `Target`
        The target the images belong to.
    frame_records : `list` of `FrameRecord`
        The image records to process.
    max_workers : `int` or `None`, optional
        How many processes to run at once.
    on_item_complete : `Callable`, optional
        A function called every time an image finishes processing.
    job_id : `str`, optional
        The tracked job this run is running under, if any -- recorded
        as this run's IVOA provenance Activity when given.
    drivers : `Drivers`, optional
        The plate solver and SIMBAD driver the star identification uses.
        Any left out is the built-in one.
    measured_at : `datetime`, optional
        The time stamped on the quality measurements the run stores, with a
        time zone. Pipeline code never reads the clock, so the caller
        supplies it. Without it the run stores no measurements and logs a
        warning.
    follow_only : `bool`, optional
        Run as the spectral variation stage does. A session with fewer than
        two frames is skipped (its frames are listed in the summary's
        ``skipped`` with the reason), nothing is saved to the star catalog,
        and the summary is kept in ``target.quality.spectroscopy_variation``
        (it is kept there with or without this option).

    Returns
    -------
    summary : `BatchRunSummary`
        A report of all successes and failures across all sessions.
    session_results : `list` of `tuple`
        The results for each session, pairing the session data with its
        star identification data.
    """
    from astrometricslib._internal.drivers.image import AstrometricsImage
    from astrometricslib.pipelines.shared.session_identification import (
        identify_session_stars,
    )
    from astrometricslib.pipelines.shared.target_center_hint import resolve_target_center_hint
    from astrometricslib.pipelines.shared.target_sessions import derive_target_sessions
    from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_identifier import (
        SpectralStarIdentifier,
    )

    if max_workers is None:
        worker_counts = resolve_worker_counts("1", config.get_photometry_workers())
        max_workers = worker_counts.inner_worker_count

    frames_with_timestamp = [frame for frame in frame_records if frame.timestamp is not None]
    sessions = derive_target_sessions(target.id, frames_with_timestamp)

    center_ra, center_dec = resolve_target_center_hint(target)

    # The frames are dispersed, so the identifier lists bright zero orders
    # where the star finder would list stars.
    # The frames' own camera gives the spectroscopy settings, never the
    # default observatory configuration (used only when no frame names one).
    from astrometricslib.pipelines.shared.analysis_configuration import (
        analyzed_camera_name,
        configured_camera_name,
    )
    from astrometricslib.pipelines.shared.applied_camera_profile import camera_name_for_paths
    from astrometricslib.utilities import ConfigLoader

    frame_paths = [frame.path for frame in frame_records]
    camera_name = configured_camera_name(camera_name_for_paths(frame_records, frame_paths), config) or (
        analyzed_camera_name(frame_paths[0], config=config) if frame_paths else None
    )
    star_identifier = SpectralStarIdentifier(
        ConfigLoader.load_spectroscopy_config(app_config=config, camera_name=camera_name), drivers=drivers
    )
    session_results = []
    session_summaries = []

    skipped_frames: list[tuple[str, str]] = []
    followed_stars: dict[str, dict[str, list[str]]] = {}
    if follow_only:
        for session in sessions:
            if len(session.frame_paths) < MINIMUM_FRAMES_PER_SESSION_FOR_VARIATION:
                skipped_frames.extend(
                    (
                        path,
                        f"session {session.id} has fewer than {MINIMUM_FRAMES_PER_SESSION_FOR_VARIATION} "
                        "frames, too few to follow a change",
                    )
                    for path in session.frame_paths
                )
        sessions = [
            session
            for session in sessions
            if len(session.frame_paths) >= MINIMUM_FRAMES_PER_SESSION_FOR_VARIATION
        ]

    for session in sessions:
        reference_image = AstrometricsImage(session.frame_paths[0])
        # A dispersed frame rarely plate-solves, so its header map (often the
        # mount's pointing) is kept as before; it is still checked against
        # the catalog.
        identify_result = identify_session_stars(
            reference_image,
            star_identifier,
            center_ra=center_ra,
            center_dec=center_dec,
            trust_image_wcs=True,
        )
        session_results.append((session, identify_result))

        session_wcs_header = (
            identify_result.wcs.to_header(relax=True) if identify_result.wcs is not None else None
        )
        # Only follow a few stars. Sending every detection would extract
        # hundreds of faint spectra from every frame.
        if follow_only:
            # Follow the brightest detections, named where the catalog has a
            # match and by position otherwise (SPE-D28).
            tracked_stars = select_brightest_stars(identify_result.stellar_objects)
            named_ids = [star.id for star in tracked_stars if _is_named(star)]
            followed_stars[session.id] = {
                "named": named_ids,
                "unnamed": [star.id for star in tracked_stars if star.id not in named_ids],
            }
        else:
            tracked_stars = select_temporal_tracking_stars(
                identify_result.stellar_objects, center_ra, center_dec
            )
        logger.info(
            "[%s] Following %d of %d identified stars across %d frame(s) of session %s.",
            target.id,
            len(tracked_stars),
            len(identify_result.stellar_objects),
            len(session.frame_paths),
            session.id,
        )
        session_summaries.append(
            parallel_batch.run_parallel_batch(
                session.frame_paths,
                _process_single_spectroscopy_frame_worker_v2,
                worker_arguments=(target.id, tracked_stars, session_wcs_header, follow_only, camera_name),
                max_workers=max_workers,
                niceness=config.get_worker_niceness(),
                on_item_complete=on_item_complete,
            )
        )

    merged_summary = _merge_batch_summaries(session_summaries)
    merged_summary.skipped.extend(skipped_frames)
    # A worker cannot reach this job, so each sent back the defaults it used.
    note_default_notices(
        notice
        for frame_result in merged_summary.results.values()
        for notice in frame_result.get("parameter_defaults") or []
    )
    merged_summary.notes["followed_stars"] = followed_stars
    if session_results or not follow_only:
        _attach_spectroscopy_quality_summary(target, merged_summary, session_results, job_id, measured_at)
    return merged_summary, session_results


def _attach_spectroscopy_quality_summary(
    target: Target,
    summary: parallel_batch.BatchRunSummary,
    session_results: list,
    job_id: str | None = None,
    measured_at: datetime | None = None,
) -> None:
    """Gather up all the worker results into a single quality report.

    This updates the target with a summary of how well the spectroscopy
    processing went across all the images. The summary goes in
    ``target.quality.spectroscopy_variation``. A run on the raw frames is not
    about one stack, so a stack's own summary (``stack.quality.spectroscopy``)
    is never replaced by it.
    """
    import statistics

    from astrometricslib.models.quality.quality_summary import (
        SpectroscopyPipelineQualityMetrics,
        SpectroscopyQualitySummary,
    )
    from astrometricslib.pipelines.shared.quality.saturation import is_saturation_significant
    from astrometricslib.pipelines.shared.target_sessions import build_target_session_breakdown

    all_dispersion_angles = []
    all_trail_widths = []
    all_zero_order_fractions = []
    all_spectral_classification_concerns = []
    all_stage_quality_rows: list[list[dict]] = []
    all_stage_quality_labels: list[str] = []
    all_gaia_xp_rows: list[dict] = []
    all_spectrum_facts = merge_spectrum_facts(
        frame_result.get("spectrum_facts") for frame_result in summary.results.values()
    )
    # Every star a worker processed has a spectrum; this count does not
    # depend on the optional per-check counts above.
    all_spectrum_facts["spectra"] = max(
        all_spectrum_facts["spectra"],
        sum(int(frame_result.get("stars_processed") or 0) for frame_result in summary.results.values()),
    )
    for frame_result in summary.results.values():
        all_dispersion_angles.extend(frame_result.get("dispersion_angles") or [])
        all_trail_widths.extend(frame_result.get("trail_widths") or [])
        all_zero_order_fractions.extend(frame_result.get("zero_order_saturation_fractions") or [])
        all_spectral_classification_concerns.extend(
            frame_result.get("spectral_classification_concerns") or []
        )
        all_stage_quality_rows.extend(frame_result.get("stage_quality") or [])
        all_stage_quality_labels.extend(frame_result.get("stage_quality_labels") or [])
        all_gaia_xp_rows.extend(frame_result.get("gaia_xp") or [])

    poor_match_count = sum(
        1 for concern in all_spectral_classification_concerns if "poor_match" in concern["reason"]
    )
    ambiguous_count = sum(
        1 for concern in all_spectral_classification_concerns if "ambiguous" in concern["reason"]
    )

    max_zero_order_fraction = max(all_zero_order_fractions) if all_zero_order_fractions else None
    zero_order_flagged = (
        is_saturation_significant(max_zero_order_fraction) if max_zero_order_fraction is not None else False
    )
    trail_width_profile_available = bool(all_trail_widths)
    median_trail_width_px = statistics.median(all_trail_widths) if trail_width_profile_available else None

    failed_paths = {path for path, _error in summary.failed}
    sessions = [session for session, _identify_result in session_results]
    target_session_breakdown = build_target_session_breakdown(sessions, failed_paths)

    wavelength_scale = summarize_wavelength_scale(all_stage_quality_rows, all_stage_quality_labels)
    quality_summary = SpectroscopyQualitySummary(
        target_id=target.id,
        target_session_ids=[session.id for session, _identify_result in session_results],
        target_session_breakdown=target_session_breakdown,
        # Unlike the single-stacked-frame path this model's default
        # describes, this run analyzed raw per-session frames
        # directly, never a stacked spectral image.
        upstream_quality_summary_reference="raw_frames",
        spectroscopy_metrics=SpectroscopyPipelineQualityMetrics(
            zero_order_saturated_pixel_fraction=max_zero_order_fraction,
            zero_order_saturation_flagged=zero_order_flagged,
            dispersion_angle_deg=all_dispersion_angles[0] if all_dispersion_angles else None,
            trail_width_profile_available=trail_width_profile_available,
            median_trail_width_px=median_trail_width_px,
            poor_match_classification_count=poor_match_count,
            ambiguous_classification_count=ambiguous_count,
            stage_quality_summary=summarize_stage_quality(all_stage_quality_rows) or None,
            gaia_xp_summary=summarize_gaia_xp(all_gaia_xp_rows),
            wavelength_scale_summary=wavelength_scale,
        ),
    )
    quality_summary.stacks_used = stacks_used_of(target, spectral=True)
    target.quality.spectroscopy_variation = quality_summary
    gates = [
        *spectroscopy_run_gates(
            all_spectrum_facts,
            all_zero_order_fractions,
            all_spectral_classification_concerns,
            wavelength_scale,
        ),
        gaia_xp_gate(all_gaia_xp_rows),
    ]
    for gate in gates:
        quality_summary.record_gate(gate)

    # The same numbers, roll-ups and gates, stored as measurements next to
    # the summary. Nothing is stored when the caller gave no time (a warning
    # says so). A storage failure is logged inside and never fails the run.
    # This path does not count star identification, so the three counts are
    # recorded as not measured rather than as zero.
    measurement_context = PipelineRunContext.from_options(
        target.id,
        "spectroscopy",
        SPECTROSCOPY_PIPELINE_VERSION,
        {"job_id": job_id, "measured_at": measured_at},
    )
    if measurement_context is not None:
        record_spectroscopy_quality(
            quality_summary.spectroscopy_metrics,
            gates,
            measurement_context,
            star_identification_counted=False,
        )

    from astrometricslib.pipelines.shared.applied_camera_profile import (
        camera_name_for_paths,
        record_camera_profile,
    )

    record_camera_profile(
        quality_summary,
        camera_name_for_paths(target.frames, [path for session in sessions for path in session.frame_paths]),
        measurement_context,
    )

    from astrometricslib.pipelines.shared.provenance_recording import record_pipeline_run

    record_pipeline_run(
        summary=quality_summary,
        job_id=job_id,
        target_id=target.id,
        pipeline_name="spectroscopy",
        pipeline_version=SPECTROSCOPY_PIPELINE_VERSION,
    )
