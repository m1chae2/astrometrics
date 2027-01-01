r"""Tests for the download of the local Gaia catalog.

A stand-in serves a listing and small Parquet files made here, so no test
touches the network or the real catalogs folder.

Making a Parquet file needs ``pyarrow``, which the app's environment leaves out
on purpose (see ``backend/tests/test_lazy_imports.py``), so these tests are
skipped there. To run them in a temporary environment::

    uv run --isolated --frozen --no-default-groups --group test \
        --with pyarrow==27.0.0 pytest <this file>
"""

import io
import re
import urllib.parse
from pathlib import Path

import filelock
import pytest

from astrometricslib._internal.drivers.local_catalogs import gaia_catalog, gaia_download
from astrometricslib._internal.drivers.sky_tiles import healpix_pixels_of_points
from astrometricslib.exceptions import ConflictError
from astrometricslib.scripts import set_up_gaia_catalog

_NO_PYARROW = (
    "pyarrow is not installed (the app's environment leaves it out on purpose), so no small Parquet "
    "file can be made; run this file with: uv run --isolated --frozen --no-default-groups --group test "
    "--with pyarrow==27.0.0 pytest"
)
pyarrow = pytest.importorskip("pyarrow", reason=_NO_PYARROW)
parquet = pytest.importorskip("pyarrow.parquet", reason=_NO_PYARROW)

# A place in the north and one far south of the catalog's limit.
NORTH = (10.0, 40.0)
NORTH_TOO = (200.0, 10.0)
SOUTH = (10.0, -70.0)


def star_number(ra: float, dec: float, counter: int) -> int:
    """Make a Gaia-like source number for a place.

    Parameters
    ----------
    ra, dec : `float`
        The place, in degrees.
    counter : `int`
        Tells the stars of one place apart.

    Returns
    -------
    source_id : `int`
        A number that starts with the place's level-12 pixel.
    """
    return (int(healpix_pixels_of_points(12, ra, dec)) << 35) + counter


def file_name(ra: float, dec: float, order: int = 5) -> str:
    """Name the source file that holds a place.

    Parameters
    ----------
    ra, dec : `float`
        The place, in degrees.
    order : `int`, optional
        The file's HEALPix level.

    Returns
    -------
    name : `str`
        The name, as in the listing.
    """
    pixel = int(healpix_pixels_of_points(order, ra, dec))
    return f"Norder={order}/Dir={pixel // 10000 * 10000}/Npix={pixel}.parquet"


def make_parquet(ra: float, dec: float) -> bytes:
    """Make a source file of five stars around a place, in two row groups.

    The third star is fainter than the catalog's limit, the fourth has no
    magnitude, and the second has no motion, color or dust value.

    Parameters
    ----------
    ra, dec : `float`
        The place, in degrees.

    Returns
    -------
    content : `bytes`
        The Parquet file.
    """
    count = 5
    table = pyarrow.table({
        "solution_id": pyarrow.array(range(count), type=pyarrow.int64()),
        "source_id": pyarrow.array([star_number(ra, dec, n) for n in range(count)], type=pyarrow.int64()),
        "ra": [ra, ra + 0.001, ra + 0.002, ra + 0.003, ra + 0.004],
        "ra_error": pyarrow.array([0.1] * count, type=pyarrow.float32()),
        "dec": [dec, dec + 0.001, dec + 0.002, dec + 0.003, dec + 0.004],
        "pmra": [12.345, None, 1.0, 1.0, -10362.39],
        "pmdec": [-5.5, None, 1.0, 1.0, 2.0],
        "phot_g_mean_mag": pyarrow.array([8.25, 17.5, 18.4, None, 12.0], type=pyarrow.float32()),
        "bp_rp": pyarrow.array([0.82, None, 1.0, 1.0, 2.5], type=pyarrow.float32()),
        "phot_variable_flag": ["VARIABLE", "NOT_AVAILABLE", "VARIABLE", "NOT_AVAILABLE", "NOT_AVAILABLE"],
        "ag_gspphot": pyarrow.array([0.25, None, 1.0, 1.0, 0.5], type=pyarrow.float32()),
        "ebpminrp_gspphot": pyarrow.array([0.125, None, 1.0, 1.0, 0.25], type=pyarrow.float32()),
    })
    buffer = io.BytesIO()
    parquet.write_table(table, buffer, row_group_size=3, compression="zstd")
    return buffer.getvalue()


