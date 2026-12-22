"""Purpose: Run the frame measurement job for the app and announce its result.

Description: The science library measures a target's light frames and stores
the numbers in the quality database
(`astrometrics.quality.frames.record`). The library also
guards that work: only one run measures a target at a time, and only one run
reads frames at a time in the whole process, so this service does not have to.
It does four small things.

- When the app asks for a measurement, it starts the library call on a
  background thread (so the request returns at once) and announces the result.
- When the app asks for the noise-against-frame-count series, each night's
  contribution or the odd–even difference noise (the RPC's kind
  ``"growth"``, ``"night_contributions"`` or ``"odd_even_difference"``, which
  is `astrometrics.quality.stacks.record_noise_growth`,
  `record_night_contributions` or `record_odd_even_noise`), it starts that
  library call the same way. All of them stack some of a target's
  frames into the target's ``_subsets`` folder, never over the library
  stack, so they take minutes and run only when asked. None starts by itself
  after a stack. The series includes the odd–even difference noise unless the
  caller turns it off.
- When a frame sync or an ingestion has already measured the frames it added,
  it announces the summaries of those runs.
- When the app asks for the stored quality numbers (`query_measurements`), it
  reads them from the library (`quality.records`) and answers with the plain
  list of rows that the screens expect. It also answers the Image Viewer's
  reads of the declared metrics (`list_metrics`), the picture behind each
  row (`resolve_rows`) and the frame to blink against (`choose_blink_pair`),
  turning the app's ids into library objects and the library's models into
  the replies the screens expect.

An announcement is the ``quality:measured`` event sent to every connected app
window, so the screens that show quality numbers can read them again. Every
announcement comes from the summary of the run that stored the rows, never
from a second look at the database.
"""

import logging
import threading
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Protocol

