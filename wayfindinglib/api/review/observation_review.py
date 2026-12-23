"""Purpose: `ObservationReview`, the `review` area of the `Wayfinder`.

Description: `Wayfinder.review` is an `ObservationReview`. It holds one
object, ``targets``, over the context it shares with `observatory`, and has no
methods of its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from wayfindinglib.api.observatory.context import ControlChild
from wayfindinglib.api.review.targets import ReviewTargets

if TYPE_CHECKING:
    from wayfindinglib.api.observatory.observatory import Observatory

__all__ = ["ObservationReview"]


class ObservationReview(ControlChild):
    """What the data of a target are worth.

    Parameters
    ----------
    observatory : `Observatory`
        The `Wayfinder`'s hardware sub-API. Review shares its context
        (configuration, storage and records) and holds no other state.
    """

    targets: ReviewTargets

    def __init__(self, observatory: Observatory) -> None:
        """Share the context of `observatory` with the review object.

        Parameters
        ----------
        observatory : `Observatory`
            The hardware sub-API whose context is shared.
        """
        super().__init__(observatory._context)
        self.targets = ReviewTargets(self._context)
