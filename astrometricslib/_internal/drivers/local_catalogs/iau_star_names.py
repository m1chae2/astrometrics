"""Purpose: Read the IAU list of official star names from the local disk.

Description: The International Astronomical Union's Working Group on Star
Names (WGSN) approves the proper names of stars, such as Vega and Sirius. The
IAU publishes them as a web page (``https://www.iau.org/public/themes/naming_stars/``)
with no machine-readable file. The WGSN's own text list, the "IAU Catalog of
Star Names (IAU-CSN)", is kept by the WGSN secretary at
``https://www.pas.rochester.edu/~emamajek/WGSN/IAU-CSN.txt``; it is the file
the IAU web page points to, and it holds the same names with HIP and HD
numbers, J2000 positions and V magnitudes. This module reads that file, kept
at ``iau/IAU-CSN.txt`` in the catalogs folder. Its layout is the fixed header
of the file: ASCII name (first 18 characters), name with accents,
designation (such as ``HR 7001``), Bayer letters, constellation, component,
WDS id, magnitude, band, HIP, HD, RA and Dec in degrees, approval date.

The list has about 450 names, so it is read in full on first use (a few
milliseconds) and searched in memory. A reader never uses the network;
`get_iau_star_names` returns `None` when the file is not on the disk.

This list gives names only. It never gives a star's own type.
"""

import re
import threading
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from astrometricslib._internal.drivers.local_catalogs.sky_index import SkyIndex
from astrometricslib.foundation.paths import catalog_cache_directory

IAU_RELATIVE_PATH = "iau/IAU-CSN.txt"
"""Where the file sits inside the catalogs folder."""

_NAME_WIDTH = 18
_DISTINCT_NAME_WIDTH = 36
_ROW_PATTERN = re.compile(
    r"^(?P<designation>.+?)\s+(?P<bayer>\S+)\s+(?P<bayer_greek>\S+)\s+(?P<constellation>\S+)"
    r"\s+(?P<component>\S+)\s+(?P<wds>\S+)\s+(?P<magnitude>\S+)\s+(?P<band>\S+)"
    r"\s+(?P<hip>\S+)\s+(?P<hd>\S+)\s+(?P<ra>[-+]?\d+\.\d+)\s+(?P<dec>[-+]?\d+\.\d+)"
    r"\s+(?P<approved>\d{4}-\d{2}-\d{2})"
)


@dataclass(frozen=True)
class IauStarName:
    """One approved star name.

    Attributes
    ----------
    proper_name : `str`
        The name in plain ASCII, such as ``Vega``.
    designation : `str`
        The catalog designation, such as ``HR 7001``.
    bayer : `str`
        The Bayer letters in ASCII, such as ``alf``, or empty.
    constellation : `str`
        The constellation abbreviation, such as ``Lyr``.
    hip : `int` or `None`
        The Hipparcos number.
    hd : `int` or `None`
        The Henry Draper number.
    ra_deg : `float`
        Right ascension (J2000) in degrees.
    dec_deg : `float`
        Declination (J2000) in degrees.
    magnitude : `float` or `None`
        The magnitude.
    magnitude_band : `str`
        Its band, such as ``V``.
    separation_arcsec : `float`
        Distance from the search center, in arcseconds (0 outside a search).
    """

    proper_name: str
    designation: str
    bayer: str
    constellation: str
    hip: int | None
    hd: int | None
    ra_deg: float
    dec_deg: float
    magnitude: float | None
    magnitude_band: str
    separation_arcsec: float = 0.0


def _name_key(name: str) -> str:
    """Write a name so that spelling differences do not matter.

    Parameters
    ----------
    name : `str`
        The name.

    Returns
    -------
    key : `str`
        The name in capital letters, without spaces and underscores.
    """
    return "".join(name.replace("_", " ").split()).upper()


def _text_or_empty(value: str) -> str:
    """Turn the file's ``_`` for "none" into an empty string.

    Parameters
    ----------
    value : `str`
        A value from the file.

    Returns
    -------
    text : `str`
        The value, or an empty string for ``_``.
    """
    return "" if value == "_" else value


