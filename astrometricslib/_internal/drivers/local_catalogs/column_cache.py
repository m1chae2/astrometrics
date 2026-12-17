"""Purpose: Save a parsed catalog as a compact cache beside its source file.

Description: Reading a million-row text catalog takes seconds to minutes.
`write_column_cache` saves the parsed columns as plain ``.npy`` files in a
folder named ``<source file>.cache`` next to the source. `read_column_cache`
opens them as memory maps, so a later process starts in a fraction of a second
and the operating system loads only the pages a search touches. The cache
remembers the size and modification time of the source file; when either
changes, `read_column_cache` returns `None` and the caller rebuilds it. The
cache holds only data that the source file can make again, so it is safe to
delete. Text columns are packed into one byte array plus offsets
(`pack_strings`, `StringColumn`).
"""

import json
import logging
import os
import shutil
from collections.abc import Iterable, Sequence
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

META_FILE_NAME = "meta.json"


def cache_folder(source: Path) -> Path:
    """Give the cache folder of a source file.

    Parameters
    ----------
    source : `pathlib.Path`
        The catalog file.

    Returns
    -------
    folder : `pathlib.Path`
        ``<source file name>.cache`` in the same folder.
    """
    return source.with_name(source.name + ".cache")


def read_column_cache(source: Path, format_name: str) -> tuple[dict[str, np.ndarray], dict] | None:
    """Open the cache of a source file if it is still current.

    Parameters
    ----------
    source : `pathlib.Path`
        The catalog file.
    format_name : `str`
        Name and version of the reader's cache layout. A cache made with
        another name is stale.

    Returns
    -------
    cache : `tuple` or `None`
        The columns (memory maps) and the saved notes, or `None` when there
        is no cache, it was made from a different file or layout, or it is
        damaged.
    """
    folder = cache_folder(source)
    try:
        notes = json.loads((folder / META_FILE_NAME).read_text(encoding="utf-8"))
        stat = source.stat()
        if (
            notes.get("format") != format_name
            or notes.get("source_size") != stat.st_size
            or notes.get("source_mtime_ns") != stat.st_mtime_ns
        ):
            return None
        columns = {name: _open_array(folder / f"{name}.npy") for name in notes["columns"]}
    except OSError, ValueError, KeyError:
        return None
    return columns, notes


def _open_array(path: Path) -> np.ndarray:
    """Open one saved array as a memory map, or read it if it is empty.

    Parameters
    ----------
    path : `pathlib.Path`
        The ``.npy`` file.

    Returns
    -------
    array : `numpy.ndarray`
        The array.
    """
    try:
        return np.load(path, mmap_mode="r", allow_pickle=False)
    except ValueError:
        # A memory map of an empty array is refused; an empty array is cheap.
        return np.load(path, allow_pickle=False)


def write_column_cache(source: Path, format_name: str, columns: dict[str, np.ndarray], notes: dict) -> bool:
    """Save parsed columns beside the source file.

    The files are written to a temporary folder that replaces the old cache
    in one step, so a reader never sees half a cache. A folder that cannot be
    written is not an error: the caller keeps the columns in memory.

    Parameters
    ----------
    source : `pathlib.Path`
        The catalog file the columns came from.
    format_name : `str`
        Name and version of the reader's cache layout.
    columns : `dict` [`str`, `numpy.ndarray`]
        The columns by name.
    notes : `dict`
        Extra values to keep, such as row counts (must be JSON text).

    Returns
    -------
    written : `bool`
        `True` if the cache is now on the disk.
    """
    folder = cache_folder(source)
    temporary = folder.with_name(f"{folder.name}.tmp{os.getpid()}")
    try:
        stat = source.stat()
        shutil.rmtree(temporary, ignore_errors=True)
        temporary.mkdir(parents=True)
        for name, array in columns.items():
            np.save(temporary / f"{name}.npy", np.ascontiguousarray(array), allow_pickle=False)
        saved = dict(notes)
        saved.update(
            format=format_name,
            source_size=stat.st_size,
            source_mtime_ns=stat.st_mtime_ns,
            columns=sorted(columns),
        )
        (temporary / META_FILE_NAME).write_text(json.dumps(saved), encoding="utf-8")
        shutil.rmtree(folder, ignore_errors=True)
        os.replace(temporary, folder)
    except OSError as error:
        logger.warning("Could not save the cache of %s (%s); it is kept in memory only.", source.name, error)
        shutil.rmtree(temporary, ignore_errors=True)
        return False
    return True


def pack_strings(strings: Iterable[str]) -> tuple[np.ndarray, np.ndarray]:
    """Pack text values into one byte array and a list of offsets.

    Parameters
    ----------
    strings : `~collections.abc.Iterable` [`str`]
        The values, one per catalog row.

    Returns
    -------
    blob : `numpy.ndarray`
        All the values as UTF-8 bytes, end to end.
    offsets : `numpy.ndarray`
        Row ``i`` is ``blob[offsets[i]:offsets[i + 1]]``.
    """
    encoded = [value.encode("utf-8") for value in strings]
    lengths = np.fromiter((len(value) for value in encoded), dtype=np.int64, count=len(encoded))
    offsets = np.concatenate(([0], np.cumsum(lengths))).astype(np.int64)
    return np.frombuffer(b"".join(encoded), dtype=np.uint8), offsets


