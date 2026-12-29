"""Purpose: Stack growing parts of a set of frames with Siril.

Description: `PartialStacks` shows how a stack improves as frames are added.
The frames are calibrated and lined up once (`PartialStacks.align`), which is
the slow part. Then the first few, twice as many, and so on up to all of them
are stacked from the frames already lined up (`PartialStacks.stack`). Every
part therefore shares one pixel grid and one set of calibration masters.

The commands are those of a library stack (`script_builders`) with equal
weights. A flat set that is too noisy is not blurred here, as a library stack
would do.

Everything happens in a work folder that the caller makes and removes. The
library's frames are only linked into it (`file_staging`).
"""

import os
from collections.abc import Sequence
from dataclasses import dataclass

from astrometricslib._internal.drivers.file_staging import stage_file
from astrometricslib._internal.drivers.siril.core.output_parsing import (
    parse_registration_totals,
    parse_stacked_image_count,
)
from astrometricslib._internal.drivers.siril.core.script_run import (
    SirilScriptTimeout,
    last_siril_output,
    run_siril_script,
)
from astrometricslib._internal.drivers.siril.stacking.script_builders import (
    IMAGING_REGISTRATION_INTERPOLATION_OPTIONS,
    SIRIL_SCRIPT_PREAMBLE,
    StagedFrameCounts,
    build_master_calibration_commands,
    light_calibration_flags,
    stack_normalization_option,
)
from astrometricslib.foundation.errors import ProcessingError

__all__ = ["PartialStacks", "PartialStacksInput"]

# The longest the work may take: a fixed part for the masters and one part for
# each frame. Lining up and stacking 94 frames of 9 million pixels took 0.6 s a
# frame, and the masters 9 s, so this leaves room for a slow disk and for much
# larger frames and still stops a Siril that hangs.
_BASE_TIMEOUT_SECONDS = 300
_TIMEOUT_SECONDS_PER_FRAME = 10


@dataclass(frozen=True)
class PartialStacksInput:
    """The files one series of partial stacks is made from.

    Parameters
    ----------
    lights : `Sequence` [`str`]
        The light frames, in the order they are added.
    darks, biases, flats : `Sequence` [`str`]
        The calibration frames. Each may be empty.
    flat_biases : `Sequence` [`str`]
        The bias frames for the flats only, when the flats need others than
        the lights do.
    """

    lights: Sequence[str]
    darks: Sequence[str] = ()
    biases: Sequence[str] = ()
    flats: Sequence[str] = ()
    flat_biases: Sequence[str] = ()


class PartialStacks:
    """Line frames up once and stack parts of them.

    Parameters
    ----------
    folder : `str`
        An empty work folder that Siril can reach.
    files : `PartialStacksInput`
        The frames.
    siril_executable : `str`
        The command that starts Siril.
    """

    def __init__(self, folder: str, files: PartialStacksInput, siril_executable: str) -> None:
        self._folder = folder
        self._files = files
        self._siril_executable = siril_executable
        self._sequence = ""

    def align(self) -> int:
        """Calibrate the frames and line them up on one pixel grid.

        Returns
        -------
        aligned : `int`
            How many frames could be lined up. The others are left out and
            the order of the rest stays.

        Raises
        ------
        ProcessingError
            If Siril fails, takes too long or lines up no frame.
        """
        files = self._files
        os.makedirs(os.path.join(self._folder, "process"))
        for kind, name, paths in (
            ("lights", "light_source", files.lights),
            ("darks", "dark", files.darks),
            ("biases", "bias", files.biases),
            ("flats", "flat", files.flats),
            ("flat_biases", "flatbias", files.flat_biases),
        ):
            os.makedirs(os.path.join(self._folder, kind))
            for number, path in enumerate(paths, 1):
                stage_file(
                    os.path.abspath(path), os.path.join(self._folder, kind, f"{name}_{number:05d}.fits")
                )
        counts = StagedFrameCounts(
            biases=len(files.biases),
            darks=len(files.darks),
            flats=len(files.flats),
            lights=len(files.lights),
            flat_biases=len(files.flat_biases),
        )
        commands = build_master_calibration_commands(self._folder, counts, set(), False, None)
        commands += [
            f'cd "{os.path.join(self._folder, "lights")}"',
            "convert light_source -out=../process -fitseq",
            "cd ../process",
        ]
        sequence = "light_source"
        flags = [flag for flag in light_calibration_flags(counts.darks, counts.flats, counts.biases) if flag]
        if flags:
            commands.append(" ".join([f"calibrate {sequence}", *flags]))
            sequence = f"pp_{sequence}"
        commands += [
            "setfindstar -relax=on",
            f"register {sequence} -2pass",
            " ".join([f"seqapplyreg {sequence}", *IMAGING_REGISTRATION_INTERPOLATION_OPTIONS]),
        ]
        output = self._run(commands, "line up the frames")
        totals = [found for line in output.splitlines() if (found := parse_registration_totals(line))]
        if not totals or totals[-1][1] == 0:
            raise ProcessingError("Siril could not line up any of the frames.")
        self._sequence = f"r_{sequence}"
        return totals[-1][1]

    def stack(self, counts: Sequence[int], aligned: int) -> list[str]:
        """Stack the first frames of the lined-up set, once for each count.

        Parameters
        ----------
        counts : `Sequence` [`int`]
            How many frames each part holds.
        aligned : `int`
            How many frames `align` lined up.

        Returns
        -------
        paths : `list` [`str`]
            The stack of each part, in the order of ``counts``. All have the
            same pixel grid.

        Raises
        ------
        ProcessingError
            If Siril fails, takes too long or leaves frames out.
        """
        process = os.path.join(self._folder, "process")
        commands = [f'cd "{process}"']
        for count in counts:
            commands += [
                f"unselect {self._sequence} 1 {aligned}",
                f"select {self._sequence} 1 {count}",
                f"stack {self._sequence} rej 3 3 {stack_normalization_option(None)} "
                f"-filter-included -out=part_{count}",
            ]
        output = self._run(commands, "stack the frames")
        stacked = [
            found for line in output.splitlines() if (found := parse_stacked_image_count(line)) is not None
        ]
        # The masters are made in the first script, so these are the parts.
        if stacked != list(counts):
            raise ProcessingError(f"Siril stacked {stacked} frames instead of {list(counts)}.")
        return [os.path.join(process, f"part_{count}.fits") for count in counts]

    def _run(self, commands: list[str], task: str) -> str:
        """Run one Siril script and give what it printed.

        Parameters
        ----------
        commands : `list` [`str`]
            The commands after the preamble.
        task : `str`
            What the script does, for the error message.

        Returns
        -------
        output : `str`
            The text Siril printed.

        Raises
        ------
        ProcessingError
            If Siril cannot be started, fails or takes too long.
        """
        timeout = _BASE_TIMEOUT_SECONDS + _TIMEOUT_SECONDS_PER_FRAME * len(self._files.lights)
        try:
            succeeded = run_siril_script(
                self._folder,
                ["requires 1.4.0", *SIRIL_SCRIPT_PREAMBLE, *commands],
                self._siril_executable,
                timeout_seconds=timeout,
                offline=True,
                script_name="partial_stacks",
            )
        except SirilScriptTimeout as error:
            raise ProcessingError(f"Siril did not {task} within {timeout / 60:.0f} minutes.") from error
        except OSError as error:
            raise ProcessingError(f"Siril could not be started to {task}: {error}") from error
        output = last_siril_output(include_errors=True)
        if not succeeded:
            raise ProcessingError(f"Siril could not {task}. The end of its output: {output[-600:].strip()}")
        return output
