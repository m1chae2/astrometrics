"""Purpose: Give the simulator a guider calibration and a focus model.

Description: The library's delegation rules let autoguiding leave
``DELEGATED`` only when a guider calibration exists, autofocus only when a
focus model exists, and capture only when both corrections are
``AUTHORITATIVE``. A real night earns those records by calibrating the
guider and running a focus curve. The simulated observatory has no sky to
calibrate on, so it records ones that describe the simulators, and the same
rules then run unchanged.

`record_simulated_calibrations` records both into the simulator's own
wayfinding library, for the active telescope and camera, at every
simulator start.

The guider calibration holds the simulator's own values, never the real
camera's. The real camera angle and the real RA and Dec speeds describe the
real mount and guide camera. The INDI guide simulator draws unrotated frames
(its rotation setting, ``SIM_ROTATION``, is 0 and nothing changes it), and the
simulated mount guides at the guide rate set in the mount simulator, half the
sidereal rate, on both axes. The plate scale is the active guide train's
(guide camera pixel size over guide scope focal length), the same numbers
`simulator.device_settings` sends to the guide simulator.

The focus model is the most recent real `FocusModel` in the library (copied,
with the equipment names changed to the active ones), or else the INDI
focuser simulator's behavior: no backlash. Its thermal coefficient of 0 is a
placeholder until the simulator is fitted to real data (the fit in
`simulator.fit`); with 0, the autofocus never sees a temperature drift to
follow.

Each record carries a ``source_note`` that says it is for the simulator and
names the source. The library offers the calls that list and save these
records to the simulator alone (``wayfinder._internal``). Nothing is saved
unless the wayfinding library is inside the simulator's folder and is not
one of the user's real folders.

The launcher (`simulator.launch`) must not write to the databases while the
backend runs. So it runs this module in a short-lived process before the
backend starts (``python -m simulator.simulated_calibration --root R``).
"""

import argparse
import dataclasses
import json
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from simulator.errors import GuardError
from simulator.observatory_guard import real_protected_paths

if TYPE_CHECKING:
    from astrometricslib import AppConfiguration
    from wayfindinglib import Wayfinder

__all__ = [
    "FocusModelValues",
    "GuiderCalibrationValues",
    "SimulatedCalibrationReport",
    "build_simulated_calibrations",
    "check_library_is_simulators",
    "record_simulated_calibrations",
]

#: The guide simulator's rotation setting (``SIM_ROTATION``): its frames are
#: not rotated against the mount axes. `simulator.device_settings` never
#: changes it from INDI's default of 0.
SIMULATED_CAMERA_ANGLE_DEG = 0.0
#: The guide rate the simulated mount accepts: half the sidereal rate of
#: 15.04 arcsec/s. The library's own guide rate is the same number (a test
#: checks that they agree).
SIMULATED_GUIDE_RATE_ARCSEC_PER_SEC = 7.52
#: The mount simulator moves at 15 arcsec/s for one unit of ``GUIDE_RATE``
#: (INDI 2.2.5 ``scopesim_helper.cpp:127``).
SIMULATED_GUIDE_RATE_UNIT_ARCSEC_PER_SEC = 15.0


@dataclass(frozen=True)
class GuiderCalibrationValues:
    """The numbers of one guider calibration, as plain values.

    These are the fields of the `GuiderCalibration` record that
    ``wayfinder._internal.create_guider_calibration`` stores.
    """

    id: str
    camera_id: str
    telescope_id: str
    arcsec_per_pixel: float
    camera_angle_deg: float
    ra_rate_arcsec_per_s: float
    dec_rate_arcsec_per_s: float
    source_note: str
    calibrated_at: datetime


@dataclass(frozen=True)
class FocusModelValues:
    """The numbers of one focus model, as plain values.

    These are the fields of the `FocusModel` record that
    ``wayfinder._internal.create_focus_model`` stores.
    """

    id: str
    camera_id: str
    telescope_id: str
    backlash_steps: int
    approach_direction: str
    thermal_coefficient_steps_per_c: float
    filter_offsets: dict[str, int]
    source_note: str
    calibrated_at: datetime


@dataclass(frozen=True)
class SimulatedCalibrationReport:
    """What `record_simulated_calibrations` recorded."""

    guider_calibration: GuiderCalibrationValues
    focus_model: FocusModelValues
    guider_source: str
    focus_source: str


