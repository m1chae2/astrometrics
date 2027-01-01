"""Tools for running photometry across a target's observing sessions.

Brightness tracking only works within one session at a time (consistent
framing and rotation), so `PhotometryPipelineAdapter.run` gives each session
its own `VariabilityAnalyzer` (`measure_sessions`), measures the frames of
every session with one pool of workers, and then, when there is more than one
session, matches each star's light curve across sessions by its sky position
(`_match_and_merge_across_sessions`) so a star seen on two different nights
ends up as one combined record instead of two unrelated ones.

Every session tracks the same stars: the run's one star list, made from the
stack's astrometry (see `stack_star_list`), and every frame's sky map comes
from the stack's registration (see `stack_frame_maps`). Nothing is
plate-solved or identified again for a session.

Each session normalizes by its own comparison ensemble, so before the
light curves are joined every session is tied to the field: scaled by the
one factor that the stars it shares with the reference session give
(`_tie_sessions_to_the_field`, see `session_tie`). The merge itself never
rescales a light curve. It records a per-session summary of the comparison
ensemble and the tie, so a later step can measure between-night brightness
change and a reader can judge whether it is real.
"""

import contextvars
import logging
import math
import tempfile
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import astropy.units as u
import numpy as np

from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary
from astrometricslib._internal.drivers.catalog_access import POSITION_ONLY_STAR_ID_PREFIX
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import AstrometricsError
from astrometricslib.foundation.jobs.runner import get_current_job
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.paths import scratch_directory
from astrometricslib.foundation.run_abandonment import RunAbandonedError, raise_if_abandoned
from astrometricslib.foundation.run_bases import RunBasis, factor_for
from astrometricslib.models.light_curve import SessionPhotometry
from astrometricslib.models.stellar_source import MINIMUM_POINTS_FOR_PERIOD_SEARCH, StellarObject
from astrometricslib.models.target import Target
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.photometry.post_processing.known_variability_labels import (
    count_listed_by_catalog,
)
from astrometricslib.pipelines.photometry.pre_processing.observation_times import (
    TIME_BASIS_BJD_TDB_GEOCENTRIC,
)
from astrometricslib.pipelines.photometry.pre_processing.pixel_calibration import (
    FrameCalibration,
    clear_calibration_cache,
)
from astrometricslib.pipelines.photometry.pre_processing.run_calibration import (
    choose_calibration_batches,
    prepare_run_calibration,
)
from astrometricslib.pipelines.photometry.pre_processing.run_frame_measurement import (
    configured_worker_count,
    measure_frames,
)
from astrometricslib.pipelines.photometry.pre_processing.stack_frame_maps import (
    FrameMaps,
    build_frame_maps,
    observation_datetime,
)
from astrometricslib.pipelines.photometry.pre_processing.stack_star_list import (
    RunStarList,
    add_stars_outside_the_stack,
    log_star_list,
    merge_blended_stars,
    read_extended_star_ids,
    read_run_star_list,
    seed_stars_for_session,
)
from astrometricslib.pipelines.photometry.working_light_curve import (
    FrameTable,
    StarRunState,
    WorkingLightCurve,
    build_photometry_summary,
    build_time_series,
    build_variability_records,
    concatenate_frame_tables,
    light_curve_columns,
    split_by_setup,
)
from astrometricslib.pipelines.shared.frame_orientation import StackOrientation
from astrometricslib.pipelines.shared.target_center_hint import resolve_target_center_hint
from astrometricslib.utilities.exceptions import DATA_ERRORS
from astrometricslib.utilities.robust_statistics import robust_sigma

logger = logging.getLogger(__name__)

# How close two stars from different sessions must be on the sky to count as
# the same star. It is an angle on the sky, so it follows the plate scale: the
# value is a factor times the plate scale the run measured. The 5 arcsec
# limit was chosen as a sanity check (partly measured: the radius was
# not varied) and is 2.6 pixels of the reference camera, wide enough for the
# plate-solution error between nights and far below the spacing of the
# brightest field stars.
CROSS_SESSION_MATCH_RADIUS_ARCSEC = TunedParameter(
    name="photometry.cross_session_match_radius_arcsec",
    default=factor_for(5.0, RunBasis.PLATE_SCALE_ARCSEC_PER_PX),
    reference_value=5.0,
    unit="× plate scale",
    description="Sky distance within which two sessions' stars count as the same star.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.PLATE_SCALE_ARCSEC_PER_PX,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="PHO-14",
)

# How many of a target's brightest stars get a period search automatically,
# on top of the target's own star. The two searches take about 8 seconds per
# star (measured on a 139-point light curve: 1.1 s for the smooth-cycle
# search and 6.9 s for the repeating-dip search), and a target's field holds
# up to about 40,000 stars, so searching them all would take days. Ten
# brightest plus the main star is about 90 seconds. The
# brightest stars are chosen because their light curves are the least noisy.
# Any other star can still be searched from the Astronomy Manager.
MAXIMUM_BRIGHTEST_STARS_FOR_PERIOD_SEARCH = TunedParameter(
    name="photometry.maximum_brightest_stars_for_period_search",
    default=10,
    unit="stars",
    description=(
        "How many of a target's brightest stars get a period search automatically, besides the "
        "target's own star."
    ),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D20",
)


def _field_position_deg(target: Target | None, reference_wcs: Any | None) -> tuple[float, float] | None:
    """Pick the sky position for a session's barycentric time correction.

    The barycentric correction depends on the direction of the object. The
    whole session uses one position, in this order:

    1. The target's own right ascension and declination, when it has them.
    2. The reference point (CRVAL) of the reference frame's sky map, which
       lies near the middle of the frame.

    Parameters
    ----------
    target : `Target` or `None`
        The target being analyzed.
    reference_wcs : `astropy.wcs.WCS` or `None`
        The sky map of the session's reference frame.

    Returns
    -------
    position : `tuple` [`float`, `float`] or `None`
        Right ascension and declination in degrees (ICRS), or `None` when
        neither source gives a position.
    """
    if target is not None:
        center_ra, center_dec = resolve_target_center_hint(target)
        if center_ra is not None and center_dec is not None:
            return float(center_ra), float(center_dec)
    if reference_wcs is not None and getattr(reference_wcs, "has_celestial", False):
        reference_ra, reference_dec = (float(value) for value in reference_wcs.celestial.wcs.crval)
        if math.isfinite(reference_ra) and math.isfinite(reference_dec):
            return reference_ra, reference_dec
    return None


def _filter_name(filter_type: Any) -> str:
    """Give the text of a frame's filter, empty when it has none.

    Parameters
    ----------
    filter_type : `Any`
        The frame's filter (a `FilterType` or its text).

    Returns
    -------
    name : `str`
        The filter's name, or an empty string for no filter.
    """
    name = str(getattr(filter_type, "value", filter_type) or "")
    return "" if name.lower() == "none" else name


def measure_run(
    sessions: Sequence[Any],
    *,
    target: Target,
    stack_path: str,
    detections: Any,
    stack_shape: tuple[int, int],
    gaia_depth: float,
    orientation: StackOrientation,
    id_prefix_enabled: bool,
    apertures: Sequence[tuple[float | None, str | None]],
    max_workers: int,
    catalog_access: Any,
) -> tuple[list[Any], RunStarList]:
    """Make the run's star list and sky maps, then measure every session.

    The star list comes from the stack's detections, the frames' sky maps
    from the stack's registration, and what the catalogs say about the stars
    (magnitude, color, variability) is read once from the stars the library
    holds. The dark, bias and flat masters of the frames are chosen and
    built (`run_calibration`), and `measure_sessions` measures the frames.

    Parameters
    ----------
    sessions : `Sequence`
        The sessions, in chronological order.
    target : `Target`
        The target.
    stack_path : `str`
        The stack whose astrometry the run reads.
    detections : `astropy.table.QTable`
        The stack's ``detections`` table.
    stack_shape : `tuple` [`int`, `int`]
        The stack's width and height in pixels.
    gaia_depth : `float`
        The Gaia G magnitude the stack's tiles were read to.
    orientation : `StackOrientation`
        The stack's registration-grid sky map and registration record.
    id_prefix_enabled : `bool`
        Whether stars found by a finder take a session prefix.
    apertures : `Sequence` [`tuple`]
        For each session, the telescope's aperture diameter in millimeters
        (or `None`) and the reason it is unknown (or `None`).
    max_workers : `int`
        The number of worker processes the pools may start: the frame maps
        use one, and so do the frame measurements when no graphics card
        measures them.
    catalog_access : `Any`
        Loads the library's stored stars (``get_by_ids``), whose position,
        name and catalog values are read.

    Returns
    -------
    analyzers, star_list : `list`, `RunStarList`
        One analyzer per session (light curves built, not yet normalized),
        and the run's star list.
    """
    star_list = read_run_star_list(detections, catalog_access)
    star_list.extended_ids = read_extended_star_ids(detections, stack_path)
    frame_maps = build_frame_maps(
        [path for session in sessions for path in session.frame_paths], orientation, star_list, max_workers
    )
    add_stars_outside_the_stack(star_list, stack_path, stack_shape, gaia_depth, frame_maps.wcs_tuples())
    merged_source_count = merge_blended_stars(star_list, stack_path)
    log_star_list(star_list, merged_source_count, target.id)
    log_listed_variables(star_list)
    frame_setups = {
        frame.path: (frame.configuration_id or "", _filter_name(frame.capture.filter), "")
        for frame in target.frames
    }
    config = get_configuration()
    library = CalibrationLibrary(app_config=config)
    batches = choose_calibration_batches(sessions, {frame.path: frame for frame in target.frames}, library)
    # On the local disk: the system temporary folder is often in memory.
    with tempfile.TemporaryDirectory(prefix="photometry_masters_", dir=scratch_directory()) as folder:
        calibrations = prepare_run_calibration(batches, library=library, config=config, folder=folder)
        try:
            analyzers = measure_sessions(
                sessions,
                target=target,
                star_list=star_list,
                frame_maps=frame_maps,
                frame_setups=frame_setups,
                id_prefix_enabled=id_prefix_enabled,
                apertures=apertures,
                max_workers=max_workers,
                calibrations=calibrations,
            )
        finally:
            clear_calibration_cache()
    return analyzers, star_list


