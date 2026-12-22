"""How close the target's own star must be to the target's position.

The photometry and spectroscopy runs find the target's star by its catalog
name. This limit is the distance check on that match.
"""

from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

__all__ = ["MAXIMUM_TARGET_DISTANCE_ARCSEC"]

# The target's own star must lie within this distance of the target's catalog
# position, in arcseconds. A target star is centered in the frame and the
# target position comes from SIMBAD to well under an arcsecond. The pointing
# error of the mount is under two arcminutes, but the catalog position is
# used, not the pointing, so the allowance only covers proper motion and the
# measured star position (about 2 pixels = 4 arcsec). 30 arcsec is generous
# and still rejects the neighboring star of a crowded field.
MAXIMUM_TARGET_DISTANCE_ARCSEC = TunedParameter(
    name="photometry.maximum_target_distance_arcsec",
    default=30.0,
    unit="arcsec",
    description="Farthest the target's own star may lie from the target's catalog position.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-19",
)
