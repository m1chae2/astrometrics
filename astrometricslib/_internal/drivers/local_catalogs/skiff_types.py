"""Purpose: Read Skiff's catalog of MK spectral types from the local disk.

Description: The file is VizieR catalog B/mk (Skiff, "General Catalogue of
Stellar Spectral Classifications"), kept at ``skiff/mktypes.dat`` in the
catalogs folder. It has one row per published classification, so a star has
many rows: gam Cas has dozens. Its layout is the ``ReadMe`` of that catalog
(bytes 1-19 bibcode, 22-48 name, 50-60 right ascension as hours, minutes and
seconds, 62-72 declination, 76-80 magnitude, 81-82 its band, 83 ``+`` for an
MK standard, 84-109 spectral type).

Rows are grouped into stars by position, and one spectral type is chosen for
each star by this rule: the newest row that is an MK standard (the flag in
byte 83), else the newest row whose type has a luminosity class, else the
newest row. "Newest" is the year in the first four characters of the bibcode;
between two rows of one year, the one later in the file wins. The catalog's
V magnitude is the one on a V-band row, else the first magnitude of the star.
The names from every row (Bayer, HD, BD and so on) are kept for each star.

Parsing a million rows takes about 30 seconds, so the grouped stars are saved
in a compact cache beside the file (`column_cache`) and rebuilt only when the
file changes. A reader never uses the network; `get_skiff_catalog` returns
`None` when the file is not on the disk.

This catalog supplies a comparison type only. It never replaces a star's own
measured type.
"""

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from astrometricslib._internal.drivers.local_catalogs.column_cache import (
    StringColumn,
    add_packed_strings,
    read_column_cache,
    write_column_cache,
)
from astrometricslib._internal.drivers.local_catalogs.sky_index import ARCSECONDS_PER_DEGREE, SkyIndex
from astrometricslib.foundation.paths import catalog_cache_directory

logger = logging.getLogger(__name__)

SKIFF_RELATIVE_PATH = "skiff/mktypes.dat"
"""Where the file sits inside the catalogs folder."""

CACHE_FORMAT = "skiff-stars-v1"
"""Name and version of the cache layout; change it when the layout changes."""

# Two rows are the same star when their positions differ by at most this much.
# The file gives right ascension to 0.01 s of time (0.15 arcsec at the
# equator) and declination to 0.1 arcsec. Two roundings of one true position
# differ by at most one step in each, which is under 0.2 arcsec. A wider radius
# would also join the two stars of a close double, which the catalog lists
# apart.
SAME_STAR_RADIUS_ARCSEC = 0.2

# The most names kept for one star. The worst star in the file has a few dozen
# names; Bayer, HD, BD, HR and the common catalog names are among the first.
MAXIMUM_NAMES_PER_STAR = 24

_COLUMN_SPECS = [
    (0, 19),  # bibcode
    (21, 48),  # name
    (49, 51),  # right ascension, hours
    (52, 54),  # minutes
    (55, 60),  # seconds
    (61, 62),  # declination sign
    (62, 64),  # degrees
    (65, 67),  # arcminutes
    (68, 72),  # arcseconds
    (75, 80),  # magnitude
    (80, 82),  # magnitude band
    (82, 83),  # "+" for an MK standard
    (83, 109),  # spectral type
]
_COLUMN_NAMES = [
    "bibcode",
    "name",
    "ra_hours",
    "ra_minutes",
    "ra_seconds",
    "dec_sign",
    "dec_degrees",
    "dec_arcminutes",
    "dec_arcseconds",
    "magnitude",
    "band",
    "standard_flag",
    "spectral_type",
]

# A spectral type has a luminosity class when, after the letter class and its
# digits (O, B, A, F, G, K, M, L, T, C, S, R, N, W; "sd" and similar prefixes
# allowed), a Roman numeral 0, I, Ia, Iab, Ib, II, III, IV, V, VI or VII
# follows. Longer numerals are listed first so that "IV" is not read as "I".
# The digits are matched possessively so that the "0" of "B0ne" is not read as
# class 0.
_LUMINOSITY_CLASS_PATTERN = (
    r"^[a-z]{0,3}[OBAFGKMLTCSRNW]\d*+(?:\.\d++)?+[\s:()/+-]*+(?:Iab|Ia|Ib|III|II|IV|VII|VI|V|I|0)"
)

