"""Purpose: Tests for the depth goal status and the chosen level's storage.

Description: Builds the status for a target with made-up depth rows and a
made-up stack: below the goal with a time, at the goal, more frames will not
help, a best case, another setup, no depth kind, no stack and no depth. A round
trip through a real isolated butler checks the stored level and the
default. Made-up numbers only.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import AppConfiguration
from astrometricslib._internal.quality import MeasurementOrigin, QualitySubject
from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.reports import MeasurementStatus, QualityMeasurement, SubjectLevel
from wayfindinglib.analytics.result_quality.stack_frames import BEST_CASE_TEXT, StackFrames
from wayfindinglib.analytics.test.frame_library_helpers import FakeLibrary
from wayfindinglib.analytics.test.stack_forecast_helpers import made_up_stack
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.planning.depth_goal import DepthGoalState, DepthLevel
from wayfindinglib.tasks.planning_tasks import depth_goal_tasks as tasks

SURFACE_METRIC = "stacking.surface_brightness_limit_3sigma_10arcsec_mag_per_arcsec2"
POINT_METRIC = "stacking.point_source_depth_5sigma_mag"
NOISE_METRIC = "stacking.empty_aperture_noise_normalized"
NOW = datetime(2026, 10, 27, 20, 0, tzinfo=UTC)


def row(
    metric: str,
    value: float | None,
    *,
    target: str = "NGC 7331",
    version: int = 1,
    subject_id: str | None = None,
    reason: str = "",
) -> QualityMeasurement:
    """Build one stack row.

    Parameters
    ----------
    metric : `str`
        The metric.
    value : `float` or `None`
        The value, or `None` for a row that was not measured.
    target : `str`, optional
        The target.
    version : `int`, optional
        The definition version.
    subject_id : `str`, optional
        The stack's subject id.
    reason : `str`, optional
        Why the row has no value.

    Returns
    -------
    row : `QualityMeasurement`
        The row.
    """
    return QualityMeasurement(
        metric=metric,
        definition_version=version,
        subject=QualitySubject(
            level=SubjectLevel.STACK, subject_id=subject_id or f"{target}/stack", target_id=target
        ),
        status=MeasurementStatus.MEASURED if value is not None else MeasurementStatus.NOT_MEASURED,
        value=value,
        reason=reason,
        origin=MeasurementOrigin.MEASURED,
        run_id="run",
        measured_at=NOW,
        row_id=1,
    )


class StackReader:
    """Stands in for `read_stack`, and counts how often it is asked."""

    def __init__(self) -> None:
        """Start with one hour of 60 s frames whose noise is as predicted."""
        self.stack: StackFrames | None = self._made(1.0)
        self.calls = 0

    def __call__(self, *_arguments: Any) -> StackFrames | None:
        """Give the stack and count the call.

        Returns
        -------
        stack : `StackFrames` or `None`
            The stack.
        """
        self.calls += 1
        return self.stack

    def _made(self, noise_over_predicted: float | None, configuration_id: str = "setup") -> StackFrames:
        """Build the stack with a noise ratio and a setup.

        Returns
        -------
        stack : `StackFrames`
            The stack.
        """
        return made_up_stack(
            noise_over_predicted, stack_subject_id="NGC 7331/stack", configuration_id=configuration_id
        )

    def change(self, noise_over_predicted: float | None = 1.0, configuration_id: str = "setup") -> None:
        """Change the noise ratio or the setup of the stack."""
        self.stack = self._made(noise_over_predicted, configuration_id)


@pytest.fixture
def butler(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> DiskButler:
    """Build a DiskButler backed by an isolated temporary database.

    Returns
    -------
    butler : `DiskButler`
        The butler.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return DiskButler(app_config=config)


@pytest.fixture(autouse=True)
def reader(monkeypatch: pytest.MonkeyPatch) -> StackReader:
    """Give the made-up stack to every status, made with the setup in use.

    Returns
    -------
    reader : `StackReader`
        Holds the stack, for a test to change.
    """
    made = StackReader()
    monkeypatch.setattr(tasks, "read_stack", made)
    monkeypatch.setattr(tasks, "setup_in_use", lambda _library: SimpleNamespace(id="setup", name="My rig"))
    return made


STORED_TYPES = {"NGC 7331": "LIN", "M 13": "GlC", "Vega": "*"}
"""The SIMBAD types the fake library stores for the targets used here."""


