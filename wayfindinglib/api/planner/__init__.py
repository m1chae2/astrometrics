"""Purpose: The `planner` of the Wayfinder, split by group.

Description: `Planner` (in `planner.py`) is the root. Its four groups each live
in their own module: `packages.py`, `observations.py`, `sky.py` and
`catalogs.py`. The owner functions behind them are under
`wayfindinglib.observation.planning`; `PlanningContext` there holds the
settings and storage they share.
"""

from wayfindinglib.api.planner.planner import Planner

__all__ = ["Planner"]
