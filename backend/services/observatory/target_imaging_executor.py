"""Purpose: Start, pause and stop the run of tonight's package.

Description: The app runs tonight's package through this service. Starting
calls the library's `observatory.run` on a thread of its own and answers as
soon as the run is in the job list, or with the reason when the library refuses
it. Pausing and stopping go straight to the library, so they work while the
thread waits for an exposure or a slew. The package itself is read and changed
through the plan service.
"""

import logging
import threading

from astrometricslib.exceptions import ConflictError
from astrometricslib.jobs import report_started_jobs
from backend.services.error_logging import log_failure
from backend.services.observatory.plan_service import PlanService
from wayfindinglib import Wayfinder

logger = logging.getLogger(__name__)

START_WAIT_SECONDS = 10.0
"""The longest wait for a run to start or to be refused before the app gets
its answer. Both take well under a second on an idle computer."""


class TargetImagingExecutor:
    """Run tonight's package on a thread, and pause or stop it."""

    def __init__(self, wayfinder: Wayfinder, plan_service: PlanService | None = None) -> None:
        """Keep the Wayfinder whose observatory does the work.

        Parameters
        ----------
        wayfinder : `Wayfinder`
            The shared Wayfinder.
        plan_service : `PlanService`, optional
            Finds tonight's package. A new one when omitted.
        """
        self._wayfinder = wayfinder
        self._plan_service = plan_service or PlanService(wayfinder=wayfinder)
        self._thread: threading.Thread | None = None

    def begin_imaging(self) -> None:
        """Start running tonight's package on a background thread.

        Raises
        ------
        ConflictError
            If nothing is planned for tonight.

        Notes
        -----
        Also raises the library's own refusal, such as in monitor mode or
        while a run goes on.
        """
        package = self._plan_service.current_package()
        if package is None or not package.observations:
            raise ConflictError("Nothing is planned for tonight.")
        answered = threading.Event()
        refusals: list[Exception] = []

        def run() -> None:
            """Run the package; the top of a background thread."""
            try:
                with report_started_jobs(lambda job: answered.set()):
                    result = self._wayfinder.observatory.run(package)
                logger.info("The run ended: %s %s", result.outcome, result.reason)
            except Exception as error:  # ruff: ignore[blind-except] the top of a thread: never lose it
                if answered.is_set():
                    log_failure(logger, error, "The imaging run broke off")
                else:
                    refusals.append(error)
            finally:
                answered.set()

        thread = threading.Thread(target=run, name="sequencer", daemon=True)
        thread.start()
        if not answered.wait(START_WAIT_SECONDS):
            # Too slow to wait for: from here on a failure is logged.
            answered.set()
        if refusals:
            raise refusals[0]
        self._thread = thread

    def is_running(self) -> bool:
        """Report whether the imaging thread is running a package now.

        Returns
        -------
        is_running : `bool`
            `True` while the thread is alive.
        """
        return self._thread is not None and self._thread.is_alive()

    def pause_imaging(self) -> None:
        """End the run after the observation that is being taken."""
        self._wayfinder.observatory.pause()

    def stop_imaging(self, park: bool = False) -> None:
        """End the exposure and the run now. What was not taken stays planned.

        Parameters
        ----------
        park : `bool`, optional
            Also stop the app's guiding and park the telescope.
        """
        self._wayfinder.observatory.stop(park=park)
