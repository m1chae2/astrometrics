"""Data structures for tracking the quality and results of the pipelines.

This module defines classes that record how well a processing job (like
stacking images or finding asteroids) performed. It includes a common
base class for information every pipeline shares (like which target was
processed), and specific classes for each pipeline's unique metrics
(like how many stars were found).
"""

from datetime import UTC, datetime
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from astrometricslib.models.applied_camera_profile import AppliedCameraProfile
from astrometricslib.models.quality.gaia_xp_comparison import GaiaXpRunSummary
from astrometricslib.models.quality.gate_result import GateResult
from astrometricslib.models.quality.spectroscopy_quality import StageQualityRollup
from astrometricslib.models.wavelength_scale import WavelengthScaleSummary


class ExcludedFrame(BaseModel):
    """A record of a single picture that was skipped, and the reason why."""

    model_config = ConfigDict(populate_by_name=True)

    path: str = Field(alias="path")
    reason: str = Field(alias="reason")


class ExposureGroupSummary(BaseModel):
    """What happened to the frames of one exposure length in a stack.

    Frames taken with different exposure lengths are stacked one length at a
    time (each with the dark frames of its own length) and the results are
    combined. This records, for each length, how it went. A group left out of
    the combined image says why in `left_out_reason`.
    """

    model_config = ConfigDict(populate_by_name=True)

    exposure_s: float = Field(
        alias="exposureS",
        validation_alias=AliasChoices("exposureS", "exposure_s", "exposureSeconds", "exposure_seconds"),
    )
    frames_submitted: int = Field(alias="framesSubmitted")
    frames_stacked: int = Field(alias="framesStacked")
    # False when no dark frames of this exposure length exist: the group was
    # stacked without a dark, and its frames are not mixed with darked ones.
    dark_applied: bool = Field(alias="darkApplied")
    # Whether a star is clipped at the camera's ceiling at this exposure
    # length (see `pipelines/stacking/post_processing/exposure_saturation.py`).
    saturated: bool = Field(default=False, alias="saturated")
    # Whether this group's raw frames are clipped at zero (the sky sits below
    # the camera's read noise), so their faint pixels read too high.
    clipped_at_zero: bool = Field(default=False, alias="clippedAtZero")
    # Where this group's own stack is kept (the ``groups`` folder next to the
    # combined stack), or `None` when the group could not be stacked.
    stack_path: str | None = Field(default=None, alias="stackPath")
    # How far this group's stack was moved to line up with the reference
    # group, as [rows, columns] in pixels; `None` for the reference group.
    alignment_shift_pixels: list[float] | None = Field(default=None, alias="alignmentShiftPixels")
    # How many times brighter (per second) this group reads than the reference
    # group, measured as the median flux ratio of isolated stars (on the
    # reference's mid-range pixels, 20th to 80th percentile of brightness, when
    # the field has too few stars). This is the scale applied to the group.
    # It is a ratio of two counts-per-second values, so it has no unit. `None`
    # for the reference group's own entry and when the ratio could not be
    # measured.
    gain_mid_range: float | None = Field(default=None, alias="gainMidRange")
    # The same ratio measured on the brightest quarter of the stars (the
    # brightest 1% of the shared pixels on the pixel fallback). It is never
    # applied. It differs from `gain_mid_range` when the bright end of
    # the group is compressed (near full well) or clipped. No unit.
    gain_bright_end_ratio: float | None = Field(default=None, alias="gainBrightEndRatio")
    # For star fluxes, the larger distance of the faint-quarter and
    # bright-quarter ratios from the gain; for the pixel fallback,
    # abs(bright end ratio - mid-range gain). Divided by the gain, as a
    # fraction (0.05 is 5%). `None` when either ratio could not be measured.
    gain_disagreement: float | None = Field(default=None, alias="gainDisagreement")
    # The gain the final combination applied to this group (see
    # `combine_exposure_group_images`): 1 for the reference group, `None` for a
    # group left out of the combination and for a group whose gain the
    # combination could not measure. It is measured again inside the combine,
    # over the groups kept, so it can differ from `gain_mid_range`. No unit.
    gain_applied: float | None = Field(default=None, alias="gainApplied")
    # True when `gain_disagreement` is above the configured tolerance
    # (`exposure_group_gain_tolerance`). The group is then left out of the
    # combined image and `left_out_reason` names both ratios.
    gain_nonlinear: bool = Field(default=False, alias="gainNonlinear")
    # Set when the brightness check could not judge the group because the
    # reference group's bright end is clipped (the group reads higher than its
    # scale factor there): "not judged: the reference group's bright end is
    # clipped (N near-clip pixels vs M)". The group is kept. `None` otherwise.
    gain_not_judged_reason: str | None = Field(default=None, alias="gainNotJudgedReason")
    # Why the group is not in the combined image, or `None` if it is.
    left_out_reason: str | None = Field(default=None, alias="leftOutReason")
    # Set when Siril could not line the group up and its zero-order star was
    # used instead (a spectral group with too few stars to solve): Siril's own
    # reason. `None` when Siril lined the group up, or the group was not
    # lined up by the zero order.
    alignment_zero_order_reason: str | None = Field(default=None, alias="alignmentZeroOrderReason")
    # How close the brightest star is to the camera's ceiling at this exposure
    # (see `pipelines/stacking/post_processing/exposure_group_report.py`,
    # `GroupPeak`). The values come from up to 3 raw frames spread through the
    # group. All are `None` or 0 in a summary saved before they were made.
    # The median over those frames of the peak above the sky divided by the
    # room between the sky and the ceiling (1 is the ceiling; no unit).
    brightest_star_peak_fraction: float | None = Field(default=None, alias="brightestStarPeakFraction")
    # The median of those peaks, in ADU.
    brightest_star_peak_above_sky_adu: float | None = Field(
        default=None, alias="brightestStarPeakAboveSkyAdu"
    )
    # The median sky level of the frames that gave a peak, in ADU.
    peak_sky_adu: float | None = Field(default=None, alias="peakSkyAdu")
    # The median ceiling those frames were compared with, in ADU.
    peak_clip_ceiling_adu: float | None = Field(default=None, alias="peakClipCeilingAdu")
    # The camera profile's photometric linearity limit in ADU, or `None`.
    peak_linearity_limit_adu: float | None = Field(default=None, alias="peakLinearityLimitAdu")
    # How many sampled frames gave a peak, how many of those peaks were
    # estimated from the wings of a clipped star, how many sampled frames had
    # a clipped star at all, and how many frames were read.
    peak_frames_with_peak: int = Field(default=0, alias="peakFramesWithPeak")
    peak_frames_estimated: int = Field(default=0, alias="peakFramesEstimated")
    peak_frames_clipped: int = Field(default=0, alias="peakFramesClipped")
    peak_frames_sampled: int = Field(default=0, alias="peakFramesSampled")
    # How many of the frames that gave a peak took their ceiling from the
    # camera profile (their star is not clipped).
    peak_frames_on_profile_ceiling: int = Field(default=0, alias="peakFramesOnProfileCeiling")
    # The largest peak-to-room ratio among the estimated peaks (no unit), or
    # `None` when no peak was estimated.
    peak_largest_estimate_to_room_ratio: float | None = Field(
        default=None, alias="peakLargestEstimateToRoomRatio"
    )
    # How the camera profile's clip ceiling and linearity limit were obtained
    # ("measured", "datasheet" or "assumed"), or `None` when unknown.
    peak_clip_ceiling_provenance: str | None = Field(default=None, alias="peakClipCeilingProvenance")
    peak_linearity_limit_provenance: str | None = Field(default=None, alias="peakLinearityLimitProvenance")
    # The largest estimated peak, in multiples of the room between the sky and
    # the ceiling, whose growth with the exposure was checked for this group's
    # camera (no unit). 0 when the camera has no checked range.
    peak_checked_range_room_multiples: float = Field(default=0.0, alias="peakCheckedRangeRoomMultiples")


