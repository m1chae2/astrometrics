"""Purpose: Keep the simulated evening away from the user's own files.

Description: The evening writes a library, databases, logs and settings, and
all of them must lie in the test's folder:

- ``HOME`` and the XDG folders must point away from the account's home before
  Python starts, so that no import reads the user's settings. The live test
  refuses to run otherwise (`unsealed`).
- The programs the test starts get folders of their own inside the test
  folder.
- Before its first write through the app, the test asks the running app where
  it writes and reads which of its files are open (`require_own_folders`).
- The Flatpak programs, KStars and Siril, get none of this computer's files.

A read-only mount around the whole run would not work: Flatpak cannot start
inside one (Ubuntu refuses a user namespace inside another).
"""

import os
import pwd
import re
from pathlib import Path

from backend.public_interface import AstrometricsApp

ACCOUNT_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
"""The account's home folder, whatever ``HOME`` says. Only read."""

FLATPAK_FOLDERS = (ACCOUNT_HOME / ".local" / "share" / "flatpak", Path("/var/lib/flatpak"))
"""Where Flatpak programs are installed: for this account, or for all."""

XDG_DEFAULTS = {
    "XDG_CONFIG_HOME": ".config",
    "XDG_DATA_HOME": ".local/share",
    "XDG_STATE_HOME": ".local/state",
    "XDG_CACHE_HOME": ".cache",
}
"""Each variable's folder below the home folder when it is not set."""

WRITTEN_FILES = re.compile(r"\.(db|db-wal|db-shm|log|json)$")
"""The kinds of file the app writes its databases, logs and lists to."""


def unsealed() -> list[str]:
    """Say which folders of this process are still the account's own.

    Returns
    -------
    names : `list` [`str`]
        The variables to change; empty when the process is sealed.
    """
    names = ["HOME"] if Path.home().resolve() == ACCOUNT_HOME.resolve() else []
    for name, default in XDG_DEFAULTS.items():
        folder = Path(os.environ.get(name) or Path.home() / default)
        if folder.resolve() == (ACCOUNT_HOME / default).resolve():
            names.append(name)
    return names


def require_own_folders(app: AstrometricsApp, process_id: int, folder: Path) -> None:
    """Stop unless the running app writes only inside the test's folder.

    The libraries are those the app's settings name; its database, calibration
    list and logs lie where its settings and variables put them. Any database,
    log or list it has open is checked too.

    Parameters
    ----------
    app : `AstrometricsApp`
        The running app, asked for its settings.
    process_id : `int`
        Its process, whose variables and open files are read.
    folder : `pathlib.Path`
        The test's folder.
    """
    settings = app.call("system:get_config")
    process = Path("/proc") / str(process_id)
    variables = dict(
        item.split("=", 1) for item in (process / "environ").read_text().split("\0") if "=" in item
    )
    library = settings["Image Library"]
    found = {
        "library": library["path"],
        "frames": library["frames_path"],
        "stacks": library["stacks_path"],
        "planning library": settings["Wayfinding Library"]["path"],
        "database": str(Path(library["path"]) / "astrometrics.db"),
        "calibration list": str(Path(library["path"]) / "calibration_frames.json"),
        "logs": str(Path(variables["XDG_STATE_HOME"]) / "astrometrics" / "logs"),
        "settings file": variables["ASTROMETRICS_CONFIG_PATH"],
        "HOME": variables["HOME"],
        **{name: variables[name] for name in XDG_DEFAULTS},
    }
    opened = []
    for link in (process / "fd").iterdir():
        try:
            target = os.readlink(link)
        except OSError:
            continue
        if target.startswith("/") and WRITTEN_FILES.search(target):
            opened.append(target)
    found.update({f"open file {number}": path for number, path in enumerate(sorted(set(opened)))})
    own = folder.resolve()
    outside = {name: path for name, path in found.items() if not Path(path).resolve().is_relative_to(own)}
    assert not outside, f"The app writes outside the test's folder: {outside}"
    print(f"The app's {len(found)} folders and open files are all inside the test's folder.", flush=True)
