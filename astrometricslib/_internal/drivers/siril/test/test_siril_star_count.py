"""Purpose: Tests for counting the stars of single frames with Siril.

Description: Siril itself is replaced. The tests check the commands it gets,
how its answer is read, and that a failure is an error and not a count.
"""

from pathlib import Path

import pytest

from astrometricslib._internal.drivers.siril.stacking import star_count
from astrometricslib.foundation.errors import ProcessingError


@pytest.fixture
def frames(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Make two files and a work folder.

    Returns
    -------
    paths : `list` [`str`]
        The files.
    """
    monkeypatch.setattr(star_count, "scratch_directory", lambda: str(tmp_path))
    paths = [tmp_path / "a.fits", tmp_path / "b.fits"]
    for path in paths:
        path.write_bytes(b"frame")
    return [str(path) for path in paths]


def test_every_frame_gets_its_own_count(frames: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """The counts come back in the order of the frames."""
    commands: list[str] = []
    monkeypatch.setattr(
        star_count, "run_siril_script", lambda folder, lines, *args, **options: commands.extend(lines)
    )
    answer = "log: Found 134 Gaussian profile stars in image\nlog: Found 9 Gaussian profile stars in image"
    monkeypatch.setattr(star_count, "last_siril_output", lambda include_errors: answer)

    assert star_count.count_stars(frames, "siril-cli") == [134, 9]
    assert commands.count("findstar") == 2
    assert commands[1].startswith("setfindstar")


def test_a_missing_answer_is_an_error(frames: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """A frame Siril could not read never counts as a frame with no stars."""
    monkeypatch.setattr(star_count, "run_siril_script", lambda *args, **options: False)
    monkeypatch.setattr(
        star_count, "last_siril_output", lambda include_errors: "Found 5 Gaussian profile stars"
    )

    with pytest.raises(ProcessingError, match="every frame"):
        star_count.count_stars(frames, "siril-cli")


def test_a_missing_siril_is_an_error(frames: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """The error says that Siril is the reason."""

    def fail(*args: object, **options: object) -> bool:
        """Stand in for a program that is not there.

        Raises
        ------
        FileNotFoundError
            Always.
        """
        raise FileNotFoundError("siril-cli")

    monkeypatch.setattr(star_count, "run_siril_script", fail)

    with pytest.raises(ProcessingError, match="Siril could not count"):
        star_count.count_stars(frames, "siril-cli")
