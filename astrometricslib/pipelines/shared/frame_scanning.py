"""Tools for finding and reading image files.

This module scans folders to find telescope images (FITS files) and reads
the basic information saved inside them (like camera temperature or exposure
time).
"""

import filecmp
import logging
import os
import re
from datetime import UTC, datetime
from typing import Any

from astrometricslib._internal.drivers.camera_profile_store import (
    record_name_for_camera,
    resolve_camera_profile,
)
from astrometricslib._internal.drivers.filter_detection import get_filter_type
from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, read_header
from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import AstrometricsError
from astrometricslib.foundation.observatory_site import ObservatorySite, load_observatory_site
from astrometricslib.foundation.storage import library_files
from astrometricslib.foundation.storage.mount import require_mounted_storage
from astrometricslib.foundation.storage.process_locks import LibraryInUseError
from astrometricslib.foundation.warn_once import warn_once
from astrometricslib.models.target import FrameCapture, FrameRecord, Target
from astrometricslib.pipelines.shared.airmass import frame_airmass
from astrometricslib.pipelines.shared.previous_stack_path import PREVIOUS_STACK_FOLDER_NAME
from astrometricslib.pipelines.shared.set_aside_path import SET_ASIDE_FOLDER_NAME
from astrometricslib.utilities.iso_text import iso_or_gain_text, setting_number

logger = logging.getLogger(__name__)

# Folders the pipeline keeps inside a target's folder that are not inputs:
# frames it set aside, and the stack a restack replaced.
_SKIPPED_FOLDER_NAMES = (SET_ASIDE_FOLDER_NAME, PREVIOUS_STACK_FOLDER_NAME)

# The ISO or gain in the folder name of a calibration frame when the image
# header gives none and the camera's config section gives no `default_iso`. It
# is a stand-in, not a measurement, and a warning is logged whenever it is
# used. A frame record never gets one: its gain is `None` then.
PLACEHOLDER_FOLDER_ISO = "0"


def _coerce_header_number(value: Any, cast: type) -> Any:
    """Try to convert a value from an image file into a number.

    Different cameras save data differently (sometimes as text, sometimes
    as numbers). This function tries to safely turn whatever it finds
    into the number type we need (like an integer or decimal).

    Parameters
    ----------
    value : `Any`
        The raw value read from the file.
    cast : `type`
        The type of number we want (e.g., `int` or `float`).

    Returns
    -------
    number : `Any`
        The converted number, or `None` if it couldn't be converted.
    """
    if value is None:
        return None
    try:
        return cast(value)
    except TypeError, ValueError:
        return None


def _populate_acquisition_conditions(
    record: FrameRecord, header: Any, site: ObservatorySite | None = None
) -> None:
    """Copy sky and equipment settings from the image file to the records.

    This reads information like the telescope's position, camera temperature,
    and focus position. If some information is missing (since different cameras
    save different things), it just leaves that part blank.

    Parameters
    ----------
    record : `FrameRecord`
        The record being filled with information.
    header : `Any`
        The data header from the image file.
    site : `ObservatorySite`, optional
        The configured observatory, used for the airmass when the header
        names no site.
    """
    pier_side = header.get("PIERSIDE")
    # Recorded because a meridian flip mid-session moves the field
    # abruptly. Without it, tracking analysis reads that jump as a bump
    # or cable snag rather than a normal, expected flip.
    if pier_side is not None and str(pier_side).strip():
        record.pointing.pier_side = str(pier_side).strip().upper()

    # The airmass is worked out from the frame's position, mid-exposure time
    # and site (see `airmass.frame_airmass`), and falls back to the header's
    # own numbers. `None` when the header gives nothing to go on.
    found_airmass = frame_airmass(header, site)
    record.pointing.airmass = None if found_airmass is None else found_airmass.airmass
    record.pointing.altitude_deg = _coerce_header_number(header.get("OBJCTALT"), float)
    record.pointing.azimuth_deg = _coerce_header_number(header.get("OBJCTAZ"), float)

    # SECPIX1 is arcsec/pixel directly; SCALE is the same quantity under
    # a different writer's spelling. Recorded so a FWHM in pixels can be
    # expressed in arcsec, which is comparable across cameras and focal
    # lengths where a pixel count is not.
    record.capture.pixel_scale_arcsec = _coerce_header_number(
        header.get("SECPIX1", header.get("SCALE")), float
    )

    # FOCALLEN identifies the optic, which decides which frames may be
    # stacked together. Left None when the header does not carry it;
    # `scripts/backfill_focal_length` exists to fill those in
    # deliberately rather than having the library guess.
    record.capture.focal_length_mm = _coerce_header_number(header.get("FOCALLEN"), float)
    record.capture.binning = _coerce_header_number(header.get("XBINNING"), int)

    record.capture.sensor_temperature_c = _coerce_header_number(header.get("CCD-TEMP"), float)
    record.capture.focuser_position = _coerce_header_number(header.get("FOCUSPOS"), int)
    record.capture.focuser_temperature_c = _coerce_header_number(header.get("FOCUSTEM"), float)


