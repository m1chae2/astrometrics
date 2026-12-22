"""Mount controller for INDI devices.

Turns a slew, sync, park, tracking change or hand move into INDI property
writes. Whether a write may go out is decided by the client that sends it
(see `motion_gate`), which raises `UnsafeMotionError` for one that is not
known to be safe. A slew and a sync take several writes, so they ask first
and send nothing when the answer is no.
"""

import time
from typing import TYPE_CHECKING

from astrometricslib.exceptions import HardwareError
from wayfindinglib.drivers.request_time import asked_at

from .mount_writes import StoppedBeforeSendError
from .property_readings import PropertyReading, read_elements
from .property_wait import wait_for_report
from .pyindi_compatibility import PyIndi

if TYPE_CHECKING:
    from wayfindinglib.drivers.indi_interface import IndiInterface

_ANSWER_SECONDS = 2.0
"""How long a mount gets to answer a command it acts on at once."""

_SLEW_ANSWER_SECONDS = 4.0
"""How long a mount gets to say that it slews. INDI drivers answer as soon as
the motors have their orders, however slowly the mount then turns."""

_EARLIEST_ANSWER_SECONDS = 0.3
"""Wait at least this long for a refusal of a sync. A report that comes sooner
may have been on its way before the sync."""

_AGREEMENT_DEG = 1.0
"""How close the reported position has to be to the one that was sent."""

_DIRECTION_LETTERS = {"NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W"}
"""The words for the directions, to the letters the hand move uses."""


def _points_at(reading: PropertyReading, ra_hours: float, dec_deg: float) -> bool:
    """Say whether a report shows the mount at a position.

    Parameters
    ----------
    reading : `PropertyReading`
        The mount's coordinates.
    ra_hours, dec_deg : `float`
        The position.

    Returns
    -------
    is_there : `bool`
        `True` within `_AGREEMENT_DEG` on both axes.
    """
    ra_error = (float(reading.values.get("RA", 0.0)) - ra_hours + 12.0) % 24.0 - 12.0
    dec_error = float(reading.values.get("DEC", 0.0)) - dec_deg
    return abs(ra_error) * 15.0 < _AGREEMENT_DEG and abs(dec_error) < _AGREEMENT_DEG


