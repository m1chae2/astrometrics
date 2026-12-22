"""Purpose: Unit tests for naming a stack's stars as an analysis-type job.

Description: The Astrometry button on a stack starts
`AnalysisOrchestrator.identify_stack`. The job has the analysis type, so the
Analyze Target button shows it as running; it calls the library's
``processing.astrometry.run`` (the job is the library's current job, so the
run reports its progress to it), a cancel stops it through the run's
abandonment, and the labels are read with `get_stack_identification` from the
stack entry's ``field_stars``. It must not be taken for an
analysis result. The library call is a stand-in; the labels, the target and
the FITS headers are real.
"""

import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from astropy.io import fits

from astrometricslib import FilterType, Target
from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.jobs import JobStore, get_current_job, raise_if_abandoned
from astrometricslib.utilities.stack_labels import (
    LABELS_FILE_VERSION,
    FieldObject,
    labels_path_for,
    stack_stamp,
)
from backend.services.analysis.analysis_orchestrator import AnalysisOrchestrator
from backend.services.processing.job_service import JobService

STAR_NAMES = [("Vega", "HD 172167"), ("Deneb", "HD 197345")]
"""A few labels: the name drawn and the id of the star's library record."""


FIELD_OBJECT = {
    "name": "NGC 7331",
    "simbad_id": "NGC  7331",
    "kind": "galaxy",
    "x": 50.0,
    "y": 40.0,
    "major_axis_px": 30.0,
    "minor_axis_px": 12.0,
    "angle_deg": 25.0,
    "ra_deg": 339.27,
    "dec_deg": 34.41,
    "major_axis_arcmin": 10.5,
    "minor_axis_arcmin": 3.7,
    "shape_assumed": False,
    "members": [],
}
"""One object of the labels file, in 1-based pixels of the stack."""