class TargetSessionContribution(BaseModel):
    """Tracks how many pictures from a single observing session were used."""

    model_config = ConfigDict(populate_by_name=True)

    session_id: str = Field(alias="sessionId")
    frames_contributed: int = Field(alias="framesContributed")
    frames_clipped: int = Field(alias="framesClipped")


class StarIdentificationMetrics(BaseModel):
    """How many of the stars found in an image could be named.

    Some pipelines look up each star's position against a known catalog
    (a database of stars and their real positions). Each star ends up in
    one of three buckets: matched to a known name, seen but with no
    matching catalog entry, or not resolved at all. Astrometry,
    photometry, and spectroscopy all record this the same way, so it
    lives here once instead of three times.
    """

    model_config = ConfigDict(populate_by_name=True)

    catalog_matched_star_count: int = Field(default=0, alias="catalogMatchedStarCount")
    position_only_star_count: int = Field(default=0, alias="positionOnlyStarCount")
    unresolved_star_count: int = Field(default=0, alias="unresolvedStarCount")


class StackUsed(BaseModel):
    """One stack a run used: its observatory configuration and its file."""

    model_config = ConfigDict(populate_by_name=True)

    configuration_id: str | None = Field(default=None, alias="configurationId")
    path: str = Field(alias="path")


class PipelineQualitySummaryBase(BaseModel):
    """Basic information recorded by every processing pipeline.

    This includes things like the pipeline's name, the target being processed,
    and the result of each quality check (gate).
    """

    model_config = ConfigDict(populate_by_name=True)

    pipeline_name: str = Field(alias="pipelineName")
    pipeline_version: str = Field(alias="pipelineVersion")
    target_id: str = Field(alias="targetId")
    target_session_ids: list[str] = Field(default_factory=list, alias="targetSessionIds")
    target_session_breakdown: list[TargetSessionContribution] = Field(
        default_factory=list, alias="targetSessionBreakdown"
    )
    # The name of an earlier pipeline this one builds on, if any (for
    # example, astrometry runs after stacking, so its reports point back
    # to "stacking").
    upstream_quality_summary_reference: str | None = Field(
        default=None, alias="upstreamQualitySummaryReference"
    )
    # The actual settings used for this run, after filling in any
    # defaults -- kept so a confusing result can later be traced back to
    # exactly what was configured.
    resolved_parameters: dict[str, Any] = Field(default_factory=dict, alias="resolvedParameters")
    # The camera profile this run used. `None` in summaries saved before
    # camera profiles existed, or when the run has no frames to name a camera.
    camera_profile: AppliedCameraProfile | None = Field(default=None, alias="cameraProfile")
    quality_processing_applied: bool = Field(default=True, alias="qualityProcessingApplied")
    # One record per quality check of this pipeline (see `gate_result.py`),
    # including the checks that passed and the ones that could not run. A
    # failed gate, and each notice, is also stored as a warning row that
    # `Jobs.query(job_id=..., detail="warnings")` lists. Empty on a summary
    # saved before gates were recorded.
    gates: list[GateResult] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC), alias="createdAt")
    # The id of the IVOA provenance Activity (see
    # astrometricslib.models.provenance) this run was recorded as --
    # always the same id as the run's job_id. `None` when no job was
    # open for this run (the job store could not be written), matching
    # the job log's own behavior of recording nothing in that case.
    provenance_activity_id: str | None = Field(default=None, alias="provenanceActivityId")
    # The id of the upstream provenance Entity this run actually
    # consumed (for example the specific stacked image astrometry
    # solved), superseding upstream_quality_summary_reference's plain
    # category name with a real, resolvable reference. `None` when this
    # run has no upstream entity (for example stacking itself, or a run
    # with no provenance recorded).
    upstream_entity_id: str | None = Field(default=None, alias="upstreamEntityId")

    def record_gate(self, result: GateResult) -> None:
        """Add one gate's result to the summary.

        A second result with the same name replaces the first, so re-running
        a check does not leave two answers.

        Parameters
        ----------
        result : `GateResult`
            The gate's result.
        """
        self.gates = [existing for existing in self.gates if existing.name != result.name]
        self.gates.append(result)

    def gate(self, name: str) -> GateResult | None:
        """Look up a recorded gate by name.

        Parameters
        ----------
        name : `str`
            The gate's name.

        Returns
        -------
        result : `GateResult` or `None`
            The gate's result, or `None` if no gate of that name was recorded.
        """
        return next((result for result in self.gates if result.name == name), None)


