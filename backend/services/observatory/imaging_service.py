"""Purpose: Start main-camera captures as background jobs.

Description: The capture itself (checks, filter change, exposures,
dithering) is `observatory.imaging.capture` in the wayfinding library, which
records it as a ``capture`` job. This service runs it on a background thread
and waits for the first of two things: the job, whose id the app needs to
watch the progress, or a refusal, which the caller then gets as an error. The
library checks everything before it records the job, so a refused capture
leaves no job behind. `stop_capture` asks the library to end the run it
started.
"""

import logging
import threading
from typing import Any

from astrometricslib.exceptions import AstrometricsError
from astrometricslib.jobs import report_started_jobs
from backend.services.error_logging import log_failure
from wayfindinglib import DitherConfig

logger = logging.getLogger(__name__)

JOB_WAIT_SECONDS = 10.0
"""Longest wait for the capture's job. The library records it within
milliseconds; a capture whose job cannot be recorded still runs."""


class ImagingService:
    """Run main-camera captures in the background and list them."""

    def __init__(self, observatory_api: Any) -> None:
        """Keep the observatory.

        Parameters
        ----------
        observatory_api : `Any`
            The Wayfinder's `observatory`, which runs the capture.
        """
        self._observatory = observatory_api
        self._capture_thread: threading.Thread | None = None

    def capture_sequence(
        self,
        target_id: str,
        exposure_s: float,
        count: int,
        image_type: str = "LIGHT",
        filter_name: str | None = None,
        delay_seconds: float = 0.0,
        dither: bool = False,
    ) -> str:
        """Start a capture run in the background.

        Parameters
        ----------
        target_id : `str`
            Target the frames are of. Written to the job's log.
        exposure_s : `float`
            Exposure time per frame.
        count : `int`
            Number of frames to take.
        image_type : `str`, optional
            Frame type (``"LIGHT"``, ``"DARK"``, ``"FLAT"``, ``"BIAS"``).
            Written to the job log; the camera sets the frame type itself.
        filter_name : `str`, optional
            Filter to select before the run starts. `None` (default)
            leaves the wheel where it is.
        delay_seconds : `float`, optional
            Settling pause between frames. Not applied after the last one.
        dither : `bool`, optional
            Shift the pointing slightly between frames.

        Returns
        -------
        job_id : `str`
            The job id to poll for progress.

        Notes
        -----
        A capture the library refuses (an argument out of range, or monitor
        mode) raises its error here instead of returning a job id.
        """
        started = threading.Event()
        job_ids: list[str] = []
        refusals: list[AstrometricsError] = []

        def remember_job(handle: Any) -> None:
            """Keep the id of the job the library records."""
            job_ids.append(handle.job_id)
            handle.info(f"Capturing {count} x {exposure_s} s {image_type} frames of {target_id}")
            started.set()

        def run() -> None:
            """Run the capture; the top of a background thread."""
            try:
                with report_started_jobs(remember_job):
                    self._observatory.imaging.capture(
                        exposure_s,
                        count=count,
                        filter=filter_name,
                        dither=DitherConfig(enabled=True) if dither else None,
                        delay_s=delay_seconds,
                    )
            except AstrometricsError as error:
                if started.is_set():
                    log_failure(logger, error, "Capture for %s failed", target_id)
                else:
                    refusals.append(error)
            except Exception:  # the top of a background thread: log it, never lose it
                logger.exception("Capture for %s failed", target_id)
            finally:
                started.set()

        self._capture_thread = threading.Thread(target=run, name=f"capture-{target_id}", daemon=True)
        self._capture_thread.start()
        started.wait(JOB_WAIT_SECONDS)
        if refusals:
            raise refusals[0]
        return job_ids[0] if job_ids else ""

    def stop_capture(self) -> bool:
        """Stop the capture run the app started, keeping the frames taken.

        The run's job ends as completed, with a "stopped after N frames"
        line in its log. A run started by another program is not touched.

        Returns
        -------
        stopped : `bool`
            `True` if a run this service started was going, else `False`.
            Not an error: the library then stops a run of the queue, if any.

        Notes
        -----
        In monitor mode the library raises `PermissionDeniedError`, even
        when no run is going; this service lets the error through.
        """
        # Known from the thread, so the stop waits for no device and no
        # database.
        running = self._capture_thread is not None and self._capture_thread.is_alive()
        self._observatory.imaging.stop()
        return running
