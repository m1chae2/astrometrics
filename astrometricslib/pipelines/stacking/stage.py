"""Tools for combining (stacking) many images into one.

This file handles running the external stacking software (Siril)
and checking the quality of the final stacked images.
"""

import logging
import os
import sqlite3
from collections.abc import Callable
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Any

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.drivers.interfaces.stacking_driver import PUT_BACK_NOTES_KEY
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.errors import AstrometricsError, ConflictError
from astrometricslib.foundation.jobs.runner import current_job_id
from astrometricslib.foundation.run_abandonment import raise_if_abandoned
from astrometricslib.foundation.unsaved_run import in_unsaved_run
from astrometricslib.models.quality.gate_result import GateResult
from astrometricslib.models.target import Stack, Target
from astrometricslib.pipelines.shared.filter_selection import frame_filter_name
from astrometricslib.pipelines.shared.header_wcs import celestial_wcs
from astrometricslib.pipelines.shared.stack_entries import stack_entry_for_path
from astrometricslib.pipelines.stacking.calibration_health import measure_calibration_health
from astrometricslib.pipelines.stacking.frame_screening import screen_frames
from astrometricslib.pipelines.stacking.fwhm_sampling import measure_fwhm_degradation, stored_frame_widths
from astrometricslib.pipelines.stacking.post_processing.stack_membership import stack_candidate_frames
from astrometricslib.pipelines.stacking.registration_records import (
    check_spectral_registration_quality,
    update_frame_registration_results,
)
from astrometricslib.pipelines.stacking.stack_run_context import StackRun
from astrometricslib.pipelines.stacking.stage_progress import (
    CHOOSE_FRAMES_STAGE,
    PREPARE_STAGE,
    PREVIEW_STAGE,
    QUALITY_STAGE,
    SCREEN_FRAMES_STAGE,
    STACKING_STAGE,
    SUMMARIZE_STAGE,
    begin_stage,
    finish_stages,
    skip_remaining_stages,
    skip_stage,
    track_stages,
)
from astrometricslib.utilities.exceptions import DATA_ERRORS
from astrometricslib.utilities.frame_identity import mid_exposure_timestamp
from astrometricslib.utilities.target_object_category import target_category

if TYPE_CHECKING:
    from astrometricslib.models.quality.quality_summary import StackQualitySummary
    from astrometricslib.pipelines.stacking.frame_measurement_run import FrameQualityRecording

logger = logging.getLogger(__name__)


def stack_frames(
    target: Target,
    log_file: str | None = None,
    frames_to_stack: list[Any] | None = None,
    rejection_sigma: tuple[float, float] | None = None,
    filter_wfwhm: str | None = None,
    filter_round: str | None = None,
    stack_weight: str | None = None,
    generate_rejmap: bool | None = None,
    output_file: str | None = None,
    job_id: str | None = None,
    force: bool = False,
    preview_settings: Any | None = None,
    drivers: Drivers | None = None,
    measured_at: datetime | None = None,
    quality_recording: FrameQualityRecording | None = None,
    make_preview: bool = True,
    on_unchanged: Callable[[], None] | None = None,
) -> str | None:
    """Run the main stacking process using the ImageProcessing driver.

    This function combines many individual pictures (sub-exposures) into one
    master image. Adding the images together makes the real stars and galaxies
    brighter, while randomly occurring noise (like camera read noise or heat
    noise) tends to cancel itself out. Before combining the images, we also
    use rejection algorithms to find and throw out temporary artifacts like
    satellite trails, cosmic rays, and hot pixels.

    Parameters
    ----------
    target : Target
        The astronomical target to stack.
    log_file : `str` or `None`, optional
        Where to save the output text from Siril.
    frames_to_stack : `list` of `Any` or `None`, optional
        A specific list of images to use. If None, it uses all images from the
        target.
    rejection_sigma : `tuple` of (`float`, `float`) or `None`, optional
        How strict the rejection algorithm should be (lower, upper limits).
    filter_wfwhm : `str` or `None`, optional
        A rule to throw out blurry images.
    filter_round : `str` or `None`, optional
        A rule to throw out images where stars aren't round.
    stack_weight : `str` or `None`, optional
        How to weight the images when combining them.
    generate_rejmap : `bool` or `None`, optional
        Whether to save a picture showing exactly which pixels were thrown out.
    output_file : `str` or `None`, optional
        Where to save the final stacked image.
    job_id : `str` or `None`, optional
        The tracked job this stack is running under, if any -- recorded
        as this run's IVOA provenance Activity when given.
    force : `bool`, optional
        Rebuild the stack even when its frames, calibration frames and
        settings are the same as when the stack on disk was made. Without
        it (and with the setting ``skip_unchanged_stacks_enabled`` on), an
        unchanged stack is kept and its path returned (see
        `stack_inputs.py`).
    preview_settings : `PreviewSettings` or `None`, optional
        Choices for this run's preview picture that replace the saved
        settings (see `stack_preview.PreviewSettings`).
    drivers : `Drivers` or `None`, optional
        The stacking program to use. Left out, it is Siril.
    measured_at : `datetime` or `None`, optional
        When the stack started, with a time zone. The frame quality rows the
        stage stores carry it. Pipeline code does not read the clock, so the
        caller supplies it.
    quality_recording : `FrameQualityRecording` or `None`, optional
        The configuration and the shared calibration library, from the caller,
        for the frame quality rows. The stage stores them only for an imaging
        stack with the set-aside step turned on, and only when both this and
        ``measured_at`` are given. Left out (tests), none are stored.
    make_preview : `bool`, optional
        Make the stack's preview picture too (on by default, as the batch
        does). The public stacking run turns it off, because the
        enhancement pipeline makes the picture.
    on_unchanged : `Callable`, optional
        Called when the stack was skipped as unchanged.

    Returns
    -------
    stacked_path : `str` or `None`
        The location of the new stacked image, or None if it failed. For a
        stack that was skipped as unchanged, the location of the stack that
        is already there.

    Notes
    -----
    A `ConflictError` is raised when the target has no frames to stack, mixes
    spectral and standard imaging frames, or has frames from more than one
    camera or more than one optic.
    A `ProcessingError` is raised when no usable frames are left after
    filtering out mismatched or bad frames.

    The work is a short list of named steps over one `StackRun`. The order of
    the steps matters: later steps read what earlier ones found, and several
    move files or store rows. The comments below name what each step adds.
    """
    run = StackRun(
        target,
        log_file,
        frames_to_stack,
        rejection_sigma,
        filter_wfwhm,
        filter_round,
        stack_weight,
        generate_rejmap,
        output_file,
        job_id,
        force,
        preview_settings,
        drivers,
        measured_at,
        quality_recording,
        make_preview=make_preview,
    )
    # Each `begin_stage` writes one "Stage N of M" line to the job's log and
    # moves the job's progress (see `stage_progress.py`).
    with track_stages():
        begin_stage(CHOOSE_FRAMES_STAGE, "choosing the frames to stack")
        _choose_frames(run)  # run.target_frames
        _check_frame_types(run)  # run.has_spectral
        _name_output_file(run)  # run.stack_file
        begin_stage(
            SCREEN_FRAMES_STAGE,
            f"checking {len(run.target_frames)} frames before stacking (gain, clouds, trailing, sky)",
        )
        _screen_frames(run)  # run.target_frames, excluded_frames, gate_results, background_split
        begin_stage(
            PREPARE_STAGE, "preparing the stack settings and checking whether the stack is up to date"
        )
        _prepare_stack(run)  # run.engine, stack_weight, expected_path, inputs_record
        if _stack_is_unchanged(run):
            if on_unchanged is not None:
                on_unchanged()
            # An up-to-date stack made before the solution was saved still
            # needs one for the viewer's star names.
            _save_stack_plate_solution(run, run.stacked_path)
            was_turned = _turn_stack_north_up(run, run.stacked_path)
            if run.make_preview:
                _remake_preview_if_out_of_date(
                    run, "the stack was turned so that north is near the top" if was_turned else None
                )
            else:
                skip_remaining_stages("the stack is already up to date")
            finish_stages()
            return run.stacked_path
        begin_stage(
            STACKING_STAGE,
            f"calibrating, aligning and stacking {len(run.target_frames)} frames in Siril",
        )
        _run_stacking_engine(run)  # run.stacked_path, diagnostics
        begin_stage(SUMMARIZE_STAGE, "trimming the stack edges and summarizing the stack")
        _trim_stack_edges(run)  # run.crop_offset, excluded_frames
        raise_if_abandoned()
        summary = _summarize_stack(run)
        if run.stacked_path:
            _finish_made_stack(run, run.stacked_path, summary)
        else:
            skip_remaining_stages("Siril made no stack")
        finish_stages()
    return run.stacked_path


