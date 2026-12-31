"""Thin service adapter managing target metadata and catalog sync.

Delegates all core astronomical and storage operations directly to the
Astrometrics library.
"""

import logging
import os
import sqlite3
from typing import Any, Literal

from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from pydantic import BaseModel, ConfigDict, Field

from astrometricslib import FilterType, Target
from astrometricslib.drivers import existing_stack_path
from astrometricslib.exceptions import AstrometricsError, InvalidArgumentError, NotFoundError
from backend.rpc_answers import (
    AddedFrame,
    FrameGroup,
    FrameHeaderAnswer,
    FrameStatusesAnswer,
    ListedTarget,
    RestoredFrames,
    SentPicture,
    TargetCameraIndex,
)
from backend.services.coordinate_text import parse_position
from backend.services.data.delete_answer import DeleteAnswer, delete_answer
from backend.services.data.deletion_archive import archive_record_before_delete
from backend.services.data.display_turn import frame_display_turn
from backend.services.data.image_paths import (
    COLOR_PICTURE_FILE_ENDING,
    PROCESSED_PICTURE_ENDING,
    resolve_allowed_image,
)
from backend.services.data.image_service import ImageService
from backend.services.data.stack_kinds import (
    default_configuration_id,
    is_spectrum,
    known_configurations,
    stack_setup,
)
from backend.services.data.stack_pictures import judge_by_stacks
from backend.services.data.target_camera_index import build_target_camera_index, camera_identity
from backend.services.data.target_transfer import (
    SetAsideFrameTransfer,
    TargetTransfer,
    changes_from_app,
    frame_to_transfer,
    local_time_text,
    set_aside_frame_to_transfer,
    target_to_transfer,
)
from backend.services.error_logging import log_failure
from backend.services.infrastructure.phone_share import send_file_to_phone
from backend.services.processing.calibration_service import CalibrationService
from backend.services.subject_resolver import SubjectResolver

logger = logging.getLogger(__name__)


class StackPicture(BaseModel):
    """What one stack made of one of the pictures of its setup and filter."""

    state: str = Field(description='"included", "left_out", "not_stacked" or "set_aside".')
    reason: str = Field(default="", description="Why, when the library or the stacking job said.")


class LiveFrameChecks(BaseModel):
    """What the backend adds to the library's frame statuses."""

    live_verdicts: dict[str, str] = Field(
        default_factory=dict,
        description=(
            'By file path, for pictures in no stack yet that have a problem: "clouded", "trailed", '
            '"out_of_focus" or "drifting".'
        ),
    )
    set_aside_offsets: dict[str, float] = Field(
        default_factory=dict,
        description="By file path: the camera offset of each set-aside picture that has one.",
    )
    stack_pictures: dict[str, dict[str, StackPicture]] = Field(
        default_factory=dict,
        description=(
            "By stack file, then by frame path: the pictures of the stack's camera, optic and filter, and "
            "what that stack made of each."
        ),
    )


class ListedStack(BaseModel):
    """One stack of a target, as the file list gives it.

    The file list names every stack whose file is on disk, images and
    spectra alike, so a screen can open any of them.

    Attributes
    ----------
    configuration_key : `str`
        The setup key of the stack, such as ``"ASI533MM@405mm"``.
    configuration_id : `str` or `None`
        The id of the observatory configuration the stack was made with.
    camera : `str`
        The stack's camera.
    focal_length_mm : `int` or `None`
        The stack's focal length in whole millimeters, or `None`.
    filter : `str`
        The filter of the stack's frames (``"None"`` for a camera with no
        filter wheel).
    frames_stacked : `int`
        How many frames went into the stack.
    stacked_image : `str`
        The stacked FITS file, which exists on disk.
    is_spectrum : `bool`
        `True` when the filter is a grating (the stack is a spectrum).
    created_at : `str` or `None`
        When the stack was made (its stacking summary's ``created_at``, as
        an ISO 8601 text), or `None` when it has no stacking summary.
    is_default_configuration : `bool`
        `True` when the stack was made with the default observatory
        configuration.
    has_previous_stack : `bool`
        `True` when the stack it replaced is still kept, so the two can be
        compared.
    """

    model_config = ConfigDict(extra="forbid")

    configuration_key: str
    configuration_id: str | None = Field(default=None)
    camera: str = Field(default="")
    focal_length_mm: int | None = Field(default=None)
    filter: str = Field(default="None")
    frames_stacked: int | None = Field(default=None)
    stacked_image: str
    is_spectrum: bool = Field(default=False)
    created_at: str | None = Field(default=None)
    is_default_configuration: bool = Field(default=False)
    has_previous_stack: bool = Field(default=False)


