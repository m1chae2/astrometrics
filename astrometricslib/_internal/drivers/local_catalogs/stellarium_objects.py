"""Purpose: Read the shapes of nebulae from Stellarium's deep-sky catalog.

Description: Stellarium, a free planetarium program, keeps its list of deep-sky
objects in one text file. The catalogs folder holds a copy of version 3.23 as
``stellarium/catalog.txt`` (about 95,000 rows). The columns are separated by
tabs, and the lines that start with ``#`` describe them. This module reads the
type, the two axes in arcminutes, the angle of the long axis in degrees from
north toward east, and the NGC, IC and Messier numbers.

Only a nebula (`NEBULA_TYPES`) with a complete shape is kept. The file writes
fillers for an angle it does not know: 0, 90 and -1 (`_angle_is_known`). An
object with one of them is left out.

The file is read once, on first use. A reader never uses the network, and
`get_stellarium_nebulae` returns `None` when the file is not on the disk.
"""

import threading
from dataclasses import dataclass
from pathlib import Path

from astrometricslib.foundation.paths import catalog_cache_directory

STELLARIUM_RELATIVE_PATH = "stellarium/catalog.txt"
"""Where the file sits inside the catalogs folder."""

HEADER_LINES = ("# Stellarium DSO catalog", "# Version 3.23 standard")
"""How the first two lines of the file read."""

NEBULA_TYPES = frozenset({
    "PN", "PN?", "PPN", "HII", "EN", "EmO", "RN", "RNe", "BN", "GNe", "NB", "C+N", "SNR", "SR?", "SNRG",
    "DN", "DNe", "ISM", "MoC", "SFR", "CGb", "bub",
})  # fmt: skip
"""The file's types that name a nebula (``C+N``: a cluster with a nebula)."""


@dataclass(frozen=True)
class StellariumNebula:
    """The shape of one nebula, all from the same row of the file.

    Attributes
    ----------
    major_axis_arcmin, minor_axis_arcmin : `float`
        The full length and the full width.
    position_angle_deg : `float`
        The direction of the long axis, from north toward east.
    """

    major_axis_arcmin: float
    minor_axis_arcmin: float
    position_angle_deg: float


def _angle_is_known(angle: float) -> bool:
    """Say whether an angle of the file is a measured one.

    Version 3.23 has 2,263 nebulae that are not round. Their angle is 0 in
    2,117 rows and -1 in 8. In the other 138 rows it is 90 in 23, while the
    next most common value has only 8. For M 1 an angle of 90 is plainly
    wrong on a picture. So 0, 90 and negative angles are read as unknown. A
    few true angles of 0 or 90 are lost, and those nebulae are drawn as
    circles.

    OpenNGC's galaxies need no such rule. Of 10,392 that are not round, 101
    have 90, about as many as other round numbers (102 have 5, 99 have 50).

    Parameters
    ----------
    angle : `float`
        The angle as the file writes it.

    Returns
    -------
    known : `bool`
        False for a filler and for a value outside 0 to 180.
    """
    return 0.0 <= angle <= 180.0 and angle not in {0.0, 90.0}


def parse_stellarium_nebulae(text: str) -> dict[str, StellariumNebula]:
    """Read the nebulae that have a complete shape.

    Parameters
    ----------
    text : `str`
        The whole file. A row that cannot be read is skipped.

    Returns
    -------
    nebulae : `dict` [`str`, `StellariumNebula`]
        The shape by name, such as ``"NGC6853"`` and ``"M27"``.
    """
    nebulae: dict[str, StellariumNebula] = {}
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        cells = line.split("\t")
        # Counted from 0: the type is column 5, the shape columns 7 to 9, and
        # the NGC, IC and Messier numbers columns 16 to 18.
        if len(cells) < 19 or cells[5].strip() not in NEBULA_TYPES:
            continue
        try:
            major, minor, angle = (float(cell) for cell in cells[7:10])
        except ValueError:
            continue
        if not (0.0 < minor <= major and _angle_is_known(angle)):
            continue
        shape = StellariumNebula(major, minor, angle)
        for prefix, cell in zip(("NGC", "IC", "M"), cells[16:19], strict=True):
            number = cell.strip()
            if number not in ("", "0"):
                nebulae.setdefault(f"{prefix}{number}", shape)
    return nebulae


def count_stellarium_rows(text: str) -> int:
    """Count the objects of the file, of every type.

    Parameters
    ----------
    text : `str`
        The whole file.

    Returns
    -------
    count : `int`
        The lines that are neither empty nor a comment.
    """
    return sum(1 for line in text.splitlines() if line.strip() and not line.startswith("#"))


_loaded: dict[tuple[str, int, int], dict[str, StellariumNebula]] = {}
_load_lock = threading.Lock()


def get_stellarium_nebulae(folder: str | Path | None = None) -> dict[str, StellariumNebula] | None:
    """Give the nebulae with a complete shape, reading the file once.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    nebulae : `dict` [`str`, `StellariumNebula`] or `None`
        The shapes by name (see `parse_stellarium_nebulae`), or `None` when
        the file is not on the disk or cannot be read. A missing file is a
        status, not an error.
    """
    path = Path(folder if folder is not None else catalog_cache_directory()) / STELLARIUM_RELATIVE_PATH
    try:
        stat = path.stat()
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        with _load_lock:
            if key not in _loaded:
                _loaded[key] = parse_stellarium_nebulae(path.read_text(encoding="utf-8"))
            return _loaded[key]
    except OSError, UnicodeDecodeError:
        return None
