"""Purpose: Read the Hipparcos main catalog from the local disk.

Description: The file is VizieR catalog I/239 (ESA 1997, "The Hipparcos and
Tycho Catalogues"), file ``hip_main.dat``, kept at ``hipparcos/hip_main.dat``
in the catalogs folder. It has one 450-byte row for each of 118,218 stars.
Its layout is the ``ReadMe`` of that catalog (bytes 9-14 HIP number, 42-46 V
magnitude, 52-63 and 65-76 right ascension and declination in degrees for the
ICRS at epoch 1991.25, 88-95 and 97-104 proper motion in milliarcseconds per
year, 246-251 B-V color, 391-396 Henry Draper (HD) number, 398-407 Bonner
Durchmusterung (BD), 409-418 Cordoba Durchmusterung (CoD), 420-429 Cape
Photographic Durchmusterung (CPD), 436-447 spectral type).

The catalog's positions are for epoch 1991.25. `HipparcosCatalog.cone` moves
each star to the epoch the caller asks for with its proper motion (a straight
line, which is accurate to well under an arcsecond for a few decades), so a
fast-moving star is found where it is, not where it was.

Parsing takes a few seconds, so the parsed columns are saved in a compact cache
beside the file (`column_cache`) and rebuilt only when the file changes. A
reader never uses the network; `get_hipparcos_catalog` returns `None` when the
file is not on the disk.

This catalog supplies names and comparison values only. It never replaces a
star's own measured type.
"""

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from astrometricslib._internal.drivers.local_catalogs.column_cache import (
    StringColumn,
    add_packed_strings,
    read_column_cache,
    write_column_cache,
)
from astrometricslib._internal.drivers.local_catalogs.sky_index import ARCSECONDS_PER_DEGREE, SkyIndex
from astrometricslib.foundation.paths import catalog_cache_directory

logger = logging.getLogger(__name__)

HIPPARCOS_RELATIVE_PATH = "hipparcos/hip_main.dat"
"""Where the file sits inside the catalogs folder."""

CACHE_FORMAT = "hipparcos-stars-v1"
"""Name and version of the cache layout; change it when the layout changes."""

HIPPARCOS_EPOCH = 1991.25
"""The epoch of the catalog's positions, as a Julian year."""

MILLIARCSECONDS_PER_DEGREE = 3.6e6

# Byte ranges of the ReadMe, written as Python slices (first byte 0, end
# excluded): HIP, V magnitude, RAdeg, DEdeg, pmRA, pmDE, B-V, HD, BD, CoD,
# CPD, spectral type.
_COLUMN_SPECS = [
    (8, 14),
    (41, 46),
    (51, 63),
    (64, 76),
    (87, 95),
    (96, 104),
    (245, 251),
    (390, 396),
    (397, 407),
    (408, 418),
    (419, 429),
    (435, 447),
]
_COLUMN_NAMES = [
    "hip",
    "vmag",
    "ra_deg",
    "dec_deg",
    "pm_ra",
    "pm_dec",
    "color_bv",
    "hd",
    "bd",
    "cod",
    "cpd",
    "spectral_type",
]
_NUMBER_COLUMNS = ("hip", "vmag", "ra_deg", "dec_deg", "pm_ra", "pm_dec", "color_bv", "hd")


@dataclass(frozen=True)
class HipparcosStar:
    """One Hipparcos star, with its position moved to the epoch asked for.

    Attributes
    ----------
    hip : `int`
        The Hipparcos number.
    ra_deg, dec_deg : `float`
        The position at `epoch`, in degrees (ICRS, which agrees with J2000).
    epoch : `float`
        The epoch of the position, as a Julian year.
    pm_ra_mas_per_year, pm_dec_mas_per_year : `float`
        The proper motion in milliarcseconds per year (right ascension
        includes the cosine of the declination); 0 when the catalog has none.
    magnitude : `float` or `None`
        The Johnson V magnitude.
    color_bv : `float` or `None`
        The Johnson B-V color.
    spectral_type : `str`
        The spectral type, empty when none.
    hd : `int` or `None`
        The Henry Draper number.
    durchmusterung_names : `tuple` [`str`]
        The Bonner, Cordoba and Cape Photographic Durchmusterung names the
        star has, written the way SIMBAD writes them (``BD+60 2355``,
        ``CD-45 123``, ``CPD-45 123``).
    separation_arcsec : `float`
        Distance from the search center, in arcseconds (0 outside a search).
    """

    hip: int
    ra_deg: float
    dec_deg: float
    epoch: float
    pm_ra_mas_per_year: float
    pm_dec_mas_per_year: float
    magnitude: float | None
    color_bv: float | None
    spectral_type: str
    hd: int | None
    durchmusterung_names: tuple[str, ...]
    separation_arcsec: float = 0.0


