"""Purpose: Test the plan files that hand a night to Ekos.

Description: The files that `write_plan` makes are compared, byte for byte,
with the files under ``golden/``. Their layout follows the plans that KStars
3.8.6 ran on the simulator.
"""

import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- the script is run for real
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

import pytest

from wayfindinglib.drivers.ekos.dark_files import DarkRow, merge_darks, write_darks
from wayfindinglib.drivers.ekos.plan_files import (
    RELEASE_NAME,
    PlanExposure,
    PlanTarget,
    job_count,
    keep_jobs,
    send_of,
    target_id_of,
    without_copies,
    write_plan,
)

GOLDEN = Path(__file__).with_name("golden")
ODD_NAME = "NGC 1 <&> 'x'/y ü\n"


def _plan() -> dict[str, str]:
    """Write a plan of two targets, one with an odd name.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The files.
    """
    targets = [
        PlanTarget(
            target_id="M 31",
            name="M 31",
            ra_hours=0.7123,
            dec_deg=41.269,
            exposures=[PlanExposure("L", 20.0, 6), PlanExposure("SPEC", 20.0, 3, delay_s=1.0)],
            minimum_altitude_deg=15.0,
            refocus_degc=2.8,
        ),
        PlanTarget(
            target_id=ODD_NAME,
            name=ODD_NAME,
            ra_hours=1.5641,
            dec_deg=-30.66,
            exposures=[PlanExposure(None, 5.0, 2)],
            start_at=datetime(2026, 12, 25, 3, 0, tzinfo=UTC),
        ),
    ]
    return write_plan(
        targets,
        plans_path="/home/stellarmate/Pictures/.astrometrics-plans",
        send_id="20261224T230000_abc",
        profile="My rig",
        pictures_path="/home/stellarmate/Pictures",
        frame_size_px=(3008, 3008),
        now=datetime(2026, 12, 24, 23, 0, tzinfo=UTC),
    )


def test_the_files_match_the_golden_files() -> None:
    """Each file has the content that was checked by eye."""
    files = _plan()

    names = [PurePosixPath(path).name for path in files]
    assert names == [f"000-t{b'M 31'.hex()}.esq", f"001-t{ODD_NAME.encode().hex()}.esq", "plan.esl"]
    for golden, text in zip(("first.esq", "second.esq", "plan.esl"), files.values(), strict=True):
        assert text == (GOLDEN / golden).read_text(encoding="utf-8"), golden


def test_odd_names_stay_well_formed_and_map_back() -> None:
    """Every file parses, and each sequence path gives its exact target id."""
    files = _plan()

    for text in files.values():
        ElementTree.fromstring(text.split("?>", 1)[1])
    first, second, schedule = files
    assert [target_id_of(f"file://{first}"), target_id_of(second)] == ["M 31", ODD_NAME]
    assert target_id_of("/home/x/my own.esq") is None
    assert send_of(first) == "20261224T230000_abc"
    assert target_id_of(schedule) is None


def test_keeping_jobs_takes_out_the_others() -> None:
    """A schedule with one job kept holds no other, and still parses."""
    first, second, schedule = _plan().items()

    kept = keep_jobs(schedule[1], {PurePosixPath(second[0]).name})

    assert kept.count("<Job>") == 1
    assert PurePosixPath(first[0]).name not in kept
    assert "<ErrorHandlingStrategy value='0'>" in kept
    ElementTree.fromstring(kept.split("?>", 1)[1])
    assert "<Step>Focus</Step>" not in kept
    assert keep_jobs(schedule[1], {PurePosixPath(second[0]).name}, focus=True).count("Focus</Step>") == 1


