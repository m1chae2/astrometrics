"""Finds a target's stars and figures out where the image is pointing.

Runs `AstrometryPipeline` (star detection plus, when possible, plate
solving), records what happened as an `AstrometryQualitySummary`, and
saves the identified stars into the shared star catalog.
"""

import logging
from pathlib import Path
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.catalog_cache import (
    catalog_use_scope,
    current_catalog_use_log,
    describe_outside_requests,
)
from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS
from astrometricslib._internal.drivers.library_tables import StackReference
from astrometricslib._internal.drivers.live_simbad import live_simbad_is_off
from astrometricslib.foundation.errors import AstrometricsError, ExternalServiceError
from astrometricslib.foundation.run_tally import RunTally
from astrometricslib.models.quality.gate_result import failed_gate, passed_gate
from astrometricslib.models.quality.quality_summary import (
    ASTROMETRY_PIPELINE_VERSION,
    AstrometryPipelineQualityMetrics,
    AstrometryQualitySummary,
)
from astrometricslib.models.target import Target
from astrometricslib.pipelines.astrometry.post_processing.expected_residual import (
    record_expected_residual_quality,
)
from astrometricslib.pipelines.astrometry.post_processing.record_quality import (
    PLATE_SOLVE_GATE_NAME,
    astrometry_run_gates,
    record_astrometry_quality,
    record_target_clipping_quality,
)
from astrometricslib.pipelines.pipeline_base import (
    AnalysisPipeline,
    PipelineRequest,
    Result,
    run_pipeline,
)
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.shared.session_identification import write_wcs_to_fits_header
from astrometricslib.pipelines.shared.stack_entries import (
    imaging_stacks_of,
    newest_stack_path,
    stack_entry_for_path,
)
from astrometricslib.pipelines.shared.star_recording import (
    drop_unresolved_stars,
    merge_astrometry_stellar_object,
    name_saved_position_only_stars,
    record_pipeline_stars,
)
from astrometricslib.pipelines.shared.stored_variability import fill_known_variability, vizier_time_budget
from astrometricslib.pipelines.shared.target_center_hint import (
    resolve_known_target,
    resolve_target_center_hint,
)
from astrometricslib.pipelines.shared.target_position import (
    fill_target_position,
    has_no_fixed_position,
    parse_target_position,
)
from astrometricslib.utilities.exceptions import DATA_ERRORS, ONLINE_QUERY_ERRORS

logger = logging.getLogger(__name__)


def _footprint_radius_arcmin(wcs: Any) -> float | None:
    """Return half the diagonal of a solved image on the sky.

    Parameters
    ----------
    wcs : `astropy.wcs.WCS`
        The solved sky map.

    Returns
    -------
    radius_arcmin : `float` or `None`
        Half the image diagonal in arcminutes, or `None` when the map does
        not know the image size.
    """
    pixel_shape = getattr(wcs, "pixel_shape", None)
    if not pixel_shape:
        return None
    try:
        from astropy.wcs.utils import proj_plane_pixel_scales

        scale_degrees = float(sum(proj_plane_pixel_scales(wcs)) / 2.0)
        half_diagonal_pixels = 0.5 * float(np.hypot(pixel_shape[0], pixel_shape[1]))
    except DATA_ERRORS:
        return None
    return half_diagonal_pixels * scale_degrees * 60.0