def measure_sessions(
    sessions: Sequence[Any],
    *,
    target: Target,
    star_list: RunStarList,
    frame_maps: FrameMaps,
    id_prefix_enabled: bool,
    apertures: Sequence[tuple[float | None, str | None]],
    max_workers: int,
    frame_setups: Mapping[str, tuple[str, str, str]] | None = None,
    calibrations: Mapping[str, FrameCalibration] | None = None,
) -> list[Any]:
    """Measure the stars of every session's frames, with one pool of workers.

    Each session gets its own `VariabilityAnalyzer` and its own copies of the
    run's stars. The first frame that has a sky map is the session's
    reference frame. The reference frames are measured here, in this
    process, and then the other frames of all sessions go through one call of
    `measure_frames` (one pool, or the graphics card), each result taken in
    as it arrives. The pool is never started again for a later session.

    A star that a Gaia catalog lists as blended with a fainter source (see
    `merge_blended_stars`) is marked crowded in every session.

    The session's light curves also get mid-exposure BJD_TDB times. The sky
    position comes from `_field_position_deg` and the observatory from the
    configuration (`get_observatory_site`); without a site the times are taken
    from Earth's center, and without a position they are left out.

    The scintillation term of the flux errors needs the telescope's aperture
    (``apertures``: the diameter in millimeters, or the reason it is not
    known, for each session) and the site's height from the configuration.

    Parameters
    ----------
    sessions : `Sequence`
        The sessions, in chronological order.
    target : `Target`
        The target, whose position names the field for the time correction.
    star_list : `RunStarList`
        The run's star list.
    frame_maps : `FrameMaps`
        Each frame's sky map, or why it has none.
    id_prefix_enabled : `bool`
        Whether stars found by a finder (none, in a run with a star list) take
        a session prefix.
    apertures : `Sequence` [`tuple`]
        For each session, the telescope's aperture diameter in millimeters
        (or `None`) and the reason it is unknown (or `None`).
    max_workers : `int`
        The number of worker processes the pool may start.
    frame_setups : `Mapping` [`str`, `tuple`], optional
        The setup, filter and channel of each frame path, kept in the light
        curves' frame table.
    calibrations : `Mapping` [`str`, `FrameCalibration`], optional
        The master frames of each frame path. A frame without one is measured
        on its raw pixels.

    Returns
    -------
    analyzers : `list` [`VariabilityAnalyzer`]
        One per session, in order, with its light curves built (not yet
        normalized).
    """
    from astrometricslib._internal.drivers.interfaces.plate_solve_driver import FrameSolve
    from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
        RunCentroidDecisions,
        VariabilityAnalyzer,
    )

    calibrations = calibrations or {}
    site = get_configuration().get_observatory_site()
    proper_motion = star_list.proper_motion()
    blended_ids = {
        star_list.library_ids[index] for index in range(len(star_list)) if bool(star_list.blended[index])
    }
    centroid_decisions = RunCentroidDecisions(len(star_list))
    analyzers: list[Any] = []
    plans: list[Any] = []
    for index, session in enumerate(sessions):
        analyzer = VariabilityAnalyzer()
        analyzer.session_id = session.id
        analyzer.frame_setups = dict(frame_setups or {})
        analyzer.aperture_diameter_mm, analyzer.aperture_reason = apertures[index]
        analyzer.site_elevation_m = float(site.elevation_m) if site is not None else 0.0
        analyzers.append(analyzer)
        paths = list(session.frame_paths)
        mapped = [path for path in paths if path in frame_maps.maps]
        for path in paths:
            if path not in frame_maps.maps:
                analyzer._leave_out_unsolved_frame(path, frame_maps.unmapped.get(path, "it has no sky map"))
        if not mapped:
            plans.append(None)
            continue
        # The first frame that has a sky map is the reference frame.
        ordered = [mapped[0], *(path for path in paths if path != mapped[0] and path in frame_maps.maps)]
        frame_solves = {path: FrameSolve(frame_maps.maps[path].wcs.to_header(relax=True)) for path in ordered}
        analyzer.flat_fielded = all(
            path in calibrations and calibrations[path].flat_path is not None for path in mapped
        )
        reference_map = frame_maps.maps[mapped[0]]
        seeds = seed_stars_for_session(star_list, observation_datetime(reference_map))
        plans.append(
            analyzer.prepare_measurement(
                ordered,
                frame_solves,
                session_index=index,
                id_prefix=f"{session.id}:" if id_prefix_enabled else "",
                seed_stars=seeds,
                seed_proper_motion=proper_motion,
                centroid_decisions=centroid_decisions,
                calibrations=calibrations,
            )
        )
        analyzer.total_frames = len(paths)

    # A star the reference frame refused to re-center (its own centroid lay
    # past the shift limit, as a blended pair's does) is measured at its
    # mapped position in every frame, so its level follows each night's
    # seeing, and the between-night search leaves it out. The
    # decisions are final once every session is prepared; each analyzer
    # carries the run's set, and nothing is stored on the star.
    uncentered_ids = _not_recentered_ids(star_list.library_ids, centroid_decisions.state)
    jobs = [job for plan in plans if plan is not None for job in plan.jobs[1:]]
    setups = [plan.setup if plan is not None else None for plan in plans]
    measure_frames(
        jobs,
        setups,
        max_workers=max_workers,
        on_outcome=lambda job, outcome: analyzers[job.session_index].take_outcome(
            plans[job.session_index], job, outcome
        ),
    )
    for analyzer, plan in zip(analyzers, plans, strict=True):
        if plan is None:
            continue
        analyzer.finish_measurement(plan, _field_position_deg(target, analyzer.reference_wcs), site)
        for state in analyzer.states:
            if state.star_id in blended_ids:
                state.crowded = True
            if state.star_id in star_list.extended_ids:
                state.extended_image = True
    for analyzer in analyzers:
        analyzer.not_recentered_star_ids = uncentered_ids
    return analyzers


def _not_recentered_ids(library_ids: Sequence[str], decision_state: Any) -> set[str]:
    """Give the ids of the stars the run decided not to re-center.

    Parameters
    ----------
    library_ids : `Sequence` [`str`]
        The id of each star of the run's list.
    decision_state : `numpy.ndarray`
        One value per star, as `RunCentroidDecisions.state` holds it: 1
        re-centered, -1 refused, 0 never decided (too faint to try).

    Returns
    -------
    ids : `set` [`str`]
        The ids of the refused stars. A star that was never tried is not in
        it: its centroid is noise, and its measuring is no fault.
    """
    return {library_ids[index] for index in (decision_state == -1).nonzero()[0].tolist()}


def analyze_session(analyzer: Any) -> list[Any]:
    """Normalize one session's light curves and flag its variable candidates.

    Parameters
    ----------
    analyzer : `VariabilityAnalyzer`
        The session's analyzer, with its light curves measured.

    A point with no BJD_TDB time is then dropped (see
    `VariabilityAnalyzer.drop_points_without_time`), which the store needs.

    Returns
    -------
    candidates : `list` [`StarRunState`]
        Stars that might be changing brightness (variable stars).
    """
    analyzer.normalize_light_curves()
    analyzer.detrend_light_curves_airmass()
    candidates = analyzer.identify_variable_stars()
    # The light curves are final here: drop a point that has no BJD_TDB time.
    analyzer.drop_points_without_time()
    return candidates


def log_listed_variables(star_list: RunStarList) -> None:
    """Say in the log how many of the run's stars a catalog lists as variable.

    A star that SIMBAD, VSX or Gaia DR3 lists as variable is kept out of the
    comparison set. The answers come from the stars the library holds (see
    `read_run_star_list`), so a catalog that is down does not let a
    known variable through that was stored as one.

    Parameters
    ----------
    star_list : `RunStarList`
        The run's star list, with its catalog columns read.
    """
    counts = count_listed_by_catalog(star_list.catalog)
    logger.info(
        "  Listed as variable: SIMBAD %s, VSX %s, Gaia DR3 %s (%s stars in all).",
        counts["SIMBAD"],
        counts["VSX"],
        counts["Gaia DR3"],
        counts["any"],
    )


def join_session_frames(analyzers: Sequence[Any]) -> FrameTable:
    """Make the run's frame table and renumber every point's frame to it.

    Each session's points name their frames by a row of the session's own
    frame table. The run keeps one table for all the sessions, so the rows of
    a later session start after those of the earlier ones. The points of every
    star (and its saturated points) are renumbered in place.

    Parameters
    ----------
    analyzers : `~collections.abc.Sequence` [`VariabilityAnalyzer`]
        One analyzer per session, in order.

    Returns
    -------
    frames : `FrameTable`
        The run's frame table.
    """
    frames, offsets = concatenate_frame_tables([analyzer.frame_table for analyzer in analyzers])
    for analyzer, offset in zip(analyzers, offsets, strict=True):
        if offset == 0:
            continue
        for state in analyzer.states:
            state.curve = state.curve.shifted_frames(offset)
            if state.saturated_points is not None:
                state.saturated_points = state.saturated_points.shifted_frames(offset)
    return frames


