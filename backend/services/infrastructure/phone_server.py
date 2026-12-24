"""Purpose: Run the phone's own small server, on its own port.

Description: A phone connects to a second web server inside the backend
process. It speaks TLS with this computer's own certificate
(`backend.services.infrastructure.phone_certificate`) and serves only the
phone's two WebSockets, so the rest of the backend stays closed to the
network. It answers only computers on the local
network. It listens on every network address, on
port 5001 unless ``ASTROMETRICS_PHONE_PORT`` names another one.

It is open while a phone key exists. A port that another program uses, or a
server that stops by itself, is logged once as a warning and shown in
Settings. It never stops the backend. It installs no signal handlers: the
main server alone decides when the backend ends, and then closes this one.

The port also opens with the simulated telescope. A test run keeps it
closed unless ``ASTROMETRICS_PHONE_PORT`` is set.
"""

import asyncio
import contextlib
import errno
import logging
import os
import socket
import ssl
from collections.abc import Callable, Coroutine, Generator
from typing import Any

import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol

from backend.launch_contract import PHONE_PORT_VARIABLE, phone_port
from backend.services.infrastructure import phone_access, phone_certificate, session_auth

logger = logging.getLogger(__name__)

#: Seconds a new connection has for the TLS handshake, and then again for the
#: WebSocket handshake.
HANDSHAKE_SECONDS = 10.0

#: Seconds to wait for connected phones to be closed after the key is removed.
DROP_SECONDS = 2.5

#: Seconds to wait for the server to start or to stop.
START_STOP_SECONDS = 3.0


class _HandshakeDeadlineProtocol(H11Protocol):
    """Drop a connection that does not become a WebSocket in time.

    Uvicorn has no time limit for a handshake, so a silent connection would
    stay open for ever.
    """

    def connection_made(self, transport: asyncio.Transport) -> None:
        """Drop a stranger at once, else start the clock."""
        super().connection_made(transport)
        if not session_auth.is_local_peer(self.client[0] if self.client else None):
            transport.abort()
            return
        self.loop.call_later(HANDSHAKE_SECONDS, self._drop_if_unfinished, transport)

    def _drop_if_unfinished(self, transport: asyncio.Transport) -> None:
        """Abort the connection if it is still plain HTTP."""
        # An upgrade to a WebSocket gives the transport another protocol.
        if transport.get_protocol() is self and not transport.is_closing():
            transport.abort()


class _Server(uvicorn.Server):
    """A uvicorn server that leaves signals to the main server."""

    def __init__(self, config: uvicorn.Config, connected: Callable[[], int]) -> None:
        """Keep the count of connected phones."""
        super().__init__(config)
        self._connected = connected

    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None]:
        """Install no signal handlers.

        Yields
        ------
        None
            Control, while the server runs.
        """
        yield

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        """Listen with a time limit on the TLS handshake.

        Uvicorn's own start gives that handshake asyncio's 60 s and has no
        setting for it, so the listening is done here. The phone's server has
        no lifespan steps to run.
        """
        config = self.config

        def create_protocol() -> asyncio.Protocol:
            """Make the protocol of one connection.

            Returns
            -------
            protocol : `asyncio.Protocol`
                The HTTP protocol, before any upgrade.
            """
            return _HandshakeDeadlineProtocol(
                config=config, server_state=self.server_state, app_state=self.lifespan.state
            )

        loop = asyncio.get_running_loop()
        self.servers = [
            await loop.create_server(
                create_protocol,
                sock=listener,
                ssl=config.ssl,
                ssl_handshake_timeout=HANDSHAKE_SECONDS,
                backlog=config.backlog,
            )
            for listener in sockets or []
        ]
        self.started = True

    async def on_tick(self, counter: int) -> bool:
        """Also stop once the key is gone and every phone has left.

        Another backend on this computer may remove the key.

        Returns
        -------
        should_exit : `bool`
            `True` to stop the server.
        """
        # A tick is 0.1 s, so this looks at the key once a second.
        if counter % 10 == 5 and not self._connected() and phone_access.read_key() is None:
            self.should_exit = True
        return await super().on_tick(counter)


def _listening_socket(port: int) -> socket.socket:
    """Open the port, so that a failure is known at once.

    Parameters
    ----------
    port : `int`
        The port to listen on.

    Returns
    -------
    listener : `socket.socket`
        A socket that listens on every network address.

    Raises
    ------
    OSError
        If the port cannot be opened.
    """
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "posix":
            # Lets the port open again at once after it was closed.
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        elif hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # ruff: ignore[hardcoded-bind-all-interfaces] -- a phone is elsewhere
        listener.bind(("0.0.0.0", port))
        listener.listen()
    except OSError:
        listener.close()
        raise
    return listener