def _choose_frames(run: StackRun) -> None:
    """Pick the frames to stack and check they share camera, optic and filter.

    Sets ``run.target_frames``. The target's stacked, starless and star-mask
    pictures are never stacked.

    Parameters
    ----------
    run : `StackRun`
        The run. Updated in place.

    Raises
    ------
    ConflictError
        If there are no frames, or they come from more than one camera,
        more than one optic (focal length) or more than one filter.
    """
    if run.frames_to_stack is not None:
        run.target_frames = run.frames_to_stack
    else:
        run.target_frames = [
            f
            for f in run.target.frames
            if not any(k in f.path.lower() for k in ("_stacked", "starless", "starmask"))
        ]

    if not run.target_frames:
        raise ConflictError("Target has no frames available to stack.")

    # Frames from different cameras cannot be stacked together. Without this
    # check the gain filter in the screening step would keep whichever camera
    # had more frames. One camera through two optics is refused too: its
    # frames have two image scales, and the exposure grouping would otherwise
    # stack each optic as a group and combine them.
    from astrometricslib.pipelines.shared.camera_selection import ensure_single_camera
    from astrometricslib.pipelines.shared.optic_selection import ensure_single_optic

    ensure_single_camera(run.target_frames)
    ensure_single_optic(run.target_frames)


def _check_frame_types(run: StackRun) -> None:
    """Check that the frames are all spectral or all standard imaging.

    Sets ``run.has_spectral``.

    Parameters
    ----------
    run : `StackRun`
        The run. Updated in place.

    Raises
    ------
    ConflictError
        If spectral and standard frames are mixed, or the frames come from
        more than one filter.
    """
    from astrometricslib.pipelines.shared.filter_selection import ensure_single_filter
    from astrometricslib.pipelines.shared.frame_grouping import frame_is_spectral

    has_spectral = any(frame_is_spectral(f) for f in run.target_frames)
    has_standard = any(not frame_is_spectral(f) for f in run.target_frames)
    if has_spectral and has_standard:
        raise ConflictError(
            "Target contains a mixed set of spectral ('SPEC') and standard imaging frames. "
            "Stacking mixed frame types is not permitted."
        )
    ensure_single_filter(run.target_frames)
    run.has_spectral = has_spectral


def _name_output_file(run: StackRun) -> None:
    """Give the stack a file name when the caller did not.

    The name holds the target, the filter and, when the target has stacks
    for several optical set-ups, a tag for this set-up. Sets
    ``run.stack_file`` (the caller's ``output_file`` when it gave one).

    Parameters
    ----------
    run : `StackRun`
        The run. Updated in place.
    """
    if run.output_file is not None:
        run.stack_file = run.output_file
        return
    safe_target_id = run.target.id.replace(" ", "_")
    filter_tag = None
    if run.has_spectral:
        filter_tag = "SPEC"
    else:
        filter_names = {frame.capture.filter.name.upper() for frame in run.target_frames}
        if len(filter_names) == 1:
            filter_tag = next(iter(filter_names))

    if filter_tag:
        canonical_mapping = {
            "LUMINANCE": "L",
            "RED": "R",
            "GREEN": "G",
            "BLUE": "B",
            "STAR ANALYZER 200": "SPEC",
            "SPECTROSCOPY": "SPEC",
        }
        filter_tag = canonical_mapping.get(filter_tag, filter_tag)
        output_file = f"{safe_target_id}_{filter_tag}_Stacked.fits"
    else:
        output_file = f"{safe_target_id}_Stacked.fits"

    configuration_tag = _disambiguating_configuration_tag(run.target, run.target_frames)
    if configuration_tag:
        output_file = output_file.removesuffix(".fits") + f"_{configuration_tag}.fits"
    run.stack_file = output_file


def _screen_frames(run: StackRun) -> None:
    """Leave out the frames that would harm the stack.

    The checks are in `frame_screening.py`. They may move bad frames out of
    the target's folder and store frame quality rows. Sets
    ``run.offered_frames`` and ``run.frames_submitted``, and replaces
    ``run.target_frames`` with the frames that pass.

    Parameters
    ----------
    run : `StackRun`
        The run. Updated in place.

    Notes
    -----
    A `ProcessingError` is raised when a check leaves no frames.
    """
    run.offered_frames = list(run.target_frames)
    run.frames_submitted = len(run.target_frames)
    screening = screen_frames(
        run.target, run.target_frames, run.has_spectral, run.measured_at, run.quality_recording
    )
    run.target_frames = screening.frames
    run.excluded_frames = screening.excluded_frames
    run.gate_results = screening.gate_results
    run.background_split = screening.background_split
    run.put_back_notes = [
        f"{os.path.basename(failure.path)}: {failure.reason}" for failure in screening.put_back_failures
    ]
    logger.info("Frame checks done: %d of %d frames kept.", len(run.target_frames), run.frames_submitted)


def _prepare_stack(run: StackRun) -> None:
    """Choose the stacking program and weighting, and build the inputs record.

    The inputs record holds the frames, calibration frames, settings and
    stacking code (see `stack_inputs.py`). The next step compares it with the
    record of the stack on disk. Sets ``run.engine``, ``run.stack_weight``,
    ``run.expected_path`` and ``run.inputs_record``.

    Parameters
    ----------
    run : `StackRun`
        The run. Updated in place.
    """
    from astrometricslib.pipelines.stacking.pre_processing.stack_inputs import build_stack_inputs_record
    from astrometricslib.pipelines.stacking.stack_settings import choose_weight_for_frames

    run.engine = (run.drivers or Drivers()).stacking_or_default()
    run.stack_weight = choose_weight_for_frames(
        run.target_frames, run.stack_weight, get_configuration(), is_spectral=run.has_spectral
    )
    run.expected_path = _expected_stack_path(run.target.id, run.stack_file)
    run.inputs_record = build_stack_inputs_record(
        run.target_frames,
        get_configuration(),
        {
            "rejection_sigma": run.rejection_sigma,
            "filter_wfwhm": run.filter_wfwhm,
            "filter_round": run.filter_round,
            "stack_weight": run.stack_weight,
            "generate_rejmap": run.generate_rejmap,
            "is_spectral": run.has_spectral,
        },
    )


def _stack_is_unchanged(run: StackRun) -> bool:
    """Say whether the stack on disk can be kept as it is.

    A stack that would come out the same is skipped: the same frames, the same
    calibration frames, the same settings and the same stacking code as when
    the stack on disk was made (see `stack_inputs.py`). Adding frames to one
    filter then leaves the target's other stacks alone. When the stack is
    skipped, ``run.stacked_path`` is set to the stack that is already there.

    Parameters
    ----------
    run : `StackRun`
        The run. Updated in place when the stack is skipped.

    Returns
    -------
    unchanged : `bool`
        `True` when the stack is kept and the run is over.
    """
    from astrometricslib.pipelines.stacking.pre_processing.stack_inputs import decide_whether_to_restack

    decision = decide_whether_to_restack(
        run.expected_path,
        run.inputs_record,
        force=run.force,
        enabled=get_configuration().get_skip_unchanged_stacks_enabled(),
    )
    if decision.skip:
        logger.info(
            "Skipping the stack of '%s' at %s: its frames, calibration frames, master calibration "
            "recipes, stacking settings and stacking code are the same as when it was made. "
            "Pass force=True to rebuild it.",
            run.target.id,
            run.expected_path,
        )
        _record_unchanged_stack(run.target, run.target_frames, run.expected_path, run.has_spectral)
        run.stacked_path = run.expected_path
        return True
    if os.path.isfile(run.expected_path):
        logger.info("Rebuilding the stack of '%s': %s.", run.target.id, "; ".join(decision.reasons))
    return False


def _run_stacking_engine(run: StackRun) -> None:
    """Stack the frames with the stacking program.

    `run_stack` adds two safeguards for spectroscopy: frames of different
    exposure lengths are stacked one length at a time and then combined, and a
    registration that loses too many frames is retried with a different star
    detection. A restack overwrites the stack file. The old stack and its
    pictures wait in a staging folder until the new stack exists; if the
    restack fails, they go back where they were. Sets ``run.staging``,
    ``run.stacked_path`` and ``run.diagnostics``.

    Parameters
    ----------
    run : `StackRun`
        The run. Updated in place.

    Raises
    ------
    RuntimeError
        If the stack was not prepared first.

    Notes
    -----
    `RunAbandonedError` is raised if the caller gave up on the stack while
    it ran.
    """
    from astrometricslib.pipelines.stacking.stack_runner import run_stack

    if run.engine is None:
        raise RuntimeError("The stack must be prepared before the stacking program runs.")
    run.staging = _archive_stack_before_restack(run.target.id, run.stack_file)
    try:
        run.stacked_path, run.diagnostics = run_stack(
            run.engine,
            run.target_frames,
            run.target.id,
            run.stack_file,
            run.log_file,
            run.has_spectral,
            job_id=run.job_id,
            drivers=run.drivers,
            rejection_sigma=run.rejection_sigma,
            filter_wfwhm=run.filter_wfwhm,
            filter_round=run.filter_round,
            stack_weight=run.stack_weight,
            generate_rejmap=run.generate_rejmap,
        )
        # A caller that gave up on this stack must not see it go on to trim,
        # summarize or record a stack. The restore below puts the old
        # stack back.
        raise_if_abandoned()
    except BaseException:
        _finish_stack_archive(run.staging, run.stack_file, run.target.id, kept=False)
        raise
    _finish_stack_archive(run.staging, run.stack_file, run.target.id, kept=bool(run.stacked_path))
    logger.info("Siril stack finished." if run.stacked_path else "Siril produced no stack.")


