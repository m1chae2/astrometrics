"""Purpose: Serve the quality advice reads for the app.

Description: The app's quality screens read two groups of facts from the
wayfinding library, and this service gives each read its own method so each
RPC reply has one fixed type.

* Review advice: the dataset report of a target
  (``Wayfinder.review.targets.get_report``) and the review of one night's
  pictures (``Wayfinder.review.nights.get``). The app sends ids, which
  `SubjectResolver` turns into the library's objects.
* The safety status limited to the delegation policy, which says who is in
  control of the equipment.

How the equipment did on a night is served by `PerformanceService`.

This service only reads. It does no grouping or sorting; the library's reply is
passed up as it is.
"""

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
