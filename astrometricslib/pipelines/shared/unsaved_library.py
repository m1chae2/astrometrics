"""Purpose: Make the temporary library that a run with ``save=False`` works on.

Description: A run made with ``save=False`` is the ordinary run on a copy.
`unsaved_library` makes the copy and binds it (see
`astrometricslib.foundation.unsaved_run`), so each pipeline keeps its one way
of working and saves into the copy without knowing it. One folder holds one
run, below ``unsaved_runs`` in the cache folder:

* ``library/``: the library database and the kept frame checks, copied with
  SQLite's own backup while another program may be writing, and the list of
  calibration frames.
* ``library/lights/<target>/``: the stacks and what lies beside them. The
  stored spectra are links to the library's files (`_LINKED_FILES`).
  `bring_stack` copies the target's own
  stacks, because a run writes into their headers.

The light and calibration frames are read where they are. The job is recorded
in the library's own list of jobs, which every program may write, so it can be
followed and cancelled like any other.

A stack made this way can be the input of the next run. That run starts from
a copy of the first run's library, so it sees every result made before it.

A run's folder is removed when the program that made it ends. One that a
killed program left behind is removed by the next such run.
"""

import contextlib
import glob
import os
import shutil
import sqlite3
import tempfile
from collections.abc import Generator
from pathlib import Path
from typing import Any

import psutil

from astrometricslib._internal.drivers.file_staging import stage_file
from astrometricslib._internal.drivers.frame_check_store import DATABASE_NAME as FRAME_CHECK_DATABASE
from astrometricslib.foundation.config import AppConfiguration, get_configuration
from astrometricslib.foundation.errors import ConfigurationError, NotFoundError
from astrometricslib.foundation.unsaved_run import (
    bind_unsaved_run,
    unsaved_run_folder_of,
    unsaved_runs_directory,
)
from astrometricslib.models.processing_results import RunPlace
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import Stack, Target
from astrometricslib.pipelines.shared.provenance_recording import stacked_image_entity_id
from astrometricslib.pipelines.shared.stack_entries import check_stack, owner_of_stack

__all__ = ["UnsavedRunConfiguration", "bring_stack", "read_run_stack", "read_run_stars", "unsaved_library"]

_DATABASES = ("astrometrics.db", FRAME_CHECK_DATABASE)

_LINKED_FILES = (os.path.join("spectra", "*.fits"), "quality_apertures.json")
"""Files in every target's folder that a run reads, or replaces as a whole and
never changes in place: the spectra, which the equipment correction reads for
all targets, and the patches of sky in which a target's noise is measured."""

_kept_folders: list[tempfile.TemporaryDirectory] = []
"""The folders of this program's runs. Python removes them when it ends."""


class UnsavedRunConfiguration(AppConfiguration):
    """The settings in force, with the library and stacks folders of a run.

    Every other setting is read from the settings given, also after they
    change.

    Parameters
    ----------
    base : `AppConfiguration`
        The settings.
    library : `pathlib.Path`
        The run's own library folder.
    stacks : `pathlib.Path`, optional
        The folder of the stacks and spectra. Default: the library folder.
    """

    def __init__(self, base: AppConfiguration, library: Path, stacks: Path | None = None) -> None:
        self.__dict__.update(base.__dict__)
        self._library = library
        self._stacks = stacks or library
        # Found now: without a setting, both lie in the library folder.
        self._frames = base.get_frames_path()
        self._logs_database = base.get_logs_db_path()

    def get_library_path(self) -> Path:
        """Give the run's own library folder.

        Returns
        -------
        library_path : `pathlib.Path`
            The folder that holds the copied databases.
        """
        return self._library

    def get_stacks_path(self) -> Path:
        """Give the folder for the stacks and other files the run makes.

        Returns
        -------
        stacks_path : `pathlib.Path`
            The run's own library folder, unless another was given.
        """
        return self._stacks

    def get_frames_path(self) -> Path:
        """Give the folder of the real frames, which the run only reads.

        Returns
        -------
        frames_path : `pathlib.Path`
            The library's frames folder.
        """
        return self._frames

    def get_logs_db_path(self) -> str:
        """Give the library's own list of jobs, which lists this run too.

        Returns
        -------
        logs_db_path : `str`
            The logs database.
        """
        return self._logs_database


