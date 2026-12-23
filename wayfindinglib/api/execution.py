"""Purpose: `ObservationExecution`, the entry point for running a package.

Description: `Wayfinder.execution` is an `ObservationExecution`. It takes
the observations of a night's package (one, or one after another) and stops a
run. The meridian flip, the recovery from device faults and lost guide stars,
and the recorder of the weather are private steps of a run.
Callers never import `wayfindinglib.tasks.execution_tasks` directly.

Execution is the one part of the library that uses both of the others:
it runs what planning wrote, through the hardware `observatory` drives. The
steps of an imaging queue are built on the work behind `observatory`
(`tasks.execution_tasks.imaging_queue`).
"""

import threading
from typing import TYPE_CHECKING, Any

from astrometricslib import AppConfiguration, Astrometrics
from astrometricslib.exceptions import ConfigurationError
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.planning.observation_package import ObservationPackage
from wayfindinglib.models.policy.device_state import DeviceSummaryState
from wayfindinglib.models.policy.recovery import FaultRecord, RecoveryPolicy
from wayfindinglib.models.session.guide_star_loss import GuideStarLossEvent
from wayfindinglib.models.session.meridian_flip import MeridianFlipOutcome
from wayfindinglib.tasks.execution_tasks.fault_recovery import recover_fault
from wayfindinglib.tasks.execution_tasks.guide_star_loss_recovery import attempt_guide_star_recovery
from wayfindinglib.tasks.execution_tasks.meridian_flip import MeridianFlipSteps, execute_meridian_flip
from wayfindinglib.tasks.execution_tasks.session_recorder import WeatherRecorder

if TYPE_CHECKING:
    from wayfindinglib.api.observatory import Observatory
    from wayfindinglib.api.observatory.context import ControlContext

# Declares this module's own public surface. Without it, sphinx-automodapi
# documents every imported name too, which is what produced the
# "stub file not found" warnings for re-exports and typing helpers.
__all__ = [
    "ObservationExecution",
]


