"""Purpose: Judge a target's data for the suggestions.

Description: `build_advisory` judges a target's data by kind. The planner
needs the `"quality"` report when it refreshes its suggestions.
`review.targets` calls the owner directly (`build_target_dataset_report`).
The advice is worked out on demand and never stored.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from astrometricslib import Target
from astrometricslib.arguments import check_choice
from wayfindinglib.tasks.planning_tasks.planning_context import library_target

if TYPE_CHECKING:
    from wayfindinglib.models.planning.target_report import TargetDatasetReport

__all__ = ["AdvisoryKind", "build_advisory"]

AdvisoryKind = Literal["quality"]
"""The kinds of advice `build_advisory` gives."""


def build_advisory(
    kind: AdvisoryKind,
    target: str | Target,
    *,
    astrometrics: Any,
    butler: Any,
    config: Any,
) -> TargetDatasetReport:
    """Judge a target's data.

    Parameters
    ----------
    kind : `str`
        ``"quality"``, for the target dataset report.
    target : `str` or `Target`
        The target, by id or as a `Target`.
    astrometrics : `astrometricslib.Astrometrics`
        The science library handle.
    butler : `DiskButler`
        The record store.
    config : `AppConfiguration`
        The application configuration.

    Returns
    -------
    advice : `TargetDatasetReport`
        The report.
    """
    from wayfindinglib.tasks.planning_tasks.target_report_tasks import build_target_dataset_report

    check_choice("kind", kind, ("quality",))
    resolved = target if isinstance(target, Target) else library_target(astrometrics, target)
    return build_target_dataset_report(resolved, astrometrics=astrometrics, butler=butler, config=config)
