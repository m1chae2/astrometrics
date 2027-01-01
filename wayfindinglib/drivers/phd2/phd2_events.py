"""Purpose: Pure parsing of PHD2 event-stream JSON messages.

Description: Maps PHD2's GuideStep event fields onto GuidingSample's real field
names, and adapts GuidingSample back to the flat dict shape
observatory_guiding_telemetry.py already expects from the guiding history
(``guidingHistory``) in the telescope status reply. No I/O -- these are pure
functions over already-decoded JSON, fully unit-testable with synthetic events.

`GuideStateTracker` follows the events to say what the guider does.
`GuiderWarnings` keeps what PHD2 warns about in its ``Alert`` events.
"""

import threading
import time
from typing import Any, Literal

from wayfindinglib.models.session.telemetry import GuidingSample

# PHD2 reports guide-pulse duration and direction as separate fields
# (RADuration/RADirection, DECDuration/DECDirection); this sign convention
# turns each pair into the single signed pulse_ra/pulse_dec value
# GuidingSample expects.
_NEGATIVE_RA_DIRECTIONS = {"West"}
_NEGATIVE_DEC_DIRECTIONS = {"South"}


def parse_guide_step_event(event: dict[str, Any], pixel_scale_arcsec_per_px: float) -> GuidingSample | None:
    """Parse a PHD2 GuideStep event into a GuidingSample.

    Parameters
    ----------
    event : `dict`
        One decoded JSON message from PHD2's event stream.
    pixel_scale_arcsec_per_px : `float`
        The guide camera's scale. PHD2 sends distances in guide camera
        pixels; a sample holds arcseconds.

    Returns
    -------
    guiding_sample : `Optional[GuidingSample]`
        Maps Timestamp/RADistanceRaw/DECDistanceRaw/RADuration+RADirection/
        DECDuration+DECDirection/SNR into GuidingSample's field names (time,
        dra, ddec, pulse_ra, pulse_dec, snr). `None` for any event that is
        not a `"GuideStep"`, or that holds no measured distances.

    Notes
    -----
    The raw distances are the star's measured error, the same columns the
    guide log parser reads. ``RADistanceGuide`` and ``DECDistanceGuide`` are
    what the guide algorithm chose to correct: they are 0 whenever the error
    is below the minimum move, so they make guiding look far better than it
    is.
    """
    if event.get("Event") != "GuideStep" or "RADistanceRaw" not in event or "DECDistanceRaw" not in event:
        return None

    ra_duration = float(event.get("RADuration", 0.0))
    if event.get("RADirection") in _NEGATIVE_RA_DIRECTIONS:
        ra_duration = -ra_duration

    dec_duration = float(event.get("DECDuration", 0.0))
    if event.get("DECDirection") in _NEGATIVE_DEC_DIRECTIONS:
        dec_duration = -dec_duration

    return GuidingSample(
        time=float(event.get("Timestamp", 0.0)),
        dra=float(event["RADistanceRaw"]) * pixel_scale_arcsec_per_px,
        ddec=float(event["DECDistanceRaw"]) * pixel_scale_arcsec_per_px,
        pulse_ra=ra_duration,
        pulse_dec=dec_duration,
        snr=event.get("SNR"),
    )


def to_history_entry(guiding_sample: GuidingSample) -> dict[str, Any]:
    """Convert a GuidingSample to one entry of the guiding history.

    Parameters
    ----------
    guiding_sample : `GuidingSample`
        The sample to convert.

    Returns
    -------
    history_entry : `dict`
        Keyed `timestamp`/`raDrift`/`decDrift`/`raPulse`/`decPulse` -- the
        shape of each item in the telescope status reply's `guidingHistory`.
    """
    return {
        "timestamp": guiding_sample.time,
        "raDrift": guiding_sample.dra,
        "decDrift": guiding_sample.ddec,
        "raPulse": guiding_sample.pulse_ra,
        "decPulse": guiding_sample.pulse_dec,
    }


GuideState = Literal["calibrating", "settling", "guiding", "lost"]
"""What a guider that runs is doing."""

LOST_AFTER_SECONDS = 10.0
"""How long a guider may be without its star before it counts as lost, in
seconds."""

SETTLE_FALLBACK_SECONDS = 30.0
"""How long settling lasts after the last settle event when no ``SettleDone``
comes, in seconds. PHD2 sends none when the guiding was started in its own
window."""

FAILED_SETTLES_LOST = 2
"""Failed settles in a row after which guiding counts as lost. One alone can
be a gust of wind."""

FAILED_SETTLE_KEPT_SECONDS = 600.0
"""How long the failed settles of a guider that has stopped are told."""