_CHUNK_ROWS = 200_000


@dataclass(frozen=True)
class SkiffStar:
    """One star of the Skiff catalog, with the one type chosen for it.

    Attributes
    ----------
    ra_deg : `float`
        Right ascension (J2000) in degrees.
    dec_deg : `float`
        Declination (J2000) in degrees.
    names : `tuple` [`str`]
        Every name the catalog's rows use for the star, such as ``gam Cas``
        and ``HD 5394``, in file order.
    spectral_type : `str`
        The chosen type, such as ``B0IV``; empty when no row has one.
    spectral_type_bibcode : `str`
        The publication of the chosen row.
    spectral_type_year : `int`
        The publication year of the chosen row (0 if unknown).
    is_mk_standard : `bool`
        Whether the chosen row is marked as an MK standard.
    has_luminosity_class : `bool`
        Whether the chosen type has a luminosity class.
    magnitude : `float` or `None`
        The catalog's magnitude, V band when there is one.
    magnitude_band : `str`
        The band of that magnitude (empty when none).
    row_count : `int`
        How many rows the star has in the file.
    separation_arcsec : `float`
        Distance from the search center, in arcseconds (0 outside a search).
    """

    ra_deg: float
    dec_deg: float
    names: tuple[str, ...]
    spectral_type: str
    spectral_type_bibcode: str
    spectral_type_year: int
    is_mk_standard: bool
    has_luminosity_class: bool
    magnitude: float | None
    magnitude_band: str
    row_count: int
    separation_arcsec: float = 0.0


class SkiffCatalog:
    """The grouped stars of the Skiff file, indexed for cone searches.

    Parameters
    ----------
    columns : `dict` [`str`, `numpy.ndarray`]
        The cache columns (see `build_skiff_columns`).
    notes : `dict`
        The saved counts.
    """

    def __init__(self, columns: dict[str, np.ndarray], notes: dict) -> None:
        """Wrap the columns."""
        self.columns = columns
        self.index = SkyIndex.from_arrays(columns)
        self.names = StringColumn(columns, "names")
        self.spectral_types = StringColumn(columns, "spectral_type")
        self.bibcodes = StringColumn(columns, "bibcode")
        self.bands = StringColumn(columns, "band")
        self.star_count = int(notes["star_count"])
        self.row_count = int(notes["row_count"])

    def cone(self, ra_deg: float, dec_deg: float, radius_arcsec: float) -> list[SkiffStar]:
        """Find the stars within a radius of a position.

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
        stars : `list` [`SkiffStar`]
            The stars, nearest first.
        """
        rows, separations = self.index.cone(ra_deg, dec_deg, radius_arcsec)
        return [
            self._star(int(row), float(separation)) for row, separation in zip(rows, separations, strict=True)
        ]

    def _star(self, row: int, separation_arcsec: float) -> SkiffStar:
        """Build the record of one star.

        Parameters
        ----------
        row : `int`
            The star's row in the grouped table.
        separation_arcsec : `float`
            Its distance from the search center.

        Returns
        -------
        star : `SkiffStar`
            The record.
        """
        columns = self.columns
        magnitude = round(float(columns["magnitude"][row]), 3)
        names = self.names[row]
        return SkiffStar(
            ra_deg=float(columns["ra"][row]),
            dec_deg=float(columns["dec"][row]),
            names=tuple(names.split("|")) if names else (),
            spectral_type=self.spectral_types[row],
            spectral_type_bibcode=self.bibcodes[row],
            spectral_type_year=int(columns["year"][row]),
            is_mk_standard=bool(columns["is_standard"][row]),
            has_luminosity_class=bool(columns["has_class"][row]),
            magnitude=None if np.isnan(magnitude) else magnitude,
            magnitude_band=self.bands[row],
            row_count=int(columns["row_count"][row]),
            separation_arcsec=separation_arcsec,
        )


