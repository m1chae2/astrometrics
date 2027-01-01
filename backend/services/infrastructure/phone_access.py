"""Purpose: Keep the phone key, and keep other computers out.

Description: A phone app uses the desktop's own calls and events, all but
a few, on the backend's own sockets (see `backend.routers.phone_socket`). It
proves itself with the phone key. The key is its own secret: it is not the
session token, and it opens nothing else. The backend listens on the network,
so `OutsideCallerGate` refuses everything else that another computer asks for.
The connection is not encrypted: it is for a network the user trusts.

The key has 12 characters from an alphabet without look-alikes (no 0, O, 1, I
or L), so a person can read it from the screen and type it. It is kept in
``phone_access.json`` in the settings folder, beside
``observatory_source.json``, readable by the owner only. No key exists until
the user creates one. A missing or damaged file means there is no key, and
then every phone is refused.
"""

import asyncio
import json
import os
import secrets
import socket
import tempfile
from collections.abc import Mapping
from pathlib import Path

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from backend.launch_contract import choice_file_path
from backend.rpc_answers import PhoneAccess
from backend.services.infrastructure import session_auth
from backend.services.infrastructure.host_check import detect_lan_ip, is_lan_mode

#: Name of the key file, inside the settings folder.
KEY_FILE_NAME = "phone_access.json"

#: The characters a key is made of: digits and capital letters, without the
#: ones that look alike (0 and O, 1, I and L).
KEY_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"

#: Characters in a key. 12 of them from 31 give about 59 bits.
KEY_LENGTH = 12

#: The only paths another computer may open, both WebSockets.
PHONE_PATHS = ("/ws/events", "/ws/rpc")

#: Marks, in the ASGI scope, a phone on another computer that the gate let in.
PHONE_CALL = "astrometrics.phone_call"

#: Seconds to wait before refusing a wrong key, and how many may wait at once.
WRONG_KEY_DELAY_SECONDS = 1.0
MAXIMUM_DELAYED_REFUSALS = 8


def key_file_path(environ: Mapping[str, str] | None = None) -> Path:
    """Give the path of the key file.

    Parameters
    ----------
    environ : `~collections.abc.Mapping` [`str`, `str`], optional
        The environment. Default: the process environment.

    Returns
    -------
    path : `pathlib.Path`
        ``<settings folder>/astrometrics/phone_access.json``.
    """
    return choice_file_path(environ).with_name(KEY_FILE_NAME)


def normalize_key(text: str) -> str:
    """Remove dashes and spaces and use capital letters.

    Parameters
    ----------
    text : `str`
        A key as typed or shown.

    Returns
    -------
    key : `str`
        The key in the form it is compared in.
    """
    return "".join(text.replace("-", "").split()).upper()


def format_key(key: str) -> str:
    """Write a key as ``XXXX-XXXX-XXXX``.

    Parameters
    ----------
    key : `str`
        A key without dashes.

    Returns
    -------
    text : `str`
        The key in groups of four.
    """
    return "-".join(key[start : start + 4] for start in range(0, len(key), 4))