def _trim_stack_edges(run: StackRun) -> None:
    """Trim the thin edges of the stack, and list the corrupt frames.

    Frames shift between nights, so the edges of a stack of several nights
    are covered by fewer frames and are noisier. Trim them off. A stack
    with well covered edges, or whose frame shifts are not known, stays as
    it is. It runs before the stack is
    measured and pictured, so both describe the trimmed stack. Sets
    ``run.crop_offset`` and adds the corrupt frames to
    ``run.excluded_frames``.

    Parameters
    ----------
    run : `StackRun`
        The run. Updated in place.
    """
    from astrometricslib.models.quality.quality_summary import ExcludedFrame
    from astrometricslib.pipelines.stacking.stack_settings import trim_noisy_stack_edges

    run.crop_offset = trim_noisy_stack_edges(
        run.stacked_path, get_configuration(), is_spectral=run.has_spectral, diagnostics=run.diagnostics
    )
    run.excluded_frames.extend(
        ExcludedFrame(path=path, reason="corrupt or unreadable FITS file")
        for path in run.diagnostics.get("corrupt_frames_skipped", [])
    )


def _judge_calibration_frames(run: StackRun) -> None:
    """Judge the dark and bias frames the stack used from their stored numbers.

    The answer goes into ``run.diagnostics``, where the stack's calibration
    gates read it (see `stack_calibration_health.py`). Only the frames that
    went into the stack are counted and matched with darks, so that no gate
    speaks of a frame that was left out. The check only warns and never stops
    a stack: a failure here is logged and leaves the gates out.

    Parameters
    ----------
    run : `StackRun`
        The run, with the stacking engine's diagnostics.
    """
    from astrometricslib._internal.drivers.quality_store import QualityStore, quality_database_path
    from astrometricslib.pipelines.stacking.pre_processing.stack_calibration_health import (
        assess_stack_calibration,
        store_in_diagnostics,
    )

    recording = run.quality_recording
    configuration = get_configuration() if recording is None else recording.configuration
    try:
        health = assess_stack_calibration(
            run.diagnostics,
            stack_candidate_frames(run.target_frames, run.diagnostics),
            None if recording is None else recording.calibration_library,
            None if recording is None else QualityStore(quality_database_path(configuration)),
            configuration,
        )
    except Exception:  # a by-product of the stack: no failure here may fail it
        logger.exception("The calibration frames of the stack of '%s' were not judged", run.target.id)
        return
    store_in_diagnostics(run.diagnostics, health)


def _summarize_stack(run: StackRun) -> StackQualitySummary:
    """Build the quality summary of the stack just made.

    The summary is stored on the stack's entry by `_point_target_at_stack`.

    Parameters
    ----------
    run : `StackRun`
        The run.

    Returns
    -------
    summary : `StackQualitySummary`
        The finished summary.
    """
    _judge_calibration_frames(run)
    summary = _build_stack_quality_summary(
        target=run.target,
        is_spectral=run.has_spectral,
        frames_submitted=run.frames_submitted,
        target_frames=run.target_frames,
        excluded_frames=run.excluded_frames,
        diagnostics=run.diagnostics,
        background_split=run.background_split,
        stacked_path=run.stacked_path,
        gate_results=run.gate_results,
        stack_weight=run.stack_weight,
        configuration=None if run.quality_recording is None else run.quality_recording.configuration,
    )
    summary.stacking_metrics.put_back_notes = [
        *run.put_back_notes,
        *run.diagnostics.get(PUT_BACK_NOTES_KEY, []),
    ]
    summary.stacking_metrics.frames_set_aside_total = _count_set_aside_frames(run)
    return summary


def _count_set_aside_frames(run: StackRun) -> int | None:
    """Count every frame of the stack's setup and filter that is set aside.

    The run's own count holds only the frames it moved, so a restack would
    start again from zero. This counts the frames that lie in the target's
    ``_excluded`` folders now, whichever run moved them there.

    Parameters
    ----------
    run : `StackRun`
        The run, whose bad frames were already moved.

    Returns
    -------
    count : `int` or `None`
        The number of frames, or `None` when the folders cannot be read.
    """
    from astrometricslib.pipelines.shared.frame_grouping import frame_configuration_key
    from astrometricslib.pipelines.stacking.frame_status import list_set_aside_frames_with_reasons
    from astrometricslib.pipelines.stacking.pre_processing.assess_input_quality import (
        SET_ASIDE_EXCLUSION_REASON_PREFIX,
    )

    try:
        set_aside = list_set_aside_frames_with_reasons(run.target, get_configuration())
    except (AstrometricsError, OSError, sqlite3.Error) as error:
        logger.warning("The set-aside frames of '%s' could not be counted: %s", run.target.id, error)
        return None
    stacked_with = {(frame_configuration_key(frame), frame.capture.filter) for frame in run.target_frames}
    count = sum((frame_configuration_key(frame), frame.capture.filter) in stacked_with for frame in set_aside)
    if in_unsaved_run():
        # The frames this run left out were not moved, so add them.
        count += sum(
            frame.reason.startswith(SET_ASIDE_EXCLUSION_REASON_PREFIX) for frame in run.excluded_frames
        )
    return count


def _finish_made_stack(run: StackRun, stacked_path: str, summary: StackQualitySummary) -> None:
    """Record a stack that was made: pointers, provenance, rows and picture.

    The order matters. The inputs record is saved last, because a stack with
    a record is one the next run may skip.

    Parameters
    ----------
    run : `StackRun`
        The run, with a stack made.
    stacked_path : `str`
        The stack that was made.
    summary : `StackQualitySummary`
        The stack's quality summary.
    """
    # A cancelled job stops between steps. The inputs record is saved last,
    # so a stack cut short here is stacked again by the next run.
    raise_if_abandoned()
    _point_target_at_stack(run, stacked_path, summary)
    _record_provenance(run, stacked_path, summary)
    _save_registration_record(run, stacked_path, summary)
    begin_stage(
        QUALITY_STAGE,
        "measuring the stack's quality (reads up to 16 flat, 24 light and 5 bias frames again)",
    )
    _store_stack_quality(run, stacked_path, summary)
    _record_nights_left_out(run, stacked_path)
    raise_if_abandoned()
    # Before the preview, so the new stretched FITS the preview writes copies
    # the solution from the stack's header.
    _save_stack_plate_solution(run, stacked_path)
    raise_if_abandoned()
    # The quality rows above are measured on the stack as Siril registered it.
    _turn_stack_north_up(run, stacked_path)
    if run.make_preview:
        begin_stage(PREVIEW_STAGE, "making the preview picture (GraXpert, Cosmic Clarity, star toning)")
        _make_preview(run, stacked_path)  # run.preview_path
    else:
        skip_stage(PREVIEW_STAGE, "the enhancement pipeline makes the picture")
    _save_stack_inputs(run, stacked_path)
    _log_finished_stack(run)


def _save_stack_plate_solution(run: StackRun, stacked_path: str | None) -> None:
    """Save the stack's plate solution in its header and its viewer copy.

    The image viewer draws star names only on a plate-solved image, and no
    later step of the app writes a solution into the stack. A new stack's
    header holds at most the pointing the camera software was told to use,
    which can be tens of pixels off. So a stack with no plate solution is
    solved here, with the same no-network solve the noise step uses
    (`_plate_solve_stack_wcs`), and the solution is written with
    `write_wcs_to_fits_header`, which marks it as plate-solved. A stack
    that already carries a plate solution is not solved again.

    The viewer shows the stack's stretched FITS (`processed_fits_path_for`).
    The solution is written there too when that file exists and has none yet.
    The file has the stack's pixel grid, or a crop of it whose place on the
    stack its header gives (``CROPX0`` and the other crop cards), and then the
    solution is moved by the crop's offset.

    This runs for a stack that was just made and for one that was up to date
    and skipped, so an older stack gets its solution on the next run. A
    failed solve is logged as a warning and never fails the stack. Spectral
    stacks are skipped: they have no star field to solve.

    Parameters
    ----------
    run : `StackRun`
        The run.
    stacked_path : `str` or `None`
        The stack, made or kept. Nothing happens without one.
    """
    if run.has_spectral or not stacked_path:
        return
    ensure_stack_plate_solution(stacked_path, run.drivers)


