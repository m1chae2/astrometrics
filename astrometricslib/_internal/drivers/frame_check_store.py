"""Purpose: Keep what was measured from each raw frame's pixels.

Description: Reading a frame to count its stars and measure its sky takes
about two seconds. The full result is kept in ``frame_checks.db`` in the
library folder, so the live check and the stacker read each frame once. A
row is found by the file's name, size and change time, not by its folder, so
a frame moved into ``_excluded`` or put back keeps it. A changed file finds
no row. Every row also names the method that made it; the caller decides
whether that method is still the present one.

The file is made with the first row and can be removed at any time: the
frames are then measured again.
"""

from __future__ import annotations

import io
import json
import logging
import os
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from typing import Any

import numpy as np

from astrometricslib.foundation.errors import AstrometricsError
from astrometricslib.foundation.storage.local_database import connect_db, connect_db_for_read

__all__ = ["DATABASE_NAME", "FrameCheckStore", "file_key"]

logger = logging.getLogger(__name__)

DATABASE_NAME = "frame_checks.db"
"""The file's name in the library folder."""

_CREATE = """CREATE TABLE IF NOT EXISTS frame_checks (
  name TEXT NOT NULL,
  file_size INTEGER NOT NULL,
  file_modified_ns INTEGER NOT NULL,
  method TEXT NOT NULL,
  data BLOB NOT NULL,
  PRIMARY KEY (name, file_size, file_modified_ns)
) STRICT"""


def file_key(path: str) -> tuple[str, int, int]:
    """Name a frame file as it is now.

    Parameters
    ----------
    path : `str`
        The frame file.

    Returns
    -------
    key : `tuple` [`str`, `int`, `int`]
        File name, size in bytes and change time in nanoseconds. A file that
        cannot be read raises `OSError`.
    """
    state = os.stat(path)
    return os.path.basename(path), state.st_size, state.st_mtime_ns


def _pack(measurement: dict[str, Any]) -> bytes:
    """Write a measurement as bytes without rounding any number.

    Returns
    -------
    data : `bytes`
        A compressed NumPy archive: the star array as it is, and every other
        value as JSON.
    """
    values = {key: value for key, value in measurement.items() if key not in ("path", "_stars")}
    buffer = io.BytesIO()
    np.savez_compressed(
        buffer,
        values=json.dumps(values, default=lambda value: value.tolist()),
        stars=np.asarray(measurement["_stars"]),
    )
    return buffer.getvalue()


def _unpack(data: bytes) -> dict[str, Any]:
    """Read a measurement written by `_pack`.

    Returns
    -------
    measurement : `dict`
        The values and ``_stars``.
    """
    with np.load(io.BytesIO(data), allow_pickle=False) as stored:
        measurement = json.loads(str(stored["values"]))
        measurement["_stars"] = stored["stars"]
    return measurement


class FrameCheckStore:
    """Read and write the kept measurements.

    A file that cannot be read or written is logged and passed over: the
    frame is then measured, which is always possible.

    Parameters
    ----------
    database_path : `str`
        The ``frame_checks.db`` file.
    """

    def __init__(self, database_path: str) -> None:
        self.database_path = database_path

    def read(self, key: tuple[str, int, int]) -> tuple[str, dict[str, Any]] | None:
        """Give what is kept of a file.

        Parameters
        ----------
        key : `tuple` [`str`, `int`, `int`]
            From `file_key`.

        Returns
        -------
        method, measurement : `str`, `dict` or `None`
            `None` when nothing is kept or the row is damaged.
        """
        if not os.path.exists(self.database_path):
            return None
        try:
            with closing(connect_db_for_read(self.database_path)) as connection:
                row = connection.execute(
                    "SELECT method, data FROM frame_checks "
                    "WHERE name = ? AND file_size = ? AND file_modified_ns = ?",
                    key,
                ).fetchone()
            return None if row is None else (row[0], _unpack(row[1]))
        except Exception as error:  # ruff: ignore[catch-exception-or-base-exception] any damage only means measuring again
            logger.debug("The kept measurement of %s is not used: %s", key[0], error)
            return None

    def write(self, key: tuple[str, int, int], method: str, measurement: dict[str, Any]) -> None:
        """Keep a file's measurement, in place of an earlier one.

        Parameters
        ----------
        key : `tuple` [`str`, `int`, `int`]
            From `file_key`.
        method : `str`
            What made the measurement.
        measurement : `dict`
            With ``_stars``. A ``path`` is not kept.
        """
        try:
            data = _pack(measurement)
            with closing(connect_db(self.database_path)) as connection:
                with connection:
                    connection.execute(_CREATE)
                    connection.execute(
                        "INSERT OR REPLACE INTO frame_checks VALUES (?, ?, ?, ?, ?)", (*key, method, data)
                    )
        except (AstrometricsError, sqlite3.Error, TypeError, ValueError, KeyError) as error:
            logger.debug("The measurement of %s could not be kept: %s", key[0], error)

    def forget(self, keys: Iterable[tuple[str, int, int]]) -> None:
        """Remove the rows of files that leave the library.

        Parameters
        ----------
        keys : `~collections.abc.Iterable` [`tuple`]
            From `file_key`, taken while the files still existed.
        """
        if not os.path.exists(self.database_path):
            return
        try:
            with closing(connect_db(self.database_path)) as connection:
                with connection:
                    connection.executemany(
                        "DELETE FROM frame_checks WHERE name = ? AND file_size = ? AND file_modified_ns = ?",
                        list(keys),
                    )
        except (AstrometricsError, sqlite3.Error) as error:
            logger.debug("Kept measurements could not be removed: %s", error)
