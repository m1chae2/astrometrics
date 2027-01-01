"""Purpose: Run INDI's real driver for the Star Adventurer GTi.

Description: The driver of the real mount (EQMod) comes with the Flatpak
KStars. It runs here as it does on the telescope computer, but its serial port
leads to `simulator.motor_controller`, which plays the motors. So the app,
Ekos and PHD2 see the real mount's properties, its park position in motor
steps, its sides of the pier and its slews. It is used whenever it can run.

`prepare` writes a small program into the world that starts the driver
with the Flatpak's own libraries. Without the Flatpak, or when a library is
missing, it says why, and INDI's telescope simulator plays the mount instead.
"""

import os
import shlex
import shutil
import subprocess
import xml.etree.ElementTree as ElementTree
from collections.abc import Mapping
from pathlib import Path

__all__ = [
    "MOUNT_FALLBACK_NOTE",
    "MOUNT_VARIABLE",
    "POLLING_MS",
    "REAL_MOUNT",
    "REAL_MOUNT_DRIVER",
    "connection_settings",
    "hidden_steps_file",
    "is_wanted",
    "motor_command",
    "motor_port",
    "prepare",
    "tell_cameras",
]

#: The device name of the real mount, and the driver's program.
REAL_MOUNT = "Star Adventurer GTi"
REAL_MOUNT_DRIVER = "indi_staradventurergti_telescope"
#: Set to ``simulator`` to let INDI's telescope simulator play the mount.
#: Otherwise the real mount's driver does, when it can run.
MOUNT_VARIABLE = "ASTROMETRICS_SIMULATOR_MOUNT"
#: Milliseconds between two reports of the simulated mount. The real one
#: reports once a second. The simulated guide camera draws the sky from the
#: last report, when an exposure begins. With an old report the picture misses
#: the correction just made, PHD2 makes it again, and the declination swings.
POLLING_MS = 250
#: The start of the note when the real driver cannot be used.
MOUNT_FALLBACK_NOTE = "The real mount's driver is not used: INDI's telescope simulator plays the mount"
#: Where Flatpak keeps programs: the user's, then the system's.
FLATPAK_FOLDERS = (Path.home() / ".local/share/flatpak", Path("/var/lib/flatpak"))
KSTARS_FILES = Path("app/org.kde.kstars/current/active/files")
#: A library that the Flatpak takes from its base system, and where that is.
BORROWED_LIBRARY = "libjpeg.so.62"
BASE_LIBRARIES = "runtime/org.kde.Platform/x86_64/*/active/files/lib/x86_64-linux-gnu"


def is_wanted(environ: Mapping[str, str] | None = None) -> bool:
    """Say whether this start should use the real mount's driver.

    Returns
    -------
    is_wanted : `bool`
        `False` when `MOUNT_VARIABLE` is ``simulator``.
    """
    value = (os.environ if environ is None else environ).get(MOUNT_VARIABLE, "")
    return value.strip().lower() != "simulator"


def motor_port(root: Path) -> Path:
    """Give the name of the serial port that leads to the motors.

    Returns
    -------
    path : `pathlib.Path`
        ``<root>/mount_port``.
    """
    return root / "mount_port"


def hidden_steps_file(root: Path) -> Path:
    """Give the file for motor turns that the step counts do not show.

    Returns
    -------
    path : `pathlib.Path`
        ``<root>/mount_hidden_steps``.
    """
    return root / "mount_hidden_steps"


def motor_command(root: Path, python: str) -> list[str]:
    """Give the command that plays the motors.

    Returns
    -------
    command : `list` [`str`]
        The program and its arguments.
    """
    command = [python, "-m", "simulator.motor_controller", "--link", str(motor_port(root))]
    return [*command, "--hidden-steps", str(hidden_steps_file(root))]