def _fill_target_position(target: Any, context: Any, drivers: Any = None) -> None:
    """Give a target with no position the position of its object.

    A target created before its position was known starts with empty or
    all-zero coordinates. The position is looked up from the target's name
    in SIMBAD. The solved image's center is only a fallback for a name
    SIMBAD cannot resolve or whose answer lies outside the image, and the
    target is then marked unverified (see `fill_target_position`). A
    position already set is never changed, but a target with a set position
    and no SIMBAD object type gets that type (and a missing major axis)
    from the same lookup. Moving bodies and calibration
    targets never get a fixed position. A SIMBAD failure never stops the
    run: it is logged and the fallback applies.

    Parameters
    ----------
    target : `Target`
        The target to update.
    context : `Any`
        The finished pipeline context. Its `wcs` attribute is the solved
        sky map, or `None` when the image was not solved.
    drivers : `Drivers`, optional
        Supplies the SIMBAD driver. The built-in one is used when absent.
    """
    if has_no_fixed_position(target.id):
        return
    if (
        parse_target_position(target) is not None
        and not target.position_unverified
        and (target.simbad_object_type or "").strip()
    ):
        return
    frame_center = None
    footprint_radius = None
    if context.wcs is not None:
        try:
            frame_center = SkyCoord(
                ra=float(context.wcs.wcs.crval[0]) * u.deg,
                dec=float(context.wcs.wcs.crval[1]) * u.deg,
                frame="icrs",
            )
            footprint_radius = _footprint_radius_arcmin(context.wcs)
        except DATA_ERRORS as wcs_error:
            logger.warning(
                "Failed to extract center coordinate from WCS for target %s: %s", target.id, wcs_error
            )
    try:
        simbad = (drivers or Drivers()).simbad_or_default()
        fill_target_position(target, simbad, frame_center, footprint_radius)
    except (ExternalServiceError, *ONLINE_QUERY_ERRORS) as lookup_error:
        logger.log(
            getattr(lookup_error, "log_level_number", logging.WARNING),
            "Could not look up the position of target %s: %s",
            target.id,
            lookup_error,
        )


def _write_solved_wcs_to_fits_header(path: str | None, context: Any) -> None:
    """Write a solved WCS back into the source FITS file's header.

    So the next tool that opens this file (Siril, another astrometry
    run, a human in a FITS viewer) sees the solved pointing without
    having to solve it again. The write keeps the SIP distortion terms
    and replaces any sky-map keywords from an earlier solve. See
    `write_wcs_to_fits_header` for how.

    Parameters
    ----------
    path : `str` or `None`
        The FITS file to update. `None` or a missing file does nothing.
    context : `Any`
        The finished pipeline context. Its `wcs` attribute is the solved
        sky map, or `None` when the image was not solved. When its
        `wcs_is_header_fallback` is true the map is only the pointing read
        from the file's own header, not a plate solution, and nothing is
        written: it would mark the file as plate solved.
    """
    if context.wcs is None or not path or getattr(context, "wcs_is_header_fallback", False):
        return
    write_wcs_to_fits_header(path, context.wcs)


def _gaia_match_metrics(match: Any) -> dict[str, Any]:
    """Read the quality-summary fields out of a Gaia match result.

    Parameters
    ----------
    match : `GaiaMatch` or `None`
        What `StarIdentifier._measure_wcs_against_gaia` found, or `None` when
        no match was tried.

    Returns
    -------
    fields : `dict`
        Values for the ``gaia_match_*`` fields of
        `AstrometryPipelineQualityMetrics`. Both `None` without a measured
        RMS.
    """
    if match is None or not match.star_count:
        return {"gaia_match_rms_arcsec": None, "gaia_match_star_count": None}
    return {"gaia_match_rms_arcsec": match.rms_arcsec, "gaia_match_star_count": match.star_count}


def _plate_scale_arcsec_per_pixel(wcs: Any) -> float | None:
    """Read the pixel size on the sky from a solved coordinate system.

    Parameters
    ----------
    wcs : `astropy.wcs.WCS` or `None`
        The solved coordinates.

    Returns
    -------
    scale : `float` or `None`
        Arcseconds per pixel, or `None` when there is no usable solution.
    """
    if wcs is None:
        return None
    try:
        from astropy.wcs.utils import proj_plane_pixel_scales

        return float(sum(proj_plane_pixel_scales(wcs)) / 2.0 * 3600.0)
    except ValueError, TypeError, AttributeError:
        return None


