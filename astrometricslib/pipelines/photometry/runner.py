"""Adapts photometry's per-session runs to the shared pipeline base.

A target's images span many separately registered observing sessions,
and brightness tracking only works within one session at a time
(consistent framing and rotation); the actual per-session and
cross-session mechanics live in `batch.py` -- this file is the thin
`AnalysisPipeline` adapter that drives them.

The run reads the stack's astrometry result and never makes its own. The
stack's ``detections`` table gives one star list for every session, and
the stack's registration gives every frame its sky map (see
`stack_star_list` and `stack_frame_maps`). Every star is measured, but only
the stars whose light curve reaches
`MINIMUM_LIGHT_CURVE_SIGNAL_TO_NOISE` are saved; a run replaces the
target's saved light curves.
"""

import logging
import math
import os
import sqlite3
import statistics
from dataclasses import replace
from typing import Any

import numpy as np

from astrometricslib._internal.drivers.fits_access import read_header
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import AstrometricsError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_abandonment import RunAbandonedError
from astrometricslib.models.quality.quality_summary import PHOTOMETRY_PIPELINE_VERSION, NoiseModelPoint
from astrometricslib.models.stellar_source import VariableCandidate
from astrometricslib.models.target import Target
from astrometricslib.pipelines.astrometry.processing.gaia_depth import predict_gaia_depth_from_header
from astrometricslib.pipelines.photometry.batch import (
    _match_and_merge_across_sessions,
    analyze_session,
    assess_each_setup,
    build_stars_to_store,
    join_session_frames,
    measure_run,
    save_light_curve_rows,
    search_periods_and_save,
    stamp_job_on_frames,
    states_with_points,
)
from astrometricslib.pipelines.photometry.post_processing.known_variability_labels import (
    label_known_variability,
    split_scores_by_catalog_status,
)
from astrometricslib.pipelines.photometry.post_processing.missing_star_reasons import (
    collect_missing_star_reasons,
    count_by_code,
)
from astrometricslib.pipelines.photometry.post_processing.record_noise_budget import (
    aperture_diameter_mm,
    noise_budget_inputs,
    record_noise_budget_quality,
)
from astrometricslib.pipelines.photometry.post_processing.record_period_sensitivity import (
    record_period_sensitivity_quality,
)
from astrometricslib.pipelines.photometry.post_processing.record_quality import (
    PhotometryRunInputs,
    photometry_run_gates,
    record_photometry_quality,
)
from astrometricslib.pipelines.photometry.post_processing.record_target_amplitude import (
    record_target_amplitude_quality,
    target_crowding,
)
from astrometricslib.pipelines.photometry.pre_processing.observation_times import (
    TIME_BASIS_BJD_TDB,
    TIME_BASIS_BJD_TDB_GEOCENTRIC,
    TIME_BASIS_UTC_START,
)
from astrometricslib.pipelines.photometry.pre_processing.run_frame_measurement import (
    configured_worker_count,
)
from astrometricslib.pipelines.photometry.pre_processing.skip_set_aside_frames import skip_set_aside_frames
from astrometricslib.pipelines.photometry.processing.noise_budget import SessionNoiseInputs
from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
    MINIMUM_LIGHT_CURVE_SIGNAL_TO_NOISE,
)
from astrometricslib.pipelines.photometry.processing.variability_indices import NoiseModel, fit_noise_model
from astrometricslib.pipelines.photometry.run_warnings import (
    SESSION_NOTICE_LOG_EXTRA,
    SessionWithoutComparisonStars,
    collect_logged_warnings,
)
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState
from astrometricslib.pipelines.pipeline_base import (
    RERUN_REASON_KEY,
    AnalysisPipeline,
    PipelineRequest,
    Result,
    run_pipeline,
)
from astrometricslib.pipelines.shared.frame_orientation import read_stack_orientation
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.shared.stack_entries import newest_stack_path, stack_entry_for_path
from astrometricslib.pipelines.shared.star_recording import (
    clear_stale_light_curves,
    drop_unresolved_stars,
    merge_photometry_stellar_object,
    record_pipeline_stars,
)
from astrometricslib.utilities.exceptions import DATA_ERRORS
from astrometricslib.utilities.garbage_collection import garbage_collection_paused

logger = logging.getLogger(__name__)


def _format_variable_candidates(states: list[StarRunState]) -> list[VariableCandidate]:
    """Build the `VariableCandidate` payload rows for a list of stars.

    Shared between the raw (pre-merge) per-session candidates and the
    cross-session long-term candidates -- both are formatted identically.

    Returns
    -------
    candidates : `list` [`VariableCandidate`]
        One entry per star, in the same order given.
    """
    return [
        VariableCandidate(
            id=state.star_id,
            meanFlux=state.mean_flux,
            coefficientOfVariation=state.coefficient_of_variation,
            excessScatter=state.excess_scatter,
            reducedChiSquare=state.reduced_chi_square,
            stetsonJ=state.stetson_j,
            variabilityScore=state.variability_score,
            falseAlarmProbability=state.p_value,
            falseDiscoveryQValue=state.q_value,
            ra=float(state.ra_deg) if math.isfinite(state.ra_deg) else 0.0,
            dec=float(state.dec_deg) if math.isfinite(state.dec_deg) else 0.0,
        )
        for state in states
    ]


def _noise_model_inputs(states: list[StarRunState]) -> tuple[list[float], list[float]]:
    """Collect the brightness and scatter that the noise model is fitted to.

    Each session stores them on its stars when it flags variables, so the run's
    curve is fitted from those stored values, not from the merged light
    curves.

    Parameters
    ----------
    states : `list` [`StarRunState`]
        The run's stars.

    Returns
    -------
    inputs : `tuple` [`list` [`float`], `list` [`float`]]
        The instrumental magnitudes and the scatters, in magnitudes, of the
        stars that have both.
    """
    pairs = [
        (state.instrumental_mag, state.rms_mag)
        for state in states
        if state.instrumental_mag is not None and state.rms_mag
    ]
    return [pair[0] for pair in pairs], [pair[1] for pair in pairs]


def _noise_curve_points(model: NoiseModel | None) -> list[NoiseModelPoint]:
    """Turn a noise model into the small list recorded on the run.

    Parameters
    ----------
    model : `NoiseModel` or `None`
        The run's noise model.

    Returns
    -------
    points : `list` [`NoiseModelPoint`]
        One point per bin, brightest first. Empty without a model.
    """
    if model is None:
        return []
    return [
        NoiseModelPoint(instrumentalMag=magnitude, rmsMag=rms, starCount=count)
        for magnitude, rms, count in zip(model.magnitudes, model.rms_mag, model.star_counts, strict=True)
    ]


