"""Auto-generate TypeScript interfaces and enums from backend Pydantic models.

Enforces synchronization between backend data models and frontend
TypeScript contracts. It also writes the backend's public interface from
`backend.public_interface`: the list of RPC method names (`RPC_METHODS`,
`RpcMethod`) and the paths of the other routes (`BACKEND_ROUTES`), so the
UI can only name methods and routes the backend serves.
"""

import os
import re
import sys
from datetime import date, datetime
from enum import Enum
from typing import Annotated, Any, Union, get_args, get_origin, get_type_hints

from pydantic import BaseModel

# Ensure we can import from backend
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from astrometricslib import FilterType, Telescope
from astrometricslib.exceptions import ErrorInfo
from astrometricslib.foundation.jobs.models import ProcessingJob, ProcessStatus
from astrometricslib.models.applied_camera_profile import AppliedCameraProfile
from astrometricslib.models.astropy_fields import ASTROPY_JSON_SHAPES, json_shape_name
from astrometricslib.models.calibration_ingest import CalibrationMeasurementReport, CalibrationSetHealth
from astrometricslib.models.calibration_inventory import CalibrationEntry, CalibrationStats
from astrometricslib.models.catalog_queries import OverlayStar, TargetStarCount
from astrometricslib.models.job_queries import JobLogLine, JobSummary, JobWarning, LineageRun
from astrometricslib.models.measured_line_spread import MeasuredLineSpread
from astrometricslib.models.moving_object import (
    AsteroidDetectionCandidate,
    CascadeStage,
    EphemerisMatch,
    FrameDetection,
    MovingObjectTrack,
)
from astrometricslib.models.processing_results import (
    PredictedCalibration,
    PredictedFrame,
    PredictedGroup,
    PreviewRemakeResult,
    StackPrediction,
)
from astrometricslib.models.quality.astrometry_quality import CatalogMatchQuality
from astrometricslib.models.quality.blink_pair import BlinkPair
from astrometricslib.models.quality.capture_setting import CaptureSetting
from astrometricslib.models.quality.detections import PointSourceScore, StarDetection
from astrometricslib.models.quality.excluded_frames import SetAsideFrameRecord
from astrometricslib.models.quality.frame_status import FrameStatus, FrameStatusReport
from astrometricslib.models.quality.gaia_xp_comparison import (
    GaiaXpBandResidual,
    GaiaXpBandSummary,
    GaiaXpComparison,
    GaiaXpRunSummary,
)
from astrometricslib.models.quality.gate_result import GateResult, GateStatus
from astrometricslib.models.quality.image_measurements import FoundStars
from astrometricslib.models.quality.limit import LimitTier, QualityLimit
from astrometricslib.models.quality.measurement import (
    MeasurementOrigin,
    MeasurementReference,
    MeasurementStatus,
    QualityMeasurement,
    QualitySubject,
    StarResultReference,
    SubjectLevel,
)
from astrometricslib.models.quality.metric_spec import (
    Checkpoint,
    Direction,
    MetricPurpose,
    MetricSpec,
    MetricSummary,
    QualityProduct,
    UncertaintyKind,
)
from astrometricslib.models.quality.photometry_quality import OutputQualityAssessment
from astrometricslib.models.quality.quality_reports import StackQualityReport, StackSummary
from astrometricslib.models.quality.quality_summary import (
    AsteroidDetectionPipelineQualityMetrics,
    AsteroidDetectionQualitySummary,
    AstrometryPipelineQualityMetrics,
    AstrometryQualitySummary,
    ExcludedFrame,
    ExposureGroupSummary,
    FrameEnsembleComposition,
    NoiseModelPoint,
    PhotometryPipelineQualityMetrics,
    PhotometryQualitySummary,
    SessionScintillationRecord,
    SessionTieRecord,
    SpectroscopyPipelineQualityMetrics,
    SpectroscopyQualitySummary,
    StackingPipelineQualityMetrics,
    StackQualitySummary,
    TargetSessionContribution,
)
from astrometricslib.models.quality.row_frames import QualityRowFile, QualityRowResolution
from astrometricslib.models.quality.spectroscopy_quality import (
    AbsorptionFeatureLimits,
    CatalogComparison,
    DetectionLabelLimits,
    EmissionLineLimits,
    InputQualityAssessment,
    StageQualityCheckpoint,
    StageQualityMetric,
    StageQualityRollup,
)
from astrometricslib.models.quality.star_profile import (
    ProfileFit,
    RingHarmonic,
    RingNeighbor,
    StarProfileMeasurement,
)
from astrometricslib.models.sensor_noise_measurement import SensorNoiseMeasurement
from astrometricslib.models.spectral_cross_checks import LineIndexClassification, ReddeningRecord
from astrometricslib.models.stellar_source import (
    AnalysisResult,
    CalibrationGroupMatch,
    DifferentialRefractionRecord,
    ExtinctionCorrectionRecord,
    FileItem,
    GroupedFrameStat,
    PeriodogramResult,
    PhotometryResult,
    PlotData,
    SessionPhotometrySummary,
    SpectralExtractionDiagnostics,
    SpectralNoiseModelRecord,
    SpectroscopyResult,
    StackConfigurationRef,
    StellarObject,
    StellarSessionMatch,
    TransitCandidate,
    VariableCandidate,
)
from astrometricslib.models.target import (
    AsteroidDetectionResult,
    FitsHeaderEntry,
    FrameMeasurements,
    FrameRecord,
    ImageType,
    StackConfigurationResult,
    StackQualitySummaries,
    StretchParameters,
    Target,
    TargetObjectType,
)
from astrometricslib.models.wavelength_scale import (
    WavelengthScaleSummary,
    WavelengthZeroPointLine,
    WavelengthZeroPointLineCheck,
    WavelengthZeroPointRecord,
)
from backend.public_interface import ROUTES, RPC_METHODS, UI_EVENTS
from backend.services.data.image_service import TargetPicture, ViewerImage
from backend.services.data.star_transfer import StarPhotometryTransfer, StarSpectroscopyTransfer, StarTransfer
from backend.services.data.target_service import ListedFile, ListedStack, TargetFileList
from backend.services.infrastructure.system_status_service import (
    FrameCopyPulse,
    IndiStatus,
    IntrospectionEndpoint,
    IntrospectionMethod,
    ProcessingJobPulse,
    SystemHealth,
    SystemPulse,
    TelescopePulse,
)
from backend.services.processing.calibration_service import CalibrationQueryResult
from backend.services.processing.job_history_service import JobQueryResult
from backend.services.processing.stack_review_service import StackReviewStart
from wayfindinglib.drivers.indi_interface import TelescopeStatus
from wayfindinglib.models.control_status import SafetyStatus
from wayfindinglib.models.equipment_and_site.camera_noise import CameraNoiseSetting
from wayfindinglib.models.equipment_and_site.performance_envelope import (
    PerformanceEnvelope,
    TrackingRiskMap,
)
from wayfindinglib.models.planning.depth_goal import DepthGoalStatus, DepthLevelOption
from wayfindinglib.models.planning.framing import SkyCorner
from wayfindinglib.models.planning.mosaic import MosaicPanel
from wayfindinglib.models.planning.observation_package import ExposureRequest, ObservationPackage
from wayfindinglib.models.planning.sequence_plan import SequenceItem, SequencePlan
from wayfindinglib.models.planning.sequence_summary import SequenceSummary
from wayfindinglib.models.planning.sky_source import SkySource
from wayfindinglib.models.planning.suggestion_log import PackageChange, SuggestionLogEntry
from wayfindinglib.models.planning.target_report import TargetDatasetReport
from wayfindinglib.models.planning.tonight_ranking import TonightRanking
from wayfindinglib.models.planning.visibility import (
    MeridianCrossing,
    MeridianStatus,
    ObjectVisibility,
    SeparationRange,
    TimeSpan,
    VisibilitySample,
    VisibilitySpan,
)
from wayfindinglib.models.quality.statements import NeedsAttention, TargetStatement
from wayfindinglib.models.session.live_session_status import LiveSessionStatus
from wayfindinglib.models.session.night_list import NightListEntry, TargetChange
from wayfindinglib.models.session.night_quality import NightQuality
from wayfindinglib.models.session.observation_session import (
    ChecklistItem,
    Framing,
    ObservationSession,
    PlanChange,
    PlanChangeItem,
    WeatherSample,
)
from wayfindinglib.models.session.star_shape_review import StarShapeReview
from wayfindinglib.models.session.telemetry import (
    AlignmentAttempt,
    AlignmentSessionSummary,
    AlignmentTargetSession,
    AlignmentTrackPoint,
    GuidingSample,
    GuidingSpectrumAnalysis,
    GuidingSpectrumPeak,
    GuidingStats,
    LiveGuidingStatus,
    MountPointingModel,
    PolarAlignmentStatus,
)