def _stored_stack_fwhm_px(path: str, target: Any) -> float | None:
    """Look up the star width the stacking step stored for the same file.

    Parameters
    ----------
    path : `str`
        Path of the image being analyzed.
    target : `Target` or `None`
        The image's target.

    Returns
    -------
    fwhm : `float` or `None`
        The stored width, or `None` when there is no target, the image is not
        a stack of the target, or no width was stored on the stack.
    """
    try:
        entry = stack_entry_for_path(target, path)
        if entry is None:
            return None
        stored = entry.quality.stacking.stacking_metrics.stacked_fwhm_px
    except AttributeError:
        return None
    if stored is None:
        return None
    return float(stored)


def _measure_star_fwhm_px(image: Any, target: Any = None) -> float | None:
    """Measure how wide the stars of an image are.

    Parameters
    ----------
    image : `AstrometricsImage`
        The analyzed image.
    target : `Target`, optional
        The image's target. When the image is the target's stacked image and
        the stacking quality summary already holds its star width, that
        stored width is reused instead of measuring the file again.

    Returns
    -------
    fwhm : `float` or `None`
        The median star width in pixels, or `None` if it could not be measured.
    """
    from astrometricslib.pipelines.astrometry.pre_processing.fwhm import measure_image_fwhm

    path = getattr(image, "path", None)
    if not path:
        return None
    stored_fwhm = _stored_stack_fwhm_px(path, target)
    if stored_fwhm is not None:
        return stored_fwhm
    try:
        return measure_image_fwhm(path)
    except (*FITS_READ_ERRORS, *DATA_ERRORS):
        return None


def _save_stack_detections(path: str, star_identifier: Any) -> None:
    """Save the viewing star list of a stack, for the viewer's overlay.

    The list goes next to the stack (see `save_run_detections`), so the
    Detections overlay opens at once. It keeps close pairs, unlike the run's
    own list. The run found it with its own list, in the same search (see
    `find_run_stars`), so the stars are not searched for again. A failure is
    ignored: the viewer finds the stars itself when there is no file.

    Parameters
    ----------
    path : `str`
        The analyzed image.
    star_identifier : `StarIdentifier`
        The identifier that did the run: it found the stars, and holds the
        viewing list in ``viewing_stars``.
    """
    from astrometricslib.pipelines.astrometry.processing.detections import save_run_detections

    sources = getattr(star_identifier, "detected_unique_sources", None)
    if not path or not isinstance(sources, list) or not sources:
        return
    save_run_detections(path, getattr(star_identifier, "viewing_stars", None))


def _report_step(share: float, message: str) -> None:
    """Move the running job's progress bar to a step of the astrometry run.

    Uses the job's `stage`, which also writes the step to the job's log, so a
    run waiting on an online catalog shows where it waits instead of sitting
    at 0%. Outside a job nothing happens.

    Parameters
    ----------
    share : `float`
        The share of the run done, 0 to 1.
    message : `str`
        What the step does.
    """
    from astrometricslib.foundation.jobs.runner import get_current_job

    job = get_current_job()
    if job is not None:
        job.stage(round(share * 100), message)


# The parts of the progress bar each part of the run fills: finding, solving
# and naming the stars take the first half; finding the stars again with
# close pairs kept, for the overlay (as slow as the first finding on a dense
# field), 50% to 72%; saving the stars 72% to 80%; naming the stack's stars
# (and its galaxies) 80% to 98%. The job's own end fills the rest.
_PROCESS_SHARE = 0.5
_OVERLAY_SHARE = 0.5
_SAVE_SHARE = 0.72
_NAMING_START, _NAMING_SPAN = 0.8, 0.18


def _stamp_job_id(stellar_objects: list[Any], job_id: str | None) -> None:
    """Name this run's job on the records it measured.

    The star's position (``sky_job_id``) and its catalog values
    (``catalog.job_id``, which also covers the match quality) are stamped
    before the save, so the stored star says which job made them. Nothing
    happens without a job id.

    Parameters
    ----------
    stellar_objects : `list` [`StellarObject`]
        The stars the run found.
    job_id : `str` or `None`
        The run's job id.
    """
    if not job_id:
        return
    for star in stellar_objects:
        if star.sky is not None:
            star.sky_job_id = job_id
        if star.catalog is not None:
            star.catalog = star.catalog.model_copy(update={"job_id": job_id})


