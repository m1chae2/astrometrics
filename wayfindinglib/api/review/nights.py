"""Purpose: `review.nights`, how good a night's pictures are.

Description: One night's review of its pictures, target by target, and the
analysis of its captured frames. How the equipment did is in
``observatory.performance``. Both reads are slow, so they are marked
`background_job` and a server runs them as a job. Nothing here writes to the
library. Each method is a thin wrapper of one owner function.
"""

from __future__ import annotations

from astrometricslib.jobs import background_job
from wayfindinglib.api.observatory.context import ControlChild
from wayfindinglib.models.session.capture_quality import CaptureSessionAnalysis
from wayfindinglib.models.session.night_quality import NightQuality

__all__ = ["ReviewNights"]


class ReviewNights(ControlChild):
    """The pictures of a night, reached as ``wayfinder.review.nights``.

    A night is named for the local date on which it began, such as
    ``"2026-09-24"``.
    """

    @background_job("diagnostics", grace_period_seconds=20.0)
    def get(self, night: str, *, required: bool = False) -> NightQuality | None:
        """Read the review of one night's pictures.

        It says where each target's time went and which warnings its pictures
        raise. The review is kept until the data behind it change.

        Owner:
            wayfindinglib.tasks.control_tasks.night_quality_task.get_night_quality

        Parameters
        ----------
        night : `str`
            The observing night, such as ``"2026-09-24"``.
        required : `bool`, optional
            Raise `NotFoundError` instead of returning `None` when nothing
            is recorded for the night.

        Returns
        -------
        review : `NightQuality` or `None`
            The night's review, or `None` when nothing is recorded for it.
        """
        from wayfindinglib.tasks.control_tasks.night_quality_task import get_night_quality

        return get_night_quality(self._context, night, required=required)

    @background_job("diagnostics", grace_period_seconds=20.0)
    def get_capture(self, night: str) -> CaptureSessionAnalysis:
        """Analyse one night's captured frames.

        Whether every exposure Ekos finished reached the frame library,
        whether frames carry the measurements later steps need, clipped
        stars, star sharpness and roundness, how much of the night was spent
        exposing, and the recommendations these lead to. The night is judged
        only against the equipment's earlier nights.

        Owner:
            wayfindinglib.tasks.control_tasks.night_history.get_capture_analysis

        Parameters
        ----------
        night : `str`
            The observing night, such as ``"2026-09-24"``.

        Returns
        -------
        analysis : `CaptureSessionAnalysis`
            The night's capture analysis.

        Notes
        -----
        Raises `NotFoundError` if nothing is recorded for the night or no
        telescope and camera are active.
        """
        from wayfindinglib.tasks.control_tasks.night_history import get_capture_analysis

        return get_capture_analysis(self._context, night)
