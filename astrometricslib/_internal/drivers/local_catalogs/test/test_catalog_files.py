"""Tests for the offline catalogs' setup, check mode and status.

A stand-in downloader serves small files, so no test touches the network or
the real catalogs folder.
"""

import dataclasses
import gzip
import hashlib
import io
from pathlib import Path

import pytest

from astrometricslib._internal.drivers.local_catalogs import (
    catalog_files,
    hipparcos_stars,
    iau_star_names,
    openngc_objects,
    skiff_types,
    stellarium_objects,
    vsx_variables,
)
from astrometricslib._internal.drivers.local_catalogs.catalog_files import CatalogFile
from astrometricslib._internal.drivers.local_catalogs.column_cache import read_column_cache
from astrometricslib._internal.drivers.local_catalogs.status import local_catalog_status
from astrometricslib._internal.drivers.local_catalogs.test.test_hipparcos_and_bright_star_readers import (
    hipparcos_line,
)
from astrometricslib._internal.drivers.local_catalogs.test.test_local_catalog_readers import (
    IAU_TEXT,
    SKIFF_ROWS,
    VSX_HEADER,
    VSX_ROWS,
)
from astrometricslib._internal.drivers.local_catalogs.test.test_openngc_objects import (
    ADDENDUM_TEXT,
    NGC_TEXT,
)
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.scripts import set_up_offline_catalogs

STELLARIUM_TEXT = "\n".join([*stellarium_objects.HEADER_LINES, "1\t0\t0", "2\t0\t0", ""])
PAYLOAD = b"fixture catalog bytes\n" * 20
PINNED = CatalogFile(
    key="fixture",
    label="Fixture catalog",
    relative_path="fixture/data.txt",
    urls=("https://first.example/data.txt", "https://second.example/data.txt"),
    approximate_size="1 kB",
    minimum_size_bytes=10,
    size_bytes=len(PAYLOAD),
    sha256=hashlib.sha256(PAYLOAD).hexdigest(),
)


class FakeDownloader:
    """A stand-in for the download gateway that serves chosen bytes by address.

    Parameters
    ----------
    replies : `dict` [`str`, `bytes` or `Exception`]
        What each address gives: bytes to serve, or an error to raise.
    """

    def __init__(self, replies: dict[str, bytes | Exception]) -> None:
        """Keep the replies and an empty list of requests."""
        self.replies = replies
        self.requests: list[str] = []

    def __call__(self, url: str) -> io.BytesIO:
        """Open an address.

        Parameters
        ----------
        url : `str`
            The address.

        Returns
        -------
        response : `io.BytesIO`
            The bytes to read.
        """
        self.requests.append(url)
        reply = self.replies[url]
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(reply)


def test_set_up_downloads_checks_and_skips_a_good_file(tmp_path: Path) -> None:
    """A missing file is downloaded and checked; a rerun fetches nothing."""
    downloader = FakeDownloader({PINNED.urls[0]: PAYLOAD})
    assert not catalog_files.check_catalog_file(PINNED, tmp_path).ready
    path = catalog_files.set_up_catalog_file(PINNED, tmp_path, opener=downloader)
    assert path.read_bytes() == PAYLOAD and not path.with_name(path.name + ".partial").exists()
    assert catalog_files.check_catalog_file(PINNED, tmp_path).ready
    catalog_files.set_up_catalog_file(PINNED, tmp_path, opener=downloader)
    assert downloader.requests == [PINNED.urls[0]]


def test_force_downloads_again(tmp_path: Path) -> None:
    """With force a good file is downloaded again."""
    downloader = FakeDownloader({PINNED.urls[0]: PAYLOAD})
    catalog_files.set_up_catalog_file(PINNED, tmp_path, opener=downloader)
    catalog_files.set_up_catalog_file(PINNED, tmp_path, opener=downloader, force=True)
    assert downloader.requests == [PINNED.urls[0]] * 2


def test_a_bad_download_is_deleted_and_the_next_source_is_tried(tmp_path: Path) -> None:
    """A download failing the checksum is deleted; the next source is used."""
    downloader = FakeDownloader({PINNED.urls[0]: b"x" * len(PAYLOAD), PINNED.urls[1]: PAYLOAD})
    path = catalog_files.set_up_catalog_file(PINNED, tmp_path, opener=downloader)
    assert downloader.requests == list(PINNED.urls) and path.read_bytes() == PAYLOAD


