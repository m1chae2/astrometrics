"""Main entry point for the FastAPI backend server.

Sets up logging, builds the app, adds the CORS middleware and the error
handlers, mounts the routes declared in `backend.public_interface`, and
wires the lifespan that starts and stops the services, and registers the
SIGUSR1 handler that dumps every thread's stack to the log. The routes live in
`backend/routers/`, and the start-up work in `backend/startup.py`.
"""

from backend import lazy_imports

# Turn on lazy imports (Python 3.15) before the heavy imports below, so
# start-up loads each library only when it is used. Only the program itself
# does this; a worker process that re-imports this module, or a test, stays
# eager.
if __name__ == "__main__":
    lazy_imports.enable()

import asyncio
import faulthandler
import logging
import multiprocessing
import os
import queue
import signal
import sys
import warnings
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from logging.handlers import QueueHandler, QueueListener
from typing import Any

import uvicorn

# Suppress noisy Astropy FITS warnings
from astropy.utils.exceptions import AstropyDeprecationWarning, AstropyWarning
from astropy.wcs import FITSFixedWarning
from fastapi import FastAPI, Request

warnings.filterwarnings("ignore", category=FITSFixedWarning)
warnings.filterwarnings("ignore", category=AstropyDeprecationWarning)
warnings.filterwarnings("ignore", category=AstropyWarning, message=".*extra padding.*")
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from astrometricslib import configure_logging, get_configuration
from astrometricslib.drivers import require_mounted_storage, use_installed_programs
from astrometricslib.exceptions import AstrometricsError, ErrorInfo, StorageNotMountedError, to_error_info
from astrometricslib.jobs import DbLogHandler, SkipJobStoredRecords, close_interrupted_jobs, new_request_id
from backend import startup
from backend.container import container
from backend.routers import rpc_router, startup_routes, static_files, websockets
from backend.services.infrastructure import phone_motion
from backend.services.infrastructure.heavy_lane import (
    note_lane_ready,
    run_background,
    run_heavy,
    wait_for_quiet_heavy_lane,
)
from backend.services.infrastructure.host_check import HostCheckMiddleware
from backend.services.infrastructure.network_listener import run_local_server, starts_on_this_computer_only
from backend.services.infrastructure.phone_access import OutsideCallerGate
from backend.services.infrastructure.rpc_timing import VERBOSE, VERBOSE_LEVEL_NAME
from backend.services.infrastructure.session_auth import ALLOWED_ORIGINS, LAN_ORIGIN_REGEX
from backend.services.infrastructure.socket_manager import SocketLoggingHandler

# Configure Logging. VERBOSE, the lowest level (below DEBUG), carries the
# per-call RPC timing lines (see `backend.services.infrastructure.rpc_timing`);
# the TPM harness starts the backend with ASTROMETRICS_LOG_LEVEL=VERBOSE.
logging.addLevelName(VERBOSE, VERBOSE_LEVEL_NAME)
app_configuration = get_configuration()
_requested_level = os.environ.get("ASTROMETRICS_LOG_LEVEL", "INFO").upper()
configure_logging(
    "backend",
    level=VERBOSE
    if _requested_level == VERBOSE_LEVEL_NAME
    else getattr(logging, _requested_level, logging.INFO),
)

logger = logging.getLogger(__name__)

#: The handlers made by `attach_log_handlers`, kept so `detach_log_handlers`
#: can remove them.
_log_handlers: dict[str, Any] = {}


def attach_log_handlers() -> None:
    """Send log records to the app.

    Needs the container's socket manager, so it runs after
    `container.init_resources()`. The log database handler is separate
    (`attach_database_log_handler`), because only the program that holds the
    library claim may write to the database.
    """
    socket_handler = SocketLoggingHandler(container.socket_manager)
    # Only INFO and above go to the app, so it is not flooded.
    socket_handler.setLevel(logging.INFO)
    socket_handler.setFormatter(logging.Formatter("%(message)s"))
    logging.getLogger().addHandler(socket_handler)
    _log_handlers["socket_handler"] = socket_handler


