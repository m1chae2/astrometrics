"""Purpose: Tests for the calls that change which frames a target uses.

Description: `TargetFrames.add`, `reindex`, `exclude`, `restore` and `delete`,
over a small library on disk (see `frame_library_support`). A choice made by
hand must last: an excluded frame stays out, and a restored one stays in, when
the stacker's check for clouds and trails runs again. A frame file goes only
with `delete` and its token.
"""

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from astrometricslib import Astrometrics
from astrometricslib._internal.drivers.quality_store import QualityStore
from astrometricslib._internal.testing import read_saved_target
from astrometricslib.api.test.frame_library_support import Library, write_frame
from astrometricslib.foundation.errors import ConflictError, InvalidArgumentError, NotFoundError
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.pipelines.stacking import frame_measurement_run
from astrometricslib.pipelines.stacking.pre_processing import frame_set_aside


@pytest.fixture
def library(tmp_path: Path) -> Library:
    """Build the library.

    Returns
    -------
    library : `Library`
        M 57 with three light frames and one that was set aside.
    """
    return Library(tmp_path)


def names(frames: Any) -> list[str]:
    """Give the file names of some frames.

    Returns
    -------
    names : `list` [`str`]
        The names, in the order given.
    """
    return [Path(frame.path).name for frame in frames]


def judge(target: Target, monkeypatch: pytest.MonkeyPatch, failing: str) -> frame_set_aside.SetAsideReport:
    """Run the stacker's set-aside check with made-up measurements.

    Parameters
    ----------
    target : `Target`
        The target, whose bad frames are moved.
    monkeypatch : `pytest.MonkeyPatch`
        Lowers the number of frames a check needs.
    failing : `str`
        The name of the one frame with trailed stars.

    Returns
    -------
    report : `SetAsideReport`
        What the check did.
    """
    decision = frame_set_aside.SetAsideDecision("", "trailed", "Stars trailed", 9, 10.0, 1.9, 5000.0)

    def verdict(measurements: list[dict[str, Any]], _width: float | None) -> tuple[list, list, list]:
        """Fail the one frame.

        Returns
        -------
        decisions, flagged, notes : `list`, `list`, `list`
            The answer of `judge_batch_in_full`.
        """
        bad = [entry["path"] for entry in measurements if Path(entry["path"]).name == failing]
        return [frame_set_aside.replace(decision, path=path) for path in bad], [], []

    monkeypatch.setattr(frame_set_aside, "MINIMUM_FRAMES_TO_JUDGE", MagicMock(value=1))
    monkeypatch.setattr(frame_set_aside, "resolve", lambda parameter: MagicMock(value=1))
    monkeypatch.setattr(frame_set_aside, "judge_batch_in_full", verdict)
    return frame_set_aside.set_aside_bad_frames(target, list(target.frames), measure=lambda _path: {})[1]