def _array_of(item_type: str) -> str:
    """Write an array type, parenthesizing a union at the top level.

    Returns
    -------
    array_type : `str`
        ``(A | B)[]`` for a union item, ``A[]`` otherwise. A ``|`` inside
        ``<...>``, ``(...)`` or ``{...}`` belongs to the inner type and needs
        no parentheses.
    """
    depth = 0
    for character in item_type:
        if character in "<({":
            depth += 1
        elif character in ">)}":
            depth -= 1
        elif character == "|" and depth == 0:
            return f"({item_type})[]"
    return f"{item_type}[]"


USED_ASTROPY_SHAPES: set[str] = set()
"""Names of the astropy JSON shapes (``SkyCoordJson``, ...) the fields written
so far use. `render_astropy_shapes` writes an interface for each."""


def render_astropy_shapes() -> list[str]:
    """Write the TypeScript interface of each astropy JSON shape in use.

    Returns
    -------
    blocks : `list` [`str`]
        One ``export type`` block per shape named by a field written so far,
        in name order. Empty when no field uses an astropy type.
    """
    # A shape can name another shape (`SkyCoordJson` holds `TimeJson`), so
    # add what the used shapes mention until nothing new appears.
    pending = sorted(USED_ASTROPY_SHAPES)
    while pending:
        text = ASTROPY_JSON_SHAPES[pending.pop()]
        for other_name in ASTROPY_JSON_SHAPES:
            if other_name not in USED_ASTROPY_SHAPES and re.search(rf"\b{other_name}\b", text):
                USED_ASTROPY_SHAPES.add(other_name)
                pending.append(other_name)
    return [f"export type {name} = {ASTROPY_JSON_SHAPES[name]};" for name in sorted(USED_ASTROPY_SHAPES)]


