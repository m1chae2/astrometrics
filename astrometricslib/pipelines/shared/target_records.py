"""Target catalog operations.

This module contains the functions that actually save, load, update, and
delete targets (like galaxies or stars) in the catalog. It goes through
`CatalogAccess` to reach the database, the same way every other part of
the program does, so nothing here opens a database connection itself.
"""

import hashlib
import logging
import os
import sqlite3
import threading
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any

from astropy.coordinates import SkyCoord

from astrometricslib.foundation.errors import ConflictError, InvalidArgumentError, NotFoundError
from astrometricslib.foundation.jobs.runner import registered_job
from astrometricslib.models.target import Target, TargetCatalogValues
from astrometricslib.utilities.target_shape import fill_target_shape

logger = logging.getLogger(__name__)

#: File endings of a finished picture (as opposed to a FITS frame). The
#: library does not take such a file as a frame.
FINISHED_PICTURE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".tiff", ".tif"})


def is_finished_picture(path: str) -> bool:
    """Tell whether a file is a finished picture rather than a FITS frame.

    Parameters
    ----------
    path : `str`
        The file path.

    Returns
    -------
    bool
        `True` when the file ending is one of `FINISHED_PICTURE_EXTENSIONS`
        (upper or lower case).
    """
    return os.path.splitext(path)[1].lower() in FINISHED_PICTURE_EXTENSIONS


@contextmanager
def editing(api: Any, *target_ids: str) -> Generator[None]:
    """Keep the held targets' own contents while they are edited and saved.

    A reader on another thread takes the stored contents into a held target
    that has no unsaved edit. An edit made between that test and the taking
    would be lost. So the targets are named under the catalog lock before the
    edit, and a reader leaves a named one as it is. The lock is not held
    while the edit reads or moves files.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets.
    *target_ids : `str`
        The targets to be edited.

    Yields
    ------
    nothing : `None`
        While they are edited; save them before leaving.
    """
    with _catalog_lock(api):
        counts = api.__dict__.setdefault("_edited_targets", Counter())
        counts.update(target_ids)
    try:
        yield
    finally:
        with _catalog_lock(api):
            counts.subtract(target_ids)


def mark_touched(api: Any, target_id: str) -> None:
    """Remember that a target was changed so it can be saved later.

    This prevents accidentally saving over someone else's changes
    if only one target was modified but a bunch were loaded in memory.

    Parameters
    ----------
    api : `Any`
        The system that keeps track of loaded targets.
    target_id : `str`
        The name of the target just changed or looked at.
    """
    touched_ids = getattr(api, "_touched_target_ids", None)
    if touched_ids is None:
        touched_ids = set()
        api._touched_target_ids = touched_ids
    touched_ids.add(target_id)


_LOCK_CREATION_GUARD = threading.Lock()
"""Makes sure two threads do not each create the lock of the same catalog."""


def _catalog_lock(api: Any) -> threading.RLock:
    """Get the lock that guards the loaded targets.

    The backend answers several requests at the same time, and each one may
    refresh the loaded targets and the table of saved fingerprints. Without a
    lock, two refreshes could each replace the list and one would be lost.
    The lock can be taken again by the thread that holds it, so the functions
    here may call each other.

    Parameters
    ----------
    api : `Any`
        The system that keeps track of loaded targets.

    Returns
    -------
    lock : `threading.RLock`
        The catalog's lock, made on first use.
    """
    lock = api.__dict__.get("_catalog_lock")
    if lock is None:
        with _LOCK_CREATION_GUARD:
            lock = api.__dict__.get("_catalog_lock")
            if lock is None:
                lock = threading.RLock()
                api._catalog_lock = lock
    return lock


def _stored_targets_version(api: Any) -> int | None:
    """Read the write counter of the stored targets, if the storage keeps one.

    Parameters
    ----------
    api : `Any`
        The system that keeps track of loaded targets.

    Returns
    -------
    version : `int` or `None`
        How many writes the stored targets have had, by any program. `None`
        when the storage keeps no counter (the caller then reads the targets
        every time, as it always did).
    """
    reader = getattr(api._catalog_access, "get_dataset_version", None)
    if not callable(reader):
        return None
    try:
        version = reader("target_catalog")
    except OSError, ValueError, TypeError:
        return None
    return version if type(version) is int else None


