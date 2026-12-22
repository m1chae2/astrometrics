"""Purpose: Turn the app's frame and stack choices into library objects.

Description: The app's RPC methods keep their old parameters: a stack or a
frame choice is named by ``camera_id`` and ``focal_length_mm``, a filter, a
file range and a time range. The library's pipelines take objects instead: a
frame list (``frames=``) and a stack record (``stack=``). This module makes
those objects through the public API:

* `matching_configurations` finds the observatory configurations whose main
  camera and telescope a camera name and a focal length describe.
* `frames_for_selection` chooses a target's frames with
  ``targets.frames.query`` and checks them as a pipeline run would, so a
  choice that matches nothing, or mixes cameras or optics, is refused before
  a job starts.
* `stack_for_equipment` finds the target's one stack of that camera and
  optic in ``target.stacks``.
"""

import re
from pathlib import Path
from typing import Any

from astrometricslib import FrameRecord, ObservatoryConfiguration, Target
from astrometricslib.arguments import check_frame_choice
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from backend.services.data.stack_kinds import imaging_stacks, known_configurations, stack_setup
from backend.services.subject_resolver import find_camera


def _camera_matches(configuration: ObservatoryConfiguration, wanted: str, exact: Any) -> bool:
    """Say whether a configuration's main camera is the camera a name means.

    Parameters
    ----------
    configuration : `ObservatoryConfiguration`
        The configuration.
    wanted : `str`
        The camera name the app sent: a full name, an alias or part of one.
    exact : `Camera` or `None`
        The camera the name spells exactly, if any.

    Returns
    -------
    matches : `bool`
        `True` when the camera is the exact one, or when the name is part of
        the camera's name or one of its aliases, ignoring case.
    """
    camera = configuration.camera
    if exact is not None and camera.name == exact.name:
        return True
    text = wanted.strip().lower()
    return bool(text) and any(text in spelling.lower() for spelling in (camera.name, *camera.aliases))


def matching_configurations(
    astrometrics: Any, camera_id: str | None, focal_length_mm: float | None
) -> list[ObservatoryConfiguration]:
    """Find the configurations a camera name and a focal length describe.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    camera_id : `str` or `None`
        The main camera: a full name, an alias or part of one. `None` means
        any camera.
    focal_length_mm : `float` or `None`
        The telescope's focal length, compared after rounding to whole
        millimeters. `None` means any telescope.

    Returns
    -------
    configurations : `list` [`ObservatoryConfiguration`]
        Every matching configuration.

    Raises
    ------
    NotFoundError
        If no configuration matches. The message names the configurations.
    """
    every = list(astrometrics.equipment.query())
    exact = find_camera(astrometrics, camera_id) if camera_id else None
    chosen = [
        configuration
        for configuration in every
        if (not camera_id or _camera_matches(configuration, camera_id, exact))
        and (
            focal_length_mm is None
            or round(float(configuration.telescope.focal_length_mm)) == round(float(focal_length_mm))
        )
    ]
    if not chosen:
        asked = f"camera {camera_id!r}" if camera_id else "any camera"
        if focal_length_mm is not None:
            asked += f" at {focal_length_mm:g} mm"
        names = ", ".join(sorted(configuration.name for configuration in every)) or "none"
        raise NotFoundError(
            f"No observatory configuration has {asked}. The configurations are: {names}.",
            details={"camera_id": camera_id, "focal_length_mm": focal_length_mm},
        )
    return chosen


def _file_in_range(path: str, first_file: str | None, last_file: str | None) -> bool:
    """Check a frame's file name against an inclusive range.

    Parameters
    ----------
    path : `str`
        The frame.
    first_file, last_file : `str` or `None`
        The bounds. One that is only digits, such as ``"013"``, is compared
        with the number at the end of the name, and any other as text.

    Returns
    -------
    in_range : `bool`
        Whether the name is inside the range.
    """
    name = Path(path).name
    number = re.search(r"\d*$", Path(path).stem).group()

    def place(bound: str) -> int:
        """Say on which side of a bound the name lies.

        Returns
        -------
        place : `int`
            Below, at or above 0 for a name before, at or after the bound.
        """
        if bound.isdigit() and number:
            return int(number) - int(bound)
        return (name > bound) - (name < bound)

    return (not first_file or place(first_file) >= 0) and (not last_file or place(last_file) <= 0)


