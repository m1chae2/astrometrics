"""Purpose: Forecasts for the tests of the planning and report code.

Description: The science library makes the forecasts
(``processing.stacking.check_frames``). The tests use made-up libraries that
only hold rows, so `forecasts_from` answers from those rows with the science
library's own rule. `made_up_stack` builds one stack with its forecast.
"""

import math
import statistics
from collections.abc import Callable, Iterable
from types import SimpleNamespace
from typing import Any

from astrometricslib import PlannedExposures, Target
from astrometricslib._internal.stacking import noise_ratio_after
from wayfindinglib.analytics.result_quality.efficiency import SKY_RATE_METRIC
from wayfindinglib.analytics.result_quality.stack_frames import (
    FRAME_WEIGHT_METRIC,
    NOISE_RATIO_METRIC,
    StackFrames,
)


def _helps(noise_over_predicted: float | None) -> bool | None:
    """Say whether twice the exposure cuts the noise by at least 10%.

    Returns
    -------
    helps : `bool` or `None`
        The verdict. ``None`` when the ratio is not known.
    """
    if noise_over_predicted is None:
        return None
    return noise_ratio_after(1.0, 1.0, noise_over_predicted=noise_over_predicted) <= 0.9


def made_up_stack(noise_over_predicted: float | None = 1.0, **values: Any) -> StackFrames:
    """Build a stack of one hour of 60 s frames.

    Parameters
    ----------
    noise_over_predicted : `float` or `None`, optional
        Its measured noise over its predicted noise.
    **values
        Other fields to set.

    Returns
    -------
    stack : `StackFrames`
        The stack.
    """
    usual = {
        "stack_subject_id": "T/a.fits",
        "exposure_s": 3600.0,
        "usual_exposure_s": 60.0,
        "measured_over_predicted": noise_over_predicted,
        "noise_ratio_of_doubling": noise_ratio_after(1.0, 1.0, noise_over_predicted=noise_over_predicted),
        "more_time_helps": _helps(noise_over_predicted),
    }
    return StackFrames.model_validate({**usual, **values})


def forecasts_from(rows: Callable[[], Iterable[Any]]) -> SimpleNamespace:
    """Build the ``processing`` part of a made-up library.

    Parameters
    ----------
    rows : `~collections.abc.Callable`
        Gives the stored rows of the library.

    Returns
    -------
    processing : `types.SimpleNamespace`
        Holds ``stacking.check_frames``, which only makes forecasts.
    """

    def check_frames(target: Target, *, planned: PlannedExposures) -> SimpleNamespace:
        """Forecast planned exposures from the rows.

        Returns
        -------
        check : `types.SimpleNamespace`
            Holds the ``forecast``.
        """
        stack = next(s for s in target.stacks if s.configuration_id == planned.configuration_id)
        own = [row for row in rows() if row.subject.target_id == target.id and row.value is not None]
        weighed = {row.subject.subject_id for row in own if row.metric == FRAME_WEIGHT_METRIC}
        exposure_s = math.fsum(
            frame.capture.exposure_s or 0.0
            for frame in target.frames
            if target._frame_subject_id(frame) in weighed
            and frame.configuration_id == planned.configuration_id
        )
        stack_id = target._frame_subject_id(stack.stacked_image)
        ratio = next(
            (
                row.value
                for row in own
                if (row.subject.subject_id, row.metric) == (stack_id, NOISE_RATIO_METRIC)
            ),
            None,
        )
        skies = [row.value for row in own if row.metric == SKY_RATE_METRIC]
        sky = planned.sky_rate_e_per_s_per_px
        return SimpleNamespace(
            forecast=SimpleNamespace(
                noise_ratio=noise_ratio_after(
                    exposure_s,
                    planned.count * planned.exposure_s,
                    noise_over_predicted=ratio,
                    usual_over_planned_sky=statistics.median(skies) / sky if sky and skies else 1.0,
                ),
                more_time_helps=_helps(ratio),
                limiting_magnitude=None,
            )
        )

    return SimpleNamespace(stacking=SimpleNamespace(check_frames=check_frames))