def get_ts_type(py_type: Any) -> str:
    """Map a Python type to its equivalent TypeScript type.

    Recursively handles standard collection types, Unions, Enums, and
    Pydantic models.

    Parameters
    ----------
    py_type : `Any`
        The Python type annotation to translate.

    Returns
    -------
    ts_type : `str`
        The corresponding TypeScript type string.
    """
    # Base types
    if py_type is str:
        return "string"
    if py_type in (int, float):
        return "number"
    if py_type is bool:
        return "boolean"
    if py_type is Any:
        return "any"
    if py_type is datetime or py_type is date:
        return "string"
    if py_type is type(None) or py_type is None:
        return "null"

    # Enums
    if isinstance(py_type, type) and issubclass(py_type, Enum):
        return py_type.__name__

    origin = get_origin(py_type)
    args = get_args(py_type)

    if origin is Annotated:
        # An astropy field type (`SkyCoordField`, `QTableField`, ...) names the
        # JSON shape it is written as.
        shape_name = json_shape_name(py_type)
        if shape_name is not None:
            USED_ASTROPY_SHAPES.add(shape_name)
            return shape_name
        # A field type with a validator attached, such as `SettingNumber`:
        # the type it holds is what the JSON carries.
        return get_ts_type(args[0])

    if origin is Union:
        # Resolve all arguments of the Union to map properly to TS
        # types (including null)
        types = [get_ts_type(a) for a in args]
        unique_types = []
        for t in types:
            if t not in unique_types:
                unique_types.append(t)
        return " | ".join(unique_types)

    if origin in (list, set, frozenset):
        item_type = get_ts_type(args[0]) if args else "any"
        # A union inside an array needs parentheses: (A | B)[], not A | B[].
        return _array_of(item_type)

    if origin is tuple and len(args) == 2 and args[1] is Ellipsis:
        # `tuple[X, ...]` is a list of X of any length.
        item_type = get_ts_type(args[0])
        return _array_of(item_type)

    if origin is dict or origin is dict:
        key_type = get_ts_type(args[0]) if args else "string"
        val_type = get_ts_type(args[1]) if args else "any"
        return f"Record<{key_type}, {val_type}>"

    if isinstance(py_type, type) and issubclass(py_type, BaseModel):
        return py_type.__name__

    return "any"


def generate_enum(enum_cls: type[Enum], name: str) -> str:
    """Generate a TypeScript enum string from a Python Enum class.

    Parameters
    ----------
    enum_cls : `type[Enum]`
        The Python Enum class.
    name : `str`
        The name of the generated TypeScript enum.

    Returns
    -------
    enum_str : `str`
        The TypeScript enum block.
    """
    lines = []
    doc = enum_cls.__doc__ or ""
    if doc:
        lines.append("/**")
        for line in doc.strip().split("\n"):
            lines.append(f" * {line.strip()}")
        lines.append(" */")

    lines.append(f"export enum {name} {{")
    for member in enum_cls:
        if name == "FilterType":
            if member.name not in ("L", "R", "G", "B", "Ha", "OIII", "SII", "SPEC", "NONE"):
                continue
            val = member.name
            if member.name == "NONE":
                val = "None"
        else:
            val = member.value
        lines.append(f'  {member.name} = "{val}",')

    if lines[-1].endswith(","):
        lines[-1] = lines[-1][:-1]
    lines.append("}")
    return "\n".join(lines)