# ---------------------------------------------------------------------------
# Stacking
# ---------------------------------------------------------------------------

# Bumped whenever StackingPipelineQualityMetrics's shape changes meaningfully.
STACKING_PIPELINE_VERSION = "1.3.0"


class StackingPipelineQualityMetrics(BaseModel):
    """Measurements recorded when combining (stacking) multiple images.

    This tracks how many images were successfully combined and records details
    like the final image sharpness (FWHM) or if the background was uneven.
    """

    model_config = ConfigDict(populate_by_name=True)

    is_spectral: bool = Field(alias="isSpectral")
    frames_submitted: int = Field(alias="framesSubmitted")
    frames_stacked: int = Field(alias="framesStacked")
    excluded_frames: list[ExcludedFrame] = Field(default_factory=list, alias="excludedFrames")
    # How many frames were left after the gain, frame-quality and background
    # checks, so how many the stacking engine was given. `None` on a summary
    # saved before it was recorded.
    frames_accepted: int | None = Field(default=None, alias="framesAccepted")
    # Frames set aside because their camera gain differed from the rest, and
    # because their sky background was at a different level from the rest
    # (clouds, twilight, a lamp).
    frames_excluded_for_gain: int = Field(default=0, alias="framesExcludedForGain")
    frames_excluded_for_background: int = Field(default=0, alias="framesExcludedForBackground")
    # Frames with clouds or trailed stars that the stage moved into the
    # `_excluded` folder before stacking.
    frames_set_aside: int = Field(default=0, alias="framesSetAside")
    # Why the stage cropped the stack's edges, in one sentence with the rule's
    # numbers, and the share of the image area the crop removed (0 to 1).
    # Both are `None` when the stack was not cropped.
    stack_crop_reason: str | None = Field(default=None, alias="stackCropReason")
    stack_crop_area_fraction: float | None = Field(default=None, alias="stackCropAreaFraction")

    rejected_pixel_fraction: float | None = Field(default=None, alias="rejectedPixelFraction")

    background_split_detected: bool = Field(default=False, alias="backgroundSplitDetected")
    background_split_detail: str | None = Field(default=None, alias="backgroundSplitDetail")

    calibration_mismatch_flags: list[str] = Field(default_factory=list, alias="calibrationMismatchFlags")

    # How many different frames (copies counted once) the master dark and the
    # master bias were built from. `None` when the stack used none of that
    # kind, or the frames' numbers were not available.
    dark_unique_frame_count: int | None = Field(default=None, alias="darkUniqueFrameCount")
    bias_unique_frame_count: int | None = Field(default=None, alias="biasUniqueFrameCount")

    # The flat frames the stack was calibrated with. The master flat's noise
    # is copied into every light frame, so a set with few or faint frames
    # leaves a fixed noise pattern in the stack. `flat_noise_fraction` is the
    # master flat's relative noise (0.005 is 0.5%). When it is above the
    # limit, the master flat is smoothed by `flat_smoothing_sigma_px` pixels
    # (a Gaussian width). `flat_calibration_issues` states each problem found
    # in one sentence. All are empty or `None` when the stack used no flats.
    flat_frame_count: int | None = Field(default=None, alias="flatFrameCount")
    flat_noise_fraction: float | None = Field(default=None, alias="flatNoiseFraction")
    flat_smoothing_sigma_px: float | None = Field(default=None, alias="flatSmoothingSigmaPx")
    flat_calibration_issues: list[str] = Field(default_factory=list, alias="flatCalibrationIssues")

    saturated_pixel_fraction: float | None = Field(default=None, alias="saturatedPixelFraction")

    # One entry per exposure length in the stack (a single entry when every
    # frame has the same length).
    exposure_groups: list[ExposureGroupSummary] = Field(default_factory=list, alias="exposureGroups")

    # The share of the stack's pixels that are exactly zero. A stack that is
    # mostly zero has been over-subtracted (its calibration removed more than
    # the sky), and is blank.
    zero_pixel_fraction: float | None = Field(default=None, alias="zeroPixelFraction")
    # Siril warns when calibration leaves a large share of a frame below zero;
    # this is the worst percentage it reported, or `None` if it did not warn.
    negative_pixel_max_pct: int | None = Field(
        default=None,
        alias="negativePixelMaxPct",
        validation_alias=AliasChoices(
            "negativePixelMaxPct",
            "negative_pixel_max_pct",
            "negativePixelMaxPercent",
            "negative_pixel_max_percent",
        ),
    )

    # Standard-imaging-only.
    stacked_fwhm_px: float | None = Field(default=None, alias="stackedFwhmPx")
    median_input_fwhm_px: float | None = Field(default=None, alias="medianInputFwhmPx")
    # The star width the stack should have given its input frames: the root
    # mean square of the widths of every frame in the stack, each weighted as
    # the stack weighted it. The sharpness gate compares the stack with this,
    # not with the median.
    expected_stack_fwhm_px: float | None = Field(default=None, alias="expectedStackFwhmPx")

    # Spectral-only.
    spectral_registration_flags: list[ExcludedFrame] = Field(
        default_factory=list, alias="spectralRegistrationFlags"
    )
    # Whether the spectral registration check actually ran. An empty flag
    # list means "all clear" only when this is true: the check is skipped
    # when its three per-frame lists do not line up.
    spectral_registration_checked: bool = Field(default=False, alias="spectralRegistrationChecked")

    # Technical details about the stacking run itself, such as how long it
    # took or if color-conversion (debayering) was applied.
    stacking_duration_s: float | None = Field(
        default=None,
        alias="stackingDurationS",
        validation_alias=AliasChoices(
            "stackingDurationS", "stacking_duration_s", "stackingDurationSeconds", "stacking_duration_seconds"
        ),
    )
    debayer_applied: bool | None = Field(default=None, alias="debayerApplied")
    # The program that did the pixel work (calibration, registration and
    # combination) and its version, so a stack can be traced to the tool that
    # made it. `None` on a summary saved before they were recorded.
    stacking_engine: str | None = Field(default=None, alias="stackingEngine")
    stacking_engine_version: str | None = Field(default=None, alias="stackingEngineVersion")
    # To align images, one picture is chosen as the "reference" that
    # all others are matched against. Which picture was chosen is recorded.
    registration_reference_frame: str | None = Field(default=None, alias="registrationReferenceFrame")
    registration_reference_star_count: int | None = Field(
        default=None, alias="registrationReferenceStarCount"
    )