def _write_stack_detections(
    request: PipelineRequest, stellar_objects: list[Any], star_identifier: Any, path: str | None
) -> int | None:
    """Write the stack's detections table: where each star sits in the stack.

    The stars' pixel position, flux and radius belong to the stack the star
    finder ran on, not to the star, so they are written once for the whole
    stack, after the stars are saved. The stack is the target's entry for the
    solved file. A file that is not a stack of the target names none, and the
    target's only imaging stack is then used, if it has exactly one. The
    stack's earlier rows are replaced.

    Parameters
    ----------
    request : `PipelineRequest`
        The run's request (the target and the catalog access).
    stellar_objects : `list` [`StellarObject`]
        The saved stars of the run, with their final ids.
    star_identifier : `StarIdentifier` or `None`
        The identifier that did the run and holds the finder's rows.
    path : `str` or `None`
        The solved image.

    Returns
    -------
    row_count : `int` or `None`
        The number of rows written, or `None` when nothing could be written
        (no stack of the target, no identifier, or no catalog access).
    """
    target = request.target
    entry = stack_entry_for_path(target, path)
    if entry is None:
        imaging_stacks = imaging_stacks_of(target)
        entry = imaging_stacks[0] if len(imaging_stacks) == 1 else None
    if entry is None or star_identifier is None or request.catalog_access is None:
        return None
    stack = StackReference(target.id, entry.configuration_key, entry.filter)
    return request.catalog_access.write_stack_detections(
        stack, star_identifier.detection_table(stellar_objects)
    )


def _fill_variability(stellar_objects: list[Any], drivers: Drivers | None) -> None:
    """Give the named stars the catalogs' variability answers.

    The stars the catalogs named take the VSX and Gaia variability answers
    from the stored sky tiles (asked live only for a tile that was never
    stored or is past its lifetime), so the saved stars carry them for
    photometry's comparison-star choice. All the VizieR questions of the fill
    share one time limit (`vizier_time_budget`); past it the answers stay
    blank, with a warning, and the run goes on. The Gaia tile downloads of
    the plate-fit check are not counted against it.

    Parameters
    ----------
    stellar_objects : `list` [`StellarObject`]
        The run's stars; changed in place. Stars no catalog named are skipped.
    drivers : `Drivers` or `None`
        The run's drivers, whose SIMBAD driver's stored tiles are read.
    """
    with vizier_time_budget():
        fill_known_variability(
            [star for star in stellar_objects if star.catalog is not None],
            (drivers or Drivers()).simbad_or_default(),
        )