def _typical_noise_mag(model: NoiseModel | None, states: list[StarRunState]) -> float | None:
    """Give the scatter the noise model expects of a typical star.

    Parameters
    ----------
    model : `NoiseModel` or `None`
        The run's noise model.
    states : `list` [`StarRunState`]
        The run's stars.

    Returns
    -------
    rms_mag : `float` or `None`
        The model's scatter at the median instrumental magnitude of the
        stars, in magnitudes. `None` without a model.
    """
    magnitudes = _noise_model_inputs(states)[0]
    if model is None or not magnitudes:
        return None
    return model.expected_rms_mag(float(statistics.median(magnitudes)))


def _run_time_basis(states: list[StarRunState]) -> str | None:
    """Name the time scale of a run's light curves, for the timestamp gate.

    The run's basis is the least exact one any light curve has. A star with
    no BJD_TDB times counts as the UTC-start basis, so one such star is
    enough to make the whole run read UTC start. Stars with no light-curve
    points are ignored.

    Parameters
    ----------
    states : `list` [`StarRunState`]
        The run's stars.

    Returns
    -------
    basis : `str` or `None`
        One of the `observation_times` time-basis sentences, or `None` when
        no star has any point.
    """
    bases = {
        (
            state.time_basis
            if state.time_basis and bool(np.isfinite(state.curve.time_bjd).all())
            else TIME_BASIS_UTC_START
        )
        for state in states
        if len(state.curve)
    }
    for basis in (TIME_BASIS_UTC_START, TIME_BASIS_BJD_TDB_GEOCENTRIC, TIME_BASIS_BJD_TDB):
        if basis in bases:
            return basis
    return next(iter(bases), None)


def _empty_photometry_result(no_work_reason: str) -> Result:
    """Build the `has_work=False` `Result` for photometry's give-up case.

    Structured exactly like a real run that happened to process zero
    sessions and find zero stars, so `run` can be skipped while
    `validate_output`/`to_result_dict` still produce a normal (empty)
    summary and result dict, with `no_work_reason` surfaced as a failed gate
    rather than a one-off status/message pair.

    Parameters
    ----------
    no_work_reason : `str`
        Why there was nothing to do; recorded as a failed gate on the
        quality summary `validate_output` builds from this `Result`.

    Returns
    -------
    result : `Result`
        `has_work=False`, with every key `run` would otherwise have
        populated in `payload` set to its zero/empty value.
    """
    from astrometricslib.pipelines.shared.star_recording import StarIdentificationBreakdown

    return Result(
        has_work=False,
        payload={
            "star_id_breakdown": StarIdentificationBreakdown(
                catalog_matched=0, position_only=0, unresolved=0
            ),
            "stored_star_count": 0,
            "states": [],
            "photometry_sessions": [],
            "all_rejected_files": [],
            "unreadable_date_obs_frames": [],
            "frames_without_solution": [],
            "all_frame_ensemble_composition": [],
            "all_comparison_sets": [],
            "all_centroid_shift_summaries": [],
            "all_session_zero_points": [],
            "all_session_noise_inputs": [],
            "all_session_scintillation": [],
            "session_empty_reasons": [],
            "sessions_missing_wcs": [],
            "cross_session_match_count": 0,
            "long_term_candidate_count": 0,
            "simbad_named_star_count": 0,
            "sessions_with_reused_header_wcs": [],
            "sessions_with_replaced_header_wcs": [],
            "frames_processed": 0,
            "candidates_formatted": [],
            "long_term_candidates_formatted": [],
            "image_paths": [],
            "photometry_frames_without_timestamp": [],
            "no_work_reason": no_work_reason,
        },
    )


