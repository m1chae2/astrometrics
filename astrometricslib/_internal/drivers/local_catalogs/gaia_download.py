"""Purpose: Download the local Gaia DR3 catalog from STScI's public copy.

Description: STScI (the institute that runs the Hubble archive) keeps a copy
of the Gaia DR3 star table on Amazon S3, open to everyone. It is cut into
about 2,000 Parquet files, one for each piece of sky (the "HATS" layout:
``Norder=k/.../Npix=p.parquet`` holds HEALPix pixel ``p`` of level ``k``). A
Parquet file stores its values column by column, and its last bytes say where
each column is. So this module downloads only the ten columns the catalog
needs, about a tenth of each file, by asking for byte ranges.

The files are kept when they reach north of the catalog's declination limit.
From each, the stars brighter than the magnitude limit are written to the
catalog file (see `gaia_catalog`), one source file in one transaction, so a
download that stops can go on later. Every request goes through the
outside-service gateway. A request that fails is tried again after growing
pauses, and the download stops after several files in a row could not be read.

Reading Parquet needs the package ``pyarrow``, which only this module uses.
It is not a dependency of the project: the app must not have it (with lazy
imports on, ``pandas`` then fails to import), so the download runs in a
temporary environment of its own (see ``set_up_gaia_catalog``). Its imports
here stay inside the functions.
"""

import html
import io
import logging
import re
import shutil
import threading
import time
import urllib.parse
from collections.abc import Callable, Collection, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import filelock
import numpy as np

from astrometricslib._internal.drivers import outside_services
from astrometricslib._internal.drivers.local_catalogs import gaia_catalog
from astrometricslib._internal.drivers.sky_tiles import healpix_pixels_of_points
from astrometricslib.exceptions import ConflictError
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.offline import OfflineModeError

logger = logging.getLogger(__name__)

SOURCE_HOST_URL = "https://stpubdata.s3.amazonaws.com"
SOURCE_PREFIX = "gaia/gaia_dr3/public/hats/gaia/dataset/"
SOURCE_URL = f"{SOURCE_HOST_URL}/{SOURCE_PREFIX}"

COLUMNS = (
    "source_id",
    "ra",
    "dec",
    "phot_g_mean_mag",
    "bp_rp",
    "pmra",
    "pmdec",
    "ag_gspphot",
    "ebpminrp_gspphot",
    "phot_variable_flag",
)
"""The columns downloaded, of the 150 or so each file has."""

FOOTER_GUESS_BYTES = 256 * 1024
"""How much of a file's end is read first, to find where the columns are."""

MERGE_GAP_BYTES = 64 * 1024
"""Two wanted columns closer than this are fetched in one request."""

DECLINATION_MARGIN_DEG = 1.0
"""Stars this far south of the limit are kept too, so that every sky tile that
reaches north of the limit is whole (a tile is less than 1 degree tall)."""

_NORTHERN_SAMPLE_STEP_DEG = 0.1
"""Spacing of the points that find the tiles north of the limit."""

DEFAULT_WORKERS = 4
"""Files downloaded at the same time."""

RETRY_PAUSES_SECONDS = (10.0, 30.0, 90.0, 300.0, 900.0)
"""Waits before each repeat of a request that failed (22 minutes in all)."""

FAILED_FILES_IN_A_ROW_LIMIT = 3
"""The download stops after this many files in a row could not be read."""

EXPECTED_STORED_BYTES = 15_000_000_000
"""The most the whole catalog is expected to take on the disk."""

SPARE_DISK_BYTES = 5_000_000_000
"""Space that must stay free beyond the catalog, to start a download."""

MINIMUM_FREE_BYTES = 3_000_000_000
"""The download stops when less than this is free."""

Fetch = Callable[[str, "tuple[int, int] | None"], bytes]
"""Reads an address, or the bytes from the first to the last one given."""

_FILE_NAME = re.compile(r"Norder=(\d+)/Dir=\d+/Npix=(\d+)\.parquet$")
_LISTED_FILE = re.compile(r"<Contents><Key>([^<]+)</Key>.*?<Size>(\d+)</Size>", re.DOTALL)
_NEXT_PAGE = re.compile(r"<NextContinuationToken>([^<]+)</NextContinuationToken>")


class _StoppedError(Exception):
    """The download is stopping, so a worker gives up its file."""