class StackQualitySummary(PipelineQualitySummaryBase):
    """The final saved report for an image stacking job.

    It combines the basic pipeline information with the specific stacking
    metrics.
    """

    pipeline_name: str = Field(default="stacking", alias="pipelineName")
    pipeline_version: str = Field(default=STACKING_PIPELINE_VERSION, alias="pipelineVersion")
    stacking_metrics: StackingPipelineQualityMetrics = Field(alias="stackingMetrics")

    @model_validator(mode="before")
    @classmethod
    def _read_counts_from_the_older_input_quality(cls, data: object) -> object:
        """Lift the frame counts of an older summary's `inputQuality` block.

        Summaries saved before `inputQuality` was removed kept these counts
        there. They now live in `stackingMetrics`, so a stored summary keeps
        its numbers. The block's flag fields, and the `outputQuality` block,
        are ignored.

        Parameters
        ----------
        data : `object`
            The raw value being validated.

        Returns
        -------
        data : `object`
            The same value, with the counts copied into ``stackingMetrics``
            where it does not already hold them.
        """
        if not isinstance(data, dict) or not isinstance(data.get("inputQuality"), dict):
            return data
        metrics = data.get("stackingMetrics")
        if not isinstance(metrics, dict):
            return data
        older = data["inputQuality"]
        lifted = dict(metrics)
        for key in (
            "framesAccepted",
            "framesExcludedForGain",
            "framesExcludedForBackground",
            "framesSetAside",
            "darkUniqueFrameCount",
            "biasUniqueFrameCount",
        ):
            if key in older and key not in lifted:
                lifted[key] = older[key]
        return {**data, "stackingMetrics": lifted}


# ---------------------------------------------------------------------------
# Astrometry
# ---------------------------------------------------------------------------

# Bumped whenever AstrometryPipelineQualityMetrics's shape changes
# meaningfully. 1.4.0: the residual gate judges the plate solver's own fit
# when it reports one, Gaia positions carry proper motion to the observation
# epoch, and the scale hint uses binning. 1.5.0: the Siril plate solution is
# no longer refit to Gaia; the Gaia refit fields are replaced by the RMS
# distance of the solution to Gaia stars (`gaia_match_*`).
ASTROMETRY_PIPELINE_VERSION = "1.5.0"


