"""Purpose: Build a small library with real frame files, for tests.

Description: `Library` writes a library with one target, M 57, to a temporary
folder: three light frames, a frame the stacker set aside, a dark frame, and
the files a stack leaves. The tests of the calls that delete, exclude and
restore use it to look at what is on the disk afterwards.
"""

from pathlib import Path
from typing import Any

import numpy as np
from astropy.io import fits

from astrometricslib import Astrometrics
from astrometricslib._internal.testing import add_target
from astrometricslib.api.test.star_library_support import GRATING_FILTER, IMAGING_FILTER, SETUP_ID
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.target import FrameCapture, FrameRecord, Stack, Target

STACK = "M_57_L_Stacked_cam_400mm"
"""How the files of the imaging stack start."""


def write_fits(path: Path, **cards: Any) -> Path:
    """Write a small FITS file.

    Returns
    -------
    path : `pathlib.Path`
        The file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    header = fits.Header(cards)
    fits.PrimaryHDU(np.zeros((4, 4), dtype=np.uint16), header).writeto(path)
    return path


def write_frame(path: Path, kind: str = "Light Frame") -> Path:
    """Write a file as a camera program does.

    Returns
    -------
    path : `pathlib.Path`
        The file.
    """
    return write_fits(path, IMAGETYP=kind, INSTRUME="cam", EXPTIME=60.0, FILTER="Luminance")


class Library:
    """A library on disk with M 57, its frames and its results.

    Parameters
    ----------
    folder : `pathlib.Path`
        An empty folder.
    separate_stacks : `bool`
        Whether the stacks have a folder of their own.
    """

    def __init__(self, folder: Path, separate_stacks: bool = True) -> None:
        """Write the files and store the target."""
        self.frames_folder = folder / "frames"
        self.stacks_folder = folder / "stacks" if separate_stacks else self.frames_folder
        config = AppConfiguration()
        config.update_config({
            "Image Library": {
                "path": str(folder / "library"),
                "frames_path": str(self.frames_folder),
                "stacks_path": str(self.stacks_folder),
            }
        })
        camera = self.frames_folder / "lights" / "M 57" / "scope" / "cam"
        self.lights = [write_frame(camera / f"light_{index}.fits") for index in range(3)]
        self.frames = [
            *self.lights,
            write_frame(camera / "_excluded" / "cloudy.fits"),
            write_frame(self.frames_folder / "darks" / "cam" / "dark.fits", "Dark Frame"),
        ]
        results = self.stacks_folder / "lights" / "M 57"
        self.stack = write_fits(results / f"{STACK}.fits", STACKCNT=3, IMAGETYP="Light Frame")
        self.results = [
            self.stack,
            write_fits(results / f"{STACK}_processed.fits"),
            write_fits(results / "groups" / f"{STACK}_exp60s.fits", STACKCNT=3),
            write_fits(results / "_previous" / f"{STACK}.fits", STACKCNT=2),
            write_fits(results / "_subsets" / "earlier" / "earlier.fits", STACKCNT=2, IMAGETYP="Light Frame"),
            write_fits(results / "_subsets" / "earlier" / "earlier_RejMap.fits"),
        ]
        for name in (f"{STACK}_preview.jpg", f"{STACK}_inputs.json", "quality_apertures.json"):
            (results / name).write_text("x", encoding="utf-8")
            self.results.append(results / name)
        self.astrometrics = Astrometrics(config)
        self.target = add_target(self.astrometrics, self.make_target("M 57", self.stack))

    def make_target(self, target_id: str, stack: Path) -> Target:
        """Build a target with the light frames and two stacks.

        Returns
        -------
        target : `Target`
            The target.
        """
        capture = FrameCapture(exposure_s=60.0, started_at=1_700_000_000.0, camera="cam", filter="Luminance")
        return Target(
            id=target_id,
            frames=[FrameRecord(path=str(path), capture=capture) for path in self.lights],
            stacks=[
                Stack(configuration_id=SETUP_ID, filter=IMAGING_FILTER, stacked_image=str(stack)),
                Stack(configuration_id=SETUP_ID, filter=GRATING_FILTER, stacked_image="/gone/spec.fits"),
            ],
        )

    def delete(self) -> Any:
        """Delete M 57 the way a script does, in two calls.

        Returns
        -------
        result : `DeleteResult`
            The answer of the second call.
        """
        listed = self.astrometrics.targets.delete(self.target)
        return self.astrometrics.targets.delete(self.target, token=listed.token)

    def is_untouched(self) -> bool:
        """Say whether every file and the target are still there.

        Returns
        -------
        is_untouched : `bool`
            `True` when nothing is missing.
        """
        files = all(path.exists() for path in (*self.frames, *self.results))
        return files and self.astrometrics.targets.get("M 57") is not None
