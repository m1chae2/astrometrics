"""Purpose: Tests of the file list the Image Processing screen reads.

Description: ``target:get_files`` lists every stack of a target (images and
spectra) with its configuration, filter, time and whether it is a spectrum,
newest first. These tests check the list, the grating test by the
configuration's filters, the default-configuration flag, and that no field of
the old main stack is sent.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from astrometricslib import FrameRecord, Target
from astrometricslib.models.quality.quality_summary import StackingPipelineQualityMetrics, StackQualitySummary
from astrometricslib.models.target import Stack
from backend.services.data.target_service import TargetService
from backend.tests.equipment_stand_in import make_configuration

_MADE = datetime(2026, 12, 1, 22, 0, tzinfo=UTC)


def _service(
    target: Target, default_id: str | None = None, configurations: list | None = None
) -> TargetService:
    """Build a TargetService whose library holds ``target``.

    Parameters
    ----------
    target : `Target`
        The target the fake library knows.
    default_id : `str`, optional
        The id of the default observatory configuration.
    configurations : `list`, optional
        The stored configurations the library reports.

    Returns
    -------
    service : `TargetService`
        A service with a mocked library whose stack files all exist.
    """
    service = TargetService.__new__(TargetService)
    service.astrometrics = MagicMock()
    service.astrometrics.targets.get.return_value = target
    service.astrometrics.observatories.configurations.query.return_value = configurations or [
        make_configuration("zwo", "ZWO ASI 533MM Pro", 405.0)
    ]
    default = None if default_id is None else SimpleNamespace(id=default_id)
    service.astrometrics.observatories.configurations.get_default.return_value = default
    service._existing_stack_path = lambda recorded: recorded or None  # type: ignore[method-assign]
    return service


def _stack(
    path: str, filter_name: str, made_at: datetime | None, configuration_id: str | None = "zwo"
) -> Stack:
    """Build a stack entry.

    Parameters
    ----------
    path : `str`
        The stacked file.
    filter_name : `str`
        The filter of its frames.
    made_at : `datetime` or `None`
        The ``created_at`` of its stacking summary, or `None` for none.
    configuration_id : `str`, optional
        The observatory configuration the stack was made with.

    Returns
    -------
    stack : `Stack`
        The entry.
    """
    stack = Stack(configuration_id=configuration_id, filter=filter_name, stacked_image=path)
    if made_at is not None:
        stack.quality.stacking = StackQualitySummary(
            target_id="M 27",
            created_at=made_at,
            stacking_metrics=StackingPipelineQualityMetrics(
                is_spectral=False, frames_submitted=20, frames_stacked=12
            ),
        )
    return stack


def test_the_file_list_names_every_stack_newest_first_with_its_kind(tmp_path: Path) -> None:
    """Two filters on one setup are two entries; a grating is a spectrum."""
    target = Target(id="M 27", frames=[FrameRecord(path=str(tmp_path / "a.fits"))])
    target.stacks = [
        _stack("/s/L.fits", "Luminance", _MADE),
        _stack("/s/R.fits", "Red", _MADE + timedelta(hours=2)),
        _stack("/s/SPEC.fits", "Star Analyzer 200", _MADE + timedelta(hours=1)),
    ]

    listing = _service(target, default_id="zwo").get_file_list("M 27")

    stacks = listing["stacks"]
    assert [stack["stackedImage"] for stack in stacks] == ["/s/R.fits", "/s/SPEC.fits", "/s/L.fits"]
    assert [stack["filter"] for stack in stacks] == ["Red", "Star Analyzer 200", "Luminance"]
    assert [stack["isSpectrum"] for stack in stacks] == [False, True, False]
    assert stacks[0]["focalLengthMm"] == 405
    assert stacks[0]["framesStacked"] == 12
    assert stacks[0]["createdAt"] == (_MADE + timedelta(hours=2)).isoformat()
    assert {stack["isDefaultConfiguration"] for stack in stacks} == {True}


def test_the_file_list_sends_nothing_from_the_old_main_stack() -> None:
    """The payload has files, the exposure total and stacks only."""
    target = Target.model_validate({"id": "M 27", "stacking": {"stackedImage": "/s/old_main.fits"}})
    target.stacks = [_stack("/s/L.fits", "Luminance", _MADE)]

    listing = _service(target).get_file_list("M 27")

    assert set(listing) == {"files", "totalExposure", "stacks"}
    assert [stack["stackedImage"] for stack in listing["stacks"]] == ["/s/L.fits"]
    assert "isMain" not in listing["stacks"][0]


def test_only_stacks_of_the_default_configuration_are_flagged() -> None:
    """The flag follows the configuration id; no default flags none."""
    target = Target(id="M 27")
    target.stacks = [
        _stack("/s/a.fits", "Luminance", _MADE, configuration_id="zwo"),
        _stack("/s/b.fits", "Luminance", _MADE + timedelta(hours=1), configuration_id="nikon"),
    ]

    flagged = {
        s["stackedImage"]: s["isDefaultConfiguration"]
        for s in _service(target, "nikon").get_file_list("M 27")["stacks"]
    }
    assert flagged == {"/s/a.fits": False, "/s/b.fits": True}
    none = _service(target, None).get_file_list("M 27")["stacks"]
    assert [s["isDefaultConfiguration"] for s in none] == [False, False]


def test_a_filter_the_configuration_marks_as_a_grating_makes_a_spectrum() -> None:
    """The configuration's filters decide, not the filter's name."""
    target = Target(id="M 27")
    target.stacks = [_stack("/s/grating.fits", "Luminance", _MADE)]
    configuration = make_configuration("zwo", "ZWO ASI 533MM Pro", 405.0)
    configuration.filters = [SimpleNamespace(name="Luminance", grating=True)]

    stack = _service(target, "zwo", [configuration]).get_file_list("M 27")["stacks"][0]

    assert stack["isSpectrum"] is True


def test_a_stack_whose_file_is_gone_and_a_stack_with_no_time_are_handled() -> None:
    """A missing file is left out, and a stack with no summary sorts last."""
    target = Target(id="M 27")
    target.stacks = [
        _stack("/s/undated.fits", "Green", None),
        _stack("/s/gone.fits", "Red", _MADE),
        _stack("/s/L.fits", "Luminance", _MADE),
    ]
    service = _service(target)
    service._existing_stack_path = lambda recorded: None if "gone" in recorded else recorded  # type: ignore[method-assign]

    stacks = service.get_file_list("M 27")["stacks"]

    assert [stack["stackedImage"] for stack in stacks] == ["/s/L.fits", "/s/undated.fits"]
    assert stacks[1]["createdAt"] is None
    assert stacks[1]["framesStacked"] is None


def test_the_target_list_names_each_stack_file_and_no_main_stack() -> None:
    """The light target list names each stack file, not a main stack."""
    target = Target.model_validate({"id": "M 27", "stacking": {"stackedImage": "/s/old_main.fits"}})
    target.stacks = [_stack("/s/L.fits", "Luminance", _MADE)]
    service = _service(target)
    service.astrometrics.targets.query.return_value = [target]

    assert service.get_all_targets_list() == [{"id": "M 27", "stacks": ["/s/L.fits"]}]