def _normalized_flux_statistics(
    curves: Sequence[WorkingLightCurve],
) -> list[tuple[int, float | None, float | None]]:
    """Measure the normalized fluxes of many light curves.

    Only the finite values count (a faint star's point at or below zero is a
    real measurement and stays). The scatter is `robust_sigma`, 1.4826 times
    the median absolute deviation, which equals the standard deviation for
    normally distributed noise and ignores outliers. The light curves whose
    values are all finite and that have the same number of points are
    measured together as one matrix; the numbers are the same as for one
    light curve alone.

    Parameters
    ----------
    curves : `~collections.abc.Sequence` [`WorkingLightCurve`]
        The light curves.

    Returns
    -------
    statistics : `list` [`tuple` [`int`, `float` or `None`, `float` or `None`]]
        For each light curve, the number of finite points, their median (`None`
        for no point) and their robust scatter (`None` for fewer than two
        points).
    """
    statistics: list[tuple[int, float | None, float | None]] = [(0, None, None)] * len(curves)
    curves_by_length: dict[int, list[int]] = {}
    for index, curve in enumerate(curves):
        curves_by_length.setdefault(len(curve), []).append(index)
    for length, indices in curves_by_length.items():
        matrix = (
            np.stack([curves[index].normalized for index in indices])
            if length
            else np.zeros((len(indices), 0))
        )
        all_finite = np.isfinite(matrix).all(axis=1)
        if matrix.shape[1] and all_finite.any():
            finite_matrix = matrix[all_finite]
            medians = np.median(finite_matrix, axis=1)
            scatters = robust_sigma(finite_matrix, axis=1) if matrix.shape[1] >= 2 else None
            for position, row in enumerate(np.flatnonzero(all_finite)):
                statistics[indices[row]] = (
                    matrix.shape[1],
                    float(medians[position]),
                    None if scatters is None else float(scatters[position]),
                )
        for row in np.flatnonzero(~all_finite):
            finite_values = matrix[row][np.isfinite(matrix[row])]
            statistics[indices[row]] = (
                int(finite_values.size),
                float(np.median(finite_values)) if finite_values.size else None,
                robust_sigma(finite_values) if finite_values.size >= 2 else None,
            )
    return statistics


def _summarize_session_for_stars(
    session_id: str, analyzer: Any, curves: Sequence[WorkingLightCurve], tie: Any | None = None
) -> list[SessionPhotometry]:
    """Record what one session contributed to each of many stars' light curves.

    Each session normalizes against its own comparison stars, so the
    star's level in one session is only comparable to its level in
    another if the two comparison groups behave alike. This summary keeps
    the numbers a reader needs to judge that: the comparison star count
    and ids, how many stars were turned away as comparison stars, the
    scatter of the comparison stars themselves, the typical flux of the
    comparison ensemble, and the star's median and scatter of normalized
    flux. The comparison numbers belong to the session, so they are found
    once, not once per star, and the star's own numbers are found for all
    the stars at once (see `_normalized_flux_statistics`).

    Parameters
    ----------
    session_id : `str`
        The session the light curves came from.
    analyzer : `VariabilityAnalyzer`
        The analyzer that normalized the session. Its
        `frame_ensemble_composition` and `frame_reference_flux` supply the
        comparison star count and the ensemble flux, and `comparison_set`
        supplies the comparison star ids, their scatter and the rejected
        count. Any may be absent on a stand-in object; the matching
        fields are then empty or `None`.
    curves : `~collections.abc.Sequence` [`WorkingLightCurve`]
        The stars' light curves from this session, before any merge and
        after the session was tied to the field (see `session_tie`), so the
        median and the scatter are on the field's scale.
    tie : `SessionTieRecord`, optional
        How the session was tied. Its status, factor and uncertainty are
        copied to each summary. Left out, the tie fields stay `None`.

    Returns
    -------
    summaries : `list` [`SessionPhotometry`]
        The record for each star and this session, in the order of `curves`.
    """
    ensemble_sizes = [
        composition.ensemble_size
        for composition in getattr(analyzer, "frame_ensemble_composition", None) or []
    ]
    ensemble_fluxes = [
        float(flux) for flux in (getattr(analyzer, "frame_reference_flux", None) or {}).values() if flux > 0
    ]
    comparison_set = getattr(analyzer, "comparison_set", None)
    comparison_star_count = int(np.median(ensemble_sizes)) if ensemble_sizes else None
    ensemble_median_flux = float(np.median(ensemble_fluxes)) if ensemble_fluxes else None
    return [
        SessionPhotometry(
            session_id=session_id,
            point_count=point_count,
            median_normalized_flux=median_level,
            normalized_flux_scatter=scatter,
            comparison_star_count=comparison_star_count,
            ensemble_median_flux=None if ensemble_median_flux is None else ensemble_median_flux * u.adu / u.s,
            comparison_star_ids=list(comparison_set.star_ids) if comparison_set is not None else [],
            comparison_scatter_mag=comparison_set.scatter_mag if comparison_set is not None else None,
            comparison_rejected_count=comparison_set.rejected_count if comparison_set is not None else None,
            tie_status=None if tie is None else tie.status,
            tie_factor=None if tie is None else tie.factor,
            tie_err=None if tie is None else tie.uncertainty,
        )
        for point_count, median_level, scatter in _normalized_flux_statistics(curves)
    ]


def _summarize_session_for_star(
    session_id: str, analyzer: Any, curve: WorkingLightCurve, tie: Any | None = None
) -> SessionPhotometry:
    """Record what one session contributed to a star's light curve.

    This is `_summarize_session_for_stars` for one star.

    Parameters
    ----------
    session_id : `str`
        The session the light curve came from.
    analyzer : `VariabilityAnalyzer`
        The analyzer that normalized the session.
    curve : `WorkingLightCurve`
        The star's light curve from this session.
    tie : `SessionTieRecord`, optional
        How the session was tied.

    Returns
    -------
    summary : `SessionPhotometry`
        The record for this star and session.
    """
    return _summarize_session_for_stars(session_id, analyzer, [curve], tie)[0]


def _merged_crowding(canonical: StarRunState, new: StarRunState) -> dict[str, Any]:
    """Combine the crowding fields of two segments of one star's light curve.

    Each session measures crowding on its own reference frame, so the
    segments can disagree: seeing, focus and the frame's rotation change how
    close and how bright a neighbor looks. The merged record keeps the worst
    case, because the fields exist to warn about light from a neighbor, and
    points from a night on which a neighbor reached the aperture are in the
    merged curve too:

    * ``crowded`` is `True` when either segment is crowded, `False` when
      both recorded it and neither is, and `None` when neither recorded it.
    * ``nearest_neighbor_distance_px`` and ``nearest_neighbor_flux_ratio``
      come together from the segment with the closer neighbor, so the pair
      still describes one neighbor seen on one night.
    * ``masked_sky_fraction`` is the larger of the two.

    Parameters
    ----------
    canonical, new : `StarRunState`
        The two segments.

    Returns
    -------
    fields : `dict` [`str`, `Any`]
        The four crowding fields of the merged record.
    """
    flags = [segment.crowded for segment in (canonical, new) if segment.crowded is not None]
    with_neighbor = [
        segment for segment in (canonical, new) if segment.nearest_neighbor_distance_px is not None
    ]
    closest = min(with_neighbor, key=lambda segment: segment.nearest_neighbor_distance_px, default=None)
    masked = [
        segment.masked_sky_fraction for segment in (canonical, new) if segment.masked_sky_fraction is not None
    ]
    return {
        "crowded": any(flags) if flags else None,
        "nearest_neighbor_distance_px": None if closest is None else closest.nearest_neighbor_distance_px,
        "nearest_neighbor_flux_ratio": None if closest is None else closest.nearest_neighbor_flux_ratio,
        "masked_sky_fraction": max(masked) if masked else None,
    }


def _joined_reasons(first: str | None, second: str | None) -> str | None:
    """Join two "not judged" reasons, keeping each once.

    Parameters
    ----------
    first, second : `str` or `None`
        The reason each session's light curve gave, or `None`.

    Returns
    -------
    reason : `str` or `None`
        Both reasons separated by a semicolon, one reason when only one
        session gave one or both are the same, or `None` when neither did.
    """
    reasons = [reason for reason in (first, second) if reason]
    return "; ".join(dict.fromkeys(reasons)) or None


def _merge_light_curve_segments(canonical: StarRunState, new: StarRunState) -> StarRunState:
    """Merge a star's brightness data from two different nights.

    The two segments are concatenated and sorted by exposure start. This
    function rescales nothing. Each session's normalized flux is the star's
    flux divided by that session's comparison ensemble, and the sessions
    were put on one scale before this call by the tie to the field
    (`_tie_sessions_to_the_field`), which uses the stars the sessions share
    and not this star's own median. Rescaling the new session to this
    star's median instead would remove exactly the between-night brightness
    change that `identify_long_term_variable_candidates` looks for.

    Every array of the light curve is joined and sorted the same way, so the
    merged points keep their errors, their times and their frames. The
    airmass detrend runs on one session at a time and keeps the session's
    mean level, so the merged detrended values keep each session's trend
    removal and each session's (tied) level. A session left untied keeps its
    own level, and the pooled statistics of a star seen in it include the
    difference.

    The per-session summaries of both segments are joined, in that order,
    so a later reader can see how each session's comparison ensemble looked.
    The flags saying the errors assumed unit gain or zero read noise are
    `True` when either segment's errors assumed it. The merged ``time_basis``
    is the shared one, or the less exact geocentric one when the segments
    differ. The saturated points of both segments are kept, and
    `saturated_removed` is the sum of the two counts. When neither segment has
    a point left, the merged star keeps the reason it has no light curve. The
    crowding fields keep the worst case of the two segments (see
    `_merged_crowding`), so a star crowded on any night stays crowded. The
    period and dip results and the between-session fields are single
    computed results, not per-point arrays, and are dropped instead of
    carrying a stale value onto the merged curve.

    Parameters
    ----------
    canonical, new : `StarRunState`
        The star that keeps the merged curve and the star that joins it. The
        canonical star is changed in place.

    Returns
    -------
    merged : `StarRunState`
        The canonical star, with both segments.
    """
    shared_bases = {segment.time_basis for segment in (canonical, new) if segment.time_basis}
    if (
        not shared_bases
        or not np.isfinite(np.concatenate([canonical.curve.time_bjd, new.curve.time_bjd])).any()
    ):
        merged_basis = None
    elif len(shared_bases) == 1 and canonical.time_basis and new.time_basis:
        merged_basis = canonical.time_basis
    else:
        merged_basis = TIME_BASIS_BJD_TDB_GEOCENTRIC
    crowding = _merged_crowding(canonical, new)
    has_points = len(canonical.curve) + len(new.curve) > 0
    segments_with_errors = [
        segment for segment in (canonical, new) if np.isfinite(segment.curve.flux_err).any()
    ]
    stashes = [
        segment.saturated_points for segment in (canonical, new) if segment.saturated_points is not None
    ]
    canonical.curve = WorkingLightCurve.concatenate([canonical.curve, new.curve])
    canonical.saturated_points = WorkingLightCurve.concatenate(stashes) if stashes else None
    canonical.saturated_removed = canonical.saturated_removed + new.saturated_removed
    canonical.reason = None if has_points else (canonical.reason or new.reason)
    canonical.not_judged_reason = _joined_reasons(canonical.not_judged_reason, new.not_judged_reason)
    canonical.errors_assume_unit_gain = (
        any(segment.errors_assume_unit_gain for segment in segments_with_errors)
        if segments_with_errors
        else None
    )
    canonical.errors_assume_zero_read_noise = (
        any(segment.errors_assume_zero_read_noise for segment in segments_with_errors)
        if segments_with_errors
        else None
    )
    canonical.time_basis = merged_basis
    canonical.sessions = [*canonical.sessions, *new.sessions]
    canonical.notes = [*canonical.notes, *(note for note in new.notes if note not in canonical.notes)]
    canonical.periodogram = None
    canonical.transit_candidate = None
    canonical.between_session_amplitude_mag = None
    canonical.between_session_significance = None
    for name, value in crowding.items():
        setattr(canonical, name, value)
    return canonical


