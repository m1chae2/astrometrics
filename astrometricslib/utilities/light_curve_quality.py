"""Purpose: Work out the ``quality`` of a light curve from its points.

Description: A star's light curve can come from several nights, and from
several photometry runs. Its quality describes all of its points together, so
both the run that measures a star and the library that reads it back work the
numbers out here, from the points themselves:

- how many of the frames the star could be measured in;
- how many points were left out because the star was too bright;
- how much the brightness scatters beside what the error bars predict.
"""

from collections.abc import Hashable, Iterable, Mapping

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.product_quality import LightCurveQuality, finite_or_none
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

__all__ = [
    "MINIMUM_POINTS_FOR_INDICES",
    "light_curve_quality",
    "scatter_over_predicted",
]

# The fewest usable points a light curve needs for the indices. Stetson J
# multiplies neighbouring points and the chi-square has n - 1 degrees of
# freedom, so a handful of points say little.
MINIMUM_POINTS_FOR_INDICES = TunedParameter(
    name="photometry.minimum_points_for_indices",
    default=5,
    unit="points",
    description="Fewest usable points a light curve needs for the variability indices.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D10",
)


def scatter_over_predicted(values: np.ndarray, errors: np.ndarray) -> float | None:
    """Divide the scatter of a light curve by what its error bars predict.

    The scatter is the sample standard deviation over the mean. The predicted
    scatter is the median of each error bar over its value, for the values
    above zero. These are the ``rms_mag`` and ``error_mag`` of the variability
    indices (`variability_indices.extract_series`), without the step to
    magnitudes, which cancels.

    The rules for the points are those of the variability indices: points that
    are not finite are dropped with their errors, and the errors count only
    when every kept one is finite and above zero.

    Parameters
    ----------
    values : `numpy.ndarray`
        The brightness of each point of one setup and filter, without the
        saturated points: the detrended values, or else the normalized ones.
    errors : `numpy.ndarray`
        The 1-sigma error bar of each value (NaN when unknown).

    Returns
    -------
    ratio : `float` or `None`
        The ratio, near 1 for a constant star with correct error bars. `None`
        with too few points, no usable error bars or a mean that is not above
        zero.
    """
    keep = np.isfinite(values)
    kept_values, kept_errors = values[keep], errors[keep]
    if kept_values.size < resolve(MINIMUM_POINTS_FOR_INDICES).value or float(kept_values.mean()) <= 0.0:
        return None
    if not (np.isfinite(kept_errors).all() and (kept_errors > 0.0).all()):
        return None
    scatter = float(kept_values.std(ddof=1)) / float(kept_values.mean())
    positive = kept_values > 0.0
    predicted = float(np.median(kept_errors[positive] / kept_values[positive]))
    return finite_or_none(scatter / predicted)


def light_curve_quality(
    usable_points: Mapping[str, int],
    saturated_point_count: int,
    session_frame_counts: Mapping[str, int],
    setups: Iterable[tuple[Hashable, np.ndarray, np.ndarray]],
) -> LightCurveQuality:
    """Build the ``quality`` of a whole light curve.

    Parameters
    ----------
    usable_points : `~collections.abc.Mapping` [`str`, `int`]
        How many usable (not saturated) points each session gave. A session
        in which every point was saturated is listed with 0.
    saturated_point_count : `int`
        How many saturated points were left out.
    session_frame_counts : `~collections.abc.Mapping` [`str`, `int`]
        How many frames were measured in each session.
    setups : `~collections.abc.Iterable` [`tuple`]
        For each setup and filter, any name for it, then the brightness of its
        usable points and their error bars.

    Returns
    -------
    quality : `LightCurveQuality`
        The coverage over every session of the star, the number of saturated
        points and the scatter of the setup with the most points (the first of
        equals).
    """
    frame_count = sum(session_frame_counts.get(session, 0) for session in usable_points)
    largest = max(setups, key=lambda setup: setup[1].size, default=None)
    return LightCurveQuality(
        frame_coverage_fraction=sum(usable_points.values()) / frame_count if frame_count else None,
        saturated_points_removed=saturated_point_count,
        scatter_over_predicted=None if largest is None else scatter_over_predicted(largest[1], largest[2]),
    )
