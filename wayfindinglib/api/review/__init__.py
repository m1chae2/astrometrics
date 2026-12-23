"""Purpose: `ObservationReview`, the judgment of a target's data.

Description: `Wayfinder.review` is an `ObservationReview`. It holds one
object, ``targets`` (`ReviewTargets`), which gives the dataset report of a
target.

How the equipment did is in ``observatory.performance``, and how good a frame
or a stack is in its ``quality``. Review reads the same records and context as
`observatory`, so it is built from the `Wayfinder`'s `Observatory` and shares
its context.
"""

from wayfindinglib.api.review.observation_review import ObservationReview
from wayfindinglib.api.review.targets import ReviewTargets

__all__ = [
    "ObservationReview",
    "ReviewTargets",
]