def _fingerprint(target: Target) -> str:
    """Summarize everything a target holds as a short fixed-size code.

    Two targets with the same contents give the same code, and any edit to
    the target, its frames or its stacks changes it.

    Parameters
    ----------
    target : `Target`
        The target to summarize.

    Returns
    -------
    fingerprint : `str`
        A short code for the target's current contents.
    """
    # The private values of the frames (when a file was read and measured, and
    # how) and the stacks' own records of their runs are saved too, but they
    # are not in the JSON text of the target.
    private = [
        (frame.path, frame.__pydantic_private__, frame.quality.__pydantic_private__)
        for frame in target.frames
    ]
    runs = [stack._runs.model_dump_json() for stack in target.stacks]
    contents = f"{target.model_dump_json()}{private}{runs}"
    return hashlib.blake2b(contents.encode("utf-8"), digest_size=16).hexdigest()


def _saved_fingerprints(api: Any) -> dict[str, str]:
    """Get the codes of the target contents as last read or saved.

    Parameters
    ----------
    api : `Any`
        The system that keeps track of loaded targets.

    Returns
    -------
    fingerprints : `dict` [`str`, `str`]
        The code of each target's contents when this process last read it
        from storage or wrote it there, by target id. The dict is created on
        first use.
    """
    fingerprints = getattr(api, "_saved_fingerprints", None)
    if fingerprints is None:
        fingerprints = {}
        api._saved_fingerprints = fingerprints
    return fingerprints


def remember_stored_state(api: Any, targets: list[Any]) -> None:
    """Record that these targets match what is in storage right now.

    Later, `save_targets` writes only the targets whose contents have changed
    since this point, and `list_targets` refreshes only the ones that have
    not.

    Parameters
    ----------
    api : `Any`
        The system that keeps track of loaded targets.
    targets : `list`
        Targets just read from, or written to, storage.
    """
    with _catalog_lock(api):
        fingerprints = _saved_fingerprints(api)
        for target in targets:
            fingerprints[target.id] = _fingerprint(target)


def _has_unsaved_changes(api: Any, target: Target) -> bool:
    """Tell whether a target differs from what this process last stored.

    Parameters
    ----------
    api : `Any`
        The system that keeps track of loaded targets.
    target : `Target`
        The in-memory target to check.

    Returns
    -------
    changed : `bool`
        `True` if the target was edited since it was read or saved, or if
        this process has no record of its stored state.
    """
    return _fingerprint(target) != _saved_fingerprints(api).get(target.id)


def _find_target(targets: list[Any], target_id: str) -> Any | None:
    """Look for a target in the list, even if the name isn't perfectly typed.

    It tries an exact match first. If that fails, it tries replacing
    underscores with spaces, and then it tries ignoring spaces and capitals.

    Parameters
    ----------
    targets : `list`
        The list of targets to look through.
    target_id : `str`
        The name of the target to find.

    Returns
    -------
    target : `Any` or `None`
        The found target, or None if it wasn't in the list.
    """
    # 1. Exact match
    for target in targets:
        if target.id == target_id:
            return target

    # 2. Normalized space variant
    normalized_id = target_id.replace("_", " ")
    for target in targets:
        if target.id == normalized_id:
            return target

    # 3. Fuzzy case-insensitive space-ignoring match
    def fuzzy_normalize(name: str) -> str:
        """Normalize a target name for fuzzy comparison.

        Returns
        -------
        normalized_name : `str`
            The lowercased name with spaces, underscores (and
            hyphens, where applicable) removed.
        """
        return name.lower().replace(" ", "").replace("_", "")

    normalized_target_id = fuzzy_normalize(target_id)
    for target in targets:
        if fuzzy_normalize(target.id) == normalized_target_id:
            return target

    return None


def find_stored_target(catalog_access: Any, target_id: str) -> Any | None:
    """Read the stored targets and find one by name.

    The name is matched the same forgiving way `get_target` matches it. This
    is for code that has a catalog connection but no target catalog of its
    own, such as a worker process that handles one frame.

    Parameters
    ----------
    catalog_access : `Any`
        The connection to the stored catalog.
    target_id : `str`
        The name of the target to find.

    Returns
    -------
    target : `Any` or `None`
        The stored target, or `None` if no stored target matches.
    """
    return _find_target(catalog_access.get("target_catalog", {}) or [], target_id)


