"""Purpose: Work out how uncertain each extracted brightness is.

Description: The extractor adds up the light in a box across the streak and
subtracts the sky. This module holds the noise model behind that sum and the
rules for carrying the resulting uncertainty through the later steps of
pre-processing.

The noise model (the CCD model, for a camera that counts electrons):

1. Light arrives as separate particles, so a pixel that collected `N`
   electrons scatters by `sqrt(N)` electrons from one exposure to the next
   (Poisson noise). The pixel holds the source and the sky together, so this
   term uses the whole pixel value. The camera's gain (electrons per ADU,
   the step of the stored number) turns ADU into electrons.
2. Every pixel gets the read noise, in electrons, each time the sensor is read.
3. The box total subtracts a sky level, and that level is itself measured
   from a few pixels, so it carries its own error (see `measure_sky` in
   `spectrum_extractor`).

The variance (the square of the 1-sigma error) of one pixel `p`, in stored
units squared, is ``a * p + b``. See `PixelNoiseModel`. A box total with
pixel weights `w` has variance ``sum(w**2 * (a * p + b))`` plus the sky
term. The weight is squared because a pixel counted for a fraction `w` of
itself adds `w` times its value and so `w**2` times its variance. A box of
whole pixels has ``sum(w**2) = n_pix``, which is the "n_pix times read noise
squared" form of the read term.

The later steps in pre-processing each multiply a sample by a factor (the
usable-sample mask keeps or drops it, the quantum-efficiency correction, the
instrument response and the extinction correction each scale it). A sample
scaled by `f` has its error scaled by `abs(f)`, so its variance scales by
`f**2`. `propagate_calibration_errors` applies the same factors the
brightness received.

A stack is noisier than those terms say, and its neighboring lines share
noise. Both are measured on the empty sky of the same image and kept in the
model (`PixelNoiseModel.excess_variance` and `row_correlation`; see
`empty_sky_noise`).

Two limits of this model, which a reader should keep in mind:

* The extractor reads each sample at a position that is usually between two
  columns, and it combines the two columns with linear weights ``1 - u`` and
  ``u``. The variance of that combination is ``(1 - u)**2 * V1 + u**2 * V2``
  plus the noise the two columns share. Neighbouring samples share a column,
  and lining up the frames of a stack blends columns too, so their errors are
  correlated (not independent). The error array holds each sample's own
  1-sigma error. An average or a sum over several samples needs the
  correlation as well: pass `PixelNoiseModel.sample_correlation` to the
  functions here, or build the covariance with `noise_covariance`.
* The model assumes the image is a bias-subtracted, dark-subtracted frame in
  which one stored unit is a fixed number of ADU. A flat-fielded frame has a
  gain that varies a little from pixel to pixel, and this model ignores that.
"""