def _camera_default_iso(camera_name: str, config: Any) -> str | None:
    """Look up the ISO or gain configured for a camera whose header lacks one.

    Parameters
    ----------
    camera_name : `str`
        The camera's name, written in any spelling.
    config : `AppConfiguration`
        The application settings.

    Returns
    -------
    default_iso : `str` or `None`
        The camera's ``default_iso`` from the config, or `None` when it has
        none. Every known spelling of the camera is tried, because the config
        section may be named differently from the image header.
    """
    profile = resolve_camera_profile(camera_name, config)
    names = [camera_name]
    if not profile.is_generic_fallback:
        names += [profile.camera_name, *profile.name_aliases]
        if profile.record_name:
            names.append(profile.record_name)
    for name in names:
        configured = config.get_camera_default_iso(name)
        if configured:
            return configured
    return None


# The set of header fields a header read fills in. Raise it when a field is
# added to `refresh_acquisition_conditions`, so re-indexing reads every known
# frame once more instead of skipping the unchanged files. Version 1 added the
# ISO (or gain): records made before frame scanning read ``ISOSPEED`` all held
# the stand-in ISO 800, which made frames at ISO 200 and 800 look alike.
HEADER_FIELDS_VERSION = 1


def read_iso_or_gain(header: Any, camera_name: str, config: Any) -> str | None:
    """Read the ISO (or gain) an image was taken at.

    The header's ``ISOSPEED`` is used first (written without a needless
    decimal, so ``800.0`` becomes ``800``), then its ``GAIN`` exactly as the
    header spells it. If it has
    neither, the camera's ``default_iso`` from the config is used, and if
    there is none of those either, a warning says so.

    Parameters
    ----------
    header : `Any`
        The image header.
    camera_name : `str`
        The camera's name, used to find its ``default_iso``.
    config : `AppConfiguration`
        The application settings.

    Returns
    -------
    iso : `str` or `None`
        The ISO or gain, as text, or `None` when nothing gives a value.
    """
    value = iso_or_gain_text(header)
    if value is not None:
        return value
    configured = _camera_default_iso(camera_name, config)
    if configured is not None:
        return configured
    warn_once(
        logger,
        f"Images from camera {camera_name!r} carry no ISO or gain, and its config section has no "
        "default_iso, so it is not known. Add default_iso to the camera's section.",
    )
    return None


def _record_camera_name(header_camera_name: str, config: Any) -> str:
    """Give the camera name spelling that records and folders use.

    Parameters
    ----------
    header_camera_name : `str`
        The camera as written in the image header, or ``"Unknown"`` when the
        header has none.
    config : `AppConfiguration`
        The application settings.

    Returns
    -------
    camera_name : `str`
        The camera's ``record_name`` from its profile, or the header's text
        when it has none. When the header names no camera, the camera of
        the default observatory configuration is used, or ``"Unknown"`` if
        there is none.
    """
    if header_camera_name and header_camera_name != "Unknown":
        return record_name_for_camera(header_camera_name, config)
    primary_camera_name = config.get_primary_camera_name()
    if primary_camera_name:
        return record_name_for_camera(primary_camera_name, config)
    warn_once(
        logger,
        "An image header names no camera and no default observatory configuration is set; "
        "the camera is not known.",
    )
    return "Unknown"


def header_camera_text(header: Any) -> str:
    """Read the camera name as the header writes it.

    Parameters
    ----------
    header : `astropy.io.fits.Header`
        The frame's header.

    Returns
    -------
    camera_text : `str`
        The ``INSTRUME`` card, else the ``CAMERA`` card, else ``"Unknown"``.
    """
    return str(header.get("INSTRUME", header.get("CAMERA", "Unknown")))