@contextlib.contextmanager
def unsaved_library(config: AppConfiguration, stack: Stack | None = None) -> Generator[AppConfiguration]:
    """Copy the library, and run the work inside on the copy.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings that name the library.
    stack : `Stack`, optional
        The stack the run works on. When an earlier run with ``save=False``
        made it, the library of that run is copied.

    Yields
    ------
    copied : `AppConfiguration`
        The settings that name the copy. They are also what
        `get_configuration` gives while the work runs.

    Notes
    -----
    The folder stays when the work succeeds, until the program ends, and is
    removed at once when it fails. `NotFoundError` is raised when the stack's
    own temporary files are gone.
    """
    source = _library_of(config, stack)
    root = unsaved_runs_directory()
    os.makedirs(root, exist_ok=True)
    _remove_left_over_folders(root)
    folder = tempfile.TemporaryDirectory(prefix=f"{os.getpid()}_", dir=root, ignore_cleanup_errors=True)
    try:
        copied = UnsavedRunConfiguration(config, Path(folder.name) / "library")
        _copy_library(source, copied)
        with bind_unsaved_run(copied):
            yield copied
    except BaseException:
        folder.cleanup()
        raise
    _kept_folders.append(folder)


def bring_stack(catalog: Any, stack: Stack) -> Stack:
    """Copy the files of a stack's target into the run's library.

    All the target's stacks are copied, because a run may read another one:
    spectroscopy reads the solution of the imaging stack.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog of the run's library.
    stack : `Stack`
        The stack, as the caller has it. It is not changed.

    Returns
    -------
    copied : `Stack`
        The entry for the copied file, in the run's library.

    Raises
    ------
    NotFoundError
        If the stack or its file does not exist.
    """
    from astrometricslib.pipelines.shared.target_records import save_run_target

    target, entry = owner_of_stack(catalog, stack)
    if not os.path.isfile(entry.stacked_image):
        raise NotFoundError(
            f"The stack file {entry.stacked_image} does not exist.", details={"stack": entry.stacked_image}
        )
    folder = os.path.join(str(catalog._config.get_stacks_path()), "lights", target.id)
    for position, each in enumerate(target.stacks):
        if os.path.isfile(each.stacked_image):
            _bring_files(target, each, folder, position)
    save_run_target(catalog, target)
    return entry


def read_run_stars(place: RunPlace) -> list[StellarObject]:
    """Read the stars a run saved, from the library it saved them in.

    Parameters
    ----------
    place : `RunPlace`
        The stars' ids and the library's folders.

    Returns
    -------
    stars : `list` [`StellarObject`]
        The stars. Each reads its light curve and spectra on first use.

    Raises
    ------
    NotFoundError
        If the run saved nothing in the library and its temporary files are
        gone.
    """
    from astrometricslib.pipelines.shared.star_catalog_queries import read_stars

    if not Path(place.library_folder).is_dir():
        raise NotFoundError(
            "The stars of this run are gone. A run with save=False keeps them only until the program that "
            "made the run ends.",
            details={"library": place.library_folder},
        )
    return read_stars(_storage_of(place), place.star_ids)


def read_run_stack(place: RunPlace, stack: Stack) -> Stack:
    """Read the stack of a run from the library the run saved it in.

    Parameters
    ----------
    place : `RunPlace`
        The library's folders.
    stack : `Stack`
        The stack as it was written with the result.

    Returns
    -------
    stack : `Stack`
        The library's entry, or the one given when the library has none.
    """
    if not Path(place.library_folder).is_dir():
        return stack
    targets = _storage_of(place).get_by_ids("target_catalog", [stack.target_id])
    entries = [entry for target in targets for entry in target.stacks]
    return next((entry for entry in entries if entry.stacked_image == stack.stacked_image), stack)


def _storage_of(place: RunPlace) -> Any:
    """Open the library a run saved its results in.

    Returns
    -------
    storage : `CatalogAccess`
        Its storage.
    """
    from astrometricslib._internal.drivers.catalog_access import CatalogAccess

    folders = Path(place.library_folder), Path(place.stacks_folder)
    return CatalogAccess(UnsavedRunConfiguration(get_configuration(), *folders))


