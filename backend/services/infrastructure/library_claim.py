"""Purpose: Hold the backend's claim on the library, or say who holds it.

Description: One program at a time may change the library. The first one that
writes claims it and keeps the claim until it exits. The backend claims it
first thing at start-up, with a real write it makes anyway: it opens the job
store, which creates its tables. If another program (a script, a stacking
run started from a terminal) already holds the claim, the backend starts
read-only. That is a status, not an error: the app shows a chip that names the
holder, and `LibraryClaim.try_claim` is called again from time to time until
the holder exits. Only public names of the libraries are used: `JobStore` and
`LibraryInUseError`.
"""

import logging
import threading
from dataclasses import dataclass
from typing import Any

from astrometricslib.exceptions import LibraryInUseError
from astrometricslib.jobs import JobStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LibraryHolder:
    """The other program that holds the library claim.

    Attributes
    ----------
    process_id : `int` or `None`
        The holder's process id, or `None` if it could not be read.
    command : `str`
        The holder's command line, or an empty string if unknown.
    """

    process_id: int | None
    command: str

    def describe(self) -> str:
        """Say who the holder is, in one phrase.

        Returns
        -------
        description : `str`
            For example ``"python scripts/stack.py (process 4242)"``.
        """
        who = self.command or "another program"
        return f"{who} (process {self.process_id})" if self.process_id is not None else who


class LibraryClaim:
    """The backend's claim on the library.

    Parameters
    ----------
    logs_database_path : `str`
        The job store's database file. Opening a `JobStore` on it is the
        write that claims the library.

    Attributes
    ----------
    holder : `LibraryHolder` or `None`
        The other program that holds the claim, or `None` when this process
        holds it (it may write) or no claim was tried yet.
    """

    def __init__(self, logs_database_path: str) -> None:
        """Keep the path; nothing is claimed until `try_claim`."""
        self._logs_database_path = logs_database_path
        self._lock = threading.Lock()
        self.holder: LibraryHolder | None = None
        self.is_writer = False

    @property
    def read_only(self) -> bool:
        """Say whether another program holds the claim.

        Returns
        -------
        read_only : `bool`
            `True` while this backend may not write the library.
        """
        return self.holder is not None

    def try_claim(self) -> bool:
        """Try to take the claim, without waiting.

        Returns
        -------
        is_writer : `bool`
            `True` when this process holds the claim (it did or does now),
            `False` when another program holds it.
        """
        with self._lock:
            if self.is_writer:
                return True
            try:
                JobStore(self._logs_database_path)
            except LibraryInUseError as in_use:
                self.holder = LibraryHolder(
                    process_id=in_use.details.get("holder_process_id"),
                    command=str(in_use.details.get("holder_command") or ""),
                )
                return False
            self.holder = None
            self.is_writer = True
            return True

    def status(self) -> dict[str, Any]:
        """Describe the claim for the app's status header.

        Returns
        -------
        status : `dict`
            ``read_only`` (`bool`), ``holder_process_id`` (`int` or `None`) and
            ``holder_command`` (`str`).
        """
        holder = self.holder
        return {
            "read_only": holder is not None,
            "holder_process_id": holder.process_id if holder else None,
            "holder_command": holder.command if holder else "",
        }

    def refusal(self) -> LibraryInUseError | None:
        """Build the error a write gets while another program holds the claim.

        Returns
        -------
        error : `LibraryInUseError` or `None`
            An error that names the holder, or `None` when writing is allowed.
        """
        holder = self.holder
        if holder is None:
            return None
        return LibraryInUseError(
            f"The library is in use by {holder.describe()}. Make changes through that program, "
            "or close it first.",
            details={"holder_process_id": holder.process_id, "holder_command": holder.command},
        )
