"""Purpose: Read the AAVSO International Variable Star Index (VSX) from disk.

Description: VSX lists every star known or suspected to vary, about 10
million of them, most from the Gaia and ZTF surveys. VizieR keeps it as
catalog B/vsx. The file used here is its comma-separated copy,
``vsx_csv.dat`` (about 1 GB), kept at ``vsx/vsx_csv.dat`` in the catalogs
folder. Its first line names the columns (OID, Name, VarFlag, RAdeg, DEdeg,
Type, LimitFlagOnMax, MagMax, MaxUncertaintyFlag, MaxPassband, MinIsAmplitude,
LimitFlagOnMin, MagMin, MinUncertaintyFlag, MinPassband, Epoch,
EpochUncertaintyFlag, LimitFlagOnPeriod, Period, PeriodUncertaintyFlag,
SpectralType), and the meaning of each is in the ``ReadMe`` of B/vsx.

Rows whose variability flag is 2 (constant or non-existing) or 3 (possible
duplicate) are left out when the cache is built; flags 0 (variable) and 1
(suspected variable) are kept and returned in `VariableStar`.

Parsing 10 million rows takes minutes, so the columns are saved in a compact
cache beside the file (`column_cache`) and rebuilt only when the file
changes. The cache is opened as memory maps, so a cone search reads only the
few thousand rows of its declination band. A reader never uses the network;
`get_vsx_catalog` returns `None` when the file is not on the disk.

Catalog values only support comparisons. They never replace a star's own
measured variability.
"""

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from astrometricslib._internal.drivers.local_catalogs.column_cache import (
    CategoryColumn,
    SlicedStringColumn,
    add_category_column,
    add_sliced_strings,
    join_packed_strings,
    pack_strings,
    read_column_cache,
    write_column_cache,
)
from astrometricslib._internal.drivers.local_catalogs.sky_index import SkyIndex
from astrometricslib.foundation.paths import catalog_cache_directory

logger = logging.getLogger(__name__)

VSX_RELATIVE_PATH = "vsx/vsx_csv.dat"
"""Where the file sits inside the catalogs folder."""

CACHE_FORMAT = "vsx-v2"
"""Name and version of the cache layout; change it when the layout changes."""

HEADER_START = "#OID,Name,VarFlag,RAdeg,DEdeg,Type,"
"""How the first line of a valid file begins."""

# VSX variability flags: 0 variable, 1 suspected variable, 2 constant or not
# real, 3 possible duplicate. The last two are not variables.
_KEPT_FLAGS = (0, 1)

_COLUMN_NAMES = [
    "oid",
    "name",
    "flag",
    "ra_deg",
    "dec_deg",
    "type",
    "max_limit",
    "max_mag",
    "max_uncertain",
    "max_band",
    "min_is_amplitude",
    "min_limit",
    "min_mag",
    "min_uncertain",
    "min_band",
    "epoch",
    "epoch_uncertain",
    "period_limit",
    "period",
    "period_uncertain",
    "spectral_type",
]
_TEXT_COLUMNS = ["name", "type", "max_band", "min_band", "spectral_type"]
_CATEGORY_COLUMNS = ["type", "max_band", "min_band", "spectral_type"]
_USED_COLUMNS = [
    "oid",
    "name",
    "flag",
    "ra_deg",
    "dec_deg",
    "type",
    "max_mag",
    "max_band",
    "min_is_amplitude",
    "min_mag",
    "min_band",
    "period",
    "spectral_type",
]
_NUMBER_COLUMNS = ["max_mag", "min_mag", "period"]
_CHUNK_ROWS = 500_000