def test_every_source_failing_raises_and_leaves_nothing(tmp_path: Path) -> None:
    """When every source fails, the error says so and no file is left."""
    downloader = FakeDownloader({PINNED.urls[0]: OSError("down"), PINNED.urls[1]: b"short"})
    with pytest.raises(ExternalServiceError):
        catalog_files.set_up_catalog_file(PINNED, tmp_path, opener=downloader)
    assert list((tmp_path / "fixture").iterdir()) == []


def test_a_damaged_file_is_reported_and_replaced(tmp_path: Path) -> None:
    """A file with wrong content fails the check and is downloaded again."""
    target = tmp_path / PINNED.relative_path
    target.parent.mkdir(parents=True)
    target.write_bytes(b"y" * len(PAYLOAD))
    assert catalog_files.check_catalog_file(PINNED, tmp_path).problem == "does not match the pinned checksum"
    catalog_files.set_up_catalog_file(PINNED, tmp_path, opener=FakeDownloader({PINNED.urls[0]: PAYLOAD}))
    assert target.read_bytes() == PAYLOAD


def test_http_addresses_are_refused(tmp_path: Path) -> None:
    """A source that is not https is refused before any request."""
    insecure = CatalogFile("x", "X", "x/x.txt", ("http://example.test/x.txt",), "1 kB", 1)
    downloader = FakeDownloader({})
    with pytest.raises(ExternalServiceError):
        catalog_files.set_up_catalog_file(insecure, tmp_path, opener=downloader)
    assert downloader.requests == []


def test_set_up_catalogs_carries_on_after_a_failure_and_builds_caches(tmp_path: Path) -> None:
    """A failed source does not stop the rest; set-up files get a cache."""
    built: list[Path] = []
    broken = CatalogFile("broken", "Broken", "broken/b.txt", ("https://down.example/b.txt",), "1 kB", 1)
    with_cache = CatalogFile(
        PINNED.key,
        PINNED.label,
        PINNED.relative_path,
        PINNED.urls[:1],
        "1 kB",
        1,
        PINNED.size_bytes,
        PINNED.sha256,
        build_cache=built.append,
    )
    downloader = FakeDownloader({"https://down.example/b.txt": OSError("down"), PINNED.urls[0]: PAYLOAD})
    failures = catalog_files.set_up_catalogs([broken, with_cache], tmp_path, downloader)
    assert list(failures) == ["broken"] and built == [tmp_path]
    assert (tmp_path / PINNED.relative_path).exists()


def test_the_real_pins_describe_every_file() -> None:
    """The catalogs have https sources and unique paths; Skiff is pinned."""
    assert [file.key for file in catalog_files.CATALOG_FILES] == [
        "skiff",
        "iau",
        "vsx",
        "openngc",
        "openngc_addendum",
        "stellarium",
        "hipparcos",
        "bsc",
    ]
    assert len({file.relative_path for file in catalog_files.CATALOG_FILES}) == 8
    assert catalog_files.HIPPARCOS_FILE.relative_path == "hipparcos/hip_main.dat"
    assert catalog_files.BRIGHT_STAR_FILE.relative_path == "bsc/catalog.gz"
    assert catalog_files.OPENNGC_FILE.size_bytes == 3_876_288 and catalog_files.HIPPARCOS_FILE.size_bytes
    for file in catalog_files.CATALOG_FILES:
        assert file.urls and all(url.startswith("https://") for url in file.urls)
    assert catalog_files.SKIFF_FILE.size_bytes and len(catalog_files.SKIFF_FILE.sha256) == 64


def _write_all_fixture_catalogs(folder: Path) -> None:
    """Write small valid copies of the catalogs that have a reader to test.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    """
    for relative_path, text in (
        (skiff_types.SKIFF_RELATIVE_PATH, "\n".join(SKIFF_ROWS) + "\n"),
        (iau_star_names.IAU_RELATIVE_PATH, IAU_TEXT),
        (vsx_variables.VSX_RELATIVE_PATH, "\n".join([VSX_HEADER, *VSX_ROWS]) + "\n"),
        (openngc_objects.OPENNGC_RELATIVE_PATH, NGC_TEXT),
        (openngc_objects.OPENNGC_ADDENDUM_RELATIVE_PATH, ADDENDUM_TEXT),
        (stellarium_objects.STELLARIUM_RELATIVE_PATH, STELLARIUM_TEXT),
        (catalog_files.HIPPARCOS_RELATIVE_PATH, "H|        1|\n"),
    ):
        path = folder / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    bright_star_path = folder / catalog_files.BRIGHT_STAR_CATALOG_RELATIVE_PATH
    bright_star_path.parent.mkdir(parents=True, exist_ok=True)
    bright_star_path.write_bytes(gzip.compress(b"fixture\n"))


