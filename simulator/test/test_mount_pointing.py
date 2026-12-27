"""Purpose: Test the pointing errors and faults of the simulated telescope."""

import pytest

from simulator.goto_scatter import GotoScatterSettings
from simulator.mount_driver import REAL_MOUNT
from simulator.mount_pointing import DRIVER_STEPS, STEP_ORIGIN, MountPointing, position_from_steps
from simulator.trouble import Trouble

LST = 6.0
"""The sidereal time of the made-up mount, in hours."""


class Mount:
    """A mount as the driver reports it, and the picture's shift."""

    def __init__(self) -> None:
        """Point at 3 hours east, declination 40, with nothing learned."""
        self.learned = (0.0, 0.0)
        self.target = (0.0, 0.0)
        """What was asked for, in hours and degrees."""
        self.state = "Ok"
        self.shift: tuple[float, float] | None = None
        self.point(-3.0, 40.0)

    def point(self, hour_angle: float, dec: float) -> None:
        """Stand at a place, on the side of the pier the driver chooses."""
        flipped = hour_angle > 0.0
        axis = (180.0 - dec) if flipped else dec
        from_home = hour_angle + (-6.0 if flipped else 6.0)
        self.ra_steps = STEP_ORIGIN + from_home / 24.0 * DRIVER_STEPS[0]
        self.dec_steps = STEP_ORIGIN + axis / 360.0 * DRIVER_STEPS[1]

    def read_all(self, names: list[str]) -> dict[str, str]:
        """Answer as ``indi_getprop`` does.

        Returns
        -------
        values : `dict` [`str`, `str`]
            By name.
        """
        hour_angle, dec = position_from_steps(self.ra_steps, self.dec_steps)
        raw_ra = (LST - hour_angle) % 24.0
        values = {
            "EQUATORIAL_EOD_COORD.RA": raw_ra + self.learned[0] / 15.0,
            "EQUATORIAL_EOD_COORD.DEC": dec + self.learned[1],
            "EQUATORIAL_EOD_COORD._STATE": self.state,
            "TARGET_EOD_COORD.RA": self.target[0],
            "TARGET_EOD_COORD.DEC": self.target[1],
            "ALIGNTELESCOPECOORDS.ALIGNTELESCOPE_RA": raw_ra,
            "ALIGNTELESCOPECOORDS.ALIGNTELESCOPE_DE": dec,
            "CURRENTSTEPPERS.RAStepsCurrent": self.ra_steps,
            "CURRENTSTEPPERS.DEStepsCurrent": self.dec_steps,
        }
        full = {f"{REAL_MOUNT}.{name}": str(value) for name, value in values.items()}
        return {name: full[name] for name in names}

    def write(self, setting: str) -> None:
        """Take the shift."""
        ra, _, dec = setting.partition("=")[2].partition(";")
        self.shift = (float(ra), float(dec))


@pytest.fixture
def mount() -> Mount:
    """Give the mount.

    Returns
    -------
    mount : `Mount`
        In the east.
    """
    return Mount()


@pytest.mark.parametrize(("hour_angle", "dec"), [(-3.0, 40.0), (3.0, 40.0), (-5.0, -20.0), (0.5, 80.0)])
def test_the_steps_say_where_it_points(mount: Mount, hour_angle: float, dec: float) -> None:
    """On both sides of the pier."""
    mount.point(hour_angle, dec)
    assert position_from_steps(mount.ra_steps, mount.dec_steps) == pytest.approx((hour_angle, dec))


def test_a_wrong_home_changes_sign_with_the_side_of_the_pier(mount: Mount) -> None:
    """319 arcmin off at first, and 639 after a sync and a change of side."""
    pointing = MountPointing(mount.read_all, mount.write, None, Trouble(dec_home_deg=5.32))
    pointing.check()
    assert mount.shift == pytest.approx((0.0, 5.32))

    mount.learned = (0.0, 5.32)
    pointing.check()
    assert mount.shift == pytest.approx((0.0, 0.0), abs=1e-6)

    mount.point(3.0, 40.0)
    pointing.check()
    assert mount.shift == pytest.approx((0.0, -10.64))


def test_the_play_opens_on_the_way_back_and_tracking_closes_it(mount: Mount) -> None:
    """29 arcmin, which the sky turns in 116 seconds."""
    pointing = MountPointing(mount.read_all, mount.write, None, Trouble(ra_play_arcmin=29.0))
    pointing.check()
    assert mount.shift == pytest.approx((0.0, 0.0), abs=1e-6)
    per_degree = DRIVER_STEPS[0] / 360.0

    mount.ra_steps -= 10.0 * per_degree
    pointing.check()
    assert abs(mount.shift[0]) == pytest.approx(29.0 / 60.0)

    mount.ra_steps += 58.0 * 15.041 / 3600.0 * per_degree
    pointing.check()
    assert abs(mount.shift[0]) == pytest.approx(14.5 / 60.0, abs=0.002)

    mount.ra_steps += 60.0 * 15.041 / 3600.0 * per_degree
    pointing.check()
    assert mount.shift == pytest.approx((0.0, 0.0), abs=1e-3)


def test_each_new_destination_has_its_own_error_and_a_sync_ends_it(mount: Mount) -> None:
    """A correction goes to the same place, so it draws none."""
    scatter = GotoScatterSettings(
        mean_ra_arcsec=100.0, mean_dec_arcsec=-200.0, sigma_ra_arcsec=50.0, sigma_dec_arcsec=50.0, seed=1
    )
    pointing = MountPointing(mount.read_all, mount.write, scatter)

    def slew(hour_angle: float) -> None:
        """Go somewhere and arrive."""
        mount.target = ((LST - hour_angle) % 24.0, 40.0)
        mount.state = "Busy"
        pointing.check()
        mount.point(hour_angle, 40.0)
        mount.state = "Ok"
        pointing.check()

    slew(-2.0)
    first = mount.shift
    assert max(map(abs, first)) > 0.01
    mount.learned = first
    pointing.check()
    assert mount.shift == pytest.approx((0.0, 0.0), abs=1e-3)
    slew(-2.0)
    assert len(pointing.draws) == 1
    # The driver uses another sync, so its report jumps. The sky does not.
    mount.learned = (first[0] + 3.0, first[1] - 1.0)
    slew(-2.0)
    assert len(pointing.draws) == 1
    slew(-4.0)
    assert len(pointing.draws) == 2
    assert max(map(abs, mount.shift)) > 0.01


def test_a_silent_mount_changes_nothing(mount: Mount) -> None:
    """The last shift stays."""
    pointing = MountPointing(lambda names: {}, mount.write)
    assert pointing.check() is None
    assert mount.shift is None


def test_the_faults_are_read_from_one_text() -> None:
    """A wrong name or number is refused, so that no test runs without it."""
    trouble = Trouble.from_text("dec-home=5.3, ra-play=29,filter-focus=53")
    assert trouble == Trouble(5.3, 29.0, 53.0)
    assert not Trouble.from_environment({}).moves_the_aim
    for text in ("dec_home=1", "ra-play=-3", "ra-play=x", "filter-focus=nan"):
        with pytest.raises(ValueError, match=r"."):
            Trouble.from_text(text)
