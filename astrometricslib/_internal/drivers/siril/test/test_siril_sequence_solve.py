"""Tests for Siril's plate solve of every frame of a session.

Siril is not started: a stand-in takes the place of the short script run,
reads the script it is given, and writes the converted, solved frames and the
conversion list the way Siril does. The tests check the commands, that the
frames are only linked, that a frame Siril cannot solve gets a reason and does
not stop the others, and that the first frame's focal length is the one the
group uses. Every test uses the temporary Siril settings home of the folder's
``conftest.py``, so the user's own Siril settings are never read or changed.
"""

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib._internal.drivers.interfaces.plate_solve_driver import PlateSolveHeader
from astrometricslib._internal.drivers.siril.astrometry import sequence_solve
from astrometricslib._internal.drivers.siril.astrometry.plate_solve import (
    PlateSolveOutcome,
    seqplatesolve_command,
)
from astrometricslib._internal.drivers.siril.astrometry.sequence_solve import solve_frames
from astrometricslib._internal.drivers.siril.core import script_run
from astrometricslib._internal.drivers.siril.core.script_run import SirilScriptTimeout

SOLVED_FOCAL_LENGTH = 404.0


def write_frame(path: Path) -> str:
    """Write a small FITS frame with a start position and an optic.

    Parameters
    ----------
    path : `pathlib.Path`
        Where to write the frame.

    Returns
    -------
    path_text : `str`
        The path as text.
    """
    header = fits.Header({"RA": 250.4197, "DEC": 36.44781, "FOCALLEN": 405.0, "XPIXSZ": 3.76})
    fits.PrimaryHDU(np.zeros((8, 8), dtype=np.float32), header).writeto(path)
    return str(path)


def solved_header() -> fits.Header:
    """Build the header Siril writes into a solved frame.

    Returns
    -------
    header : `astropy.io.fits.Header`
        A sky map and the focal length the solution fits.
    """
    return fits.Header({
        "CTYPE1": "RA---TAN",
        "CTYPE2": "DEC--TAN",
        "CRVAL1": 250.4,
        "CRVAL2": 36.5,
        "FOCALLEN": SOLVED_FOCAL_LENGTH,
    })


class FakeSiril:
    """A stand-in for `run_siril_script` that solves like Siril.

    Attributes
    ----------
    group_calls : `list` [`dict`]
        What each sequence run was given: the commands, the keyword
        arguments and the folder's contents when it started.
    """

    def __init__(self, unsolved_numbers: tuple[int, ...] = ()) -> None:
        """Say which frames of a group Siril cannot solve.

        Parameters
        ----------
        unsolved_numbers : `tuple` [`int`], optional
            The numbers of the frames in each group, counted from 1, that
            Siril leaves unsolved.
        """
        self.unsolved_numbers = unsolved_numbers
        self.group_calls: list[dict[str, Any]] = []

    def __call__(self, directory: str, commands: list[str], siril_executable: str, **options: Any) -> bool:
        """Act like one Siril run: link the frames, solve them and print.

        Returns
        -------
        succeeded : `bool`
            Always `True`.
        """
        folder = Path(directory)
        staged = sorted(path.name for path in folder.iterdir() if path.name.startswith("frame_"))
        self.group_calls.append({
            "commands": commands,
            "options": options,
            "executable": siril_executable,
            "files": staged,
            # Linux stages a frame as a symbolic link, Windows as a hard link;
            # either way it is the library's own file, not a copy.
            "were_links": [
                (folder / name).is_symlink() or (folder / name).stat().st_nlink > 1 for name in staged
            ],
        })
        lines = []
        conversion = []
        for number, name in enumerate(staged, start=1):
            converted = f"frames_{number:05d}.fits"
            conversion.append(f"'{folder / name}' -> '{converted}'")
            fits.PrimaryHDU(np.zeros((8, 8), dtype=np.float32), solved_header()).writeto(folder / converted)
            if number not in self.unsolved_numbers:
                lines.append(f"log: Image {converted} platesolved and updated")
        (folder / "frames_conversion.txt").write_text("\n".join(conversion) + "\n")
        output = "\n".join(lines) + "\n"
        script_run._last_siril_output.set(output)
        script_run._last_siril_messages.set(output)
        return True

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the real script run in the sequence-solve module."""
        monkeypatch.setattr(sequence_solve, "run_siril_script", self)


@pytest.fixture
def catalog(tmp_path: Path) -> str:
    """Make a stand-in Gaia catalog file.

    Returns
    -------
    path : `str`
        The file's path.
    """
    path = tmp_path / "siril_cat_healpix8_astro.dat"
    path.write_bytes(b"catalog")
    return str(path)


@pytest.fixture
def first_frame_solves(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Make the solve of the first frame succeed with a known focal length.

    Returns
    -------
    calls : `list` [`dict`]
        The arguments each call of the first-frame solve received.
    """
    calls: list[dict[str, Any]] = []

    def fake_solve_image(
        image_path: str, siril_executable: str, hints: dict, *args: Any
    ) -> PlateSolveOutcome:
        calls.append({"path": image_path, "executable": siril_executable, "hints": hints})
        return PlateSolveOutcome(header=PlateSolveHeader.from_header(solved_header()), failure_reason=None)

    monkeypatch.setattr(sequence_solve, "solve_image", fake_solve_image)
    return calls


