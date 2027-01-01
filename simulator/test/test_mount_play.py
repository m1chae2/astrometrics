"""Purpose: Test the play in the gears of the simulated mount, in made-up time.

Description: The motors are only numbers here, and a second passes when the
test says so. The last test replays the slews of the real night of 29 to 30
December 2026, as the mount's driver recorded them, and checks that right
ascension stands still in the runs where it did at the telescope.
"""

import pytest

from simulator.motor_controller import STEPS_PER_TURN
from simulator.mount_play import CARRY_SECONDS, DRIFT_ARCSEC, SIDEREAL_DAY_SECONDS, GearPlay

RA_STEPS_PER_DEGREE = STEPS_PER_TURN["1"] / 360.0
DEC_STEPS_PER_ARCSEC = STEPS_PER_TURN["2"] / 360.0 / 3600.0
SKY = STEPS_PER_TURN["1"] / SIDEREAL_DAY_SECONDS
"""Right ascension steps in each second of tracking, counted west."""
PLAY = 0.5 * RA_STEPS_PER_DEGREE
DEC_PLAY = 39.0 * DEC_STEPS_PER_ARCSEC
#: The fastest slew of the mount, 800 times the sky.
SLEW = 800.0 * SKY


class Gears:
    """A mount's two motors, and the play between them and the telescope."""

    def __init__(self, seed: int = 1, step: float = 1.0) -> None:
        """Track, with the gears engaged."""
        self.play = GearPlay(30.0, 39.0, seed)
        self.step = step
        self.ra = self.dec = self.now = 0.0
        self.is_tracking = True
        self.play.follow(self.ra, self.dec, False, self.now)

    def wait(self, pulse_ra: float = 0.0, pulse_dec: float = 0.0) -> None:
        """Let one step of time pass, with guide pulses in steps."""
        self.now += self.step
        self.ra += (SKY * self.step if self.is_tracking else 0.0) + pulse_ra
        self.dec += pulse_dec
        self.play.follow(self.ra, self.dec, False, self.now)

    def slew(self, ra_steps: float, dec_steps: float = 0.0) -> None:
        """Slew by so many steps; positive right ascension is west."""
        looks = int(max(2.0, abs(ra_steps) / SLEW + 2.0) / self.step) or 1
        for _ in range(looks):
            self.now += self.step
            self.ra += ra_steps / looks
            self.dec += dec_steps / looks
            self.play.follow(self.ra, self.dec, True, self.now)

    def stands(self, seconds: float) -> list[tuple[float, float]]:
        """Track for a while, and say when the telescope stood still.

        Returns
        -------
        stops : `list` [`tuple` [`float`, `float`]]
            When each stop began, in seconds after the call, and how long it
            was.
        """
        stops: list[list[float]] = []
        began = self.now
        while self.now < began + seconds:
            before = self.ra + self.play.ra_gap_steps
            self.wait()
            if self.ra + self.play.ra_gap_steps - before < 0.5 * SKY * self.step:
                if stops and self.now - began - sum(stops[-1]) <= 1.5 * self.step:
                    stops[-1][1] += self.step
                else:
                    stops.append([self.now - began - self.step, self.step])
        return [(start, length) for start, length in stops]


def test_after_a_move_east_the_telescope_goes_along_and_then_stands() -> None:
    """About 2 minutes for 30 arcminutes, begun after 50 to 110 seconds."""
    gears = Gears()
    gears.slew(-10.0 * RA_STEPS_PER_DEGREE)
    assert gears.play.ra_gap_steps == pytest.approx(PLAY)

    ((start, length),) = gears.stands(600.0)

    assert CARRY_SECONDS[0] - 2.0 <= start <= CARRY_SECONDS[1] + 1.0
    assert length == pytest.approx(PLAY / SKY, abs=2.0)
    assert PLAY / SKY == pytest.approx(119.7, abs=0.1)
    assert gears.play.ra_gap_steps < 1.0


