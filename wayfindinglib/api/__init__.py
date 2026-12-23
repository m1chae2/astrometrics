"""Purpose: The four sub-APIs of the Wayfinder.

Description: `Observatory` (the telescope and everything around it),
`Planner` (decide what to observe),
`ObservationExecution` (run the package of a night) and
`ObservationReview` (what a target's data are worth) live here, in
`observatory/`, `planner/`, `execution.py` and `review/`. `Wayfinder` builds
them; never import `wayfindinglib.tasks` or `wayfindinglib.drivers` directly.

Each name is loaded on first use (module `__getattr__`, PEP 562) from the
lookup table below. Loading `observatory` eagerly would make importing
`planner` also import the hardware tasks, and planning must stay free
of hardware.
"""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from wayfindinglib.api.execution import ObservationExecution
    from wayfindinglib.api.observatory import Observatory
    from wayfindinglib.api.planner import Planner
    from wayfindinglib.api.review import ObservationReview

__all__ = [
    "ObservationExecution",
    "ObservationReview",
    "Observatory",
    "Planner",
]


def __getattr__(name: str) -> type:
    """Load a sub-API class on first use.

    Parameters
    ----------
    name : `str`
        The attribute asked for.

    Returns
    -------
    resolved : `type`
        The class.

    Raises
    ------
    AttributeError
        If `name` is not an export of this package.
    """
    lazy_exports = {
        "Observatory": "wayfindinglib.api.observatory",
        "Planner": "wayfindinglib.api.planner",
        "ObservationExecution": "wayfindinglib.api.execution",
        "ObservationReview": "wayfindinglib.api.review",
    }
    if name not in lazy_exports:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(lazy_exports[name]), name)
