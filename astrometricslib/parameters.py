"""Purpose: The tuned parameters and how their values are found.

Description: A tuned parameter is a number a pipeline uses that was chosen
rather than measured on the data in hand: a limit, a window, a factor or a
default. Each is declared once as a `TunedParameter`, which says what the
software does with it (its role), where its value comes from (its source),
which equipment it depends on and how well its value is backed by evidence.
`collect_parameters` gathers a library's declarations into a
`ParameterRegistry`, and `resolve_parameter` finds the value to use, from the
equipment, a tuning run, the configuration or the default. A run sets a
`ParameterContext` (`frames_parameter_context`) naming the setup whose
equipment and tuned values it reads. The two spectrum
match limits are public so that wayfindinglib judges spectra with the same
limits the pipeline uses, and the stretched-star warning level so that its
trailed-stars rule warns where the frame status flags, and the dark
temperature tolerance so that a reader of calibration counts quotes the
tolerance the library matched darks with. A `Tuner`
derives one family of tuned values. `tune` is the one entry point: it runs
the tuners of every registered library on one setup and stores the values
with their provenance in the config. `wayfindinglib` adds its tuners with
`register_tuner_package` when it is imported. A script and
`wayfindinglib` import these names from here. Each is imported from the module
where its code lives today.
"""

from astrometricslib._internal.drivers.calibration_library import DEFAULT_DARK_TEMPERATURE_TOLERANCE_C
from astrometricslib.foundation.parameter_context import (
    ParameterContext,
    SetupEquipmentValues,
    equipment_values_to_write,
    frames_parameter_context,
    run_basis_value,
)
from astrometricslib.foundation.parameters import (
    ConfigurationValues,
    EquipmentValues,
    ParameterRegistry,
    ResolvedValue,
    TunedValues,
    collect_parameters,
)
from astrometricslib.foundation.parameters import resolve as resolve_parameter
from astrometricslib.foundation.run_bases import (
    MOUNT_PERIODIC_ERROR_PERIOD_SECONDS,
    TYPICAL_GUIDE_CYCLE_SECONDS,
    factor_for,
)
from astrometricslib.foundation.tuning import (
    ChangeNotice,
    ConfigTunedValues,
    TunedRecord,
    Tuner,
    TuningInputs,
    TuningReport,
    TuningResult,
    TuningSkippedError,
    register_tuner_package,
    tune,
)
from astrometricslib.models.stellar_source import AMBIGUOUS_RMS_GAP, NO_GOOD_MATCH_RMS
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
    WhenMissing,
)
from astrometricslib.pipelines.shared.quality.raw_frame_check import LOW_STAR_FRACTION
from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import (
    STRETCHED_STAR_WARNING_ELONGATION,
)

__all__ = [
    "AMBIGUOUS_RMS_GAP",
    "DEFAULT_DARK_TEMPERATURE_TOLERANCE_C",
    "LOW_STAR_FRACTION",
    "MOUNT_PERIODIC_ERROR_PERIOD_SECONDS",
    "NO_GOOD_MATCH_RMS",
    "STRETCHED_STAR_WARNING_ELONGATION",
    "TYPICAL_GUIDE_CYCLE_SECONDS",
    "ChangeNotice",
    "ConfigTunedValues",
    "ConfigurationValues",
    "EquipmentKind",
    "EquipmentValues",
    "EvidenceStatus",
    "HardcodedKind",
    "ParameterContext",
    "ParameterRegistry",
    "ParameterRole",
    "ParameterSource",
    "ResolvedValue",
    "RunBasis",
    "SetupEquipmentValues",
    "TunedParameter",
    "TunedRecord",
    "TunedValues",
    "Tuner",
    "TuningInputs",
    "TuningReport",
    "TuningResult",
    "TuningSkippedError",
    "WhenMissing",
    "collect_parameters",
    "equipment_values_to_write",
    "factor_for",
    "frames_parameter_context",
    "register_tuner_package",
    "resolve_parameter",
    "run_basis_value",
    "tune",
]
