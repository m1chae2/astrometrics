"""Purpose: Pin the public surface of wayfindinglib and its sub-APIs.

Description: `Wayfinder` is the only door into this library that code
outside it should use. `observatory` holds the status and six groups named by
topic, `planning` four objects, `review` five, and `execution` is a single
class. Renaming, adding or removing a public name is a change to the
library's contract with the backend, the MCP servers and the UI, so it must
be a deliberate edit to the lists below rather than a side effect of moving
code. The tests also check that every export resolves and that the argument
guards work: `SkyPosition` checks its ranges, and
`observatory.remote.query_folders` and `query_files` refuse a bad kind and
tell an offline computer from a missing folder.

The last test checks every public method of `Wayfinder` against the public
API design rules, with the rule code shared from
`astrometricslib._internal.public_api_rules`. Known departures are listed in
`public_api_rules_baseline.txt` next to this file; a new departure fails, and
so does a listed one that no longer occurs.
"""

import importlib
from pathlib import Path

import pytest
from pydantic import ValidationError

import wayfindinglib
from astrometricslib import AppConfiguration, SkyPosition
from astrometricslib._internal.public_api_rules import baseline_problems, find_violations, walk_public_api
from astrometricslib.exceptions import ExternalServiceError, InvalidArgumentError, NotFoundError
from wayfindinglib import ObservationExecution, ObservationPlanning, ObservationReview
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.observatory.internal_calls import InternalCalls
from wayfindinglib.drivers.butler import DiskButler

BASELINE = Path(__file__).with_name("public_api_rules_baseline.txt")
"""Known departures from the public API design rules, emptied by issue #206."""

EXPECTED_EXPORTS = frozenset({
    "ChecklistItem",
    "DitherConfig",
    "ExposureRequest",
    "Framing",
    "HorizonZone",
    "MosaicPanel",
    "QueueRequest",
    "ObservationExecution",
    "ObservationPackage",
    "ObservationPlanning",
    "ObservationReview",
    "ObservationSession",
    "Wayfinder",
})
"""What `from wayfindinglib import ...` offers."""

EXPECTED_MODULE_NAMES = {
    "wayfindinglib.drivers": frozenset({
        "PHD2Client",
        "PHD2Session",
    }),
    "wayfindinglib.exceptions": frozenset({
        "PlanRevisionConflictError",
        "UnsafeMotionError",
        "UnsafeMotionReason",
    }),
    "wayfindinglib.logs": frozenset({
        "FrameEndDetector",
        "SavedCapture",
        "ekos_utc_offset_hours",
        "read_ekos_captures",
    }),
    "wayfindinglib.reports": frozenset({
        "DepthGoalState",
        "DepthLevel",
        "PackageStatus",
        "RunState",
    }),
}
"""Names each public module of wayfindinglib offers (its `__all__`)."""

PLANNING_MEMBERS = frozenset({"sessions", "packages", "sky", "catalogs"})
"""The four objects of `ObservationPlanning`; it has no methods of its own."""

PLANNING_OBJECTS = {
    "sessions": frozenset({"get", "query", "create", "add", "remove", "update"}),
    "packages": frozenset({
        "get",
        "get_for_target",
        "query",
        "query_suggestion_log",
        "create",
        "update",
        "restore",
        "delete",
        "record_suggestions",
        "get_depth_goal",
        "set_depth_goal",
        "create_mosaic",
    }),
    "sky": frozenset({"get_visibility", "get_tonight_advice", "get_panels"}),
    "catalogs": frozenset({
        "query",
        "query_sources",
        "predict_deep_catalog",
        "record_deep_catalog",
    }),
}
"""Each object of `ObservationPlanning` and its public members."""

EXECUTION_MEMBERS = frozenset({
    "run",
    "abort",
    "reconcile",
    "create_recorder",
})
"""The public members of `ObservationExecution`."""

REVIEW_MEMBERS = frozenset({"nights", "targets", "guiding", "performance", "alignment"})
"""The public members of `ObservationReview`: its five objects."""

REVIEW_CHILDREN = {
    "nights": {
        "query",
        "get",
        "get_target_changes",
        "get_capture",
        "get_sky_coverage",
        "get_recurring_issues",
        "query_ekos_sessions",
        "get_ekos_session",
        "get_live_status",
    },
    "targets": {"get_report", "get_result", "get_star_shapes", "get_frame_guiding"},
    "guiding": {"get_night", "query_runs", "measure_spectrum", "record_spectrum", "measure_unguided_error"},
    "performance": {"get_envelope", "predict_sky_rate", "measure_focus_temperature"},
    "alignment": {"query", "query_nights", "get_pointing_model", "get_polar_alignment"},
}


