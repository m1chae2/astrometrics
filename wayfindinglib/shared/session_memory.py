"""What this process has seen of the night the telescope runs itself.

The commands that follow a night and the ones that read the equipment both
keep it here.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from wayfindinglib.drivers.ekos.dbus_client import DBusTransport
from wayfindinglib.shared.run_progress import RunProgress

__all__ = ["SessionMemory"]


@dataclass
class SessionMemory:
    """What this process has seen of the night."""

    state: str = ""
    since: str = ""
    progress: RunProgress = field(default_factory=RunProgress)
    """How far the night has come."""
    transport: DBusTransport | None = None
    """A transport that a test puts in place of the real ones."""
    darks_send: str = ""
    """The send whose darks this process has seen waiting."""
    darks_finished: bool = False
    """Set once the app itself ended a night after its darks."""
    darks_more_until: float | None = None
    """Until when, in Unix seconds, a target added while the darks waited can
    still be taken. Once the darks are saved, the night stays paused until
    then, so that you can uncover the telescope first."""
    darks_judged: bool = False
    """Set once the level of the darks or biases being taken was looked at."""
    darks_message: str | None = None
    """What to tell you of calibration frames that cannot be used."""
    darks_rejected: set[str] = field(default_factory=set)
    """Pictures set aside as not dark."""
    calibration_part: str = ""
    """The list of calibration frames this app started last: ``flats``, or
    ``covered`` for the darks and biases."""
    flats_saved: int = 0
    """The flats saved when progress was last seen."""
    flats_progress_at: float | None = None
    """When a start of the flats last saved one, on the forward-only clock."""
    flats_log_mark: str = ""
    """The capture tool's newest log line when the flats were started."""
    focus_lock: threading.Lock = field(default_factory=threading.Lock)
    """Held while this app has the telescope focus."""
    focus_holds_pause: bool = False
    """Set while the night is paused only so that the telescope can focus."""
    focus_message: str | None = None
    """What to tell you of a focus that failed."""
    pauses: int = 0
    """Pauses asked for, so that a focus does not resume a night you paused."""
    paused_by_you: bool = False
    """Set while a pause of yours holds, so that it is asked again if lost."""
    focus_log: tuple[float, str] | None = None
    """When the focus lines were last read, on the forward-only clock, and
    the lines."""
    active: bool = field(default=False)
    """Whether the last answer from the telescope showed a night going on."""
    ends: int = 0
    """Stops and skips asked for, so that a waiting pause gives up."""
    stops: int = 0
    """Stops and parks asked for, which a Start under way gives way to. A skip
    is none."""
    stop_parks: bool = False
    """Whether the newest of those stops also parked."""
    guide_stops: int = 0
    """Stops of the guiding asked for, so that a waiting start gives up."""
    open_guider: Callable[[], Any] | None = None
    """Opens a guider session that a test puts in place of PHD2's."""
    watch: Any = None
    """The PHD2 session that watches the guider during a night."""
    watch_seen: int = 0
    """How many of the watching session's events have been looked at."""
    guider_progress_at: float = 0.0
    """When the guider last made progress, on the forward-only clock."""
    reading: Any = None
    """The last `TelescopeNight` read, for the plan's counts."""
    send_id: str = ""
    """The send that `reading` belongs to."""
    stages: dict[str, int] = field(default_factory=dict)
    """The last stage seen of each job that does work, by its sequence path."""
    dropped: dict[str, str] = field(default_factory=dict)
    """Targets this app left out of the send, by id, with why."""
    solar_confirmed: bool = False
    """Whether the night was started with a solar filter confirmed."""
    daylight_confirmed: bool = False
    """Whether the night was started, or gone on with, by day on purpose."""
    wait_checked: set[str] = field(default_factory=set)
    """Sequence files whose first picture was looked at for its asked time."""
    done: str | None = None
    """The observing night and the message of a night seen finished."""
    filter_problems: dict[str, str] = field(default_factory=dict)
    """By target id, what to tell you of pictures taken in the wrong filter."""
    ending: bool = False
    """Set while the app stops the night, when every job looks given up."""
    darks_starting: bool = False
    """Set while darks alone are being started: connect, park, wait."""
    holds_darks: bool = False
    """Whether darks wait to be taken or are being taken, as last seen. The
    planner then keeps tonight's plan as it is, also with no target."""
    focus_retried: bool = False
    """Set once the focus tool has worked again after the sentence in
    `focus_message`."""
    unknown_options: set[str] = field(default_factory=set)
    """Options that the telescope's KStars does not have
    (`observation.execution.standing_options`)."""
    shutter_checked: bool = False
    """Whether nothing is left to give back of the owner's list of cameras
    with a shutter (`observation.execution.ekos_shutter`)."""
    darks_started_at: float | None = None
    """When this app last started the darks, on the forward-only clock."""
    closing_checked: str | None = None
    """The send whose closing Ekos was asked about, and what it said."""
    closing_failure: str | None = None
    change_id: str = ""
    """The change of the plan that waits to be put into the running night."""
    change_failed: bool = False
    """Whether the last change did not reach the telescope."""
    sent_plan: str = ""
    """Tonight's plan as it was last sent, to see whether it changed since."""
    replaced_jobs: set[str] = field(default_factory=set)
    """Sequence files that a change of the night writes under new names."""
    shutdown_checked: bool = False
    """Whether nothing is left to give back of the owner's shutdown setting
    (`observation.execution.night_closing`)."""
    shutdown_try_at: float = 0.0
    """The earliest time for the next try, on the forward-only clock."""
    unattended_since: float | None = None
    """Since when no night runs and nobody waits for darks that are still to
    take, on the forward-only clock."""
    flip_read_at: float | None = None
    """When the meridian flip options were last read, on the forward-only
    clock."""
    dither_checked: bool = False
    """Set once no dither setting of a night is left to give back."""
    dither_sending: bool = False
    """Set while a night is being sent, when its settings must stay."""
    sent: dict[str, dict[str, list]] = field(default_factory=dict)
    """By send id, the observations of each sequence file (`sent.json`)."""
    connecting: bool = False
    """Set while Ekos's devices are connected for a night about to be sent."""
    ekos_lock: threading.Lock = field(default_factory=threading.Lock)
    """Held while Ekos is opened and its devices are connected, so that two
    callers never do it at once."""
    job_counts: dict[str, tuple[str, int, int]] = field(default_factory=dict)
    """By sequence file of the present send: target id, frames asked, taken."""
    sequences: dict[str, Any] = field(default_factory=dict)
    """The exposure rows of each sequence file read, by its path."""
