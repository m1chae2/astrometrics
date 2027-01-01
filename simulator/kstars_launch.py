"""Purpose: Start KStars with the simulated telescope.

Description: Ekos, the part of KStars that runs a night, is always open on the
real telescope computer. So the simulator opens the KStars of this computer
too (the Flatpak), on a hidden display, and ends it with itself.

* Its settings and its profile are written before it starts
  (`simulator.ekos_options`). The profile names the ports of this simulator.
  They are read back and compared first, so that KStars never reaches another
  telescope.
* It is on the user's desktop bus (D-Bus), where the app's SSH login looks for
  it, as at the telescope.
* **Scripts stay inside its sandbox.** In a Flatpak, KStars asks for a script
  to run outside the sandbox, which needs a special right. It knows that it is
  in a Flatpak from the variable ``FLATPAK_ID``. Without it, a script runs
  beside KStars, like at the telescope, and sees the same folders.
* A KStars that is open already is left alone, and none is started.

Ekos itself is not started: the app's Start does that, as at the telescope.
"""

import os
import shutil
import sqlite3
import subprocess
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import psutil

from simulator.mount_driver import FLATPAK_FOLDERS

__all__ = [
    "KSTARS_VARIABLE",
    "UNSET_VARIABLES",
    "is_on_bus",
    "kstars_command",
    "kstars_environment",
    "kstars_is_open",
    "make_first_files",
    "notification_list",
    "wait_until",
    "why_not",
]

#: ``off`` keeps KStars closed. The tests set it.
KSTARS_VARIABLE = "ASTROMETRICS_SIMULATOR_KSTARS"
#: Its name as a Flatpak and on the bus.
APPLICATION = "org.kde.kstars"
#: Seconds until it answers on the bus. It takes about 3 on a quiet computer.
START_WAIT_SECONDS = 60.0
#: KStars takes the X display it is given, not the user's Wayland one.
UNSET_VARIABLES = ("WAYLAND_DISPLAY",)


def kstars_is_open() -> bool:
    """Say whether a KStars runs on this computer.

    Returns
    -------
    is_open : `bool`
        `True` when a program with that name runs.
    """
    return any(process.info["name"] == "kstars" for process in psutil.process_iter(["name"]))


def installation() -> Path | None:
    """Find the Flatpak installation that has KStars.

    Returns
    -------
    folder : `pathlib.Path` or `None`
        Such as ``~/.local/share/flatpak``.
    """
    return next((base for base in FLATPAK_FOLDERS if (base / "app" / APPLICATION).is_dir()), None)


def notification_list() -> Path | None:
    """Find KStars's own list of its desktop notifications.

    Returns
    -------
    path : `pathlib.Path` or `None`
        The file in the installation.
    """
    place = installation()
    if place is None:
        return None
    return place / "app" / APPLICATION / "current/active/files/share/knotifications6/kstars.notifyrc"


def why_not(environ: Mapping[str, str] | None = None) -> str | None:
    """Say why KStars cannot be started here.

    Parameters
    ----------
    environ : `~collections.abc.Mapping`, optional
        The environment. Default: the process environment.

    Returns
    -------
    reason : `str` or `None`
        In a few words, or `None` when it can be started.
    """
    environ = os.environ if environ is None else environ
    if environ.get(KSTARS_VARIABLE, "").strip().lower() == "off":
        return f"{KSTARS_VARIABLE} is off"
    missing = [name for name in ("flatpak", "xvfb-run", "busctl") if not shutil.which(name)]
    if missing:
        return f"{', '.join(missing)} is not installed"
    if installation() is None:
        return "the Flatpak KStars is not installed"
    if kstars_is_open():
        return "a KStars is open already, and it is left alone"
    return None


