"""Purpose: Test the ``processing:stack_summary`` RPC method.

Description: The method is served by `StackReviewService.get_stack_summary`,
which takes the target id and the file of one stack, finds that stack in the
target's ``stacks`` and describes it from the stacking summary saved with it
(``stack.quality.stacking``). The tests check it is declared and routed there,
that the reply is plain JSON and is the chosen stack's summary, and that a
stack with no saved summary becomes a ``not_found`` error reply.
"""

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from astrometricslib import Target
from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.models.quality.quality_summary import StackingPipelineQualityMetrics, StackQualitySummary
from astrometricslib.models.target import StackConfigurationResult
from astrometricslib.reports import StackSummary
from backend.container import container
from backend.public_interface import RPC_METHODS
from backend.routers import rpc_router
from backend.routers.rpc_router import rpc_registry
from backend.services.processing.stack_review_service import StackReviewService
from backend.services.rpc_protocol import RPCRequest, serialize_rpc_result

IMAGE_STACK = "/s/M_81_L_Stacked.fits"
OTHER_STACK = "/s/M_81_R_Stacked.fits"
SPECTRAL_STACK = "/s/M_81_SPEC_Stacked.fits"


def _summary(frames_stacked: int, job_id: str | None = None) -> StackQualitySummary:
    """Make a stacking summary with the numbers the panel reads.

    Returns
    -------
    summary : `StackQualitySummary`
        The summary.
    """
    return StackQualitySummary.model_construct(
        target_id="M 81",
        created_at=datetime(2026, 10, 30, 4, 0, tzinfo=UTC),
        provenance_activity_id=job_id,
        target_session_breakdown=[],
        stacking_metrics=StackingPipelineQualityMetrics.model_construct(
            frames_submitted=40,
            frames_stacked=frames_stacked,
            excluded_frames=[],
            exposure_groups=[],
            calibration_mismatch_flags=[],
            frames_set_aside=None,
        ),
    )


def make_service() -> StackReviewService:
    """Build the service over a stand-in library that holds M 81.

    It has two image stacks (36 and 12 frames) and a spectral stack with no
    stacking summary.

    Returns
    -------
    service : `StackReviewService`
        The service.
    """

    def get(target_id: str) -> Target:
        """Give M 81 with its stacks.

        Returns
        -------
        target : `Target`
            The target.
        """
        target = Target(id=target_id)
        image = StackConfigurationResult(
            configuration_key="Cam@400mm", filter="Luminance", stacked_image=IMAGE_STACK
        )
        image.quality.stacking = _summary(36, "job-stack-7")
        other = StackConfigurationResult(
            configuration_key="Cam@400mm", filter="Red", stacked_image=OTHER_STACK
        )
        other.quality.stacking = _summary(12)
        spectral = StackConfigurationResult(
            configuration_key="Cam@400mm", filter="Star Analyzer 200", stacked_image=SPECTRAL_STACK
        )
        target.stacks.extend([image, other, spectral])
        return target

    library = SimpleNamespace(
        targets=SimpleNamespace(get=get),
        observatories=SimpleNamespace(configurations=SimpleNamespace(query=list)),
    )
    return StackReviewService(library, wait_seconds=0.1)


def test_the_method_is_declared_and_routed_to_the_stack_review_service() -> None:
    """The method is public and served by the stack review service."""
    assert "processing:stack_summary" in RPC_METHODS
    assert rpc_registry._handlers["processing:stack_summary"] == ("stack_review_service", "get_stack_summary")


def test_the_reply_is_the_chosen_stacks_summary_as_plain_json() -> None:
    """Each stack gets its own summary, and the reply is a dictionary."""
    service = make_service()

    reply = service.get_stack_summary("M 81", IMAGE_STACK)
    other = service.get_stack_summary("M 81", OTHER_STACK)

    plain = serialize_rpc_result(reply)
    assert plain["frames_stacked"] == 36
    assert plain["stack_path"] == IMAGE_STACK
    assert plain["kind"] == "imaging"
    assert plain["job_id"] == "job-stack-7"
    assert plain["exposure_groups"] == []
    assert "flagged" not in plain
    assert "flag_reasons" not in plain
    assert serialize_rpc_result(other)["frames_stacked"] == 12
    assert serialize_rpc_result(other)["job_id"] is None


def test_a_stack_that_is_not_the_targets_is_refused_with_the_targets_stacks() -> None:
    """A file that is no stack of the target is refused, with a list."""
    with pytest.raises(InvalidArgumentError, match="is not a stack of 'M 81'") as caught:
        make_service().get_stack_summary("M 81", "/s/elsewhere.fits")
    assert IMAGE_STACK in str(caught.value)


def test_a_stored_summary_with_the_removed_flag_keys_still_loads() -> None:
    """An older saved summary holds `flagged`; it is ignored."""
    summary = StackSummary.model_validate({
        "target_id": "M 81",
        "made_at": "2026-10-30T04:00:00+00:00",
        "frames_submitted": 40,
        "frames_stacked": 36,
        "frames_skipped": 4,
        "flagged": True,
        "flag_reasons": ["single-frame stack: no rejection/registration quality processing applied"],
    })
    assert summary.frames_stacked == 36
    assert "flagged" not in summary.model_dump()


@pytest.mark.anyio
async def test_a_stack_with_no_saved_summary_is_a_not_found_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    """``NotFoundError`` reaches the caller with the ``not_found`` code."""
    monkeypatch.setattr(container, "stack_review_service", make_service())
    response = await rpc_router.handle_rpc(
        RPCRequest(
            method="processing:stack_summary", id=1, params={"target": "M 81", "stack_path": SPECTRAL_STACK}
        )
    )
    assert json.loads(bytes(response.body))["error"]["data"]["code"] == "not_found"


def test_the_spectral_stack_is_described_as_spectral() -> None:
    """A stack with a grating filter is a spectrum, and its summary says so."""
    service = make_service()
    target = service._subjects.target("M 81")
    target.stacks[2].quality.stacking = _summary(5)
    service._subjects.target = lambda target_id: target  # type: ignore[method-assign]

    assert service.get_stack_summary("M 81", SPECTRAL_STACK).kind == "spectral"
