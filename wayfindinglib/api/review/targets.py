"""Purpose: `ReviewTargets`, judgments of a target's data (``review.targets``).

Description: Judges the data of a target that exist already. The report is
worked out on demand and never stored. The advice that looks ahead
(`planner.suggest`) is in `planner`.
"""

from __future__ import annotations

from astrometricslib import Target
from wayfindinglib.api.observatory.context import ControlChild
from wayfindinglib.models.planning.target_report import TargetDatasetReport

__all__ = ["ReviewTargets"]


class ReviewTargets(ControlChild):
    """Judgments of targets, as ``wayfinder.review.targets``."""

    def get_report(self, target: Target) -> TargetDatasetReport:
        """Report on a target's dataset.

        It summarizes each capture setting, lists warnings and
        recommendations in priority order, and gives a starting point when
        the target has no frames.

        Owner:
            wayfindinglib.tasks.planning_tasks.target_report_tasks.build_target_dataset_report

        Parameters
        ----------
        target : `Target`
            The target.

        Returns
        -------
        report : `TargetDatasetReport`
            The report.
        """
        from wayfindinglib.tasks.planning_tasks.target_report_tasks import build_target_dataset_report

        context = self._context
        return build_target_dataset_report(
            target, astrometrics=context.astrometrics, butler=context.butler, config=context.config
        )
