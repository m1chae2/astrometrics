"""Purpose: Tests for `TargetCatalog.delete`.

Description: A delete takes a target's record, stacks, pictures and star
results, and never a frame. Each test builds a small library on disk with
real frame files (included, set aside and calibration frames) and result
files, deletes the target and looks at what is left. Every test runs with the
stacks in a folder of their own; the one that matters most also runs with the
stacks beside the frames, as in a library with no stacks folder.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from astrometricslib._internal.testing import add_target
from astrometricslib.api.test.frame_library_support import STACK, Library, write_fits, write_frame
from astrometricslib.api.test.star_library_support import (
    GRATING_FILTER,
    IMAGING_FILTER,
    SETUP_ID,
    measured_star,
    save_stars,
)
from astrometricslib.foundation.errors import ConflictError, NotFoundError
from astrometricslib.foundation.storage import library_files
from astrometricslib.models.job_queries import JobSummary
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared import job_history


@pytest.fixture
def library(tmp_path: Path) -> Library:
    """Build the library with its stacks in a folder of their own.

    Returns
    -------
    library : `Library`
        The library.
    """
    return Library(tmp_path)


@pytest.mark.parametrize("separate_stacks", [True, False])
def test_every_frame_is_still_there_after_a_delete(tmp_path: Path, separate_stacks: bool) -> None:
    """The results go; included, set aside and calibration frames stay."""
    library = Library(tmp_path, separate_stacks)
    contents = {path: path.read_bytes() for path in library.frames}

    listed = library.astrometrics.targets.delete(library.target)
    assert not {item.name for item in listed.items} & {str(path) for path in library.frames}
    assert library.is_untouched()
    result = library.astrometrics.targets.delete(library.target, token=listed.token)

    assert (result.outcome, result.failed, result.items) == ("deleted", [], listed.items)
    assert {path: path.read_bytes() for path in library.frames} == contents
    assert [path for path in library.results if path.exists()] == []
    assert library.astrometrics.targets.get("M 57") is None
    assert (result.job.job_type, result.job.status) == ("target", "completed")

    library.astrometrics.targets.frames.reindex()
    back = library.astrometrics.targets.get("M 57")
    assert (len(back.frames), back.stacks) == (3, [])


@pytest.mark.parametrize("which", ["listed", "unlisted", "set aside", "calibration", "in a result folder"])
def test_a_frame_on_the_list_stops_the_whole_delete(library: Library, which: str) -> None:
    """A stack record that names a frame, or a frame among the results."""
    unlisted = write_frame(library.frames_folder / "lights" / "M 57" / "new.fits")
    if which == "in a result folder":
        write_frame(library.stack.parent / "groups" / "raw_001.fits")
    else:
        library.target.stacks[0].stacked_image = str(
            {
                "listed": library.lights[0],
                "unlisted": unlisted,
                "set aside": library.frames[3],
                "calibration": library.frames[4],
            }[which]
        )
        library.astrometrics.targets.update(library.target)

    with pytest.raises(ConflictError, match="is a frame"):
        library.astrometrics.targets.delete(library.target)

    assert library.is_untouched()
    assert unlisted.exists()


def test_the_list_names_each_kind_of_thing(library: Library) -> None:
    """The stack with no file is on the list too, by its recorded path."""
    items = library.astrometrics.targets.delete(library.target).items
    kinds: dict[str, list[str]] = {}
    for item in items:
        kinds.setdefault(item.kind, []).append(Path(item.name).name)
    assert kinds["target"] == ["M 57"]
    assert kinds["stack"] == [f"{STACK}.fits", "spec.fits"]
    assert kinds["picture"] == [f"{STACK}_preview.jpg", f"{STACK}_processed.fits"]
    assert len(kinds["stack file"]) == len(library.results) - 3


def test_a_token_is_only_good_for_its_own_list(library: Library) -> None:
    """A file that changed after the list was given stops the delete."""
    token = library.astrometrics.targets.delete(library.target).token
    library.results[-1].write_text("changed", encoding="utf-8")

    with pytest.raises(ConflictError, match="changed"):
        library.astrometrics.targets.delete(library.target, token=token)
    assert library.is_untouched()


def test_a_target_with_no_results_goes_at_once(library: Library) -> None:
    """There is nothing to list, so no token is asked for."""
    bare = library.astrometrics.targets.create("Jupiter")
    result = library.astrometrics.targets.delete(bare)
    assert (result.outcome, [item.name for item in result.items]) == ("deleted", ["Jupiter"])
    with pytest.raises(NotFoundError):
        library.astrometrics.targets.delete(bare)


def test_a_file_the_pipelines_did_not_make_stays(library: Library) -> None:
    """A file the user put beside the stack is not on the list."""
    own_file = library.stack.parent / "my notes.txt"
    own_file.write_text("mine", encoding="utf-8")
    library.delete()
    assert own_file.exists()


def test_the_files_of_a_renamed_target_stay(library: Library) -> None:
    """Another target may still keep its stack in this target's folder."""
    other_stack = write_fits(library.stack.parent / "Old_M_57_R_Stacked.fits", STACKCNT=3)
    other_picture = write_fits(library.stack.parent / "Old_M_57_R_Stacked_processed.fits")
    add_target(library.astrometrics, library.make_target("Ring", other_stack))

    library.delete()

    assert other_stack.exists() and other_picture.exists()
    assert not library.stack.exists()


