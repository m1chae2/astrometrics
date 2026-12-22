"""Purpose: Make a stack's preview picture again without restacking.

Description: The preview (see `stack_preview`) is made from a finished stack
by steps that depend on settings: whether GraXpert, Cosmic Clarity and the
star toning run, and how strongly Cosmic Clarity denoises. Changing one of
those settings does not change the stack, but the stacking stage keeps an
unchanged stack and its old picture, so the only way to a new picture used to
be a full restack, which takes minutes and moves the current stack aside.

This module runs only the preview step on the stack that is already there,
followed by the color picture of a monochrome stack when the target has a
color stack (see `color_from_other_stack`). A
run can override the denoise and star-toning settings without writing them to
the configuration. By default the old pictures are copied into a
``_previous_preview`` folder first, so the new and old can be compared, and a
failed run puts them back. The stack file is never opened for writing.

A target stacked with several cameras or optics keeps one stack for each
(``stacks``). A run names one of those stacks, and its own pictures are made
again.

`enhance_target` is the owner of `processing.enhancement.run`. It checks the
run's settings, keeps a picture that is already up to date for its stack
(unless forced), records a ``preview`` job that holds a job slot and makes
the picture with `remake_stack_preview`.
"""

import logging
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from astrometricslib.foundation.errors import InvalidArgumentError, NotFoundError, ProcessingError
from astrometricslib.foundation.jobs.runner import JobHandle
from astrometricslib.foundation.run_abandonment import RunAbandonedError
from astrometricslib.foundation.storage import library_files
from astrometricslib.models.processing_results import RunResult
from astrometricslib.pipelines.shared.stack_entries import (
    newest_stack_path,
    stack_entry_for_path,
    stack_is_spectrum,
)
from astrometricslib.pipelines.shared.stack_preview_path import (
    background_sky_map_path_for,
    color_preview_fits_path_for,
    color_preview_path_for,
    color_preview_record_path_for,
    preview_path_for,
    preview_settings_path_for,
    processed_fits_path_for,
)
from astrometricslib.pipelines.stacking.post_processing.background_gradient import (
    BackgroundGradientOutcome,
    record_background_gradient,
)
from astrometricslib.pipelines.stacking.post_processing.color_from_other_stack import (
    make_color_preview_for_target,
)
from astrometricslib.pipelines.stacking.post_processing.masked_stretch import anchor_for_target
from astrometricslib.pipelines.stacking.post_processing.preview_notices import record_preview_step_notices
from astrometricslib.pipelines.stacking.post_processing.preview_settings import (
    PreviewSettings,
)
from astrometricslib.pipelines.stacking.post_processing.preview_steps import SkippedPreviewStep
from astrometricslib.pipelines.stacking.post_processing.stack_preview import (
    write_stack_preview,
)

logger = logging.getLogger(__name__)

PREVIOUS_PICTURES_FOLDER = "_previous_preview"
"""The folder, beside the stack, that holds the pictures a remake replaced.
One earlier set is kept: a second remake overwrites it."""


def _keep_old_pictures(stacked_path: str) -> list[str]:
    """Copy the stack's current pictures into the previous-pictures folder.

    Parameters
    ----------
    stacked_path : `str`
        Path of the stack.

    Returns
    -------
    kept : `list` [`str`]
        The paths of the copies made. Empty if there were no pictures.
    """
    folder = os.path.join(os.path.dirname(stacked_path), PREVIOUS_PICTURES_FOLDER)
    kept = []
    for picture in (
        preview_path_for(stacked_path),
        processed_fits_path_for(stacked_path),
        preview_settings_path_for(stacked_path),
        background_sky_map_path_for(stacked_path),
        color_preview_path_for(stacked_path),
        color_preview_fits_path_for(stacked_path),
        color_preview_record_path_for(stacked_path),
    ):
        if os.path.isfile(picture):
            library_files.make_folder(folder, exist_ok=True)
            copy = os.path.join(folder, os.path.basename(picture))
            library_files.copy_file_with_metadata(picture, copy)
            kept.append(copy)
    return kept


