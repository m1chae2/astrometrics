"""Notice rows: warnings that are not a gate, stored so a job can list them.

A pipeline records most of its warnings as gates: a self-check with a number,
a limit and an outcome. A few warnings are not gates. They are facts the
pipeline noticed and wants a person to know, such as "this camera has no
profile" or "40 frames were moved out of the stack". A
notice row keeps each of them in the measurement table, so
`Jobs.query(detail="warnings")` lists them next to the failed gates.

A notice row is a measurement with the check outcome ``failed``. Its value
counts what was noticed (frames moved, cameras without a profile). Its limit
is zero, because the notice is raised on any occurrence: there is no tuned
threshold. The row's reason is the sentence that says what was noticed.

This module builds the declarations (`notice_spec`) and the rows
(`notice_measurement`). Each pipeline's ``metrics.py`` declares its own
notices, and the code that stores a pipeline's rows builds them.

Two notices are shared by several pipelines and built here: "the camera has
no profile" (every pipeline) and "this stage needs astrometry" (photometry
and spectroscopy, which read astrometry's plate solution and never run
astrometry themselves).
"""

from astrometricslib.models.quality.check_spec import CheckSpec
from astrometricslib.models.quality.gate_result import GateStatus
from astrometricslib.models.quality.limit import LimitTier, QualityLimit
from astrometricslib.models.quality.measurement import QualityMeasurement, QualitySubject, SubjectLevel
from astrometricslib.pipelines.shared.quality.pipeline_measurements import (
    PipelineRunContext,
    build_measurement,
)

__all__ = [
    "NOTICE_REGISTER_ENTRY",
    "camera_without_profile_measurement",
    "camera_without_profile_metric_name",
    "camera_without_profile_reason",
    "camera_without_profile_spec",
    "needs_astrometry_measurement",
    "needs_astrometry_metric_name",
    "needs_astrometry_spec",
    "notice_limit",
    "notice_measurement",
    "notice_spec",
]

NOTICE_REGISTER_ENTRY = "STK-58"
"""The validation register entry that describes notice rows."""

_NOTICE_LIMIT_DERIVATION = (
    "The notice is raised on any occurrence, so the limit is zero. No threshold was tuned "
    "(validation register STK-58)."
)
"""How a notice's limit is explained to a reader."""


def notice_limit(unit: str = "count", derivation: str = _NOTICE_LIMIT_DERIVATION) -> QualityLimit:
    """Build the limit of a notice: any occurrence is reported.

    Parameters
    ----------
    unit : `str`, optional
        The unit of the notice's value.
    derivation : `str`, optional
        How the limit is explained.

    Returns
    -------
    limit : `QualityLimit`
        A limit of zero. Its tier is ``geometry``: the rule follows from how
        the data are used, not from a tuned number.
    """
    return QualityLimit(
        value=0.0,
        unit=unit,
        tier=LimitTier.GEOMETRY,
        derivation=derivation,
        registerEntry=NOTICE_REGISTER_ENTRY,
    )


def notice_spec(name: str, level: SubjectLevel, unit: str, meaning: str) -> CheckSpec:
    """Declare one notice check.

    Parameters
    ----------
    name : `str`
        The check name, ``<pipeline>.notice_<what was noticed>``.
    level : `SubjectLevel`
        The level of the subject the notice is about.
    unit : `str`
        The unit of the value.
    meaning : `str`
        One line in plain words.

    Returns
    -------
    spec : `CheckSpec`
        A declaration whose rows carry the outcome ``failed`` and a limit of
        zero.
    """
    return CheckSpec(name, unit, meaning, (level,))


def notice_measurement(
    spec: CheckSpec,
    value: float,
    context: PipelineRunContext,
    subject: QualitySubject,
    reason: str,
    *,
    action_taken: str | None = None,
    limit: QualityLimit | None = None,
) -> QualityMeasurement:
    """Build the row of one notice.

    Parameters
    ----------
    spec : `CheckSpec`
        The notice's declaration.
    value : `float`
        What was noticed, such as a number of frames.
    context : `PipelineRunContext`
        The run's shared facts. The row carries its job id.
    subject : `QualitySubject`
        What the notice is about.
    reason : `str`
        The sentence that says what was noticed.
    action_taken : `str`, optional
        What the pipeline did about it, when it acted.
    limit : `QualityLimit`, optional
        The limit to store. Defaults to `notice_limit` in the spec's unit.

    Returns
    -------
    measurement : `QualityMeasurement`
        A measured row with the outcome ``failed``.
    """
    return build_measurement(
        spec,
        value,
        context,
        subject,
        reason=reason,
        check_outcome=GateStatus.FAILED,
        check_limit=limit if limit is not None else notice_limit(spec.unit),
        action_taken=action_taken,
    )


