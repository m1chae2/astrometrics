"""Purpose: Read the OpenNGC list of galaxies and nebulae from the local disk.

Description: OpenNGC (Mattia Verga, CC BY-SA 4.0) is a database of the NGC,
IC and Messier objects. Two semicolon-separated files in the catalogs folder
hold it: ``openngc/NGC.csv`` (about 14,000 rows) and ``openngc/addendum.csv``
(a few dozen objects that are not in the NGC or IC lists, such as M 40). Both
have the same columns, and the first line is the header. This module reads
these: name, type, J2000 right ascension and declination (hours and degrees in
sexagesimal text), major and minor axis in arcminutes, position angle east of
north, V and B magnitudes, the Messier number, the common names, the
identifiers and the sources.

The file's types are turned into the SIMBAD-style codes the pipelines already
use (`OBJECT_TYPE_CODES`): ``G`` galaxy, ``PaG`` pair of galaxies, ``GrG``
triplet or group of galaxies, ``PN`` planetary nebula, ``HII``, ``EmO``
emission nebula, ``RNe`` reflection nebula, ``BNe`` bright nebula (``Neb``
and ``Cl+N``), ``SNR`` and ``DNe`` dark nebula. Star clusters, single stars,
novae, non-existent and duplicate rows are left out.

An object is named ``M 31`` when it has a Messier number, else ``NGC 7331`` or
``IC 1613`` (the file writes ``NGC7331``). A group of galaxies with a common
name is named ``NAME <common name>``, as SIMBAD writes a proper name.

The size of an object comes from a source the ``Sources`` column names with a
number (``MajAx:3``). Source 3 is HyperLEDA, whose sizes were measured in the
blue band (``B``); source 2 is SIMBAD, whose sizes are infrared (``IR``). Any
other source (the cluster, planetary nebula and nebula lists) gives no band.

The file is small, so it is read in full on first use (a few tenths of a
second) and searched in memory. A reader never uses the network;
`get_openngc_catalog` returns `None` when the file is not on the disk.
"""

import csv
import io
import re
import threading
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from astrometricslib._internal.drivers.local_catalogs.sky_index import SkyIndex
from astrometricslib.foundation.paths import catalog_cache_directory

OPENNGC_RELATIVE_PATH = "openngc/NGC.csv"
"""Where the main file sits inside the catalogs folder."""

OPENNGC_ADDENDUM_RELATIVE_PATH = "openngc/addendum.csv"
"""Where the addendum file sits inside the catalogs folder."""

OBJECT_TYPE_CODES = {
    "G": "G",
    "GPair": "PaG",
    "GTrpl": "GrG",
    "GGroup": "GrG",
    "PN": "PN",
    "HII": "HII",
    "EmN": "EmO",
    "RfN": "RNe",
    "Neb": "BNe",
    "Cl+N": "BNe",
    "SNR": "SNR",
    "DrkN": "DNe",
}
"""The file's types that are kept, with the SIMBAD-style code of each."""

GROUP_CODE = "GrG"
"""The code of a group or triplet of galaxies."""

HEADER_START = "Name;Type;RA;Dec"
"""How the first line of each file starts."""

HYPERLEDA_SOURCE_CODE = "3"
"""The ``Sources`` number of HyperLEDA (blue-band sizes)."""

SIMBAD_SOURCE_CODE = "2"
"""The ``Sources`` number of SIMBAD (infrared sizes)."""

_NGC_NAME_PATTERN = re.compile(r"^(NGC|IC)\s*0*(\d+)\s*([A-Z]?)$")
_MESSIER_NAME_PATTERN = re.compile(r"^M\s*0*(\d+)$")
_GROUP_NAME_PATTERN = re.compile(r"^(?:HCG|Arp)\s*\d+$")


@dataclass(frozen=True)
class OpenNgcObject:
    """One object of OpenNGC.

    Attributes
    ----------
    main_id : `str`
        The name: ``M 31``, ``NGC 7331``, ``IC 1613`` or, for a group with a
        common name, ``NAME Stephan's Quintet``.
    object_type : `str`
        The SIMBAD-style code (see `OBJECT_TYPE_CODES`).
    ra_deg : `float`
        Right ascension (J2000) in degrees.
    dec_deg : `float`
        Declination (J2000) in degrees.
    major_axis_arcmin : `float` or `None`
        The major axis in arcminutes.
    minor_axis_arcmin : `float` or `None`
        The minor axis in arcminutes.
    position_angle_deg : `float` or `None`
        The major axis's angle east of north, in degrees.
    magnitude : `float` or `None`
        The V magnitude, else B.
    size_band : `str` or `None`
        ``B`` for a size from HyperLEDA, ``IR`` for one from SIMBAD, else
        `None`.
    common_names : `tuple` [`str`]
        The common names, such as ``Andromeda Galaxy``.
    identifiers : `tuple` [`str`]
        Other catalog names of the object.
    separation_arcsec : `float`
        Distance from the search center, in arcseconds (0 outside a search).
    catalog_type : `str`
        The type as the file writes it, such as ``Cl+N`` (a cluster with its
        nebula).
    """

    main_id: str
    object_type: str
    ra_deg: float
    dec_deg: float
    major_axis_arcmin: float | None
    minor_axis_arcmin: float | None
    position_angle_deg: float | None
    magnitude: float | None
    size_band: str | None
    common_names: tuple[str, ...] = ()
    identifiers: tuple[str, ...] = ()
    separation_arcsec: float = 0.0
    catalog_type: str = ""


