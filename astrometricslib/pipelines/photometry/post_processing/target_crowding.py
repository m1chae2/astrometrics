"""Find how crowded the target's own star is.

Only a target that is a single star has one. The target's kind is read from
its name (`classify_target_name`), and its star is found by its catalog
identity (`find_star_named`): the identified star whose id or name equals the
target's id or common name.
"""

from collections.abc import Sequence
from typing import Any

from astrometricslib.models.target import TargetObjectType
from astrometricslib.pipelines.photometry.batch import find_star_named
from astrometricslib.pipelines.photometry.post_processing.record_quality import TargetCrowding
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState
from astrometricslib.utilities.target_classification import classify_target_name


def target_crowding(states: Sequence[StarRunState], target: Any) -> TargetCrowding | None:
    """Find how crowded the target star is, from the reference frame.

    Parameters
    ----------
    states : `Sequence` [`StarRunState`]
        The run's stars, with their light curves.
    target : `Target`
        The run's target: its id, common name and kind.

    Returns
    -------
    crowding : `TargetCrowding` or `None`
        `None` when the target is not a single star or no identified star
        carries its name.
    """
    if classify_target_name(target.id) is not TargetObjectType.STAR:
        return None
    star = find_star_named(list(states), (target.id, target.name))
    if star is None:
        return None
    return TargetCrowding(
        star_id=star.star_id,
        crowded=star.crowded,
        nearest_neighbor_distance_px=star.nearest_neighbor_distance_px,
        nearest_neighbor_flux_ratio=star.nearest_neighbor_flux_ratio,
    )