def ensure_stack_plate_solution(stacked_path: str, drivers: Any = None) -> tuple[Any, str, bool]:
    """Give an imaging stack's plate solution, solving and saving it if needed.

    A stack whose header carries a plate solution (``PLTSOLVD``) keeps it.
    Otherwise the stack is solved with the no-network solve the noise step
    uses (`_plate_solve_stack_wcs`), and the solution is written into the
    stack with `write_wcs_to_fits_header`. Either way, the viewer's copy
    (`processed_fits_path_for`) gets the solution when it has none yet: as it
    is on the same pixel grid, or moved by the crop offset its header gives.

    Parameters
    ----------
    stacked_path : `str`
        The imaging stack.
    drivers : `Drivers`, optional
        The outside services; the plate solver is used.

    Returns
    -------
    wcs : `astropy.wcs.WCS` or `None`
        The solution on the stack's own grid, or `None`.
    reason : `str`
        Why there is none; empty when there is one.
    solved_now : `bool`
        True when the stack was solved by this call.
    """
    from astrometricslib._internal.drivers.fits_access import header_is_plate_solved, read_header
    from astrometricslib.pipelines.shared.session_identification import write_wcs_to_fits_header
    from astrometricslib.pipelines.stacking.post_processing.stack_noise import _plate_solve_stack_wcs

    try:
        stack_header = read_header(stacked_path)
    except (OSError, *DATA_ERRORS) as error:
        logger.warning("Could not read the header of %s to check its plate solution: %s", stacked_path, error)
        return None, f"the header could not be read: {error}", False
    solved_now = False
    saved_wcs = celestial_wcs(stack_header) if header_is_plate_solved(stack_header) else None
    if saved_wcs is not None:
        wcs = saved_wcs
    else:
        wcs, reason, source = _plate_solve_stack_wcs(stacked_path, drivers)
        if wcs is None:
            logger.warning(
                "The stack has no plate solution saved, so the viewer cannot name its stars: %s.", reason
            )
            return None, reason, False
        write_wcs_to_fits_header(stacked_path, wcs)
        solved_now = True
        logger.info("Saved the stack's plate solution in its header (%s).", source)

    # A solution made now replaces the copy's older one; a reused one does not.
    save_solution_in_viewer_copy(stacked_path, wcs, replace=solved_now)
    return wcs, "", solved_now


def save_solution_in_viewer_copy(stacked_path: str, wcs: Any, *, replace: bool) -> None:
    """Give the stack's viewer copy the stack's plate solution.

    The copy has the stack's pixel grid, or a crop of it whose place on the
    stack its header gives (``CROPX0`` and the other crop cards); a crop gets
    the solution moved by that offset. A copy that is missing, cannot be read
    or has a grid this function cannot place is left alone. So is a copy whose
    pixels do not lie on the stack's pixels (see `check_viewer_copy`): a
    warning says so, and the picture is made again by the next run (see
    `preview_is_out_of_date`).

    Parameters
    ----------
    stacked_path : `str`
        The imaging stack, whose header already holds the solution.
    wcs : `astropy.wcs.WCS`
        The solution on the stack's own grid.
    replace : `bool`
        True to write over a solution the copy already has; False to write
        only when it has none.
    """
    from astrometricslib._internal.drivers.fits_access import header_is_plate_solved, read_header
    from astrometricslib.pipelines.shared.session_identification import write_wcs_to_fits_header
    from astrometricslib.pipelines.stacking.post_processing.stack_crop import (
        CROP_HEIGHT_KEYWORD,
        CROP_WIDTH_KEYWORD,
        CROP_X0_KEYWORD,
        CROP_Y0_KEYWORD,
        CropBox,
        shift_header_for_crop,
    )
    from astrometricslib.pipelines.stacking.post_processing.viewer_copy_check import check_viewer_copy
    from astrometricslib.utilities.stack_preview_path import processed_fits_path_for

    processed_path = processed_fits_path_for(stacked_path)
    if not os.path.exists(processed_path):
        return
    try:
        processed_header = read_header(processed_path)
        stack_header = read_header(stacked_path)
    except (OSError, *DATA_ERRORS) as error:
        logger.warning("Could not read %s to add the plate solution: %s", processed_path, error)
        return
    same_grid = (processed_header.get("NAXIS1"), processed_header.get("NAXIS2")) == (
        stack_header.get("NAXIS1"),
        stack_header.get("NAXIS2"),
    )
    if header_is_plate_solved(processed_header) and not replace:
        return
    # The solution is only true if the copy's pixels lie where its header
    # says on the stack. A copy that was damaged would put every star label
    # in the wrong place, so it gets no solution and is made again.
    check = check_viewer_copy(stacked_path, processed_path)
    if not check.matches:
        logger.warning(
            "The plate solution was not saved in the viewer's copy %s: %s. The picture will be made again.",
            os.path.basename(processed_path),
            check.reason,
        )
        return
    if same_grid:
        write_wcs_to_fits_header(processed_path, wcs)
        logger.info("Saved the plate solution in the viewer's copy %s.", os.path.basename(processed_path))
        return
    # A cropped picture: its header says where it sits on the stack, so the
    # stack's solution is moved by that offset.
    crop = [
        processed_header.get(key)
        for key in (CROP_X0_KEYWORD, CROP_Y0_KEYWORD, CROP_WIDTH_KEYWORD, CROP_HEIGHT_KEYWORD)
    ]
    if None in crop or (crop[2], crop[3]) != (processed_header.get("NAXIS1"), processed_header.get("NAXIS2")):
        return
    shift_header_for_crop(stack_header, CropBox(crop[0], crop[0] + crop[2], crop[1], crop[1] + crop[3]))
    shifted_wcs = celestial_wcs(stack_header)
    if shifted_wcs is None:
        return
    write_wcs_to_fits_header(processed_path, shifted_wcs)
    logger.info("Saved the shifted plate solution in the cropped copy %s.", os.path.basename(processed_path))


def _turn_stack_north_up(run: StackRun, stacked_path: str | None) -> bool:
    """Save the stack turned so that north is near the top.

    Siril registers to one reference frame, so the stack's north can be at the
    bottom (after a meridian flip) or at a side. The turn moves pixels only
    (no resampling), and it moves the stack's plate solution with them (see
    `quarter_turn`). The stack's viewer copy and rejection map are turned too.
    The registration record keeps the turn, so the later steps that match the
    stack with the registered frames can undo it. The turn is recorded in the
    stack's header (``QTURN``), as a notice row and in ``run.quarter_turn``.

    This runs for a stack that was just made, after its quality rows (which
    are measured on the stack as registered) and its plate solution, and for
    one that was up to date and skipped, so an older stack is turned once on
    the next run. A stack with no plate solution, a spectral stack and a stack
    that has already been checked are left alone. A failure is logged and
    never fails the stack.

    Parameters
    ----------
    run : `StackRun`
        The run.
    stacked_path : `str` or `None`
        The stack, made or kept. Nothing happens without one.

    Returns
    -------
    turned : `bool`
        `True` when the stack file was turned now, so its picture must be made
        again.
    """
    if run.has_spectral or not stacked_path:
        return False
    from astrometricslib.pipelines.shared.registration_record import record_quarter_turn
    from astrometricslib.pipelines.stacking.post_processing.quarter_turn import apply_quarter_turn

    result = apply_quarter_turn(stacked_path)
    if result is None:
        return False
    run.quarter_turn = result
    if result.degrees == 0:
        return False
    record_quarter_turn(stacked_path, result.degrees)
    _record_stack_turn_notice(run, stacked_path, result.degrees, result.reason)
    return True


def _record_stack_turn_notice(run: StackRun, stacked_path: str, degrees: int, reason: str) -> None:
    """Store the notice row that says the stack was turned.

    A failure is logged and never fails the stack.

    Parameters
    ----------
    run : `StackRun`
        The run.
    stacked_path : `str`
        The stack that was turned.
    degrees : `int`
        The turn applied.
    reason : `str`
        The turn's own sentence.
    """
    if run.measured_at is None:
        return
    from astrometricslib.models.quality.quality_summary import STACKING_PIPELINE_VERSION
    from astrometricslib.pipelines.shared.quality.pipeline_measurements import (
        PipelineRunContext,
        record_run_measurements,
    )
    from astrometricslib.pipelines.stacking.post_processing.record_quality import stack_turned_measurement

    context = PipelineRunContext.from_options(
        run.target.id,
        "stacking",
        STACKING_PIPELINE_VERSION,
        {"job_id": run.job_id, "measured_at": run.measured_at},
    )
    if context is None:
        return
    try:
        row = stack_turned_measurement(context, os.path.basename(stacked_path), degrees, reason)
        record_run_measurements(
            [row], config=None if run.quality_recording is None else run.quality_recording.configuration
        )
    except Exception:  # a by-product of the stack: no failure here may fail it
        logger.exception("The turn notice of the stack %s was not stored", stacked_path)


def _point_target_at_stack(run: StackRun, stacked_path: str, summary: StackQualitySummary) -> None:
    """Record the stack that was made in the target's ``stacks``.

    Parameters
    ----------
    run : `StackRun`
        The run, with a stack made.
    stacked_path : `str`
        The stack that was made.
    summary : `StackQualitySummary`
        The stack's quality summary, kept on its entry.
    """
    stacked = stack_candidate_frames(run.target_frames, run.diagnostics)
    _record_configuration_stack(
        run.target,
        run.target_frames,
        stacked_path,
        spectral=run.has_spectral,
        job_id=run.job_id or current_job_id() or "",
        mid_exposure_time=mid_exposure_timestamp(
            (frame.capture._started_unix, frame.capture.exposure_s) for frame in stacked
        ),
    )
    entry = stack_entry_for_path(run.target, stacked_path)
    if entry is not None:
        entry._runs.stacking = summary
        # The numbers of the earlier image do not describe this one. The save
        # of the target reads those that this run stores.
        entry._runs.noise = None


