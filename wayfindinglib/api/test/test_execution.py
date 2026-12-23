"""Purpose: Unit tests for the ObservationExecution astrometrics.

Description: Verifies the private steps of a run delegate to their task
functions (whole runs are tested in ``test_package_run.py``), and that
`api/execution.py` itself names no INDI module or `PyIndi`. That last
check is a scan of the source text, not of `sys.modules`: Execution may
use Control, and Control loads the INDI drivers, so a runtime check would
find them through Control. The rule tested is narrower: Execution reaches
hardware only through Control, never by importing a driver itself.
"""

import pathlib
from pathlib import Path

import pytest

from astrometricslib.exceptions import ConfigurationError
from wayfindinglib.api.execution import ObservationExecution
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.policy.device_state import DeviceSummaryState
from wayfindinglib.models.policy.recovery import RecoveryPolicy
from wayfindinglib.models.session.correction_config import CorrectionConfig
from wayfindinglib.tasks.execution_tasks.meridian_flip import MeridianFlipSteps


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


def test_the_weather_recorder_uses_the_same_storage(butler: DiskButler) -> None:
    """The private recorder of a run saves where the planner reads."""
    observatory = Observatory(config=butler.config, butler=butler, driver=object())
    execution = ObservationExecution(butler=butler, observatory=observatory)
    assert execution._create_recorder()._butler is butler
    with pytest.raises(ConfigurationError):
        ObservationExecution(butler=butler)._create_recorder()


def test_module_source_carries_no_direct_indi_hardware_import() -> None:
    """Verify this module's own source never references INDI or PyIndi."""
    module_path = pathlib.Path(__file__).resolve().parents[1] / "execution.py"
    text = module_path.read_text()
    forbidden_substrings = ("wayfindinglib.drivers.indi", "import PyIndi", "from PyIndi")
    offending = [needle for needle in forbidden_substrings if needle in text]
    assert offending == []