def check_library_is_simulators(
    config: AppConfiguration, simulator_root: Path, protected: Iterable[Path] | None
) -> None:
    """Refuse a wayfinding library that is not the simulator's own.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings that name the library that would be written.
    simulator_root : `pathlib.Path`
        The simulator's folder.
    protected : `~collections.abc.Iterable` [`pathlib.Path`] or `None`
        The user's real folders. Default: `real_protected_paths`.

    Raises
    ------
    GuardError
        If the library folder is outside `simulator_root`, or is, holds, or
        is inside a real folder.
    """
    # The world's settings always name the folder with its full path.
    text = config.get_value("Wayfinding Library", "path")
    if not text or not Path(text).is_absolute():
        raise GuardError("The settings do not name the simulator's wayfinding library.")
    library = Path(text).resolve()
    root = simulator_root.resolve()
    if not library.is_relative_to(root):
        raise GuardError(f"The wayfinding library {library} is not inside the simulator folder {root}.")
    for real in real_protected_paths() if protected is None else protected:
        if library.is_relative_to(real) or real.is_relative_to(library):
            raise GuardError(
                f"The wayfinding library {library} is, holds, or is inside the real folder {real}."
            )


def _latest_real(records: list) -> object | None:
    """Pick the newest record that did not come from a simulator.

    Parameters
    ----------
    records : `list`
        `GuiderCalibration` or `FocusModel` records.

    Returns
    -------
    record : `GuiderCalibration` or `FocusModel` or `None`
        The record with the latest ``calibrated_at``, or `None`.
    """
    real = [record for record in records if not record.source_note.startswith("Simulator")]
    return max(real, key=lambda record: record.calibrated_at, default=None)


def _calibration_values(record: object, **changes: object) -> GuiderCalibrationValues:
    """Read the values of a saved guider calibration.

    Parameters
    ----------
    record : `object`
        A calibration from ``wayfinder._internal.query_guider_calibrations`` or
        ``create_guider_calibration``. Its fields are read, not its class.
    **changes
        Values to use instead of the record's.

    Returns
    -------
    values : `GuiderCalibrationValues`
        The record's values, with `changes` applied.
    """
    values = {
        "id": record.id,
        "camera_id": record.camera_id,
        "telescope_id": record.telescope_id,
        "arcsec_per_pixel": record.arcsec_per_pixel,
        "camera_angle_deg": record.camera_angle_deg,
        "ra_rate_arcsec_per_s": record.ra_rate_arcsec_per_s,
        "dec_rate_arcsec_per_s": record.dec_rate_arcsec_per_s,
        "source_note": record.source_note,
        "calibrated_at": record.calibrated_at,
    }
    return GuiderCalibrationValues(**{**values, **changes})


def _focus_model_values(record: object, **changes: object) -> FocusModelValues:
    """Read the values of a saved focus model.

    Parameters
    ----------
    record : `object`
        A model from ``wayfinder._internal.query_focus_models`` or
        ``create_focus_model``. Its fields are read, not its class.
    **changes
        Values to use instead of the record's.

    Returns
    -------
    values : `FocusModelValues`
        The record's values, with `changes` applied.
    """
    values = {
        "id": record.id,
        "camera_id": record.camera_id,
        "telescope_id": record.telescope_id,
        "backlash_steps": record.backlash_steps,
        "approach_direction": str(getattr(record.approach_direction, "value", record.approach_direction)),
        "thermal_coefficient_steps_per_c": record.thermal_coefficient_steps_per_c,
        "filter_offsets": {offset.filter: offset.offset_steps for offset in record.filter_offsets},
        "source_note": record.source_note,
        "calibrated_at": record.calibrated_at,
    }
    return FocusModelValues(**{**values, **changes})


def _day(moment: datetime) -> str:
    """Write a time as a UTC date for a note.

    Returns
    -------
    day : `str`
        For example ``"2026-10-03"``.
    """
    return moment.astimezone(UTC).date().isoformat()