class AstrometryPipelineQualityMetrics(StarIdentificationMetrics):
    """Measurements recorded when figuring out where an image is pointing.

    This tracks how many stars were found and whether the image's
    coordinates could be successfully calculated ("plate solving" --
    matching the stars in the picture to a star map to figure out
    exactly where the telescope was pointed).
    """

    sources_detected: int = Field(alias="sourcesDetected")
    solve_attempted: bool = Field(alias="solveAttempted")
    plate_solve_succeeded: bool = Field(alias="plateSolveSucceeded")

    @model_validator(mode="before")
    @classmethod
    def _read_the_older_separation_name(cls, data: object) -> object:
        """Read a saved catalog match separation stored under its older name.

        The separation was once stored as ``astrometricResidualRmsArcsec``,
        a name that read as the plate-solve fit residual (and was labelled
        that way in `scripts/report_gate_limits.py`). It is now only
        ``catalogMatchSeparationRmsArcsec``. A summary whose new key is
        missing or empty keeps the older key's value under the new name.

        Parameters
        ----------
        data : `object`
            The raw input to the model.

        Returns
        -------
        data : `object`
            The same input, with the older key moved to the new name.
        """
        if not isinstance(data, dict):
            return data
        older_keys = ("astrometricResidualRmsArcsec", "astrometric_residual_rms_arcsec")
        if not any(key in data for key in older_keys):
            return data
        older_value = next((data[key] for key in older_keys if key in data), None)
        data = {name: value for name, value in data.items() if name not in older_keys}
        new_keys = ("catalogMatchSeparationRmsArcsec", "catalog_match_separation_rms_arcsec")
        if all(data.get(key) is None for key in new_keys):
            data = {name: value for name, value in data.items() if name not in new_keys}
            data["catalogMatchSeparationRmsArcsec"] = older_value
        return data

    # SIMBAD and Gaia are online databases of stars and their real
    # positions, used to double-check what's in the picture.
    simbad_matched_count: int = Field(alias="simbadMatchedCount")
    # The root mean square (RMS) of the distance, in arcseconds, between each
    # detected star and the nearest SIMBAD or Gaia star within the match
    # radius. This is not the plate-solve fit residual: it ignores any star
    # farther than the radius and includes wrong matches. The residual gate
    # uses it only when the plate solver gave no fit residual of its own.
    # `None` when no star was matched to a catalog. Summaries saved before
    # 2026-10-10 hold it as ``astrometricResidualRmsArcsec`` (see
    # `_read_the_older_separation_name`).
    catalog_match_separation_rms_arcsec: float | None = Field(
        default=None, alias="catalogMatchSeparationRmsArcsec"
    )
    # The plate solver's own fit residual, in arcseconds: the RMS distance
    # between each matched field star's fitted position and its reference
    # star's position. This is the number the residual gate judges. `None`
    # when the solver reported none (an online solve, or a missing match
    # table).
    plate_solve_fit_residual_rms_arcsec: float | None = Field(
        default=None, alias="plateSolveFitResidualRmsArcsec"
    )
    # How many stars the plate solver matched to its reference stars when it
    # fitted the solution. `None` when the solver reported none.
    plate_solve_matched_star_count: int | None = Field(default=None, alias="plateSolveMatchedStarCount")
    # The solution measured against the field's Gaia DR3 stars (see
    # `pipelines.astrometry.processing.gaia_match`). `gaia_match_rms_arcsec`
    # is the RMS distance, in arcseconds, between `gaia_match_star_count`
    # detected stars and their Gaia positions (moved to the image's date)
    # under the plate solution, so it does not depend on the plate solver's
    # own fit. Both `None` when no match was made or it had too few stars.
    gaia_match_rms_arcsec: float | None = Field(default=None, alias="gaiaMatchRmsArcsec")
    gaia_match_star_count: int | None = Field(default=None, alias="gaiaMatchStarCount")
    # Short stable keys for conditions that limit how far the results can be
    # trusted: ``gaia_tiles_missing`` (some Gaia cache tiles under the image
    # were not complete to the query depth, so stars there have no Gaia
    # name), ``gaia_depth_exceeded`` (the image shows stars fainter than the
    # Gaia query depth), ``gaia_proper_motion_unknown`` (cached Gaia rows had
    # no proper motion, so positions stay at epoch 2016.0),
    # ``gaia_epoch_unknown`` (the frame has no observation date, so positions
    # stay at epoch 2016.0) and
    # ``scale_hint_binning_mismatch`` (the header's X and Y pixel sizes, or X
    # and Y binning, differ), ``extended_detections_dropped`` (the
    # point-source test dropped galaxy cores or knots) and
    # ``point_source_test_limited`` (the test ran with one star shape, or not
    # at all). They do not flag the run.
    astrometry_flags: list[str] = Field(default_factory=list, alias="astrometryFlags")
    # How many detections the point-source test dropped as extended (galaxy
    # cores and knots), and the sentences about a limited or failed test (a
    # fallback to one star shape, no test, a failure), which the run stores as
    # notices. The flags ``extended_detections_dropped`` and
    # ``point_source_test_limited`` say the same in one word.
    extended_detections_dropped_count: int = Field(default=0, alias="extendedDetectionsDroppedCount")
    point_source_warnings: list[str] = Field(default_factory=list, alias="pointSourceWarnings")
    # How many Gaia cache tiles lie under the image, and how many were not
    # complete to the query depth (their detections got no Gaia name).
    gaia_tiles_count: int = Field(default=0, alias="gaiaTilesCount")
    gaia_tiles_missing_count: int = Field(default=0, alias="gaiaTilesMissingCount")

    # The size of one pixel on the sky, in arcseconds, from the solved
    # coordinates, and the width (FWHM) of the stars in the image, in pixels.
    # They let the residual above be judged against the equipment: a fit
    # should be much better than a star is wide. `None` when the image was
    # not solved or the stars could not be measured.
    plate_scale_arcsec_per_pixel: float | None = Field(default=None, alias="plateScaleArcsecPerPixel")
    star_fwhm_px: float | None = Field(default=None, alias="starFwhmPx")

    # Tracks whether there were connection issues when trying to look up
    # star names in online databases (like SIMBAD or Gaia).
    remote_catalog_queries_attempted: int = Field(default=0, alias="remoteCatalogQueriesAttempted")
    remote_catalog_queries_failed: int = Field(default=0, alias="remoteCatalogQueriesFailed")
    # True if too many of those lookups failed in a row, so the code
    # stopped trying for a while instead of repeatedly waiting on a
    # database that seems to be down.
    remote_catalog_circuit_breaker_tripped: bool = Field(
        default=False, alias="remoteCatalogCircuitBreakerTripped"
    )
    # The number of times coordinate calculation was attempted for this image.
    plate_solve_attempts: int = Field(default=0, alias="plateSolveAttempts")


class AstrometryQualitySummary(PipelineQualitySummaryBase):
    """The final saved report for an astrometry (coordinate-finding) job."""

    pipeline_name: str = Field(default="astrometry", alias="pipelineName")
    pipeline_version: str = Field(default=ASTROMETRY_PIPELINE_VERSION, alias="pipelineVersion")
    upstream_quality_summary_reference: str | None = Field(
        default="stacking", alias="upstreamQualitySummaryReference"
    )
    astrometry_metrics: AstrometryPipelineQualityMetrics = Field(alias="astrometryMetrics")


