"""Purpose: A made-up mount for the motion gate's tests.

Description: Fills `PropertyReadings` with the reports of a mount that
stands at a chosen hour angle and declination, so the gate and the watch can
be tested with no INDI server.
"""

import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from astropy.time import Time

from astrometricslib import AppConfiguration
from wayfindinglib.astronomy.coordinate_transforms import earth_location, local_sidereal_time_hours
from wayfindinglib.drivers.indi.motion_gate import MotionGate
from wayfindinglib.drivers.indi.mount_writes import PendingWrite
from wayfindinglib.drivers.indi.property_readings import PropertyReading, PropertyReadings
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi

MOUNT = "Test Mount"
DOME = "Test Dome"
LATITUDE, LONGITUDE = 45.68, -111.04
SITE_SETTINGS = {
    "Observatory.Location": {"latitude": str(LATITUDE), "longitude": str(LONGITUDE), "elevation": "1500"}
}
HA_DEC_LIMITS = {"PARK_HA": 12.0, "PARK_DEC": 90.0}
"""The largest hour angle and declination an INDI driver declares."""

STEP_LIMITS = {"PARK_RA": 16777215.0, "PARK_DEC": 16777215.0}
"""The largest values an INDI driver declares for counts of motor steps."""


def right_ascension(hour_angle_hours: float) -> float:
    """Return the right ascension that is at an hour angle now.

    Parameters
    ----------
    hour_angle_hours : `float`
        The hour angle.

    Returns
    -------
    ra_hours : `float`
        Right ascension of the date, in hours.
    """
    location = earth_location(LATITUDE, LONGITUDE, 1500.0)
    return (local_sidereal_time_hours(location, Time.now()) - hour_angle_hours) % 24.0


class MadeUpMount:
    """Writes the reports of one mount into a gate's readings."""

    def __init__(self, config: AppConfiguration) -> None:
        """Start with a mount that tracks high in the east.

        Parameters
        ----------
        config : `AppConfiguration`
            The settings the gate reads.
        """
        self.readings = PropertyReadings()
        self.gate = MotionGate(config, self.readings)
        self.report("GEOGRAPHIC_COORD", {"LAT": LATITUDE, "LONG": LONGITUDE % 360.0, "ELEV": 1500.0})
        self.report("TELESCOPE_PARK", {"PARK": False, "UNPARK": True})
        self.report("TELESCOPE_PARK_POSITION", {"PARK_HA": -3.0, "PARK_DEC": 40.0}, maximums=HA_DEC_LIMITS)
        self.track(True)
        self.pier("WEST")
        self.point(-3.0, 40.0)

    def report(
        self,
        property_name: str,
        values: dict[str, float | bool | str],
        *,
        state: int | None = None,
        device: str = MOUNT,
        age_seconds: float = 0.0,
        maximums: dict[str, float] | None = None,
    ) -> None:
        """Store one report.

        Parameters
        ----------
        property_name : `str`
            The property.
        values : `dict`
            Its elements.
        state : `int`, optional
            The INDI state. "Ok" when omitted.
        device : `str`, optional
            The device.
        age_seconds : `float`, optional
            How long ago it came.
        maximums : `dict` [`str`, `float`], optional
            The largest value the driver declares for each number.
        """
        self.readings.store(
            device,
            property_name,
            PropertyReading(
                values,
                PyIndi.IPS_OK if state is None else state,
                time.monotonic() - age_seconds,
                datetime.now(UTC) - timedelta(seconds=age_seconds),
                maximums=maximums or {},
            ),
        )

    def pass_time(self, seconds: float) -> None:
        """Make everything the mount said older, as if time had passed.

        Parameters
        ----------
        seconds : `float`
            How much older.
        """
        span = timedelta(seconds=seconds)
        for properties in self.readings._readings.values():
            for name, reading in properties.items():
                properties[name] = replace(
                    reading,
                    monotonic=reading.monotonic - seconds,
                    observed_at=reading.observed_at - span,
                    changed_at=reading.changed_at - span,
                )
        for device_name in self.readings._last_message:
            self.readings._last_message[device_name] -= seconds

    def point(
        self,
        hour_angle_hours: float,
        dec_deg: float,
        *,
        slewing: bool = False,
        age_seconds: float = 0.0,
    ) -> None:
        """Report a position.

        Parameters
        ----------
        hour_angle_hours, dec_deg : `float`
            Where the mount points.
        slewing : `bool`, optional
            Whether it is on its way.
        age_seconds : `float`, optional
            How long ago it said so.
        """
        self.report(
            "EQUATORIAL_EOD_COORD",
            {"RA": right_ascension(hour_angle_hours), "DEC": dec_deg},
            state=PyIndi.IPS_BUSY if slewing else PyIndi.IPS_OK,
            age_seconds=age_seconds,
        )

    def track(self, on: bool) -> None:
        """Report whether the mount tracks.

        Parameters
        ----------
        on : `bool`
            `True` when it does.
        """
        self.report("TELESCOPE_TRACK_STATE", {"TRACK_ON": on, "TRACK_OFF": not on})

    def pier(self, side: str) -> None:
        """Report the side of the pier.

        Parameters
        ----------
        side : `str`
            ``"EAST"``, ``"WEST"``, or anything else for neither.
        """
        self.report("TELESCOPE_PIER_SIDE", {"PIER_EAST": side == "EAST", "PIER_WEST": side == "WEST"})