class ListedFile(BaseModel):
    """One frame of a target, as the file list gives it.

    Attributes
    ----------
    path : `str`
        The frame's file.
    name : `str`
        The file's name.
    camera : `str`
        The camera that took the frame.
    gain : `float` or `None`
        The gain (or ISO) setting, or `None` when not known.
    offset : `float` or `None`
        The camera offset, or `None` when not known.
    exposure_s : `float`
        The exposure in seconds.
    filter : `str`
        The filter name (``"None"`` for no filter).
    date : `str`
        When the frame was taken.
    focal_length_mm : `float` or `None`
        The focal length of the optic in millimeters, or `None` when the
        frame header has none.
    """

    model_config = ConfigDict(extra="forbid")

    path: str
    name: str
    camera: str = Field(default="Unknown")
    gain: float | None = Field(default=None)
    offset: float | None = Field(default=None)
    exposure_s: float = Field(default=1.0)
    filter: str = Field(default="None")
    date: str = Field(default="Unknown")
    focal_length_mm: float | None = Field(default=None)


class TargetFileList(BaseModel):
    """All the files and summary statistics that belong to a single target.

    ``target:get_files`` returns this. ``stacks`` lists every stack of the
    target, newest first.
    """

    model_config = ConfigDict(extra="forbid")

    files: list[ListedFile] = Field(default_factory=list)
    total_exposure: float = Field(default=0.0, ge=0.0)
    exposure_counts: dict[str, int] = Field(default_factory=dict)
    stacks: list[ListedStack] = Field(default_factory=list)


def _check_belongs(path: str, target: Target) -> None:
    """Refuse a file that is not one of a target's frames or stacks.

    The app may read the header of a target's own files only.

    Parameters
    ----------
    path : `str`
        The file.
    target : `Target`
        The target it must belong to.

    Raises
    ------
    InvalidArgumentError
        If the file is not one of the target's frames or stacks.
    """
    belongs = any(frame.path == path for frame in target.frames) or path in (
        stack.stacked_image for stack in target.stacks
    )
    if not belongs:
        raise InvalidArgumentError(
            f"Path {path} does not belong to target {target.id}", details={"path": path}
        )


SAME_OBJECT_RADIUS = 1.0 * u.arcmin
"""A target this close to where a name points is that object under another
name. Catalogs agree far better than this, and neighbors such as M 42 and M 43
are several times farther apart."""


class TargetLookup(BaseModel):
    """What a typed name means, before a target is made of it."""

    target_id: str | None = Field(
        default=None, description="The library target the name means. `None` when there is none."
    )
    found: bool = Field(
        default=False,
        description="Whether a target can be made from the name alone: its position is known or it moves.",
    )


