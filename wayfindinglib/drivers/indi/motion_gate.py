"""Purpose: Refuse any command that is not known to keep the telescope safe.

Description: Every command this library sends to an INDI device passes
`MotionGate.check` first, because the client's own send methods call it (see
`wayfindinglib.drivers.indi_interface.IndiClient`). There is no other way
out, so a new caller cannot forget the check.

The rules:

- **A stop always goes through.** Abort, tracking off, the end of a hand
  move and an exposure abort are never checked.
- **Nothing starts to move unless the app knows** where the mount points,
  where the observatory is and which side of the pier the telescope is on.
  What is not known, or was last heard too long ago, counts as a refusal.
  So does a mount whose own clock disagrees with the computer's. A computer
  clock that is not synchronized is only logged.
- **A park needs a known end.** When the park position is below the horizon
  or cannot be worked out, the client stops the mount instead.
- **Never below the horizon.** `HORIZON_MARGIN_DEG` above 0 is the lowest
  altitude, whatever the settings say. The telescope's own altitude limit can
  only raise it.
- **What cannot be checked is refused**, such as home positions, satellite
  tracking and coordinates in a frame the app does not work in.

The gate reads only what the devices reported (`property_readings`), never
what was last asked for. A refusal is an `UnsafeMotionError`. After it, the
values the caller had prepared are put back to what the device reported.

Some moves have no known end, and tracking carries a target down to the
horizon. `motion_watch` follows those after they start and stops them.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, NoReturn

from astropy.time import Time

from astrometricslib import AppConfiguration
from astrometricslib.parameters import (
    EquipmentKind,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    WhenMissing,
    resolve_parameter,
)
from wayfindinglib.astronomy.coordinate_transforms import (
    angular_separation_arcsec,
    earth_location,
    hour_angle_deg,
    local_sidereal_time_hours,
)
from wayfindinglib.astronomy.pointing_limits import (
    altitude_after_axis_turn,
    altitude_at,
    altitude_rate_sign,
    angle_between_deg,
    closest_approach_on_slew,
    direction_from_steps,
    hours_until_below_altitude,
    lowest_altitude_on_slew,
    normalize_hour_angle,
    past_meridian_hours,
)
from wayfindinglib.astronomy.sun_zone import SUN_ZONE_DEG, sun_direction
from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog
from wayfindinglib.data_access.site_profile_reader import configured_observer_location
from wayfindinglib.data_access.telescope_options import read_flip_option
from wayfindinglib.drivers.butler import wayfinding_library_path
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError, UnsafeMotionReason, refusal_details

from .clock_state import computer_clock_is_synchronized
from .mount_writes import MOTION_PROPERTIES, MOUNT_MARKER_PROPERTIES, PendingWrite, WriteKind, classify_write
from .property_readings import PropertyReading, PropertyReadings
from .pyindi_compatibility import PyIndi

__all__ = [
    "FARTHEST_PAST_MERIDIAN_DEG",
    "FARTHEST_SYNC_DEG",
    "FASTEST_AXIS_DEG_PER_SECOND",
    "HORIZON_MARGIN_DEG",
    "PAST_MERIDIAN_LIMIT_HOURS",
    "STALE_AFTER_SECONDS",
    "STOP_DELAY_SECONDS",
    "MotionGate",
    "MountPosition",
    "PointingLimits",
]

logger = logging.getLogger(__name__)

HORIZON_MARGIN_DEG = TunedParameter(
    name="wayfinding.horizon_margin_deg",
    default=2.0,
    unit="degrees",
    description="Lowest altitude the app may point at, so that the telescope never dips below 0.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    when_missing=WhenMissing.REFUSE,
)
"""Lowest altitude the app may point at.

Design estimate, an error budget: polar alignment 0.57 degrees (measured),
twice the go-to error of 0.6 degrees (the spread of 51 first pointings on the
night of 2026-10-03), 0.1 degrees each for the site tolerance and the clock.
No setting lowers it."""

PAST_MERIDIAN_LIMIT_HOURS = TunedParameter(
    name="wayfinding.past_meridian_limit_hours",
    default=1.0 / 3.0,
    unit="hours",
    description="How far past the meridian the mount may point without changing pier side.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.MOUNT, EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    when_missing=WhenMissing.REFUSE,
    pending_conversion=True,
)
"""How far past the meridian the mount may point on one side of the pier.

Design estimate: 20 minutes, 5 degrees of turn. It holds until Ekos has said
when it flips the mount, and when Ekos flips earlier (`MotionGate.limits`)."""

FARTHEST_PAST_MERIDIAN_DEG = TunedParameter(
    name="wayfinding.farthest_past_meridian_deg",
    default=10.0,
    unit="degrees",
    description="How far past the meridian the mount may ever point on one side, whatever Ekos is set to.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.MOUNT, EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    when_missing=WhenMissing.REFUSE,
    pending_conversion=True,
)
"""How far past the meridian the mount may ever point on one side.

Observed. The angle at which the telescope touches its tripod was never
measured. What the logs of Ekos prove: on the night of 2 October 2026 this
telescope tracked to 15 degrees past the meridian twice (declinations 23 and
62 degrees) and on 3 October to 10 degrees once (35 degrees), and each time
changed sides without trouble. They say nothing about other declinations or
other equipment. The limit stays at the smaller angle, which is also the
owner's setting in Ekos."""

FLIP_MARGIN_DEG = 1.0
"""How much longer than Ekos the app's own commands work, so that they do not
refuse while Ekos waits for the end of an exposure. The limit above still
holds."""

MADE_UP_STEPS_BELOW = 1000.0
"""An EQMod driver counts from the middle of 24 bits. Just after it connects
it shows 0 or 1, before it has asked the motors. No mount gets that far."""

PARKED_WITHIN_DEG = 1.0
"""How far from the park position each axis of a parked mount may stand."""

LARGEST_STEP_COUNT = 16_777_215.0
"""The largest count of an EQMod driver, which it declares as the maximum."""

FASTEST_AXIS_DEG_PER_SECOND = TunedParameter(
    name="wayfinding.fastest_axis_deg_per_second",
    default=6.0,
    unit="degrees per second",
    description="Fastest an axis may turn in a hand move, used because mounts do not report their speed.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.MOUNT}),
    when_missing=WhenMissing.REFUSE,
    pending_conversion=True,
)
"""Fastest an axis may turn in a hand move.

Design estimate: the INDI mount simulator's top speed, measured at 6.0. It is
about 1400 times the sidereal rate; amateur mounts reach about 800 to 1000."""

FARTHEST_SYNC_DEG = TunedParameter(
    name="wayfinding.farthest_sync_deg",
    default=10.0,
    unit="degrees",
    description="Largest correction that a sync may make to each axis of the mount's position.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    when_missing=WhenMissing.REFUSE,
)
"""Largest correction a sync may make to each axis of the position.

Every other check trusts the position the mount reports, so a wrong sync
would undo them all. Design estimate: the recorded first pointings of a night
were off by 0.6 degrees, and a mount started a little away from its home
position by a few."""

STALE_AFTER_SECONDS = TunedParameter(
    name="wayfinding.mount_stale_after_seconds",
    default=10.0,
    unit="seconds",
    description="How long a mount may be silent before its position counts as unknown.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    when_missing=WhenMissing.REFUSE,
)
"""A mount not heard from for this long counts as unknown. INDI mounts report
about once a second, so this is ten missed reports in a row, and longer than
a short pause of the wireless link."""

SITE_TOLERANCE_DEG = 0.1
"""How far the mount's own site may be from the configured one. It moves the
horizon by the same angle at most, which `HORIZON_MARGIN_DEG` allows for."""

CLOCK_TOLERANCE_SECONDS = 30.0
"""How far a time written to the mount may be from the computer's clock."""

MOUNT_CLOCK_TOLERANCE_SECONDS = 60.0
"""How far the mount's clock may be from the computer's. One minute moves the
horizon by a quarter of a degree, which `HORIZON_MARGIN_DEG` has room for. It
also covers the difference in longitude that `SITE_TOLERANCE_DEG` allows."""

STOP_DELAY_SECONDS = TunedParameter(
    name="wayfinding.mount_stop_delay_seconds",
    default=0.5,
    unit="seconds",
    description="Time from noticing a limit to the mount standing still.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    when_missing=WhenMissing.REFUSE,
)
"""Time from noticing a limit to the mount standing still: one round of the
watch, the wireless link and the slowing down. Design estimate."""

SHORTEST_JOG_SECONDS = 0.5
"""A hand move that would have to end sooner than this is not started."""

_SLEW_APPROVAL_SECONDS = 15.0
"""How long the unpark that belongs to a checked slew may follow it."""

_OFF_PATH_MARGIN_DEG = 8.0
"""Most that a slew off its path is stopped above the horizon limit. A mount
at 6 degrees a second falls this far in the second between two reports and
the time it takes to stop. Design estimate."""

_SHORTEST_TRACKING_SECONDS = 60.0
"""Tracking that would have to end sooner than this is not started."""

_SLEW_REPORT_SECONDS = 1.5
"""Time a mount gets to report that it slews, after it was told to."""

SOLAR_FILTER = "solar_filter"
"""The value of ``details["confirm"]`` in a refusal that a confirmed solar
filter would lift. The app cannot see the filter, so its ``reason`` is
``cannot_be_checked``. No other refusal has ``confirm``."""

_FILTER_WAIT_SECONDS = 60.0
"""How long a confirmed solar filter waits for the mount to come near the Sun.
A slew under way extends it."""

_SUN_CACHE_SECONDS = 60.0
"""How long the Sun's direction is kept. It moves among the stars by a
thousandth of a degree meanwhile; its hour angle is brought up to date."""

_SIDEREAL_DEG_PER_SECOND = 15.041067 / 3600.0
_LIMITS_CACHE_SECONDS = 1.0