def _bring_files(target: Target, entry: Stack, folder: str, position: int) -> None:
    """Copy one stack with the files beside it, and point its entry there.

    Parameters
    ----------
    target : `Target`
        The target.
    entry : `Stack`
        Its stack. It is changed to name the copy.
    folder : `str`
        The target's folder in the run's library.
    position : `int`
        The stack's place in the target's list. It names a folder of its own
        for a stack whose file name another one already has.
    """
    original = entry.stacked_image
    name = os.path.basename(original)
    if os.path.exists(os.path.join(folder, name)):
        folder = os.path.join(folder, str(position))
    os.makedirs(folder, exist_ok=True)
    stem = os.path.join(os.path.dirname(original), os.path.splitext(name)[0])
    for path in glob.glob(glob.escape(stem) + "*"):
        if os.path.isfile(path):
            # With the file times: the files beside a stack count only for a
            # stack of the same size and time.
            shutil.copy2(path, folder)
    manifest = os.path.join("groups", f"{os.path.basename(stem)}_manifest.json")
    if os.path.isfile(os.path.join(os.path.dirname(original), manifest)):
        os.makedirs(os.path.join(folder, "groups"), exist_ok=True)
        shutil.copy2(os.path.join(os.path.dirname(original), manifest), os.path.join(folder, manifest))
    entry.stacked_image = os.path.join(folder, name)
    # A result says which stack it was made from by an id worked out from the
    # stack's path.
    for summary in (getattr(entry._runs, field) for field in type(entry._runs).model_fields):
        if getattr(summary, "upstream_entity_id", None) == stacked_image_entity_id(target.id, original):
            summary.upstream_entity_id = stacked_image_entity_id(target.id, entry.stacked_image)


def _library_of(config: AppConfiguration, stack: Stack | None) -> AppConfiguration:
    """Give the settings of the library that holds a stack.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings of the real library.
    stack : `Stack` or `None`
        The stack a run works on.

    Returns
    -------
    source : `AppConfiguration`
        ``config``, or the settings of the earlier unsaved run that made the
        stack.

    Raises
    ------
    NotFoundError
        If the files of that earlier run are gone.
    """
    folder = None if stack is None else unsaved_run_folder_of(check_stack(stack).stacked_image)
    if folder is None:
        return config
    library = Path(folder) / "library"
    if not library.is_dir():
        raise NotFoundError(
            "This stack was made with save=False, and its temporary files are gone. "
            "They are kept only until the program that made them ends. Stack the frames again.",
            details={"stack": stack.stacked_image if stack is not None else ""},
        )
    return UnsavedRunConfiguration(config, library)


def _copy_library(source: AppConfiguration, copied: AppConfiguration) -> None:
    """Copy what the pipelines read of a library, all but the stacks.

    Parameters
    ----------
    source, copied : `AppConfiguration`
        The settings that name the library and its copy.
    """
    os.makedirs(copied.get_library_path())
    for name in _DATABASES:
        database = source.get_library_file_path(name)
        if database.is_file():
            with (
                contextlib.closing(
                    sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=30.0)
                ) as original,
                contextlib.closing(sqlite3.connect(copied.get_library_file_path(name))) as copy,
            ):
                original.backup(copy)
    calibration = source.get_library_file_path("calibration_frames.json")
    if calibration.is_file():
        shutil.copy2(calibration, copied.get_library_file_path(calibration.name))
    stacks, own = str(source.get_stacks_path()), str(copied.get_stacks_path())
    for name in _LINKED_FILES:
        for path in glob.glob(os.path.join(glob.escape(stacks), "lights", "*", name)):
            link = os.path.join(own, os.path.relpath(path, stacks))
            os.makedirs(os.path.dirname(link), exist_ok=True)
            try:
                stage_file(os.path.realpath(path), link)
            except ConfigurationError:
                # Windows cannot link to another drive. These files are small.
                shutil.copy2(path, link)


def _remove_left_over_folders(root: str) -> None:
    """Remove the folders of programs that were killed.

    Parameters
    ----------
    root : `str`
        The folder of all unsaved runs.
    """
    for name in os.listdir(root):
        owner = name.split("_")[0]
        if owner.isdigit() and not psutil.pid_exists(int(owner)):
            shutil.rmtree(os.path.join(root, name), ignore_errors=True)