# ---------------------------------------------------------------------------
# Photometry
# ---------------------------------------------------------------------------

# Bumped whenever PhotometryPipelineQualityMetrics's shape changes
# meaningfully.
PHOTOMETRY_PIPELINE_VERSION = "1.5.0"


class FrameEnsembleComposition(BaseModel):
    """Tracks which comparison stars a picture's brightness was measured with.

    To tell if a star got brighter or dimmer, its light is compared
    against a group of other, steady stars in the same picture (called
    the "ensemble"). This records which stars were in that group.
    """

    model_config = ConfigDict(populate_by_name=True)

    frame_path: str = Field(alias="framePath")
    ensemble_size: int = Field(alias="ensembleSize")
    excluded_comparison_star_ids: list[str] = Field(default_factory=list, alias="excludedComparisonStarIds")


class SessionTieRecord(BaseModel):
    """How one observing session was put on the field's brightness scale.

    Each session divides a star's flux by its own comparison stars, so two
    sessions can place the same constant star at different normalized
    levels. Before the sessions are joined, every session but the reference
    one is multiplied by one factor found from the stars both sessions
    measured. This record keeps that factor and what it rests on, so a
    reader can judge it. See `pipelines.photometry.session_tie`.
    """

    model_config = ConfigDict(populate_by_name=True)

    session_id: str = Field(alias="sessionId")
    # The session every other session is scaled onto: the one with the most
    # measured stars (the earliest, when several tie).
    reference_session_id: str = Field(alias="referenceSessionId")
    # "reference" for the reference session itself, "tied" for a session
    # that was scaled, "untied" for one that was left as measured.
    status: str = Field(alias="status")
    # The multiplier applied to the session's normalized levels, no units.
    # `None` unless the session is "tied". 1 would mean the two ensembles
    # agree.
    factor: float | None = Field(default=None, alias="factor")
    # The standard error of the factor as a fraction of the level, and the
    # robust standard deviation of the tie stars' level ratios as a fraction
    # of the level. `None` unless the session is "tied" (the spread is also
    # kept when the session is untied for want of stars and some ratios exist).
    uncertainty: float | None = Field(default=None, alias="uncertainty")
    spread: float | None = Field(default=None, alias="spread")
    # How many stars the factor was found from, after clipping.
    tie_star_count: int = Field(default=0, alias="tieStarCount")
    # Why the session is "untied", in plain words. `None` otherwise.
    reason: str | None = Field(default=None, alias="reason")


class SessionScintillationRecord(BaseModel):
    """The scintillation term that one session's flux errors carry.

    The CCD equation has no term for scintillation (the twinkling of a star
    in the air), so a bright star scatters more than its error says. Each
    session adds one term to every point's error: Young's prediction for the
    frame times a coefficient. The coefficient is measured from the session's
    comparison stars when there are enough of them, and is a documented
    factor otherwise. This record keeps both and the reason. See
    `pipelines.photometry.processing.scintillation_term`.
    """

    model_config = ConfigDict(populate_by_name=True)

    session_id: str = Field(default="", alias="sessionId")
    # "measured": the coefficient was fitted and kept. "measured_limited":
    # it was fitted but lay outside the plausible range and was moved to the
    # nearest end. "fallback": too little data to fit, so the documented
    # factor was used. "none": no term was added (the reason says why).
    source: str = Field(alias="source")
    # The multiplier on Young's prediction that was applied, no units.
    # `None` when no term was added.
    coefficient: float | None = Field(default=None, alias="coefficient")
    # The fitted multiplier before any limiting. `None` unless fitted.
    measured_coefficient: float | None = Field(default=None, alias="measuredCoefficient")
    # The median over the session's frames of Young's prediction, and of the
    # term that was added (prediction times coefficient), in millimagnitudes.
    predicted_young_mmag: float | None = Field(default=None, alias="predictedYoungMmag")
    used_mmag: float | None = Field(default=None, alias="usedMmag")
    # The comparison stars and frames the fit rests on.
    member_count: int = Field(default=0, alias="memberCount")
    frame_count: int = Field(default=0, alias="frameCount")
    # Why the source is not "measured", in plain words. `None` otherwise.
    reason: str | None = Field(default=None, alias="reason")


class NoiseModelPoint(BaseModel):
    """One point of a photometry run's noise-model curve.

    The curve says how much scatter a constant star of each brightness shows
    in the run's field. A plot of these points, with the stars' own
    `instrumentalMag` and `rmsMag`, shows which stars sit above the curve.
    """

    model_config = ConfigDict(populate_by_name=True)

    # The median instrumental magnitude (-2.5 log10 of the flux in ADU per
    # second) of the stars in this bin of the fit.
    instrumental_mag: float = Field(alias="instrumentalMag")
    # The median scatter of those stars, in magnitudes.
    rms_mag: float = Field(alias="rmsMag")
    # How many stars were in the bin.
    star_count: int = Field(alias="starCount")