class PhoneServer:
    """Open and close the phone's server inside the running backend."""

    def __init__(self) -> None:
        """Start closed, with nothing to serve until `start`."""
        self._app: Any = None
        self._connected: Callable[[], int] = lambda: 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = asyncio.Lock()
        self._server: _Server | None = None
        self._task: asyncio.Task | None = None
        self._problem: str | None = None

    @property
    def port(self) -> int:
        """The port a phone connects to."""
        return phone_port()

    @property
    def is_open(self) -> bool:
        """Whether the server accepts phones now."""
        task, server = self._task, self._server
        return bool(server and server.started and not server.should_exit and task and not task.done())

    @property
    def problem(self) -> str:
        """Why the port is not open, as a sentence for people."""
        return self._blocked_reason() or self._problem or "The phone port is not open."

    def _blocked_reason(self) -> str | None:
        """Say why this run must not open the port.

        Returns
        -------
        reason : `str` or `None`
            A sentence, or `None` when the port may open.
        """
        if os.environ.get(PHONE_PORT_VARIABLE):
            return None
        if os.environ.get("ASTROMETRICS_TESTING"):
            return "A test run does not open the phone port."
        return None

    async def start(self, app: Any, connected: Callable[[], int]) -> None:
        """Remember what to serve, and open the port if there is a key.

        Parameters
        ----------
        app : `~typing.Any`
            The ASGI application that serves the phone's sockets.
        connected : callable
            Gives the number of phones connected now.
        """
        self._app = app
        self._connected = connected
        self._loop = asyncio.get_running_loop()
        if phone_access.read_key() is not None:
            await self.open()

    async def open(self) -> None:
        """Open the port, unless it is open. A failure is kept, not raised."""
        async with self._lock:
            if self._app is None or self.is_open or self._blocked_reason():
                return
            port = self.port
            try:
                certificate = phone_certificate.ensure_certificate()
            except OSError as error:
                self._report("The certificate for the phone port could not be saved.", error)
                return
            try:
                listener = _listening_socket(port)
            except OSError as error:
                in_use = error.errno == errno.EADDRINUSE
                self._report(
                    f"Port {port} is used by another program."
                    if in_use
                    else f"Port {port} could not be opened.",
                    error,
                )
                return
            try:
                config = uvicorn.Config(
                    self._app,
                    ssl_certfile=certificate,
                    ssl_version=ssl.PROTOCOL_TLS_SERVER,
                    # The main server has set up logging; leave it alone.
                    log_config=None,
                    access_log=False,
                    proxy_headers=False,
                    server_header=False,
                    lifespan="off",
                    http=_HandshakeDeadlineProtocol,
                    ws="websockets-sansio",
                    # A phone sends short requests only, so small limits do.
                    ws_max_size=4096,
                    ws_max_queue=4,
                    h11_max_incomplete_event_size=8192,
                    limit_concurrency=64,
                    timeout_graceful_shutdown=1,
                )
                server = _Server(config, self._connected)
                task = asyncio.create_task(self._serve(server, listener))
                self._server, self._task = server, task
                async with asyncio.timeout(START_STOP_SECONDS):
                    while not server.started and not task.done():
                        await asyncio.sleep(0.01)
            # ruff: ignore[blind-except] -- no failure may stop the backend
            except Exception as error:
                listener.close()
                self._report("The phone port could not be opened.", error)
                return
            if self.is_open:
                self._problem = None
                logger.info("A phone can connect on port %s", port)

    async def _serve(self, server: _Server, listener: socket.socket) -> None:
        """Run the server until it is told to stop; keep any failure here."""
        try:
            await server.serve(sockets=[listener])
        # ruff: ignore[blind-except] -- no failure may stop the backend
        except (Exception, SystemExit) as error:
            # Uvicorn ends some failures with SystemExit, which must not
            # reach the event loop.
            self._report("The phone port stopped working.", error)
        finally:
            listener.close()

    def _report(self, problem: str, error: BaseException) -> None:
        """Keep the problem for Settings and log it once."""
        if problem != self._problem:
            logger.warning("%s (%s)", problem, error)
        self._problem = problem

    async def close(self, drop_first: bool = False) -> None:
        """Close the port and every phone connection.

        Parameters
        ----------
        drop_first : `bool`, optional
            Wait for the connections to close with code 4401 because the key
            was removed, before the server stops.
        """
        async with self._lock:
            server, task = self._server, self._task
            if server is None or task is None:
                return
            if drop_first:
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(DROP_SECONDS):
                        while self._connected():
                            await asyncio.sleep(0.05)
            server.should_exit = True
            _, pending = await asyncio.wait([task], timeout=START_STOP_SECONDS)
            if pending:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            self._server = self._task = None

    def open_from_thread(self) -> None:
        """Call `open` from a worker thread and wait for it."""
        self._run_on_loop(self.open())

    def close_from_thread(self) -> None:
        """Drop the phones and close, from a worker thread, and wait."""
        self._run_on_loop(self.close(drop_first=True))

    def _run_on_loop(self, work: Coroutine[Any, Any, None]) -> None:
        """Run `work` on the backend's event loop and wait for the end.

        Before `start`, or after the loop has stopped, there is no server to
        change and nothing runs.
        """
        loop = self._loop
        if loop is None or not loop.is_running():
            work.close()
            return
        future = asyncio.run_coroutine_threadsafe(work, loop)
        try:
            future.result(timeout=DROP_SECONDS + START_STOP_SECONDS + 1)
        except TimeoutError:
            logger.warning("The phone port did not answer in time")
