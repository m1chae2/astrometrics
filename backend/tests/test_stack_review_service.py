"""Purpose: Test the stack review RPC methods and the service behind them.

Description: ``processing:remake_preview`` starts the library's enhancement
run (``processing.enhancement.run``, always forced) as a background job, and
``quality:set_aside_frames`` reads the set-aside listing. The tests check
that both are declared and routed, that a quick job gives back its result,
that a slow job gives back a job id, and that a quick failure reaches the
caller as an error. The science library is a stand-in.
"""

import asyncio
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import EnhancementSettings, Target
from astrometricslib.arguments import Page
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from astrometricslib.models.target import FrameCapture, FrameExclusion, FrameRecord, Stack
from backend.container import container
from backend.public_interface import RPC_METHODS
from backend.routers.rpc_router import rpc_registry
from backend.services.processing.stack_review_service import StackReviewService
from backend.services.rpc_protocol import serialize_rpc_result
from backend.tests.equipment_stand_in import make_configuration


def _result() -> SimpleNamespace:
    """Make a stand-in for a finished enhancement run.

    Returns
    -------
    result : `SimpleNamespace`
        A run on the main stack of a target called ``M 81``.
    """
    return SimpleNamespace(stack=SimpleNamespace(stacked_image="/s/M_81_Stacked.fits"))


def _library(run: Any, **processing: Any) -> SimpleNamespace:
    """Build a stand-in library whose enhancement run is ``run``.

    The target M 81 has a main stack and a spectral stack.

    Parameters
    ----------
    run : `Any`
        The stand-in for ``processing.enhancement.run``.
    **processing : `Any`
        More stand-ins for the processing pipelines, such as ``stacking``.

    Returns
    -------
    library : `SimpleNamespace`
        The stand-in library.
    """

    def get(target_id: str) -> Target:
        """Give a target with both stacks.

        Returns
        -------
        target : `Target`
            The target.
        """
        target = Target(id=target_id)
        target.stacks.append(Stack(configuration_id="main", stacked_image="/s/M_81_Stacked.fits"))
        target.stacks.append(
            Stack(
                configuration_id="spectral",
                filter="Star Analyzer 200",
                stacked_image="/s/M_81_SPEC_Stacked.fits",
            )
        )
        target.stacks.append(Stack(configuration_id="nikon", stacked_image="/s/M_81_Nikon_300mm.fits"))
        return target

    return SimpleNamespace(
        processing=SimpleNamespace(enhancement=SimpleNamespace(run=run), **processing),
        targets=SimpleNamespace(get=get),
        equipment=SimpleNamespace(
            get_default=lambda: None, query=lambda: [make_configuration("nikon", "Nikon D5300", 300.0)]
        ),
    )


def test_the_methods_are_declared_and_routed() -> None:
    """Both methods are public and go to the right place."""
    assert "processing:remake_preview" in RPC_METHODS
    assert "quality:set_aside_frames" in RPC_METHODS
    assert rpc_registry._handlers["processing:remake_preview"] == (
        "stack_review_service",
        "start_preview_remake",
    )
    assert rpc_registry._handlers["quality:set_aside_frames"] == ("target_service", "get_set_aside_frames")


def test_a_quick_remake_gives_its_result() -> None:
    """The settings and the stack reach the library, forced."""
    calls: list[dict[str, Any]] = []

    def run(stack: Stack, settings: Any = None, **options: Any) -> SimpleNamespace:
        """Record the call and give a result.

        Returns
        -------
        result : `SimpleNamespace`
            A small result.
        """
        calls.append({"settings": settings, "stack": stack.stacked_image, **options})
        return _result()

    service = StackReviewService(_library(run))

    reply = service.start_preview_remake("M 81", "spectral", denoise=True, denoise_strength=0.4)

    assert reply.status == "completed"
    assert reply.result is not None
    assert reply.result == {"target_id": "M 81", "stack_path": "/s/M_81_Stacked.fits"}
    assert calls == [
        {
            "settings": EnhancementSettings(denoise=True, denoise_strength=0.4),
            "stack": "/s/M_81_SPEC_Stacked.fits",
            "force": True,
        }
    ]


def test_a_remake_of_one_configuration_names_its_stack() -> None:
    """The stack of a chosen camera and optic reaches the library."""
    calls: list[dict[str, Any]] = []

    def run(stack: Stack, settings: Any = None, **options: Any) -> SimpleNamespace:
        """Record the call and give a result.

        Returns
        -------
        result : `SimpleNamespace`
            A small result.
        """
        calls.append({"stack": stack, **options})
        return _result()

    service = StackReviewService(_library(run))

    reply = service.start_preview_remake("M 81", stack_path="/s/M_81_Nikon_300mm.fits")

    assert reply.status == "completed"
    assert calls[0]["stack"].stacked_image == "/s/M_81_Nikon_300mm.fits"