def test_the_sequence_command_always_forces_and_keeps_the_image_the_right_way_up() -> None:
    """Verify the command carries the options a sequence solve needs."""
    command = seqplatesolve_command(
        "frames", "localgaia", ra_deg=250.4197, dec_deg=36.44781, focal_length_mm=405.0, pixel_size_um=3.76
    )
    assert command == (
        "seqplatesolve frames 250.419700,36.447810 -catalog=localgaia -focal=405.000 "
        "-pixelsize=3.7600 -force -noflip"
    )


def test_every_frame_is_solved_in_one_run_with_the_first_frames_focal_length(
    tmp_path: Path, catalog: str, monkeypatch: pytest.MonkeyPatch, first_frame_solves: list[dict[str, Any]]
) -> None:
    """Verify one run solves the later frames and each gets its own header."""
    paths = [write_frame(tmp_path / f"f{index}.fits") for index in range(4)]
    before = [Path(path).read_bytes() for path in paths]
    fake = FakeSiril()
    fake.install(monkeypatch)

    solves = solve_frames(paths, "siril-cli", {}, catalog_path=catalog)

    assert list(solves) == paths
    assert all(solve.header is not None and solve.reason is None for solve in solves.values())
    assert first_frame_solves[0]["path"] == paths[0]
    assert len(fake.group_calls) == 1
    call = fake.group_calls[0]
    assert call["commands"] == [
        "requires 1.4.0",
        f"set core.catalogue_gaia_astro={catalog}",
        "link frames",
        "seqplatesolve frames 250.419700,36.447810 -catalog=localgaia -focal=404.000 "
        "-pixelsize=3.7600 -force -noflip",
        "close",
    ]
    assert call["files"] == ["frame_00001.fits", "frame_00002.fits", "frame_00003.fits"]
    # The library's frames are only linked, never copied or changed.
    assert all(call["were_links"])
    assert call["options"]["wait_for_slot"] is False
    assert call["options"]["offline"] is True
    assert [Path(path).read_bytes() for path in paths] == before


def test_a_frame_siril_cannot_solve_gets_a_reason_and_the_others_are_solved(
    tmp_path: Path, catalog: str, monkeypatch: pytest.MonkeyPatch, first_frame_solves: list[dict[str, Any]]
) -> None:
    """Verify an unsolved frame is named with a reason and not tried again."""
    paths = [write_frame(tmp_path / f"f{index}.fits") for index in range(4)]
    fake = FakeSiril(unsolved_numbers=(2,))
    fake.install(monkeypatch)

    solves = solve_frames(paths, "siril-cli", {}, catalog_path=catalog)

    assert solves[paths[2]].header is None
    assert "no solution" in (solves[paths[2]].reason or "")
    assert solves[paths[1]].header is not None
    assert solves[paths[3]].header is not None
    assert len(fake.group_calls) == 1


