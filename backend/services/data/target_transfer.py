"""Purpose: Send a target, its stacks and its frames to the app.

Description: The app reads one record for a target (``target:get``), with its
stacks and its frames inside. The library may rename or move the fields of its
own `Target`, `Stack` and `FrameRecord`; the app must not have to follow. So
the backend builds the records it sends here, as `star_transfer.py` does for
stars. The key names (camelCase) are the app's, and the code generator writes
them to ``backendTypes.ts``, where the target is called ``TargetObject``.

A stack record names only the id of its equipment. The camera, the telescope,
the focal length and the setup's short name are looked up in the observatory
configurations, which the caller passes in.
"""

import os
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from astrometricslib import FrameRecord, ObservatoryConfiguration, Stack, Target
from backend.services.coordinate_text import format_position, parse_position
from backend.services.data.kind_links import KindLink, link_for_kind
from backend.services.data.stack_kinds import frames_in_stack, stack_setup


class _CamelCaseTransfer(BaseModel):
    """Base of the transfer records with camelCase key names."""

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel)


class FrameTransfer(_CamelCaseTransfer):
    """One raw photograph of a target: what the Image Viewer counts."""

    path: str
    filter: str = "None"
    exposure_s: float | None = None


class SetAsideFrameTransfer(_CamelCaseTransfer):
    """One frame the stacker moved into an `_excluded` folder, and why."""

    file: str
    path: str
    original_path: str | None = None
    kind: str | None = Field(
        default=None,
        description="clouded, trailed, out_of_focus, off_field, by_hand, or `None` when unknown.",
    )
    reason: str = ""
    exposure_s: float | None = None
    restorable: bool = False
    restore_note: str = Field(default="", description="Why the app cannot put the frame back.")


class StackTransfer(_CamelCaseTransfer):
    """One stacked image of a target, with the equipment it was made with."""

    configuration_key: str = Field(description="The setup's short name, such as ASI533MM@405mm.")
    configuration_id: str | None = None
    camera: str = ""
    telescope: str = ""
    focal_length_mm: float | None = None
    frames_stacked: int | None = Field(
        default=None, description="The frames in the stack, or `None` for a stack with no summary."
    )
    filter: str = ""
    stacked_image: str = ""
    job_id: str = ""
    asteroids: list[dict[str, Any]] = Field(
        default_factory=list, description="The moving objects found with this stack."
    )
    quality: dict[str, Any] = Field(
        default_factory=dict,
        description="The saved summary of each run made on the stack, by pipeline, or `None` where none was.",
    )


class TargetTransfer(_CamelCaseTransfer):
    """The main record for an astronomical target (like a galaxy or nebula)."""

    id: str = ""
    common_name: str = ""
    ra: str = Field(default="", description="Hours, such as 18 53 35.08. Empty when it is not known.")
    dec: str = Field(default="", description="Degrees, such as +33 01 45.03. Empty when it is not known.")
    position_unverified: bool = False
    simbad_object_type: str | None = None
    major_axis_arcmin: float | None = Field(
        default=None,
        description="The length on the sky. Without a width and an angle, the object is drawn as a circle.",
    )
    minor_axis_arcmin: float | None = Field(
        default=None,
        description="The width. Sent only with the angle, and from the same catalog as the length.",
    )
    position_angle_deg: float | None = Field(
        default=None, description="The direction of the length, from north toward east."
    )
    kind: str | None = Field(
        default=None, description="What the object is, in plain words. Absent when it is not known."
    )
    kind_link: KindLink | None = Field(
        default=None, description="The textbook section that explains the kind, when there is one."
    )
    stacks: list[StackTransfer] = Field(default_factory=list)
    exposure_s: float = 0.0
    frames: list[FrameTransfer] = Field(default_factory=list)
    object_type: str = Field(
        default="star",
        description="The kind of sky object this is, read from the target's id.",
    )


def local_time_text(moment: datetime | None) -> str:
    """Write a time as the local time a screen shows.

    Parameters
    ----------
    moment : `datetime.datetime` or `None`
        The time, in UTC as the library keeps it.

    Returns
    -------
    text : `str`
        ``YYYY-MM-DD HH:MM:SS`` in this computer's time zone, or an empty
        string when the time is not known.
    """
    return "" if moment is None else moment.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def frame_to_transfer(frame: FrameRecord) -> FrameTransfer:
    """Build the record the app reads for one frame.

    Parameters
    ----------
    frame : `FrameRecord`
        The library's frame.

    Returns
    -------
    transfer : `FrameTransfer`
        The record to send.
    """
    return FrameTransfer(
        path=frame.path, filter=frame.capture.filter.value, exposure_s=frame.capture.exposure_s
    )


