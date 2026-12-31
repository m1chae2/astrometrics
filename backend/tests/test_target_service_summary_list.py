"""Unit tests for the light target list (`TargetService.send_targets`).

The target list of the app shows each target by name and picture, so it does
not need the thousands of frame records. ``detail="summary"`` returns every
target with an empty frame list, and everything else the same.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import FrameRecord, Target
from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.models.target import FrameCapture, Stack
from backend.services.data.target_service import TargetService
from backend.tests.equipment_stand_in import make_configuration


def _service_with(*targets: Target) -> TargetService:
    """Build a TargetService whose library holds `targets`.

    Parameters
    ----------
    *targets : `Target`
        The targets the fake library knows.

    Returns
    -------
    service : `TargetService`
        A service with a mocked library.
    """
    service = TargetService.__new__(TargetService)
    service.astrometrics = MagicMock()
    service.astrometrics.targets.query.return_value = list(targets)
    service.astrometrics.targets.get.side_effect = lambda target_id: next(
        (target for target in targets if target.id == target_id), None
    )
    return service


def _target(target_id: str) -> Target:
    """Build a target with two frames and an exposure total.

    Returns
    -------
    target : `Target`
        The target.
    """
    target = Target(
        id=target_id,
        sky=SkyCoord("01 33 50.9", "+30 39 37", unit=("hourangle", "deg")),
        frames=[
            FrameRecord(path="/a.fits", capture=FrameCapture(exposure_s=60.0)),
            FrameRecord(path="/b.fits", capture=FrameCapture(exposure_s=60.0)),
        ],
    )
    target.stacks.append(Stack(configuration_id="main", stacked_image=f"/stacks/{target_id}.fits"))
    return target


def test_the_full_list_is_the_default() -> None:
    """With no detail the targets are sent with all their frames."""
    (sent,) = _service_with(_target("M 33")).send_targets()

    assert (sent.id, len(sent.frames)) == ("M 33", 2)


def test_the_summary_list_has_no_frames_and_the_same_everything_else() -> None:
    """The summary keeps id, position, exposure and stack paths."""
    original = _target("M 33")
    service = _service_with(original, _target("M 31"))
    summary = service.send_targets(detail="summary")

    assert [target.id for target in summary] == ["M 33", "M 31"]
    assert summary[0].frames == []
    assert summary[0].exposure_s == pytest.approx(120.0)
    assert summary[0].model_dump() == {**service.send_targets()[0].model_dump(), "frames": []}
    assert len(original.frames) == 2


def test_one_target_can_be_asked_for_as_a_summary() -> None:
    """A single target by id, or `None` for an unknown one."""
    service = _service_with(_target("M 33"))

    assert service.send_targets("M 33", detail="summary").frames == []
    assert service.send_targets("M 99", detail="summary") is None


def test_an_unknown_detail_is_refused() -> None:
    """Only ``full`` and ``summary`` are offered."""
    with pytest.raises(InvalidArgumentError, match="detail"):
        _service_with(_target("M 33")).send_targets(detail="frames")


def test_the_file_list_sends_each_frames_focal_length() -> None:
    """Each file carries its focal length as a float, or None if unknown."""
    target = _target("M 27")
    target.frames = [
        FrameRecord(path="/lens.fits", capture=FrameCapture(focal_length_mm=300.0)),
        FrameRecord(path="/scope.fits", capture=FrameCapture(focal_length_mm=405.2)),
        FrameRecord(path="/unknown.fits"),
    ]
    files = _service_with(target).get_file_list("M 27")["files"]

    assert [file["focal_length_mm"] for file in files] == [300.0, 405.2, None]
    assert all(value is None or type(value) is float for value in (file["focal_length_mm"] for file in files))


def test_file_list_reports_only_stacks_that_exist(tmp_path: Path) -> None:
    """A missing stack is left out; a moved one is found."""
    moved = tmp_path / "stacks" / "lights" / "Mars" / "Mars_SPEC_Stacked.fits"
    moved.parent.mkdir(parents=True)
    moved.write_text("x")
    target = _target("Mars")
    target.stacks = target.model_validate({
        "stacks": [
            {
                "filter": "Star Analyzer 200",
                "stacked_image": str(tmp_path / "lights" / "Mars" / "Mars_SPEC_Stacked.fits"),
            },
            {
                "filter": "Luminance",
                "stacked_image": str(tmp_path / "lights" / "Mars" / "Mars_L_Stacked.fits"),
            },
        ],
    }).stacks
    service = _service_with(target)
    service.config = MagicMock()
    service.config.get_stacks_path.return_value = str(tmp_path / "stacks")
    service.get_targets = lambda target_id: target

    result = service.get_file_list("Mars")

    assert [stack["stacked_image"] for stack in result["stacks"]] == [str(moved)]
    assert "stacked_image" not in result
    assert "stacked_spectral_target" not in result
    assert "stack_configuration" not in result


def test_file_list_lists_each_stack_on_disk_newest_first(tmp_path: Path) -> None:
    """Each stack on disk is listed with its own fields, none marked main."""
    asi_stack = tmp_path / "M27_asi.fits"
    nikon_stack = tmp_path / "M27_nikon300.fits"
    asi_stack.write_text("x")
    nikon_stack.write_text("x")
    target = _target("M 27")
    target.stacks = target.model_validate({
        "stacks": [
            {
                "configuration_id": "nikon-300",
                "stacked_image": str(nikon_stack),
            },
            {
                "configuration_id": "nikon-405",
                "stacked_image": str(tmp_path / "missing.fits"),
            },
            {
                "configuration_id": "zwo-405",
                "filter": "Luminance",
                "stacked_image": str(asi_stack),
            },
        ],
    }).stacks

    service = _service_with(target)
    service.astrometrics.equipment.query.return_value = [
        make_configuration("zwo-405", "ZWO ASI 533MM Pro", 405.2),
        make_configuration("nikon-300", "Nikon D5300", 300.0),
    ]

    stacks = service.get_file_list("M 27")["stacks"]

    # Neither has a stacking time, so the one recorded later comes first.
    assert [stack["configuration_key"] for stack in stacks] == [
        "ZWO ASI 533MM Pro@405mm",
        "Nikon D5300@300mm",
    ]
    assert stacks[0] == {
        "configuration_key": "ZWO ASI 533MM Pro@405mm",
        "configuration_id": "zwo-405",
        "camera": "ZWO ASI 533MM Pro",
        "focal_length_mm": 405,
        "filter": "Luminance",
        "frames_stacked": None,
        "stacked_image": str(asi_stack),
        "is_spectrum": False,
        "created_at": None,
        "is_default_configuration": False,
        "has_previous_stack": False,
    }
    assert stacks[1]["stacked_image"] == str(nikon_stack)
    assert "is_main" not in stacks[1]


def test_file_list_includes_the_spectral_stacks_and_says_which_they_are(tmp_path: Path) -> None:
    """A spectrum is listed with the images, marked by its filter."""
    image = tmp_path / "M27_L.fits"
    spectrum = tmp_path / "M27_SPEC.fits"
    image.write_text("x")
    spectrum.write_text("x")
    target = _target("M 27")
    target.stacks = target.model_validate({
        "stacks": [
            {"filter": "Luminance", "stacked_image": str(image)},
            {"filter": "Star Analyzer 200", "stacked_image": str(spectrum)},
        ],
    }).stacks

    stacks = _service_with(target).get_file_list("M 27")["stacks"]

    assert {stack["stacked_image"]: stack["is_spectrum"] for stack in stacks} == {
        str(image): False,
        str(spectrum): True,
    }
