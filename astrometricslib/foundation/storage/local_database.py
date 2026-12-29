"""Opening and writing to a SQLite database file on this computer.

SQLite keeps a whole database in a single ordinary file, so "connecting"
to one means opening that file rather than talking to a server. This
module holds the small amount of setup every such connection needs, plus
the JSON encoder used to store values SQLite has no column type for.

Both astrometricslib and wayfindinglib share this module, so nothing
here knows anything about telescopes, targets, or stars -- only about
databases. Coordinating separate programs is a different job and lives
in `astrometricslib.foundation.storage.process_locks`; the two helpers
`connect_db` and `connect_db_for_read` join the two, so only one process at a
time writes the library.
"""

import json
import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from astrometricslib.foundation.paths import scratch_directory
from astrometricslib.foundation.storage.process_locks import claim_library, library_holder
from astrometricslib.foundation.unsaved_run import in_unsaved_run

logger = logging.getLogger(__name__)


class NumpyEncoder(json.JSONEncoder):
    """Custom JSON encoder for scientific data types.

    Handles types such as ``np.int64``, ``np.float64``, an astropy
    ``Quantity``, or a pandas ``Series``/``DataFrame`` -- all things
    that are commonly returned from astrometry and source detection
    packages, but that plain `json.dumps` cannot serialize on its own.
    """

    def default(self, obj: Any) -> Any:
        """Serialize scientific datatypes and datetimes to plain Python types.

        Parameters
        ----------
        obj : `Any`
            The object being serialized by the JSON encoder.

        Returns
        -------
        serializable : `Any`
            A JSON-serializable representation of `obj` if it is a
            recognized numpy, astropy, pandas, or datetime type;
            otherwise delegates to the superclass implementation.
        """
        from datetime import datetime

        import astropy.units as u
        import numpy as np
        import pandas as pd

        if isinstance(obj, datetime):
            return obj.isoformat()
        elif isinstance(obj, (np.integer, np.int64, np.int32, np.int16, np.int8)):
            return int(obj)
        elif isinstance(obj, (np.floating, np.float64, np.float32, np.float16)):
            return float(obj)
        elif isinstance(obj, u.Quantity):
            # Checked before the plain np.ndarray case below -- Quantity
            # is itself an ndarray subclass, and its .tolist() raises
            # rather than dropping the unit silently. Keeping the unit
            # alongside the number avoids a bare float being mistaken
            # for a different unit than the one it was actually
            # measured in.
            value = obj.value
            return {
                "value": value.tolist() if isinstance(value, np.ndarray) else float(value),
                "unit": str(obj.unit),
            }
        elif isinstance(obj, np.ndarray):
            return obj.tolist()
        elif isinstance(obj, pd.Series):
            # Values only, in order -- matches np.ndarray's own
            # tolist() above. A Series with meaningful string labels
            # (not just a numeric row index) loses those labels here;
            # nothing in this codebase stores one of those today.
            return obj.tolist()
        elif isinstance(obj, pd.DataFrame):
            return obj.to_dict(orient="list")
        return super().default(obj)


def safe_json_dumps(obj: Any) -> str:
    """Serialize an object to a JSON string using `NumpyEncoder`.

    Returns
    -------
    serialized : `str`
        JSON string representation of `obj`.
    """
    return json.dumps(obj, cls=NumpyEncoder)


def connect_db(db_path: str, timeout: float = 30.0) -> sqlite3.Connection:
    """Connect to a SQLite database with WAL mode enabled, for writing.

    Ensures the parent directory exists before creating/opening the database.

    Only one process at a time may write the library, so a database outside
    the cache folder claims the library first (see `claim_library`). The first
    process to call this keeps the claim until it exits. Files in the cache
    folder (catalog caches and the like) can be rebuilt and are shared by
    every program, so they take no claim. If another process holds the claim,
    this raises `LibraryInUseError` before anything is opened or changed.

    Parameters
    ----------
    db_path : `str`
        Absolute path to the SQLite database file.
    timeout : `float`, optional
        Connection timeout in seconds, by default 30.0.

    Returns
    -------
    connection : `sqlite3.Connection`
        Database connection instance with WAL mode active.
    """
    if not _is_in_cache_folder(db_path):
        claim_library()
    return _open_connection(db_path, timeout)


def connect_db_for_read(db_path: str, timeout: float = 30.0) -> sqlite3.Connection:
    """Connect to a library database to read it, without taking the claim.

    When another process holds the library claim, or the calling work is a run
    made with ``save=False``, the database opens read-only, so it cannot be
    changed here. Otherwise the connection is
    the same as `connect_db` gives, but nothing is claimed.

    Parameters
    ----------
    db_path : `str`
        Absolute path to the SQLite database file.
    timeout : `float`, optional
        Connection timeout in seconds, by default 30.0.

    Returns
    -------
    connection : `sqlite3.Connection`
        A connection with named-column rows.
    """
    if _is_in_cache_folder(db_path) or (library_holder() is None and not in_unsaved_run()):
        return _open_connection(db_path, timeout)
    conn = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True, timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=60000;")
    return conn


def _is_in_cache_folder(db_path: str) -> bool:
    """Say whether a database file lives in the cache folder.

    Parameters
    ----------
    db_path : `str`
        Path of the database file.

    Returns
    -------
    in_cache : `bool`
        `True` if the file is inside the cache folder (`scratch_directory`).
    """
    return Path(scratch_directory()).resolve() in Path(db_path).resolve().parents


def _open_connection(db_path: str, timeout: float) -> sqlite3.Connection:
    """Open a database file with WAL mode, taking no claim.

    Parameters
    ----------
    db_path : `str`
        Absolute path to the SQLite database file.
    timeout : `float`
        Connection timeout in seconds.

    Returns
    -------
    connection : `sqlite3.Connection`
        Database connection instance with WAL mode active.
    """
    parent_dir = os.path.dirname(db_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    conn = sqlite3.connect(db_path, timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=60000;")
    _enable_write_ahead_log(conn)
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


WAL_SWITCH_ATTEMPTS = 20
"""How many times to try switching a database to write-ahead logging.

Chosen by reasoning, not measured: SQLite answers "database is locked" at
once, without using the busy timeout, when the switch collides with
another connection that is opening or writing. Such a clash lasts
milliseconds, so 20 tries
``WAL_SWITCH_RETRY_SECONDS`` apart (about two seconds in all) are far more
than needed.
"""

WAL_SWITCH_RETRY_SECONDS = 0.1
"""Seconds to wait between tries to switch to write-ahead logging."""


def _enable_write_ahead_log(conn: sqlite3.Connection) -> None:
    """Switch a connection's database to write-ahead logging, retrying if busy.

    Raises
    ------
    sqlite3.OperationalError
        Raised if the database stays locked through every try, or fails
        for any other reason.
    """
    for attempt in range(WAL_SWITCH_ATTEMPTS):
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            return
        except sqlite3.OperationalError as busy_error:
            if "locked" not in str(busy_error) or attempt == WAL_SWITCH_ATTEMPTS - 1:
                conn.close()
                raise
            time.sleep(WAL_SWITCH_RETRY_SECONDS)