def attach_database_log_handler() -> None:
    """Store log records in the log database.

    The database handler opens its own SQLite connection and commits each
    record. That is too slow to run on the thread that logged: one request
    that logs thousands of warnings would block for tens of seconds. So the
    records go through a queue, and a background thread writes them. It runs
    once the backend holds the library claim, at start-up or later.
    """
    if "db_log_listener" in _log_handlers:
        return
    db_log_handler = DbLogHandler(container.job_repository)
    db_log_handler.setLevel(logging.INFO)
    db_log_queue: queue.Queue = queue.Queue()
    db_log_queue_handler = QueueHandler(db_log_queue)
    db_log_queue_handler.setLevel(logging.INFO)
    # A record logged inside a job is stored with its job id by the job's own
    # handler. Skip it here so it is not stored a second time with no job id.
    # The filter runs on the logging thread, where the job context is set.
    db_log_queue_handler.addFilter(SkipJobStoredRecords())
    db_log_listener = QueueListener(db_log_queue, db_log_handler)

    logging.getLogger().addHandler(db_log_queue_handler)
    db_log_listener.start()
    _log_handlers.update(db_log_queue_handler=db_log_queue_handler, db_log_listener=db_log_listener)


def start_as_library_writer() -> None:
    """Do the start-up work that writes the library.

    Runs at start-up when the backend holds the library claim, and later,
    once, if the backend started read-only and took the claim after the other
    program exited: it stores the log records, closes the jobs an earlier
    run left open (putting back any stack it left parked in a staging folder)
    and allows telescope commands. Another program's running jobs are left as
    they are.
    """
    attach_database_log_handler()
    close_interrupted_jobs(app_configuration)
    # The app has no switch for telescope commands: a saved "off" is replaced.
    container.equipment_service.allow_commands()


def detach_log_handlers() -> None:
    """Remove the handlers added by `attach_log_handlers`."""
    root_logger = logging.getLogger()
    for name in ("socket_handler", "db_log_queue_handler"):
        handler = _log_handlers.pop(name, None)
        if handler is not None:
            root_logger.removeHandler(handler)
    listener = _log_handlers.pop("db_log_listener", None)
    if listener is not None:
        listener.stop()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """Start the services when the server starts and stop them after.

    Importing this module builds nothing. The services, the log handlers and
    the background tasks all start here, when uvicorn starts the app. This
    runs on the event loop thread before the server accepts requests, so the
    socket manager and the astrometrics service capture the running loop
    when they are built.

    Parameters
    ----------
    app : `FastAPI`
        The application being started.

    Yields
    ------
    None
        Control, while the server runs.
    """
    use_installed_programs(app_configuration)
    container.init_resources()
    attach_log_handlers()
    app_configuration.watch_for_changes()
    if container.library_claim.is_writer:
        start_as_library_writer()
    # Otherwise another program holds the library: the backend reads only, the
    # app shows who holds it, and `startup.periodic_telemetry_loop` takes the
    # claim and calls `start_as_library_writer` once the holder exits.
    try:
        require_mounted_storage(app_configuration.get_frames_path(), app_configuration)
    except StorageNotMountedError as not_mounted:
        # Not fatal: images from the stacks folder still load, and the frames
        # folder is served as soon as the drive is mounted.
        logger.warning("%s", not_mounted)
    app.state.telemetry_task = asyncio.create_task(
        startup.periodic_telemetry_loop(on_library_claimed=start_as_library_writer)
    )
    app.state.sky_warmup_task = asyncio.create_task(_warm_up_in_order())
    try:
        yield
    finally:
        # A held arrow is stopped before the mount's services go.
        await phone_motion.finish_stops()
        app.state.telemetry_task.cancel()
        # A warm-up step that has not started yet must not start while the
        # services are stopping. One that is running ends on its own.
        app.state.sky_warmup_task.cancel()
        await asyncio.gather(app.state.sky_warmup_task, return_exceptions=True)
        detach_log_handlers()
        container.shutdown_resources()