def _record_provenance(run: StackRun, stacked_path: str, summary: StackQualitySummary) -> None:
    """Record this run as the provenance activity that made the stack.

    Parameters
    ----------
    run : `StackRun`
        The run, with a stack made.
    stacked_path : `str`
        The stack that was made.
    summary : `StackQualitySummary`
        The stack's quality summary.
    """
    from astrometricslib.models.provenance import DatasetEntity
    from astrometricslib.models.quality.quality_summary import STACKING_PIPELINE_VERSION
    from astrometricslib.pipelines.shared.provenance_recording import (
        record_pipeline_run,
        stacked_image_entity_id,
    )

    entity_id = stacked_image_entity_id(run.target.id, stacked_path)
    record_pipeline_run(
        summary=summary,
        job_id=run.job_id,
        target_id=run.target.id,
        pipeline_name="stacking",
        pipeline_version=STACKING_PIPELINE_VERSION,
        generated_entities={
            entity_id: DatasetEntity(
                id=entity_id, location=stacked_path, entity_description="entitydesc:stacked-image"
            )
        },
    )


def _save_registration_record(run: StackRun, stacked_path: str, summary: StackQualitySummary) -> None:
    """Keep Siril's transform for each frame beside the stack.

    The astrometry run finds the target on each frame with it once the stack
    has a plate solution. A failure to write it never fails the stack.

    Parameters
    ----------
    run : `StackRun`
        The run, with a stack made.
    stacked_path : `str`
        The stack that was made.
    summary : `StackQualitySummary`
        The stack's quality summary.
    """
    from astrometricslib.pipelines.shared.registration_record import (
        build_registration_record,
        write_registration_record,
    )

    registration_record = build_registration_record(
        run.diagnostics,
        run.crop_offset,
        summary.stacking_metrics.registration_reference_frame,
        is_spectral=summary.stacking_metrics.is_spectral,
    )
    if registration_record is not None:
        write_registration_record(stacked_path, registration_record)


def _store_stack_quality(run: StackRun, stacked_path: str, summary: StackQualitySummary) -> None:
    """Store the summary, the stack's noise and its frames as measurements.

    A failure here never fails the stack. The flat-to-light match in it reads
    up to 16 flat, 24 light and 5 bias frames again from storage, which can
    take a while on a network mount (the job's time limit is in the
    configuration). The caller announces the step first.

    Parameters
    ----------
    run : `StackRun`
        The run, with a stack made.
    stacked_path : `str`
        The stack that was made.
    summary : `StackQualitySummary`
        The stack's quality summary.
    """
    _record_stack_quality(
        summary,
        run.target.id,
        stacked_path,
        run.target_frames,
        run.diagnostics,
        run.stack_weight,
        run.crop_offset,
        run.job_id,
        run.measured_at,
        run.quality_recording,
        run.drivers,
    )


def _record_nights_left_out(run: StackRun, stacked_path: str) -> None:
    """Store the notice row for nights that have no frame in the stack.

    A failure is logged and never fails the stack.

    Parameters
    ----------
    run : `StackRun`
        The run, with a stack made.
    stacked_path : `str`
        The stack that was made.
    """
    if run.measured_at is None:
        return
    from astrometricslib.models.quality.quality_summary import STACKING_PIPELINE_VERSION
    from astrometricslib.pipelines.shared.quality.pipeline_measurements import (
        PipelineRunContext,
        record_run_measurements,
    )
    from astrometricslib.pipelines.stacking.post_processing.record_quality import nights_left_out_measurement
    from astrometricslib.pipelines.stacking.post_processing.stack_membership import stack_candidate_frames

    context = PipelineRunContext.from_options(
        run.target.id,
        "stacking",
        STACKING_PIPELINE_VERSION,
        {"job_id": run.job_id, "measured_at": run.measured_at},
    )
    if context is None:
        return
    try:
        row = nights_left_out_measurement(
            context,
            os.path.basename(stacked_path),
            run.offered_frames,
            stack_candidate_frames(run.target_frames, run.diagnostics),
            run.excluded_frames,
        )
        if row is not None:
            logger.warning("Stack of '%s': %s", run.target.id, row.reason)
            record_run_measurements(
                [row], config=None if run.quality_recording is None else run.quality_recording.configuration
            )
    except Exception:  # a by-product of the stack: no failure here may fail it
        logger.exception("The left-out nights of the stack %s were not stored", stacked_path)


def _make_preview(run: StackRun, stacked_path: str) -> None:
    """Make a picture of the stack for people to look at.

    It never changes the stack and a failure to make it is logged, not
    raised. The image viewer finds it beside the stack.
    A monochrome stack of a target that also has a color stack gets a second,
    color picture (see `color_from_other_stack`). Sets ``run.preview_path``.

    Parameters
    ----------
    run : `StackRun`
        The run, with a stack made.
    stacked_path : `str`
        The stack that was made.
    """
    from astrometricslib.pipelines.stacking.post_processing.background_gradient import (
        BackgroundGradientOutcome,
    )
    from astrometricslib.pipelines.stacking.post_processing.color_from_other_stack import (
        make_color_preview_for_target,
    )
    from astrometricslib.pipelines.stacking.post_processing.masked_stretch import anchor_for_target
    from astrometricslib.pipelines.stacking.post_processing.preview_notices import (
        record_preview_step_notices,
    )
    from astrometricslib.pipelines.stacking.post_processing.preview_sharpen import sharpening_category
    from astrometricslib.pipelines.stacking.post_processing.preview_steps import SkippedPreviewStep
    from astrometricslib.pipelines.stacking.post_processing.stack_preview import (
        write_stack_preview,
    )

    skipped_steps: list[SkippedPreviewStep] = []
    # A spectral stack has no sky gradient worth measuring.
    background_outcomes: list[BackgroundGradientOutcome] | None = None if run.has_spectral else []
    run.preview_path = write_stack_preview(
        stacked_path,
        run.preview_settings,
        skipped_steps=skipped_steps,
        background_outcomes=background_outcomes,
        # The masked stretch is for imaging stacks of a nebula or a galaxy.
        object_category=None if run.has_spectral else target_category(run.target),
        target_anchor=None if run.has_spectral else anchor_for_target(run.target),
        sharpening_kind=None if run.has_spectral else sharpening_category(run.target),
    )
    if run.preview_path:
        # A monochrome stack also gets a color picture when the target has a
        # color stack from another setup. It never fails the stack.
        make_color_preview_for_target(run.target, stacked_path, run.has_spectral, skipped_steps)
    # A skipped step is a warning of this job, not only a line in the log.
    record_preview_step_notices(
        skipped_steps,
        run.target.id,
        os.path.basename(stacked_path),
        run.job_id,
        run.measured_at,
        None if run.quality_recording is None else run.quality_recording.configuration,
    )


def _remake_preview_if_out_of_date(run: StackRun, forced_reason: str | None = None) -> None:
    """Skip the stages after an up-to-date stack; remake its picture if needed.

    The stack is kept. Its preview picture is made again when it is missing
    or the picture settings changed since it was made (see
    `preview_settings.preview_is_out_of_date`); otherwise every stage left is
    skipped.

    Parameters
    ----------
    run : `StackRun`
        The run, with an up-to-date stack at ``run.stacked_path``.
    forced_reason : `str`, optional
        A reason to make the picture again whatever its settings say, such as
        a stack that was just turned.
    """
    from astrometricslib.pipelines.stacking.post_processing.preview_settings import preview_is_out_of_date

    reason = forced_reason or preview_is_out_of_date(run.stacked_path)
    if reason is None:
        skip_remaining_stages("the stack is already up to date")
        return
    for key in (STACKING_STAGE, SUMMARIZE_STAGE, QUALITY_STAGE):
        skip_stage(key, "the stack is already up to date")
    begin_stage(PREVIEW_STAGE, f"making the preview picture again: {reason}")
    _make_preview(run, run.stacked_path)


def _save_stack_inputs(run: StackRun, stacked_path: str) -> None:
    """Save the inputs record beside the stack.

    This is done last, once the stack, its quality summary and its picture are
    done: a stack with a record is one the next run may skip, so a run that
    stopped before this point leaves a stack that is built again.

    Parameters
    ----------
    run : `StackRun`
        The run, with a stack made and pictured.
    stacked_path : `str`
        The stack that was made.
    """
    from astrometricslib.pipelines.stacking.pre_processing.stack_inputs import write_stack_inputs

    if run.inputs_record is not None:
        write_stack_inputs(stacked_path, run.inputs_record)


def _log_finished_stack(run: StackRun) -> None:
    """Write one closing line that sums up the run.

    The preview step's line above says which cleanup programs ran.

    Parameters
    ----------
    run : `StackRun`
        The run, finished.
    """
    logger.info(
        "Stack of '%s' finished: stack %s; preview %s; %d frames submitted, %d set aside.",
        run.target.id,
        run.stacked_path,
        run.preview_path
        or ("not made (see the warning above)" if run.make_preview else "left to the enhancement pipeline"),
        run.frames_submitted,
        len(run.excluded_frames),
    )