def test_the_dark_files_match_the_golden_files() -> None:
    """The queue, the script, the sequence and the schedule that names them."""
    rows = merge_darks([DarkRow(60.0, 10), DarkRow(60.0, 20), DarkRow(5.0, 3, gain=100, offset=50)])
    folder = "/home/stellarmate/Pictures/.astrometrics-plans/darks"
    files = write_darks(
        rows,
        folder=folder,
        send_id="20261224T230000_abc",
        pictures_path="/home/stellarmate/Pictures",
        frame_size_px=(3008, 3008),
        # The usual closing tasks of KStars 3.8.3 on the real telescope.
        own_tasks=[
            {"template_id": name, "device": "", "failure_action": 2, "parameters": {"wait_timeout": seconds}}
            for name, seconds in (("dustcap_park", 30), ("mount_park", 60), ("dome_park", 120))
        ],
    )

    assert [row.count for row in rows] == [20, 3]
    for name in ("darks.esq", "darks.json", "wait-for-darks.sh", "after-night.json"):
        kept = (GOLDEN / name).read_text(encoding="utf-8")
        assert files[f"{folder}/{name}"].rstrip("\n") == kept.rstrip("\n"), name
    assert files[f"{folder}/waiting"] == "20261224T230000_abc"


def test_two_jobs_of_one_target_save_into_folders_of_their_own() -> None:
    """Ekos would else count the first job's pictures for the second."""
    target = PlanTarget(
        target_id="M 57",
        name="M 57",
        ra_hours=18.9,
        dec_deg=33.0,
        exposures=[PlanExposure(filter_name="L", exposure_s=60.0, count=2)],
    )

    files = write_plan(
        [target, target],
        plans_path="/plans",
        send_id="20261225T000000_0123456789",
        profile="Default",
        pictures_path="/pictures",
        frame_size_px=(100, 100),
    )

    folders = [
        text.split("<PlaceholderFormat>/%t/%T/%F/")[1].split("/")[0]
        for path, text in files.items()
        if path.endswith(".esq")
    ]
    assert folders == ["20261225T000000_0123456789", "20261225T000000_0123456789-2"]


@pytest.mark.parametrize(
    ("minutes", "focused"),
    [((8, None), 0), ((-5, None), 0), ((60, None), 1), ((60, 30), 1), ((None, None), 0)],
    ids=["timed one is near", "timed one is due", "timed one is later", "both timed", "none timed"],
)
def test_the_job_ekos_runs_first_focuses(minutes: tuple[int | None, int | None], focused: int) -> None:
    """The autofocus goes to the job that runs first, also after a skip.

    Ekos takes a job with a time first when that time is within ten minutes.
    """
    now = datetime(2026, 12, 25, 1, 50, tzinfo=UTC)
    targets = [
        PlanTarget(
            target_id=name,
            name=name,
            ra_hours=1.0,
            dec_deg=10.0,
            exposures=[PlanExposure("L", 5.0, 2)],
            start_at=None if wait is None else now + timedelta(minutes=wait),
        )
        for name, wait in zip(("Algol", "M 42"), minutes, strict=True)
    ]

    files = write_plan(
        targets,
        plans_path="/plans",
        send_id="s",
        profile="p",
        pictures_path="/pictures",
        frame_size_px=(100, 100),
        now=now,
    )

    schedule = list(files.values())[-1]
    sequences = {PurePosixPath(path).name for path in list(files)[:-1]}
    for text in (schedule, keep_jobs(keep_jobs(schedule, sequences), sequences, focus=True, now=now)):
        # A job that a set start can break off has a copy, which never focuses.
        jobs = text.split("<Job>")[1:]
        assert len(jobs) == 2 + (minutes.count(None) == 1)
        assert ["Focus</Step>" in job for job in jobs] == [place == focused for place in range(len(jobs))]


def test_a_copy_lets_the_job_it_copies_and_the_set_start_go_first() -> None:
    """One after each pair, with the ordinary start; they can all come out."""
    later = datetime(2026, 12, 25, 3, 0, tzinfo=UTC)
    targets = [
        PlanTarget(
            target_id=name,
            name=name,
            ra_hours=1.0,
            dec_deg=10.0,
            exposures=[PlanExposure("L", 5.0, 2)],
            start_at=later if name == "Fixed" else None,
        )
        for name in ("Before", "Fixed", "After")
    ]
    schedule = list(
        write_plan(
            targets,
            plans_path="/plans",
            send_id="s",
            profile="p",
            pictures_path="/pictures",
            frame_size_px=(100, 100),
        ).values()
    )[-1]

    def names(text: str) -> list[str]:
        """Give the jobs' names in order.

        Returns
        -------
        names : `list` [`str`]
            The names.
        """
        return re.findall(r"<Name>(.*?)</Name>", text)

    assert names(schedule) == ["Before", "Fixed", "Before", "After", "After"]
    assert job_count(schedule) == 5
    assert names(without_copies(schedule)) == ["Before", "Fixed", "After"]