def _refresh_frames_in_place(held_frames: list[Any], stored_frames: list[Any]) -> list[Any]:
    """Build a frame list in the stored order, keeping held frame objects.

    A stacking job keeps references to the frame objects it was given and
    stamps them as it measures them. If a refresh replaced those objects, the
    stamps would land on frames the target no longer holds and be lost. So a
    frame whose path is still stored keeps its object, and the object's
    fields are refreshed from the stored record. A stored frame with a new
    path is added as it is. A held frame whose path is no longer stored is
    dropped.

    Parameters
    ----------
    held_frames : `list`
        The frames this process holds now.
    stored_frames : `list`
        The frames as stored.

    Returns
    -------
    frames : `list`
        The frames in the stored order, reusing held objects where possible.
    """
    held_by_path = {frame.path: frame for frame in held_frames}
    refreshed = []
    for stored_frame in stored_frames:
        held_frame = held_by_path.get(stored_frame.path)
        if held_frame is None or held_frame is stored_frame:
            refreshed.append(stored_frame)
            continue
        held_frame.__dict__.update(stored_frame.__dict__)
        # The private values are kept apart from the fields. Those of the
        # quality came over with the quality itself.
        held_frame.__pydantic_private__ = dict(stored_frame.__pydantic_private__)
        held_frame.__pydantic_fields_set__ = set(stored_frame.__pydantic_fields_set__)
        refreshed.append(held_frame)
    return refreshed


def _merge_stored_into_held(api: Any, held: Any, stored: Any) -> bool:
    """Move what is stored into the held target, unless it has unsaved edits.

    The held object stays the same object, so code that fetched it earlier
    keeps editing the object the catalog holds. Its frame objects are kept
    too (each is refreshed in place), so a job that stamps frames it holds
    does not lose its stamps. The stored target's baseline (what a later save
    compares with) moves over with its contents.

    Parameters
    ----------
    api : `Any`
        The system that keeps track of loaded targets.
    held : `Target`
        The target this process holds.
    stored : `Target`
        The same target as just read from storage.

    Returns
    -------
    merged : `bool`
        `True` when the held target now holds what is stored. `False` when it
        has unsaved edits and was left as it is.
    """
    if api.__dict__.get("_edited_targets", {}).get(held.id) or _has_unsaved_changes(api, held):
        return False
    # Same object, new contents: assigning fields one by one would check each
    # value again, so the stored values are moved over.
    frames = _refresh_frames_in_place(list(held.frames), list(stored.frames))
    held.__dict__.update(stored.__dict__)
    held.frames = frames
    held.__pydantic_fields_set__ = set(stored.__pydantic_fields_set__)
    _saved_fingerprints(api)[held.id] = _fingerprint(held)
    return True


def _stored_document_signs(api: Any) -> dict[str, tuple[int, str]] | None:
    """Read the sign of every stored target, if the storage gives one.

    A sign is the target's revision, which goes up with every save of the
    target, its frames or its stacks. Reading the signs is much cheaper than
    reading the targets themselves.

    Parameters
    ----------
    api : `Any`
        The system that keeps track of loaded targets.

    Returns
    -------
    signs : `dict` [`str`, `tuple` [`int`, `str`]] or `None`
        The sign of each stored target, by id, in the order a full read
        gives the targets. `None` when the storage gives no signs or could
        not be read; the caller then reads every target.
    """
    reader = getattr(api._catalog_access, "get_document_signs", None)
    if not callable(reader):
        return None
    try:
        signs = reader("target_catalog")
    except OSError, ValueError, TypeError:
        return None
    return signs if isinstance(signs, dict) else None


_MOST_DOCUMENTS_CHANGED_FRACTION = 0.5
"""Above this share of changed target documents, `list_targets` reads all.

When most documents changed (for example, a script rewrote the whole
catalog), reading the changed ones by id costs about as much as one full
read, and the full read is the simpler path. The result is the same either
way, so the value only affects speed. Design estimate, not measured.
"""