from astrometricslib.exceptions import AstrometricsError
from astrometricslib.reports import QualityMeasurement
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

    def start_frame_measurements(self, target_id: str, limit: int | None = None) -> dict[str, Any]:
        """Start measuring a target's light frames in the background.

        Parameters
        ----------
        target_id : `str`
            The target whose frames to measure.
        limit : `int`, optional
            Measure at most this many frames, newest first.

        Returns
        -------
        result : `dict` [`str`, `Any`]
            ``started`` and ``target_id``.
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

    def query_measurements(
        self,
        metric: str | None = None,
        level: str | None = None,
        target_id: str | None = None,
        observing_night_id: str | None = None,
        camera_id: str | None = None,
        telescope: str | None = None,
        since: str | None = None,
        row_ids: list[int] | None = None,
        latest_only: bool = True,
        variant: str | None = None,
        library_only: bool = False,
    ) -> list[QualityMeasurement]:
        """Read the stored quality measurements as a plain list.

        The library answers with a page of rows; the screens read just the
        rows, as a list, so this gives them that. Cited rows (``row_ids``)
        are read one by one with ``quality.records.get``, so a citation finds
        its row even when a newer one replaced it. Nothing is measured or
        written, and there is no limit.

        Parameters
        ----------
        metric : `str`, optional
            Only this metric.
        level : `str`, optional
            Only subjects of this level (``"frame"``, ``"stack"``, ``"run"``).
        target_id : `str`, optional
            Only this target.
        observing_night_id : `str`, optional
            Only this observing night.
        camera_id : `str`, optional
            Only measurements made with this camera.
        telescope : `str`, optional
            Only measurements made with this telescope.
        since : `str`, optional
            Only measurements made at or after this ISO 8601 time.
        row_ids : `list` [`int`], optional
            Only these rows, exactly as stored.
        latest_only : `bool`, optional
            Give only the newest row for each subject and metric. Defaults to
            `True`.
        variant : `str`, optional
            Only rows about the subset stack with this label.
        library_only : `bool`, optional
            Only rows that are not about a subset stack.

        Returns
        -------
        rows : `list` [`QualityMeasurement`]
            The matching measurements, oldest first.
        """
        records = self._astrometrics.quality.records
        if row_ids is not None:
            # Exactly the cited rows, even when newer ones replaced them.
            found = (records.get(int(row_id)) for row_id in dict.fromkeys(row_ids))
            return [row for row in found if row is not None]
        target = None if target_id is None else self._subjects.target(target_id)
        return list(
            records.query(
                metric=metric,
                level=level,
                target=target,
                night=observing_night_id,
                camera=camera_id,
                telescope=telescope,
                since=since,
                latest_only=latest_only,
                variant=variant,
                library_only=library_only,
            )
        )

    def list_metrics(
        self, name: str | None = None, checkpoint: str | None = None, detail: str = "summary"
    ) -> list[Any]:
        """List the declared quality metrics, short or whole.

        Parameters
        ----------
        name : `str`, optional
            One metric name. The list then holds only that metric.
        checkpoint : `str`, optional
            Only the metrics measured at this checkpoint.
        detail : {``"summary"``, ``"full"``}, optional
            ``"summary"`` (default) gives the name, unit, checkpoint, levels
            and purpose of each; ``"full"`` the whole declaration.

        Returns
        -------
        metrics : `list`
            The declarations (``"full"``) or their short forms, as dicts.

        Raises
        ------
        InvalidArgumentError
            If ``detail`` or ``name`` is unknown.
        """
        from astrometricslib.exceptions import InvalidArgumentError, NotFoundError

        if detail not in ("summary", "full"):
            raise InvalidArgumentError("detail must be one of: summary, full.")
        records = self._astrometrics.quality.records
        if name is not None:
            try:
                specs = [records.get_metric(name)]
            except NotFoundError as error:
                raise InvalidArgumentError(error.message) from error
            if checkpoint is not None:
                specs = [spec for spec in specs if spec.checkpoint.value == checkpoint]
        else:
            specs = records.get_metrics(checkpoint)
        if detail == "full":
            return specs
        return [
            {
                "name": spec.name,
                "unit": spec.unit,
                "checkpoint": spec.checkpoint,
                "levels": tuple(spec.levels),
                "purpose": spec.purpose,
            }
            for spec in specs
        ]

    def resolve_rows(self, row_ids: list[int]) -> Any:
        """Find the picture behind each stored quality row.

        Parameters
        ----------
        row_ids : `list` [`int`]
            The store's row ids, such as the ones a statement cites.

        Returns
        -------
        resolution : `QualityRowResolution`
            The library's answer (`quality.records.get_paths`).
        """
        return self._astrometrics.quality.records.get_paths(row_ids)

    def choose_blink_pair(self, target: str, path: str) -> Any:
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
            The library's answer (`quality.frames.get_blink_partner`).
        """
        return self._astrometrics.quality.frames.get_blink_partner(self._subjects.target(target), path)

    def start_frame_measurements(self, target_id: str, limit: int | None = None) -> dict[str, Any]:
        """Start measuring a target's light frames in the background.

        Parameters
        ----------
        target_id : `str`
            The target whose frames to measure.
        limit : `int`, optional
            Measure at most this many frames, newest first.

        Returns
        -------
        result : `dict` [`str`, `Any`]
            ``started`` (always `True`: the thread was started) and
            ``target_id``. The library decides whether the run goes ahead. If
            this target is already being measured the run returns at once and
            measures nothing. The result of a run that measured arrives as the
            ``quality:measured`` event.
        """

        def run() -> None:
            """Measure the frames; the top of a background thread."""
            try:
                target = self._subjects.target(target_id)
                frames = None
                if limit is not None:
                    # The newest images: the library measures the ones among
                    # them that changed since they were measured.
                    newest = self._astrometrics.targets.frames.query(target, order_by="newest")
                    frames = [frame for frame in newest if not frame.is_spectral][:limit]
                summary = self._astrometrics.quality.frames.record(target, frames=frames)
            except AstrometricsError as error:
                logger.warning(
                    "Measuring the frames of %s failed (%s): %s", target_id, error.code, error.message
                )
                return
            except Exception:  # the top of a background thread: log it, never lose it
                logger.exception("Measuring the frames of %s failed", target_id)
                return
            if summary.already_running:
                logger.info("Measuring the frames of %s was skipped: %s", target_id, "; ".join(summary.notes))
                return
            self._announce(
                summary.target_id,
                summary.frames_measured,
                summary.rows_written,
                list(summary.observing_night_ids),
            )

        threading.Thread(target=run, name=f"quality-measure-{target_id}", daemon=True).start()
        return {"started": True, "target_id": target_id}

    def start_noise_measurement(
        self,
        target_id: str,
        kind: str = "growth",
        maximum_steps: int | None = None,
        include: list[str] | None = None,
        keep_halves: bool | None = None,
    ) -> dict[str, Any]:
        """Start one noise measurement of the library stack in the background.

        The kinds are ``"growth"`` (the noise against the number of frames),
        ``"night_contributions"`` (what each night gave) and
        ``"odd_even_difference"`` (the noise of the difference of two halves).
        Nothing starts one by itself after a stack; a caller asks for it.
        An unknown kind, or an option the chosen kind does not use, is
        refused and the error is logged here.

        Parameters
        ----------
        target_id : `str`
            The target whose library stack to take frames from.
        kind : `str`, optional
            Which measurement to run. Defaults to ``"growth"``.
        maximum_steps : `int`, optional
            ``"growth"`` only: the most subset stacks to make. The library
            default is 4.
        include : `list` [`str`], optional
            ``"growth"`` only: ``"night_contributions"`` also stacks the
            library stack's frames without each night (one more stack per
            night); ``"odd_even_difference"`` also measures the noise of the
            difference of two halves (about one library stack's time). Left
            out, the series includes the odd–even difference.
        keep_halves : `bool`, optional
            ``"odd_even_difference"`` only: keep the two half stacks.

        Returns
        -------
        result : `dict` [`str`, `Any`]
            ``started`` (always `True`: the thread was started) and
            ``target_id``. A failure is logged. The rows the run stored are
            announced as the ``quality:measured`` event.
        """
        options: dict[str, Any] = {
            name: value
            for name, value in (
                ("maximum_steps", maximum_steps),
                ("include", include),
                ("keep_halves", keep_halves),
            )
            if value is not None
        }

        def work() -> tuple[int, list[str]]:
            """Run the measurement and count what it stored.

            Returns
            -------
            counts : `tuple` [`int`, `list` [`str`]]
                The rows written and the observing nights they belong to.

            Raises
            ------
            InvalidArgumentError
                If the kind is unknown or an option does not apply to it.
            """
            from astrometricslib.exceptions import InvalidArgumentError

            used = {"growth": {"maximum_steps", "include"}, "odd_even_difference": {"keep_halves"}}
            if kind not in ("growth", "night_contributions", "odd_even_difference"):
                raise InvalidArgumentError(
                    "kind must be one of: growth, night_contributions, odd_even_difference."
                )
            unused = sorted(set(options) - used.get(kind, set()))
            if unused:
                raise InvalidArgumentError(f"kind {kind!r} does not use: {', '.join(unused)}.")
            stacks = self._astrometrics.quality.stacks
            target = self._subjects.target(target_id)
            if kind == "night_contributions":
                result = stacks.record_night_contributions(target)
            elif kind == "odd_even_difference":
                result = stacks.record_odd_even_noise(target, keep_halves=bool(options.get("keep_halves")))
            else:
                # The app's series includes the odd–even difference noise
                # unless the caller turns it off.
                result = stacks.record_noise_growth(
                    target,
                    maximum_steps=options.get("maximum_steps"),
                    include=options.get("include", ["odd_even_difference"]),
                )
            if kind == "night_contributions":
                return result.rows_written, sorted(entry.night_id for entry in result.nights)
            if kind == "odd_even_difference":
                # The rows belong to the library stack, so no night is listed.
                return result.rows_written, []
            rows = result.rows_written
            nights = {night for subset in result.subsets for night in subset.observing_night_ids}
            if result.night_contributions is not None:
                rows += result.night_contributions.rows_written
                nights.update(entry.night_id for entry in result.night_contributions.nights)
            if result.odd_even_difference is not None:
                rows += result.odd_even_difference.rows_written
            return rows, sorted(nights)

        return self._start_subset_job(target_id, f"noise-{kind}", work)

    def _start_subset_job(
        self, target_id: str, name: str, work: Callable[[], tuple[int, list[str]]]
    ) -> dict[str, Any]:
        """Run one subset-stack job on a background thread and announce it.

        Parameters
        ----------
        target_id : `str`
            The target.
        name : `str`
            A short name for the thread and the log.
        work : `Callable`
            Runs the library call and returns the rows written and the
            observing nights they belong to.

        Returns
        -------
        result : `dict` [`str`, `Any`]
            ``started`` and ``target_id``.
        """

        def run() -> None:
            """Run the job; the top of a background thread."""
            try:
                rows_written, night_ids = work()
            except AstrometricsError as error:
                logger.warning(
                    "The %s run for %s failed (%s): %s", name, target_id, error.code, error.message
                )
                return
            except Exception:  # the top of a background thread: log it, never lose it
                logger.exception("The %s run for %s failed", name, target_id)
                return
            self._announce(target_id, 0, rows_written, night_ids)

        threading.Thread(target=run, name=f"quality-{name}-{target_id}", daemon=True).start()
        return {"started": True, "target_id": target_id}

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
                int(summary.get("rows_written", 0)),
                list(summary.get("observing_night_ids", [])),
            )

    def _announce(
        self, target_id: str, frames_measured: int, rows_written: int, observing_night_ids: list[str]
    ) -> None:
        """Send the ``quality:measured`` event when rows were stored.

        The event is declared in `backend.public_interface.UI_EVENTS`.

        Parameters
        ----------
        target_id : `str`
            The target whose frames were measured.
        frames_measured : `int`
            How many frames the rows belong to.
        rows_written : `int`
            How many rows were stored; 0 when the library did not say.
            Nothing is sent when no frame was measured and no row was stored.
        observing_night_ids : `list` [`str`]
            The observing nights of the frames measured, sorted.
        """
        if rows_written <= 0 and frames_measured <= 0:
            return
        if self._socket_manager is not None:
            self._socket_manager.broadcast_ui_event_sync(
                "quality:measured",
                {
                    "targetId": target_id,
                    "framesMeasured": frames_measured,
                    "rowsWritten": rows_written,
                    "observingNightIds": observing_night_ids,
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
