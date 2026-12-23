"""Purpose: Unit tests for Wayfinder high-level interface class.

Description: Verifies that Wayfinder can be instantiated, performs
target Alt/Az visibility calculations, and handles sequence/mosaic
planning configurations correctly.
"""

from astrometricslib import AppConfiguration, StellarObject
from wayfindinglib import Wayfinder
from wayfindinglib.models.planning.star_values import sky_from_degrees


def test_wayfinder_initialization() -> None:
    """Verify Wayfinder interface instantiates and configures its sub-APIs."""
    config = AppConfiguration()
    wayfinder = Wayfinder(config)
    assert wayfinder.observatory is not None
    assert wayfinder.planner is not None
    assert wayfinder.execution is not None
    assert wayfinder.review is not None


def test_wayfinder_composes_the_three_root_function_astrometrics() -> None:
    """Verify Wayfinder holds observatory, planner and execution."""
    from wayfindinglib import ObservationExecution, ObservationReview
    from wayfindinglib.api.observatory import Observatory
    from wayfindinglib.api.planner import Planner

    config = AppConfiguration()
    wayfinder = Wayfinder(config)

    assert isinstance(wayfinder.observatory, Observatory)
    assert isinstance(wayfinder.planner, Planner)
    assert isinstance(wayfinder.execution, ObservationExecution)
    assert isinstance(wayfinder.review, ObservationReview)
    assert wayfinder.planner._context.butler is wayfinder.execution._butler


def test_wayfinder_planning() -> None:
    """Verify Wayfinder works out mosaic panels around a target."""
    config = AppConfiguration()
    wayfinder = Wayfinder(config)

    center = StellarObject(id="M 13", name="M 13", sky=sky_from_degrees(250.172, 36.4599))
    panels = wayfinder.planner.sky.get_panels(center, 2, 2, overlap_pct=10.0)
    assert len(panels) == 4


def test_wayfinder_get_panels_handles_a_center_at_zero() -> None:
    """Verify get_panels does not crash on a center at 0, 0.

    A never-plate-solved target's placeholder position is 0, 0, which once
    raised an astropy angle-parsing error.
    """
    config = AppConfiguration()
    wayfinder = Wayfinder(config)

    center = StellarObject(id="P", name="P", sky=sky_from_degrees(0.0, 0.0))
    panels = wayfinder.planner.sky.get_panels(center, 2, 2, overlap_pct=10.0)
    assert len(panels) == 4