def _record_merged_statistics(merged_states: Sequence[StarRunState]) -> None:
    """Give each merged light curve its own mean and scatter.

    The merged curve has its own mean and scatter, measured the same way as
    a session's. Left empty, the first star flagged by its change between
    sessions stopped the run, because a variable candidate needs both. The
    CV of a merged curve includes the change between sessions. The curves are
    measured together (see `flux_means_and_coefficients_of_variation`), with
    the same numbers as one at a time.

    Parameters
    ----------
    merged_states : `~collections.abc.Sequence` [`StarRunState`]
        The merged stars. Their `mean_flux` and `coefficient_of_variation`
        are set in place.
    """
    from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
        flux_means_and_coefficients_of_variation,
    )

    for merged, statistics in zip(
        merged_states,
        flux_means_and_coefficients_of_variation([state.curve for state in merged_states]),
        strict=True,
    ):
        if statistics is not None:
            merged.mean_flux, merged.coefficient_of_variation = statistics


def stamp_job_on_frames(frames: FrameTable, job_id: str | None) -> None:
    """Name the job that measured each frame of the run.

    Parameters
    ----------
    frames : `FrameTable`
        The run's frame table, changed in place.
    job_id : `str` or `None`
        The run's job id. Nothing changes when `None`.
    """
    if job_id is None:
        return
    frames.job_id = [job_id] * len(frames)


def _merge_light_curves(canonical: StarRunState, new: StarRunState) -> StarRunState:
    """Merge a star's brightness data from two different nights.

    This is `_merge_light_curve_segments` followed by the merged curve's own
    mean and scatter (see `_record_merged_statistics`).

    Returns
    -------
    merged : `StarRunState`
        The canonical star, with both segments, sorted by exposure start.
    """
    merged = _merge_light_curve_segments(canonical, new)
    _record_merged_statistics([merged])
    return merged


def _pair_stars_by_position(
    first_positions: Sequence[tuple[float, float]],
    second_positions: Sequence[tuple[float, float]],
    tolerance_arcsec: float,
) -> list[tuple[int, int, float]]:
    """Pair the stars of two lists that lie within a tolerance on the sky.

    The pairs are one to one. A KD-tree search (`search_around_sky`, not a
    pairwise Python loop, which does not scale to the thousands of stars a
    dense field detects per session) finds every pair under the tolerance.
    The pairs are then assigned in ascending order of separation while both
    stars are unclaimed. A naive "first star within tolerance wins" loop can
    give one star to two partners in a crowded field at this tolerance.

    Parameters
    ----------
    first_positions, second_positions : `Sequence` [`tuple` [`float`, `float`]]
        The (right ascension, declination) of each star, in degrees.
    tolerance_arcsec : `float`
        The largest separation of a pair, in arcseconds.

    Returns
    -------
    pairs : `list` [`tuple` [`int`, `int`, `float`]]
        One entry per pair: the index in the first list, the index in the
        second list and the separation in arcseconds, nearest pair first.
    """
    from astropy import units as astropy_units
    from astropy.coordinates import SkyCoord, search_around_sky

    if not first_positions or not second_positions:
        return []
    first_coords = SkyCoord(
        ra=[position[0] for position in first_positions] * astropy_units.deg,
        dec=[position[1] for position in first_positions] * astropy_units.deg,
    )
    second_coords = SkyCoord(
        ra=[position[0] for position in second_positions] * astropy_units.deg,
        dec=[position[1] for position in second_positions] * astropy_units.deg,
    )
    search_result = search_around_sky(first_coords, second_coords, tolerance_arcsec * astropy_units.arcsec)
    candidate_pairs = sorted(
        zip(
            search_result.angular_separation.arcsecond,
            search_result.indices_to_first_set,
            search_result.indices_to_second_set,
            strict=False,
        ),
        key=lambda pair: pair[0],
    )
    claimed_first: set[int] = set()
    claimed_second: set[int] = set()
    pairs: list[tuple[int, int, float]] = []
    for separation_arcsec, first_index, second_index in candidate_pairs:
        first_index = int(first_index)
        second_index = int(second_index)
        if first_index in claimed_first or second_index in claimed_second:
            continue
        claimed_first.add(first_index)
        claimed_second.add(second_index)
        pairs.append((first_index, second_index, float(separation_arcsec)))
    return pairs


def _tie_levels(
    states: Sequence[StarRunState], listed_variable: Sequence[bool], minimum_points: int
) -> list[float | None]:
    """Give the median levels of many stars that can be tie stars.

    The stars whose normalized fluxes are all finite and that have the same
    number of points have their medians taken together as one matrix; the
    numbers are the same as for one star alone.

    Parameters
    ----------
    states : `~collections.abc.Sequence` [`StarRunState`]
        The stars as one session measured them.
    listed_variable : `~collections.abc.Sequence` [`bool`]
        Whether a catalog lists each star as variable.
    minimum_points : `int`
        The fewest normalized points the median needs.

    Returns
    -------
    levels : `list` [`float` or `None`]
        For each star, the median of its normalized fluxes (no units). `None`
        when the median is not above zero, the star has too few points, lost a
        saturated point, its image in the stack is extended, or a catalog lists
        it as variable (it cannot be assumed constant).
    """
    levels: list[float | None] = [None] * len(states)
    stars_by_length: dict[int, list[int]] = {}
    for index, state in enumerate(states):
        if state.saturated_removed > 0 or listed_variable[index] or state.extended_image:
            continue
        stars_by_length.setdefault(len(state.curve), []).append(index)
    for length, indices in stars_by_length.items():
        if length < max(minimum_points, 1):
            continue  # fewer points than the median needs, whatever their values
        matrix = np.stack([states[index].curve.normalized for index in indices])
        all_finite = np.isfinite(matrix).all(axis=1)
        medians = np.zeros(len(indices))
        if all_finite.any():
            medians[all_finite] = np.median(matrix[all_finite], axis=1)
        for row, index in enumerate(indices):
            if all_finite[row]:
                level = float(medians[row])
            else:
                finite_values = matrix[row][np.isfinite(matrix[row])]
                if finite_values.size < minimum_points:
                    continue
                level = float(np.median(finite_values))
            if level > 0:
                levels[index] = level
    return levels