FIELD_TYPE_OVERRIDES: dict[str, dict[str, Any]] = {
    "TelescopePulse": {"alignment_targets": list[AlignmentTargetSession]},
    "RenderedImage": {
        "headers": list[FitsHeaderEntry],
        "stretch_parameters": StretchParameters | None,
    },
    "JobQueryResult": {
        "jobs": list[JobSummary] | None,
        "job": JobSummary | None,
        "log_lines": list[JobLogLine] | None,
        "runs": list[LineageRun] | None,
        "warnings": list[JobWarning] | None,
    },
}
"""Fields whose TypeScript type is richer than the backend model's annotation.

The backend may only use the libraries' public names, so its reply models hold
library records as plain dictionaries: `TelescopePulse` the grouped alignment
sessions, the viewer's picture (`ViewerImage`, sent as ``RenderedImage``) its
header cards and stretch, and `JobQueryResult` its jobs, log lines, runs and
warnings. The replies carry those records, and the UI wants their types.
"""


def generate_interface(model: type[BaseModel], name: str, doc: str | None = None) -> str:
    """Generate a TypeScript interface definition from a Pydantic model.

    Parameters
    ----------
    model : `type[BaseModel]`
        The Pydantic model to parse.
    name : `str`
        The name of the output interface.
    doc : `str`, optional
        The comment to write above the interface, when it is not the model's
        own docstring (the star's transfer models keep the library records'
        comments).

    Returns
    -------
    interface_str : `str`
        The complete TypeScript interface definition.
    """
    lines = []
    doc = (model.__doc__ or "") if doc is None else doc
    if doc:
        lines.append("/**")
        for line in doc.strip().split("\n"):
            lines.append(f" * {line.strip()}")
        lines.append(" */")

    lines.append(f"export interface {name} {{")

    hints = get_type_hints(model, include_extras=True)
    hints.update(FIELD_TYPE_OVERRIDES.get(name, {}))
    for field_name, field_info in model.model_fields.items():
        ts_name = field_info.alias or field_name
        optional = not field_info.is_required()
        ts_type = get_ts_type(hints[field_name])

        # Add JSDoc for field if description exists
        if field_info.description:
            lines.append(f"  /** {field_info.description} */")

        lines.append(f"  {ts_name}{'?' if optional else ''}: {ts_type};")

    # Computed fields are sent in every reply too. They are marked optional
    # so the app's own test data need not spell them out.
    for field_name, computed_info in model.model_computed_fields.items():
        ts_name = computed_info.alias or field_name
        if computed_info.description:
            lines.append(f"  /** {computed_info.description.strip().splitlines()[0]} */")
        lines.append(f"  {ts_name}?: {get_ts_type(computed_info.return_type)};")

    # Add flexible index for known models
    if name in ("TelescopeStatus", "TargetObject", "Spectrum"):
        lines.append("  /** Flexible index to accommodate additional data from the backend. */")
        lines.append("  [key: string]: any;")

    lines.append("}")
    return "\n".join(lines)


def referenced_types(py_type: Any) -> list[type]:
    """List the enums and models a type annotation names, at any depth.

    Parameters
    ----------
    py_type : `Any`
        A type annotation, such as ``list[ChecklistItem] | None``.

    Returns
    -------
    found : `list` [`type`]
        Every `Enum` and pydantic `BaseModel` class inside the annotation.
    """
    if isinstance(py_type, type) and (issubclass(py_type, Enum) or issubclass(py_type, BaseModel)):
        return [py_type]
    found: list[type] = []
    for argument in get_args(py_type):
        found.extend(referenced_types(argument))
    return found


def _record_types(older_model: type[BaseModel], transfer_model: type[BaseModel]) -> dict[str, Any]:
    """Name the library records a transfer model's dictionary fields hold.

    The star's transfer models (`backend.services.data.star_transfer`) hold
    nested records as plain dictionaries, because the backend may not import
    the library's result classes. The app's types for those fields stay the
    ones the older result classes give them.

    Parameters
    ----------
    older_model : `type` [`BaseModel`]
        The library's result class whose shape the transfer model keeps.
    transfer_model : `type` [`BaseModel`]
        The backend's transfer model.

    Returns
    -------
    types : `dict` [`str`, `Any`]
        For each field of the transfer model whose older annotation names a
        record or enum, the older annotation.
    """
    older_hints = get_type_hints(older_model, include_extras=True)
    return {
        name: older_hints[name]
        for name in transfer_model.model_fields
        if name in older_hints and referenced_types(older_hints[name])
    }


