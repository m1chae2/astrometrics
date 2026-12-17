"""Tests for the offline catalogs' setup, check mode and status.

A stand-in downloader serves small files, so no test touches the network or
the real catalogs folder.
"""

import dataclasses
import hashlib
import io
from pathlib import Path

import pytest

from astrometricslib._internal.drivers.local_catalogs import (
    catalog_files,
    iau_star_names,
    skiff_types,
    vsx_variables,
)
from astrometricslib._internal.drivers.local_catalogs.catalog_files import CatalogFile
from astrometricslib._internal.drivers.local_catalogs.status import local_catalog_status
from astrometricslib._internal.drivers.local_catalogs.test.test_local_catalog_readers import (
    IAU_TEXT,
    SKIFF_ROWS,
    VSX_HEADER,
    VSX_ROWS,
)
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.scripts import set_up_offline_catalogs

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


def test_the_real_pins_describe_the_three_files() -> None:
    """The catalogs have https sources and unique paths; Skiff is pinned."""
    assert [file.key for file in catalog_files.CATALOG_FILES] == ["skiff", "iau", "vsx"]
    assert len({file.relative_path for file in catalog_files.CATALOG_FILES}) == 3
    for file in catalog_files.CATALOG_FILES:
        assert file.urls and all(url.startswith("https://") for url in file.urls)
    assert catalog_files.SKIFF_FILE.size_bytes and len(catalog_files.SKIFF_FILE.sha256) == 64


def _write_all_fixture_catalogs(folder: Path) -> None:
    """Write small valid copies of the three catalogs.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    """
    for relative_path, text in (
        (skiff_types.SKIFF_RELATIVE_PATH, "\n".join(SKIFF_ROWS) + "\n"),
        (iau_star_names.IAU_RELATIVE_PATH, IAU_TEXT),
        (vsx_variables.VSX_RELATIVE_PATH, "\n".join([VSX_HEADER, *VSX_ROWS]) + "\n"),
    ):
        path = folder / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def test_status_reports_present_missing_dates_and_counts(tmp_path: Path) -> None:
    """The status shows a missing catalog, then each one's date and count."""
    assert [(s.key, s.present, s.file_date, s.row_count) for s in local_catalog_status(tmp_path)] == [
        ("skiff", False, None, None),
        ("iau", False, None, None),
        ("vsx", False, None, None),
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
    assert output.count("not installed") == 6 and downloader.requests == []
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