def frame_camera_name(camera_text: str, config: Any) -> str | None:
    """Give the camera name a frame record shows.

    Parameters
    ----------
    camera_text : `str`
        The camera as the header writes it (see `header_camera_text`).
    config : `AppConfiguration`
        The application settings.

    Returns
    -------
    camera_name : `str` or `None`
        The record spelling of the camera, or `None` when it is not known.
        See `_record_camera_name` for the case where the header names no
        camera.
    """
    name = _record_camera_name(camera_text, config)
    return None if name == "Unknown" else name


def create_frame_record_from_fits(path: str, camera: str | None = None, config: Any = None) -> FrameRecord:
    """Read an image file and create a record for it.

    This function opens a telescope image, reads its settings (like exposure
    time, date, and camera used), and creates a `FrameRecord` so the rest
    of the program knows about it without having to open the file again.

    Parameters
    ----------
    path : `str`
        The full file path to the image.
    camera : `str`, optional
        The name of the camera, if it needs to be forced to a specific value.
    config : `AppConfiguration`, optional
        The application settings, used to find the camera's default ISO. The
        system configuration is loaded when this is left out.

    Returns
    -------
    record : `FrameRecord`
        The record containing the image's information. A setting the image
        does not hold is `None`.
    """
    if config is None:
        from astrometricslib.foundation.config import get_configuration

        config = get_configuration()
    filename = os.path.basename(path)
    record = FrameRecord(path=path, capture=FrameCapture(camera=camera or None))

    try:
        image = AstrometricsImage(path)
        header = image.header
        capture = record.capture
        capture.filter = image.filter_type
        capture.offset = setting_number(header.get("OFFSET", header.get("BLKLEVEL")))
        capture.exposure_s = _coerce_header_number(header.get("EXPTIME"), float)
        started = image.timestamp
        capture.started_at = None if started is None else datetime.fromtimestamp(started, UTC)
        if not camera:
            capture.camera = frame_camera_name(header_camera_text(header), config)
        capture.gain = setting_number(read_iso_or_gain(header, capture.camera or "Unknown", config))
        record._header_fields_version = HEADER_FIELDS_VERSION
        _populate_acquisition_conditions(record, header, load_observatory_site(config))
    except (AstrometricsError, *FITS_READ_ERRORS) as e:
        logger.warning("Failed to parse FITS header for %s: %s", filename, e)

    return record


def refresh_acquisition_conditions(frame: FrameRecord) -> bool:
    """Re-read the basic equipment settings from an image file.

    If new things need to be tracked (like a new temperature sensor),
    this allows going back and reading those new values from images already
    found, without having to do all the heavy processing again.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame record to update.

    Returns
    -------
    refreshed : `bool`
        True if the file was read successfully, False if there was an error.
    """
    try:
        # AstrometricsImage.header, not fits.getheader(path): the latter
        # only ever reads HDU0, while a real frame's header can live in
        # HDU1 when HDU0 carries no data (AstrometricsImage._load_header
        # falls back to HDU1 in that case, matching the read
        # create_frame_record_from_fits used when this frame was first
        # indexed). Reading HDU0's empty header here would overwrite
        # every field _populate_acquisition_conditions sets with None,
        # even though the initial scan recorded them correctly.
        header = AstrometricsImage(frame.path).header
    except (AstrometricsError, *FITS_READ_ERRORS) as header_error:
        logger.debug("Could not refresh header conditions for %s: %s", frame.path, header_error)
        return False

    from astrometricslib.foundation.config import get_configuration

    _populate_acquisition_conditions(frame, header, load_observatory_site(get_configuration()))
    # Only a value the header itself gives replaces the stored ISO; the
    # camera's configured default and the stand-in are for new records only.
    header_gain = setting_number(iso_or_gain_text(header))
    if header_gain is not None:
        frame.capture.gain = header_gain
    frame._header_fields_version = HEADER_FIELDS_VERSION
    return True


# Words in a file name that mark the output of processing, not a raw frame.
# "_stacked", "starless" and "starmask" come from this library's own stacking
# and star removal. "processed" marks a stack that was finished by hand (for
# example in Siril) and saved next to the raw frames. Two such files in the
# real library (13,740 s and 1,320 s long) were recorded as light frames and
# added hours to their targets' total exposure.
STACKED_OUTPUT_NAME_MARKERS = ("_stacked", "starless", "starmask", "processed")