def test_counts_that_come_in_lumps_are_no_slew() -> None:
    """A guide pulse may be reported at its end, all at once.

    Taken for a slew, such a lump would close the gap while friction still
    carries the telescope, and start the carrying anew.
    """
    gears = Gears()
    gears.slew(-10.0 * RA_STEPS_PER_DEGREE)
    said = gears.ra
    began = gears.now
    now, closed_at = began, 0.0
    while now < began + 600.0:
        now += 0.25
        # PHD2 pushes west at half the sky's speed for 2.5 s of each 5.5 s. The
        # driver says the steps once a second, and those of a pulse at its end.
        since = now - began
        pulse_start = since - since % 5.5
        seen = since if since - pulse_start >= 2.5 else pulse_start
        pushed = 0.5 * SKY * 2.5 * (seen // 5.5 + (1 if seen % 5.5 >= 2.5 else 0))
        said = gears.ra + SKY * (seen // 1.0) + pushed
        before = gears.play.ra_gap_steps
        gears.play.follow(said, gears.dec, False, now)
        if gears.play.ra_gap_steps < before:
            closed_at = since
        if since < CARRY_SECONDS[0] - 1.0:
            assert gears.play.ra_gap_steps == pytest.approx(PLAY)
    assert gears.play.ra_gap_steps < 1.0
    assert closed_at <= CARRY_SECONDS[1] + PLAY / SKY / 1.2 + 6.0


def test_tracking_counted_with_the_end_of_a_slew_closes_no_gap() -> None:
    """The driver may count 2 seconds of tracking when it says it arrived."""
    gears = Gears()
    gears.slew(-10.0 * RA_STEPS_PER_DEGREE)
    gears.ra += 2.0 * SKY

    gears.play.follow(gears.ra, gears.dec, False, gears.now + 0.25)

    assert gears.play.ra_gap_steps == pytest.approx(PLAY)


def test_after_a_move_west_nothing_happens() -> None:
    """The slew used up the play on its way."""
    gears = Gears()
    gears.slew(-10.0 * RA_STEPS_PER_DEGREE)
    gears.slew(2.0 * RA_STEPS_PER_DEGREE)
    assert gears.stands(600.0) == []


def test_a_short_move_west_closes_only_as_much_as_it_turns() -> None:
    """A tenth of a degree leaves four tenths to stand through."""
    gears = Gears()
    gears.slew(-10.0 * RA_STEPS_PER_DEGREE)
    gears.slew(0.1 * RA_STEPS_PER_DEGREE)

    ((_, length),) = gears.stands(600.0)

    assert length == pytest.approx(0.8 * PLAY / SKY, abs=2.0)


def test_a_guider_pushing_west_ends_the_stop_sooner() -> None:
    """At half the sky's speed on top, a third sooner."""
    gears = Gears()
    gears.slew(-10.0 * RA_STEPS_PER_DEGREE)
    for _ in range(int(CARRY_SECONDS[1]) + 1):
        gears.wait()
    seconds = 0
    while gears.play.ra_gap_steps > 0.0:
        gears.wait(pulse_ra=0.5 * SKY)
        seconds += 1
    assert seconds <= PLAY / SKY / 1.5 + 2.0


def test_the_first_slew_of_a_session_leaves_no_gap() -> None:
    """The telescope has tracked for a while when the simulator starts."""
    play = GearPlay(30.0, 39.0)
    play.follow(0.0, 0.0, True, 0.0)
    play.follow(-100_000.0, 0.0, True, 1.0)
    play.follow(-100_000.0, 0.0, False, 2.0)
    assert (play.ra_gap_steps, play.dec_lag_steps) == (0.0, 0.0)


def test_a_declination_pulse_that_turns_round_crosses_the_play_first() -> None:
    """The telescope stays until the motor has turned 39 arcseconds."""
    gears = Gears()
    gears.slew(0.0, 3600.0 * DEC_STEPS_PER_ARCSEC)
    for _ in range(150):
        gears.wait()
    before = gears.dec - gears.play.dec_lag_steps
    room = gears.play.dec_lag_steps

    gears.wait(pulse_dec=-0.5 * room)
    assert gears.dec - gears.play.dec_lag_steps == pytest.approx(before)
    gears.wait(pulse_dec=-0.5 * room - 10.0)
    assert gears.dec - gears.play.dec_lag_steps == pytest.approx(before - 10.0)


@pytest.mark.parametrize("way", [1, -1])
def test_declination_drifts_the_way_of_the_last_large_move(way: int) -> None:
    """2 to 11 arcseconds in two minutes; a small correction turns nothing."""
    gears = Gears()
    gears.slew(0.0, way * 3600.0 * DEC_STEPS_PER_ARCSEC)
    for _ in range(150):
        gears.wait()
    gears.slew(0.0, -way * 5.0 * DEC_STEPS_PER_ARCSEC)
    start = gears.dec - gears.play.dec_lag_steps
    for _ in range(60):
        gears.wait()
    halfway = gears.dec - gears.play.dec_lag_steps
    for _ in range(100):
        gears.wait()

    drift = way * (gears.dec - gears.play.dec_lag_steps - start) / DEC_STEPS_PER_ARCSEC

    assert DRIFT_ARCSEC[0] - 0.1 <= drift <= DRIFT_ARCSEC[1] + 0.1
    assert way * (halfway - start) / DEC_STEPS_PER_ARCSEC == pytest.approx(drift / 2.0, abs=0.2)
    assert 0.0 <= gears.play.dec_lag_steps <= DEC_PLAY


def test_the_same_seed_gives_the_same_night() -> None:
    """Another seed draws other times."""

    def night(seed: int) -> list[tuple[float, float]]:
        """Slew east three times and say when it stood.

        Returns
        -------
        stops : `list` [`tuple` [`float`, `float`]]
            As `Gears.stands` gives them.
        """
        gears = Gears(seed)
        stops = []
        for _ in range(3):
            gears.slew(-5.0 * RA_STEPS_PER_DEGREE, 3600.0 * DEC_STEPS_PER_ARCSEC)
            stops += gears.stands(600.0)
        return stops

    assert night(7) == night(7)
    assert night(7) != night(8)


# The night of 29 to 30 December 2026: each slew of the mount's driver with its
# right ascension steps (west is positive), and the name of each target when
# Ekos started on it. A park ends the tracking. Times are in seconds from the
# first slew.
NIGHT = """
0 -895883; 44 294003; 94 park 598041; 1020 -852915; 1070 -16798; 1083 5114; 2781 Navi;
2781 11873; 2858 -12654; 2871 1192; 3074 Navi; 3074 1; 3528 park 759122; 4517 Menkalinan;
4517 344699; 4611 -10235; 4623 -4764; 4998 Menkalinan; 4998 -856; 5072 5084; 5264 park -365891;
5501 745757; 5934 M 45; 5934 -33920; 6008 -5538; 6531 765362; 6893 Capella; 6893 -227875;
6973 -50726; 6985 255; 7333 -44649; 7375 Alnath; 7375 22618; 7449 5338; 7691 Capella;
7691 20670; 7709 179; 7719 234; 7837 Aldebaran; 7837 103920; 7859 -493; 7869 -208;
8071 park -659929; 8219 769110; 8321 M 45; 8321 21631; 8391 88; 10300 Alhena; 10300 -431005;
10320 -5315; 10613 Alhena; 10613 -1520; 10695 5276; 10871 Betelgeuse; 10871 107500;
11040 Zeta Tauri; 11040 44007; 11057 140; 11584 Pi2 Orionis; 11584 118932; 11600 -146;
12278 park -800398; 12347 Alhena; 12347 533212; 12441 259; 12566 Menkalinan; 12566 95171;
12582 534; 12706 Betelgeuse; 12706 12397; 12725 -689; 12735 -358; 12874 Zeta Tauri; 12874 43782;
12887 584; 12897 240; 13022 Capella; 13022 51859; 13038 543; 13163 Pi2 Orionis; 13163 67117;
13182 -465; 13351 Aldebaran; 13351 36839; 13361 210; 13503 park -889069; 13579 M 1;
13579 744411; 13675 30; 18545 park -953722; 18594 NGC 2024; 18595 -876209; 18689 -3527;
18699 -472; 18891 NGC 2024; 18891 -1170; 18956 5529; 19179 NGC 2403; 19179 1521059; 19232 -280;
26343 -1814766; 26411 -9415; 26422 -146; 26444 326; 26453 703; 26462 1076; 26472 1497;
26482 1922
"""

#: When the telescope was guiding (PHD2's log), where a stop could be seen.
GUIDING = """
1518-2773 3255-3528 4643-4840 5092-5263 5827-5926 6028-6236 7007-7277 7468-7689 7739-7835
7887-8070 8412-10299 10342-10595 10717-10869 10896-11039 11078-11582 11622-12278 12461-12563
12603-12705 12754-12873 12918-13019 13060-13162 13202-13349 13382-13503 13696-18544 18719-18879
18977-19172 19253-26343 26501-26600
"""


def _replay(seed: int) -> dict[str, float]:
    """Replay the night's slews, and add up the seen stops of each run.

    Returns
    -------
    stood : `dict` [`str`, `float`]
        By target and the number of the run on it, the longest time the
        telescope stood still while guiding, in seconds.
    """
    events = [item.strip().split(" ", 1) for item in NIGHT.replace("\n", " ").split(";")]
    windows = [tuple(map(float, item.split("-"))) for item in GUIDING.split()]
    gears = Gears(seed, step=0.5)
    gears.now = -10.0
    gears.play.follow(gears.ra, gears.dec, False, gears.now)
    gears.is_tracking = False
    runs: dict[str, int] = {}
    stood: dict[str, float] = {}
    run, length = "", 0.0
    end = float(events[-1][0]) + 600.0
    while gears.now < end:
        if events and float(events[0][0]) <= gears.now:
            _, what = events.pop(0)
            if what.startswith("park "):
                gears.slew(float(what[5:]))
                gears.is_tracking = False
            elif what.lstrip("-").isdigit():
                gears.slew(float(what))
                gears.is_tracking = True
            else:
                runs[what] = runs.get(what, 0) + 1
                run = f"{what} #{runs[what]}"
            length = 0.0
            continue
        before = gears.ra + gears.play.ra_gap_steps
        gears.wait()
        is_still = gears.is_tracking and gears.ra + gears.play.ra_gap_steps - before < 0.5 * SKY * gears.step
        if is_still and any(start <= gears.now <= stop for start, stop in windows):
            length += gears.step
            stood[run] = max(stood.get(run, 0.0), length)
        else:
            length = 0.0
    return stood


@pytest.mark.parametrize("seed", [378, 1, 2, 3, 4])
def test_the_recorded_night_stops_where_it_stopped(seed: int) -> None:
    """The first runs on Menkalinan, M 45, Capella and Alhena, and NGC 2024.

    The first four are the runs of issue 378. NGC 2024 stopped as well, after
    midnight. No other run stands for half a minute; the few short stops come
    after corrections of about a tenth of a degree east.
    """
    stood = _replay(seed)

    long = [run for run, seconds in stood.items() if seconds > 30.0]

    assert long == ["Menkalinan #1", "M 45 #1", "Capella #1", "Alhena #1", "NGC 2024 #1"]
    assert all(80.0 <= stood[run] <= 121.0 for run in long), stood
