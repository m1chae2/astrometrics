"""Purpose: Forecasts for the tests of the planning code.

Description: The science library makes the forecasts
(``processing.stacking.check_frames``). The tests use made-up libraries, so
`forecasts_from` answers with the science library's own rule: the stack holds
every frame of its setup, and the test says how noisy it is.
"""

import math
import statistics
from types import SimpleNamespace

from astrometricslib import PlannedExposures, Target
from astrometricslib._internal.stacking import hour_still_helps, noise_ratio_after


def forecasts_from(noise_over_predicted: float | None) -> SimpleNamespace:
    """Build the ``processing`` part of a made-up library.

    Parameters
    ----------
    noise_over_predicted : `float` or `None`
        The noise of every stack over the noise its frames predict. ``None``
        when that is not known.

    Returns
    -------
    processing : `types.SimpleNamespace`
        Holds ``stacking.check_frames``, which only makes forecasts.
    """

    def check_frames(target: Target, *, planned: PlannedExposures) -> SimpleNamespace:
        """Forecast planned exposures.

        Returns
        -------
        check : `types.SimpleNamespace`
            Holds the ``forecast``.
        """
        own = [frame for frame in target.frames if frame.configuration_id == planned.configuration_id]
        exposure_s = math.fsum(frame.capture.exposure_s or 0.0 for frame in own)
        added_s = planned.count * planned.exposure_s
        skies = [frame.quality.sky_glow for frame in own if frame.quality.sky_glow]
        sky = planned.sky_rate_e_per_s_per_px
        usual_over_planned = statistics.median(skies) / sky if sky and skies else 1.0
        helps = hour_still_helps(
            exposure_s,
            added_s,
            noise_over_predicted=noise_over_predicted,
            usual_over_planned_sky=usual_over_planned,
        )
        return SimpleNamespace(
            forecast=SimpleNamespace(
                exposure_s=exposure_s + added_s,
                noise_ratio=noise_ratio_after(
                    exposure_s,
                    added_s,
                    noise_over_predicted=noise_over_predicted,
                    usual_over_planned_sky=usual_over_planned,
                ),
                more_time_helps=helps if noise_over_predicted is not None else (None if helps else False),
                limiting_magnitude=None,
            )
        )

    return SimpleNamespace(stacking=SimpleNamespace(check_frames=check_frames))
