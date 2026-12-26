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
from datetime import UTC, datetime, timedelta

import numpy as np
from astropy import units as u
from astropy.coordinates import AltAz, EarthLocation, SkyCoord
from astropy.coordinates.erfa_astrom import ErfaAstromInterpolator, erfa_astrom
from astropy.time import Time

from astrometricslib import Telescope
from wayfindinglib.astronomy.coordinate_transforms import compute_altaz, earth_location
from wayfindinglib.models.equipment_and_site.site_profile import AvoidanceZone, SiteProfile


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


def _blocking_zone(azimuth_deg: float, avoidance_zones: list[AvoidanceZone]) -> AvoidanceZone | None:
    """Return the first avoidance zone containing `azimuth_deg`, or `None`.

    Returns
    -------
    zone : `AvoidanceZone` or `None`
        The first matching zone, or `None` if none contains `azimuth_deg`.
    """
    for zone in avoidance_zones:
        if zone.contains_azimuth(azimuth_deg):
            return zone
    return None


def visibility_state_at(
    ra_deg: float,
    dec_deg: float,
    site_profile: SiteProfile,
    telescope: Telescope,
    obstime: datetime,
    effective_floor_deg: float,
) -> tuple[bool, AvoidanceZone | None]:
    """Return visibility at one instant, plus the blocking zone if any.

    Visible means: altitude at or above `effective_floor_deg`, at or
    below the telescope's `max_altitude_deg` when enabled, and outside
    every configured avoidance zone (an avoidance zone's own
    `min_clear_altitude_deg`, when stricter than `effective_floor_deg`,
    additionally raises the floor while inside that zone's azimuth
    range).

    Returns
    -------
    visible : `bool`
        Whether the target clears every constraint at this instant.
    blocking_zone : `AvoidanceZone` or `None`
        The avoidance zone responsible for blocking visibility, if any
        -- `None` when the target is blocked by altitude alone or is
        visible.
    """
    location = earth_location(site_profile.latitude_deg, site_profile.longitude_deg, site_profile.elevation_m)
    altitude_deg, azimuth_deg = compute_altaz(ra_deg, dec_deg, location, Time(obstime))

    if altitude_deg < effective_floor_deg:
        return False, None
    if telescope.altitude_limits_enabled and altitude_deg > telescope.max_altitude_deg:
        return False, None

    zone = _blocking_zone(azimuth_deg, site_profile.avoidance_zones)
    if zone is not None and altitude_deg < zone.min_clear_altitude_deg:
        return False, zone

    return True, None


def find_earliest_visible_window(
    ra_deg: float,
    dec_deg: float,
    site_profile: SiteProfile,
    telescope: Telescope,
    window_start: datetime,
    window_end: datetime,
    effective_floor_deg: float,
    duration_sec: float,
    step: timedelta,
) -> tuple[datetime, datetime] | None:
    """Find the earliest continuous visible span of at least `duration_sec`.

    Samples at `step` intervals across `[window_start, window_end]`
    rather than solving continuously, matching this subsystem's coarse
    sampling posture (`night_window.resolve_night_window`).

    Returns
    -------
    span : `tuple` [`datetime`, `datetime`] or `None`
        The earliest `(start, end)` continuous visible span at least
        `duration_sec` long, or `None` if no such span exists in the
        window.
    """
    run_start: datetime | None = None
    t = window_start
    while t <= window_end:
        visible, _zone = visibility_state_at(ra_deg, dec_deg, site_profile, telescope, t, effective_floor_deg)
        if visible:
            if run_start is None:
                run_start = t
            if (t - run_start).total_seconds() >= duration_sec:
                return run_start, run_start + timedelta(seconds=duration_sec)
        else:
            run_start = None
        t += step
    return None


def ever_clears_floor(
    ra_deg: float,
    dec_deg: float,
    site_profile: SiteProfile,
    telescope: Telescope,
    window_start: datetime,
    window_end: datetime,
    effective_floor_deg: float,
    step: timedelta,
) -> bool:
    """Return whether the target clears the floor at any sampled instant.

    Used to distinguish `NEVER_CLEARS_ALTITUDE` from
    `BLOCKED_BY_AVOIDANCE_ZONE`: a target that clears the floor but
    only within an avoidance zone's
    azimuth range fails visibility for a different reason than one that
    never reaches the floor at all.

    Returns
    -------
    clears : `bool`
        Whether the target clears the altitude floor at any sampled
        instant.
    """
    location = earth_location(site_profile.latitude_deg, site_profile.longitude_deg, site_profile.elevation_m)
    t = window_start
    while t <= window_end:
        altitude_deg, _azimuth_deg = compute_altaz(ra_deg, dec_deg, location, Time(t))
        if altitude_deg >= effective_floor_deg and (
            not telescope.altitude_limits_enabled or altitude_deg <= telescope.max_altitude_deg
        ):
            return True
        t += step
    return False


def ever_visible(
    ra_deg: float,
    dec_deg: float,
    site_profile: SiteProfile,
    telescope: Telescope,
    window_start: datetime,
    window_end: datetime,
    effective_floor_deg: float,
    step: timedelta,
) -> bool:
    """Return whether the target is visible at any single sampled instant.

    Distinct from `find_earliest_visible_window`, which requires a
    *continuous* run of at least `duration_sec` -- that function cannot
    detect a single isolated clear instant, since its first sample of a
    run always has zero elapsed time from itself. This checks each
    sample independently, which is what distinguishing `WINDOW_TOO_SHORT`
    (visible somewhere, just too briefly) from
    `BLOCKED_BY_AVOIDANCE_ZONE` (never visible with both constraints
    applied) actually requires.

    Returns
    -------
    visible : `bool`
        Whether the target is visible at any single sampled instant.
    """
    t = window_start
    while t <= window_end:
        visible, _zone = visibility_state_at(ra_deg, dec_deg, site_profile, telescope, t, effective_floor_deg)
        if visible:
            return True
        t += step
    return False
