"""Purpose: The rules of an observing session, the same for every app.

Description: An observing session is the run of tonight's schedule. This module
holds the state that the desktop app and a phone are shown, which buttons that
state allows, and which commands a running session locks. It reads no device
and keeps nothing, so every rule can be tested on its own. The service that
feeds it is `backend.services.observatory.target_imaging_executor`.
"""

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SessionPhase = Literal["idle", "running", "pausing", "paused", "stopping", "done", "offline"]
"""Where the session stands."""

SessionStep = Literal[
    "moving", "aligning", "focusing", "guiding", "imaging", "dithering", "waiting", "parking"
]
"""What the telescope does now, while a session runs."""

GOING_PHASES: frozenset[str] = frozenset({"running", "pausing", "stopping"})
"""The phases in which a session runs."""

LOCKED_MESSAGE = "A session is running or paused, so only Park and Stop can be used."
"""Why a command is refused while a session runs or is paused."""

CHECKING_MESSAGE = "Checking whether a session is running. Try again in a moment."
"""Why a command is refused before the session was read once."""


_STEP_LABELS = {
    "waiting": "Waiting",
    "moving": "Slewing",
    "aligning": "Aligning",
    "focusing": "Focusing",
    "guiding": "Starting guiding",
    "imaging": "Taking pictures",
    "dithering": "Dithering",
    "parking": "Parking",
}


PICTURE_HOLD_ARCSEC = 5.0
"""How far off the guide star may be before Ekos holds the pictures: Ekos'
own setting ("Abort if Guiding Deviation"), as it stood on 2026-12-29."""


class SessionExposure(BaseModel):
    """The row of the plan being taken."""

    model_config = ConfigDict(extra="forbid")

    filter: str
    exposure_s: float
    frames_taken: int
    frames_planned: int


class SessionActions(BaseModel):
    """Which buttons the apps offer."""

    start: bool = False
    pause: bool = False
    skip: bool = False
    stop: bool = False
    park: bool = False
    take_darks: bool = False
    """The second choice of Stop: stop and take the night's missing darks."""


PLAN_LOCKED_MESSAGE = "A session is running or paused, so tonight's plan cannot change."
"""Why a change of tonight's plan is refused during a session."""


class SessionState(BaseModel):
    """The session as every app shows it."""

    model_config = ConfigDict(extra="forbid")

    state: SessionPhase = "idle"
    target_id: str | None = Field(default=None)
    target_name: str | None = Field(default=None)
    step: SessionStep | None = None
    exposure: SessionExposure | None = None
    remaining_s: float | None = Field(default=None)
    next_target_name: str | None = Field(default=None)
    message: str | None = None
    failed: bool = False
    """Whether the latest Start was refused, or its run broke off. `message`
    says why, until the next Start."""
    refused: bool = False
    """With `failed`: whether the latest Start took nothing, so that no
    session began."""
    step_label: str | None = Field(default=None)
    """The words every app shows for what the telescope does, or `None`."""
    step_is_held: bool = Field(default=False)
    """Whether the session waits for something that went wrong, so the words
    are shown as a warning."""
    since: str = ""
    """When `state` last changed, as an ISO 8601 time in UTC."""
    can: SessionActions = Field(default_factory=SessionActions)
    start_needs_daylight: bool = Field(default=False)
    """Whether Start must be confirmed because the Sun is up."""
    start_needs_solar_filter: bool = Field(default=False)
    """Whether Start must be confirmed with a solar filter."""
    start_near_sun: list[str] = Field(default_factory=list)
    """The targets that need the solar filter."""
    controls_locked: bool = Field(default=False)
    """Whether every telescope and camera control but Park and Stop is off,
    which is so while a session runs or is paused."""
    night_exposure_s: float | None = Field(default=None)
    """All planned exposure of tonight's schedule, without the pauses. `None`
    without a schedule."""
    night_left_s: float | None = Field(default=None)
    """How long the rest of tonight's schedule takes by the clock, including
    `night_setup_s`. `None` without a schedule."""
    night_setup_s: float | None = Field(default=None)
    """The part of `night_left_s` for moving, aligning and starting the
    guiding, as measured in this session. `None` while nothing is measured."""
    night_ends_at: str | None = Field(default=None)
    """When a running session is expected to end, as an ISO 8601 time in
    UTC. `None` while no session runs."""
    aligned_targets: list[str] = Field(default_factory=list)
    """The targets whose alignment is known to have worked: tonight's with a
    picture taken, and the current one once it guides or images."""