def _number(text: str | None) -> float | None:
    """Read a number from a cell.

    Parameters
    ----------
    text : `str` or `None`
        The cell.

    Returns
    -------
    value : `float` or `None`
        The number, or `None` when the cell is empty or not a finite number.
    """
    try:
        value = float((text or "").strip())
    except ValueError:
        return None
    return value if np.isfinite(value) else None


def _positive(text: str | None) -> float | None:
    """Read a cell as a number that must be above zero.

    Parameters
    ----------
    text : `str` or `None`
        The cell.

    Returns
    -------
    value : `float` or `None`
        The number, or `None` when it is empty or not above zero.
    """
    value = _number(text)
    return value if value is not None and value > 0.0 else None


def _sexagesimal(text: str | None, hours: bool) -> float | None:
    """Read a position written as ``hh:mm:ss.s`` or ``+dd:mm:ss.s``.

    Parameters
    ----------
    text : `str` or `None`
        The cell.
    hours : `bool`
        True for right ascension (hours, turned into degrees), False for
        declination (degrees).

    Returns
    -------
    degrees : `float` or `None`
        The position in degrees, or `None` when the cell is not a position.
    """
    parts = (text or "").strip().split(":")
    if len(parts) != 3:
        return None
    try:
        sign = -1.0 if parts[0].lstrip().startswith("-") else 1.0
        whole, minutes, seconds = abs(float(parts[0])), float(parts[1]), float(parts[2])
    except ValueError:
        return None
    value = sign * (whole + minutes / 60.0 + seconds / 3600.0)
    return value * 15.0 if hours else value


def _split_names(text: str | None) -> tuple[str, ...]:
    """Split a cell that lists names separated by commas.

    Parameters
    ----------
    text : `str` or `None`
        The cell.

    Returns
    -------
    names : `tuple` [`str`]
        The names with outer spaces removed, without empty ones.
    """
    return tuple(name.strip() for name in (text or "").split(",") if name.strip())


def _size_band(sources: str | None) -> str | None:
    """Say which band the size was measured in, from the ``Sources`` cell.

    Parameters
    ----------
    sources : `str` or `None`
        The cell, a list of ``Field:Number`` words separated by ``|``, such as
        ``Type:1|MajAx:3|MinAx:3``.

    Returns
    -------
    band : `str` or `None`
        ``B`` when the major axis comes from HyperLEDA, ``IR`` when it comes
        from SIMBAD, else `None`.
    """
    for word in (sources or "").split("|"):
        field_name, _, source = word.partition(":")
        if field_name.strip().lower() != "majax":
            continue
        source = source.strip()
        if source == HYPERLEDA_SOURCE_CODE:
            return "B"
        if source == SIMBAD_SOURCE_CODE:
            return "IR"
    return None


def _main_id(
    row: dict[str, str], object_type: str, common_names: tuple[str, ...], identifiers: tuple[str, ...]
) -> str:
    """Write the object's name.

    Parameters
    ----------
    row : `dict` [`str`, `str`]
        The row, by column name.
    object_type : `str`
        The SIMBAD-style code.
    common_names : `tuple` [`str`]
        The row's common names.
    identifiers : `tuple` [`str`]
        The row's other identifiers.

    Returns
    -------
    main_id : `str`
        See `OpenNgcObject.main_id`.
    """
    messier = _number(row.get("M"))
    if messier is not None and messier > 0:
        return f"M {int(messier)}"
    name = " ".join((row.get("Name") or "").split())
    match = _NGC_NAME_PATTERN.match(name)
    messier_name = _MESSIER_NAME_PATTERN.match(name)
    if messier_name:
        return f"M {int(messier_name[1])}"
    tidy = f"{match[1]} {int(match[2])}{match[3]}" if match else name
    if object_type == GROUP_CODE:
        for identifier in identifiers:
            if _GROUP_NAME_PATTERN.match(" ".join(identifier.split())):
                return " ".join(identifier.split())
        if common_names:
            return f"NAME {common_names[0]}"
    return tidy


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