class PhotometryPipelineQualityMetrics(StarIdentificationMetrics):
    """Measurements recorded when measuring the brightness of stars.

    This tracks how many stars were processed and if any variable stars
    were found.
    """

    stars_processed: int = Field(alias="starsProcessed")
    stars_found: int = Field(alias="starsFound")
    frames_processed: int = Field(alias="framesProcessed")
    rejected_frames: list[ExcludedFrame] = Field(default_factory=list, alias="rejectedFrames")
    frame_ensemble_composition: list[FrameEnsembleComposition] = Field(
        default_factory=list, alias="frameEnsembleComposition"
    )
    variable_candidate_count: int = Field(alias="variableCandidateCount")
    # How steady a star's measured brightness was, night to night, for
    # stars that turned out NOT to be variable ("RMS" averages the
    # ups and downs into one number). A high number here means the
    # measurements themselves are noisy, not that the star is
    # actually changing.
    light_curve_scatter_rms_mag: float | None = Field(default=None, alias="lightCurveScatterRmsMag")
    cross_session_match_count: int = Field(default=0, alias="crossSessionMatchCount")
    # The field's noise-model curve, brightest bin first: how much scatter a
    # constant star of each brightness shows (see
    # `pipelines.photometry.processing.variability_indices`). Empty when the
    # field had too few stars to fit one.
    noise_model_curve: list[NoiseModelPoint] = Field(default_factory=list, alias="noiseModelCurve")
    # "WCS" (World Coordinate System) is the map, stored in a picture's
    # file, from its pixels to real sky coordinates. These three lists
    # track sessions where that map was missing, already correct and
    # reused as-is, or wrong and had to be recalculated.
    sessions_missing_wcs: list[str] = Field(default_factory=list, alias="sessionsMissingWcs")
    # One record for each session of a run that joined several sessions: the
    # factor that put it on the reference session's brightness scale, or the
    # reason it was left as measured.
    session_ties: list[SessionTieRecord] = Field(default_factory=list, alias="sessionTies")
    # One record for each session: the scintillation term its flux errors
    # carry, how its size was found and the reason when it was not measured.
    session_scintillation: list[SessionScintillationRecord] = Field(
        default_factory=list, alias="sessionScintillation"
    )
    long_term_variable_candidate_count: int = Field(default=0, alias="longTermVariableCandidateCount")
    astrometry_identified_star_count: int = Field(default=0, alias="astrometryIdentifiedStarCount")
    sessions_with_reused_header_wcs: list[str] = Field(
        default_factory=list, alias="sessionsWithReusedHeaderWcs"
    )
    sessions_with_replaced_header_wcs: list[str] = Field(
        default_factory=list, alias="sessionsWithReplacedHeaderWcs"
    )


class PhotometryQualitySummary(PipelineQualitySummaryBase):
    """The final saved report for a photometry (brightness-measuring) job."""

    pipeline_name: str = Field(default="photometry", alias="pipelineName")
    pipeline_version: str = Field(default=PHOTOMETRY_PIPELINE_VERSION, alias="pipelineVersion")
    photometry_metrics: PhotometryPipelineQualityMetrics = Field(alias="photometryMetrics")
    # The stacks this run used. Empty in an older saved summary.
    stacks_used: list[StackUsed] = Field(default_factory=list, alias="stacksUsed")


# ---------------------------------------------------------------------------
# Spectroscopy
# ---------------------------------------------------------------------------

# Bumped whenever SpectroscopyPipelineQualityMetrics's shape changes
# meaningfully.
SPECTROSCOPY_PIPELINE_VERSION = "1.7.0"


class SpectroscopyPipelineQualityMetrics(StarIdentificationMetrics):
    """Measurements recorded when analyzing a star's light spectrum.

    A spectroscope splits a star's light into a rainbow-like streak (the
    "trail") so its colors can be measured. This class tracks details
    about that streak, like how wide it is and whether any part of it
    was too bright (saturated).
    """

    # The "zero order" is the star's plain, undispersed image that shows
    # up alongside the rainbow streak -- it's much brighter, so it's
    # checked separately for overexposure.
    zero_order_saturated_pixel_fraction: float | None = Field(
        default=None, alias="zeroOrderSaturatedPixelFraction"
    )
    zero_order_saturation_flagged: bool = Field(default=False, alias="zeroOrderSaturationFlagged")
    # The angle, in degrees, that the rainbow streak is tilted at in
    # the picture.
    dispersion_angle_deg: float | None = Field(default=None, alias="dispersionAngleDeg")
    trail_width_profile_available: bool = Field(default=False, alias="trailWidthProfileAvailable")
    median_trail_width_px: float | None = Field(default=None, alias="medianTrailWidthPx")
    # How many classified stars had a best match above `NO_GOOD_MATCH_RMS`, or
    # a gap to the best reference of another spectral class below
    # `AMBIGUOUS_RMS_GAP`. Each star's own match number and gap are on the
    # star (`self_determined_spectral_type_rms`, `rms_gap_to_next_class`).
    poor_match_classification_count: int = Field(default=0, alias="poorMatchClassificationCount")
    ambiguous_classification_count: int = Field(default=0, alias="ambiguousClassificationCount")
    # How many detected stars the run left out before extraction: stars with
    # no part of their trail on the image, and stars with no catalog identity
    # (which are dropped at save anyway). A summary saved before these were
    # recorded reads 0.
    skipped_no_trail_star_count: int = Field(default=0, alias="skippedNoTrailStarCount")
    skipped_unidentified_star_count: int = Field(default=0, alias="skippedUnidentifiedStarCount")
    # How many extracted spectra were dropped for a signal-to-noise below the
    # limit for absorption-feature detection (see
    # `MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE`). They are not analyzed or
    # stored; the stack's target star is never dropped. The single-
    # image run counts them; a summary saved before this was recorded reads 0.
    below_feature_limit_star_count: int = Field(default=0, alias="belowFeatureLimitStarCount")
    # How many stars could not be compared with Gaia XP because the download of
    # their XP spectrum failed (a star with no XP spectrum is not counted).
    # Their spectra are otherwise unaffected. The single-image run counts them;
    # a summary saved before this was recorded reads 0.
    gaia_xp_download_failed_star_count: int = Field(default=0, alias="gaiaXpDownloadFailedStarCount")
    # How many stars had no catalog reddening because the Gaia lookup failed
    # (a star Gaia holds no reddening for is not counted). Those stars were
    # classified as observed. The single-image run counts them; a summary
    # saved before this was recorded reads 0.
    reddening_lookup_failed_star_count: int = Field(default=0, alias="reddeningLookupFailedStarCount")
    # How each quality checkpoint went across the run's spectra, in stage
    # order: for each of the four stages, how many spectra were checked, how
    # many had a failed metric, and the median of each numeric metric (see
    # `StageQualityRollup`). `None` for a summary saved before this was
    # recorded, and for a run with no spectra.
    stage_quality_summary: list[StageQualityRollup] | None = Field(default=None, alias="stageQualitySummary")
    # How the run's spectra compare with their Gaia DR3 XP spectra: in each of
    # four bands, the median ratio observed / XP over the compared stars (the
    # measured residual instrument response) and its scatter, and the median
    # tilt (see `GaiaXpRunSummary`). `None` for a summary saved before this was
    # recorded, and for a run in which no star was compared.
    gaia_xp_summary: GaiaXpRunSummary | None = Field(default=None, alias="gaiaXpSummary")
    # How much the spectra's wavelength zero points scatter across the run,
    # before and after the pipeline's correction, and how the offsets relate
    # to zero-order saturation (see `WavelengthScaleSummary`). `None` for a
    # summary saved before this was recorded, and for a run in which no
    # spectrum had a measured offset.
    wavelength_scale_summary: WavelengthScaleSummary | None = Field(
        default=None, alias="wavelengthScaleSummary"
    )