def _name_stack_stars(
    path: str | None, context: Any, request: PipelineRequest, star_identifier: Any = None
) -> dict[str, Any]:
    """Name the stack's stars with the run's own solution, as the last step.

    The names come from `identify_stack_stars`, which reuses the run's solved
    sky map (nothing is re-read or solved) and the run's own catalog data: the
    Gaia field the run loaded, and the SIMBAD answer when its circle holds the
    circle the names need (otherwise SIMBAD is asked once more, unless it
    already failed this run). A failure here never fails the run. The step
    is skipped, with a reason and no error, for a single frame and for a run
    with no plate solution (none, or only the pointing read from the file's
    header).

    Parameters
    ----------
    path : `str` or `None`
        The analyzed image.
    context : `AnalysisContext`
        The finished pipeline context.
    request : `PipelineRequest`
        The run. Its options may carry ``job_id``, ``measured_at`` and
        ``drivers``.
    star_identifier : `StarIdentifier`, optional
        The run's identifier, which holds its Gaia field and SIMBAD answer.
        Left out, the naming reads the catalogs itself.

    Returns
    -------
    outcome : `dict`
        ``status`` is ``"named"``, ``"skipped"`` or ``"failed"``. A named
        stack also has ``matched_count`` and ``complete`` (SIMBAD answered
        and no Gaia tile was missing); the others have a ``reason``.

    Raises
    ------
    RunAbandonedError
        When the run was given up on: that is not a naming failure.
    """
    from astrometricslib._internal.drivers.fits_access import read_header
    from astrometricslib.foundation.run_abandonment import RunAbandonedError, raise_if_abandoned
    from astrometricslib.pipelines.astrometry.processing.stack_identification import identify_stack_stars

    wcs = getattr(context, "wcs", None)
    if wcs is None or getattr(context, "wcs_is_header_fallback", False) or not path:
        return {"status": "skipped", "reason": "no plate solution"}
    try:
        if int(read_header(path).get("STACKCNT", 0) or 0) <= 1:
            return {"status": "skipped", "reason": "a single frame has no stack to name"}

        def stop_if_abandoned() -> bool:
            """Raise when the run was given up on; otherwise say to go on.

            Returns
            -------
            stop : `bool`
                Always `False`: a run given up on raises `RunAbandonedError`.
            """
            raise_if_abandoned()
            return False

        identification = identify_stack_stars(
            path,
            drivers=request.options.get("drivers"),
            should_stop=stop_if_abandoned,
            wcs=wcs,
            wcs_solved_this_run=True,
            job_id=request.options.get("job_id"),
            queried_at=request.options.get("measured_at"),
            identifier=star_identifier,
            progress=lambda share, message: _report_step(_NAMING_START + _NAMING_SPAN * share, message),
        )
    except RunAbandonedError:
        raise
    except (AstrometricsError, OSError, *DATA_ERRORS) as error:
        logger.warning("The stack's stars could not be named (the run's own result stands): %s", error)
        return {"status": "failed", "reason": f"the stars could not be named: {error}"}
    return {
        "status": "named",
        "matched_count": identification.matched_count,
        "complete": bool(
            (identification.simbad_used or live_simbad_is_off()) and identification.gaia_tiles_missing == 0
        ),
        "notes": list(identification.notes),
    }