@dataclass(frozen=True)
class FileOutcome:
    """What became of one source file.

    Attributes
    ----------
    name : `str`
        The source file.
    stars : `int`
        Stars stored from it.
    error : `str`
        Why it could not be read; empty when it was stored.
    state : `~gaia_catalog.CatalogState`
        The whole download after this file.
    expected_fetched_bytes : `int`
        The estimated download for the whole catalog.
    seconds_left : `float` or `None`
        The estimated time for the files still wanted in this run.
    bytes_per_second : `float`
        The average download speed of this run.
    """

    name: str
    stars: int
    error: str
    state: gaia_catalog.CatalogState
    expected_fetched_bytes: int
    seconds_left: float | None
    bytes_per_second: float


@dataclass(frozen=True)
class DownloadSummary:
    """What one run of the download did.

    Attributes
    ----------
    stored : `int`
        Source files stored in this run.
    failed : `tuple` [`str`]
        Source files that could not be read.
    stopped_reason : `str`
        Why the run ended before all its files were done; empty otherwise.
    state : `~gaia_catalog.CatalogState`
        The catalog after the run.
    seconds : `float`
        How long the run took.
    """

    stored: int
    failed: tuple[str, ...]
    stopped_reason: str
    state: gaia_catalog.CatalogState
    seconds: float


class _FetchedRanges(io.RawIOBase):
    """A read-only file of which only some byte ranges are in memory.

    Parameters
    ----------
    size : `int`
        The size of the whole file.
    parts : `list` [`tuple` [`int`, `bytes`]]
        The ranges held: where each starts and its bytes.
    """

    def __init__(self, size: int, parts: list[tuple[int, bytes]]) -> None:
        """Keep the ranges and start at the first byte."""
        super().__init__()
        self._size = size
        self._parts = parts
        self._position = 0

    def readable(self) -> bool:
        """Say that the file can be read.

        Returns
        -------
        readable : `bool`
            Always `True`.
        """
        return True

    def seekable(self) -> bool:
        """Say that the file can be read from any place.

        Returns
        -------
        seekable : `bool`
            Always `True`.
        """
        return True

    def tell(self) -> int:
        """Give the place the next read starts at.

        Returns
        -------
        position : `int`
            Bytes from the start.
        """
        return self._position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        """Move the place the next read starts at.

        Parameters
        ----------
        offset : `int`
            Bytes from the point `whence` names.
        whence : `int`, optional
            The start, the present place or the end of the file.

        Returns
        -------
        position : `int`
            The new place.
        """
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self._position, io.SEEK_END: self._size}[whence]
        self._position = base + offset
        return self._position

    def read(self, size: int = -1) -> bytes:
        """Read from the present place.

        Parameters
        ----------
        size : `int`, optional
            How many bytes; all up to the end of the range held otherwise.

        Returns
        -------
        content : `bytes`
            The bytes.

        Raises
        ------
        OSError
            If the place is not in a range that was downloaded.
        """
        for start, content in self._parts:
            if start <= self._position < start + len(content):
                offset = self._position - start
                wanted = content[offset:] if size < 0 else content[offset : offset + size]
                self._position += len(wanted)
                return wanted
        if self._position >= self._size:
            return b""
        raise OSError(f"Byte {self._position} was not downloaded.")


def file_url(name: str) -> str:
    """Give the address of a source file.

    Parameters
    ----------
    name : `str`
        The file, such as ``"Norder=3/Dir=0/Npix=641.parquet"``.

    Returns
    -------
    url : `str`
        The address.
    """
    return SOURCE_URL + name


def _order_and_pixel(name: str) -> tuple[int, int]:
    """Read the piece of sky a source file holds from its name.

    Parameters
    ----------
    name : `str`
        The file.

    Returns
    -------
    order, pixel : `tuple` [`int`, `int`]
        The HEALPix level and pixel.

    Raises
    ------
    ValueError
        If the name is not one of a source file.
    """
    match = _FILE_NAME.search(name)
    if match is None:
        raise ValueError(f"{name} is not a file of the catalog copy.")
    return int(match[1]), int(match[2])