def _simulator_guider(
    plate_scale_from_equipment: float | None,
    guide_rate_fraction: dict[str, float] | None = None,
) -> tuple[float, float, float, float, str]:
    """Give the guider numbers of the INDI simulators.

    Parameters
    ----------
    plate_scale_from_equipment : `float` or `None`
        The active guide train's plate scale, in arcseconds per pixel.
    guide_rate_fraction : `dict` [`str`, `float`], optional
        The fitted ``GUIDE_RATE_WE`` and ``GUIDE_RATE_NS`` of the simulated
        mount (fractions of 15 arcsec/s, see `simulator.fit`). Default: the
        simulator's own 0.5 on both axes.

    Returns
    -------
    plate_scale, angle, ra_rate, dec_rate : `float`
        Arcseconds per pixel, the camera angle in degrees, and the guide
        speed along each axis in arcseconds per second.
    source : `str`
        Where the numbers came from, for the note.

    Raises
    ------
    ConfigurationError
        If the guide train has no known plate scale.
    """
    from astrometricslib.exceptions import ConfigurationError

    if plate_scale_from_equipment is None:
        raise ConfigurationError(
            "The guide camera's plate scale is not known, so no calibration can be made."
        )
    ra_rate = dec_rate = SIMULATED_GUIDE_RATE_ARCSEC_PER_SEC
    rate_text = f"guide rate {SIMULATED_GUIDE_RATE_ARCSEC_PER_SEC:g} arcsec/s on both axes"
    if guide_rate_fraction:
        unit = SIMULATED_GUIDE_RATE_UNIT_ARCSEC_PER_SEC
        ra_rate = guide_rate_fraction.get("GUIDE_RATE_WE", 0.5) * unit
        dec_rate = guide_rate_fraction.get("GUIDE_RATE_NS", 0.5) * unit
        rate_text = f"fitted guide rate {ra_rate:g} / {dec_rate:g} arcsec/s (fit_results.json)"
    source = (
        "guide simulator's own values: equipment plate scale, "
        f"camera angle {SIMULATED_CAMERA_ANGLE_DEG:g} deg (SIM_ROTATION), {rate_text}"
    )
    return (plate_scale_from_equipment, SIMULATED_CAMERA_ANGLE_DEG, ra_rate, dec_rate, source)


def build_simulated_calibrations(
    wayfinder: Wayfinder,
    simulator_root: Path,
    protected: Iterable[Path] | None = None,
    guide_rate_fraction: dict[str, float] | None = None,
) -> SimulatedCalibrationReport:
    """Work out the guider calibration and focus model, and save nothing.

    The guider values are the simulator's own, and the focus model follows
    the user's real one when there is one (see the module description).

    Parameters
    ----------
    wayfinder : `Wayfinder`
        The entry point opened on the simulator's library, which must be
        inside `simulator_root`.
    simulator_root : `pathlib.Path`
        The simulator's folder.
    protected : `~collections.abc.Iterable` [`pathlib.Path`], optional
        The user's real folders. Default: `real_protected_paths`.
    guide_rate_fraction : `dict` [`str`, `float`], optional
        The fitted guide rates of the simulated mount (see `simulator.fit`),
        so the recorded calibration matches the mount. Default: the
        simulator's own rate.

    Returns
    -------
    report : `SimulatedCalibrationReport`
        The two records, not saved, and where each came from.

    Raises
    ------
    ConfigurationError
        If no telescope and camera are active, or the guide camera's plate
        scale is not known.

    Notes
    -----
    `GuardError` is raised first if the wayfinding library is not the
    simulator's own.
    """
    from astrometricslib import ObservatoryConfiguration
    from astrometricslib.exceptions import ConfigurationError

    check_library_is_simulators(wayfinder.config, simulator_root, protected)
    equipment = wayfinder.observatory.get_status(parts=["equipment"]).equipment
    if equipment.telescope is None or equipment.camera is None:
        raise ConfigurationError(
            "No active telescope and camera: there is nothing to calibrate in the simulator."
        )
    names = {"telescope_id": equipment.telescope.id, "camera_id": equipment.camera.id}
    identifier = f"simulator-{equipment.telescope.id}-{equipment.camera.id}"

    plate_scale, angle, ra_rate, dec_rate, guider_source = _simulator_guider(
        ObservatoryConfiguration(
            telescope=equipment.telescope, camera=equipment.camera
        ).guider_plate_scale_arcsec_per_px(equipment.guide_scope, equipment.guide_camera),
        guide_rate_fraction,
    )
    calibration = GuiderCalibrationValues(
        id=identifier,
        arcsec_per_pixel=plate_scale,
        camera_angle_deg=angle,
        ra_rate_arcsec_per_s=ra_rate,
        dec_rate_arcsec_per_s=dec_rate,
        source_note=f"Simulator value, not the real camera's: {guider_source}.",
        calibrated_at=datetime.now(UTC),
        **names,
    )

    real_focus = _latest_real(wayfinder._internal.query_focus_models())
    if real_focus is not None:
        focus_source = f"real focus model of {_day(real_focus.calibrated_at)}"
        focus_model = _focus_model_values(
            real_focus, **names, id=identifier, source_note=f"Simulator: copied from {focus_source}."
        )
    else:
        focus_source = "simulator focuser defaults"
        focus_model = FocusModelValues(
            id=identifier,
            backlash_steps=0,
            approach_direction="inward",
            thermal_coefficient_steps_per_c=0.0,
            filter_offsets={},
            source_note=(
                "Simulator: made-up focus model from the INDI focuser simulator's behavior "
                "(no backlash; thermal coefficient 0 is a placeholder until the simulator is fitted); "
                "no real focus model is recorded."
            ),
            calibrated_at=datetime.now(UTC),
            **names,
        )
    return SimulatedCalibrationReport(
        guider_calibration=calibration,
        focus_model=focus_model,
        guider_source=guider_source,
        focus_source=focus_source,
    )


