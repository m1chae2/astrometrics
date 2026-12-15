"""Purpose: `EnhancementPipeline`, the processing sub-API's picture pipeline.

Description: `EnhancementPipeline` is ``Astrometrics.processing.enhancement``.
It makes a stack's preview picture (GraXpert, the Siril stretch, Cosmic
Clarity, the star toning) from the stack that is there (`run`). The picture's
masked stretch picks the object it protects by itself. Each method is a thin
wrapper of one owner function, which it names.
"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from astrometricslib.api._target_frames import _check_target
from astrometricslib.models.processing_results import EnhancementSettings, PreviewRemakeResult
from astrometricslib.models.target import Target
from astrometricslib.pipelines.pipeline_runs import StackChoice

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
        target: Target,
        stack: StackChoice,
        settings: EnhancementSettings | None = None,
        *,
        keep_previous: bool = True,
        force: bool = False,
    ) -> PreviewRemakeResult:
        """Make a target's preview picture from its stack.

        Runs only the picture steps (GraXpert, Siril stretch, Cosmic Clarity,
        star toning), so the stack file is not changed. The app's Stack button
        runs this after `processing.stacking.run`. ``settings`` apply to this
        run only and are never written to the configuration. By default the
        old pictures are copied into a ``_previous_preview`` folder beside the
        stack first, so the two can be compared; a failed run puts them back.
        A monochrome stack whose target also has a color stack from another
        setup gets its color picture made again too. A picture that is
        already up to date (newer than the stack and made with the settings
        now in force) is kept unless ``force`` is set or ``settings`` are
        given.

        Owner:
            astrometricslib.pipelines.stacking.post_processing.preview_remake.enhance_target

        Parameters
        ----------
        target : `Target`
            The target whose stack to make a picture of.
        stack : `StackConfigurationResult` or `str`
            The stack: one of ``target.stacks``, or the path of its file.
            Each stack gets its own pictures.
        settings : `EnhancementSettings`, optional
            Picture choices for this run, such as
            ``EnhancementSettings(denoise=False)``. Left out, the configured
            values.
        keep_previous : `bool`, optional
            Copy the current pictures aside first. On by default.
        force : `bool`, optional
            Make the picture even when it is up to date.

        Returns
        -------
        result : `PreviewRemakeResult`
            Where the picture went, the steps that ran, where the old
            pictures were kept, the color picture with a sentence on it, and
            ``kept_unchanged`` when an up-to-date picture was kept.

        Notes
        -----
        Raises `InvalidArgumentError` if a setting is out of range or
        ``stack`` is not one of the target's stacks; `NotFoundError` if the
        stack file is missing; `ProcessingError` if no
        picture was made.
        """
        from astrometricslib.pipelines.stacking.post_processing.preview_remake import enhance_target

        return enhance_target(
            _check_target(target),
            stack,
            settings,
            keep_previous=keep_previous,
            force=force,
            catalog=self._pipelines._targets,
            measured_at=datetime.now(UTC),
        )