def test_status_reports_present_missing_dates_and_counts(tmp_path: Path) -> None:
    """The status shows a missing catalog, then each one's date and count."""
    assert [(s.key, s.present, s.file_date, s.row_count) for s in local_catalog_status(tmp_path)] == [
        ("skiff", False, None, None),
        ("iau", False, None, None),
        ("vsx", False, None, None),
        ("openngc", False, None, None),
        ("openngc_addendum", False, None, None),
        ("stellarium", False, None, None),
        ("hipparcos", False, None, None),
        ("bsc", False, None, None),
    ]
    _write_all_fixture_catalogs(tmp_path)
    before = {s.key: s for s in local_catalog_status(tmp_path)}
    assert all(s.present and s.file_date for s in before.values())
    assert (
        before["iau"].row_count == 3 and before["skiff"].row_count is None and before["vsx"].row_count is None
    )
    skiff_types.get_skiff_catalog(tmp_path)
    vsx_variables.get_vsx_catalog(tmp_path)
    after = {s.key: s for s in local_catalog_status(tmp_path)}
    assert before["openngc"].row_count == 5 and before["openngc_addendum"].row_count == 1
    assert before["stellarium"].row_count == 2
    assert after["skiff"].row_count == len(SKIFF_ROWS) and after["vsx"].row_count == 3


@pytest.fixture
def small_catalog_files(monkeypatch: pytest.MonkeyPatch) -> tuple[CatalogFile, ...]:
    """Make the script use catalogs that accept small fixture files.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        The patcher.

    Returns
    -------
    catalog_files : `tuple` [`CatalogFile`]
        The relaxed descriptions, in the script's order.
    """
    relaxed = tuple(
        dataclasses.replace(file, minimum_size_bytes=1, size_bytes=None, sha256=None)
        for file in catalog_files.CATALOG_FILES
    )
    monkeypatch.setattr(set_up_offline_catalogs, "CATALOG_FILES", relaxed)
    monkeypatch.setattr(catalog_files, "MINIMUM_IAU_NAMES", 3)
    return relaxed


def test_script_check_mode_changes_nothing_and_sets_the_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], small_catalog_files: tuple[CatalogFile, ...]
) -> None:
    """--check prints each state, fetches nothing, exits 0 if all ready."""
    downloader = FakeDownloader({})
    assert set_up_offline_catalogs.main(["--check", "--folder", str(tmp_path)], downloader) == 1
    output = capsys.readouterr().out
    assert output.count("not installed") == 2 * len(catalog_files.CATALOG_FILES) and downloader.requests == []
    _write_all_fixture_catalogs(tmp_path)
    assert (
        set_up_offline_catalogs.main(["--check", "--only", "iau", "--folder", str(tmp_path)], downloader) == 0
    )
    assert "ready" in capsys.readouterr().out
    assert not (tmp_path / "skiff" / "mktypes.dat.cache").exists()


def test_script_downloads_only_what_is_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], small_catalog_files: tuple[CatalogFile, ...]
) -> None:
    """The script fetches a missing file once; a rerun fetches none."""
    downloader = FakeDownloader({catalog_files.IAU_FILE.urls[0]: IAU_TEXT.encode("utf-8")})
    arguments = ["--only", "iau", "--folder", str(tmp_path)]
    assert set_up_offline_catalogs.main(arguments, downloader) == 0
    assert set_up_offline_catalogs.main(arguments, downloader) == 0
    assert downloader.requests == [catalog_files.IAU_FILE.urls[0]]
    assert "set up" in capsys.readouterr().out
    failing = FakeDownloader({catalog_files.IAU_FILE.urls[0]: OSError("down")})
    assert set_up_offline_catalogs.main([*arguments, "--force"], failing) == 1


