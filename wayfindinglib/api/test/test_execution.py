"""Purpose: Unit tests for the ObservationExecution astrometrics.

Description: Verifies each method delegates to its underlying task
function with the interface's own storage layer where relevant, and that
`api/execution.py` itself names no INDI module or `PyIndi`. That last
check is a scan of the source text, not of `sys.modules`: Execution may
use Control, and Control loads the INDI drivers, so a runtime check would
find them through Control. The rule tested is narrower: Execution reaches
hardware only through Control, never by importing a driver itself.
"""

import pathlib
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from astrometricslib.exceptions import ConfigurationError
from wayfindinglib.api.execution import ObservationExecution
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.policy.device_state import DeviceSummaryState
from wayfindinglib.models.policy.recovery import RecoveryPolicy
from wayfindinglib.models.policy.safety import SafetyAssessment, SafetyVerdict
from wayfindinglib.models.session.correction_config import CorrectionConfig
from wayfindinglib.models.session.observation_session import (
    ObservationSession,
    QueuedObservationPackage,
    QueueEntryStatus,
    SessionStatus,
    StartTimeMode,
)
from wayfindinglib.tasks.execution_tasks.meridian_flip import MeridianFlipSteps
from wayfindinglib.tasks.execution_tasks.session_runner import SessionRunnerDependencies

_NOW = datetime(2026, 8, 5, 4, 0, 0, tzinfo=UTC)


@pytest.fixture
def butler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DiskButler:
    """Build a DiskButler backed by an isolated temporary database.

    Returns
    -------
    butler : `DiskButler`
        A fresh, isolated butler instance.
    """
    from astrometricslib import AppConfiguration

    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return DiskButler(app_config=config)


def _session() -> ObservationSession:
    entry = QueuedObservationPackage(
        id="entry-1",
        observation_package_id="pkg-1",
        target_id="M 81",
        start_time_mode=StartTimeMode.SOONEST,
        computed_start_time=_NOW,
        status=QueueEntryStatus.PENDING,
    )
    return ObservationSession(
        id="session-1",
        night_date=date(2026, 8, 5),
        status=SessionStatus.RUNNING,
        site_profile_id="site-1",
        telescope_id="scope-1",
        camera_id="cam-1",
        queue=[entry],
    )


def _deps() -> SessionRunnerDependencies:
    from wayfindinglib.models.policy.delegation import DelegationPolicy

    return SessionRunnerDependencies(
        delegation_policy=DelegationPolicy(id="policy-1"),
        get_safety_assessment=lambda: SafetyAssessment(verdict=SafetyVerdict.SAFE),
        required_device_states=lambda entry: [],
        check_meridian_crossing=lambda entry, now: False,
        perform_meridian_flip=lambda entry: None,
        compute_actions=lambda entry: [],
        capture_outcome=lambda entry: (5, ""),
        checkpoint=lambda session: None,
        now=lambda: _NOW,
    )


