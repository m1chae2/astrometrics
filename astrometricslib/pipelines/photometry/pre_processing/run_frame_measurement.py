"""Purpose: Measure every star of every frame of a run, with one pool.

Description: A photometry run measures tens of thousands of stars in each of
its frames, in one or more observing sessions. `measure_frame` measures the
stars of one frame at once (`batch_aperture_photometry.measure_frame_batch`,
or its GPU version) and hands back NumPy arrays in the order of the run's star
list. `measure_frames` runs all frames of all sessions:

* With one worker, or one frame, it measures in this process.
* With an NVIDIA card and CuPy, it measures in this process, one frame after
  the other. The card is used from one process only: each process that used
  CUDA would load its own copy of the driver and the card's memory.
* Otherwise it starts one pool of worker processes for the whole run
  (`utilities/parallel_batch.run_parallel_batch`) and hands each finished frame
  to the caller as it arrives, so the arrays of a frame are dropped as soon as
  the caller has taken them.

A frame with a `FrameCalibration` is measured on its calibrated pixels
(`pixel_calibration.calibrate_pixels`); saturation and the peak are still
judged on the raw ones.

A frame's work does not travel through the pool as arguments. The arguments of
a session (its star positions, neighbor list and detector noise) and of a
frame (its path and sky map) are written once to a folder, and a worker
reads them from there. Sending them with each frame would copy the whole star
list to the worker again for every frame.

Each star's circle starts where the frame's own sky map puts the star's sky
position. A star that is predicted to be faint is measured at that position
with no centroid refinement (`refine_centroid` is `False` for it): its own
centroid is mostly noise. A star the sky map cannot place gets zero flux and
zero error, like a star outside the frame.
"""

import logging
import math
import os
import pickle  # ruff: ignore[suspicious-pickle-import] -- only the run's own files, see `measure_frames`
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np

from astrometricslib._internal.drivers import gpu as gpu_driver
from astrometricslib._internal.drivers.fits_access import collapse_to_2d, read_header_and_data
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.observatory_site import ObservatorySite
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_abandonment import raise_if_abandoned
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.photometry.pre_processing.batch_aperture_photometry import (
    FrameBatchMeasurement,
    measure_frame_batch,
)
from astrometricslib.pipelines.photometry.pre_processing.detector_noise import DetectorNoise
from astrometricslib.pipelines.photometry.pre_processing.frame_mapping import FrameMapping
from astrometricslib.pipelines.photometry.pre_processing.frame_photometry import (
    ObservationTimeError,
    _read_exposure_seconds,
    compute_frame_airmass,
    read_observation_time,
)
from astrometricslib.pipelines.photometry.pre_processing.gpu_aperture_photometry import (
    measure_frame_batch_preferring_gpu,
)
from astrometricslib.pipelines.photometry.pre_processing.pixel_calibration import (
    FrameCalibration,
    calibrate_pixels,
)
from astrometricslib.pipelines.shared.neighbor_masking import NeighborField
from astrometricslib.utilities.concurrency import resolve_worker_counts
from astrometricslib.utilities.parallel_batch import BatchRunSummary, run_parallel_batch

__all__ = [
    "MAXIMUM_FRAME_CENTROID_OFFSET_PX",
    "MINIMUM_SIGNAL_TO_NOISE_TO_REFINE_CENTROID",
    "FrameJob",
    "FrameMeasurement",
    "SessionMeasurementSetup",
    "configured_worker_count",
    "gpu_will_measure",
    "measure_frame",
    "measure_frames",
]

logger = logging.getLogger(__name__)

# A star is re-centered on its own centroid only when its signal-to-noise in
# the reference frame (net flux over its flux error, in the aperture) is at
# least this. The centroid of a star is uncertain by about its width over its
# signal-to-noise: with a width (sigma) of 1.3 px, a signal-to-noise of 10
# gives 0.13 px. That is the size of the error the frame's sky map already
# has (0.07 to 0.31 px against Siril's own per-frame solutions), so below
# this a centroid adds noise as often as it removes error. It is a design
# estimate, not varied. Without refinement the star is measured where the sky
# map puts it.
MINIMUM_SIGNAL_TO_NOISE_TO_REFINE_CENTROID = TunedParameter(
    name="photometry.minimum_signal_to_noise_to_refine_centroid",
    default=10.0,
    unit="signal-to-noise",
    description="Smallest reference-frame signal-to-noise at which a star is re-centered.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D40",
)

