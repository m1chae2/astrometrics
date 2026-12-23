"""Purpose: Measure how sharp a stack is compared with the frames that made it.

Description: A good stack is at least as sharp as the width its input frames
predict. This module measures the star width (FWHM, full width at half
maximum) of every frame in the stack, reusing the widths the frame quality
step already stored and measuring the rest with Siril. It predicts the stack's
width from them, with each frame weighted as the stacking program weighted it,
and measures the star width of the stacked image. It sets the FWHM fields on
the stack's quality summary.
"""

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from astrometricslib.foundation.errors import AstrometricsError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import StarWidthEstimator, record_star_width
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

logger = logging.getLogger(__name__)

# The share of the stack's weight whose frames must have a measured star width
# before the stack's expected width is given. A night whose frames could not be
# measured drops out of the prediction. On NGC 6888 (Nikon D5300) 67 of 156
# frames once had no width, nearly all from the wider second night, and the
# prediction fell to 2.9 px against inputs of 4.7 px, so the sharpness gate
# failed a stack that was not blurred. Below this share the expected width is
# not given and the gate is not checked. Design estimate.
EXPECTED_FWHM_MINIMUM_WEIGHT_SHARE = TunedParameter(
    name="stacking.expected_fwhm_minimum_weight_share",
    default=0.9,
    unit="fraction",
    description="Share of the stack's weight needing a measured frame star width to predict its width.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D80",
)

__all__ = ["measure_fwhm_degradation", "stored_frame_widths"]


def stored_frame_widths(target_id: str, frames: Sequence[Any], configuration: Any = None) -> dict[str, float]:
    """Read the star widths the frame quality step already stored.

    The stored width (``frame.star_width_moffat_px``) and the width of the
    stack are both the middle star of Siril's list (`star_shapes`), so they can
    be compared. Only measured rows of the metric's present definition are
    used, so a width measured in an earlier way is never mixed in.

    Parameters
    ----------
    target_id : `str`
        The target the frames belong to.
    frames : `Sequence`
        The frames (they have ``path``).
    configuration : `AppConfiguration`, optional
        Says where the quality store is. The process-wide one if omitted.

    Returns
    -------
    widths : `dict` [`str`, `float`]
        The stored width of each frame that has one, by path. Empty when the
        store cannot be read; the caller then measures the frames.
    """
    from astrometricslib._internal.drivers.quality_store import MAXIMUM_SUBJECT_IDS_PER_QUERY, QualityStore
    from astrometricslib.models.quality.measurement import MeasurementStatus
    from astrometricslib.pipelines.shared.quality.metrics import (
        FRAME_STAR_WIDTH_MOFFAT_PX,
        definition_version_of,
    )
    from astrometricslib.utilities.frame_identity import frame_subject_id

    version = definition_version_of(FRAME_STAR_WIDTH_MOFFAT_PX)
    path_by_subject = {frame_subject_id(frame.path, target_id): frame.path for frame in frames}
    subjects = list(path_by_subject)
    widths: dict[str, float] = {}
    try:
        store = QualityStore.from_configuration(configuration)
        for start in range(0, len(subjects), MAXIMUM_SUBJECT_IDS_PER_QUERY):
            for row in store.query(
                metric=FRAME_STAR_WIDTH_MOFFAT_PX,
                target_id=target_id,
                library_only=True,
                subject_ids=subjects[start : start + MAXIMUM_SUBJECT_IDS_PER_QUERY],
            ):
                if (
                    row.definition_version == version
                    and row.status == MeasurementStatus.MEASURED
                    and not row.subject.channel
                    and row.value is not None
                ):
                    widths[path_by_subject[row.subject.subject_id]] = float(row.value)
    except (AstrometricsError, OSError, ValueError) as store_error:
        logger.debug("Stored frame widths of '%s' could not be read; measuring: %s", target_id, store_error)
        return {}
    return widths