class AstrometryPipelineAdapter(AnalysisPipeline):
    """Adapts `AstrometryPipeline` to the shared `AnalysisPipeline`."""

    @property
    def pipeline_name(self) -> str:
        """See `AnalysisPipeline.pipeline_name`.

        Returns
        -------
        pipeline_name : `str`
            Always ``"astrometry"``.
        """
        return "astrometry"

    def process_input(self, request: PipelineRequest) -> Result:
        """Astrometry has no "nothing to do" case left to check.

        `analyze_target` already raises before dispatch if no image path
        can be resolved for this target, so by the time a request
        reaches here, `request.path` is always usable.

        Returns
        -------
        result : `Result`
            Always `has_work=True`.
        """
        return Result()

    def run(self, request: PipelineRequest, result: Result) -> Result:
        """Detect stars, solve the pointing if possible, and save both.

        Returns
        -------
        result : `Result`
            Carries the `AnalysisContext`, the saved stars, and the
            counters `validate_output` needs.
        """
        from astrometricslib._internal.drivers.astrometry_net_client import bind_plate_solve_attempts
        from astrometricslib.pipelines.astrometry.pipeline import (
            AstrometryPipeline,
        )
        from astrometricslib.pipelines.astrometry.processing.gaia_tile_queries import (
            get_gaia_query_statistics,
            reset_gaia_query_statistics,
        )

        target = request.target
        path = request.path

        # The Gaia state (tallies and safety switch) belongs to this run: the
        # reset installs a fresh one for this thread's context, so the counts
        # read back below describe this target alone and a run in another
        # thread is not affected. The plate-solve tries are counted in a
        # tally that belongs to this run.
        reset_gaia_query_statistics()
        plate_solve_attempt_tally = RunTally()

        pipeline = AstrometryPipeline(drivers=request.options.get("drivers"))
        # The run saves the viewing list next to the stack: find it with the
        # run's own list, in one search and one point-source test.
        star_identifier = getattr(pipeline, "star_identifier", None)
        if star_identifier is not None:
            star_identifier.find_viewing_stars = True
        with bind_plate_solve_attempts(plate_solve_attempt_tally):
            context = pipeline.process(
                path,
                target_ra=target.ra,
                target_dec=target.dec,
                known_target=resolve_known_target(target),
                on_step=lambda share, message: _report_step(_PROCESS_SHARE * share, message),
            )

        context.stellar_objects, star_id_breakdown = drop_unresolved_stars(
            context.stellar_objects, target_id=target.id, pipeline_name="astrometry"
        )
        # The Gaia counts are read from the identification module rather
        # than threaded through the call chain: it keeps a per-process tally
        # precisely so a summary can record what the run actually experienced
        # against the remote services.
        simbad_matched_count = sum(
            1
            for stellar_object in context.stellar_objects
            if stellar_object.catalog is not None and stellar_object.catalog.spectral_type
        )
        gaia_statistics = get_gaia_query_statistics()
        plate_solve_attempts = int(plate_solve_attempt_tally.total)

        # The target's catalog position as the record held it before this run:
        # the fill below may set an empty position, and target clipping must
        # use the position the record held (see `target_clipping.py`).
        target_center_deg = resolve_target_center_hint(target)

        _fill_target_position(target, context, request.options.get("drivers"))
        _write_solved_wcs_to_fits_header(path, context)
        # After the header write, so the saved file's stamp is the final one.
        _report_step(_OVERLAY_SHARE, "Saving the stars for the overlay, keeping close pairs")
        _save_stack_detections(path, getattr(pipeline, "star_identifier", None))

        _fill_variability(context.stellar_objects, request.options.get("drivers"))
        # Stamped before the save, so the stored star names this job.
        _stamp_job_id(context.stellar_objects, request.options.get("job_id"))
        _report_step(_SAVE_SHARE, "Saving the stars")
        # Saved rows only a position names (a spectrum's star that this run
        # did not detect) are named from the local catalogs, in place.
        name_saved_position_only_stars(
            request.catalog_access,
            target.id,
            folder=getattr(getattr(pipeline, "star_identifier", None), "local_catalog_folder", None),
        )
        context.stellar_objects, _ = record_pipeline_stars(
            context.stellar_objects,
            catalog_access=request.catalog_access,
            target_id=target.id,
            merge_function=merge_astrometry_stellar_object,
            already_dropped=True,
        )
        # The detection values (pixel position, flux, radius) belong to the
        # stack the star finder ran on: one write for the whole stack, after
        # the stars are saved (a detection names a saved star).
        _write_stack_detections(
            request, context.stellar_objects, getattr(pipeline, "star_identifier", None), path
        )

        # The last step, and the last write to the stack, so the stamps of the
        # files beside it stay valid. Its failure never fails the run.
        identification_outcome = _name_stack_stars(
            path, context, request, getattr(pipeline, "star_identifier", None)
        )

        use_log = current_catalog_use_log()
        identifier = getattr(pipeline, "star_identifier", None)
        logger.info(
            "Naming: the local catalogs answered %s stars; SIMBAD %s. Outside requests so far: %s.",
            getattr(identifier, "local_answer_count", 0),
            "was not asked for star names"
            if getattr(identifier, "simbad_skipped_for_local_answers", False)
            else "was asked for star names",
            describe_outside_requests(use_log) if use_log is not None else "not counted",
        )

        return Result(
            context=context,
            stellar_objects=context.stellar_objects,
            payload={
                "star_id_breakdown": star_id_breakdown,
                "simbad_matched_count": simbad_matched_count,
                "gaia_statistics": gaia_statistics,
                "plate_solve_attempts": plate_solve_attempts,
                "target_center_deg": target_center_deg,
                "identification": identification_outcome,
            },
        )

    def validate_output(self, request: PipelineRequest, result: Result) -> AstrometryQualitySummary:
        """Build the quality summary, flagging a failed solve attempt.

        Returns
        -------
        summary : `AstrometryQualitySummary`
            Flagged with "plate solve failed" when no WCS was solved.
        """
        star_id_breakdown = result.payload["star_id_breakdown"]
        gaia_statistics = result.payload["gaia_statistics"]

        summary = AstrometryQualitySummary(
            target_id=request.target.id,
            astrometry_metrics=AstrometryPipelineQualityMetrics(
                sources_detected=result.context.sources_detected,
                solve_attempted=result.context.solve_attempted,
                catalog_match_separation_rms_arcsec=result.context.catalog_match_separation_rms_arcsec,
                plate_solve_fit_residual_rms_arcsec=result.context.plate_solve_fit_residual_rms_arcsec,
                plate_solve_matched_star_count=result.context.plate_solve_matched_star_count,
                **_gaia_match_metrics(result.context.gaia_match),
                astrometry_flags=list(result.context.astrometry_flags),
                extended_detections_dropped_count=result.context.extended_detections_dropped_count,
                point_source_warnings=list(result.context.point_source_warnings),
                gaia_tiles_count=result.context.gaia_tiles_count,
                gaia_tiles_missing_count=result.context.gaia_tiles_missing_count,
                plate_scale_arcsec_per_pixel=_plate_scale_arcsec_per_pixel(result.context.wcs),
                star_fwhm_px=_measure_star_fwhm_px(result.context.image, request.target),
                plate_solve_succeeded=result.context.wcs is not None,
                simbad_matched_count=result.payload["simbad_matched_count"],
                remote_catalog_queries_attempted=int(gaia_statistics["attempted"]),
                remote_catalog_queries_failed=int(gaia_statistics["failed"]),
                remote_catalog_circuit_breaker_tripped=bool(gaia_statistics["circuit_breaker_tripped"]),
                plate_solve_attempts=result.payload["plate_solve_attempts"],
                catalog_matched_star_count=star_id_breakdown.catalog_matched,
                position_only_star_count=star_id_breakdown.position_only,
                unresolved_star_count=star_id_breakdown.unresolved,
            ),
        )
        if summary.astrometry_metrics.plate_solve_succeeded:
            summary.record_gate(
                passed_gate(PLATE_SOLVE_GATE_NAME, detail="the image was solved to sky coordinates")
            )
        else:
            # An image with no solution has no sky coordinates, whether or
            # not a solve was tried, so both cases flag the run. The attempt
            # flag stays in the metrics for anyone who needs to tell them
            # apart.
            summary.record_gate(failed_gate(PLATE_SOLVE_GATE_NAME, "plate solve failed"))
        for gate in astrometry_run_gates(summary.astrometry_metrics):
            summary.record_gate(gate)

        # The same numbers and gates, stored as measurements next to the
        # summary. The context is None when the caller gave no time; then
        # nothing is stored (a warning says so). A storage failure is logged
        # inside and never fails the run.
        measurement_context = PipelineRunContext.from_options(
            request.target.id, self.pipeline_name, ASTROMETRY_PIPELINE_VERSION, request.options
        )
        if measurement_context is not None:
            # Values read from the stacked image go on the stack's subject.
            image_path = getattr(result.context.image, "path", None)
            record_astrometry_quality(
                summary.astrometry_metrics,
                list(summary.gates),
                measurement_context,
                Path(image_path).name if image_path else None,
            )
            # What noise alone should leave of the Gaia residual, stored beside
            # the measured one, on the same stack and over the same stars.
            if image_path:
                record_expected_residual_quality(
                    getattr(result.context, "gaia_match_peak_over_noise", ()),
                    getattr(result.context, "gaia_match_signal_reason", "no Gaia match was made"),
                    summary.astrometry_metrics.star_fwhm_px,
                    summary.astrometry_metrics.plate_scale_arcsec_per_pixel,
                    measurement_context,
                    Path(image_path).name,
                )
            # The share of the target's own pixels that are clipped in each
            # frame of the stack. It needs this run's own plate solution (not
            # the header's) and the registration record the stacking run wrote.
            if image_path:
                record_target_clipping_quality(
                    image_path,
                    list(request.target.frames),
                    measurement_context,
                    solved_wcs=None if result.context.wcs_is_header_fallback else result.context.wcs,
                    target_center_deg=result.payload["target_center_deg"],
                )

        from astrometricslib.pipelines.shared.applied_camera_profile import (
            camera_name_from_header,
            most_common_camera_name,
            record_camera_profile,
        )

        # The image's own header names its camera; the target's frames are the
        # fallback for an image whose header does not.
        camera_name = camera_name_from_header(result.context.image.header) or most_common_camera_name(
            request.frames or request.target.frames
        )
        record_camera_profile(summary, camera_name, measurement_context)
        return summary

    def to_result_dict(
        self, request: PipelineRequest, result: Result, summary: AstrometryQualitySummary
    ) -> dict[str, Any]:
        """Build the result dict astrometry's callers expect back.

        Returns
        -------
        result_dict : `dict`
            Has ``"context"``, ``"stellar_objects"``, ``"wcs"``, and
            ``"image_stats"``.
        """
        context = result.context
        return {
            "context": context,
            "stellar_objects": result.stellar_objects,
            "wcs": context.wcs,
            "image_stats": context.image.get_stats() if hasattr(context.image, "get_stats") else {},
            "identification": result.payload.get("identification", {"status": "skipped"}),
        }


