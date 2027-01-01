"""Locks that stop two programs from using the same thing at once.

Some resources on this computer can only safely be used by one program
at a time -- a telescope mount, a camera, or a copy of Siril that would
otherwise fight over the same scratch files. These helpers hand out
permission slips for those resources.

The locks live in real files on disk and are enforced by the operating
system, which matters: a lock kept only in memory would be invisible to
a second program. Because these use the operating system's file locks
(through the `filelock` package, which uses the right kind of lock on each
system), the batch script and the backend service can both ask for "the
Siril slot" and the operating system will make one of them wait.

This module is about coordinating programs, not about storing data --
the storage side lives in `astrometricslib.foundation.storage.local_database`.
"""

import atexit
import contextlib
import contextvars
import json
import logging
import os
import threading
import time
from collections.abc import Callable, Generator

import filelock
import psutil

from astrometricslib.foundation.errors import ConflictError, ProcessingError
from astrometricslib.foundation.paths import locks_directory
from astrometricslib.foundation.run_abandonment import raise_if_abandoned
from astrometricslib.foundation.unsaved_run import in_unsaved_run

logger = logging.getLogger(__name__)


# How often a work item that is waiting for a slot reports who it is waiting
# behind. Five minutes: a normal stack or analysis takes minutes, so a shorter
# period would fill the log during an ordinary queue, while a holder that has
# stopped making progress shows up well inside an hour. A chosen value, not a
# measured one.
HOLDER_REPORT_INTERVAL_SECONDS = 300.0


class DeviceInUseError(ConflictError):
    """Raised when a locked resource is already held by another process."""


class LibraryInUseError(ConflictError):
    """Raised when another process holds the library, so a write is refused.

    One program at a time may change the library. The first one that writes
    claims it and keeps the claim until it exits. Any other program can read,
    but its writes raise this error before anything is changed.
    """


# The resources whose slot the calling work already holds. A slot taken again
# by the same work is reused (see `acquire_resource_slot`).
_held_resource_names: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "held_resource_names", default=()
)


def _holder_file_path(lock_path: str) -> str:
    """Give the path of the file that says who holds a slot.

    Parameters
    ----------
    lock_path : `str`
        Path of the slot's lock file.

    Returns
    -------
    holder_path : `str`
        The lock path with ``.lock`` replaced by ``.holder.json``.
    """
    return os.path.splitext(lock_path)[0] + ".holder.json"


def _write_holder_file(lock_path: str, work_name: str) -> str | None:
    """Record that this process now holds the slot, without ever failing.

    The file is information for people reading logs. It does not decide who
    holds the slot (the operating system lock does), so any error here is
    logged at debug level and ignored.

    Parameters
    ----------
    lock_path : `str`
        Path of the slot's lock file.
    work_name : `str`
        Name of the work holding the slot.

    Returns
    -------
    holder_path : `str` or `None`
        The file written, or `None` if it could not be written.
    """
    holder_path = _holder_file_path(lock_path)
    temporary_path = f"{holder_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        record = {"process_id": os.getpid(), "work_name": work_name, "started_at": time.time()}
        with open(temporary_path, "w", encoding="utf-8") as holder_file:
            json.dump(record, holder_file)
        # Replace in one step, so a reader never sees half a record.
        os.replace(temporary_path, holder_path)
    except (OSError, TypeError, ValueError) as write_error:
        logger.debug("Could not record the holder of %s: %s", lock_path, write_error)
        with contextlib.suppress(OSError):
            os.unlink(temporary_path)
        return None
    return holder_path


def _remove_holder_file(holder_path: str | None) -> None:
    """Delete a holder file when its slot is given back, ignoring errors.

    Parameters
    ----------
    holder_path : `str` or `None`
        File returned by `_write_holder_file`.
    """
    if holder_path is None:
        return
    with contextlib.suppress(OSError):
        os.unlink(holder_path)