def status_of(
    butler: DiskButler,
    rows: list[QualityMeasurement],
    target: str = "NGC 7331",
    object_type: str | None = None,
) -> Any:
    """Build the status of a target.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    rows : `list` [`QualityMeasurement`]
        The stored rows.
    target : `str`, optional
        The target.
    object_type : `str`, optional
        The target's stored SIMBAD type. Defaults to the one in `STORED_TYPES`,
        or none for a target not listed there.

    Returns
    -------
    status : `DepthGoalStatus`
        The status.
    """
    stored = {target: object_type or STORED_TYPES[target]} if (object_type or target in STORED_TYPES) else {}
    return tasks.build_depth_goal_status(
        target,
        astrometrics=FakeLibrary({target: []}, rows, stored),
        butler=butler,
    )


def test_below_goal_gives_the_forecast_time(butler: DiskButler) -> None:
    """A quick-look image of a galaxy needs time to reach Standard."""
    result = status_of(butler, [row(SURFACE_METRIC, 24.2)])
    assert result.state == DepthGoalState.BELOW_GOAL
    assert result.reached_level == DepthLevel.QUICK_LOOK
    assert result.level == DepthLevel.GOOD
    # The missing 0.5 mag needs 10^0.4 = 2.51 times the exposure: 91 more.
    assert result.frames_to_goal == 91
    assert result.exposure_s == pytest.approx(60.0)
    assert result.time_to_goal_s > 91 * 60.0
    assert result.message.startswith("About 1 h") and result.message.endswith("more integration needed.")
    assert not result.best_case


def test_an_unknown_floor_makes_the_time_a_best_case(butler: DiskButler, reader: StackReader) -> None:
    """The row then says "at least" and that it is the best case."""
    reader.change(noise_over_predicted=None)
    result = status_of(butler, [row(SURFACE_METRIC, 24.2)])
    assert result.best_case
    assert result.message.startswith("At least 1 h") and result.message.endswith(BEST_CASE_TEXT)


def test_a_stack_of_another_setup_gives_no_time(butler: DiskButler, reader: StackReader) -> None:
    """New frames would not go into that stack, and the row says so."""
    reader.change(configuration_id="old setup")
    result = status_of(butler, [row(SURFACE_METRIC, 24.2)])
    assert result.state == DepthGoalState.BELOW_GOAL and result.time_to_goal_s is None
    assert "not made with My rig" in result.message


def test_an_unknown_stack_gives_no_time(butler: DiskButler, reader: StackReader) -> None:
    """A depth whose stack cannot be read has no forecast."""
    reader.stack = None
    result = status_of(butler, [row(SURFACE_METRIC, 24.2)])
    assert result.time_to_goal_s is None and result.reason
    assert result.message == "The time needed could not be forecast."


def test_an_image_below_every_level_names_no_level(butler: DiskButler) -> None:
    """An image below the shallowest level gives the time and no level name."""
    result = status_of(butler, [row(SURFACE_METRIC, 22.0)])
    assert result.reached_level is None
    assert result.message.startswith("About ")


@pytest.mark.parametrize(("depth", "level"), [(24.7, DepthLevel.GOOD), (25.6, DepthLevel.DEEP)])
def test_at_the_goal_needs_no_forecast(
    butler: DiskButler, reader: StackReader, depth: float, level: DepthLevel
) -> None:
    """A depth that meets the level is done, and its own level is kept."""
    result = status_of(butler, [row(SURFACE_METRIC, depth)])
    assert result.state == DepthGoalState.REACHED
    assert result.message == "Integration goal reached."
    assert result.reached_level == level
    assert reader.calls == 0


@pytest.mark.parametrize(
    ("ratio", "start"),
    [
        (2.0, "Additional integration will reduce noise only slightly."),
        (1.4, "Additional integration helps, but"),
    ],
)
def test_more_frames_that_cannot_reach_the_goal_say_what_to_check(
    butler: DiskButler, reader: StackReader, ratio: float, start: str
) -> None:
    """A high floor stops the noise falling, or stops it short of the goal."""
    reader.change(noise_over_predicted=ratio)
    result = status_of(butler, [row(SURFACE_METRIC, 23.8)])
    assert result.state == DepthGoalState.WILL_NOT_HELP
    assert result.message.startswith(start) and result.message.endswith("Check the flats and darks.")
    assert result.time_to_goal_s is None


def test_a_cluster_uses_the_point_source_depth(butler: DiskButler) -> None:
    """M 13 is judged by the 5 sigma point-source depth."""
    rows = [row(POINT_METRIC, 19.0, target="M 13"), row(SURFACE_METRIC, 30.0, target="M 13")]
    result = status_of(butler, rows, target="M 13")
    assert result.depth_kind.value == "point_source" and result.depth_unit == "mag"
    assert result.goal_depth == pytest.approx(19.3)
    assert result.current_depth == pytest.approx(19.0)