import math
import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from astrometricslib.foundation.constants import FULL_SCALE_COUNTS
from astrometricslib.models.camera_profile import CameraProfile
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.photometry.pre_processing.detector_noise import resolve_detector_noise
from astrometricslib.pipelines.shared.quality.clipped_frames import frame_is_clipped_at_zero
from astrometricslib.pipelines.shared.quality.saturation import is_normalised_stack_scale
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_extinction import (
    ExtinctionCorrection,
    extinction_correction_factor,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.held_parameter_values import held_value
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    InstrumentResponse,
    instrument_response_correction_factor,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.quantum_efficiency_correction import (
    QuantumEfficiencyCurve,
    quantum_efficiency_correction_factor,
)

# The variance of the median of `n` normal numbers is `pi / 2` times the
# variance of one number divided by `n`, for large `n`. For the few pixels in
# one sky band the true value is lower, and it depends on whether `n` is even
# or odd (an even count averages the two middle numbers, which lowers the
# variance). A simulation of 200,000 draws gave the ratio of the true variance
# to the large-`n` value as 0.755, 0.819, 0.856, 0.878, 0.897, 0.908 and 0.933
# for n = 4, 6, 8, 10, 12, 14 and 20, and 0.910, 0.943, 0.954, 0.965, 0.970 and
# 0.982 for n = 5, 7, 9, 11, 15 and 21. The forms `n / (n + 1.4)` for even `n`
# and `n / (n + 0.4)` for odd `n` reproduce every one of those to within 0.012.
MEDIAN_VARIANCE_PI_OVER_TWO = math.pi / 2.0
MEDIAN_VARIANCE_EVEN_OFFSET = TunedParameter(
    name="spectroscopy.median_variance_even_offset",
    default=1.4,
    unit="count",
    description="Offset in the small-sample median variance estimate for an even sample count.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-07",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("unit tests only",),
)
MEDIAN_VARIANCE_ODD_OFFSET = TunedParameter(
    name="spectroscopy.median_variance_odd_offset",
    default=0.4,
    unit="count",
    description="Offset in the small-sample median variance estimate for an odd sample count.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-07",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("unit tests only",),
)

# The wavelength range over which the signal-to-noise numbers are taken, in
# Angstroms. Below 4200 A the spectrum is faint and the Balmer lines crowd
# together, and above 8000 A the sensor's quantum efficiency falls steeply
# (see `instrument_response`). This is the range the instrument response is
# fitted over, so it is the range later stages trust.
SIGNAL_TO_NOISE_MINIMUM_WAVELENGTH_ANGSTROM = TunedParameter(
    name="spectroscopy.signal_to_noise_minimum_wavelength_angstrom",
    default=4200.0,
    unit="Å",
    description="The short end of the wavelength range over which signal-to-noise is taken.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D31",
    allowed_range=(3800.0, 5000.0),
    # A sample is a stored star spectrum.
    minimum_sample=20,
)
SIGNAL_TO_NOISE_MAXIMUM_WAVELENGTH_ANGSTROM = TunedParameter(
    name="spectroscopy.signal_to_noise_maximum_wavelength_angstrom",
    default=8000.0,
    unit="Å",
    description="The long end of the wavelength range over which signal-to-noise is taken.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D31",
    allowed_range=(7000.0, 10000.0),
    # A sample is a stored star spectrum.
    minimum_sample=20,
)


def median_variance_factor(sample_count: int) -> float:
    """Give the variance of a median relative to the variance of one pixel.

    Parameters
    ----------
    sample_count : `int`
        How many pixels the median was taken from.

    Returns
    -------
    factor : `float`
        The variance of the median of `sample_count` normal pixels divided by
        the variance of one pixel: ``(pi / 2) / (n + 1.4)`` for an even `n`
        and ``(pi / 2) / (n + 0.4)`` for an odd one. Multiply it by the pixel
        variance to get the variance of the sky level.
    """
    offset = (
        held_value(MEDIAN_VARIANCE_EVEN_OFFSET)
        if sample_count % 2 == 0
        else held_value(MEDIAN_VARIANCE_ODD_OFFSET)
    )
    return MEDIAN_VARIANCE_PI_OVER_TWO / (sample_count + offset)


def rejection_variance_scale(rejected_fraction: np.ndarray, frames: int) -> np.ndarray:
    """Give how much noisier a stack pixel is when frames were rejected.

    A stack pixel is the average of the frames the stacker kept. With `K`
    frames kept out of `N`, its variance is `N / K` times that of a pixel
    that kept them all. The rejection map holds the fraction of the pixel's
    values thrown away, ``(N - K) / N``, so the factor is ``1 / (1 -
    fraction)``. At least one frame is always kept, so the factor is at most
    `frames`. A missing (not finite) fraction counts as no rejection.

    Parameters
    ----------
    rejected_fraction : `numpy.ndarray`
        The rejection map: for each pixel, the fraction of its values that
        the stacker threw away, 0 to 1.
    frames : `int`
        How many frames were stacked. At least 1.

    Returns
    -------
    scale : `numpy.ndarray`
        The variance factor of each pixel, from 1 to `frames`.
    """
    kept_fraction = 1.0 - np.nan_to_num(np.asarray(rejected_fraction, dtype=float), nan=0.0)
    return 1.0 / np.clip(kept_fraction, 1.0 / max(frames, 1), 1.0)


@dataclass(frozen=True)
class PixelNoiseModel:
    """How much a stored pixel value scatters from one exposure to the next.

    The stored value `p` is the ADU count divided by `adu_per_stored_unit`
    and averaged over `frames_averaged` frames. A raw camera frame has
    ``adu_per_stored_unit = 1`` and ``frames_averaged = 1``. A Siril stack
    saved as floating point holds the average of its frames as a fraction of
    full scale, so there ``adu_per_stored_unit`` is 65535 and
    ``frames_averaged`` is the number of stacked frames.

    One pixel's variance, in stored units squared, is ``a * p + b`` with
    ``a = 1 / (gain * adu_per_stored_unit * frames_averaged)`` and
    ``b = (read_noise / gain)**2 / (adu_per_stored_unit**2 * frames)``.
    A raw frame gives the familiar ``p / gain + (read_noise / gain)**2`` in
    ADU squared. Stacking and registration smooth the noise a little and make
    neighbouring pixels slightly correlated, which this model ignores, so
    the variance of a stack is approximate.

    Attributes
    ----------
    gain_e_per_adu : `float`
        Electrons per ADU. Above zero.
    read_noise_e : `float`
        Read noise in electrons, root mean square. Zero or more.
    gain_is_assumed : `bool`
        `True` when no source gave the gain and 1 electron per ADU was
        assumed.
    read_noise_is_assumed : `bool`
        `True` when no source gave the read noise and zero was assumed.
    adu_per_stored_unit : `float`
        ADU in one stored unit. Above zero.
    frames_averaged : `int`
        How many frames were averaged into each stored pixel. At least 1.
    frames_are_assumed : `bool`
        `True` when the frame is a stack but its header gives no frame count,
        so one frame was assumed. The variance is then too large by the true
        frame count.
    rejection_map_used : `bool`
        `True` when the model also has the stack's rejection map, so the
        variance of a pixel where frames were rejected is raised by the
        number of frames lost (see `rejection_variance_scale`).
    variance_scale : `numpy.ndarray` or `None`
        The image-sized map of that factor, or `None` without a rejection
        map. Not part of the stored record, and not compared.
    profile_gap_reason : `str` or `None`
        Why the camera profile gave no gain or read noise for this frame's
        setting, or `None` when it gave both (see
        `DetectorNoise.profile_gap_reason`).
    offset_fallback_note : `str` or `None`
        A sentence saying the profile's entry was measured at another offset
        and used for this frame, or `None` when the entry matched (see
        `DetectorNoise.offset_fallback_note`).
    excess_variance : `float`
        The variance of one pixel that the photon and read noise do not
        explain, measured on the image's empty sky, in stored units squared
        (see `empty_sky_noise`). Zero when it was not measured.
    row_correlation : `tuple` [`float`]
        How much noise the readings of lines 1, 2, ... apart along the
        spectrum share, as a correlation from 0 to 1. Empty when it was not
        measured.
    """

    gain_e_per_adu: float = 1.0
    read_noise_e: float = 0.0
    gain_is_assumed: bool = True
    read_noise_is_assumed: bool = True
    adu_per_stored_unit: float = 1.0
    frames_averaged: int = 1
    frames_are_assumed: bool = False
    rejection_map_used: bool = False
    variance_scale: np.ndarray | None = field(default=None, compare=False, repr=False)
    profile_gap_reason: str | None = None
    offset_fallback_note: str | None = None
    excess_variance: float = 0.0
    row_correlation: tuple[float, ...] = ()

    @property
    def sample_correlation(self) -> tuple[float, ...]:
        """Give the correlation of the samples of a spectrum.

        A sample blends two lines with the weights ``1 - u`` and ``u``, and
        `u` drifts along a tilted trail. This is the correlation averaged
        over every `u`: with `c_k` the correlation of lines `k` apart, two
        samples `k` apart share ``2/3 * c_k + 1/6 * (c_(k-1) + c_(k+1))`` and
        one sample has ``2/3 + 1/3 * c_1``.

        Returns
        -------
        correlation : `tuple` [`float`]
            The correlation of samples 1, 2, ... apart, or an empty tuple
            when the lines' was not measured.
        """
        if not self.row_correlation:
            return ()
        lines = (1.0, *self.row_correlation, 0.0, 0.0)
        own = 2.0 / 3.0 + lines[1] / 3.0
        return tuple(
            (2.0 / 3.0 * lines[lag] + (lines[lag - 1] + lines[lag + 1]) / 6.0) / own
            for lag in range(1, len(lines) - 1)
        )

    @property
    def poisson_coefficient(self) -> float:
        """Give `a`, the variance added per stored unit of pixel value.

        Returns
        -------
        coefficient : `float`
            ``1 / (gain * adu_per_stored_unit * frames_averaged)``.
        """
        return 1.0 / (self.gain_e_per_adu * self.adu_per_stored_unit * self.frames_averaged)

    @property
    def read_variance(self) -> float:
        """Give `b`, the read-noise variance of one pixel.

        Returns
        -------
        variance : `float`
            ``(read_noise / gain)**2 / (adu_per_stored_unit**2 * frames)``,
            in stored units squared.
        """
        return (
            self.read_noise_e / self.gain_e_per_adu / self.adu_per_stored_unit
        ) ** 2 / self.frames_averaged

    def box_variance(
        self, pixels: np.ndarray, weights: np.ndarray, pixel_scale: np.ndarray | None = None
    ) -> float:
        """Give the variance of a weighted sum of pixels, before the sky term.

        The Poisson term sums the raw pixel values without clipping them at
        zero. A pixel of a faint sky can read slightly below zero from read
        noise, and clipping each one would bias the sum high. The total is
        clipped at zero at the end.

        Parameters
        ----------
        pixels : `numpy.ndarray`
            The raw pixel values in the box (source and sky together), in
            stored units.
        weights : `numpy.ndarray`
            The fraction of each pixel inside the box, 0 to 1.
        pixel_scale : `numpy.ndarray`, optional
            The variance factor of each box pixel from the rejection map
            (`rejection_variance_scale`). Left out, every pixel counts as
            having kept all its frames.

        Returns
        -------
        variance : `float`
            ``a * sum(w**2 * s * p)`` (not below zero) plus ``(b + e) *
            sum(w**2 * s)``, in stored units squared, with ``s`` the pixel's
            factor (1 without a map) and ``e`` the `excess_variance`.
        """
        squared_weights = np.asarray(weights, dtype=float) ** 2
        if pixel_scale is not None:
            squared_weights = squared_weights * np.asarray(pixel_scale, dtype=float)
        poisson = max(self.poisson_coefficient * float(np.sum(squared_weights * pixels)), 0.0)
        return poisson + (self.read_variance + self.excess_variance) * float(np.sum(squared_weights))

    def as_record(self) -> dict[str, object]:
        """Give the model's numbers as plain Python values.

        Returns
        -------
        record : `dict`
            ``gain_e_per_adu``, ``read_noise_e``, ``gain_is_assumed``,
            ``read_noise_is_assumed``, ``adu_per_stored_unit``,
            ``frames_averaged``, ``frames_are_assumed``,
            ``rejection_map_used``, ``profile_gap_reason``,
            ``offset_fallback_note``, ``excess_variance`` and
            ``row_correlation``.
        """
        return {
            "gain_e_per_adu": float(self.gain_e_per_adu),
            "read_noise_e": float(self.read_noise_e),
            "gain_is_assumed": bool(self.gain_is_assumed),
            "read_noise_is_assumed": bool(self.read_noise_is_assumed),
            "adu_per_stored_unit": float(self.adu_per_stored_unit),
            "frames_averaged": int(self.frames_averaged),
            "frames_are_assumed": bool(self.frames_are_assumed),
            "rejection_map_used": bool(self.rejection_map_used),
            "profile_gap_reason": self.profile_gap_reason,
            "offset_fallback_note": self.offset_fallback_note,
            "excess_variance": float(self.excess_variance),
            "row_correlation": tuple(self.row_correlation),
        }


def build_pixel_noise_model(
    profile: CameraProfile | None,
    header: Any,
    data: np.ndarray,
    rejection_map: np.ndarray | None = None,
) -> PixelNoiseModel:
    """Pick the noise model for one frame.

    The gain and read noise come from `resolve_detector_noise` (the camera
    profile's entry for the frame's own gain, offset and binning first, then
    the ``EGAIN`` and ``RDNOISE`` header cards, then an
    assumed 1 electron per ADU and no read noise). A frame stored as 32-bit
    floating point (``BITPIX`` -32) is a Siril stack in fractions of full
    scale, whatever its brightest pixel reads (see `intensity_scale`), so one
    stored unit is 65535 ADU and the frame count comes from the ``STACKCNT``
    card.

    Parameters
    ----------
    profile : `CameraProfile` or `None`
        The camera's profile.
    header : `astropy.io.fits.Header` or `dict` or `None`
        The frame's header.
    data : `numpy.ndarray`
        The frame's pixels. Used to tell whether the frame is cut off at
        zero and to match the rejection map's shape.
    rejection_map : `numpy.ndarray`, optional
        The stack's rejection map: for each pixel, the fraction of its values
        the stacker threw away. Used only for a stack of the same shape as
        `data`. Left out, every pixel is taken to have kept all its frames.

    Returns
    -------
    model : `PixelNoiseModel`
        The model, with a flag for each assumption.
    """
    # A frame with almost no exact zeros is not cut off at zero, so the
    # profile's entry from another offset may stand in (the offset changes
    # neither gain nor read noise).
    noise = resolve_detector_noise(profile, header, clipped_at_zero=frame_is_clipped_at_zero(data))
    adu_per_unit = 1.0
    frames = 1
    frames_assumed = False
    if is_normalised_stack_scale(header):
        adu_per_unit = float(held_value(FULL_SCALE_COUNTS))
        try:
            frames = int(header.get("STACKCNT", 0) or 0) if header is not None else 0
        except TypeError, ValueError:
            frames = 0
        if frames < 1:
            frames = 1
            frames_assumed = True
    variance_scale = None
    if (
        rejection_map is not None
        and is_normalised_stack_scale(header)
        and np.shape(rejection_map) == np.shape(data)
    ):
        variance_scale = rejection_variance_scale(rejection_map, frames)
    return PixelNoiseModel(
        gain_e_per_adu=noise.gain_e_per_adu,
        read_noise_e=noise.read_noise_e,
        gain_is_assumed=noise.gain_is_assumed,
        read_noise_is_assumed=noise.read_noise_is_assumed,
        profile_gap_reason=noise.profile_gap_reason,
        offset_fallback_note=noise.offset_fallback_note,
        adu_per_stored_unit=adu_per_unit,
        frames_averaged=frames,
        frames_are_assumed=frames_assumed,
        rejection_map_used=variance_scale is not None,
        variance_scale=variance_scale,
    )


def find_rejection_map(image_path: str | None) -> str | None:
    """Find the rejection map that belongs to a stacked image.

    Stacking writes ``<stem>_RejMap.fits`` beside ``<stem>.fits``. A picture
    made from the stack, ``<stem>_processed.fits``, shares the stack's pixels
    and its map.

    Parameters
    ----------
    image_path : `str` or `None`
        The path of the image being read.

    Returns
    -------
    map_path : `str` or `None`
        The map's path, or `None` when there is no image path or no map.
    """
    if not image_path:
        return None
    stem = os.path.splitext(image_path)[0]
    for candidate_stem in (stem, stem.removesuffix("_processed")):
        candidate = f"{candidate_stem}_RejMap.fits"
        if os.path.exists(candidate):
            return candidate
    return None


def combine_neighbour_variances(
    lower_variance: float, upper_variance: float, upper_weight: float, correlation: float = 0.0
) -> float:
    """Give the variance of a linear blend of two readings.

    Parameters
    ----------
    lower_variance : `float`
        Variance of the reading on the lower side.
    upper_variance : `float`
        Variance of the reading on the upper side.
    upper_weight : `float`
        The weight `u` of the upper reading, 0 to 1. The lower reading has
        weight ``1 - u``.
    correlation : `float`, optional
        How much noise the two readings share, 0 to 1. Default 0
        (independent).

    Returns
    -------
    variance : `float`
        ``(1 - u)**2 * lower_variance + u**2 * upper_variance`` plus the
        shared part ``2 * u * (1 - u) * correlation *
        sqrt(lower_variance * upper_variance)``.
    """
    variance = (1.0 - upper_weight) ** 2 * lower_variance + upper_weight**2 * upper_variance
    shared = correlation * math.sqrt(lower_variance * upper_variance)
    return variance + 2.0 * upper_weight * (1.0 - upper_weight) * shared


def noise_covariance(
    errors: np.ndarray, positions: np.ndarray, sample_correlation: Sequence[float] = ()
) -> np.ndarray:
    """Give the covariance matrix of some samples of a spectrum.

    Parameters
    ----------
    errors : `numpy.ndarray`
        The 1-sigma error of each sample.
    positions : `numpy.ndarray`
        Each sample's place in the spectrum, a whole number counted in
        samples, so a gap between samples counts.
    sample_correlation : `Sequence` [`float`], optional
        The correlation of samples 1, 2, ... apart
        (`PixelNoiseModel.sample_correlation`). Left out, the samples count as
        independent and the matrix is diagonal.

    Returns
    -------
    covariance : `numpy.ndarray`
        The square matrix ``rho(|i - j|) * sigma_i * sigma_j``. A weighted sum
        of the samples with weights `g` has the variance ``g @ C @ g``.
    """
    by_distance = np.array([1.0, *sample_correlation, 0.0])
    distance = np.abs(np.subtract.outer(positions, positions)).astype(int)
    correlation = by_distance[np.minimum(distance, by_distance.size - 1)]
    return correlation * np.multiply.outer(errors, errors)


def scale_errors(errors: np.ndarray, factor: np.ndarray | float) -> np.ndarray:
    """Scale 1-sigma errors by the factor their brightness was scaled by.

    Parameters
    ----------
    errors : `numpy.ndarray`
        The 1-sigma errors before the correction.
    factor : `numpy.ndarray` or `float`
        The number the brightness was multiplied by. A NaN factor gives a NaN
        error.

    Returns
    -------
    scaled : `numpy.ndarray`
        ``errors * abs(factor)``, so the variance scales by ``factor**2``.
    """
    return np.asarray(errors, dtype=float) * np.abs(np.asarray(factor, dtype=float))


@dataclass(frozen=True)
class PropagatedErrors:
    """The 1-sigma errors after each brightness correction.

    Attributes
    ----------
    quantum_efficiency_corrected : `numpy.ndarray` or `None`
        Errors of the quantum-efficiency-corrected brightness. `None` when no
        quantum-efficiency curve is known.
    response_corrected : `numpy.ndarray` or `None`
        Errors of the response-corrected brightness (after the extinction
        correction when it was applied). `None` when no instrument response
        was applied.
    """

    quantum_efficiency_corrected: np.ndarray | None
    response_corrected: np.ndarray | None


def propagate_calibration_errors(
    wavelength_angstrom: np.ndarray,
    errors: np.ndarray,
    curve: QuantumEfficiencyCurve | None,
    response: InstrumentResponse | None,
    extinction: ExtinctionCorrection | None,
) -> PropagatedErrors:
    """Carry the extracted errors through the brightness corrections.

    Each correction multiplies the brightness by a factor, so each scales the
    error by the absolute value of that factor: the quantum-efficiency
    correction by ``1 / QE``, the instrument response by ``1 / response``
    (NaN outside the response's range, like the brightness), and the
    extinction correction by its factor when it was applied. The curve and
    the response are taken to be exact. Their own uncertainty is not part of
    these errors.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelength of each sample, in Angstroms.
    errors : `numpy.ndarray`
        The 1-sigma error of each extracted sample.
    curve : `QuantumEfficiencyCurve` or `None`
        The camera's sensitivity curve, or `None` when none is known.
    response : `InstrumentResponse` or `None`
        The response divided out of the brightness, or `None` when none was.
    extinction : `ExtinctionCorrection` or `None`
        The record of the extinction correction, or `None` when none was
        tried. A record whose `is_applied` is `False` changes nothing.

    Returns
    -------
    propagated : `PropagatedErrors`
        The errors after each correction that was applied.
    """
    wavelength_angstrom = np.asarray(wavelength_angstrom, dtype=float)
    errors = np.asarray(errors, dtype=float)
    if curve is None:
        # The response is only ever applied to a quantum-efficiency-corrected
        # spectrum, so without a curve there is neither correction.
        return PropagatedErrors(None, None)
    qe_errors = scale_errors(errors, quantum_efficiency_correction_factor(wavelength_angstrom / 10.0, curve))
    if response is None:
        return PropagatedErrors(qe_errors, None)
    response_errors = scale_errors(
        qe_errors, instrument_response_correction_factor(wavelength_angstrom, response)
    )
    if extinction is not None and extinction.is_applied:
        response_errors = scale_errors(
            response_errors,
            extinction_correction_factor(
                wavelength_angstrom, float(extinction.target_airmass), float(extinction.reference_airmass)
            ),
        )
    return PropagatedErrors(qe_errors, response_errors)