def northern_tiles(minimum_dec: float) -> np.ndarray:
    """List the sky tiles that reach north of a declination.

    Points are laid over the sky north of the limit, a tenth of a degree
    apart, and each is put in its tile. A tile that reaches over the limit by
    less than that may be left out.

    Parameters
    ----------
    minimum_dec : `float`
        The declination limit, in degrees.

    Returns
    -------
    tiles : `numpy.ndarray`
        Tile numbers at `~gaia_catalog.COMPLETE_TILE_LEVEL`, in order.
    """
    right_ascensions = np.arange(0.0, 360.0, _NORTHERN_SAMPLE_STEP_DEG)
    declinations = np.minimum(
        np.arange(minimum_dec, 90.0 + _NORTHERN_SAMPLE_STEP_DEG, _NORTHERN_SAMPLE_STEP_DEG), 90.0
    )
    found = []
    # A few hundred declinations at a time, to keep the memory use small.
    for block in np.array_split(declinations, max(1, len(declinations) // 200)):
        ra_grid, dec_grid = np.meshgrid(right_ascensions, block)
        pixels = healpix_pixels_of_points(gaia_catalog.COMPLETE_TILE_LEVEL, ra_grid, dec_grid)
        found.append(np.unique(pixels))
    return np.unique(np.concatenate(found))


def _complete_tiles_of_file(name: str, northern: np.ndarray) -> list[int]:
    """List the tiles that are whole once a source file is stored.

    Parameters
    ----------
    name : `str`
        The source file.
    northern : `numpy.ndarray`
        The tiles that reach north of the limit (see `northern_tiles`).

    Returns
    -------
    tiles : `list` [`int`]
        The file's tiles that are among them. Empty when the file lies south
        of the limit.
    """
    order, pixel = _order_and_pixel(name)
    finer = 2 * (gaia_catalog.COMPLETE_TILE_LEVEL - order)
    first, end = np.searchsorted(northern, [pixel << finer, (pixel + 1) << finer])
    return northern[first:end].tolist()


def list_source_files(fetch: Fetch) -> list[tuple[str, int]]:
    """List every source file of the copy, with its size.

    Parameters
    ----------
    fetch : `Fetch`
        Reads an address.

    Returns
    -------
    files : `list` [`tuple` [`str`, `int`]]
        Each file's name (under `SOURCE_URL`) and size in bytes.

    Raises
    ------
    ExternalServiceError
        If the listing names no file.
    """
    query = {"list-type": "2", "prefix": f"{SOURCE_PREFIX}Norder=", "max-keys": "1000"}
    files: list[tuple[str, int]] = []
    while True:
        page = fetch(f"{SOURCE_HOST_URL}/?{urllib.parse.urlencode(query)}", None).decode("utf-8")
        for key, size in _LISTED_FILE.findall(page):
            name = html.unescape(key).removeprefix(SOURCE_PREFIX)
            if _FILE_NAME.fullmatch(name):
                files.append((name, int(size)))
        token = _NEXT_PAGE.search(page)
        if token is None:
            break
        query["continuation-token"] = html.unescape(token[1])
    if not files:
        raise ExternalServiceError(f"No catalog file is listed at {SOURCE_URL}.")
    return files


def _column_ranges(row_group: Any, column_numbers: Sequence[int]) -> list[tuple[int, int]]:
    """Find the byte ranges that hold some columns of one row group.

    Parameters
    ----------
    row_group : `pyarrow.parquet.RowGroupMetaData`
        Where the row group's columns are.
    column_numbers : `~collections.abc.Sequence` [`int`]
        The columns wanted.

    Returns
    -------
    ranges : `list` [`tuple` [`int`, `int`]]
        Each range as its first byte and the byte after its last one. Ranges
        with little between them are joined.
    """
    ranges = []
    for number in column_numbers:
        column = row_group.column(number)
        start = column.data_page_offset
        if column.has_dictionary_page:
            start = min(start, column.dictionary_page_offset)
        ranges.append((start, start + column.total_compressed_size))
    joined: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if joined and start - joined[-1][1] <= MERGE_GAP_BYTES:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    return joined


def _wanted_rows(table: Any) -> list[tuple]:
    """Keep the bright northern stars of a row group and encode them.

    Parameters
    ----------
    table : `pyarrow.Table`
        The row group's `COLUMNS`.

    Returns
    -------
    rows : `list` [`tuple`]
        The rows to store (see `gaia_catalog.encode_stars`).
    """
    import pyarrow
    from pyarrow import compute

    def numbers(name: str) -> np.ndarray:
        """Read a column as numbers, with NaN where it is empty.

        Returns
        -------
        values : `numpy.ndarray`
            One value per star.
        """
        return table.column(name).to_numpy(zero_copy_only=False)

    southern_limit = gaia_catalog.MINIMUM_DECLINATION_DEG - DECLINATION_MARGIN_DEG
    keep = (numbers("phot_g_mean_mag") < gaia_catalog.MAGNITUDE_LIMIT) & (numbers("dec") >= southern_limit)
    table = table.filter(pyarrow.array(keep))
    variable = compute.fill_null(compute.equal(table.column("phot_variable_flag"), "VARIABLE"), False)
    return gaia_catalog.encode_stars(
        numbers("source_id"),
        numbers("ra"),
        numbers("dec"),
        numbers("phot_g_mean_mag"),
        numbers("bp_rp"),
        numbers("pmra"),
        numbers("pmdec"),
        numbers("ag_gspphot"),
        numbers("ebpminrp_gspphot"),
        variable.to_numpy(zero_copy_only=False),
    )


def read_file_stars(url: str, size: int, fetch: Fetch) -> tuple[list[tuple], int]:
    """Download one source file's wanted columns and keep the wanted stars.

    Parameters
    ----------
    url : `str`
        The file.
    size : `int`
        Its size in bytes.
    fetch : `Fetch`
        Reads byte ranges.

    Returns
    -------
    rows : `list` [`tuple`]
        The stars to store.
    fetched_bytes : `int`
        How much was downloaded.

    Raises
    ------
    ExternalServiceError
        If the file is not a Parquet file.
    """
    from pyarrow import PythonFile, parquet

    length = min(size, FOOTER_GUESS_BYTES)
    tail = fetch(url, (size - length, size - 1))
    if tail[-4:] != b"PAR1":
        raise ExternalServiceError(f"{url} does not end like a Parquet file.")
    fetched = len(tail)
    footer_length = int.from_bytes(tail[-8:-4], "little") + 8
    if footer_length > length:
        earlier = fetch(url, (size - footer_length, size - length - 1))
        fetched += len(earlier)
        tail = earlier + tail
    metadata = parquet.read_metadata(io.BytesIO(b"PAR1" + tail[-footer_length:]))
    names = metadata.schema.names
    column_numbers = [names.index(name) for name in COLUMNS]
    dec_number = names.index("dec")
    southern_limit = gaia_catalog.MINIMUM_DECLINATION_DEG - DECLINATION_MARGIN_DEG

    rows: list[tuple] = []
    for number in range(metadata.num_row_groups):
        row_group = metadata.row_group(number)
        statistics = row_group.column(dec_number).statistics
        if statistics is not None and statistics.has_min_max and statistics.max < southern_limit:
            continue
        parts = []
        for start, end in _column_ranges(row_group, column_numbers):
            parts.append((start, fetch(url, (start, end - 1))))
            fetched += end - start
        source = PythonFile(_FetchedRanges(size, parts), mode="r")
        reader = parquet.ParquetFile(source, metadata=metadata, pre_buffer=False)
        rows.extend(_wanted_rows(reader.read_row_group(number, columns=list(COLUMNS), use_threads=False)))
    # In the order of the key (each star's number differs), so that the file
    # is filled tightly.
    rows.sort()
    return rows, fetched


def _retrying(fetch: Fetch, pauses: Sequence[float], stop: threading.Event) -> Fetch:
    """Make a `Fetch` that tries again after growing pauses.

    Parameters
    ----------
    fetch : `Fetch`
        The single try.
    pauses : `~collections.abc.Sequence` [`float`]
        Seconds to wait before each repeat.
    stop : `threading.Event`
        Set when the download is stopping; a wait then ends at once.

    Returns
    -------
    retrying : `Fetch`
        Raises `ExternalServiceError` when the last try fails too.
    """

    def read(url: str, byte_range: tuple[int, int] | None) -> bytes:
        """Read with repeats.

        Parameters
        ----------
        url : `str`
            The address.
        byte_range : `tuple` [`int`, `int`] or `None`
            The first and last byte wanted; `None` for everything.

        Returns
        -------
        content : `bytes`
            What was read.

        Raises
        ------
        OfflineModeError
            If this launch sends nothing off the computer.
        ExternalServiceError
            If the last try fails too.
        _StoppedError
            If the download is stopping.
        """
        for pause in (*pauses, None):
            if stop.is_set():
                raise _StoppedError
            try:
                return fetch(url, byte_range)
            except OfflineModeError:
                raise
            except (OSError, ExternalServiceError) as error:
                if pause is None:
                    raise ExternalServiceError(f"{url} could not be read: {error}") from error
                logger.warning("Could not read %s (%s); trying again in %.0f s.", url, error, pause)
                if stop.wait(pause):
                    raise _StoppedError from error
        raise _StoppedError

    return read


def _free_bytes(path: Path) -> int:
    """Say how much space is free where a file is.

    Parameters
    ----------
    path : `pathlib.Path`
        The file.

    Returns
    -------
    free : `int`
        Free bytes on its disk.
    """
    return shutil.disk_usage(path.parent).free


def _matches(name: str, only: Collection[str] | None) -> bool:
    """Say whether a source file is among those asked for.

    Parameters
    ----------
    name : `str`
        The source file.
    only : `~collections.abc.Collection` [`str`] or `None`
        Pieces of sky as ``"level/pixel"``; `None` for all.

    Returns
    -------
    wanted : `bool`
        True when the file is to be downloaded.
    """
    if only is None:
        return True
    order, pixel = _order_and_pixel(name)
    return f"{order}/{pixel}" in only


def download_gaia_catalog(
    folder: str | Path | None = None,
    *,
    workers: int = DEFAULT_WORKERS,
    only: Collection[str] | None = None,
    on_file: Callable[[FileOutcome], None] | None = None,
    fetch: Fetch | None = None,
    retry_pauses: Sequence[float] = RETRY_PAUSES_SECONDS,
    free_bytes: Callable[[Path], int] | None = None,
) -> DownloadSummary:
    """Download the source files the catalog does not have yet.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.
    workers : `int`, optional
        Files downloaded at the same time.
    only : `~collections.abc.Collection` [`str`], optional
        Download only these pieces of sky, as ``"level/pixel"``.
    on_file : `~collections.abc.Callable`, optional
        Told what became of each file.
    fetch : `Fetch`, optional
        Reads from the copy. Default: the outside-service gateway. Tests pass
        a stand-in so that nothing touches the network.
    retry_pauses : `~collections.abc.Sequence` [`float`], optional
        Waits before each repeat of a failed request.
    free_bytes : `~collections.abc.Callable`, optional
        Says how much disk space is free.

    Returns
    -------
    summary : `DownloadSummary`
        What the run did.

    Raises
    ------
    ConflictError
        If another download is filling the same catalog.

    Notes
    -----
    An `~astrometricslib.foundation.errors.ExternalServiceError` passes
    through when the list of source files cannot be read at all.
    """
    path = gaia_catalog.gaia_catalog_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = filelock.FileLock(f"{path}.lock", timeout=0)
    try:
        lock.acquire()
    except filelock.Timeout as error:
        raise ConflictError(f"Another download is already filling {path}.") from error
    writer = None
    try:
        writer = gaia_catalog.GaiaCatalogWriter(path, SOURCE_URL)
        stop = threading.Event()
        read = _retrying(fetch or outside_services.read_gaia_catalog_copy, retry_pauses, stop)
        northern = northern_tiles(gaia_catalog.MINIMUM_DECLINATION_DEG)
        if not writer.planned_files():
            files = list_source_files(read)
            writer.plan([(name, size) for name, size in files if _complete_tiles_of_file(name, northern)])
        return _download_planned(
            writer, read, northern, stop, workers, only, on_file, free_bytes or _free_bytes
        )
    finally:
        if writer is not None:
            writer.close()
        lock.release()


def _download_planned(
    writer: gaia_catalog.GaiaCatalogWriter,
    read: Fetch,
    northern: np.ndarray,
    stop: threading.Event,
    workers: int,
    only: Collection[str] | None,
    on_file: Callable[[FileOutcome], None] | None,
    free_bytes: Callable[[Path], int],
) -> DownloadSummary:
    """Download the planned files that are not stored, a few at a time.

    The files are read on worker threads and stored on this thread, so only
    one thread writes. See `download_gaia_catalog` for the parameters.

    Returns
    -------
    summary : `DownloadSummary`
        What the run did.
    """
    started = time.monotonic()
    fetched_before = writer.state().fetched_bytes
    planned = writer.planned_files()
    # In the order of the stars' numbers, so the file grows at its end.
    todo = sorted(
        ((name, size) for name, size, done in planned if not done and _matches(name, only)),
        key=lambda item: _order_and_pixel(item[0])[1] << (2 * (12 - _order_and_pixel(item[0])[0])),
    )
    wanted_source_bytes = sum(size for _, size in todo)
    failed: list[str] = []
    stored = 0
    done_source_bytes = 0
    stopped_reason = ""

    whole = sum(size for _, size, _ in planned)
    needed = int(EXPECTED_STORED_BYTES * wanted_source_bytes / whole) + SPARE_DISK_BYTES if todo else 0
    if todo and free_bytes(writer.path) < needed:
        stopped_reason = (
            f"Not enough disk space: {free_bytes(writer.path) / 1e9:.1f} GB free, "
            f"{needed / 1e9:.1f} GB needed."
        )

    waiting = iter([] if stopped_reason else todo)
    pending: dict[Future, tuple[str, int]] = {}
    failed_in_a_row = 0
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="gaia-download") as pool:

        def start_next() -> None:
            """Hand the next file to a worker, when one is left."""
            item = next(waiting, None)
            if item is not None:
                pending[pool.submit(read_file_stars, file_url(item[0]), item[1], read)] = item

        try:
            for _ in range(workers):
                start_next()
            while pending and not stopped_reason:
                finished, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in finished:
                    name, size = pending.pop(future)
                    stars, error_text = 0, ""
                    try:
                        rows, fetched = future.result()
                    except OfflineModeError as error:
                        stopped_reason = str(error)
                        break
                    except (ExternalServiceError, OSError, ValueError) as error:
                        error_text = str(error)
                        failed.append(name)
                        failed_in_a_row += 1
                    else:
                        if free_bytes(writer.path) < MINIMUM_FREE_BYTES:
                            stopped_reason = f"Less than {MINIMUM_FREE_BYTES / 1e9:.0f} GB of disk is free."
                            break
                        writer.store_file(name, rows, _complete_tiles_of_file(name, northern), fetched)
                        stars = len(rows)
                        stored += 1
                        done_source_bytes += size
                        failed_in_a_row = 0
                    if on_file is not None:
                        on_file(
                            _outcome(
                                writer,
                                name,
                                stars,
                                error_text,
                                time.monotonic() - started,
                                done_source_bytes,
                                wanted_source_bytes,
                                fetched_before,
                            )
                        )
                    if failed_in_a_row >= FAILED_FILES_IN_A_ROW_LIMIT:
                        stopped_reason = (
                            f"{failed_in_a_row} files in a row could not be read. Last: {error_text}"
                        )
                        break
                    start_next()
        finally:
            # Also on Ctrl+C: the workers give up their files and end.
            stop.set()
            for future in pending:
                future.cancel()
    return DownloadSummary(
        stored=stored,
        failed=tuple(failed),
        stopped_reason=stopped_reason,
        state=writer.state(),
        seconds=time.monotonic() - started,
    )


def _outcome(
    writer: gaia_catalog.GaiaCatalogWriter,
    name: str,
    stars: int,
    error_text: str,
    elapsed: float,
    done_source_bytes: int,
    wanted_source_bytes: int,
    fetched_before: int,
) -> FileOutcome:
    """Build the report of one file.

    The expected download and the time left are scaled from the sizes of the
    source files, which grow with their number of stars.

    Parameters
    ----------
    writer : `~gaia_catalog.GaiaCatalogWriter`
        The catalog being filled.
    name : `str`
        The source file.
    stars : `int`
        Stars stored from it.
    error_text : `str`
        Why it failed, or empty.
    elapsed : `float`
        Seconds since the run started.
    done_source_bytes : `int`
        Sizes of the files stored in this run.
    wanted_source_bytes : `int`
        Sizes of all files this run wants.
    fetched_before : `int`
        Bytes downloaded by earlier runs.

    Returns
    -------
    outcome : `FileOutcome`
        The report.
    """
    state = writer.state()
    expected = 0
    if state.source_bytes_done:
        expected = int(state.fetched_bytes * state.source_bytes_total / state.source_bytes_done)
    seconds_left = None
    if done_source_bytes:
        seconds_left = elapsed * (wanted_source_bytes - done_source_bytes) / done_source_bytes
    return FileOutcome(
        name=name,
        stars=stars,
        error=error_text,
        state=state,
        expected_fetched_bytes=expected,
        seconds_left=seconds_left,
        bytes_per_second=(state.fetched_bytes - fetched_before) / max(elapsed, 1e-9),
    )
