"""Purpose: Test the records the backend sends to the app for a target.

Description: The app reads its own names, whatever the library calls its
fields. These tests check the values and the key names of a target, its stack
and its frame, and that every call that answers with a target sends this
record, never the library's own.
"""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest
from astropy.coordinates import Angle, SkyCoord

from astrometricslib import FilterType, FrameRecord, Stack, Target
from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.models.quality.quality_summary import StackingPipelineQualityMetrics, StackQualitySummary
from astrometricslib.models.target import FrameCapture
from astrometricslib.utilities.target_shape import TargetShape
from backend.services.data.target_service import TargetService
from backend.services.data.target_transfer import FrameTransfer, TargetTransfer, target_to_transfer
from backend.services.rpc_protocol import serialize_rpc_result
from backend.tests.equipment_stand_in import make_configuration

_EQUIPMENT = [make_configuration("zwo", "ZWO ASI 533MM Pro", 405.0, "Apertura 75Q")]


def _target() -> Target:
    """Build a target with one frame and two stacks.

    Returns
    -------
    target : `Target`
        The target. Its second stack has no summary and an unknown setup.
    """
    stack = Stack(configuration_id="zwo", filter=FilterType.L, stacked_image="/s/L.fits", job_id="job-1")
    stack._runs.stacking = StackQualitySummary(
        target_id="M 57",
        created_at=datetime(2026, 12, 1, 22, tzinfo=UTC),
        stacking_metrics=StackingPipelineQualityMetrics(
            is_spectral=False, frames_submitted=20, frames_stacked=12
        ),
    )
    frame = FrameRecord(
        path="/f/a.fits",
        capture=FrameCapture(filter=FilterType.L, exposure_s=30.0, camera="ZWO ASI 533MM Pro"),
    )
    frame.quality.sky_level_adu = 480.0
    return Target(
        id="M 57",
        name="Ring Nebula",
        sky=SkyCoord(283.3961666, 33.0291750, unit="deg"),
        catalog={"object_type": "PN", "major_axis": Angle(1.153, "arcmin")},
        frames=[frame],
        stacks=[stack, Stack(stacked_image="/s/old.fits")],
    )


def test_the_app_gets_its_own_names() -> None:
    """The equipment is looked up, and the frame count is the true one."""
    sent: dict[str, Any] = serialize_rpc_result(target_to_transfer(_target(), _EQUIPMENT))

    assert (sent["id"], sent["common_name"], sent["object_type"]) == ("M 57", "Ring Nebula", "messier")
    assert (sent["ra"], sent["dec"], sent["position_unverified"]) == ("18 53 35.08", "+33 01 45.03", False)
    assert (sent["simbad_object_type"], sent["major_axis_arcmin"], sent["exposure_s"]) == ("PN", 1.153, 30.0)
    assert (sent["kind"], sent["kind_link"]["title"]) == (
        "Planetary nebula",
        "22.4 Further Evolution of Stars",
    )
    known, unknown = sent["stacks"]
    assert (known["telescope"], unknown["telescope"]) == ("Apertura 75Q", "")
    assert (known["configuration_key"], known["camera"], known["focal_length_mm"]) == (
        "ZWO ASI 533MM Pro@405mm",
        "ZWO ASI 533MM Pro",
        405.0,
    )
    assert (known["filter"], known["frames_stacked"], known["job_id"]) == ("Luminance", 12, "job-1")
    assert known["created_at"] == "2026-12-01T22:00:00+00:00"
    assert unknown["created_at"] is None
    assert (unknown["configuration_key"], unknown["frames_stacked"], unknown["job_id"]) == (
        "unknown setup",
        None,
        "",
    )
    (frame,) = sent["frames"]
    assert (frame["path"], frame["filter"], frame["exposure_s"]) == ("/f/a.fits", "Luminance", 30.0)
    assert set(frame) == {"path", "filter", "exposure_s"}


def test_the_app_gets_the_shape_the_screens_draw(monkeypatch: pytest.MonkeyPatch) -> None:
    """A known shape is sent whole, and an unknown one leaves only a length."""
    monkeypatch.setattr(Target, "_shape", None)
    circle = target_to_transfer(_target(), _EQUIPMENT)
    assert (circle.major_axis_arcmin, circle.minor_axis_arcmin, circle.position_angle_deg) == (
        pytest.approx(1.153),
        None,
        None,
    )

    monkeypatch.setattr(Target, "_shape", TargetShape("M 57", "nebula", None, 1.4, 1.0, 60.0))
    sent = serialize_rpc_result(target_to_transfer(_target(), _EQUIPMENT))
    assert (sent["major_axis_arcmin"], sent["minor_axis_arcmin"], sent["position_angle_deg"]) == (
        1.4,
        1.0,
        60.0,
    )


def test_a_target_with_no_position_sends_empty_texts() -> None:
    """The app gets no made-up position, and no catalog values."""
    sent = target_to_transfer(Target(id="Jupiter"), [])

    assert (sent.ra, sent.dec, sent.simbad_object_type, sent.major_axis_arcmin) == ("", "", None, None)
    assert (sent.kind, sent.kind_link) == (None, None)


def test_every_answer_with_a_target_is_the_apps_record() -> None:
    """Get, create, update and add data send transfer records."""
    target = _target()
    service = TargetService.__new__(TargetService)
    service.astrometrics = MagicMock()
    service.astrometrics.equipment.query.return_value = _EQUIPMENT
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
    service.astrometrics.targets.create.reset_mock()
    with pytest.raises(InvalidArgumentError):
        service.send_new_target("M 99", ra="nowhere", dec="2")
    service.astrometrics.targets.create.assert_not_called()
    assert [len(answer.frames) for answer in answers[:2]] == [1, 0]
    assert isinstance(service.add_target_data("M 57", "/f/a.fits")["frame"], FrameTransfer)
    service.astrometrics.targets.get.return_value = None
    assert service.send_targets("M 99") is None