def join_packed_strings(parts: Sequence[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    """Join several packed text columns end to end.

    Parameters
    ----------
    parts : `~collections.abc.Sequence` [`tuple`]
        Pairs of ``(blob, offsets)`` from `pack_strings`, in row order.

    Returns
    -------
    blob : `numpy.ndarray`
        The joined bytes.
    offsets : `numpy.ndarray`
        The joined offsets.
    """
    if not parts:
        return pack_strings([])
    blob = np.concatenate([part[0] for part in parts])
    shifted = []
    start = 0
    for index, (part_blob, part_offsets) in enumerate(parts):
        shifted.append(part_offsets[:-1] + start if index < len(parts) - 1 else part_offsets + start)
        start += len(part_blob)
    return blob, np.concatenate(shifted).astype(np.int64)


class StringColumn:
    """A packed text column, read one row at a time.

    Parameters
    ----------
    columns : `dict` [`str`, `numpy.ndarray`]
        The cache columns.
    name : `str`
        Start of the column's two array names, ``<name>_blob`` and
        ``<name>_offsets``.
    """

    def __init__(self, columns: dict[str, np.ndarray], name: str) -> None:
        """Pick the two arrays out of the cache."""
        self.blob = columns[f"{name}_blob"]
        self.offsets = columns[f"{name}_offsets"]

    def __getitem__(self, row: int) -> str:
        """Give the text of one row.

        Parameters
        ----------
        row : `int`
            The catalog row.

        Returns
        -------
        text : `str`
            The value.
        """
        return bytes(self.blob[self.offsets[row] : self.offsets[row + 1]]).decode("utf-8")


def add_packed_strings(columns: dict[str, np.ndarray], name: str, strings: Iterable[str]) -> None:
    """Pack text values and add them to a dictionary of cache columns.

    Parameters
    ----------
    columns : `dict` [`str`, `numpy.ndarray`]
        The columns to add to.
    name : `str`
        Start of the two array names.
    strings : `~collections.abc.Iterable` [`str`]
        The values, one per row.
    """
    columns[f"{name}_blob"], columns[f"{name}_offsets"] = pack_strings(strings)


class SlicedStringColumn:
    """A packed text column whose rows are slices of one byte array.

    Unlike `StringColumn`, the rows need not be in the order of the bytes, so
    a catalog can be sorted without moving the text.

    Parameters
    ----------
    columns : `dict` [`str`, `numpy.ndarray`]
        The cache columns.
    name : `str`
        Start of the three array names: ``<name>_blob`` (the bytes),
        ``<name>_starts`` (where each row's text begins) and
        ``<name>_lengths`` (its length in bytes).
    """

    def __init__(self, columns: dict[str, np.ndarray], name: str) -> None:
        """Pick the three arrays out of the cache."""
        self.blob = columns[f"{name}_blob"]
        self.starts = columns[f"{name}_starts"]
        self.lengths = columns[f"{name}_lengths"]

    def __getitem__(self, row: int) -> str:
        """Give the text of one row.

        Parameters
        ----------
        row : `int`
            The catalog row.

        Returns
        -------
        text : `str`
            The value.
        """
        start = int(self.starts[row])
        return bytes(self.blob[start : start + int(self.lengths[row])]).decode("utf-8")


def add_sliced_strings(
    columns: dict[str, np.ndarray], name: str, blob: np.ndarray, offsets: np.ndarray, order: np.ndarray
) -> None:
    """Add a packed text column, with its rows put in a new order.

    Parameters
    ----------
    columns : `dict` [`str`, `numpy.ndarray`]
        The columns to add to.
    name : `str`
        Start of the three array names (see `SlicedStringColumn`).
    blob : `numpy.ndarray`
        The packed bytes from `pack_strings` or `join_packed_strings`.
    offsets : `numpy.ndarray`
        The packed offsets.
    order : `numpy.ndarray`
        The old row number of each new row.
    """
    columns[f"{name}_blob"] = blob
    columns[f"{name}_starts"] = offsets[:-1][order].astype(np.uint32)
    columns[f"{name}_lengths"] = np.diff(offsets)[order].astype(np.uint16)


class CategoryColumn:
    """A text column with few distinct values, kept as small integer codes.

    Parameters
    ----------
    columns : `dict` [`str`, `numpy.ndarray`]
        The cache columns.
    name : `str`
        Start of the array names: ``<name>_codes`` and the packed table
        ``<name>_table``.
    """

    def __init__(self, columns: dict[str, np.ndarray], name: str) -> None:
        """Pick the arrays out of the cache."""
        self.codes = columns[f"{name}_codes"]
        self.table = StringColumn(columns, f"{name}_table")

    def __getitem__(self, row: int) -> str:
        """Give the text of one row.

        Parameters
        ----------
        row : `int`
            The catalog row.

        Returns
        -------
        text : `str`
            The value.
        """
        return self.table[int(self.codes[row])]


def add_category_column(
    columns: dict[str, np.ndarray], name: str, parts: Sequence[pd.Series], order: np.ndarray
) -> None:
    """Add a text column as integer codes, with its rows put in a new order.

    Parameters
    ----------
    columns : `dict` [`str`, `numpy.ndarray`]
        The columns to add to.
    name : `str`
        Start of the array names (see `CategoryColumn`).
    parts : `~collections.abc.Sequence` [`pandas.Series`]
        The values, in pieces that follow each other in the old row order.
    order : `numpy.ndarray`
        The old row number of each new row.
    """
    categorical = pd.api.types.union_categoricals([part.astype("category").array for part in parts])
    code_type = np.uint16 if len(categorical.categories) < np.iinfo(np.uint16).max else np.uint32
    columns[f"{name}_codes"] = np.asarray(categorical.codes)[order].astype(code_type)
    columns[f"{name}_table_blob"], columns[f"{name}_table_offsets"] = pack_strings(categorical.categories)