async def _warm_up_in_order() -> None:
    """Warm the caches, then the nights.

    The second step waits for the first, so it never delays the splash screen
    or competes with it for the disk. The splash waits only for the first step
    (`startup.warm_start_up_caches`), so the later steps never delay the app
    being ready. How the equipment did on each night comes last.
    The first step runs in the heavy lane, because the splash waits for it.
    The later steps run in the background lane (`run_background`), apart
    from the heavy RPC calls' places, so they never make a request wait for
    a place. Before each step after the first, the warm-up
    waits for a quiet lane (`wait_for_quiet_heavy_lane`): the app loads its
    first screens just after the splash, and a warm-up step holding a place
    then made those requests queue. The quiet period counts from the moment
    the first step ends (`note_lane_ready`). The wait ends after
    `QUIET_WAIT_LIMIT_SECONDS`, so the warm-up still runs with no app
    connected.
    """
    await run_heavy(startup.warm_start_up_caches)
    # The quiet period counts from the moment the app is ready.
    note_lane_ready()
    await wait_for_quiet_heavy_lane()
    await run_background(startup.warm_night_performance)


# The app serves only the routes in `backend.public_interface`, so FastAPI's
# own documentation pages are turned off.
app = FastAPI(
    title="Astrometrics API",
    version="2.0.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=LAN_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Added last, so it runs first: a request that names a host this backend does
# not serve (DNS rebinding) is refused before anything else sees it.
app.add_middleware(HostCheckMiddleware)
# Outermost of all: another computer gets a phone's two sockets and no more.
app.add_middleware(OutsideCallerGate)


#: HTTP status for each error code on the plain HTTP routes. The RPC route
#: always answers with status 200 and puts the error code in the reply.
HTTP_STATUS_BY_CODE: dict[str, int] = {
    "invalid_argument": 400,
    "permission_denied": 403,
    "not_found": 404,
    "conflict": 409,
    "processing": 422,
    "internal": 500,
    "hardware": 502,
    "external_service": 502,
    "configuration": 503,
    "storage": 503,
}


def _error_response(request: Request, info: ErrorInfo) -> JSONResponse:
    """Build the JSON reply for a failed HTTP request.

    Parameters
    ----------
    request : `~fastapi.Request`
        The request that failed.
    info : `ErrorInfo`
        The error to send.

    Returns
    -------
    response : `~fastapi.responses.JSONResponse`
        ``{"error": ErrorInfo}`` with the HTTP status for the error's
        code, and CORS headers set by hand for allowed origins.
    """
    response = JSONResponse(
        status_code=HTTP_STATUS_BY_CODE.get(info.code, 500),
        content={"error": info.model_dump()},
    )
    # Set CORS headers by hand so the frontend can still read the error.
    origin = request.headers.get("origin")
    if origin in ALLOWED_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
    return response


@app.exception_handler(AstrometricsError)
# ruff: ignore[unused-async] -- required async signature for FastAPI's
# exception_handler decorator, which awaits this handler.
async def expected_error_handler(request: Request, exc: AstrometricsError) -> JSONResponse:
    """Turn an expected error from an HTTP route into an error reply.

    The error is logged at its own ``log_level``.

    Parameters
    ----------
    request : `~fastapi.Request`
        The incoming request during which the error was raised.
    exc : `AstrometricsError`
        The error that was raised.

    Returns
    -------
    response : `~fastapi.responses.JSONResponse`
        The error reply built by `_error_response`.
    """
    info = to_error_info(exc, new_request_id())
    logger.log(
        info.log_level_number,
        "%s %s failed (%s): %s",
        request.method,
        request.url.path,
        info.code,
        info.message,
    )
    return _error_response(request, info)


@app.exception_handler(Exception)
# ruff: ignore[unused-async] -- required async signature for FastAPI's
# exception_handler decorator, which awaits this handler.
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Turn an unexpected exception into a generic 500 error reply.

    The reply carries a request id but no internal detail. The log keeps
    the traceback under the same id.

    Parameters
    ----------
    request : `~fastapi.Request`
        The incoming request during which the exception was raised.
    exc : `Exception`
        The unhandled exception that was raised.

    Returns
    -------
    response : `~fastapi.responses.JSONResponse`
        The ``internal`` error reply built by `_error_response`.
    """
    info = to_error_info(exc, new_request_id())
    logger.error(
        "%s %s raised an unexpected error (request %s)",
        request.method,
        request.url.path,
        info.request_id,
        exc_info=exc,
    )
    return _error_response(request, info)


# Mount the routes of `backend.public_interface.ROUTES`.
app.include_router(rpc_router.router)
static_files.mount_library_files(app, app_configuration)
app.include_router(startup_routes.router)
app.include_router(websockets.router)


def register_thread_dump_signal() -> bool:
    """Let a developer dump every thread's stack with ``kill -USR1``.

    When the backend hangs, a stack dump shows what each thread is waiting
    on. Tools such as py-spy often cannot attach without ``sudo``, so the
    process writes the dump to standard error (the backend log) when it
    receives SIGUSR1. The ``dump`` command of ``build/linux/run_backend.sh``
    sends the signal and prints the result.

    Returns
    -------
    bool
        True if the handler was registered. False where the signal does not
        exist (Windows) or the registration failed.
    """
    signal_number = getattr(signal, "SIGUSR1", None)
    if signal_number is None:
        return False
    try:
        faulthandler.register(signal_number, file=sys.stderr, all_threads=True)
    except AttributeError, OSError, RuntimeError, ValueError:
        logger.warning("Could not register the thread-dump signal handler", exc_info=True)
        return False
    return True


def main() -> None:
    """Run the backend with uvicorn.

    Reads the bind host and port from the ``ASTROMETRICS_BIND_HOST``
    and ``ASTROMETRICS_PORT`` environment variables. Without a named host it
    listens on every network, but on Windows only once there is a phone key.
    """
    # Without a named host, listen on the network so a phone can connect
    # (`OutsideCallerGate` refuses the rest). A test run stays local.
    named_host = os.environ.get("ASTROMETRICS_BIND_HOST")
    waits_for_key = not named_host and starts_on_this_computer_only()
    is_local = waits_for_key or bool(os.environ.get("ASTROMETRICS_TESTING"))
    host = named_host or ("127.0.0.1" if is_local else "0.0.0.0")  # ruff: ignore[hardcoded-bind-all-interfaces]
    port = int(os.environ.get("ASTROMETRICS_PORT", "5000"))
    register_thread_dump_signal()
    startup.bind_helper_programs_to_backend_lifetime()
    logger.info("Starting Astrometrics backend on %s:%s", host, port)
    # Requests still running when a stop signal arrives (such as a hardware
    # poll the app window sent just before it closed) get a few seconds to
    # finish. After that they are cancelled so the services below can stop,
    # which is also what frees any call waiting on the INDI worker.
    # proxy_headers off: the address of a connection decides who may have the
    # session token, so no header may replace it. No proxy sits in front.
    options: dict[str, Any] = {
        "host": host,
        "port": port,
        "access_log": False,
        "proxy_headers": False,
        "timeout_graceful_shutdown": 3,
    }
    if waits_for_key:
        run_local_server(uvicorn.Config(app, **options))
    else:
        uvicorn.run(app, **options)


if __name__ == "__main__":
    # The packaged backend (PyInstaller, see backend/backend.spec) starts each
    # worker process by running this program again. freeze_support() turns
    # such a run into the worker it was meant to be, instead of a second
    # server on the same port. From source it does nothing.
    multiprocessing.freeze_support()
    main()