def _stack_frames_and_weights(
    target_frames: list[Any], diagnostics: dict | None, stack_weight: str | None
) -> tuple[list[Any], list[float] | None]:
    """List the frames in the stack and the weight each had.

    Parameters
    ----------
    target_frames : `list`
        The frames given to the stage.
    diagnostics : `dict` or `None`
        What the stacking run reported. `None` means every frame counts, with
        equal weight.
    stack_weight : `str` or `None`
        The Siril ``-weight`` mode the stack used, `None` for equal weights.

    Returns
    -------
    frames : `list`
        The stack's member frames (see `determine_stack_members`).
    weights : `list` [`float`] or `None`
        Each member's weight, with mean 1, or `None` when the weights are not
        known (the prediction then uses equal weights).
    """
    if diagnostics is None:
        return list(target_frames), None
    from astrometricslib.pipelines.stacking.post_processing.stack_membership import (
        determine_stack_members,
        normalized_weights,
    )

    membership = determine_stack_members(target_frames, diagnostics, stack_weight)
    frames = [member.frame for member in membership.members]
    weights = normalized_weights(membership)
    if not frames or any(weight is None for weight in weights):
        if frames and membership.weights_reason:
            logger.info("Expected stack width uses equal weights: %s", membership.weights_reason)
        return frames or list(target_frames), None
    return frames, [float(weight) for weight in weights if weight is not None]


def measure_fwhm_degradation(
    summary: Any,
    stacked_path: str,
    target_frames: list[Any],
    *,
    diagnostics: dict | None = None,
    stack_weight: str | None = None,
    stored_widths: Mapping[str, float] | None = None,
) -> None:
    """Compare the stacked image's sharpness against its input frames.

    Both sides are measured with Siril (`star_shapes`). Every
    frame in the stack counts, so a stack of several nights is judged against
    all of them, and adding or removing one frame changes the numbers. A
    frame whose width the frame quality step already stored (`stored_widths`)
    is not measured again. The stack is compared with the width its inputs
    predict (see `expected_stack_fwhm`), with each frame weighted as the
    stacking program weighted it, not with their median.

    Sets `summary.stacking_metrics`' FWHM fields in place.

    Parameters
    ----------
    summary : `StackQualitySummary`
        The stack's quality summary. Its FWHM fields are set.
    stacked_path : `str`
        The stacked image.
    target_frames : `list`
        The frames given to the stage.
    diagnostics : `dict`, optional
        What the stacking run reported. It says which frames are in the stack
        and their weights (see `determine_stack_members`). Without it every
        frame counts with equal weight.
    stack_weight : `str`, optional
        The Siril ``-weight`` mode the stack used, `None` for equal weights.
    stored_widths : `Mapping` [`str`, `float`], optional
        Widths already measured with the same estimator, by frame path (see
        `stored_frame_widths`).
    """
    from astrometricslib.pipelines.shared.quality.star_shapes import measure_star_shapes
    from astrometricslib.pipelines.stacking.post_processing.stack_quality import (
        expected_stack_fwhm,
    )

    frames, weights = _stack_frames_and_weights(target_frames, diagnostics, stack_weight)
    known = dict(stored_widths or {})
    missing_paths = list(dict.fromkeys(frame.path for frame in frames if frame.path not in known))
    shapes = measure_star_shapes([*missing_paths, stacked_path])
    known.update({path: shapes[path].width_px for path in missing_paths if shapes[path].width_px is not None})

    input_fwhms: list[float] = []
    input_weights: list[float] = []
    total_weight = 0.0
    for index, frame in enumerate(frames):
        frame_weight = 1.0 if weights is None else weights[index]
        total_weight += frame_weight
        width = known.get(frame.path)
        if width is None:
            continue
        input_fwhms.append(width)
        input_weights.append(frame_weight)
    expected = expected_stack_fwhm(input_fwhms, input_weights)
    if input_fwhms:
        import statistics as _statistics

        summary.stacking_metrics.median_input_fwhm_px = _statistics.median(input_fwhms)
        weight_share = sum(input_weights) / total_weight if total_weight > 0 else 0.0
        minimum_share = float(resolve(EXPECTED_FWHM_MINIMUM_WEIGHT_SHARE).value)
        if weight_share >= minimum_share:
            summary.stacking_metrics.expected_stack_fwhm_px = expected
        else:
            logger.info(
                "Star widths are known for %d of %d stacked frames (%.0f%% of the stack's weight, "
                "below %.0f%%), so the stack's expected width is not given and its sharpness is not judged.",
                len(input_fwhms),
                len(frames),
                100.0 * weight_share,
                100.0 * minimum_share,
            )

    summary.stacking_metrics.stacked_fwhm_px = shapes[stacked_path].width_px
    record_star_width(shapes[stacked_path].width_px, StarWidthEstimator.STACK_SIRIL)