def is_stacked_output(file_name: str, header: Any = None) -> bool:
    """Tell whether a FITS file is the output of processing, not a raw frame.

    Siril keeps ``IMAGETYP = Light Frame`` on a stack, so the type in the
    header cannot tell a stack from a raw light. A stack does carry
    ``STACKCNT``, the number of frames combined, which a raw frame never has.

    Parameters
    ----------
    file_name : `str`
        The file's name (not its folder).
    header : `Any`, optional
        The file's FITS header, if it has been read. Without it, only the
        name is checked.

    Returns
    -------
    is_output : `bool`
        `True` if the name carries one of `STACKED_OUTPUT_NAME_MARKERS`, or the
        header has a positive ``STACKCNT``.
    """
    lowered = file_name.lower()
    if any(marker in lowered for marker in STACKED_OUTPUT_NAME_MARKERS):
        return True
    if header is None:
        return False
    try:
        return int(header.get("STACKCNT", 0) or 0) > 0
    except TypeError, ValueError:
        return False


def _stamp_file_state(frame: Any, file_state: os.stat_result | None) -> None:
    """Record the file's size and modification time on a frame record.

    Parameters
    ----------
    frame : `FrameRecord`
        The record to stamp.
    file_state : `os.stat_result` or `None`
        The file's `os.stat` result. Nothing is stamped when this is `None`.
    """
    if file_state is not None:
        frame._file_size = file_state.st_size
        frame._file_modified_ns = file_state.st_mtime_ns


def _stat_or_none(file_path: str) -> os.stat_result | None:
    """Read a file's size and times.

    Returns
    -------
    file_state : `os.stat_result` or `None`
        The `os.stat` result, or `None` if the file cannot be read.
    """
    try:
        return os.stat(file_path)
    except OSError:
        return None


def file_state_matches(
    file_state: os.stat_result | None, stored_size: int | None, stored_modified_ns: int | None
) -> bool:
    """Tell whether a file still has a size and time that were stored earlier.

    This is the one rule for "the file has not changed". The header scan uses
    it with the stamp it took when it read the header, and the quality
    measurement job uses it with the stamp it took when it measured the pixels.

    Parameters
    ----------
    file_state : `os.stat_result` or `None`
        The file's `os.stat` result now, or `None` if it cannot be read.
    stored_size : `int` or `None`
        The size in bytes stored earlier.
    stored_modified_ns : `int` or `None`
        The last-change time in nanoseconds stored earlier.

    Returns
    -------
    matches : `bool`
        `True` only if both stored values exist and both equal the file's
        values now.
    """
    if file_state is None or stored_size is None or stored_modified_ns is None:
        return False
    return stored_size == file_state.st_size and stored_modified_ns == file_state.st_mtime_ns


def _is_unchanged(frame: Any, file_state: os.stat_result | None) -> bool:
    """Tell whether a file still has the size and time stored on its record.

    Returns
    -------
    unchanged : `bool`
        `True` only if the record has both stored values and both match
        `file_state`. A record without them (saved by older code), or one
        read before the current `HEADER_FIELDS_VERSION`, is never unchanged,
        so it is read once and stamped.
    """
    if frame._header_fields_version != HEADER_FIELDS_VERSION:
        return False
    return file_state_matches(file_state, frame._file_size, frame._file_modified_ns)