def session_phase(
    *,
    is_going: bool,
    pause_requested: bool,
    stop_requested: bool,
    has_work: bool,
    is_complete: bool,
    is_offline: bool,
) -> SessionPhase:
    """Name where the session stands, when the library does not report it.

    Parameters
    ----------
    is_going : `bool`
        Whether a run goes on.
    pause_requested : `bool`
        Whether the user asked to pause the run.
    stop_requested : `bool`
        Whether the user asked to stop the run.
    has_work : `bool`
        Whether tonight's schedule still has pictures to take.
    is_complete : `bool`
        Whether every picture of tonight's schedule was taken.
    is_offline : `bool`
        Whether the telescope cannot be reached.

    Returns
    -------
    phase : `str`
        One of `SessionPhase`.
    """
    if is_going and stop_requested:
        return "stopping"
    if is_offline:
        return "offline"
    if is_going:
        return "pausing" if pause_requested else "running"
    if pause_requested and has_work:
        return "paused"
    return "done" if is_complete else "idle"


def session_actions(
    phase: SessionPhase,
    *,
    is_going: bool,
    has_work: bool,
    can_command: bool,
    can_skip: bool,
    can_pause: bool = True,
    has_darks: bool = False,
) -> SessionActions:
    """Say which buttons a phase allows.

    Parameters
    ----------
    phase : `str`
        Where the session stands.
    is_going : `bool`
        Whether a run goes on.
    has_work : `bool`
        Whether tonight's schedule still has pictures to take.
    can_command : `bool`
        Whether this app may command the telescope at all.
    can_skip : `bool`
        Whether a target can be skipped.
    can_pause : `bool`, optional
        Whether what is being done now can be paused.
    has_darks : `bool`, optional
        Whether darks of tonight are still missing and not being taken.

    Returns
    -------
    actions : `SessionActions`
        The buttons to offer.
    """
    if not can_command:
        return SessionActions()
    if phase == "stopping":
        return SessionActions(park=True)
    if phase == "offline":
        return SessionActions(stop=is_going, park=True)
    if phase in ("running", "pausing"):
        # Start while pausing takes the pause back.
        return SessionActions(
            start=phase == "pausing",
            pause=phase == "running" and can_pause,
            skip=can_skip,
            stop=True,
            park=True,
            take_darks=has_darks,
        )
    is_paused = phase == "paused"
    return SessionActions(
        start=has_work or is_paused, stop=is_paused, park=True, take_darks=is_paused and has_darks
    )


_LOCKED_METHODS = frozenset({
    "telescope:slew_coordinates",
    "telescope:slew_target",
    "telescope:set_tracking",
    "telescope:set_slew_rate",
    "telescope:unpark",
    "telescope:focus_move",
    "telescope:set_filter",
    "telescope:set_indi_property",
    "telescope:warm_camera",
    "telescope:alignment_start",
    "guiding:start",
    "guiding:stop",
    "guiding:capture_frame",
    "imaging:capture",
    "imaging:stop_capture",
})
"""The app's commands that a running session refuses. Stopping a move
(``telescope:abort_motion``, ``telescope:alignment_stop``) is never refused,
and nor is ``telescope:refocus``, which waits for the picture and goes on.
One ``telescope:set_indi_property`` is let through: the Connect of a device
that dropped out (`connects_device`)."""

_LOCKED_LIBRARY_PATHS = frozenset({
    "observatory.start",
    "observatory.mount.slew",
    "observatory.mount.set_tracking",
    "observatory.mount.set_slew_rate",
    "observatory.mount.unpark",
    "observatory.imaging.capture",
    "observatory.imaging.stop",
    "observatory.imaging.set_filter",
    "observatory.imaging.move_focuser",
    "observatory.imaging.warm_camera",
    "observatory.guiding.start",
    "observatory.guiding.stop",
    "observatory.guiding.capture",
    "observatory.guiding.measure_brightness",
    "observatory.equipment.set_device_property",
})
"""The same for the library calls a script makes with ``library:call`` on
``wayfinder``."""


def _releases_arrow(params: dict[str, Any]) -> bool:
    """Say whether a hand move request only stops a move.

    Parameters
    ----------
    params : `dict`
        The parameters of ``telescope:manual_move``, or of a ``library:call``
        of ``observatory.mount.move``.

    Returns
    -------
    releases : `bool`
        `True` when ``start`` is given as false.
    """
    named = params.get("kwargs", params)
    return isinstance(named, dict) and named.get("start", True) is False


