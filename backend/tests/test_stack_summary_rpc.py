"""Purpose: Test the ``processing:stack_summary`` RPC method.

Description: The method is served by `StackReviewService.get_stack_summary`,
which takes the target id and the file of one stack, finds that stack in the
target's ``stacks`` and describes it from the stack and from the job that made
it. The tests check it is declared and routed there,
that the reply is plain JSON and is the chosen stack's summary, and that a
stack with no saved summary becomes a ``not_found`` error reply. The reply
also counts the stack's frames by exposure, without the averages a job's
groups can hold.
"""

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from astrometricslib import Target
from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.models.quality.quality_summary import StackingPipelineQualityMetrics, StackQualitySummary
from astrometricslib.models.target import Stack
from backend.container import container
from backend.public_interface import RPC_METHODS
from backend.routers import rpc_router
from backend.routers.rpc_router import rpc_registry
from backend.services.data import stack_pictures
from backend.services.processing.stack_review_service import StackReviewService
from backend.services.processing.stack_summary import frame_exposures
from backend.services.rpc_protocol import RPCRequest, serialize_rpc_result

IMAGE_STACK = "/s/M_81_L_Stacked.fits"
OTHER_STACK = "/s/M_81_R_Stacked.fits"
SPECTRAL_STACK = "/s/M_81_SPEC_Stacked.fits"