def test_a_remake_by_camera_and_optic_asks_the_library_for_the_stack(monkeypatch: pytest.MonkeyPatch) -> None:
    """A camera and optic become the stack the library holds for them."""
    from backend.services.processing import stack_review_service

    calls: list[dict[str, Any]] = []

    def run(stack: Stack, settings: Any = None, **options: Any) -> SimpleNamespace:
        """Record the call and give a result.

        Returns
        -------
        result : `SimpleNamespace`
            A small result.
        """
        calls.append({"stack": stack, **options})
        return _result()

    record = SimpleNamespace(stacked_image="/s/M_81_Nikon_300mm.fits", configuration_id="nikon")
    found: list[tuple] = []

    def stack_for_equipment(library: Any, target: Target, camera_id: Any, focal_length_mm: Any) -> Any:
        """Record the lookup and give the Nikon stack's record.

        Returns
        -------
        record : `SimpleNamespace`
            The stand-in record.
        """
        found.append((target.id, camera_id, focal_length_mm))
        return record

    monkeypatch.setattr(stack_review_service, "stack_for_equipment", stack_for_equipment)
    service = StackReviewService(_library(run))

    reply = service.start_preview_remake("M 81", camera_id="D5300", focal_length_mm=300.0)

    assert found == [("M 81", "D5300", 300.0)]
    assert calls[0]["stack"] is record
    assert reply.configuration == "Nikon D5300@300mm"
    with pytest.raises(InvalidArgumentError, match="spectral"):
        service.start_preview_remake("M 81", kind="spectral", camera_id="D5300")


def test_a_remake_of_an_unknown_stack_is_refused() -> None:
    """A path that names no stack of the target starts nothing."""
    service = StackReviewService(_library(lambda *_, **__: pytest.fail("the picture was made")))
    with pytest.raises(NotFoundError, match="not a stack"):
        service.start_preview_remake("M 81", stack_path="/elsewhere/X.fits")


def test_a_slow_remake_gives_back_to_the_caller_while_it_runs() -> None:
    """A job that outlasts the wait answers ``running``; it still finishes."""
    release = threading.Event()
    finished = threading.Event()

    def run(stack: Stack, *arguments: Any, **options: Any) -> SimpleNamespace:
        """Wait until the test lets go.

        Returns
        -------
        result : `SimpleNamespace`
            A small result.
        """
        release.wait(timeout=10)
        finished.set()
        return _result()

    service = StackReviewService(_library(run), wait_seconds=0.05)

    reply = service.start_preview_remake("M 81")

    assert reply.status == "running"
    assert reply.result is None
    release.set()
    assert finished.wait(timeout=10)


def test_a_quick_failure_reaches_the_caller() -> None:
    """A refused value is raised, not hidden in a job."""

    def run(stack: Stack, *arguments: Any, **options: Any) -> SimpleNamespace:
        """Refuse the strength.

        Raises
        ------
        InvalidArgumentError
            Always.
        """
        raise InvalidArgumentError("denoise_strength must be between 0 and 1.")

    service = StackReviewService(_library(run))

    with pytest.raises(InvalidArgumentError, match="between 0 and 1"):
        service.start_preview_remake("M 81", denoise_strength=3.0)