def is_locked_command(method: str, params: dict[str, Any]) -> bool:
    """Say whether a running session refuses a request.

    Parameters
    ----------
    method : `str`
        The RPC method.
    params : `dict`
        Its parameters, not yet checked.

    Returns
    -------
    is_locked : `bool`
        `True` for a command of the telescope or the camera that is neither a
        park nor a stop.
    """
    if method == "telescope:manual_move":
        return not _releases_arrow(params)
    if method == "library:call":
        if params.get("library") != "wayfinder":
            return False
        path = str(params.get("path"))
        if path == "observatory.mount.move":
            return not _releases_arrow(params)
        return path in _LOCKED_LIBRARY_PATHS
    return method in _LOCKED_METHODS


def connects_device(method: str, params: dict[str, Any]) -> str | None:
    """Give the device that a request switches on, when it does only that.

    This one write may go out while a session runs or is paused, for a device
    that is off: it is how a device that dropped out is connected again, and it
    moves nothing. Whether the device is off is read by the telescope service.

    Parameters
    ----------
    method : `str`
        The RPC method.
    params : `dict`
        Its parameters, not yet checked.

    Returns
    -------
    device : `str` or `None`
        The device, for the app's write of ``CONNECTION``, ``CONNECT``, ``On``;
        `None` for every other request.
    """
    if method != "telescope:set_indi_property":
        return None
    if [params.get(key) for key in ("name", "element", "value")] != ["CONNECTION", "CONNECT", "On"]:
        return None
    device = params.get("device")
    return device if isinstance(device, str) and device else None


def is_plan_change(method: str, params: dict[str, Any], tonight_ids: set[str]) -> bool:
    """Say whether a request changes tonight's plan.

    The telescope was given the order and the exposures at the start, so a
    change during a session would not reach it.

    Parameters
    ----------
    method : `str`
        The RPC method.
    params : `dict`
        Its parameters, not yet checked.
    tonight_ids : `set` [`str`]
        The ids of the observations in tonight's schedule.

    Returns
    -------
    is_change : `bool`
        `True` for adding to tonight, reordering or removing, and editing or
        deleting an observation of tonight. A script that calls the library
        is refused by the library.
    """
    if method in ("plan:add_to_tonight", "plan:edit_schedule", "plan:arrange_schedule"):
        return True
    if method == "plan:edit_observation":
        return str(params.get("observation_id")) in tonight_ids
    return False


def wait_label(label: str, observations: list, target_id: str | None) -> str:
    """Add to the words of a wait the time it ends.

    Only a set time or full darkness holding the first picture is named.

    Parameters
    ----------
    label : `str`
        The words for the step.
    observations : `list`
        Tonight's observations, with their expected times.
    target_id : `str` or `None`
        The target the telescope is on.

    Returns
    -------
    label : `str`
        Such as ``Waiting until 7:06 PM``, by this computer's clock.
    """
    for item in observations:
        expected = getattr(item, "expected", None)
        if item.target_id != target_id or expected is None or expected.wait_until is None:
            continue
        if expected.wait_kind in ("start_time", "darkness"):
            until = expected.wait_until.astimezone()
            # As the cards write a time, such as 10:07 PM.
            return f"{label} until {until.hour % 12 or 12}:{until:%M %p}"
    return label


def waits_for_guiding(step: str | None, telescope: dict[str, Any]) -> bool:
    """Say whether the pictures wait until the guide star is back in place.

    Ekos stops a picture when the star is too far off, and starts none until
    it is back. The session is still "imaging" then, with an idle camera.

    Parameters
    ----------
    step : `str` or `None`
        The session's step.
    telescope : `dict` [`str`, `~typing.Any`]
        The telescope status.

    Returns
    -------
    waits : `bool`
        `False` when guiding was not read.
    """
    if step != "imaging" or not str(telescope.get("camera_status") or "").startswith("Idle"):
        return False
    if telescope.get("guiding_state") == "lost":
        return True
    history = telescope.get("guiding_history") or []
    if not history:
        return False
    return math.hypot(history[-1].get("dra") or 0.0, history[-1].get("ddec") or 0.0) > PICTURE_HOLD_ARCSEC


def step_label(step: str | None, guiding_state: str | None, *, is_parking: bool) -> str | None:
    """Give the words for what the telescope does.

    Parameters
    ----------
    step : `str` or `None`
        The session's step.
    guiding_state : `str` or `None`
        What the guider does (``guiding_state`` of the telescope status).
    is_parking : `bool`
        Whether the telescope is being parked.

    Returns
    -------
    label : `str` or `None`
        The words, or `None` with nothing to say.
    """
    if is_parking:
        return "Parking"
    if step == "guiding" and guiding_state == "calibrating":
        return "Calibrating"
    return _STEP_LABELS.get(step or "")