class TargetService:
    """Thin service layer orchestrating Target CRUD and catalog queries.

    Strictly delegates all business logic and FITS directory scanning to
    astrolib high-level interfaces.
    """

    #: Told about target reads and put-backs (see `__init__`). A class-level
    #: `None` keeps a service built without `__init__` (in tests) working.

    def __init__(self, config: Any, astrometrics: Any = None) -> None:
        """Initialize TargetService.

        Wires it to the high-level interface library high-level interface.

        Parameters
        ----------
        config : `Any`
            Application configuration instance providing datastore paths.
        astrometrics : `Any`, optional
            The Astrometrics facade. Injected for testability or loaded
            on-demand if omitted.
        """
        self.config = config
        if astrometrics is None:
            from astrometricslib import Astrometrics

            self.astrometrics = Astrometrics(config)
        else:
            self.astrometrics = astrometrics
        self.subjects = SubjectResolver(self.astrometrics)
        self.image_service = ImageService(target_service=self)

    def get_all_targets_list(self) -> list[ListedTarget]:
        """Return a summarized catalog list of all registered targets.

        Each entry contains the target ID and its image paths.

        Returns
        -------
        result : `list` of `dict`
            Summarized entries with ``id`` and ``stacks`` (the file of each
            stack of the target).
        """
        targets = self.get_targets()
        return [
            {
                "id": target.id,
                "stacks": [stack.stacked_image for stack in target.stacks if stack.stacked_image],
            }
            for target in targets
        ]

    def reindex_library(self, prune_missing: bool = False) -> Any:
        """Bring every target's frame list up to date with the frames folder.

        The library scans each target folder under the frames folder's
        ``lights`` folder, creates a target for a folder that has none, and
        saves each target as it finishes. It also reads again the header of
        each known frame whose file changed, or whose record was made before
        a header field (such as the ISO) was added. An unchanged, up-to-date
        frame is not opened. Run inside a job (``running_as_job``), the job's
        progress counts the target folders.

        Parameters
        ----------
        prune_missing : `bool`, optional
            Also drop records of files that no longer exist.

        Returns
        -------
        report : `ReindexReport`
            The paths of the frames added, read again and removed.
        """
        return self.astrometrics.targets.frames.reindex(prune_missing=prune_missing)

    def get_targets(self, target_id: str | None = None) -> Any:
        """Unified targets getter.

        Delegates directly to the high-level interface.

        Parameters
        ----------
        target_id : `str`, optional
            The target to return. All targets when omitted.

        Returns
        -------
        result : `Any`
            Target(s) matching ``target_id``, or all targets if `None`.
        """
        if target_id:
            return self.astrometrics.targets.get(target_id)
        return list(self.astrometrics.targets.query())

    def get_camera_index(self) -> TargetCameraIndex:
        """Summarize which camera took each target's frames, and when.

        Returns
        -------
        index : `dict`
            The configured cameras with how many targets each imaged, and
            per target the newest light-frame time and per-camera frame
            counts. See `build_target_camera_index`.
        """
        return build_target_camera_index(
            self.astrometrics.targets.query(),
            list(self.astrometrics.config.get_available_cameras()),
            camera_identity,
        )

    def lookup_target(self, name: str) -> TargetLookup:
        """Say which library target a name means, or whether it is known.

        It writes nothing. A name the library does not have may be looked up
        in SIMBAD.

        Parameters
        ----------
        name : `str`
            The typed name.

        Returns
        -------
        answer : `TargetLookup`
            The target of that name, common name or position, if any.

        Raises
        ------
        InvalidArgumentError
            If the name is empty.
        """
        wanted = (name or "").strip()
        if not wanted:
            raise InvalidArgumentError("Required parameter 'name' is missing")
        targets = self.astrometrics.targets
        known = targets.get(wanted)
        if known is not None:
            return TargetLookup(target_id=known.id, found=True)
        # A planet or a comet has no fixed position, and needs none.
        if str(Target(id=wanted)._designation) in ("solar_system", "comet"):
            return TargetLookup(found=True)
        place = targets.resolve(wanted)
        if place is None:
            return TargetLookup()
        if place.source == "target":
            return TargetLookup(target_id=place.target.id, found=True)
        near = targets.query(
            near=SkyCoord(place.ra_deg, place.dec_deg, unit="deg"),
            radius=SAME_OBJECT_RADIUS,
            order_by="separation",
            limit=1,
        )
        return TargetLookup(target_id=near[0].id if len(near) else None, found=True)

    def create_target(
        self, target_id: str | None = None, ra: str | None = None, dec: str | None = None
    ) -> Target:
        """Create a target, find its frames on disk, and save it.

        Parameters
        ----------
        target_id : `str`
            The new target's name.
        ra, dec : `str`, optional
            Its position. The library looks it up when omitted.

        Returns
        -------
        result : `Target`
            The new target.

        Raises
        ------
        InvalidArgumentError
            If ``target_id`` is missing, or the position cannot be read.

        Notes
        -----
        A name the library already has raises its `ConflictError`.
        """
        if target_id is None:
            raise InvalidArgumentError("Required parameter 'target_id' is missing")
        # Read first: a bad position must not leave a target behind.
        sky = parse_position(ra or "", dec or "") if ra or dec else None
        return self.astrometrics.targets.create(target_id, sky=sky)

    def _transfer(self, target: Target) -> TargetTransfer:
        """Build the record the app reads for a target.

        Returns
        -------
        transfer : `TargetTransfer`
            The record to send.
        """
        return target_to_transfer(target, known_configurations(self.astrometrics))

    def send_targets(
        self, target_id: str | None = None, detail: Literal["full", "summary"] = "full"
    ) -> TargetTransfer | list[TargetTransfer] | None:
        """Answer ``target:get``: one target, or all, as the app reads them.

        Parameters
        ----------
        target_id : `str`, optional
            The target to send. All targets when omitted.
        detail : `str`, optional
            ``"full"`` (default) sends each target with all its frame
            records. ``"summary"`` sends each target with an empty frame
            list; everything else, the total exposure included, is the same.
            A list that shows targets by name and picture needs only the
            summary, which is about a fifth of the size on a library of
            thousands of frames.

        Returns
        -------
        transfer : `TargetTransfer`, `list` or `None`
            The target, `None` when there is none with that id, or every
            target.

        Raises
        ------
        InvalidArgumentError
            If ``detail`` is neither ``"full"`` nor ``"summary"``.
        """
        if detail not in ("full", "summary"):
            raise InvalidArgumentError('detail must be "full" or "summary".', details={"detail": detail})
        found = self.get_targets(target_id)
        if found is None:
            return None
        configurations = known_configurations(self.astrometrics)
        if target_id:
            return target_to_transfer(found, configurations, with_frames=detail == "full")
        return [target_to_transfer(target, configurations, with_frames=detail == "full") for target in found]

    def send_new_target(
        self, target_id: str, ra: str | None = None, dec: str | None = None
    ) -> TargetTransfer:
        """Answer ``target:create``: make a target and send it.

        Parameters
        ----------
        target_id : `str`
            The new target's name.
        ra, dec : `str`, optional
            Its position. Looked up when omitted.

        Returns
        -------
        transfer : `TargetTransfer`
            The new target.
        """
        return self._transfer(self.create_target(target_id, ra, dec))

    def add_target_data(self, target_id: str, image_file: str) -> AddedFrame:
        """Add a captured frame file to a target, and measure it.

        The library decides what the file is. A FITS file is added as a
        light frame. A finished picture (such as a ``.jpg`` or ``.png``) is
        refused: a target shows only the pictures made from its stacks. A
        target that does not exist yet is created first.

        Returns
        -------
        result : `dict`
            ``{"status": "success"}``, plus ``frame`` (a `FrameTransfer`)
            when a FITS file was added.

        Raises
        ------
        InvalidArgumentError
            If ``image_file`` is neither a path nor an object with a
            ``path`` attribute, or is a finished picture.
        """
        path = image_file if isinstance(image_file, str) else getattr(image_file, "path", None)
        if not isinstance(path, str):
            raise InvalidArgumentError(
                "The image file must be a file path.", details={"target_id": target_id}
            )

        target = self.astrometrics.targets.get(target_id)
        if not target:
            target = self.astrometrics.targets.create(target_id)

        added = self.astrometrics.targets.frames.add(target, [path])
        frame = next((frame for frame in target.frames if frame.path == path), None)
        if frame is None and len(added):
            frame = added[0]
        return {"status": "success", "frame": None if frame is None else frame_to_transfer(frame)}

    def send_to_phone(self, target_id: str, picture_path: str | None = None) -> SentPicture:
        """Send the JPEG that goes with a chosen picture to the user's phone.

        Each stretched FITS picture of a stack has a JPEG beside it:
        ``<stack>_preview.jpg`` for the processed picture and
        ``<stack>_color_preview.jpg`` for the color one. See
        `send_file_to_phone` for how it reaches the phone and what it
        raises when no phone link works.

        Parameters
        ----------
        target_id : `str`
            The target whose picture to send, such as ``"M 57"``.
        picture_path : `str`, optional
            The stretched FITS picture on screen, as ``images:list_pictures``
            gives it. It must be inside the library folders. When omitted,
            the target's newest picture is used.

        Returns
        -------
        result : `dict`
            ``path`` (the file sent), ``method`` (always ``"gsconnect"``)
            and the phone's ``device`` name.

        Raises
        ------
        InvalidArgumentError
            If ``picture_path`` is outside the library folders or is not a
            stretched FITS picture.
        NotFoundError
            If the target does not exist or has no picture, or the JPEG
            beside the picture is missing from the disk.
        """
        target = self.astrometrics.targets.get(target_id)
        if not target:
            raise NotFoundError(f"No target named {target_id!r}.")
        if picture_path is None:
            pictures = self.image_service.list_pictures(target_id)
            if not pictures:
                raise NotFoundError(f"{target_id} has no picture to send.")
            picture_path = pictures[0]["path"]
        resolved = resolve_allowed_image(picture_path, self.config)
        if resolved.endswith(COLOR_PICTURE_FILE_ENDING):
            path = resolved[: -len(".fits")] + ".jpg"
        elif resolved.endswith(PROCESSED_PICTURE_ENDING + ".fits"):
            path = resolved[: -len(PROCESSED_PICTURE_ENDING + ".fits")] + "_preview.jpg"
        else:
            raise InvalidArgumentError(
                "The picture must be a stack's processed or color FITS picture.",
                details={"picture_path": picture_path},
            )
        if not os.path.isfile(path):
            raise NotFoundError(f"The JPEG picture for {target_id} is missing.", details={"path": path})
        return {"path": path, "method": "gsconnect", "device": send_file_to_phone(path)}

    def refresh_target_images(self, target: Target, prune_missing: bool = False) -> None:
        """Force a library rescan on the FITS directory catalog.

        Refreshes the target's frame entries.
        """
        try:
            self.astrometrics.targets.frames.reindex(target, prune_missing=prune_missing)
        except (AstrometricsError, sqlite3.Error, OSError) as e:
            logger.warning("Failed to refresh images for %s: %s", target.id, e)

    def update_target(self, target_id: str, updates: dict[str, Any]) -> TargetTransfer | None:
        """Update specific attributes on a target by ID.

        Returns
        -------
        result : `TargetTransfer` or `None`
            The updated target as the app reads it, or `None` if not found.
        """
        target = self.astrometrics.targets.get(target_id)
        if not target:
            return None
        # The library trusts a typed position (it clears ``sky_unverified``).
        changes = changes_from_app(target, updates)
        return self._transfer(self.astrometrics.targets.update(target, **changes))

    def delete_target(self, target_id: str, token: str | None = None) -> DeleteAnswer | None:
        """Delete a target with its results, or list what would go with it.

        Its frame files stay on disk.

        Parameters
        ----------
        target_id : `str`
            The target's id.
        token : `str`, optional
            The token of the list the app showed. Without one, a target with
            stacks or star results is only listed.

        Returns
        -------
        answer : `DeleteAnswer` or `None`
            What was deleted, or what would be. `None` when there is no such
            target.
        """
        target = self.astrometrics.targets.get(target_id)
        if target is None:
            return None
        library_path, record = self.config.get_library_path(), target.model_dump(by_alias=True)
        if token is not None:
            archive_record_before_delete(library_path, "target", target.id, record)
        result = self.astrometrics.targets.delete(target, token=token)
        if token is None and result.outcome == "deleted":
            archive_record_before_delete(library_path, "target", target.id, record)
        return delete_answer(result)

    def get_file_list(self, target_id: str) -> TargetFileList:
        """Return a formatted catalog file list with all frame details.

        Returns
        -------
        result : `dict`
            Dictionary with ``files``, ``total_exposure`` and ``stacks``
            (every stack of the target, images and spectra, whose file is on
            disk, newest first; see `ListedStack`) keys.
        """
        target = self.get_targets(target_id)
        if not target:
            return {"files": [], "total_exposure": 0, "stacks": []}

        files = []
        for frame in target.frames:
            capture = frame.capture
            filter_str = capture.filter.name if capture.filter != FilterType.NONE else "None"
            files.append({
                "path": frame.path,
                "name": os.path.basename(frame.path),
                "camera": capture.camera,
                "gain": capture.gain,
                "offset": capture.offset,
                "exposure_s": capture.exposure_s,
                "filter": filter_str,
                "date": local_time_text(frame.capture.started_at),
                "focal_length_mm": capture.focal_length_mm,
            })

        return {
            "files": files,
            "total_exposure": target.exposure_s,
            "stacks": self._listed_stacks(target),
        }

    def _listed_stacks(self, target: Any) -> list[dict]:
        """List every stack of a target, newest first.

        Only stacks whose file is on disk are listed, so opening one never
        asks for a missing file. A stack with no stacking summary counts as
        older than any with one, and of two equally old stacks the one
        recorded later comes first.

        Parameters
        ----------
        target : `Target`
            The target.

        Returns
        -------
        stacks : `list` [`dict`]
            One `ListedStack` entry (by its aliases) for each stack.
        """
        configurations = known_configurations(self.astrometrics)
        default_id = default_configuration_id(self.astrometrics)
        listed: list[tuple[Any, Any]] = []
        # Walked last to first, so of two equally old stacks the one
        # recorded later stays first.
        for stack in reversed(list(target.stacks)):
            path = self._existing_stack_path(stack.stacked_image)
            if not path:
                continue
            setup = stack_setup(stack, configurations)
            focal_length = setup.focal_length_mm
            created_at = stack.created_at
            entry = ListedStack(
                configuration_key=setup.key,
                configuration_id=stack.configuration_id,
                camera=setup.camera,
                focal_length_mm=None if focal_length is None else round(float(focal_length)),
                filter=stack.filter or "",
                frames_stacked=stack.frames_stacked,
                stacked_image=path,
                is_spectrum=is_spectrum(stack, configurations),
                created_at=None if created_at is None else created_at.isoformat(),
                is_default_configuration=bool(default_id) and stack.configuration_id == default_id,
                # A restack keeps the stack it replaced in `_previous`
                # (see `processing.stacking.compare`).
                has_previous_stack=os.path.isfile(
                    os.path.join(os.path.dirname(path), "_previous", os.path.basename(path))
                ),
            )
            listed.append((created_at, entry))
        # The sort is stable, so equally old stacks keep the walked order.
        listed.sort(key=lambda item: item[0].timestamp() if item[0] else float("-inf"), reverse=True)
        return [entry.model_dump() for _, entry in listed]

    def get_frame_statuses(self, target_id: str) -> FrameStatusesAnswer:
        """Say what state each frame of a target is in, for the File Browser.

        The library decides each state (`targets.frames.get_statuses`):
        ``included``, ``not_stacked`` or ``set_aside`` (moved into an
        `_excluded` folder). Each frame is then judged by the
        stack of its own camera, optic and filter
        (`stack_pictures.judge_by_stacks`), so ``not_stacked`` means that
        stack does not have it, and ``left_out`` that its run left it out. A
        picture that is not stacked yet and that the check of each new picture
        found a problem with is named in ``live_verdicts``. The camera offset
        of the set-aside pictures is in ``set_aside_offsets``.

        Parameters
        ----------
        target_id : `str`
            The target's id.

        Returns
        -------
        report : `dict`
            ``frames`` (each with ``path``, ``name``, ``state``, ``kind``,
            ``reason``, ``date``, ``exposure_s``, ``elongation``,
            ``original_path``, ``restorable`` and ``restore_note``),
            ``stacked_at``, the time of the latest stack file in seconds since
            1970, or `None`, and the fields of `LiveFrameChecks`.

        Notes
        -----
        A target that is not in the library raises the library's
        `NotFoundError`.
        """
        target = self.subjects.target(target_id)
        report = self.astrometrics.targets.frames.get_statuses(target).model_dump()
        report = judge_by_stacks(self.astrometrics, target, report, self._existing_stack_path)
        problems = {
            frame.path: frame.quality.verdict
            for frame in target.frames
            if frame.quality.verdict not in (None, "good")
        }
        report["live_verdicts"] = {
            frame["path"]: problems[frame["path"]]
            for frame in report["frames"]
            if frame["state"] == "not_stacked" and frame["path"] in problems
        }
        report["set_aside_offsets"] = {}
        if any(frame["state"] == "set_aside" for frame in report["frames"]):
            report["set_aside_offsets"] = {
                frame.path: frame.capture.offset
                for frame in self.astrometrics.targets.frames.query(target, status="excluded").items
                if frame.capture.offset is not None
            }
        return report

    def put_back_frames(self, target_id: str, paths: list[str]) -> RestoredFrames:
        """Move set-aside frames back into a target, where they stay.

        Parameters
        ----------
        target_id : `str`
            The target's id.
        paths : `list` [`str`]
            The set-aside frames to move back, as ``get_frame_statuses``
            lists them.

        Returns
        -------
        result : `dict`
            ``restored``, the original paths of the frames that went back.
            A frame that could not be moved is not in the list.

        """
        frames_api = self.astrometrics.targets.frames
        excluded = frames_api.query(self.subjects.target(target_id), status="excluded")
        restored = frames_api.restore([frame for frame in excluded if frame.path in set(paths)])
        return {"restored": [frame.path for frame in restored]}

    def get_set_aside_frames(self, target: str) -> list[SetAsideFrameTransfer]:
        """List the frames the stacker set aside for a target, with reasons.

        Parameters
        ----------
        target : `str`
            The target's id.

        Returns
        -------
        frames : `list` [`SetAsideFrameTransfer`]
            One entry per frame in the target's `_excluded` folders.
        """
        frames = self.astrometrics.targets.frames.query(self.subjects.target(target), status="excluded")
        return [set_aside_frame_to_transfer(frame) for frame in frames]

    def _existing_stack_path(self, recorded_path: str | None) -> str | None:
        """Return a recorded stack path only if the file is on disk.

        The library's rule (`astrometricslib.drivers.existing_stack_path`)
        also finds a stack that an old record names under ``lights/``.

        Parameters
        ----------
        recorded_path : `str` or `None`
            The stack path saved in the target record.

        Returns
        -------
        path : `str` or `None`
            A path that exists, or `None` if there is no such stack.
        """
        get_stacks_path = getattr(getattr(self, "config", None), "get_stacks_path", None)
        stacks_path = str(get_stacks_path()) if callable(get_stacks_path) else None
        return existing_stack_path(recorded_path, stacks_path)

    def get_frame_stats_grouped(self, target_id: str, camera: str | None = None) -> list[FrameGroup]:
        """Calculate exposure specs grouped by filter, with calibration status.

        Returns
        -------
        result : `list`
            Grouped exposure statistics, empty if the target is not
            found.
        """
        target = self.astrometrics.targets.get(target_id)
        if not target:
            return []
        return CalibrationService(self.astrometrics).frame_groups(target, camera)

    def save_target(self, target: Target) -> None:
        """Save the changes a pipeline made to a target.

        `targets.update` with no changes writes the target only when it
        differs from what was read or last saved.

        Raises
        ------
        AstrometricsError
            Re-raised after logging if the library refuses the save.
        sqlite3.Error
            Re-raised after logging if the database write fails.
        OSError
            Re-raised after logging if a file cannot be written.
        """
        try:
            self.astrometrics.targets.update(target)
        except (AstrometricsError, sqlite3.Error, OSError) as error:
            log_failure(logger, error, "Failed to save target %s", target.id)
            raise

    def read_saved_target(self, target_id: str) -> Target | None:
        """Read one target's saved record straight from storage.

        Memory is not used, so this shows what another program would see
        after a save.

        Returns
        -------
        target : `Target` or `None`
            The stored target, or `None` if nothing is stored under that id.
        """
        return self.astrometrics.targets.get(target_id)

    def save_targets(self) -> None:
        """Answer the app's "save" request; there is nothing left to save.

        The library saves a target whenever it changes it (a create, an
        update, a frame scan, a pipeline run), so no change waits for this.
        """
        logger.debug("Targets are saved as they change; nothing to save.")

    def get_frame_header(self, frame_path: str, target_id: str | None = None) -> FrameHeaderAnswer:
        """Read a frame's FITS header and the turn that shows it as the stack.

        The header is written here as text cards.

        Parameters
        ----------
        frame_path : `str`
            The FITS file.
        target_id : `str`, optional
            The target the file must belong to (one of its frames or stacks).
            Left out, the file must be inside the library folders or the
            scratch folder, and no turn is worked out.

        Returns
        -------
        result : `dict`
            ``entries``, the FITS header cards of the frame (each with
            ``key``, ``value`` and ``comment``), and ``display_turn``, the
            quarter turn (0, 90, 180 or 270 degrees, clockwise) the viewer
            shows the frame with so it looks the same way round as the
            target's stack (`frame_display_turn`; 0 without a target). Empty
            entries and no turn when the file is no longer on disk: a stack
            that was moved or deleted is a normal state for a target record,
            not a server error (a server error would be logged and shown as
            a failed request every time the target is opened).

        Notes
        -----
        An unknown ``target_id`` raises the library's `NotFoundError`. A file
        that does not belong to the target, or, with no target, a file outside
        the allowed folders raises `InvalidArgumentError`.
        """
        target = None
        if target_id is None:
            frame_path = resolve_allowed_image(frame_path, self.config)
        else:
            target = self.subjects.target(target_id)
            _check_belongs(frame_path, target)
        try:
            header = fits.getheader(frame_path, memmap=False)
        except FileNotFoundError:
            logger.debug("Frame file %s is missing, returning an empty header", frame_path)
            return {"entries": [], "display_turn": 0}
        entries = [
            {"key": key, "value": str(header[key]), "comment": str(header.comments[key] or "")}
            for key in header.keys()
            if key
        ]
        turn = 0 if target is None else frame_display_turn(target, frame_path)
        return {"entries": entries, "display_turn": turn}

    def refresh_target_images_by_id(self, target_id: str, prune_missing: bool = False) -> None:
        """RPC wrapper to trigger frame scans on a target.

        The target is identified by its ID string.
        """
        logger.info(
            "Starting single-target reindex for target '%s' (prune_missing=%s)", target_id, prune_missing
        )
        target = self.astrometrics.targets.get(target_id)
        if target:
            old_count = len(target.frames)
            self.astrometrics.targets.frames.reindex(target, prune_missing=prune_missing)
            new_count = len(target.frames)
            logger.info(
                "Reindex complete for target '%s'. Frames before: %s, after: %s",
                target_id,
                old_count,
                new_count,
            )