def test_a_star_has_no_depth_goal(butler: DiskButler) -> None:
    """A star gets no goal and says why."""
    result = status_of(butler, [], target="Vega")
    assert result.state == DepthGoalState.NO_DEPTH_GOAL
    assert result.depth_kind is None and result.reason
    assert [option.goal_depth for option in result.options] == [None, None, None]


def test_an_unknown_type_uses_the_point_source_depth_and_says_so(butler: DiskButler) -> None:
    """A target with no stored type is judged by the point-source depth."""
    rows = [row(POINT_METRIC, 19.0, target="Mystery Field")]
    result = status_of(butler, rows, target="Mystery Field")
    assert result.depth_kind.value == "point_source"
    assert "object type is not known" in result.reason
    assert result.current_depth == pytest.approx(19.0)


def test_no_stack_and_no_depth(butler: DiskButler) -> None:
    """Not stacked, and stacked without a depth, read differently."""
    not_stacked = status_of(butler, [])
    assert not_stacked.state == DepthGoalState.NOT_STACKED
    assert not_stacked.message == "Stack the frames to see the depth."
    no_depth = status_of(butler, [row(NOISE_METRIC, 3e-4, version=3)])
    assert no_depth.state == DepthGoalState.DEPTH_NOT_MEASURED
    old_version = status_of(
        butler, [row(NOISE_METRIC, 3e-4, version=3), row(SURFACE_METRIC, 24.9, version=2)]
    )
    assert old_version.state == DepthGoalState.DEPTH_NOT_MEASURED
    assert "older definition" in old_version.reason
    not_measured = status_of(butler, [row(SURFACE_METRIC, None, reason="No zero point.")])
    assert not_measured.reason == "No zero point."


def test_a_group_stack_depth_is_not_the_library_depth(butler: DiskButler) -> None:
    """Only the library stack's row counts."""
    rows = [row(SURFACE_METRIC, 25.9, subject_id="NGC 7331/groups/g1")]
    assert status_of(butler, rows).state == DepthGoalState.NOT_STACKED


def test_the_chosen_level_round_trips_and_defaults_to_good(butler: DiskButler) -> None:
    """A stored level is read back; an unset target is Standard."""
    assert tasks.read_chosen_level(butler, "NGC 7331") == DepthLevel.GOOD
    tasks.store_chosen_level(butler, "NGC 7331", DepthLevel.DEEP)
    assert tasks.read_chosen_level(butler, "NGC 7331") == DepthLevel.DEEP
    assert tasks.read_chosen_level(butler, "M 81") == DepthLevel.GOOD
    tasks.store_chosen_level(butler, "NGC 7331", DepthLevel.QUICK_LOOK)
    assert tasks.read_chosen_level(butler, "NGC 7331") == DepthLevel.QUICK_LOOK
    result = status_of(butler, [row(SURFACE_METRIC, 24.1)])
    assert result.state == DepthGoalState.REACHED and result.level == DepthLevel.QUICK_LOOK


def test_coerce_level_checks_the_value() -> None:
    """A text level is accepted; anything else is refused."""
    assert tasks.coerce_level("deep") == DepthLevel.DEEP
    with pytest.raises(InvalidArgumentError):
        tasks.coerce_level("excellent")


def test_depth_goal_met_for_the_suggestion_refresh(butler: DiskButler) -> None:
    """Met, not met, and unknown."""
    library = FakeLibrary({"NGC 7331": [], "Vega": []}, [row(SURFACE_METRIC, 24.8)], STORED_TYPES)
    assert tasks.depth_goal_met(library, butler, "NGC 7331") is True
    tasks.store_chosen_level(butler, "NGC 7331", DepthLevel.DEEP)
    assert tasks.depth_goal_met(library, butler, "NGC 7331") is False
    assert tasks.depth_goal_met(FakeLibrary({"NGC 7331": []}, [], STORED_TYPES), butler, "NGC 7331") is None
    assert tasks.depth_goal_met(library, butler, "Vega") is None


def _with_real_versions(library: Any, config: AppConfiguration) -> Any:
    """Give a stand-in library the real data versions of a library folder.

    The stand-in answers the reads of the status; its data versions come
    from a real science library over the temporary library folder, so the
    rows a test writes there change them as in the app.

    Returns
    -------
    library : `Any`
        The same stand-in, with ``targets.get_data_version``.
    """
    from astrometricslib import Astrometrics

    real = Astrometrics(config)
    library.targets.get_data_version = real.targets.get_data_version
    return library