def _put_old_pictures_back(stacked_path: str, kept: list[str]) -> None:
    """Restore pictures that a failed run removed.

    Parameters
    ----------
    stacked_path : `str`
        Path of the stack.
    kept : `list` [`str`]
        The copies made by `_keep_old_pictures`.
    """
    folder = os.path.dirname(stacked_path)
    for copy in kept:
        library_files.copy_file_with_metadata(copy, os.path.join(folder, os.path.basename(copy)))


@dataclass(frozen=True)
class _MadePicture:
    """What `remake_stack_preview` made.

    Parameters
    ----------
    stack_path, preview_path : `str`
        The stack and its new picture.
    processed_fits_path : `str` or `None`
        The stretched FITS file the picture was drawn from, if written.
    steps_run : `list` [`str`]
        The preview steps that ran, in order.
    previous_pictures : `list` [`str`]
        Copies of the old pictures.
    stack_file_unchanged : `bool`
        Whether the stack file was left as it was.
    color_preview_path : `str` or `None`
        The color picture of a monochrome stack, when one was made.
    color_preview_note : `str` or `None`
        One sentence on the color picture.
    """

    stack_path: str
    preview_path: str
    processed_fits_path: str | None
    steps_run: list[str]
    previous_pictures: list[str]
    stack_file_unchanged: bool
    color_preview_path: str | None
    color_preview_note: str | None


def remake_stack_preview(
    target: Any,
    spectral: bool,
    settings: PreviewSettings,
    keep_previous: bool = True,
    job_id: str | None = None,
    measured_at: datetime | None = None,
    configuration: Any | None = None,
    stack_path: str | None = None,
) -> _MadePicture:
    """Make the preview of one of a target's stacks again.

    Parameters
    ----------
    target : `Target`
        The target that owns the stack.
    spectral : `bool`
        Whether the stack is a spectrum. Left without ``stack_path``, the
        target's newest stack of that kind is used.
    settings : `PreviewSettings`
        Choices for this run that replace the saved settings.
    keep_previous : `bool`, optional
        Copy the current pictures aside first. On by default.
    job_id : `str`, optional
        The job the remake runs in. A step the preview skips is stored as a
        notice row with this id, so the job lists it as a warning.
    measured_at : `datetime`, optional
        When the remake started, with a time zone. Without it no notice row
        is stored (pipeline code does not read the clock).
    configuration : `AppConfiguration`, optional
        Where the quality store lives. The process-wide one if omitted.
    stack_path : `str`, optional
        The stack to make the picture of. It must be one of the target's
        stacks. Left out, the newest stack of the kind.

    Returns
    -------
    result : `_MadePicture`
        Where the picture went, the steps that ran, where the old pictures
        went, and whether the stack file was left unchanged.

    Raises
    ------
    InvalidArgumentError
        If ``stack_path`` is not one of the target's stacks of this kind.
    NotFoundError
        If the target has no such stack, or its file is missing.
    ProcessingError
        If no preview was made. The old pictures are put back first.
    RunAbandonedError
        If the job was cancelled. The old pictures are put back first.
    """
    kind = "spectral stack" if spectral else "stack"
    if stack_path:
        if stack_entry_for_path(target, stack_path) is None:
            raise InvalidArgumentError(
                f"'{stack_path}' is not a {kind} of '{target.id}'.",
                details={"target": target.id, "stack_path": stack_path},
            )
        stacked_path = stack_path
    else:
        stacked_path = newest_stack_path(target, spectral=spectral)
    if not stacked_path:
        raise NotFoundError(f"Target '{target.id}' has no {kind}.", details={"target": target.id})
    if not os.path.isfile(stacked_path):
        raise NotFoundError(
            f"The {kind} file of '{target.id}' is missing: {stacked_path}.", details={"path": stacked_path}
        )

    modified_before = os.path.getmtime(stacked_path)
    kept = _keep_old_pictures(stacked_path) if keep_previous else []
    steps: list[str] = []
    skipped_steps: list[SkippedPreviewStep] = []
    # A spectral stack has no sky gradient worth measuring.
    background_outcomes: list[BackgroundGradientOutcome] | None = None if spectral else []
    try:
        preview_path = write_stack_preview(
            stacked_path,
            settings,
            steps,
            skipped_steps,
            background_outcomes,
            # The masked stretch is for imaging stacks of a nebula or a galaxy.
            object_category=None if spectral else target.object_category,
            target_anchor=None if spectral else anchor_for_target(target),
        )
    except RunAbandonedError:
        # The user cancelled the remake: the old picture goes back.
        if kept:
            _put_old_pictures_back(stacked_path, kept)
        raise
    color_outcome = None
    if preview_path is not None:
        # A monochrome stack also gets its color picture again (see
        # `color_from_other_stack`). It never fails the remake. A color stack
        # is skipped.
        color_outcome = make_color_preview_for_target(target, stacked_path, spectral, skipped_steps)
    record_preview_step_notices(
        skipped_steps, target.id, os.path.basename(stacked_path), job_id, measured_at, configuration
    )
    if background_outcomes is not None:
        record_background_gradient(
            background_outcomes, target.id, os.path.basename(stacked_path), job_id, measured_at, configuration
        )
    if preview_path is None:
        if kept:
            _put_old_pictures_back(stacked_path, kept)
        raise ProcessingError(
            "No preview was made (see the job log). "
            + ("The old pictures were put back." if kept else "The old pictures were removed."),
            details={"target": target.id, "steps_run": steps},
        )
    processed_path = processed_fits_path_for(stacked_path)
    return _MadePicture(
        stack_path=stacked_path,
        preview_path=preview_path,
        processed_fits_path=processed_path if os.path.isfile(processed_path) else None,
        steps_run=steps,
        previous_pictures=kept,
        stack_file_unchanged=os.path.getmtime(stacked_path) == modified_before,
        color_preview_path=color_outcome.path if color_outcome is not None and color_outcome.made else None,
        color_preview_note=color_outcome.summary() if color_outcome is not None else None,
    )