def test_siril_that_cannot_be_started_gives_every_frame_a_reason(
    tmp_path: Path, catalog: str, monkeypatch: pytest.MonkeyPatch, first_frame_solves: list[dict[str, Any]]
) -> None:
    """Verify a start error is a reason for each frame, not an exception."""
    paths = [write_frame(tmp_path / f"f{index}.fits") for index in range(3)]

    def refuse(*args: Any, **options: Any) -> bool:
        """Fail like a missing program.

        Raises
        ------
        OSError
            Always.
        """
        raise OSError("no such program")

    monkeypatch.setattr(sequence_solve, "run_siril_script", refuse)

    solves = solve_frames(paths, "siril-cli", {}, catalog_path=catalog)

    assert solves[paths[0]].header is not None
    assert all("could not be started" in (solves[path].reason or "") for path in paths[1:])


class TimedOutSiril(FakeSiril):
    """A stand-in for a Siril that is stopped after it solved some frames.

    It writes the converted frames and the conversion list as `FakeSiril`
    does, but marks only the frames before ``solved_count`` as plate solved,
    prints nothing a caller could read, and then raises the timeout.
    """

    def __init__(self, solved_count: int) -> None:
        """Say how many frames Siril solved before it was stopped.

        Parameters
        ----------
        solved_count : `int`
            The number of frames, counted from the first of the group, with
            a solution when the run is stopped.
        """
        super().__init__()
        self.solved_count = solved_count

    def __call__(self, directory: str, commands: list[str], siril_executable: str, **options: Any) -> bool:
        """Write what Siril had written by then and run out of time.

        Raises
        ------
        SirilScriptTimeout
            Always.
        """
        super().__call__(directory, commands, siril_executable, **options)
        for number in range(1, 10):
            converted = Path(directory) / f"frames_{number:05d}.fits"
            if not converted.exists():
                break
            if number > self.solved_count:
                # An unsolved copy is the original frame: no solution marks.
                original = fits.getheader(Path(directory) / f"frame_{number:05d}.fits")
                fits.PrimaryHDU(np.zeros((8, 8), dtype=np.float32), original).writeto(
                    converted, overwrite=True
                )
            else:
                header = solved_header()
                header["PLTSOLVD"] = True
                header["CRPIX1"] = header["CRPIX2"] = 4.0
                fits.PrimaryHDU(np.zeros((8, 8), dtype=np.float32), header).writeto(converted, overwrite=True)
        raise SirilScriptTimeout("siril", options["timeout_seconds"])


def test_a_group_that_runs_out_of_time_keeps_the_solutions_already_written(
    tmp_path: Path, catalog: str, monkeypatch: pytest.MonkeyPatch, first_frame_solves: list[dict[str, Any]]
) -> None:
    """Verify frames solved before the stop keep their solutions."""
    paths = [write_frame(tmp_path / f"f{index}.fits") for index in range(5)]
    timed_out = TimedOutSiril(solved_count=2)
    timed_out.install(monkeypatch)

    solves = solve_frames(paths, "siril-cli", {}, catalog_path=catalog)

    assert solves[paths[0]].header is not None
    assert solves[paths[1]].header is not None and solves[paths[2]].header is not None
    for path in paths[3:]:
        assert solves[path].header is None
        reason = solves[path].reason or ""
        assert "ran out of time" in reason
        limit = (
            sequence_solve.SEQUENCE_BASE_TIMEOUT_SECONDS
            + sequence_solve.SEQUENCE_TIMEOUT_SECONDS_PER_FRAME * 4
        )
        assert f"{limit} s" in reason