JOB_RESULT = {
    "frames_submitted": 40,
    "frames_left_out": [{"path": f"/f/{index}.fits", "reason": "trailed"} for index in range(12)],
    "exposure_groups": [{"exposure_s": 30.0, "frames_submitted": 40, "frames_stacked": 36}],
}
"""What the stacking job kept about its frames."""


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
            exposure_groups=[],
            frames_set_aside=3,
            frames_set_aside_total=None,
            median_input_fwhm_px=None,
            stacked_fwhm_px=None,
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
        image = Stack(
            configuration_id="Cam@400mm", filter="Luminance", stacked_image=IMAGE_STACK, job_id="job-stack-7"
        )
        image._runs.stacking = _summary(36, "job-stack-7")
        other = Stack(configuration_id="Cam@400mm", filter="Red", stacked_image=OTHER_STACK)
        other._runs.stacking = _summary(12)
        spectral = Stack(
            configuration_id="Cam@400mm", filter="Star Analyzer 200", stacked_image=SPECTRAL_STACK
        )
        target.stacks.extend([image, other, spectral])
        return target

    noticed = {"stacking.gate_stack_sharpness": 1.3, "stacking.notice_stack_turned": 180.0}
    checks = [
        SimpleNamespace(name=name, value=value, reason="", outcome="failed")
        for name, value in noticed.items()
    ]
    library = SimpleNamespace(
        targets=SimpleNamespace(
            get=get,
            frames=SimpleNamespace(query=lambda *_, **__: SimpleNamespace(items=[])),
        ),
        equipment=SimpleNamespace(query=list),
        jobs=SimpleNamespace(
            get={"job-stack-7": SimpleNamespace(output_metrics=JOB_RESULT)}.get, get_checks=lambda job: checks
        ),
        quality=SimpleNamespace(records=SimpleNamespace(query=lambda **_: SimpleNamespace(items=[]))),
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
    assert plain["exposure_groups"] == JOB_RESULT["exposure_groups"]
    assert (plain["frames_submitted"], plain["frames_skipped"]) == (40, 12)
    assert plain["skipped_reasons"][0] == {"file": "0.fits", "reason": "trailed"}
    assert len(plain["skipped_reasons"]) == 10
    assert plain["frames_set_aside_before_stacking"] == 3
    # The turn to north is a routine step, so it is no warning.
    assert plain["warnings"] == ["Stars wide"]
    assert "flagged" not in plain
    assert "flag_reasons" not in plain
    assert serialize_rpc_result(other)["frames_stacked"] == 12
    assert serialize_rpc_result(other)["job_id"] is None
    # Its job is not kept, so nothing is known about the frames left out.
    assert serialize_rpc_result(other)["frames_submitted"] is None
    assert serialize_rpc_result(other)["exposure_groups"] == []


def test_a_stack_that_is_not_the_targets_is_refused_with_the_targets_stacks() -> None:
    """A file that is no stack of the target is refused, with a list."""
    with pytest.raises(InvalidArgumentError, match="is not a stack of 'M 81'") as caught:
        make_service().get_stack_summary("M 81", "/s/elsewhere.fits")
    assert IMAGE_STACK in str(caught.value)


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
    target.stacks[2]._runs.stacking = _summary(5)
    service._subjects.target = lambda target_id: target  # type: ignore[method-assign]

    assert service.get_stack_summary("M 81", SPECTRAL_STACK).kind == "spectral"


def _frames(*lengths: tuple[float, int]) -> list[SimpleNamespace]:
    """Make stand-in pictures: so many of each exposure length.

    Returns
    -------
    frames : `list` [`SimpleNamespace`]
        The pictures.
    """
    return [
        SimpleNamespace(path=f"/f/{seconds}_{index}.fits", capture=SimpleNamespace(exposure_s=seconds))
        for seconds, number in lengths
        for index in range(number)
    ]


def _rows(rows: list) -> list[tuple[float, int]]:
    """Write exposure rows as pairs of seconds and frames.

    Returns
    -------
    pairs : `list` [`tuple` [`float`, `int`]]
        One for each row.
    """
    return [(row.exposure_s, row.frames) for row in rows]


AVERAGED_GROUPS = [
    {"exposure_s": 58.0, "frames_stacked": 15},
    {"exposure_s": 300.0, "frames_stacked": 15},
    {"exposure_s": 300.0, "frames_stacked": 18},
]
"""Groups of 33 x 300 s, 14 x 60 s and 1 x 30 s: the 30 s frame is in the
60 s group, so that group holds the average."""


def test_the_frames_give_the_true_exposures_the_longest_first() -> None:
    """A frame folded into another length's group keeps its own length."""
    pictures = _frames((60.0, 14), (30.0, 1), (300.0, 33))

    rows = frame_exposures(pictures, pictures, AVERAGED_GROUPS, 48)

    assert _rows(rows) == [(300.0, 33), (60.0, 14), (30.0, 1)]


def test_groups_serve_without_the_pictures_only_when_they_hold_no_average() -> None:
    """An average is no frame's exposure, so it is never given."""
    every_frame = _frames((60.0, 14), (30.0, 1), (300.0, 33))
    plain = [{"exposure_s": 300.0, "frames_stacked": 33}, {"exposure_s": 60.0, "frames_stacked": 14}]

    assert frame_exposures([], every_frame, AVERAGED_GROUPS, 48) == []
    assert _rows(frame_exposures([], every_frame, plain, 47)) == [(300.0, 33), (60.0, 14)]
    # Groups that do not add up to the stack say nothing about it.
    assert frame_exposures([], every_frame, plain, 20) == []


@pytest.mark.parametrize(
    ("weighed", "given", "stacked", "expected"),
    [
        (3, 5, 3, 3),
        # No weights: the pictures given to the run, less the one it left out.
        (0, 4, 3, 3),
        # Neither number is the stack's own, so its pictures are not known.
        (0, 9, 3, 0),
    ],
)
def test_a_stacks_pictures_are_listed_only_when_their_number_is_the_stacks(
    monkeypatch: pytest.MonkeyPatch, weighed: int, given: int, stacked: int, expected: int
) -> None:
    """The weights name the pictures; else what the run was given serves."""
    pictures = _frames((30.0, given))
    monkeypatch.setattr(stack_pictures, "frames_in_stack", lambda *_: pictures[:weighed])
    monkeypatch.setattr(stack_pictures, "frames_given_to", lambda *_: pictures)
    job = SimpleNamespace(output_metrics={"frames_left_out": [{"path": pictures[0].path, "reason": "x"}]})

    stack = SimpleNamespace(frames_stacked=stacked)

    assert len(stack_pictures.known_pictures(None, None, stack, job)) == expected
