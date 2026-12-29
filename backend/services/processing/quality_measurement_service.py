"""Purpose: Measure new frames for the app and announce the result.

Description: The science library measures the frames it adds
(`astrometrics.targets.frames.add`), and it guards that work: only one run
measures a target at a time, and only one run reads frames at a time in the
whole process, so this service does not have to. It does four small things.

- After a library scan has found new frames in place, it measures them on a
  background thread and announces the result.
- When a frame sync or an ingestion has already measured the frames it added,
  it announces the summaries of those runs.
- It gives the Stack Summary the stored checks of a target's stacks
  (`query_measurements`).
- It picks the frame to blink against (`choose_blink_pair`).

An announcement is the ``quality:measured`` event sent to every connected app
window, so the screens that show quality numbers can read them again.
"""

import logging
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Protocol

from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError
from astrometricslib.reports import QualityMeasurement
from backend.rpc_answers import BlinkPairAnswer
from backend.services.subject_resolver import SubjectResolver

logger = logging.getLogger(__name__)


class MeasurementAnnouncer(Protocol):
    """The part of the quality measurement service that announces results."""

    def announce_summaries(self, summaries: Iterable[Mapping[str, Any]]) -> None:
        """Announce the summaries of measurement runs that already finished.

        Parameters
        ----------
        summaries : `Iterable` [`Mapping` [`str`, `Any`]]
            The summaries as plain dicts (snake_case keys), as the frame sync
            returns them under ``measurements``.
        """
        ...


class QualityMeasurementPort(MeasurementAnnouncer, Protocol):
    """Everything the ingestion needs from the quality measurement service."""

    def start_measuring(self, target_id: str, paths: Sequence[str]) -> None:
        """Start measuring new light frames of a target in the background.

        Parameters
        ----------
        target_id : `str`
            The target.
        paths : `~collections.abc.Sequence` [`str`]
            The new frames, which lie in the library already.
        """
        ...


class QualityMeasurementService:
    """Start the quality jobs and announce what they stored.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library, which does the measuring and the guarding.
    socket_manager : `SocketManager`, optional
        Sends events to the app windows. Nothing is announced without it.
    suggestion_trigger : `Callable` [[`list` [`str`]], `None`], optional
        Called with the target id after rows are announced, so the package
        suggestions can be refreshed. It must not raise; a failure is logged
        and ignored here too.
    review_trigger : `Callable` [[`list` [`str`]], `None`], optional
        Called with the target id after rows are announced, so the target's
        Image Processing reviews are read again in the background
        (`TargetReviewRewarmer.request`). It must not raise; a failure is
        logged at debug level and ignored here too.
    """

    def __init__(
        self,
        astrometrics: Any,
        socket_manager: Any = None,
        suggestion_trigger: Callable[[list[str]], None] | None = None,
        review_trigger: Callable[[list[str]], None] | None = None,
    ) -> None:
        """Keep the library, the event sender and the change triggers."""
        self._astrometrics = astrometrics
        self._subjects = SubjectResolver(astrometrics)
        self._socket_manager = socket_manager
        self._suggestion_trigger = suggestion_trigger
        self._review_trigger = review_trigger

    def query_measurements(self, target_id: str, level: str | None = None) -> list[QualityMeasurement]:
        """Read the newest stored measurements of a target, as a plain list.

        Parameters
        ----------
        target_id : `str`
            The target.
        level : `str`, optional
            Only subjects of this level (``"frame"``, ``"stack"``, ``"run"``).

        Returns
        -------
        rows : `list` [`QualityMeasurement`]
            The measurements, oldest first. Those of a stack made of only
            some of the frames (a subset) are left out.
        """
        rows = self._astrometrics.quality.records.query(target=self._subjects.target(target_id), level=level)
        return [row for row in rows if row.subject.variant is None]

    def choose_blink_pair(self, target: str, path: str) -> BlinkPairAnswer:
        """Pick a typical frame and a reference star to blink a frame against.

        Parameters
        ----------
        target : `str`
            The target's id or name.
        path : `str`
            The frame to examine.

        Returns
        -------
        pair : `BlinkPair`
            The library's answer (`visualization.get_blink_partner`).
        """
        return self._astrometrics.visualization.get_blink_partner(self._subjects.target(target), path)

    def start_measuring(self, target_id: str, paths: Sequence[str]) -> None:
        """Start measuring new light frames of a target in the background.

        The result arrives as the ``quality:measured`` event. A failure is
        logged.

        Parameters
        ----------
        target_id : `str`
            The target.
        paths : `~collections.abc.Sequence` [`str`]
            The new frames, which lie in the library already.
        """

        def run() -> None:
            """Measure the frames; the top of a background thread."""
            try:
                measured = self._astrometrics.targets.frames.add(self._subjects.target(target_id), paths)
            except AstrometricsError as error:
                logger.warning(
                    "Measuring the frames of %s failed (%s): %s", target_id, error.code, error.message
                )
                return
            except Exception:  # the top of a background thread: log it, never lose it
                logger.exception("Measuring the frames of %s failed", target_id)
                return
            starts = {frame.capture.started_at for frame in measured} - {None}
            nights = sorted({observing_night_id(start.timestamp()) for start in starts})
            self._announce(target_id, len(measured), nights)

        threading.Thread(target=run, name=f"quality-measure-{target_id}", daemon=True).start()

    def announce_summaries(self, summaries: Iterable[Mapping[str, Any]]) -> None:
        """Announce the summaries of measurement runs that already finished.

        A frame sync or an ingestion measures the frames it adds inside the
        library and returns the summary of each run. Each summary that measured
        frames is announced; the others (nothing measured, or the run was
        skipped because another run had the target) send nothing.

        Parameters
        ----------
        summaries : `Iterable` [`Mapping` [`str`, `Any`]]
            The summaries as plain dicts with the keys ``target_id``,
            ``frames_measured`` and ``observing_night_ids``.
        """
        for summary in summaries:
            self._announce(
                str(summary["target_id"]),
                int(summary.get("frames_measured", 0)),
                list(summary.get("observing_night_ids", [])),
            )

    def _announce(self, target_id: str, frames_measured: int, observing_night_ids: list[str]) -> None:
        """Send the ``quality:measured`` event when frames were measured.

        The event is declared in `backend.public_interface.UI_EVENTS`.

        Parameters
        ----------
        target_id : `str`
            The target whose frames were measured.
        frames_measured : `int`
            How many frames were measured. Nothing is sent for 0.
        observing_night_ids : `list` [`str`]
            The observing nights of the frames measured, sorted.
        """
        if frames_measured <= 0:
            return
        if self._socket_manager is not None:
            self._socket_manager.broadcast_ui_event_sync(
                "quality:measured",
                {
                    "target_id": target_id,
                    "frames_measured": frames_measured,
                    "observing_night_ids": observing_night_ids,
                },
            )
        if self._suggestion_trigger is not None:
            try:
                self._suggestion_trigger([target_id])
            except Exception:  # a refresh trigger must never fail an announcement: log it
                logger.exception("Could not ask for a suggestion refresh after measuring %s", target_id)
        if self._review_trigger is not None:
            try:
                self._review_trigger([target_id])
            except Exception:  # background re-read only: a failure means a slower visit
                logger.debug("Could not ask for a review re-read of %s", target_id, exc_info=True)