class FakeCopy:
    """A stand-in for the public copy: a paged listing and byte ranges.

    Parameters
    ----------
    files : `dict` [`str`, `bytes`]
        Each source file's name and content.
    failing : `tuple` [`str`], optional
        Files whose every read fails.
    """

    def __init__(self, files: dict[str, bytes], failing: tuple[str, ...] = ()) -> None:
        """Keep the files and an empty list of the reads."""
        self.files = files
        self.failing = failing
        self.reads: list[str] = []

    def __call__(self, url: str, byte_range: tuple[int, int] | None) -> bytes:
        """Answer one read.

        Parameters
        ----------
        url : `str`
            The address.
        byte_range : `tuple` [`int`, `int`] or `None`
            The first and last byte wanted.

        Returns
        -------
        content : `bytes`
            The answer.

        Raises
        ------
        OSError
            For a file named in `failing`.
        """
        if "list-type=2" in url:
            return self._listing(url)
        name = url.removeprefix(gaia_download.SOURCE_URL)
        self.reads.append(name)
        if name in self.failing:
            raise OSError("the server closed the connection")
        content = self.files[name]
        return content if byte_range is None else content[byte_range[0] : byte_range[1] + 1]

    def _listing(self, url: str) -> bytes:
        """List one file a page, so that the next page has to be asked for.

        Parameters
        ----------
        url : `str`
            The listing's address.

        Returns
        -------
        page : `bytes`
            One page, as XML.
        """
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        position = int(query.get("continuation-token", ["0"])[0])
        name, content = list(self.files.items())[position]
        page = (
            f"<ListBucketResult><Contents><Key>{gaia_download.SOURCE_PREFIX}{name}</Key>"
            f"<LastModified>2025</LastModified><Size>{len(content)}</Size></Contents>"
        )
        if position + 1 < len(self.files):
            page += f"<NextContinuationToken>{position + 1}</NextContinuationToken>"
        return (page + "</ListBucketResult>").encode()