def test_an_excluded_frame_keeps_its_reason_and_stays_out(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file moves beside the others, and a new check leaves it there."""
    frames = library.astrometrics.targets.frames
    excluded = frames.exclude(frames.query(library.target)[:1], "a satellite trail")

    assert names(excluded) == ["light_0.fits"]
    assert (excluded[0].status, excluded[0].exclusion.kind) == ("excluded", "by_hand")
    assert not library.lights[0].exists() and Path(excluded[0].path).exists()

    judge(library.target, monkeypatch, failing="none")
    frames.reindex(library.target)
    again = Astrometrics(library.astrometrics.config)
    target = again.targets.get("M 57")
    assert names(again.targets.frames.query(target)) == ["light_1.fits", "light_2.fits"]
    listed = {
        Path(frame.path).name: frame.exclusion
        for frame in again.targets.frames.query(target, status="excluded")
    }
    assert (listed["light_0.fits"].kind, listed["light_0.fits"].reason) == ("by_hand", "a satellite trail")
    assert listed["light_0.fits"].original_path == str(library.lights[0])


def test_a_restored_frame_stays_in_though_it_fails_the_check(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stacker moves a bad frame once; after a restore it keeps it."""
    frames = library.astrometrics.targets.frames
    assert [Path(moved.path).name for moved in judge(library.target, monkeypatch, "light_1.fits").moved] == [
        "light_1.fits"
    ]
    library.astrometrics.targets.update(library.target)
    trailed = [frame for frame in frames.query(library.target, status="excluded") if "light_1" in frame.path]

    restored = frames.restore(trailed)

    assert [frame.path for frame in restored] == [str(library.lights[1])]
    # The choice is in the stored record, so another program knows it too.
    stored = read_saved_target(library.astrometrics, "M 57")
    assert {Path(frame.path).name: frame._kept_by_hand for frame in stored.frames} == {
        "light_0.fits": False,
        "light_1.fits": True,
        "light_2.fits": False,
    }
    frames.reindex(library.target)
    report = judge(library.target, monkeypatch, "light_1.fits")
    assert report.moved == []
    assert ["Put back by hand" in kept.reason for kept in report.flagged] == [True]
    assert library.lights[1].exists()

    # Excluding it takes the mark away again.
    again = frames.exclude(restored, "still bad")
    assert again[0]._kept_by_hand is False


def test_only_the_chosen_frame_goes_back(library: Library) -> None:
    """The other excluded frame stays, with its record."""
    frames = library.astrometrics.targets.frames
    excluded = frames.exclude(frames.query(library.target)[:2], "haze")
    assert names(frames.restore(excluded[:1])) == ["light_0.fits"]
    left = frames.query(library.target, status="excluded")
    assert sorted(names(left)) == ["cloudy.fits", "light_1.fits"]


def test_exclude_and_restore_refuse_frames_they_cannot_place(library: Library) -> None:
    """An unknown frame, an empty reason or a path moves nothing."""
    frames = library.astrometrics.targets.frames
    used = frames.query(library.target)
    with pytest.raises(InvalidArgumentError, match="reason"):
        frames.exclude(used, "  ")
    with pytest.raises(InvalidArgumentError, match="themselves"):
        frames.exclude([str(library.lights[0])], "bad")  # type: ignore[list-item]
    with pytest.raises(NotFoundError):
        frames.exclude([*used, FrameRecord(path="/other.fits", target_id="M 57")], "bad")
    with pytest.raises(NotFoundError):
        frames.exclude([FrameRecord(path="/other.fits")], "bad")
    with pytest.raises(NotFoundError):
        frames.restore(used[:1])
    assert all(path.exists() for path in library.frames)


def test_a_frame_with_no_record_of_its_place_cannot_be_put_back(library: Library) -> None:
    """The frame put into the folder by hand stays where it is."""
    frames = library.astrometrics.targets.frames
    lost = frames.query(library.target, status="excluded")
    assert (names(lost), lost[0].exclusion.original_path) == (["cloudy.fits"], None)
    assert len(frames.restore(lost)) == 0
    assert Path(lost[0].path).exists()


def test_frames_go_only_with_the_token_of_their_list(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first call lists; the second deletes those files and no other."""
    frames = library.astrometrics.targets.frames
    chosen = [frames.query(library.target)[0], *frames.query(library.target, status="excluded")]
    forget = MagicMock()
    monkeypatch.setattr(QualityStore, "delete_frame_measurements", forget)

    listed = frames.delete(chosen)
    assert (listed.outcome, [item.kind for item in listed.items]) == ("needs_token", ["frame", "frame"])
    assert all(path.exists() for path in library.frames)
    with pytest.raises(ConflictError):
        frames.delete(chosen[:1], token=listed.token)

    result = frames.delete(chosen, token=listed.token)
    assert (result.outcome, result.failed, result.job.job_type) == ("deleted", [], "frames")
    assert [path.exists() for path in library.frames] == [False, True, True, False, True]
    assert names(library.astrometrics.targets.get("M 57").frames) == ["light_1.fits", "light_2.fits"]
    assert all(path.exists() for path in library.results)
    # Their stored measurements go too, so no number describes a missing file.
    assert forget.call_args.args[0][0] == "M 57/scope/cam/light_0.fits"


def test_a_file_that_is_not_a_frame_of_the_target_is_never_deleted(library: Library) -> None:
    """A record that names another file, such as a dark, is refused."""
    frames = library.astrometrics.targets.frames
    for path in (library.frames[4], library.stack):
        with pytest.raises(InvalidArgumentError, match="not a frame of"):
            frames.delete([FrameRecord(path=str(path), target_id="M 57")])
        assert path.exists()


def test_reindex_says_which_frames_came_changed_and_went(library: Library) -> None:
    """One target: a new file, a changed one and a missing one."""
    frames = library.astrometrics.targets.frames
    frames.reindex(library.target)
    new = write_frame(library.lights[0].with_name("light_9.fits"))
    library.lights[0].unlink()
    write_frame(library.lights[1].with_name("tmp.fits")).replace(library.lights[1])

    report = frames.reindex(library.target, prune_missing=True)

    assert report.added == [str(new)]
    assert report.updated == [str(library.lights[1])]
    assert report.removed == [str(library.lights[0])]
    assert (report.job.job_type, report.job.target_id) == ("reindex", "M 57")


def test_a_full_reindex_makes_a_target_for_each_new_folder(library: Library) -> None:
    """The new target's frames are among the ones added."""
    new = write_frame(library.frames_folder / "lights" / "M 56" / "scope" / "cam" / "a.fits")
    report = library.astrometrics.targets.frames.reindex()
    assert report.added == [str(new)]
    assert names(library.astrometrics.targets.get("M 56").frames) == ["a.fits"]


def test_add_measures_the_new_frames_and_keeps_them_when_it_cannot(
    library: Library, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Only the frames that were added are measured."""
    measure = MagicMock()
    monkeypatch.setattr(frame_measurement_run, "record_target_frame_measurements", measure)
    frames = library.astrometrics.targets.frames

    added = frames.add(library.target, [write_frame(tmp_path / "in" / "new.fits")])

    assert names(added) == ["new.fits"]
    assert names(measure.call_args.kwargs["frames"]) == ["new.fits"]

    measure.side_effect = RuntimeError("the star finder broke")
    kept = frames.add(library.target, [write_frame(tmp_path / "in" / "second.fits")])
    assert names(kept) == ["second.fits"]
    assert "second.fits" in names(library.astrometrics.targets.get("M 57").frames)


def test_a_manifest_entry_made_by_hand_reads_back(library: Library) -> None:
    """The stacker's own list of set-aside frames takes the entry too."""
    frames = library.astrometrics.targets.frames
    excluded = frames.exclude(frames.query(library.target)[:1], "clouds")
    manifest = Path(excluded[0].path).with_name(frame_set_aside.MANIFEST_FILE_NAME)
    assert json.loads(manifest.read_text(encoding="utf-8"))[0]["kind"] == "by_hand"
    listed = frame_set_aside.list_set_aside_frames(str(library.frames_folder), "M 57")
    assert [(frame.kind, frame.star_count) for frame in listed] == [("by_hand", None)]
