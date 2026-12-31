"""Tests of the File Browser's frame statuses and the Put back call.

`TargetService.get_frame_statuses` looks the target up with the shared
resolver and passes it to the library's
frame-status rule (`targets.frames.get_statuses`, tested in the library, which
finds the newest stack file itself) and passes its answer through.
`put_back_frames` moves chosen set-aside frames back through the library.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from astrometricslib import FilterType, FrameRecord, Target
from astrometricslib.exceptions import NotFoundError
from astrometricslib.models.target import FrameCapture
from backend.public_interface import RPC_METHODS
from backend.routers.rpc_router import rpc_registry
from backend.services.data.target_service import TargetService
from backend.services.subject_resolver import SubjectResolver
from backend.tests.equipment_stand_in import make_configuration


def _service() -> TargetService:
    """Build a service whose library is a stand-in.

    Returns
    -------
    service : `TargetService`
        A service with a mocked library that holds every target but "Nope".
    """
    service = TargetService.__new__(TargetService)
    service.astrometrics = MagicMock()
    service.astrometrics.targets.get.side_effect = lambda target_id: (
        None if target_id == "Nope" else Target(id=target_id)
    )
    service.subjects = SubjectResolver(service.astrometrics)
    service.astrometrics.targets.frames.get_statuses.return_value.model_dump.return_value = {"frames": []}
    return service


def test_the_library_rule_gets_only_the_target() -> None:
    """The library finds the newest stack; the service sends the target."""
    service = _service()

    service.get_frame_statuses("M 1")

    service.astrometrics.targets.frames.get_statuses.assert_called_once_with(Target(id="M 1"))
    service.astrometrics.targets.frames.get_statuses.return_value.model_dump.assert_called_once_with()


def test_the_live_check_speaks_for_pictures_that_no_stack_has() -> None:
    """A problem it found is named until a stack judges the picture."""
    service = _service()
    frames = [FrameRecord(path=f"/{name}.fits") for name in ("cloud", "good", "stacked")]
    for frame, verdict in zip(frames, ("clouded", "good", "trailed"), strict=True):
        frame.quality.verdict = verdict
    service.astrometrics.targets.get.side_effect = lambda target_id: Target(id=target_id, frames=frames)
    statuses = service.astrometrics.targets.frames.get_statuses
    statuses.return_value.model_dump.return_value = {
        "frames": [
            {"path": "/cloud.fits", "state": "not_stacked"},
            {"path": "/good.fits", "state": "not_stacked"},
            {"path": "/stacked.fits", "state": "included"},
        ]
    }

    assert service.get_frame_statuses("M 1")["live_verdicts"] == {"/cloud.fits": "clouded"}


def test_the_offset_of_the_set_aside_pictures_is_told() -> None:
    """The library's statuses hold none, and an unknown one is left out."""
    service = _service()
    listed = [{"path": f"/_excluded/{name}.fits", "state": "set_aside"} for name in ("a", "b")]
    statuses = service.astrometrics.targets.frames.get_statuses
    statuses.return_value.model_dump.return_value = {"frames": listed}
    service.astrometrics.targets.frames.query.return_value = SimpleNamespace(
        items=[
            FrameRecord(path="/_excluded/a.fits", capture=FrameCapture(offset=10)),
            FrameRecord(path="/_excluded/b.fits"),
        ]
    )

    assert service.get_frame_statuses("M 1")["set_aside_offsets"] == {"/_excluded/a.fits": 10}


def test_an_unknown_target_is_the_librarys_not_found_error() -> None:
    """A target that is not there is a `NotFoundError` reported as an error."""
    service = _service()

    with pytest.raises(NotFoundError, match="Nope") as raised:
        service.get_frame_statuses("Nope")
    assert raised.value.report == "error"
    service.astrometrics.targets.frames.get_statuses.assert_not_called()


def test_put_back_goes_through_the_library_and_reports_what_moved() -> None:
    """The service gives the library the excluded frames of those paths."""
    service = _service()
    excluded = [FrameRecord(path=f"/frames/lights/M 1/_excluded/{name}.fits") for name in ("b", "c")]
    service.astrometrics.targets.frames.query.return_value = excluded
    service.astrometrics.targets.frames.restore.return_value = [FrameRecord(path="/frames/lights/M 1/c.fits")]

    result = service.put_back_frames("M 1", ["/frames/lights/M 1/_excluded/c.fits"])

    assert result == {"restored": ["/frames/lights/M 1/c.fits"]}
    service.astrometrics.targets.frames.restore.assert_called_once_with(excluded[1:])


def test_the_two_calls_are_declared_and_wired() -> None:
    """Both RPC names are public and reach the target service."""
    for method, handler in (
        ("target:get_frame_statuses", "get_frame_statuses"),
        ("target:put_back_frames", "put_back_frames"),
    ):
        assert method in RPC_METHODS
        assert rpc_registry._handlers[method] == ("target_service", handler)