def test_a_timed_out_group_does_not_count_a_frame_that_was_solved_before(
    tmp_path: Path, catalog: str, monkeypatch: pytest.MonkeyPatch, first_frame_solves: list[dict[str, Any]]
) -> None:
    """Verify an older solution is not taken for a new one."""
    paths = [write_frame(tmp_path / f"f{index}.fits") for index in range(3)]
    old_header = fits.getheader(paths[1])
    old_header.update(solved_header())
    old_header["PLTSOLVD"] = True
    old_header["CRPIX1"] = old_header["CRPIX2"] = 4.0
    fits.PrimaryHDU(np.zeros((8, 8), dtype=np.float32), old_header).writeto(paths[1], overwrite=True)
    timed_out = TimedOutSiril(solved_count=0)
    timed_out.install(monkeypatch)

    solves = solve_frames(paths, "siril-cli", {}, catalog_path=catalog)

    assert solves[paths[1]].header is None
    assert "ran out of time" in (solves[paths[1]].reason or "")


def test_the_group_time_limit_lets_a_group_of_failed_frames_finish() -> None:
    """Verify a group in which every frame fails fits in its limit.

    A failed frame took about 5 s on the M 13 frame (AST-23). The limit has
    to cover a full group of them, and it has to grow with the group.
    """
    full_group = sequence_solve.SEQUENCE_BASE_TIMEOUT_SECONDS + (
        sequence_solve.SEQUENCE_TIMEOUT_SECONDS_PER_FRAME * sequence_solve.FRAMES_PER_GROUP
    )
    assert full_group >= sequence_solve.FRAMES_PER_GROUP * 5
    assert sequence_solve.SEQUENCE_TIMEOUT_SECONDS_PER_FRAME >= 10


def test_a_long_session_is_solved_in_groups(
    tmp_path: Path, catalog: str, monkeypatch: pytest.MonkeyPatch, first_frame_solves: list[dict[str, Any]]
) -> None:
    """Verify the frames after the first go in groups of the set size."""
    monkeypatch.setattr(sequence_solve, "FRAMES_PER_GROUP", 2)
    paths = [write_frame(tmp_path / f"f{index}.fits") for index in range(6)]
    fake = FakeSiril()
    fake.install(monkeypatch)

    solves = solve_frames(paths, "siril-cli", {}, catalog_path=catalog)

    assert [len(call["files"]) for call in fake.group_calls] == [2, 2, 1]
    assert all(solve.header is not None for solve in solves.values())


def test_when_the_first_frame_cannot_be_solved_no_frame_is(
    tmp_path: Path, catalog: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify every frame is mapped through the first, so none is solved."""
    paths = [write_frame(tmp_path / f"f{index}.fits") for index in range(3)]
    monkeypatch.setattr(
        sequence_solve,
        "solve_image",
        lambda *args, **kwargs: PlateSolveOutcome(
            header=None, failure_reason="Plate solving failed: no match"
        ),
    )
    fake = FakeSiril()
    fake.install(monkeypatch)

    solves = solve_frames(paths, "siril-cli", {}, catalog_path=catalog)

    assert all(solve.header is None for solve in solves.values())
    assert all("reference frame" in (solve.reason or "") for solve in solves.values())
    assert not fake.group_calls


def test_a_first_frame_with_no_start_position_gives_no_solutions(tmp_path: Path, catalog: str) -> None:
    """Verify a header with no position is reported, not solved."""
    path = tmp_path / "blind.fits"
    fits.PrimaryHDU(np.zeros((8, 8), dtype=np.float32), fits.Header({"XPIXSZ": 3.76})).writeto(path)

    solves = solve_frames([str(path)], "siril-cli", {}, catalog_path=catalog)

    assert solves[str(path)].header is None
    assert "no start position" in (solves[str(path)].reason or "")


def test_no_catalog_gives_no_solutions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify a missing Gaia catalog is reported as the reason."""
    path = write_frame(tmp_path / "f0.fits")
    monkeypatch.setattr(sequence_solve, "find_local_gaia_catalog", lambda: None)

    solves = solve_frames([path], "siril-cli", {})

    assert solves[path].header is None
    assert "catalog" in (solves[path].reason or "")


def test_no_frames_give_no_solutions() -> None:
    """Verify an empty session gives an empty answer."""
    assert solve_frames([], "siril-cli", {}) == {}
