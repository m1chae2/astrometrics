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

from collections.abc import Sequence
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


class FrameMeasurementsTransfer(_CamelCaseTransfer):
    """What the library measured from one frame's pixels.

    A value that was not measured is `None`.
    """

    background_level: float | None = None
    background_level_method: int | None = None
    saturated_pixel_fraction: float | None = None
    saturated_pixel_fraction_limit_adu: float | None = None
    measured_fwhm_px: float | None = None
    registration_fwhm_x_px: float | None = None
    registration_weighted_fwhm_px: float | None = None
    registration_roundness: float | None = None
    registration_quality: float | None = None
    registration_background_level: float | None = None
    registration_rotation_deg: float | None = None
    registration_star_count: int | None = None
    registration_dx_px: float | None = None
    registration_dy_px: float | None = None


class FrameTransfer(_CamelCaseTransfer):
    """One raw photograph and its settings (like gain and exposure)."""

    path: str
    filter: str = "None"
    role: str = "LIGHT"
    gain: int | None = None
    offset: int = 0
    exposure_s: float = 1.0
    timestamp: float | None = None
    camera: str = "Unknown"
    telescope: str = "Unknown"
    date: str = "Unknown"
    pier_side: str | None = None
    airmass: float | None = None
    altitude_deg: float | None = None
    azimuth_deg: float | None = None
    pixel_scale_arcsec: float | None = None
    focal_length_mm: float | None = None
    configuration_id: str | None = None
    binning: int | None = None
    sensor_temperature_c: float | None = None
    focuser_position: int | None = None
    focuser_temperature_c: float | None = None
    file_size: int | None = None
    file_modified_ns: int | None = None
    header_fields_version: int | None = None
    quality_measured_file_size: int | None = None
    quality_measured_file_modified_ns: int | None = None
    quality_measured_metric_set: str | None = None
    measurements: FrameMeasurementsTransfer = Field(default_factory=FrameMeasurementsTransfer)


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
    major_axis_arcmin: float | None = None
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
    measured = frame.measurements
    return FrameTransfer(
        path=frame.path,
        filter=frame.filter.value,
        role=frame.role,
        gain=frame.gain,
        offset=frame.offset,
        exposure_s=frame.exposure_s,
        timestamp=frame.timestamp,
        camera=frame.camera,
        telescope=frame.telescope,
        date=frame.date,
        pier_side=frame.pier_side,
        airmass=frame.airmass,
        altitude_deg=frame.altitude_deg,
        azimuth_deg=frame.azimuth_deg,
        pixel_scale_arcsec=frame.pixel_scale_arcsec,
        focal_length_mm=frame.focal_length_mm,
        configuration_id=frame.configuration_id,
        binning=frame.binning,
        sensor_temperature_c=frame.sensor_temperature_c,
        focuser_position=frame.focuser_position,
        focuser_temperature_c=frame.focuser_temperature_c,
        file_size=frame.file_size,
        file_modified_ns=frame.file_modified_ns,
        header_fields_version=frame.header_fields_version,
        quality_measured_file_size=frame.quality_measured_file_size,
        quality_measured_file_modified_ns=frame.quality_measured_file_modified_ns,
        quality_measured_metric_set=frame.quality_measured_metric_set,
        measurements=FrameMeasurementsTransfer(
            background_level=measured.background_level,
            background_level_method=measured.background_level_method,
            saturated_pixel_fraction=measured.saturated_pixel_fraction,
            saturated_pixel_fraction_limit_adu=measured.saturated_pixel_fraction_limit_adu,
            measured_fwhm_px=measured.measured_fwhm_px,
            registration_fwhm_x_px=measured.registration_fwhm_x_px,
            registration_weighted_fwhm_px=measured.registration_weighted_fwhm_px,
            registration_roundness=measured.registration_roundness,
            registration_quality=measured.registration_quality,
            registration_background_level=measured.registration_background_level,
            registration_rotation_deg=measured.registration_rotation_deg,
            registration_star_count=measured.registration_star_count,
            registration_dx_px=measured.registration_dx_px,
            registration_dy_px=measured.registration_dy_px,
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
    major_axis = catalog.major_axis if catalog is not None else None
    return TargetTransfer(
        id=target.id,
        common_name=target.name,
        ra=ra,
        dec=dec,
        position_unverified=target.sky_unverified,
        simbad_object_type=catalog.object_type if catalog is not None else None,
        major_axis_arcmin=None if major_axis is None else float(major_axis.arcmin),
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
