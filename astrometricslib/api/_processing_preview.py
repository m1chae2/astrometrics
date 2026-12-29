"""Purpose: `EnhancementPipeline`, the processing sub-API's picture pipeline.

Description: `EnhancementPipeline` is ``Astrometrics.processing.enhancement``.
It makes a stack's preview picture (GraXpert, the Siril stretch, Cosmic
Clarity, the star toning) from the stack that is there (`run`). The picture's
masked stretch picks the object it protects by itself. Each method is a thin
wrapper of one owner function, which it names.
"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from astrometricslib.models.processing_results import EnhancementSettings, RunResult
from astrometricslib.models.target import Stack

if TYPE_CHECKING:
    from astrometricslib.api.processing import ProcessingPipelines

__all__ = ["EnhancementPipeline"]


class EnhancementPipeline:
    """Make a stack's preview picture.

    Parameters
    ----------
    pipelines : `ProcessingPipelines`
        The processing sub-API this pipeline belongs to.
    """

    def __init__(self, pipelines: ProcessingPipelines) -> None:
        self._pipelines = pipelines

    def run(
        self,
        stack: Stack,
        settings: EnhancementSettings | None = None,
        *,
        force: bool = False,
        save: bool = True,
    ) -> RunResult:
        """Make a stack's preview picture.

        Runs only the picture steps (GraXpert, Siril stretch, Cosmic Clarity,
        star toning), so the stack file is not changed. The app's Stack button
        runs this after `processing.stacking.run`. ``settings`` apply to this
        run only and are never written to the configuration. The
        old pictures are copied into a ``_previous_preview`` folder beside the
        stack first, so the two can be compared; a failed run puts them back.
        A monochrome stack whose target also has a color stack from another
        setup gets its color picture made again too. A picture that is
        already up to date (newer than the stack and made with the settings
        now in force) is kept unless ``force`` is set or ``settings`` are
        given. The run saves its own results.

        Owner:
            astrometricslib.pipelines.stacking.post_processing.preview_remake.enhance_target

        Parameters
        ----------
        stack : `Stack`
            The stack, one of ``target.stacks``. Each stack gets its own
            pictures.
        settings : `EnhancementSettings`, optional
            Picture choices for this run, such as
            ``EnhancementSettings(denoise=False)``. Left out, the configured
            values.
        force : `bool`, optional
            Make the picture even when it is up to date.
        save : `bool`, optional
            `False` does the same work and saves nothing: the library, its
            files and ``stack`` stay as they were. It also works while the
            app or another program is using the library, and on a stack made
            with ``save=False``, which a run that saves refuses. The work is
            always done, as with ``force``. See the notes.

        Returns
        -------
        result : `RunResult`
            The job, the outcome and the stack. ``result.stack.pictures``
            lists its pictures. An up-to-date picture that was kept is
            ``"skipped"``.

        Notes
        -----
        Raises `InvalidArgumentError` if a setting is out of range,
        `NotFoundError` if the stack is not in the library or its file is
        missing, and `ProcessingError` if no picture was made.

        With ``save=False`` the run works on a temporary copy of the library,
        which needs free disk space for its database and the target's stacks.
        ``result.stack`` is the copy of the stack, and the files the run made
        are beside it. They are removed when the program that made them ends,
        so copy what you want to keep. ``result.notes`` lists the checks that
        failed.
        """
        from astrometricslib.pipelines.stacking.post_processing.preview_remake import enhance_target

        if not save:
            return self._pipelines._run_unsaved(
                stack, lambda copied, stack: copied.enhancement.run(stack, settings, force=True)
            )
        target, stack = self._pipelines._owner_of(stack)
        return enhance_target(
            target,
            stack,
            settings,
            force=force,
            catalog=self._pipelines._targets,
            measured_at=datetime.now(UTC),
        )