def _tie_sessions_to_the_field(
    photometry_sessions: Sequence[Any],
    per_session_results: Sequence[tuple[Any, list[StarRunState]]],
    sky_states_by_session: Sequence[list[StarRunState] | None],
    tolerance_arcsec: float,
    target_id: str,
    tie_star_ids_by_session: Sequence[set[str]] | None = None,
    flatless_session_ids: Collection[str] = (),
) -> list[Any]:
    """Scale every session onto the reference session's scale, in place.

    Each session normalizes by its own comparison ensemble, so two sessions
    that share no comparison star place every star at a different level
    (on M 57, by a factor of about 1.97). The reference session is the one
    with the most measured stars (the earliest when several tie). For each
    other session this finds the stars both sessions measured, keeps the
    ones that can serve as tie stars, and finds the factor that brings the
    session onto the reference (`session_tie.measure_session_tie`). A tied
    session's normalized and detrended fluxes and their errors are
    multiplied by the factor. A session with too few tie stars is left as
    measured, its reason is recorded and a warning is logged.

    A star is a tie star when both sessions measured it with at least
    `session_tie.MINIMUM_TIE_POINTS_PER_SESSION` points, no saturated point
    was removed
    in either session, no catalog lists it as variable and neither session
    flagged it as a possible variable. A real change of one star cannot
    move the factor, because the factor is the clipped median of the
    ratios of all the tie stars.

    A run measures every star it can find, down to the faintest. The
    ratios of faint stars between two sessions are pulled by the sky level
    each session subtracts, so a median over all stars follows the faint
    stars (on M 27 the bright stars of one session then sat 0.05 mag from
    the rest). `tie_star_ids_by_session` limits the tie stars to the stars
    that are well measured in both sessions.

    Parameters
    ----------
    photometry_sessions : `~collections.abc.Sequence`
        The sessions, in chronological order.
    per_session_results : `~collections.abc.Sequence` [`tuple`]
        The analyzer and the variable-star candidates of each session, in the
        same order.
    sky_states_by_session : `~collections.abc.Sequence` [`list` or `None`]
        Each session's stars that have a sky position, or `None` for a
        session with no plate solution.
    tolerance_arcsec : `float`
        The matching radius of the cross-session match.
    target_id : `str`
        The target, named in warnings.
    tie_star_ids_by_session : `~collections.abc.Sequence`, optional
        One set of star ids (`str`) per session.
        For each session, in the same order, the ids of the stars that may
        serve as tie stars. By default every star may.
    flatless_session_ids : `~collections.abc.Collection` [`str`], optional
        Sessions with a frame no flat was applied to. Their stars carry the
        optics' vignetting, which one factor cannot remove, so they are left
        untied.

    Returns
    -------
    records : `list` [`SessionTieRecord`]
        One record per session, in the order of `photometry_sessions`. Empty
        when fewer than two sessions have sky positions, because there is
        nothing to tie.
    """
    from astrometricslib.models.quality.quality_summary import SessionTieRecord
    from astrometricslib.pipelines.photometry.session_tie import (
        MINIMUM_TIE_POINTS_PER_SESSION,
        TIE_STATUS_REFERENCE,
        TIE_STATUS_UNTIED,
        log_tied_session,
        measure_session_tie,
        scale_session_stars,
        warn_about_untied_session,
    )

    solved_indices = [index for index, stars in enumerate(sky_states_by_session) if stars]
    if len(solved_indices) < 2:
        return []
    minimum_points = int(resolve(MINIMUM_TIE_POINTS_PER_SESSION).value)

    levels_by_session: dict[int, list[float | None]] = {}
    for index in solved_indices:
        analyzer = per_session_results[index][0]
        session_states = sky_states_by_session[index] or []
        listed = [bool(analyzer.listed_variable[state.row]) for state in session_states]
        levels_by_session[index] = _tie_levels(session_states, listed, minimum_points)
    # `max` returns the first of equal values, so a tie goes to the
    # earliest session.
    flat_indices = [
        index for index in solved_indices if photometry_sessions[index].id not in flatless_session_ids
    ]
    reference_index = max(
        flat_indices or solved_indices,
        key=lambda index: sum(level is not None for level in levels_by_session[index]),
    )
    reference_id = photometry_sessions[reference_index].id
    reference_stars = sky_states_by_session[reference_index] or []
    flagged_by_session = {
        index: {candidate.star_id for candidate in per_session_results[index][1]} for index in solved_indices
    }

    records: list[Any] = []
    for index, session in enumerate(photometry_sessions):
        if index == reference_index:
            records.append(
                SessionTieRecord(
                    session_id=session.id,
                    reference_session_id=reference_id,
                    status=TIE_STATUS_REFERENCE,
                    tie_star_count=sum(level is not None for level in levels_by_session[index]),
                )
            )
            continue
        if session.id in flatless_session_ids:
            # The run says once that these nights are not compared.
            records.append(
                SessionTieRecord(
                    session_id=session.id,
                    reference_session_id=reference_id,
                    status=TIE_STATUS_UNTIED,
                    reason="the night has no matching flats",
                )
            )
            continue
        if index not in levels_by_session:
            record = SessionTieRecord(
                session_id=session.id,
                reference_session_id=reference_id,
                status=TIE_STATUS_UNTIED,
                reason=(
                    "the night has no plate solution, so its stars cannot be matched to the reference night"
                ),
            )
            warn_about_untied_session(record, target_id)
            records.append(record)
            continue
        session_stars = sky_states_by_session[index] or []
        pairs = _pair_stars_by_position(
            [(star.ra_deg, star.dec_deg) for star in reference_stars],
            [(star.ra_deg, star.dec_deg) for star in session_stars],
            tolerance_arcsec,
        )
        reference_levels: list[float] = []
        session_levels: list[float] = []
        for reference_star_index, session_star_index, _separation in pairs:
            reference_level = levels_by_session[reference_index][reference_star_index]
            session_level = levels_by_session[index][session_star_index]
            if reference_level is None or session_level is None:
                continue
            if tie_star_ids_by_session is not None and (
                reference_stars[reference_star_index].star_id not in tie_star_ids_by_session[reference_index]
                or session_stars[session_star_index].star_id not in tie_star_ids_by_session[index]
            ):
                continue
            if (
                reference_stars[reference_star_index].star_id in flagged_by_session[reference_index]
                or session_stars[session_star_index].star_id in flagged_by_session[index]
            ):
                continue
            reference_levels.append(reference_level)
            session_levels.append(session_level)
        record = measure_session_tie(
            session.id, reference_id, reference_levels, session_levels, matched_count=len(pairs)
        )
        if record.factor is not None:
            scale_session_stars(per_session_results[index][0].states, record.factor)
            log_tied_session(record, target_id)
        else:
            warn_about_untied_session(record, target_id)
        records.append(record)
    return records


def _is_untied(state: StarRunState) -> bool:
    """Say whether none of a star's sessions is on the common scale.

    Returns
    -------
    is_untied : `bool`
        `True` when every session it holds was left untied.
    """
    return bool(state.sessions) and all(summary.tie_status == "untied" for summary in state.sessions)


def _blank_normalized(state: StarRunState) -> None:
    """Take a star's normalized and detrended fluxes out, keeping the rest.

    The points stay, with their times and raw fluxes. Their normalized values
    become NaN, which every statistic skips.
    """
    curve = state.curve
    nothing = np.full(len(curve), np.nan)
    curve.normalized = nothing.copy()
    curve.normalized_err = nothing.copy()
    curve.detrended = nothing.copy()
    curve.detrended_err = nothing.copy()


def _match_and_merge_across_sessions(
    photometry_sessions: list[Any],
    per_session_results: list[tuple[Any, list[StarRunState]]],
    target: Target,
    tolerance_arcsec: float | None = None,
    session_wcs_map: dict[str, Any] | None = None,
    session_tie_records: list[Any] | None = None,
    tie_star_ids_by_session: Sequence[set[str]] | None = None,
    flatless_session_ids: Collection[str] = (),
) -> tuple[list[StarRunState], list[str], int]:
    """Find the same real star in different sessions and combine its data.

    This takes the sky coordinates for stars in each session and pairs
    them up if they are very close to each other (under `tolerance_arcsec`).
    Before the light curves are joined, every session is put on one
    brightness scale (`_tie_sessions_to_the_field`), because each session's
    comparison ensemble sets its own level. If stars match, their light
    curves are merged into a single star. If a star only appears
    once, or if we don't have sky coordinates for that session, it stays as
    its own separate record.

    Parameters
    ----------
    photometry_sessions : list
        The list of observing sessions, in chronological order.
    per_session_results : list of tuples
        The analysis tool and variable star candidates for each session.
    target : Target
        The target, whose id names the run in warnings.
    tolerance_arcsec : float, optional
        How close two stars must be in arcseconds to be considered the
        same physical star. By default `CROSS_SESSION_MATCH_RADIUS_ARCSEC`,
        which follows the plate scale (5.0" on the reference setup).
    session_wcs_map : dict, optional
        A map of session IDs to their reference frame's sky map (WCS), made
        from the stack's. A session with no entry has no sky position for its
        stars and stays a separate record.
    session_tie_records : `list` [`SessionTieRecord`], optional
        A list the function fills with one record per session: the factor
        that tied it to the reference session, or why it was left untied.
        Left empty when fewer than two sessions have sky positions.
    tie_star_ids_by_session : `~collections.abc.Sequence`, optional
        One set of star ids (`str`) per session.
        For each session, the ids of the stars that may serve as tie stars
        (see `_tie_sessions_to_the_field`). By default every star may.
    flatless_session_ids : `~collections.abc.Collection` [`str`], optional
        Sessions left untied because no flat was applied to them.

    Returns
    -------
    merged_states : list
        The final list of stars, with matching ones combined.
    sessions_missing_wcs : list of str
        Names of sessions where we couldn't figure out the coordinates.
    match_count : int
        The total number of times we merged a star into another one.
    """
    if tolerance_arcsec is None:
        tolerance_arcsec = float(resolve(CROSS_SESSION_MATCH_RADIUS_ARCSEC).value)
    sessions_missing_wcs: list[str] = []
    match_count = 0
    # One (star, ra_deg, dec_deg) entry per distinct physical star found
    # so far. Kept as plain floats rather than individual SkyCoord
    # objects so a matching SkyCoord *array* can be built in one call
    # per session below -- vectorized, KD-tree-backed matching instead
    # of a per-pair Python loop, which does not scale to the thousands
    # of stars a dense field like M 81 detects per session.
    canonical_registry: list[tuple[StarRunState, float, float]] = []
    merged_states: list[StarRunState] = []
    merged_canonical_stars: dict[int, StarRunState] = {}

    # First give every session its stars' sky positions. The tie needs all
    # sessions at once, so it cannot wait for the one-at-a-time merge below.
    sky_states_by_session: list[list[StarRunState] | None] = []
    for session, (analyzer, _session_candidates) in zip(
        photometry_sessions, per_session_results, strict=True
    ):
        has_map = (session_wcs_map or {}).get(session.id) is not None
        placed = (
            []
            if not has_map
            else [
                state
                for state in analyzer.states
                if math.isfinite(state.ra_deg) and math.isfinite(state.dec_deg)
            ]
        )
        sky_states_by_session.append(placed or None)

    tie_records = _tie_sessions_to_the_field(
        photometry_sessions,
        per_session_results,
        sky_states_by_session,
        tolerance_arcsec,
        target.id,
        tie_star_ids_by_session,
        flatless_session_ids,
    )
    if session_tie_records is not None:
        session_tie_records.extend(tie_records)
    tie_by_session_id = {record.session_id: record for record in tie_records}

    for session, (analyzer, _session_candidates), session_states_with_sky in zip(
        photometry_sessions, per_session_results, sky_states_by_session, strict=True
    ):
        if session_states_with_sky is None:
            sessions_missing_wcs.append(session.id)
            merged_states.extend(analyzer.states)
            continue

        for state, summary in zip(
            session_states_with_sky,
            _summarize_session_for_stars(
                session.id,
                analyzer,
                [state.curve for state in session_states_with_sky],
                tie_by_session_id.get(session.id),
            ),
            strict=True,
        ):
            state.sessions = [summary]

        stars_with_sky_ids = {id(state) for state in session_states_with_sky}
        merged_states.extend(state for state in analyzer.states if id(state) not in stars_with_sky_ids)

        if not canonical_registry:
            for state in session_states_with_sky:
                canonical_registry.append((state, state.ra_deg, state.dec_deg))
                merged_states.append(state)
            continue

        pairs = _pair_stars_by_position(
            [(entry[1], entry[2]) for entry in canonical_registry],
            [(state.ra_deg, state.dec_deg) for state in session_states_with_sky],
            tolerance_arcsec,
        )
        claimed_session_star_indices: set[int] = set()
        for canonical_index, session_star_index, _separation_arcsec in pairs:
            claimed_session_star_indices.add(session_star_index)
            canonical_state, _canonical_ra, _canonical_dec = canonical_registry[canonical_index]
            new_state = session_states_with_sky[session_star_index]
            # Two sessions not on one scale must not form a step in the joined
            # normalized series. The raw fluxes and magnitudes are all kept.
            if _is_untied(new_state):
                _blank_normalized(new_state)
            elif _is_untied(canonical_state):
                _blank_normalized(canonical_state)
            _merge_light_curve_segments(canonical_state, new_state)
            merged_canonical_stars[id(canonical_state)] = canonical_state
            match_count += 1

        for session_star_index, state in enumerate(session_states_with_sky):
            if session_star_index in claimed_session_star_indices:
                continue
            canonical_registry.append((state, state.ra_deg, state.dec_deg))
            merged_states.append(state)

    # A star merged in two sessions is measured once, on its final curve.
    _record_merged_statistics(list(merged_canonical_stars.values()))
    return merged_states, sessions_missing_wcs, match_count