def read_key(environ: Mapping[str, str] | None = None) -> str | None:
    """Read the saved key.

    Parameters
    ----------
    environ : `~collections.abc.Mapping` [`str`, `str`], optional
        The environment. Default: the process environment.

    Returns
    -------
    key : `str` or `None`
        The key without dashes, or `None` when there is none or the file
        cannot be read or does not hold a whole key.
    """
    try:
        data = json.loads(key_file_path(environ).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    key = data.get("key") if isinstance(data, dict) else None
    if not isinstance(key, str) or len(key) != KEY_LENGTH or not set(key) <= set(KEY_ALPHABET):
        return None
    return key


def is_key_valid(supplied: str | None, environ: Mapping[str, str] | None = None) -> bool:
    """Report whether a phone's key matches the saved one.

    Parameters
    ----------
    supplied : `str` or `None`
        The key the phone sent, with or without dashes and in any case.
    environ : `~collections.abc.Mapping` [`str`, `str`], optional
        The environment. Default: the process environment.

    Returns
    -------
    is_valid : `bool`
        `True` only when a key exists and `supplied` matches it.
    """
    key = read_key(environ)
    if key is None or not supplied:
        return False
    return secrets.compare_digest(normalize_key(supplied).encode(), key.encode())


def create_key(environ: Mapping[str, str] | None = None) -> PhoneAccess:
    """Make a new key and save it, replacing any key there was.

    The file is written beside its final place and then moved there, so a
    reader sees the old key or the new one. It is readable by its owner only
    from the moment it exists.

    Parameters
    ----------
    environ : `~collections.abc.Mapping` [`str`, `str`], optional
        The environment. Default: the process environment.

    Returns
    -------
    key : `str`
        The new key, without dashes.
    """
    key = "".join(secrets.choice(KEY_ALPHABET) for _ in range(KEY_LENGTH))
    path = key_file_path(environ)
    path.parent.mkdir(parents=True, exist_ok=True)
    # mkstemp creates the file with mode 0600.
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".phone_access-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump({"key": key}, stream)
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return key


def remove_key(environ: Mapping[str, str] | None = None) -> PhoneAccess:
    """Delete the key, so that every phone is refused.

    Parameters
    ----------
    environ : `~collections.abc.Mapping` [`str`, `str`], optional
        The environment. Default: the process environment.
    """
    key_file_path(environ).unlink(missing_ok=True)


def bearer_key(headers: Mapping[str, str]) -> str:
    """Give the key in a request's ``Authorization: Bearer`` header.

    Parameters
    ----------
    headers : `~collections.abc.Mapping` [`str`, `str`]
        The request's headers. The key is never read from the address, so it
        cannot end up in a log.

    Returns
    -------
    key : `str`
        The key without dashes, or ``""`` when the header holds none.
    """
    scheme, _, supplied = headers.get("authorization", "").partition(" ")
    return normalize_key(supplied) if scheme.lower() == "bearer" else ""


class OutsideCallerGate:
    """Refuse other computers everything but a phone's two sockets.

    It judges by the connection's address, never by a header. A caller on
    this computer passes. So does every caller when the user started the
    network mode (``--lan``). Any other caller needs a local network address,
    one of `PHONE_PATHS` as a WebSocket, and the phone key.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Wrap the application.

        Parameters
        ----------
        app : `~starlette.types.ASGIApp`
            The application to protect.
        """
        self.app = app
        self._delayed_refusals = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass an allowed connection on, and refuse all others.

        Parameters
        ----------
        scope : `~starlette.types.Scope`
            The ASGI connection scope.
        receive : `~starlette.types.Receive`
            The ASGI receive channel.
        send : `~starlette.types.Send`
            The ASGI send channel.
        """
        peer = (scope.get("client") or (None,))[0]
        if scope["type"] == "lifespan" or session_auth.is_loopback_peer(peer) or is_lan_mode():
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket" and scope["path"] in PHONE_PATHS and session_auth.is_local_peer(peer):
            if is_key_valid(bearer_key(Headers(scope=scope))):
                scope[PHONE_CALL] = True
                # The server logs the address of a handshake. A key put in
                # the query by mistake must not reach the log.
                scope["query_string"] = b""
                await self.app(scope, receive, send)
                return
            # The wait slows down guessing.
            if self._delayed_refusals < MAXIMUM_DELAYED_REFUSALS:
                self._delayed_refusals += 1
                try:
                    await asyncio.sleep(WRONG_KEY_DELAY_SECONDS)
                finally:
                    self._delayed_refusals -= 1
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4403})
            return
        await send({"type": "http.response.start", "status": 403, "headers": []})
        await send({"type": "http.response.body", "body": b""})


class PhoneAccessService:
    """Answer the app's questions about phone access (the ``phone:`` calls)."""

    def get_access(self) -> PhoneAccess:
        """Say what a phone needs to connect.

        Returns
        -------
        access : `dict`
            ``key`` (``XXXX-XXXX-XXXX``, or `None` when there is none),
            ``host_name`` (this computer's ``.local`` name), ``address`` (its
            address on the local network, or `None`) and ``port`` (the
            backend's port).
        """
        key = read_key()
        address = detect_lan_ip()
        return {
            "key": format_key(key) if key else None,
            "host_name": f"{socket.gethostname().split('.')[0]}.local",
            "address": None if address.startswith("127.") else address,
            "port": int(os.environ.get("ASTROMETRICS_PORT", "5000")),
        }

    def create_key(self) -> PhoneAccess:
        """Make or replace the key.

        Returns
        -------
        access : `dict`
            As `get_access`.
        """
        # Imported here: that module reads the key from this one.
        from backend.services.infrastructure.network_listener import open_to_network

        create_key()
        open_to_network()
        return self.get_access()

    def remove_key(self) -> PhoneAccess:
        """Delete the key, which drops the phones within a second.

        Returns
        -------
        access : `dict`
            As `get_access`.
        """
        remove_key()
        return self.get_access()