@dataclass(frozen=True)
class VariableStar:
    """One entry of the variable star index.

    Attributes
    ----------
    oid : `int`
        The index's own identifier (``https://www.aavso.org/vsx/index.php?view=detail.top&oid=``).
    name : `str`
        The variable's name, such as ``gam Cas``.
    variability_flag : `int`
        0 variable, 1 suspected variable.
    ra_deg : `float`
        Right ascension (J2000) in degrees.
    dec_deg : `float`
        Declination (J2000) in degrees.
    variability_type : `str`
        The type code, such as ``GCAS`` or ``EA`` (empty when not given).
    magnitude_maximum : `float` or `None`
        Magnitude at maximum light, or the amplitude when
        ``magnitude_minimum_is_amplitude`` is true.
    maximum_band : `str`
        The band of ``magnitude_maximum``.
    magnitude_minimum : `float` or `None`
        Magnitude at minimum light, or the amplitude.
    minimum_band : `str`
        The band of ``magnitude_minimum``.
    magnitude_minimum_is_amplitude : `bool`
        Whether ``magnitude_minimum`` is an amplitude, not a magnitude.
    period_days : `float` or `None`
        The period in days.
    spectral_type : `str`
        The spectral type in the index (empty when not given).
    separation_arcsec : `float`
        Distance from the search center, in arcseconds (0 outside a search).
    """

    oid: int
    name: str
    variability_flag: int
    ra_deg: float
    dec_deg: float
    variability_type: str
    magnitude_maximum: float | None
    maximum_band: str
    magnitude_minimum: float | None
    minimum_band: str
    magnitude_minimum_is_amplitude: bool
    period_days: float | None
    spectral_type: str
    separation_arcsec: float = 0.0


class VsxCatalog:
    """The variable star index, indexed for cone searches.

    Parameters
    ----------
    columns : `dict` [`str`, `numpy.ndarray`]
        The cache columns (see `build_vsx_columns`).
    notes : `dict`
        The saved counts.
    """

    def __init__(self, columns: dict[str, np.ndarray], notes: dict) -> None:
        """Wrap the columns."""
        self.columns = columns
        self.index = SkyIndex.from_arrays(columns)
        self.text: dict[str, SlicedStringColumn | CategoryColumn] = {
            "name": SlicedStringColumn(columns, "name")
        }
        self.text.update({name: CategoryColumn(columns, name) for name in _CATEGORY_COLUMNS})
        self.row_count = int(notes["row_count"])
        self.star_count = int(notes["star_count"])

    def cone(self, ra_deg: float, dec_deg: float, radius_arcsec: float) -> list[VariableStar]:
        """Find the variables within a radius of a position.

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
        stars : `list` [`VariableStar`]
            The variables, nearest first.
        """
        rows, separations = self.index.cone(ra_deg, dec_deg, radius_arcsec)
        return [
            self._star(int(row), float(separation)) for row, separation in zip(rows, separations, strict=True)
        ]

    def _star(self, row: int, separation_arcsec: float) -> VariableStar:
        """Build the record of one entry.

        Parameters
        ----------
        row : `int`
            The entry's row in the cache.
        separation_arcsec : `float`
            Its distance from the search center.

        Returns
        -------
        star : `VariableStar`
            The record.
        """
        columns = self.columns

        def number(name: str, digits: int | None = 3) -> float | None:
            """Give a number column's value, or `None` when it is blank.

            Magnitudes are stored as 32-bit numbers, so they are rounded to
            the 3 decimals the file gives; a period keeps every digit.

            Parameters
            ----------
            name : `str`
                The column.
            digits : `int` or `None`, optional
                Decimals to keep; `None` keeps them all.

            Returns
            -------
            value : `float` or `None`
                The value.
            """
            value = float(columns[name][row])
            if np.isnan(value):
                return None
            return value if digits is None else round(value, digits)

        return VariableStar(
            oid=int(columns["oid"][row]),
            name=self.text["name"][row],
            variability_flag=int(columns["flag"][row]),
            ra_deg=float(columns["sky_ra_sorted"][row]),
            dec_deg=float(columns["sky_dec_sorted"][row]),
            variability_type=self.text["type"][row],
            magnitude_maximum=number("max_mag"),
            maximum_band=self.text["max_band"][row],
            magnitude_minimum=number("min_mag"),
            minimum_band=self.text["min_band"][row],
            magnitude_minimum_is_amplitude=bool(columns["min_is_amplitude"][row]),
            period_days=number("period", None),
            spectral_type=self.text["spectral_type"][row],
            separation_arcsec=separation_arcsec,
        )


def file_has_vsx_header(path: Path) -> bool:
    """Say whether a file starts like the VSX comma-separated file.

    Parameters
    ----------
    path : `pathlib.Path`
        The file.

    Returns
    -------
    valid : `bool`
        `True` when the first line is the column header.
    """
    try:
        with path.open("r", encoding="utf-8", errors="replace") as source:
            return source.readline().startswith(HEADER_START)
    except OSError:
        return False