def record_simulated_calibrations(
    wayfinder: Wayfinder,
    simulator_root: Path,
    protected: Iterable[Path] | None = None,
    guide_rate_fraction: dict[str, float] | None = None,
) -> SimulatedCalibrationReport:
    """Record a guider calibration and focus model for the simulator.

    The values come from `build_simulated_calibrations`. The records are
    saved in the simulator's own library only.

    Parameters
    ----------
    wayfinder : `Wayfinder`
        The entry point opened on the simulator's library, which must be
        inside `simulator_root`.
    simulator_root : `pathlib.Path`
        The simulator's folder.
    protected : `~collections.abc.Iterable` [`pathlib.Path`], optional
        The user's real folders. Default: `real_protected_paths`.
    guide_rate_fraction : `dict` [`str`, `float`], optional
        As for `build_simulated_calibrations`.

    Returns
    -------
    report : `SimulatedCalibrationReport`
        The two records, now saved, and where each came from.

    Notes
    -----
    Raises what `build_simulated_calibrations` raises.
    """
    report = build_simulated_calibrations(wayfinder, simulator_root, protected, guide_rate_fraction)
    calibration = report.guider_calibration
    focus_model = report.focus_model
    from wayfindinglib._internal.observatory import FocusModel, GuiderCalibration

    saved_calibration = wayfinder._internal.create_guider_calibration(
        GuiderCalibration(**dataclasses.asdict(calibration)), force=True
    )
    focus_fields = dataclasses.asdict(focus_model)
    focus_fields["filter_offsets"] = [
        {"filter": name, "offset_steps": offset} for name, offset in focus_model.filter_offsets.items()
    ]
    saved_focus_model = wayfinder._internal.create_focus_model(FocusModel(**focus_fields), force=True)
    return SimulatedCalibrationReport(
        guider_calibration=_calibration_values(saved_calibration),
        focus_model=_focus_model_values(saved_focus_model),
        guider_source=report.guider_source,
        focus_source=report.focus_source,
    )


def main(argv: list[str] | None = None) -> int:
    """Record the calibrations and say where they came from.

    The launcher runs this in a short-lived process with the world's
    settings in its environment, before the backend starts, so nothing else
    uses the library copy.

    Parameters
    ----------
    argv : `list` [`str`], optional
        The command line. Default: ``sys.argv[1:]``.

    Returns
    -------
    status : `int`
        0 and one JSON line on standard output:
        ``{"guider_source": ..., "focus_source": ...}``. 1 and a message on
        standard error when the records cannot be made.
    """
    parser = argparse.ArgumentParser(description="Work out the simulator's calibration records.")
    parser.add_argument("--root", type=Path, required=True, help="The simulator's folder.")
    parser.add_argument(
        "--fit-results",
        type=Path,
        default=None,
        help="The fit's results file; its guide rates become the calibration's.",
    )
    arguments = parser.parse_args(argv)
    from astrometricslib import get_configuration
    from astrometricslib.exceptions import AstrometricsError
    from wayfindinglib import Wayfinder

    wayfinder = Wayfinder(get_configuration())
    try:
        from simulator.fit.results import fitted_guide_rate_fraction

        fraction = fitted_guide_rate_fraction(arguments.fit_results) if arguments.fit_results else None
        report = record_simulated_calibrations(wayfinder, arguments.root, guide_rate_fraction=fraction)
    except (AstrometricsError, GuardError, OSError, ValueError) as error:
        sys.stderr.write(f"{type(error).__name__}: {error}\n")
        return 1
    finally:
        wayfinder.close()
    sys.stdout.write(
        json.dumps({
            "guider_source": report.guider_source,
            "focus_source": report.focus_source,
        })
        + "\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