MADE = datetime(2026, 11, 25, 3, 0, tzinfo=UTC)
"""When the stacks of the two-camera target were made."""

_ZWO = ("ZWO ASI 533MM Pro", 405.0, "zwo")
_NIKON = ("Nikon DSLR DSC D5300", 300.0, "nikon")


def _picture(name: str, setup: tuple[str, float, str], filter_name: str, hours: float = -1) -> FrameRecord:
    """Make one picture of the two-camera target.

    Parameters
    ----------
    name : `str`
        The file name without its ending.
    setup : `tuple`
        The camera, the focal length and the configuration id.
    filter_name : `str`
        The filter.
    hours : `float`, optional
        When it was taken, in hours from the making of the stacks. A negative
        number is before.

    Returns
    -------
    picture : `FrameRecord`
        The picture's record.
    """
    camera, focal_length, configuration_id = setup
    capture = FrameCapture(
        camera=camera,
        focal_length_mm=focal_length,
        filter=FilterType(filter_name),
        started_at=MADE + timedelta(hours=hours),
    )
    return FrameRecord(path=f"/lights/M 1/{name}.fits", configuration_id=configuration_id, capture=capture)


def _two_camera_service(*, weighed: bool = True, job: dict[str, Any] | None = None) -> TargetService:
    """Build a service for a target with two cameras and two filters.

    Three stacks: ZWO luminance, ZWO red and the Nikon. Of the ZWO luminance
    pictures, ``l3`` was taken before its stack but is not in it, and ``l4``
    was taken after. No stack holds the ZWO H-alpha picture. Four pictures are
    set aside, without a configuration id, as the library gives them.

    Parameters
    ----------
    weighed : `bool`, optional
        Whether the runs stored a weight for each picture they stacked.
    job : `dict`, optional
        What the job of the luminance stack kept.

    Returns
    -------
    service : `TargetService`
        A service whose library is a stand-in.
    """
    frames = [
        _picture("l1", _ZWO, "Luminance"),
        _picture("l2", _ZWO, "Luminance"),
        _picture("l3", _ZWO, "Luminance"),
        _picture("l4", _ZWO, "Luminance", hours=2),
        _picture("r1", _ZWO, "R"),
        _picture("n1", _NIKON, "None"),
        _picture("n2", _NIKON, "None"),
        _picture("h1", _ZWO, "Ha"),
    ]
    frames[3].quality.verdict = "clouded"
    set_aside = [
        _picture("cloud_zwo_l", ("ZWO ASI533MM Pro", 405.2, None), "Luminance"),
        _picture("cloud_zwo_r", ("ZWO ASI533MM Pro", 405.0, None), "R"),
        _picture("cloud_nikon", ("Nikon DSLR DSC D5300", 300.0, None), "None"),
        _picture("cloud_other_optic", ("ZWO ASI 533MM Pro", 300.0, None), "Luminance"),
    ]
    stacks = {
        "M_1_L.fits": ("zwo", "Luminance", ["l1", "l2"]),
        "M_1_R.fits": ("zwo", "R", ["r1"]),
        "M_1_NONE.fits": ("nikon", "None", ["n1", "n2"]),
    }
    target = SimpleNamespace(
        id="M 1",
        frames=frames,
        stacks=[
            SimpleNamespace(
                stacked_image=f"/stacks/M 1/{name}",
                configuration_id=configuration_id,
                filter=FilterType(filter_name),
                created_at=MADE,
                frames_stacked=len(members),
                job_id="job-l" if name == "M_1_L.fits" else None,
            )
            for name, (configuration_id, filter_name, members) in stacks.items()
        ],
    )

    def query(*, metric: str, level: str, target: Any) -> SimpleNamespace:
        """Give the stored rows: a count for each stack, a weight per member.

        Returns
        -------
        page : `SimpleNamespace`
            The rows as ``items``.
        """
        rows = [
            SimpleNamespace(run_id=name, subject=SimpleNamespace(subject_id=f"M 1/{subject}"))
            for name, (_, _, members) in (stacks.items() if weighed else ())
            for subject in ([name] if level == "stack" else [f"{member}.fits" for member in members])
        ]
        return SimpleNamespace(items=rows)

    report = {
        "stacked_at": MADE.timestamp(),
        "frames": [
            {"path": frame.path, "state": "included", "reason": "", "elongation": None} for frame in frames
        ]
        + [{"path": record.path, "state": "set_aside"} for record in set_aside],
    }
    report["frames"][1] = {**report["frames"][1], "elongation": 1.3}
    report["frames"][3]["state"] = "not_stacked"
    service = TargetService.__new__(TargetService)
    service.astrometrics = SimpleNamespace(
        config=None,
        jobs=SimpleNamespace(get=lambda job_id: SimpleNamespace(output_metrics=job)),
        quality=SimpleNamespace(records=SimpleNamespace(query=query)),
        equipment=SimpleNamespace(
            query=lambda: [
                make_configuration("zwo", _ZWO[0], _ZWO[1]),
                make_configuration("nikon", _NIKON[0], _NIKON[1]),
            ]
        ),
        targets=SimpleNamespace(
            get=lambda target_id: target,
            frames=SimpleNamespace(
                get_statuses=lambda of: SimpleNamespace(model_dump=lambda: report),
                query=lambda of, status: SimpleNamespace(items=set_aside),
            ),
        ),
    )
    service.subjects = SubjectResolver(service.astrometrics)
    service._existing_stack_path = lambda recorded: recorded
    return service