# The largest typical move a frame's re-centered stars may make from where the
# frame's sky map puts them. The typical move is the median over the frame's
# re-centered stars. When the sky map is right, a star's own centroid lies
# close to it: the maps agree with the stars' own centers to a median of 0.07
# to 0.31 px, and on M 27 and M 13 the frames' medians were 0.17 to
# 0.43 px (51 + 41 frames, ZWO ASI533MM). One M 27 frame (2026-10-02, frame
# 092) showed every bright star twice, about 5 px apart (a jolt during the
# exposure); the box centroid of each star fell between the two images, a
# median 1.10 px from the map. Re-centering such a frame is wrong for
# every star: those near the per-star limit of 1.5 px (`MAX_CENTROID_SHIFT_PX`)
# were moved and the rest were not, so one frame held two different
# apertures. 0.75 px is half the per-star limit and 1.7 times the largest
# ordinary frame, so a frame above it keeps its sky map's positions for every
# star. It stands for a quarter of a star width (0.75 px at the reference
# setup's 3 px width) and follows the measured star width. A design estimate
# from two targets, not varied.
MAXIMUM_FRAME_CENTROID_OFFSET_PX = TunedParameter(
    name="photometry.maximum_frame_centroid_offset_px",
    default=factor_for(0.75, RunBasis.STAR_WIDTH_PX),
    reference_value=0.75,
    unit="× star width",
    description="Largest median move of a frame's re-centered stars before the frame is not re-centered.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="PHO-D40",
)

# Where a star goes when the frame's sky map cannot place it. It is far outside
# any frame, so the batch measures nothing and gives it zero flux and error.
_OFF_THE_FRAME_PX = -1.0e6

# The status a worker reports for a frame it could not use because the capture
# time is missing, and the one for any other failure.
_STATUS_SUCCESS = "success"
_STATUS_REJECTED = "skipped"
_STATUS_FAILED = "failed"


@dataclass(frozen=True, eq=False)
class SessionMeasurementSetup:
    """What every frame of one session shares.

    Attributes
    ----------
    right_ascension_deg, declination_deg : `numpy.ndarray`
        The sky position of each star at the session's reference frame, in
        degrees, in the order of the run's star list.
    refine_centroid : `numpy.ndarray`
        `True` for a star whose circle is re-centered on its own centroid.
    reference_neighbors : `NeighborField` or `None`
        The stars the reference frame detected, in its own pixels. Each frame
        moves them through its sky map.
    saturation_threshold_adu : `float`
        A pixel at or above this counts as saturated.
    noise : `DetectorNoise`
        The gain and read noise behind the flux errors.
    observatory_site : `ObservatorySite` or `None`
        The configured observatory. A frame whose header names no site gets
        its airmass worked out from this one. `None` when none is configured,
        in which case such a frame falls back to its header's airmass cards.
    """

    right_ascension_deg: np.ndarray
    declination_deg: np.ndarray
    refine_centroid: np.ndarray
    reference_neighbors: NeighborField | None
    saturation_threshold_adu: float
    noise: DetectorNoise
    observatory_site: ObservatorySite | None = None


@dataclass(frozen=True, eq=False)
class FrameJob:
    """One frame to measure.

    Attributes
    ----------
    path : `str`
        The raw frame.
    session_index : `int`
        Which session's setup the frame uses.
    slot : `int`
        The frame's place among its session's frames.
    mapping : `FrameMapping`
        The session's reference frame's sky map and this frame's.
    moved_sky : `tuple` or `None`
        ``(indices, ra_deg, dec_deg)``: the sky positions, on this frame's
        date, of the stars that move (the Gaia stars outside the stack's
        area). Their positions replace the setup's. `None` when no star moves.
    calibration : `FrameCalibration` or `None`
        The master frames that calibrate this frame. `None` measures the raw
        pixels.
    """

    path: str
    session_index: int
    slot: int
    mapping: FrameMapping
    moved_sky: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None
    calibration: FrameCalibration | None = None


