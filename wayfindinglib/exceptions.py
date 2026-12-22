"""Purpose: The errors that belong to the wayfinding library.

Description: The error categories shared with the science library
(`NotFoundError`, `InvalidArgumentError` and the rest) come from
`astrometricslib.exceptions`. Each name here is imported from the module where
its code lives today.

`UnsafeMotionError` is raised when a command to the mount is not sent because
it is not known to be safe, for example because the telescope would point
below the horizon. It is a `ConflictError`. Its message is a sentence for the
user, and ``details["reason"]`` is one of the `UnsafeMotionReason` values.
"""

from wayfindinglib.data_access.delegation_policy_reader import DelegationPolicyValidationError
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError, UnsafeMotionReason
from wayfindinglib.models.session.observation_session import PlanRevisionConflictError

__all__ = [
    "DelegationPolicyValidationError",
    "PlanRevisionConflictError",
    "UnsafeMotionError",
    "UnsafeMotionReason",
]