class MountController:
    """Manages telescope mount operations via INDI."""

    def __init__(self, client: IndiInterface) -> None:
        self.client = client
        self.config = client.config

    def slew(self, telescope: PyIndi.BaseDevice, ra: float, dec: float, asked: int | None = None) -> bool:
        """Slews the telescope to the specified coordinates.

        Parameters
        ----------
        telescope
            INDI device handle for the mount.
        ra : float
            Target right ascension, in hours.
        dec : float
            Target declination, in degrees.
        asked : `int`, optional
            When it was asked for. A later stop ends it. Now when omitted.

        Returns
        -------
        bool
            True if the slew command was sent, False if there is no mount
            or it takes no equatorial coordinates.

        Raises
        ------
        HardwareError
            If the mount does not unpark, refuses the slew, or does not
            confirm it.
        """
        if not telescope or not telescope.getNumber("EQUATORIAL_EOD_COORD"):
            return False
        name = telescope.getDeviceName()
        asked = asked or asked_at()

        # Ask before anything is sent, so a refused slew leaves the mount
        # parked. The coordinates are checked again when they go out.
        self.client.motion_gate.check_slew(name, ra, dec)

        has_park = telescope.getSwitch("TELESCOPE_PARK") or telescope.getSwitch("PARK")
        if has_park and not self.unpark(telescope, asked=asked):
            raise HardwareError("The mount did not say that it is unparked, so the slew was not sent.")
        self._set_coord_mode(telescope, "TRACK")

        sent_at = time.monotonic()
        self.client.send_values(name, "EQUATORIAL_EOD_COORD", {"RA": ra, "DEC": dec}, asked)

        def was_aborted() -> bool:
            """Say whether the mount was stopped since the slew began.

            Returns
            -------
            is_aborted : `bool`
                `True` after an abort.
            """
            return self.client.stop_times.abort > asked

        def shows_the_slew(reading: PropertyReading) -> bool:
            """Say whether a report shows that the mount took the slew.

            Returns
            -------
            is_taken : `bool`
                `True` for a mount on its way, and for one that is there
                already: a very short slew can end before its first report.
                Also after an abort, because then nothing is left to confirm.
            """
            return reading.state == PyIndi.IPS_BUSY or _points_at(reading, ra, dec) or was_aborted()

        is_confirmed = wait_for_report(
            self.client.motion_gate.readings,
            name,
            "EQUATORIAL_EOD_COORD",
            sent_at,
            shows_the_slew,
            _SLEW_ANSWER_SECONDS,
        )
        if not is_confirmed and not was_aborted():
            raise HardwareError(
                "The mount did not confirm the slew. It may move all the same: look at it, and stop it if "
                "needed, before you send another command."
            )
        return True

    def park(self, telescope: PyIndi.BaseDevice, timeout: float = 5.0, asked: int | None = None) -> bool:
        """Parks the telescope, waiting for the driver to confirm the change.

        Parameters
        ----------
        telescope
            INDI device handle for the mount.
        timeout : float
            Maximum number of seconds to wait for the driver to confirm
            the park switch state.
        asked : `int`, optional
            When it was asked for. A later stop ends it. Now when omitted.

        Returns
        -------
        bool
            True if the park command was sent and confirmed, False
            otherwise.
        """
        if not telescope:
            return False
        park_switch = telescope.getSwitch("TELESCOPE_PARK") or telescope.getSwitch("PARK")
        if not park_switch:
            return False
        name = telescope.getDeviceName()
        reading = self.client.motion_gate.readings.get(name, park_switch.getName())
        if reading is not None and reading.state == PyIndi.IPS_BUSY and reading.values.get("PARK") is True:
            # INDI takes a second park during a park as "abort it".
            return True
        return self._switch_and_confirm(name, park_switch, "PARK", timeout, asked)

    def unpark(self, telescope: PyIndi.BaseDevice, timeout: float = 5.0, asked: int | None = None) -> bool:
        """Unparks the telescope, waiting for the driver to confirm the change.

        Parameters
        ----------
        telescope
            INDI device handle for the mount.
        timeout : float
            Maximum number of seconds to wait for the driver to confirm
            the unpark switch state.
        asked : `int`, optional
            When it was asked for. A later stop ends it. Now when omitted.

        Returns
        -------
        bool
            True if already unparked or the unpark command was confirmed,
            False otherwise.
        """
        if not telescope:
            return False
        park_switch = telescope.getSwitch("TELESCOPE_PARK") or telescope.getSwitch("PARK")
        if not park_switch:
            return False
        states = read_elements(park_switch)
        if not states.get("PARK"):
            return True
        if "UNPARK" not in states:
            return False
        return self._switch_and_confirm(telescope.getDeviceName(), park_switch, "UNPARK", timeout, asked)

    def _switch_and_confirm(
        self,
        device_name: str,
        switch: PyIndi.PropertySwitch,
        element: str,
        timeout: float,
        asked: int | None = None,
    ) -> bool:
        """Turn one element of a switch on and wait for the mount's answer.

        Parameters
        ----------
        device_name : `str`
            The mount.
        switch : `PyIndi.PropertySwitch`
            The switch, for its name and elements.
        element : `str`
            The element to turn on. The others go off.
        timeout : `float`
            The longest wait, in seconds.
        asked : `int`, optional
            When it was asked for. A later stop ends it. Now when omitted.

        Returns
        -------
        is_confirmed : `bool`
            `True` when the mount reported it after the command. Raises
            `HardwareError` when it refused.
        """
        sent_at = time.monotonic()
        self.client.send_values(
            device_name,
            switch.getName(),
            {name: name == element for name in read_elements(switch)},
            asked,
        )
        return wait_for_report(
            self.client.motion_gate.readings,
            device_name,
            switch.getName(),
            sent_at,
            lambda reading: reading.values.get(element) is True,
            timeout,
        )

    def set_tracking(
        self,
        telescope: PyIndi.BaseDevice,
        enabled: bool,
        timeout: float = 5.0,
        asked: int | None = None,
    ) -> bool:
        """Set the tracking state and confirm the change with the driver.

        Parameters
        ----------
        telescope
            INDI device handle for the mount.
        enabled : bool
            True to enable tracking, False to disable it.
        timeout : float
            Maximum number of seconds to wait for the driver to confirm
            the tracking state.
        asked : `int`, optional
            When it was asked for. A later stop ends it. Now when omitted.

        Returns
        -------
        bool
            True if the tracking state was set and confirmed, False
            otherwise.
        """
        if not telescope:
            return False
        track_switch = telescope.getSwitch("TELESCOPE_TRACK_STATE")
        if not track_switch:
            return False

        track_on_idx = -1
        track_off_idx = -1
        for i in range(len(track_switch)):
            name = track_switch[i].getName().upper()
            if name == "TRACK_ON" or name == "ON":
                track_on_idx = i
            elif name == "TRACK_OFF" or name == "OFF" or name == "IDLE":
                track_off_idx = i

        # Fallback if exact match failed
        if track_on_idx == -1 or track_off_idx == -1:
            for i in range(len(track_switch)):
                name = track_switch[i].getName().upper()
                if "ON" in name and track_on_idx == -1:
                    track_on_idx = i
                elif ("OFF" in name or "IDLE" in name) and track_off_idx == -1:
                    track_off_idx = i

        if track_on_idx == -1 or track_off_idx == -1:
            return False

        wanted = track_switch[track_on_idx if enabled else track_off_idx].getName()
        return self._switch_and_confirm(telescope.getDeviceName(), track_switch, wanted, timeout, asked)

    def set_slew_rate(self, telescope: PyIndi.BaseDevice, rate_index: int, timeout: float = 5.0) -> bool:
        """Set the manual-slew rate by indexed switch element.

        Verified gap fix: the real `IndiInterface` had no `set_slew_rate`
        implementation at all (only the simulator did), so this call
        would `AttributeError` against real hardware.

        Parameters
        ----------
        telescope
            INDI device handle for the mount.
        rate_index : int
            Index into the `TELESCOPE_SLEW_RATE` switch vector (e.g.
            0 for the slowest configured rate).
        timeout : float
            Maximum number of seconds to wait for the driver to confirm
            the rate change.

        Returns
        -------
        bool
            True if the slew rate was set and confirmed, False
            otherwise.
        """
        if not telescope:
            return False
        rate_switch = telescope.getSwitch("TELESCOPE_SLEW_RATE")
        if not rate_switch or not (0 <= rate_index < len(rate_switch)):
            return False

        wanted = rate_switch[rate_index].getName()
        return self._switch_and_confirm(telescope.getDeviceName(), rate_switch, wanted, timeout)

    def sync_coordinates(self, telescope: PyIndi.BaseDevice, ra: float, dec: float) -> bool:
        """Tell the mount that it points at the specified coordinates.

        This is a correction, not a movement. Uses ON_COORD_SET = SYNC.
        Some drivers refuse it, for example while the mount does not track,
        so the mount's next report has to show the new position.

        Parameters
        ----------
        telescope
            INDI device handle for the mount.
        ra : float
            Right ascension, in hours, to sync to.
        dec : float
            Declination, in degrees, to sync to.

        Returns
        -------
        bool
            True if the mount took the position over, False if it cannot
            sync or did not answer.
        """
        if not telescope or not telescope.getNumber("EQUATORIAL_EOD_COORD"):
            return False
        name = telescope.getDeviceName()

        # Ask first, so a refused sync does not leave the mount in sync mode.
        self.client.motion_gate.check_sync(name, ra, dec)
        if not self._set_coord_mode(telescope, "SYNC"):
            return False
        sent_at = time.monotonic()
        self.client.send_values(name, "EQUATORIAL_EOD_COORD", {"RA": ra, "DEC": dec})

        def shows_the_position(reading: PropertyReading) -> bool:
            """Say whether a report shows the new position.

            Returns
            -------
            is_there : `bool`
                `False` for the first moments, in which a refusal may still
                come after a report that was already on its way.
            """
            return time.monotonic() - sent_at >= _EARLIEST_ANSWER_SECONDS and _points_at(reading, ra, dec)

        return wait_for_report(
            self.client.motion_gate.readings,
            name,
            "EQUATORIAL_EOD_COORD",
            sent_at,
            shows_the_position,
            _ANSWER_SECONDS + 2.0,
        )

    def move(
        self,
        telescope: PyIndi.BaseDevice,
        direction: str,
        start: bool = True,
        asked: int | None = None,
    ) -> bool:
        """Start or stop manual jogging in a direction.

        Fire-and-forget: this drives interactive jog controls (mouse down/up),
        where blocking on network confirmation for every press/release would
        make manual control feel laggy. Unlike park/unpark/set_tracking, no
        wait-for-confirmation is applied here.

        A stop is always sent, even when this client believes that the axis
        stands still, because that belief may be wrong.

        Parameters
        ----------
        telescope
            INDI device handle for the mount.
        direction : str
            One of 'N', 'S', 'E', 'W', 'NW', 'NE', 'SW', 'SE', the words
            'north', 'south', 'east', 'west', or 'STOP' for both axes.
        start : bool
            True to start jogging in the given direction, False to stop.
        asked : `int`, optional
            When it was asked for. A later stop ends it. Now when omitted.

        Returns
        -------
        bool
            True if a motion switch was sent, or if the move was stopped
            before it began. False otherwise.
        """
        if not telescope:
            return False

        letters = direction.strip().upper()
        letters = _DIRECTION_LETTERS.get(letters, letters)
        if letters == "STOP":
            letters, start = "NW", False

        asked = asked or asked_at()
        success = False
        for property_name, elements in (
            ("TELESCOPE_MOTION_NS", {"N": "MOTION_NORTH", "S": "MOTION_SOUTH"}),
            ("TELESCOPE_MOTION_WE", {"W": "MOTION_WEST", "E": "MOTION_EAST"}),
        ):
            wanted = next((elements[letter] for letter in letters if letter in elements), None)
            motion = telescope.getSwitch(property_name) if wanted is not None else None
            if not motion:
                continue
            values = {name: start and name == wanted for name in read_elements(motion)}
            try:
                self.client.send_values(telescope.getDeviceName(), property_name, values, asked)
            except StoppedBeforeSendError:
                # A quick tap: the release overtook the press.
                return True
            success = True
        return success

    def abort(self, telescope: PyIndi.BaseDevice, asked: int | None = None) -> bool:
        """Abort all telescope mount motion immediately.

        Parameters
        ----------
        telescope
            INDI device handle for the mount.
        asked : `int`, optional
            When it was asked for. Now when omitted.

        Returns
        -------
        bool
            True if the abort or stop motion command succeeded.
        """
        if not telescope:
            return False

        abort_switch = telescope.getSwitch("TELESCOPE_ABORT_MOTION") or telescope.getSwitch("ABORT")
        if abort_switch:
            values = dict.fromkeys(read_elements(abort_switch), True)
            self.client.send_values(telescope.getDeviceName(), abort_switch.getName(), values, asked)
            return True
        return self.move(telescope, "STOP", False, asked)

    def _set_coord_mode(self, telescope: PyIndi.BaseDevice, mode: str) -> bool:
        """Set ON_COORD_SET mode (SLEW, TRACK, SYNC) by name or label.

        Parameters
        ----------
        telescope
            INDI device handle for the mount.
        mode : str
            Target coordinate-set mode name (e.g. 'SLEW', 'TRACK', 'SYNC').

        Returns
        -------
        bool
            True when the mount is in the mode, False if it has no modes.

        Raises
        ------
        HardwareError
            If the mount has modes and does not take this one over. In the
            wrong mode, coordinates for a slew would be a sync.
        """
        mode_switch = telescope.getSwitch("ON_COORD_SET")
        if not mode_switch:
            return False
        element = next(
            (
                mode_switch[index].getName()
                for index in range(len(mode_switch))
                if mode.upper()
                in (mode_switch[index].getName().upper(), mode_switch[index].getLabel().upper())
            ),
            None,
        )
        if element is None or not self._switch_and_confirm(
            telescope.getDeviceName(), mode_switch, element, _ANSWER_SECONDS
        ):
            raise HardwareError(f"The mount did not change to {mode.lower()} mode, so nothing more was sent.")
        return True