OBSERVATORY_GROUPS = {
    "mount": {"slew", "move", "stop", "park", "unpark", "set_tracking", "set_slew_rate"},
    "imaging": {"capture", "stop", "set_filter", "move_focuser"},
    "guiding": {"start", "stop", "capture"},
    "safety": {"set_mode"},
    "equipment": {"connect", "get_settings", "update_settings", "set_device_property"},
    "remote": {"query_folders", "query_files", "download_frames", "download_logs"},
}
"""Each group of `Wayfinder.observatory` and its public members."""

OBSERVATORY_MEMBERS = frozenset({"get_status", *OBSERVATORY_GROUPS})
"""The public members of `Wayfinder.observatory` itself."""

WAYFINDER_METHODS = frozenset({"close"})
"""The methods of `Wayfinder` itself."""

INTERNAL_CALLS = frozenset({
    "create_focus_model",
    "create_guider_calibration",
    "measure_focus_temperature",
    "measure_spectrum",
    "measure_unguided_error",
    "predict_sky_rate",
    "query_focus_models",
    "query_guider_calibrations",
})
"""The calls of ``wayfinder._internal``, which only the simulator may use
(`astrometricslib/test/test_public_surface.py` checks that nobody else
does)."""


def _public_names(instance: object) -> set[str]:
    """Return the public attribute names of an object and its class.

    Parameters
    ----------
    instance : `object`
        The object to inspect.

    Returns
    -------
    names : `set` [`str`]
        Every name without a leading underscore.
    """
    return {name for name in dir(instance) if not name.startswith("_")}


@pytest.fixture
def observatory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Observatory:
    """Build an `Observatory` over an isolated configuration.

    Returns
    -------
    observatory : `Observatory`
        Backed by a temporary configuration and butler.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return Observatory(config=config, butler=DiskButler(app_config=config))


def test_the_package_exports_exactly_the_expected_names() -> None:
    """`__all__` matches the pinned list, and every name resolves."""
    assert set(wayfindinglib.__all__) == EXPECTED_EXPORTS
    for name in EXPECTED_EXPORTS:
        assert getattr(wayfindinglib, name) is not None, name


def test_planning_offers_exactly_its_pinned_members(observatory: Observatory) -> None:
    """`ObservationPlanning` holds four objects with their pinned methods."""
    planning = ObservationPlanning(observatory._context.config, observatory._context.butler)
    assert _public_names(planning) == PLANNING_MEMBERS
    for name, members in PLANNING_OBJECTS.items():
        assert _public_names(getattr(planning, name)) == members, name


def test_execution_offers_exactly_its_pinned_members() -> None:
    """`ObservationExecution` offers exactly the pinned methods."""
    assert _public_names(ObservationExecution) == EXECUTION_MEMBERS


def test_review_offers_exactly_its_pinned_members(observatory: Observatory) -> None:
    """`ObservationReview` offers exactly the pinned methods."""
    assert _public_names(ObservationReview(observatory)) == REVIEW_MEMBERS


@pytest.mark.parametrize("child", sorted(REVIEW_CHILDREN))
def test_each_review_object_offers_exactly_its_pinned_members(observatory: Observatory, child: str) -> None:
    """A review object's public members match the pinned list."""
    assert _public_names(getattr(ObservationReview(observatory), child)) == REVIEW_CHILDREN[child]


def test_review_shares_the_context_of_control(observatory: Observatory) -> None:
    """Review and its objects share control's context, not control."""
    review = ObservationReview(observatory)
    assert review._context is observatory._context
    assert observatory not in vars(review).values()
    for child in REVIEW_CHILDREN:
        assert getattr(review, child)._context is observatory._context, child


def test_no_background_job_can_skip_registering_a_job() -> None:
    """No `@background_job` method of planning takes a `register_job` switch.

    Every pipeline run records a job, whoever starts it.
    """
    import inspect

    from wayfindinglib.api.planning.catalogs import PlanningCatalogs
    from wayfindinglib.api.planning.packages import PlanningPackages

    for owner in (PlanningCatalogs, PlanningPackages):
        for name in dir(owner):
            method = getattr(owner, name)
            if getattr(method, "__background_job_type__", None) is not None:
                assert "register_job" not in inspect.signature(method).parameters, name


def test_the_observatory_offers_only_its_status_and_its_groups(observatory: Observatory) -> None:
    """The root offers `get_status` and the six groups."""
    assert _public_names(observatory) == OBSERVATORY_MEMBERS


