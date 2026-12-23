"""Purpose: The states and levels that wayfinding results report.

Description: The state and level of a depth goal. Each name is imported from
the module where its code lives today.
"""

from wayfindinglib.models.planning.depth_goal import DepthGoalState, DepthLevel

__all__ = [
    "DepthGoalState",
    "DepthLevel",
]