class SpectroscopyQualitySummary(PipelineQualitySummaryBase):
    """The final saved report for a spectroscopy (light-spectrum) job."""

    pipeline_name: str = Field(default="spectroscopy", alias="pipelineName")
    pipeline_version: str = Field(default=SPECTROSCOPY_PIPELINE_VERSION, alias="pipelineVersion")
    upstream_quality_summary_reference: str | None = Field(
        default="stacking", alias="upstreamQualitySummaryReference"
    )
    spectroscopy_metrics: SpectroscopyPipelineQualityMetrics = Field(alias="spectroscopyMetrics")
    # The stacks this run used. Empty in an older saved summary.
    stacks_used: list[StackUsed] = Field(default_factory=list, alias="stacksUsed")


# ---------------------------------------------------------------------------
# Asteroid detection
# ---------------------------------------------------------------------------

# Bumped whenever AsteroidDetectionPipelineQualityMetrics's shape
# changes meaningfully.
ASTEROID_DETECTION_PIPELINE_VERSION = "1.1.0"


class AsteroidDetectionPipelineQualityMetrics(BaseModel):
    """Measurements for the process that searches for moving asteroids.

    This tracks how many candidates were found and how many passed each
    successive check (e.g., did it move in a straight line? did it match a
    known asteroid?).
    """

    model_config = ConfigDict(populate_by_name=True)

    # "WCS" (World Coordinate System) is the map from a picture's pixels
    # to real sky coordinates. A frame needs one before it can be
    # searched for moving objects.
    frames_with_wcs_estimate: int = Field(alias="framesWithWcsEstimate")
    frames_excluded_missing_pointing_metadata: int = Field(alias="framesExcludedMissingPointingMetadata")
    candidates_detected: int = Field(alias="candidatesDetected")
    candidates_persistence_confirmed: int = Field(alias="candidatesPersistenceConfirmed")
    # How many candidates moved at a steady speed in a straight line
    # across the pictures, the way a real asteroid would (as opposed to
    # a camera glitch or a cosmic ray hit).
    candidates_rate_linearity_confirmed: int = Field(alias="candidatesRateLinearityConfirmed")
    # How many candidates were matched to a real, already-known asteroid
    # by checking a database of predicted asteroid positions
    # ("ephemeris" means a table of where something will be over time).
    candidates_ephemeris_matched: int = Field(alias="candidatesEphemerisMatched")
    # How many times the known-asteroid database (SkyBoT) was asked about the
    # field, and how many of those questions failed. A failed question looks
    # the same as an empty field, so without these a network error would make
    # every real mover seem unknown.
    ephemeris_queries_attempted: int = Field(default=0, alias="ephemerisQueriesAttempted")
    ephemeris_queries_failed: int = Field(default=0, alias="ephemerisQueriesFailed")
    # How the straight-line (residual) test went. The pipeline has always
    # counted these; they were dropped here because the class had no fields
    # for them. A summary saved before they were kept reads them as None.
    residual_chains_tested: int | None = Field(default=None, alias="residualChainsTested")
    residual_chains_rejected: int | None = Field(default=None, alias="residualChainsRejected")
    residual_chains_non_monotonic: int | None = Field(default=None, alias="residualChainsNonMonotonic")
    residual_assumed_error_detections: int | None = Field(
        default=None, alias="residualAssumedErrorDetections"
    )
    # The largest RMS-to-position-error ratio among the accepted tracks; the
    # pipeline gives 0.0 when no track was accepted.
    residual_worst_accepted_ratio: float | None = Field(default=None, alias="residualWorstAcceptedRatio")


class AsteroidDetectionQualitySummary(PipelineQualitySummaryBase):
    """The final saved report for an asteroid-hunting job."""

    pipeline_name: str = Field(default="asteroid_detection", alias="pipelineName")
    pipeline_version: str = Field(default=ASTEROID_DETECTION_PIPELINE_VERSION, alias="pipelineVersion")
    upstream_quality_summary_reference: str | None = Field(
        default="astrometry", alias="upstreamQualitySummaryReference"
    )
    asteroid_detection_metrics: AsteroidDetectionPipelineQualityMetrics = Field(
        alias="asteroidDetectionMetrics"
    )
