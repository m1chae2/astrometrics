"""Purpose: The geometry of the mount's pointing limits.

Description: Pure functions that say how high a direction is, how far a
German equatorial mount has turned past the point where its counterweight is
level, when a tracked target reaches a limit, and how low the telescope gets
on the way to a target. They take plain numbers and touch no hardware, so
the check that guards the mount and the code that plans a night can use the
same answers.

Angles: the hour angle is how far a direction is past the meridian (the
north-south line overhead), in hours, positive to the west. Altitude is the
geometric angle above the horizon. Bending of light by the air is left out:
it makes a star look higher than the telescope tube really points, and the
limits protect the tube.

Pier side: ``"WEST"`` means the telescope is on the west side of the pier,
which is how a German mount points at the eastern sky with its counterweight
down. ``"EAST"`` is the opposite. This is how INDI names the sides.
"""

import math
from collections.abc import Iterator

from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    WhenMissing,
    resolve_parameter,
)

__all__ = [
    "AXIS_SPEED_RATIOS",
    "SIDEREAL_RATE_DEG_PER_HOUR",
    "altitude_after_axis_turn",
    "altitude_at",
    "altitude_change_per_degree",
    "altitude_rate_sign",
    "angle_between_deg",
    "closest_approach_on_slew",
    "direction_from_steps",
    "hours_until_below_altitude",
    "lowest_altitude_on_slew",
    "normalize_hour_angle",
    "past_meridian_hours",
]

SIDEREAL_RATE_DEG_PER_HOUR = 15.041067
"""How fast the sky turns, in degrees for each hour of clock time."""

AXIS_SPEED_RATIOS = TunedParameter(
    name="wayfinding.axis_speed_ratios",
    default=(0.8, 1.0, 1.25),
    unit="× speed of the hour axis",
    description="Speeds of the declination axis that a slew path is checked for.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    when_missing=WhenMissing.REFUSE,
)
"""Speeds of the declination axis, relative to the other axis, that a slew
path is checked for. Amateur German mounts drive both axes with the same kind
of motor, so equal speed is the expected case. A quarter either way covers
different loads and ramps. Design estimate: not measured on a real mount."""

_LEAVING_SINK_DEG = 0.25
"""How far a slew that starts too low may sink before it rises. Leaving the
west by way of the pole starts with such a dip of some hundredths."""

_PATH_STEP_DEG = 0.5
"""Distance between two checked points of a slew path, in axis degrees."""


STEP_ORIGIN = 8_388_608.0
"""Where EQMod drivers begin to count motor steps: the middle of 24 bits."""


def normalize_hour_angle(hour_angle_hours: float) -> float:
    """Bring an hour angle into the range from -12 to 12 hours.

    Parameters
    ----------
    hour_angle_hours : `float`
        Any hour angle, in hours.

    Returns
    -------
    hour_angle_hours : `float`
        The same direction, at least -12 and below 12.
    """
    return (hour_angle_hours + 12.0) % 24.0 - 12.0


def altitude_at(hour_angle_hours: float, dec_deg: float, latitude_deg: float) -> float:
    """Return how high a direction is above the horizon.

    Parameters
    ----------
    hour_angle_hours : `float`
        Hour angle in hours, west positive.
    dec_deg : `float`
        Declination in degrees, in the frame of the date. Values past 90 are
        allowed and mean the telescope turned over the pole.
    latitude_deg : `float`
        The observatory's latitude in degrees.

    Returns
    -------
    altitude_deg : `float`
        Altitude in degrees, negative below the horizon.
    """
    hour_angle = math.radians(hour_angle_hours * 15.0)
    declination = math.radians(dec_deg)
    latitude = math.radians(latitude_deg)
    sine = math.sin(latitude) * math.sin(declination) + math.cos(latitude) * math.cos(declination) * math.cos(
        hour_angle
    )
    return math.degrees(math.asin(max(-1.0, min(1.0, sine))))


def altitude_change_per_degree(
    hour_angle_hours: float, dec_deg: float, latitude_deg: float
) -> tuple[float, float]:
    """Return how altitude changes when each axis turns by one degree.

    Parameters
    ----------
    hour_angle_hours, dec_deg, latitude_deg : `float`
        As for `altitude_at`.

    Returns
    -------
    per_degree_west, per_degree_north : `tuple` [`float`, `float`]
        Degrees of altitude gained for each degree moved west and north.
        Negative means the move lowers the telescope.
    """
    step_deg = 0.01
    here = altitude_at(hour_angle_hours, dec_deg, latitude_deg)
    west = altitude_at(hour_angle_hours + step_deg / 15.0, dec_deg, latitude_deg)
    north = altitude_at(hour_angle_hours, dec_deg + step_deg, latitude_deg)
    return (west - here) / step_deg, (north - here) / step_deg