def slew(hour_angle_hours: float, dec_deg: float) -> PendingWrite:
    """Return the write that slews to an hour angle and declination.

    Returns
    -------
    write : `PendingWrite`
        The coordinates.
    """
    values = {"RA": right_ascension(hour_angle_hours), "DEC": dec_deg}
    return PendingWrite(MOUNT, "EQUATORIAL_EOD_COORD", values)


def switch(property_name: str, element: str | None, *others: str, device: str = MOUNT) -> PendingWrite:
    """Return a switch write with one element on.

    Parameters
    ----------
    property_name : `str`
        The property.
    element : `str` or `None`
        The element that is on, `None` for none.
    *others : `str`
        The elements that are off.
    device : `str`, optional
        The device.

    Returns
    -------
    write : `PendingWrite`
        The write.
    """
    values: dict[str, float | bool | str] = dict.fromkeys(others, False)
    if element is not None:
        values[element] = True
    return PendingWrite(device, property_name, values)


TRACKING_ON = switch("TELESCOPE_TRACK_STATE", "TRACK_ON", "TRACK_OFF")
TRACKING_OFF = switch("TELESCOPE_TRACK_STATE", "TRACK_OFF", "TRACK_ON")
PARK = switch("TELESCOPE_PARK", "PARK", "UNPARK")
UNPARK = switch("TELESCOPE_PARK", "UNPARK", "PARK")
SYNC_MODE = switch("ON_COORD_SET", "SYNC", "TRACK", "SLEW")
JOG_NORTH = switch("TELESCOPE_MOTION_NS", "MOTION_NORTH", "MOTION_SOUTH")
JOG_SOUTH = switch("TELESCOPE_MOTION_NS", "MOTION_SOUTH", "MOTION_NORTH")
JOG_WEST = switch("TELESCOPE_MOTION_WE", "MOTION_WEST", "MOTION_EAST")
JOG_EAST = switch("TELESCOPE_MOTION_WE", "MOTION_EAST", "MOTION_WEST")
JOG_STOP_NS = switch("TELESCOPE_MOTION_NS", None, "MOTION_NORTH", "MOTION_SOUTH")
JOG_STOP_WE = switch("TELESCOPE_MOTION_WE", None, "MOTION_WEST", "MOTION_EAST")
ABORT = switch("TELESCOPE_ABORT_MOTION", "ABORT")
GUIDE_PULSE = PendingWrite(MOUNT, "TELESCOPE_TIMED_GUIDE_NS", {"TIMED_GUIDE_N": 500.0, "TIMED_GUIDE_S": 0.0})
STOPS = (TRACKING_OFF, JOG_STOP_NS, JOG_STOP_WE, ABORT, switch("CCD_ABORT_EXPOSURE", "ABORT"))
MOTIONS = {
    "slew": lambda: slew(-3.0, 40.0),
    "tracking on": lambda: TRACKING_ON,
    "unpark": lambda: UNPARK,
    "hand move": lambda: JOG_NORTH,
    "guide pulse": lambda: GUIDE_PULSE,
}