def _list_changed_documents(
    api: Any, signs: dict[str, tuple[int, str]], listed: dict[str, tuple[tuple[int, str], Any]]
) -> list[Any] | None:
    """Build the target list again, reading only the documents that changed.

    A held target whose stored sign is the one it had when it last took on
    the stored contents is kept as it is: a full read would give the same
    contents, or would keep the held object because of its unsaved edits.
    Every other stored target (changed, new, or held by a different object)
    is read by id and handled exactly as `list_targets` handles it. A held
    target whose document is no longer stored is dropped. The list is in the
    order of ``signs``, which is the order a full read gives.

    Parameters
    ----------
    api : `Any`
        The system that keeps track of loaded targets.
    signs : `dict` [`str`, `tuple` [`int`, `str`]]
        The stored sign of each target, read just now, before any document.
    listed : `dict` [`str`, `tuple` [`tuple` [`int`, `str`], `Target`]]
        For each target id: the sign of the stored document the held object
        last took on, and that object. It is replaced by the new record when
        the list is built.

    Returns
    -------
    targets : `list` or `None`
        The targets, the same as a full read gives. `None` when this path
        cannot give that answer (too many documents changed, or a document
        could not be read); the caller then reads every target.
    """
    held = {target.id: target for target in api._targets}
    unchanged_ids = set()
    for target_id, sign in signs.items():
        record = listed.get(target_id)
        if record is not None and record[0] == sign and held.get(target_id) is record[1]:
            unchanged_ids.add(target_id)
    read_ids = [target_id for target_id in signs if target_id not in unchanged_ids]
    if len(read_ids) > _MOST_DOCUMENTS_CHANGED_FRACTION * len(signs):
        return None
    try:
        stored_targets = api._catalog_access.get_by_ids("target_catalog", read_ids) if read_ids else []
    except (sqlite3.Error, OSError, ValueError) as problem:
        logger.debug("Reading the changed targets failed (%s); reading them all.", problem)
        return None
    stored_by_id = {stored.id: stored for stored in stored_targets}
    if set(stored_by_id) != set(read_ids):
        # A document was deleted or could not be decoded after its sign was
        # read. The full read handles both the way it always has.
        return None
    fingerprints = _saved_fingerprints(api)
    merged = []
    new_listed: dict[str, tuple[tuple[int, str], Any]] = {}
    for target_id, sign in signs.items():
        current = held.get(target_id)
        if target_id in unchanged_ids:
            merged.append(current)
            new_listed[target_id] = (sign, current)
            continue
        stored = stored_by_id[target_id]
        if current is None:
            merged.append(stored)
            fingerprints[stored.id] = _fingerprint(stored)
            new_listed[target_id] = (sign, stored)
            continue
        if _merge_stored_into_held(api, current, stored):
            new_listed[target_id] = (sign, current)
        merged.append(current)
    api._listed_documents = new_listed
    return merged


def _list_all_documents(api: Any, signs: dict[str, tuple[int, str]] | None) -> list[Any]:
    """Build the target list again from a full read of the stored targets.

    Parameters
    ----------
    api : `Any`
        The system that keeps track of loaded targets.
    signs : `dict` [`str`, `tuple` [`int`, `str`]] or `None`
        The stored sign of each target, read before the targets, or `None`.
        A target that takes on the stored contents is recorded with its sign,
        so the next call can skip it. A write made after the signs were read
        leaves a sign that no longer matches, so that target is read again
        next time; a sign is never newer than the contents it is kept with.

    Returns
    -------
    targets : `list`
        The stored targets, with held objects kept as `list_targets` says.
    """
    stored_targets = api._catalog_access.get("target_catalog", {}) or []
    held = {target.id: target for target in api._targets}
    fingerprints = _saved_fingerprints(api)
    merged = []
    new_listed: dict[str, tuple[tuple[int, str], Any]] = {}
    for stored in stored_targets:
        current = held.get(stored.id)
        sign = signs.get(stored.id) if signs is not None else None
        if current is None:
            merged.append(stored)
            fingerprints[stored.id] = _fingerprint(stored)
            if sign is not None:
                new_listed[stored.id] = (sign, stored)
            continue
        if _merge_stored_into_held(api, current, stored) and sign is not None:
            new_listed[stored.id] = (sign, current)
        merged.append(current)
    api._listed_documents = new_listed
    return merged


def list_targets(api: Any) -> list[Any]:
    """Return all the targets, seeing what other programs have saved.

    It reads the stored targets fresh, so a target another program added or
    changed shows up. A target this process already holds keeps its object:
    code that fetched it earlier (a stack that takes minutes to run) is still
    editing the object the catalog holds, so its edits are not lost. If the
    held target has no unsaved edits, the object is refreshed in place with
    what is stored. The frame objects are kept too (each is refreshed in
    place), so a job that stamps frames it holds does not lose its stamps. If
    the target has unsaved edits, the held object is kept as it is.

    When the storage's write counter shows that nothing was written since the
    last full read, and the held targets are the same ones, the read is
    skipped: the held targets already match storage, apart from unsaved
    edits, which are kept either way.

    When something was written, only the targets that changed are read.
    Each stored target has a sign (its revision) that is cheap to read. A
    held target whose sign is the same as when it last took on the stored
    contents is kept without reading or checking it; new and
    changed targets are read by id. Every target is read when there is no
    record of the last signs (the first refresh after the catalog read all
    the targets itself), when the storage gives no signs, when most
    documents changed, or when a document vanished while it was read. Both
    paths give the same targets in the same order.

    Every listed target counts as touched, so scripts that edit the targets
    they list can save them. A save writes only those that changed.

    Parameters
    ----------
    api : `Any`
        The system that manages the database connection.

    Returns
    -------
    targets : `list`
        A list of all targets in the database.
    """
    with _catalog_lock(api):
        # The counter is read before the signs, and the signs before the
        # documents, so a write made while they are read leaves the counter
        # or the sign behind and the next call reads that document again.
        version = _stored_targets_version(api)
        held_ids = tuple(target.id for target in api._targets)
        if version is not None and getattr(api, "_listed_state", None) == (version, held_ids):
            for target in api._targets:
                mark_touched(api, target.id)
            return api._targets
        signs = _stored_document_signs(api) if version is not None else None
        listed = api.__dict__.get("_listed_documents")
        merged = None
        if signs is not None and listed:
            merged = _list_changed_documents(api, signs, listed)
        if merged is None:
            merged = _list_all_documents(api, signs)
        api._targets = merged
        for target in merged:
            mark_touched(api, target.id)
        _record_listed_ids(api, version)
        return merged