FIELD_TYPE_OVERRIDES["Spectrum"] = _record_types(StellarObject, StarTransfer)
FIELD_TYPE_OVERRIDES["PhotometryResult"] = _record_types(PhotometryResult, StarPhotometryTransfer)
FIELD_TYPE_OVERRIDES["SpectroscopyResult"] = _record_types(SpectroscopyResult, StarSpectroscopyTransfer)


def nested_types(model: type[BaseModel], overrides: dict[str, Any] | None = None) -> list[type]:
    """List the enums and models the fields of a model name.

    Parameters
    ----------
    model : `type` [`BaseModel`]
        A model written by hand under another name, so `generate_closure`
        cannot start from it.
    overrides : `dict` [`str`, `Any`], optional
        Field types to use in place of the model's own annotations (see
        `FIELD_TYPE_OVERRIDES`).

    Returns
    -------
    found : `list` [`type`]
        The enums and models its fields and computed fields use, at any depth
        of the annotation, without the model itself.
    """
    hints = get_type_hints(model, include_extras=True)
    hints.update(overrides or {})
    found: list[type] = []
    for field_name in model.model_fields:
        found.extend(referenced_types(hints[field_name]))
    for computed_info in model.model_computed_fields.values():
        found.extend(referenced_types(computed_info.return_type))
    return [item for item in found if item is not model]


def generate_closure(roots: list[type], already_named: set[str]) -> list[str]:
    """Write the roots and the models and enums they use.

    The night plan and the target report hold many nested models. Listing each
    by hand would go stale, so this follows the field types instead.

    Parameters
    ----------
    roots : `list` [`type`]
        The models the app reads directly.
    already_named : `set` [`str`]
        Names written elsewhere in the file. They are not written again, and
        their fields are not followed.

    Returns
    -------
    blocks : `list` [`str`]
        One TypeScript block per new enum or interface, roots first.
    """
    blocks: list[str] = []
    seen = set(already_named)
    pending = list(roots)
    while pending:
        current = pending.pop(0)
        if current.__name__ in seen:
            continue
        seen.add(current.__name__)
        if issubclass(current, Enum):
            blocks.append(generate_enum(current, current.__name__))
            continue
        blocks.append(generate_interface(current, current.__name__))
        hints = get_type_hints(current, include_extras=True)
        for field_name in current.model_fields:
            pending.extend(referenced_types(hints[field_name]))
        for computed_info in current.model_computed_fields.values():
            pending.extend(referenced_types(computed_info.return_type))
    return blocks


def generate_public_interface() -> str:
    """Generate the TypeScript lists of the backend's methods, events, routes.

    Returns
    -------
    text : `str`
        ``RPC_METHODS`` and its ``RpcMethod`` type, then ``UI_EVENTS`` and
        its ``UiEvent`` type, then ``BACKEND_ROUTES``, one path per route
        name.
    """
    lines = [
        "/**",
        " * Every RPC method the backend serves, from backend/public_interface.py.",
        " */",
        "export const RPC_METHODS = [",
    ]
    lines.extend(f'  "{method}",' for method in RPC_METHODS)
    lines.extend([
        "] as const;",
        "",
        "/** The name of one RPC method the backend serves. */",
        "export type RpcMethod = (typeof RPC_METHODS)[number];",
        "",
        "/**",
        " * Every event the backend pushes to the app over the events WebSocket,",
        " * from backend/public_interface.py.",
        " */",
        "export const UI_EVENTS = {",
    ])
    for event in UI_EVENTS:
        lines.append(f"  /** {event.meaning} */")
        lines.append(f'  "{event.name}": "{event.name}",')
    lines.extend([
        "} as const;",
        "",
        "/** The name of one event the backend pushes to the app. */",
        "export type UiEvent = (typeof UI_EVENTS)[keyof typeof UI_EVENTS];",
        "",
        "/**",
        " * The path of every other route the backend serves, by name, from",
        " * backend/public_interface.py.",
        " */",
        "export const BACKEND_ROUTES = {",
    ])
    for route in ROUTES:
        lines.append(f"  /** {route.purpose} */")
        lines.append(f'  {route.name}: "{route.path}",')
    lines.append("} as const;")
    return "\n".join(lines)