def _held_plan(folder: Path, not_before: datetime) -> dict[str, str]:
    """Write a plan of one target whose first picture has a time.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The files.
    """
    target = PlanTarget(
        target_id="M 42",
        name="M 42",
        ra_hours=5.6,
        dec_deg=-5.4,
        exposures=[PlanExposure("L", 5.0, 2), PlanExposure("R", 5.0, 2)],
        not_before=not_before,
    )
    return write_plan(
        [target],
        plans_path=str(folder),
        send_id="s",
        profile="p",
        pictures_path="/pictures",
        frame_size_px=(100, 100),
    )


def test_a_time_for_the_first_picture_adds_a_script_to_the_first_row(tmp_path: Path) -> None:
    """Only the first row runs it, before its first picture."""
    files = _held_plan(tmp_path, datetime(2026, 12, 25, 2, 0, tzinfo=UTC))

    sequence, script = (next(path for path in files if path.endswith(end)) for end in (".esq", ".sh"))
    rows = files[sequence].split("<Job>")[1:]
    assert [f"<PreJobScript>{script}</PreJobScript>" in row for row in rows] == [True, False]
    assert PurePosixPath(script).parent == PurePosixPath(sequence).parent
    assert not [path for path in _plan() if path.endswith(".sh")]


needs_telescope_shell = pytest.mark.skipif(
    sys.platform == "win32", reason="The script runs on the telescope computer, which is Linux."
)


def _run(files: dict[str, str], seconds_from_now: float) -> subprocess.Popen[bytes]:
    """Put the script of a plan on the disk and start it.

    Returns
    -------
    process : `subprocess.Popen`
        The running script.
    """
    path = Path(next(name for name in files if name.endswith(".sh")))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(files[str(path)], encoding="utf-8")
    shell = shutil.which("sh")
    assert shell is not None
    return subprocess.Popen([shell, str(path)])  # ruff: ignore[subprocess-without-shell-equals-true]


@needs_telescope_shell
def test_the_script_waits_until_the_time_and_no_longer(tmp_path: Path) -> None:
    """It ends with no error at the time, and at once when that has passed."""
    started = time.monotonic()
    assert _run(_held_plan(tmp_path, datetime.now(UTC) - timedelta(hours=1)), 0).wait(timeout=5) == 0
    assert time.monotonic() - started < 2

    script = _run(_held_plan(tmp_path, datetime.now(UTC) + timedelta(seconds=4)), 4)
    time.sleep(1.5)
    assert script.poll() is None
    assert waiting_path_of(tmp_path).exists()
    assert script.wait(timeout=10) == 0
    assert not waiting_path_of(tmp_path).exists()


def waiting_path_of(folder: Path) -> Path:
    """Give the file the script keeps while it waits.

    Returns
    -------
    path : `Path`
        The file.
    """
    return folder / "s" / "000-waiting"


@needs_telescope_shell
def test_the_script_ends_when_it_is_released(tmp_path: Path) -> None:
    """A stopped night leaves no script behind, and a later start waits."""
    files = _held_plan(tmp_path, datetime.now(UTC) + timedelta(hours=1))
    release = tmp_path / "s" / RELEASE_NAME

    script = _run(files, 3600)
    time.sleep(1.5)
    release.write_text("1", encoding="utf-8")
    assert script.wait(timeout=5) == 0

    again = _run(files, 3600)
    time.sleep(1.5)
    assert again.poll() is None
    release.write_text("2", encoding="utf-8")
    assert again.wait(timeout=5) == 0
