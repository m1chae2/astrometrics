"""Advisory File-Lock Management for Observatory Hardware.

Provides process-safe locking for telescope mount, camera, and focuser
operations backed by on-disk lock files. `hold_hardware` keeps a device's
lock for as long as the process lives, so a second program cannot connect to
the same hardware.
"""

import os
import threading
from contextlib import AbstractContextManager
from typing import TextIO

from astrometricslib import AppConfiguration, get_configuration
from astrometricslib.drivers import file_lock, locks_directory
from astrometricslib.exceptions import DeviceInUseError

# The devices this process holds, by lock file path. The held lock stays open
# until the process exits, when the operating system frees it.
_held_devices: dict[str, AbstractContextManager[TextIO]] = {}
_held_devices_guard = threading.Lock()


def hold_hardware(device_name: str, config: AppConfiguration | None = None) -> None:
    """Claim the library, then hold a device's lock until this process exits.

    A program that cannot write the library may not drive the telescope, so
    the control records are opened for writing first, which claims the
    library. If another program holds it, this raises `LibraryInUseError`
    before any device is touched. A process started by the claim holder (the
    INDI worker process) shares its claim.

    The first call in a process takes the lock. Later calls return at once,
    so a client that is rebuilt (after a stale connection) does not conflict
    with itself. A process started by the holder (such as the INDI worker
    process) takes its own lock for the device it connects, so the holder
    never blocks its own child.

    Parameters
    ----------
    device_name : `str`
        Name of the device or service, such as ``indi`` or ``phd2``.
    config : `AppConfiguration`, optional
        Where the control records live. Defaults to the app's configuration.

    Raises
    ------
    DeviceInUseError
        If another process holds the device.
    """
    from wayfindinglib.drivers.control_record_store import ControlRecordStore

    # Observatory control and library control are tied: the first write of
    # the session's control records takes the library claim, before any
    # device lock is taken.
    ControlRecordStore.for_configuration(config or get_configuration()).open_for_writing()
    lock_path = os.path.join(locks_directory(), f"{device_name}.lock")
    with _held_devices_guard:
        if lock_path in _held_devices:
            return
        lock_context = file_lock(lock_path)
        try:
            lock_context.__enter__()
        except DeviceInUseError as held_elsewhere:
            raise DeviceInUseError(
                f"The {device_name} connection is in use by another program. Close it first.",
                details={"device": device_name, "lock_path": lock_path},
            ) from held_elsewhere
        _held_devices[lock_path] = lock_context


class HardwareLock:
    """Manages advisory file-locks for process-safe hardware operations.

    Covers telescope mount, camera, and focuser operations.
    """

    def __init__(self, config: AppConfiguration) -> None:
        """Initialize the HardwareLock manager.

        Configured with the application configuration object.
        """
        self._config = config

    def get_lock_path(self, device_name: str) -> str:
        """Resolve the absolute path for a device lock file.

        Returns
        -------
        path : `str`
            Absolute path to the device's lock file, creating the
            containing ``locks`` directory if needed.
        """
        return os.path.join(locks_directory(), f"{device_name}.lock")

    def acquire(self, device_name: str, blocking: bool = False) -> AbstractContextManager[TextIO]:
        """Context manager helper to acquire a file lock for a device.

        The device is identified by its designated name (e.g. 'mount'). Pass
        blocking=True for calls expected to briefly overlap themselves (see
        file_lock's docstring); left False (fail-fast) by default so
        genuinely conflicting operations (e.g. slewing while parking) still
        raise immediately.

        Returns
        -------
        lock_context
            The context manager returned by `file_lock` for the
            device's lock file.
        """
        lock_path = self.get_lock_path(device_name)
        return file_lock(lock_path, blocking=blocking)