def _record_stack_quality(
    summary: StackQualitySummary,
    target_id: str,
    stacked_path: str,
    target_frames: list[Any],
    diagnostics: dict[str, Any],
    stack_weight: str | None,
    crop_offset: tuple[int, int],
    job_id: str | None,
    measured_at: datetime | None,
    quality_recording: FrameQualityRecording | None,
    drivers: Drivers | None = None,
) -> None:
    """Store the finished stack's quality measurements.

    This never stops a stack. The measurements are written next to the quality
    summary, which stays as it is. Nothing is stored when the caller gave no
    measurement time, because pipeline code does not read the clock.

    Parameters
    ----------
    summary : `StackQualitySummary`
        The finished summary.
    target_id : `str`
        The target's id.
    stacked_path : `str`
        The finished stack.
    target_frames : `list`
        The frames given to the stacking program.
    diagnostics : `dict`
        What the stacking run reported.
    stack_weight : `str` or `None`
        The Siril weighting mode the stack used.
    crop_offset : `tuple` [`int`, `int`]
        The (columns, rows) trimmed from the stack's left and top edges.
    job_id : `str` or `None`
        The tracked job, if any.
    measured_at : `datetime` or `None`
        When the stack started, with a time zone, from the caller.
    quality_recording : `FrameQualityRecording` or `None`
        The caller's configuration, which says where the quality store lives.
    drivers : `Drivers`, optional
        The outside services the caller chose, for any plate solve of the
        stack.
    """
    from astrometricslib.models.quality.quality_summary import STACKING_PIPELINE_VERSION
    from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
    from astrometricslib.pipelines.stacking.post_processing.record_quality import record_stacking_quality

    if measured_at is None:
        logger.warning(
            "No measurement time was given, so the quality measurements of the stack of '%s' are not stored.",
            target_id,
        )
        return
    context = PipelineRunContext.from_options(
        target_id, "stacking", STACKING_PIPELINE_VERSION, {"job_id": job_id, "measured_at": measured_at}
    )
    if context is None:
        return
    record_stacking_quality(
        summary,
        context,
        stacked_path,
        target_frames,
        diagnostics,
        stack_weight,
        crop_offset,
        config=None if quality_recording is None else quality_recording.configuration,
        drivers=drivers,
    )


def _record_unchanged_stack(
    target: Any, target_frames: list[Any], stacked_path: str, is_spectral: bool
) -> None:
    """Make sure the target points at a stack that was kept as it was.

    A skipped stack keeps its quality summary, picture, job id and time from
    the run that made it. Only the pointer to the file is set again, in case
    the target's record of it was lost.

    Parameters
    ----------
    target : `Target`
        The target whose stack was skipped.
    target_frames : `list`
        The frames the stack was made from.
    stacked_path : `str`
        Where the stack is.
    is_spectral : `bool`
        `True` for the target's spectral stack.
    """
    _record_configuration_stack(target, target_frames, stacked_path, spectral=is_spectral)


def _expected_stack_path(target_id: str, output_file: str) -> str:
    """Give the path the stack will be written to.

    Parameters
    ----------
    target_id : `str`
        The target's id, which names its folder under the stacks path.
    output_file : `str`
        The stack's file name, or a full path.

    Returns
    -------
    path : `str`
        `output_file` when it is a full path, otherwise the file inside the
        target's folder under the stacks path.
    """
    import os

    from astrometricslib.foundation.config import get_configuration

    if os.path.isabs(output_file):
        return output_file
    return os.path.join(str(get_configuration().get_stacks_path()), "lights", target_id, output_file)


def _archive_stack_before_restack(target_id: str, output_file: str) -> str | None:
    """Move the current stack aside before a restack, if the setting is on.

    Parameters
    ----------
    target_id : `str`
        The target's id.
    output_file : `str`
        The stack's file name, or a full path.

    Returns
    -------
    staging : `str` or `None`
        The staging folder holding the old files, or `None` if the setting is
        off, there was no stack, or the files could not be moved. A failure to
        move is logged and does not stop the restack.
    """
    from astrometricslib.foundation.config import get_configuration
    from astrometricslib.pipelines.stacking.post_processing.previous_stack import archive_current_stack

    if not get_configuration().get_keep_previous_stack_enabled():
        return None
    try:
        return archive_current_stack(_expected_stack_path(target_id, output_file))
    except OSError as error:
        logger.warning(
            "Could not keep the previous stack of '%s': %s. The restack goes on.", target_id, error
        )
        return None


def _finish_stack_archive(staging: str | None, output_file: str, target_id: str, *, kept: bool) -> None:
    """Make the staged stack the previous one, or put it back.

    Parameters
    ----------
    staging : `str` or `None`
        The folder `_archive_stack_before_restack` returned.
    output_file : `str`
        The stack's file name, or a full path.
    target_id : `str`
        The target's id.
    kept : `bool`
        `True` if the restack produced a new stack, so the old one becomes the
        previous stack. `False` if it failed, so the old one is restored.
    """
    from astrometricslib.pipelines.stacking.post_processing.previous_stack import (
        commit_archive,
        rollback_archive,
    )

    if staging is None:
        return
    stack_path = _expected_stack_path(target_id, output_file)
    try:
        if kept:
            commit_archive(stack_path, staging)
        else:
            rollback_archive(stack_path, staging)
    except OSError as error:
        logger.warning("Could not finish keeping the previous stack of '%s': %s", target_id, error)


def _disambiguating_configuration_tag(target: Target, target_frames: list[Any]) -> str:
    """Create a unique filename tag so we don't overwrite existing stacks.

    If we image the same target using different equipment setups (like changing
    the telescope focal length), the default name
    ``<target>_<filter>_Stacked.fits``
    would cause the new stack to overwrite the old one. This function adds a
    specific tag to the filename to keep them separate.

    We only add this tag if the target actually has multiple setups, so older
    targets keep their normal filenames and don't get lost in the catalog.

    Parameters
    ----------
    target : `Target`
        The target being checked.
    target_frames : `list` [`FrameRecord`]
        The specific images being stacked right now.

    Returns
    -------
    configuration_tag : `str`
        The extra tag to add to the filename, or "" if it's not needed.
    """
    from astrometricslib.pipelines.shared.frame_grouping import (
        frame_configuration_key,
        group_frames_by_configuration,
    )

    try:
        if len(group_frames_by_configuration(target)) < 2:
            return ""
    except (AstrometricsError, *DATA_ERRORS) as grouping_error:
        # A tag is only ever additive, so failing to decide costs
        # nothing beyond the collision this guards against.
        logger.debug("Could not group '%s' by configuration: %s", getattr(target, "id", "?"), grouping_error)
        return ""

    keys = {frame_configuration_key(frame) for frame in target_frames}
    keys.discard(None)
    if len(keys) != 1:
        # A blend of optics has no single configuration to name, and
        # naming it after one of them would assert something untrue.
        return ""

    configuration_key = next(iter(keys))
    return "".join(character if character.isalnum() else "_" for character in str(configuration_key)).strip(
        "_"
    )


def _record_configuration_stack(
    target: Target,
    target_frames: list[Any],
    stacked_path: str,
    *,
    spectral: bool = False,
    job_id: str | None = None,
    mid_exposure_time: float | None = None,
) -> None:
    """Record a stack for one setup and filter in the target's ``stacks``.

    This allows a target photographed through different telescopes to safely
    keep all of its separate, stacked images at the same time.

    Parameters
    ----------
    target : `Target`
        The target to update.
    target_frames : `list`
        The images used to create this stack.
    stacked_path : `str`
        Where the new stacked image is saved.
    spectral : `bool`, optional
        `True` for a spectral stack. It is recorded like the others, with its
        grating as its filter.
    job_id : `str` or `None`, optional
        The job that made the stack (empty when there is none). `None` means
        the stack was kept as it was, so the earlier entry stays. Only a
        setup or filter it did not know is filled in.
    mid_exposure_time : `float` or `None`, optional
        When the frames of a new stack were taken (Unix seconds, UTC), or
        `None` when that is not known. Not used for a kept stack.
    """
    from astrometricslib.pipelines.shared.frame_grouping import frame_configuration_key

    keys = {frame_configuration_key(frame) for frame in target_frames}
    keys.discard(None)
    if len(keys) == 1:
        camera = target_frames[0].capture.camera or ""
        focal_length = next(
            (frame.capture.focal_length_mm for frame in target_frames if frame.capture.focal_length_mm), None
        )
        configuration_id = _stack_configuration_id(target_frames, camera, focal_length)
    else:
        # Either no frame carried a focal length, or the stack blended
        # several optics. Naming one setup would assert something untrue, so
        # the stack is recorded with no configuration.
        logger.debug(
            "Recording the stack of '%s' with no configuration: %d configurations present.",
            getattr(target, "id", "?"),
            len(keys),
        )
        configuration_id = None

    filter_name = _stack_filter_name(target_frames)
    _check_stack_filter(target.id, configuration_id, filter_name)
    new_stack = Stack(
        target_id=target.id,
        configuration_id=configuration_id,
        filter=FilterType(filter_name) if filter_name else None,
        stacked_image=stacked_path,
        job_id=job_id or None,
    )
    new_stack._mid_exposure_timestamp = mid_exposure_time
    # A new stack replaces the earlier entry of its setup and filter in place,
    # or else the entry whose file it wrote over (a setup that was not known
    # before, for example).
    key = (new_stack.configuration_id, new_stack.filter)
    stacks = target.stacks
    file_path = os.path.realpath(stacked_path)
    same_setup = [i for i, entry in enumerate(stacks) if (entry.configuration_id, entry.filter) == key]
    same_file = [i for i, entry in enumerate(stacks) if os.path.realpath(entry.stacked_image) == file_path]
    if job_id is None and same_file:
        _fill_unknown_stack_key(stacks, stacks[same_file[0]], new_stack)
        return
    place = next(iter(same_setup + same_file), None)
    if place is None:
        stacks.append(new_stack)
        return
    earlier = stacks[place]
    if place in same_file:
        # Keep the results of the runs made on the file until they run again.
        new_stack._runs = earlier._runs
        new_stack.asteroids = earlier.asteroids
    if same_setup:
        # The library keeps the setup and filter's stack row, and with it the
        # stars astrometry detected on the stack, so the new entry reads them
        # as the earlier one did (as a fresh read would).
        new_stack._detection_reader = earlier._detection_reader
    stacks[place] = new_stack