def look_at_targets(api: Any) -> list[Any]:
    """Read every target, as `list_targets` does, marking none as changed.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets.

    Returns
    -------
    targets : `list`
        Every target. Looking is not editing, so none is saved later because
        of this read.
    """
    with _catalog_lock(api):
        touched_before = set(getattr(api, "_touched_target_ids", set()))
        try:
            return list(list_targets(api))
        finally:
            api._touched_target_ids = touched_before


def record_listed_state(api: Any, version: int | None) -> None:
    """Remember that the held targets were read when storage was at `version`.

    The catalog calls this after its first read, so the first refresh can
    be skipped when nothing has been written since. The held targets were
    read without their document signs, so the record of the signs is
    cleared, and the first refresh after a write reads every target.

    Parameters
    ----------
    api : `Any`
        The system that manages the loaded targets.
    version : `int` or `None`
        The storage's write counter read before the targets were read, or
        `None` if there is none.
    """
    with _catalog_lock(api):
        _record_listed_ids(api, version)
        api._listed_documents = {}


def _record_listed_ids(api: Any, version: int | None) -> None:
    """Remember the write counter and the ids of the held targets.

    Parameters
    ----------
    api : `Any`
        The system that manages the loaded targets.
    version : `int` or `None`
        The storage's write counter read before the targets were read, or
        `None` if there is none.
    """
    api._listed_state = None if version is None else (version, tuple(t.id for t in api._targets))
    api._refreshed_versions = {} if version is None else {t.id: version for t in api._targets}


def refresh_target(api: Any, target_id: str) -> None:
    """Bring one held target up to date with storage, reading only its row.

    This is for a caller that wants one target and has no use for the rest.
    Reading all the targets takes about 0.3 s on a library of 56 targets, and
    reading one takes about 10 ms. If the storage's write counter has not
    moved since this target was last read, nothing is read at all.

    The outcome is the same as `list_targets` followed by `get_target`: the
    held object is refreshed in place unless it has unsaved edits. If this
    process does not hold the target (a program added it, or the name is
    spelled differently), if its stored row is gone, or if the storage keeps
    no counter, all the targets are read, as `list_targets` does.

    Parameters
    ----------
    api : `Any`
        The system that manages the loaded targets.
    target_id : `str`
        The name of the target, matched loosely.
    """
    with _catalog_lock(api):
        version = _stored_targets_version(api)
        if version is None:
            list_targets(api)
            return
        held = _find_target(api._targets, target_id)
        if held is None:
            list_targets(api)
            return
        refreshed = api.__dict__.setdefault("_refreshed_versions", {})
        if refreshed.get(held.id) != version:
            stored = api._catalog_access.get_by_ids("target_catalog", [held.id])
            if not stored:
                list_targets(api)
                return
            _merge_stored_into_held(api, held, stored[0])
            refreshed[held.id] = version
        for target in api._targets:
            mark_touched(api, target.id)


def get_target(api: Any, target_id: str) -> Any | None:
    """Find a specific target by its name.

    It looks in already-loaded memory first so unsaved changes aren't wiped
    out. If it's not there, it checks the hard drive for
    newly added targets.

    Parameters
    ----------
    api : `Any`
        The system managing the loaded targets.
    target_id : `str`
        The name of the target to find.

    Returns
    -------
    target : `Any` or `None`
        The target object if found, otherwise None.
    """
    with _catalog_lock(api):
        target = _find_target(api._targets, target_id)

        if target is None:
            known_ids = {existing.id for existing in api._targets}
            for fresh_target in api._catalog_access.get("target_catalog", {}) or []:
                if fresh_target.id not in known_ids:
                    api._targets.append(fresh_target)
                    remember_stored_state(api, [fresh_target])
            target = _find_target(api._targets, target_id)

        if target is not None:
            mark_touched(api, target.id)
        return target