def kstars_command(root: Path) -> list[str]:
    """Give the command that runs KStars on a hidden display.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's root folder. KStars may use it, wherever it is, and
        none of this computer's other files.

    Returns
    -------
    command : `list` [`str`]
        The command.
    """
    return [
        "xvfb-run",
        "-a",
        "-s",
        "-screen 0 1600x1000x24 -nolisten tcp",
        "flatpak",
        "run",
        "--die-with-parent",
        "--no-documents-portal",
        "--nosocket=wayland",
        "--socket=x11",
        "--env=QT_QPA_PLATFORM=xcb",
        # A proxy that is not there: KStars reaches this computer only.
        "--env=http_proxy=http://127.0.0.1:9",
        "--env=https_proxy=http://127.0.0.1:9",
        "--env=no_proxy=localhost,127.0.0.1",
        "--nofilesystem=host",
        f"--filesystem={root}",
        "--command=sh",
        APPLICATION,
        "-c",
        # Flatpak sets the variable itself, so it can only be dropped inside.
        "unset FLATPAK_ID; exec kstars",
    ]


def kstars_environment(home: Path, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Give the variables that KStars needs besides the usual ones.

    Parameters
    ----------
    home : `pathlib.Path`
        The home folder whose KStars settings are used.
    environ : `~collections.abc.Mapping`, optional
        The environment. Default: the process environment.

    Returns
    -------
    variables : `dict` [`str`, `str`]
        The home folder, the installation, and the desktop bus.
    """
    environ = os.environ if environ is None else environ
    variables = {
        "HOME": str(home),
        "DBUS_SESSION_BUS_ADDRESS": environ.get("DBUS_SESSION_BUS_ADDRESS")
        or f"unix:path=/run/user/{os.getuid()}/bus",
    }
    place = installation()
    if place is not None and place == FLATPAK_FOLDERS[0]:
        # Another home folder would hide it.
        variables["FLATPAK_USER_DIR"] = str(place)
    return variables


def is_on_bus(environment: Mapping[str, str]) -> bool:
    """Say whether KStars answers on the desktop bus.

    Parameters
    ----------
    environment : `~collections.abc.Mapping`
        From `kstars_environment`.

    Returns
    -------
    answers : `bool`
        `True` once its telescope part has a place there.
    """

    def ask(*words: str) -> str:
        """Run ``busctl`` on that bus.

        Returns
        -------
        output : `str`
            Its answer; empty when it failed.
        """
        reply = subprocess.run(
            ["busctl", "--user", *words],
            env={**os.environ, **environment},
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
        return reply.stdout if reply.returncode == 0 else ""

    # Asked for something, the bus itself opens a KStars that is closed, with
    # a window. So the first question goes to the bus.
    bus = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")
    if ask("call", *bus, "NameHasOwner", "s", APPLICATION).split() != ["b", "true"]:
        return False
    return "org.kde.kstars.INDI" in ask("introspect", APPLICATION, "/KStars/INDI")


def wait_until(condition: Callable[[], bool], is_running: Callable[[], bool], seconds: float) -> bool:
    """Wait until a condition holds, while KStars runs.

    Returns
    -------
    held : `bool`
        `False` when KStars ended or the time ran out.
    """
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and is_running():
        if condition():
            return True
        time.sleep(0.5)
    return False


def has_tables(database: Path) -> bool:
    """Say whether KStars has made its database.

    Returns
    -------
    is_made : `bool`
        `True` when the last of its tables that the simulator writes is
        there.
    """
    if not database.is_file():
        return False
    try:
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
            found = connection.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE name IN "
                "('profile', 'driver', 'telescope', 'filter', 'opticaltrains', 'opticaltrainsettings', "
                "'profilesettings')"
            ).fetchone()
        connection.close()
    except sqlite3.Error:
        return False
    return found[0] == 7


def make_first_files(launch: Callable[[], subprocess.Popen], end: Callable[[], None], database: Path) -> bool:
    """Let a KStars that was never open make its database, then close it.

    It has no profile yet, so it reaches no telescope.

    Parameters
    ----------
    launch, end : `~collections.abc.Callable`
        Start and end KStars.
    database : `pathlib.Path`
        The file it makes.

    Returns
    -------
    is_made : `bool`
        Whether the file is there.
    """
    if has_tables(database):
        return True
    process = launch()
    try:
        return wait_until(lambda: has_tables(database), lambda: process.poll() is None, START_WAIT_SECONDS)
    finally:
        end()