def _check_enhancement_settings(settings: Any) -> PreviewSettings:
    """Check one run's picture choices and turn them into `PreviewSettings`.

    Parameters
    ----------
    settings : `EnhancementSettings` or `None`
        The choices. `None` uses the configured values.

    Returns
    -------
    preview_settings : `PreviewSettings`
        The same choices.

    Raises
    ------
    InvalidArgumentError
        If ``denoise_strength``, ``star_strength`` or ``star_stretch`` is out
        of range.
    """
    if settings is None:
        return PreviewSettings()
    if settings.denoise_strength is not None and not 0.0 <= settings.denoise_strength <= 1.0:
        raise InvalidArgumentError("denoise_strength must be between 0 and 1.")
    if settings.star_strength is not None and not 0.0 <= settings.star_strength <= 1.0:
        raise InvalidArgumentError("star_strength must be between 0 and 1.")
    if settings.star_stretch is not None and not 1.0 <= settings.star_stretch <= 100000.0:
        raise InvalidArgumentError("star_stretch must be between 1 and 100000.")
    return PreviewSettings(
        denoise=settings.denoise,
        denoise_strength=settings.denoise_strength,
        star_toning=settings.star_toning,
        starnet=settings.starnet,
        star_strength=settings.star_strength,
        star_stretch=settings.star_stretch,
    )


def _stack_to_enhance(target: Any, stack_path: str) -> tuple[str, bool]:
    """Find whether the stack a run makes the picture of is a spectrum.

    Parameters
    ----------
    target : `Target`
        The target.
    stack_path : `str`
        The stack the caller named.

    Returns
    -------
    stack_path : `str`
        The stack, as named.
    spectral : `bool`
        Whether it is a spectral stack. A file that is no entry of the target
        is not (the remake then refuses it).
    """
    entry = stack_entry_for_path(target, stack_path)
    return stack_path, entry is not None and stack_is_spectrum(entry)