def test_run_advances_one_cycle_with_the_imaging_steps(
    butler: DiskButler, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify run builds the steps from control's context and runs a cycle."""
    from wayfindinglib.tasks.execution_tasks import session_execution

    observatory = Observatory(config=butler.config, butler=butler, driver=object())
    seen = []
    monkeypatch.setattr(
        session_execution, "imaging_dependencies", lambda context, store: seen.append(context) or _deps()
    )
    result = ObservationExecution(butler=butler, observatory=observatory).run(_session())
    assert result.queue[0].status == QueueEntryStatus.COMPLETED
    assert seen == [observatory._context]


def test_abort_skips_pending_entries_and_saves(butler: DiskButler) -> None:
    """Verify abort skips remaining pending entries and saves the session."""
    execution = ObservationExecution(butler=butler)
    result = execution.abort(_session(), "operator abort")
    assert result.status == SessionStatus.ABORTED
    assert result.queue[0].status == QueueEntryStatus.SKIPPED
    saved = butler.get("observation_session", {"session_id": "session-1"})
    assert saved is not None and saved.status == SessionStatus.ABORTED


def test_execute_meridian_flip_delegates_to_task_function() -> None:
    """Verify execute_meridian_flip runs the six-step sequence."""
    execution = ObservationExecution()
    steps = MeridianFlipSteps(
        complete_or_abandon_exposure=lambda: True,
        stop_guiding=lambda: True,
        slew_through_flip=lambda: True,
        realign_iteration=lambda: (True, 5.0),
        reacquire_guide_star=lambda: True,
        resume_exposure=lambda: True,
    )
    outcome = execution._execute_meridian_flip("flip-1", "entry-1", 1.0, steps, CorrectionConfig())
    assert outcome.resumed is True


def test_recover_fault_delegates_to_task_function() -> None:
    """Verify recover_fault runs bounded recovery attempts."""
    execution = ObservationExecution()
    record = execution._recover_fault(
        "fault-1",
        "mount-1",
        DeviceSummaryState.FAULT,
        "connection lost",
        RecoveryPolicy(max_attempts=1),
        return_to_standby=lambda: None,
        re_enable=lambda: None,
        read_state=lambda: DeviceSummaryState.ENABLED,
        sleep=lambda seconds: None,
    )
    assert record.recovered is True


def test_recover_guide_star_loss_delegates_to_task_function() -> None:
    """Verify recover_guide_star_loss runs a bounded reacquire loop."""
    from wayfindinglib.models.session.correction_config import CorrectionConfig

    execution = ObservationExecution()
    event = execution._recover_guide_star_loss(
        "loss-1",
        "session-1",
        "frame-1",
        reacquire_guide_star=lambda: True,
        config=CorrectionConfig(),
    )
    assert event.recovered is True
    assert event.reacquire_attempts == 1


def test_create_recorder_binds_the_astrometrics_own_butler(butler: DiskButler) -> None:
    """Verify create_recorder binds the recorder to this interface's butler."""
    observatory = Observatory(config=butler.config, butler=butler, driver=object())
    execution = ObservationExecution(butler=butler, observatory=observatory)
    recorder = execution.create_recorder(phd2_host="guider.local")
    assert recorder._butler is butler


def test_create_recorder_builds_its_own_phd2_connection(butler: DiskButler) -> None:
    """The recorder opens its own PHD2 connection to the given host."""
    observatory = Observatory(config=butler.config, butler=butler, driver=object())
    execution = ObservationExecution(butler=butler, observatory=observatory)
    recorder = execution.create_recorder(phd2_host="guider.local", phd2_port=4401)
    client = recorder._guiding_service._client
    assert (client.host, client.port) == ("guider.local", 4401)


def test_create_recorder_needs_the_control(butler: DiskButler) -> None:
    """Verify create_recorder refuses when no control is given."""
    with pytest.raises(ConfigurationError):
        ObservationExecution(butler=butler).create_recorder()


def test_reconcile_delegates_and_persists(butler: DiskButler) -> None:
    """Verify reconcile runs both reconciliations and records."""

    class _FakeTargetRegistry:
        def get(self, target_id: str) -> None:
            return None

    class _FakeAstrometrics:
        def __init__(self) -> None:
            self.targets = _FakeTargetRegistry()

    execution = ObservationExecution(butler=butler, astrometrics=_FakeAstrometrics())
    session = _session()
    session.status = SessionStatus.COMPLETED
    session.queue[0].status = QueueEntryStatus.COMPLETED
    butler.put(session, "observation_session", {"session_id": session.id})

    result = execution.reconcile(session)

    reloaded = butler.get("observation_session", {"session_id": session.id})
    assert reloaded is not None
    assert result.id == session.id


def test_module_source_carries_no_direct_indi_hardware_import() -> None:
    """Verify this module's own source never references INDI or PyIndi."""
    module_path = pathlib.Path(__file__).resolve().parents[1] / "execution.py"
    text = module_path.read_text()
    forbidden_substrings = ("wayfindinglib.drivers.indi", "import PyIndi", "from PyIndi")
    offending = [needle for needle in forbidden_substrings if needle in text]
    assert offending == []