def altitude_after_axis_turn(
    start: tuple[float, float, str], hour_turn_deg: float, dec_turn_deg: float, latitude_deg: float
) -> float:
    """Return the altitude after a German mount turns its axes by known angles.

    Parameters
    ----------
    start : `tuple` [`float`, `float`, `str`]
        Hour angle in hours, declination in degrees and pier side before the
        turn.
    hour_turn_deg : `float`
        Turn of the hour axis in degrees, positive in the direction that
        moves the telescope west.
    dec_turn_deg : `float`
        Turn of the declination axis in degrees, positive in the direction
        that raises the declination on the pier side where the axis shows it
        directly: west in the northern hemisphere, east in the southern.
    latitude_deg : `float`
        The observatory's latitude in degrees.

    Returns
    -------
    altitude_deg : `float`
        Altitude in degrees.
    """
    hour_angle_hours, dec_axis_deg, pier_side = start
    direct_side = "WEST" if latitude_deg >= 0.0 else "EAST"
    if pier_side != direct_side:
        # The same direction, with the declination axis turned over the pole.
        hour_angle_hours += 12.0
        dec_axis_deg = 180.0 - dec_axis_deg
    return altitude_at(hour_angle_hours + hour_turn_deg / 15.0, dec_axis_deg + dec_turn_deg, latitude_deg)


def direction_from_steps(
    hour_steps: float, dec_steps: float, hour_turn: float, dec_turn: float, *, is_north: bool
) -> tuple[float, float]:
    """Turn the step counts of an EQMod mount into a direction.

    The driver counts both motors from the middle of 24 bits, and its home
    position fixes where that is. So the counts alone give the direction,
    apart from the error of the home position itself. This follows
    ``EncodersToRADec`` in the driver's ``eqmodbase.cpp``.

    Parameters
    ----------
    hour_steps, dec_steps : `float`
        The counts.
    hour_turn, dec_turn : `float`
        The steps of a full turn of each axis.
    is_north : `bool`
        The hemisphere.

    Returns
    -------
    hour_angle_hours, dec_deg : `tuple` [`float`, `float`]
        The hour angle, west positive, from -12 to 12, and the declination.
    """
    direction = 1.0 if is_north else -1.0
    hour_axis = direction * (hour_steps - STEP_ORIGIN) / hour_turn * 24.0 - 6.0
    dec_axis = direction * (dec_steps - STEP_ORIGIN) / dec_turn * 360.0 % 360.0
    is_over_the_pole = 90.0 < dec_axis <= 270.0
    hour_angle = normalize_hour_angle(hour_axis + (12.0 if is_over_the_pole == is_north else 0.0))
    if is_over_the_pole:
        return hour_angle, 180.0 - dec_axis
    return hour_angle, dec_axis - 360.0 if dec_axis > 270.0 else dec_axis


def past_meridian_hours(hour_angle_hours: float, pier_side: str) -> float:
    """Return how far a mount has turned past level counterweight.

    A German mount points at the eastern sky from the west side of its pier,
    and the reverse. When it tracks a target across the meridian without
    changing sides, the counterweight rises above level and the telescope
    comes closer to the pier or tripod.

    Parameters
    ----------
    hour_angle_hours : `float`
        Hour angle in hours, west positive.
    pier_side : `str`
        ``"EAST"`` or ``"WEST"``, the side the telescope is on.

    Returns
    -------
    hours : `float`
        Hours past the meridian on this side, 0 when the counterweight is
        level or below. Below the pole the count starts at the lower
        meridian crossing, so the largest value is 6.

    Raises
    ------
    ValueError
        If `pier_side` is not one of the two sides.
    """
    if pier_side not in ("EAST", "WEST"):
        raise ValueError(f"pier_side must be 'EAST' or 'WEST', got {pier_side!r}")
    hour_angle = normalize_hour_angle(hour_angle_hours)
    if pier_side == "EAST":
        hour_angle = -hour_angle
    return min(hour_angle, 12.0 - hour_angle) if hour_angle > 0.0 else 0.0


