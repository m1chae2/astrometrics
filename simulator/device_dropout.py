"""Purpose: Let a device of the simulated telescope drop out during a night.

Description: On 30 December 2026 the cable of the guide camera slipped out
for 13 seconds. Ekos and PHD2 showed the camera as disconnected, and nothing
connected it again. The mount did the same, and came back saying that it was
parked, because its driver brought back an old park. These are the faults
``guide-drop`` and ``mount-drop`` of `simulator.trouble`.

This program waits for the night's first picture of the sky, then as long as
asked, and disconnects the device at the simulator's INDI server. The device
then shows as it does after a cable slipped, and it stays so until somebody
connects it. For the mount it also writes "parked" into the driver's file, so
that the mount comes back with an old park.

A device that is unplugged for real also disappears from the computer's USB
list. That part is not played.

It runs as ``python -m simulator.device_dropout --indi-port N --pictures
FOLDER --device NAME --after SECONDS [--park-file FILE]``, and speaks to this
computer only.
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path
from xml.etree import ElementTree

__all__ = ["dropout_command", "has_sky_picture", "main", "write_old_park"]

#: The simulator's INDI server is on this computer.
HOST = "127.0.0.1"
#: The folders of Ekos that hold no pictures of the sky.
CALIBRATION_FOLDERS = frozenset({"Bias", "Dark", "Flat"})
LOOK_SECONDS = 0.5


def dropout_command(
    indi_port: int, pictures: Path, device: str, after_s: float, park_file: Path | None = None
) -> list[str]:
    """Give the command that lets one device drop out.

    Parameters
    ----------
    indi_port : `int`
        The port of the simulator's INDI server.
    pictures : `pathlib.Path`
        The picture folder of the simulated telescope computer.
    device : `str`
        The INDI name of the device.
    after_s : `float`
        Seconds from the night's first picture of the sky.
    park_file : `pathlib.Path`, optional
        For the mount: the file in which its driver keeps the park.

    Returns
    -------
    command : `list` [`str`]
        The command.
    """
    command = [sys.executable, "-m", "simulator.device_dropout", "--indi-port", str(indi_port)]
    command += ["--pictures", str(pictures), "--device", device, "--after", str(after_s)]
    return command if park_file is None else [*command, "--park-file", str(park_file)]


def has_sky_picture(pictures: Path) -> bool:
    """Say whether a picture of the sky was saved.

    Returns
    -------
    has_picture : `bool`
        `False` also when only flats, darks and bias frames are there.
    """
    return any(
        next(folder.rglob("*.fits"), None) is not None
        for folder in pictures.iterdir()
        if folder.is_dir() and not folder.name.startswith(".") and folder.name not in CALIBRATION_FOLDERS
    )


def write_old_park(park_file: Path, device: str) -> None:
    """Make the mount's driver say "parked" when it is connected again.

    Parameters
    ----------
    park_file : `pathlib.Path`
        The driver's ``ParkData.xml``.
    device : `str`
        The INDI name of the mount.

    Raises
    ------
    ValueError
        If the file has no entry for the mount.
    """
    tree = ElementTree.parse(park_file)
    status = tree.getroot().find(f"device[@name='{device}']/parkstatus")
    if status is None:
        raise ValueError(f"{park_file} has no park state of {device}.")
    status.text = "true"
    tree.write(park_file, encoding="unicode")


def main(arguments: list[str] | None = None) -> int:
    """Wait for the moment, let the device drop out, and end.

    Parameters
    ----------
    arguments : `list` [`str`], optional
        The command line. Default: ``sys.argv[1:]``.

    Returns
    -------
    status : `int`
        That of ``indi_setprop``.
    """
    parser = argparse.ArgumentParser(description="Let a simulated device drop out.")
    parser.add_argument("--indi-port", type=int, required=True)
    parser.add_argument("--pictures", type=Path, required=True)
    parser.add_argument("--device", required=True, help="its INDI name")
    parser.add_argument("--after", type=float, required=True, help="seconds after the first picture")
    parser.add_argument("--park-file", type=Path, help="the mount driver's ParkData.xml")
    options = parser.parse_args(arguments)
    while not has_sky_picture(options.pictures):
        time.sleep(LOOK_SECONDS)
    time.sleep(options.after)
    disconnect = f"{options.device}.CONNECTION.DISCONNECT=On"
    done = subprocess.run(
        ["indi_setprop", "-h", HOST, "-p", str(options.indi_port), disconnect], check=False, timeout=30
    )
    if options.park_file is not None:
        # After the driver wrote its own state.
        time.sleep(1.0)
        write_old_park(options.park_file, options.device)
    print(f"{time.strftime('%H:%M:%S')} {options.device} dropped out", flush=True)
    return done.returncode


if __name__ == "__main__":
    sys.exit(main())