def _separation_degrees(
    ra_degrees: float, dec_degrees: float, other_ra_degrees: float, other_dec_degrees: float
) -> float:
    """Measure the angle on the sky between two points.

    Parameters
    ----------
    ra_degrees, dec_degrees : `float`
        The first point, in degrees.
    other_ra_degrees, other_dec_degrees : `float`
        The second point, in degrees.

    Returns
    -------
    separation_degrees : `float`
        The angle between them, in degrees.
    """
    ra = math.radians(ra_degrees)
    dec = math.radians(dec_degrees)
    other_ra = math.radians(other_ra_degrees)
    other_dec = math.radians(other_dec_degrees)
    # The haversine formula stays accurate for very small angles.
    haversine = (
        math.sin((other_dec - dec) / 2.0) ** 2
        + math.cos(dec) * math.cos(other_dec) * math.sin((other_ra - ra) / 2.0) ** 2
    )
    return math.degrees(2.0 * math.asin(math.sqrt(min(1.0, haversine))))


def find_target_star(
    states: Sequence[StarRunState], center_ra: float | None, center_dec: float | None
) -> StarRunState | None:
    """Find the target's own star: the identified star nearest its position.

    Stars known only by their position (ids starting with ``FIELD_J``) are
    never chosen.

    Parameters
    ----------
    states : `~collections.abc.Sequence` [`StarRunState`]
        The stars to choose from.
    center_ra : `float` or `None`
        The target's right ascension in degrees, if known.
    center_dec : `float` or `None`
        The target's declination in degrees, if known.

    Returns
    -------
    target_star : `StarRunState` or `None`
        The nearest identified star, or `None` when the target's position is
        unknown or no star is identified. The star may lie far from the
        target.
    """
    if center_ra is None or center_dec is None:
        return None
    identified = [
        state
        for state in states
        if state.is_catalog_identified
        and not state.star_id.startswith(POSITION_ONLY_STAR_ID_PREFIX)
        and math.isfinite(state.ra_deg)
        and math.isfinite(state.dec_deg)
    ]
    if not identified:
        return None
    return min(
        identified,
        key=lambda state: _separation_degrees(state.ra_deg, state.dec_deg, center_ra, center_dec),
    )


def _normalized_name(name: str) -> str:
    """Make a star or target name comparable.

    Parameters
    ----------
    name : `str`
        A name such as ``"Mirach"``, ``"* bet And"`` or ``"NAME Mirach"``.

    Returns
    -------
    key : `str`
        The name in lower case, with a leading catalog prefix (``NAME `` or
        ``* ``) removed and every run of spaces and underscores turned into
        one space.
    """
    key = " ".join(name.replace("_", " ").replace(" ", " ").split()).casefold()
    for prefix in ("name ", "* "):
        if key.startswith(prefix):
            key = key[len(prefix) :]
    return key


def find_star_named(states: Sequence[StarRunState], target_names: Sequence[str]) -> StarRunState | None:
    """Find the catalog-identified star that carries a target's name.

    A target that is a star is matched by its catalog identity, not by how
    near a star lies to the target's position, so a bright neighbor cannot
    stand in for it. The match compares the target's id and common name with
    each star's id, name and aliases (SIMBAD's common name when it has one,
    else its main identifier; a star saved under its Gaia number keeps its
    SIMBAD main id as an alias). Stars known only by their position (ids
    starting with ``FIELD_J``) are never chosen.

    Parameters
    ----------
    states : `~collections.abc.Sequence` [`StarRunState`]
        The stars to choose from.
    target_names : `~collections.abc.Sequence` [`str`]
        The names the target is known by: its id and common name.

    Returns
    -------
    star : `StarRunState` or `None`
        The first star whose id or name equals one of the names, or `None`.
    """
    wanted = {_normalized_name(name) for name in target_names if name}
    if not wanted:
        return None
    for state in states:
        if not state.is_catalog_identified or state.star_id.startswith(POSITION_ONLY_STAR_ID_PREFIX):
            continue
        if {
            _normalized_name(state.star_id),
            _normalized_name(state.name),
            *map(_normalized_name, state.aliases),
        } & wanted:
            return state
    return None


def select_period_search_stars(
    states: Sequence[StarRunState],
    center_ra: float | None,
    center_dec: float | None,
    limit: int | None = None,
) -> list[StarRunState]:
    """Choose the stars that get a period search automatically.

    A period search takes several seconds per star, so a target's tens of
    thousands of stars cannot all be searched. The ones chosen are:

    1. The target's own star: the catalog-identified star closest to the
       target's coordinates.
    2. The brightest other stars (the highest mean flux), whose light
       curves are the least noisy.

    Only stars with enough measurements for a search are considered, and
    stars known only by their position (ids starting with ``FIELD_J``) are
    never chosen as the target's star.

    Parameters
    ----------
    states : `~collections.abc.Sequence` [`StarRunState`]
        The stars found by the photometry run.
    center_ra : `float` or `None`
        The target's right ascension in degrees, if known.
    center_dec : `float` or `None`
        The target's declination in degrees, if known.
    limit : `int`, optional
        How many bright stars to add after the target's own star.

    Returns
    -------
    chosen : `list` [`StarRunState`]
        The target's star first (when it can be found), then up to `limit`
        stars from brightest to faintest.
    """
    if limit is None:
        limit = resolve(MAXIMUM_BRIGHTEST_STARS_FOR_PERIOD_SEARCH).value
    minimum_points = int(resolve(MINIMUM_POINTS_FOR_PERIOD_SEARCH).value)
    searchable = [state for state in states if len(state.curve) >= minimum_points]
    target_star = find_target_star(searchable, center_ra, center_dec)

    brightest = sorted(
        (state for state in searchable if state is not target_star and (state.mean_flux or 0.0) > 0.0),
        key=lambda state: state.mean_flux,
        reverse=True,
    )[:limit]
    return ([target_star] if target_star is not None else []) + brightest


def _add_period_results_to_saved_star(
    existing_star: StellarObject | None, updated_star: StellarObject
) -> StellarObject | None:
    """Copy a star's new period-search results onto its saved row.

    Only the period and dip results of the variability entries change, so
    the search cannot undo anything the photometry save just wrote. An
    update entry for a setup and filter the saved star does not list is
    added.

    Parameters
    ----------
    existing_star : `StellarObject` or `None`
        The saved row, or `None` if there is none.
    updated_star : `StellarObject`
        The star carrying the new results in its ``variability`` entries.

    Returns
    -------
    star : `StellarObject` or `None`
        The row to save, or `None` when the star is not saved (nothing to
        update).
    """
    if existing_star is None:
        return None
    saved = {(record.configuration_id, record.filter): record for record in existing_star.variability}
    for update in updated_star.variability:
        record = saved.get((update.configuration_id, update.filter))
        if record is None:
            existing_star.variability.append(update)
            continue
        record.periodogram = update.periodogram
        record.transit_candidate = update.transit_candidate
    return existing_star


def _run_in_threads(
    work: Callable[[Any], Any], items: Sequence[Any], report_done: Callable[[int], None]
) -> list[Any]:
    """Run one search for every item on a few threads, keeping the order.

    The box-shaped dip search spends most of its time in compiled code that
    lets other threads run, and each search reads and writes only its own
    star, so the searches of different stars go side by side. Each search
    starts from a copy of the caller's context, so settings that depend on
    the running job apply in the threads too. Every search seeds its own
    random numbers (see `periodicity_search`), so the answers do not depend
    on which search finishes first.

    Parameters
    ----------
    work : `Callable`
        The search of one item. It returns what the caller needs, and handles
        the errors that mean only that this item has no result.
    items : `Sequence`
        What to search, in the order the answers are wanted.
    report_done : `Callable`
        Called in the calling thread each time a search finishes, with the
        number finished so far. It may raise (a cancelled job), which stops
        the searches that have not started.

    Returns
    -------
    results : `list`
        The result of `work` for each item, in the order of `items`.
    """
    results: list[Any] = [None] * len(items)
    if not items:
        return results
    with ThreadPoolExecutor(max_workers=max(1, min(len(items), configured_worker_count()))) as pool:
        futures = {
            pool.submit(contextvars.copy_context().run, work, item): position
            for position, item in enumerate(items)
        }
        try:
            for finished, future in enumerate(as_completed(futures), start=1):
                results[futures[future]] = future.result()
                report_done(finished)
        except BaseException:
            for future in futures:
                future.cancel()
            raise
    return results