def hours_until_below_altitude(
    hour_angle_hours: float, dec_deg: float, latitude_deg: float, floor_deg: float
) -> float | None:
    """Return how long a tracked target stays above an altitude.

    Parameters
    ----------
    hour_angle_hours, dec_deg, latitude_deg : `float`
        As for `altitude_at`.
    floor_deg : `float`
        The altitude in degrees.

    Returns
    -------
    hours : `float` or `None`
        Clock hours until the target sinks to `floor_deg`; 0 when it is
        below now; `None` when it never gets that low.
    """
    if altitude_at(hour_angle_hours, dec_deg, latitude_deg) < floor_deg:
        return 0.0
    latitude = math.radians(latitude_deg)
    declination = math.radians(dec_deg)
    scale = math.cos(latitude) * math.cos(declination)
    offset = math.sin(math.radians(floor_deg)) - math.sin(latitude) * math.sin(declination)
    if abs(scale) < 1e-12 or offset / scale <= -1.0:
        return None
    setting_hour_angle = math.degrees(math.acos(min(1.0, offset / scale))) / 15.0
    remaining = max(0.0, setting_hour_angle - normalize_hour_angle(hour_angle_hours))
    return remaining * 15.0 / SIDEREAL_RATE_DEG_PER_HOUR


def altitude_rate_sign(hour_angle_hours: float, dec_deg: float, latitude_deg: float, direction: str) -> float:
    """Return how a hand move changes the altitude, at its start.

    Parameters
    ----------
    hour_angle_hours, dec_deg, latitude_deg : `float`
        As for `altitude_at`.
    direction : `str`
        The letters of the directions that move, such as ``"N"`` or ``"NW"``.

    Returns
    -------
    change : `float`
        Degrees of altitude for each degree the slowest-gaining axis turns:
        the smallest value over the letters. Positive only when every axis
        that moves raises the telescope.
    """
    per_west, per_north = altitude_change_per_degree(hour_angle_hours, dec_deg, latitude_deg)
    changes = {"W": per_west, "E": -per_west, "N": per_north, "S": -per_north}
    return min(changes[letter] for letter in direction)


def _axes_for(hour_angle_hours: float, dec_deg: float, pier_side: str) -> tuple[float, float]:
    """Return the angles of a German mount's two axes for a direction.

    Parameters
    ----------
    hour_angle_hours, dec_deg : `float`
        The direction.
    pier_side : `str`
        The side the telescope is on.

    Returns
    -------
    hour_axis_deg, dec_axis_deg : `tuple` [`float`, `float`]
        The axis angles, in degrees. The hour axis is between -180 and 0
        while the counterweight is below level. The declination axis passes
        90 at the pole and is above 90 on the east side.
    """
    hour_angle_deg = hour_angle_hours * 15.0
    if pier_side == "EAST":
        hour_angle_deg -= 180.0
        dec_deg = 180.0 - dec_deg
    return (hour_angle_deg + 270.0) % 360.0 - 270.0, dec_deg


def angle_between_deg(first: tuple[float, float], second: tuple[float, float]) -> float:
    """Return the angle between two directions in the sky.

    Parameters
    ----------
    first, second : `tuple` [`float`, `float`]
        Hour angle in hours and declination in degrees. Declinations past 90
        mean a telescope that turned over the pole.

    Returns
    -------
    angle_deg : `float`
        From 0 to 180 degrees.
    """
    hour_turn = math.radians((second[0] - first[0]) * 15.0)
    first_dec, second_dec = math.radians(first[1]), math.radians(second[1])
    # This form stays accurate for small angles, unlike the plain cosine.
    across = math.cos(second_dec) * math.sin(hour_turn)
    along = math.cos(first_dec) * math.sin(second_dec) - math.sin(first_dec) * math.cos(
        second_dec
    ) * math.cos(hour_turn)
    toward = math.sin(first_dec) * math.sin(second_dec) + math.cos(first_dec) * math.cos(
        second_dec
    ) * math.cos(hour_turn)
    return math.degrees(math.atan2(math.hypot(across, along), toward))