@dataclass(frozen=True)
class PointingLimits:
    """The limits in force.

    Attributes
    ----------
    horizon_floor_deg : `float`
        The lowest altitude, whatever the settings say.
    floor_deg : `float`
        The lowest altitude with the user's own limit, never below
        `horizon_floor_deg`.
    ceiling_deg : `float`
        The highest altitude for a slew.
    past_meridian_hours : `float`
        How far past the meridian the mount may point on one side.
    hour_angle_hours : `float` or `None`
        The user's limit on both sides of the meridian, `None` when off.
    """

    horizon_floor_deg: float
    floor_deg: float
    ceiling_deg: float
    past_meridian_hours: float
    hour_angle_hours: float | None


@dataclass(frozen=True)
class MountPosition:
    """Where the mount points.

    Attributes
    ----------
    hour_angle_hours, dec_deg : `float`
        The direction, in the frame of the date.
    altitude_deg : `float`
        Its height above the horizon.
    """

    hour_angle_hours: float
    dec_deg: float
    altitude_deg: float


def _utc_now() -> datetime:
    """Give the time. A test replaces it, so that it does not need the clock.

    Returns
    -------
    now : `datetime`
        In UTC.
    """
    return datetime.now(UTC)


def _parse_utc(text: object) -> datetime | None:
    """Read the time of an INDI ``TIME_UTC`` property.

    Parameters
    ----------
    text : `object`
        The value of its ``UTC`` element.

    Returns
    -------
    when : `datetime` or `None`
        The time in UTC, `None` when it cannot be read.
    """
    try:
        return datetime.fromisoformat(str(text)).replace(tzinfo=UTC)
    except ValueError:
        return None


@dataclass
class _SentToMount:
    """What this client sent to one mount, as far as later checks need it.

    Attributes
    ----------
    coordinate_mode : `str` or `None`
        The mode chosen last, such as ``"SYNC"``.
    mode_sent_at : `float`
        When that was.
    slew_sent_at : `float` or `None`
        When the last slew went out, `None` after an abort.
    slew_approved_until : `float`
        Until when the unpark that belongs to a checked slew may go out.
    may_keep_side : `bool`
        Whether a slew is under way whose end has to be looked at.
    expected_lowest_deg : `float` or `None`
        The lowest altitude on the way of the last slew.
    """

    coordinate_mode: str | None = None
    mode_sent_at: float = 0.0
    slew_sent_at: float | None = None
    slew_approved_until: float = 0.0
    may_keep_side: bool = False
    expected_lowest_deg: float | None = None


@dataclass
class _ConfirmedFilter:
    """A solar filter that the person said is attached.

    Attributes
    ----------
    given_at : `float`
        When, on the clock that only counts forward.
    was_near : `bool`
        Whether the mount has been near the Sun since.
    """

    given_at: float
    was_near: bool = False