def _process_is_alive(process_id: int) -> bool:
    """Say whether a process with this id exists on this computer.

    Parameters
    ----------
    process_id : `int`
        The process id to look for.

    Returns
    -------
    alive : `bool`
        `False` only when the system says no such process exists (`psutil`
        reads the process list, so a process we may not signal still counts
        as alive).
    """
    if process_id <= 0:
        return False
    return psutil.pid_exists(process_id)


def list_slot_holders(resource_name: str, max_slots: int = 1) -> list[dict]:
    """List the live holders recorded for a resource's slots.

    Missing, unreadable or half-written holder files are skipped, and so is a
    file left by a process that no longer exists. Never raises: this is
    information only.

    Parameters
    ----------
    resource_name : `str`
        Name of the shared resource (for example "job").
    max_slots : `int`
        How many slots the resource has.

    Returns
    -------
    holders : `list` [`dict`]
        One entry per live holder with keys ``slot_index``,
        ``process_id``, ``work_name`` and ``held_seconds``.
    """
    holders: list[dict] = []
    try:
        lock_folder = locks_directory()
    except OSError:
        return holders
    for slot_index in range(max(1, max_slots)):
        lock_path = os.path.join(lock_folder, f"{resource_name}_slot_{slot_index}.lock")
        try:
            with open(_holder_file_path(lock_path), encoding="utf-8") as holder_file:
                record = json.load(holder_file)
            process_id = int(record["process_id"])
            started_at = float(record["started_at"])
            work_name = str(record.get("work_name", ""))
        except OSError, ValueError, TypeError, KeyError, AttributeError:
            continue
        if not _process_is_alive(process_id):
            continue
        holders.append({
            "slot_index": slot_index,
            "process_id": process_id,
            "work_name": work_name,
            "held_seconds": max(0.0, time.time() - started_at),
        })
    return holders


def describe_slot_holders(resource_name: str, max_slots: int = 1) -> str:
    """Write one line saying who holds the slots of a resource.

    Parameters
    ----------
    resource_name : `str`
        Name of the shared resource.
    max_slots : `int`
        How many slots the resource has.

    Returns
    -------
    description : `str`
        Holders joined by semicolons, each as name, process id and minutes
        held, or a sentence saying no live holder is recorded.
    """
    holders = list_slot_holders(resource_name, max_slots)
    if not holders:
        return "no live holder recorded"
    return "; ".join(
        f"{holder['work_name'] or 'unnamed work'} (process {holder['process_id']}, "
        f"{holder['held_seconds'] / 60.0:.1f} min)"
        for holder in holders
    )


@contextlib.contextmanager
def file_lock(lock_path: str, blocking: bool = False) -> Generator[filelock.FileLock]:
    """Acquire a process-safe file lock (`filelock`).

    The lock is exclusive and held by an open file until the `with` block
    ends. Each call makes its own `filelock.FileLock` (not a shared,
    reusable one), so a second request for the same path fails or waits,
    whether it comes from another process or from another thread of this
    one. `filelock` keeps one lock per object, and a reused object would let
    a second thread in.

    Parameters
    ----------
    lock_path : `str`
        Absolute path to the descriptor lock file.
    blocking : `bool`, optional
        If `True`, wait for the lock instead of failing immediately.
        Default `False`. Intended for calls expected to briefly
        overlap themselves (e.g. rapid-fire jog start/stop), where the
        hold time is negligible and failing fast would surface as a
        spurious user-facing error rather than a real conflict.

    Yields
    ------
    lock : `filelock.FileLock`
        The held lock, for the duration of the `with` block.

    Raises
    ------
    DeviceInUseError
        Raised if the target descriptor lock file is held by another
        process or thread and `blocking` is `False`.
    """
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    # `is_singleton=False` and `thread_local=True` are the defaults, written
    # out because the behavior depends on them (see above).
    lock = filelock.FileLock(lock_path, timeout=-1 if blocking else 0, is_singleton=False, thread_local=True)
    try:
        lock.acquire()
    except filelock.Timeout as lock_held:
        raise DeviceInUseError(
            f"Resource descriptor is locked by another active process: {lock_path}",
            details={"lock_path": lock_path},
        ) from lock_held
    try:
        yield lock
    finally:
        lock.release()


