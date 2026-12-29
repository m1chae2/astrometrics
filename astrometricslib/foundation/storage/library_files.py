"""Purpose: Change files in the library, after checking that we may.

Description: One program at a time may change the library. Each helper here
takes the library claim (`claim_library`) and then does what the standard
call of the same kind does, with the same return value and the same errors.
When another program holds the claim, the helper raises `LibraryInUseError`
and nothing on disk changes.

Use these for every file under the library folder or the stacks folder.
Scratch and cache files (Siril work folders, downloads, catalog caches) do
not use them, so those stay writable while another program has the library.
A run made with ``save=False`` works on a copy of the library in the cache
folder. There a helper takes no claim, and it refuses any path outside the
cache folder (see `astrometricslib.foundation.unsaved_run`).
A static test (`test_library_files.py`) lists the modules that may call the
standard writing functions directly.
"""

import os
import shutil
import tempfile
from typing import IO, Any

from astropy.io import fits

from astrometricslib.foundation.storage.process_locks import claim_library
from astrometricslib.foundation.unsaved_run import in_unsaved_run, is_scratch_path

__all__ = [
    "copy_file",
    "copy_file_with_metadata",
    "delete_empty_folder",
    "delete_file",
    "delete_folder_tree",
    "make_folder",
    "make_temporary_file",
    "move",
    "open_fits_for_update",
    "open_for_writing",
    "replace",
    "save_picture",
    "truncate_file",
    "write_fits",
]


def _claim_for_writing(path: str | os.PathLike[str]) -> None:
    """Check that the contents of a file may be changed.

    Parameters
    ----------
    path : `str` or `os.PathLike`
        The file or folder. A symbolic link counts as the file it names.
    """
    if not (in_unsaved_run() and is_scratch_path(path)):
        claim_library()


def _claim_for_renaming(*paths: str | os.PathLike[str]) -> None:
    """Check that files may be deleted, replaced or renamed.

    Parameters
    ----------
    *paths : `str` or `os.PathLike`
        The files or folders. A symbolic link counts as itself, because only
        the link goes away.
    """
    if not (in_unsaved_run() and all(is_scratch_path(path, follow_link=False) for path in paths)):
        claim_library()


def open_for_writing(path: str | os.PathLike[str], mode: str = "w", **options: Any) -> IO[Any]:
    """Open a library file for writing, as `open` does.

    Parameters
    ----------
    path : `str` or `os.PathLike`
        The file.
    mode : `str`, optional
        A writing mode, such as ``"w"`` (text) or ``"wb"`` (binary).
    **options
        Passed to `open`, such as ``encoding``.

    Returns
    -------
    handle : file object
        The open file. Use it in a ``with`` block.
    """
    _claim_for_writing(path)
    return open(path, mode, **options)


def replace(source: str | os.PathLike[str], destination: str | os.PathLike[str]) -> None:
    """Rename a file over another in one step, as `os.replace` does.

    Parameters
    ----------
    source : `str` or `os.PathLike`
        The file to rename.
    destination : `str` or `os.PathLike`
        Its new path. A file there is replaced.
    """
    _claim_for_renaming(source, destination)
    os.replace(source, destination)


def move(source: str, destination: str) -> str:
    """Move a file or folder, also between disks, as `shutil.move` does.

    Parameters
    ----------
    source : `str`
        What to move.
    destination : `str`
        The new path, or a folder to move into.

    Returns
    -------
    new_path : `str`
        Where it now is.
    """
    _claim_for_renaming(source, destination)
    return shutil.move(source, destination)


def copy_file(source: str, destination: str) -> str:
    """Copy a file and its permissions, as `shutil.copy` does.

    Parameters
    ----------
    source : `str`
        The file to copy.
    destination : `str`
        The new path, or a folder to copy into.

    Returns
    -------
    new_path : `str`
        The copy.
    """
    _claim_for_writing(destination)
    return shutil.copy(source, destination)


