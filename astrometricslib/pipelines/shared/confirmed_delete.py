"""Purpose: List what a delete would remove, and ask before removing it.

Description: A delete that would also remove files or other results first
lists them and gives a token (`ask_or_continue`). The token is made from the
list and from the size and time of each file on it, so it stands for exactly
that list: made again with the same token, the call goes on, and a list that
changed in between raises `ConflictError`. Nothing is stored between the two
calls.

`refuse_frames` is the guard of a target's delete. It looks at every file on
the list and refuses the whole delete when one of them is a captured, set
aside or calibration frame.
"""

import hashlib
import logging
import os
from collections.abc import Collection, Iterable, Sequence
from typing import Any

from astrometricslib.foundation.errors import ConflictError
from astrometricslib.foundation.storage import library_files
from astrometricslib.models.delete_result import DeleteItem, DeleteResult
from astrometricslib.models.image_deletion import FailedDeletion

logger = logging.getLogger(__name__)

__all__ = ["ask_or_continue", "delete_files", "items_removed", "refuse_frames"]

_FITS_SUFFIXES = (".fits", ".fit", ".fts")
"""File endings of a FITS file."""

_CALIBRATION_FOLDERS = frozenset({"darks", "biases", "flats"})
"""The folders of the frames folder that hold calibration frames."""

_CAPTURE_CARDS = ("IMAGETYP", "FRAME", "DATE-OBS", "INSTRUME")
"""Header cards a camera program writes. A map a pipeline made has none."""


def _token(items: Sequence[DeleteItem], files: Iterable[str]) -> str:
    """Make the token that stands for one list.

    Parameters
    ----------
    items : `Sequence` [`DeleteItem`]
        The list.
    files : `Iterable` [`str`]
        The files on it. Their size and time are part of the token.

    Returns
    -------
    token : `str`
        32 hexadecimal characters.
    """
    digest = hashlib.sha256()
    for item in items:
        digest.update(f"{item.kind}\0{item.name}\n".encode())
    for path in sorted(files):
        try:
            status = os.stat(path)
        except OSError:
            continue
        digest.update(f"{path}\0{status.st_size}\0{status.st_mtime_ns}\n".encode())
    return digest.hexdigest()[:32]


def ask_or_continue(
    items: Sequence[DeleteItem], files: Iterable[str], token: str | None, *, ask: bool
) -> DeleteResult | None:
    """Give the list and its token, or let the delete go on.

    Parameters
    ----------
    items : `Sequence` [`DeleteItem`]
        Everything the delete would remove.
    files : `Iterable` [`str`]
        The files among them.
    token : `str` or `None`
        The token the caller gave.
    ask : `bool`
        Whether this delete needs a token at all.

    Returns
    -------
    answer : `DeleteResult` or `None`
        The list with its token, for the caller to return, or `None` when the
        delete may go on.

    Raises
    ------
    ConflictError
        If a token is given that is not the one of this list.
    """
    if token is None and not ask:
        return None
    current = _token(items, files)
    if token is None:
        return DeleteResult(outcome="needs_token", items=list(items), token=current)
    if token != current:
        raise ConflictError(
            "What this delete would remove has changed since it was listed. Nothing was deleted. "
            "Ask for the list again."
        )
    return None


def _is_frame(path: str, known_frames: Collection[str]) -> bool:
    """Say whether a file is a frame rather than something a pipeline made.

    Parameters
    ----------
    path : `str`
        The file.
    known_frames : `Collection` [`str`]
        The path of every frame the library lists.

    Returns
    -------
    is_frame : `bool`
        `True` when the library lists the file as a frame, when it lies in a
        calibration folder or a folder of set-aside frames, or when it is a
        FITS file that a camera wrote. A FITS file that cannot be read counts
        as a frame.
    """
    from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, read_header
    from astrometricslib.pipelines.shared.frame_scanning import is_stacked_output

    for variant in {os.path.normpath(path), os.path.realpath(path)}:
        if variant in known_frames:
            return True
        folders = os.path.dirname(variant).lower().split(os.sep)
        if any(folder in _CALIBRATION_FOLDERS or folder.endswith("_excluded") for folder in folders):
            return True
    name = os.path.basename(path)
    if not name.lower().endswith(_FITS_SUFFIXES) or is_stacked_output(name):
        return False
    try:
        header = read_header(path, first_hdu_only=True)
    except FITS_READ_ERRORS:
        return True
    # A spectrum file of the library names its star.
    if is_stacked_output(name, header) or header.get("STARID"):
        return False
    return any(header.get(card) for card in _CAPTURE_CARDS)


def refuse_frames(paths: Iterable[str], known_frames: Collection[str]) -> None:
    """Refuse a delete whose list holds a frame.

    Parameters
    ----------
    paths : `Iterable` [`str`]
        Every file on the list.
    known_frames : `Collection` [`str`]
        The path of every frame the library lists.

    Raises
    ------
    ConflictError
        If one of the files is a captured, set aside or calibration frame.
    """
    frames = [path for path in paths if _is_frame(path, known_frames)]
    if frames:
        raise ConflictError(
            f"Nothing was deleted: {frames[0]} is a frame, and deleting a target never removes a frame. "
            "Move it out of the target's stack folder, or correct the stack record that names it.",
            details={"frames": frames[:20]},
        )


def delete_files(paths: Iterable[str]) -> tuple[list[str], list[FailedDeletion]]:
    """Delete files, and go on when one cannot be deleted.

    Parameters
    ----------
    paths : `Iterable` [`str`]
        The files. One that is already gone counts as removed.

    Returns
    -------
    deleted : `list` [`str`]
        The files that are gone now.
    failed : `list` [`FailedDeletion`]
        The files that are still there, each with the reason.
    """
    deleted: list[str] = []
    failed: list[FailedDeletion] = []
    for path in paths:
        try:
            if os.path.exists(path):
                library_files.delete_file(path)
            deleted.append(path)
        except OSError as error:
            failed.append(FailedDeletion(path=path, reason=str(error)))
    return deleted, failed


def items_removed(items: Sequence[DeleteItem], failed: Sequence[FailedDeletion]) -> list[DeleteItem]:
    """Leave out of a list the files that could not be removed.

    Parameters
    ----------
    items : `Sequence` [`DeleteItem`]
        The list.
    failed : `Sequence` [`FailedDeletion`]
        The files that are still there.

    Returns
    -------
    removed : `list` [`DeleteItem`]
        The rest.
    """
    still_there: set[Any] = {failure.path for failure in failed}
    return [item for item in items if item.name not in still_there]