def propagate_position(
    ra_deg: np.ndarray | float,
    dec_deg: np.ndarray | float,
    pm_ra_mas_per_year: np.ndarray | float,
    pm_dec_mas_per_year: np.ndarray | float,
    years: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Move positions along their proper motion.

    The motion is a straight line on the sky. For a few decades and the
    fastest star (about 10 arcseconds per year) the error is well under an
    arcsecond, which is enough to match one catalog to another.

    Parameters
    ----------
    ra_deg, dec_deg : `numpy.ndarray` or `float`
        The positions in degrees.
    pm_ra_mas_per_year : `numpy.ndarray` or `float`
        Proper motion in right ascension, including the cosine of the
        declination, in milliarcseconds per year. NaN counts as 0.
    pm_dec_mas_per_year : `numpy.ndarray` or `float`
        Proper motion in declination, in milliarcseconds per year. NaN
        counts as 0.
    years : `float`
        Time to move, in years (negative moves backward).

    Returns
    -------
    ra_deg, dec_deg : `numpy.ndarray`
        The moved positions, in degrees, right ascension kept in 0 to 360.
    """
    ra = np.asarray(ra_deg, dtype=np.float64)
    dec = np.asarray(dec_deg, dtype=np.float64)
    pm_ra = np.nan_to_num(np.asarray(pm_ra_mas_per_year, dtype=np.float64))
    pm_dec = np.nan_to_num(np.asarray(pm_dec_mas_per_year, dtype=np.float64))
    new_dec = dec + pm_dec * years / MILLIARCSECONDS_PER_DEGREE
    cosine = np.maximum(np.cos(np.radians(dec)), 1e-9)
    new_ra = (ra + pm_ra * years / (MILLIARCSECONDS_PER_DEGREE * cosine)) % 360.0
    return new_ra, new_dec


def separation_arcsec(
    ra_deg: np.ndarray, dec_deg: np.ndarray, center_ra_deg: float, center_dec_deg: float
) -> np.ndarray:
    """Measure the angular distance of positions from a center.

    Parameters
    ----------
    ra_deg, dec_deg : `numpy.ndarray`
        The positions in degrees.
    center_ra_deg, center_dec_deg : `float`
        The center in degrees.

    Returns
    -------
    separations : `numpy.ndarray`
        The distances in arcseconds (haversine formula, which is accurate for
        small angles and across the 0/360 degree edge).
    """
    ra = np.radians(ra_deg)
    dec = np.radians(dec_deg)
    center_ra = np.radians(center_ra_deg)
    center_dec = np.radians(center_dec_deg)
    half_sine_squared = (
        np.sin((dec - center_dec) / 2.0) ** 2
        + np.cos(dec) * np.cos(center_dec) * np.sin((ra - center_ra) / 2.0) ** 2
    )
    return np.degrees(2.0 * np.arcsin(np.sqrt(np.clip(half_sine_squared, 0.0, 1.0)))) * ARCSECONDS_PER_DEGREE


def _durchmusterung_name(prefix: str, text: str) -> str:
    """Write a Durchmusterung designation the way SIMBAD writes it.

    Parameters
    ----------
    prefix : `str`
        ``BD``, ``CD`` or ``CPD``.
    text : `str`
        The catalog field, such as ``+60  2355`` (signed zone, then number).

    Returns
    -------
    name : `str`
        ``BD+60 2355``, or an empty string when the field is blank.
    """
    parts = text.split()
    if len(parts) < 2:
        return ""
    return f"{prefix}{parts[0]} {''.join(parts[1:])}"


class HipparcosCatalog:
    """The Hipparcos stars, indexed for cone searches.

    Parameters
    ----------
    columns : `dict` [`str`, `numpy.ndarray`]
        The cache columns (see `build_hipparcos_columns`).
    notes : `dict`
        The saved counts and the largest proper motion.
    """

    def __init__(self, columns: dict[str, np.ndarray], notes: dict) -> None:
        """Wrap the columns."""
        self.columns = columns
        self.index = SkyIndex.from_arrays(columns)
        self.spectral_types = StringColumn(columns, "spectral_type")
        self.durchmusterung = StringColumn(columns, "durchmusterung")
        self.star_count = int(notes["star_count"])
        self.max_proper_motion_arcsec_per_year = float(notes["max_proper_motion_mas"]) / 1000.0

    def cone(
        self, ra_deg: float, dec_deg: float, radius_arcsec: float, epoch: float = 2000.0
    ) -> list[HipparcosStar]:
        """Find the stars within a radius of a position at an epoch.

        Parameters
        ----------
        ra_deg : `float`
            Right ascension of the center, in degrees.
        dec_deg : `float`
            Declination of the center, in degrees.
        radius_arcsec : `float`
            Search radius in arcseconds.
        epoch : `float`, optional
            The epoch of the center, as a Julian year. Every star is moved
            from 1991.25 to this epoch by its proper motion before the
            distance is measured. Default: 2000.0 (J2000).

        Returns
        -------
        stars : `list` [`HipparcosStar`]
            The stars, nearest first, with positions at `epoch`.
        """
        years = epoch - HIPPARCOS_EPOCH
        # A star can have moved by at most the fastest star's motion times the
        # time, so a search wide by that much cannot miss one.
        reach = radius_arcsec + self.max_proper_motion_arcsec_per_year * abs(years)
        rows, _ = self.index.cone(ra_deg, dec_deg, reach)
        if len(rows) == 0:
            return []
        columns = self.columns
        moved_ra, moved_dec = propagate_position(
            columns["ra"][rows], columns["dec"][rows], columns["pm_ra"][rows], columns["pm_dec"][rows], years
        )
        distances = separation_arcsec(moved_ra, moved_dec, ra_deg, dec_deg)
        inside = np.flatnonzero(distances <= radius_arcsec)
        nearest_first = inside[np.argsort(distances[inside], kind="stable")]
        return [
            self._star(
                int(rows[position]),
                float(moved_ra[position]),
                float(moved_dec[position]),
                epoch,
                float(distances[position]),
            )
            for position in nearest_first
        ]

    def _star(
        self, row: int, ra_deg: float, dec_deg: float, epoch: float, separation: float
    ) -> HipparcosStar:
        """Build the record of one star.

        Parameters
        ----------
        row : `int`
            The star's row in the table.
        ra_deg, dec_deg : `float`
            The star's position at `epoch`.
        epoch : `float`
            The epoch of that position.
        separation : `float`
            Its distance from the search center, in arcseconds.

        Returns
        -------
        star : `HipparcosStar`
            The record.
        """
        columns = self.columns
        magnitude = float(columns["vmag"][row])
        color = float(columns["color_bv"][row])
        hd = int(columns["hd"][row])
        designations = self.durchmusterung[row]
        return HipparcosStar(
            hip=int(columns["hip"][row]),
            ra_deg=ra_deg,
            dec_deg=dec_deg,
            epoch=epoch,
            pm_ra_mas_per_year=float(np.nan_to_num(columns["pm_ra"][row])),
            pm_dec_mas_per_year=float(np.nan_to_num(columns["pm_dec"][row])),
            magnitude=None if np.isnan(magnitude) else round(magnitude, 3),
            color_bv=None if np.isnan(color) else round(color, 3),
            spectral_type=self.spectral_types[row],
            hd=hd if hd > 0 else None,
            durchmusterung_names=tuple(designations.split("|")) if designations else (),
            separation_arcsec=separation,
        )


def build_hipparcos_columns(path: Path) -> tuple[dict[str, np.ndarray], dict]:
    """Parse the file into cache columns.

    Parameters
    ----------
    path : `pathlib.Path`
        The ``hip_main.dat`` file.

    Returns
    -------
    columns : `dict` [`str`, `numpy.ndarray`]
        The sky index arrays, the star values and two packed text columns
        (``spectral_type`` and ``durchmusterung``, names joined by ``|``).
    notes : `dict`
        ``star_count`` and ``max_proper_motion_mas`` (the largest total
        proper motion, used to widen cone searches).
    """
    rows = pd.read_fwf(
        path, colspecs=_COLUMN_SPECS, names=_COLUMN_NAMES, dtype=str, header=None, na_filter=False
    )
    number = {name: pd.to_numeric(rows[name], errors="coerce") for name in _NUMBER_COLUMNS}
    ra = number["ra_deg"].to_numpy(dtype=np.float64)
    dec = number["dec_deg"].to_numpy(dtype=np.float64)
    pm_ra = number["pm_ra"].to_numpy(dtype=np.float32)
    pm_dec = number["pm_dec"].to_numpy(dtype=np.float32)
    columns: dict[str, np.ndarray] = {}
    columns.update(SkyIndex.build(ra, dec).as_arrays())
    columns["ra"] = ra
    columns["dec"] = dec
    columns["pm_ra"] = pm_ra
    columns["pm_dec"] = pm_dec
    columns["vmag"] = number["vmag"].to_numpy(dtype=np.float32)
    columns["color_bv"] = number["color_bv"].to_numpy(dtype=np.float32)
    columns["hip"] = number["hip"].fillna(0).to_numpy(dtype=np.int32)
    columns["hd"] = number["hd"].fillna(0).to_numpy(dtype=np.int32)
    add_packed_strings(columns, "spectral_type", rows["spectral_type"].str.strip().to_numpy())
    designations = [
        "|".join(
            name
            for name in (
                _durchmusterung_name("BD", bd),
                _durchmusterung_name("CD", cod),
                _durchmusterung_name("CPD", cpd),
            )
            if name
        )
        for bd, cod, cpd in zip(rows["bd"], rows["cod"], rows["cpd"], strict=True)
    ]
    add_packed_strings(columns, "durchmusterung", designations)
    total_motion = np.hypot(np.nan_to_num(pm_ra), np.nan_to_num(pm_dec))
    notes = {
        "star_count": len(rows),
        "max_proper_motion_mas": float(total_motion.max()) if len(rows) else 0.0,
    }
    return columns, notes


_loaded: dict[tuple[str, int, int], HipparcosCatalog] = {}
_load_lock = threading.Lock()


def get_hipparcos_catalog(folder: str | Path | None = None) -> HipparcosCatalog | None:
    """Give the Hipparcos catalog, loading it once per process.

    The compact cache is used when it matches the file; otherwise the file is
    parsed and the cache is saved for the next process.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    catalog : `HipparcosCatalog` or `None`
        The catalog, or `None` when the file is not on the disk. A missing
        file is a status, not an error.
    """
    path = Path(folder if folder is not None else catalog_cache_directory()) / HIPPARCOS_RELATIVE_PATH
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    with _load_lock:
        if key in _loaded:
            return _loaded[key]
        cached = read_column_cache(path, CACHE_FORMAT)
        if cached is None:
            logger.warning(
                "The compact cache of %s is not built, so the run builds it now (one time). "
                "The offline catalogs setup command builds it ahead of time.",
                path.name,
            )
            columns, notes = build_hipparcos_columns(path)
            write_column_cache(path, CACHE_FORMAT, columns, notes)
        else:
            columns, notes = cached
        catalog = HipparcosCatalog(columns, notes)
        _loaded[key] = catalog
        return catalog