def _picture_is_current(stacked_path: str) -> bool:
    """Say whether a stack's picture is up to date with the stack and settings.

    Parameters
    ----------
    stacked_path : `str`
        The stack.

    Returns
    -------
    current : `bool`
        `True` when the picture exists, is newer than the stack, and was made
        with the picture settings now in force (see
        `preview_settings.preview_is_out_of_date`).
    """
    from astrometricslib.pipelines.stacking.post_processing.preview_settings import preview_is_out_of_date

    picture = preview_path_for(stacked_path)
    if not (os.path.isfile(picture) and os.path.isfile(stacked_path)):
        return False
    if os.path.getmtime(picture) < os.path.getmtime(stacked_path):
        return False
    return preview_is_out_of_date(stacked_path) is None


def enhance_target(
    target: Any,
    stack: Any,
    settings: Any = None,
    *,
    keep_previous: bool = True,
    force: bool = False,
    catalog: Any,
    measured_at: datetime | None = None,
) -> RunResult:
    """Make a target's preview picture from its stack, as one recorded job.

    Parameters
    ----------
    target : `Target`
        The target that owns the stack.
    stack : `StackConfigurationResult` or `str`
        The stack: one of the target's ``stacks``, or the path of its file.
    settings : `EnhancementSettings`, optional
        Picture choices for this run. Left out, the configured values.
    keep_previous : `bool`, optional
        Copy the current pictures aside first. On by default.
    force : `bool`, optional
        Make the picture even when it is up to date. Without it, and with no
        ``settings``, a picture newer than the stack and made with the
        settings now in force is kept, and the run is ``"skipped"``.
    catalog : `TargetCatalog`
        The target catalog: its settings, and the save of the target.
    measured_at : `datetime`, optional
        When the run started, with a time zone, for the notice rows.

    Returns
    -------
    result : `RunResult`
        The job, the outcome and the stack. ``result.stack.pictures`` lists
        its pictures.

    Raises
    ------
    InvalidArgumentError
        If no stack is named, or it is not one of the target's stacks.
    """
    from astrometricslib.foundation.jobs.runner import current_job_id
    from astrometricslib.foundation.storage.process_locks import acquire_resource_slot
    from astrometricslib.pipelines.pipeline_runs import RunSteps, run_as_job, stack_choice_path
    from astrometricslib.pipelines.shared.target_records import save_run_target

    preview_settings = _check_enhancement_settings(settings)
    stack_path = stack_choice_path(stack)
    if not stack_path:
        raise InvalidArgumentError(
            "A run needs a stack: pass an entry of target.stacks or the path of its stacked file."
        )
    stacked_path, spectral = _stack_to_enhance(target, stack_path)
    keep_picture = not force and settings is None and _picture_is_current(stacked_path)
    config = catalog._config

    def steps(job: JobHandle) -> RunSteps:
        """Make the picture, unless the one there is up to date.

        Returns
        -------
        done : `RunSteps`
            The stack, why nothing was made, and the note on the color
            picture.
        """
        if keep_picture:
            return RunSteps(stacked_path, "the picture is already up to date")
        made = remake_stack_preview(
            target,
            spectral,
            preview_settings,
            keep_previous,
            job_id=current_job_id(),
            measured_at=measured_at,
            configuration=config,
            stack_path=stacked_path,
        )
        # Not a final status: `registered_job` completes the job on the way
        # out and keeps this message.
        job.mark("running", 100, message="Preview made")
        return RunSteps(stacked_path, notes=(made.color_preview_note,) if made.color_preview_note else ())

    slot = None
    if not keep_picture:
        slot = acquire_resource_slot(
            config, "job", config.get_max_concurrent_jobs(), work_name=f"preview {target.id}"
        )
    return run_as_job(
        target,
        steps,
        job_type="preview",
        pipeline="enhancement",
        save=lambda: save_run_target(catalog, target),
        slot=slot,
        working_message="Making the preview",
    )
