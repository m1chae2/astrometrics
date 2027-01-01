"""Purpose: Start a gold field run in a sandbox that can only write one folder.

Description: A gold field run is the real program, which moves frames into its
library and writes stacks beside it. It must never reach a real library. A run
once did, because the settings were changed after the program had already read
the user's. So the run is now protected twice, and neither protection relies on
the other:

1. **A sandbox** that does not depend on our code. The run is a fresh process
   in which only the run's own folder can be written, the user's folders are
   not reachable for writing, and there is no network. With Siril from Flathub
   the whole run happens inside Siril's Flatpak sandbox, where the user's
   library is not even visible. With Siril installed as a program
   (``siril-cli``) it happens inside bubblewrap, with the whole file system
   read-only. With neither, no run starts.
2. **A check inside the run** (`gold_child.require_inside`): every folder the
   program resolves must lie inside the run folder, or it stops before it
   creates anything.

The settings file and the environment are prepared here, before the new
process starts, so nothing the program reads at import time is the user's.
This module only writes inside the run folder.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

import tomlkit

from astrometricslib.test.synthetic.gold_field import GOLD
from astrometricslib.test.synthetic.stellar_models import SETTINGS_TEMPLATE

__all__ = [
    "RUN_FOLDER_VARIABLE",
    "gaia_catalog_file",
    "prepare_run_folder",
    "run_in_sandbox",
    "sandbox_command",
    "sandbox_kind",
]

# The variable that tells the run which folder is its own.
RUN_FOLDER_VARIABLE = "GOLD_RUN_FOLDER"
_SIRIL_FLATPAK = "org.siril.Siril"
_GAIA_CATALOG_NAME = "siril_cat_healpix8_astro.dat"
# Where Siril's Gaia catalog may be installed, under the home folder.
_CATALOG_FOLDERS = (
    ".local/share/astrometrics/siril",
    ".local/share/siril",
    ".var/app/org.siril.Siril/data/siril",
)
# The project folder, which the run reads its code from.
_PROJECT = Path(__file__).resolve().parents[3]
_MARKER = ".gold-field"


def gaia_catalog_file() -> Path | None:
    """Find Siril's Gaia catalog in its usual places.

    Returns
    -------
    path : `pathlib.Path` or `None`
        The catalog file.
    """
    places = (Path.home() / folder / _GAIA_CATALOG_NAME for folder in _CATALOG_FOLDERS)
    return next((path.resolve() for path in places if path.is_file()), None)


def sandbox_kind() -> str | None:
    """Say which sandbox a run can use on this computer.

    Returns
    -------
    kind : `str` or `None`
        ``"bwrap"`` for an installed ``siril-cli``, ``"flatpak"`` for Siril
        from Flathub, or `None` when a protected run is not possible. Flatpak
        brings its own ``/usr``, so it needs a Python outside ``/usr`` (as
        ``uv`` installs it).
    """
    if shutil.which("siril-cli") and shutil.which("bwrap"):
        return "bwrap"
    installed = any(
        (folder / "app" / _SIRIL_FLATPAK).is_dir()
        for folder in (Path("/var/lib/flatpak"), Path.home() / ".local/share/flatpak")
    )
    own_python = not Path(sys.base_prefix).resolve().is_relative_to("/usr")
    return "flatpak" if shutil.which("flatpak") and installed and own_python else None


def prepare_run_folder(folder: Path, catalog: Path, workers: str = "auto") -> dict[str, str]:
    """Make the run folder, its settings file and its environment.

    Parameters
    ----------
    folder : `pathlib.Path`
        A folder under the home folder: new, empty, or one made here before.
    catalog : `pathlib.Path`
        Siril's Gaia catalog, which the run reads.
    workers : `str`, optional
        The processes one pipeline run may use; "auto" as in a new install.

    Returns
    -------
    environment : `dict` [`str`, `str`]
        The variables the run must start with. Every folder in them lies
        inside `folder`.

    Raises
    ------
    RuntimeError
        If the folder holds files that were not made here, or lies outside the
        home folder.
    """
    folder = Path(folder).resolve()
    if not folder.is_relative_to(Path.home().resolve()) or folder == Path.home().resolve():
        raise RuntimeError(f"Not starting: the run folder {folder} must be a folder under the home folder.")
    if folder.is_dir() and not (folder / _MARKER).is_file():
        if any(path.name != "tmp" for path in folder.iterdir()):
            raise RuntimeError(f"Not starting: {folder} holds files that were not made here.")
    home = folder / "home"
    library = folder / "library"
    settings_file = folder / "astrometrics.config.toml"
    siril_folder = home / ".local/share/astrometrics/siril"
    for path in (
        home / ".config",
        library / "frames",
        library / "stacks",
        folder / "wayfinding",
        siril_folder,
    ):
        path.mkdir(parents=True, exist_ok=True)
    (folder / "tmp").mkdir(exist_ok=True)
    (folder / _MARKER).touch()
    link = siril_folder / _GAIA_CATALOG_NAME
    if not link.is_symlink():
        link.symlink_to(catalog)

    document = tomlkit.parse(SETTINGS_TEMPLATE.read_text(encoding="utf-8"))
    document["Image Library"]["path"] = str(library)
    document["Image Library"]["frames_path"] = str(library / "frames")
    document["Image Library"]["stacks_path"] = str(library / "stacks")
    document["Wayfinding Library"] = {"path": str(folder / "wayfinding")}
    document["Processing.Siril"]["siril_executable"] = "siril-cli"
    document["Processing.Parallelism"]["workers_per_job"] = workers
    # The made-up site, so that the air's bending of the colors is corrected.
    site = document["Observatory.Location"]
    site["latitude"] = str(GOLD.site_latitude_deg)
    site["longitude"] = str(GOLD.site_longitude_deg)
    site["elevation"] = str(GOLD.site_elevation_m)
    site["pressure_hpa"] = str(GOLD.pressure_hpa)
    site["temperature_c"] = str(GOLD.temperature_c)
    site["relative_humidity_pct"] = str(GOLD.humidity_pct)
    settings_file.write_text(tomlkit.dumps(document), encoding="utf-8")

    return {
        RUN_FOLDER_VARIABLE: str(folder),
        "HOME": str(home),
        "TMPDIR": str(folder / "tmp"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_STATE_HOME": str(home / ".local/state"),
        "ASTROMETRICS_CONFIG_PATH": str(settings_file),
        "ASTROMETRICS_SCRIPTS_DIR": str(folder / "scripts"),
        "ASTROMETRICS_OFFLINE": "1",
        "ASTROMETRICS_TESTING": "1",
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": str(home / ".cache/matplotlib"),
        "PYTHONPATH": str(_PROJECT),
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def sandbox_command(
    kind: str, folder: Path, catalog: Path, environment: dict[str, str], arguments: Sequence[str]
) -> list[str]:
    """Give the command that runs Python inside the sandbox.

    Parameters
    ----------
    kind : `str`
        ``"bwrap"`` or ``"flatpak"`` (`sandbox_kind`).
    folder : `pathlib.Path`
        The run folder, the only one that can be written.
    catalog : `pathlib.Path`
        Siril's Gaia catalog, read only.
    environment : `dict` [`str`, `str`]
        The variables of `prepare_run_folder`.
    arguments : `~collections.abc.Sequence` [`str`]
        What Python is to run.

    Returns
    -------
    command : `list` [`str`]
        The command line.
    """
    folder = Path(folder).resolve()
    # The environment's folder, and the Python it was made from, which `uv`
    # reaches through a link in its own folder.
    readable = {
        _PROJECT,
        Path(sys.prefix).resolve(),
        Path(sys.base_prefix).resolve(),
        Path(sys.base_prefix).parent,
        Path(catalog),
    }
    python = str(Path(sys.prefix) / "bin" / "python")
    if kind == "bwrap":
        command = ["bwrap", "--ro-bind", "/", "/", "--dev-bind", "/dev", "/dev", "--proc", "/proc"]
        command += ["--tmpfs", tempfile.gettempdir(), "--bind", str(folder), str(folder), "--unshare-net"]
        command += ["--die-with-parent", "--chdir", str(folder), "--clearenv"]
        for name, value in {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **environment}.items():
            command += ["--setenv", name, value]
        return [*command, python, *arguments]
    command = [
        "flatpak",
        "run",
        "--no-documents-portal",
        "--sandbox",
        "--unshare=network",
        "--die-with-parent",
    ]
    command += [f"--filesystem={path}:ro" for path in sorted(readable)]
    command += [f"--filesystem={folder}", f"--cwd={folder}"]
    command += [f"--env={name}={value}" for name, value in environment.items()]
    return [*command, f"--command={python}", _SIRIL_FLATPAK, *arguments]


def run_in_sandbox(
    folder: Path, arguments: Sequence[str], timeout_s: float | None = None, workers: str = "auto"
) -> subprocess.CompletedProcess:
    """Prepare the run folder and run one action of the gold field in it.

    Parameters
    ----------
    folder : `pathlib.Path`
        The run folder.
    arguments : `~collections.abc.Sequence` [`str`]
        The action and its values, for `gold_child`.
    timeout_s : `float`, optional
        How long the run may take.
    workers : `str`, optional
        The processes one pipeline run may use.

    Returns
    -------
    completed : `subprocess.CompletedProcess`
        The finished process, with what it printed.

    Raises
    ------
    RuntimeError
        If this computer has no sandbox for a run, or no Gaia catalog.
    """
    kind, catalog = sandbox_kind(), gaia_catalog_file()
    if kind is None or catalog is None:
        raise RuntimeError(
            "A gold field run needs Siril (from Flathub, or siril-cli with bubblewrap) and Siril's Gaia "
            "catalog (build/linux/setup_siril_catalog.sh)."
        )
    environment = prepare_run_folder(folder, catalog, workers)
    action = ["-m", "astrometricslib.test.synthetic.gold_child", *arguments]
    command = sandbox_command(kind, Path(folder), catalog, environment, action)
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout_s, check=False)
