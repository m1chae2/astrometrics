"""Purpose: Make and read the data of the validation notebook.

Description: One program draws the made-up frames, runs the pipelines on them
in a sandbox that can write only the run's folder, and writes what the
notebook shows. This module starts it and reads its files. The notebook never
runs a pipeline in the reader's own library.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from astropy.table import Table

# The run's folder, under the home folder. A run takes about fifteen minutes
# and needs Siril, its Gaia catalog and the sample frames.
FOLDER = Path(
    os.environ.get(
        "PIPELINE_VALIDATION_FOLDER", Path.home() / ".cache" / "astrometrics" / "pipeline_validation"
    )
)
_REPOSITORY = Path(__file__).resolve().parents[4]


def make_data(folder: Path = FOLDER) -> Path:
    """Make every file the notebook reads, from a fresh run.

    The folder of an earlier run of this notebook is removed first. A folder
    that was not made by a run is left alone. With the environment variable
    ``PIPELINE_VALIDATION_REUSE`` set, the last run's files are used again.

    Parameters
    ----------
    folder : `pathlib.Path`, optional
        The run's folder.

    Returns
    -------
    data : `pathlib.Path`
        The folder that holds the files.

    Raises
    ------
    RuntimeError
        If the program failed.
    """
    data = folder / "run" / "notebook"
    commands = [["astrometricslib.test.synthetic.equations", str(data / "equations.ecsv")]]
    # Set PIPELINE_VALIDATION_REUSE to redraw from the last run's files.
    if not (os.environ.get("PIPELINE_VALIDATION_REUSE") and (data / "story.npz").is_file()):
        if (folder / "run" / ".gold-field").is_file():
            shutil.rmtree(folder)
        commands.insert(0, ["astrometricslib.test.synthetic.validation_data", str(folder)])
    for command in commands:
        done = subprocess.run(
            [sys.executable, "-m", *command], cwd=_REPOSITORY, capture_output=True, text=True, check=False
        )
        if done.returncode:
            raise RuntimeError(done.stderr[-4000:])
    return data


def table(data: Path, name: str) -> Table:
    """Read one table of the run.

    Parameters
    ----------
    data : `pathlib.Path`
        The folder of `make_data`.
    name : `str`
        The file's name without its ending.

    Returns
    -------
    table : `astropy.table.Table`
        The table.
    """
    return Table.read(data / f"{name}.ecsv", format="ascii.ecsv")


def arrays(data: Path, name: str) -> dict:
    """Read one set of arrays of the run.

    Parameters
    ----------
    data : `pathlib.Path`
        The folder of `make_data`.
    name : `str`
        The file's name without its ending.

    Returns
    -------
    arrays : `dict`
        The arrays by name.
    """
    with np.load(data / f"{name}.npz") as stored:
        return {key: stored[key] for key in stored.files}


def results(data: Path) -> dict:
    """Read what the pipelines saved in the full run.

    Parameters
    ----------
    data : `pathlib.Path`
        The folder of `make_data`.

    Returns
    -------
    results : `dict`
        The saved stars, the steps' outcomes and the stack's noise.
    """
    text = (data.parent / "results_00.json").read_text(encoding="utf-8")
    return json.loads(text)


def lines(data: Path) -> Table:
    """Read each tested line, put in and measured, from the full run.

    Parameters
    ----------
    data : `pathlib.Path`
        The folder of `make_data`.

    Returns
    -------
    lines : `astropy.table.Table`
        One row per tested star and line.
    """
    return Table.read(data.parent / "lines_00.ecsv", format="ascii.ecsv")


def error_bars() -> Table | None:
    """Read the stored comparison of error bars with the scatter of runs.

    Returns
    -------
    error_bars : `astropy.table.Table` or `None`
        One row per judged star.
    """
    return _stored("gold_field_errorbars.ecsv")


def _stored(name: str) -> Table | None:
    """Read a study table stored beside the truth table, if it is there.

    Returns
    -------
    table : `astropy.table.Table` or `None`
        The table.
    """
    package = Path(importlib.util.find_spec("astrometricslib").origin).parent
    path = package / "test" / "synthetic" / name
    return Table.read(path, format="ascii.ecsv") if path.is_file() else None


def noise_study() -> Table | None:
    """Read the stored comparison of noiseless and noisy runs, if it is there.

    Returns
    -------
    noise : `astropy.table.Table` or `None`
        One row per judged star.
    """
    return _stored("gold_field_noise.ecsv")


def repeats() -> Table | None:
    """Read the stored table of the repeated runs, if it is there.

    Returns
    -------
    repeats : `astropy.table.Table` or `None`
        The lines of every run, with the seeds, code and tools in its header.
    """
    return _stored("gold_field_repeats.ecsv")
