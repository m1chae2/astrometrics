"""Purpose: Run the INDI telescope-control client in its own OS process.

Description: `pyindi-client` (the SWIG-generated Python binding for libindi)
does not release Python's GIL during its blocking calls -- confirmed by
direct measurement: a background thread doing nothing but a tight sleep loop
froze for the exact duration of a `PyIndi.BaseClient.connectServer()` call
made from a different thread. Since the GIL is shared by every thread in a
process, any blocking PyIndi call freezes the whole backend, not just the
caller -- the asyncio event loop included, so `asyncio.to_thread()` (used
throughout the INDI driver layer) does not help. The only way to guarantee a
slow or stuck INDI call can never freeze the rest of the backend is to give
PyIndi a GIL of its own: a separate process.

`IndiWorkerClient` spawns that process and exposes a `call_sync()` that looks
like an ordinary (blocking) method call from the caller's side;
`IndiWorkerProxy` wraps a client so it can stand in for a real `IndiInterface`
session wherever one is expected (`ControlContext` hands it out when the
`Wayfinder` is built with `separate_process=True`), without any of
the `Indi*Driver` adapter files needing to change -- they already call
`asyncio.to_thread(self._session.<method>, ...)`, which now just blocks on a
response from the worker process instead of running PyIndi directly.

Always spawned with "spawn", never "fork" -- see
`astrometricslib/utilities/parallel_batch.py`'s module docstring for why a
forked child inheriting already-initialized native-extension state is unsafe;
PyIndi is exactly that kind of native extension.
"""

import gc
import logging
import multiprocessing
import os
import queue
import threading
import time
import traceback
import uuid
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import Future, wait
from multiprocessing import Queue
from multiprocessing.connection import Connection
from multiprocessing.process import BaseProcess
from typing import Any

from astrometricslib.exceptions import (
    AstrometricsError,
    HardwareError,
    LibraryInUseError,
    PermissionDeniedError,
)
from wayfindinglib.drivers.indi.mount_writes import (
    MOTION_KINDS,
    PendingWrite,
    StopTimes,
    WriteKind,
    classify_write,
)
from wayfindinglib.drivers.indi.pyindi_compatibility import INDI_ERRORS
from wayfindinglib.drivers.request_time import asked_at
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError

logger = logging.getLogger(__name__)

DEFAULT_CALL_TIMEOUT_SECONDS = 15.0
"""How long call_sync() waits before assuming the worker is wedged, not just
slow. The slowest real call measured so far (a connection attempt to an
unreachable mDNS hostname) takes ~5s, so this leaves generous margin."""

_WORKER_START_SECONDS = 45.0
"""How long a new worker gets until it can take a request. It loads the
library first, which takes many seconds on a busy computer."""

_PARENT_LIVENESS_CHECK_SECONDS = 5.0
"""How often the worker checks that its parent process is still alive."""

_LOG_RECORD = "log"
"""Stands in the place of a request id for a log record from the worker."""

_TAKEN = "taken"
"""Stands in the place of a request id when the worker takes a request, or,
with no request named, when it is ready for the first one."""

_FOLLOWED_MOUNTS = "followed mounts"
"""Stands in the place of a request id for the list of mounts that the motion
watch would stop. The owner keeps it, so a new worker can go on watching."""

_EXTERNAL_RECORD = "external record"
"""Stands in the place of a request id when the session queued something that
another program did, such as an alignment. The owner then fetches and stores
it."""

_REFUSALS = (UnsafeMotionError, PermissionDeniedError)
"""Errors that are an answer for the user, not a failed call. They hold only
text and plain values, so they cross to the caller as they are."""

_STOP_SENTINEL = None
"""Placed on the command queue to tell the worker loop to exit cleanly."""


_ALWAYS_STOPS = frozenset({
    "abort_main_exposure",
    "abort_guide_exposure",
    "set_commands_allowed",
    "resume_motion_watch",
})
_ANSWER_TO_A_HELD_CALL_SECONDS = 10.0
"""How long a motion waits for the older stops before it is given up."""


