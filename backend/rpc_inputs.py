"""Purpose: Describe the inputs of every RPC method, and check a request.

Description: The handler of a method is the one description of its inputs:
its parameters, with their types and defaults. Three things read it from
here. The router refuses a request that does not fit. The code generator
(``build/codegen/generate_types.py``) writes the types the desktop app sends.
A test compares the two.

A handler that only passes an input on to a library uses the library's name
and type for it, because the libraries decide what an input means.

The handlers are methods of the container's services. `SERVICE_CLASSES` names
the class of each service, so a handler can be read without starting the
backend.
"""

import functools
import inspect
import typing
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import TypeAdapter, ValidationError

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import InvalidArgumentError
from backend.services.analysis.analysis_orchestrator import AnalysisOrchestrator
from backend.services.data.image_service import ImageService
from backend.services.data.stellar_service import StellarService
from backend.services.data.target_service import TargetService
from backend.services.infrastructure.app_selection_service import AppSelectionService
from backend.services.infrastructure.documentation_service import DocumentationService
from backend.services.infrastructure.handoff_service import HandoffService
from backend.services.infrastructure.library_call_service import LibraryCallService
from backend.services.infrastructure.location_service import LocationService
from backend.services.infrastructure.maintenance_service import MaintenanceService
from backend.services.infrastructure.notification_service import NotificationService
from backend.services.infrastructure.phone_access import PhoneAccessService
from backend.services.infrastructure.settings_service import SettingsService
from backend.services.infrastructure.sync_service import SyncService
from backend.services.observatory.alignment_service import AlignmentService
from backend.services.observatory.cloud_forecast import CloudForecastService
from backend.services.observatory.computer_setup_service import ComputerSetupService
from backend.services.observatory.equipment_service import EquipmentService
from backend.services.observatory.filter_service import FilterService
from backend.services.observatory.guiding_service import GuidingService
from backend.services.observatory.imaging_service import ImagingService
from backend.services.observatory.indi_diagnostics_service import IndiDiagnosticsService
from backend.services.observatory.mosaic_service import MosaicService
from backend.services.observatory.observatory_source_service import ObservatorySourceService
from backend.services.observatory.performance_service import PerformanceService
from backend.services.observatory.plan_service import PlanService
from backend.services.observatory.skyline_map_service import SkylineMapService
from backend.services.observatory.target_imaging_executor import TargetImagingExecutor
from backend.services.observatory.telescope_service import TelescopeService
from backend.services.processing.calibration_service import CalibrationService
from backend.services.processing.image_processing_service import ImageProcessingService
from backend.services.processing.ingestion_service import IngestionService
from backend.services.processing.job_history_service import JobHistoryService
from backend.services.processing.quality_measurement_service import QualityMeasurementService
from backend.services.processing.stack_review_service import StackReviewService
from backend.services.processing.stacking_gain_service import StackingGainService

__all__ = ["SERVICE_CLASSES", "RpcInput", "check_inputs", "describe_inputs", "handler_function"]

#: The class of each container service that serves an RPC method.
SERVICE_CLASSES: dict[str, type] = {
    "alignment_service": AlignmentService,
    "analysis_orchestrator": AnalysisOrchestrator,
    "app_selection_service": AppSelectionService,
    "calibration_service": CalibrationService,
    "cloud_forecast_service": CloudForecastService,
    "computer_setup_service": ComputerSetupService,
    "config_service": AppConfiguration,
    "documentation_service": DocumentationService,
    "equipment_service": EquipmentService,
    "filter_service": FilterService,
    "guiding_service": GuidingService,
    "handoff_service": HandoffService,
    "image_processing_service": ImageProcessingService,
    "image_service": ImageService,
    "imaging_service": ImagingService,
    "indi_diagnostics_service": IndiDiagnosticsService,
    "ingestion_service": IngestionService,
    "job_history_service": JobHistoryService,
    "library_call_service": LibraryCallService,
    "location_service": LocationService,
    "maintenance_service": MaintenanceService,
    "mosaic_service": MosaicService,
    "notification_service": NotificationService,
    "observatory_source_service": ObservatorySourceService,
    "performance_service": PerformanceService,
    "phone_access_service": PhoneAccessService,
    "plan_service": PlanService,
    "quality_measurement_service": QualityMeasurementService,
    "settings_service": SettingsService,
    "skyline_map_service": SkylineMapService,
    "stack_review_service": StackReviewService,
    "stacking_gain_service": StackingGainService,
    "stellar_service": StellarService,
    "sync_service": SyncService,
    "target_imaging_executor": TargetImagingExecutor,
    "target_service": TargetService,
    "telescope_service": TelescopeService,
}


