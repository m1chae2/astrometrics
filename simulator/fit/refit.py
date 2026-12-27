"""Purpose: Decide whether a start fits anew, and fit for the next start.

Description: Reading the recorded nights is the longest part of a simulator
start. So a start uses the results file of an earlier one when it can
(`plan_fit`). When only the recorded data or the code changed, it still starts
with the last results, and the launcher fits again in the background, on a
second copy of the databases that the session never writes
(`copy_for_next_fit`), so that the next start has the new values. A start
waits for the fit only without usable results, or when the equipment settings
changed.
"""

import enum
import os
import shutil
from pathlib import Path

from simulator.fit.results import RESULTS_FILE_NAME, stamp_equipment, stored_results
from simulator.fit.saved import SAVED_FILE_NAME

__all__ = ["NEXT_FIT_FOLDER", "FitPlan", "copy_for_next_fit", "keep_next_fit", "plan_fit"]

#: The folder, inside the simulator's folder, that the background fit works in.
NEXT_FIT_FOLDER = "next_fit"
#: The name of its settings file.
NEXT_CONFIG_NAME = "astrometrics.config.toml"


class FitPlan(enum.Enum):
    """What a start does about the fit."""

    #: Use the stored results: nothing they were made from changed.
    REUSE = "reuse"
    #: Use the stored results now, and fit again in the background.
    REUSE_AND_REFIT = "reuse and refit"
    #: Fit before starting.
    FIT = "fit"


def plan_fit(root: Path, source_key: str, equipment_key: str) -> FitPlan:
    """Choose what a start does, from the stored results' keys.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's folder.
    source_key, equipment_key : `str`
        What the recorded data, code and equipment look like now
        (`simulator.fit.saved`).

    Returns
    -------
    plan : `FitPlan`
        `FitPlan.FIT` without usable results or with other equipment.
    """
    stored = stored_results(root / RESULTS_FILE_NAME)
    if stored is None or stored["equipment_key"] != equipment_key:
        return FitPlan.FIT
    return FitPlan.REUSE if stored["source_key"] == source_key else FitPlan.REUSE_AND_REFIT


def copy_for_next_fit(root: Path, config_path: Path) -> Path:
    """Copy the world's databases and settings for the background fit.

    Call it before anything writes to the world's copies.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's folder.
    config_path : `pathlib.Path`
        The world's settings file.

    Returns
    -------
    config : `pathlib.Path`
        The settings file that names the second copy.
    """
    folder = root / NEXT_FIT_FOLDER
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for name in ("library", "wayfinding"):
        (folder / name).mkdir()
        # Only the top levels: below them are the mounted frames.
        for pattern in ("*.db*", "*.json", "catalogs/*.db*"):
            for path in (root / name).glob(pattern):
                (folder / path.relative_to(root)).parent.mkdir(exist_ok=True)
                shutil.copyfile(path, folder / path.relative_to(root))
    text = config_path.read_text(encoding="utf-8")
    for name in ("library", "wayfinding"):
        text = text.replace(f'"{root / name}', f'"{folder / name}')
    config = folder / NEXT_CONFIG_NAME
    config.write_text(text, encoding="utf-8")
    return config


def keep_next_fit(root: Path, equipment_key: str) -> bool:
    """Put the background fit's files in place of the old ones.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's folder.
    equipment_key : `str`
        The equipment the fit was made with.

    Returns
    -------
    kept : `bool`
        `False` when the background fit wrote no usable results; the old
        ones then stay.
    """
    folder = root / NEXT_FIT_FOLDER
    stamp_equipment(folder / RESULTS_FILE_NAME, equipment_key)
    if stored_results(folder / RESULTS_FILE_NAME) is None:
        return False
    if (folder / SAVED_FILE_NAME).is_file():
        os.replace(folder / SAVED_FILE_NAME, root / SAVED_FILE_NAME)
    os.replace(folder / RESULTS_FILE_NAME, root / RESULTS_FILE_NAME)
    return True