@dataclass(frozen=True, eq=False)
class FrameMeasurement:
    """The measurements of every star of one frame, in the run's star order.

    Attributes
    ----------
    timestamp : `datetime`
        The exposure start in UTC.
    exposure_s : `float`
        The exposure time that turned ADU into ADU per second.
    airmass : `float`
        The airmass of the frame, NaN when it could not be found.
    flux_per_s, flux_error_per_s : `numpy.ndarray`
        The sky-subtracted flux of the calibrated pixels and its 1-sigma
        error, in ADU per second.
    is_saturated : `numpy.ndarray`
        `True` where the circle holds saturated pixels.
    peak_adu : `numpy.ndarray`
        The largest raw pixel of each circle, in ADU (NaN when not measured).
    centroid_attempted, centroid_refined : `numpy.ndarray`
        Where the centroid was tried, and where it was accepted.
    aperture_x_px, aperture_y_px : `numpy.ndarray`
        Where each star's circle sat, in this frame's pixels (0-based): its
        own centroid where one was accepted, otherwise the place the sky map
        gives; NaN where the star was not measured.
    centroid_offset_px : `numpy.ndarray`
        Where a centroid was accepted, how far it lies from the sky map's
        position, in pixels; NaN elsewhere.
    nearest_neighbor_distance_px, nearest_neighbor_flux_ratio : `numpy.ndarray`
        The nearest other star and its peak over the star's, in this frame.
    masked_sky_fraction, crowded : `numpy.ndarray`
        The share of the sky ring masked, and whether the star is crowded.
    """

    timestamp: datetime
    exposure_s: float
    airmass: float
    flux_per_s: np.ndarray
    flux_error_per_s: np.ndarray
    is_saturated: np.ndarray
    peak_adu: np.ndarray
    centroid_attempted: np.ndarray
    centroid_refined: np.ndarray
    aperture_x_px: np.ndarray
    aperture_y_px: np.ndarray
    centroid_offset_px: np.ndarray
    nearest_neighbor_distance_px: np.ndarray
    nearest_neighbor_flux_ratio: np.ndarray
    masked_sky_fraction: np.ndarray
    crowded: np.ndarray


def configured_worker_count() -> int:
    """Give the number of worker processes photometry can use.

    Returns
    -------
    count : `int`
        The configured number of workers per job, checked against this
        computer's CPUs and free memory (`resolve_worker_counts`).
    """
    return resolve_worker_counts("1", get_configuration().get_workers_per_job()).inner_worker_count


def gpu_will_measure() -> bool:
    """Say whether this run measures on a graphics card.

    Returns
    -------
    on_gpu : `bool`
        `True` when CuPy imports and the driver reports a CUDA device.
    """
    return gpu_driver.HAS_CUPY and gpu_driver.count_cuda_devices() > 0


def _expected_pixels(job: FrameJob, setup: SessionMeasurementSetup) -> tuple[np.ndarray, np.ndarray]:
    """Say where the frame's sky map puts every star.

    Parameters
    ----------
    job : `FrameJob`
        The frame, with its sky map and any moved stars.
    setup : `SessionMeasurementSetup`
        The session's star positions.

    Returns
    -------
    x, y : `numpy.ndarray`
        Pixel columns and rows (0-based), NaN where the map cannot place a
        star.
    """
    right_ascension = setup.right_ascension_deg
    declination = setup.declination_deg
    if job.moved_sky is not None:
        indices, moved_ra, moved_dec = job.moved_sky
        right_ascension = right_ascension.copy()
        declination = declination.copy()
        right_ascension[indices] = moved_ra
        declination[indices] = moved_dec
    pixels = job.mapping.frame_wcs.all_world2pix(
        np.column_stack([right_ascension, declination]), 0, quiet=True
    )
    pixels = np.asarray(pixels, dtype=float)
    return pixels[:, 0], pixels[:, 1]


def frame_centroids_are_biased(
    batch: FrameBatchMeasurement, expected_x: np.ndarray, expected_y: np.ndarray
) -> bool:
    """Say whether the stars' own centroids disagree with the frame's sky map.

    Parameters
    ----------
    batch : `FrameBatchMeasurement`
        The frame measured with re-centering.
    expected_x, expected_y : `numpy.ndarray`
        Where the frame's sky map puts each star, in pixels.

    Returns
    -------
    biased : `bool`
        `True` when the median move of the re-centered stars is more than
        `MAXIMUM_FRAME_CENTROID_OFFSET_PX`. The sky map is better than a
        centroid that every star shares the same fault in, so the frame's stars
        are then measured where the map puts them.
    """
    refined = batch.centroid_refined & np.isfinite(expected_x) & np.isfinite(expected_y)
    if not refined.any():
        return False
    moves = np.hypot(batch.x[refined] - expected_x[refined], batch.y[refined] - expected_y[refined])
    return bool(np.median(moves) > resolve(MAXIMUM_FRAME_CENTROID_OFFSET_PX).value)


