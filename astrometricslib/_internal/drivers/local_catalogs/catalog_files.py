"""Purpose: Download the local catalog files, check them and keep them current.

Description: Eight files make the offline catalogs (see `README.md`): the
Skiff MK types, the IAU star names, the AAVSO variable star index, the two
OpenNGC files (galaxies and nebulae), Stellarium's deep-sky catalog (the
shapes of nebulae), the Hipparcos main catalog and the Bright Star Catalogue.
Each is described by one `CatalogFile`: where it is downloaded from, where it
goes in the catalogs folder, and how to tell that a copy is good.

- Skiff (VizieR B/mk, 97 MB) never changes, so its exact size and SHA-256
  checksum are pinned. Pinned 2026-12-17 from the file in use.
- The OpenNGC and Stellarium files come from tagged releases, so they never
  change; their exact sizes and SHA-256 checksums are pinned. The Hipparcos
  main catalog (53 MB) never changes either, so its exact size is pinned. The
  Bright Star Catalogue (574 kB) is kept as the gzip file it is served as; its
  reader opens it with `gzip`, and the check unpacks it to count its rows.
- The IAU list (about 70 kB) and VSX (about 1 GB) are updated by their
  owners, so no checksum is pinned. A copy is good when it is at least a
  minimum size and its content has the expected layout: the IAU list parses
  to hundreds of names, and the VSX file starts with its column header.

`check_catalog_file` says whether a copy is good and changes nothing.
`set_up_catalog_file` downloads a file when it is missing or not good (or
when `force` is true), checks the download before putting it in place and
deletes one that fails. A file that is already good is never downloaded
again. Each file lists its sources in order; the next is tried only when the
one before fails. The functions are used by
``python -m astrometricslib.scripts.set_up_offline_catalogs``.

External services soft-fail: `set_up_catalogs` sets up each file in turn and
reports each failure, so one unreachable source does not stop the others.
"""

import gzip
import hashlib
import logging
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from astrometricslib._internal.drivers import outside_services
from astrometricslib._internal.drivers.local_catalogs import (
    hipparcos_stars,
    iau_star_names,
    openngc_objects,
    skiff_types,
    stellarium_objects,
    vsx_variables,
)
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.offline import require_online
from astrometricslib.foundation.paths import catalog_cache_directory

logger = logging.getLogger(__name__)

DOWNLOAD_CHUNK_BYTES = 1024 * 1024
"""How much of a download is read and written at a time."""

DOWNLOAD_TIMEOUT_SECONDS = 60
"""Longest wait for the server on one read."""

# The fewest names a copy of the IAU list must hold. The list has about 450
# (2022); a page that is not the list parses to none.
MINIMUM_IAU_NAMES = 300

MINIMUM_OPENNGC_ROWS = 13_000
"""The fewest rows of ``NGC.csv`` (OpenNGC has about 14,000)."""

MINIMUM_ADDENDUM_ROWS = 10
"""The fewest rows a copy of OpenNGC's ``addendum.csv`` must hold."""

MINIMUM_BRIGHT_STAR_ROWS = 9_000
"""The fewest rows of the Bright Star Catalogue (it has 9,110)."""

HIPPARCOS_RELATIVE_PATH = "hipparcos/hip_main.dat"
"""Where the Hipparcos main catalog sits inside the catalogs folder."""

BRIGHT_STAR_CATALOG_RELATIVE_PATH = "bsc/catalog.gz"
"""Where the Bright Star Catalogue sits (kept gzip-compressed)."""

Opener = Callable[[str], IO[bytes]]
"""A function that opens a download address and gives the reply to read."""

ProgressReporter = Callable[[int, str], None]
"""Called with a percentage and a short message as the work goes on."""


def _no_problem(path: Path) -> str | None:
    """Accept any content (the size and checksum are the check).

    Parameters
    ----------
    path : `pathlib.Path`
        The file.

    Returns
    -------
    problem : `str` or `None`
        Always `None`.
    """
    return None


