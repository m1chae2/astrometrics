"""Auto-generate TypeScript interfaces and enums from backend Pydantic models.

Enforces synchronization between backend data models and frontend
TypeScript contracts. It also writes the backend's public interface from
`backend.public_interface`: the list of RPC method names (`RPC_METHODS`,
`RpcMethod`), what each method takes (`RpcInputs`) and the paths of the other
routes (`BACKEND_ROUTES`), so the UI can only name methods and routes the
backend serves, and send them what they take.
"""

import ast
import functools
import importlib
import inspect
import itertools
import json
import os
import re
import sys
import textwrap
from datetime import date, datetime
from enum import Enum
from typing import (
    Annotated,
    Any,
    Literal,
    NotRequired,
    TypeAliasType,
    Union,
    get_args,
    get_origin,
    get_type_hints,
    is_typeddict,
)

from pydantic import BaseModel

# Ensure we can import from backend
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from astrometricslib import Astrometrics, FilterType, Telescope
from astrometricslib.exceptions import ErrorInfo
from astrometricslib.foundation.jobs.models import ProcessingJob, ProcessStatus
from astrometricslib.models.applied_camera_profile import AppliedCameraProfile
from astrometricslib.models.astropy_fields import ASTROPY_JSON_SHAPES, json_shape_name
from astrometricslib.models.calibration_inventory import CalibrationSet
from astrometricslib.models.catalog_queries import OverlayStar
from astrometricslib.models.job_queries import JobLogLine, JobMeasurement, JobSummary
from astrometricslib.models.measured_line_spread import MeasuredLineSpread
from astrometricslib.models.moving_object import (
    AsteroidDetectionCandidate,
    CascadeStage,
    EphemerisMatch,
    FrameDetection,
    MovingObjectTrack,
)
from astrometricslib.models.processing_results import (
    FrameCheck,
    PredictedCalibration,
    PredictedFrame,
    PredictedGroup,
    StackForecast,
)
from astrometricslib.models.quality.astrometry_quality import CatalogMatchQuality
from astrometricslib.models.quality.blink_pair import BlinkPair
from astrometricslib.models.quality.capture_setting import CaptureSetting
from astrometricslib.models.quality.detections import PointSourceScore, StarDetection
from astrometricslib.models.quality.frame_status import FrameStatus, FrameStatusReport
from astrometricslib.models.quality.gate_result import GateResult, GateStatus
from astrometricslib.models.quality.image_measurements import FoundStars
from astrometricslib.models.quality.limit import LimitTier, QualityLimit
from astrometricslib.models.quality.measurement import (
    MeasurementOrigin,
    MeasurementStatus,
    QualityMeasurement,
    QualitySubject,
    SubjectLevel,
)
from astrometricslib.models.quality.photometry_quality import OutputQualityAssessment
from astrometricslib.models.quality.quality_reports import StackQualityReport, StackSummary
from astrometricslib.models.quality.spectroscopy_quality import (
    AbsorptionFeatureLimits,
    CatalogComparison,
    DetectionLabelLimits,
    EmissionLineLimits,
)
from astrometricslib.models.quality.star_profile import (
    ProfileFit,
    RingHarmonic,
    RingNeighbor,
    StarProfileMeasurement,
)
from astrometricslib.models.sensor_noise_measurement import SensorNoiseMeasurement
from astrometricslib.models.spectrum_records import (
    DifferentialRefractionRecord,
    ExtinctionCorrectionRecord,
    SpectralExtractionDiagnostics,
)
from astrometricslib.models.stellar_source import (
    AnalysisResult,
    CalibrationGroupMatch,
    FileItem,
    GroupedFrameStat,
    PlotData,
    StackConfigurationRef,
    VariableCandidate,
)
from astrometricslib.models.target import (
    FitsHeaderEntry,
    StretchParameters,
    TargetObjectType,
)
from astrometricslib.models.wavelength_scale import (
    WavelengthZeroPointLine,
    WavelengthZeroPointRecord,
)
from backend.public_interface import DISPLAYS, ROUTES, RPC_METHODS, UI_EVENTS
from backend.routers.rpc_router import HANDLERS
from backend.rpc_answers import FromLibrary
from backend.rpc_inputs import describe_inputs, handler_function
from backend.services.data.delete_answer import DeleteAnswer, DeleteCount, DeleteFailure
from backend.services.data.image_quality import ImageQuality
from backend.services.data.image_service import TargetPicture, ViewerImage
from backend.services.data.offline_catalog_status import OfflineCatalogEntry, OfflineCatalogReport
from backend.services.data.star_transfer import StarTransfer
from backend.services.data.target_service import ListedFile, ListedStack, TargetFileList, TargetLookup
from backend.services.data.target_transfer import SetAsideFrameTransfer, TargetTransfer
from backend.services.infrastructure.system_status_service import (
    FrameCopyPulse,
    IndiStatus,
    ProcessingJobPulse,
    SystemAlert,
    SystemHealth,
    TelescopePulse,
)
from backend.services.observatory.cloud_forecast import CloudForecast
from backend.services.observatory.guiding_judgment import GuidingVerdict
from backend.services.observatory.plan_views import Observation, ObservationSchedule
from backend.services.observatory.session_rules import SessionActions, SessionExposure, SessionState
from backend.services.processing.calibration_service import CalibrationQueryResult
from backend.services.processing.job_history_service import JobQueryResult
from backend.services.processing.stack_review_service import PreviewRemakeResult, StackReviewStart
from wayfindinglib import Wayfinder
from wayfindinglib.drivers.indi_interface import TelescopeStatus
from wayfindinglib.models.control_status import SafetyStatus
from wayfindinglib.models.equipment_and_site.camera_noise import CameraNoiseSetting
from wayfindinglib.models.equipment_and_site.equipment_limits import EquipmentLimits
from wayfindinglib.models.equipment_and_site.performance_envelope import TrackingRiskMap
from wayfindinglib.models.planning.framing import MosaicPanel, SkyCorner
from wayfindinglib.models.planning.observation import ExposureRequest
from wayfindinglib.models.planning.sky_source import SkySource
from wayfindinglib.models.planning.visibility import (
    MeridianCrossing,
    MeridianStatus,
    ObjectVisibility,
    SeparationRange,
    TimeSpan,
    VisibilitySample,
    VisibilitySpan,
)
from wayfindinglib.models.session.equipment_performance import NightPerformance
from wayfindinglib.models.session.telemetry import (
    Alignment,
    AlignmentAttempt,
    AlignmentTrackPoint,
    GuidingSample,
    GuidingSpectrumAnalysis,
    GuidingSpectrumPeak,
    GuidingStats,
    LiveGuidingStatus,
    PointingModel,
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
    # A name given to a type, as in ``type ChipTone = Literal[...]``
    if isinstance(py_type, TypeAliasType):
        return get_ts_type(py_type.__value__)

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

    if is_typeddict(py_type):
        return py_type.__name__

    if origin is Annotated and isinstance(args[1], FromLibrary):
        answer = get_ts_type(library_type(args[1]))
        return f"({answer} & {args[1].also})" if args[1].also else answer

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

    if origin is Literal:
        return " | ".join("null" if value is None else json.dumps(value) for value in args)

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

    if origin is tuple:
        return "[" + ", ".join(get_ts_type(item) for item in args) + "]"

    if isinstance(py_type, type) and issubclass(py_type, BaseModel):
        return APP_NAMES.get(py_type.__name__, py_type.__name__)

    return "any"


#: The names the app has for a few models, by the model's name.
APP_NAMES = {"StarTransfer": "Spectrum", "TargetTransfer": "TargetObject", "ViewerImage": "RenderedImage"}


def _part_class(owner: type, name: str) -> type:
    """Find the class of a part of a library object.

    The parts are set where the object is built, as in
    ``self.planner = Planner(...)``. Reading that text builds nothing, so no
    library folder is touched.

    Parameters
    ----------
    owner : `type`
        The class of the object.
    name : `str`
        The part's name.

    Returns
    -------
    part : `type`
        The part's class.

    Raises
    ------
    LookupError
        If the class sets no such part.
    """
    module = sys.modules[owner.__module__]
    tree = ast.parse(textwrap.dedent(inspect.getsource(owner)))
    imported = {
        alias.asname or alias.name: line.module
        for line in ast.walk(tree)
        if isinstance(line, ast.ImportFrom)
        for alias in line.names
    }
    for line in ast.walk(tree):
        if not isinstance(line, ast.Assign | ast.AnnAssign) or not isinstance(line.value, ast.Call):
            continue
        targets = line.targets if isinstance(line, ast.Assign) else [line.target]
        if any(isinstance(target, ast.Attribute) and target.attr == name for target in targets):
            made = line.value.func.id
            home = importlib.import_module(imported[made]) if made in imported else module
            return getattr(home, made)
    raise LookupError(f"{owner.__name__} sets no part named {name!r}")


@functools.cache
def library_type(answer: FromLibrary) -> Any:
    """Find the type of what a library method returns, or of a part of it.

    Parameters
    ----------
    answer : `FromLibrary`
        The method and the part.

    Returns
    -------
    answer_type : `Any`
        The type the library declares.
    """
    library, *parts, method = answer.path.split(".")
    owner = {"astrometrics": Astrometrics, "wayfinder": Wayfinder}[library]
    for part in parts:
        owner = _part_class(owner, part)
    kind = get_type_hints(getattr(owner, method), include_extras=True)["return"]
    for step in filter(None, answer.part.split(".")):
        kind = next((item for item in get_args(kind) if item is not type(None)), kind)
        if step != "*":
            kind = get_type_hints(kind, include_extras=True)[step]
        elif get_origin(kind) in (list, tuple):
            kind = get_args(kind)[0]
    # Whether the answer may be missing stands in the handler's own type.
    return (
        next((item for item in get_args(kind) if item is not type(None)), kind)
        if _allows_none(kind)
        else kind
    )


def _allows_none(kind: Any) -> bool:
    """Say whether a type allows `None`.

    Returns
    -------
    allows_none : `bool`
        `True` if so.
    """
    return type(None) in get_args(kind)


def generate_typed_dict(kind: Any) -> str:
    """Generate the TypeScript interface of a `TypedDict` answer.

    Parameters
    ----------
    kind : `type`
        The class.

    Returns
    -------
    interface : `str`
        The interface. The text below a field in the class is its comment.
    """
    lines = ["/**", *(f" * {line}" for line in inspect.getdoc(kind).split("\n")), " */"]
    lines.append(f"export interface {kind.__name__} {{")
    comments: dict[str, str] = {}
    for base in reversed(getattr(kind, "__orig_bases__", ())):
        if is_typeddict(base):
            comments.update(_field_comments(base))
    comments.update(_field_comments(kind))
    for name, hint in get_type_hints(kind, include_extras=True).items():
        optional = "?" if get_origin(hint) is NotRequired else ""
        hint = get_args(hint)[0] if optional else hint
        if name in comments:
            lines.append(f"  /** {comments[name]} */")
        lines.append(f"  {name}{optional}: {get_ts_type(hint)};")
    lines.append("}")
    return "\n".join(lines)


def _field_comments(kind: Any) -> dict[str, str]:
    """Read the text below each field of a class.

    Returns
    -------
    comments : `dict` [`str`, `str`]
        The texts by the field's name, each on one line.
    """
    body = ast.parse(inspect.getsource(kind)).body[0].body
    return {
        field.target.id: " ".join(text.value.value.split())
        for field, text in itertools.pairwise(body)
        if isinstance(field, ast.AnnAssign)
        and isinstance(text, ast.Expr)
        and isinstance(text.value, ast.Constant)
    }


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
    "RenderedImage": {
        "headers": list[FitsHeaderEntry],
        "stretch_parameters": StretchParameters | None,
    },
    "JobQueryResult": {
        "jobs": list[JobSummary] | None,
        "job": JobSummary | None,
        "log_lines": list[JobLogLine] | None,
        "warnings": list[JobMeasurement] | None,
    },
}
"""Fields whose TypeScript type is richer than the backend model's annotation.

The backend may only use the libraries' public names, so its reply models hold
library records as plain dictionaries: `TelescopePulse` the grouped alignment
sessions, the viewer's picture (`ViewerImage`, sent as ``RenderedImage``) its
header cards and stretch, and `JobQueryResult` its jobs, log lines and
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
        if field_info.exclude is True:
            continue  # never sent, such as the frames of an observation
        ts_name = field_name
        optional = not field_info.is_required()
        ts_type = get_ts_type(hints[field_name])

        # Add JSDoc for field if description exists
        if field_info.description:
            lines.append(f"  /** {field_info.description} */")

        lines.append(f"  {ts_name}{'?' if optional else ''}: {ts_type};")

    # Computed fields are sent in every reply too. They are marked optional
    # so the app's own test data need not spell them out.
    for field_name, computed_info in model.model_computed_fields.items():
        ts_name = field_name
        if computed_info.description:
            lines.append(f"  /** {computed_info.description.strip().splitlines()[0]} */")
        lines.append(f"  {ts_name}?: {get_ts_type(computed_info.return_type)};")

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
    if is_typeddict(py_type):
        return [py_type]
    if get_origin(py_type) is Annotated and isinstance(get_args(py_type)[1], FromLibrary):
        return referenced_types(library_type(get_args(py_type)[1]))
    if isinstance(py_type, type) and (issubclass(py_type, Enum) or issubclass(py_type, BaseModel)):
        return [py_type]
    found: list[type] = []
    for argument in get_args(py_type):
        found.extend(referenced_types(argument))
    return found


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
    for field_name, field_info in model.model_fields.items():
        if field_info.exclude is not True:
            found.extend(referenced_types(hints[field_name]))
    for computed_info in model.model_computed_fields.values():
        found.extend(referenced_types(computed_info.return_type))
    return [item for item in found if item is not model]


def generate_closure(roots: list[type], already_named: set[str]) -> list[str]:
    """Write the roots and the models and enums they use.

    A night's package holds many nested models. Listing each by hand would go
    stale, so this follows the field types instead.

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
    seen = {*already_named, *APP_NAMES}
    pending = list(roots)
    while pending:
        current = pending.pop(0)
        if current.__name__ in seen:
            continue
        seen.add(current.__name__)
        if is_typeddict(current):
            blocks.append(generate_typed_dict(current))
            pending.extend(
                kind
                for hint in get_type_hints(current, include_extras=True).values()
                for kind in referenced_types(hint)
            )
            continue
        if issubclass(current, Enum):
            blocks.append(generate_enum(current, current.__name__))
            continue
        blocks.append(generate_interface(current, current.__name__))
        hints = get_type_hints(current, include_extras=True)
        for field_name, field_info in current.model_fields.items():
            if field_info.exclude is not True:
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
        its ``UiEvent`` type, then ``DISPLAYS`` and its ``DisplayName``
        type, then ``BACKEND_ROUTES``, one path per route name.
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
        "/** The app's displays in screen order, from backend/public_interface.py. */",
        "export const DISPLAYS = [",
    ])
    lines.extend(f'  "{name}",' for name in DISPLAYS)
    lines.extend([
        "] as const;",
        "",
        "/** The name of one display. */",
        "export type DisplayName = (typeof DISPLAYS)[number];",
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


def input_types() -> list[Any]:
    """List the type of every input of every RPC method.

    Returns
    -------
    types : `list`
        The Python types.
    """
    return [
        declared.type
        for handler in HANDLERS.values()
        for declared in describe_inputs(handler_function(handler)).named.values()
    ]


def answer_type(method: str) -> Any:
    """Read what an RPC method answers, from its handler.

    Parameters
    ----------
    method : `str`
        The RPC method.

    Returns
    -------
    answer : `Any`
        The handler's return type.
    """
    return get_type_hints(handler_function(HANDLERS[method]), include_extras=True)["return"]


def generate_rpc_answers() -> str:
    """Generate the TypeScript types of what each RPC method answers.

    Returns
    -------
    text : `str`
        The ``RpcAnswers`` interface, with one entry for each method.
    """
    lines = [
        "/** What each RPC method answers, read from its handler in the backend. */",
        "export interface RpcAnswers {",
        *(f'  "{method}": {get_ts_type(answer_type(method))};' for method in RPC_METHODS),
        "}",
    ]
    return "\n".join(lines)


def generate_rpc_inputs() -> str:
    """Generate the TypeScript types of what each RPC method takes.

    Returns
    -------
    text : `str`
        The ``RpcInputs`` interface, with one entry for each method. Its
        comments are the first lines of the handlers' docstrings.
    """
    lines = [
        "/** What each RPC method takes, read from its handler in the backend. */",
        "export interface RpcInputs {",
    ]
    for method in RPC_METHODS:
        function = handler_function(HANDLERS[method])
        inputs = describe_inputs(function)
        fields = []
        for name, declared in inputs.named.items():
            optional = "" if declared.required else "?"
            fields.append(f"{name}{optional}: {get_ts_type(declared.type)}")
        if inputs.takes_others:
            fields.append("[key: string]: any")
        summary = (inspect.getdoc(function) or "").split("\n\n")[0].replace("\n", " ")
        if summary:
            lines.append(f"  /** {summary} */")
        payload = "{ " + "; ".join(fields) + " }" if fields else "Record<string, never>"
        lines.append(f'  "{method}": {payload};')
    lines.append("}")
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
    # A new model that the user interface reads must be added to this list.
    # Without it the types are not written and `npm run type-check` fails.
    interfaces = [
        generate_enum(FilterType, "FilterType"),
        generate_enum(TargetObjectType, "TargetObjectType"),
        generate_interface(ErrorInfo, "ErrorInfo"),
        generate_interface(TelescopeStatus, "TelescopeStatus"),
        generate_interface(StackConfigurationRef, "StackConfigurationRef"),
        generate_interface(ListedStack, "ListedStack"),
        generate_interface(TargetTransfer, "TargetObject"),
        generate_interface(FileItem, "FileItem"),
        generate_interface(ListedFile, "ListedFile"),
        generate_interface(TargetFileList, "TargetFileList"),
        generate_interface(CalibrationGroupMatch, "CalibrationGroupMatch"),
        generate_interface(GroupedFrameStat, "GroupedFrameStat"),
        generate_interface(PlotData, "PlotData"),
        generate_interface(StarTransfer, "Spectrum"),
        generate_interface(CatalogMatchQuality, "CatalogMatchQuality"),
        generate_interface(OverlayStar, "OverlayStar"),
        generate_interface(DeleteCount, "DeleteCount"),
        generate_interface(DeleteFailure, "DeleteFailure"),
        generate_interface(DeleteAnswer, "DeleteAnswer"),
        generate_interface(SpectralExtractionDiagnostics, "SpectralExtractionDiagnostics"),
        generate_interface(DifferentialRefractionRecord, "DifferentialRefractionRecord"),
        generate_interface(MeasuredLineSpread, "MeasuredLineSpread"),
        generate_interface(ExtinctionCorrectionRecord, "ExtinctionCorrectionRecord"),
        generate_interface(AbsorptionFeatureLimits, "AbsorptionFeatureLimits"),
        generate_interface(EmissionLineLimits, "EmissionLineLimits"),
        generate_interface(DetectionLabelLimits, "DetectionLabelLimits"),
        generate_interface(CatalogComparison, "CatalogComparison"),
        # The photometry class of this name.
        generate_interface(OutputQualityAssessment, "OutputQualityAssessment"),
        generate_interface(WavelengthZeroPointLine, "WavelengthZeroPointLine"),
        generate_interface(WavelengthZeroPointRecord, "WavelengthZeroPointRecord"),
        generate_interface(FrameCopyPulse, "FrameCopyPulse"),
        generate_interface(FrameStatus, "FrameStatus"),
        generate_interface(FrameStatusReport, "FrameStatusReport"),
        generate_interface(TelescopePulse, "TelescopePulse"),
        generate_interface(GuidingVerdict, "GuidingVerdict"),
        generate_interface(ProcessingJobPulse, "ProcessingJobPulse"),
        generate_interface(SystemAlert, "SystemAlert"),
        generate_interface(SessionExposure, "SessionExposure"),
        generate_interface(SessionActions, "SessionActions"),
        generate_interface(SessionState, "SessionState"),
        generate_interface(GuidingSample, "GuidingSample"),
        generate_interface(AlignmentAttempt, "AlignmentAttempt"),
        generate_interface(PolarAlignmentStatus, "PolarAlignmentStatus"),
        generate_interface(AlignmentTrackPoint, "AlignmentTrackPoint"),
        generate_interface(Alignment, "Alignment"),
        generate_interface(PointingModel, "PointingModel"),
        generate_interface(TrackingRiskMap, "TrackingRiskMap"),
        generate_interface(EquipmentLimits, "EquipmentLimits"),
        generate_interface(GuidingSpectrumPeak, "GuidingSpectrumPeak"),
        generate_interface(GuidingSpectrumAnalysis, "GuidingSpectrumAnalysis"),
        generate_interface(ProcessStatus, "ProcessStatus"),
        generate_interface(ProcessingJob, "ProcessingJob"),
        generate_interface(AnalysisResult, "AnalysisResult"),
        generate_interface(VariableCandidate, "VariableCandidate"),
        generate_interface(FitsHeaderEntry, "FitsHeaderEntry"),
        generate_interface(OfflineCatalogEntry, "OfflineCatalogEntry"),
        generate_interface(OfflineCatalogReport, "OfflineCatalogReport"),
        generate_interface(IndiStatus, "IndiStatus"),
        generate_interface(SystemHealth, "SystemHealth"),
        generate_interface(GuidingStats, "GuidingStats"),
        generate_interface(LiveGuidingStatus, "LiveGuidingStatus"),
        generate_interface(StretchParameters, "StretchParameters"),
        generate_interface(ViewerImage, "RenderedImage"),
        generate_interface(TargetPicture, "TargetPicture"),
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
        generate_interface(AppliedCameraProfile, "AppliedCameraProfile"),
        generate_interface(FrameDetection, "FrameDetection"),
        generate_interface(MovingObjectTrack, "MovingObjectTrack"),
        generate_enum(CascadeStage, "CascadeStage"),
        generate_interface(EphemerisMatch, "EphemerisMatch"),
        generate_interface(AsteroidDetectionCandidate, "AsteroidDetectionCandidate"),
        generate_enum(SubjectLevel, "SubjectLevel"),
        generate_enum(MeasurementStatus, "MeasurementStatus"),
        generate_enum(MeasurementOrigin, "MeasurementOrigin"),
        generate_enum(LimitTier, "LimitTier"),
        generate_interface(QualitySubject, "QualitySubject"),
        generate_interface(QualityLimit, "QualityLimit"),
        generate_interface(CaptureSetting, "CaptureSetting"),
        generate_interface(QualityMeasurement, "QualityMeasurement"),
        generate_interface(SensorNoiseMeasurement, "SensorNoiseMeasurement"),
        generate_interface(ProfileFit, "ProfileFit"),
        generate_interface(RingHarmonic, "RingHarmonic"),
        generate_interface(RingNeighbor, "RingNeighbor"),
        generate_interface(PointSourceScore, "PointSourceScore"),
        generate_interface(StarDetection, "StarDetection"),
        generate_interface(FoundStars, "FoundStars"),
        generate_interface(StarProfileMeasurement, "StarProfileMeasurement"),
    ]

    # The night's package and the observations, with every model and enum they
    # hold (#95), and the replies of the night, safety-status and
    # calibration-query reads (#96).
    written = {block.split("export ", 1)[1].split(" ", 2)[1].split("{")[0] for block in interfaces}
    interfaces.extend(
        generate_closure(
            [
                ObservationSchedule,
                CloudForecast,
                ImageQuality,
                TargetLookup,
                Observation,
                Telescope,
                ExposureRequest,
                NightPerformance,
                SafetyStatus,
                CameraNoiseSetting,
                CalibrationQueryResult,
                CalibrationSet,
                JobQueryResult,
                JobSummary,
                JobLogLine,
                JobMeasurement,
                StackSummary,
                PreviewRemakeResult,
                FrameCheck,
                StackForecast,
                PredictedGroup,
                PredictedCalibration,
                PredictedFrame,
                SetAsideFrameTransfer,
                BlinkPair,
                StackReviewStart,
                StackQualityReport,
                # `StarTransfer` is written above as `Spectrum`; the transfer
                # models and enums its fields name follow here.
                *nested_types(StarTransfer),
                *nested_types(TargetTransfer),
                *(kind for hint in input_types() for kind in referenced_types(hint)),
                *(kind for method in RPC_METHODS for kind in referenced_types(answer_type(method))),
            ],
            written,
        )
    )
    interfaces.extend(render_astropy_shapes())
    interfaces.append(generate_public_interface())
    interfaces.append(generate_rpc_inputs())
    interfaces.append(generate_rpc_answers())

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
