"""Purpose: TEST-ONLY stand-in for the StarNet2 program, written by us.

Description: Siril's ``starnet`` command starts the program that
``starnet_exe`` in its settings names. The notebook check names a small
launcher of this script there, so the real Siril runs its whole star removal
step without StarNet2. This is not StarNet2 and holds nothing from it: it
finds stars with photutils and fills them from the sky around them. Its
pictures are not comparable with StarNet2's. It is part of the tests only;
the app never starts it, and must never fall back to it.

It speaks only what Siril 1.4.6 reads, taken from Siril's GPL source
(``starnet.c``):

* ``--version`` prints a line with `` version:``, which Siril takes to be a
  current StarNet.
* Siril calls it with ``-i <input.tif>``, ``-o <starless.tif>`` and
  ``-m <mask.tif>``, each flag and path as one argument. The pictures are
  16-bit TIFF files.
* Siril counts the run as good only if it prints ``100% finished``. After
  ``Total number of tiles`` Siril reads progress lines that end in a carriage
  return.

Run ``python starnet_stand_in.py --install <folder>`` to make the launcher
that goes into the Siril settings.
"""

import shlex
import sys
import traceback
from pathlib import Path

import numpy as np
import tifffile
from photutils.background import Background2D, MedianBackground
from photutils.segmentation import detect_sources
from scipy import ndimage

# The launcher's file name. Siril treats a name that ends in "starnet++" as an
# old StarNet, so this one must not.
LAUNCHER_NAME = "starnet-test-stand-in"

VERSION_LINE = "Test stand-in for StarNet, not StarNet. version: 0"

# The side, in pixels, of the boxes the sky is measured in. Wider than a
# star and its glow, and much smaller than the picture.
SKY_BOX_PIXELS = 64

# A pixel belongs to a star when it stands this many noise widths above the
# sky, in a group of at least this many pixels.
DETECTION_SIGMA = 3.0
MINIMUM_STAR_PIXELS = 4

# How far each star's area is grown, to take its faint rim with it.
GROW_PIXELS = 2


def remove_stars(plane: np.ndarray) -> np.ndarray:
    """Fill every star of one picture plane with the sky around it.

    Parameters
    ----------
    plane : `numpy.ndarray`
        One 2-D plane of the picture.

    Returns
    -------
    starless : `numpy.ndarray`
        The plane with each star's pixels replaced by the sky there, as
        floating-point numbers.
    """
    values = plane.astype(np.float32)
    first = Background2D(values, SKY_BOX_PIXELS, bkg_estimator=MedianBackground(), exclude_percentile=90.0)
    threshold = first.background + DETECTION_SIGMA * first.background_rms
    found = detect_sources(values, threshold, n_pixels=MINIMUM_STAR_PIXELS)
    if found is None:
        return values
    stars = ndimage.binary_dilation(found.data > 0, iterations=GROW_PIXELS)
    sky = Background2D(
        values, SKY_BOX_PIXELS, mask=stars, bkg_estimator=MedianBackground(), exclude_percentile=90.0
    )
    return np.where(stars, sky.background.astype(np.float32), values)


def split_file(input_path: str, starless_path: str, mask_path: str) -> None:
    """Read a 16-bit TIFF and write its starless and stars-only pictures.

    Parameters
    ----------
    input_path : `str`
        The picture Siril saved.
    starless_path : `str`
        Where Siril expects the picture without stars.
    mask_path : `str`
        Where Siril expects the stars alone.
    """
    picture = tifffile.imread(input_path)
    if picture.ndim == 2:
        starless = remove_stars(picture)
        layout = {"photometric": "minisblack"}
    else:
        # A color TIFF keeps its three planes last, or first when each plane
        # is stored by itself.
        channel_axis = 2 if picture.shape[2] in (3, 4) else 0
        starless = np.stack(
            [remove_stars(np.take(picture, index, axis=channel_axis)) for index in range(3)],
            axis=channel_axis,
        )
        layout = {"photometric": "rgb", "planarconfig": "contig" if channel_axis == 2 else "separate"}
    starless = np.clip(np.round(starless), 0, np.iinfo(np.uint16).max).astype(np.uint16)
    stars = np.clip(picture.astype(np.int32) - starless.astype(np.int32), 0, None).astype(np.uint16)
    tifffile.imwrite(starless_path, starless, **layout)
    tifffile.imwrite(mask_path, stars, **layout)


def write_launcher(folder: Path, python: str) -> Path:
    """Write the small program that goes into Siril's ``starnet_exe``.

    Parameters
    ----------
    folder : `pathlib.Path`
        Where to write it. Siril changes into this folder.
    python : `str`
        The Python that has photutils and tifffile.

    Returns
    -------
    launcher : `pathlib.Path`
        The executable launcher.
    """
    folder.mkdir(parents=True, exist_ok=True)
    launcher = folder / LAUNCHER_NAME
    launcher.write_text(
        "#!/bin/sh\n"
        "# Test only: starts our stand-in for StarNet2. It is not StarNet2.\n"
        f'exec {shlex.quote(python)} {shlex.quote(str(Path(__file__).resolve()))} "$@"\n',
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    return launcher


def main(arguments: list[str]) -> int:
    """Answer one call the way Siril 1.4.6 expects.

    Parameters
    ----------
    arguments : `list` [`str`]
        The command line without the program name.

    Returns
    -------
    exit_code : `int`
        0 when the pictures were written.
    """
    if arguments == ["--version"]:
        sys.stdout.write(VERSION_LINE + "\n")
        return 0
    if len(arguments) == 2 and arguments[0] == "--install":
        sys.stdout.write(f"{write_launcher(Path(arguments[1]).resolve(), sys.executable)}\n")
        return 0
    paths = {}
    for argument in arguments:
        flag, _, value = argument.partition(" ")
        paths[flag] = value
    if set(paths) != {"-i", "-o", "-m"}:
        sys.stdout.write(f"Stand-in: Siril called it in a way it does not know: {arguments}\n")
        return 2
    try:
        split_file(paths["-i"], paths["-o"], paths["-m"])
    except OSError, ValueError, TypeError, RuntimeError, KeyError, IndexError:
        # Siril logs standard output and throws standard error away.
        traceback.print_exc(file=sys.stdout)
        sys.stdout.flush()
        return 1
    sys.stdout.write("Total number of tiles: 1\n100% finished\r")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
