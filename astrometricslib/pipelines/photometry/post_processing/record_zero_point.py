"""Turn a run's catalog zero points into quality measurements.

The photometry analyzer finds a zero point for every frame it measures (see
`processing/catalog_zero_point.py`). This module writes the Gaia G zero
points as measurements, one for each frame, with the frame-to-frame
precision as the uncertainty. It also puts each frame's sensitivity, the same
number counted in electrons, on the frame's record.

A value that could not be found is a ``not_measured`` record with the reason,
never a default. A frame with no known path cannot be named, so it is left
out and the log says so. The numbers are measurements only. A night's
summary and any call about whether the night was photometric are made
elsewhere (``wayfindinglib``).
"""

import logging
import math
from collections.abc import Sequence
from datetime import UTC

from astrometricslib.models.quality.measurement import (
    MeasurementStatus,
    QualityMeasurement,
    QualitySubject,
    SubjectLevel,
)
from astrometricslib.models.target import FrameRecord
from astrometricslib.pipelines.photometry.metrics import (
    PHOTOMETRY_CATALOG_ZERO_POINT_GAIA_G_MAG,
    PHOTOMETRY_METRICS,
)
from astrometricslib.pipelines.photometry.processing.catalog_zero_point import (
    CatalogBand,
    SessionZeroPoints,
)
from astrometricslib.pipelines.shared.quality.frame_measurement import frame_subject_id
from astrometricslib.pipelines.shared.quality.pipeline_measurements import (
    PipelineRunContext,
    build_measurement,
)
from astrometricslib.utilities.observing_night import observing_night_id

logger = logging.getLogger(__name__)

_SPEC_BY_NAME = {spec.name: spec for spec in PHOTOMETRY_METRICS}

ASSUMED_GAIN_REASON = (
    "the flux errors behind the signal-to-noise cut assumed a gain of 1 e-/ADU because neither the camera "
    "profile nor the frame header gave one"
)


def zero_point_measurements(
    sessions: Sequence[SessionZeroPoints], context: PipelineRunContext
) -> list[QualityMeasurement]:
    """Build the frame measurements of a run's zero points.

    Parameters
    ----------
    sessions : `Sequence` [`SessionZeroPoints`]
        The zero points of each session, from the analyzer.
    context : `PipelineRunContext`
        The run's shared facts.

    Returns
    -------
    measurements : `list` [`QualityMeasurement`]
        The zero point of each frame with a path, for a Gaia G session or a
        session with no usable band (which carries the reason, so a missing
        zero point is still on record). A zero point whose flux errors
        assumed unit gain is marked ``assumed``. Frames with no path, and
        SIMBAD V sessions, are left out.
    """
    zero_point_spec = _SPEC_BY_NAME[PHOTOMETRY_CATALOG_ZERO_POINT_GAIA_G_MAG]
    measurements: list[QualityMeasurement] = []
    for session in sessions:
        if session.band is CatalogBand.SIMBAD_V:
            continue
        unnamed_frame_count = 0
        for frame in session.frames:
            if frame.frame_path is None:
                unnamed_frame_count += 1
                continue
            night_id = observing_night_id(frame.timestamp.replace(tzinfo=UTC).timestamp())
            subject = QualitySubject(
                level=SubjectLevel.FRAME,
                subjectId=frame_subject_id(frame.frame_path, context.target_id),
                targetId=context.target_id,
                observingNightId=night_id,
            )
            estimate = frame.estimate
            zero_point = build_measurement(
                zero_point_spec,
                estimate.zero_point_mag,
                context,
                subject,
                reason=estimate.reason or session.band_reason,
                uncertainty=estimate.error_mag,
                sample_count=estimate.star_count,
            )
            if session.errors_assume_unit_gain and estimate.zero_point_mag is not None:
                zero_point = zero_point.model_copy(
                    update={"status": MeasurementStatus.ASSUMED, "reason": ASSUMED_GAIN_REASON}
                )
            measurements.append(zero_point)
        if unnamed_frame_count:
            logger.warning(
                "%s frames of session %s have no known path and got no zero point measurement.",
                unnamed_frame_count,
                session.session_id or "(unnamed)",
            )
    return measurements


def sensitivity_mag(zero_point_mag: float, gain_e_per_adu: float) -> float:
    """Turn a zero point counted in ADU into one counted in electrons.

    A star of magnitude ``m`` that gives ``f`` ADU per second gives
    ``gain * f`` electrons per second, so the magnitude of a star that gives
    one electron per second is the zero point plus ``2.5 log10(gain)``.

    Parameters
    ----------
    zero_point_mag : `float`
        The magnitude of a star that gives one ADU per second.
    gain_e_per_adu : `float`
        The camera's gain, in electrons per ADU. Above zero.

    Returns
    -------
    sensitivity : `float`
        The magnitude of a star that gives one electron per second.
    """
    return zero_point_mag + 2.5 * math.log10(gain_e_per_adu)


def keep_sensitivities(sessions: Sequence[SessionZeroPoints], frames: Sequence[FrameRecord]) -> None:
    """Put the sensitivity a run found on the records of its frames.

    Only the frames that get a zero point row are set. One whose zero point
    was not found, or whose camera gain is not known, has no sensitivity.

    Parameters
    ----------
    sessions : `Sequence` [`SessionZeroPoints`]
        The zero points of each session, from the analyzer.
    frames : `Sequence` [`FrameRecord`]
        The target's frame records. They are changed in place.
    """
    record_of = {frame.path: frame for frame in frames}
    for session in sessions:
        if session.band is CatalogBand.SIMBAD_V:
            continue
        for measured in session.frames:
            record = record_of.get(measured.frame_path or "")
            if record is None:
                continue
            zero_point = measured.estimate.zero_point_mag
            if zero_point is None or session.gain_e_per_adu is None:
                record.quality.sensitivity_mag = None
            else:
                record.quality.sensitivity_mag = sensitivity_mag(zero_point, session.gain_e_per_adu)