_SETTLE_EVENTS = frozenset({"StartGuiding", "SettleBegin", "Settling", "GuidingDithered"})
_CALIBRATION_EVENTS = frozenset({"StartCalibration", "Calibrating", "CalibrationComplete"})
_STOP_EVENTS = frozenset({
    "Version",
    "GuidingStopped",
    "LoopingExposures",
    "LoopingExposuresStopped",
    "CalibrationFailed",
    "Paused",
})
_APP_STATES = {"Calibrating": "calibrating", "Guiding": "guiding", "LostLock": "guiding"}


class SettlingSample(GuidingSample):
    """A sample taken while the guider settles; no part of the error."""


class GuideStateTracker:
    """Follow PHD2's events to say what the guider is doing.

    PHD2 sends every event to every connected program, so this also follows
    guiding that another program started. It sends an ``AppState`` event on
    connecting; a settle under way at that moment cannot be told apart from
    guiding.
    """

    def __init__(self) -> None:
        """Start with nothing known to be guiding."""
        self._lock = threading.Lock()
        self._running: str | None = None
        self._settled_from: float | None = None
        self._lost_since: float | None = None
        self._calibration_step = 0.0
        self._failed_settles = 0
        self._failed_at = 0.0

    def observe(self, event: dict[str, Any], now: float | None = None) -> None:
        """Take in one event.

        Parameters
        ----------
        event : `dict`
            One decoded message from PHD2.
        now : `float`, optional
            The current Unix time. The clock when omitted.
        """
        now = time.time() if now is None else now
        name = event.get("Event")
        with self._lock:
            if name == "Version":
                # A new connection to PHD2 starts afresh.
                self._failed_settles = 0
            if name == "AppState":
                state = str(event.get("State"))
                self._running = _APP_STATES.get(state)
                self._settled_from = None
                self._lost_since = now if state == "LostLock" else None
                self._calibration_step = now
            elif name in _STOP_EVENTS:
                self._running = self._settled_from = self._lost_since = None
            elif name in _CALIBRATION_EVENTS:
                if name == "CalibrationComplete":
                    # A new calibration is what a failing settle asks for.
                    self._failed_settles = 0
                self._running = "calibrating"
                self._calibration_step = now
                self._settled_from = self._lost_since = None
            elif name in _SETTLE_EVENTS:
                self._running = "guiding"
                self._settled_from = now
            elif name == "SettleDone":
                self._settled_from = None
                if event.get("Status"):
                    self._failed_settles += 1
                    self._failed_at = now
                else:
                    self._failed_settles = 0
            elif name in ("StarLost", "LockPositionLost"):
                if self._lost_since is None:
                    self._lost_since = now
            elif name in ("GuideStep", "StarSelected"):
                self._lost_since = None
                if name == "GuideStep":
                    self._running = "guiding"
            elif name == "Resumed":
                self._running = "guiding"

    def state(self, now: float | None = None) -> GuideState | None:
        """Say what the guider is doing.

        Parameters
        ----------
        now : `float`, optional
            The current Unix time. The clock when omitted.

        Returns
        -------
        state : `str` or `None`
            ``"calibrating"``, ``"settling"``, ``"guiding"``, ``"lost"``, or
            `None` when it does not guide. ``"lost"`` also after
            `FAILED_SETTLES_LOST` failed settles in a row, whether it was a
            dither or a start of guiding, until one succeeds.
        """
        now = time.time() if now is None else now
        with self._lock:
            if self._failed_settles >= FAILED_SETTLES_LOST and (
                self._running is not None or now - self._failed_at <= FAILED_SETTLE_KEPT_SECONDS
            ):
                return "lost"
            if self._running is None:
                return None
            if self._lost_since is not None and now - self._lost_since > LOST_AFTER_SECONDS:
                return "lost"
            if self._running == "calibrating":
                # PHD2 sends nothing when it loses the star while calibrating.
                return "lost" if now - self._calibration_step > LOST_AFTER_SECONDS else "calibrating"
            if self._settled_from is not None and now - self._settled_from <= SETTLE_FALLBACK_SECONDS:
                return "settling"
            return "guiding"


WARNING_KEPT_SECONDS = 600.0
"""How long a warning is kept after PHD2 last sent it, in seconds. PHD2 repeats
a lasting fault at most every 30 s."""