def build_vsx_columns(path: Path) -> tuple[dict[str, np.ndarray], dict]:
    """Parse the file in pieces and keep the columns the readers need.

    The rows are put in order of declination, so a cone search reads one
    run of rows. Short text columns (type, bands, spectral type) are kept as
    integer codes; the names are packed into one byte array.

    Parameters
    ----------
    path : `pathlib.Path`
        The ``vsx_csv.dat`` file.

    Returns
    -------
    columns : `dict` [`str`, `numpy.ndarray`]
        The cache columns.
    notes : `dict`
        ``row_count`` (rows read) and ``star_count`` (rows kept).
    """
    numbers: dict[str, list[np.ndarray]] = {
        name: [] for name in ("oid", "flag", "ra", "dec", "min_is_amplitude", *_NUMBER_COLUMNS)
    }
    names: list[tuple[np.ndarray, np.ndarray]] = []
    categories: dict[str, list[pd.Series]] = {name: [] for name in _CATEGORY_COLUMNS}
    total_rows = 0
    reader = pd.read_csv(
        path,
        skiprows=1,
        names=_COLUMN_NAMES,
        usecols=_USED_COLUMNS,
        dtype={"oid": np.int64, "flag": np.int8, "ra_deg": np.float64, "dec_deg": np.float64}
        | dict.fromkeys([*_TEXT_COLUMNS, "min_is_amplitude", *_NUMBER_COLUMNS], str),
        keep_default_na=False,
        chunksize=_CHUNK_ROWS,
        on_bad_lines="skip",
    )
    for chunk in reader:
        total_rows += len(chunk)
        chunk = chunk[
            chunk["flag"].isin(_KEPT_FLAGS) & np.isfinite(chunk["ra_deg"]) & np.isfinite(chunk["dec_deg"])
        ]
        numbers["oid"].append(chunk["oid"].to_numpy(dtype=np.uint32))
        numbers["flag"].append(chunk["flag"].to_numpy(dtype=np.uint8))
        numbers["ra"].append(chunk["ra_deg"].to_numpy(dtype=np.float64))
        numbers["dec"].append(chunk["dec_deg"].to_numpy(dtype=np.float64))
        numbers["min_is_amplitude"].append((chunk["min_is_amplitude"] == "Y").to_numpy(dtype=np.uint8))
        for name in _NUMBER_COLUMNS:
            numbers[name].append(
                pd.to_numeric(chunk[name], errors="coerce").to_numpy(
                    dtype=np.float64 if name == "period" else np.float32
                )
            )
        names.append(pack_strings(chunk["name"].str.strip().to_numpy()))
        for name in _CATEGORY_COLUMNS:
            categories[name].append(chunk[name].str.strip())
    joined = {name: np.concatenate(parts) if parts else np.empty(0) for name, parts in numbers.items()}
    order = np.argsort(joined["dec"], kind="stable")
    columns: dict[str, np.ndarray] = {}
    for name, values in joined.items():
        columns[name] = values[order]
    columns.update(SkyIndex(columns["ra"], columns["dec"], None).as_arrays())
    del columns["ra"], columns["dec"]
    name_blob, name_offsets = join_packed_strings(names)
    add_sliced_strings(columns, "name", name_blob, name_offsets, order)
    for name, parts in categories.items():
        add_category_column(columns, name, parts, order)
    return columns, {"row_count": int(total_rows), "star_count": len(order)}


_loaded: dict[tuple[str, int, int], VsxCatalog] = {}
_load_lock = threading.Lock()


def get_vsx_catalog(folder: str | Path | None = None) -> VsxCatalog | None:
    """Give the variable star index, opening it once per process.

    The compact cache is used when it matches the file; otherwise the file is
    parsed (a few minutes) and the cache is saved for the next process.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    catalog : `VsxCatalog` or `None`
        The catalog, or `None` when the file is not on the disk. A missing
        file is a status, not an error.
    """
    path = Path(folder if folder is not None else catalog_cache_directory()) / VSX_RELATIVE_PATH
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
                "The compact cache of %s is not built, so the run builds it now (one time, a few minutes). "
                "The offline catalogs setup command builds it ahead of time.",
                path.name,
            )
            columns, notes = build_vsx_columns(path)
            write_column_cache(path, CACHE_FORMAT, columns, notes)
        else:
            columns, notes = cached
        catalog = VsxCatalog(columns, notes)
        _loaded[key] = catalog
        return catalog