def _fill_unknown_stack_key(stacks: list[Stack], kept: Stack, seen: Stack) -> None:
    """Give a kept stack the setup or filter it did not know.

    A setup or filter the entry already names stays. Nothing is filled in
    when another stack of the target has that setup and filter, because a
    target keeps one stack for each.

    Parameters
    ----------
    stacks : `list` [`Stack`]
        The target's stacks.
    kept : `Stack`
        The entry of the stack that was kept as it was. It is changed.
    seen : `Stack`
        What the stack's frames say now.
    """
    configuration_id = kept.configuration_id or seen.configuration_id
    stack_filter = kept.filter or seen.filter
    if any(
        entry is not kept and (entry.configuration_id, entry.filter) == (configuration_id, stack_filter)
        for entry in stacks
    ):
        return
    kept.configuration_id = configuration_id
    kept.filter = stack_filter


def _stack_configuration_id(target_frames: list[Any], camera: str, focal_length: float | None) -> str | None:
    """Find the observatory configuration a new stack points at.

    The frames' shared configuration id is used. When they do not give one,
    the stored configuration with the stack's camera and focal length is
    looked up, if exactly one fits.

    Parameters
    ----------
    target_frames : `list`
        The frames of the stack.
    camera : `str`
        The stack's camera name.
    focal_length : `float` or `None`
        The stack's focal length, in millimeters.

    Returns
    -------
    configuration_id : `str` or `None`
        The id, or `None` when no single configuration fits.
    """
    from astrometricslib.pipelines.shared.equipment import find_stack_configuration_id

    frame_ids = {frame.configuration_id for frame in target_frames}
    frame_ids.discard(None)
    if len(frame_ids) == 1:
        return next(iter(frame_ids))
    try:
        from astrometricslib._internal.drivers.observatory_configuration_store import (
            ObservatoryConfigurationStore,
        )
        from astrometricslib.foundation.config import get_configuration

        config = get_configuration()
        configurations = ObservatoryConfigurationStore(config).all()
        return find_stack_configuration_id(target_frames, camera, focal_length, configurations, config)[0]
    except (AstrometricsError, OSError, ValueError, AttributeError) as lookup_error:
        logger.debug("Could not look up the stack's configuration: %s", lookup_error)
        return None


def _stack_filter_name(target_frames: list[Any]) -> str:
    """Give the filter a stack's frames were shot through.

    Parameters
    ----------
    target_frames : `list`
        The frames of the stack.

    Returns
    -------
    filter_name : `str`
        The one filter name the frames' headers record (``Luminance``,
        ``Star Analyzer 200``, ``None``), or an empty string when the frames
        have more than one.
    """
    names = {frame_filter_name(frame) for frame in target_frames}
    return next(iter(names)) if len(names) == 1 else ""


def _check_stack_filter(target_id: str, configuration_id: str | None, filter_name: str) -> None:
    """Check that a new stack's filter is one its configuration lists.

    A configuration that lists no filters yet accepts any, with a note in the
    log. A filter the configuration does not list is logged as a warning; the
    stack is kept, since it is already made.

    Parameters
    ----------
    target_id : `str`
        The target, for the log.
    configuration_id : `str` or `None`
        The stack's observatory configuration, or `None` when it has none.
    filter_name : `str`
        The stack's filter name.
    """
    if not configuration_id or not filter_name:
        return
    try:
        from astrometricslib._internal.drivers.observatory_configuration_store import (
            ObservatoryConfigurationStore,
        )

        configuration = ObservatoryConfigurationStore(get_configuration()).get(configuration_id)
    except (AstrometricsError, OSError, ValueError, AttributeError) as lookup_error:
        logger.debug("Could not look up the stack's configuration: %s", lookup_error)
        return
    if configuration is None:
        return
    if not configuration.filters:
        logger.info(
            "[%s] Configuration '%s' lists no filters yet, so the filter '%s' is accepted.",
            target_id,
            configuration.name or configuration_id,
            filter_name,
        )
    elif filter_name not in {known.name for known in configuration.filters}:
        logger.warning(
            "[%s] The filter '%s' is not one of the filters of configuration '%s'.",
            target_id,
            filter_name,
            configuration.name or configuration_id,
        )