class PhotometryPipelineAdapter(AnalysisPipeline):
    """Adapts per-session `VariabilityAnalyzer` runs to `AnalysisPipeline`."""

    @property
    def pipeline_name(self) -> str:
        """See `AnalysisPipeline.pipeline_name`.

        Returns
        -------
        pipeline_name : `str`
            Always ``"photometry"``.
        """
        return "photometry"

    def process_input(self, request: PipelineRequest) -> Result:
        """Check there are frames to use and sessions to assign them to.

        Photometry is the one pipeline with a real "nothing to do" case:
        a filter that matches nothing, or frames with no usable capture
        timestamp to build a session from. Either produces an empty,
        `has_work=False` `Result` instead of running -- `validate_output`
        and `to_result_dict` still run on it, same as a real run's
        `Result`, so the target still gets a real (empty) quality
        summary and the reason still surfaces, as a failed gate rather than a
        one-off status/message pair.

        Returns
        -------
        result : `Result`
            `has_work=False` for either "nothing to do" case; otherwise
            `has_work=True` with the filtered frames and derived
            sessions carried in `payload`, so `run` does not have to
            redo this work.
        """
        from astrometricslib.pipelines.shared.frame_grouping import frame_is_spectral
        from astrometricslib.pipelines.shared.target_sessions import derive_target_sessions

        target = request.target
        filter_type = request.filter_type

        image_paths = []
        photometry_frames = []
        target_frames = request.frames if request.frames is not None else target.frames
        for frame in target_frames:
            if not frame.path:
                continue
            # A dispersed (grating) frame has no normal point-source PSF,
            # so aperture photometry on it measures something other than
            # a star's brightness -- mixing one into an ensemble with
            # ordinary imaging frames corrupts that frame's (and its
            # ensemble members') normalization. Frames captured through
            # this filter belong to the spectroscopy pipeline instead.
            if frame_is_spectral(frame):
                continue
            if not filter_type:
                image_paths.append(frame.path)
                photometry_frames.append(frame)
            elif frame.filter and (
                frame.filter.name == filter_type.upper()
                or (
                    filter_type.upper() in ["L", "LUMINANCE"]
                    and (
                        frame.filter.name in ["L", "LUMINANCE", "NONE", "UNKNOWN"]
                        or getattr(frame.filter, "value", "").upper() in ["L", "LUMINANCE", "NONE", "UNKNOWN"]
                    )
                )
            ):
                image_paths.append(frame.path)
                photometry_frames.append(frame)

        if not image_paths:
            return _empty_photometry_result(f"No frames found for filter: {filter_type}")

        # The run reads the astrometry result of one stack: its star list and
        # its registration. Without a current one nothing is measured (the
        # stage runner skips the stage first, with the same reason).
        stack_path = request.options.get("analyzed_stack") or newest_stack_path(target, spectral=False)
        stack_entry = stack_entry_for_path(target, stack_path) if stack_path else None
        detections = None if stack_entry is None else stack_entry.detections
        if detections is None or len(detections) == 0:
            return _empty_photometry_result(
                "needs astrometry on the current stack: the stack's detected stars are missing"
            )
        stack_header = read_header(stack_path)
        orientation = read_stack_orientation(stack_path, stack_header)
        if orientation is None:
            return _empty_photometry_result("needs astrometry on the current stack: the stack has no sky map")

        # Photometry tracks stars via pixel-position re-centroiding
        # against a single reference frame per analysis run; that only
        # holds within one observing session (consistent framing and
        # rotation). A target's frames can span many separately
        # registered sessions, so each session gets its own
        # VariabilityAnalyzer run rather than one run spanning the
        # target's entire frame history (which corrupts tracking for
        # most stars once sessions mix).
        photometry_frames_with_timestamp = [f for f in photometry_frames if f.timestamp is not None]
        photometry_frames_without_timestamp = [f for f in photometry_frames if f.timestamp is None]
        # What this run replaces the light-curve points of: every frame it was
        # given, the set-aside ones too.
        run_frame_paths = [f.path for f in photometry_frames]
        # Leave out the frames the stack's own set-aside check already moved
        # into an `_excluded` folder (stacking's frame quality is the source
        # of truth; no frame is measured again here), before any session or
        # comparison star is chosen. Each is logged as a job warning.
        # `run` has not started, so the warnings are collected here and
        # `validate_output` adds them to the run's own.
        with collect_logged_warnings() as skip_collector:
            photometry_frames_with_timestamp, set_aside_skipped_frames = skip_set_aside_frames(
                target.id, photometry_frames_with_timestamp, get_configuration().get_frames_path()
            )
        input_logged_warnings = skip_collector.warnings()
        if set_aside_skipped_frames:
            skipped_paths = {frame.path for frame, _reason in set_aside_skipped_frames}
            image_paths = [path for path in image_paths if path not in skipped_paths]
        photometry_sessions = derive_target_sessions(target.id, photometry_frames_with_timestamp)

        if not photometry_sessions:
            if set_aside_skipped_frames:
                no_work_reason = (
                    f"Every frame with a capture timestamp ({len(set_aside_skipped_frames)}) is set aside "
                    f"by the stack's cloud and target alignment check, so none is measured, for filter: "
                    f"{filter_type}"
                )
            else:
                no_work_reason = (
                    f"No frames with a usable capture timestamp to assign a session for filter: {filter_type}"
                )
            empty_result = _empty_photometry_result(no_work_reason)
            empty_result.payload["set_aside_skipped_frames"] = set_aside_skipped_frames
            empty_result.payload["input_logged_warnings"] = input_logged_warnings
            return empty_result

        return Result(
            payload={
                "image_paths": image_paths,
                "photometry_frames_without_timestamp": photometry_frames_without_timestamp,
                "set_aside_skipped_frames": set_aside_skipped_frames,
                "run_frame_paths": run_frame_paths,
                "input_logged_warnings": input_logged_warnings,
                "photometry_sessions": photometry_sessions,
                "stack_path": stack_path,
                "detections": detections,
                "stack_shape": (int(stack_header["NAXIS1"]), int(stack_header["NAXIS2"])),
                "gaia_depth": float(
                    predict_gaia_depth_from_header(stack_header, get_configuration()).query_depth
                ),
                "orientation": orientation,
            },
        )

    def run(self, request: PipelineRequest, result: Result) -> Result:
        """Run the sessions and keep every warning the run logged.

        The warnings are gathered by `collect_logged_warnings` while
        `_run_sessions` works and are put in the payload as
        ``logged_warnings``, so `validate_output` can store them in a notice
        row that `Jobs.query(detail="warnings")` lists.

        Returns
        -------
        result : `Result`
            What `_run_sessions` returned, with ``logged_warnings`` and
            ``dropped_logged_warning_count`` added to the payload.
        """
        with collect_logged_warnings() as collector:
            run_result = self._run_sessions(request, result)
        run_result.payload["logged_warnings"] = collector.warnings()
        run_result.payload["dropped_logged_warning_count"] = collector.dropped_count
        return run_result

    def _run_sessions(self, request: PipelineRequest, result: Result) -> Result:
        """Measure every session's frames, then analyze and merge the sessions.

        All the frames of all sessions go through one pool of workers
        (`measure_sessions`). Each session then has its light curves divided by
        its comparison stars. A session whose light curves could not be
        divided by comparison stars keeps raw flux. Its variable-star
        candidates are dropped, and when another session was normalized its
        light curves are left out of the cross-session merge, so raw and
        normalized flux are never mixed in one light curve. Each such session
        is listed in the payload as ``sessions_without_comparison_stars``.

        Every star is measured, but only the stars whose light curve reaches
        `MINIMUM_LIGHT_CURVE_SIGNAL_TO_NOISE` in at least one exposure group
        are saved. The saved stars replace the target's earlier light curves.

        Returns
        -------
        result : `Result`
            `stellar_objects` is the stars that were saved (the approved
            records). The payload's ``states`` holds every measured star, and
            ``stored_star_count`` says how many of them were saved.
            `candidates` is the raw (pre-merge) list of stars flagged as
            variable in their own session. Everything `validate_output` and
            `to_result_dict` need is in `payload`.

        Raises
        ------
        RunAbandonedError
            If the job was cancelled during the period searches.
        """
        target = request.target
        catalog_access = request.catalog_access
        options = request.options
        photometry_sessions = result.payload["photometry_sessions"]
        image_paths = result.payload["image_paths"]
        photometry_frames_without_timestamp = result.payload["photometry_frames_without_timestamp"]

        all_candidates = []
        all_rejected_files = []
        # Frames whose DATE-OBS header was missing or unreadable, with the
        # reason (`ExcludedFrame`). Reported through `capture_timestamps`.
        all_unreadable_date_obs_frames = []
        # Frames with no sky map to place the stars through, with the reason
        # (`ExcludedFrame`). A frame the stack's registration and the star
        # match could not map is left out of its session.
        all_frames_without_solution: list[Any] = []
        all_frame_ensemble_composition = []
        # One comparison-set record per session that had stars to normalize
        # (see `ComparisonSetResult`), for the `comparison_ensemble` gate.
        all_comparison_sets = []
        # One per-star centroid offset summary per session with more than
        # one frame (see `CentroidShiftSummary`), for the
        # `registration_corner_displacement` gate.
        all_centroid_shift_summaries = []
        # One catalog zero point record per session that has frames (see
        # `SessionZeroPoints`), stored as measurements next to the summary.
        all_session_zero_points = []
        # What each session's saved flux errors say about its own noise, for
        # the noise model stored next to the summary (see
        # `SessionNoiseInputs`).
        all_session_noise_inputs = []
        # What scintillation term each session's flux errors carry (see
        # `SessionScintillationRecord`).
        all_session_scintillation = []
        session_empty_reasons = []
        # Sessions whose light curves kept raw flux (see
        # `SessionWithoutComparisonStars`), as (session id, reason, number
        # of candidates dropped).
        unnormalized_sessions: list[tuple[str, str, int]] = []
        # Only session-prefix ids when there's more than one session,
        # so the common single-session target keeps today's plain
        # Star_N ids and doesn't churn its stellar_catalog rows.
        # Cross-session star matching (below) is likewise skipped
        # entirely for a single session -- there is nothing to
        # cross-match a lone session against.
        id_prefix_enabled = len(photometry_sessions) > 1

        stack_path = result.payload["stack_path"]
        detections = result.payload["detections"]
        stack_shape = result.payload["stack_shape"]
        gaia_depth = result.payload["gaia_depth"]
        orientation = result.payload["orientation"]
        max_workers = options.get("max_workers")
        if max_workers is None:
            max_workers = configured_worker_count()

        session_apertures = []
        for session in photometry_sessions:
            # The scintillation term needs this session's aperture, taken
            # from the optic its frames name.
            session_paths = set(session.frame_paths)
            aperture_mm, aperture_reason = aperture_diameter_mm(
                [frame for frame in target.frames if frame.path in session_paths], get_configuration()
            )
            session_apertures.append((aperture_mm, aperture_reason or None))
        # One star list and one sky map per frame for the whole run, and one
        # pool of workers for all the sessions' frames.
        analyzers, star_list = measure_run(
            photometry_sessions,
            target=target,
            stack_path=stack_path,
            detections=detections,
            stack_shape=stack_shape,
            gaia_depth=gaia_depth,
            orientation=orientation,
            id_prefix_enabled=id_prefix_enabled,
            apertures=session_apertures,
            max_workers=max_workers,
            catalog_access=catalog_access,
        )

        session_wcs_map: dict[str, Any] = {}
        sessions_with_reused_header_wcs: list[str] = []
        # Sessions whose sky map does not put the circles on the stars (see
        # `reference_map_problem`), with the reason. Their stars are not saved.
        sessions_with_wrong_plate_solution: dict[str, str] = {}
        per_session_results = []
        for session, analyzer in zip(photometry_sessions, analyzers, strict=True):
            session_candidates = analyze_session(analyzer)
            if analyzer.reference_wcs is not None:
                # Every session's sky map comes from the stack's solution.
                session_wcs_map[session.id] = analyzer.reference_wcs
                sessions_with_reused_header_wcs.append(session.id)
            if analyzer.reference_map_problem is not None:
                # A wrong map would give light curves to the wrong stars.
                sessions_with_wrong_plate_solution[session.id] = analyzer.reference_map_problem
                logger.warning(
                    "[%s] The sky map of session %s (reference frame %s) looks wrong: %s. "
                    "Its stars are not saved.",
                    target.id,
                    session.id,
                    analyzer.frame_paths_in_order[0]
                    if analyzer.frame_paths_in_order
                    else session.frame_paths[0],
                    analyzer.reference_map_problem,
                    extra=SESSION_NOTICE_LOG_EXTRA,
                )
            if not analyzer.states:
                if analyzer.frames_without_usable_date_obs:
                    session_empty_reasons.append(
                        f"session {session.id}: reference frame has no usable DATE-OBS, 0 stars processed"
                    )
                elif getattr(analyzer, "frames_without_solution", None):
                    session_empty_reasons.append(
                        f"session {session.id}: the reference frame has no sky map, 0 stars processed"
                    )
                else:
                    session_empty_reasons.append(
                        f"session {session.id}: no star of the run's list was measurable on the reference "
                        "frame, 0 stars processed"
                    )
            failure_reason = getattr(analyzer, "normalization_failure_reason", None)
            if analyzer.states and failure_reason is not None:
                # Candidates found in raw flux follow the sky, not the star.
                logger.warning(
                    "[%s] Session %s has no comparison stars (%s); its %s variable candidate(s) are dropped.",
                    target.id,
                    session.id,
                    failure_reason,
                    len(session_candidates),
                    extra=SESSION_NOTICE_LOG_EXTRA,
                )
                unnormalized_sessions.append((session.id, failure_reason, len(session_candidates)))
                session_candidates = []
            per_session_results.append((analyzer, session_candidates))
            all_candidates.extend(session_candidates)
            all_rejected_files.extend(analyzer.rejected_files)
            all_unreadable_date_obs_frames.extend(analyzer.frames_without_usable_date_obs)
            all_frames_without_solution.extend(getattr(analyzer, "frames_without_solution", []))
            all_frame_ensemble_composition.extend(analyzer.frame_ensemble_composition)
            if analyzer.comparison_set is not None:
                all_comparison_sets.append(analyzer.comparison_set)
            centroid_shift_summary = analyzer.centroid_shift_summary()
            if centroid_shift_summary is not None:
                all_centroid_shift_summaries.append(centroid_shift_summary)
            if analyzer.session_zero_points is not None:
                all_session_zero_points.append(replace(analyzer.session_zero_points, session_id=session.id))
            if analyzer.scintillation is not None:
                all_session_scintillation.append(
                    analyzer.scintillation.model_copy(update={"session_id": session.id})
                )
            try:
                all_session_noise_inputs.append(
                    SessionNoiseInputs.from_analyzer_results(
                        session.id,
                        analyzer.states,
                        analyzer.frame_table.start_utc,
                        analyzer.frame_exposure_s,
                        analyzer.detector_noise,
                        analyzer.scintillation_fraction_by_frame,
                    )
                )
            except (AstrometricsError, AttributeError, *DATA_ERRORS):
                # A session's noise inputs are context only; a failure here
                # (an analyzer that lacks a field, as well as unusable data)
                # is logged and never fails the run.
                logger.warning(
                    "[%s] The noise inputs of session %s could not be gathered.",
                    target.id,
                    session.id,
                    exc_info=True,
                )

        # Captured before cross-session merging/re-flagging below so
        # each candidate reflects its own session's local adaptive
        # cutoff -- VariableCandidate copies plain float values, so
        # later mutating the underlying StellarObjects (merging light
        # curves, adding the between-session amplitude fields) cannot
        # retroactively change an already-built VariableCandidate.
        candidates_formatted = _format_variable_candidates(all_candidates)
        run_catalog = {
            state.star_id: state.catalog for analyzer, _ in per_session_results for state in analyzer.states
        }
        label_known_variability(candidates_formatted, catalog_access, run_catalog)
        # The sessions' points name their frames by a row of the run's own
        # frame table from here on.
        run_frames = join_session_frames([analyzer for analyzer, _ in per_session_results])

        sessions_missing_wcs: list[str] = []
        compared_across_nights = False
        not_compared_ids: set[str] = set()
        session_tie_records: list[Any] = []
        cross_session_match_count = 0
        long_term_candidates = []
        long_term_floor_mag: float | None = None

        unnormalized_ids = {session_id for session_id, _, _ in unnormalized_sessions}
        # Leave the raw-flux sessions out of the merge whenever a session was
        # normalized. When none was, every session is raw and they are merged
        # as before, but no change between sessions is searched for.
        exclude_unnormalized = bool(unnormalized_ids) and any(
            session.id not in unnormalized_ids for session in photometry_sessions
        )
        sessions_without_comparison_stars = [
            SessionWithoutComparisonStars(
                session_id=session_id,
                reason=reason,
                excluded_from_merge=id_prefix_enabled and exclude_unnormalized,
                dropped_candidate_count=dropped,
            )
            for session_id, reason, dropped in unnormalized_sessions
        ]
        if id_prefix_enabled:
            merged_pairs = [
                (session, session_result)
                for session, session_result in zip(photometry_sessions, per_session_results, strict=True)
                if not (exclude_unnormalized and session.id in unnormalized_ids)
            ]
            # Leave out a session with a wrong sky map, unless every
            # session has one; nothing is saved then (see below).
            well_solved_pairs = [
                (session, session_result)
                for session, session_result in merged_pairs
                if session.id not in sessions_with_wrong_plate_solution
            ]
            if well_solved_pairs:
                merged_pairs = well_solved_pairs
            if exclude_unnormalized:
                logger.warning(
                    "[%s] Left %s session(s) without comparison stars out of the merged light curves: %s.",
                    target.id,
                    len(unnormalized_ids),
                    ", ".join(sorted(unnormalized_ids)),
                    extra=SESSION_NOTICE_LOG_EXTRA,
                )
            all_states, sessions_missing_wcs, cross_session_match_count = _match_and_merge_across_sessions(
                [session for session, _ in merged_pairs],
                [session_result for _, session_result in merged_pairs],
                target,
                session_wcs_map=session_wcs_map,
                session_tie_records=session_tie_records,
                tie_star_ids_by_session=[
                    {
                        star_id
                        for star_id, signal_to_noise in session_result[0].light_curve_signal_to_noise.items()
                        if signal_to_noise >= float(resolve(MINIMUM_LIGHT_CURVE_SIGNAL_TO_NOISE).value)
                    }
                    for _, session_result in merged_pairs
                ],
            )
            if cross_session_match_count > 0 and not (unnormalized_ids and not exclude_unnormalized):
                from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
                    identify_long_term_variable_candidates,
                    long_term_amplitude_floor_mag,
                )

                not_compared_ids = set().union(
                    *(session_result[0].not_recentered_star_ids for _, session_result in merged_pairs)
                )
                compared_across_nights = True
                long_term_floor_mag = long_term_amplitude_floor_mag([
                    record.spread for record in session_tie_records
                ])
                long_term_candidates = identify_long_term_variable_candidates(
                    all_states,
                    minimum_amplitude_mag=long_term_floor_mag,
                    not_compared_star_ids=not_compared_ids,
                )
        else:
            all_states = per_session_results[0][0].states

        long_term_candidates_formatted = _format_variable_candidates(long_term_candidates)
        label_known_variability(long_term_candidates_formatted, catalog_access, run_catalog)

        # The stars worth saving: those whose light curve reaches the floor in
        # at least one exposure group of one session.
        floor = float(resolve(MINIMUM_LIGHT_CURVE_SIGNAL_TO_NOISE).value)
        stored_ids = {
            star_id
            for analyzer, _candidates in per_session_results
            for star_id, signal_to_noise in analyzer.light_curve_signal_to_noise.items()
            if signal_to_noise >= floor
        }
        states_to_store = [state for state in all_states if state.star_id in stored_ids]
        if compared_across_nights:
            left_out_count = sum(
                1
                for state in states_to_store
                if state.star_id in not_compared_ids and len(state.sessions) >= 2
            )
            if left_out_count:
                # One line per run; the collector lists it in the job.
                logger.warning(
                    "[%s] Left %s of the stored stars out of the between-night search: the run could not "
                    "re-center them on their own centroid (their centroid lies past the shift limit, as a "
                    "close pair's does), so their level follows each night's seeing and cannot be compared "
                    "between nights.",
                    target.id,
                    left_out_count,
                )
        logger.info(
            "[%s] Measured %s stars; %s reach a light-curve signal-to-noise of %.0f and are saved.",
            target.id,
            len(all_states),
            len(states_to_store),
            floor,
        )

        every_solution_wrong = bool(photometry_sessions) and all(
            session.id in sessions_with_wrong_plate_solution for session in photometry_sessions
        )
        job_id = request.options.get("job_id")
        stamp_job_on_frames(run_frames, job_id)
        light_curve_meta = next(
            (analyzer.light_curve_meta for analyzer, _ in per_session_results if analyzer.light_curve_meta),
            {},
        )
        # The variability of a star is measured on each setup and filter
        # alone. A session already is one setup, so this is redone only when
        # the run has several setups or merged a star across sessions (the
        # merged star's indices then describe one session).
        setups_in_run = set(zip(run_frames.configuration_id, run_frames.filter, strict=True))
        if len(setups_in_run) > 1 or cross_session_match_count > 0:
            assess_each_setup(
                all_states,
                run_frames,
                long_term_floor_mag=long_term_floor_mag,
                not_compared_star_ids=not_compared_ids,
            )
        # The arrays become the approved records here, for the stars that are
        # saved. The light-curve rows are written from the arrays after the
        # stars are saved, so no table is built per star for the save.
        stars_with_state = states_with_points(states_to_store)
        stored_objects = build_stars_to_store(
            states_to_store,
            frames=run_frames,
            meta=light_curve_meta,
            star_list=star_list,
            job_id=job_id or "",
            target_id=target.id,
            q_family=max((analyzer.variability_family_size for analyzer, _ in per_session_results), default=0)
            or None,
            with_light_curve=False,
        )
        state_of_star = {
            id(star): state for star, state in zip(stored_objects, stars_with_state, strict=True)
        }
        saved_states: list[StarRunState] = []
        # Why a new run could give more than this one, when it could.
        rerun_reason = (
            "a Gaia star tile under the frames was missing" if star_list.missing_gaia_tile_count else None
        )
        if every_solution_wrong:
            # No session has a sky map to trust, so no star is saved.
            _, star_id_breakdown = drop_unresolved_stars(
                stored_objects, target_id=target.id, pipeline_name="photometry"
            )
            stored_objects = []
        else:
            stored_objects, star_id_breakdown = record_pipeline_stars(
                stored_objects,
                catalog_access=catalog_access,
                target_id=target.id,
                merge_function=merge_photometry_stellar_object,
                pipeline_name="photometry",
            )
            written_stars = [star for star in stored_objects if id(star) in state_of_star]
            save_light_curve_rows(
                written_stars,
                [state_of_star[id(star)] for star in written_stars],
                catalog_access=catalog_access,
                frames=run_frames,
                meta=light_curve_meta,
                target_id=target.id,
            )
            # A rerun replaces what it measured: stars that were not saved
            # again, or fell below the floor, lose their points of these
            # frames. Points of other cameras, optics and filters stay.
            clear_stale_light_curves(
                catalog_access,
                target.id,
                {star.id for star in stored_objects},
                result.payload["run_frame_paths"],
            )
            saved_ids = {star.id for star in stored_objects}
            saved_states = [state for state in states_to_store if state.star_id in saved_ids]

            # The light curves are saved now. Search the target's own star
            # and its brightest stars for repeating patterns, in a step of
            # its own so that a failure here can never cost a photometry
            # result.
            try:
                search_periods_and_save(saved_states, target, catalog_access, run_frames)
            except RunAbandonedError:
                raise
            except (AstrometricsError, sqlite3.Error, *DATA_ERRORS) as search_error:
                logger.warning("[%s] Period search step failed: %s", target.id, search_error)
                rerun_reason = "the period search failed"

        # Why each star of the target in the stack's field has no light curve.
        # A report only: it changes no measurement, and one line per cause
        # goes to the job log.
        missing_star_reasons = collect_missing_star_reasons(
            target_id=target.id,
            catalog_access=catalog_access,
            stack_path=stack_path,
            stack_shape=stack_shape,
            detections=detections,
            star_list=star_list,
            analyzers=[analyzer for analyzer, _ in per_session_results],
            all_states=all_states,
            stored_ids={star.id for star in stored_objects},
            signal_to_noise_floor=floor,
            every_solution_wrong=every_solution_wrong,
        )
        for code, count in count_by_code(missing_star_reasons).items():
            logger.info("[%s] %s star(s) of the field have no light curve: %s.", target.id, count, code)

        frames_processed = (
            sum(len(session.frame_paths) for session in photometry_sessions)
            - len(all_rejected_files)
            - len(all_unreadable_date_obs_frames)
            - len(all_frames_without_solution)
        )

        return Result(
            stellar_objects=stored_objects,
            candidates=all_candidates,
            payload={
                "states": all_states,
                "missing_star_reasons": missing_star_reasons,
                "frames": run_frames,
                "star_id_breakdown": star_id_breakdown,
                "stored_star_count": len(stored_objects),
                "photometry_sessions": photometry_sessions,
                "all_rejected_files": all_rejected_files,
                "unreadable_date_obs_frames": all_unreadable_date_obs_frames,
                "frames_without_solution": all_frames_without_solution,
                "all_frame_ensemble_composition": all_frame_ensemble_composition,
                "all_comparison_sets": all_comparison_sets,
                "all_centroid_shift_summaries": all_centroid_shift_summaries,
                "all_session_zero_points": all_session_zero_points,
                "all_session_noise_inputs": all_session_noise_inputs,
                "all_session_scintillation": all_session_scintillation,
                "session_empty_reasons": session_empty_reasons,
                "sessions_without_comparison_stars": sessions_without_comparison_stars,
                "sessions_missing_wcs": sessions_missing_wcs,
                "session_ties": session_tie_records,
                "cross_session_match_count": cross_session_match_count,
                "long_term_candidate_count": len(long_term_candidates),
                "simbad_named_star_count": star_list.simbad_named_count,
                "sessions_with_reused_header_wcs": sessions_with_reused_header_wcs,
                "sessions_with_replaced_header_wcs": [],
                "frames_processed": frames_processed,
                "rerun_reason": rerun_reason,
                "candidates_formatted": candidates_formatted,
                "long_term_candidates_formatted": long_term_candidates_formatted,
                "image_paths": image_paths,
                "photometry_frames_without_timestamp": photometry_frames_without_timestamp,
                "set_aside_skipped_frames": result.payload.get("set_aside_skipped_frames", []),
                "input_logged_warnings": result.payload.get("input_logged_warnings", []),
            },
        )

    def validate_output(self, request: PipelineRequest, result: Result) -> Any:
        """Build the quality summary and every flag this run's data earns.

        Returns
        -------
        summary : `PhotometryQualitySummary`
            Flagged for a high global-outlier rejection rate, frames
            excluded for a missing timestamp or an unreadable `DATE-OBS`,
            a session with zero stars
            detected, a session that could not be plate-solved for
            cross-session matching, or (when `process_input` found
            nothing to do) the reason why -- any, all, or none of these.
        """
        from astrometricslib.models.quality.quality_summary import (
            ExcludedFrame,
            PhotometryPipelineQualityMetrics,
            PhotometryQualitySummary,
        )
        from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
            median_flux_error_mag,
            median_light_curve_scatter_mag,
        )
        from astrometricslib.pipelines.shared.target_sessions import build_target_session_breakdown

        target = request.target
        payload = result.payload
        photometry_sessions = payload["photometry_sessions"]
        all_rejected_files = payload["all_rejected_files"]
        photometry_frames_without_timestamp = payload["photometry_frames_without_timestamp"]
        unreadable_date_obs_frames = payload.get("unreadable_date_obs_frames", [])
        frames_without_solution = payload.get("frames_without_solution", [])
        star_id_breakdown = payload["star_id_breakdown"]
        sessions_missing_wcs = payload["sessions_missing_wcs"]
        session_empty_reasons = payload["session_empty_reasons"]
        frames_processed = payload["frames_processed"]

        rejected_paths = (
            set(all_rejected_files)
            | {frame.path for frame in unreadable_date_obs_frames}
            | {frame.path for frame in frames_without_solution}
        )
        photometry_session_breakdown = build_target_session_breakdown(photometry_sessions, rejected_paths)

        rejected_frames = [
            ExcludedFrame(path=path, reason="global frame outlier (ensemble median MAD-clipped)")
            for path in all_rejected_files
        ] + [
            ExcludedFrame(
                path=frame.path,
                reason="no capture timestamp available; cannot be assigned to a session",
            )
            for frame in photometry_frames_without_timestamp
        ]
        rejected_frames += [
            ExcludedFrame(path=frame.path, reason=frame.reason) for frame in unreadable_date_obs_frames
        ]
        rejected_frames += [
            ExcludedFrame(path=frame.path, reason=frame.reason) for frame in frames_without_solution
        ]
        rejected_frames += [
            ExcludedFrame(
                path=frame.path,
                reason=f"skipped, set aside by the stack's cloud and target alignment check: {reason}",
            )
            for frame, reason in payload.get("set_aside_skipped_frames", [])
        ]
        rejected_frames += [
            ExcludedFrame(path=frame.path, reason=reason)
            for frame, reason in request.options.get("frames_left_out", [])
        ]

        states = payload["states"]
        noise_model = fit_noise_model(*_noise_model_inputs(states))
        summary = PhotometryQualitySummary(
            target_id=target.id,
            target_session_ids=[session.id for session in photometry_sessions],
            target_session_breakdown=photometry_session_breakdown,
            photometry_metrics=PhotometryPipelineQualityMetrics(
                # Every star the run measured is found; only the ones that
                # reach the signal-to-noise floor are processed (saved).
                stars_processed=payload["stored_star_count"],
                stars_found=len(states),
                frames_processed=frames_processed,
                rejected_frames=rejected_frames,
                frame_ensemble_composition=payload["all_frame_ensemble_composition"],
                variable_candidate_count=len(result.candidates),
                cross_session_match_count=payload["cross_session_match_count"],
                sessions_missing_wcs=sessions_missing_wcs,
                session_ties=list(payload.get("session_ties", [])),
                session_scintillation=list(payload.get("all_session_scintillation", [])),
                long_term_variable_candidate_count=payload["long_term_candidate_count"],
                simbad_named_star_count=payload["simbad_named_star_count"],
                sessions_with_reused_header_wcs=payload["sessions_with_reused_header_wcs"],
                sessions_with_replaced_header_wcs=payload["sessions_with_replaced_header_wcs"],
                catalog_matched_star_count=star_id_breakdown.catalog_matched,
                position_only_star_count=star_id_breakdown.position_only,
                unresolved_star_count=star_id_breakdown.unresolved,
                light_curve_scatter_rms_mag=median_light_curve_scatter_mag(states),
                noise_model_curve=_noise_curve_points(noise_model),
            ),
        )
        # The rejected frames are recorded in the metrics either way;
        # this only decides whether the count is worth a human's
        # attention, which routine clipping is not.
        frames_contributed_total = sum(
            contribution.frames_contributed for contribution in photometry_session_breakdown
        )
        known_variable_scores, unlisted_scores = split_scores_by_catalog_status(
            states, request.catalog_access
        )

        cutoffs = [state.output_quality.adaptive_cutoff for state in states if state.output_quality]
        frames_without_timestamp_total = len(photometry_frames_without_timestamp) + len(
            unreadable_date_obs_frames
        )
        comparison_sets = payload.get("all_comparison_sets", [])
        registration_drifts_px = [
            state.input_quality.max_registration_drift_px if state.input_quality else None for state in states
        ]
        centroid_shift_summaries = payload.get("all_centroid_shift_summaries", [])
        stars_with_scatter = sum(1 for state in states if state.coefficient_of_variation is not None)
        noise_model_star_count = len(_noise_model_inputs(states)[0])
        saturated_points_removed = sum(state.saturated_removed for state in states)
        stars_with_saturated_points = sum(1 for state in states if state.saturated_removed > 0)
        flux_error_mag = median_flux_error_mag(states)
        errors_assume_unit_gain = any(state.errors_assume_unit_gain for state in states)
        gates = photometry_run_gates(
            frames_contributed=frames_contributed_total,
            rejected_frame_count=len(all_rejected_files),
            frames_without_timestamp=frames_without_timestamp_total,
            timestamp_exclusion_reasons=[
                f"{os.path.basename(frame.path)}: {frame.reason}" for frame in unreadable_date_obs_frames
            ],
            session_count=len(photometry_sessions),
            session_empty_reasons=session_empty_reasons,
            sessions_missing_wcs=sessions_missing_wcs,
            no_work_reason=payload.get("no_work_reason"),
            comparison_sets=comparison_sets,
            registration_drifts_px=registration_drifts_px,
            centroid_shift_summaries=centroid_shift_summaries,
            stars_with_scatter=stars_with_scatter,
            known_variable_scores=known_variable_scores,
            unlisted_scores=unlisted_scores,
            cutoff_cv=float(statistics.median(cutoffs)) if cutoffs else None,
            noise_model_stars=noise_model_star_count,
            noise_floor_mag=_typical_noise_mag(noise_model, states),
            time_basis=_run_time_basis(states),
            median_flux_error_mag=flux_error_mag,
            errors_assume_unit_gain=errors_assume_unit_gain,
            errors_assume_zero_read_noise=any(state.errors_assume_zero_read_noise for state in states),
            target_crowding=target_crowding(states, target),
        )
        for gate in gates:
            summary.record_gate(gate)
        if payload.get("rerun_reason"):
            summary.resolved_parameters[RERUN_REASON_KEY] = payload["rerun_reason"]

        # The same counts, measurements and gates, stored as measurements
        # next to the summary. The context is None when the caller gave no
        # time; then nothing is stored (a warning says so). A storage failure
        # is logged inside and never fails the run.
        measurement_context = PipelineRunContext.from_options(
            target.id, self.pipeline_name, PHOTOMETRY_PIPELINE_VERSION, request.options
        )
        input_and_run_warnings = [
            *payload.get("input_logged_warnings", []),
            *payload.get("logged_warnings", []),
        ]
        if measurement_context is not None:
            record_photometry_quality(
                summary.photometry_metrics,
                gates,
                PhotometryRunInputs(
                    comparison_sets=comparison_sets,
                    registration_drifts_px=registration_drifts_px,
                    centroid_shift_summaries=centroid_shift_summaries,
                    stars_with_scatter=stars_with_scatter,
                    noise_model_star_count=noise_model_star_count,
                    saturated_points_removed=saturated_points_removed,
                    stars_with_saturated_points=stars_with_saturated_points,
                    median_flux_error_mag=flux_error_mag,
                    errors_assume_unit_gain=errors_assume_unit_gain,
                    session_zero_points=payload.get("all_session_zero_points", []),
                    sessions_without_comparison_stars=payload.get("sessions_without_comparison_stars", []),
                    session_ties=payload.get("session_ties", []),
                    session_scintillation=payload.get("all_session_scintillation", []),
                    logged_warnings=input_and_run_warnings,
                    dropped_logged_warning_count=payload.get("dropped_logged_warning_count", 0),
                    missing_star_reasons=payload.get("missing_star_reasons", []),
                ),
                measurement_context,
            )
            self._record_science_context_measurements(request, result, measurement_context)

        from astrometricslib.pipelines.shared.applied_camera_profile import (
            camera_name_for_paths,
            most_common_camera_name,
            record_camera_profile,
        )

        # The camera of the frames that were actually measured; the target's
        # frames are the fallback when the run measured none.
        record_camera_profile(
            summary,
            camera_name_for_paths(target.frames, payload.get("image_paths") or [])
            or most_common_camera_name(target.frames),
            measurement_context,
        )
        return summary

    def _record_science_context_measurements(
        self, request: PipelineRequest, result: Result, measurement_context: PipelineRunContext
    ) -> None:
        """Store the noise model, the alias peaks and the target amplitude.

        Each is stored in a step of its own, so a failure in one never drops
        another's rows or fails the run (each step logs its own failure).

        Parameters
        ----------
        request : `PipelineRequest`
            The run's request: the target and the catalog access.
        result : `Result`
            The run's result: the stars and the payload.
        measurement_context : `PipelineRunContext`
            The run's shared facts.
        """
        from astrometricslib.pipelines.shared.target_center_hint import resolve_target_center_hint

        target = request.target
        payload = result.payload
        run_paths = set(payload.get("image_paths") or [])
        record_noise_budget_quality(
            lambda: noise_budget_inputs(
                payload.get("all_session_noise_inputs", []),
                payload.get("all_session_zero_points", []),
                [frame for frame in target.frames if frame.path in run_paths],
                get_configuration(),
            ),
            measurement_context,
        )
        record_period_sensitivity_quality(payload["states"], measurement_context)
        center_ra, center_dec = resolve_target_center_hint(target)
        record_target_amplitude_quality(
            payload["states"], target, center_ra, center_dec, request.catalog_access, measurement_context
        )

    def to_result_dict(self, request: PipelineRequest, result: Result, summary: Any) -> dict[str, Any]:
        """Build the result dict photometry's callers expect back.

        Returns
        -------
        result_dict : `dict`
            The completed dict carrying every brightness-tracking metric.
        """
        payload = result.payload
        return {
            "status": "completed",
            "targetId": request.target.id,
            "totalImages": len(payload["image_paths"]),
            "analysisMode": "photometry",
            "starsProcessed": payload["stored_star_count"],
            "spectraExtracted": 0,
            "starsFound": len(payload["states"]),
            "framesProcessed": payload["frames_processed"],
            "rejectedCount": len(payload["all_rejected_files"]),
            "rejectedFiles": payload["all_rejected_files"],
            "variableCandidates": payload["candidates_formatted"],
            "longTermVariableCandidates": payload["long_term_candidates_formatted"],
            "crossSessionMatchCount": payload["cross_session_match_count"],
        }