def copy_file_with_metadata(source: str, destination: str) -> str:
    """Copy a file and keep its file times too, as `shutil.copy2` does.

    Parameters
    ----------
    source : `str`
        The file to copy.
    destination : `str`
        The new path, or a folder to copy into.

    Returns
    -------
    new_path : `str`
        The copy.
    """
    _claim_for_writing(destination)
    return shutil.copy2(source, destination)


def delete_file(path: str | os.PathLike[str]) -> None:
    """Delete one file, as `os.remove` does.

    Parameters
    ----------
    path : `str` or `os.PathLike`
        The file.
    """
    _claim_for_renaming(path)
    os.remove(path)


def delete_folder_tree(path: str, ignore_errors: bool = False) -> None:
    """Delete a folder and everything in it, as `shutil.rmtree` does.

    Parameters
    ----------
    path : `str`
        The folder.
    ignore_errors : `bool`, optional
        If `True`, errors from the disk are ignored. A refused claim is
        still raised.
    """
    _claim_for_renaming(path)
    shutil.rmtree(path, ignore_errors=ignore_errors)


def delete_empty_folder(path: str) -> None:
    """Delete a folder that has nothing in it, as `os.rmdir` does.

    Parameters
    ----------
    path : `str`
        The folder.
    """
    _claim_for_renaming(path)
    os.rmdir(path)


def make_folder(path: str, exist_ok: bool = False) -> None:
    """Make a folder and any missing parents, as `os.makedirs` does.

    Parameters
    ----------
    path : `str`
        The folder.
    exist_ok : `bool`, optional
        If `True`, a folder that is already there is not an error.
    """
    _claim_for_writing(path)
    os.makedirs(path, exist_ok=exist_ok)


def make_temporary_file(folder: str, prefix: str, suffix: str) -> tuple[int, str]:
    """Make a new, empty temporary file, as `tempfile.mkstemp` does.

    Parameters
    ----------
    folder : `str`
        The library folder to make it in.
    prefix, suffix : `str`
        How the file name starts and ends.

    Returns
    -------
    descriptor : `int`
        The open file descriptor.
    path : `str`
        The file.
    """
    _claim_for_writing(folder)
    return tempfile.mkstemp(dir=folder, prefix=prefix, suffix=suffix)


def truncate_file(path: str, length: int) -> None:
    """Cut a file to a length, as `os.truncate` does.

    Parameters
    ----------
    path : `str`
        The file.
    length : `int`
        The length in bytes to keep.
    """
    _claim_for_writing(path)
    os.truncate(path, length)


def write_fits(hdu: Any, path: str, **options: Any) -> None:
    """Write a FITS HDU or HDU list to a file with its ``writeto``.

    Parameters
    ----------
    hdu : `astropy.io.fits.PrimaryHDU` or `astropy.io.fits.HDUList`
        What to write.
    path : `str`
        The file.
    **options
        Passed to ``writeto``, such as ``overwrite``.
    """
    _claim_for_writing(path)
    hdu.writeto(path, **options)


def open_fits_for_update(path: str) -> fits.HDUList:
    """Open a library FITS file to change it in place.

    Parameters
    ----------
    path : `str`
        The file.

    Returns
    -------
    hdu_list : `astropy.io.fits.HDUList`
        The file opened with ``mode="update"`` and without memory mapping.
        Use it in a ``with`` block.
    """
    _claim_for_writing(path)
    return fits.open(path, mode="update", memmap=False)


def save_picture(picture: Any, path: str, **options: Any) -> None:
    """Save a `PIL.Image.Image` to a library file.

    Parameters
    ----------
    picture : `PIL.Image.Image`
        The picture.
    path : `str`
        The file. Its extension chooses the format.
    **options
        Passed to ``save``, such as ``quality``.
    """
    _claim_for_writing(path)
    picture.save(path, **options)