def _iau_problem(path: Path) -> str | None:
    """Say what is wrong with a copy of the IAU list.

    Parameters
    ----------
    path : `pathlib.Path`
        The file.

    Returns
    -------
    problem : `str` or `None`
        A message, or `None` when the file parses to enough names.
    """
    try:
        names = iau_star_names.parse_iau_star_names(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        return f"cannot be read ({error})"
    if len(names) < MINIMUM_IAU_NAMES:
        return f"has {len(names)} star names, fewer than the {MINIMUM_IAU_NAMES} expected"
    return None


def _vsx_problem(path: Path) -> str | None:
    """Say what is wrong with a copy of the VSX file.

    Parameters
    ----------
    path : `pathlib.Path`
        The file.

    Returns
    -------
    problem : `str` or `None`
        A message, or `None` when the first line is the column header.
    """
    return None if vsx_variables.file_has_vsx_header(path) else "does not start with the VSX column header"


def _first_lines(path: Path, count: int) -> list[str]:
    """Read the first lines of a file.

    Parameters
    ----------
    path : `pathlib.Path`
        The file.
    count : `int`
        How many lines.

    Returns
    -------
    lines : `list` [`str`]
        The lines (fewer when the file is shorter).
    """
    with path.open(encoding="utf-8", errors="replace") as source:
        return [line for _, line in zip(range(count), source, strict=False)]


def _count_lines(path: Path) -> int:
    """Count the lines of a file.

    Parameters
    ----------
    path : `pathlib.Path`
        The file.

    Returns
    -------
    count : `int`
        The number of lines.
    """
    with path.open("rb") as source:
        return sum(chunk.count(b"\n") for chunk in iter(lambda: source.read(DOWNLOAD_CHUNK_BYTES), b""))


def _openngc_problem(path: Path, minimum_rows: int) -> str | None:
    """Say what is wrong with a copy of an OpenNGC file.

    Parameters
    ----------
    path : `pathlib.Path`
        The file.
    minimum_rows : `int`
        The fewest rows the file must hold.

    Returns
    -------
    problem : `str` or `None`
        A message, or `None` when the header is there and the rows are enough.
    """
    try:
        first = _first_lines(path, 1)
        rows = _count_lines(path) - 1
    except OSError as error:
        return f"cannot be read ({error})"
    if not first or not first[0].startswith(openngc_objects.HEADER_START):
        return "does not start with the OpenNGC column header"
    if rows < minimum_rows:
        return f"has {rows} rows, fewer than the {minimum_rows} expected"
    return None


def _openngc_main_problem(path: Path) -> str | None:
    """Say what is wrong with a copy of ``NGC.csv``.

    Parameters
    ----------
    path : `pathlib.Path`
        The file.

    Returns
    -------
    problem : `str` or `None`
        A message, or `None` when the file is good.
    """
    return _openngc_problem(path, MINIMUM_OPENNGC_ROWS)


def _openngc_addendum_problem(path: Path) -> str | None:
    """Say what is wrong with a copy of ``addendum.csv``.

    Parameters
    ----------
    path : `pathlib.Path`
        The file.

    Returns
    -------
    problem : `str` or `None`
        A message, or `None` when the file is good.
    """
    return _openngc_problem(path, MINIMUM_ADDENDUM_ROWS)


def _stellarium_problem(path: Path) -> str | None:
    """Say what is wrong with a copy of Stellarium's catalog.

    Parameters
    ----------
    path : `pathlib.Path`
        The file.

    Returns
    -------
    problem : `str` or `None`
        A message, or `None` when the first lines name the expected version.
    """
    try:
        first = tuple(line.strip() for line in _first_lines(path, 2))
    except OSError as error:
        return f"cannot be read ({error})"
    return None if first == stellarium_objects.HEADER_LINES else "is not version 3.23 of Stellarium's catalog"


def _hipparcos_problem(path: Path) -> str | None:
    """Say what is wrong with a copy of the Hipparcos main catalog.

    Parameters
    ----------
    path : `pathlib.Path`
        The file.

    Returns
    -------
    problem : `str` or `None`
        A message, or `None` when the first line starts with ``H|``.
    """
    try:
        first = _first_lines(path, 1)
    except OSError as error:
        return f"cannot be read ({error})"
    return None if first and first[0].startswith("H|") else "does not start with the Hipparcos row layout"


def _bright_star_problem(path: Path) -> str | None:
    """Say what is wrong with a copy of the Bright Star Catalogue.

    Parameters
    ----------
    path : `pathlib.Path`
        The gzip file.

    Returns
    -------
    problem : `str` or `None`
        A message, or `None` when the file unpacks to enough fixed-width rows.
    """
    try:
        with gzip.open(path, "rb") as source:
            lines = source.read().splitlines()
    except (OSError, EOFError) as error:
        return f"cannot be unpacked ({error})"
    if len(lines) < MINIMUM_BRIGHT_STAR_ROWS:
        return f"has {len(lines)} rows, fewer than the {MINIMUM_BRIGHT_STAR_ROWS} expected"
    return None if len(lines[0]) >= 100 else "rows are shorter than the catalog layout"


def _build_skiff_cache(folder: Path) -> None:
    """Build the Skiff compact cache so the first search does not wait.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    """
    skiff_types.get_skiff_catalog(folder)


def _build_vsx_cache(folder: Path) -> None:
    """Build the VSX compact cache so the first search does not wait.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    """
    vsx_variables.get_vsx_catalog(folder)


def _build_hipparcos_cache(folder: Path) -> None:
    """Build the Hipparcos compact cache so the first search does not wait.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    """
    hipparcos_stars.get_hipparcos_catalog(folder)


@dataclass(frozen=True)
class CatalogFile:
    """One downloadable catalog file.

    Attributes
    ----------
    key : `str`
        Short name used on the command line: ``skiff``, ``iau``, ``vsx``,
        ``openngc``, ``openngc_addendum``, ``stellarium``, ``hipparcos`` or
        ``bsc``.
    label : `str`
        The catalog's name, for messages.
    relative_path : `str`
        Where the file goes inside the catalogs folder.
    urls : `tuple` [`str`]
        The https sources, tried in order.
    approximate_size : `str`
        The download size, for messages.
    minimum_size_bytes : `int`
        A copy smaller than this is not good.
    size_bytes : `int` or `None`
        The exact size, for a file that never changes.
    sha256 : `str` or `None`
        The exact SHA-256 checksum, for a file that never changes.
    content_problem : `~collections.abc.Callable`
        Takes the file and gives a message when its content is wrong, else
        `None`.
    build_cache : `~collections.abc.Callable` or `None`
        Takes the catalogs folder and builds the compact cache.
    """

    key: str
    label: str
    relative_path: str
    urls: tuple[str, ...]
    approximate_size: str
    minimum_size_bytes: int
    size_bytes: int | None = None
    sha256: str | None = None
    content_problem: Callable[[Path], str | None] = field(default=_no_problem)
    build_cache: Callable[[Path], None] | None = None


SKIFF_FILE = CatalogFile(
    key="skiff",
    label="Skiff catalog of MK spectral types (VizieR B/mk)",
    relative_path=skiff_types.SKIFF_RELATIVE_PATH,
    urls=(
        "https://cdsarc.cds.unistra.fr/ftp/B/mk/mktypes.dat",
        "https://vizier.cfa.harvard.edu/ftp/cats/B/mk/mktypes.dat",
    ),
    approximate_size="97 MB",
    minimum_size_bytes=90_000_000,
    size_bytes=97_364_184,
    sha256="485f4ae9f783f8c5b94e7ecdbe9e23c3cd246375401c6b7c018c489ad83a8dc7",
    build_cache=_build_skiff_cache,
)

IAU_FILE = CatalogFile(
    key="iau",
    label="IAU Catalog of Star Names (WGSN)",
    relative_path=iau_star_names.IAU_RELATIVE_PATH,
    urls=("https://www.pas.rochester.edu/~emamajek/WGSN/IAU-CSN.txt",),
    approximate_size="70 kB",
    minimum_size_bytes=20_000,
    content_problem=_iau_problem,
)

VSX_FILE = CatalogFile(
    key="vsx",
    label="AAVSO International Variable Star Index (VizieR B/vsx)",
    relative_path=vsx_variables.VSX_RELATIVE_PATH,
    urls=(
        "https://cdsarc.cds.unistra.fr/ftp/B/vsx/vsx_csv.dat",
        "https://vizier.cfa.harvard.edu/ftp/cats/B/vsx/vsx_csv.dat",
    ),
    approximate_size="1 GB",
    # The file held 986 MB (10.3 million rows) in October 2026 and only grows.
    minimum_size_bytes=500_000_000,
    content_problem=_vsx_problem,
    build_cache=_build_vsx_cache,
)

OPENNGC_FILE = CatalogFile(
    key="openngc",
    label="OpenNGC catalog of NGC, IC and Messier objects (NGC.csv)",
    relative_path=openngc_objects.OPENNGC_RELATIVE_PATH,
    urls=("https://raw.githubusercontent.com/mattiaverga/OpenNGC/v20260501/database_files/NGC.csv",),
    approximate_size="4 MB",
    minimum_size_bytes=3_000_000,
    size_bytes=3_876_288,
    sha256="840fe0c9ee1332e551b2e722a0e92726cd7b157914a3d2177602832aadd3aa9e",
    content_problem=_openngc_main_problem,
)

OPENNGC_ADDENDUM_FILE = CatalogFile(
    key="openngc_addendum",
    label="OpenNGC addendum (objects outside the NGC and IC lists)",
    relative_path=openngc_objects.OPENNGC_ADDENDUM_RELATIVE_PATH,
    urls=("https://raw.githubusercontent.com/mattiaverga/OpenNGC/v20260501/database_files/addendum.csv",),
    approximate_size="17 kB",
    minimum_size_bytes=10_000,
    size_bytes=17_484,
    sha256="1d8f0914e643ada325a5a94d88d8fefad6a4937a2f77cc34f21483af22b11983",
    content_problem=_openngc_addendum_problem,
)

STELLARIUM_FILE = CatalogFile(
    key="stellarium",
    label="Stellarium deep-sky catalog 3.23 (shapes of nebulae)",
    relative_path=stellarium_objects.STELLARIUM_RELATIVE_PATH,
    urls=("https://raw.githubusercontent.com/Stellarium/stellarium/v26.3/nebulae/default/catalog.txt",),
    approximate_size="12 MB",
    minimum_size_bytes=10_000_000,
    size_bytes=11_727_610,
    sha256="38a7c8c19b07bb3b2a659769acf4e5611a261732727d8e541c52ce691ab607aa",
    content_problem=_stellarium_problem,
)

HIPPARCOS_FILE = CatalogFile(
    key="hipparcos",
    label="Hipparcos main catalog (VizieR I/239)",
    relative_path=HIPPARCOS_RELATIVE_PATH,
    urls=(
        "https://cdsarc.cds.unistra.fr/ftp/cats/I/239/hip_main.dat",
        "https://vizier.cfa.harvard.edu/ftp/cats/I/239/hip_main.dat",
    ),
    approximate_size="53 MB",
    minimum_size_bytes=50_000_000,
    size_bytes=53_316_318,
    content_problem=_hipparcos_problem,
    build_cache=_build_hipparcos_cache,
)

BRIGHT_STAR_FILE = CatalogFile(
    key="bsc",
    label="Bright Star Catalogue, 5th revised edition (VizieR V/50)",
    relative_path=BRIGHT_STAR_CATALOG_RELATIVE_PATH,
    urls=(
        "https://cdsarc.cds.unistra.fr/ftp/cats/V/50/catalog.gz",
        "https://vizier.cfa.harvard.edu/ftp/cats/V/50/catalog.gz",
    ),
    approximate_size="574 kB",
    minimum_size_bytes=400_000,
    size_bytes=573_921,
    content_problem=_bright_star_problem,
)

CATALOG_FILES = (
    SKIFF_FILE,
    IAU_FILE,
    VSX_FILE,
    OPENNGC_FILE,
    OPENNGC_ADDENDUM_FILE,
    STELLARIUM_FILE,
    HIPPARCOS_FILE,
    BRIGHT_STAR_FILE,
)
"""Every file, in the order the setup command handles them."""


@dataclass(frozen=True)
class CatalogFileStatus:
    """What `check_catalog_file` found.

    Attributes
    ----------
    key : `str`
        The file's short name.
    path : `pathlib.Path`
        Where the file is, or would be.
    present : `bool`
        Whether a file is there.
    problem : `str`
        Why the copy is not good, or an empty string when it is good.
    """

    key: str
    path: Path
    present: bool
    problem: str

    @property
    def ready(self) -> bool:
        """Say whether the copy is there and good.

        Returns
        -------
        ready : `bool`
            `True` when the file is present and nothing is wrong with it.
        """
        return self.present and not self.problem


def catalogs_folder(folder: str | Path | None = None) -> Path:
    """Give the catalogs folder.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        A folder to use instead of the app's catalogs folder.

    Returns
    -------
    folder : `pathlib.Path`
        The folder.
    """
    return Path(folder if folder is not None else catalog_cache_directory())


def file_sha256(path: Path) -> str:
    """Compute the SHA-256 checksum of a file.

    Parameters
    ----------
    path : `pathlib.Path`
        The file. It is only read.

    Returns
    -------
    checksum : `str`
        The checksum in lower-case hexadecimal.
    """
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(DOWNLOAD_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _problem_with(path: Path, catalog_file: CatalogFile, checksum: str | None = None) -> str:
    """Say what is wrong with a file, if anything.

    Parameters
    ----------
    path : `pathlib.Path`
        The file to test (a copy in place or a finished download).
    catalog_file : `CatalogFile`
        What the file should be.
    checksum : `str`, optional
        The file's SHA-256, when the caller already computed it.

    Returns
    -------
    problem : `str`
        A message, or an empty string when the file is good.
    """
    size = path.stat().st_size
    if catalog_file.size_bytes is not None and size != catalog_file.size_bytes:
        return f"has {size} bytes, not the pinned {catalog_file.size_bytes}"
    if size < catalog_file.minimum_size_bytes:
        return f"has only {size} bytes (at least {catalog_file.minimum_size_bytes} expected)"
    if catalog_file.sha256 is not None and (checksum or file_sha256(path)) != catalog_file.sha256:
        return "does not match the pinned checksum"
    return catalog_file.content_problem(path) or ""


def check_catalog_file(catalog_file: CatalogFile, folder: str | Path | None = None) -> CatalogFileStatus:
    """Report whether a catalog file is installed and good.

    Nothing is changed or downloaded.

    Parameters
    ----------
    catalog_file : `CatalogFile`
        Which file.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    status : `CatalogFileStatus`
        What was found.
    """
    path = catalogs_folder(folder) / catalog_file.relative_path
    if not path.is_file():
        return CatalogFileStatus(catalog_file.key, path, False, "not installed")
    return CatalogFileStatus(catalog_file.key, path, True, _problem_with(path, catalog_file))


def _default_opener(url: str) -> IO[bytes]:
    """Open a download through the outside-services gateway.

    Parameters
    ----------
    url : `str`
        An https address.

    Returns
    -------
    response : `~typing.IO` [`bytes`]
        The open reply.
    """
    return outside_services.open_download(url, timeout_seconds=DOWNLOAD_TIMEOUT_SECONDS)


def _download(
    catalog_file: CatalogFile, url: str, partial: Path, opener: Opener, progress: ProgressReporter
) -> str:
    """Download one address to a partial file and check it.

    Parameters
    ----------
    catalog_file : `CatalogFile`
        What is being downloaded.
    url : `str`
        The source.
    partial : `pathlib.Path`
        Where to write.
    opener : `Opener`
        Opens the address.
    progress : `ProgressReporter`
        Called as the download goes on.

    Returns
    -------
    problem : `str`
        A message, or an empty string when the download is good.

    """
    digest = hashlib.sha256()
    written = 0
    with opener(url) as response, partial.open("wb") as output:
        expected = getattr(response, "length", None) or catalog_file.size_bytes
        while chunk := response.read(DOWNLOAD_CHUNK_BYTES):
            output.write(chunk)
            digest.update(chunk)
            written += len(chunk)
            if expected:
                progress(min(95, int(95 * written / expected)), f"Downloading {catalog_file.label}")
    if expected and written != expected:
        return f"ended after {written} of {expected} bytes"
    return _problem_with(partial, catalog_file, digest.hexdigest())


def set_up_catalog_file(
    catalog_file: CatalogFile,
    folder: str | Path | None = None,
    opener: Opener | None = None,
    progress: ProgressReporter | None = None,
    force: bool = False,
) -> Path:
    """Download a catalog file, check it and put it in place.

    Nothing is downloaded when the file is already installed and good, unless
    `force` is true. A download that fails the checks is deleted and the old
    copy, if any, is left as it was.

    Parameters
    ----------
    catalog_file : `CatalogFile`
        Which file.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.
    opener : `Opener`, optional
        Opens a download address. Default: the gateway's download.
    progress : `ProgressReporter`, optional
        Called with a percentage and a short message.
    force : `bool`, optional
        Download again even when the copy is good.

    Returns
    -------
    path : `pathlib.Path`
        The file now in use.

    Raises
    ------
    ExternalServiceError
        If every source fails or gives a file that is not good.
    """
    report = progress or (lambda percent, message: None)
    status = check_catalog_file(catalog_file, folder)
    if status.ready and not force:
        report(100, f"{catalog_file.label} is ready")
        return status.path
    if opener is None:
        require_online(f"the {catalog_file.label} download")
    target = status.path
    partial = target.with_name(target.name + ".partial")
    failures = []
    for url in catalog_file.urls:
        if not url.startswith("https://"):
            raise ExternalServiceError(f"The {catalog_file.label} download address must use https: {url}")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            problem = _download(catalog_file, url, partial, opener or _default_opener, report)
        except (OSError, ExternalServiceError) as error:
            problem = f"failed ({error})"
        if not problem:
            os.replace(partial, target)
            report(100, f"{catalog_file.label} is ready")
            logger.info("%s set up at %s", catalog_file.label, target)
            return target
        partial.unlink(missing_ok=True)
        failures.append(f"{url}: {problem}")
        logger.warning("The %s download from %s %s", catalog_file.label, url, problem)
    raise ExternalServiceError(f"The {catalog_file.label} download failed. " + " | ".join(failures))


def set_up_catalogs(
    catalog_files: Sequence[CatalogFile] = CATALOG_FILES,
    folder: str | Path | None = None,
    opener: Opener | None = None,
    progress: ProgressReporter | None = None,
    force: bool = False,
) -> dict[str, str]:
    """Set up several catalog files, carrying on after a failure.

    Parameters
    ----------
    catalog_files : `~collections.abc.Sequence` [`CatalogFile`], optional
        Which files. Default: all of them.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.
    opener : `Opener`, optional
        Opens a download address. Default: the gateway's download.
    progress : `ProgressReporter`, optional
        Called with a percentage and a short message.
    force : `bool`, optional
        Download again even when a copy is good.

    Returns
    -------
    failures : `dict` [`str`, `str`]
        The failure message of each file that could not be set up, by key.
        Empty when every file is ready. After a file is set up, its compact
        cache is built too.
    """
    report = progress or (lambda percent, message: None)
    failures: dict[str, str] = {}
    for catalog_file in catalog_files:
        try:
            set_up_catalog_file(catalog_file, folder, opener, report, force)
        except ExternalServiceError as error:
            failures[catalog_file.key] = str(error)
            continue
        if catalog_file.build_cache is not None:
            report(100, f"Building the compact cache of {catalog_file.label} (can take minutes)")
            try:
                catalog_file.build_cache(catalogs_folder(folder))
            except (OSError, ValueError, ImportError) as error:
                logger.warning(
                    "The compact cache of %s was not built (%s); it is built on first use.",
                    catalog_file.label,
                    error,
                )
    return failures
