"""The quality metrics the astrometry pipeline declares.

The metrics are the Gaia match of the plate solution: how many stars it used
and how far they sit from their Gaia positions. Both are about the one stacked
image. The checks are the run's five gates and its notices; each is stored
with the run's job, with its outcome and limit. Nothing here measures
anything: `post_processing/record_quality.py` stores the values next to the
quality summary.

Names follow ``<checkpoint>.<snake_case>``, so a gate's name is joined to the
prefix ``gate_`` (for example ``astrometry.gate_astrometric_residual``).
"""

from astrometricslib.models.quality.check_spec import CheckSpec
from astrometricslib.models.quality.measurement import SubjectLevel
from astrometricslib.models.quality.metric_spec import (
    Checkpoint,
    Direction,
    MetricPurpose,
    MetricSpec,
    UncertaintyKind,
)
from astrometricslib.pipelines.shared.quality.notices import camera_without_profile_spec, notice_spec

ASTROMETRY_GAIA_MATCH_STAR_COUNT = "astrometry.gaia_match_star_count"
ASTROMETRY_GAIA_MATCH_RMS_ARCSEC = "astrometry.gaia_match_rms_arcsec"

# The share of the target's own pixels, in each frame of the stack, that reach
# the clip ceiling or leave the sensor's linear range. Counts are not stored:
# a count is the share times the row's sample count (the pixels of the disc).

# The residual the stars' own noise leads one to expect, stored beside the
# measured Gaia residual as its parts. Each is a root mean square of the
# distance between a star and its Gaia position (two axes), over the stars of
# the Gaia fit. The Gaia position error at the image's epoch is declared too,
# and is never measured (the cache holds no Gaia errors).

ASTROMETRY_GATE_PLATE_SOLVE = "astrometry.gate_plate_solve"
ASTROMETRY_GATE_SOURCE_DETECTION = "astrometry.gate_source_detection"
ASTROMETRY_GATE_CATALOG_MATCHES = "astrometry.gate_catalog_matches"
ASTROMETRY_GATE_ASTROMETRIC_RESIDUAL = "astrometry.gate_astrometric_residual"
ASTROMETRY_GATE_CATALOG_LOOKUP = "astrometry.gate_catalog_lookup"

# The notice that some Gaia tiles under the image were not in the cache to the
# query depth, so their detections got no Gaia name.
ASTROMETRY_NOTICE_GAIA_TILES_MISSING = "astrometry.notice_gaia_tiles_missing"

# The notices of the point-source test: some detections were dropped as
# extended (galaxy cores and knots), and the test could not run as designed.
ASTROMETRY_NOTICE_EXTENDED_DETECTIONS_DROPPED = "astrometry.notice_extended_detections_dropped"
ASTROMETRY_NOTICE_POINT_SOURCE_TEST_LIMITED = "astrometry.notice_point_source_test_limited"
ASTROMETRY_NOTICE_GAIA_COMPARISON_LIMITED = "astrometry.notice_gaia_comparison_limited"

# A value read from the one stacked image (its stars, its solution, its pixel
# scale) belongs to that stack. A count of what the run did (solver uploads,
# online lookups) and each self-check belong to the run.
_STACK_ONLY = (SubjectLevel.STACK,)
_NO_UNCERTAINTY = "No uncertainty is reported. The value is an exact count."
_BAND = "Not applicable: the run works on one stacked image, whatever its filter."
_ADAPTER = "pipelines.astrometry.runner.AstrometryPipelineAdapter"
_POSITION_ERROR_UNCERTAINTY = (
    "No uncertainty is reported. The RMS is a single summary of the star-to-star distances and the "
    "pipeline keeps no error on it."
)


def _count_metric(
    name: str,
    meaning: str,
    estimator: str,
    sample_definition: str,
    purpose_reason: str,
    *,
    better: Direction = Direction.NONE,
    computed_by: str = _ADAPTER,
    register_entry: str | None = None,
    levels: tuple[SubjectLevel, ...] = _STACK_ONLY,
) -> MetricSpec:
    """Declare one count of the astrometry pipeline.

    Parameters
    ----------
    name : `str`
        The metric name.
    meaning : `str`
        One line in plain words.
    estimator : `str`
        How the count is made.
    sample_definition : `str`
        What is counted.
    purpose_reason : `str`
        Why the count is kept.
    better : `Direction`, optional
        Which direction is better. Most counts have none.
    computed_by : `str`, optional
        Dotted path of the code that counts it.
    register_entry : `str` or `None`, optional
        The validation register entry that backs the count, if one does.
    levels : `tuple` [`SubjectLevel`], optional
        What the count is about. The stacked image unless the caller says run.

    Returns
    -------
    spec : `MetricSpec`
        A context metric, unit ``count``, with no uncertainty.
    """
    return MetricSpec(
        name=name,
        definition_version=1,
        unit="count",
        checkpoint=Checkpoint.ASTROMETRY,
        levels=levels,
        better=better,
        meaning=meaning,
        estimator=estimator,
        sample_definition=sample_definition,
        band=_BAND,
        computed_by=computed_by,
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_NO_UNCERTAINTY,
        register_entry=register_entry,
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=purpose_reason,
    )


