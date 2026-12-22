"""Purpose: The target dataset report and its parts.

Description: What Planning tells the user about one target's data: a summary
for each capture setting, the statements (warnings, recommendations, limits
and missing data) in priority order, how many warnings need attention and a
starting point when the target has no frames yet.

The report is recomputed on each read and never stored. The shared statement
shapes live
in
`wayfindinglib.models.quality`.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib import CaptureSetting
from wayfindinglib.models.quality.capture_summary import CaptureSettingSummary
from wayfindinglib.models.quality.statements import Confidence, NeedsAttention, TargetStatement


class ScienceOutcomeSummary(BaseModel):
    """Notable science results already made from a target's data.

    Planning uses these to raise the priority of a target whose data has
    already produced something worth following up.

    Parameters
    ----------
    variable_star_candidate_count : `int`
        Variable star candidates the photometry run found. Read from the
        stored measurement ``photometry.variable_candidate_count``.
    asteroid_candidate_count : `int`
        Asteroid candidates the detection run found.
    confirmed_asteroid_candidate_count : `int`
        Asteroid candidates that match a known orbit.
    """

    model_config = ConfigDict(populate_by_name=True)

    variable_star_candidate_count: int = Field(default=0, ge=0, alias="variableStarCandidateCount")
    asteroid_candidate_count: int = Field(default=0, ge=0, alias="asteroidCandidateCount")
    confirmed_asteroid_candidate_count: int = Field(default=0, ge=0, alias="confirmedAsteroidCandidateCount")


class ContextReading(BaseModel):
    """One context measurement of the target, shown beside the statements.

    A context metric explains other results (the sensor temperature, how a
    stack was made, how many stars a solve matched). It drives no rule, so
    the report shows it here instead.

    Parameters
    ----------
    metric : `str`
        The registered metric name.
    level : `str`
        ``"frame"``, ``"stack"`` or ``"run"``.
    value : `float` or `None`
        The value of the newest row of this metric for the capture setting.
        ``None`` when that row was not measured.
    unit : `str`
        The unit of the metric.
    capture_setting_id : `int` or `None`
        The capture setting the value belongs to. ``None`` when the rows
        belong to no single setting.
    row_count : `int`
        How many stored rows of this metric and setting there are.
    row_id : `int`
        The row the value comes from, so the reading is also a reference.
    """

    model_config = ConfigDict(populate_by_name=True)

    metric: str
    level: str
    value: float | None = None
    unit: str = ""
    capture_setting_id: int | None = Field(default=None, alias="captureSettingId")
    row_count: int = Field(default=1, ge=1, alias="rowCount")
    row_id: int | None = Field(default=None, alias="rowId")


class StartingPoint(BaseModel):
    """A first capture setting for a target with no frames yet.

    It is always a starting point, never a result.

    Parameters
    ----------
    capture_setting : `CaptureSetting` or `None`
        The setting the numbers are for, when it is known.
    exposure_s : `float` or `None`
        Exposure long enough that sky noise dominates read noise, in
        seconds. ``None`` when it cannot be computed.
    exposure_reason : `str`
        How it was found, or why it was not computed.
    clipping_cap_s : `float` or `None`
        The longest exposure that keeps the target and bright stars from
        clipping, in seconds. ``None`` is "not computed".
    clipping_cap_reason : `str`
        How it was found, or why it was not computed.
    confidence : `Confidence`
        How well the method is backed.
    """

    model_config = ConfigDict(populate_by_name=True)

    capture_setting: CaptureSetting | None = Field(default=None, alias="captureSetting")
    exposure_s: float | None = Field(default=None, gt=0.0, alias="exposureS")
    exposure_reason: str = Field(min_length=1, alias="exposureReason")
    clipping_cap_s: float | None = Field(default=None, gt=0.0, alias="clippingCapS")
    clipping_cap_reason: str = Field(min_length=1, alias="clippingCapReason")
    confidence: Confidence


class TargetDatasetReport(BaseModel):
    """What the library says about one target's data.

    Parameters
    ----------
    target_id : `str`
        The target.
    capture_settings : `list` [`CaptureSettingSummary`]
        One summary for each capture setting.
    statements : `list` [`TargetStatement`]
        The statements, already in priority order.
    needs_attention : `NeedsAttention`
        The count and worst severity of the warnings.
    starting_point : `StartingPoint` or `None`
        A first setting, for a target with no frames.
    notes : `list` [`str`]
        Remarks on how the report was made: which efficiency reference each
        setting uses (and the other one), where the observing site came from,
        and whether the set-aside frames are recorded.
    science_outcomes : `ScienceOutcomeSummary`
        Science results already made from the target's data.
    context : `list` [`ContextReading`]
        The newest value of each context metric the target has, for each
        capture setting. Empty when the report would not fit the reply
        budget; see ``context_omitted_reason``.
    context_omitted_reason : `str` or `None`
        Why ``context`` was left empty. ``None`` when it was not.
    generated_at : `datetime`
        When the report was computed.
    """

    model_config = ConfigDict(populate_by_name=True)

    target_id: str = Field(alias="targetId")
    capture_settings: list[CaptureSettingSummary] = Field(default_factory=list, alias="captureSettings")
    statements: list[TargetStatement] = Field(default_factory=list)
    needs_attention: NeedsAttention = Field(alias="needsAttention")
    starting_point: StartingPoint | None = Field(default=None, alias="startingPoint")
    notes: list[str] = Field(default_factory=list)
    science_outcomes: ScienceOutcomeSummary = Field(
        default_factory=ScienceOutcomeSummary, alias="scienceOutcomes"
    )
    context: list[ContextReading] = Field(default_factory=list)
    context_omitted_reason: str | None = Field(default=None, alias="contextOmittedReason")
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC), alias="generatedAt")
