"""Tests for the hardware lock: one program at a time connects to a device.

A real second process holds the device, because the lock is an operating
system file lock that only means something between processes. The lock files
live in the per-test cache folder (see the root `conftest.py`), which child
processes inherit through the environment.
"""

import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- a real second process is the point
import sys

import pytest

from astrometricslib.drivers import locks_directory
from astrometricslib.exceptions import DeviceInUseError, LibraryInUseError
from wayfindinglib.drivers.indi.hardware_lock import hold_hardware

HOLDER_PROGRAM = (
    "import sys\n"
    "from wayfindinglib.drivers.indi.hardware_lock import hold_hardware\n"
    "hold_hardware(sys.argv[1])\n"
    "print('ready', flush=True)\n"
    "sys.stdin.readline()\n"
)


def _start_holder(device_name: str) -> subprocess.Popen:
    """Start a process that holds a device until its input closes.

    Returns
    -------
    process : `subprocess.Popen`
        The running holder, which has printed ``ready``.
    """
    process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, "-c", HOLDER_PROGRAM, device_name],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ.copy(),
    )
    assert process.stdout is not None
    assert process.stdout.readline().strip() == "ready"
    return process


@pytest.mark.parametrize("device_name", ["indi", "phd2"])
def test_second_process_cannot_connect_to_a_held_device(device_name: str) -> None:
    """A device held in one process is refused in another until it exits."""
    hold_hardware("mount")
    holder = _start_holder(device_name)
    try:
        with pytest.raises(DeviceInUseError):
            hold_hardware(device_name)
    finally:
        holder.communicate("\n", timeout=30)
    hold_hardware(device_name)


def test_holding_twice_in_one_process_is_allowed() -> None:
    """A rebuilt client in the same process does not conflict with itself."""
    hold_hardware("indi")
    hold_hardware("indi")


LIBRARY_HOLDER_PROGRAM = (
    "import subprocess, sys\n"
    "from wayfindinglib.drivers.indi.hardware_lock import hold_hardware\n"
    "hold_hardware('indi')\n"
    "child = 'from wayfindinglib.drivers.indi.hardware_lock import hold_hardware;"
    ' hold_hardware("phd2"); print("child connected")\'\n'
    "result = subprocess.run([sys.executable, '-c', child], capture_output=True, text=True)\n"
    "print(result.stdout.strip() or result.stderr.strip()[-300:], flush=True)\n"
    "sys.stdin.readline()\n"
)

UNRELATED_PROGRAM = (
    "from astrometricslib.exceptions import LibraryInUseError\n"
    "from wayfindinglib.drivers.indi.hardware_lock import hold_hardware\n"
    "try:\n"
    "    hold_hardware('mount')\n"
    "except LibraryInUseError:\n"
    "    print('refused')\n"
)


def test_library_holder_connects_hardware_and_its_child_shares_the_claim() -> None:
    """Connecting hardware claims the library; the holder's child connects."""
    holder = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, "-c", LIBRARY_HOLDER_PROGRAM],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ.copy(),
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "child connected"
        # The connect left the holder with the library claim, so this process
        # cannot connect any hardware, and takes no device lock doing so.
        with pytest.raises(LibraryInUseError):
            hold_hardware("mount")
        assert not os.path.exists(os.path.join(locks_directory(), "mount.lock"))
    finally:
        holder.communicate("\n", timeout=30)


def test_unrelated_process_is_refused_while_another_holds_the_library() -> None:
    """A sibling process is refused at connect, and takes no device lock."""
    holder = _start_holder("indi")
    try:
        result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, "-c", UNRELATED_PROGRAM],
            capture_output=True,
            text=True,
            env=os.environ.copy(),
            check=False,
        )
        assert result.stdout.strip() == "refused", (result.stdout, result.stderr[-800:])
        assert not os.path.exists(os.path.join(locks_directory(), "mount.lock"))
    finally:
        holder.communicate("\n", timeout=30)