def prepare(root: Path, program: Path, environ: Mapping[str, str] | None = None) -> str | None:
    """Write the program that starts the driver.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's root folder.
    program : `pathlib.Path`
        The file to write. Its folder is on the INDI server's PATH.
    environ : `~collections.abc.Mapping`, optional
        The environment. Default: the process environment.

    Returns
    -------
    reason : `str` or `None`
        `None` when the driver can run, otherwise why not, in a few words.
    """
    program.unlink(missing_ok=True)
    environ = os.environ if environ is None else environ
    files = next((base / KSTARS_FILES for base in FLATPAK_FOLDERS if (base / KSTARS_FILES).is_dir()), None)
    if files is None:
        return "the Flatpak KStars is not installed"
    files = files.resolve()
    driver = files / "bin" / REAL_MOUNT_DRIVER
    if not driver.is_file():
        return "the Flatpak KStars does not have it"
    libraries = root / "mount_driver"
    shutil.rmtree(libraries, ignore_errors=True)
    libraries.mkdir(parents=True)
    places = [
        found for base in FLATPAK_FOLDERS for found in base.glob(f"{BASE_LIBRARIES}/{BORROWED_LIBRARY}")
    ]
    borrowed = places[0] if places else None
    if borrowed is not None:
        (libraries / BORROWED_LIBRARY).symlink_to(borrowed)
    path = f"{files / 'lib'}{os.pathsep}{libraries}"
    listed = subprocess.run(
        ["ldd", str(driver)],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
        env={**environ, "LD_LIBRARY_PATH": path},
    )
    missing = sorted({line.split()[0] for line in listed.stdout.splitlines() if "not found" in line})
    if listed.returncode != 0 or missing:
        return f"it needs {', '.join(missing) or 'libraries that this computer does not have'}"
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_text(
        "#!/bin/sh\n"
        "# Written by simulator/mount_driver.py: the real mount's driver, from the Flatpak KStars.\n"
        f"export INDIPREFIX={shlex.quote(str(files))} LD_LIBRARY_PATH={shlex.quote(path)}\n"
        f"exec {shlex.quote(str(driver))}\n",
        encoding="utf-8",
    )
    program.chmod(0o755)
    return None


def tell_cameras(folder: Path, mount: str, cameras: tuple[str, ...]) -> None:
    """Name the mount in the saved settings of the camera simulators.

    A mount that changes the side of the pier turns the picture upside down.
    The camera simulators draw that, but they ask for the side only of the
    mount they know when they start (INDI 2.2.6, ``indiccd.cpp``). One that is
    named later moves the picture and never turns it. So this comes before
    the INDI server.

    Parameters
    ----------
    folder : `pathlib.Path`
        Where the drivers save their settings.
    mount : `str`
        The device name of the mount.
    cameras : `tuple` [`str`, ...]
        The device names of the cameras.
    """
    for camera in cameras:
        path = folder / f"{camera}_config.xml"
        try:
            settings = ElementTree.parse(path).getroot()
        except OSError, ElementTree.ParseError:
            settings = ElementTree.Element("INDIDriver")
        devices = settings.find("newTextVector[@name='ACTIVE_DEVICES']")
        if devices is None:
            devices = ElementTree.SubElement(settings, "newTextVector", device=camera, name="ACTIVE_DEVICES")
        telescope = devices.find("oneText[@name='ACTIVE_TELESCOPE']")
        if telescope is None:
            telescope = ElementTree.SubElement(devices, "oneText", name="ACTIVE_TELESCOPE")
        telescope.text = mount
        ElementTree.ElementTree(settings).write(path, encoding="unicode")


def connection_settings(root: Path) -> list[str]:
    """List what the driver needs before it connects.

    Returns
    -------
    settings : `list` [`str`]
        ``device.property.element=value`` texts for ``indi_setprop``.
    """
    return [
        f"{REAL_MOUNT}.CONNECTION_MODE.CONNECTION_SERIAL=On",
        f"{REAL_MOUNT}.DEVICE_AUTO_SEARCH.INDI_DISABLED=On",
        f"{REAL_MOUNT}.DEVICE_BAUD_RATE.115200=On",
        f"{REAL_MOUNT}.DEVICE_PORT.PORT={motor_port(root)}",
    ]