def test_openngc_files_are_checked_for_header_and_rows(tmp_path: Path) -> None:
    """An OpenNGC copy needs its header and enough rows."""
    relaxed = dataclasses.replace(
        catalog_files.OPENNGC_ADDENDUM_FILE,
        minimum_size_bytes=1,
        size_bytes=None,
        content_problem=lambda _: None,
    )
    path = tmp_path / relaxed.relative_path
    path.parent.mkdir(parents=True)
    path.write_text(NGC_TEXT, encoding="utf-8")
    assert "fewer than" in catalog_files._openngc_main_problem(path)
    path.write_text(ADDENDUM_TEXT.replace("Name;Type", "Nom;Type"), encoding="utf-8")
    assert "column header" in str(catalog_files._openngc_addendum_problem(path))
    path.write_text(ADDENDUM_TEXT, encoding="utf-8")
    assert "fewer than" in str(catalog_files._openngc_addendum_problem(path))


def test_hipparcos_and_bright_star_files_are_checked_and_downloaded(tmp_path: Path) -> None:
    """Hipparcos starts with ``H|``; the Bright Star file stays gzip."""
    hipparcos = dataclasses.replace(catalog_files.HIPPARCOS_FILE, minimum_size_bytes=1, size_bytes=None)
    hip_bytes = b"H|        1| 00 00 00.22 +01 05 20.4\n"
    downloader = FakeDownloader({hipparcos.urls[0]: hip_bytes})
    path = catalog_files.set_up_catalog_file(hipparcos, tmp_path, downloader)
    assert path.read_bytes() == hip_bytes
    bad = FakeDownloader(dict.fromkeys(hipparcos.urls, b"<html>no</html>"))
    assert "Hipparcos" in str(
        catalog_files.set_up_catalogs([hipparcos], tmp_path / "other", bad, force=True)["hipparcos"]
    )
    rows = b"".join(
        b"%4d" % number + b" " * 196 + b"\n" for number in range(catalog_files.MINIMUM_BRIGHT_STAR_ROWS)
    )
    packed = gzip.compress(rows)
    bright = dataclasses.replace(catalog_files.BRIGHT_STAR_FILE, minimum_size_bytes=1, size_bytes=len(packed))
    path = catalog_files.set_up_catalog_file(bright, tmp_path, FakeDownloader({bright.urls[0]: packed}))
    assert path.name == "catalog.gz" and path.read_bytes() == packed
    short = gzip.compress(rows[:1000])
    short_file = dataclasses.replace(bright, size_bytes=len(short))
    problems = catalog_files.set_up_catalogs(
        [short_file], tmp_path / "short", FakeDownloader(dict.fromkeys(bright.urls, short))
    )
    assert "fewer than" in problems["bsc"]


def test_setup_builds_the_hipparcos_compact_cache(tmp_path: Path) -> None:
    """The setup hook builds the cache, so a run does not."""
    hip_bytes = b"".join(
        hipparcos_line(number, 10.0, 20.0, 0.0, 0.0).encode("ascii") + b"\n" for number in (1, 2)
    )
    hipparcos = dataclasses.replace(
        catalog_files.HIPPARCOS_FILE,
        minimum_size_bytes=1,
        size_bytes=None,
        content_problem=lambda path: None,
    )
    assert hipparcos.build_cache is not None
    hipparcos_stars._loaded.clear()
    downloader = FakeDownloader({hipparcos.urls[0]: hip_bytes})
    failures = catalog_files.set_up_catalogs([hipparcos], tmp_path, downloader)
    path = tmp_path / hipparcos_stars.HIPPARCOS_RELATIVE_PATH
    assert failures == {}
    assert read_column_cache(path, hipparcos_stars.CACHE_FORMAT) is not None
    hipparcos_stars._loaded.clear()


def test_a_cache_build_that_cannot_import_is_reported_not_raised(tmp_path: Path) -> None:
    """An import failure in a cache build leaves the file set up."""

    def fail(folder: Path) -> None:
        raise ImportError("pandas did not start")

    broken_cache = dataclasses.replace(PINNED, urls=PINNED.urls[:1], build_cache=fail)
    downloader = FakeDownloader({PINNED.urls[0]: PAYLOAD})
    assert catalog_files.set_up_catalogs([broken_cache], tmp_path, downloader) == {}
    assert (tmp_path / PINNED.relative_path).exists()


def test_a_stellarium_copy_must_be_the_pinned_version(tmp_path: Path) -> None:
    """Another version of Stellarium's file is refused."""
    path = tmp_path / "catalog.txt"
    path.write_text(STELLARIUM_TEXT, encoding="utf-8")
    assert catalog_files._stellarium_problem(path) is None
    path.write_text(STELLARIUM_TEXT.replace("3.23", "3.22"), encoding="utf-8")
    assert "3.23" in str(catalog_files._stellarium_problem(path))