def parse_openngc(text: str) -> list[OpenNgcObject]:
    """Read the rows of an OpenNGC file.

    Parameters
    ----------
    text : `str`
        The whole file, header first. Rows of a type that is not kept
        (`OBJECT_TYPE_CODES`) and rows with no position are skipped.

    Returns
    -------
    objects : `list` [`OpenNgcObject`]
        One record per kept row, in file order.
    """
    objects = []
    for row in csv.DictReader(io.StringIO(text), delimiter=";", quotechar='"'):
        catalog_type = (row.get("Type") or "").strip()
        object_type = OBJECT_TYPE_CODES.get(catalog_type)
        ra_deg = _sexagesimal(row.get("RA"), hours=True)
        dec_deg = _sexagesimal(row.get("Dec"), hours=False)
        if object_type is None or ra_deg is None or dec_deg is None:
            continue
        common_names = _split_names(row.get("Common names"))
        identifiers = _split_names(row.get("Identifiers"))
        magnitude = _number(row.get("V-Mag"))
        if magnitude is None:
            magnitude = _number(row.get("B-Mag"))
        objects.append(
            OpenNgcObject(
                main_id=_main_id(row, object_type, common_names, identifiers),
                object_type=object_type,
                ra_deg=ra_deg,
                dec_deg=dec_deg,
                major_axis_arcmin=_positive(row.get("MajAx")),
                minor_axis_arcmin=_positive(row.get("MinAx")),
                position_angle_deg=_number(row.get("PosAng")),
                magnitude=magnitude,
                size_band=_size_band(row.get("Sources")),
                common_names=common_names,
                identifiers=identifiers,
                catalog_type=catalog_type,
            )
        )
    return objects


class OpenNgcCatalog:
    """The OpenNGC objects, searched by position or by name.

    Parameters
    ----------
    objects : `list` [`OpenNgcObject`]
        The kept rows of both files.
    """

    def __init__(self, objects: list[OpenNgcObject]) -> None:
        """Index the positions."""
        self.objects = objects
        self.index = SkyIndex.build(
            np.array([item.ra_deg for item in objects], dtype=np.float64),
            np.array([item.dec_deg for item in objects], dtype=np.float64),
        )
        self._by_name = {_name_key(item.main_id): item for item in reversed(objects)}
        # An object's own name comes before another one's common name.
        for item in objects:
            for name in (*item.common_names, *item.identifiers):
                self._by_name.setdefault(_name_key(name), item)

    def find(self, name: str) -> OpenNgcObject | None:
        """Find an object by its name.

        Parameters
        ----------
        name : `str`
            A Messier, NGC or IC name, such as ``M 16``, a common name such
            as ``Eagle Nebula``, or another catalog's name. Capital letters,
            spaces and underscores do not matter. An object with a Messier
            number is known by that number only.

        Returns
        -------
        found : `OpenNgcObject` or `None`
            The object, or `None` when the name is not in the list.
        """
        return self._by_name.get(_name_key(name))

    def cone(self, ra_deg: float, dec_deg: float, radius_deg: float) -> list[OpenNgcObject]:
        """Find the objects within a radius of a position.

        Parameters
        ----------
        ra_deg : `float`
            Right ascension of the center, in degrees.
        dec_deg : `float`
            Declination of the center, in degrees.
        radius_deg : `float`
            Search radius in degrees.

        Returns
        -------
        objects : `list` [`OpenNgcObject`]
            The objects, nearest first, each with its ``separation_arcsec``.
        """
        rows, separations = self.index.cone(ra_deg, dec_deg, radius_deg * 3600.0)
        return [
            replace(self.objects[int(row)], separation_arcsec=float(separation))
            for row, separation in zip(rows, separations, strict=True)
        ]


_loaded: dict[tuple[tuple[str, int, int], ...], OpenNgcCatalog] = {}
_load_lock = threading.Lock()


def get_openngc_catalog(folder: str | Path | None = None) -> OpenNgcCatalog | None:
    """Give the OpenNGC objects, reading the files once per process.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    catalog : `OpenNgcCatalog` or `None`
        The objects, or `None` when ``NGC.csv`` is not on the disk or cannot
        be read. A missing file is a status, not an error. The addendum is
        optional.
    """
    root = Path(folder if folder is not None else catalog_cache_directory())
    files = []
    for relative_path in (OPENNGC_RELATIVE_PATH, OPENNGC_ADDENDUM_RELATIVE_PATH):
        path = root / relative_path
        try:
            stat = path.stat()
        except OSError:
            if relative_path == OPENNGC_RELATIVE_PATH:
                return None
            continue
        files.append((str(path), stat.st_size, stat.st_mtime_ns))
    key = tuple(files)
    with _load_lock:
        if key not in _loaded:
            objects: list[OpenNgcObject] = []
            for index, (file_path, _, _) in enumerate(files):
                try:
                    objects.extend(parse_openngc(Path(file_path).read_text(encoding="utf-8")))
                except OSError, UnicodeDecodeError:
                    if index == 0:
                        return None
            _loaded[key] = OpenNgcCatalog(objects)
        return _loaded[key]
