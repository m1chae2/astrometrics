"""Purpose: `observatory.guiding`, the guide camera, pulses and guider models.

Description: Starts and stops guiding, takes guide
exposures, computes the pulse that corrects a measured drift and follows
the guiding going on now (its root-mean-square (RMS) error, through the
guiding driver the ``guiding_protocol`` setting picks). It runs the
guider calibrations (the pulse-to-pixel calibration, the declination
backlash probe and the guide exposure test). The saved models and the live
guiding are the ``guiding`` part of `observatory.get_status`.
Pulses and guide exposures need `AUTOGUIDING` to be `AUTHORITATIVE`.
`measure_brightness` takes one picture and returns numbers about it.
"""

from typing import Any

from astrometricslib.exceptions import ConfigurationError, ExternalServiceError
from astrometricslib.parameters import resolve_parameter
from wayfindinglib.models.equipment_and_site.guider_calibration import GuiderCalibration
from wayfindinglib.models.session.guide_exposure_ladder import GuideExposureLadder
from wayfindinglib.models.session.guide_frame_brightness import GuideFrameBrightness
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

    def measure_brightness(self, exposure_s: float, *, gain: float | None = None) -> GuideFrameBrightness:
        """Measure how bright what the guide camera sees is.

        It takes one picture and returns numbers only: the median of each of
        6 by 8 blocks, the share of saturated pixels and the noise. The
        picture is kept nowhere and no file is written on the telescope
        computer. The camera's gain is put back afterwards.

        Owner:
            wayfindinglib.observatory.control.guide_brightness.measure_brightness

        Parameters
        ----------
        exposure_s : `float`
            Exposure length in seconds, at most 10.
        gain : `float`, optional
            Camera gain for this picture. `None` keeps the camera's own.

        Returns
        -------
        brightness : `GuideFrameBrightness`
            The numbers.

        Notes
        -----
        Raises `PermissionDeniedError` unless `AUTOGUIDING` is
        `AUTHORITATIVE`; `ConflictError` while PHD2 loops, calibrates or
        guides, a night runs or the camera is in use; and `HardwareError` if
        there is no guide camera of its own, its upload mode is not Client,
        or no picture arrives in time.
        """
        from wayfindinglib.observatory.control import guide_brightness

        return guide_brightness.measure_brightness(self._context, exposure_s, gain)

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

    def _run_exposure_test(
        self,
        exposure_s: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0),
        frames_per_exposure: int | None = None,
        gain: float | None = None,
    ) -> GuideExposureLadder:
        """Find the shortest guide exposure this guide camera needs.

        Takes a short series of guide frames at each exposure length while
        the mount tracks without guiding, and measures how bright the
        guide star is, whether it saturates, and how much its measured
        position jumps from frame to frame. The answer is the shortest
        length that works, or a statement that none did and what to check.
        This commands the guide camera only. Point the guide scope at a
        bright star first.

        Parameters
        ----------
        exposure_s : `tuple` [`float`, ...], optional
            The exposure lengths to try.
        frames_per_exposure : `int`, optional
            Frames at each length. At least 5 are needed. `None` uses
            `FRAMES_PER_EXPOSURE_TEST` (8).
        gain : `float`, optional
            Guide camera gain for the test. `None` leaves it alone.

        Returns
        -------
        test : `GuideExposureLadder`
            One result per length and the recommended exposure.

        Raises
        ------
        ExternalServiceError
            If the telescope computer cannot be reached.
        ConfigurationError
            If no guide camera and guide optics are configured.
        """
        from wayfindinglib.observatory.control import hardware_operations, remote_transfer_tasks
        from wayfindinglib.observatory.performance.guiding import guide_exposure_ladder_tasks
        from wayfindinglib.observatory.performance.guiding.guide_exposure_ladder import (
            FRAMES_PER_EXPOSURE_TEST,
            GUIDE_NOISE_BLUR_FRACTION,
            analyze_guide_exposure_ladder,
        )
        from wayfindinglib.observatory.performance.nights import envelope_assembly, night_analysis

        if frames_per_exposure is None:
            frames_per_exposure = int(resolve_parameter(FRAMES_PER_EXPOSURE_TEST).value)
        context = self._context
        if not remote_transfer_tasks.check_remote_connection(context):
            raise ExternalServiceError(
                "The telescope host is not reachable, so the guide camera cannot be used."
            )
        guide_camera = context.active_guide_camera()
        plate_scale = context.guider_plate_scale_arcsec_per_px()
        if guide_camera is None or plate_scale is None:
            raise ConfigurationError("No guide camera and guide optics are configured.")
        contexts, runs = night_analysis.recorded_sessions(context)
        envelope = night_analysis.performance_envelope(context, None, None, contexts, runs, {})
        ceiling = envelope_assembly.sensor_limits_for_camera(
            context.astrometrics, guide_camera.name
        ).clip_ceiling_adu
        frames = guide_exposure_ladder_tasks.capture_guide_ladder(
            lambda seconds, camera_gain: hardware_operations.guide_expose(context, seconds, camera_gain),
            lambda: hardware_operations.guide_image(context),
            exposure_s,
            frames_per_exposure,
            gain,
        )
        return analyze_guide_exposure_ladder(
            frames,
            plate_scale,
            ceiling,
            envelope.value("guiding_rms_limit") if envelope else None,
            resolve_parameter(GUIDE_NOISE_BLUR_FRACTION).value,
        )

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