def _value_metric(
    name: str,
    unit: str,
    meaning: str,
    estimator: str,
    sample_definition: str,
    purpose_reason: str,
    *,
    better: Direction = Direction.NONE,
    computed_by: str = _ADAPTER,
    register_entry: str | None = None,
    purpose: MetricPurpose = MetricPurpose.CONTEXT,
    decisions: tuple[str, ...] = (),
    levels: tuple[SubjectLevel, ...] = _STACK_ONLY,
) -> MetricSpec:
    """Declare one measured value of the astrometry pipeline.

    Parameters
    ----------
    name : `str`
        The metric name.
    unit : `str`
        The unit of the value.
    meaning : `str`
        One line in plain words.
    estimator : `str`
        How the value is made.
    sample_definition : `str`
        What is measured.
    purpose_reason : `str`
        Why the value is kept.
    better : `Direction`, optional
        Which direction is better.
    computed_by : `str`, optional
        Dotted path of the code that measures it.
    register_entry : `str` or `None`, optional
        The validation register entry that backs the value, if one does.
    purpose : `MetricPurpose`, optional
        Why the metric exists. Context unless a self-check reads it.
    decisions : `tuple` [`str`], optional
        The self-checks that read the value, as documentation only.
    levels : `tuple` [`SubjectLevel`], optional
        What the value is about. The stacked image unless the caller says run.

    Returns
    -------
    spec : `MetricSpec`
        A metric with no uncertainty.
    """
    return MetricSpec(
        name=name,
        definition_version=1,
        unit=unit,
        checkpoint=Checkpoint.ASTROMETRY,
        levels=levels,
        better=better,
        meaning=meaning,
        decisions=decisions,
        estimator=estimator,
        sample_definition=sample_definition,
        band=_BAND,
        computed_by=computed_by,
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_POSITION_ERROR_UNCERTAINTY,
        register_entry=register_entry,
        purpose=purpose,
        purpose_reason=purpose_reason,
    )


ASTROMETRY_METRICS: tuple[MetricSpec, ...] = (
    _count_metric(
        ASTROMETRY_GAIA_MATCH_STAR_COUNT,
        "How many stars the Gaia match of the solution used.",
        "The number of detected stars kept after matching to Gaia and clipping outliers.",
        "The detected stars matched to a Gaia position. Missing when the match was not made.",
        "The Gaia RMS is over these stars, so the count says how far to trust it.",
        better=Direction.HIGHER,
        computed_by="pipelines.astrometry.processing.gaia_match.measure_gaia_match",
        register_entry="AST-02",
    ),
    _value_metric(
        ASTROMETRY_GAIA_MATCH_RMS_ARCSEC,
        "arcsec",
        "How far the detected stars sit from their Gaia DR3 positions under the plate solution, as a "
        "root mean square.",
        "Root mean square of the distance between each Gaia-matched star and its Gaia position, moved to "
        "the image's date. The solution is the plate solver's own and is not changed. Stars more than 3 "
        "robust standard deviations from the median distance are left out. It does not depend on the "
        "plate solver's own fit.",
        "The Gaia-matched stars that were kept. Missing when the match was not made or had too few stars.",
        "The `astrometric_residual` self-check judges it first, because it is independent of the solver.",
        better=Direction.LOWER,
        computed_by="pipelines.astrometry.processing.gaia_match.measure_gaia_match",
        register_entry="AST-02",
        purpose=MetricPurpose.DECISION,
        decisions=("run flag",),
    ),
)

ASTROMETRY_CHECKS: tuple[CheckSpec, ...] = (
    CheckSpec(
        ASTROMETRY_GATE_PLATE_SOLVE,
        "count",
        "Whether the image was solved to sky coordinates.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        ASTROMETRY_GATE_SOURCE_DETECTION, "count", "Whether the detector found any star.", (SubjectLevel.RUN,)
    ),
    CheckSpec(
        ASTROMETRY_GATE_CATALOG_MATCHES,
        "count",
        "Whether enough stars were matched to a catalog for the fit to be reliable.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        ASTROMETRY_GATE_ASTROMETRIC_RESIDUAL,
        "fraction",
        "Whether the plate solution misses its stars by a large part of a star's width.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        ASTROMETRY_GATE_CATALOG_LOOKUP,
        "fraction",
        "Whether the online catalog lookups worked.",
        (SubjectLevel.RUN,),
    ),
    camera_without_profile_spec("astrometry"),
    notice_spec(
        ASTROMETRY_NOTICE_GAIA_TILES_MISSING,
        SubjectLevel.RUN,
        "count",
        "Whether some Gaia sky tiles under the image were missing, so stars there have no Gaia name.",
    ),
    notice_spec(
        ASTROMETRY_NOTICE_EXTENDED_DETECTIONS_DROPPED,
        SubjectLevel.RUN,
        "count",
        "Whether some detections were dropped as extended (galaxy cores and knots), not stars.",
    ),
    notice_spec(
        ASTROMETRY_NOTICE_POINT_SOURCE_TEST_LIMITED,
        SubjectLevel.RUN,
        "count",
        "Whether the point-source test ran with less than its full method, or not at all.",
    ),
    notice_spec(
        ASTROMETRY_NOTICE_GAIA_COMPARISON_LIMITED,
        SubjectLevel.RUN,
        "count",
        "Whether something in the image or the star cache limits the names or the measured position error.",
    ),
)
