"""Purpose: Count the stars Siril finds in single frames.

Description: Siril lines the frames of a stack up by their stars. A frame in
which it finds too few cannot be lined up. `count_stars` runs the same star
search on single frames, so a test frame can be judged before a night's
frames are taken.
"""

import os
import re
import tempfile
from collections.abc import Sequence

from astrometricslib._internal.drivers.file_staging import stage_file
from astrometricslib._internal.drivers.siril.core.script_run import (
    SirilScriptTimeout,
    last_siril_output,
    run_siril_script,
)
from astrometricslib._internal.drivers.siril.stacking.script_builders import (
    SPECTRAL_STAR_DETECTION_COMMANDS,
)
from astrometricslib.foundation.errors import ProcessingError
from astrometricslib.foundation.paths import scratch_directory

__all__ = ["count_stars"]

_STAR_COUNT_PATTERN = re.compile(r"Found (\d+) \w+ profile stars")


def count_stars(paths: Sequence[str], siril_executable: str) -> list[int]:
    """Count the stars in spectral frames, as registration would find them.

    Parameters
    ----------
    paths : `Sequence` [`str`]
        The frames' FITS files. They are only read.
    siril_executable : `str`
        The command that starts Siril.

    Returns
    -------
    counts : `list` [`int`]
        The number of stars in each frame.

    Raises
    ------
    ProcessingError
        If Siril cannot be started, takes too long, or does not answer for
        every frame.
    """
    with tempfile.TemporaryDirectory(prefix="star_count_", dir=scratch_directory()) as folder:
        commands = ["requires 1.4.0", SPECTRAL_STAR_DETECTION_COMMANDS["standard"]]
        for number, path in enumerate(paths):
            stage_file(os.path.abspath(path), os.path.join(folder, f"frame_{number}.fits"))
            commands += [f'load "frame_{number}.fits"', "findstar"]
        try:
            run_siril_script(
                folder, [*commands, "close"], siril_executable, offline=True, script_name="star_count"
            )
        except (OSError, SirilScriptTimeout) as error:
            raise ProcessingError(f"Siril could not count the stars: {error}") from error
        counts = [int(count) for count in _STAR_COUNT_PATTERN.findall(last_siril_output(include_errors=True))]
    if len(counts) != len(paths):
        raise ProcessingError("Siril could not count the stars in every frame.")
    return counts