def render_types() -> str:
    """Render the TypeScript text for every backend model the UI uses.

    Returns
    -------
    content : `str`
        The full text of ``ui/common/types/backendTypes.ts``.
    """
    header = """/**
 * @fileoverview Auto-generated TypeScript interfaces from Pydantic models,
 * and the backend's public interface (its RPC methods and routes).
 */
"""

    USED_ASTROPY_SHAPES.clear()
    interfaces = [
        generate_enum(FilterType, "FilterType"),
        generate_enum(ImageType, "ImageType"),
        generate_enum(TargetObjectType, "TargetObjectType"),
        generate_enum(QualityProduct, "QualityProduct"),
        generate_interface(ErrorInfo, "ErrorInfo"),
        generate_interface(FrameMeasurements, "FrameMeasurements"),
        generate_interface(FrameRecord, "FrameRecord"),
        generate_interface(TelescopeStatus, "TelescopeStatus"),
        generate_interface(StackConfigurationRef, "StackConfigurationRef"),
        generate_interface(ListedStack, "ListedStack"),
        generate_interface(StackQualitySummaries, "StackQualitySummaries"),
        generate_interface(StackConfigurationResult, "StackConfigurationResult"),
        generate_interface(AsteroidDetectionResult, "AsteroidDetectionResult"),
        generate_interface(Target, "TargetObject"),
        generate_interface(FileItem, "FileItem"),
        generate_interface(ListedFile, "ListedFile"),
        generate_interface(TargetFileList, "TargetFileList"),
        generate_interface(CalibrationGroupMatch, "CalibrationGroupMatch"),
        generate_interface(GroupedFrameStat, "GroupedFrameStat"),
        generate_interface(PlotData, "PlotData"),
        generate_interface(StarTransfer, "Spectrum", StellarObject.__doc__),
        generate_interface(StellarSessionMatch, "StellarSessionMatch"),
        generate_interface(CatalogMatchQuality, "CatalogMatchQuality"),
        generate_interface(OverlayStar, "OverlayStar"),
        generate_interface(TargetStarCount, "TargetStarCount"),
        generate_interface(StarSpectroscopyTransfer, "SpectroscopyResult", SpectroscopyResult.__doc__),
        generate_interface(SpectralExtractionDiagnostics, "SpectralExtractionDiagnostics"),
        generate_interface(DifferentialRefractionRecord, "DifferentialRefractionRecord"),
        generate_interface(MeasuredLineSpread, "MeasuredLineSpread"),
        generate_interface(SpectralNoiseModelRecord, "SpectralNoiseModelRecord"),
        generate_interface(ReddeningRecord, "ReddeningRecord"),
        generate_interface(LineIndexClassification, "LineIndexClassification"),
        generate_interface(GaiaXpBandResidual, "GaiaXpBandResidual"),
        generate_interface(GaiaXpComparison, "GaiaXpComparison"),
        generate_interface(GaiaXpBandSummary, "GaiaXpBandSummary"),
        generate_interface(GaiaXpRunSummary, "GaiaXpRunSummary"),
        generate_interface(ExtinctionCorrectionRecord, "ExtinctionCorrectionRecord"),
        generate_interface(AbsorptionFeatureLimits, "AbsorptionFeatureLimits"),
        generate_interface(EmissionLineLimits, "EmissionLineLimits"),
        generate_interface(DetectionLabelLimits, "DetectionLabelLimits"),
        generate_interface(CatalogComparison, "CatalogComparison"),
        generate_interface(InputQualityAssessment, "InputQualityAssessment"),
        # The photometry class of this name.
        generate_interface(OutputQualityAssessment, "OutputQualityAssessment"),
        generate_interface(StageQualityMetric, "StageQualityMetric"),
        generate_interface(StageQualityCheckpoint, "StageQualityCheckpoint"),
        generate_interface(StageQualityRollup, "StageQualityRollup"),
        generate_interface(WavelengthZeroPointLine, "WavelengthZeroPointLine"),
        generate_interface(WavelengthZeroPointLineCheck, "WavelengthZeroPointLineCheck"),
        generate_interface(WavelengthZeroPointRecord, "WavelengthZeroPointRecord"),
        generate_interface(WavelengthScaleSummary, "WavelengthScaleSummary"),
        generate_interface(PeriodogramResult, "PeriodogramResult"),
        generate_interface(TransitCandidate, "TransitCandidate"),
        generate_interface(SessionPhotometrySummary, "SessionPhotometrySummary"),
        generate_interface(StarPhotometryTransfer, "PhotometryResult", PhotometryResult.__doc__),
        generate_interface(FrameCopyPulse, "FrameCopyPulse"),
        generate_interface(FrameStatus, "FrameStatus"),
        generate_interface(FrameStatusReport, "FrameStatusReport"),
        generate_interface(TelescopePulse, "TelescopePulse"),
        generate_interface(ProcessingJobPulse, "ProcessingJobPulse"),
        generate_interface(SystemPulse, "SystemPulse"),
        generate_interface(GuidingSample, "GuidingSample"),
        generate_interface(AlignmentAttempt, "AlignmentAttempt"),
        generate_interface(PolarAlignmentStatus, "PolarAlignmentStatus"),
        generate_interface(AlignmentSessionSummary, "AlignmentSessionSummary"),
        generate_interface(AlignmentTrackPoint, "AlignmentTrackPoint"),
        generate_interface(AlignmentTargetSession, "AlignmentTargetSession"),
        generate_interface(MountPointingModel, "MountPointingModel"),
        generate_interface(TrackingRiskMap, "TrackingRiskMap"),
        generate_interface(PerformanceEnvelope, "PerformanceEnvelope"),
        generate_interface(GuidingSpectrumPeak, "GuidingSpectrumPeak"),
        generate_interface(GuidingSpectrumAnalysis, "GuidingSpectrumAnalysis"),
        generate_interface(ProcessStatus, "ProcessStatus"),
        generate_interface(ProcessingJob, "ProcessingJob"),
        generate_interface(AnalysisResult, "AnalysisResult"),
        generate_interface(VariableCandidate, "VariableCandidate"),
        generate_interface(FitsHeaderEntry, "FitsHeaderEntry"),
        generate_interface(IndiStatus, "IndiStatus"),
        generate_interface(SystemHealth, "SystemHealth"),
        generate_interface(IntrospectionMethod, "IntrospectionMethod"),
        generate_interface(IntrospectionEndpoint, "IntrospectionEndpoint"),
        generate_interface(GuidingStats, "GuidingStats"),
        generate_interface(LiveGuidingStatus, "LiveGuidingStatus"),
        generate_interface(StretchParameters, "StretchParameters"),
        generate_interface(ViewerImage, "RenderedImage"),
        generate_interface(TargetPicture, "TargetPicture"),
        generate_interface(SequenceItem, "SequenceItem"),
        generate_interface(SequencePlan, "SequencePlan"),
        generate_interface(CalibrationEntry, "CalibrationEntry"),
        generate_interface(CalibrationStats, "CalibrationStats"),
        generate_interface(SkyCorner, "SkyCorner"),
        generate_interface(MosaicPanel, "MosaicPanel"),
        generate_interface(TimeSpan, "TimeSpan"),
        generate_interface(MeridianStatus, "MeridianStatus"),
        generate_interface(MeridianCrossing, "MeridianCrossing"),
        generate_interface(SeparationRange, "SeparationRange"),
        generate_interface(VisibilitySample, "VisibilitySample"),
        generate_interface(VisibilitySpan, "VisibilitySpan"),
        generate_interface(ObjectVisibility, "ObjectVisibility"),
        generate_interface(SkySource, "SkySource"),
        generate_enum(GateStatus, "GateStatus"),
        generate_interface(GateResult, "GateResult"),
        generate_interface(ExcludedFrame, "ExcludedFrame"),
        generate_interface(TargetSessionContribution, "TargetSessionContribution"),
        generate_interface(ExposureGroupSummary, "ExposureGroupSummary"),
        generate_interface(AppliedCameraProfile, "AppliedCameraProfile"),
        generate_interface(StackingPipelineQualityMetrics, "StackingPipelineQualityMetrics"),
        generate_interface(StackQualitySummary, "StackQualitySummary"),
        generate_interface(AstrometryPipelineQualityMetrics, "AstrometryPipelineQualityMetrics"),
        generate_interface(AstrometryQualitySummary, "AstrometryQualitySummary"),
        generate_interface(FrameEnsembleComposition, "FrameEnsembleComposition"),
        generate_interface(NoiseModelPoint, "NoiseModelPoint"),
        generate_interface(SessionTieRecord, "SessionTieRecord"),
        generate_interface(SessionScintillationRecord, "SessionScintillationRecord"),
        generate_interface(PhotometryPipelineQualityMetrics, "PhotometryPipelineQualityMetrics"),
        generate_interface(PhotometryQualitySummary, "PhotometryQualitySummary"),
        generate_interface(SpectroscopyPipelineQualityMetrics, "SpectroscopyPipelineQualityMetrics"),
        generate_interface(SpectroscopyQualitySummary, "SpectroscopyQualitySummary"),
        generate_interface(FrameDetection, "FrameDetection"),
        generate_interface(MovingObjectTrack, "MovingObjectTrack"),
        generate_enum(CascadeStage, "CascadeStage"),
        generate_interface(EphemerisMatch, "EphemerisMatch"),
        generate_interface(AsteroidDetectionCandidate, "AsteroidDetectionCandidate"),
        generate_interface(
            AsteroidDetectionPipelineQualityMetrics, "AsteroidDetectionPipelineQualityMetrics"
        ),
        generate_interface(AsteroidDetectionQualitySummary, "AsteroidDetectionQualitySummary"),
        generate_interface(WeatherSample, "WeatherSample"),
        generate_enum(SubjectLevel, "SubjectLevel"),
        generate_enum(MeasurementStatus, "MeasurementStatus"),
        generate_enum(MeasurementOrigin, "MeasurementOrigin"),
        generate_enum(LimitTier, "LimitTier"),
        generate_enum(Checkpoint, "Checkpoint"),
        generate_enum(Direction, "Direction"),
        generate_enum(UncertaintyKind, "UncertaintyKind"),
        generate_enum(MetricPurpose, "MetricPurpose"),
        generate_interface(QualitySubject, "QualitySubject"),
        generate_interface(QualityLimit, "QualityLimit"),
        generate_interface(CaptureSetting, "CaptureSetting"),
        generate_interface(StarResultReference, "StarResultReference"),
        generate_interface(MeasurementReference, "MeasurementReference"),
        generate_interface(QualityMeasurement, "QualityMeasurement"),
        generate_interface(QualityRowFile, "QualityRowFile"),
        generate_interface(QualityRowResolution, "QualityRowResolution"),
        generate_interface(MetricSpec, "MetricSpec"),
        generate_interface(MetricSummary, "MetricSummary"),
        generate_interface(SensorNoiseMeasurement, "SensorNoiseMeasurement"),
        generate_interface(ProfileFit, "ProfileFit"),
        generate_interface(RingHarmonic, "RingHarmonic"),
        generate_interface(RingNeighbor, "RingNeighbor"),
        generate_interface(PointSourceScore, "PointSourceScore"),
        generate_interface(StarDetection, "StarDetection"),
        generate_interface(FoundStars, "FoundStars"),
        generate_interface(StarProfileMeasurement, "StarProfileMeasurement"),
    ]

    # The night plan, its change record, the sequence summary and the target
    # dataset report, with every model and enum they hold (#95), and the
    # replies of the nights, live-status, safety-status and calibration-query
    # reads (#96).
    written = {block.split("export ", 1)[1].split(" ", 2)[1].split("{")[0] for block in interfaces}
    interfaces.extend(
        generate_closure(
            [
                ObservationSession,
                ObservationPackage,
                PackageChange,
                SuggestionLogEntry,
                Telescope,
                PlanChange,
                PlanChangeItem,
                ChecklistItem,
                Framing,
                ExposureRequest,
                SequenceSummary,
                TargetStatement,
                NeedsAttention,
                TargetDatasetReport,
                TonightRanking,
                DepthGoalStatus,
                DepthLevelOption,
                NightQuality,
                StarShapeReview,
                NightListEntry,
                TargetChange,
                LiveSessionStatus,
                SafetyStatus,
                CameraNoiseSetting,
                CalibrationQueryResult,
                CalibrationSetHealth,
                CalibrationMeasurementReport,
                JobQueryResult,
                JobSummary,
                JobLogLine,
                LineageRun,
                JobWarning,
                StackSummary,
                PreviewRemakeResult,
                StackPrediction,
                PredictedGroup,
                PredictedCalibration,
                PredictedFrame,
                SetAsideFrameRecord,
                BlinkPair,
                StackReviewStart,
                StackQualityReport,
                # `StarTransfer` is written above as `Spectrum`; the models
                # and enums its fields name (through the library records the
                # app's types keep) follow here.
                *nested_types(StarTransfer, FIELD_TYPE_OVERRIDES["Spectrum"]),
            ],
            written,
        )
    )
    interfaces.extend(render_astropy_shapes())
    interfaces.append(generate_public_interface())

    content = header + "\n" + "\n\n".join(interfaces) + "\n"

    # Strip trailing whitespace from every line. Blank JSDoc continuation lines
    # are emitted as " * ", which the trailing-whitespace pre-commit hook then
    # strips -- and this generator would re-add on the next run, so the two
    # hooks never converge and `pre-commit run` fails forever. Emitting the
    # already-stripped form makes the generated file a fixed point of both.
    return "\n".join(line.rstrip() for line in content.split("\n"))


def write_atomically(path: str, text: str) -> None:
    """Write a file so a reader never sees it half written.

    The text goes to a temporary file in the same folder, which then
    replaces the target in one step. A dev server that reloads while the
    generator runs sees either the old file or the new one, never an empty
    one.

    Parameters
    ----------
    path : `str`
        The file to write.
    text : `str`
        The new contents.
    """
    temporary_path = f"{path}.{os.getpid()}.tmp"
    try:
        with open(temporary_path, "w") as temporary_file:
            temporary_file.write(text)
        os.replace(temporary_path, path)
    finally:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)


def main() -> None:
    """Run the entry point for generating backend TypeScript interfaces."""
    write_atomically("ui/common/types/backendTypes.ts", render_types())
    print("Successfully generated ui/common/types/backendTypes.ts")


if __name__ == "__main__":
    main()