def _name(path: str) -> str:
    """Give a picture's file name without its ending.

    Returns
    -------
    name : `str`
        For example ``"l1"``.
    """
    return path.rsplit("/", 1)[-1][:-5]


def _states(answer: dict[str, Any], stack: str) -> dict[str, str]:
    """Name the pictures of one stack and what it made of each.

    Returns
    -------
    states : `dict` [`str`, `str`]
        The state by file name without its ending.
    """
    pictures = answer["stack_pictures"][f"/stacks/M 1/{stack}"]
    return {_name(path): picture["state"] for path, picture in pictures.items()}


def test_each_stack_names_only_the_pictures_of_its_camera_optic_and_filter() -> None:
    """A stack's list leaves out the other camera, optic and filters."""
    answer = _two_camera_service().get_frame_statuses("M 1")

    assert _states(answer, "M_1_L.fits") == {
        "l1": "included",
        "l2": "included",
        "l3": "not_stacked",
        "l4": "not_stacked",
        "cloud_zwo_l": "set_aside",
    }
    assert _states(answer, "M_1_R.fits") == {"r1": "included", "cloud_zwo_r": "set_aside"}
    assert _states(answer, "M_1_NONE.fits") == {
        "n1": "included",
        "n2": "included",
        "cloud_nikon": "set_aside",
    }


def test_each_picture_is_judged_by_the_stack_of_its_own_setup() -> None:
    """A newer stack of another camera or filter does not take it in."""
    answer = _two_camera_service().get_frame_statuses("M 1")

    states = {_name(frame["path"]): frame["state"] for frame in answer["frames"]}
    assert states == {
        "l1": "included",
        "l2": "included",
        "l3": "not_stacked",
        "l4": "not_stacked",
        "r1": "included",
        "n1": "included",
        "n2": "included",
        "h1": "not_stacked",
        "cloud_zwo_l": "set_aside",
        "cloud_zwo_r": "set_aside",
        "cloud_nikon": "set_aside",
        "cloud_other_optic": "set_aside",
    }
    # The measured elongation is passed on as the library gives it.
    assert {_name(f["path"]): f["elongation"] for f in answer["frames"] if f.get("elongation")} == {"l2": 1.3}
    assert answer["live_verdicts"] == {"/lights/M 1/l4.fits": "clouded"}


@pytest.mark.parametrize(
    ("job", "state", "reason"),
    [
        (
            {"frames_left_out": [{"path": "/lights/M 1/l3.fits", "reason": "too few stars"}]},
            "left_out",
            "too few stars",
        ),
        ({"frames_submitted": 3, "frames_stacked": 2, "frames_left_out": []}, "left_out", ""),
        ({"frames_submitted": 2, "frames_stacked": 2, "frames_left_out": []}, "not_stacked", ""),
        ({"frames_submitted": 3, "frames_stacked": 9, "frames_left_out": []}, "not_stacked", ""),
    ],
)
def test_a_picture_the_stacking_run_dropped_is_left_out(job: dict[str, Any], state: str, reason: str) -> None:
    """The job names it, or its count of given pictures shows it."""
    answer = _two_camera_service(job=job).get_frame_statuses("M 1")

    assert answer["stack_pictures"]["/stacks/M 1/M_1_L.fits"]["/lights/M 1/l3.fits"] == {
        "state": state,
        "reason": reason,
    }
    assert answer["frames"][2]["state"] == state
    assert _states(answer, "M_1_L.fits")["l4"] == "not_stacked"


def test_a_stack_without_weights_counts_the_pictures_taken_before_it() -> None:
    """An old stack or a spectrum stored no list of its pictures."""
    answer = _two_camera_service(weighed=False).get_frame_statuses("M 1")

    assert _states(answer, "M_1_L.fits")["l3"] == "included"
    assert _states(answer, "M_1_L.fits")["l4"] == "not_stacked"