def find_target(api: Any, target_id: str) -> Any | None:
    """Find a target by its id, up to date with what storage holds.

    The target is first brought up to date with storage (`refresh_target`),
    which reads nothing when nothing was written since the last read, so a
    target another program added or changed is seen.

    Parameters
    ----------
    api : `Any`
        The system managing the loaded targets.
    target_id : `str`
        The target's id. Underscores, spaces and capital letters may differ.

    Returns
    -------
    target : `Target` or `None`
        The target, or `None` when no target matches.

    Raises
    ------
    InvalidArgumentError
        If ``target_id`` is not a non-empty string.
    """
    if not isinstance(target_id, str) or not target_id.strip():
        raise InvalidArgumentError("target_id must be a non-empty target id.")
    refresh_target(api, target_id)
    return get_target(api, target_id)


def assign_configurations(api: Any, target: Target) -> None:
    """Point each of a target's frames at its observatory configuration.

    Creates the configurations the frames imply when none covers them (see
    `astrometricslib.pipelines.shared.equipment`). A store that cannot be
    reached leaves the frames as they are, with one warning: the frames are
    still indexed.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets; it holds the settings.
    target : `Target`
        The target. Its frames are changed in place.
    """
    from astrometricslib._internal.drivers.observatory_configuration_store import (
        ObservatoryConfigurationStore,
    )
    from astrometricslib.foundation.errors import AstrometricsError
    from astrometricslib.pipelines.shared.equipment import seed_configurations

    try:
        seed_configurations(ObservatoryConfigurationStore(api._config), api._config, [target])
    except (sqlite3.Error, OSError, AstrometricsError) as problem:
        logger.warning("Could not match the frames of %r to their configurations: %s", target.id, problem)


def add_target(api: Any, target: Target) -> Target:
    """Add a `Target` object to the catalog and save it.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets.
    target : `Target`
        The target. One with the id of a held target replaces nothing: the
        held one is saved as it is.

    Returns
    -------
    target : `Target`
        The target the catalog now holds under that id.
    """
    with _catalog_lock(api):
        held = _find_target(api._targets, target.id)
        is_new = held is None or held.id != target.id
        if is_new:
            api._targets.append(target)
            held = target
        mark_touched(api, held.id)
        save_targets(api)
    if is_new:
        api._download_star_tiles(held)
    return held


def create_new_target(api: Any, name: str, sky: SkyCoord | None, simbad: Callable[[], Any]) -> Target:
    """Create a target that is not in the library yet, with its position.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets.
    name : `str`
        The target's id. Underscores are turned into spaces.
    sky : `astropy.coordinates.SkyCoord` or `None`
        The position. `None` looks it up (see
        `name_resolution.look_up_new_target`); a name nobody knows still
        makes the target, with no position.
    simbad : `Callable`
        Gives the SIMBAD driver, when one is needed.

    Returns
    -------
    target : `Target`
        The new target.

    Raises
    ------
    InvalidArgumentError
        If ``name`` is not text or is empty, or ``sky`` is not one position.
    ConflictError
        If the library has a target of that name.
    """
    from astrometricslib.pipelines.shared.name_resolution import look_up_new_target

    if not isinstance(name, str) or not name.strip():
        raise InvalidArgumentError("A target needs a non-empty name.")
    if sky is not None and not (isinstance(sky, SkyCoord) and sky.isscalar):
        raise InvalidArgumentError("sky must be one astropy SkyCoord.")
    target_id = name.replace("_", " ").strip()
    existing = find_target(api, target_id)
    if existing is not None:
        raise ConflictError(
            f"The library already has the target {existing.id!r}. Read it with targets.get.",
            details={"target": existing.id},
        )
    catalog = None
    # The job is started before the lookup, so a library that another program
    # holds is refused at once.
    with registered_job(job_type="target", target_id=target_id):
        if sky is None:
            sky, catalog = look_up_new_target(target_id, simbad)
        return create_target(api, target_id, sky=sky, catalog=catalog)


