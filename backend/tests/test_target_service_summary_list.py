"""Unit tests for the light target list (`TargetService.get_targets`).

The target list of the app shows each target by name and picture, so it does
not need the thousands of frame records. ``detail="summary"`` returns every
target with an empty frame list, and everything else the same.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from astrometricslib import FrameRecord, Target
from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.models.target import StackConfigurationResult
from backend.services.data.target_service import TargetService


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
        ra="01 33 50.9",
        dec="+30 39 37",
        frames=[FrameRecord(path="/a.fits"), FrameRecord(path="/b.fits")],
    )
    target.exposure_s = 120.0
    target.stacks.append(
        StackConfigurationResult(configuration_key="main", stacked_image=f"/stacks/{target_id}.fits")
    )
    return target


def test_the_full_list_is_the_default() -> None:
    """With no detail the targets come back as they are, frames and all."""
    first = _target("M 33")
    result = _service_with(first).get_targets()

    assert result == [first]
    assert len(result[0].frames) == 2


def test_the_summary_list_has_no_frames_and_the_same_everything_else() -> None:
    """The summary keeps id, position, exposure and stack paths."""
    original = _target("M 33")
    summary = _service_with(original, _target("M 31")).get_targets(detail="summary")

    assert [target.id for target in summary] == ["M 33", "M 31"]
    assert summary[0].frames == []
    assert summary[0].ra == original.ra
    assert summary[0].exposure_s == pytest.approx(120.0)
    assert [stack.stacked_image for stack in summary[0].stacks] == ["/stacks/M 33.fits"]
    dumped = summary[0].model_dump(mode="json", by_alias=True)
    expected = original.model_dump(mode="json", by_alias=True)
    assert dumped == {**expected, "frames": []}


def test_the_summary_leaves_the_held_target_alone() -> None:
    """The copy has no frames; the held target keeps its frames."""
    original = _target("M 33")
    _service_with(original).get_targets(detail="summary")

    assert len(original.frames) == 2


def test_one_target_can_be_asked_for_as_a_summary() -> None:
    """A single target by id, or `None` for an unknown one."""
    service = _service_with(_target("M 33"))

    assert service.get_targets("M 33", detail="summary").frames == []
    assert len(service.get_targets("M 33").frames) == 2
    assert service.get_targets("M 99", detail="summary") is None


def test_an_unknown_detail_is_refused() -> None:
    """Only ``full`` and ``summary`` are offered."""
    with pytest.raises(InvalidArgumentError, match="detail"):
        _service_with(_target("M 33")).get_targets(detail="frames")


def test_the_file_list_sends_each_frames_focal_length() -> None:
    """Each file carries its focal length as a float, or None if unknown."""
    target = _target("M 27")
    target.frames = [
        FrameRecord(path="/lens.fits", focalLengthMm=300.0),
        FrameRecord(path="/scope.fits", focalLengthMm=405.2),
        FrameRecord(path="/unknown.fits"),
    ]
    files = _service_with(target).get_file_list("M 27")["files"]

    assert [file["focalLengthMm"] for file in files] == [300.0, 405.2, None]
    assert all(value is None or type(value) is float for value in (file["focalLengthMm"] for file in files))


def test_file_list_reports_only_stacks_that_exist(tmp_path: Path) -> None:
    """A missing stack is left out; a moved one is found."""
    moved = tmp_path / "stacks" / "lights" / "Mars" / "Mars_SPEC_Stacked.fits"
    moved.parent.mkdir(parents=True)
    moved.write_text("x")
    target = _target("Mars")
    target.stacks = target.model_validate({
        "stacks": [
            {
                "configurationKey": "ZWO@405mm",
                "filter": "Star Analyzer 200",
                "stackedImage": str(tmp_path / "lights" / "Mars" / "Mars_SPEC_Stacked.fits"),
            },
            {
                "configurationKey": "ZWO@405mm",
                "filter": "Luminance",
                "stackedImage": str(tmp_path / "lights" / "Mars" / "Mars_L_Stacked.fits"),
            },
        ],
    }).stacks
    service = _service_with(target)
    service.config = MagicMock()
    service.config.get_stacks_path.return_value = str(tmp_path / "stacks")
    service.get_targets = lambda target_id: target

    result = service.get_file_list("Mars")

    assert [stack["stackedImage"] for stack in result["stacks"]] == [str(moved)]
    assert "stackedImage" not in result
    assert "stackedSpectralTarget" not in result
    assert "stackConfiguration" not in result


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
                "configurationKey": "Nikon@300mm",
                "camera": "Nikon D5300",
                "focalLengthMm": 300.0,
                "framesStacked": 40,
                "stackedImage": str(nikon_stack),
            },
            {
                "configurationKey": "Nikon@405mm",
                "camera": "Nikon D5300",
                "focalLengthMm": 405.0,
                "stackedImage": str(tmp_path / "missing.fits"),
            },
            {
                "configurationKey": "ZWO@405mm",
                "configurationId": "zwo-405",
                "camera": "ZWO ASI 533MM Pro",
                "focalLengthMm": 405.2,
                "framesStacked": 90,
                "filter": "Luminance",
                "stackedImage": str(asi_stack),
            },
        ],
    }).stacks

    stacks = _service_with(target).get_file_list("M 27")["stacks"]

    # Neither has a stacking time, so the one recorded later comes first.
    assert [stack["configurationKey"] for stack in stacks] == ["ZWO@405mm", "Nikon@300mm"]
    assert stacks[0] == {
        "configurationKey": "ZWO@405mm",
        "configurationId": "zwo-405",
        "camera": "ZWO ASI 533MM Pro",
        "focalLengthMm": 405,
        "filter": "Luminance",
        "framesStacked": 90,
        "stackedImage": str(asi_stack),
        "isSpectrum": False,
        "createdAt": None,
        "isDefaultConfiguration": False,
    }
    assert stacks[1]["stackedImage"] == str(nikon_stack)
    assert "isMain" not in stacks[1]


def test_file_list_includes_the_spectral_stacks_and_says_which_they_are(tmp_path: Path) -> None:
    """A spectrum is listed with the images, marked by its filter."""
    image = tmp_path / "M27_L.fits"
    spectrum = tmp_path / "M27_SPEC.fits"
    image.write_text("x")
    spectrum.write_text("x")
    target = _target("M 27")
    target.stacks = target.model_validate({
        "stacks": [
            {"configurationKey": "ZWO@405mm", "filter": "Luminance", "stackedImage": str(image)},
            {"configurationKey": "ZWO@405mm", "filter": "Star Analyzer 200", "stackedImage": str(spectrum)},
        ],
    }).stacks

    stacks = _service_with(target).get_file_list("M 27")["stacks"]

    assert {stack["stackedImage"]: stack["isSpectrum"] for stack in stacks} == {
        str(image): False,
        str(spectrum): True,
    }