def camera_without_profile_metric_name(pipeline: str) -> str:
    """Give the name of a pipeline's "camera has no profile" notice.

    Parameters
    ----------
    pipeline : `str`
        The pipeline, such as ``"photometry"``.

    Returns
    -------
    name : `str`
        ``<pipeline>.notice_camera_without_profile``.
    """
    return f"{pipeline}.notice_camera_without_profile"


def camera_without_profile_spec(pipeline: str) -> CheckSpec:
    """Declare a pipeline's "camera has no profile" notice.

    Parameters
    ----------
    pipeline : `str`
        The pipeline, such as ``"photometry"``.

    Returns
    -------
    spec : `CheckSpec`
        The declaration. A stack's notice is about the stack; any other
        pipeline's is about the run.
    """
    return notice_spec(
        camera_without_profile_metric_name(pipeline),
        SubjectLevel.STACK if pipeline == "stacking" else SubjectLevel.RUN,
        "count",
        "Whether the frames came from a camera that has no camera profile.",
    )


def camera_without_profile_measurement(
    camera_name: str, context: PipelineRunContext, subject: QualitySubject
) -> QualityMeasurement:
    """Build the row that says a camera has no profile.

    Parameters
    ----------
    camera_name : `str`
        The camera that took the frames.
    context : `PipelineRunContext`
        The run's shared facts. Its pipeline name picks the metric.
    subject : `QualitySubject`
        The stack, or the run, the notice is about.

    Returns
    -------
    measurement : `QualityMeasurement`
        A failed notice whose reason is the sentence for the camera.
    """
    return notice_measurement(
        camera_without_profile_spec(context.pipeline_name),
        1.0,
        context,
        subject,
        camera_without_profile_reason(camera_name),
    )


def camera_without_profile_reason(camera_name: str) -> str:
    """Write the sentence for a camera that has no profile.

    Parameters
    ----------
    camera_name : `str`
        The camera that took the frames.

    Returns
    -------
    reason : `str`
        The sentence.
    """
    return f"camera {camera_name!r} has no camera profile; generic assumptions about the sensor were used"


def needs_astrometry_metric_name(pipeline: str) -> str:
    """Give the name of a stage's "skipped: needs astrometry" notice.

    Parameters
    ----------
    pipeline : `str`
        The stage, ``"photometry"`` or ``"spectroscopy"``.

    Returns
    -------
    name : `str`
        ``<pipeline>.notice_needs_astrometry``.
    """
    return f"{pipeline}.notice_needs_astrometry"


def needs_astrometry_spec(pipeline: str) -> CheckSpec:
    """Declare a stage's "skipped: needs astrometry" notice.

    Parameters
    ----------
    pipeline : `str`
        The stage, ``"photometry"`` or ``"spectroscopy"``. It must also be the
        name of a `Checkpoint`.

    Returns
    -------
    spec : `CheckSpec`
        A run-level declaration. Its value is 1 when the stage was skipped.
    """
    return notice_spec(
        needs_astrometry_metric_name(pipeline),
        SubjectLevel.RUN,
        "count",
        "Whether the stage was skipped because astrometry's plate solution was missing or out of date.",
    )


def needs_astrometry_measurement(
    reason: str, context: PipelineRunContext, subject: QualitySubject
) -> QualityMeasurement:
    """Build the row that says a stage was skipped because it needs astrometry.

    Parameters
    ----------
    reason : `str`
        The skip sentence, ``needs astrometry: <why>; run ... first``.
    context : `PipelineRunContext`
        The run's shared facts. Its pipeline name picks the metric.
    subject : `QualitySubject`
        The run the notice is about.

    Returns
    -------
    measurement : `QualityMeasurement`
        A failed notice whose reason is the skip sentence, with the action
        "stage skipped".
    """
    return notice_measurement(
        needs_astrometry_spec(context.pipeline_name),
        1.0,
        context,
        subject,
        reason,
        action_taken="stage skipped",
    )