def test_the_wayfinder_itself_only_closes() -> None:
    """The entry point has one method; everything else is in its groups."""
    assert {name for name in vars(wayfindinglib.Wayfinder) if not name.startswith("_")} == WAYFINDER_METHODS


def test_the_internal_calls_are_pinned(observatory: Observatory) -> None:
    """The simulator's calls are these eight and no more."""
    assert _public_names(InternalCalls(observatory._context)) == INTERNAL_CALLS


@pytest.mark.parametrize("child", sorted(OBSERVATORY_GROUPS))
def test_each_child_offers_exactly_its_pinned_members(observatory: Observatory, child: str) -> None:
    """A child's public members match the pinned list."""
    assert _public_names(getattr(observatory, child)) == OBSERVATORY_GROUPS[child]


def test_children_hold_the_shared_context_not_control(observatory: Observatory) -> None:
    """Every group shares one context and holds no reference to its root."""
    for child in OBSERVATORY_GROUPS:
        instance = getattr(observatory, child)
        assert instance._context is observatory._context, child
        assert observatory not in vars(instance).values(), child


def test_setting_a_driver_on_control_reaches_every_child(observatory: Observatory) -> None:
    """Injecting a driver on the root updates the shared context."""
    marker = object()
    observatory._mount_driver = marker
    assert observatory._context.mount_driver is marker
    assert observatory._mount_driver is marker


def test_sky_position_checks_its_ranges_and_converts_to_hours() -> None:
    """A position keeps degrees, gives hours, and refuses bad values."""
    position = SkyPosition(ra_deg=150.0, dec_deg=-20.0)
    assert position.ra_hours == pytest.approx(10.0)
    assert SkyPosition.model_validate({"ra_deg": 150.0, "dec_deg": -20.0}) == position
    assert position.model_dump() == {"ra_deg": 150.0, "dec_deg": -20.0}
    with pytest.raises(ValidationError):
        SkyPosition(ra_deg=360.0, dec_deg=0.0)
    with pytest.raises(ValidationError):
        SkyPosition(ra_deg=0.0, dec_deg=91.0)


def test_remote_query_folders_refuses_an_unknown_kind(observatory: Observatory) -> None:
    """`observatory.remote.query_folders` names the kinds it knows."""
    with pytest.raises(InvalidArgumentError, match="kind must be one of"):
        observatory.remote.query_folders(kind="everything")


@pytest.mark.parametrize(
    ("is_reachable", "error_type", "message"),
    [
        (False, ExternalServiceError, "not reachable"),
        (True, NotFoundError, "No folder named"),
    ],
)
def test_remote_query_files_tells_unreachable_from_missing_folder(
    observatory: Observatory,
    monkeypatch: pytest.MonkeyPatch,
    is_reachable: bool,
    error_type: type[Exception],
    message: str,
) -> None:
    """An unlisted folder is reported as offline or as absent, as it is."""
    from wayfindinglib.tasks.control_tasks import remote_transfer_tasks as tasks

    monkeypatch.setattr(tasks, "list_remote_targets", lambda context: [])
    monkeypatch.setattr(tasks, "matching_remote_folder", lambda context, name, folders: None)
    monkeypatch.setattr(tasks, "check_remote_connection", lambda context: is_reachable)
    with pytest.raises(error_type, match=message) as raised:
        observatory.remote.query_files("NGC 7331")
    if not is_reachable:
        assert raised.value.report == "status"


def test_each_public_module_offers_exactly_its_pinned_names() -> None:
    """Verify each public module's `__all__` is exactly its pinned set."""
    for module_name, expected in EXPECTED_MODULE_NAMES.items():
        module = importlib.import_module(module_name)
        actual = frozenset(module.__all__)
        assert not actual - expected, f"{module_name} offers new name(s): {sorted(actual - expected)}"
        assert not expected - actual, f"{module_name} lost name(s): {sorted(expected - actual)}"
        assert all(hasattr(module, name) for name in actual), module_name


def test_public_methods_follow_the_design_rules_or_are_in_the_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every departure from the rules is listed; every listed one occurs."""
    from unittest.mock import MagicMock

    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    wayfinder = wayfindinglib.Wayfinder(config, astrometrics=MagicMock(), simulated=True)
    try:
        methods, objects = walk_public_api(
            wayfinder, "wayfinder", lambda value: type(value).__module__.startswith("wayfindinglib.api.")
        )
    finally:
        wayfinder.close()
    assert len(methods) > 50, "the walk from the root object found too few public methods"
    problems = baseline_problems(
        find_violations(methods, objects, fold_exempt_parents=("wayfinder.observatory",)), BASELINE
    )
    assert not problems, "\n\n".join(problems)