def scan_target_directory(target: Target, frames_root_path: str, refresh_headers: bool = False) -> list[str]:
    """Look through folders to find new images for a specific target.

    This function searches the hard drive for any image folders that match
    the target's name. If it finds new images, it adds them to the target's
    list.

    Parameters
    ----------
    target : `Target`
        The target (like a galaxy or nebula) being looked for.
    frames_root_path : `str`
        The main folder where all images are kept.
    refresh_headers : `bool`, optional
        If True, it will also re-read the settings of images already known
        about. A known image whose size and modification time still match
        its record is not opened; the stored values are kept.

    Returns
    -------
    updated : `list` [`str`]
        The known images whose settings were read again.
    """
    variants = [
        target.id,
        target.id.replace(" ", "_"),
        target.id.replace("_", " "),
        target.id.replace(" ", ""),
    ]
    variants = list(dict.fromkeys(variants))

    found_directory = None
    for d in variants:
        path = os.path.join(frames_root_path, "lights", d)
        if os.path.exists(path):
            found_directory = path
            break

    if not found_directory:
        m = re.match(r"^([A-Za-z]+)\s*(\d+)$", target.id)
        if m:
            prefix, num = m.groups()
            aggressive_variants = [f"{prefix} {num}", f"{prefix}_{num}", f"{prefix}{num}"]
            for d in aggressive_variants:
                path = os.path.join(frames_root_path, "lights", d)
                if os.path.exists(path) and d not in variants:
                    found_directory = path
                    break

    if not found_directory:
        return []

    known_paths = {frame.path for frame in target.frames}
    new_paths: set[str] = set()
    for root, directories, files in os.walk(found_directory):
        # Frames the stacking pipeline set aside for clouds or trailed stars
        # live in an `_excluded` folder; walking into it would add them
        # straight back to the target.
        directories[:] = [d for d in directories if d not in _SKIPPED_FOLDER_NAMES]
        for file in files:
            if file.lower().endswith((".fits", ".fit")):
                if is_stacked_output(file):
                    continue
                file_path = os.path.join(root, file)
                # Check if already tracked
                if file_path not in known_paths:
                    file_state = _stat_or_none(file_path)
                    if is_stacked_output(file, _read_header_or_none(file_path)):
                        continue
                    frame_record = create_frame_record_from_fits(file_path)
                    frame_record.target_id = target.id
                    _stamp_file_state(frame_record, file_state)
                    target.frames.append(frame_record)
                    known_paths.add(file_path)
                    new_paths.add(file_path)

    frames_reused = 0
    frames_read = len(new_paths)
    updated: list[str] = []
    if refresh_headers:
        for frame in target.frames:
            if frame.path in new_paths:
                continue
            file_state = _stat_or_none(frame.path)
            if _is_unchanged(frame, file_state):
                frames_reused += 1
                continue
            frames_read += 1
            if refresh_acquisition_conditions(frame):
                _stamp_file_state(frame, file_state)
                updated.append(frame.path)
    logger.info(
        "Re-indexed %s: %d frames reused without opening the file, %d read.",
        target.id,
        frames_reused,
        frames_read,
    )
    return updated


def _read_header_or_none(file_path: str) -> Any:
    """Read a FITS header, or give `None` if the file cannot be read.

    Returns
    -------
    header : `Any`
        The header, or `None` for an unreadable file, which the caller then
        treats as it would any file whose header says nothing.
    """
    try:
        return read_header(file_path)
    except FITS_READ_ERRORS as error:
        logger.warning("Could not read the header of %s: %s", file_path, error)
        return None


# How far a header's focal length may be from a telescope's and still be that
# telescope: focusing and rounding move it by a few percent at most.
_SAME_FOCAL_LENGTH_FRACTION = 0.05


def _telescope_folder(header: Any, telescope_name: str, config: AppConfiguration) -> str:
    """Name the telescope folder a frame is filed under.

    Parameters
    ----------
    header : `~typing.Any`
        The frame's FITS header.
    telescope_name : `str`
        The telescope the caller files under.
    config : `AppConfiguration`
        The settings, for the telescopes.

    Returns
    -------
    name : `str`
        `telescope_name`, unless the header names another focal length. Then
        the configured telescope that has that focal length, or a folder
        named after the focal length.
    """
    try:
        focal_length = float(header.get("FOCALLEN") or 0.0)
    except TypeError, ValueError:
        return telescope_name
    if focal_length <= 0:
        return telescope_name

    def matches(telescope: Any) -> bool:
        """Say whether a telescope has the frame's focal length.

        Returns
        -------
        matches : `bool`
            Whether it does.
        """
        return abs(telescope.focal_length_mm - focal_length) <= _SAME_FOCAL_LENGTH_FRACTION * focal_length

    telescopes = list(config.get_telescopes())
    named = next((item for item in telescopes if item.name == telescope_name), None)
    if named is None or matches(named):
        return telescope_name
    return next((item.name for item in telescopes if matches(item)), f"{focal_length:.0f} mm")