def _mount_write(method_name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> PendingWrite | None:
    """Say which write to the mount a call stands for.

    Both lanes need to know which calls start a motion and which end one. The
    write of a call sorts it with the same rules as the write itself.

    Parameters
    ----------
    method_name : `str`
        The method of the session.
    args, kwargs
        Its arguments.

    Returns
    -------
    write : `PendingWrite` or `None`
        `None` for a call that neither starts nor ends a motion.
    """

    def argument(position: int, name: str, default: Any = "") -> Any:
        """Return one argument, however it was given.

        Returns
        -------
        value : `Any`
            The argument.
        """
        return args[position] if len(args) > position else kwargs.get(name, default)

    if method_name == "set_property":
        value = argument(3, "value")
        is_on = value.lower() in ("on", "true", "1") if isinstance(value, str) else bool(value)
        return PendingWrite("", argument(1, "property_name"), {argument(2, "element_name"): is_on})
    if method_name == "set_tracking":
        element = "TRACK_ON" if argument(0, "enabled", True) else "TRACK_OFF"
        return PendingWrite("", "TELESCOPE_TRACK_STATE", {element: True})
    if method_name == "move":
        starts = argument(1, "start", True) and str(argument(0, "direction")).strip().upper() != "STOP"
        return PendingWrite("", "TELESCOPE_MOTION_NS", {"MOTION_NORTH": bool(starts)})
    return {
        "abort_motion": PendingWrite("", "TELESCOPE_ABORT_MOTION", {"ABORT": True}),
        "slew": PendingWrite("", "EQUATORIAL_EOD_COORD", {}),
        "park": PendingWrite("", "TELESCOPE_PARK", {"PARK": True}),
        "unpark": PendingWrite("", "TELESCOPE_PARK", {"UNPARK": True}),
    }.get(method_name)


def is_stop_call(method_name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> bool:
    """Say whether a call stops something, so it may not wait for others.

    Parameters
    ----------
    method_name : `str`
        The method of the session.
    args, kwargs
        Its arguments.

    Returns
    -------
    is_stop : `bool`
        `True` for an abort, tracking off and the end of a hand move, also
        as a write to a single property, and for the two calls that tell the
        motion watch what it may do.
    """
    write = _mount_write(method_name, args, kwargs)
    return method_name in _ALWAYS_STOPS or (
        write is not None and classify_write(write, is_mount=True) is WriteKind.STOP
    )


def _starts_motion(method_name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> bool:
    """Say whether a call sets the mount in motion.

    Parameters
    ----------
    method_name : `str`
        The method of the session.
    args, kwargs
        Its arguments.

    Returns
    -------
    starts : `bool`
        `True` for a call that a stop can end.
    """
    write = _mount_write(method_name, args, kwargs)
    return write is not None and classify_write(write, is_mount=True) in MOTION_KINDS


class _StopRecord:
    """The stops of the fast lane, as far as the other lane needs them.

    A stop overtakes the requests that wait in the other lane. One that would
    start a motion must then not run afterwards. The other way round, a
    motion that was asked for after a stop waits until that stop is done.
    """

    def __init__(self) -> None:
        """Start with no stop."""
        self._changed = threading.Condition()
        self._newest = StopTimes()
        self._finished: deque[str] = deque(maxlen=1000)

    def note(self, request: tuple[Any, ...]) -> None:
        """Remember a stop before it runs.

        Parameters
        ----------
        request : `tuple`
            The stop's request.
        """
        write = _mount_write(*request[1:4])
        if write is None:
            return
        with self._changed:
            self._newest = self._newest.after(write.property_name, request[4])

    def finish(self, request_id: str) -> None:
        """Remember that a stop was answered or failed.

        Parameters
        ----------
        request_id : `str`
            The stop's request.
        """
        with self._changed:
            self._finished.append(request_id)
            self._changed.notify_all()

    def wait_for(self, request_ids: Iterable[str]) -> bool:
        """Wait until some stops are done.

        Parameters
        ----------
        request_ids : `~collections.abc.Iterable` [`str`]
            Their requests.

        Returns
        -------
        are_done : `bool`
            `False` when one of them takes too long.
        """
        wanted = set(request_ids)
        with self._changed:
            return self._changed.wait_for(
                lambda: wanted.issubset(self._finished), timeout=_ANSWER_TO_A_HELD_CALL_SECONDS
            )

    def ends(self, request: tuple[Any, ...]) -> bool:
        """Say whether a request was overtaken by a stop.

        Parameters
        ----------
        request : `tuple`
            The request.

        Returns
        -------
        is_ended : `bool`
            `True` when it must not run any more.
        """
        write = _mount_write(*request[1:4])
        if write is None:
            return False
        with self._changed:
            return self._newest.cancels(classify_write(write, is_mount=True), request[4])


class _ForwardingHandler(logging.Handler):
    """Hands the worker's warnings to the process that owns the worker.

    The worker has no log of its own, so a warning such as "the watch
    stopped the mount" would be lost. The owner logs it under the same name,
    and it reaches the app's log like any other. A failed call is left out:
    its error goes back to the caller, who logs it.
    """

    def __init__(self, result_queue: Queue) -> None:
        """Forward warnings and errors.

        Parameters
        ----------
        result_queue : `multiprocessing.Queue`
            The queue that also carries the results.
        """
        super().__init__(logging.WARNING)
        self._result_queue = result_queue

    def emit(self, record: logging.LogRecord) -> None:
        """Send one record as plain text.

        Parameters
        ----------
        record : `logging.LogRecord`
            The record.
        """
        if record.name == __name__:
            return
        try:
            self._result_queue.put((_LOG_RECORD, (record.name, record.levelno, self.format(record)), None))
        except OSError, ValueError:
            self.handleError(record)


def _worker_main(
    testing: bool,
    command_queue: Queue,
    result_queue: Queue,
    parent_pid: int,
    lifeline: Connection | None = None,
    stop_queue: Queue | None = None,
    commands_allowed: tuple[bool, bool] = (True, True),
) -> None:
    """Build the real INDI session and serve requests for it, in-process.

    Runs entirely inside the spawned worker process. Builds one session
    (shared by every request, exactly as the in-process code this replaces
    did) and then loops: read a request, call the named method on the
    session, and push back the result or a description of the error. Never
    raises back into `multiprocessing`'s process bootstrap -- a failure to
    even build the session is reported as an error on the first request's
    response (or, if nothing ever asks, just leaves the worker idle and
    harmless) rather than crashing silently.

    Parameters
    ----------
    testing : `bool`
        Whether to build the pure-Python `SimulatorIndiInterface` instead of
        the real `IndiInterface`.
    command_queue : `multiprocessing.Queue`
        Receives `(request_id, method_name, args, kwargs)` tuples, or the
        stop sentinel.
    result_queue : `multiprocessing.Queue`
        Receives `(request_id, result, error)` tuples, where `error` is
        `None` on success, the error itself when a command was refused (one
        of `_REFUSALS`), or `(type_name, message, traceback_str)` on any
        other failure.
    parent_pid : `int`
        PID of the backend process that spawned this worker. Checked
        periodically so an orphaned worker (parent killed without a chance
        to signal shutdown) exits on its own instead of holding a telescope
        connection open forever.
    lifeline : `multiprocessing.connection.Connection`, optional
        The read end of a pipe whose write end only the backend holds. See
        `serve_requests`.
    stop_queue : `multiprocessing.Queue`, optional
        Receives the requests that stop something. See `serve_requests`.
    commands_allowed : `tuple` [`bool`, `bool`], optional
        What the app may command at the start. See `serve_requests`.
    """
    session = None
    logging.getLogger().addHandler(_ForwardingHandler(result_queue))
    try:
        from astrometricslib import get_configuration

        config = get_configuration()
        # The backend saves the site and the pointing limits. The check of
        # each command runs here, so this process has to see the change.
        config.watch_for_changes()
        if testing:
            from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface

            session = SimulatorIndiInterface(config=config)
            session.on_external_record = lambda: result_queue.put((_EXTERNAL_RECORD, None, None))
        else:
            from wayfindinglib.drivers.indi_interface import IndiInterface

            session = RebuildingSession(
                lambda: IndiInterface(config=config),
                on_followed_change=lambda names: result_queue.put((_FOLLOWED_MOUNTS, names, None)),
                on_external_record=lambda: result_queue.put((_EXTERNAL_RECORD, None, None)),
            )
    except Exception:
        # This is the top of the worker process, so any error has to stop
        # here. The traceback is logged, and the loop below still runs so
        # every request gets back a clear "no session" error.
        logger.exception("INDI worker failed to build its session")

    try:
        serve_requests(
            session, command_queue, result_queue, parent_pid, lifeline, stop_queue, commands_allowed
        )
    finally:
        _close_session_callbacks(session)


def _close_session_callbacks(session: Any) -> None:
    """Make the session ignore late INDI updates before the worker exits.

    The client library can send one last property update from its own
    thread while the session object is being deleted. By then the object
    has lost its attributes, so closing the callbacks first keeps that
    update from running against a half-deleted object.

    Parameters
    ----------
    session : `Any`
        The worker's session, or `None` when it could not be built. A
        session without ``close_callbacks`` (the simulator) is left alone.
    """
    close_callbacks = getattr(session, "close_callbacks", None)
    if close_callbacks is None:
        return
    try:
        close_callbacks()
    except Exception:
        logger.debug("Closing the INDI session's callbacks failed", exc_info=True)


class RebuildingSession:
    """Holds the INDI client and swaps in a new one when it goes stale.

    A `PyIndi.BaseClient` that has lost its server is not reliable to reuse:
    after an indiserver restart, the long-lived client kept connecting and
    being dropped about 6 seconds later, while a new client connected fine.
    So when the client asks (`stale_client`), this holder closes it, builds
    a new one from `factory`, and connects. The swap runs on the worker's
    request thread, after the call that asked for it has returned, never on
    PyIndi's callback thread. Every other attribute is passed through to the
    current client.
    """

    def __init__(
        self,
        factory: Any,
        on_followed_change: Callable[[tuple[str, ...]], None] | None = None,
        on_external_record: Callable[[], None] | None = None,
    ) -> None:
        """Build the first client.

        Parameters
        ----------
        factory : `Callable`
            Returns a new, unconnected client each time it is called.
        on_followed_change : `~collections.abc.Callable`, optional
            Called with the mounts the motion watch would stop, when they
            change.
        on_external_record : `~collections.abc.Callable`, optional
            Called when a client queued something another program did.
        """
        self._factory = factory
        self._on_external_record = on_external_record
        # A stop on its own thread may need a new client while the request
        # thread swaps one in.
        self._swap_lock = threading.RLock()
        self._on_followed_change = on_followed_change
        self._refusal_reported: str | None = None
        self._client = self._new_client()

    def _new_client(self, previous: Any = None) -> Any:
        """Build a client; copy retry timing and saved address from `previous`.

        Returns
        -------
        client : `Any`
            The new client, marked as able to be replaced.
        """
        client = self._factory()
        client.supports_rebuild = True
        client.on_external_record = self._on_external_record
        if previous is not None:
            client.connection_manager.adopt_state_from(previous.connection_manager)
            client._connection_loss_reported = previous._connection_loss_reported
            # The mount may still be tracking, so the watch goes on too.
            if client.motion_watch is not None and previous.motion_watch is not None:
                client.motion_watch.adopt(previous.motion_watch)
            # A command that is being prepared compares with these.
            client.stop_times = previous.stop_times
            client.in_monitor_mode = previous.in_monitor_mode
            client.has_mount = previous.has_mount
        elif self._on_followed_change is not None and client.motion_watch is not None:
            client.motion_watch.on_followed_change = self._on_followed_change
        return client

    def _replace_client_if_stale(self) -> None:
        """Swap in a new connected client if the current one asked for it."""
        with self._swap_lock:
            self._swap_if_stale()

    def run_stop(self, method_name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        """Run a call that stops something, beside any other call.

        Parameters
        ----------
        method_name : `str`
            The client's method.
        args, kwargs
            Its arguments.

        Returns
        -------
        result : `Any`
            What the method returned.
        """
        with self._swap_lock:
            if method_name in ("set_commands_allowed", "resume_motion_watch"):
                # Under the lock, so a new client does not miss it.
                return getattr(self._client, method_name)(*args, **kwargs)
            if not self._client.isServerConnected():
                self._client.stale_client = True
                self._swap_if_stale()
            client = self._client
        return getattr(client, method_name)(*args, **kwargs)

    def connect_to_telescope(self) -> bool:
        """Switch the devices on, connecting to the server first if needed.

        The client asks for a new client instead of connecting by itself, so
        without this the first call would only open the connection.

        Returns
        -------
        found : `bool`
            Whether a mount was found. The device itself cannot be sent to
            another process.
        """
        if not self._client.isServerConnected():
            self._client.connection_manager.last_connection_attempt = time.time()
            self._client.stale_client = True
            self._replace_client_quietly()
        try:
            return bool(self._client.connect_to_telescope())
        finally:
            self._replace_client_quietly()

    def keep_watch_connected(self) -> None:
        """Connect again while the motion watch follows a mount.

        The request thread calls this when it has nothing else to do. The
        waits between attempts are those of the connection manager.
        """
        client = self._client
        watch = getattr(client, "motion_watch", None)
        if watch is None or not watch.followed() or client.isServerConnected():
            return
        if client.connection_manager.can_attempt_reconnect():
            client.stale_client = True
            try:
                self._replace_client_if_stale()
            except AstrometricsError as refusal:
                logger.debug("Could not connect for the motion watch: %s", refusal)

    def _swap_if_stale(self) -> None:
        """Do the work of `_replace_client_if_stale`, under its lock."""
        old = self._client
        if not getattr(old, "stale_client", False):
            return
        try:
            old._expected_disconnect = True
            old.close_callbacks()
            old.disconnectServer()
        except INDI_ERRORS as close_error:
            # The old client is being dropped anyway, so closing it is best
            # effort.
            logger.debug("Closing the stale INDI client failed: %s", close_error)
        self._client = self._new_client(old)
        del old
        self._client.connect_to_server()
        self._client.connection_manager.record_connection_result(self._client.isServerConnected())

    def _replace_client_quietly(self) -> None:
        """Swap clients if needed; a failure is logged, not raised.

        It must not replace the result or the error of the call it follows.
        """
        try:
            self._replace_client_if_stale()
            self._refusal_reported = None
        except LibraryInUseError as refusal:
            # Another program holds the library, so this one may not
            # drive the hardware. The device shows as not connected;
            # that is a status. Say so once per holder.
            if str(refusal) != self._refusal_reported:
                self._refusal_reported = str(refusal)
                logger.info("INDI hardware not connected: %s", refusal)
        except Exception:
            logger.exception("Replacing the stale INDI client failed")

    def __getattr__(self, name: str) -> Any:
        """Pass `name` to the current client; swap clients after a method call.

        Returns
        -------
        attribute : `Any`
            The client's attribute, or for a method a wrapper that runs it
            and then replaces the client if it went stale.
        """
        attribute = getattr(self._client, name)
        if not callable(attribute):
            return attribute

        def _call(*args: Any, **kwargs: Any) -> Any:
            """Run the method, then swap clients if needed.

            Returns
            -------
            result : `Any`
                Whatever the method returned.
            """
            try:
                return attribute(*args, **kwargs)
            finally:
                self._replace_client_quietly()

        return _call


def _lifeline_is_cut(lifeline: Connection) -> bool:
    """Say whether the backend let go of the worker's lifeline.

    Parameters
    ----------
    lifeline : `multiprocessing.connection.Connection`
        The read end of the lifeline pipe.

    Returns
    -------
    cut : `bool`
        `True` when the other end was closed (end of file) or the pipe
        failed. The backend never writes to it.
    """
    try:
        return lifeline.poll(0)
    except OSError, EOFError, ValueError:
        return True


def serve_requests(
    session: Any,
    command_queue: Queue,
    result_queue: Queue,
    parent_pid: int,
    lifeline: Connection | None = None,
    stop_queue: Queue | None = None,
    commands_allowed: tuple[bool, bool] = (True, True),
) -> None:
    """Read requests and call them on `session` until told to stop.

    Separated from `_worker_main` so the request-serving loop itself --
    the actual IPC plumbing -- can be tested against a trivial stand-in
    `session` without needing real (or simulated) INDI hardware.

    Parameters
    ----------
    session : `Any`
        The object to call each request's `method_name` on. `None` is
        allowed (e.g. if building the real session failed) -- every
        request then gets back an error instead of being attempted.
    command_queue, result_queue : `multiprocessing.Queue`
        As in `_worker_main`.
    parent_pid : `int`
        As in `_worker_main`.
    lifeline : `multiprocessing.connection.Connection`, optional
        The read end of a pipe whose only write end is held by the backend.
        The loop ends as soon as the pipe reports anything: the backend
        closed it (it stopped this worker), or the backend's process image
        was replaced by an in-place restart (``os.execve`` closes the write
        end but keeps the process id, so the parent id check cannot see it).
    stop_queue : `multiprocessing.Queue`, optional
        A lane of its own for the requests that stop something. Each of them
        runs on its own thread, so none waits for another call.
    commands_allowed : `tuple` [`bool`, `bool`], optional
        Whether the app has the mount, and whether it has any device. The
        session is told before the first request is read, so no command runs
        in the wrong mode. It does not come through a queue: a change of the
        mode uses the faster one and could overtake it, and the old mode
        would then win.
    """
    if not all(commands_allowed) and hasattr(session, "set_commands_allowed"):
        session.set_commands_allowed(*commands_allowed)
    stops = _StopRecord()
    if stop_queue is not None:
        threading.Thread(
            target=_serve_stops,
            args=(session, stop_queue, result_queue, stops),
            name="IndiWorkerStops",
            daemon=True,
        ).start()
    result_queue.put((_TAKEN, None, None))
    last_liveness_check = time.monotonic()
    while True:
        if lifeline is not None and _lifeline_is_cut(lifeline):
            logger.warning("INDI worker's lifeline to the backend was cut; exiting.")
            return
        now = time.monotonic()
        if now - last_liveness_check >= _PARENT_LIVENESS_CHECK_SECONDS:
            last_liveness_check = now
            if os.getppid() != parent_pid:
                logger.warning("INDI worker's parent (pid %s) is gone; exiting.", parent_pid)
                return

        try:
            request = command_queue.get(timeout=1.0)
        except queue.Empty:
            keep_connected = getattr(session, "keep_watch_connected", None)
            if keep_connected is not None:
                keep_connected()
            continue

        if request is _STOP_SENTINEL:
            return

        result_queue.put((_TAKEN, request[0], None))
        if not _starts_motion(*request[1:4]):
            _answer(session, request, result_queue)
            continue
        # A stop that was asked for before this motion has to go out first.
        are_done = stops.wait_for(request[5])
        # The caller's time limit starts again: the wait was not the mount's.
        result_queue.put((_TAKEN, request[0], None))
        is_ended = stops.ends(request)
        if is_ended or not are_done:
            if is_ended and request[1] == "move":
                # A quick tap: the release overtook the press.
                result_queue.put((request[0], True, None))
                continue
            message = "The mount was stopped before this command ran, so it was not sent."
            result_queue.put((request[0], None, ("Stopped", message, "")))
            continue
        _answer(session, request, result_queue)


def _serve_stops(session: Any, stop_queue: Queue, result_queue: Queue, stops: _StopRecord) -> None:
    """Run each stop at once, on a thread of its own.

    Parameters
    ----------
    session : `Any`
        As for `serve_requests`.
    stop_queue, result_queue : `multiprocessing.Queue`
        As for `serve_requests`.
    stops : `_StopRecord`
        Tells the other lane which of its requests a stop has ended.
    """

    def run(request: tuple[Any, ...]) -> None:
        """Run one stop and say when it is done."""
        try:
            _answer(session, request, result_queue)
        finally:
            stops.finish(request[0])

    while True:
        try:
            request = stop_queue.get()
        except OSError, EOFError, ValueError:
            return
        if request is _STOP_SENTINEL:
            return
        result_queue.put((_TAKEN, request[0], None))
        stops.note(request)
        threading.Thread(target=run, args=(request,), name="IndiWorkerStop", daemon=True).start()


def _answer(session: Any, request: tuple[Any, ...], result_queue: Queue) -> None:
    """Run one request and put its result or its error on the queue.

    Parameters
    ----------
    session : `Any`
        As for `serve_requests`.
    request : `tuple`
        The request id, method name, arguments, keyword arguments, the time
        it was asked for, and the ids of the stops it has to wait for.
    result_queue : `multiprocessing.Queue`
        As for `serve_requests`.
    """
    request_id, method_name, args, kwargs = request[:4]
    if _mount_write(method_name, args, kwargs) is not None:
        # The session compares it with the stops, again and again until the
        # command goes out.
        kwargs = {**kwargs, "asked": request[4]}
    if session is None:
        result_queue.put((request_id, None, ("RuntimeError", "INDI worker has no session to call.", "")))
        return
    try:
        run_stop = getattr(session, "run_stop", None)
        if run_stop is not None and is_stop_call(method_name, args, kwargs):
            result_queue.put((request_id, run_stop(method_name, args, kwargs), None))
            return
        attribute = getattr(session, method_name)
        # IndiWorkerProxy's __getattr__ can't tell a method from a plain
        # data attribute (e.g. IndiInterface.status, a dict some callers
        # read directly via getattr(driver, "status", {}) rather than
        # through a Indi*Driver method) -- it has no real session to
        # check against, only this worker does. Call it only if it's
        # actually callable; otherwise this *is* the answer.
        result = attribute(*args, **kwargs) if callable(attribute) else attribute
        result_queue.put((request_id, result, None))
    except _REFUSALS as refusal:
        result_queue.put((request_id, None, refusal))
    except Exception as call_error:
        # The raw exception may not itself be picklable (PyIndi can
        # raise SWIG/C++-originated exception types) -- send plain
        # strings instead and let the client reconstruct a RuntimeError.
        # This loop must not die, so the error is logged here and sent
        # back to the caller, which raises it on its own side.
        logger.exception("INDI worker call %s failed", method_name)
        error_tuple = (type(call_error).__name__, str(call_error), traceback.format_exc())
        result_queue.put((request_id, None, error_tuple))


class IndiWorkerClient:
    """Owns the INDI worker process and forwards calls to it.

    Lives in the main backend process. Every call blocks the calling thread
    (intended to be called via `asyncio.to_thread`, same as the code it
    replaces) until the worker responds or `timeout` elapses.
    """

    def __init__(
        self,
        testing: bool = False,
        worker_target: Any = None,
        on_external_record: Callable[[], None] | None = None,
    ) -> None:
        """Set up the client; the worker process itself starts on first use.

        Starting the worker process is deliberately deferred to the first
        `call_sync()`, so a backend that never talks to INDI never starts
        it. `multiprocessing`'s "spawn" method re-imports the main module in
        the child process. That import builds nothing, because the backend
        starts its services in the app's lifespan and not at import (see
        `backend/main_backend.py`), so the child stays small.

        Parameters
        ----------
        testing : `bool`, optional
            Forwarded to the worker: build `SimulatorIndiInterface` instead
            of the real `IndiInterface`.
        worker_target : `Callable`, optional
            Overrides the worker process's entry point. Must be a
            module-level function (picklable by name, since the worker is
            spawned fresh) taking `(testing, command_queue, result_queue,
            parent_pid, lifeline, stop_queue)`, the same signature as the
            default, `_worker_main`.
            Exists so tests can run the real IPC plumbing against a trivial
            stand-in session instead of real INDI hardware.
        on_external_record : `~collections.abc.Callable`, optional
            Called when the worker says that another program did something
            to store. It runs on the thread that also hands out the answers
            of stops, so it may only leave a note.
        """
        self._testing = testing
        self._on_external_record = on_external_record
        self._worker_target = worker_target or _worker_main
        self._context = multiprocessing.get_context("spawn")
        self._command_queue: Queue | None = None
        self._stop_queue: Queue | None = None
        self._result_queue: Queue | None = None
        self._pending: dict[str, Future] = {}
        # The stops that have no answer yet, and what a new worker has to
        # know: which mounts the app had set in motion, and the mode.
        self._pending_stops: dict[str, tuple[Any, ...]] = {}
        self._followed_mounts: tuple[str, ...] = ()
        self._commands_allowed = (True, True)
        # For the time limit of a call, which starts when the worker takes it.
        self._taken_at: dict[str, float] = {}
        self._time_limits: dict[str, float] = {}
        self._worker_started_at = 0.0
        self._worker_is_ready = False
        self._busy_until = 0.0
        self._pending_lock = threading.Lock()
        self._restart_lock = threading.Lock()
        self._process: BaseProcess | None = None
        self._lifeline_writer: Connection | None = None
        self._dispatch_thread: threading.Thread | None = None
        self._stopped = False

    def _start_process(self) -> None:
        """Spawn (or respawn) the worker process.

        Builds a *fresh* pair of queues for every spawn, including the
        first one -- confirmed by direct reproduction that reusing a queue
        across a respawn is unsafe: if the previous worker was `kill()`ed
        (as `call_sync()` does on a timeout) while it held the queue's
        internal read lock, that lock can stay held forever, permanently
        deadlocking every future reader of that same queue object even
        though the new process is alive and otherwise healthy. A new queue
        has a fresh, never-touched lock, so this can't happen. The old
        queues (and the dispatch thread reading the old result queue) are
        simply abandoned; nothing writes to them again, so the abandoned
        dispatch thread just blocks forever on a queue nothing will ever
        put to -- harmless for a daemon thread, and only happens on the
        rare restart path, not during normal operation. Any request sent
        to the just-killed process still resolves (with a timeout error)
        on its own via that caller's own `call_sync()` timeout -- restarting
        here doesn't need to actively cancel it.
        """
        self._command_queue = self._context.Queue()
        self._stop_queue = self._context.Queue()
        result_queue: Queue = self._context.Queue()
        self._result_queue = result_queue

        self._dispatch_thread = threading.Thread(
            target=self._dispatch_results, args=(result_queue,), daemon=True, name="IndiWorkerDispatch"
        )
        self._dispatch_thread.start()

        # The lifeline: the worker gets the read end; only this process holds
        # the write end, and it is not inherited by programs this process
        # runs, so it closes when the backend stops the worker or replaces its
        # own process image (an in-place restart).
        if self._lifeline_writer is not None:
            self._lifeline_writer.close()
        lifeline_reader, self._lifeline_writer = self._context.Pipe(duplex=False)
        self._process = self._context.Process(
            target=self._worker_target,
            args=(
                self._testing,
                self._command_queue,
                result_queue,
                os.getpid(),
                lifeline_reader,
                self._stop_queue,
                self._commands_allowed,
            ),
            name="IndiWorker",
            daemon=True,
        )
        self._process.start()
        lifeline_reader.close()

    def _restart(self) -> None:
        """Start a new worker in the place of one that is gone or stuck.

        The new one learns the mode first. In controller mode it goes on
        watching the mounts the app had set in motion, and the stops that got
        no answer are sent again. Every other open call fails now: its worker
        is gone. The caller holds the restart lock.
        """
        if self._process is not None and self._process.is_alive():
            self._process.kill()
            self._process.join(timeout=2.0)
        with self._pending_lock:
            mount_is_ours, _ = self._commands_allowed
            again = dict(self._pending_stops) if mount_is_ours else {}
            lost = [self._pending.pop(key) for key in list(self._pending) if key not in again]
            self._pending_stops = dict(again)
            self._taken_at.clear()
            self._worker_started_at = time.monotonic()
            self._worker_is_ready = False
            self._busy_until = 0.0
        self._start_process()
        if mount_is_ours and self._followed_mounts:
            logger.warning("The new INDI worker goes on watching %s.", ", ".join(self._followed_mounts))
            self._stop_queue.put(("", "resume_motion_watch", (list(self._followed_mounts),), {}, 0, ()))
        for request in again.values():
            self._stop_queue.put(request)
        for future in lost:
            future.set_exception(HardwareError("The INDI worker was restarted during this call."))

    def set_commands_allowed(self, mount: bool, any_device: bool) -> None:
        """Hand down what the app may command.

        A worker that does not run is not started for it: it is told when it
        starts.

        Parameters
        ----------
        mount, any_device : `bool`
            As for `IndiInterface.set_commands_allowed`.
        """
        with self._restart_lock:
            self._commands_allowed = (mount, any_device)
            let_go = () if mount else self._followed_mounts
            if not mount:
                self._followed_mounts = ()
            is_running = self._process is not None and self._process.is_alive()
        if is_running:
            try:
                self.call_sync("set_commands_allowed", mount, any_device)
                return
            except HardwareError as failure:
                # The worker was restarted, and a new one starts with the mode.
                logger.warning("The INDI worker did not take over the mode at once: %s", failure.message)
        if let_go:
            logger.warning(
                "The app gave up %s without a working connection, so a hand move was not ended. If the mount "
                "still turns, stop it in the program that runs the telescope, or at the mount.",
                ", ".join(let_go),
            )

    def _dispatch_results(self, result_queue: Queue) -> None:
        """Resolve pending futures as responses arrive on `result_queue`.

        Bound to the specific queue it was started for (not
        `self._result_queue`, which a respawn reassigns) -- see
        `_start_process`'s docstring for why.
        """
        while True:
            try:
                response = result_queue.get()
            except OSError, EOFError, ValueError:
                # Raised when the queue itself is torn down (e.g. during
                # interpreter shutdown or after stop() closes things out).
                if self._stopped:
                    return
                continue
            if response is _STOP_SENTINEL:
                # stop() sends this so the thread ends and lets go of the
                # queue; see stop() for why that matters.
                return
            request_id, result, error = response
            if request_id == _LOG_RECORD:
                name, level, message = result
                logging.getLogger(name).log(level, "%s", message)
                continue
            if request_id == _TAKEN:
                if result_queue is self._result_queue:
                    self._note_taken(result)
                continue
            if request_id == _EXTERNAL_RECORD:
                if self._on_external_record is not None:
                    self._on_external_record()
                continue
            if request_id == _FOLLOWED_MOUNTS:
                if result_queue is self._result_queue:
                    self._followed_mounts = result if self._commands_allowed[0] else ()
                continue

            with self._pending_lock:
                future = self._pending.pop(request_id, None)
                if self._pending_stops.pop(request_id, None) is None:
                    self._busy_until = time.monotonic()
            if future is None:
                continue
            if error is None:
                future.set_result(result)
            elif isinstance(error, _REFUSALS):
                future.set_exception(error)
            else:
                type_name, message, tb_str = error
                future.set_exception(
                    HardwareError(
                        f"INDI worker call failed ({type_name}): {message}",
                        details={"error_type": type_name, "worker_traceback": tb_str},
                    )
                )

    def call_sync(
        self, method_name: str, *args: Any, timeout: float = DEFAULT_CALL_TIMEOUT_SECONDS, **kwargs: Any
    ) -> Any:
        """Call `method_name` on the worker's session and block for the result.

        Self-healing: if the worker process has died, it is respawned
        before the call is sent. If the call itself times out, the worker
        is assumed wedged (not just slow -- `timeout` already allows
        generous margin) and is force-killed and respawned so the *next*
        call isn't queued behind a call that will never finish; this call
        still raises.

        Parameters
        ----------
        method_name : `str`
            Name of the method to call on the worker's session object.
        *args, **kwargs
            Forwarded to that method. Must be picklable.
        timeout : `float`, optional
            Seconds to wait for a response before treating the worker as
            wedged, from the moment the worker takes the call.

        Returns
        -------
        result : `Any`
            Whatever the worker's call to `method_name` returned.

        Raises
        ------
        HardwareError
            If the call fails on the worker side, or times out. A refusal
            (one of `_REFUSALS`) from the worker is raised unchanged.
        """
        if self._stopped:
            raise HardwareError("INDI worker stopped.", retryable=False)
        with self._restart_lock:
            if self._process is None:
                self._restart()
            elif not self._process.is_alive():
                logger.warning("INDI worker is not running; restarting it before this call.")
                self._restart()
            process = self._process
            request_id = str(uuid.uuid4())
            future: Future = Future()
            is_stop = is_stop_call(method_name, args, kwargs)
            with self._pending_lock:
                older_stops = tuple(self._pending_stops) if _starts_motion(method_name, args, kwargs) else ()
                request = (request_id, method_name, args, kwargs, asked_at(), older_stops)
                self._pending[request_id] = future
                self._time_limits[request_id] = timeout
                if is_stop:
                    self._pending_stops[request_id] = request
            (self._stop_queue if is_stop else self._command_queue).put(request)
            sent_at = time.monotonic()

        try:
            try:
                return self._wait_for_answer(future, request_id, sent_at, timeout, is_stop)
            except TimeoutError:
                logger.exception(
                    "INDI worker call to %s() did not respond within %.1fs; assuming it is wedged and "
                    "restarting it.",
                    method_name,
                    timeout,
                )
            with self._restart_lock:
                if self._process is process:
                    self._restart()
            try:
                # A stop was sent again to the new worker, so wait for that
                # one. Any other call has failed with its worker.
                if is_stop:
                    return self._wait_for_answer(future, request_id, sent_at, timeout, is_stop)
                return future.result(timeout=0.0)
            except HardwareError, TimeoutError:
                raise HardwareError(
                    f"INDI worker call to {method_name}() timed out after {timeout:.1f}s."
                ) from None
        finally:
            with self._pending_lock:
                for record in (self._pending, self._pending_stops, self._taken_at, self._time_limits):
                    record.pop(request_id, None)

    def _note_taken(self, request_id: str | None) -> None:
        """Start the time limit of a call that the worker has just taken.

        Parameters
        ----------
        request_id : `str` or `None`
            The call, `None` when the worker is only ready for calls.
        """
        with self._pending_lock:
            self._worker_is_ready = True
            if request_id is None:
                # What was sent earlier could not be taken before now.
                self._worker_started_at = time.monotonic()
                return
            limit = self._time_limits.get(request_id)
            if limit is None:
                return
            self._taken_at[request_id] = time.monotonic()
            if request_id not in self._pending_stops:
                self._busy_until = self._taken_at[request_id] + limit

    def _wait_for_answer(
        self, future: Future, request_id: str, sent_at: float, timeout: float, is_stop: bool
    ) -> Any:
        """Wait for the answer to one call.

        The time a call spends behind another one does not count, so a slow
        slew does not make the worker look stuck to the call after it. A
        worker that takes nothing, although it has nothing else to do, is
        stuck.

        Parameters
        ----------
        future : `~concurrent.futures.Future`
            Receives the answer.
        request_id : `str`
            The call.
        sent_at : `float`
            When it was put on its queue.
        timeout : `float`
            Its time limit, in seconds.
        is_stop : `bool`
            Whether it went to the lane for stops, where nothing waits.

        Returns
        -------
        result : `Any`
            The answer.

        Raises
        ------
        TimeoutError
            If it does not come in time.
        """
        while not future.done():
            with self._pending_lock:
                begin = self._taken_at.get(request_id)
                if begin is None:
                    begin = max(sent_at, self._worker_started_at, 0.0 if is_stop else self._busy_until)
                limit = timeout
                if not self._worker_is_ready:
                    begin, limit = self._worker_started_at, max(timeout, _WORKER_START_SECONDS)
            remaining = begin + limit - time.monotonic()
            if remaining <= 0.0:
                raise TimeoutError
            wait([future], timeout=min(remaining, 0.5))
        return future.result()

    def stop(self) -> None:
        """Stop the worker process cleanly and release its queues.

        Each queue holds three named semaphores that Python's
        `resource_tracker` watches. They are released only when the queue
        objects are garbage collected, or by Python's exit-time cleanup. The
        backend never gets that cleanup: after its graceful shutdown, uvicorn
        sends the stop signal to itself again with the default handler in
        place, so the process ends without running exit handlers. So this
        method ends the dispatch thread, which holds the result queue, then
        drops every reference to the queues and the process and collects
        them. Without that, the tracker reports "9 leaked semaphore objects"
        at every exit.

        Calls made after this raise `HardwareError`; the worker is never
        restarted.
        """
        self._stopped = True
        for request_queue in (self._stop_queue, self._command_queue):
            if request_queue is not None:
                try:
                    request_queue.put(_STOP_SENTINEL)
                except (OSError, ValueError) as error:
                    logger.debug("Could not enqueue INDI worker stop sentinel: %s", error)
        if self._process is not None:
            self._process.join(timeout=3.0)
            if self._process.is_alive():
                self._process.kill()
                self._process.join(timeout=2.0)
        if self._result_queue is not None:
            try:
                self._result_queue.put(_STOP_SENTINEL)
            except (OSError, ValueError) as error:
                logger.debug("Could not enqueue INDI dispatch stop sentinel: %s", error)
        if self._dispatch_thread is not None:
            self._dispatch_thread.join(timeout=1.0)
        for worker_queue in (self._command_queue, self._stop_queue, self._result_queue):
            if worker_queue is not None:
                worker_queue.close()
                worker_queue.join_thread()
        with self._pending_lock:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(HardwareError("INDI worker stopped.", retryable=False))
            self._pending.clear()
        if self._lifeline_writer is not None:
            # Closing it also tells a worker that missed the stop sentinel
            # to exit.
            self._lifeline_writer.close()
            self._lifeline_writer = None
        if self._process is not None and not self._process.is_alive():
            self._process.close()
        self._process = None
        self._command_queue = None
        self._stop_queue = None
        self._result_queue = None
        self._dispatch_thread = None
        gc.collect()


class IndiWorkerProxy:
    """Stands in for a real `IndiInterface` session, forwarding every call.

    Forwards to the worker process behind `worker_client`. Generic
    (`__getattr__`-based) rather than enumerating `IndiInterface`'s method
    surface, so it never needs to be kept in sync as that surface changes.
    Every `Indi*Driver` adapter already calls
    `asyncio.to_thread(self._session.<method>, ...)` -- handing this proxy
    in place of the real session needs no change there: the thread-pool call
    now blocks on `IndiWorkerClient.call_sync()`, a normal GIL-releasing wait
    for a response from a separate process, instead of running PyIndi
    directly.

    `__getattr__` normally returns a callable rather than a value, since a
    method call like `session.connect_to_telescope()` works either way
    (call the callable this returns) but a plain data read like
    `getattr(driver, "status", {})` -- which `hardware_operations.py` and
    `alignment_service.py` both do, reaching past the `Indi*Driver` layer
    straight at `IndiInterface.status`, a dict -- does not: the caller
    never invokes what `getattr` gave it, so returning a callable there
    would hand back a `function` object the caller then tries to use as a
    dict. `_PLAIN_ATTRIBUTE_NAMES` lists exactly the attributes known to be
    read this way; for those, `__getattr__` makes the worker call
    immediately and returns the real value instead of a callable.
    `serve_requests` only calls the named attribute if it is actually
    callable (and returns it as-is otherwise), so an entry here is also
    safe against being read either way.
    """

    _PLAIN_ATTRIBUTE_NAMES = frozenset({"status"})

    def __init__(self, worker_client: IndiWorkerClient) -> None:
        """Wrap `worker_client`, the owner of the actual worker process."""
        self._worker_client = worker_client

    def set_commands_allowed(self, mount: bool, any_device: bool) -> None:
        """Hand down the mode without starting a worker for it.

        Parameters
        ----------
        mount, any_device : `bool`
            As for `IndiInterface.set_commands_allowed`.
        """
        self._worker_client.set_commands_allowed(mount, any_device)

    def __getattr__(self, name: str) -> Any:
        """Resolve `name` against the worker's session.

        Returns
        -------
        result : `Any`
            The attribute's value directly, for a name in
            `_PLAIN_ATTRIBUTE_NAMES`; otherwise a callable that forwards to
            the worker as `name(...)` when called.
        """
        if name in self._PLAIN_ATTRIBUTE_NAMES:
            return self._worker_client.call_sync(name)

        def _forward(*args: Any, **kwargs: Any) -> Any:
            return self._worker_client.call_sync(name, *args, **kwargs)

        return _forward
