"""Purpose: Serve the quality advice reads for the app.

Description: The app's quality screens read three groups of facts from the
wayfinding library, and this service gives each read its own method so each
RPC reply has one fixed type.

* Review advice: the dataset report of a target
  (``Wayfinder.review.targets.get_report``), the ranking of targets for tonight
  (``Wayfinder.planner.sky.get_tonight_advice``) and the review of one night's
  pictures (``Wayfinder.review.nights.get``). The app sends ids, which
  `SubjectResolver` turns into the library's objects.
* The depth goal of a target, from ``Wayfinder.planner.packages``
  (`get_depth_goal` and `set_depth_goal`): the plain level a person chose
  (Quick look, Good or Deep), how deep the image is, and the time to reach
  the level.
* The safety status limited to the delegation policy, which says who is in
  control of the equipment.

How the equipment did on a night is served by `PerformanceService`.

This service reads, except for `set_depth_goal`, which keeps a level a
person chose. It does no ranking, grouping or sorting; the library's reply
is passed up as it is.
"""

from datetime import datetime
from typing import Any

from backend.services.subject_resolver import SubjectResolver


class AdvisoryService:
    """Read quality advice from the wayfinding library."""

    def __init__(self, wayfinder: Any) -> None:
        """Keep the Wayfinder that does the work.

        Parameters
        ----------
        wayfinder : `wayfindinglib.Wayfinder`
            The shared Wayfinder.
        """
        self.wayfinder = wayfinder

    @property
    def _resolver(self) -> SubjectResolver:
        """Give the lookup of targets and stars by id.

        Returns
        -------
        resolver : `SubjectResolver`
            Over the Wayfinder's science library.
        """
        return SubjectResolver(self.wayfinder.astrometrics)

    def get_target_report(self, target: str) -> Any:
        """Read the dataset report of one target.

        Parameters
        ----------
        target : `str`
            The target's id or name.

        Returns
        -------
        report : `TargetDatasetReport`
            The report for the target, with its warnings and recommendations.
        """
        return self.wayfinder.review.targets.get_report(self._resolver.target(target))

    def get_tonight_ranking(self, at: str | datetime | None = None) -> Any:
        """Read the ranking of targets for one moment.

        Parameters
        ----------
        at : `str` or `datetime`, optional
            The moment to rank for. Now when left out.

        Returns
        -------
        ranking : `TonightRanking`
            The targets ranked for each use.
        """
        return self.wayfinder.planner.sky.get_tonight_advice(time=at)

    def get_depth_goal(self, target: str) -> Any:
        """Read the depth goal status of one target.

        Parameters
        ----------
        target : `str`
            The target's id or name.

        Returns
        -------
        status : `DepthGoalStatus`
            The chosen level, the image's depth and level, the time to the
            chosen level, and a sentence for the user.
        """
        target_object = self._resolver.target(target)
        return self.wayfinder.planner.packages.get_depth_goal(target_object)

    def set_depth_goal(self, target: str, level: str) -> Any:
        """Choose the depth level of one target.

        Parameters
        ----------
        target : `str`
            The target's id or name.
        level : `str`
            ``"quick_look"``, ``"good"`` or ``"deep"``.

        Returns
        -------
        status : `DepthGoalStatus`
            The status for the new level.
        """
        target_object = self._resolver.target(target)
        return self.wayfinder.planner.packages.set_depth_goal(target_object, level)

    def get_night_quality(self, session_id: str) -> Any:
        """Read the review of one night's pictures.

        Parameters
        ----------
        session_id : `str`
            The night, named for the local date on which it began.

        Returns
        -------
        review : `NightQuality`
            The night's targets and the warnings of their pictures.
        """
        return self.wayfinder.review.nights.get(session_id, required=True)

    def get_safety_status(self) -> Any:
        """Read who is in control of the equipment.

        Returns
        -------
        status : `SafetyStatus`
            The library's safety status, with the delegation policy.
        """
        return self.wayfinder.observatory.get_status(parts=["safety"]).safety