def classify_and_sort_fits_files(
    scan_list: list[str],
    target_id: str,
    config: AppConfiguration,
    telescope_name: str,
    added_paths: list[str] | None = None,
) -> int:
    """Sort new image files into the correct folders.

    This reads new images, figures out what kind they are (like a dark frame,
    flat frame, or regular light frame), and moves them into the organized
    folder structure based on the camera and telescope used. A dark, bias or
    flat never replaces another frame of the same name: it stays where it is.

    Parameters
    ----------
    scan_list : `list` of `str`
        A list of folders to check for new images. A path that names a
        single FITS file sorts that file.
    target_id : `str`
        The name of the target for regular light frames.
    config : `AppConfiguration`
        Application settings to know where the main folder is.
    telescope_name : `str`
        The name of the telescope used.
    added_paths : `list` of `str`, optional
        If given, the new path of every file that was moved to a place where
        no file of that name was yet. A caller can count the additions from
        this list, instead of walking the whole library before and after.

    Returns
    -------
    processed_count : `int`
        The number of files that were successfully moved.

    Raises
    ------
    LibraryInUseError
        If another program holds the library. No frame is moved.
    """
    processed_count = 0
    fits_files = []

    for src in scan_list:
        if os.path.isfile(src):
            # A file named on its own is sorted like a file found in a folder.
            if src.lower().endswith((".fits", ".fit")):
                fits_files.append((src, os.path.basename(src)))
            continue
        for root, directories, files in os.walk(src):
            # Frames set aside by the stacking pipeline stay where they are.
            directories[:] = [d for d in directories if d not in _SKIPPED_FOLDER_NAMES]
            # Avoid recursively walking into destination structures if
            # they exist inside src
            if any(part in root.split(os.sep) for part in [telescope_name, "darks", "biases", "flats"]):
                continue
            for file in files:
                if file.lower().endswith((".fits", ".fit")):
                    fits_files.append((os.path.join(root, file), file))

    frames_path = config.get_frames_path()
    if fits_files:
        # Refuse before moving anything, so the files stay where they were.
        require_mounted_storage(frames_path, config)

    for file_path, file in fits_files:
        try:
            dest_path = ""
            header = read_header(file_path)
            frame_type = header.get("FRAME", header.get("IMAGETYP", "Light")).replace(" ", "").lower()
            camera = _record_camera_name(header.get("INSTRUME", header.get("CAMERA", "Unknown")), config)

            if is_stacked_output(file, header):
                dest_path = os.path.join(frames_path, "others")
            elif "light" in frame_type:
                if target_id:
                    telescope = _telescope_folder(header, telescope_name, config)
                    dest_path = os.path.join(frames_path, "lights", target_id, telescope, camera)
                else:
                    continue
            elif "dark" in frame_type:
                exposure = float(header.get("EXPTIME", 0))
                gain = read_iso_or_gain(header, camera, config) or PLACEHOLDER_FOLDER_ISO
                dest_path = os.path.join(frames_path, "darks", camera, str(gain), str(exposure))
            elif "bias" in frame_type:
                gain = read_iso_or_gain(header, camera, config) or PLACEHOLDER_FOLDER_ISO
                dest_path = os.path.join(frames_path, "biases", camera, str(gain))
            elif "flat" in frame_type:
                filter_enum = get_filter_type(header)
                filter_name = filter_enum.name if hasattr(filter_enum, "name") else str(filter_enum)
                gain = read_iso_or_gain(header, camera, config) or PLACEHOLDER_FOLDER_ISO
                telescope = _telescope_folder(header, telescope_name, config)
                dest_path = os.path.join(frames_path, "flats", telescope, camera, filter_name, str(gain))
            else:
                dest_path = os.path.join(frames_path, "others")

            if dest_path:
                library_files.make_folder(dest_path, exist_ok=True)
                destination_file = os.path.join(dest_path, file)
                is_new_file = not os.path.exists(destination_file)
                if not is_new_file and not filecmp.cmp(file_path, destination_file, shallow=False):
                    logger.warning(
                        "%s was not moved: the library already holds another frame at %s.",
                        file_path,
                        destination_file,
                    )
                    continue
                library_files.move(file_path, destination_file)
                processed_count += 1
                if added_paths is not None and is_new_file:
                    added_paths.append(destination_file)
        except LibraryInUseError:
            # Another program has the library, so no frame can be moved.
            raise
        except (AstrometricsError, *FITS_READ_ERRORS):
            logger.exception("Error classifying frame %s", file)

    return processed_count