class MotionGate:
    """Decide for each write whether it may be sent."""

    def __init__(self, config: AppConfiguration, readings: PropertyReadings) -> None:
        """Set up the gate for one client.

        Parameters
        ----------
        config : `AppConfiguration`
            Supplies the site and the telescope's limits.
        readings : `PropertyReadings`
            What the devices reported.
        """
        self._config = config
        self.readings = readings
        self._sent: dict[str, _SentToMount] = {}
        self._clock_noted = False
        self._filters: dict[str, _ConfirmedFilter] = {}
        self._sun: tuple[float, dict[str, float], tuple[float, float] | None] | None = None
        self._limits: PointingLimits | None = None
        self._limits_read_at = 0.0
        self._checks: dict[WriteKind, Callable[[PendingWrite], None]] = {
            WriteKind.PARK: self._check_park,
            WriteKind.UNPARK: self._check_unpark,
            WriteKind.COORDINATES: self._check_coordinates,
            WriteKind.JOG: self._check_jog,
            WriteKind.TRACKING_ON: self._check_tracking,
            WriteKind.GUIDE_PULSE: self._check_guide_pulse,
            WriteKind.SITE: self._check_site_write,
            WriteKind.TIME: self._check_time_write,
            WriteKind.ENCLOSURE_CLOSE: self._check_enclosure_close,
            WriteKind.CANNOT_BE_CHECKED: self._refuse_uncheckable,
        }

    def _sent_to(self, device_name: str) -> _SentToMount:
        """Return the record of what was sent to a mount.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        sent : `_SentToMount`
            The record, which the caller may change.
        """
        return self._sent.setdefault(device_name, _SentToMount())

    # ------------------------------------------------------------------
    # What is known
    # ------------------------------------------------------------------

    def is_mount(self, device_name: str) -> bool:
        """Say whether a device is, or may be, a mount.

        Parameters
        ----------
        device_name : `str`
            The device.

        Returns
        -------
        is_mount : `bool`
            `True` for a mount, and for a device that has reported nothing.
        """
        names = self.readings.property_names(device_name)
        return not names or bool(names & MOUNT_MARKER_PROPERTIES)

    def mount_name(self) -> str | None:
        """Return the name of the mount that has reported a position.

        Returns
        -------
        device_name : `str` or `None`
            The first device with a position, or `None`.
        """
        for name in self.readings.device_names():
            if self.readings.get(name, "EQUATORIAL_EOD_COORD") is not None:
                return name
        return None

    def limits(self) -> PointingLimits:
        """Return the limits in force, from the settings.

        Returns
        -------
        limits : `PointingLimits`
            The limits. They are read again after a second, so a change in
            the settings takes effect at once.
        """
        now = time.monotonic()
        if self._limits is not None and now - self._limits_read_at < _LIMITS_CACHE_SECONDS:
            return self._limits
        horizon_floor = float(resolve_parameter(HORIZON_MARGIN_DEG).value)
        telescope = get_equipment_catalog(self._config).active_telescope()
        if telescope is None:
            lowest, highest = self._config.get_min_altitude(), self._config.get_max_altitude()
            hour_angle_limit = None
        else:
            lowest, highest = telescope.min_altitude_deg, telescope.max_altitude_deg
            if not telescope.altitude_limits_enabled:
                lowest, highest = 0.0, 90.0
            hour_angle_limit = telescope.max_hour_angle_hours if telescope.hour_angle_limits_enabled else None
        self._limits = PointingLimits(
            horizon_floor_deg=horizon_floor,
            floor_deg=max(horizon_floor, float(lowest)),
            ceiling_deg=float(highest),
            past_meridian_hours=self._past_meridian_limit(),
            hour_angle_hours=hour_angle_limit,
        )
        self._limits_read_at = now
        return self._limits

    def _past_meridian_limit(self) -> float:
        """Work out how far past the meridian the mount may point.

        Ekos flips the mount at its own angle, which the plan shows too. The
        app's commands have to work until then.

        Returns
        -------
        hours : `float`
            At least `PAST_MERIDIAN_LIMIT_HOURS`, at most
            `FARTHEST_PAST_MERIDIAN_DEG`.
        """
        usual = float(resolve_parameter(PAST_MERIDIAN_LIMIT_HOURS).value)
        farthest = float(resolve_parameter(FARTHEST_PAST_MERIDIAN_DEG).value) / 15.0
        option = read_flip_option(wayfinding_library_path(self._config))
        if option is None or not option.is_on:
            return min(usual, farthest)
        return min(max(usual, (option.offset_deg + FLIP_MARGIN_DEG) / 15.0), farthest)

    def _site(self, device_name: str | None) -> dict[str, float]:
        """Return the configured site, once the mount's own agrees with it.

        Parameters
        ----------
        device_name : `str` or `None`
            The mount, or `None` to leave out the comparison.

        Returns
        -------
        site : `dict` [`str`, `float`]
            ``latitude``, ``longitude`` and ``elevation``.

        Raises
        ------
        UnsafeMotionError
            If no site is configured, or the mount reports another one.
        """
        site = configured_observer_location(self._config)
        if site is None or not -90.0 <= site["latitude"] <= 90.0 or not -360.0 <= site["longitude"] <= 360.0:
            raise UnsafeMotionError(
                "The observatory's location is not set, so the app cannot tell where the horizon is. "
                "Enter the latitude and longitude in the settings, then try again.",
                details=refusal_details(UnsafeMotionReason.SITE_UNKNOWN),
            )
        reported = self.readings.get(device_name, "GEOGRAPHIC_COORD") if device_name else None
        if reported is not None:
            self._require_same_site(site, reported.values)
        return site

    @staticmethod
    def _require_same_site(site: dict[str, float], values: Any) -> None:
        """Refuse a site that differs from the configured one.

        Parameters
        ----------
        site : `dict` [`str`, `float`]
            The configured site.
        values : `Mapping`
            ``LAT`` and ``LONG`` in degrees, as INDI names them. A missing
            one is not compared.

        Raises
        ------
        UnsafeMotionError
            If they differ by more than `SITE_TOLERANCE_DEG`.
        """
        latitude = float(values.get("LAT", site["latitude"]))
        longitude = float(values.get("LONG", site["longitude"]))
        longitude_difference = (longitude - site["longitude"] + 180.0) % 360.0 - 180.0
        difference = max(abs(latitude - site["latitude"]), abs(longitude_difference))
        if not difference <= SITE_TOLERANCE_DEG:
            # No coordinates: they say where you are, and this is logged.
            raise UnsafeMotionError(
                "The mount's location does not match the one in the settings. "
                "Correct the wrong one, then try again.",
                details=refusal_details(
                    UnsafeMotionReason.SITE_MISMATCH, limit=SITE_TOLERANCE_DEG, value=difference
                ),
            )

    def _note_computer_clock(self) -> None:
        """Log once per connection when the computer's clock may be wrong.

        The horizon is worked out with this clock, and one minute of error
        moves it by a quarter of a degree. It does not hold the mount back:
        the user decided on 2026-12-22 that a telescope far from any network
        must still move.
        """
        if self._clock_noted:
            return
        self._clock_noted = True
        synchronized = computer_clock_is_synchronized()
        if synchronized is not True:
            logger.warning(
                "%s The app uses it to find the horizon: each minute of error moves the horizon by a quarter "
                "of a degree. Check that the computer shows the right time.",
                "The computer's clock is not synchronized with a time server."
                if synchronized is False
                else "It is not known whether the computer's clock is right.",
            )

    def forget_connection(self) -> None:
        """Start afresh, when the connection to the server was lost."""
        self.readings.clear()
        self._filters.clear()
        self._clock_noted = False
        self._sent.clear()

    def _require_mount_clock(self, device_name: str) -> None:
        """Refuse when the mount's own clock disagrees with the computer's.

        A mount works out its right ascension from its motor positions with
        its own clock, and the app turns it back into a direction with the
        computer's. When the two differ, that direction is wrong by the same
        amount, and nothing says which clock is right. A mount that reports
        no time is not held back.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Raises
        ------
        UnsafeMotionError
            If the clocks differ by more than
            `MOUNT_CLOCK_TOLERANCE_SECONDS`.
        """
        difference = self._mount_clock_difference(device_name)
        if difference is not None and abs(difference) > MOUNT_CLOCK_TOLERANCE_SECONDS:
            raise UnsafeMotionError(
                f"The mount's clock and the computer's clock differ by {abs(difference) / 60.0:.0f} minutes, "
                "so the app cannot tell where the telescope points. Correct the wrong clock, set the time on "
                "the mount again, then try again.",
                details=refusal_details(
                    UnsafeMotionReason.TIME_UNKNOWN,
                    limit=MOUNT_CLOCK_TOLERANCE_SECONDS,
                    value=abs(difference),
                ),
            )

    def _mount_clock_difference(self, device_name: str) -> float | None:
        """Return how far the mount's clock is ahead of the computer's.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        seconds : `float` or `None`
            `None` when the mount reports no time that can be compared. Its
            sidereal time is compared when it keeps reporting one. Its
            ``TIME_UTC`` is compared only after it changed, because the first
            report may repeat an old value.
        """
        sidereal = self.readings.get(device_name, "TIME_LST")
        longest_silence = float(resolve_parameter(STALE_AFTER_SECONDS).value)
        site = configured_observer_location(self._config)
        value = sidereal.values.get("LST") if sidereal is not None else None
        if (
            sidereal is not None
            and isinstance(value, float)
            and site is not None
            and time.monotonic() - sidereal.monotonic <= longest_silence
        ):
            location = earth_location(site["latitude"], site["longitude"], site["elevation"])
            expected = local_sidereal_time_hours(location, Time(sidereal.observed_at))
            return ((value - expected + 12.0) % 24.0 - 12.0) * 3600.0
        clock = self.readings.get(device_name, "TIME_UTC")
        if clock is None or not clock.replaced or clock.changed_at is None:
            return None
        reported = _parse_utc(clock.values.get("UTC"))
        return (reported - clock.changed_at).total_seconds() if reported is not None else None

    def _is_on(self, device_name: str, property_name: str, element: str) -> bool | None:
        """Read one switch element.

        Parameters
        ----------
        device_name, property_name, element : `str`
            What to read.

        Returns
        -------
        is_on : `bool` or `None`
            `None` when it was not reported.
        """
        reading = self.readings.get(device_name, property_name)
        value = reading.values.get(element) if reading is not None else None
        return value if isinstance(value, bool) else None

    def is_parked(self, device_name: str) -> bool:
        """Say whether a mount reports that it has finished parking.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        is_parked : `bool`
            `False` while it is still on its way, when the park failed, and
            for a mount that says it follows the sky.
        """
        return self._park_state(device_name) not in (None, PyIndi.IPS_BUSY, PyIndi.IPS_ALERT)

    def _park_state(self, device_name: str) -> int | None:
        """Return the state of a park switch that stands on "park".

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        state : `int` or `None`
            `None` when the switch does not say "park", or when the mount
            follows the sky all the same.
        """
        reading = self.readings.get(device_name, "TELESCOPE_PARK")
        if reading is None or reading.values.get("PARK") is not True:
            return None
        if self._is_on(device_name, "TELESCOPE_TRACK_STATE", "TRACK_ON"):
            return None
        return reading.state

    def is_parking(self, device_name: str) -> bool:
        """Say whether a mount reports that it is on its way to park.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        is_parking : `bool`
            `False` when it refused the park or has arrived.
        """
        return self._park_state(device_name) == PyIndi.IPS_BUSY

    def park_state(self, device_name: str) -> str | None:
        """Say how far a park has come.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        state : `str` or `None`
            ``"parking"``, ``"parked"``, ``"elsewhere"`` for a mount that
            stands still away from its park position, or ``"moved_away"`` for
            one that follows the sky or a target. `None` without a report.
        """
        reading = self.readings.get(device_name, "TELESCOPE_PARK")
        if reading is None:
            return None
        if self.is_parking(device_name):
            return "parking"
        if self.is_parked(device_name):
            return "elsewhere" if self.stands_at_park(device_name) is False else "parked"
        if self.is_slewing(device_name) or self.is_tracking(device_name):
            return "moved_away"
        return "elsewhere"

    def stands_at_park(self, device_name: str) -> bool | None:
        """Say whether the motors stand where the park should end.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        is_there : `bool` or `None`
            `None` for a mount that does not count motor steps, and before
            the driver has asked the motors. Its driver's word then counts
            alone.
        """
        if not self.motor_counts_are_real(device_name):
            return None
        park = self.readings.get(device_name, "TELESCOPE_PARK_POSITION")
        counts = self.readings.get(device_name, "CURRENTSTEPPERS")
        turns = self.readings.get(device_name, "STEPPERS")
        if park is None or counts is None or turns is None:
            return None
        axes = (
            ("PARK_RA", "RAStepsCurrent", "RASteps360"),
            ("PARK_DEC", "DEStepsCurrent", "DESteps360"),
        )
        for wanted, now, turn in axes:
            numbers = park.values.get(wanted), counts.values.get(now), turns.values.get(turn)
            if not all(isinstance(number, float) for number in numbers) or numbers[2] <= 0.0:
                return None
            if abs(numbers[0] - numbers[1]) / numbers[2] * 360.0 > PARKED_WITHIN_DEG:
                return False
        return True

    def hand_moves_reported(self, device_name: str) -> dict[str, float]:
        """Return the axes that a mount reports to be moved by hand.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        started : `dict` [`str`, `float`]
            The property of each axis, with the time of the report.
        """
        started = {}
        for property_name in MOTION_PROPERTIES:
            reading = self.readings.get(device_name, property_name)
            if reading is not None and any(value is True for value in reading.values.values()):
                started[property_name] = reading.monotonic
        return started

    def is_tracking(self, device_name: str) -> bool | None:
        """Say whether a mount reports that it follows the sky.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        is_tracking : `bool` or `None`
            `None` when it does not report it.
        """
        if self.is_parked(device_name):
            return False
        return self._is_on(device_name, "TELESCOPE_TRACK_STATE", "TRACK_ON")

    def is_slewing(self, device_name: str) -> bool:
        """Say whether a mount reports that it is on its way to a target.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        is_slewing : `bool`
            `True` while its coordinates are "busy".
        """
        reading = self.readings.get(device_name, "EQUATORIAL_EOD_COORD")
        return reading is not None and reading.state == PyIndi.IPS_BUSY

    def reported_place(self, device_name: str, newest_after: float) -> tuple[float, float, float] | None:
        """Return the reported position on the sky and above the ground.

        Parameters
        ----------
        device_name : `str`
            The mount.
        newest_after : `float`
            The oldest report that counts, on the forward-only clock.

        Returns
        -------
        ra_deg, sky_turn_deg, dec_deg : `tuple` or `None`
            The right ascension, the same less the turn of the sky, and the
            declination. The second stays the same for motors that stand
            still. `None` without a recent report.
        """
        reading = self.readings.get(device_name, "EQUATORIAL_EOD_COORD")
        if reading is None or reading.monotonic < newest_after:
            return None
        ra_hours, dec_deg = reading.values.get("RA"), reading.values.get("DEC")
        if not isinstance(ra_hours, float) or not isinstance(dec_deg, float):
            return None
        turned = reading.monotonic * _SIDEREAL_DEG_PER_SECOND
        return ra_hours * 15.0, ra_hours * 15.0 - turned, dec_deg

    def tracks_after_slew(self, device_name: str) -> bool:
        """Say whether the mount follows the sky once a slew has ended.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        tracks : `bool`
            `True` when its slews are of the kind that ends in tracking.
        """
        return self._is_on(device_name, "ON_COORD_SET", "TRACK") is True

    def is_on_its_way(self, device_name: str) -> bool:
        """Say whether the mount may be moving to a target or to park.

        Some drivers refuse a new target or a park meanwhile. The mark
        "alert" hides whether the mount moves, so it counts as moving.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        is_on_its_way : `bool`
            `False` for a mount that tracks or stands still.
        """
        reading = self.readings.get(device_name, "EQUATORIAL_EOD_COORD")
        sent_at = self._sent_to(device_name).slew_sent_at
        just_sent = sent_at is not None and time.monotonic() - sent_at < _SLEW_REPORT_SECONDS
        return (
            just_sent
            or self.is_parking(device_name)
            or (reading is not None and reading.state in (PyIndi.IPS_BUSY, PyIndi.IPS_ALERT))
        )

    def motor_counts_are_real(self, device_name: str) -> bool:
        """Say whether the driver has asked the motors where they stand.

        A slew or park sent before that goes the wrong way, because the
        driver works out the way from the counts it has.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        are_real : `bool`
            `True` also for a mount that reports no counts.
        """
        counts = self.readings.get(device_name, "CURRENTSTEPPERS")
        return counts is None or all(
            isinstance(value, float) and value >= MADE_UP_STEPS_BELOW for value in counts.values.values()
        )

    def last_known_position(self, device_name: str, at: datetime | None = None) -> MountPosition | None:
        """Work out where the mount points now from its last report.

        A mount that follows the sky keeps its right ascension, so an old
        report still holds. One that stands still keeps its hour angle: its
        position is worked out for the time of the report, or for the moment
        it stopped tracking when that was later.

        A driver marks the coordinates "alert" when it refuses a command, and
        some keep that mark while they go on reporting. So a position that
        changed after the mark appeared counts. One that did not may be the
        last that the driver could read.

        Parameters
        ----------
        device_name : `str`
            The mount.
        at : `datetime`, optional
            The time for a mount that follows the sky. Now when omitted.

        Returns
        -------
        position : `MountPosition` or `None`
            `None` when the mount has not reported a position it can stand
            by, or the site is not configured.
        """
        reading = self.readings.get(device_name, "EQUATORIAL_EOD_COORD")
        site = configured_observer_location(self._config)
        if reading is None or site is None:
            return None
        if reading.state == PyIndi.IPS_ALERT and not reading.changed_at > reading.state_since:
            return None
        ra_hours, dec_deg = reading.values.get("RA"), reading.values.get("DEC")
        # A mount moved by hand over the pole may report a declination past 90.
        if (
            not isinstance(ra_hours, float)
            or not isinstance(dec_deg, float)
            or not -180.0 <= dec_deg <= 180.0
        ):
            return None
        when = at
        if self.is_tracking(device_name) is False:
            tracking = self.readings.get(device_name, "TELESCOPE_TRACK_STATE")
            stopped_at = tracking.changed_at if tracking is not None else None
            when = max(reading.observed_at, stopped_at or reading.observed_at)
        return self._position(ra_hours, dec_deg, site, when)

    @staticmethod
    def _position(
        ra_hours: float, dec_deg: float, site: dict[str, float], when: datetime | None = None
    ) -> MountPosition:
        """Turn sky coordinates into a direction above the site.

        Parameters
        ----------
        ra_hours, dec_deg : `float`
            The coordinates, in the frame of the date.
        site : `dict` [`str`, `float`]
            The observatory.
        when : `datetime`, optional
            The time. Now when omitted.

        Returns
        -------
        position : `MountPosition`
            The direction.
        """
        location = earth_location(site["latitude"], site["longitude"], site["elevation"])
        hour_angle = hour_angle_deg(ra_hours * 15.0, location, Time(when or _utc_now())) / 15.0
        return MountPosition(hour_angle, dec_deg, altitude_at(hour_angle, dec_deg, site["latitude"]))

    def _current_position(self, device_name: str) -> MountPosition:
        """Return where the mount points, or refuse.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        position : `MountPosition`
            The direction.

        Raises
        ------
        UnsafeMotionError
            If the site, the time or the position is not known, or the mount
            has been silent for too long.
        """
        self._site(device_name)
        if not self.motor_counts_are_real(device_name):
            raise UnsafeMotionError(
                "The mount has just connected and does not know yet where its motors stand, so the app will "
                "not move it. Wait a few seconds, then try again.",
                details=refusal_details(UnsafeMotionReason.POSITION_UNKNOWN),
            )
        self._note_computer_clock()
        self._require_mount_clock(device_name)
        silent_for = self.readings.seconds_since_message(device_name)
        position = self.last_known_position(device_name)
        if position is None or silent_for is None:
            raise UnsafeMotionError(
                "The mount has not said where it points, so the app will not move it. "
                "Check that the mount is switched on and connected, then try again.",
                details=refusal_details(UnsafeMotionReason.POSITION_UNKNOWN),
            )
        longest_silence = float(resolve_parameter(STALE_AFTER_SECONDS).value)
        if silent_for > longest_silence:
            raise UnsafeMotionError(
                f"The mount last reported its position {silent_for:.0f} seconds ago, so the app does not "
                "know where it points now. Check the connection to the mount, then try again.",
                details=refusal_details(
                    UnsafeMotionReason.POSITION_UNKNOWN, limit=longest_silence, value=silent_for
                ),
            )
        return position

    # ------------------------------------------------------------------
    # The Sun
    # ------------------------------------------------------------------

    def confirm_solar_filter(self, device_name: str) -> None:
        """Let the mount go near the Sun, because its filter is attached.

        It holds while the mount stays near the Sun. It ends when the mount
        leaves, is told to park or is disconnected, and when the mount does
        not get there within `_FILTER_WAIT_SECONDS`. It is never stored.

        Parameters
        ----------
        device_name : `str`
            The mount.
        """
        self._filters[device_name] = _ConfirmedFilter(time.monotonic())
        logger.info("A solar filter was confirmed for %s.", device_name)
        self.notice_position(device_name)

    def withdraw_solar_filter(self, device_name: str) -> None:
        """End what `confirm_solar_filter` allowed.

        Parameters
        ----------
        device_name : `str`
            The mount.
        """
        if self._filters.pop(device_name, None) is not None:
            logger.info("The solar filter of %s has to be confirmed again.", device_name)

    def notice_position(self, device_name: str) -> None:
        """Follow the mount while a solar filter is confirmed.

        The client calls it for each position the mount reports. Without a
        confirmation it costs nothing.

        Parameters
        ----------
        device_name : `str`
            The mount.
        """
        if device_name in self._filters:
            self.solar_filter_is_confirmed(device_name)

    def solar_filter_is_confirmed(self, device_name: str) -> bool:
        """Say whether the mount may be near the Sun now.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        is_confirmed : `bool`
            `False` also while the mount does not say where it points.
        """
        confirmed = self._filters.get(device_name)
        if confirmed is None:
            return False
        silent_for = self.readings.seconds_since_message(device_name)
        is_gone = (
            self.readings.get(device_name, "EQUATORIAL_EOD_COORD") is None
            or silent_for is None
            or silent_for > float(resolve_parameter(STALE_AFTER_SECONDS).value)
        )
        if is_gone:
            self.withdraw_solar_filter(device_name)
            return False
        distance = self.degrees_from_sun_zone(device_name)
        if distance is None:
            return False
        if distance < 0.0:
            confirmed.was_near = True
        elif confirmed.was_near:
            self.withdraw_solar_filter(device_name)
        elif (
            time.monotonic() - confirmed.given_at > _FILTER_WAIT_SECONDS
            and not self.is_slewing(device_name)
            and not self.hand_moves_reported(device_name)
        ):
            self.withdraw_solar_filter(device_name)
        return device_name in self._filters

    def _sun_now(self) -> tuple[float, float] | None:
        """Give the direction of the Sun, while it is above the horizon.

        Returns
        -------
        direction : `tuple` [`float`, `float`] or `None`
            Hour angle in hours and declination in degrees. `None` while the
            Sun is down, and without a site, where nothing may move anyway.
        """
        site = configured_observer_location(self._config)
        if site is None:
            return None
        now = time.monotonic()
        kept = self._sun
        if kept is None or kept[1] != site or not 0.0 <= now - kept[0] < _SUN_CACHE_SECONDS:
            kept = self._sun = (now, site, sun_direction(site, _utc_now()))
        if kept[2] is None:
            return None
        return kept[2][0] + (now - kept[0]) / 3600.0, kept[2][1]

    def degrees_from_sun_zone(self, device_name: str) -> float | None:
        """Return how far the telescope is from the zone around the Sun.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        distance_deg : `float` or `None`
            Negative inside the zone, and 180 while the Sun is down. `None`
            when the position is not known.
        """
        position = self.last_known_position(device_name)
        if position is None:
            return None
        sun = self._sun_now()
        if sun is None:
            return 180.0
        zone = float(resolve_parameter(SUN_ZONE_DEG).value)
        return angle_between_deg((position.hour_angle_hours, position.dec_deg), sun) - zone

    def seconds_to_sun(self, distance_deg: float, axes: int) -> float:
        """Return how long a hand move may run before it could be too close.

        Parameters
        ----------
        distance_deg : `float`
            The distance from the zone now.
        axes : `int`
            How many axes turn.

        Returns
        -------
        seconds : `float`
            As from `seconds_to_floor`.
        """
        speed = float(resolve_parameter(FASTEST_AXIS_DEG_PER_SECOND).value) * axes**0.5
        return distance_deg / speed - float(resolve_parameter(STOP_DELAY_SECONDS).value)

    def _jog_leaves_sun(self, device_name: str, directions: str) -> bool:
        """Say whether a hand move surely leads away from the Sun.

        Parameters
        ----------
        device_name : `str`
            The mount.
        directions : `str`
            The letters of the directions that move.

        Returns
        -------
        is_leaving : `bool`
            `True` only for east or west, as in `jog_is_rising`.
        """
        position, sun = self.last_known_position(device_name), self._sun_now()
        if position is None or sun is None or len(directions) != 1 or directions not in "EW":
            return False
        if self._is_on(device_name, "TELESCOPE_REVERSE_MOTION", "REVERSE_WE"):
            directions = {"E": "W", "W": "E"}[directions]
        here = (position.hour_angle_hours, position.dec_deg)
        # A turn of one degree, west positive.
        turned = (here[0] + (1.0 if directions == "W" else -1.0) / 15.0, here[1])
        return angle_between_deg(turned, sun) - angle_between_deg(here, sun) > 0.1

    @staticmethod
    def _refuse_near_sun(cause: str, distance_deg: float) -> NoReturn:
        """Refuse a motion near the Sun.

        Parameters
        ----------
        cause : `str`
            What comes too close, as the first sentence.
        distance_deg : `float`
            How close to the Sun it comes, in degrees.

        Raises
        ------
        UnsafeMotionError
            Always, with ``confirm`` in its details.
        """
        zone = float(resolve_parameter(SUN_ZONE_DEG).value)
        raise UnsafeMotionError(
            f"{cause} Sunlight through a telescope without a solar filter destroys the camera and blinds "
            f"an eye. Without a confirmed filter the app keeps {zone:.0f} degrees away from the Sun.",
            details=refusal_details(
                UnsafeMotionReason.CANNOT_BE_CHECKED, limit=zone, value=distance_deg, confirm=SOLAR_FILTER
            ),
        )

    def _require_away_from_sun(self, device_name: str) -> None:
        """Refuse a motion that begins to follow the sky near the Sun.

        Parameters
        ----------
        device_name : `str`
            The mount, whose position is known.
        """
        distance = self.degrees_from_sun_zone(device_name)
        if distance is None or distance >= 0.0 or self.solar_filter_is_confirmed(device_name):
            return
        zone = float(resolve_parameter(SUN_ZONE_DEG).value)
        self._refuse_near_sun("The telescope points close to the Sun.", distance + zone)

    def _pier_side(self, device_name: str) -> str:
        """Return the side of the pier the telescope is on, or refuse.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        pier_side : `str`
            ``"EAST"`` or ``"WEST"``.

        Raises
        ------
        UnsafeMotionError
            If the mount does not report exactly one side.
        """
        east = self._is_on(device_name, "TELESCOPE_PIER_SIDE", "PIER_EAST")
        west = self._is_on(device_name, "TELESCOPE_PIER_SIDE", "PIER_WEST")
        if bool(east) == bool(west):
            raise UnsafeMotionError(
                "The mount does not say which side of the pier the telescope is on, so the app cannot tell "
                "whether it would hit the pier or tripod.",
                details=refusal_details(UnsafeMotionReason.PIER_SIDE_UNKNOWN),
            )
        return "EAST" if east else "WEST"

    # ------------------------------------------------------------------
    # The checks
    # ------------------------------------------------------------------

    def check(self, write: PendingWrite) -> WriteKind:
        """Refuse a write that is not known to be safe.

        Parameters
        ----------
        write : `PendingWrite`
            What is about to be sent.

        Returns
        -------
        kind : `WriteKind`
            What the write does, when it may be sent.

        Raises
        ------
        UnsafeMotionError
            If it may not be sent. An error inside the check itself is
            turned into this too, so a fault never lets a command through
            and never looks like something else.
        """
        kind = classify_write(write, is_mount=self.is_mount(write.device_name))
        check = self._checks.get(kind)
        if check is None:
            return kind
        try:
            check(write)
        except UnsafeMotionError:
            raise
        except Exception as fault:
            logger.exception("The safety check of %s failed", write.property_name)
            raise UnsafeMotionError(
                "The app could not check whether this command is safe, so it was not sent. "
                "The log says what went wrong.",
                details=refusal_details(UnsafeMotionReason.CANNOT_BE_CHECKED, property=write.property_name),
            ) from fault
        return kind

    def note_sent(self, write: PendingWrite, kind: WriteKind) -> None:
        """Remember a write that changes what later writes mean.

        Parameters
        ----------
        write : `PendingWrite`
            What was sent.
        kind : `WriteKind`
            What it does.
        """
        sent = self._sent_to(write.device_name)
        if kind is WriteKind.COORDINATES and not self._is_in_sync_mode(write.device_name):
            sent.slew_sent_at = time.monotonic()
            sent.may_keep_side = True
        if kind is WriteKind.STOP and "ABORT" in write.property_name:
            sent.slew_sent_at = None
        if kind is WriteKind.PARK:
            self.withdraw_solar_filter(write.device_name)
        if kind in (WriteKind.UNPARK, WriteKind.PARK, WriteKind.STOP):
            # One checked slew allows one unpark, and nothing in between.
            sent.slew_approved_until = 0.0
        if kind is WriteKind.COORDINATE_MODE:
            sent.coordinate_mode = next(iter(write.turned_on()), None)
            sent.mode_sent_at = time.monotonic()

    def warn_if_side_was_kept(self, device_name: str) -> None:
        """Log when a slew ended past the meridian limit on the old side.

        The mount decides whether it changes sides for a target just past the
        meridian. The app cannot see that before the slew ends.

        Parameters
        ----------
        device_name : `str`
            The mount, now that its slew has ended.
        """
        sent = self._sent_to(device_name)
        if not sent.may_keep_side:
            return
        sent.may_keep_side = False
        position = self.last_known_position(device_name)
        if position is None:
            return
        try:
            pier_side = self._pier_side(device_name)
        except UnsafeMotionError:
            return
        limit = self.limits().past_meridian_hours
        past = past_meridian_hours(position.hour_angle_hours, pier_side)
        if past > limit:
            logger.warning(
                "The slew of %s ended without a change of pier side: the telescope is %.0f minutes past the "
                "meridian on the %s side, and the limit is %.0f. It may come close to the pier or tripod. "
                "Watch it, or slew to a target farther from the meridian.",
                device_name,
                past * 60.0,
                pier_side.lower(),
                limit * 60.0,
            )

    def _is_in_sync_mode(self, device_name: str) -> bool:
        """Say whether coordinates sent now are surely a sync, not a slew.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        is_sync : `bool`
            `True` only when this client chose sync last and the mount has
            not reported another mode since.
        """
        sent = self._sent_to(device_name)
        if sent.coordinate_mode != "SYNC":
            return False
        reading = self.readings.get(device_name, "ON_COORD_SET")
        return reading is None or reading.monotonic < sent.mode_sent_at or reading.values.get("SYNC") is True

    def _may_be_in_sync_mode(self, device_name: str) -> bool:
        """Say whether another program may have left the mount in sync mode.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        may_be_sync : `bool`
            `True` when the mount's last word is sync and this client has
            not chosen another mode since.
        """
        reading = self.readings.get(device_name, "ON_COORD_SET")
        return (
            reading is not None
            and reading.values.get("SYNC") is True
            and reading.monotonic >= self._sent_to(device_name).mode_sent_at
        )

    def check_slew(self, device_name: str, ra_hours: float, dec_deg: float) -> None:
        """Refuse a slew before any part of it is sent.

        A slew is several writes: unpark, choose the mode, send the
        coordinates. Checking the target first keeps a refused slew from
        unparking the mount. The unpark that follows an accepted slew is
        allowed for a short time even where unparking alone would not be,
        such as for a telescope parked level.

        Parameters
        ----------
        device_name : `str`
            The mount.
        ra_hours, dec_deg : `float`
            The target, in the frame of the date.

        Notes
        -----
        Raises `UnsafeMotionError` if the slew may not be made.
        """
        self._check_slew_target(device_name, float(ra_hours), float(dec_deg))
        self._sent_to(device_name).slew_approved_until = time.monotonic() + _SLEW_APPROVAL_SECONDS

    def check_target_altitude(self, ra_hours: float, dec_deg: float, *, solar_filter: bool = False) -> None:
        """Refuse a target outside the limits, for a stand-in with no mount.

        The in-memory simulator moves nothing, so it has no position, pier
        side or roof to check. The horizon and the Sun count for it too.

        Parameters
        ----------
        ra_hours, dec_deg : `float`
            The target, in the frame of the date.
        solar_filter : `bool`, optional
            Whether the person confirmed a solar filter for this slew.

        Notes
        -----
        Raises `UnsafeMotionError` if a site is configured and the target is
        too low there, or close to the Sun without a filter.
        """
        site = configured_observer_location(self._config)
        if site is not None:
            target = self._position(float(ra_hours), float(dec_deg), site)
            self._require_above_floor(target.altitude_deg, self.limits().floor_deg, "The target")
            sun = None if solar_filter else self._sun_now()
            if sun is not None:
                distance = angle_between_deg((target.hour_angle_hours, target.dec_deg), sun)
                if distance < float(resolve_parameter(SUN_ZONE_DEG).value):
                    self._refuse_near_sun("The target is close to the Sun.", distance)

    def _check_coordinates(self, write: PendingWrite) -> None:
        """Check coordinates about to be sent, as a sync or as a slew.

        Parameters
        ----------
        write : `PendingWrite`
            The write.

        Raises
        ------
        UnsafeMotionError
            If a coordinate is missing or not a sky position.
        """
        ra_hours, dec_deg = write.values.get("RA"), write.values.get("DEC")
        if not isinstance(ra_hours, int | float) or not isinstance(dec_deg, int | float):
            raise UnsafeMotionError(
                "The command does not give both coordinates, so the app cannot check it.",
                details=refusal_details(UnsafeMotionReason.CANNOT_BE_CHECKED),
            )
        is_sync = self._is_in_sync_mode(write.device_name)
        if is_sync or self._may_be_in_sync_mode(write.device_name):
            self.check_sync(write.device_name, float(ra_hours), float(dec_deg))
        if not is_sync:
            self._check_slew_target(write.device_name, float(ra_hours), float(dec_deg))

    def _target_position(self, device_name: str, ra_hours: float, dec_deg: float) -> MountPosition:
        """Turn target coordinates into a direction, or refuse.

        Parameters
        ----------
        device_name : `str`
            The mount.
        ra_hours, dec_deg : `float`
            The coordinates.

        Returns
        -------
        position : `MountPosition`
            The direction now.

        Raises
        ------
        UnsafeMotionError
            If the numbers are not a position in the sky.
        """
        if not (0.0 <= ra_hours <= 24.0 and -90.0 <= dec_deg <= 90.0):
            raise UnsafeMotionError(
                "The coordinates are not a position in the sky. Right ascension runs from 0 to 24 hours and "
                "declination from -90 to 90 degrees.",
                details=refusal_details(UnsafeMotionReason.CANNOT_BE_CHECKED),
            )
        return self._position(ra_hours, dec_deg, self._site(device_name))

    def _require_above_floor(self, altitude_deg: float, floor_deg: float, subject: str) -> None:
        """Refuse an altitude below a floor.

        Parameters
        ----------
        altitude_deg, floor_deg : `float`
            The altitude and the lowest allowed one.
        subject : `str`
            What has that altitude, as the start of the message.

        Raises
        ------
        UnsafeMotionError
            If it is below. A value that is not a number is refused too.
        """
        if altitude_deg >= floor_deg:
            return
        where = f"{abs(altitude_deg):.1f} degrees {'below' if altitude_deg < 0.0 else 'above'} the horizon"
        raise UnsafeMotionError(
            f"{subject} is {where} now. The lowest the telescope may point is {floor_deg:.1f} degrees.",
            details=refusal_details(
                UnsafeMotionReason.BELOW_ALTITUDE_LIMIT, limit=floor_deg, value=altitude_deg
            ),
        )

    def _require_before_meridian_limit(self, hour_angle_hours: float, pier_side: str) -> None:
        """Refuse a mount that is too far past the meridian on its side.

        Parameters
        ----------
        hour_angle_hours : `float`
            Where it points.
        pier_side : `str`
            The side of the pier it is on.

        Raises
        ------
        UnsafeMotionError
            If it is past the limit.
        """
        limit = self.limits().past_meridian_hours
        past = past_meridian_hours(hour_angle_hours, pier_side)
        if past > limit:
            raise UnsafeMotionError(
                f"The telescope is {past * 60:.0f} minutes past the meridian on the {pier_side.lower()} side "
                f"of the pier, and the limit is {limit * 60:.0f}. Slew to a target well away from the "
                "meridian, or park the mount.",
                details=refusal_details(
                    UnsafeMotionReason.PAST_MERIDIAN_LIMIT, limit=limit, value=past, pier_side=pier_side
                ),
            )

    def _check_slew_target(self, device_name: str, ra_hours: float, dec_deg: float) -> None:
        """Check a slew's end, and the path to it.

        Parameters
        ----------
        device_name : `str`
            The mount.
        ra_hours, dec_deg : `float`
            The target.

        Raises
        ------
        UnsafeMotionError
            If the target or the path breaks a limit, or something needed for
            the check is not known.
        """
        here = self._current_position(device_name)
        target = self._target_position(device_name, ra_hours, dec_deg)
        limits = self.limits()
        self._require_above_floor(target.altitude_deg, limits.floor_deg, "The target")
        if target.altitude_deg > limits.ceiling_deg:
            raise UnsafeMotionError(
                f"The target is {target.altitude_deg:.1f} degrees above the horizon now. The highest the "
                f"telescope may point is {limits.ceiling_deg:.1f} degrees.",
                details=refusal_details(
                    UnsafeMotionReason.ABOVE_ALTITUDE_LIMIT,
                    limit=limits.ceiling_deg,
                    value=target.altitude_deg,
                ),
            )
        if limits.hour_angle_hours is not None and abs(target.hour_angle_hours) > limits.hour_angle_hours:
            raise UnsafeMotionError(
                f"The target is {abs(target.hour_angle_hours):.1f} hours from the meridian. The limit in the "
                f"settings is {limits.hour_angle_hours:.1f} hours.",
                details=refusal_details(
                    UnsafeMotionReason.HOUR_ANGLE_LIMIT,
                    limit=limits.hour_angle_hours,
                    value=abs(target.hour_angle_hours),
                ),
            )
        pier_side = self._pier_side(device_name)
        self._check_slew_path(device_name, here, target, pier_side)
        self._require_enclosure_open()

    def _check_slew_path(
        self, device_name: str, here: MountPosition, target: MountPosition, pier_side: str
    ) -> None:
        """Refuse a slew that may dip below the horizon or pass the Sun.

        Parameters
        ----------
        device_name : `str`
            The mount.
        here, target : `MountPosition`
            Both ends of the slew.
        pier_side : `str`
            The side of the pier the telescope is on now.

        Raises
        ------
        UnsafeMotionError
            If the path may go below the horizon limit, or close to the Sun
            without a confirmed solar filter. A slew that starts close to the
            Sun and leads away is allowed.
        """
        latitude = self._site(device_name)["latitude"]
        limits = self.limits()
        # The mount decides whether it changes sides. So both are checked: the
        # side with the counterweight down, and the one it is on now.
        sides = {"WEST" if target.hour_angle_hours < 0.0 else "EAST", pier_side}
        lowest = min(
            lowest_altitude_on_slew(
                (here.hour_angle_hours, here.dec_deg, pier_side),
                (target.hour_angle_hours, target.dec_deg, side),
                latitude,
                leaving_below_deg=limits.horizon_floor_deg,
            )
            for side in sides
        )
        self._sent_to(device_name).expected_lowest_deg = min(lowest, here.altitude_deg)
        if lowest < limits.horizon_floor_deg:
            raise UnsafeMotionError(
                "The target is above the horizon, but the telescope may dip below it on the way. "
                "Slew to a target high in the sky first, then to this one.",
                details=refusal_details(
                    UnsafeMotionReason.PATH_BELOW_HORIZON, limit=limits.horizon_floor_deg, value=lowest
                ),
            )
        sun = self._sun_now()
        if sun is None or self.solar_filter_is_confirmed(device_name):
            return
        zone = float(resolve_parameter(SUN_ZONE_DEG).value)
        at_the_end = angle_between_deg((target.hour_angle_hours, target.dec_deg), sun)
        if at_the_end < zone:
            self._refuse_near_sun("The target is close to the Sun.", at_the_end)
        closest = min(
            closest_approach_on_slew(
                (here.hour_angle_hours, here.dec_deg, pier_side),
                (target.hour_angle_hours, target.dec_deg, side),
                sun,
                leaving_within_deg=zone,
            )
            for side in sides
        )
        if closest < zone:
            self._refuse_near_sun("The telescope may pass close to the Sun on its way there.", closest)

    def check_sync(self, device_name: str, ra_hours: float, dec_deg: float) -> None:
        """Check a sync: telling the mount where it points.

        A sync turns no motor, so the side of the pier does not matter.
        Centering needs it after a slew that ended past the meridian on the
        old side.

        Parameters
        ----------
        device_name : `str`
            The mount.
        ra_hours, dec_deg : `float`
            Where the mount is said to point.

        Raises
        ------
        UnsafeMotionError
            If the position is below the horizon limit, or far from where the
            mount says it points.
        """
        here = self._current_position(device_name)
        self._require_not_slewing(device_name, "its position cannot be set")
        target = self._target_position(device_name, ra_hours, dec_deg)
        farthest = float(resolve_parameter(FARTHEST_SYNC_DEG).value)
        # Each axis on its own: near the pole a small step on the sky is a
        # large turn of the hour axis, and the driver keeps that turn as a
        # fixed correction for the rest of the night.
        hour_turn = abs(normalize_hour_angle(target.hour_angle_hours - here.hour_angle_hours)) * 15.0
        correction = max(hour_turn, abs(target.dec_deg - here.dec_deg))
        if not correction <= farthest:
            on_the_sky = (
                angular_separation_arcsec(
                    here.hour_angle_hours * 15.0,
                    here.dec_deg,
                    target.hour_angle_hours * 15.0,
                    target.dec_deg,
                )
                / 3600.0
            )
            remedy = (
                "Slew to a target at a lower declination first, and set the position there."
                if on_the_sky <= farthest
                else "Bring the mount back to its home position, then try again."
            )
            raise UnsafeMotionError(
                f"The new position would turn an axis of the mount's position by {correction:.0f} degrees. "
                f"More than {farthest:.0f} degrees is not taken over, because a wrong position would mislead "
                f"every later check. {remedy}",
                details=refusal_details(UnsafeMotionReason.SYNC_TOO_FAR, limit=farthest, value=correction),
            )
        self._require_above_floor(
            target.altitude_deg, self.limits().horizon_floor_deg, "The position to set the mount to"
        )

    def _require_not_slewing(self, device_name: str, consequence: str) -> None:
        """Refuse a command that needs a mount that is not on its way.

        A hand move would change the path that was checked, and a position
        set on a moving mount is wrong by the time it arrives.

        Parameters
        ----------
        device_name : `str`
            The mount.
        consequence : `str`
            What cannot be done, for the message.

        Raises
        ------
        UnsafeMotionError
            If the mount slews, or was told to a moment ago.
        """
        sent_at = self._sent_to(device_name).slew_sent_at
        just_sent = sent_at is not None and time.monotonic() - sent_at < _SLEW_REPORT_SECONDS
        if just_sent or self.is_slewing(device_name):
            raise UnsafeMotionError(
                f"The mount is on its way to a target, so {consequence}. Stop it first, or wait.",
                details=refusal_details(UnsafeMotionReason.CANNOT_BE_CHECKED, device=device_name),
            )

    def _check_tracking(self, write: PendingWrite) -> None:
        """Check that the mount may follow the sky from where it points.

        Parameters
        ----------
        write : `PendingWrite`
            The write.

        Raises
        ------
        UnsafeMotionError
            If it may not, or the target would reach the floor at once.
        """
        here = self._current_position(write.device_name)
        self._require_above_floor(here.altitude_deg, self.limits().floor_deg, "The telescope")
        remaining = self.seconds_until_target_sets(write.device_name)
        if remaining is not None and remaining < _SHORTEST_TRACKING_SECONDS:
            raise UnsafeMotionError(
                "The telescope would reach the lowest altitude allowed in less than a minute of tracking. "
                "Slew to a higher target.",
                details=refusal_details(
                    UnsafeMotionReason.BELOW_ALTITUDE_LIMIT,
                    limit=self.limits().floor_deg,
                    value=here.altitude_deg,
                ),
            )
        self._require_away_from_sun(write.device_name)
        self._require_before_meridian_limit(here.hour_angle_hours, self._pier_side(write.device_name))
        self._require_enclosure_open()

    def _check_unpark(self, write: PendingWrite) -> None:
        """Check an unpark; some mounts start to track right after it.

        Parameters
        ----------
        write : `PendingWrite`
            The write.

        Raises
        ------
        UnsafeMotionError
            If tracking would not be allowed where the mount is parked.
        """
        if time.monotonic() < self._sent_to(write.device_name).slew_approved_until:
            self._require_enclosure_open()
            return
        try:
            self._check_tracking(write)
        except UnsafeMotionError as refusal:
            if refusal.details["reason"] != UnsafeMotionReason.BELOW_ALTITUDE_LIMIT:
                raise
            raise UnsafeMotionError(
                f"{refusal.message} Slew to a target instead: that also unparks the mount.",
                details=refusal.details,
            ) from None

    def jog_is_rising(self, device_name: str, directions: str) -> bool:
        """Say whether a hand move surely raises the telescope at its start.

        Only east and west count. A north move raises the declination on one
        side of the pier and lowers it on the other with the EQMod drivers,
        and not with others, so its effect is not certain.

        Parameters
        ----------
        device_name : `str`
            The mount.
        directions : `str`
            The letters of the directions that move.

        Returns
        -------
        is_rising : `bool`
            `True` only for an east or west move that clearly raises it.
        """
        position = self.last_known_position(device_name)
        site = configured_observer_location(self._config)
        if position is None or site is None or not set(directions) <= {"E", "W"}:
            return False
        if self._is_on(device_name, "TELESCOPE_REVERSE_MOTION", "REVERSE_WE"):
            directions = "".join({"E": "W", "W": "E"}[letter] for letter in directions)
        change = altitude_rate_sign(position.hour_angle_hours, position.dec_deg, site["latitude"], directions)
        return change > 0.1

    def seconds_to_floor(self, altitude_deg: float, axes: int) -> float:
        """Return how long a hand move may run before it could be too low.

        Parameters
        ----------
        altitude_deg : `float`
            The altitude now.
        axes : `int`
            How many axes turn.

        Returns
        -------
        seconds : `float`
            Time to the floor at the fastest speed, less the time a stop
            takes. Negative when it is already too late.
        """
        speed = float(resolve_parameter(FASTEST_AXIS_DEG_PER_SECOND).value) * axes**0.5
        return (altitude_deg - self.limits().floor_deg) / speed - float(
            resolve_parameter(STOP_DELAY_SECONDS).value
        )

    def _check_jog(self, write: PendingWrite) -> None:
        """Check the start of a hand move, which has no known end.

        Parameters
        ----------
        write : `PendingWrite`
            The write.

        Raises
        ------
        UnsafeMotionError
            If the mount is so low that the move could pass the floor before
            it can be stopped, unless the move raises the telescope. The same
            holds near the Sun without a confirmed solar filter, unless the
            move leads away from it.
        """
        here = self._current_position(write.device_name)
        self._require_not_slewing(write.device_name, "it cannot be moved by hand")
        self._require_before_meridian_limit(here.hour_angle_hours, self._pier_side(write.device_name))
        self._require_enclosure_open()
        directions = "".join(name.removeprefix("MOTION_")[:1] for name in write.turned_on())
        distance = self.degrees_from_sun_zone(write.device_name)
        if (
            distance is not None
            and self.seconds_to_sun(distance, axes=2) < SHORTEST_JOG_SECONDS
            and not self._jog_leaves_sun(write.device_name, directions)
            and not self.solar_filter_is_confirmed(write.device_name)
        ):
            zone = float(resolve_parameter(SUN_ZONE_DEG).value)
            self._refuse_near_sun("The telescope is close to the Sun.", distance + zone)
        # Two axes: a second one may already be turning, or follow at once.
        if self.seconds_to_floor(here.altitude_deg, axes=2) >= SHORTEST_JOG_SECONDS:
            return
        if directions and self.jog_is_rising(write.device_name, directions):
            return
        floor = self.limits().floor_deg
        raise UnsafeMotionError(
            f"The telescope points {here.altitude_deg:.1f} degrees above the horizon, too low to move it "
            f"this way by hand: it could pass the limit of {floor:.1f} degrees before it stops. "
            "Slew to a higher target, or move it east or west, whichever leads up.",
            details=refusal_details(
                UnsafeMotionReason.BELOW_ALTITUDE_LIMIT, limit=floor, value=here.altitude_deg
            ),
        )

    def slew_floor(self, device_name: str) -> float:
        """Return the altitude at which a slew under way has to be stopped.

        The path of the slew was worked out before it started. A telescope
        that gets much lower than that is not on this path, so it is stopped
        well above the horizon: a fast mount falls several degrees between
        two of its reports.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        altitude_deg : `float`
            The lowest altitude, up to `_OFF_PATH_MARGIN_DEG` above the
            horizon limit when the path should have stayed high.
        """
        horizon_floor = self.limits().horizon_floor_deg
        expected = self._sent_to(device_name).expected_lowest_deg
        spare = max(0.0, expected - horizon_floor) if expected is not None else 0.0
        return horizon_floor + min(_OFF_PATH_MARGIN_DEG, spare / 2.0)

    def _check_guide_pulse(self, write: PendingWrite) -> None:
        """Check a guide pulse: a small move of known length.

        Parameters
        ----------
        write : `PendingWrite`
            The write, with the pulse lengths in milliseconds.
        """
        # A camera's guide port moves the mount too, so ask about the mount.
        mount = self.mount_name() or write.device_name
        here = self._current_position(mount)
        longest_ms = max(abs(float(value)) for value in write.values.values())
        # Guiding runs at up to the sidereal rate, on top of the sky's turn.
        largest_drop = 2.0 * _SIDEREAL_DEG_PER_SECOND * longest_ms / 1000.0
        self._require_above_floor(
            here.altitude_deg - largest_drop, self.limits().horizon_floor_deg, "The end of this guide pulse"
        )

    def _check_park(self, write: PendingWrite) -> None:
        """Refuse a park unless its end is known to be above the horizon.

        Parking moves the mount. The user decided on 2026-12-22 that a park
        position the app cannot check is refused, although the mount may then
        never be parked from the app. The client stops the mount instead.

        Parameters
        ----------
        write : `PendingWrite`
            The write.

        Raises
        ------
        UnsafeMotionError
            If the park position is below the horizon or cannot be checked.
        """
        lowest, highest = self._park_altitude_range(write.device_name)
        # A telescope parked level sits at 0; allow for rounding.
        if highest < -0.1:
            raise UnsafeMotionError(
                f"The mount's park position is {abs(highest):.1f} degrees below the horizon, so it was not "
                "parked. It was told to stop where it is. Set a park position above the horizon.",
                details=refusal_details(UnsafeMotionReason.PARK_BELOW_HORIZON, limit=0.0, value=highest),
            )
        if not lowest >= -0.1:
            raise UnsafeMotionError(
                "The app cannot tell whether the park position is above the horizon, because the mount is "
                "moving, or its clock or location differs from the computer's. It was told to stop. Set the "
                "time and the location on the mount, then try again.",
                details=refusal_details(UnsafeMotionReason.CANNOT_BE_CHECKED, limit=0.0, value=lowest),
            )

    def _refuse_unreadable_park(self, cause: str, remedy: str) -> NoReturn:
        """Refuse a park because its end cannot be worked out.

        Parameters
        ----------
        cause : `str`
            Why not, as a clause that follows "because".
        remedy : `str`
            What the user can do, as a sentence.

        Raises
        ------
        UnsafeMotionError
            Always.
        """
        raise UnsafeMotionError(
            f"The mount was not parked, because {cause}, so it could end below the horizon. "
            f"It was told to stop where it is. {remedy}",
            details=refusal_details(UnsafeMotionReason.CANNOT_BE_CHECKED, property="TELESCOPE_PARK_POSITION"),
        )

    def _park_altitude_range(self, device_name: str) -> tuple[float, float]:
        """Return the altitude of the mount's park position.

        INDI drivers give the park position in one of several units under
        similar names. The largest value a driver declares tells an angle from
        a count of motor steps.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        lowest_deg, highest_deg : `tuple` [`float`, `float`]
            The altitude in degrees. The two are the same unless the position
            is worked out from motor steps while it is not clear.

        Notes
        -----
        Raises `UnsafeMotionError` when it cannot be worked out.
        """
        by_hand = (
            "Park it with its own hand control or in Ekos, or slew to a target high in the sky and turn "
            "tracking off."
        )
        reading = self.readings.get(device_name, "TELESCOPE_PARK_POSITION")
        if reading is None:
            self._refuse_unreadable_park("it does not say where its park position is", by_hand)
        altitude = reading.values.get("PARK_ALT")
        if isinstance(altitude, float) and self._is_angle(reading, "PARK_ALT", 90.0):
            return altitude, altitude
        site = configured_observer_location(self._config)
        if site is None:
            self._refuse_unreadable_park(
                "the observatory's location is not set",
                "Enter the latitude and longitude in the settings, then try again.",
            )
        hour_angle, dec_deg = reading.values.get("PARK_HA"), reading.values.get("PARK_DEC")
        if (
            isinstance(hour_angle, float)
            and isinstance(dec_deg, float)
            and self._is_angle(reading, "PARK_HA", 24.0)
            and self._is_angle(reading, "PARK_DEC", 90.0)
        ):
            altitude = altitude_at(hour_angle, dec_deg, site["latitude"])
            return altitude, altitude
        from_steps = self._park_altitude_from_steps(device_name, reading, site)
        if from_steps is None or from_steps[0] < -0.1 <= from_steps[1]:
            # Not known, or not clear, from where the mount points now.
            from_home = self._park_altitude_from_home(device_name, reading, site)
            from_steps = from_home or from_steps
        if from_steps is None:
            self._refuse_unreadable_park(
                "it gives its park position in a form the app cannot turn into a height above the horizon",
                by_hand,
            )
        return from_steps

    @staticmethod
    def _is_angle(reading: PropertyReading, element: str, largest: float) -> bool:
        """Say whether a park value is an angle, not a count of steps.

        Parameters
        ----------
        reading : `PropertyReading`
            The park position.
        element : `str`
            The element.
        largest : `float`
            The largest value an angle of this kind can take.

        Returns
        -------
        is_angle : `bool`
            `False` when the driver declares a larger range, or none.
        """
        declared = reading.maximums.get(element)
        value = reading.values.get(element)
        return (
            declared is not None
            and 0.0 < declared <= largest
            and isinstance(value, float)
            and abs(value) <= largest
        )

    def _park_altitude_from_steps(
        self, device_name: str, park: PropertyReading, site: dict[str, float]
    ) -> tuple[float, float] | None:
        """Work out the park altitude of a mount that counts motor steps.

        The EQMod drivers (Sky-Watcher mounts, the Star Adventurer GTi among
        them) give the park position as two step counts. They also report the
        step counts now and the steps in a full turn. The difference is the
        angle each axis has left to turn, and the mount reports where it
        points now. So the end follows without knowing where the driver
        counts from. In ``eqmodbase.cpp`` more steps turn the hour axis west
        and raise the declination axis in the northern hemisphere, and the
        reverse in the southern.

        Parameters
        ----------
        device_name : `str`
            The mount.
        park : `PropertyReading`
            The park position.
        site : `dict` [`str`, `float`]
            The observatory.

        Returns
        -------
        lowest_deg, highest_deg : `tuple` [`float`, `float`] or `None`
            `None` when something needed is not reported.
        """
        current = self.readings.get(device_name, "CURRENTSTEPPERS")
        full_turn = self.readings.get(device_name, "STEPPERS")
        coordinates = self.readings.get(device_name, "EQUATORIAL_EOD_COORD")
        if current is None or full_turn is None or coordinates is None:
            return None
        numbers = (
            park.values.get("PARK_RA"),
            park.values.get("PARK_DEC"),
            current.values.get("RAStepsCurrent"),
            current.values.get("DEStepsCurrent"),
            full_turn.values.get("RASteps360"),
            full_turn.values.get("DESteps360"),
        )
        if not all(isinstance(number, float) for number in numbers):
            return None
        if not self.motor_counts_are_real(device_name):
            return None
        park_hour, park_dec, now_hour, now_dec, turn_hour, turn_dec = (float(number) for number in numbers)
        # An angle here would be a right ascension, which says nothing about
        # the horizon: it depends on when the mount parks.
        in_steps = all(park.maximums.get(name, 0.0) > 360.0 for name in ("PARK_RA", "PARK_DEC"))
        is_north = self._is_on(device_name, "HEMISPHERE", "NORTH")
        if (
            not in_steps
            or turn_hour <= 0.0
            or turn_dec <= 0.0
            or is_north is None
            or is_north != (site["latitude"] >= 0.0)
        ):
            return None
        here = self.last_known_position(device_name, at=current.observed_at)
        if here is None:
            return None
        direction = 1.0 if is_north else -1.0
        hour_turn = direction * (park_hour - now_hour) / turn_hour * 360.0
        dec_turn = direction * (park_dec - now_dec) / turn_dec * 360.0
        try:
            sides = {self._pier_side(device_name)}
        except UnsafeMotionError:
            sides = {"EAST", "WEST"}
        if abs(here.dec_deg) > 90.0 - float(resolve_parameter(FARTHEST_SYNC_DEG).value):
            # Near the pole a correction by sync can put the reported position
            # on the other side of it than the axes are.
            sides = {"EAST", "WEST"}
        # The hour angle comes from the mount's right ascension, so it is only
        # known when the mount and the app agree about the time and the site.
        # Otherwise the end is worked out for every hour angle. At the home
        # position on the pole they all give the same height.
        hour_angles = [here.hour_angle_hours]
        latitudes = [site["latitude"]]
        if not self._agrees_on_time_and_site(device_name):
            hour_angles = [step * 0.25 for step in range(96)]
            reported = self.readings.get(device_name, "GEOGRAPHIC_COORD")
            latitude = reported.values.get("LAT") if reported is not None else None
            if isinstance(latitude, float) and -90.0 <= latitude <= 90.0:
                latitudes.append(latitude)
        altitudes = [
            altitude_after_axis_turn((hour_angle, here.dec_deg, side), hour_turn, dec_turn, latitude)
            for side in sides
            for hour_angle in hour_angles
            for latitude in latitudes
        ]
        doubt = 0.0
        if self.is_slewing(device_name):
            # The two reports may come from two moments of a fast move.
            doubt = float(resolve_parameter(FASTEST_AXIS_DEG_PER_SECOND).value) * abs(
                coordinates.monotonic - current.monotonic
            )
        return min(altitudes) - doubt, max(altitudes) + doubt

    def _park_altitude_from_home(
        self, device_name: str, park: PropertyReading, site: dict[str, float]
    ) -> tuple[float, float] | None:
        """Work out the park altitude without the mount's present position.

        An EQMod driver counts its steps from its home position, so the park
        counts give a direction by themselves. That direction is wrong by as
        much as the mount was off its home mark when it was switched on. A
        sync may correct no more than `FARTHEST_SYNC_DEG`, so this much is
        allowed for here.

        Parameters
        ----------
        device_name : `str`
            The mount.
        park : `PropertyReading`
            The park position.
        site : `dict` [`str`, `float`]
            The observatory.

        Returns
        -------
        range_deg : `tuple` [`float`, `float`] or `None`
            The lowest and highest altitude it may have, or `None` for a
            mount that does not count this way.
        """
        turns = self.readings.get(device_name, "STEPPERS")
        is_north = self._is_on(device_name, "HEMISPHERE", "NORTH")
        names = ("PARK_RA", "PARK_DEC")
        if (
            turns is None
            or is_north is None
            or is_north != (site["latitude"] >= 0.0)
            or any(park.maximums.get(name) != LARGEST_STEP_COUNT for name in names)
        ):
            return None
        numbers = (
            *(park.values.get(name) for name in names),
            turns.values.get("RASteps360"),
            turns.values.get("DESteps360"),
        )
        if not all(isinstance(number, float) and number > 0.0 for number in numbers):
            return None
        hour_angle, dec_deg = direction_from_steps(*numbers, is_north=is_north)
        altitude = altitude_at(hour_angle, dec_deg, site["latitude"])
        doubt = float(resolve_parameter(FARTHEST_SYNC_DEG).value)
        return altitude - doubt, altitude + doubt

    def _agrees_on_time_and_site(self, device_name: str) -> bool:
        """Say whether the mount's clock and site fit the app's.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        agrees : `bool`
            `True` also for a mount that reports neither.
        """
        try:
            self._site(device_name)
            self._require_mount_clock(device_name)
        except UnsafeMotionError:
            return False
        return True

    def _require_enclosure_open(self) -> None:
        """Refuse motion under a roof or dome that is not open.

        An observatory with no such device passes.

        Raises
        ------
        UnsafeMotionError
            If a device reports a shutter that is not fully open.
        """
        for device_name in self.readings.device_names():
            reading = self.readings.get(device_name, "DOME_SHUTTER")
            if reading is None:
                continue
            is_open = (
                reading.values.get("SHUTTER_OPEN") is True
                and reading.values.get("SHUTTER_CLOSE") is not True
                and reading.state not in (PyIndi.IPS_BUSY, PyIndi.IPS_ALERT)
            )
            if not is_open:
                raise UnsafeMotionError(
                    "The roof or dome is not open, so the app will not move the mount. "
                    "Open it, wait until it has stopped, then try again.",
                    details=refusal_details(UnsafeMotionReason.ENCLOSURE_CLOSED, device=device_name),
                )

    def _check_enclosure_close(self, write: PendingWrite) -> None:
        """Refuse to close the roof or dome on a mount that is not parked.

        A mount that says parked while its motors stand elsewhere is not.

        Parameters
        ----------
        write : `PendingWrite`
            The write.

        Raises
        ------
        UnsafeMotionError
            If no mount reports that it is parked, or it stands elsewhere.
        """
        mount = self.mount_name()
        if mount is None or not self.is_parked(mount) or self.stands_at_park(mount) is False:
            raise UnsafeMotionError(
                "The mount is not parked, so closing the roof or dome could hit the telescope. "
                "Park the mount first.",
                details=refusal_details(UnsafeMotionReason.MOUNT_NOT_PARKED, property=write.property_name),
            )

    def _check_site_write(self, write: PendingWrite) -> None:
        """Allow a site only when it brings the mount to the configured one.

        Parameters
        ----------
        write : `PendingWrite`
            The write. An element that keeps the value the mount already
            reports is not compared, so a wrong site can be corrected one
            element at a time.
        """
        reported = self.readings.get(write.device_name, "GEOGRAPHIC_COORD")
        old = reported.values if reported is not None else {}
        changed = {name: value for name, value in write.values.items() if old.get(name) != value}
        self._require_same_site(self._site(None), changed)

    def _check_time_write(self, write: PendingWrite) -> None:
        """Allow a time only when it agrees with the computer's clock.

        Parameters
        ----------
        write : `PendingWrite`
            The write.

        Raises
        ------
        UnsafeMotionError
            If the time cannot be read or differs too much.
        """
        self._note_computer_clock()
        written = _parse_utc(write.values.get("UTC"))
        difference = (
            abs((written - datetime.now(UTC)).total_seconds()) if written is not None else float("inf")
        )
        if difference > CLOCK_TOLERANCE_SECONDS:
            raise UnsafeMotionError(
                "The time to set on the mount does not match the computer's clock, so it was not sent.",
                details=refusal_details(
                    UnsafeMotionReason.TIME_UNKNOWN,
                    limit=CLOCK_TOLERANCE_SECONDS,
                    value=difference if written is not None else None,
                ),
            )

    def _refuse_uncheckable(self, write: PendingWrite) -> None:
        """Refuse a write whose effect the app cannot work out.

        Parameters
        ----------
        write : `PendingWrite`
            The write.

        Raises
        ------
        UnsafeMotionError
            Always.
        """
        raise UnsafeMotionError(
            f"The app cannot check whether changing {write.property_name} on {write.device_name} is safe for "
            "the telescope, so it was not sent.",
            details=refusal_details(
                UnsafeMotionReason.CANNOT_BE_CHECKED, property=write.property_name, device=write.device_name
            ),
        )

    def seconds_until_target_sets(self, device_name: str) -> float | None:
        """Return how long the mount can follow the sky before the floor.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        seconds : `float` or `None`
            0 when it is below now, `None` when it never gets there or the
            position is not known.
        """
        position = self.last_known_position(device_name)
        site = configured_observer_location(self._config)
        if position is None or site is None:
            return None
        hours = hours_until_below_altitude(
            position.hour_angle_hours, position.dec_deg, site["latitude"], self.limits().floor_deg
        )
        return None if hours is None else hours * 3600.0
