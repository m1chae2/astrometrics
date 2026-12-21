"""Purpose: Change files in the library, after checking that we may.

Description: One program at a time may change the library. Each helper here
takes the library claim (`claim_library`) and then does what the standard
call of the same kind does, with the same return value and the same errors.
When another program holds the claim, the helper raises `LibraryInUseError`
and nothing on disk changes.

Use these for every file under the library folder or the stacks folder.
Scratch and cache files (Siril work folders, downloads, catalog caches) do
not use them, so those stay writable while another program has the library.
A static test (`test_library_files.py`) lists the modules that may call the
standard writing functions directly.
"""

import os
import shutil
import tempfile
from typing import IO, Any

from astropy.io import fits

from astrometricslib.foundation.storage.process_locks import claim_library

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
    claim_library()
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
    claim_library()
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
    claim_library()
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
    claim_library()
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
    claim_library()
    return shutil.copy2(source, destination)


def delete_file(path: str | os.PathLike[str]) -> None:
    """Delete one file, as `os.remove` does.

    Parameters
    ----------
    path : `str` or `os.PathLike`
        The file.
    """
    claim_library()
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
    claim_library()
    shutil.rmtree(path, ignore_errors=ignore_errors)


def delete_empty_folder(path: str) -> None:
    """Delete a folder that has nothing in it, as `os.rmdir` does.

    Parameters
    ----------
    path : `str`
        The folder.
    """
    claim_library()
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
    claim_library()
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
    claim_library()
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
    claim_library()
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
    claim_library()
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
    claim_library()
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
    claim_library()
    picture.save(path, **options)