def measure_frame(job: FrameJob, setup: SessionMeasurementSetup, *, use_gpu: bool = False) -> dict[str, Any]:
    """Measure every star of one frame.

    Parameters
    ----------
    job : `FrameJob`
        The frame.
    setup : `SessionMeasurementSetup`
        What the frame's session shares.
    use_gpu : `bool`, optional
        Measure on the card when there is one (see
        `measure_frame_batch_preferring_gpu`). Only the process that owns the
        card may set it. Without it the frame is measured on the CPU.

    Returns
    -------
    outcome : `dict`
        ``status``: ``"success"`` with the `FrameMeasurement` under
        ``measurement``; ``"skipped"`` with the reason under ``error`` when
        the frame's capture time is missing or unreadable; ``"failed"`` with
        ``error`` when the frame could not be read or measured.
    """
    try:
        header, raw = read_header_and_data(job.path, first_hdu_only=True)
        if raw is None:
            return {"status": _STATUS_FAILED, "error": "the frame holds no image"}
        try:
            timestamp = read_observation_time(header)
        except ObservationTimeError as time_error:
            logger.warning("Rejecting %s: %s", job.path, time_error)
            return {"status": _STATUS_REJECTED, "error": str(time_error)}
        airmass = compute_frame_airmass(header, setup.observatory_site)
        exposure_s = _read_exposure_seconds(header)
        raw_pixels = collapse_to_2d(np.asarray(raw))
        calibrated = calibrate_pixels(raw_pixels, job.calibration, np.float32 if use_gpu else np.float64)

        expected_x, expected_y = _expected_pixels(job, setup)
        placed = np.isfinite(expected_x) & np.isfinite(expected_y)
        neighbors = None
        reference_neighbors = setup.reference_neighbors
        if reference_neighbors is not None and len(reference_neighbors.positions):
            neighbors = reference_neighbors.moved(job.mapping.predict_many(reference_neighbors.positions))
        measure = measure_frame_batch_preferring_gpu if use_gpu else measure_frame_batch
        placed_x = np.where(placed, expected_x, _OFF_THE_FRAME_PX)
        placed_y = np.where(placed, expected_y, _OFF_THE_FRAME_PX)
        refine = setup.refine_centroid & placed
        # A calibrated frame is measured with its raw pixels beside it, for
        # the saturation and peak tests, and with its flat, for the gain at
        # each star.
        calibration_arguments: dict[str, Any] = {}
        if job.calibration is not None:
            calibration_arguments = {
                "raw": raw_pixels,
                "flat": calibrated.flat,
                "dark_current_e_per_pixel": calibrated.dark_current_adu * setup.noise.gain_e_per_adu,
            }
        batch: FrameBatchMeasurement = measure(
            calibrated.pixels,
            placed_x,
            placed_y,
            refine,
            saturation_threshold_adu=setup.saturation_threshold_adu,
            noise=setup.noise,
            neighbors=neighbors,
            **calibration_arguments,
        )
        if frame_centroids_are_biased(batch, expected_x, expected_y):
            logger.warning(
                "%s: the stars' own centroids lie far from the sky map's positions "
                "(a double or smeared image?); measuring every star at the sky map's position",
                job.path,
            )
            batch = measure(
                calibrated.pixels,
                placed_x,
                placed_y,
                np.zeros_like(refine),
                saturation_threshold_adu=setup.saturation_threshold_adu,
                noise=setup.noise,
                neighbors=neighbors,
                **calibration_arguments,
            )
    except Exception as error:
        logger.exception("Error processing %s", job.path)
        return {"status": _STATUS_FAILED, "error": str(error)}

    measured = batch.was_measured & placed
    refined = batch.centroid_refined & measured
    offsets = np.full(placed.shape, np.nan)
    offsets[refined] = np.hypot(
        batch.x[refined] - expected_x[refined], batch.y[refined] - expected_y[refined]
    )
    return {
        "status": _STATUS_SUCCESS,
        "measurement": FrameMeasurement(
            timestamp=timestamp,
            exposure_s=exposure_s,
            airmass=math.nan if airmass is None else float(airmass),
            flux_per_s=np.where(measured, batch.flux_adu / exposure_s, 0.0),
            flux_error_per_s=np.where(measured, batch.flux_error_adu / exposure_s, 0.0),
            is_saturated=batch.is_saturated & measured,
            peak_adu=np.where(measured, batch.peak_adu, np.nan),
            centroid_attempted=setup.refine_centroid & placed,
            centroid_refined=refined,
            aperture_x_px=np.where(measured, batch.x, np.nan),
            aperture_y_px=np.where(measured, batch.y, np.nan),
            centroid_offset_px=offsets,
            nearest_neighbor_distance_px=batch.nearest_neighbor_distance_px,
            nearest_neighbor_flux_ratio=batch.nearest_neighbor_flux_ratio,
            masked_sky_fraction=batch.masked_sky_fraction,
            crowded=batch.crowded,
        ),
    }