@contextlib.contextmanager
def acquire_resource_slot(
    app_config=None,  # ruff: ignore[missing-type-function-argument]
    resource_name: str = "",
    max_slots: int = 1,
    poll_interval_seconds: float = 0.5,
    work_name: str = "",
    wait_logger: logging.Logger | None = None,
    on_wait: Callable[[], None] | None = None,
) -> Generator[None]:
    """Acquire one of a limited number of OS-level slots for a resource.

    Round-robins over max_slots lock files (one per resource) under
    the locks folder (see `locks_directory`), attempting a non-blocking
    file_lock() on each
    in turn, and sleeps briefly between full sweeps if every slot is
    currently held elsewhere. Unlike an in-process
    multiprocessing.Semaphore, this is respected by any process on the
    machine invoking the same resource (e.g. the offline batch script
    and the backend service both running Siril), since it is backed by
    operating-system file locks rather than in-memory state scoped to one
    process tree.

    Parameters
    ----------
    app_config
        Unused. Kept so existing callers keep working; the lock files live
        in `locks_directory`, not in the library.
    resource_name : `str`
        Name of the shared resource being limited (e.g. "siril", "gpu").
    max_slots : `int`
        Maximum number of concurrent holders allowed for this resource.
    poll_interval_seconds : `float`
        How long to sleep between sweeps when every slot is held.
    work_name : `str`, optional
        Name of the work taking the slot (a target or job), written next to
        the lock file so a waiter can say who it is behind. Defaults to the
        name of the calling thread.
    wait_logger : `logging.Logger`, optional
        Extra logger that receives the "still waiting" reports, besides this
        module's logger.
    on_wait : `Callable`, optional
        Called once, the first time every slot is found held, so a caller
        can say that it waits. A free slot never calls it.

    Waiting has no time limit, except that a run given up on stops waiting
    (`RunAbandonedError`, see `run_abandonment`). The run is checked before
    the first try, after every sweep, and again once a slot is won, so a
    cancelled run never starts its work, even if the slot frees at the same
    moment. The check waits at most `poll_interval_seconds`. Every
    `HOLDER_REPORT_INTERVAL_SECONDS` a waiter logs which holders it is
    behind and for how long. The holder record is information only; the
    operating system lock alone decides who holds a slot, and a failure to
    read or write the record never delays it.

    A slot the calling work already holds is reused, not taken again: a
    nested request for the same resource runs at once inside the slot already
    held. Without this, two jobs that each hold one slot and each ask for a
    second one wait for each other forever (the cause of two stacks hanging
    together). The work must be running in the same thread, or in a copy of
    its context (see `contextvars.copy_context`), for this to apply.

    Yields
    ------
    None
        The caller's code runs while holding one of the resource slots.
    """
    lock_folder = locks_directory()
    max_slots = max(1, max_slots)

    if resource_name in _held_resource_names.get():
        # This work already holds a slot of the resource. Asking again would
        # queue behind other work for a second slot, and two jobs that each
        # hold one slot and wait for another would wait for each other
        # forever.
        yield
        return

    # A run given up on before it asked never takes a slot.
    raise_if_abandoned()

    work_name = work_name or threading.current_thread().name
    wait_started_at = time.monotonic()
    next_report_at = wait_started_at + HOLDER_REPORT_INTERVAL_SECONDS
    has_waited = False
    while True:
        for slot_index in range(max_slots):
            lock_path = os.path.join(lock_folder, f"{resource_name}_slot_{slot_index}.lock")
            try:
                with file_lock(lock_path):
                    # The slot may have freed just as the run was given up
                    # on. Leaving here gives the lock back, and no work runs.
                    raise_if_abandoned()
                    holder_path = _write_holder_file(lock_path, work_name)
                    held_token = _held_resource_names.set((*_held_resource_names.get(), resource_name))
                    try:
                        yield
                    finally:
                        _held_resource_names.reset(held_token)
                        _remove_holder_file(holder_path)
                return
            except DeviceInUseError:
                continue
        if not has_waited:
            has_waited = True
            if on_wait is not None:
                on_wait()
        time.sleep(poll_interval_seconds)
        # A run given up on stops waiting for a slot it will not use.
        raise_if_abandoned()
        if time.monotonic() >= next_report_at:
            next_report_at = time.monotonic() + HOLDER_REPORT_INTERVAL_SECONDS
            _report_wait(resource_name, max_slots, work_name, time.monotonic() - wait_started_at, wait_logger)