def _saturated_star_share(frames: list[Any], exposure_s: float) -> float | None:
    """Count which share of the stars is clipped in one frame.

    The middle frame of the exposure length stands for the others, because
    they show the same field.

    Parameters
    ----------
    frames : `list` [`FrameRecord`]
        The frames that went into the stack.
    exposure_s : `float`
        The exposure length, in seconds.

    Returns
    -------
    share : `float` or `None`
        The clipped stars of Siril's list as a share of the list. `None` when
        no frame has this exposure length, or it shows too few stars.
    """
    from astrometricslib.foundation.parameters import resolve
    from astrometricslib.pipelines.shared.quality.star_shapes import (
        STAR_SHAPE_MINIMUM_STAR_COUNT,
        measure_star_shapes,
    )

    paths = [frame.path for frame in frames if frame.capture.exposure_s == exposure_s]
    if not paths:
        return None
    path = paths[len(paths) // 2]
    shapes = measure_star_shapes([path])[path]
    if shapes.listed_star_count < resolve(STAR_SHAPE_MINIMUM_STAR_COUNT).value:
        return None
    return shapes.saturated_star_count / shapes.listed_star_count


def _frames_in_combined_groups(target_frames: list[Any], diagnostics: dict) -> list[Any]:
    """Pick the frames that went into the final stack.

    A stack of several exposure groups can leave a group out (it failed to
    stack, could not be lined up, or was nonlinear). The stacking run lists
    the paths of the frames of the groups it combined in
    ``"combined_frame_paths"``. A stack of one group has no such list, and all
    its frames count.

    Parameters
    ----------
    target_frames : `list`
        The frames given to the stage.
    diagnostics : `dict`
        What the stacking run reported.

    Returns
    -------
    frames : `list`
        `target_frames` in their order, limited to the combined groups when
        the run reported them, otherwise all of them.
    """
    combined_paths = diagnostics.get("combined_frame_paths")
    if combined_paths is None:
        return target_frames
    combined = set(combined_paths)
    return [frame for frame in target_frames if frame.path in combined]


def _base_stack_quality_summary(
    target: Target,
    is_spectral: bool,
    frames_submitted: int,
    target_frames: list[Any],
    excluded_frames: list[Any],
    diagnostics: dict,
) -> StackQualitySummary:
    """Build the `StackQualitySummary` shell before any measured metrics.

    The summary's ``frames_stacked`` is the number of frames that went into
    the stack: the frames of the combined exposure groups, less the unreadable
    files and the frames Siril left out while registering (see
    `stack_membership.count_frames_stacked`).

    Returns
    -------
    summary : `StackQualitySummary`
        Carries the target's session breakdown and the resolved
        stacking parameters. Every measured metric (pixel fractions,
        FWHM, registration) is still at its default.
    """
    from astrometricslib.models.quality.quality_summary import (
        StackingPipelineQualityMetrics,
        StackQualitySummary,
    )
    from astrometricslib.pipelines.shared.target_sessions import (
        build_target_session_breakdown,
        derive_target_sessions,
    )
    from astrometricslib.pipelines.stacking.post_processing.stack_membership import count_frames_stacked

    # Only the frames of the groups that were combined count as stacked, less
    # the unreadable files and the frames Siril left out while registering.
    # The member rows use the same list (see `stack_membership`).
    combined_frames = _frames_in_combined_groups(target_frames, diagnostics)
    frames_stacked = count_frames_stacked(target_frames, diagnostics)

    target_sessions = derive_target_sessions(target.id, combined_frames)
    excluded_paths = {excluded_frame.path for excluded_frame in excluded_frames}
    target_session_breakdown = build_target_session_breakdown(target_sessions, excluded_paths)

    return StackQualitySummary(
        target_id=target.id,
        target_session_ids=[session.id for session in target_sessions],
        target_session_breakdown=target_session_breakdown,
        resolved_parameters={
            "rejection_sigma_low": diagnostics.get("rejection_sigma_low", 0.0),
            "rejection_sigma_high": diagnostics.get("rejection_sigma_high", 0.0),
            "rejection_sigma_mode": diagnostics.get("rejection_sigma_mode", "unknown"),
            "rejection_sigma_floor": diagnostics.get("rejection_sigma_floor"),
            "rejection_sigma_low_extra": diagnostics.get("rejection_sigma_low_extra"),
            "rejection_sigma_floor_applied": diagnostics.get("rejection_sigma_floor_applied", False),
            "filter_wfwhm_requested": diagnostics.get("filter_wfwhm_requested"),
            "filter_wfwhm_effective": diagnostics.get("filter_wfwhm_effective"),
            "filter_wfwhm_loosened": diagnostics.get("filter_wfwhm_loosened", False),
        },
        quality_processing_applied=frames_stacked > 1,
        stacking_metrics=StackingPipelineQualityMetrics(
            is_spectral=is_spectral,
            frames_submitted=frames_submitted,
            frames_stacked=frames_stacked,
            excluded_frames=excluded_frames,
            calibration_mismatch_flags=diagnostics.get("calibration_mismatch_flags", []),
            flat_frame_count=(diagnostics.get("flat_calibration") or {}).get("frame_count"),
            flat_noise_fraction=(diagnostics.get("flat_calibration") or {}).get("noise_fraction"),
            flat_smoothing_sigma_px=(diagnostics.get("flat_calibration") or {}).get("smoothing_sigma_pixels"),
            flat_calibration_issues=list((diagnostics.get("flat_calibration") or {}).get("issues", [])),
            stacking_duration_s=diagnostics.get("stacking_duration_s"),
            debayer_applied=diagnostics.get("debayer_applied"),
            stacking_engine=diagnostics.get("stacking_engine"),
            stacking_engine_version=diagnostics.get("stacking_engine_version"),
        ),
    )


def _measure_stacked_pixel_fractions(
    summary: StackQualitySummary, stacked_path: str, diagnostics: dict
) -> None:
    """Measure the stacked image's rejected and saturated pixel fractions.

    The rejected share comes from the engine's report (``diagnostics``);
    the saturated share is measured on the stacked file. Sets
    `summary.stacking_metrics`' pixel-fraction fields in place. The limits
    are applied later, by the output gates.
    """
    from astrometricslib.pipelines.shared.quality.quality_metrics import measure_saturated_pixel_fraction

    rejected_fraction = diagnostics.get("rejected_pixel_fraction")
    if rejected_fraction is not None:
        summary.stacking_metrics.rejected_pixel_fraction = rejected_fraction

    saturated_fraction = measure_saturated_pixel_fraction(stacked_path)
    if saturated_fraction is not None:
        summary.stacking_metrics.saturated_pixel_fraction = saturated_fraction


def _record_stack_crop(summary: StackQualitySummary, diagnostics: dict) -> None:
    """Copy the stack crop's reason and area share from a run.

    The trim step puts them in ``diagnostics["stack_crop"]`` when it crops.
    Sets the crop fields of `summary.stacking_metrics` in place.
    """
    crop = diagnostics.get("stack_crop")
    if crop:
        summary.stacking_metrics.stack_crop_reason = crop["reason"]
        summary.stacking_metrics.stack_crop_area_fraction = crop["area_fraction"]


def _record_exposure_groups(summary: StackQualitySummary, diagnostics: dict) -> None:
    """Copy the exposure-group entries and recommended exposure from a run.

    Parameters
    ----------
    summary : `StackQualitySummary`
        The summary being built; its metrics are set in place.
    diagnostics : `dict`
        What the stacking run reported (see `run_stack`).
    """
    from astrometricslib.models.quality.quality_summary import ExposureGroupSummary

    summary.stacking_metrics.exposure_groups = [
        ExposureGroupSummary(**entry) for entry in diagnostics.get("exposure_group_summaries", [])
    ]


def _record_output_gates(summary: StackQualitySummary) -> None:
    """Record the gates that judge the finished stack on the summary.

    The gates read only the stack's measurements (`summary.stacking_metrics`).
    Exposure groups left out and single-frame stacks are reported as notice
    rows when the measurements are stored (see `stacking_notice_measurements`).
    """
    from astrometricslib.pipelines.stacking.post_processing.assess_output_quality import (
        output_quality_gates,
    )

    for output_gate in output_quality_gates(summary.stacking_metrics, summary.quality_processing_applied):
        summary.record_gate(output_gate)


def _build_stack_quality_summary(
    target: Target,
    is_spectral: bool,
    frames_submitted: int,
    target_frames: list[Any],
    excluded_frames: list[Any],
    diagnostics: dict,
    background_split: dict | list[dict] | None,
    stacked_path: str | None,
    gate_results: list[GateResult] | None = None,
    stack_weight: str | None = None,
    configuration: Any = None,
) -> StackQualitySummary:
    """Gather diagnostic data into a final `StackQualitySummary`.

    This checks the quality of the stack differently depending on the type
    of image. For regular images, it compares the overall sharpness (FWHM)
    of the final stack against the width its frames predict, each frame
    weighted as the stacking program weighted it (see
    `measure_fwhm_degradation`). For spectroscopy images, it uses a special
    tracking analysis because measuring the sharpness of stretched-out light
    spectrums doesn't work.

    Parameters
    ----------
    target : `Target`
        The target that was stacked.
    is_spectral : `bool`
        Whether the stack is spectral.
    frames_submitted : `int`
        How many frames were offered to the stage.
    target_frames : `list`
        The frames given to the stacking program.
    excluded_frames : `list`
        The frames left out before stacking.
    diagnostics : `dict`
        What the stacking run reported.
    background_split : `dict`, `list` [`dict`] or `None`
        The background-split check's result.
    stacked_path : `str` or `None`
        The stacked image, or `None` when there is none.
    gate_results : `list` [`GateResult`], optional
        Gates already judged before the summary was built.
    stack_weight : `str`, optional
        The Siril ``-weight`` mode the stack used, `None` for equal weights.
    configuration : `AppConfiguration`, optional
        Says where the quality store is, for the frame widths the frame
        quality step stored. The process-wide one if omitted.

    Returns
    -------
    summary : `StackQualitySummary`
        A report card on how well the stacking went, with warnings if
        something looks wrong.
    """
    from astrometricslib.pipelines.stacking.pre_processing.assess_input_quality import (
        describe_background_splits,
        record_input_counts,
    )

    summary = _base_stack_quality_summary(
        target, is_spectral, frames_submitted, target_frames, excluded_frames, diagnostics
    )
    record_input_counts(summary.stacking_metrics, len(target_frames), excluded_frames, diagnostics)

    split_detail = describe_background_splits(background_split)
    if split_detail is not None:
        summary.stacking_metrics.background_split_detected = True
        summary.stacking_metrics.background_split_detail = split_detail

    _record_exposure_groups(summary, diagnostics)
    _record_stack_crop(summary, diagnostics)

    if stacked_path:
        _measure_stacked_pixel_fractions(summary, stacked_path, diagnostics)
        measure_calibration_health(summary, stacked_path, diagnostics)

        if not is_spectral and summary.quality_processing_applied:
            update_frame_registration_results(summary, stacked_path, target_frames, diagnostics)
            stack_frames = _frames_in_combined_groups(target_frames, diagnostics)
            measure_fwhm_degradation(
                summary,
                stacked_path,
                stack_frames,
                diagnostics=diagnostics,
                stack_weight=stack_weight,
                stored_widths=stored_frame_widths(target.id, stack_frames, configuration),
            )

        if is_spectral and summary.quality_processing_applied:
            check_spectral_registration_quality(summary, stacked_path, diagnostics)

    _record_output_gates(summary)
    from astrometricslib.foundation.config import get_configuration
    from astrometricslib.pipelines.stacking.post_processing.exposure_group_report import (
        brightest_star_clipping_gate,
        exposure_group_linearity_gate,
        exposure_groups_combined_gate,
        raw_frame_clipping_gate,
    )
    from astrometricslib.pipelines.stacking.pre_processing.assess_input_quality import calibration_gates
    from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import stretched_stars_gate

    linearity_gate = exposure_group_linearity_gate(
        diagnostics.get("exposure_group_summaries", []),
        get_configuration().get_exposure_group_gain_tolerance(),
    )
    combined_frames = _frames_in_combined_groups(target_frames, diagnostics)
    for gate_result in [
        *(gate_results or []),
        *calibration_gates(diagnostics),
        linearity_gate,
        exposure_groups_combined_gate(diagnostics.get("exposure_group_summaries", [])),
        raw_frame_clipping_gate(diagnostics),
        brightest_star_clipping_gate(
            summary.stacking_metrics.exposure_groups,
            partial(_saturated_star_share, [] if is_spectral else combined_frames),
        ),
        stretched_stars_gate(combined_frames, is_spectral=is_spectral),
    ]:
        summary.record_gate(gate_result)

    from astrometricslib.pipelines.shared.applied_camera_profile import (
        most_common_camera_name,
        record_camera_profile,
    )

    record_camera_profile(summary, most_common_camera_name(target_frames))
    return summary
