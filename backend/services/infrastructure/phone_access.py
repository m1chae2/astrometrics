"""Purpose: Keep the phone key, the secret a phone connects with.

Description: A phone app uses some of the desktop's own calls and events,
over TLS, on a port of its own (see `backend.routers.phone_socket` and
`backend.services.infrastructure.phone_server`). It proves itself with the
phone key. The key is its own secret: it is not the session token, and it
opens nothing else.

The key has 12 characters from an alphabet without look-alikes (no 0, O, 1, I
or L), so a person can read it from the screen and type it. It is kept in
``phone_access.json`` in the settings folder, beside
``observatory_source.json``, readable by the owner only. No key exists until
the user creates one. A missing or damaged file means there is no key, and
then every phone is refused.
"""

import json
import os
import secrets
import socket
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from backend.launch_contract import choice_file_path
from backend.services.infrastructure import phone_certificate
from backend.services.infrastructure.host_check import detect_lan_ip

if TYPE_CHECKING:
    from backend.services.infrastructure.phone_server import PhoneServer

#: Name of the key file, inside the settings folder.
KEY_FILE_NAME = "phone_access.json"

#: The characters a key is made of: digits and capital letters, without the
#: ones that look alike (0 and O, 1, I and L).
KEY_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"

#: Characters in a key. 12 of them from 31 give about 59 bits.
KEY_LENGTH = 12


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


def create_key(environ: Mapping[str, str] | None = None) -> str:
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


def remove_key(environ: Mapping[str, str] | None = None) -> None:
    """Delete the key, so that every phone is refused.

    Parameters
    ----------
    environ : `~collections.abc.Mapping` [`str`, `str`], optional
        The environment. Default: the process environment.
    """
    key_file_path(environ).unlink(missing_ok=True)


class PhoneAccessService:
    """Answer the app's questions about phone access (the ``phone:`` calls).

    These calls run on worker threads, so they hand the server's work to the
    backend's event loop and wait for it.
    """

    def __init__(self, server: PhoneServer) -> None:
        """Keep the phone's server.

        Parameters
        ----------
        server : `PhoneServer`
            The server that is open while a key exists.
        """
        self._server = server

    def get_access(self) -> dict[str, Any]:
        """Say what a phone needs to connect.

        Returns
        -------
        access : `dict`
            ``key`` (``XXXX-XXXX-XXXX``, or `None` when there is none),
            ``hostName`` (this computer's ``.local`` name), ``address`` (its
            address on the local network, or `None`), ``port`` (the phone's
            port), ``fingerprint`` (of the certificate the phone trusts, or
            `None` before there is one), ``isOpen`` (whether a phone can
            connect now) and ``problem`` (why not, when there is a key,
            else `None`).
        """
        key = read_key()
        address = detect_lan_ip()
        is_open = self._server.is_open
        return {
            "key": format_key(key) if key else None,
            "hostName": f"{socket.gethostname().split('.')[0]}.local",
            "address": None if address.startswith("127.") else address,
            "port": self._server.port,
            "fingerprint": phone_certificate.fingerprint(),
            "isOpen": is_open,
            "problem": None if is_open or not key else self._server.problem,
        }

    def create_key(self) -> dict[str, Any]:
        """Make or replace the key, and open the port if it is closed.

        Returns
        -------
        access : `dict`
            As `get_access`.
        """
        create_key()
        self._server.open_from_thread()
        return self.get_access()

    def remove_key(self) -> dict[str, Any]:
        """Delete the key, drop the phones and close the port.

        Returns
        -------
        access : `dict`
            As `get_access`.
        """
        remove_key()
        self._server.close_from_thread()
        return self.get_access()