def _report_wait(
    resource_name: str,
    max_slots: int,
    work_name: str,
    waited_seconds: float,
    wait_logger: logging.Logger | None,
) -> None:
    """Log that work is still waiting for a slot, and behind whom.

    Never raises.

    Parameters
    ----------
    resource_name : `str`
        Name of the shared resource.
    max_slots : `int`
        How many slots the resource has.
    work_name : `str`
        Name of the waiting work.
    waited_seconds : `float`
        How long it has waited so far.
    wait_logger : `logging.Logger` or `None`
        Extra logger for the report.
    """
    try:
        message = (
            f"{work_name} has waited {waited_seconds / 60.0:.1f} min for a '{resource_name}' slot; "
            f"behind: {describe_slot_holders(resource_name, max_slots)}"
        )
        logger.info(message)
        if wait_logger is not None:
            wait_logger.info(message)
    except Exception:  # information only: must never stop a slot being taken
        logger.debug("Could not report slot holders", exc_info=True)


# Name of the slot resource that records which process may write the library.
LIBRARY_CLAIM_RESOURCE = "library_writer"

# The claims this process holds, by lock file path. Keyed by path so a test
# that points the locks folder somewhere new gets a fresh claim.
_library_claims: dict[str, filelock.FileLock] = {}
_library_claims_guard = threading.Lock()

_temporary_claims: set[str] = set()
"""Claims a job took, to be given back when the last job ends."""

_claim_scopes: dict[str, int] = {}
"""The jobs running now, by claim file."""

_IN_CLAIM_SCOPE: contextvars.ContextVar[bool] = contextvars.ContextVar("library_claim_scope", default=False)


def _library_claim_path() -> str:
    """Give the path of the lock file that stands for the library claim.

    Returns
    -------
    lock_path : `str`
        The file for the one slot of `LIBRARY_CLAIM_RESOURCE`.
    """
    return os.path.join(locks_directory(), f"{LIBRARY_CLAIM_RESOURCE}_slot_0.lock")


def _command_line_of_this_process() -> str:
    """Give the command that started this process, for the holder record.

    Returns
    -------
    command : `str`
        The command line, or the process name if the command line cannot be
        read.
    """
    try:
        return " ".join(psutil.Process().cmdline()) or psutil.Process().name()
    except psutil.Error:
        return "unknown program"


def _holder_is_ancestor(holder_process_id: int) -> bool:
    """Say whether a process is a parent, grandparent and so on of this one.

    A worker process started by the process that holds the claim works for
    that holder, so it may write too.

    Parameters
    ----------
    holder_process_id : `int`
        The process id named in the holder record.

    Returns
    -------
    is_ancestor : `bool`
        `True` if that process is above this one in the process tree.
    """
    try:
        return any(parent.pid == holder_process_id for parent in psutil.Process().parents())
    except psutil.Error:
        return False


def _describe_library_holder() -> dict:
    """Read who holds the library claim, from the holder file.

    Returns
    -------
    holder : `dict`
        Keys ``process_id`` (`int` or `None`) and ``command`` (`str`). Both
        are empty when the record is missing or stale.
    """
    holders = list_slot_holders(LIBRARY_CLAIM_RESOURCE)
    if not holders:
        return {"process_id": None, "command": ""}
    return {"process_id": holders[0]["process_id"], "command": holders[0]["work_name"]}


