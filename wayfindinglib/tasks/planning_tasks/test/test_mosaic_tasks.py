"""Purpose: Unit tests for mosaic panels and mosaic creation.

Description: Verifies `calculate_panels` spreads panels symmetrically
around the center using the equipment's field of view, and that
`create_mosaic` adds one distinct panel target per panel and, when asked,
one package each. A small in-memory stand-in replaces the science
library's target catalog.
"""

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import Camera, ObservatoryConfiguration, Target, Telescope
from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.models.planning.observation_package import ExposureRequest, FrameType
from wayfindinglib.tasks.planning_tasks.mosaic_tasks import calculate_panels, create_mosaic


class _FakeTargetCatalog:
    """Makes targets and keeps them in a dictionary, as the library does."""

    def __init__(self) -> None:
        """Start with no targets."""
        self.targets: dict[str, Target] = {}

    def get(self, target_id: str) -> Target | None:
        """Find a target it made.

        Returns
        -------
        target : `Target` or `None`
            The target, or `None`.
        """
        return self.targets.get(target_id.replace("_", " "))

    def create(self, name: str, *, sky: SkyCoord) -> Target:
        """Make a target. Its id has spaces for underscores.

        Returns
        -------
        target : `Target`
            The new target.
        """
        target = Target(id=name.replace("_", " "), sky=sky)
        self.targets[target.id] = target
        return target


class _FakeAstrometrics:
    """Holds only the target catalog stand-in."""

    def __init__(self) -> None:
        """Build the target catalog stand-in."""
        self.targets = _FakeTargetCatalog()


def _equipment() -> ObservatoryConfiguration:
    """Build a small refractor and camera pair.

    Returns
    -------
    equipment : `ObservatoryConfiguration`
        A 450 mm telescope with a square sensor.
    """
    telescope = Telescope(id="t1", name="Test Scope", focal_length_mm=450.0, focal_ratio=6.0)
    camera = Camera(id="c1", name="Test Cam", pixel_size_um=3.76, sensor_width_px=3008, sensor_height_px=3008)
    return ObservatoryConfiguration(telescope=telescope, camera=camera)


def _parent() -> Target:
    """Build the parent target the mosaic covers.

    Returns
    -------
    target : `Target`
        NGC 7000.
    """
    return Target(
        id="NGC 7000",
        name="North America",
        sky=SkyCoord("20h 58m 47s", "+44° 19′ 48″", unit=("hourangle", "deg")),
    )


def test_panels_straddle_the_center_using_the_equipment_field_of_view() -> None:
    """A 1x2 grid puts one panel each side of the center, one field apart."""
    equipment = _equipment()
    panels = calculate_panels(None, 180.0, 0.0, 1, 2, 0.0, equipment)
    assert [panel.panel_id for panel in panels] == ["P1_1", "P1_2"]
    separation = panels[1].ra_deg - panels[0].ra_deg
    assert separation == pytest.approx(equipment.fov_width_deg, rel=1e-6)
    assert (panels[0].ra_deg + panels[1].ra_deg) / 2 == pytest.approx(180.0)


def test_a_bad_grid_is_refused() -> None:
    """Zero rows or a 100 percent overlap cannot make a grid."""
    with pytest.raises(InvalidArgumentError):
        calculate_panels(None, 180.0, 0.0, 0, 2, 0.0, _equipment())
    with pytest.raises(InvalidArgumentError):
        calculate_panels(None, 180.0, 0.0, 1, 2, 100.0, _equipment())


def test_create_mosaic_adds_one_target_and_package_per_panel() -> None:
    """A 2x2 grid gives four distinct panel targets and four packages."""
    astrometrics = _FakeAstrometrics()
    panels = calculate_panels(None, 314.695833, 44.33, 2, 2, 10.0, _equipment())
    exposure_requests = [ExposureRequest(frame_type=FrameType.LIGHT, exposure_s=300.0, count=10)]

    plan = create_mosaic(astrometrics, _parent(), panels, exposure_requests, None, packages=True)

    assert len(set(plan.target_ids)) == 4
    assert plan.target_ids[0] == "NGC 7000 P1 1"
    assert [package.target_id for package in plan.packages] == plan.target_ids
    assert all(package.exposure_requests == exposure_requests for package in plan.packages)
    panel_target = astrometrics.targets.targets["NGC 7000 P1 1"]
    assert panel_target.sky.ra.deg == pytest.approx(panels[0].ra_deg)
    assert panel_target.sky.dec.deg == pytest.approx(panels[0].dec_deg)


def test_create_mosaic_can_skip_the_packages() -> None:
    """With packages=False only the panel targets are made."""
    astrometrics = _FakeAstrometrics()
    panels = calculate_panels(None, 180.0, 0.0, 1, 2, 0.0, _equipment())
    plan = create_mosaic(astrometrics, _parent(), panels, None, None, packages=False)
    assert plan.packages == []
    assert len(plan.target_ids) == 2
    again = create_mosaic(astrometrics, _parent(), panels, None, None, packages=False)
    assert again.target_ids == plan.target_ids


def _grid_offsets_deg(
    panels: list, center_ra_deg: float, center_dec_deg: float
) -> dict[str, tuple[float, float]]:
    """Give each panel's offset from the grid center, in degrees.

    Parameters
    ----------
    panels : `list` [`MosaicPanel`]
        The panels.
    center_ra_deg, center_dec_deg : `float`
        The grid center.

    Returns
    -------
    offsets : `dict` [`str`, `tuple` [`float`, `float`]]
        (east, north) offsets by panel id. East is scaled by cos(dec).
    """
    import math

    return {
        panel.panel_id: (
            (panel.ra_deg - center_ra_deg) * math.cos(math.radians(panel.dec_deg)),
            panel.dec_deg - center_dec_deg,
        )
        for panel in panels
    }


