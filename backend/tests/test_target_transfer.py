"""Purpose: Test the records the backend sends to the app for a target.

Description: The app reads its own names, whatever the library calls its
fields. These tests check the values and the key names of a target, its stack
and its frame, and that every call that answers with a target sends this
record, never the library's own.
"""

from typing import Any
from unittest.mock import MagicMock

import pytest

from astrometricslib import FilterType, FrameRecord, Stack, Target
from astrometricslib.models.quality.quality_summary import StackingPipelineQualityMetrics, StackQualitySummary
from backend.services.data.target_service import TargetService
from backend.services.data.target_transfer import FrameTransfer, TargetTransfer, target_to_transfer
from backend.services.rpc_protocol import serialize_rpc_result
from backend.tests.equipment_stand_in import make_configuration

_EQUIPMENT = [make_configuration("zwo", "ZWO ASI 533MM Pro", 405.0)]


def _target() -> Target:
    """Build a target with one frame and two stacks.

    Returns
    -------
    target : `Target`
        The target. Its second stack has no summary and an unknown setup.
    """
    stack = Stack(configuration_id="zwo", filter=FilterType.L, stacked_image="/s/L.fits", job_id="job-1")
    stack.quality.stacking = StackQualitySummary(
        target_id="M 57",
        stacking_metrics=StackingPipelineQualityMetrics(
            is_spectral=False, frames_submitted=20, frames_stacked=12
        ),
    )
    frame = FrameRecord(path="/f/a.fits", filter=FilterType.L, exposure_s=30.0, camera="ZWO ASI 533MM Pro")
    frame.measurements.background_level = 480.0
    return Target(
        id="M 57",
        common_name="Ring Nebula",
        frames=[frame],
        stacks=[stack, Stack(stacked_image="/s/old.fits")],
    )


def test_the_app_gets_its_own_names() -> None:
    """The equipment is looked up, and the frame count is the true one."""
    sent: dict[str, Any] = serialize_rpc_result(target_to_transfer(_target(), _EQUIPMENT))

    assert (sent["id"], sent["commonName"], sent["objectType"]) == ("M 57", "Ring Nebula", "messier")
    known, unknown = sent["stacks"]
    assert (known["configurationKey"], known["camera"], known["focalLengthMm"]) == (
        "ZWO ASI 533MM Pro@405mm",
        "ZWO ASI 533MM Pro",
        405.0,
    )
    assert (known["filter"], known["framesStacked"], known["jobId"]) == ("Luminance", 12, "job-1")
    assert known["quality"]["stacking"]["stackingMetrics"]["framesSubmitted"] == 20
    assert (unknown["configurationKey"], unknown["framesStacked"], unknown["jobId"]) == (
        "unknown setup",
        None,
        "",
    )
    (frame,) = sent["frames"]
    assert (frame["path"], frame["filter"], frame["exposureS"]) == ("/f/a.fits", "Luminance", 30.0)
    assert frame["measurements"]["backgroundLevel"] == pytest.approx(480.0)


def test_every_answer_with_a_target_is_the_apps_record() -> None:
    """Get, create, update and add data send transfer records."""
    target = _target()
    service = TargetService.__new__(TargetService)
    service.astrometrics = MagicMock()
    service.astrometrics.observatories.configurations.query.return_value = _EQUIPMENT
    service.astrometrics.targets.get.return_value = target
    service.astrometrics.targets.query.return_value = [target]
    service.astrometrics.targets.create.return_value = target
    service.astrometrics.targets.update.return_value = target

    answers = [
        service.send_targets("M 57"),
        service.send_targets(detail="summary")[0],
        service.send_new_target("M 57"),
        service.send_new_target("M 57", ra="1", dec="2"),
        service.update_target("M 57", {"common_name": "Ring"}),
    ]

    assert [type(answer) for answer in answers] == [TargetTransfer] * 5
    assert [len(answer.frames) for answer in answers[:2]] == [1, 0]
    assert isinstance(service.add_target_data("M 57", "/f/a.fits")["frame"], FrameTransfer)
    service.astrometrics.targets.get.return_value = None
    assert service.send_targets("M 99") is None