def _read_rows(path: Path) -> pd.DataFrame:
    """Read the fixed-width file into a table of text and numbers.

    Parameters
    ----------
    path : `pathlib.Path`
        The ``mktypes.dat`` file.

    Returns
    -------
    rows : `pandas.DataFrame`
        One row per file row, with ``ra_deg`` and ``dec_deg`` added (NaN
        where the position is missing) and ``year`` from the bibcode.
    """
    rows = pd.read_fwf(
        path, colspecs=_COLUMN_SPECS, names=_COLUMN_NAMES, dtype=str, header=None, na_filter=False
    )
    number = {
        name: pd.to_numeric(rows[name], errors="coerce")
        for name in (
            "ra_hours",
            "ra_minutes",
            "ra_seconds",
            "dec_degrees",
            "dec_arcminutes",
            "dec_arcseconds",
            "magnitude",
        )
    }
    rows["ra_deg"] = (number["ra_hours"] + number["ra_minutes"] / 60.0 + number["ra_seconds"] / 3600.0) * 15.0
    declination_magnitude = (
        number["dec_degrees"] + number["dec_arcminutes"] / 60.0 + number["dec_arcseconds"] / 3600.0
    )
    rows["dec_deg"] = declination_magnitude * np.where(rows["dec_sign"] == "-", -1.0, 1.0)
    rows["magnitude_value"] = number["magnitude"]
    rows["year"] = pd.to_numeric(rows["bibcode"].str[:4], errors="coerce").fillna(0).astype(np.int64)
    rows["name"] = rows["name"].str.strip()
    rows["spectral_type"] = rows["spectral_type"].str.strip()
    return rows


def _star_numbers(rows: pd.DataFrame) -> np.ndarray:
    """Give each row the number of its star.

    Rows within `SAME_STAR_RADIUS_ARCSEC` of each other share a number.

    Parameters
    ----------
    rows : `pandas.DataFrame`
        The table from `_read_rows`, with finite ``ra_deg`` and ``dec_deg``.

    Returns
    -------
    star_number : `numpy.ndarray`
        One integer per row; equal numbers mean the same star.
    """
    position_codes = pd.factorize(
        rows["ra_deg"].round(7).astype(str) + "/" + rows["dec_deg"].round(7).astype(str)
    )[0]
    first_row_of_position = np.unique(position_codes, return_index=True)[1]
    ra = np.radians(rows["ra_deg"].to_numpy()[first_row_of_position])
    dec = np.radians(rows["dec_deg"].to_numpy()[first_row_of_position])
    points = np.column_stack((np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)))
    pairs = np.array(
        sorted(cKDTree(points).query_pairs(np.radians(SAME_STAR_RADIUS_ARCSEC / ARCSECONDS_PER_DEGREE)))
    )
    count = len(points)
    if len(pairs):
        graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(count, count))
        star_of_position = connected_components(graph, directed=False)[1]
    else:
        star_of_position = np.arange(count)
    return star_of_position[position_codes]