@pytest.fixture(autouse=True)
def plenty_of_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Say there is room, whatever the disk of the test run holds."""
    monkeypatch.setattr(gaia_download, "_free_bytes", lambda _path: 10**15)


@pytest.fixture
def copy() -> FakeCopy:
    """Make a copy with two northern files and one southern.

    Returns
    -------
    copy : `FakeCopy`
        The stand-in.
    """
    return FakeCopy({file_name(*place): make_parquet(*place) for place in (NORTH, NORTH_TOO, SOUTH)})


def download(folder: Path, copy: FakeCopy, **options: object) -> gaia_download.DownloadSummary:
    """Run the download against a stand-in, with no waits between repeats.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    copy : `FakeCopy`
        The stand-in.
    **options
        Passed to `gaia_download.download_gaia_catalog`.

    Returns
    -------
    summary : `~gaia_download.DownloadSummary`
        What the run did.
    """
    options.setdefault("retry_pauses", (0.0, 0.0))
    return gaia_download.download_gaia_catalog(folder, fetch=copy, **options)


def test_the_download_keeps_the_bright_stars_of_northern_files(tmp_path: Path, copy: FakeCopy) -> None:
    """Only northern files are planned, and only stars under the limit."""
    summary = download(tmp_path, copy)

    assert (summary.stored, summary.failed, summary.stopped_reason) == (2, (), "")
    assert summary.state.complete
    assert summary.state.files_total == 2
    assert summary.state.stars == 6
    assert file_name(*SOUTH) not in copy.reads
    stars = gaia_catalog.stars_by_source_id([star_number(*NORTH, n) for n in range(5)], tmp_path)
    by_number = {star.source_id - star_number(*NORTH, 0): star for star in stars}
    assert sorted(by_number) == [0, 1, 4]
    first = by_number[0]
    assert (first.ra, first.dec) == pytest.approx(NORTH, abs=1e-6)
    assert (first.g, first.bp_rp, first.ag, first.ebpminrp) == pytest.approx((8.25, 0.82, 0.25, 0.125))
    assert (first.pmra, first.pmdec) == pytest.approx((12.345, -5.5), abs=0.006)
    assert first.variable == 1
    assert by_number[1][4:] == (None, None, None, None, None, 0)
    assert by_number[4].pmra == pytest.approx(-10362.39, abs=0.006)


def test_a_finished_file_marks_its_tiles_complete(tmp_path: Path, copy: FakeCopy) -> None:
    """A level-5 file completes its 16 level-7 tiles, and no others."""
    download(tmp_path, copy)

    pixel = int(healpix_pixels_of_points(5, *NORTH))
    inside = list(range(pixel * 16, pixel * 16 + 16))
    south = int(healpix_pixels_of_points(7, *SOUTH))

    assert gaia_catalog.complete_tiles([*inside, south], 7, tmp_path) == set(inside)
    assert gaia_catalog.complete_tiles([pixel], 5, tmp_path) == {pixel}
    assert gaia_catalog.complete_tiles([inside[0] * 4 + 3], 8, tmp_path) == {inside[0] * 4 + 3}


def test_a_stopped_download_goes_on_where_it_was(tmp_path: Path, copy: FakeCopy) -> None:
    """Ctrl+C keeps the finished file, and it is not read again."""
    second = file_name(*NORTH)
    ask = copy.__call__

    def interrupted(url: str, byte_range: tuple[int, int] | None) -> bytes:
        """Press Ctrl+C when the file stored last is read.

        Returns
        -------
        content : `bytes`
            What the copy gives.

        Raises
        ------
        KeyboardInterrupt
            For that file.
        """
        if url.endswith(second):
            raise KeyboardInterrupt
        return ask(url, byte_range)

    order = sorted((file_name(*NORTH), file_name(*NORTH_TOO)), key=lambda name: int(name.split("=")[-1][:-8]))
    second = order[1]
    with pytest.raises(KeyboardInterrupt):
        gaia_download.download_gaia_catalog(tmp_path, fetch=interrupted, workers=1)
    state = gaia_catalog.read_catalog_state(tmp_path)
    assert state is not None
    assert (state.files_done, state.files_total, state.complete) == (1, 2, False)

    copy.reads.clear()
    summary = download(tmp_path, copy)

    assert summary.state.complete
    assert set(copy.reads) == {second}


def test_a_file_that_cannot_be_read_is_reported_and_tried_again_later(tmp_path: Path, copy: FakeCopy) -> None:
    """Each try repeats, the other files are stored, and a later run fills."""
    broken = file_name(*NORTH)
    copy.failing = (broken,)

    summary = download(tmp_path, copy, workers=1)

    assert summary.failed == (broken,)
    assert summary.stored == 1
    assert copy.reads.count(broken) == 3
    copy.failing = ()
    assert download(tmp_path, copy).state.complete


def test_the_download_stops_after_three_files_in_a_row_fail(tmp_path: Path) -> None:
    """A server that answers no file ends the run with a reason."""
    places = [(10.0, 40.0), (100.0, 40.0), (200.0, 40.0), (300.0, 40.0), (50.0, 5.0)]
    copy = FakeCopy({file_name(*place): make_parquet(*place) for place in places})
    copy.failing = tuple(copy.files)

    summary = download(tmp_path, copy, workers=1)

    assert len(summary.failed) == gaia_download.FAILED_FILES_IN_A_ROW_LIMIT
    assert "in a row" in summary.stopped_reason
    assert summary.stored == 0


def test_a_long_footer_is_read_whole(tmp_path: Path, copy: FakeCopy, monkeypatch: pytest.MonkeyPatch) -> None:
    """A footer longer than the first read takes a second read."""
    monkeypatch.setattr(gaia_download, "FOOTER_GUESS_BYTES", 16)

    assert download(tmp_path, copy).state.stars == 6


def test_no_disk_space_downloads_nothing(tmp_path: Path, copy: FakeCopy) -> None:
    """The run says how much space it needs and stores no file."""
    summary = download(tmp_path, copy, free_bytes=lambda _path: 1_000_000)

    assert "Not enough disk space" in summary.stopped_reason
    assert summary.stored == 0
    assert copy.reads == []


def test_only_the_asked_pieces_of_sky_are_downloaded(tmp_path: Path, copy: FakeCopy) -> None:
    """``only`` names a level and pixel."""
    pixel = int(healpix_pixels_of_points(5, *NORTH))

    summary = download(tmp_path, copy, only=[f"5/{pixel}"])

    assert (summary.stored, summary.state.files_total) == (1, 2)
    assert set(copy.reads) == {file_name(*NORTH)}


def test_a_second_download_of_the_same_catalog_is_refused(tmp_path: Path, copy: FakeCopy) -> None:
    """One program fills a catalog at a time."""
    path = gaia_catalog.gaia_catalog_path(tmp_path)
    path.parent.mkdir(parents=True)

    with filelock.FileLock(f"{path}.lock"), pytest.raises(ConflictError):
        download(tmp_path, copy)


def test_the_script_reports_the_state_and_downloads(
    tmp_path: Path, copy: FakeCopy, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--check`` changes nothing; a run stores the files and says so."""
    monkeypatch.setattr(set_up_gaia_catalog, "lower_process_priority", lambda _niceness: None)
    folder = ["--folder", str(tmp_path)]

    assert set_up_gaia_catalog.main(["--check", *folder]) == 1
    assert "not installed" in capsys.readouterr().out
    assert not gaia_catalog.gaia_catalog_path(tmp_path).exists()
    assert set_up_gaia_catalog.main(folder, copy) == 0
    printed = capsys.readouterr().out
    assert re.search(r"\[2/2 files\]", printed)
    assert set_up_gaia_catalog.main(["--check", *folder]) == 0
    assert "complete" in capsys.readouterr().out
