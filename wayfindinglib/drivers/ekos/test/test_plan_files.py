"""Purpose: Test the plan files that hand a night to Ekos.

Description: The files that `write_plan` makes are compared, byte for byte,
with the files under ``golden/``. Their layout follows the plans that KStars
3.8.6 ran on the simulator.
"""

from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from wayfindinglib.drivers.ekos.dark_files import DarkRow, merge_darks, write_darks
from wayfindinglib.drivers.ekos.plan_files import (
    PlanExposure,
    PlanTarget,
    keep_jobs,
    send_of,
    target_id_of,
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
