"""Purpose: Capture Analysis Models.

Description: What the capture-quality analysis reports for one observing
night. It has the same three stages as the guiding analysis
(`session_quality.py`):

* Pre-processing asks whether the night's capture data is good: whether every
  exposure Ekos finished reached the frame library, whether exposures were
  cancelled often, and whether the sensor kept its temperature.
* Processing measures how much of the night was spent exposing.
* Post-processing turns those into recommendations, each tied to the evidence
  and the equipment-derived limit it rests on.

Every result is computed on demand from the recorded frames and the
equipment's current limits, and none is stored, for the same reason as the
guiding analysis: a stored recommendation would go stale when the equipment,
and so every limit, changed.
"""

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from wayfindinglib.models.quality.statements import TargetStatement

CAPTURE_ANALYSIS_VERSION = "2.0.0"
"""Bumped whenever the capture analysis changes what it measures or reports."""


class CaptureInputQuality(BaseModel):
    """Pre-processing: how good the night's capture data is.

    Attributes
    ----------
    light_frames : `int`
        Light frames in the library for this night and this equipment.
    has_ekos_record : `bool`
        Whether an Ekos session record exists for this night. Without one the
        checks that compare the library with Ekos's own list are skipped.
    ekos_light_captures : `int` or `None`
        Light exposures Ekos reports finishing. `None` without a record.
    ekos_calibration_captures : `int` or `None`
        Dark, bias and flat exposures Ekos reports finishing. They are kept
        in the calibration library, so they are not expected among the light
        frames.
    captures_without_frame : `int` or `None`
        Light exposures Ekos finished, by their saved path, that have no
        frame in the library: the frame was not downloaded, not sorted into
        a target, or deleted.
    captures_without_frame_of_unknown_kind : `int` or `None`
        Exposures with no frame whose saved path Ekos did not log. They may
        be calibration frames, or exposures never saved (focusing and
        alignment shots), so they are not counted as missing.
    frames_without_capture : `int` or `None`
        Library frames that no Ekos exposure accounts for. A high number means
        the Ekos log is incomplete, not that the frames are bad.
    match_window_s : `float` or `None`
        How far apart an Ekos exposure and a frame may start and still be the
        same exposure.
    aborted_captures : `int` or `None`
        Exposures cancelled before they finished.
    abort_fraction : `float` or `None`
        Cancelled exposures as a share of all started.
    abort_fraction_limit : `float` or `None`
        The share above which a night is unusual for this equipment, or
        `None` if not enough earlier nights exist to say.
    has_frequent_aborts : `bool` or `None`
        Whether `abort_fraction` exceeds `abort_fraction_limit`.
    sensor_temperature_spread_c : `float` or `None`
        Highest minus lowest sensor temperature among the night's frames.
    dark_temperature_tolerance_c : `float`
        How far a dark frame's temperature may differ from a light frame's
        and still calibrate it.
    frames_outside_dark_tolerance : `int`
        Frames whose temperature differs from the night's median by more than
        the tolerance, so a dark taken at the median would not suit them.
    has_enough_frames : `bool`
        Whether there are enough frames to analyse the night at all.
    limits_equipment_match : `str`
        ``"exact"`` when the night has frames taken with the equipment the
        limits were worked out for, otherwise ``"none"``.
    """

    model_config = ConfigDict(populate_by_name=True)

    light_frames: int = Field(default=0, alias="lightFrames")
    has_ekos_record: bool = Field(default=False, alias="hasEkosRecord")
    ekos_light_captures: int | None = Field(default=None, alias="ekosLightCaptures")
    ekos_calibration_captures: int | None = Field(default=None, alias="ekosCalibrationCaptures")
    captures_without_frame: int | None = Field(default=None, alias="capturesWithoutFrame")
    captures_without_frame_of_unknown_kind: int | None = Field(
        default=None, alias="capturesWithoutFrameOfUnknownKind"
    )
    frames_without_capture: int | None = Field(default=None, alias="framesWithoutCapture")
    match_window_s: float | None = Field(default=None, alias="matchWindowS")
    aborted_captures: int | None = Field(default=None, alias="abortedCaptures")
    abort_fraction: float | None = Field(default=None, alias="abortFraction")
    abort_fraction_limit: float | None = Field(default=None, alias="abortFractionLimit")
    has_frequent_aborts: bool | None = Field(default=None, alias="hasFrequentAborts")
    sensor_temperature_spread_c: float | None = Field(default=None, alias="sensorTemperatureSpreadC")
    dark_temperature_tolerance_c: float = Field(default=0.0, alias="darkTemperatureToleranceC")
    frames_outside_dark_tolerance: int = Field(default=0, alias="framesOutsideDarkTolerance")
    has_enough_frames: bool = Field(default=False, alias="hasEnoughFrames")
    limits_equipment_match: str = Field(default="none", alias="limitsEquipmentMatch")


class CaptureEfficiency(BaseModel):
    """How much of the night was spent exposing.

    Attributes
    ----------
    light_exposure_s : `float`
        Total exposure time of the night's light frames.
    span_s : `float`
        From the start of the first light frame to the end of the last.
    duty_cycle : `float` or `None`
        `light_exposure_s` divided by `span_s`. The rest of the
        span went to readout, slews, focusing, guiding set-up, calibration
        frames, and waiting. `None` for a single frame.
    """

    model_config = ConfigDict(populate_by_name=True)

    light_exposure_s: float = Field(default=0.0, alias="lightExposureS")
    span_s: float = Field(default=0.0, alias="spanS")
    duty_cycle: float | None = Field(default=None, alias="dutyCycle")


class CaptureSessionAnalysis(BaseModel):
    """The full three-stage capture analysis of one observing night.

    Attributes
    ----------
    pipeline_name : `str`
        Always ``"capture"``.
    pipeline_version : `str`
        Version of the analysis that produced this result.
    session_id : `str`
        The observing night.
    equipment_fingerprint : `str`
        The equipment the limits were worked out for.
    resolved_parameters : `dict` [`str`, `Any`]
        The limits and definitions this analysis used, so a result can be
        traced to the numbers behind it.
    input_quality : `CaptureInputQuality`
        Pre-processing: is the data good?
    performance : `CaptureEfficiency`
        Processing: how much of the night was spent exposing?
    recommendations : `list` [`TargetStatement`]
        Post-processing: what to do about it.
    created_at : `datetime`
        When the analysis was run.
    """

    model_config = ConfigDict(populate_by_name=True)

    pipeline_name: str = Field(default="capture", alias="pipelineName")
    pipeline_version: str = Field(default=CAPTURE_ANALYSIS_VERSION, alias="pipelineVersion")
    session_id: str = Field(alias="sessionId")
    equipment_fingerprint: str = Field(alias="equipmentFingerprint")
    resolved_parameters: dict[str, Any] = Field(default_factory=dict, alias="resolvedParameters")
    input_quality: CaptureInputQuality = Field(alias="inputQuality")
    performance: CaptureEfficiency
    recommendations: list[TargetStatement] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC), alias="createdAt")