def reindex_frames(
    target: Target,
    prune_missing: bool = False,
    catalog_access=None,  # ruff: ignore[missing-type-function-argument]
    refresh_headers: bool = False,
) -> list[str]:
    """Update the saved list of images from the actual files on disk.

    This function adds any new image files it finds and updates
    the frame list. If `refresh_headers` is True, it will also
    re-read the FITS header data for files already known.

    Returns
    -------
    updated : `list` [`str`]
        The known files whose header was read again.
    """
    from astrometricslib.pipelines.shared import frame_scanning

    if catalog_access is None:
        from astrometricslib._internal.drivers.catalog_access import CatalogAccess

        catalog_access = CatalogAccess()

    if prune_missing:
        target.frames = [
            f
            for f in target.frames
            if catalog_access.exists("raw_frame", {"path": f.path})
            and not any(k in f.path.lower() for k in ("_stacked", "starless", "starmask"))
        ]

    return frame_scanning.scan_target_directory(
        target, catalog_access.config.get_frames_path(), refresh_headers=refresh_headers
    )


def create_target(
    api: Any, target_id: str, sky: SkyCoord | None = None, catalog: TargetCatalogValues | None = None
) -> Any:
    """Create a new target and look for its image files on the hard drive.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets.
    target_id : `str`
        The name for the new target.
    sky : `astropy.coordinates.SkyCoord`, optional
        The new target's position.
    catalog : `TargetCatalogValues`, optional
        What the catalogs say about it.

    Returns
    -------
    target : `Any`
        The newly created target (or the existing one if it already was there).
    """
    normalized_id = target_id.replace("_", " ")
    existing = get_target(api, normalized_id)
    if existing:
        return existing

    new_target = Target(id=normalized_id, sky=sky, catalog=catalog)
    fill_target_shape(new_target)

    # Scan filesystem for frames matching the new target ID
    reindex_frames(new_target)
    # Held until it is saved: a listing on another thread builds the targets
    # again from storage, and would drop one that is not there yet.
    with _catalog_lock(api):
        existing = _find_target(api._targets, normalized_id)
        if existing is not None:
            return existing
        api._targets.append(new_target)
        mark_touched(api, new_target.id)
        save_targets(api)
    api._download_star_tiles(new_target)
    return new_target


def update_target(api: Any, target: Target, changes: dict[str, Any]) -> Target:
    """Change fields of a target, save it, and give it back.

    A new id has its underscores turned into spaces. A position typed in by
    a person is trusted: changing ``sky`` clears ``sky_unverified`` unless
    it is given too.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets.
    target : `Target`
        The target. The catalog's own object for it is changed.
    changes : `dict` [`str`, `Any`]
        Field name -> new value.

    Returns
    -------
    target : `Target`
        The changed target.

    Raises
    ------
    InvalidArgumentError
        If a name is not a field of `Target`, or a value does not fit it.
    NotFoundError
        If the catalog holds no target with the target's id.
    """
    from pydantic import ValidationError

    unknown = sorted(key for key in changes if key not in Target.model_fields)
    if unknown:
        raise InvalidArgumentError(f"Target has no field {', '.join(unknown)}.", details={"unknown": unknown})
    with _catalog_lock(api):
        held = get_target(api, target.id)
        if held is None:
            raise NotFoundError(
                f"No target with id {target.id!r} in the library.", details={"target": target.id}
            )
        try:
            for key, value in changes.items():
                if key == "id" and isinstance(value, str):
                    value = value.replace("_", " ")
                setattr(held, key, value)
        except ValidationError as error:
            raise InvalidArgumentError(
                f"Cannot update {target.id!r}: {error}", details={"target": target.id}
            ) from error
        if "sky" in changes and "sky_unverified" not in changes:
            held.sky_unverified = False
        mark_touched(api, held.id)
        if _has_unsaved_changes(api, held):
            with registered_job(job_type="target", target_id=held.id):
                save_targets(api)
    if "sky" in changes:
        api._download_star_tiles(held)
    return held


def forget_target(api: Any, target_id: str) -> None:
    """Drop a target from memory after its rows were deleted.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets.
    target_id : `str`
        The id of the deleted target.
    """
    with _catalog_lock(api):
        api._targets = api._catalog_access.get("target_catalog", {}) or []
        getattr(api, "_touched_target_ids", set()).discard(target_id)
        _saved_fingerprints(api).pop(target_id, None)
        remember_stored_state(api, api._targets)


