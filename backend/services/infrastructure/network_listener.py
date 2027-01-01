"""Purpose: Listen on the network on Windows only once a phone may connect.

Description: Windows asks the user whether to let a program through the
firewall as soon as the program listens on the network. Most users never
connect a phone, so on Windows the backend starts on this computer only, and
`open_to_network` adds the network when the user makes a phone key. The app
does not have to restart. On Linux nothing asks, and the backend listens on
the network from the start.

What another computer can reach is not decided here:
`backend.services.infrastructure.phone_access.OutsideCallerGate` refuses
everything but a phone with the key.
"""

import asyncio
import contextlib
import logging
import sys
from typing import Any

import uvicorn
from uvicorn.main import STARTUP_FAILURE

from backend.services.infrastructure import phone_access

__all__ = ["LocalServer", "open_to_network", "run_local_server", "starts_on_this_computer_only"]

logger = logging.getLogger(__name__)

#: Every network of this computer.
ANY_HOST = "0.0.0.0"  # ruff: ignore[hardcoded-bind-all-interfaces]


def starts_on_this_computer_only() -> bool:
    """Say whether the backend must wait for a phone key.

    Returns
    -------
    is_local : `bool`
        `True` on Windows while there is no phone key.
    """
    return sys.platform == "win32" and phone_access.read_key() is None


class LocalServer(uvicorn.Server):
    """A server that starts on this computer and can add the network later."""

    #: The server of this process, or `None` when it has another one.
    running: LocalServer | None = None

    def __init__(self, config: uvicorn.Config) -> None:
        """Keep the options; nothing listens yet."""
        super().__init__(config)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._opening: asyncio.Task[None] | None = None

    async def startup(self, sockets: Any = None) -> None:
        """Listen on this computer, and remember the event loop."""
        await super().startup(sockets)
        self._loop = asyncio.get_running_loop()
        LocalServer.running = self

    async def shutdown(self, sockets: Any = None) -> None:
        """Close every port, the network's too."""
        LocalServer.running = None
        await super().shutdown(sockets)

    def add_network(self) -> None:
        """Start to listen on the network. Any thread may call it."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._begin)

    def _begin(self) -> None:
        """Open the port once; runs on the event loop."""
        if self._opening is None:
            self._opening = asyncio.ensure_future(self._open())

    async def _open(self) -> None:
        """Open the same port on every network, for the same app.

        The new port shares the state of the server, so a stop of the server
        ends its connections as well.
        """
        config = self.config
        # The type of this class says nothing about its arguments.
        make_protocol: Any = config.http_protocol_class

        def create_protocol() -> asyncio.Protocol:
            return make_protocol(config=config, server_state=self.server_state, app_state=self.lifespan.state)

        try:
            listener = await asyncio.get_running_loop().create_server(
                create_protocol, host=ANY_HOST, port=config.port, backlog=config.backlog
            )
        except OSError as error:
            # The next key tries again, and so does the next start.
            self._opening = None
            logger.warning("A phone cannot connect until the app restarts: %s", error)
            return
        self.servers.append(listener)
        logger.info("The backend listens on the network too, for the phone.")


def run_local_server(config: uvicorn.Config) -> None:
    """Serve until the program is told to stop, as `uvicorn.run` does.

    The program ends with an exit code when the server cannot start, for
    example because its port is taken.

    Parameters
    ----------
    config : `uvicorn.Config`
        The app and its options, with an address of this computer.
    """
    server = LocalServer(config)
    with contextlib.suppress(KeyboardInterrupt):
        server.run()
    if not server.started:
        sys.exit(STARTUP_FAILURE)


def open_to_network() -> None:
    """Let a phone connect, when this backend started without the network."""
    if LocalServer.running is not None:
        LocalServer.running.add_network()
