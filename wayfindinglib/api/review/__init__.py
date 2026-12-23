"""Purpose: `ObservationReview`, how good the pictures and the results are.

Description: `Wayfinder.review` is an `ObservationReview`. It holds two
objects, each reached by name:

* ``nights`` (`ReviewNights`): the pictures of one night, target by target,
  and the analysis of its captured frames.
* ``targets`` (`ReviewTargets`): judgments of a target's data that exist
  already: its dataset report, one star's result, its star shapes and the
  guide error during each frame.

How the equipment did is in ``observatory.performance``. Review reads the same
records and context as `observatory`, so it is built from the `Wayfinder`'s
`Observatory` and shares its context. Each method is a thin wrapper of one
owner function, which its docstring names.
"""

from wayfindinglib.api.review.nights import ReviewNights
from wayfindinglib.api.review.observation_review import ObservationReview
from wayfindinglib.api.review.targets import ReviewTargets

__all__ = [
    "ObservationReview",
    "ReviewNights",
    "ReviewTargets",
]