class ObservationExecution:
    """Run the package of a night.

    Parameters
    ----------
    config : `AppConfiguration`, optional
        The application configuration. Taken from `butler`, or loaded,
        when omitted.
    butler : `DiskButler`, optional
        Stores the packages and observations. Built over `config` when
        omitted.
    astrometrics : `Astrometrics`, optional
        The science library handle shared with the rest of the
        `Wayfinder`. Built over `config` on first use when omitted.
    observatory : `Observatory`, optional
        The `Wayfinder`'s hardware sub-API. `run` uses its context.
    """

    def __init__(
        self,
        config: AppConfiguration | None = None,
        butler: DiskButler | None = None,
        *,
        astrometrics: Astrometrics | None = None,
        observatory: Observatory | None = None,
    ) -> None:
        """Store the configuration, storage, science handle and control."""
        if config is None:
            if butler is not None:
                config = butler.config
            else:
                from astrometricslib import get_configuration

                config = get_configuration()
        self._config = config
        self._butler = butler or DiskButler(app_config=config)
        self._shared_astrometrics = astrometrics
        self._observatory = observatory
        self._stop: threading.Event | None = None

    @property
    def _astrometrics(self) -> Astrometrics:
        """The shared `Astrometrics` handle, built on first use if not given.

        Returns
        -------
        astrometrics : `astrometricslib.Astrometrics`
            The science library handle.
        """
        if self._shared_astrometrics is None:
            self._shared_astrometrics = Astrometrics(self._config)
        return self._shared_astrometrics

    def _control_context(self) -> ControlContext:
        """Return the shared control context, or refuse without `observatory`.

        Returns
        -------
        context : `ControlContext`
            The context of the `Wayfinder`'s `observatory`.

        Raises
        ------
        ConfigurationError
            If this object was built without `observatory`.
        """
        if self._observatory is None:
            raise ConfigurationError("Execution needs the Wayfinder's control, which drives the hardware.")
        return self._observatory._context

    # -- Queue advancement -------------------------------------------------

    def run(
        self, package: ObservationPackage, stop: threading.Event | None = None
    ) -> ObservationPackage | None:
        """Take a package's observations: one, or one after another.

        For each observation with exposures missing: check safety, slew (sent
        or only recorded, per the delegation policy), take the missing
        exposures, and save. An observation that failed is not tried again
        in the same run.

        Owner:
            wayfindinglib.tasks.execution_tasks.session_execution.run_package

        Parameters
        ----------
        package : `ObservationPackage`
            The package.
        stop : `threading.Event`, optional
            Given, go on until nothing is left to take, the safety check
            holds the run back, or `stop` is set. This blocks, so run it on
            its own thread.

        Returns
        -------
        package : `ObservationPackage` or `None`
            The package after the last step (`None` if `stop` was already
            set).

        Notes
        -----
        Raises `ConfigurationError` if this object was built without
        `observatory`.
        """
        from wayfindinglib.tasks.execution_tasks.session_execution import run_package

        self._stop = stop
        return run_package(self._control_context(), self._butler, self._astrometrics, package, stop)

    def abort(self, package: ObservationPackage, reason: str = "") -> ObservationPackage:
        """End a run after the observation being taken, and keep why.

        The observations that were not taken stay planned, so a later run
        takes them.

        Owner:
            wayfindinglib.tasks.execution_tasks.session_execution.store_stop_reason

        Parameters
        ----------
        package : `ObservationPackage`
            The package.
        reason : `str`, optional
            Why it was stopped, in one sentence.

        Returns
        -------
        package : `ObservationPackage`
            The package as it is now.
        """
        from wayfindinglib.tasks.execution_tasks.session_execution import read_package, store_stop_reason

        if self._stop is not None:
            self._stop.set()
        store_stop_reason(self._butler, package.id, reason)
        return read_package(self._butler, self._astrometrics, package.id)

    # -- Meridian flip -------------------------------------------------------

    def _execute_meridian_flip(
        self,
        outcome_id: str,
        queued_observation_package_id: str,
        hour_angle_at_trigger_deg: float,
        steps: MeridianFlipSteps,
        config: Any,
    ) -> MeridianFlipOutcome:
        """Run the six-step meridian-flip sequence and record the outcome.

        Returns
        -------
        outcome : `MeridianFlipOutcome`
            The recorded outcome of the meridian-flip sequence.
        """
        return execute_meridian_flip(
            outcome_id, queued_observation_package_id, hour_angle_at_trigger_deg, steps, config
        )

    # -- Fault recovery --------------------------------------------------

    def _recover_fault(
        self,
        fault_record_id: str,
        device_id: str,
        faulted_state: DeviceSummaryState,
        fault_detail: str,
        policy: RecoveryPolicy,
        return_to_standby: Any,
        re_enable: Any,
        read_state: Any,
        sleep: Any,
        escalate: Any = None,
    ) -> FaultRecord:
        """Run bounded recovery attempts against a faulted device.

        Returns
        -------
        record : `FaultRecord`
            The recorded fault and its bounded recovery attempts.
        """
        return recover_fault(
            fault_record_id,
            device_id,
            faulted_state,
            fault_detail,
            policy,
            return_to_standby,
            re_enable,
            read_state,
            sleep,
            escalate,
        )

    # -- Guide-star loss recovery --------------------------------------------

    def _recover_guide_star_loss(
        self,
        event_id: str,
        observation_session_id: str,
        comparison_input_id: str,
        reacquire_guide_star: Any,
        config: Any,
    ) -> GuideStarLossEvent:
        """Run a bounded reacquire loop against a lost guide star.

        Returns
        -------
        event : `GuideStarLossEvent`
            The recorded loss event and its reacquire attempts.
        """
        return attempt_guide_star_recovery(
            event_id, observation_session_id, comparison_input_id, reacquire_guide_star, config
        )

    # -- Weather recording ---------------------------------------------------

    def _create_recorder(self, snapshot_interval_s: int = 300) -> WeatherRecorder:
        """Build the recorder that saves the weather to a package.

        Returns
        -------
        recorder : `WeatherRecorder`
            The recorder, not yet running.
        """
        from wayfindinglib.tasks.execution_tasks.session_execution import build_recorder

        return build_recorder(self._control_context(), self._butler, snapshot_interval_s)
