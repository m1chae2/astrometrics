"""Purpose: Stack exactly the frames given into a scratch folder only.

Description: The noise-against-frame-count and each-night's-contribution
measurements compare the library stack with stacks
of some of its frames. Those smaller stacks must never replace the library
stack. `stage.stack_frames` cannot make them, because it always records the
stack on the target, moves frames it finds bad, keeps the previous stack, makes
the preview picture and writes the record that lets the next run skip. This
module stacks a list of frames with the target's normal settings and does
nothing else:

- The frames are copied, so the caller's records are never changed.
- No frame is moved or measured on the target. The set-aside check step is
  left out, because the frames of a subset are frames the library stack already
  kept.
- The stack goes to a path the caller names, in a subset folder
  (``<target's stacks folder>/_subsets/<label>/``). It is never the library
  stack's path, the previous-stack copy, the preview or ``_inputs.json``.
- The target and the target catalog are not given to it, so it cannot change
  them.

A person can delete the ``_subsets`` folder at any time. The next run makes
what it needs again.
"""

import logging
import os
import re
from dataclasses import dataclass
from typing import Any

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.storage import library_files
from astrometricslib.models.target import FrameRecord
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.frame_grouping import frame_is_spectral
from astrometricslib.pipelines.stacking.post_processing.stack_membership import (
    registration_reference_from_diagnostics,
)

logger = logging.getLogger(__name__)

__all__ = [
    "MINIMUM_SUBSET_FRAMES",
    "SUBSET_FOLDER_NAME",
    "SubsetStackOutcome",
    "check_subset_label",
    "stack_frame_subset",
    "stack_stem",
    "subset_output_path",
    "subset_stack_path",
]

# The folder, inside the target's stacks folder, that holds subset stacks.
SUBSET_FOLDER_NAME = "_subsets"

# The fewest frames a subset stack is made from. Sigma-clipping rejection
# compares each pixel with the spread of the same pixel in other frames; with
# three frames one bad value is a third of the sample, and the spread is itself
# barely known. Four is the smallest count where one frame can be rejected and
# the rest still give a spread. A design choice; no data set decided it.
MINIMUM_SUBSET_FRAMES = TunedParameter(
    name="stacking.minimum_subset_frames",
    default=4,
    unit="frames",
    description="Fewest frames a subset stack is made from.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-37",
)

# A label is a file-name piece: letters, digits, dot, underscore and hyphen,
# and it may not start with a dot (so it never names a hidden file or ``..``).
_LABEL_PATTERN = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$")


@dataclass(frozen=True)
class SubsetStackOutcome:
    """What stacking a subset produced.

    Parameters
    ----------
    stack_path : `str` or `None`
        The subset stack, or `None` when the stacker made none.
    diagnostics : `dict`
        What the stacking run reported.
    stack_weight : `str` or `None`
        The Siril weighting mode the subset used.
    crop_offset : `tuple` [`int`, `int`]
        The (columns, rows) trimmed from the stack's left and top edges.
    registration_reference_frame : `str` or `None`
        The frame Siril lined the others up with, when it can be named.
    is_spectral : `bool`
        Whether the frames are spectroscopy frames.
    """

    stack_path: str | None
    diagnostics: dict[str, Any]
    stack_weight: str | None
    crop_offset: tuple[int, int]
    registration_reference_frame: str | None
    is_spectral: bool


def stack_stem(stack_path: str) -> str:
    """Give a stack's file name without its folder and its extension.

    Parameters
    ----------
    stack_path : `str`
        The path of a stack file.

    Returns
    -------
    stem : `str`
        For ``/data/M31_Stacked.fits`` this is ``M31_Stacked``.
    """
    return os.path.splitext(os.path.basename(stack_path))[0]


def check_subset_label(label: str) -> None:
    """Refuse a label that is not safe to use in a file path.

    Parameters
    ----------
    label : `str`
        The subset's label.

    Raises
    ------
    InvalidArgumentError
        If the label is empty, starts with a dot, or holds anything but
        letters, digits, dots, underscores and hyphens.
    """
    if not _LABEL_PATTERN.match(label):
        raise InvalidArgumentError(
            f"The subset label {label!r} must hold only letters, digits, dots, underscores and "
            "hyphens, and may not start with a dot."
        )


def subset_stack_path(library_folder: str, label: str, file_name: str) -> str:
    """Give the path of a subset stack.

    Parameters
    ----------
    library_folder : `str`
        The target's folder of stacks (the folder of its library stack).
    label : `str`
        The subset's label. It names the subset's own folder, so two subsets
        never share a file.
    file_name : `str`
        The stack's file name.

    Returns
    -------
    path : `str`
        ``<library_folder>/_subsets/<label>/<file_name>``.
    """
    check_subset_label(label)
    return os.path.join(library_folder, SUBSET_FOLDER_NAME, label, os.path.basename(file_name))


