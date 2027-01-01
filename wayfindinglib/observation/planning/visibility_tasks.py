"""Purpose: Visibility Policy.

Description: What counts as visible given a telescope's pointing
envelope, a site's avoidance zones, and a schedule's own visibility
floor -- the *policy* built on top of `wayfindinglib.astronomy`'s pure
altitude/azimuth calculation (`Wayfinding_Library_Architecture.md`
Section 4.2).

Deliberately altitude- and avoidance-zone-only: hour-angle limits and
meridian-flip handling are captured as `Telescope` configuration but not
yet enforced as a placement constraint (`Wayfinding_Library_Architecture.md`
Sections 4.2 and 8), which is why `InfeasibilityReasonCode` has no
hour-angle-specific value -- this module's visibility check must not
silently start enforcing a constraint the diagnosis vocabulary cannot
yet explain.
"""

import threading
from collections.abc import Callable
from datetime import UTC, datetime

import numpy as np
from astropy import units as u
from astropy.coordinates import AltAz, EarthLocation, SkyCoord
from astropy.coordinates.erfa_astrom import ErfaAstromInterpolator, erfa_astrom
from astropy.time import Time

from astrometricslib import Telescope


def effective_altitude_floor(telescope: Telescope, schedule_minimum_altitude_deg: float | None) -> float:
    """Return the stricter of the telescope and schedule altitude floors.

    Returns
    -------
    floor_deg : `float`
        The stricter (higher) of the two altitude floors.
    """
    telescope_floor = telescope.min_altitude_deg if telescope.altitude_limits_enabled else -90.0
    if schedule_minimum_altitude_deg is None:
        return telescope_floor
    return max(telescope_floor, schedule_minimum_altitude_deg)


WINDOW_STEP_SECONDS = 300.0
"""Time between the first, coarse samples. A stretch within the limits that is
shorter than this can be missed."""

WINDOW_REFINE_STEPS = 10
"""How many parts a coarse step is cut into around a crossing (30 s each)."""


_INTERPOLATOR_LOCK = threading.Lock()
"""The astropy interpolation setting is one for the whole program, so only one
thread may change it and put it back at a time."""


def altitude_windows(
    coordinates: SkyCoord,
    location: EarthLocation,
    start: Time,
    end: Time,
    floor_at_azimuth: Callable[[np.ndarray], np.ndarray],
    ceiling_deg: float,
) -> list[tuple[datetime | None, datetime | None]]:
    """Find the longest time each object is within the limits in one span.

    All objects are worked out together: first at coarse steps over the
    span, then in finer steps around each change that is reported.

    Parameters
    ----------
    coordinates : `astropy.coordinates.SkyCoord`
        A one-dimensional array of positions.
    location : `astropy.coordinates.EarthLocation`
        The observatory.
    start, end : `astropy.time.Time`
        The span looked at, such as one night's darkness.
    floor_at_azimuth : `~collections.abc.Callable`
        The lowest allowed altitude, in degrees, for an array of azimuths.
    ceiling_deg : `float`
        The highest allowed altitude.

    Returns
    -------
    windows : `list` [`tuple`]
        One ``(observable_from, observable_until)`` per object, in UTC good
        to about half a minute. A time that begins at ``start`` or lasts to
        ``end`` gives that moment. Both are `None` when the object is never
        within the limits.
    """
    length = max(0.0, float(end.unix - start.unix))
    offsets = np.append(np.arange(0.0, length, WINDOW_STEP_SECONDS), length)
    fine = np.linspace(0.0, 1.0, WINDOW_REFINE_STEPS + 1)[1:]

    def within_limits(positions: SkyCoord, seconds: np.ndarray) -> np.ndarray:
        """Say which positions are within the limits at which times.

        Parameters
        ----------
        positions : `astropy.coordinates.SkyCoord`
            Positions of shape ``(n, 1)``.
        seconds : `numpy.ndarray`
            Seconds after ``start``, of a shape that broadcasts with them.

        Returns
        -------
        within : `numpy.ndarray`
            One boolean per position and time.
        """
        altaz = positions.transform_to(AltAz(obstime=start + seconds * u.s, location=location))
        altitude = altaz.alt.deg
        return (altitude >= floor_at_azimuth(altaz.az.deg)) & (altitude <= ceiling_deg)

    # The slowly changing part of the transform is interpolated, which is many
    # times faster and good to far better than the precision needed here.
    with _INTERPOLATOR_LOCK, erfa_astrom.set(ErfaAstromInterpolator(WINDOW_STEP_SECONDS * u.s)):
        within = within_limits(coordinates[:, np.newaxis], offsets)

        # The sample each stretch within the limits begins at, and the first
        # one after it; only the longest stretch of an object is kept.
        longest: list[tuple[int, int] | None] = []
        for row in within:
            edges = np.flatnonzero(np.diff(np.concatenate(([False], row, [False])).astype(int)))
            stretches = [
                (int(first), int(after)) for first, after in zip(edges[::2], edges[1::2], strict=True)
            ]
            longest.append(
                max(stretches, key=lambda s: offsets[s[1] - 1] - offsets[s[0]]) if stretches else None
            )

        # Each change to report: which object, the coarse step it ends, and
        # whether it is the coming in (0) or the leaving (1).
        changes = [
            (index, step, kind)
            for index, stretch in enumerate(longest)
            if stretch is not None
            for kind, step in enumerate(stretch)
            if 0 < step < len(offsets)
        ]

        def as_time(seconds_after_start: float) -> datetime:
            """Give a moment of the span in UTC.

            Returns
            -------
            moment : `datetime.datetime`
                To the whole second.
            """
            return datetime.fromtimestamp(round(float(start.unix + seconds_after_start)), tz=UTC)

        windows: list[list[datetime | None]] = [
            [None, None] if stretch is None else [as_time(offsets[0]), as_time(offsets[-1])]
            for stretch in longest
        ]
        if changes:
            rows = np.array([index for index, _step, _kind in changes])
            before = offsets[[step - 1 for _index, step, _kind in changes]]
            widths = offsets[[step for _index, step, _kind in changes]] - before
            seconds = before[:, np.newaxis] + widths[:, np.newaxis] * fine
            refined = within_limits(coordinates[rows][:, np.newaxis], seconds)
            for (index, _step, kind), states, times, width in zip(
                changes, refined, seconds, widths, strict=True
            ):
                first = int(np.argmax(states == (kind == 0)))
                # The change lies in the fine step that ends at this sample.
                windows[index][kind] = as_time(times[first] - width / WINDOW_REFINE_STEPS / 2.0)
    return [(entry[0], entry[1]) for entry in windows]