def save_targets(api: Any) -> None:
    """Save changes back to the database.

    This writes only the targets that were touched and that really changed
    since this process read or last saved them. A target that was only
    looked at is left alone, so a stale copy of it cannot overwrite what
    another program saved in the meantime.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets.
    """
    with _catalog_lock(api):
        touched_ids = getattr(api, "_touched_target_ids", None)
        if not touched_ids:
            return

        if not hasattr(api._catalog_access, "merge_and_record"):
            api._catalog_access.put(api._targets, "target_catalog", {})
            remember_stored_state(api, api._targets)
            return

        changed_targets = [
            target
            for target in api._targets
            if target.id in touched_ids and _has_unsaved_changes(api, target)
        ]
        if not changed_targets:
            return

        api._catalog_access.merge_and_record(
            "target_catalog", changed_targets, lambda existing_target, updated_target: updated_target
        )
        remember_stored_state(api, changed_targets)


def save_run_target(api: Any, target: Target) -> None:
    """Save the one target a pipeline run changed.

    Only what changed since the target was read is written, so an older copy
    does not undo what another program saved. No other target is written.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets.
    target : `Target`
        The target the run worked on.
    """
    with _catalog_lock(api):
        api._catalog_access.put(target, "target_record", {})
        if _find_target(api._targets, target.id) is target:
            remember_stored_state(api, [target])


def merge_quality_stamps(existing_target: Target | None, updated_target: Target) -> Target:
    """Copy only the measurement stamps of the frames onto the stored target.

    The frame measurement job stamps each frame it measures with the size and
    change time its file had (``_quality_measured_file_size`` and
    ``_quality_measured_file_modified_ns``) and with the fingerprint of the
    frame metrics it covered (``_quality_measured_metric_set``), and gives it
    the star width, roundness and sky glow it measured. The live check adds
    its word and the drift. Another
    program, or another part of this one, may have changed the stored target
    since the job loaded it: new frames, a new stack, edited settings. Saving
    the whole in-memory target would overwrite those changes. This merge
    function takes the stored target as it is and sets only those fields on
    its frames, matching frames by path. A frame the stored target
    does not hold is ignored. A frame whose in-memory stamp is empty leaves
    the stored stamp alone.

    Parameters
    ----------
    existing_target : `Target` or `None`
        The target as stored right now, or `None` when none is stored.
    updated_target : `Target`
        The in-memory target whose frames carry the new stamps.

    Returns
    -------
    merged : `Target`
        The stored target with the new stamps. When nothing is stored, the
        in-memory target (there is nothing to overwrite).
    """
    if existing_target is None:
        return updated_target
    stamped_by_path = {
        frame.path: frame for frame in updated_target.frames if frame._quality_measured_file_size is not None
    }
    for frame in existing_target.frames:
        stamped = stamped_by_path.get(frame.path)
        if stamped is not None:
            frame._quality_measured_file_size = stamped._quality_measured_file_size
            frame._quality_measured_file_modified_ns = stamped._quality_measured_file_modified_ns
            frame._quality_measured_metric_set = stamped._quality_measured_metric_set
            frame.quality.sky_glow = stamped.quality.sky_glow
            if stamped.quality._star_width_method is not None:
                frame.quality.star_width_px = stamped.quality.star_width_px
                frame.quality.star_roundness = stamped.quality.star_roundness
                frame.quality.saturated_star_fraction = stamped.quality.saturated_star_fraction
                frame.quality._star_width_method = stamped.quality._star_width_method
            # A judged frame stays judged: a stale copy with no word keeps it.
            if stamped.quality.verdict is not None or stamped.quality.drift_px is not None:
                frame.quality.verdict = stamped.quality.verdict
                frame.quality.drift_px = stamped.quality.drift_px
    return existing_target


def save_quality_stamps(api: Any, target: Target) -> None:
    """Save a target's frame measurement stamps without touching anything else.

    The save reads the stored target and the new stamps are merged into it
    in one transaction (`merge_quality_stamps`), so a long measurement
    run can save its progress without overwriting changes made elsewhere in
    the meantime. The in-memory target is not marked as saved: any other edit
    it holds is still saved later by `save_targets`.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets.
    target : `Target`
        The target whose frames were stamped.
    """
    if not hasattr(api._catalog_access, "merge_and_record"):
        save_targets(api)
        return
    api._catalog_access.merge_and_record("target_catalog", [target], merge_quality_stamps)


def read_saved_target(api: Any, target_id: str) -> Any | None:
    """Read one target's saved record straight from storage.

    The in-memory catalog is not used, so the answer is what another program
    would see.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets.
    target_id : `str`
        The exact id of the target.

    Returns
    -------
    target : `Any` or `None`
        The stored target, or `None` if nothing is stored under that id.
    """
    stored = api._catalog_access.get_by_ids("target_catalog", [target_id])
    return stored[0] if stored else None