def test_an_unfinished_delete_is_finished_by_the_same_call(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file that cannot go keeps the target, so nothing is lost sight of."""
    really_delete = library_files.delete_file

    def delete_file(path: str) -> None:
        """Refuse to delete the stack.

        Raises
        ------
        PermissionError
            For the stack.
        """
        if str(path) == str(library.stack):
            raise PermissionError("in use")
        really_delete(path)

    monkeypatch.setattr(library_files, "delete_file", delete_file)
    result = library.delete()
    assert [failure.path for failure in result.failed] == [str(library.stack)]
    assert library.astrometrics.targets.get("M 57") is not None

    monkeypatch.setattr(library_files, "delete_file", really_delete)
    assert library.delete().failed == []
    assert library.astrometrics.targets.get("M 57") is None


def test_a_running_job_of_the_target_stops_the_delete(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stack that ends after the delete would bring the target back."""
    running = JobSummary(id="job-1", job_type="stacking", target_id="M 57", status="running", is_active=True)
    monkeypatch.setattr(job_history, "query_jobs", lambda _config, **_filters: [running])
    with pytest.raises(ConflictError, match="stacking job"):
        library.astrometrics.targets.delete(library.target)
    assert library.is_untouched()


def test_a_star_of_two_targets_stays_with_the_other_one(
    library: Library, make_light_curve: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """Its own stars go; a shared star loses only what M 57 gave it."""
    astrometrics = library.astrometrics
    add_target(astrometrics, Target(id="M 56"))
    curve = {"configuration_id": SETUP_ID, "filter_name": IMAGING_FILTER, "target_id": "M 57"}
    paths = [str(path) for path in library.lights]
    own = measured_star(make_light_curve, "Own", 10.0, 10.0, target_ids=["M 57"], points=0, spectra=[])
    shared = measured_star(make_light_curve, "Shared", 11.0, 10.0, target_ids=["M 57", "M 56"], points=0)
    own.light_curve = make_light_curve(paths, **curve)
    own.spectra = [
        make_spectrum(
            target_id="M 57", configuration_id=SETUP_ID, filter_name=GRATING_FILTER, spectral_type="G2"
        )
    ]
    shared.light_curve = make_light_curve(paths[:2], **curve)
    save_stars(astrometrics.stars, [own, shared])
    spectra = list((library.stacks_folder / "lights" / "M 57" / "spectra").iterdir())
    assert len(spectra) == 1

    listed = astrometrics.targets.delete(library.target)
    counted = [item.kind for item in listed.items if item.kind in ("star", "light curve", "spectrum")]
    assert counted == ["star", "light curve", "light curve", "spectrum"]
    astrometrics.targets.delete(library.target, token=listed.token)

    assert not spectra[0].exists()
    assert astrometrics.stars.get("Own") is None
    left = astrometrics.stars.get("Shared")
    assert (left.target_ids, left.light_curve, left.photometry) == (["M 56"], None, None)
    assert [star.id for star in astrometrics.stars.query(target=astrometrics.targets.get("M 56"))] == [
        "Shared"
    ]
    assert astrometrics.stars.query(has_photometry=True, limit=0).total == 0