def test_zero_rotation_leaves_the_grid_unchanged() -> None:
    """A rotation of 0 gives the same panels as leaving the rotation out."""
    plain = calculate_panels(object(), 150.0, 30.0, 2, 3, 10.0, _equipment())
    turned = calculate_panels(object(), 150.0, 30.0, 2, 3, 10.0, _equipment(), rotation_deg=0.0)
    assert [(p.ra_deg, p.dec_deg) for p in plain] == [(p.ra_deg, p.dec_deg) for p in turned]


def test_ninety_degrees_swaps_the_grid_axes() -> None:
    """At 90 degrees the columns run along declination, not right ascension."""
    equipment = _equipment()
    plain = calculate_panels(object(), 150.0, 0.0, 1, 3, 0.0, equipment)
    turned = calculate_panels(object(), 150.0, 0.0, 1, 3, 0.0, equipment, rotation_deg=90.0)
    plain_offsets = _grid_offsets_deg(plain, 150.0, 0.0)
    turned_offsets = _grid_offsets_deg(turned, 150.0, 0.0)
    # A single row of three columns: east-west before, north-south after.
    assert plain_offsets["P1_3"][0] > 0.5 and abs(plain_offsets["P1_3"][1]) < 1e-6
    assert abs(turned_offsets["P1_3"][0]) < 1e-6
    assert turned_offsets["P1_3"][1] == pytest.approx(-plain_offsets["P1_3"][0], abs=1e-6)
    assert all(panel.rotation_deg == pytest.approx(90.0) for panel in turned)


def test_rotated_panel_centers_round_trip() -> None:
    """Turning the offsets back by the rotation recovers the plain grid."""
    import math

    equipment = _equipment()
    plain = calculate_panels(object(), 150.0, 20.0, 3, 3, 20.0, equipment)
    turned = calculate_panels(object(), 150.0, 20.0, 3, 3, 20.0, equipment, rotation_deg=37.0)
    plain_offsets = _grid_offsets_deg(plain, 150.0, 20.0)
    turned_offsets = _grid_offsets_deg(turned, 150.0, 20.0)
    angle = math.radians(37.0)
    for panel_id, (east, north) in turned_offsets.items():
        recovered_column = east * math.cos(angle) - north * math.sin(angle)
        recovered_row = east * math.sin(angle) + north * math.cos(angle)
        # The east scale differs slightly with dec; allow a small tolerance.
        assert recovered_column == pytest.approx(plain_offsets[panel_id][0], abs=0.05)
        assert recovered_row == pytest.approx(plain_offsets[panel_id][1], abs=0.05)


def test_a_non_finite_rotation_is_refused() -> None:
    """A rotation that is not a number raises InvalidArgumentError."""
    with pytest.raises(InvalidArgumentError, match="rotation_deg"):
        calculate_panels(object(), 150.0, 30.0, 1, 1, 0.0, _equipment(), rotation_deg=float("nan"))


def test_corners_at_zero_rotation_form_the_field_of_view_around_the_center() -> None:
    """With no rotation at declination 0, corners sit half a field away."""
    equipment = _equipment()
    (panel,) = calculate_panels(None, 180.0, 0.0, 1, 1, 0.0, equipment)
    half_width = equipment.fov_width_deg / 2.0
    half_height = equipment.fov_height_deg / 2.0
    expected = [
        (180.0 - half_width, -half_height),
        (180.0 + half_width, -half_height),
        (180.0 + half_width, half_height),
        (180.0 - half_width, half_height),
    ]
    assert len(panel.corners) == 4
    for corner, (expected_ra, expected_dec) in zip(panel.corners, expected, strict=True):
        assert corner.ra_deg == pytest.approx(expected_ra, abs=1e-3)
        assert corner.dec_deg == pytest.approx(expected_dec, abs=1e-9)


def test_corners_at_ninety_degrees_swap_the_field_axes() -> None:
    """At 90 degrees the field height runs along right ascension."""
    equipment = _equipment()
    (panel,) = calculate_panels(None, 180.0, 0.0, 1, 1, 0.0, equipment, rotation_deg=90.0)
    half_width = equipment.fov_width_deg / 2.0
    half_height = equipment.fov_height_deg / 2.0
    lower_left = panel.corners[0]
    assert lower_left.ra_deg == pytest.approx(180.0 - half_height, abs=1e-3)
    assert lower_left.dec_deg == pytest.approx(half_width, abs=1e-9)
    assert panel.rotation_convention.startswith("Degrees east of north")


def test_corners_of_a_rotated_panel_stay_a_rectangle_around_the_panel_center() -> None:
    """Corners average to the center; opposite ones span the diagonal."""
    import math

    equipment = _equipment()
    panels = calculate_panels(None, 100.0, 10.0, 2, 2, 10.0, equipment, rotation_deg=37.0)
    diagonal = math.hypot(equipment.fov_width_deg, equipment.fov_height_deg)
    for panel in panels:
        mean_ra = sum(corner.ra_deg for corner in panel.corners) / 4.0
        mean_dec = sum(corner.dec_deg for corner in panel.corners) / 4.0
        assert mean_ra == pytest.approx(panel.ra_deg, abs=1e-2)
        assert mean_dec == pytest.approx(panel.dec_deg, abs=1e-2)
        first, third = panel.corners[0], panel.corners[2]
        separation = math.hypot(
            (third.ra_deg - first.ra_deg) * math.cos(math.radians(panel.dec_deg)),
            third.dec_deg - first.dec_deg,
        )
        assert separation == pytest.approx(diagonal, rel=1e-2)
