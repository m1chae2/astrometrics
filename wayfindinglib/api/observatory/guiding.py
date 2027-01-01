"""Purpose: `observatory.guiding`, the guide camera, pulses and guider models.

Description: Starts and stops guiding, takes guide
exposures, computes the pulse that corrects a measured drift and follows
the guiding going on now (its root-mean-square (RMS) error, through the
guiding driver the ``guiding_protocol`` setting picks). It saves the
guider's calibrations. The saved models and the live guiding are the
``guiding`` part of `observatory.get_status`.
Pulses and guide exposures need `AUTOGUIDING` to be `AUTHORITATIVE`.
"""

from typing import Any

from wayfindinglib.models.equipment_and_site.guider_calibration import GuiderCalibration
from wayfindinglib.models.session.guiding_run import GuidingRunSummary
from wayfindinglib.models.session.telemetry import GuidingSpectrumAnalysis
from wayfindinglib.observatory.control.context import ControlChild

__all__ = ["GuidingControl"]


class GuidingControl(ControlChild):
    """Operate the guide camera and the guider's saved models."""

    def start(self, *, exposure_s: float | None = None, gain: float | None = None) -> None:
        """Start guiding.

        Ekos guides: it picks a star, calibrates when it must, and the call
        returns once the guider guides.
        ``observatory.get_status(parts=["guiding"])`` shows the progress.

        Owner:
            wayfindinglib.observation.execution.ekos_guide.start

        Parameters
        ----------
        exposure_s : `float`, optional
            Guide exposure length in seconds. The guider's last one when
            omitted.
        gain : `float`, optional
            Not used: Ekos and PHD2 keep their own gain.

        Notes
        -----
        Raises `PermissionDeniedError` unless `AUTOGUIDING` is
        `AUTHORITATIVE`; `ConflictError` if a night or a capture owns the
        telescope, the mount is parked, moving or not tracking, an alignment
        runs, or the software on the telescope is closed; `HardwareError` if
        the guider does not come to guide; and `ExternalServiceError` if there
        is no Ekos to reach.
        """
        from wayfindinglib.observation.execution import ekos_guide

        ekos_guide.start(self._context, exposure_s, gain)

    def stop(self) -> None:
        """Stop guiding.

        Stopping when nothing guides does nothing. During a night it raises
        `ConflictError`: Ekos guides by itself then. Monitor mode refuses a
        stop.

        Owner:
            wayfindinglib.observation.execution.ekos_guide.stop

        Notes
        -----
        Raises `PermissionDeniedError` unless `AUTOGUIDING` is
        `AUTHORITATIVE`.
        """
        from wayfindinglib.observation.execution import ekos_guide

        ekos_guide.stop(self._context)

    def capture(self, exposure_s: float, *, gain: float | None = None) -> None:
        """Take one exposure with the guide camera.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.capture_guide_frame

        Parameters
        ----------
        exposure_s : `float`
            Exposure length in seconds.
        gain : `float`, optional
            Camera gain to set first. `None` leaves it alone.

        Notes
        -----
        Raises `PermissionDeniedError` unless `AUTOGUIDING` is
        `AUTHORITATIVE`, and `HardwareError` if the camera does not start.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.capture_guide_frame(self._context, exposure_s, gain=gain)

    def _pulse(self, direction: str, duration_ms: float) -> bool:
        """Send one guide pulse to the mount.

        Parameters
        ----------
        direction : `str`
            ``"north"``, ``"south"``, ``"east"`` or ``"west"``.
        duration_ms : `float`
            Pulse length in milliseconds.

        Returns
        -------
        success : `bool`
            Whether the pulse command was accepted.
        """
        from wayfindinglib.observatory.control import hardware_operations

        return hardware_operations.pulse(self._context, direction, duration_ms)

    def _get_image(self) -> Any:
        """Return the guide camera's last image.

        Returns
        -------
        image : `Any`
            The last image data the guide camera sent.
        """
        from wayfindinglib.observatory.control import hardware_operations

        return hardware_operations.guide_image(self._context)

    def _drain_external_pulses(self) -> list[dict[str, Any]]:
        """Return and clear the guide pulses another program sent.

        Lets this app watch guiding that KStars/Ekos or PHD2 commands
        directly on the mount.

        Returns
        -------
        pulses : `list` [`dict`]
            Guide pulses seen since the last call.
        """
        from wayfindinglib.observatory.control import hardware_operations

        return hardware_operations.drain_external_pulses(self._context)

    def _save_calibration(self, calibration: GuiderCalibration) -> None:
        """Save a measured guider calibration.

        Parameters
        ----------
        calibration : `GuiderCalibration`
            The calibration, keyed by its own id.
        """
        self._context.butler.put(calibration, "guider_calibration", {"id": calibration.id})

    def _save_spectrum_analysis(self, analysis: GuidingSpectrumAnalysis) -> None:
        """Save `analysis` as the active mount's periodic error model.

        The model belongs to the mount, so it is keyed by the active
        telescope and replaced on every save.

        Parameters
        ----------
        analysis : `GuidingSpectrumAnalysis`
            The fitted model.
        """
        self._context.save_guiding_spectrum_analysis(analysis)

    def _save_run(self, run: GuidingRunSummary) -> None:
        """Save one guiding run, replacing an earlier read of the same run.

        Parameters
        ----------
        run : `GuidingRunSummary`
            The run, keyed by its guide log's name and its place in it.
        """
        self._context.save_guiding_run(run)