def set_aside_frame_to_transfer(frame: FrameRecord) -> SetAsideFrameTransfer:
    """Build the record the app reads for one set-aside frame.

    Parameters
    ----------
    frame : `FrameRecord`
        A frame with an ``exclusion``.

    Returns
    -------
    transfer : `SetAsideFrameTransfer`
        The record to send. A frame whose original place is not known cannot
        be put back by the app.
    """
    exclusion = frame.exclusion
    original_path = exclusion.original_path if exclusion is not None else None
    return SetAsideFrameTransfer(
        file=os.path.basename(frame.path),
        path=frame.path,
        original_path=original_path,
        kind=exclusion.kind if exclusion is not None else None,
        reason=exclusion.reason if exclusion is not None else "",
        exposure_s=frame.capture.exposure_s,
        restorable=original_path is not None,
        restore_note=(
            "" if original_path is not None else "Nothing records where this frame was. Move it back by hand."
        ),
    )


def stack_to_transfer(stack: Stack, configurations: Sequence[ObservatoryConfiguration]) -> StackTransfer:
    """Build the record the app reads for one stack.

    Parameters
    ----------
    stack : `Stack`
        The library's stack.
    configurations : `Sequence` [`ObservatoryConfiguration`]
        The stored configurations, to look up the stack's equipment.

    Returns
    -------
    transfer : `StackTransfer`
        The record to send.
    """
    setup = stack_setup(stack, configurations)
    return StackTransfer(
        configuration_key=setup.key,
        configuration_id=stack.configuration_id,
        camera=setup.camera,
        telescope=setup.telescope,
        focal_length_mm=setup.focal_length_mm,
        frames_stacked=frames_in_stack(stack),
        filter=stack.filter.value if stack.filter else "",
        stacked_image=stack.stacked_image,
        job_id=stack.job_id or "",
        asteroids=[candidate.model_dump(by_alias=True) for candidate in stack.asteroids],
        quality=stack.quality.model_dump(by_alias=True),
    )


def drawn_axes(target: Target) -> dict[str, float | None]:
    """Give the size and the direction the screens draw a target with.

    Parameters
    ----------
    target : `Target`
        The library's target.

    Returns
    -------
    axes : `dict` [`str`, `float` or `None`]
        ``major_axis_arcmin``, ``minor_axis_arcmin`` and
        ``position_angle_deg``. All three come from one catalog when the
        shape is known. Otherwise the length is SIMBAD's, or `None`, and the
        other two are `None`.
    """
    shape = target._shape
    if shape is not None:
        return {
            "major_axis_arcmin": shape.major_axis_arcmin,
            "minor_axis_arcmin": shape.minor_axis_arcmin,
            "position_angle_deg": shape.position_angle_deg,
        }
    length = target.catalog.major_axis if target.catalog is not None else None
    return {
        "major_axis_arcmin": None if length is None else float(length.arcmin),
        "minor_axis_arcmin": None,
        "position_angle_deg": None,
    }


def target_to_transfer(
    target: Target, configurations: Sequence[ObservatoryConfiguration], *, with_frames: bool = True
) -> TargetTransfer:
    """Build the record the app reads for one target.

    Parameters
    ----------
    target : `Target`
        The library's target.
    configurations : `Sequence` [`ObservatoryConfiguration`]
        The stored configurations, to look up each stack's equipment.
    with_frames : `bool`, optional
        Send the frame records too. The total exposure is sent either way.

    Returns
    -------
    transfer : `TargetTransfer`
        The record to send.
    """
    ra, dec = format_position(target.sky)
    catalog = target.catalog
    kind = target.kind
    return TargetTransfer(
        id=target.id,
        common_name=target.name,
        ra=ra,
        dec=dec,
        position_unverified=target.sky_unverified,
        simbad_object_type=catalog.object_type if catalog is not None else None,
        **drawn_axes(target),
        kind=kind,
        kind_link=link_for_kind(kind),
        stacks=[stack_to_transfer(stack, configurations) for stack in target.stacks],
        exposure_s=target.exposure_s,
        frames=[frame_to_transfer(frame) for frame in target.frames] if with_frames else [],
        object_type=target._designation.value,
    )


def changes_from_app(target: Target, updates: dict[str, Any]) -> dict[str, Any]:
    """Turn the changes the app sends into changes of the library's target.

    Parameters
    ----------
    target : `Target`
        The target as it is now.
    updates : `dict` [`str`, `Any`]
        What the app sent: ``id``, ``common_name`` and the position's texts
        ``ra`` and ``dec``. The app may send only one of the two texts, and
        may send other fields, which are left out.

    Returns
    -------
    changes : `dict` [`str`, `Any`]
        Library field name to new value. A position whose texts are the ones
        the app was given is not a change.
    """
    changes: dict[str, Any] = {}
    if "id" in updates:
        changes["id"] = updates["id"]
    if "common_name" in updates:
        changes["name"] = updates["common_name"]
    known = format_position(target.sky)
    sent = (updates.get("ra", known[0]), updates.get("dec", known[1]))
    if sent != known:
        changes["sky"] = parse_position(*sent)
    return changes