def _number_or_none(value: str, kind: type) -> int | float | None:
    """Convert a value from the file, or give `None` for ``_``.

    Parameters
    ----------
    value : `str`
        A value from the file.
    kind : `type`
        `int` or `float`.

    Returns
    -------
    number : `int`, `float` or `None`
        The number.
    """
    try:
        return kind(value)
    except ValueError:
        return None


def parse_iau_star_names(text: str) -> list[IauStarName]:
    """Read the rows of the IAU-CSN file.

    Parameters
    ----------
    text : `str`
        The whole file. Lines that start with ``#`` or ``$`` and lines that
        do not have the layout are skipped.

    Returns
    -------
    names : `list` [`IauStarName`]
        One record per approved name, in file order.
    """
    names = []
    for line in text.splitlines():
        if not line.strip() or line[0] in "#$":
            continue
        match = _ROW_PATTERN.match(line[_DISTINCT_NAME_WIDTH:])
        if match is None or not line[:_NAME_WIDTH].strip():
            continue
        names.append(
            IauStarName(
                proper_name=line[:_NAME_WIDTH].strip(),
                designation=_text_or_empty(match["designation"]),
                bayer=_text_or_empty(match["bayer"]),
                constellation=_text_or_empty(match["constellation"]),
                hip=_number_or_none(match["hip"], int),
                hd=_number_or_none(match["hd"], int),
                ra_deg=float(match["ra"]),
                dec_deg=float(match["dec"]),
                magnitude=_number_or_none(match["magnitude"], float),
                magnitude_band=_text_or_empty(match["band"]),
            )
        )
    return names


class IauStarNames:
    """The approved star names, searched by position or by name.

    Parameters
    ----------
    names : `list` [`IauStarName`]
        The rows of the file.
    """

    def __init__(self, names: list[IauStarName]) -> None:
        """Index the positions."""
        self.names = names
        self.index = SkyIndex.build(
            np.array([name.ra_deg for name in names], dtype=np.float64),
            np.array([name.dec_deg for name in names], dtype=np.float64),
        )
        self._by_name = {
            _name_key(text): name for name in reversed(names) for text in (name.designation, name.proper_name)
        }

    def find(self, name: str) -> IauStarName | None:
        """Find a star by its approved name or its designation.

        Parameters
        ----------
        name : `str`
            A name such as ``Vega`` or ``HR 7001``. Capital letters, spaces
            and underscores do not matter.

        Returns
        -------
        found : `IauStarName` or `None`
            The star, or `None` when the name is not in the list.
        """
        return self._by_name.get(_name_key(name))

    def cone(self, ra_deg: float, dec_deg: float, radius_arcsec: float) -> list[IauStarName]:
        """Find the named stars within a radius of a position.

        Parameters
        ----------
        ra_deg : `float`
            Right ascension of the center, in degrees.
        dec_deg : `float`
            Declination of the center, in degrees.
        radius_arcsec : `float`
            Search radius in arcseconds.

        Returns
        -------
        names : `list` [`IauStarName`]
            The names, nearest first.
        """
        rows, separations = self.index.cone(ra_deg, dec_deg, radius_arcsec)
        return [
            replace(self.names[int(row)], separation_arcsec=float(separation))
            for row, separation in zip(rows, separations, strict=True)
        ]


_loaded: dict[tuple[str, int, int], IauStarNames] = {}
_load_lock = threading.Lock()


def get_iau_star_names(folder: str | Path | None = None) -> IauStarNames | None:
    """Give the IAU star names, reading the file once per process.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    names : `IauStarNames` or `None`
        The names, or `None` when the file is not on the disk. A missing file
        is a status, not an error.
    """
    path = Path(folder if folder is not None else catalog_cache_directory()) / IAU_RELATIVE_PATH
    try:
        stat = path.stat()
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    with _load_lock:
        if key not in _loaded:
            _loaded[key] = IauStarNames(parse_iau_star_names(text))
        return _loaded[key]
