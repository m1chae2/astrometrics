"""Purpose: Test where the simulated cameras are made to look."""

import pytest

from simulator.goto_scatter import GotoScatterSettings
from simulator.mount_driver import REAL_MOUNT
from simulator.mount_pointing import DRIVER_STEPS, STEP_ORIGIN, MountPointing, position_from_steps
from simulator.trouble import PERFECT_MOUNT, Trouble

LST = 6.0
"""The sidereal time of the made-up mount, in hours."""
STEPS_PER_DEGREE = DRIVER_STEPS[0] / 360.0
SKY_STEPS_PER_SECOND = 15.041 / 3600.0 * STEPS_PER_DEGREE


class Mount:
    """A mount as the driver reports it, and the picture's shift."""

    def __init__(self) -> None:
        """Point at 3 hours east, declination 40, with nothing learned."""
        self.learned = (0.0, 0.0)
        self.target = (0.0, 0.0)
        """What was asked for, in hours and degrees."""
        self.state = "Ok"
        self.shift: tuple[float, float] | None = None
        self.place: tuple[float, float] | None = None
        """The true position last written, in hours and degrees."""
        self.now = 0.0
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

    def write(self, setting: str) -> bool:
        """Take the shift of the main camera, or the true position.

        Returns
        -------
        is_known : `bool`
            `True`: both properties are there.
        """
        name, _, values = setting.partition("=")
        first, _, second = values.partition(";")
        if "EQUATORIAL_PE" in name:
            self.place = (float(first), float(second))
        else:
            self.shift = (float(first), float(second))
        return True

    def west_of_report_degrees(self) -> float:
        """Say how far west of the mount's report the cameras look.

        Returns
        -------
        degrees : `float`
            On the right ascension axis.
        """
        hour_angle, _ = position_from_steps(self.ra_steps, self.dec_steps)
        reported = (LST - hour_angle) % 24.0 + self.learned[0] / 15.0
        return ((reported - self.place[0] + 12.0) % 24.0 - 12.0) * 15.0

    def track(self, pointing: MountPointing, seconds: int) -> None:
        """Track for a while, with a look every second."""
        for _ in range(seconds):
            self.now += 1.0
            self.ra_steps += SKY_STEPS_PER_SECOND
            pointing.check()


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
    faults = Trouble.from_text(f"dec-home=5.32,{PERFECT_MOUNT}")
    pointing = MountPointing(mount.read_all, mount.write, None, faults)
    pointing.check()
    assert mount.shift == pytest.approx((0.0, 5.32))

    mount.learned = (0.0, 5.32)
    pointing.check()
    assert mount.shift == pytest.approx((0.0, 0.0), abs=1e-6)

    mount.point(3.0, 40.0)
    pointing.check()
    assert mount.shift == pytest.approx((0.0, -10.64))


def test_the_play_is_on_and_both_cameras_see_the_telescope_stand_still(mount: Mount) -> None:
    """After a slew east the star slides while the mount says it tracks."""
    pointing = MountPointing(mount.read_all, mount.write, clock=lambda: mount.now)
    mount.track(pointing, 2)
    assert mount.west_of_report_degrees() == pytest.approx(0.0, abs=1e-4)

    mount.state = "Busy"
    mount.ra_steps -= 10.0 * STEPS_PER_DEGREE
    mount.now += 5.0
    pointing.check()
    mount.state = "Ok"
    mount.track(pointing, 45)
    assert mount.west_of_report_degrees() == pytest.approx(0.5, abs=0.001)
    # The play is in the true position, not in the main camera's own shift.
    assert mount.shift == pytest.approx((0.0, 0.0), abs=1e-6)

    mount.track(pointing, 260)
    assert mount.west_of_report_degrees() == pytest.approx(0.0, abs=0.001)
    assert mount.shift == pytest.approx((0.0, 0.0), abs=1e-6)


def test_a_perfect_mount_writes_no_true_position(mount: Mount) -> None:
    """With the play off, the cameras look where the mount says."""
    pointing = MountPointing(mount.read_all, mount.write, None, Trouble.from_text(PERFECT_MOUNT))
    pointing.check()
    mount.ra_steps -= 10.0 * STEPS_PER_DEGREE
    pointing.check()
    assert pointing.play is None
    assert mount.place is None
    assert mount.shift == pytest.approx((0.0, 0.0), abs=1e-6)


def test_the_true_position_is_written_again_for_a_camera_that_came_late(mount: Mount) -> None:
    """A camera connected after the last change still learns where it is."""
    pointing = MountPointing(mount.read_all, mount.write, clock=lambda: mount.now)
    pointing.check()
    mount.place = None
    mount.now += 1.0
    pointing.check()
    assert mount.place is None
    mount.now += 10.0
    pointing.check()
    assert mount.place is not None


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
    assert Trouble.from_text("clock=-349200, park-short=29, polar-nan=1") == Trouble(
        clock_s=-349200.0, park_short_deg=29.0, polar_nan=1.0
    )
    for text in ("dec_home=1", "ra-play=-3", "ra-play=x", "filter-focus=nan", "park-short=-1"):
        with pytest.raises(ValueError, match=r"."):
            Trouble.from_text(text)


def test_the_real_telescopes_habits_are_on_without_a_word_and_faults_are_not() -> None:
    """Play and spectrum focus by default; no fault that a night may lack."""
    usual = Trouble.from_environment({})
    assert (usual.ra_play_arcmin, usual.dec_play_arcsec, usual.filter_focus_steps) == (30.0, 39.0, -40.0)
    assert not usual.moves_the_aim
    assert not usual.needs_the_real_driver
    assert not Trouble.from_text(PERFECT_MOUNT).has_play


def test_a_turn_hidden_from_the_count_takes_up_the_gap_and_moves_nothing(mount: Mount) -> None:
    """The motor turns through the gap: the sky stands, and no stop follows."""
    hidden = [(0.0, 0.0)]
    pointing = MountPointing(mount.read_all, mount.write, clock=lambda: mount.now, hidden=lambda: hidden[0])
    mount.track(pointing, 2)
    mount.state = "Busy"
    mount.ra_steps -= 10.0 * STEPS_PER_DEGREE
    mount.now += 5.0
    pointing.check()
    mount.state = "Ok"
    mount.track(pointing, 10)
    before = mount.west_of_report_degrees()
    assert before == pytest.approx(0.5, abs=0.001)

    hidden[0] = (0.5 * STEPS_PER_DEGREE, 0.0)
    mount.track(pointing, 1)
    assert mount.west_of_report_degrees() == pytest.approx(before, abs=0.001)
    mount.track(pointing, 300)

    assert mount.west_of_report_degrees() == pytest.approx(before, abs=0.001)


def test_a_perfect_mount_moves_with_a_hidden_turn(mount: Mount) -> None:
    """With no play to turn through, the telescope goes with the motor."""
    hidden = [(0.0, 0.0)]
    faults = Trouble.from_text(PERFECT_MOUNT)
    pointing = MountPointing(mount.read_all, mount.write, None, faults, hidden=lambda: hidden[0])
    pointing.check()
    assert mount.place is None

    hidden[0] = (0.1 * STEPS_PER_DEGREE, 0.0)
    pointing.check()

    assert mount.west_of_report_degrees() == pytest.approx(0.1, abs=0.001)
