"""Purpose: Keep a finished copy of the databases for the next start.

Description: A world gets its own copy of the databases, with every stored path
moved into the world (`simulator.library_copy`). Reading through the databases
for those paths takes most of that step, and gives the same files until a
database changes. So the finished files are kept in the simulator's folder
(``kept_library``), and the next start copies them from there.

The kept files are used only when nothing changed: the real databases, the
folder names and the code that rewrites the paths (the key), and the kept files
themselves (their sizes and times). The world never opens the kept files, only
copies of them. The caller still checks that no path in the copy leaves the
world.
"""

import hashlib
import json
import logging
import shutil
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

__all__ = ["KEPT_FOLDER_NAME", "keep_files", "kept_key", "restore_files"]

logger = logging.getLogger(__name__)

#: The folder, inside the simulator's folder.
KEPT_FOLDER_NAME = "kept_library"
#: The file in it that says what the kept files are.
INDEX_FILE_NAME = "kept.json"
#: The code that decides what is in the finished files.
REWRITING_MODULES = ("library_copy.py", "path_guard.py", "kept_copy.py")


def _sign(path: Path) -> list | None:
    """Describe a file by its path, size and modification time.

    Returns
    -------
    sign : `list` or `None`
        `None` when the file is missing or empty (an empty ``-wal`` file
        holds no data).
    """
    try:
        status = path.stat()
    except OSError:
        return None
    return [str(path), status.st_size, status.st_mtime_ns] if status.st_size else None


def kept_key(sources: Iterable[Path], replacements: Sequence[tuple[str, str]]) -> str:
    """Give a text that changes when the finished files would.

    Work it out before the databases are copied. A change during the copy then
    leaves an old key, and the next start copies them again.

    Parameters
    ----------
    sources : `~collections.abc.Iterable` [`pathlib.Path`]
        The real files. They are looked at, not opened.
    replacements : `~collections.abc.Sequence` [`tuple` [`str`, `str`]]
        The folder names that are rewritten.

    Returns
    -------
    key : `str`
        A digest.
    """
    files = [_sign(name) for source in sources for name in (source, source.with_name(f"{source.name}-wal"))]
    code = [_sign(Path(__file__).with_name(name)) for name in REWRITING_MODULES]
    return hashlib.sha256(json.dumps([files, code, list(replacements)]).encode()).hexdigest()


def keep_files(root: Path, key: str, names: Iterable[str], report: dict) -> None:
    """Keep finished files for the next start.

    A failure (a full disk) is logged and keeps nothing: the next start then
    does the whole work again.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's folder.
    key : `str`
        From `kept_key`.
    names : `~collections.abc.Iterable` [`str`]
        The files, relative to `root`. A missing one is skipped.
    report : `dict`
        What the copy reported; `restore_files` gives it back.
    """
    folder = root / KEPT_FOLDER_NAME
    shutil.rmtree(folder, ignore_errors=True)
    present = [name for name in names if (root / name).is_file()]
    if any(_sign(root / f"{name}-wal") for name in present):
        logger.warning("The database copies are not kept: one still has unwritten changes.")
        return
    try:
        _copy_files(root, folder, present)
        index = {"key": key, "report": report, "files": {name: _sign(folder / name) for name in present}}
        # Written last: without it the folder is not used.
        (folder / INDEX_FILE_NAME).write_text(json.dumps(index), encoding="utf-8")
    except OSError as error:
        logger.warning("The database copies could not be kept for the next start: %s", error)
        shutil.rmtree(folder, ignore_errors=True)


def restore_files(root: Path, key: str) -> dict | None:
    """Copy the kept files into the world, if they are still right.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's folder.
    key : `str`
        From `kept_key`.

    Returns
    -------
    report : `dict` or `None`
        The report that was kept with them. `None` when there are no kept
        files, they are for another key, or one of them was changed.
    """
    folder = root / KEPT_FOLDER_NAME
    try:
        index = json.loads((folder / INDEX_FILE_NAME).read_text(encoding="utf-8"))
        files, report = index["files"], index["report"]
        if index["key"] != key or any(_sign(folder / name) != sign for name, sign in files.items()):
            return None
        _copy_files(folder, root, list(files))
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        return None
    return report


def _copy_files(source: Path, destination: Path, names: list[str]) -> None:
    """Copy files side by side, keeping their relative names."""

    def copy_one(name: str) -> None:
        """Copy one file and make its folder."""
        (destination / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, destination / name)

    with ThreadPoolExecutor(max_workers=max(1, len(names))) as pool:
        list(pool.map(copy_one, names))