def _paths_of_slew(
    start: tuple[float, float, str], end: tuple[float, float, str]
) -> Iterator[Iterator[tuple[float, float]]]:
    """Work out the ways a slew may take, one for each axis speed ratio.

    Parameters
    ----------
    start, end : `tuple` [`float`, `float`, `str`]
        Hour angle in hours, declination in degrees and pier side.

    Yields
    ------
    path : `~collections.abc.Iterator` [`tuple` [`float`, `float`]]
        The directions on the way, from the start to the end: hour angle in
        hours and declination in degrees, which passes 90 at the pole.
    """
    start_hour_axis, start_dec_axis = _axes_for(*start)
    end_hour_axis, end_dec_axis = _axes_for(*end)
    hour_turn = end_hour_axis - start_hour_axis
    dec_turn = end_dec_axis - start_dec_axis

    def path(speed_ratio: float) -> Iterator[tuple[float, float]]:
        """Follow both axes, the declination axis at this relative speed.

        Yields
        ------
        direction : `tuple` [`float`, `float`]
            The next direction.
        """
        duration = max(abs(hour_turn), abs(dec_turn) / speed_ratio)
        steps = max(1, math.ceil(duration * max(1.0, speed_ratio) / _PATH_STEP_DEG))
        for step in range(steps + 1):
            elapsed = duration * step / steps
            hour_axis = start_hour_axis + math.copysign(min(abs(hour_turn), elapsed), hour_turn)
            dec_axis = start_dec_axis + math.copysign(min(abs(dec_turn), elapsed * speed_ratio), dec_turn)
            yield hour_axis / 15.0, dec_axis

    for speed_ratio in resolve_parameter(AXIS_SPEED_RATIOS).value:
        yield path(speed_ratio)


def closest_approach_on_slew(
    start: tuple[float, float, str],
    end: tuple[float, float, str],
    direction: tuple[float, float],
    *,
    leaving_within_deg: float | None = None,
) -> float:
    """Return how close to a direction a slew may pass.

    The ways are those of `lowest_altitude_on_slew`.

    Parameters
    ----------
    start, end : `tuple` [`float`, `float`, `str`]
        Hour angle in hours, declination in degrees and pier side, before
        and after the slew.
    direction : `tuple` [`float`, `float`]
        Hour angle in hours and declination in degrees.
    leaving_within_deg : `float`, optional
        For a slew that starts closer than this: points at the start of the
        path are left out until the telescope is clear of it, as long as it
        does not come closer by more than a quarter of a degree on the way.

    Returns
    -------
    angle_deg : `float`
        The smallest angle, in degrees.
    """
    closest = 180.0
    for path in _paths_of_slew(start, end):
        farthest: float | None = None
        for step, place in enumerate(path):
            angle = angle_between_deg(place, direction)
            if leaving_within_deg is not None and angle < leaving_within_deg:
                if step == 0:
                    farthest = angle
                    continue
                if farthest is not None and angle >= farthest - _LEAVING_SINK_DEG:
                    farthest = max(farthest, angle)
                    continue
            farthest = None
            closest = min(closest, angle)
    return closest


def lowest_altitude_on_slew(
    start: tuple[float, float, str],
    end: tuple[float, float, str],
    latitude_deg: float,
    *,
    leaving_below_deg: float | None = None,
) -> float:
    """Return the lowest altitude a slew may pass through.

    A mount turns both axes at once, and the shorter turn ends first. The
    telescope can therefore dip lower than both ends of the slew, even below
    the horizon. The speed of one axis relative to the other is not known,
    so the path is worked out for three speed ratios and the lowest point of
    all of them is returned.

    Parameters
    ----------
    start, end : `tuple` [`float`, `float`, `str`]
        Hour angle in hours, declination in degrees and pier side, before
        and after the slew.
    latitude_deg : `float`
        The observatory's latitude in degrees.
    leaving_below_deg : `float`, optional
        For a slew that starts below or right at this altitude: points at the
        start of the path are left out until the telescope is clear of it, as
        long as it does not sink by more than a quarter of a degree on the
        way.

    Returns
    -------
    altitude_deg : `float`
        The lowest altitude in degrees.
    """
    lowest = 90.0
    for path in _paths_of_slew(start, end):
        rising_from: float | None = None
        for step, (hour_angle_hours, dec_axis) in enumerate(path):
            altitude = altitude_at(hour_angle_hours, dec_axis, latitude_deg)
            if leaving_below_deg is not None:
                clear_deg = leaving_below_deg + _LEAVING_SINK_DEG
                if step == 0 and altitude < clear_deg:
                    rising_from = altitude
                    continue
                if rising_from is not None and altitude < clear_deg:
                    if altitude >= rising_from - _LEAVING_SINK_DEG:
                        rising_from = max(rising_from, altitude)
                        continue
                rising_from = None
            lowest = min(lowest, altitude)
    return lowest