_SESSION_SETUPS: dict[tuple[str, int], SessionMeasurementSetup] = {}
"""The setups a worker process has read, so a session's file is read once."""


def measure_frame_job(item_id: str, run_directory: str) -> dict[str, Any]:
    """Measure one frame in a worker process, reading its arguments from disk.

    Parameters
    ----------
    item_id : `str`
        ``"<session index>:<slot>"``, the name of the frame's job file.
    run_directory : `str`
        The folder `measure_frames` wrote the session and job files to.

    Returns
    -------
    outcome : `dict`
        The outcome of `measure_frame` (on the CPU).
    """
    session_index, slot = (int(part) for part in item_id.split(":"))
    with open(os.path.join(run_directory, f"job_{session_index}_{slot}.pkl"), "rb") as job_file:
        job: FrameJob = pickle.load(job_file)  # ruff: ignore[suspicious-pickle-usage] -- written by the parent
    cache_key = (run_directory, session_index)
    if cache_key not in _SESSION_SETUPS:
        _SESSION_SETUPS.clear()
        with open(os.path.join(run_directory, f"session_{session_index}.pkl"), "rb") as session_file:
            _SESSION_SETUPS[cache_key] = pickle.load(session_file)  # ruff: ignore[suspicious-pickle-usage] -- written by the parent
    return measure_frame(job, _SESSION_SETUPS[cache_key])


def measure_frames(
    jobs: Sequence[FrameJob],
    setups: Sequence[SessionMeasurementSetup],
    *,
    max_workers: int,
    on_outcome: Callable[[FrameJob, dict[str, Any]], None],
) -> BatchRunSummary | None:
    """Measure the frames of every session, handing over each result.

    Parameters
    ----------
    jobs : `Sequence` [`FrameJob`]
        Every frame of the run, of every session.
    setups : `Sequence` [`SessionMeasurementSetup`]
        What each session shares, by `FrameJob.session_index`.
    max_workers : `int`
        How many worker processes the pool may start (see
        `resolve_worker_counts`). With 1, or one frame, the frames are measured
        in this process.
    on_outcome : `Callable`
        Called once per frame with the job and the outcome of `measure_frame`.
        The outcome's `FrameMeasurement` is dropped after the call, so the
        caller keeps what it needs.

    Returns
    -------
    summary : `BatchRunSummary` or `None`
        The pool's summary, or `None` when the frames were measured in this
        process. A cancelled job stops the run at the next frame.
    """
    if not jobs:
        return None
    on_gpu = gpu_will_measure()
    if on_gpu or max_workers <= 1 or len(jobs) == 1:
        for job in jobs:
            raise_if_abandoned()
            outcome = measure_frame(job, setups[job.session_index], use_gpu=on_gpu)
            on_outcome(job, outcome)
        return None

    jobs_by_item = {f"{job.session_index}:{job.slot}": job for job in jobs}
    with tempfile.TemporaryDirectory(prefix="photometry_run_") as run_directory:
        for session_index in sorted({job.session_index for job in jobs}):
            with open(os.path.join(run_directory, f"session_{session_index}.pkl"), "wb") as session_file:
                pickle.dump(setups[session_index], session_file, protocol=pickle.HIGHEST_PROTOCOL)
        for job in jobs:
            with open(
                os.path.join(run_directory, f"job_{job.session_index}_{job.slot}.pkl"), "wb"
            ) as job_file:
                pickle.dump(job, job_file, protocol=pickle.HIGHEST_PROTOCOL)

        def hand_over(item_id: str, outcome: dict[str, Any], _done: int, _total: int) -> None:
            """Pass one finished frame to the caller, then drop its arrays.

            Parameters
            ----------
            item_id : `str`
                The frame's item name.
            outcome : `dict`
                The worker's outcome.
            _done, _total : `int`
                The pool's own counts, unused.
            """
            on_outcome(jobs_by_item[item_id], outcome)
            outcome.pop("measurement", None)

        return run_parallel_batch(
            list(jobs_by_item),
            measure_frame_job,
            (run_directory,),
            max_workers=max_workers,
            on_item_complete=hand_over,
            # A worker is reused for every frame of the run. The default (5
            # frames) would start a new process, and import the libraries
            # again (about 2.5 s), many times in a run.
            max_tasks_per_child=len(jobs),
        )
