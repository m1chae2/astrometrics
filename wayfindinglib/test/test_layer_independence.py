"""Purpose: Check at run time that Execution stays optional.

Description: Two of the library-wide structural checks:

- **Execution is optional.** Importing and using the Control and
  Planning sub-APIs loads no Execution module.
- **Safety runs without Execution.** The safety monitor, the safe-state
  sequence and the enclosure interlock load no Execution module, so the
  observatory can protect itself when no session is running.

Each test runs its code in a fresh Python process
(`wayfindinglib/test/import_probe.py`) and then inspects that process's
`sys.modules`. A check inside the pytest process would depend on test
order, since other tests import Execution on purpose. The
planning-is-hardware-free check lives with the Planning tests in
`wayfindinglib/api/test/test_planning.py`, and the import-linter
contracts in ``pyproject.toml`` check the same rules statically.
"""

from wayfindinglib.test.import_probe import (
    EXECUTION_PACKAGES,
    modules_within,
    wayfindinglib_modules_loaded_by,
)


def test_control_and_planning_work_without_loading_execution() -> None:
    """Using `observatory` and `planning` loads no Execution module.

    The child builds both sub-APIs over one storage, asks Control for a
    safety assessment and has Planning build an empty schedule for the
    active rig.
    """
    loaded = wayfindinglib_modules_loaded_by(
        """
        from datetime import UTC, datetime

        from wayfindinglib.api.observatory import Observatory
        from wayfindinglib.api.planner import Planner
        from wayfindinglib.drivers.butler import DiskButler

        butler = DiskButler(app_config=config)
        observatory = Observatory(config=config, butler=butler)
        assessment = observatory.safety._assess({}, datetime.now(UTC))
        assert assessment.verdict == "UNKNOWN"

        planning = Planner(config, butler)
        schedule = planning.schedules.create("2026-08-10")
        assert schedule.observations == []
        """
    )

    assert {"wayfindinglib.api.observatory", "wayfindinglib.api.planner"} <= loaded
    assert modules_within(loaded, EXECUTION_PACKAGES) == []


def test_safety_runs_without_loading_execution() -> None:
    """The safety path loads no Execution module.

    The child evaluates an empty set of readings (which must read as not
    safe), checks the enclosure interlock, and runs the whole safe-state
    sequence with stand-in hardware steps.
    """
    loaded = wayfindinglib_modules_loaded_by(
        """
        from datetime import UTC, datetime

        from wayfindinglib.models.equipment_and_site.enclosure import (
            Enclosure,
            EnclosureState,
            EnclosureType,
        )
        from wayfindinglib.models.policy.safety import SafetyVerdict
        from wayfindinglib.observatory.control import enclosure_control, safe_state, safety_monitor

        assessment = safety_monitor.SafetyMonitor().evaluate(None, {}, datetime.now(UTC))
        assert assessment.verdict == SafetyVerdict.UNKNOWN

        assert not enclosure_control.can_leave_park(EnclosureState.UNKNOWN)

        enclosure = Enclosure(
            id="roof",
            enclosure_type=EnclosureType.ROLL_OFF_ROOF,
            park_azimuth_deg=180.0,
            park_altitude_deg=0.0,
        )
        steps = safe_state.SafeStateSteps(
            abandon_exposure=lambda: True,
            stop_guiding=lambda: True,
            park_mount=lambda: True,
            get_mount_position=lambda: (0.0, 180.0),
            close_enclosure=lambda: True,
            warm_sensor=lambda: True,
            close_session=lambda: True,
            enclosure=enclosure,
        )
        outcome = safe_state.execute("unsafe_verdict", steps)
        assert outcome.failed_step is None
        """
    )

    assert "wayfindinglib.observatory.control.safe_state" in loaded
    assert modules_within(loaded, EXECUTION_PACKAGES) == []