def frames_for_selection(
    astrometrics: Any,
    target: Target,
    *,
    kind: str | None = None,
    filter_name: str | None = None,
    first_file: str | None = None,
    last_file: str | None = None,
    since: str | None = None,
    until: str | None = None,
    camera_id: str | None = None,
    focal_length_mm: float | None = None,
) -> list[FrameRecord]:
    """Choose a target's light frames by the app's selection, and check them.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The target.
    kind : `str`, optional
        ``"imaging"`` (default) or ``"spectral"`` frames.
    filter_name : `str`, optional
        Only frames of this filter.
    first_file, last_file : `str`, optional
        Only frames whose file name sorts in this range (``"013"`` means
        frame 013).
    since, until : `str`, optional
        Only frames taken in this time range (ISO times).
    camera_id : `str`, optional
        Only frames of this camera (a full name, an alias or part of one).
    focal_length_mm : `float`, optional
        Only frames taken at this focal length.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The frames, from one camera and one optic, of one kind.

    Raises
    ------
    NotFoundError
        If no frame matches.

    Notes
    -----
    Frames from more than one camera or optic raise `InvalidArgumentError`
    (from ``check_frame_choice``); the message names each group and its count.
    """
    spectral = kind == "spectral"
    query = {
        "filter": filter_name or ("SPEC" if spectral else None),
        "since": since,
        "until": until,
    }
    frames_api = astrometrics.targets.frames
    if camera_id or focal_length_mm is not None:
        chosen: dict[str, FrameRecord] = {}
        for configuration in matching_configurations(astrometrics, camera_id, focal_length_mm):
            for frame in frames_api.query(target, configuration=configuration, **query):
                chosen.setdefault(frame.path, frame)
        frames = list(chosen.values())
    else:
        frames = list(frames_api.query(target, **query))
    frames = [
        frame
        for frame in frames
        if frame.is_spectral == spectral
        and frame.capture.started_at is not None
        and _file_in_range(frame.path, first_file, last_file)
    ]
    frames.sort(key=lambda frame: frame.capture.started_at)
    if not frames:
        raise NotFoundError(
            f"No {'spectral' if spectral else 'imaging'} light frames of {target.id!r} match that selection.",
            details={"target": target.id},
        )
    return check_frame_choice(frames, target)


def _stack_of_configuration(target: Target, configuration: ObservatoryConfiguration) -> Any | None:
    """Find the target's one image stack of an observatory configuration.

    A stack records the configuration its frames share
    (``configuration_id``).

    Parameters
    ----------
    target : `Target`
        The target.
    configuration : `ObservatoryConfiguration`
        The equipment.

    Returns
    -------
    stack : `Stack` or `None`
        The one matching stack with a file, or `None` when there is no match
        or more than one.
    """
    recorded = [stack for stack in imaging_stacks(target) if stack.stacked_image]
    by_id = [stack for stack in recorded if stack.configuration_id == configuration.id]
    return by_id[0] if len(by_id) == 1 else None


def stack_for_equipment(
    astrometrics: Any, target: Target, camera_id: str | None, focal_length_mm: float | None
) -> Any:
    """Find the target's one imaging stack of a camera and an optic.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The target.
    camera_id : `str` or `None`
        The camera: a full name, an alias or part of one.
    focal_length_mm : `float` or `None`
        The optic's focal length in millimeters.

    Returns
    -------
    stack : `Stack`
        The stack's record.

    Raises
    ------
    InvalidArgumentError
        If neither is given, or no stack or more than one matches. The
        message and ``details["configurations"]`` list the target's stacks.
    """
    known = known_configurations(astrometrics)
    keys = sorted(
        stack_setup(recorded, known).key for recorded in imaging_stacks(target) if recorded.stacked_image
    )
    details = {"target": target.id, "configurations": keys}
    if not camera_id and focal_length_mm is None:
        raise InvalidArgumentError(
            "Give a camera, a focal length or both to choose a stack.", details=details
        )
    asked = f"camera {camera_id!r}" if camera_id else "any camera"
    if focal_length_mm is not None:
        asked += f" at {focal_length_mm:g} mm"
    try:
        configurations = matching_configurations(astrometrics, camera_id, focal_length_mm)
    except NotFoundError:
        configurations = []
    stacks: dict[str, Any] = {}
    for configuration in configurations:
        stack = _stack_of_configuration(target, configuration)
        if stack is not None:
            stacks.setdefault(stack.stacked_image, stack)
    if len(stacks) == 1:
        return next(iter(stacks.values()))
    if stacks:
        raise InvalidArgumentError(
            f"Target {target.id!r} has more than one stack for {asked}: "
            f"{', '.join(sorted(stack_setup(stack, known).key for stack in stacks.values()))}. "
            "Give both the camera and the focal length.",
            details=details,
        )
    raise InvalidArgumentError(
        f"Target {target.id!r} has no stack for {asked}. Its configurations are: "
        f"{', '.join(keys) or 'none recorded (stack the target first)'}.",
        details=details,
    )