@pytest.fixture
def cached(
    tmp_path: Any, butler: DiskButler, reader: StackReader, monkeypatch: pytest.MonkeyPatch
) -> SimpleNamespace:
    """Give a library folder, an empty cache and a way to ask for a status.

    Returns
    -------
    holder : `SimpleNamespace`
        ``config`` (its image library is a temporary folder), ``recorder``
        (counts the statuses built) and ``ask`` (asks for the status of
        NGC 7331 through the cache).
    """
    library = tmp_path / "library"
    library.mkdir()
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library)}})
    monkeypatch.setattr(tasks, "_DEPTH_GOAL_CACHE", tasks.VersionedCache())
    monkeypatch.setattr("wayfindinglib.analytics.data_versions.equipment_signs", lambda _config: ("rig",))
    fake_library = _with_real_versions(
        FakeLibrary({"NGC 7331": []}, [row(SURFACE_METRIC, 24.2)], {"NGC 7331": "LIN"}), config
    )

    def ask() -> Any:
        """Ask for the status of NGC 7331.

        Returns
        -------
        status : `DepthGoalStatus`
            The status.
        """
        return tasks.cached_depth_goal_status(
            "NGC 7331",
            config=config,
            astrometrics=fake_library,
            butler=butler,
        )

    return SimpleNamespace(config=config, butler=butler, recorder=reader, ask=ask, library=fake_library)


def _write_measurement(config: AppConfiguration, target: str) -> None:
    """Store one quality row for a target, as a measuring run does."""
    from astrometricslib._internal.drivers.quality_store import QualityStore

    QualityStore.from_configuration(config).write_measurements([
        row(SURFACE_METRIC, 24.3, target=target).model_copy(
            update={"row_id": None, "run_id": f"run-{target}"}
        )
    ])


def test_an_unchanged_target_is_built_once(cached: SimpleNamespace) -> None:
    """The second request is answered from memory, as its own copy."""
    first = cached.ask()
    second = cached.ask()
    assert cached.recorder.calls == 1
    assert first == second and first is not second
    assert second.time_to_goal_s is not None


def test_a_change_to_the_target_builds_again(cached: SimpleNamespace) -> None:
    """A new frame record, measurement or level gives a fresh status."""
    from astrometricslib import Target
    from astrometricslib._internal.drivers.local_database import save_target

    cached.ask()
    save_target(cached.config, Target(id="NGC 7331"))
    cached.ask()
    assert cached.recorder.calls == 2
    cached.ask()
    assert cached.recorder.calls == 2

    save_target(cached.config, Target(id="NGC 7331", name="Fireworks"))
    cached.ask()
    assert cached.recorder.calls == 3

    _write_measurement(cached.config, "NGC 7331")
    cached.ask()
    assert cached.recorder.calls == 4

    tasks.store_chosen_level(cached.butler, "NGC 7331", DepthLevel.DEEP)
    chosen = cached.ask()
    assert cached.recorder.calls == 5
    assert chosen.level == DepthLevel.DEEP


def test_a_change_to_another_target_keeps_the_answer(cached: SimpleNamespace) -> None:
    """A new frame or measurement of M 13 keeps the status of NGC 7331."""
    from astrometricslib import Target
    from astrometricslib._internal.drivers.local_database import save_target

    cached.ask()
    save_target(cached.config, Target(id="M 13"))
    _write_measurement(cached.config, "M 13")
    cached.ask()
    assert cached.recorder.calls == 1


def test_a_version_that_cannot_be_read_keeps_nothing(
    cached: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the data version is unknown, every request builds the status."""
    monkeypatch.setattr(tasks, "depth_goal_data_version", lambda *_arguments: None)
    cached.ask()
    cached.ask()
    assert cached.recorder.calls == 2


def test_the_kept_status_equals_one_built_without_the_cache(cached: SimpleNamespace) -> None:
    """The cache gives the answer an uncached build gives."""
    cached.ask()
    kept = cached.ask()
    fake_library = FakeLibrary({"NGC 7331": []}, [row(SURFACE_METRIC, 24.2)], {"NGC 7331": "LIN"})
    direct = tasks.build_depth_goal_status(
        "NGC 7331",
        astrometrics=fake_library,
        butler=cached.butler,
    )
    assert kept == direct
