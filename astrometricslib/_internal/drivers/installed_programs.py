r"""Purpose: Find the image programs the user already has.

Description: The pipeline starts two outside programs, Siril and GraXpert, and
Siril itself starts a third, StarNet. On Windows people install Siril like any
other program, and tell Siril where GraXpert and StarNet are. So the app
looks for Siril, and takes the other two from Siril's own settings.

Siril's installer records its folder in the Windows registry, in the list of
installed programs that Settings shows. That entry is used first, then the
search path. Siril older than 1.4 is not used, because the pipeline's
commands need 1.4.

A program that the settings name and that exists is kept. Only a copy that
the app downloaded itself (`program_setup`) gives way to the user's own.
On Linux nothing is searched: the package manager puts Siril on the search
path, where the default setting finds it.
"""

import logging
import os
import re
import shutil
import sys
from collections.abc import Iterator
from dataclasses import dataclass

from astrometricslib._internal.drivers.program_setup import (
    GRAXPERT_RELEASE,
    SIRIL_RELEASE,
    ProgramRelease,
    program_exists,
    set_up_by_this_script,
)
from astrometricslib._internal.drivers.siril.core.settings import read_tool_path
from astrometricslib.foundation.config import PROGRAM_OFF, AppConfiguration
from astrometricslib.foundation.system import on_windows

__all__ = ["OutsideProgram", "read_outside_programs", "use_installed_programs"]

logger = logging.getLogger(__name__)

OLDEST_SIRIL = (1, 4)
"""The oldest Siril whose commands the pipeline can use."""

_UNINSTALL_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
_SIRIL_PROGRAM = os.path.join("bin", "siril-cli.exe")


@dataclass(frozen=True)
class OutsideProgram:
    """One outside program and where it is.

    Attributes
    ----------
    name : `str`
        The program's name.
    path : `str`
        The setting that names it, or an empty string when there is none.
    is_found : `bool`
        Whether that program exists.
    purpose : `str`
        What the app needs it for.
    download_url : `str`
        The project's own download page.
    """

    name: str
    path: str
    is_found: bool
    purpose: str
    download_url: str


def _registered_programs() -> Iterator[tuple[str, str, str]]:
    """List the programs that Windows has recorded as installed.

    Yields
    ------
    name, version, folder : `str`
        As the program's installer wrote them. An entry without a folder is
        left out.
    """
    if sys.platform != "win32":
        return
    import winreg

    places = (
        (winreg.HKEY_CURRENT_USER, 0),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
    )
    for hive, view in places:
        try:
            programs = winreg.OpenKey(hive, _UNINSTALL_KEY, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with programs:
            for index in range(winreg.QueryInfoKey(programs)[0]):
                try:
                    with winreg.OpenKey(programs, winreg.EnumKey(programs, index)) as program:
                        name, version, folder = (
                            str(winreg.QueryValueEx(program, value)[0])
                            for value in ("DisplayName", "DisplayVersion", "InstallLocation")
                        )
                except OSError:
                    continue
                if folder:
                    yield name, version, folder


def _version_numbers(version: str) -> tuple[int, ...]:
    """Read the numbers of a version text.

    Returns
    -------
    numbers : `tuple` [`int`, ...]
        ``"1.4.6"`` gives ``(1, 4, 6)``.
    """
    return tuple(int(number) for number in re.findall(r"\d+", version))


def _find_siril() -> str | None:
    """Look for the Siril the user installed.

    Returns
    -------
    program : `str` or `None`
        The path of ``siril-cli.exe``, of the newest version when there are
        several.
    """
    found = []
    for name, version, folder in _registered_programs():
        program = os.path.join(folder, _SIRIL_PROGRAM)
        numbers = _version_numbers(version)
        if re.match(r"siril\b", name, re.IGNORECASE) and numbers >= OLDEST_SIRIL and os.path.isfile(program):
            found.append((numbers, program))
    return max(found)[1] if found else shutil.which("siril-cli")


def _is_the_users(setting: str, release: ProgramRelease) -> bool:
    """Say whether a setting names a program that the user chose.

    Returns
    -------
    is_the_users : `bool`
        `False` for a missing program and for the app's own download.
    """
    return program_exists(setting) and not set_up_by_this_script(setting, release)


def use_installed_programs(config: AppConfiguration) -> list[str]:
    """Point the settings at the user's own Siril and GraXpert.

    The GraXpert setting ``off`` turns the gradient removal off and is kept.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings. They are saved when something changed.

    Returns
    -------
    changed : `list` [`str`]
        The names of the programs whose setting changed. Always empty on
        Linux.
    """
    if not on_windows():
        return []
    siril = config.get_siril_executable() or ""
    graxpert = str(config.get_value(GRAXPERT_RELEASE.section, GRAXPERT_RELEASE.key, fallback="") or "")
    changes: list[tuple[ProgramRelease, str]] = []
    if not _is_the_users(siril, SIRIL_RELEASE):
        found = _find_siril()
        if found and os.path.normcase(found) != os.path.normcase(siril):
            changes.append((SIRIL_RELEASE, found))
    if graxpert.strip().lower() != PROGRAM_OFF and not _is_the_users(graxpert, GRAXPERT_RELEASE):
        found = read_tool_path(changes[0][1] if changes else siril, "graxpert_path")
        if found and program_exists(found):
            changes.append((GRAXPERT_RELEASE, found))
    if not changes:
        return []
    try:
        with config.write_lock():
            for release, program in changes:
                if release.section not in config.app_config:
                    config.app_config.add_section(release.section)
                config.app_config.set(release.section, release.key, program)
                logger.info("Using the %s on this computer: %s", release.name, program)
            config.save_configuration()
    except OSError as error:
        # The programs are used all the same, and looked for at the next start.
        logger.warning("The settings file could not be written: %s", error)
    return [release.name for release, _program in changes]


def read_outside_programs(config: AppConfiguration) -> list[OutsideProgram]:
    """Report each outside program and whether it is there.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    programs : `list` [`OutsideProgram`]
        Siril, GraXpert and StarNet, in that order.
    """
    siril = config.get_siril_executable() or ""
    graxpert = config.get_graxpert_executable() or ""
    starnet = read_tool_path(siril, "starnet_exe") or ""
    return [
        OutsideProgram(
            "Siril", siril, program_exists(siril), "Stacks the frames", "https://siril.org/download/"
        ),
        OutsideProgram(
            "GraXpert", graxpert, program_exists(graxpert), "Evens out the sky", "https://graxpert.com/"
        ),
        OutsideProgram(
            "StarNet",
            starnet,
            os.path.isfile(starnet),
            "Separates the stars from the rest",
            "https://www.starnetastro.com/",
        ),
    ]