def _write_stack(
    tmp_path: Path,
    stars: list[tuple[str, str]] | None = None,
    objects: list[dict[str, Any]] | None = None,
    **processed: Any,
) -> str:
    """Write a stack, its labels file and optionally its processed picture.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test folder.
    stars : `list` [`tuple` [`str`, `str`]], optional
        The labels: name and star id. Each sits at pixel (``10 + 10 * i``,
        ``20``). Left out, no labels file is written.
    objects : `list` [`dict`], optional
        The labels file's ``objects``; left out, the file has none (as one
        written before objects were kept).
    **processed : `Any`
        Header cards of the ``_processed.fits`` picture to write beside the
        stack (such as ``CROPX0``); no picture is written without any.

    Returns
    -------
    stack_path : `str`
        The stack's path (a 100 by 80 image).
    """
    import json

    import numpy as np

    stack = tmp_path / "M99_Stacked.fits"
    fits.PrimaryHDU(np.zeros((80, 100), dtype="float32")).writeto(stack)
    if processed:
        picture = fits.PrimaryHDU(np.zeros((60, 70), dtype="float32"))
        for key, value in processed.items():
            picture.header[key] = value
        picture.writeto(tmp_path / "M99_Stacked_processed.fits")
    if stars is not None:
        record = {
            "version": LABELS_FILE_VERSION,
            "stack_stamp": stack_stamp(str(stack)),
            "stars": [
                # Nine a row, ten pixels apart: every star lies inside the
                # 100 by 80 stack.
                {
                    "name": name,
                    "x": 10.0 + 10.0 * (index % 9),
                    "y": 20.0 + (index // 9) % 6,
                    "star_id": star_id,
                }
                for index, (name, star_id) in enumerate(stars)
            ],
        }
        if objects is not None:
            record["objects"] = objects
        with open(labels_path_for(str(stack)), "w", encoding="utf-8") as handle:
            json.dump(record, handle)
    return str(stack)


def _target(stack_path: str) -> Target:
    """Build a real target whose main stack is the given file.

    Parameters
    ----------
    stack_path : `str`
        The stack.

    Returns
    -------
    target : `Target`
        Target ``M 99`` with one stack configuration.
    """
    return Target.model_validate({
        "id": "M 99",
        "stacks": [{"configurationKey": "Cam@100mm", "stackedImage": stack_path}],
    })


def _record(star_id: str, name: str = "", aliases: list[str] | None = None, gaia: int | None = None) -> Any:
    """Make a stand-in star record with the fields the backend reads.

    Returns
    -------
    record : `SimpleNamespace`
        ``id``, ``name`` and a ``catalog`` with ``aliases`` and
        ``gaia_source_id``.
    """
    catalog = SimpleNamespace(aliases=aliases or [], gaia_source_id=gaia)
    return SimpleNamespace(id=star_id, name=name, catalog=catalog)


def _orchestrator(
    tmp_path: Path,
    run: Any = None,
    frames: int = 30,
    target: Target | None = None,
    records: Any = (),
    spectra_records: Any = (),
) -> AnalysisOrchestrator:
    """Build an orchestrator with a real job table and a stand-in library.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test folder.
    run : `Callable`, optional
        Stands in for ``processing.astrometry.run``.
    frames : `int`, optional
        The ``STACKCNT`` the stand-in header gives a stack.
    target : `Target`, optional
        The target the target service gives.
    records : `Iterable`, optional
        The stars with photometry ``stars.query`` lists (``stars.get`` gives
        each whole).
    spectra_records : `Iterable`, optional
        The stars with a spectrum ``stars.query`` lists when asked with
        ``has_spectra``.

    Returns
    -------
    orchestrator : `AnalysisOrchestrator`
        The orchestrator. ``orchestrator.astrometrics.stars.query`` is a mock
        and its ``get_data_version`` gives a fixed version.
    """
    config = MagicMock()
    config.get_logs_path.return_value = tmp_path
    stellar = MagicMock()
    stellar._checked_image_path.side_effect = lambda path: path
    target_service = MagicMock()
    target_service.get_targets.return_value = target

    def get_header(path: str) -> Any:
        """Read a real header, with ``STACKCNT`` added for a stack.

        Returns
        -------
        header : `fits.Header`
            The header.
        """
        header = fits.getheader(path)
        header["STACKCNT"] = frames
        return header

    astrometrics = SimpleNamespace(
        observatories=SimpleNamespace(configurations=SimpleNamespace(get_default=lambda: None)),
        processing=SimpleNamespace(astrometry=SimpleNamespace(run=run or MagicMock())),
        targets=SimpleNamespace(frames=SimpleNamespace(get_header=get_header)),
        stars=SimpleNamespace(
            query=MagicMock(
                side_effect=lambda **asked: [
                    SimpleNamespace(id=record.id)
                    for record in (spectra_records if asked.get("has_spectra") else records)
                ]
            ),
            get=MagicMock(side_effect={record.id: record for record in (*records, *spectra_records)}.get),
            get_data_version=MagicMock(return_value="v1"),
        ),
    )
    return AnalysisOrchestrator(
        config_service=config,
        stellar_service=stellar,
        target_service=target_service,
        job_service=JobService(JobStore(str(tmp_path / "jobs.db"))),
        astrometrics=astrometrics,
    )


def _outcome(notes: list[str] | None = None) -> SimpleNamespace:
    """Build a stand-in run result like the library's.

    Parameters
    ----------
    notes : `list` [`str`], optional
        The run's notes.

    Returns
    -------
    outcome : `SimpleNamespace`
        A run that did its work.
    """
    return SimpleNamespace(outcome="ran", reason="", stack=None, notes=notes or [])


def _wait_until(condition: Any, seconds: float = 5.0) -> None:
    """Wait for a condition, failing the test after a few seconds.

    Parameters
    ----------
    condition : `Callable`
        Returns True when done.
    seconds : `float`, optional
        How long to wait.
    """
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def test_the_job_is_an_analysis_job_with_progress_and_a_result(tmp_path: Path) -> None:
    """The job is an analysis job with progress, then the labels follow."""
    release = threading.Event()
    stack = _write_stack(tmp_path, STAR_NAMES)
    calls: list[tuple[Any, ...]] = []

    def run(target: Target, stack: str | None = None, force: bool = False) -> SimpleNamespace:
        """Report half way to the current job, wait, then finish.

        Returns
        -------
        outcome : `SimpleNamespace`
            The run result.
        """
        calls.append((target.id, stack, force))
        get_current_job().mark("running", 50, message="Downloading Gaia sky tiles")
        release.wait(5)
        return _outcome()

    orchestrator = _orchestrator(tmp_path, run, target=_target(stack), records=[_record("HD 172167", "Vega")])
    started = orchestrator.identify_stack("M 99", stack)
    assert started["status"] == "started"
    job_id = started["jobId"]

    _wait_until(lambda: orchestrator.get_stack_identification("M 99", stack)["progress"])
    running = orchestrator.get_stack_identification("M 99", stack)
    assert running["running"] and running["progress"] == pytest.approx(0.5)
    assert orchestrator._job_service.get_job(job_id).job_type == "analysis"
    again = orchestrator.identify_stack("M 99", stack)
    assert again == {"status": "already_running", "jobId": job_id}

    release.set()
    _wait_until(lambda: orchestrator._job_service.get_job(job_id).status == "completed")
    assert calls == [("M 99", stack, False)]
    # The library run saves the target itself.
    orchestrator._target_service.save_target.assert_not_called()
    answer = orchestrator.get_stack_identification("M 99", stack)
    assert not answer["running"]
    identification = answer["identification"]
    first = identification["stars"][0]
    assert (first["name"], first["matchKind"], first["isCatalogIdentified"]) == ("Vega", "matched", True)
    # The overlay finds the star's library record by this id.
    assert first["libraryId"] == "HD 172167"
    # On an uncropped picture the 1-based pixels reach the overlay as they are.
    assert (first["x"], first["y"]) == (10.0, 20.0)
    assert (first["referenceWidth"], first["referenceHeight"]) == (100, 80)
    assert (identification["namedCount"], identification["photometryCount"]) == (2, 1)
    assert [star["hasPhotometry"] for star in identification["stars"]] == [True, False]
    assert identification["noPlateSolution"] is False
    # It is not taken for the target's analysis result.
    assert orchestrator.get_analysis_results("M 99") is None


def test_force_reaches_the_library_run(tmp_path: Path) -> None:
    """``force=True`` is passed to ``processing.astrometry.run``."""
    stack = _write_stack(tmp_path, STAR_NAMES)
    run = MagicMock(return_value=_outcome())
    orchestrator = _orchestrator(tmp_path, run, target=_target(stack))

    job_id = orchestrator.identify_stack("M 99", stack, force=True)["jobId"]

    _wait_until(lambda: orchestrator._job_service.get_job(job_id).status == "completed")
    assert run.call_args.kwargs == {"stack": stack, "force": True}


def test_force_reaches_the_analysis_astrometry_stage(tmp_path: Path) -> None:
    """``analysis:analyze_image`` passes ``force`` to the astrometry stage."""
    stack = _write_stack(tmp_path, STAR_NAMES)
    run = MagicMock(return_value=_outcome())
    orchestrator = _orchestrator(tmp_path, run, target=_target(stack))

    orchestrator._run_chosen_stages("job-1", "M 99", [stack], None, ["astrometry"], None, True)

    assert run.call_args.kwargs["force"] is True


def test_labels_move_by_the_processed_pictures_crop_cards_at_serve_time(tmp_path: Path) -> None:
    """A label sits at its stack pixel minus the picture's crop corner."""
    stack = _write_stack(tmp_path, STAR_NAMES, CROPX0=6, CROPY0=4, CROPW=70, CROPH=60)
    orchestrator = _orchestrator(tmp_path, target=_target(stack))

    star = orchestrator.get_stack_identification("M 99", stack)["identification"]["stars"][0]

    assert (star["x"], star["y"]) == (10.0 - 6.0, 20.0 - 4.0)
    assert (star["referenceWidth"], star["referenceHeight"]) == (70, 60)

    # A later re-crop of the picture moves the labels at the next read.
    with fits.open(tmp_path / "M99_Stacked_processed.fits", mode="update") as picture:
        picture[0].header["CROPX0"] = 2
    star = orchestrator.get_stack_identification("M 99", stack)["identification"]["stars"][0]
    assert star["x"] == pytest.approx(10.0 - 2)


def test_field_objects_move_by_the_crop_corner_and_keep_their_axes(tmp_path: Path) -> None:
    """An object moves by the crop corner; its axes and angle stay."""
    stack = _write_stack(tmp_path, STAR_NAMES, objects=[FIELD_OBJECT], CROPX0=6, CROPY0=4, CROPW=70, CROPH=60)
    orchestrator = _orchestrator(tmp_path, target=_target(stack))

    (seen,) = orchestrator.get_stack_identification("M 99", stack)["identification"]["objects"]

    assert (seen["x"], seen["y"]) == (44.0, 36.0)
    assert (seen["majorAxisPx"], seen["minorAxisPx"], seen["angleDeg"]) == (30.0, 12.0, 25.0)
    assert (seen["referenceWidth"], seen["referenceHeight"]) == (70, 60)
    assert (seen["name"], seen["simbadId"], seen["kind"]) == ("NGC 7331", "NGC  7331", "galaxy")
    assert (seen["raDeg"], seen["decDeg"]) == (339.27, 34.41)
    assert (seen["majorAxisArcmin"], seen["minorAxisArcmin"]) == (10.5, 3.7)
    assert seen["shapeAssumed"] is False
    assert seen["members"] == []


def test_the_target_is_drawn_with_its_true_shape_on_images_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An image gets the target's outline; a spectrum keeps its own list."""
    stack = _write_stack(tmp_path, STAR_NAMES)
    target = _target(stack)
    outline = FieldObject.model_validate({**FIELD_OBJECT, "category": "nebula", "name": "M 99"})
    shape = MagicMock()
    shape.draw_on.side_effect = lambda seen, wcs: [*seen, outline]
    monkeypatch.setattr(Target, "_shape", shape)
    orchestrator = _orchestrator(tmp_path, target=target)

    (drawn,) = orchestrator.get_stack_identification("M 99", stack)["identification"]["objects"]
    assert (drawn["name"], drawn["kind"], drawn["majorAxisPx"]) == ("M 99", "nebula", 30.0)

    target.stacks[0].filter = FilterType.SPEC
    assert orchestrator.get_stack_identification("M 99", stack)["identification"]["objects"] == []


def test_a_star_the_crop_cut_off_gets_no_label(tmp_path: Path) -> None:
    """A star outside the cropped picture is left out; on the stack it stays.

    Vega sits at stack pixel (10, 20); a crop corner at (12, 4) cuts it off.
    """
    stack = _write_stack(tmp_path, STAR_NAMES, CROPX0=12, CROPY0=4, CROPW=70, CROPH=60)
    orchestrator = _orchestrator(tmp_path, target=_target(stack))

    on_picture = orchestrator.get_stack_identification("M 99", stack)["identification"]
    on_stack = orchestrator.get_stack_identification("M 99", stack, on_stack=True)["identification"]

    assert "HD 172167" not in [star["id"] for star in on_picture["stars"]]
    assert "HD 172167" in [star["id"] for star in on_stack["stars"]]
    assert on_picture["namedCount"] == on_stack["namedCount"] - 1


def test_labels_on_the_stack_keep_the_stacks_own_pixels(tmp_path: Path) -> None:
    """With ``on_stack`` a cropped picture's corner and size are not used.

    Image Processing draws the stack file itself, not its cropped picture, so
    a star and an object keep their stack pixels and the stack's size.
    """
    stack = _write_stack(tmp_path, STAR_NAMES, objects=[FIELD_OBJECT], CROPX0=6, CROPY0=4, CROPW=70, CROPH=60)
    orchestrator = _orchestrator(tmp_path, target=_target(stack))

    identification = orchestrator.get_stack_identification("M 99", stack, on_stack=True)["identification"]
    star = identification["stars"][0]
    (seen,) = identification["objects"]

    assert (star["x"], star["y"]) == (10.0, 20.0)
    assert (star["referenceWidth"], star["referenceHeight"]) == (100, 80)
    assert (seen["x"], seen["y"]) == (50.0, 40.0)
    assert (seen["referenceWidth"], seen["referenceHeight"]) == (100, 80)


def test_a_stack_made_before_objects_were_kept_has_an_empty_object_list(tmp_path: Path) -> None:
    """No ``objects`` in the labels file gives ``objects: []``."""
    stack = _write_stack(tmp_path, STAR_NAMES)
    orchestrator = _orchestrator(tmp_path, target=_target(stack))
    assert orchestrator.get_stack_identification("M 99", stack)["identification"]["objects"] == []


def test_a_picture_with_no_crop_cards_has_no_offset(tmp_path: Path) -> None:
    """With no crop cards the offset is 0 and the size is the stack's."""
    stack = _write_stack(tmp_path, STAR_NAMES, OBJECT="M 99")
    orchestrator = _orchestrator(tmp_path, target=_target(stack))

    star = orchestrator.get_stack_identification("M 99", stack)["identification"]["stars"][0]

    assert (star["x"], star["y"]) == (10.0, 20.0)
    assert (star["referenceWidth"], star["referenceHeight"]) == (100, 80)


def test_every_photometry_star_is_marked_past_five_hundred(tmp_path: Path) -> None:
    """The set has no limit, so more than 500 stars are all marked."""
    names = [(f"Star {index}", f"HD {index}") for index in range(650)]
    stack = _write_stack(tmp_path, names)
    records = [_record(star_id, name) for name, star_id in names]
    orchestrator = _orchestrator(tmp_path, target=_target(stack), records=records)

    identification = orchestrator.get_stack_identification("M 99", stack)["identification"]

    assert (identification["namedCount"], identification["photometryCount"]) == (650, 650)
    asked = [call.kwargs for call in orchestrator.astrometrics.stars.query.call_args_list]
    assert all("limit" not in kwargs for kwargs in asked)
    assert any(kwargs.get("has_photometry") is True for kwargs in asked)


def test_a_star_with_a_spectrum_is_marked_and_counted(tmp_path: Path) -> None:
    """A star with a spectrum is marked apart from one with photometry."""
    stack = _write_stack(tmp_path, STAR_NAMES)
    (first_name, first_id), (second_name, second_id) = STAR_NAMES[:2]
    orchestrator = _orchestrator(
        tmp_path,
        target=_target(stack),
        records=[_record(first_id, first_name)],
        spectra_records=[_record(second_id, second_name)],
    )

    identification = orchestrator.get_stack_identification("M 99", stack)["identification"]
    by_id = {star["id"]: star for star in identification["stars"]}

    assert (by_id[first_id]["hasPhotometry"], by_id[first_id]["hasSpectroscopy"]) == (True, False)
    assert (by_id[second_id]["hasPhotometry"], by_id[second_id]["hasSpectroscopy"]) == (False, True)
    assert (identification["photometryCount"], identification["spectroscopyCount"]) == (1, 1)


def test_a_label_is_marked_by_alias_or_gaia_number_and_takes_the_records_name(tmp_path: Path) -> None:
    """An id, alias or Gaia number matches; the record's name shows."""
    stack = _write_stack(tmp_path, [("A", "HD 1"), ("B", "Gaia DR3 777"), ("C", "HD 3"), ("D", "HD 4")])
    records = [
        _record("HD 1", "Alpha"),
        _record("* b Cyg", "Beta", gaia=777),
        _record("* c Cyg", "Gamma", aliases=["HD 3"]),
    ]
    orchestrator = _orchestrator(tmp_path, target=_target(stack), records=records)

    identification = orchestrator.get_stack_identification("M 99", stack)["identification"]

    assert [(star["name"], star["hasPhotometry"]) for star in identification["stars"]] == [
        ("Alpha", True),
        ("Beta", True),
        ("Gamma", True),
        ("D", False),
    ]
    assert identification["photometryCount"] == 3


def test_the_photometry_set_is_not_rebuilt_while_a_job_runs(tmp_path: Path) -> None:
    """A changed catalog version rebuilds the set, except while a job runs."""
    release = threading.Event()
    stack = _write_stack(tmp_path, STAR_NAMES)

    def run(target: Target, stack: str | None = None, force: bool = False) -> SimpleNamespace:
        """Wait for the test, then finish.

        Returns
        -------
        outcome : `SimpleNamespace`
            The run result.
        """
        get_current_job().mark("running", 10)
        release.wait(5)
        return _outcome()

    orchestrator = _orchestrator(tmp_path, run, target=_target(stack), records=[_record("HD 172167")])
    query = orchestrator.astrometrics.stars.query
    orchestrator.get_stack_identification("M 99", stack)
    orchestrator.get_stack_identification("M 99", stack)
    assert query.call_count == 2  # the same catalog version: read once (photometry and spectra)

    orchestrator.astrometrics.stars.get_data_version.return_value = "v2"
    job_id = orchestrator.identify_stack("M 99", stack)["jobId"]
    _wait_until(lambda: orchestrator.get_stack_identification("M 99", stack)["progress"])
    orchestrator.get_stack_identification("M 99", stack)
    assert query.call_count == 2  # a job runs: the kept sets are used

    release.set()
    _wait_until(lambda: orchestrator._job_service.get_job(job_id).status == "completed")
    orchestrator.get_stack_identification("M 99", stack)
    assert query.call_count == 4  # the job is over: the new version rebuilds both


def test_a_stack_with_no_plate_solution_says_so(tmp_path: Path) -> None:
    """A stack with no labels and no solution reports ``noPlateSolution``."""
    stack = _write_stack(tmp_path)
    orchestrator = _orchestrator(tmp_path, target=_target(stack))

    identification = orchestrator.get_stack_identification("M 99", stack)["identification"]

    assert identification["noPlateSolution"] is True
    assert identification["stars"] == []


def test_the_last_runs_no_plate_solution_reason_is_reported(tmp_path: Path) -> None:
    """A run whose note says ``no plate solution`` sets the flag."""
    stack = _write_stack(tmp_path)
    notes = ["The stars were not named: no plate solution"]
    orchestrator = _orchestrator(tmp_path, MagicMock(return_value=_outcome(notes)), target=_target(stack))
    job_id = orchestrator.identify_stack("M 99", stack)["jobId"]
    _wait_until(lambda: orchestrator._job_service.get_job(job_id).status == "completed")

    assert orchestrator.get_stack_identification("M 99", stack)["identification"]["noPlateSolution"] is True


def test_a_stack_the_target_does_not_have_gives_no_identification(tmp_path: Path) -> None:
    """A path that is none of the target's stacks gives ``None``."""
    stack = _write_stack(tmp_path, STAR_NAMES)
    other = tmp_path / "other.fits"
    other.write_bytes(b"")
    orchestrator = _orchestrator(tmp_path, target=_target(stack))

    assert orchestrator.get_stack_identification("M 99", str(other))["identification"] is None


def test_an_analysis_running_astrometry_counts_as_running(tmp_path: Path) -> None:
    """An Analyze Target job with astrometry in its steps sets ``running``."""
    stack = _write_stack(tmp_path, STAR_NAMES)
    orchestrator = _orchestrator(tmp_path, target=_target(stack))
    job = orchestrator._job_service.create_job("M 99", "analysis")
    orchestrator._job_service.update_job(job.id, status="running")
    orchestrator._record_steps(job.id, requested=["astrometry"])

    assert orchestrator.get_stack_identification("M 99", stack)["running"] is True


def test_the_analysis_cancel_stops_the_identification(tmp_path: Path) -> None:
    """Cancel on the Analyze panel gives up on the run the library checks."""
    stopped = threading.Event()
    stack = _write_stack(tmp_path, STAR_NAMES)

    def run(target: Target, stack: str | None = None, force: bool = False) -> SimpleNamespace:
        """Check for a cancel, then stop as the library does.

        A run given up on stops with `RunAbandonedError`.

        Raises
        ------
        AssertionError
            If the run is never given up on.
        """
        try:
            for _ in range(250):
                raise_if_abandoned()
                time.sleep(0.02)
        finally:
            stopped.set()
        raise AssertionError("the run was never given up on")

    orchestrator = _orchestrator(tmp_path, run, target=_target(stack))
    job_id = orchestrator.identify_stack("M 99", stack)["jobId"]
    _wait_until(lambda: orchestrator._job_service.get_job(job_id).status in ("started", "running"))

    assert orchestrator.cancel_analysis("M 99")["cancelled"] is True
    _wait_until(stopped.is_set)
    _wait_until(lambda: orchestrator._job_service.get_job(job_id).status in ("failed", "cancelled"))


def test_a_single_frame_is_refused(tmp_path: Path) -> None:
    """A raw frame never starts a job."""
    stack = _write_stack(tmp_path)
    orchestrator = _orchestrator(tmp_path, MagicMock(), frames=1)

    with pytest.raises(InvalidArgumentError, match="stacks only"):
        orchestrator.identify_stack("M 99", stack)