def library_holder() -> dict | None:
    """Say who else holds the library claim, without taking it.

    Never claims. A process that holds the claim itself, or whose parent
    holds it, gets `None`, as does everyone when nobody holds it.

    Returns
    -------
    holder : `dict` or `None`
        ``{"process_id": ..., "command": ...}`` for the other process that
        holds the claim, or `None` if this process may write.
    """
    lock_path = _library_claim_path()
    with _library_claims_guard:
        if lock_path in _library_claims:
            return None
    probe = filelock.FileLock(lock_path, timeout=0, is_singleton=False, thread_local=True)
    try:
        probe.acquire()
    except filelock.Timeout:
        holder = _describe_library_holder()
        if holder["process_id"] is not None and _holder_is_ancestor(holder["process_id"]):
            return None
        return holder
    probe.release()
    return None


def _release_library_claims() -> None:
    """Give back every claim this process holds, at exit.

    The operating system frees the locks anyway when the process ends. This
    also removes the holder files, so they do not name a finished process.
    """
    with _library_claims_guard:
        for lock_path, lock in list(_library_claims.items()):
            _remove_holder_file(_holder_file_path(lock_path))
            with contextlib.suppress(Exception):
                lock.release()
        _library_claims.clear()


atexit.register(_release_library_claims)


@contextlib.contextmanager
def claim_scope() -> Generator[None]:
    """Give back a claim taken inside, once the last such scope ends.

    A job's writes need the claim, but a program that stays open after a job,
    such as an AI session's server, must not keep the library from the app. A
    claim that was held before, or that is asked for again from outside a
    scope, is kept until the process ends.

    Yields
    ------
    nothing : `None`
        While the job runs.
    """
    lock_path = _library_claim_path()
    token = _IN_CLAIM_SCOPE.set(True)
    with _library_claims_guard:
        _claim_scopes[lock_path] = _claim_scopes.get(lock_path, 0) + 1
    try:
        yield
    finally:
        _IN_CLAIM_SCOPE.reset(token)
        with _library_claims_guard:
            _claim_scopes[lock_path] -= 1
            if not _claim_scopes[lock_path] and lock_path in _temporary_claims:
                _temporary_claims.discard(lock_path)
                lock = _library_claims.pop(lock_path, None)
                if lock is not None:
                    _remove_holder_file(_holder_file_path(lock_path))
                    with contextlib.suppress(Exception):
                        lock.release()


def claim_library() -> None:
    """Claim the right to write the library, or refuse if it is taken.

    The first call in a process takes the claim and later calls return at
    once. The process keeps the claim until it exits, except one a job took
    (`claim_scope`). A process whose parent holds the claim may write without
    claiming.

    Raises
    ------
    LibraryInUseError
        If another process holds the claim. The message names its command
        and process id.
    ProcessingError
        If the calling work is a run made with ``save=False``, which must
        leave the library as it is.
    """
    if in_unsaved_run():
        raise ProcessingError("A run with save=False tried to change the library. Nothing was changed.")
    lock_path = _library_claim_path()
    with _library_claims_guard:
        if lock_path in _library_claims:
            if not _IN_CLAIM_SCOPE.get():
                _temporary_claims.discard(lock_path)
            return
        lock = filelock.FileLock(lock_path, timeout=0, is_singleton=False, thread_local=False)
        try:
            lock.acquire()
        except filelock.Timeout as claim_held:
            holder = _describe_library_holder()
            if holder["process_id"] is not None and _holder_is_ancestor(holder["process_id"]):
                return
            if holder["process_id"] is None:
                who = "another program"
            else:
                who = f"{holder['command'] or 'another program'} (process {holder['process_id']})"
            raise LibraryInUseError(
                f"The library is in use by {who}. Make changes through that program, or close it first.",
                details={"holder_process_id": holder["process_id"], "holder_command": holder["command"]},
            ) from claim_held
        _library_claims[lock_path] = lock
        if _IN_CLAIM_SCOPE.get():
            _temporary_claims.add(lock_path)
    _write_holder_file(lock_path, _command_line_of_this_process())
