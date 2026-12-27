"""Purpose: `observatory.imaging`, the main camera, filter wheel and focuser.

Description: Takes exposures with the main camera (with a filter change
and dithering between frames), stops the run the app started, turns the
filter wheel, moves the focuser and has it focus. What they do now is the
``imaging``
part of `observatory.get_status`. A capture or
filter change needs `CAPTURE_ORCHESTRATION` to be `AUTHORITATIVE`; a
focuser move or a refocus needs `AUTOFOCUS`.
"""

from astrometricslib import FilterType
from astrometricslib.jobs import background_job
from wayfindinglib.models.planning.observation import DitherConfig
from wayfindinglib.models.session.capture_result import CaptureResult
from wayfindinglib.observatory.control.context import ControlChild

__all__ = ["ImagingControl"]


class ImagingControl(ControlChild):
    """Operate the main camera, the filter wheel and the focuser."""

    @background_job("capture", grace_period_seconds=5.0)
    def capture(
        self,
        exposure_s: float,
        *,
        count: int = 1,
        filter: FilterType | str | None = None,
        dither: DitherConfig | None = None,
        delay_s: float = 0.0,
    ) -> CaptureResult:
        """Take one or more exposures with the main camera.

        Checks first that the run is allowed, before anything reaches a
        device. Turns the filter wheel when `filter` is given, then takes the
        exposures one after another. With `dither`, the pointing shifts
        slightly between frames, so a fixed sensor defect lands on different
        sky in each frame. Ekos takes the pictures and saves them on the
        telescope computer; the call returns once they are found there. The
        run is recorded as a ``capture`` job, and each frame moves the job's
        progress.

        Owner:
            wayfindinglib.observation.execution.ekos_capture.capture

        Parameters
        ----------
        exposure_s : `float`
            Length of each exposure, in seconds.
        count : `int`, optional
            Number of exposures. Defaults to 1.
        filter : `FilterType` or `str`, optional
            Filter to turn to first, by name or a name the wheel can match.
            `None` leaves the wheel where it is.
        dither : `DitherConfig`, optional
            The size of the shift and how often to make it. No dithering
            when omitted. Needs an active telescope and
            camera, and `AUTOGUIDING` to be `AUTHORITATIVE`.
        delay_s : `float`, optional
            Pause between exposures, for example to let the mount settle.

        Returns
        -------
        result : `CaptureResult`
            How many frames were taken, with which filter, and how many
            dithers. ``stopped`` is `True` if `stop` (or a slew or park)
            ended the run early.

        Notes
        -----
        Raises `InvalidArgumentError` if `exposure_s` or `count` is not
        above zero or `delay_s` is negative, `ConflictError` if Ekos is
        closed, not connected or busy, no library target is in view, or a
        dither is asked for without guiding, `PermissionDeniedError` unless
        `CAPTURE_ORCHESTRATION` (and, to dither, `AUTOGUIDING`) is
        `AUTHORITATIVE`, `ConfigurationError` when a dither cannot be sized,
        and `HardwareError` if the camera does not start an exposure or the
        filter wheel does not turn.
        """
        from wayfindinglib.observation.execution.ekos_capture import capture

        return capture(
            self._context, exposure_s, count=count, filter_name=filter, dither=dither, delay_s=delay_s
        )

    def stop(self) -> None:
        """Stop the capture run this app started, and abort its exposure.

        The run ends cleanly after the frame it is on is dropped; the frames
        already taken are kept, and the run's result has ``stopped`` set.
        Only a run started by this app is stopped. When this app has no run
        going, nothing is sent to the camera, so a run started by another
        program (Ekos, for example) is never touched. A slew or park does
        the same before it moves.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.stop_capture

        Notes
        -----
        Raises `PermissionDeniedError` unless `CAPTURE_ORCHESTRATION` is
        `AUTHORITATIVE`, even when no run is going.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.stop_capture(self._context)

    def set_filter(self, filter: FilterType | str) -> None:
        """Turn the filter wheel to a filter.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.set_filter

        Parameters
        ----------
        filter : `FilterType` or `str`
            The filter's name, or a name the wheel can match to one.

        Notes
        -----
        Raises `NotFoundError` if the wheel has no such filter and
        `HardwareError` if it does not turn.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.set_filter(self._context, filter)

    def move_focuser(self, steps: int) -> None:
        """Move the focuser by a number of steps.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.move_focuser

        Parameters
        ----------
        steps : `int`
            Steps to move; the sign gives the direction.

        Notes
        -----
        Raises `HardwareError` if the focuser refuses the move.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.move_focuser(self._context, steps)

    def refocus(self) -> None:
        """Have the telescope focus itself now, and return when it has.

        The program on the telescope computer runs the autofocus. During a
        night the picture being taken is finished first, and the night then
        goes on. A focus that fails leaves the focuser where it was.

        Owner:
            wayfindinglib.observation.execution.ekos_focus.refocus

        Notes
        -----
        Raises `ConflictError` if it cannot focus now,
        `ExternalServiceError` if the telescope cannot be reached,
        `HardwareError` if the focus failed and `PermissionDeniedError` in
        monitor mode.
        """
        from wayfindinglib.observation.execution import ekos_focus

        ekos_focus.refocus(self._context)
