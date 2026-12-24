"""Purpose: Tests for reading star lists with Siril.

Description: Siril itself is replaced by a stand-in that writes list files.
The tests check the commands it gets, how its lists are read into the array's
own pixels and angles, and what happens when it stops at a bad image.
"""

import os
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib._internal.drivers.siril.stacking import star_lists
from astrometricslib.foundation.errors import ProcessingError

# A line as Siril 1.4 writes it, with its two header lines.
LIST_TEXT = (
    "# 2 stars found using the following parameters:\n"
    "# star#\tlayer\tB\tA\tbeta\tX\tY\tFWHMx [px]\tFWHMy [px]\n"
    "1\t0\t58.8\t23282.1\t-1.00\t21.94\t12.39\t2.98\t1.81\t3.8\t3.4\t-33.92\t2.5e+02\t-12.44\t1\tGaussian\n"
    "2\t0\t7.0\t2717.8\t-1.00\t5.50\t8.50\t2.24\t1.83\t4.2\t3.4\t10.00\t3.3e+01\t-10.25\t0\tGaussian\n"
    "3\t0\tbroken\n"
    "4\t0\t7.0\t2717.8\t-1.00\t5.50\t8.50\t900.0\t1.83\t4.2\t3.4\t10.00\t3.3e+01\t-10.25\t0\tGaussian\n"
)
ROW_COUNT = 30


@pytest.fixture
def images(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Write three small images and point the work folder at a test folder.

    Returns
    -------
    paths : `list` [`str`]
        The images.
    """
    monkeypatch.setattr(star_lists, "siril_work_directory", lambda: str(tmp_path))
    paths = []
    for name in ("a.fits", "b.fits", "c.fit"):
        fits.PrimaryHDU(np.zeros((ROW_COUNT, 40), dtype=np.float32)).writeto(tmp_path / name)
        paths.append(str(tmp_path / name))
    return paths


def stand_in(commands: list[list[str]], fails_at: str | None = None) -> Callable[..., bool]:
    """Make a Siril that writes a list for each image until one fails.

    Parameters
    ----------
    commands : `list` [`list` [`str`]]
        Filled with the commands of each run.
    fails_at : `str`, optional
        The path of the image that stops it. The staged file is compared with
        it as a file, because a hard link (Windows) does not name its source.

    Returns
    -------
    run : `Callable`
        The stand-in of `run_siril_script`.
    """

    def run(folder: str, lines: list[str], executable: str, **options: object) -> bool:
        """Follow the script.

        Returns
        -------
        succeeded : `bool`
            `False` when it stopped at the bad image.
        """
        commands.append(lines)
        for line in lines:
            if line.startswith("load "):
                staged = os.path.join(folder, line.split('"')[1])
                if fails_at is not None and os.path.samefile(staged, fails_at):
                    return False
            if line.startswith("findstar "):
                name = line.split("-out=")[1].split()[0]
                Path(folder, name).write_text(LIST_TEXT)
        return True

    return run


def test_many_images_share_one_siril_start(images: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """One script loads every image and keeps trailed stars in the list."""
    commands: list[list[str]] = []
    monkeypatch.setattr(star_lists, "run_siril_script", stand_in(commands))
    found = list(star_lists.measure_star_lists(images, "siril-cli"))
    assert len(commands) == 1
    assert len(found) == 3
    assert "setfindstar reset -relax=on -roundness=0.15" in commands[0]
    assert sum(line.startswith("load ") for line in commands[0]) == 3
    assert all("-maxstars=1000" in line for line in commands[0] if line.startswith("findstar"))


def test_a_list_is_read_into_the_arrays_own_pixels(
    images: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Siril's y axis runs the other way and starts at the pixel's edge."""
    monkeypatch.setattr(star_lists, "run_siril_script", stand_in([]))
    (stars,) = star_lists.measure_star_lists(images[:1], "siril-cli")
    assert stars is not None
    # The broken line and the absurd width are left out.
    assert len(stars.stars) == 2
    assert stars.shape_px == (ROW_COUNT, 40)
    bright, faint = stars.stars
    assert bright.is_saturated and not faint.is_saturated
    assert (faint.x_px, faint.y_px) == (pytest.approx(5.0), pytest.approx(ROW_COUNT - 9.0))
    assert faint.angle_deg == pytest.approx(170.0)
    assert bright.angle_deg == pytest.approx(33.92)
    assert (bright.width_major_px, bright.width_minor_px, bright.peak) == (2.98, 1.81, 23282.1)


def test_a_bad_image_does_not_cost_the_others(images: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Siril stops at the bad image; the ones after it are tried again."""
    commands: list[list[str]] = []
    monkeypatch.setattr(star_lists, "run_siril_script", stand_in(commands, fails_at=images[1]))
    first, bad, last = star_lists.measure_star_lists(images, "siril-cli")
    assert first is not None and last is not None
    assert bad is None
    assert len(commands) == 3


def test_an_image_with_no_stars_is_not_an_unreadable_one(
    images: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Siril writes no list for an empty image and still succeeds."""
    monkeypatch.setattr(star_lists, "run_siril_script", lambda *args, **options: True)
    (stars,) = star_lists.measure_star_lists(images[:1], "siril-cli")
    assert stars is not None and stars.stars == ()


def test_a_file_that_is_no_image_is_not_given_to_siril(
    images: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It comes back as unknown, and Siril measures the rest."""
    text = tmp_path / "notes.fits"
    text.write_text("not an image")
    commands: list[list[str]] = []
    monkeypatch.setattr(star_lists, "run_siril_script", stand_in(commands))
    bad, good = star_lists.measure_star_lists([str(text), images[0]], "siril-cli")
    assert bad is None and good is not None
    assert len(commands) == 1


def test_a_missing_siril_is_an_error(images: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """The error says that Siril is the reason, set up or not."""

    def fail(*args: object, **options: object) -> bool:
        """Stand in for a program that is not there.

        Raises
        ------
        FileNotFoundError
            Always.
        """
        raise FileNotFoundError("siril-cli")

    monkeypatch.setattr(star_lists, "run_siril_script", fail)
    with pytest.raises(ProcessingError, match="Siril could not measure"):
        list(star_lists.measure_star_lists(images, "siril-cli"))
    with pytest.raises(ProcessingError, match="not set up"):
        list(star_lists.measure_star_lists(images, None))