def build_skiff_columns(path: Path) -> tuple[dict[str, np.ndarray], dict]:
    """Parse the file and group it into stars.

    Parameters
    ----------
    path : `pathlib.Path`
        The ``mktypes.dat`` file.

    Returns
    -------
    columns : `dict` [`str`, `numpy.ndarray`]
        One entry per star, sorted by declination in the index and given
        by the star's row in the grouped table in the other columns.
    notes : `dict`
        ``row_count`` (rows read) and ``star_count``.
    """
    rows = _read_rows(path)
    total_rows = len(rows)
    rows = rows[np.isfinite(rows["ra_deg"]) & np.isfinite(rows["dec_deg"])].reset_index(drop=True)
    rows["star"] = _star_numbers(rows)
    rows["file_order"] = np.arange(len(rows))
    rows["is_standard"] = rows["standard_flag"] == "+"
    rows["has_class"] = rows["spectral_type"].str.contains(_LUMINOSITY_CLASS_PATTERN, regex=True)
    has_type = rows["spectral_type"] != ""
    # Tier of a row when the type is chosen: 3 standard, 2 with a class, 1 any
    # type, 0 no type. Within a tier the newest year wins, then the later row.
    rows["tier"] = np.where(has_type, np.where(rows["is_standard"], 3, np.where(rows["has_class"], 2, 1)), 0)
    best_type_order = np.lexsort((rows["file_order"], rows["year"], rows["tier"], rows["star"]))
    best_type_rows = (
        rows.iloc[best_type_order].drop_duplicates("star", keep="last").set_index("star").sort_index()
    )
    # Magnitude: a V-band row first; a row with no magnitude never wins.
    has_magnitude = rows["magnitude_value"].notna()
    magnitude_rank = np.where(has_magnitude, np.where(rows["band"] == "V", 2, 1), 0)
    best_magnitude_order = np.lexsort((-rows["file_order"], magnitude_rank, rows["star"]))
    best_magnitude_rows = (
        rows.iloc[best_magnitude_order].drop_duplicates("star", keep="last").set_index("star").sort_index()
    )
    first_rows = rows.drop_duplicates("star", keep="first").set_index("star").sort_index()
    distinct_names = (
        rows[rows["name"] != ""]
        .drop_duplicates(["star", "name"])
        .groupby("star")
        .head(MAXIMUM_NAMES_PER_STAR)
    )
    names_by_star = (
        distinct_names.groupby("star")["name"].agg("|".join).reindex(first_rows.index, fill_value="")
    )
    row_counts = rows.groupby("star").size().reindex(first_rows.index)

    columns: dict[str, np.ndarray] = {}
    ra = first_rows["ra_deg"].to_numpy(dtype=np.float64)
    dec = first_rows["dec_deg"].to_numpy(dtype=np.float64)
    columns.update(SkyIndex.build(ra, dec).as_arrays())
    columns["ra"] = ra
    columns["dec"] = dec
    columns["year"] = best_type_rows["year"].where(best_type_rows["tier"] > 0, 0).to_numpy(dtype=np.int16)
    columns["is_standard"] = (best_type_rows["is_standard"] & (best_type_rows["tier"] > 0)).to_numpy(
        dtype=np.uint8
    )
    columns["has_class"] = (best_type_rows["has_class"] & (best_type_rows["tier"] > 0)).to_numpy(
        dtype=np.uint8
    )
    columns["magnitude"] = best_magnitude_rows["magnitude_value"].to_numpy(dtype=np.float32)
    columns["row_count"] = row_counts.to_numpy(dtype=np.int32)
    typed = best_type_rows["tier"] > 0
    add_packed_strings(columns, "names", names_by_star.to_numpy())
    add_packed_strings(columns, "spectral_type", best_type_rows["spectral_type"].where(typed, "").to_numpy())
    add_packed_strings(columns, "bibcode", best_type_rows["bibcode"].where(typed, "").str.strip().to_numpy())
    has_value = best_magnitude_rows["magnitude_value"].notna()
    add_packed_strings(
        columns, "band", best_magnitude_rows["band"].where(has_value, "").str.strip().to_numpy()
    )
    return columns, {"row_count": int(total_rows), "star_count": len(first_rows)}


_loaded: dict[tuple[str, int, int], SkiffCatalog] = {}
_load_lock = threading.Lock()


def get_skiff_catalog(folder: str | Path | None = None) -> SkiffCatalog | None:
    """Give the Skiff catalog, loading it once per process.

    The compact cache is used when it matches the file; otherwise the file is
    parsed (about 30 seconds) and the cache is saved for the next process.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    catalog : `SkiffCatalog` or `None`
        The catalog, or `None` when the file is not on the disk. A missing
        file is a status, not an error.
    """
    path = Path(folder if folder is not None else catalog_cache_directory()) / SKIFF_RELATIVE_PATH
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
                "The compact cache of %s is not built, so the run builds it now (one time, about 30 s). "
                "The offline catalogs setup command builds it ahead of time.",
                path.name,
            )
            columns, notes = build_skiff_columns(path)
            write_column_cache(path, CACHE_FORMAT, columns, notes)
        else:
            columns, notes = cached
        catalog = SkiffCatalog(columns, notes)
        _loaded[key] = catalog
        return catalog