def _correct_for_the_number_of_searches(analyzer: Any, searched: list[StarRunState], target_id: str) -> None:
    """Judge the run's period-search verdicts against every search made.

    Each search's false-alarm probability holds for one search; the run made
    one cycle search and one dip search per star. A "detected" or "possible"
    result at the floor of its noise comparison is repeated with enough
    noise-only versions to be resolved, then every verdict is recomputed on
    its false-discovery q-value (see `family_wise_correction`).

    Parameters
    ----------
    analyzer : `VariabilityAnalyzer`
        Runs the repeated searches.
    searched : `list` [`StarRunState`]
        The stars that were searched; their results are corrected in place.
    target_id : `str`
        The target, for the log.
    """
    from astrometricslib.pipelines.photometry.processing.family_wise_correction import count_family
    from astrometricslib.pipelines.photometry.processing.period_checks import apply_verdict_checks

    def all_results() -> list[Any]:
        """Collect the run's cycle and dip results.

        Returns
        -------
        results : `list`
            Every non-empty result, two at most per star.
        """
        collected = []
        for state in searched:
            collected.extend(
                result for result in (state.periodogram, state.transit_candidate) if result is not None
            )
        return collected

    family_size = count_family(all_results())
    if family_size >= 2:
        _repeat_and_correct_family(analyzer, searched, family_size, target_id, all_results)
    # The held-out and alias checks apply to every "detected" or "possible"
    # result, whether or not the run searched several stars.
    for state in searched:
        time_days, fluxes = analyzer.light_curve_arrays(state)
        apply_verdict_checks(state.periodogram, time_days, fluxes)
        apply_verdict_checks(state.transit_candidate, time_days, fluxes)


def _repeat_and_correct_family(
    analyzer: Any, searched: list[StarRunState], family_size: int, target_id: str, all_results: Any
) -> None:
    """Repeat searches that need it, then judge every verdict on the family.

    Parameters
    ----------
    analyzer : `VariabilityAnalyzer`
        Runs the repeated searches.
    searched : `list` [`StarRunState`]
        The stars that were searched.
    family_size : `int`
        How many searches the run made.
    target_id : `str`
        The target, for the log.
    all_results : `Callable`
        Collects the run's current results.

    Notes
    -----
    A cancelled job stops the step: the progress report raises
    `RunAbandonedError`, and the searches that have not started are dropped.
    """
    from astrometricslib.pipelines.photometry.processing.family_wise_correction import (
        apply_family_wise_correction,
        false_discovery_search_limit,
        needs_repeat,
        shuffles_needed,
    )

    shuffles = shuffles_needed(family_size)
    # A repeated search whose probability is certain to end above this limit
    # can only be "not detected" once it is judged on the family's q-values,
    # so it stops there instead of searching every one of its many versions.
    stop_above = false_discovery_search_limit(all_results(), family_size)
    to_repeat = [
        state
        for state in searched
        if needs_repeat(state.periodogram, family_size) or needs_repeat(state.transit_candidate, family_size)
    ]

    def repeat(state: StarRunState) -> Exception | None:
        """Repeat the searches of one star that need it.

        Parameters
        ----------
        state : `StarRunState`
            The star.

        Returns
        -------
        error : `Exception` or `None`
            The error that stopped the repeat, `None` when it finished.

        Raises
        ------
        RunAbandonedError
            If the job was cancelled.
        """
        try:
            if needs_repeat(state.periodogram, family_size):
                analyzer.run_lomb_scargle_periodogram(state, shuffle_count=shuffles, stop_above=stop_above)
            if needs_repeat(state.transit_candidate, family_size):
                analyzer.run_bls_transit_search(state, shuffle_count=shuffles, stop_above=stop_above)
        except RunAbandonedError:
            raise
        except (AstrometricsError, *DATA_ERRORS) as search_error:
            return search_error
        return None

    _report_search_progress(target_id, 0, len(to_repeat), "Repeating the strongest searches")
    errors = _run_in_threads(
        repeat,
        to_repeat,
        lambda finished: _report_search_progress(
            target_id,
            finished,
            len(to_repeat),
            f"Repeating the strongest searches ({finished} of {len(to_repeat)} stars done)",
        ),
    )
    for state, search_error in zip(to_repeat, errors, strict=True):
        if search_error is not None:
            logger.warning(
                "[%s] Repeating the search for %s failed: %s", target_id, state.star_id, search_error
            )
    apply_family_wise_correction(all_results(), family_size)
    logger.info("[%s] Judged %s period searches together.", target_id, family_size)


def _report_search_progress(target_id: str, done: int, total: int, message: str) -> None:
    """Tell the log and the running job how far the period searches are.

    A search takes seconds to minutes per star, so the job would otherwise
    say nothing for the whole step. The job's progress shows the counts
    (``done`` of ``total``); the log gets the message. Also stops the step
    if the job was cancelled.

    Parameters
    ----------
    target_id : `str`
        The target, for the log.
    done : `int`
        How many stars are finished.
    total : `int`
        How many stars the step has.
    message : `str`
        What the step is doing now.
    """
    raise_if_abandoned()
    text = f"[{target_id}] {message}."
    job = get_current_job()
    if job is None:
        logger.info(text)
    else:
        job.report_count(done, total, text)


def assess_each_setup(
    states: Sequence[StarRunState],
    frames: FrameTable,
    *,
    sigma_threshold: float | None = None,
    long_term_floor_mag: float | None = None,
    not_compared_star_ids: Collection[str] = (),
) -> int:
    """Measure the variability of every star on each setup and filter alone.

    The run judged each session on its own, and a star seen in several
    sessions was then merged, so the indices on a merged star describe one
    session, not the points of a setup. This redoes the test for each setup
    and filter: every star's points of that setup go in as a view
    (`split_by_setup`), and the field's noise model, the indices, the p-value
    and the field-wide q-value (Benjamini and Hochberg false discovery) are
    measured over the views of that setup only. A star seen with one setup is
    measured as it is. The result of a setup is read by
    `build_variability_records`.

    Parameters
    ----------
    states : `~collections.abc.Sequence` [`StarRunState`]
        Every star the run measured, merged across sessions. The whole field
        is needed, however faint, for the noise model of each setup.
    frames : `FrameTable`
        The run's frame table.
    sigma_threshold : `float`, optional
        The MAD multiplier of the CV cutoff (see `flag_variable_stars`).
    long_term_floor_mag : `float`, optional
        The smallest change between sessions to flag, in magnitudes. When
        given, the between-session change is measured on each setup's
        sessions too.
    not_compared_star_ids : `~collections.abc.Collection` [`str`], optional
        Stars the between-session change leaves out.

    Returns
    -------
    setup_count : `int`
        How many setups and filters were assessed.
    """
    from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
        DEFAULT_VARIABILITY_SIGMA_THRESHOLD,
        flag_variable_stars,
        identify_long_term_variable_candidates,
    )

    if sigma_threshold is None:
        sigma_threshold = resolve(DEFAULT_VARIABILITY_SIGMA_THRESHOLD).value
    groups: dict[tuple[str, str], list[StarRunState]] = {}
    copies: dict[tuple[str, str], list[StarRunState]] = {}
    for state in states:
        state.setup_states = {}
        for setup, view in split_by_setup(state, frames).items():
            groups.setdefault(setup, []).append(view)
            if view is not state:
                state.setup_states[setup] = view
                copies.setdefault(setup, []).append(view)
    for setup, views in groups.items():
        _, assessment = flag_variable_stars(views, sigma_threshold)
        for view in views:
            view.q_family = assessment.q_family or None
        # A star of one setup is its own view: the run measured its change
        # between sessions already. Only the copies need it.
        if long_term_floor_mag is not None and copies.get(setup):
            identify_long_term_variable_candidates(
                copies[setup],
                minimum_amplitude_mag=long_term_floor_mag,
                not_compared_star_ids=not_compared_star_ids,
            )
    return len(groups)