def subset_output_path(library_folder: str, label: str, output_folder: str | None) -> str:
    """Give a subset stack's path, kept inside ``_subsets``.

    Parameters
    ----------
    library_folder : `str`
        The target's folder of stacks (the folder of its library stack).
    label : `str`
        The subset's label. It names the file.
    output_folder : `str` or `None`
        A folder the caller wants the stack written to. `None` gives the
        default, ``<library_folder>/_subsets/<label>``.

    Returns
    -------
    path : `str`
        The stack's path. Its folder is the default one or a folder inside
        ``<library_folder>/_subsets``.

    Raises
    ------
    InvalidArgumentError
        If the label is unsafe, or the folder (after following links) is not
        inside ``<library_folder>/_subsets``. A subset stack must never land
        among the library's own files.
    """
    check_subset_label(label)
    if output_folder is None:
        return subset_stack_path(library_folder, label, f"{label}.fits")
    allowed = os.path.realpath(os.path.join(library_folder, SUBSET_FOLDER_NAME))
    resolved = os.path.realpath(output_folder)
    try:
        inside = os.path.commonpath([allowed, resolved]) == allowed
    except ValueError:  # paths on different drives
        inside = False
    if not inside:
        raise InvalidArgumentError(
            f"The subset stack's output folder {output_folder!r} must be inside {allowed!r}, so a "
            "subset stack can never replace a library file."
        )
    return os.path.join(resolved, f"{label}.fits")


def stack_frame_subset(
    target_id: str,
    frames: list[FrameRecord],
    output_path: str,
    *,
    configuration: Any,
    drivers: Drivers | None = None,
    job_id: str | None = None,
    log_file: str | None = None,
    trim_edges: bool = True,
    reference_frame_path: str | None = None,
) -> SubsetStackOutcome:
    """Stack the given frames into ``output_path`` and change nothing else.

    The stack uses the target's normal settings: the configured rejection and
    weighting, the automatic weighting of frames with different exposure
    lengths, exposure groups, and the trim of noisy edges when turned on.

    Parameters
    ----------
    target_id : `str`
        The target's id. It names Siril's work folder, together with the
        output file's name without its extension. That name is the subset's
        label, so the work folder of one subset is never the library stack's
        or another subset's. Two jobs with the same label are refused by
        `target_stack_guard.subset_job_guard`.
    frames : `list` [`FrameRecord`]
        The frames to stack, all of one camera. They are copied.
    output_path : `str`
        The full path of the subset stack. Its folder is made if needed. The
        caller makes sure it is not the library stack's path.
    configuration : `AppConfiguration`
        The settings to read (the weighting mode and the edge trim).
    drivers : `Drivers`, optional
        The stacking program to use. Left out, it is Siril.
    job_id : `str`, optional
        The tracked job this stack runs under, for the stacker's progress.
    log_file : `str`, optional
        Where to write Siril's log.
    trim_edges : `bool`, optional
        Whether to trim the noisy edges when the setting asks for it. Left
        `True`, the subset is trimmed like the library stack. Two stacks
        that will be subtracted (the half stacks of the odd–even difference
        noise) pass `False`, so both keep the pixel grid of the registration
        reference frame and their pixels line up.
    reference_frame_path : `str`, optional
        The frame the others are lined up with. Left `None`, the stacker
        chooses its own. The odd–even difference noise passes the library
        stack's reference, so a half cannot choose another one.

    Returns
    -------
    outcome : `SubsetStackOutcome`
        The subset stack's path (`None` when none was made) and what the run
        reported.

    Raises
    ------
    InvalidArgumentError
        If there are fewer than `MINIMUM_SUBSET_FRAMES` frames, or the output
        path is not absolute.
    """
    from astrometricslib.pipelines.shared.camera_selection import ensure_single_camera
    from astrometricslib.pipelines.shared.optic_selection import ensure_single_optic
    from astrometricslib.pipelines.stacking.stack_runner import run_stack
    from astrometricslib.pipelines.stacking.stack_settings import (
        choose_weight_for_frames,
        trim_noisy_stack_edges,
    )

    minimum_subset_frames = resolve(MINIMUM_SUBSET_FRAMES).value

    if len(frames) < minimum_subset_frames:
        raise InvalidArgumentError(
            f"A subset stack needs at least {minimum_subset_frames} frames, but {len(frames)} were given."
        )
    if not os.path.isabs(output_path):
        raise InvalidArgumentError("The subset stack's output path must be absolute.")
    frames_to_stack = [frame.model_copy(deep=True) for frame in frames]
    ensure_single_camera(frames_to_stack)
    ensure_single_optic(frames_to_stack)
    is_spectral = any(frame_is_spectral(frame) for frame in frames_to_stack)
    # The library stack's own helper makes the choice, so a subset is weighted
    # exactly as the library stack is.
    stack_weight = choose_weight_for_frames(frames_to_stack, None, configuration, is_spectral=is_spectral)
    library_files.make_folder(os.path.dirname(output_path), exist_ok=True)
    engine = (drivers or Drivers()).stacking_or_default()
    stacked_path, diagnostics = run_stack(
        engine,
        frames_to_stack,
        target_id,
        output_path,
        log_file,
        is_spectral,
        job_id=job_id,
        drivers=drivers,
        stack_weight=stack_weight,
        **({} if reference_frame_path is None else {"reference_frame_path": reference_frame_path}),
    )
    crop_offset = (
        trim_noisy_stack_edges(stacked_path, configuration, is_spectral=is_spectral) if trim_edges else (0, 0)
    )
    reference = registration_reference_from_diagnostics(diagnostics) if stacked_path else None
    return SubsetStackOutcome(
        stack_path=stacked_path,
        diagnostics=diagnostics,
        stack_weight=stack_weight,
        crop_offset=crop_offset,
        registration_reference_frame=None if reference is None else reference[0],
        is_spectral=is_spectral,
    )
