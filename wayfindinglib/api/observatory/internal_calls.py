"""Purpose: The calls of the Wayfinder that only the simulator uses.

Description: The simulator copies what the real equipment does, so it needs
to list and save guider calibrations and focus models, and to measure the
mount's errors, the focus drift and the sky from past nights. No other
program needs these, so they are left out of the public calls.
`Wayfinder` builds this object when the simulator first asks for
``wayfinder._internal``. A test pins the list.
"""

from __future__ import annotations

from astrometricslib.arguments import Page, TimeInput
from wayfindinglib.models.equipment_and_site.focus_model import FocusModel
from wayfindinglib.models.equipment_and_site.focus_temperature_fit import FocusSource, FocusTemperatureFit
from wayfindinglib.models.equipment_and_site.guider_calibration import GuiderCalibration
from wayfindinglib.models.session.sky_rate_prediction import SkyRatePrediction
from wayfindinglib.models.session.telemetry import GuidingSpectrumAnalysis
from wayfindinglib.models.session.unguided_mount_error import UnguidedMountError
from wayfindinglib.observatory.control.context import ControlChild

__all__ = ["InternalCalls"]


class InternalCalls(ControlChild):
    """Records and measurements for the simulator."""

    def query_guider_calibrations(self, limit: int | None = None, offset: int = 0) -> Page[GuiderCalibration]:
        """List every saved guider calibration, oldest first.

        The status shows only the calibration of the active equipment.
        This reads them all, for every telescope and camera pairing.

        Owner:
            wayfindinglib.observatory.control.control_records.query_guider_calibrations

        Parameters
        ----------
        limit : `int`, optional
            The most records to return. Every one when omitted.
        offset : `int`, optional
            How many records to skip.

        Returns
        -------
        calibrations : `Page` [`GuiderCalibration`]
            The saved records in order of ``calibrated_at``.
        """
        from wayfindinglib.observatory.control.control_records import query_guider_calibrations

        return query_guider_calibrations(self._context, limit=limit, offset=offset)

    def create_guider_calibration(
        self, calibration: GuiderCalibration, force: bool = False
    ) -> GuiderCalibration:
        """Save a guider calibration that was measured elsewhere.

        Use this when the numbers come from a tool outside this library,
        such as PHD2's own calibration, or from a copy of an earlier record.
        The delegation rules treat the record like one measured here.
        Nothing is sent to a device.

        Owner:
            wayfindinglib.observatory.control.control_records.create_guider_calibration

        Parameters
        ----------
        calibration : `GuiderCalibration`
            The record. Its ``source_note`` says where the numbers came
            from; its id has at most 100 characters.
        force : `bool`, optional
            Replace a saved record that has the same id. `False` refuses
            instead.

        Returns
        -------
        calibration : `GuiderCalibration`
            The saved record.

        Notes
        -----
        Raises `InvalidArgumentError` if a number is out of range, the id
        or source note is empty or too long, or the id is already saved
        and `force` is false.
        """
        from wayfindinglib.observatory.control.control_records import create_guider_calibration

        return create_guider_calibration(self._context, calibration, force=force)

    def query_focus_models(self, limit: int | None = None, offset: int = 0) -> Page[FocusModel]:
        """List every saved focus model, oldest first.

        The status shows only the focus model of the active equipment.
        This reads them all, for every telescope and camera pairing.

        Owner:
            wayfindinglib.observatory.control.control_records.query_focus_models

        Parameters
        ----------
        limit : `int`, optional
            The most records to return. Every one when omitted.
        offset : `int`, optional
            How many records to skip.

        Returns
        -------
        focus_models : `Page` [`FocusModel`]
            The saved records in order of ``calibrated_at``.
        """
        from wayfindinglib.observatory.control.control_records import query_focus_models

        return query_focus_models(self._context, limit=limit, offset=offset)

    def create_focus_model(self, focus_model: FocusModel, force: bool = False) -> FocusModel:
        """Save a focus model that was measured elsewhere.

        Use this when the numbers come from a focus run in another tool or
        from a copy of an earlier record. The delegation rules treat the
        record like one fitted here. Nothing is sent to a device.

        Owner:
            wayfindinglib.observatory.control.control_records.create_focus_model

        Parameters
        ----------
        focus_model : `FocusModel`
            The record. Its ``source_note`` says where the numbers came
            from; its id has at most 100 characters.
        force : `bool`, optional
            Replace a saved record that has the same id. `False` refuses
            instead.

        Returns
        -------
        focus_model : `FocusModel`
            The saved record.

        Notes
        -----
        Raises `InvalidArgumentError` if a value is out of range, the id
        or source note is empty or too long, or the id is already saved
        and `force` is false.
        """
        from wayfindinglib.observatory.control.control_records import create_focus_model

        return create_focus_model(self._context, focus_model, force=force)

    def measure_spectrum(
        self, night: str | None = None, *, exclude_nights: list[str] | None = None
    ) -> GuidingSpectrumAnalysis:
        """Work out the guiding spectrum from the samples, storing nothing.

        It shows what the guider left uncorrected, not the mount's unguided
        error (use `measure_unguided_error` for that).

        Owner:
            wayfindinglib.observatory.performance.guiding.mount_error_tasks.measure_guiding_spectrum

        Parameters
        ----------
        night : `str`, optional
            Use only this observing night. Every recorded night when omitted.
        exclude_nights : `list` [`str`], optional
            Nights to leave out, for a leave-one-out check.

        Returns
        -------
        analysis : `GuidingSpectrumAnalysis`
            The repeating-error size, the dominant periods and the Dec
            backlash estimate. Its ``message`` says when there were too few
            samples.
        """
        from wayfindinglib.observatory.performance.guiding.mount_error_tasks import measure_guiding_spectrum

        return measure_guiding_spectrum(self._context, night, exclude_nights)

    def measure_unguided_error(
        self, night: str | None = None, *, exclude_nights: list[str] | None = None
    ) -> UnguidedMountError:
        """Measure the mount's own error from the recorded guide logs.

        A guide log holds the error the guide star showed and every
        correction the guider sent. Adding the corrections back (signed
        pulse length times the guide rate) gives the error the mount would
        have made unguided. This fits, for each guiding run, the mount's
        periodic error in right ascension (period, amplitude and phase, each
        with its uncertainty) and, on both axes, the slow drift and the
        random jitter that remain. It then pools the runs. Nothing is
        stored.

        Amplitudes are zero to peak in arcseconds on the sky, periods are in
        seconds, phases are in radians, drifts are in arcseconds per minute.
        The size of the reconstructed error rests on the guide rate the log
        states. The random terms include the guide star's measurement noise,
        so they are upper bounds on the mount's own jitter.

        Owner:
            wayfindinglib.observatory.performance.guiding.mount_error_tasks.measure_unguided_mount_error

        Parameters
        ----------
        night : `str`
            Measure only this observing night. Every recorded night when
            omitted.
        exclude_nights : `list` [`str`], optional
            Nights to leave out, for a leave-one-out check.

        Returns
        -------
        result : `UnguidedMountError`
            ``runs`` (one entry per guiding run with samples and guide
            rates), ``summary`` (the pooled repeating error and the pooled
            drift and random terms) and ``excluded_nights``. A run too short
            or too sparse for a repeating-error fit says so in its ``notes``.
        """
        from wayfindinglib.observatory.performance.guiding.mount_error_tasks import (
            measure_unguided_mount_error,
        )

        return measure_unguided_mount_error(self._context, night, exclude_nights)

    def measure_focus_temperature(
        self, *, exclude_nights: list[str] | None = None, source: FocusSource = "both"
    ) -> FocusTemperatureFit:
        """Fit how the best focus moves with temperature.

        Uses the active telescope and camera's own history: the position
        Ekos chose in each recorded autofocus run, and the focuser position
        and temperature in the light-frame headers each time the position
        changed. Each filter gets its own offset and all share one slope.

        Owner:
            wayfindinglib.observatory.performance.focus.focus_model_tasks.measure_focus_temperature_coefficient

        Parameters
        ----------
        exclude_nights : `list` [`str`], optional
            Nights to leave out, for a leave-one-out check.
        source : `str`, optional
            ``"autofocus_runs"``, ``"frames"`` or ``"both"`` (the default: a
            night with autofocus runs uses them, and frame headers fill the
            other nights).

        Returns
        -------
        fit : `FocusTemperatureFit`
            The slope in focuser steps per degree Celsius with its
            uncertainty, the pairs and nights used, and the temperature range
            it covers. With too little history the slope is `None` and
            ``message`` says why.

        Notes
        -----
        Raises `InvalidArgumentError` for an unknown `source`.
        """
        from wayfindinglib.observatory.performance.focus.focus_model_tasks import (
            measure_focus_temperature_coefficient,
        )

        return measure_focus_temperature_coefficient(self._context, exclude_nights, source)

    def measure_star_width(self) -> float | None:
        """Give the usual star width of the active telescope and camera.

        It is the median over their light frames, the one the equipment
        limits are worked out with.

        Owner:
            wayfindinglib.observatory.performance.nights.performance_envelope_tasks.get_performance_envelope

        Returns
        -------
        width : `float` or `None`
            Full width at half maximum in arcseconds. `None` when no
            telescope and camera are chosen, or no star width is measured
            yet.
        """
        from wayfindinglib.observatory.performance.nights.performance_envelope_tasks import (
            get_performance_envelope,
        )

        envelope = get_performance_envelope(self._context)
        if envelope is None or envelope.value("trailing_limit") is None:
            return None
        return float(envelope.limit_inputs["trailing_limit"]["fwhm_arcsec"])

    def predict_sky_rate(
        self,
        ra_deg: float,
        dec_deg: float,
        *,
        time: TimeInput | None = None,
        filter_name: str | None = None,
        exclude_nights: list[str] | None = None,
    ) -> SkyRatePrediction:
        """Predict the sky background rate for a pointing and a time.

        Uses the sky model fitted to the sky rates of the active telescope
        and camera's own frames: a dark-sky level, an airmass term and a
        Moon term. The prediction is labeled with its error on nights it was
        not fitted to.

        Owner:
            wayfindinglib.observatory.performance.capture.sky_rate_tasks.predict_sky_rate

        Parameters
        ----------
        ra_deg : `float`
            Right ascension the telescope points at, in ICRS degrees (as
            catalogs and plate solutions give it).
        dec_deg : `float`
            Declination the telescope points at, in ICRS degrees.
        time : `str`, `datetime` or `astropy.time.Time`, optional
            The moment. Now when omitted. Text without a time zone is UTC.
        filter_name : `str`, optional
            The filter. The setting with the most fitted nights when omitted.
        exclude_nights : `list` [`str`], optional
            Nights whose frames are left out of the model, for a
            leave-one-out check.

        Returns
        -------
        prediction : `SkyRatePrediction`
            The rate in electrons and in ADU per second per pixel, the
            Moon-free rate, and the model's error. When there is no model, or
            the pointing is below the horizon, the rates are `None` and
            ``message`` says why.

        Notes
        -----
        Raises `InvalidArgumentError` if `time` cannot be read or the
        declination is outside -90 to 90 degrees.
        """
        from wayfindinglib.observatory.performance.capture.sky_rate_tasks import predict_sky_rate

        return predict_sky_rate(
            self._context, ra_deg, dec_deg, time=time, filter_name=filter_name, exclude_nights=exclude_nights
        )