def search_periods_and_save(
    states: list[StarRunState],
    target: Target,
    catalog_access: Any,
    frames: FrameTable,
    limit: int | None = None,
) -> int:
    """Search the main and brightest stars for repeating patterns, and save.

    Runs after the photometry itself has been saved, so a slow or failing
    search never delays or loses the light curves. A star whose search
    fails is skipped with a warning and the rest carry on. The results go on
    the saved star's variability entries (one per setup and filter).

    Parameters
    ----------
    states : `list` [`StarRunState`]
        The stars the photometry run measured, with the light curves it saved.
    target : `Target`
        The target that was analyzed; its coordinates pick the main star.
    catalog_access : `Any`
        Provides `merge_and_record` to save the results.
    frames : `FrameTable`
        The run's frame table, which names the setup and filter of each point.
    limit : `int`, optional
        How many bright stars to search after the target's own star.

    Returns
    -------
    searched_count : `int`
        How many stars had a search result saved.

    Notes
    -----
    A cancelled job stops the step: the progress report raises
    `RunAbandonedError`, and the searches that have not started are dropped.
    """
    if limit is None:
        limit = resolve(MAXIMUM_BRIGHTEST_STARS_FOR_PERIOD_SEARCH).value
    from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer

    center_ra, center_dec = resolve_target_center_hint(target)
    chosen = select_period_search_stars(states, center_ra, center_dec, limit)
    if not chosen:
        return 0

    analyzer = VariabilityAnalyzer()
    # Each setup and filter is searched on its own points. A star seen with
    # one setup is searched as it is.
    views = [
        (state, setup, view)
        for state in chosen
        for setup, view in (state.setup_states or split_by_setup(state, frames)).items()
    ]

    def search(item: tuple[StarRunState, tuple[str, str], StarRunState]) -> tuple[Any, Any, Exception | None]:
        """Search one star's points of one setup for a cycle and for a dip.

        Parameters
        ----------
        item : `tuple`
            The star, the setup and filter, and the star's view of that setup.

        Returns
        -------
        periodogram, transit_candidate, error : `tuple`
            The two results (`None` when a search gave none), and the error
            that stopped the star's searches, or `None`.

        Raises
        ------
        RunAbandonedError
            If the job was cancelled.
        """
        view = item[2]
        try:
            return analyzer.run_lomb_scargle_periodogram(view), analyzer.run_bls_transit_search(view), None
        except RunAbandonedError:
            raise
        except (AstrometricsError, *DATA_ERRORS) as search_error:
            return None, None, search_error

    _report_search_progress(target.id, 0, len(views), f"Searching {len(chosen)} stars for repeating patterns")
    outcomes = _run_in_threads(
        search,
        views,
        lambda finished: _report_search_progress(
            target.id,
            finished,
            len(views),
            f"Searching stars for repeating patterns ({finished} of {len(views)} done)",
        ),
    )
    searched_by_setup: dict[tuple[str, str], list[StarRunState]] = {}
    searched_ids: set[str] = set()
    for (state, setup, view), (periodogram, transit_candidate, search_error) in zip(
        views, outcomes, strict=True
    ):
        if search_error is not None:
            logger.warning("[%s] Period search failed for %s: %s", target.id, state.star_id, search_error)
            continue
        if periodogram is not None or transit_candidate is not None:
            searched_by_setup.setdefault(setup, []).append(view)
            searched_ids.add(state.star_id)
            if view is not state:
                state.setup_states[setup] = view

    # The false-discovery correction runs over the searches of one setup and
    # filter, as the variability test does.
    for views_of_setup in searched_by_setup.values():
        _correct_for_the_number_of_searches(analyzer, views_of_setup, target.id)

    if searched_ids:
        updates = [
            StellarObject(id=state.star_id, variability=build_variability_records(state, frames))
            for state in chosen
            if state.star_id in searched_ids
        ]
        catalog_access.merge_and_record("stellar_catalog", updates, _add_period_results_to_saved_star)
    _report_search_progress(
        target.id, len(views), len(views), f"Searched {len(searched_ids)} star(s) for repeating patterns"
    )
    return len(searched_ids)


def states_with_points(states: Sequence[StarRunState]) -> list[StarRunState]:
    """Pick the stars `build_stars_to_store` makes a record of.

    Parameters
    ----------
    states : `~collections.abc.Sequence` [`StarRunState`]
        The stars a run saves.

    Returns
    -------
    kept : `list` [`StarRunState`]
        The stars with at least one point (saturated points count), in the
        order given: the states of the records, one for one.
    """
    return [
        state
        for state in states
        if len(state.curve) + (0 if state.saturated_points is None else len(state.saturated_points)) > 0
    ]


def sessions_of_star(state: StarRunState, frames: FrameTable) -> set[str]:
    """Name the sessions a star was measured in.

    Parameters
    ----------
    state : `StarRunState`
        The star.
    frames : `FrameTable`
        The run's frame table.

    Returns
    -------
    session_ids : `set` [`str`]
        The sessions of its summaries and of its points.
    """
    session_ids = {summary.session_id for summary in state.sessions}
    for curve in (state.curve, state.saturated_points):
        if curve is not None:
            session_ids.update(frames.session_id[index] for index in curve.frame_index.tolist())
    return session_ids


def save_light_curve_rows(
    stars: Sequence[StellarObject],
    states: Sequence[StarRunState],
    *,
    catalog_access: Any,
    frames: FrameTable,
    meta: Mapping[str, object],
    target_id: str,
    measured_paths: Mapping[str, Sequence[str]] | None = None,
) -> int:
    """Write the light-curve rows of saved stars from the run's arrays.

    The stars must already be saved (see `record_pipeline_stars`). Each star's
    rows go through `CatalogAccess.write_light_curve_rows` as plain columns,
    so no `TimeSeries` is built per star to save. A star left without its
    light curve then gets a loader, so `StellarObject.light_curve` builds the
    table from the same arrays the first time a caller reads it.

    Parameters
    ----------
    stars : `~collections.abc.Sequence` [`StellarObject`]
        The saved stars, built with ``with_light_curve=False``.
    states : `~collections.abc.Sequence` [`StarRunState`]
        The state each star was built from, one for one
        (`states_with_points`).
    catalog_access : `Any`
        Provides `write_light_curve_rows`.
    frames : `FrameTable`
        The run's frame table.
    meta : `~collections.abc.Mapping`
        The table meta of the light curves.
    target_id : `str`
        The target that holds the frames.
    measured_paths : `~collections.abc.Mapping`, optional
        The frames measured in each session whose points this run saves. A
        star's earlier points of the frames of its own sessions are replaced,
        also where it has no new point.

    Returns
    -------
    written_count : `int`
        How many stars had their rows written.
    """
    written = 0
    for star, state in zip(stars, states, strict=True):
        columns = light_curve_columns(
            state.curve, frames, saturated_points=state.saturated_points, target_id=target_id
        )
        replaced = [
            (target_id, path)
            for session_id in sessions_of_star(state, frames)
            for path in (measured_paths or {}).get(session_id, ())
        ]
        catalog_access.write_light_curve_rows(
            star.id, columns, light_curve_meta=dict(meta), replaced_frames=replaced
        )
        star.__dict__.pop("light_curve", None)
        star._stored_parts = {"light_curve": True, "spectra": bool(star.__dict__.get("spectra"))}
        star._parts_loader = _LightCurveLoader(state, frames, dict(meta), target_id)
        written += 1
    return written


class _LightCurveLoader:
    """Builds a saved star's light curve when a caller first reads it."""

    def __init__(
        self, state: StarRunState, frames: FrameTable, meta: dict[str, object], target_id: str
    ) -> None:
        """Keep what the table is built from.

        Parameters
        ----------
        state : `StarRunState`
            The star's state.
        frames : `FrameTable`
            The run's frame table.
        meta : `dict`
            The table meta.
        target_id : `str`
            The target that holds the frames.
        """
        self._state = state
        self._frames = frames
        self._meta = meta
        self._target_id = target_id

    def __call__(self) -> dict[str, Any]:
        """Build the light curve.

        Returns
        -------
        parts : `dict` [`str`, `Any`]
            ``{"light_curve": TimeSeries}``, the part the star lacks.
        """
        return {
            "light_curve": build_time_series(
                self._state.curve,
                self._frames,
                dict(self._meta),
                saturated_points=self._state.saturated_points,
                target_id=self._target_id,
            )
        }


def build_stars_to_store(
    states: Sequence[StarRunState],
    *,
    frames: FrameTable,
    session_frame_counts: Mapping[str, int],
    meta: Mapping[str, object],
    star_list: RunStarList | None,
    job_id: str,
    target_id: str,
    q_family: int | None = None,
    with_light_curve: bool = True,
) -> list[StellarObject]:
    """Build the approved star records of the stars a run saves.

    This is the boundary where the run's arrays become records: the
    light-curve `TimeSeries` (with the saturated points put back, flagged),
    the photometry summary and one variability record for each setup and
    filter. The star's position is the place the run measured it at, with the
    time of its first measurement as its ``obstime``.

    A run that saves its rows itself (`save_light_curve_rows`) passes
    ``with_light_curve=False``, so no `TimeSeries` is built for the save.

    Parameters
    ----------
    states : `~collections.abc.Sequence` [`StarRunState`]
        The stars to save. A star with no point at all is left out.
    frames : `FrameTable`
        The run's frame table.
    session_frame_counts : `~collections.abc.Mapping` [`str`, `int`]
        How many frames the run measured in each session, which the coverage
        of a light curve is a share of.
    meta : `~collections.abc.Mapping`
        The table meta of the light curves (see `build_time_series`).
    star_list : `RunStarList` or `None`
        The run's star list, whose Gaia rows give the catalog values of an
        outside star that no stored record covers.
    job_id : `str`
        The job that made the measurements.
    target_id : `str`
        The target that holds the frames.
    q_family : `int`, optional
        How many stars the false-discovery correction ran over (used for a
        star with no view of its own setups, see `StarRunState.setup_states`).
    with_light_curve : `bool`, optional
        Whether each star carries its light curve. `False` leaves
        ``light_curve`` empty; `save_light_curve_rows` then writes the rows
        and gives the star its light curve back on first use.

    Returns
    -------
    stars : `list` [`StellarObject`]
        One record per star that has points, in the order given (see
        `states_with_points` for the states they come from).
    """
    from astropy.coordinates import SkyCoord
    from astropy.time import Time

    from astrometricslib.pipelines.shared.catalog_values_from_rows import catalog_values_from_gaia

    outside_rows = {} if star_list is None else star_list.outside_gaia_rows
    stars: list[StellarObject] = []
    for state in states:
        whole = state.curve.concatenated_with_saturated(state.saturated_points)
        if len(whole) == 0:
            continue
        catalog = state.catalog
        if catalog is None and state.star_id in outside_rows:
            catalog = catalog_values_from_gaia(
                outside_rows[state.star_id], job_id, ra_deg=state.ra_deg, dec_deg=state.dec_deg
            )
        sky = SkyCoord(
            ra=state.ra_deg * u.deg,
            dec=state.dec_deg * u.deg,
            frame="icrs",
            obstime=Time(float(whole.time_utc[0]), format="unix", scale="utc"),
        )
        stars.append(
            StellarObject(
                id=state.star_id,
                name=state.name or state.star_id,
                sky=sky,
                sky_job_id=job_id,
                catalog=catalog,
                light_curve=(
                    build_time_series(
                        state.curve,
                        frames,
                        dict(meta),
                        saturated_points=state.saturated_points,
                        target_id=target_id,
                    )
                    if with_light_curve
                    else None
                ),
                photometry=build_photometry_summary(state, frames, session_frame_counts, job_id),
                variability=build_variability_records(state, frames, q_family),
            )
        )
    return stars
