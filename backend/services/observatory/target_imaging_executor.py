"""Purpose: Run tonight's package on a background thread.

Description: The app starts, pauses and stops tonight's package through this
service. Starting runs `ObservationExecution.run` on a thread of its own until
nothing is left to take: each step checks safety, slews to the target and
takes the exposures that are missing. The service keeps only the thread, the
stop signal and the package being run. The package itself is read and changed
through the plan service.
"""

import logging
import threading

from astrometricslib.exceptions import AstrometricsError
from backend.services.error_logging import log_failure
from backend.services.observatory.plan_service import PlanService
from wayfindinglib import ObservationPackage, Wayfinder

logger = logging.getLogger(__name__)


class TargetImagingExecutor:
    """Run tonight's package on a thread, and pause or stop it."""

    def __init__(self, wayfinder: Wayfinder, plan_service: PlanService | None = None) -> None:
        """Keep the Wayfinder whose planner and execution do the work.

        Parameters
        ----------
        wayfinder : `Wayfinder`
            The shared Wayfinder.
        plan_service : `PlanService`, optional
            Finds tonight's package. A new one when omitted.
        """
        self._wayfinder = wayfinder
        self._plan_service = plan_service or PlanService(wayfinder=wayfinder)
        self._running_package: ObservationPackage | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def begin_imaging(self) -> None:
        """Start running tonight's package on a background thread."""
        if self.is_running():
            logger.warning("Imaging already in progress.")
            return
        package = self._plan_service.current_package()
        if package is None or not package.observations:
            logger.warning("Attempted to begin imaging with nothing planned for tonight.")
            return
        self._stop.clear()
        self._running_package = package

        def run() -> None:
            """Run the package; the top of a background thread."""
            try:
                after = self._wayfinder.execution.run(package, stop=self._stop)
                if after is not None:
                    logger.info("The run ended: %s %s", after.status, after.reason)
            except AstrometricsError as error:
                log_failure(logger, error, "Imaging loop stopped")
            except Exception:  # the top of a background thread: log it, never lose it
                logger.exception("Imaging loop crashed")

        self._thread = threading.Thread(target=run, name="sequencer", daemon=True)
        self._thread.start()
        logger.info("Imaging started.")

    def is_running(self) -> bool:
        """Report whether the imaging thread is running a package now.

        A run starts no job, so the busy check of the backend asks this
        instead.

        Returns
        -------
        is_running : `bool`
            `True` while the thread is alive.
        """
        return self._thread is not None and self._thread.is_alive()

    def pause_imaging(self) -> None:
        """End the run after the observation that is being taken."""
        self._stop.set()
        logger.info("Imaging paused.")

    def abort_imaging(self) -> None:
        """End the run and keep on the package that the user stopped it.

        The observations that were not taken stay planned.
        """
        self._stop.set()
        if self._running_package is not None:
            self._wayfinder.execution.abort(self._running_package, "Stopped by you.")
            self._running_package = None
        logger.info("Imaging stopped.")