@dataclass(frozen=True)
class RpcInput:
    """One input of an RPC method.

    Attributes
    ----------
    name : `str`
        Its name in the request.
    type : `~typing.Any`
        Its Python type.
    required : `bool`
        Whether a request must hold it.
    """

    name: str
    type: Any
    required: bool

    @functools.cached_property
    def adapter(self) -> TypeAdapter:
        """What checks a value against the type."""
        return TypeAdapter(self.type)


@dataclass(frozen=True)
class RpcInputs:
    """The inputs of an RPC method.

    Attributes
    ----------
    named : `dict` [`str`, `RpcInput`]
        The inputs by name.
    takes_others : `bool`
        Whether the method also takes inputs of any other name.
    """

    named: dict[str, RpcInput]
    takes_others: bool


def handler_function(handler: Callable[..., Any] | tuple[str, str]) -> Callable[..., Any]:
    """Find the function behind an entry of the handler table.

    Parameters
    ----------
    handler : callable or `tuple` [`str`, `str`]
        A function, or the names of a service and its method.

    Returns
    -------
    function : callable
        The function. For a service, it is not bound to one.
    """
    if not isinstance(handler, tuple):
        return handler
    service, method = handler
    return getattr(SERVICE_CLASSES[service], method)


@functools.cache
def describe_inputs(function: Callable[..., Any]) -> RpcInputs:
    """Read the inputs of a handler from its signature.

    Parameters
    ----------
    function : callable
        The handler, from `handler_function`.

    Returns
    -------
    inputs : `RpcInputs`
        Its inputs. A parameter that takes a function is left out: only code
        in the backend can give it.
    """
    hints = typing.get_type_hints(function, include_extras=True)
    named = {}
    takes_others = False
    for name, parameter in inspect.signature(function).parameters.items():
        if parameter.kind is inspect.Parameter.VAR_KEYWORD:
            takes_others = True
        elif name != "self" and parameter.kind is not inspect.Parameter.VAR_POSITIONAL:
            hint = hints.get(name, Any)
            if not _takes_a_function(hint):
                named[name] = RpcInput(name, hint, parameter.default is inspect.Parameter.empty)
    return RpcInputs(named, takes_others)


def _takes_a_function(hint: Any) -> bool:
    """Say whether a type is a function, or allows one.

    Returns
    -------
    takes_a_function : `bool`
        `True` if so.
    """
    return typing.get_origin(hint) is Callable or any(
        typing.get_origin(member) is Callable for member in typing.get_args(hint)
    )


def check_inputs(method: str, function: Callable[..., Any], params: dict[str, Any]) -> dict[str, Any]:
    """Check a request's parameters against the inputs of its method.

    Parameters
    ----------
    method : `str`
        The RPC method, for the messages.
    function : callable
        Its handler, from `handler_function`.
    params : `dict` [`str`, `~typing.Any`]
        The parameters as sent.

    Returns
    -------
    values : `dict` [`str`, `~typing.Any`]
        The parameters, each as its declared type.

    Raises
    ------
    InvalidArgumentError
        If a parameter is unknown, missing or of a wrong type. The message
        names it.
    """
    inputs = describe_inputs(function)
    unknown = [name for name in params if name not in inputs.named]
    if unknown and not inputs.takes_others:
        known = ", ".join(repr(name) for name in inputs.named) or "none"
        raise InvalidArgumentError(
            f"'{method}' has no parameter {unknown[0]!r}. Its parameters: {known}.",
            details={"parameter": unknown[0], "method": method},
        )
    values = {name: params[name] for name in unknown}
    for name, declared in inputs.named.items():
        if name in params:
            try:
                values[name] = declared.adapter.validate_python(params[name])
            except ValidationError as error:
                first = error.errors()[0]
                # Where in the value, such as "0.exposure_s" in a list.
                place = ".".join(str(part) for part in first["loc"])
                reason = f"{place}: {first['msg']}" if place else first["msg"]
                raise InvalidArgumentError(
                    f"The parameter {name!r} of '{method}' does not fit: {reason}.",
                    details={"parameter": name, "method": method},
                ) from error
        elif declared.required:
            raise InvalidArgumentError(
                f"Required parameter '{name}' is missing for method '{method}'",
                details={"parameter": name, "method": method},
            )
    return values
