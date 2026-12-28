"""Purpose: Test `PartialStacks`, which stacks growing parts of a set.

Description: Siril is replaced by a function that keeps the commands and
gives back text as Siril prints it, so the tests check the commands, the
answers read from the text and the errors.
"""

from collections.abc import Callable
from pathlib import Path

import pytest

from astrometricslib._internal.drivers.siril.core.script_run import SirilScriptTimeout
from astrometricslib._internal.drivers.siril.stacking import partial_stacks
from astrometricslib._internal.drivers.siril.stacking.partial_stacks import PartialStacks, PartialStacksInput
from astrometricslib.foundation.errors import ProcessingError

MakeStacks = Callable[..., PartialStacks]
"""What the `make_stacks` fixture gives."""


class FakeSiril:
    """Stands in for `run_siril_script` and what it printed.

    Parameters
    ----------
    output : `str`
        The text to give back.
    succeeded : `bool`
        Whether the script worked.
    error : `Exception` or `None`
        An error to raise instead.
    """

    def __init__(self, output: str = "", succeeded: bool = True, error: Exception | None = None) -> None:
        self.output, self.succeeded, self.error = output, succeeded, error
        self.commands: list[str] = []
        self.timeout_seconds = 0.0

    def run(self, folder: str, commands: list[str], executable: str, **options: float) -> bool:
        """Keep the commands and answer.

        Returns
        -------
        succeeded : `bool`
            What the test asked for.
        """
        self.commands = commands
        self.timeout_seconds = options["timeout_seconds"]
        if self.error:
            raise self.error
        return self.succeeded


@pytest.fixture
def make_stacks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> MakeStacks:
    """Give a function that builds `PartialStacks` on a fake Siril.

    Returns
    -------
    make : `~collections.abc.Callable`
        Takes the fake and the calibration kinds to include.
    """

    def make(siril: FakeSiril, *kinds: str) -> PartialStacks:
        """Build the stacks of three lights.

        Returns
        -------
        stacks : `PartialStacks`
            Ready to use.
        """
        monkeypatch.setattr(partial_stacks, "run_siril_script", siril.run)
        monkeypatch.setattr(partial_stacks, "last_siril_output", lambda include_errors: siril.output)
        paths = {}
        for kind in ("lights", *kinds):
            paths[kind] = [str(tmp_path / f"{kind}_{number}.fits") for number in range(3)]
            for path in paths[kind]:
                Path(path).write_bytes(b"frame")
        folder = tmp_path / "work"
        folder.mkdir()
        return PartialStacks(str(folder), PartialStacksInput(**paths), "siril-cli")

    return make


def test_align_calibrates_and_counts_the_frames_lined_up(make_stacks: MakeStacks) -> None:
    """The dark and flat are applied, and the count comes from Siril."""
    siril = FakeSiril("log: Total: 1 failed, 2 registered.")
    stacks = make_stacks(siril, "darks", "biases", "flats")

    assert stacks.align() == 2
    assert "calibrate light_source -dark=dark_stacked -flat=flat_stacked" in siril.commands
    assert "register pp_light_source -2pass" in siril.commands


def test_align_works_without_calibration_frames(make_stacks: MakeStacks) -> None:
    """With no calibration frames the lights are lined up as they are."""
    siril = FakeSiril("log: Total: 0 failed, 3 registered.")
    assert make_stacks(siril).align() == 3
    assert "register light_source -2pass" in siril.commands
    assert not any(command.startswith("calibrate") for command in siril.commands)


def test_stack_makes_one_stack_for_each_count(make_stacks: MakeStacks) -> None:
    """Each part selects its own first frames of the lined-up set."""
    siril = FakeSiril("log: Total: 0 failed, 3 registered.")
    stacks = make_stacks(siril)
    stacks.align()
    siril.output = (
        "log: Rejection stacking complete. 2 images have been stacked.\n"
        "log: Rejection stacking complete. 3 images have been stacked."
    )

    paths = stacks.stack([2, 3], 3)

    assert [Path(path).name for path in paths] == ["part_2.fits", "part_3.fits"]
    assert "unselect r_light_source 1 3" in siril.commands
    assert "select r_light_source 1 2" in siril.commands


def test_a_part_with_frames_missing_is_an_error(make_stacks: MakeStacks) -> None:
    """A stack of fewer frames than asked for would bend the curve."""
    siril = FakeSiril("log: Rejection stacking complete. 2 images have been stacked.")
    with pytest.raises(ProcessingError, match="instead of"):
        make_stacks(siril).stack([3], 3)


@pytest.mark.parametrize(
    ("siril", "words"),
    [
        (FakeSiril(error=SirilScriptTimeout("siril", 330)), "within"),
        (FakeSiril(error=OSError("missing")), "could not be started"),
        (FakeSiril("disk full", succeeded=False), "disk full"),
        (FakeSiril("log: Total: 3 failed, 0 registered."), "line up any"),
    ],
)
def test_a_siril_that_fails_gives_a_clear_error(
    make_stacks: MakeStacks, siril: FakeSiril, words: str
) -> None:
    """Siril that hangs, is missing or fails ends the work with an error."""
    with pytest.raises(ProcessingError, match=words):
        make_stacks(siril).align()
    assert 0 < siril.timeout_seconds < 3600