def run_photometry_analysis(
    target: Target,
    frames,  # ruff: ignore[missing-type-function-argument]
    filter_type: str | None,
    catalog_access: Any,
    path: Any,  # unused; photometry works from `frames`/`target.frames`
    **kwargs,  # ruff: ignore[missing-type-kwargs]
) -> dict[str, Any]:
    """Track star brightness across a target's images, session by session.

    A thin wrapper kept at this name and signature for
    `dispatch.PIPELINE_RUNNERS` -- the actual work is
    `PhotometryPipelineAdapter`, run through the shared
    input/main/output processing cycle in `run_pipeline`.

    Parameters
    ----------
    target : `Target`
        The target being tracked. The photometry summary is set on the
        analyzed stack's ``quality.photometry``.
    frames : `list` [`FrameRecord`] or `None`
        The frames to use; `target.frames` if not given.
    filter_type : `str` or `None`
        Only frames with this filter are used, if given.
    catalog_access : `Any`
        Saves the stars this run found.
    path : `Any`
        Unused. Present so every pipeline runner shares one call signature.

    Returns
    -------
    result : `dict`
        The completed dict carrying every brightness-tracking metric,
        even when there was no usable data -- in that case every metric
        is zero/empty and the reason surfaces as a failed gate in
        `stack.quality.photometry.gates` rather than as
        a differently-structured return value.
    """
    request = PipelineRequest(
        target=target,
        catalog_access=catalog_access,
        frames=frames,
        filter_type=filter_type,
        path=path,
        options=kwargs,
    )
    # The run keeps millions of objects alive until it ends. Scanning them
    # again and again for reference cycles cost 15 s of a 115 s run on M 27.
    with garbage_collection_paused():
        return run_pipeline(PhotometryPipelineAdapter(), request)