def test_the_set_aside_reply_keeps_the_stored_kind_and_the_missing_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reply keeps the stored kind and invents no reason."""
    frames = [
        FrameRecord(
            path="/x/_excluded/a.fits",
            capture=FrameCapture(exposure_s=30.0),
            exclusion=FrameExclusion(
                kind="trailed", reason="3 stars against a typical 40", original_path="/x/a.fits"
            ),
        ),
        FrameRecord(path="/x/_excluded/b.fits", exclusion=FrameExclusion()),
    ]
    calls: list[str] = []

    def query(target: Target, *, status: str) -> Page[FrameRecord]:
        """Record the call and give the frames.

        Returns
        -------
        frames : `Page` [`FrameRecord`]
            The two frames.
        """
        assert status == "excluded"
        calls.append(target.id)
        return Page.of(frames)

    monkeypatch.setattr(container.astrometrics.targets, "get", lambda target_id: Target(id=target_id))
    monkeypatch.setattr(container.astrometrics.targets.frames, "query", query)

    reply = asyncio.run(rpc_registry.execute("quality:set_aside_frames", {"target": "M 81"}))

    plain = serialize_rpc_result(reply)
    assert calls == ["M 81"]
    assert plain[0]["kind"] == "trailed"
    assert (plain[0]["file"], plain[0]["exposureS"], plain[0]["restorable"]) == ("a.fits", 30.0, True)
    assert plain[1]["restorable"] is False
    assert "by hand" in plain[1]["restoreNote"]
    assert plain[1]["kind"] is None
    assert plain[1]["reason"] == ""


def test_the_comparison_asks_for_the_previous_stack_only() -> None:
    """The comparison is with the previous stack, run as a job."""
    from astrometricslib.reports import StackQualityReport

    assert "quality:measure_stack" in RPC_METHODS
    assert rpc_registry._handlers["quality:measure_stack"] == (
        "stack_review_service",
        "start_stack_comparison",
    )
    calls: list[dict[str, Any]] = []

    def measure_stack(target: Any, **options: Any) -> StackQualityReport:
        """Record the call and give an empty report.

        Returns
        -------
        report : `StackQualityReport`
            A report with a note and no comparison.
        """
        calls.append({"target": target.id, **options})
        return StackQualityReport(
            stack_path="/s/M_81_Stacked.fits",
            notes=["No previous stack is kept, so there is nothing to compare with."],
        )

    from astrometricslib import Target

    target = Target(id="M 81")
    target.stacks.append(
        Stack(
            configuration_id="spectral", filter="Star Analyzer 200", stacked_image="/s/M_81_SPEC_Stacked.fits"
        )
    )
    service = StackReviewService(
        SimpleNamespace(
            quality=SimpleNamespace(stacks=SimpleNamespace(measure=measure_stack)),
            targets=SimpleNamespace(get=lambda target_id, *args, **kwargs: target),
        )
    )

    reply = service.start_stack_comparison("M 81", "/s/M_81_SPEC_Stacked.fits")

    assert reply.status == "completed"
    assert reply.result is not None
    assert reply.result["comparison"] is None
    assert "No previous stack" in reply.result["notes"][0]
    assert calls == [
        {"target": "M 81", "stack": "/s/M_81_SPEC_Stacked.fits", "include": [], "compare_to": "previous"}
    ]


def test_cancelling_a_running_remake_ends_it_cancelled_and_puts_the_old_picture_back(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancel stops a running remake by its job id and restores the picture."""
    from astrometricslib.foundation import config as config_loader
    from astrometricslib.foundation.config import AppConfiguration
    from astrometricslib.foundation.jobs.store import JobStore
    from astrometricslib.jobs import raise_if_abandoned, registered_job
    from backend.services.processing.stack_review_service import abandon_preview_job

    logs_path = tmp_path / "logs"
    logs_path.mkdir()
    (tmp_path / "library").mkdir()
    configuration = AppConfiguration()
    configuration.update_config({"Image Library": {"path": str(tmp_path / "library")}})
    monkeypatch.setattr(configuration, "get_logs_path", lambda: logs_path)
    monkeypatch.setattr(config_loader, "get_configuration", lambda: configuration)
    picture = tmp_path / "M_81_Stacked_preview.jpg"
    picture.write_text("old picture")
    working = threading.Event()
    seen: dict[str, Any] = {}

    def run(stack: Stack, *arguments: Any, **options: Any) -> SimpleNamespace:
        """Replace the picture, then wait for a cancel, as the library does.

        Returns
        -------
        result : `SimpleNamespace`
            Never returns: the cancel stops it.
        """
        with registered_job(job_type="preview", target_id="M 81") as job:
            seen["job_id"] = job.job_id
            picture.write_text("half-made picture")
            working.set()
            try:
                for _ in range(400):
                    raise_if_abandoned()
                    threading.Event().wait(0.05)
            except BaseException:
                picture.write_text("old picture")
                raise
        return _result()

    service = StackReviewService(_library(run), wait_seconds=0.05)

    reply = service.start_preview_remake("M 81")
    assert reply.status == "running"
    assert reply.job_id == seen["job_id"]
    assert working.wait(timeout=10)
    store = JobStore(configuration.get_logs_db_path())
    store.upsert_job(store.get_job(reply.job_id).model_copy(update={"status": "cancelled"}))
    assert abandon_preview_job(reply.job_id) is True
    for _ in range(200):
        if not abandon_preview_job(reply.job_id):
            break
        threading.Event().wait(0.05)

    assert abandon_preview_job(reply.job_id) is False
    assert picture.read_text() == "old picture"
    assert store.get_job(reply.job_id).status == "cancelled"