_KNOWN_ALERTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    # A camera's message ends with one of these two, whatever began it.
    (
        "camera_lost",
        (
            "PHD will make several attempts to re-connect the camera",
            "The camera has been disconnected. Please resolve the problem",
        ),
    ),
    ("mount_lost", ("INDI mount was disconnected", "INDI server disconnected")),
    (
        "ra_correction",
        (
            "sufficient corrections in RA",
            "Max RA Duration setting is preventing",
            "large guide star movements in RA",
        ),
    ),
    (
        "dec_correction",
        (
            "sufficient corrections in Dec",
            "Max Dec Duration setting is preventing",
            "large guide star movements in Dec",
        ),
    ),
    ("calibration_failed", ("Calibration Failed: star did not move", "Backlash Clearing Failed")),
    ("pulses_refused", ("PulseGuide command to mount has failed",)),
    ("guide_speed_changed", ("Mount guide speeds are different from those used in last calibration",)),
    ("pier_side_unknown", ("did not have side-of-pier information",)),
    ("calibrated_too_far_from_equator", ("Calibration was too far from equator",)),
    ("rotator_moved", ("Rotator position has changed, recalibration is needed",)),
    (
        "pixel_size_changed",
        ("pixel size doesn't match camera-reported", "Binning or camera pixel size changed"),
    ),
)
"""A code for each message of PHD2 that matters during a night, and parts of
the English text it has in PHD2's source (``scope.cpp``, ``mount.cpp``,
``camera.cpp``, ``scope_indi.cpp``, ``myframe.cpp``). The code counts, not the
type that PHD2 gives the message: it sends "cannot make sufficient
corrections" as information. Every other message is dropped, unless PHD2 calls
it an error. A PHD2 set to another language is not recognized."""

_ERROR = "error"
"""The code of an error that is not in the list; its text is kept as it is."""

_ENDED_BY_SETTLING = frozenset({
    "ra_correction",
    "dec_correction",
    "pulses_refused",
    "camera_lost",
    "mount_lost",
})
_ENDED_BY_GUIDING = frozenset({"camera_lost", "mount_lost"})
"""Also ended by ``ConfigurationChange``: PHD2 2.6.14 sends it when it connects
its equipment, and sends nothing else then."""
_ENDED_BY_CALIBRATION = frozenset({
    "calibration_failed",
    "guide_speed_changed",
    "pier_side_unknown",
    "calibrated_too_far_from_equator",
    "rotator_moved",
    "pixel_size_changed",
})


class GuiderWarnings:
    """Keep what PHD2 warns about, one entry for each kind of trouble."""

    def __init__(self) -> None:
        """Start with no warning."""
        self._lock = threading.Lock()
        # By code (an unknown error by its text): the warning, and when it
        # was last sent.
        self._kept: dict[str, tuple[dict[str, Any], float]] = {}

    def observe(self, event: dict[str, Any], now: float | None = None) -> None:
        """Take in one event.

        An ``Alert`` adds a warning. A repeat keeps the time it began. A
        warning ends when PHD2 shows that the trouble is over: it settles,
        guides or calibrates again, has its equipment back, or the connection
        is new.

        Parameters
        ----------
        event : `dict`
            One decoded message from PHD2.
        now : `float`, optional
            The current Unix time. The clock when omitted.
        """
        now = time.time() if now is None else now
        name = event.get("Event")
        ended: frozenset[str] = frozenset()
        with self._lock:
            if name == "Alert":
                self._add(str(event.get("Msg") or ""), str(event.get("Type") or ""), now)
            elif name == "Version":
                self._kept.clear()
            elif name == "SettleDone" and not event.get("Status"):
                ended = _ENDED_BY_SETTLING
            elif name in ("GuideStep", "ConfigurationChange"):
                ended = _ENDED_BY_GUIDING
            elif name == "CalibrationComplete":
                ended = _ENDED_BY_CALIBRATION
            for key in ended & self._kept.keys():
                del self._kept[key]

    def _add(self, text: str, level: str, now: float) -> None:
        """Keep the warning of an ``Alert``, when it matters."""
        code = next((code for code, parts in _KNOWN_ALERTS if any(part in text for part in parts)), None)
        if code is None and level != _ERROR:
            return
        key = code or f"{_ERROR}:{text}"
        known = self._kept.get(key)
        is_going_on = known is not None and now - known[1] <= WARNING_KEPT_SECONDS
        since = known[0]["since"] if is_going_on else now
        self._kept[key] = ({"code": code or _ERROR, "text": text, "since": since}, now)

    def current(self, now: float | None = None) -> list[dict[str, Any]]:
        """Give the warnings that still hold.

        Parameters
        ----------
        now : `float`, optional
            The current Unix time. The clock when omitted.

        Returns
        -------
        warnings : `list` [`dict`]
            Each with ``code``, PHD2's own ``text`` and ``since``, the Unix
            time it began. Oldest first.
        """
        now = time.time() if now is None else now
        with self._lock:
            kept = [warning for warning, sent in self._kept.values() if now - sent <= WARNING_KEPT_SECONDS]
        return sorted((dict(warning) for warning in kept), key=lambda warning: warning["since"])