def run_astrometry_analysis(
    target: Target,
    frames: Any,  # unused; astrometry always solves `path`
    filter_type: Any,  # unused; astrometry has no filter concept
    catalog_access: Any,
    path: str | None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Detect stars in one image and, if possible, solve its pointing.

    A thin wrapper kept at this name and signature for
    `dispatch.PIPELINE_RUNNERS` -- the actual work is
    `AstrometryPipelineAdapter`, run through the shared
    input/main/output processing cycle in `run_pipeline`.

    Parameters
    ----------
    target : `Target`
        The target this image belongs to. Its `astrometry_quality_summary`
        is set by this call, and its `ra`/`dec` are filled in if they were
        previously unset and the plate solve succeeds.
    frames : `Any`
        Unused. Present so every pipeline runner shares one call signature.
    filter_type : `Any`
        Unused. Present so every pipeline runner shares one call signature.
    catalog_access : `Any`
        Reads the existing star catalog for id reconciliation and saves
        the stars this run found.
    path : `str`
        The FITS image to analyze.
    **kwargs
        Run options. ``drivers`` (a `Drivers`) chooses the plate solver and
        SIMBAD driver; any left out is the built-in one.

    Returns
    -------
    result : `dict`
        Has ``"context"`` (the `AnalysisContext` the pipeline built),
        ``"stellar_objects"``, ``"wcs"``, and ``"image_stats"``.
    """
    from astrometricslib.pipelines.shared.provenance_recording import note_stacked_image_upstream

    # The run's upstream is the stack it solves, so each stack's result can be
    # compared with its own stack.
    solved_stack = stack_entry_for_path(target, path)
    note_stacked_image_upstream(
        kwargs,
        target.id,
        solved_stack.stacked_image if solved_stack is not None else newest_stack_path(target, spectral=False),
        "input_image",
    )

    request = PipelineRequest(
        target=target,
        catalog_access=catalog_access,
        frames=frames,
        filter_type=filter_type,
        path=path,
        options=kwargs,
    )
    from astrometricslib.pipelines.astrometry.processing.simbad_matching import simbad_time_budget

    # Every SIMBAD question of the run shares one time limit; past it the
    # stars are named from Gaia only, with a note. The scope counts the
    # requests sent to the outside services (reported in the run's log).
    with catalog_use_scope() as use_log, simbad_time_budget():
        result = run_pipeline(AstrometryPipelineAdapter(), request)
    logger.info("Outside catalog requests of this run: %s.", describe_outside_requests(use_log))
    return result
