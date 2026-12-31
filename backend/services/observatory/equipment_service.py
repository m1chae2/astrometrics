"""Purpose: Serve the equipment set-up and the control-mode calls over RPC.

Description: Which set of equipment is in use is one choice, kept by the
science library (``astrometrics.equipment``): it is the equipment on the
telescope and the default for processing. The wayfinding library's
`observatory.equipment` knows how that equipment is operated, and its
`observatory.safety` says whether the app only watches or drives the
hardware. This service passes the RPC calls on and turns the replies into
plain data.

The screens still choose a camera or a telescope on its own
(``observatory:set_active_camera``, ``observatory:set_active_telescope``).
The library chooses a whole configuration, so this service finds the stored
configuration that pairs the chosen camera or telescope with the other half
of the one in use, and puts that in use.

The keep-out zones (trees and houses that block part of the sky) are one of
the library's equipment settings. This service reads them for the screens and
checks a new list before the library saves it. The list it replaces is first
written to a file beside the settings file, so it can be put back.
"""

import itertools
import json
import logging
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from astrometricslib import AppConfiguration, Telescope
from astrometricslib.exceptions import (
    AstrometricsError,
    ConfigurationError,
    InvalidArgumentError,
    NotFoundError,
)
from backend.rpc_answers import (
    EquipmentCameraProfile,
    EquipmentConfigurationResult,
    HorizonZoneAnswer,
    HorizonZonesChange,
    ObservatoryConfigurationChoices,
    SafetyAnswer,
    SafetyModeResult,
)
from wayfindinglib import HorizonZone

logger = logging.getLogger(__name__)

CORRECTIONS = ("PLATE_SOLVE_ALIGNMENT", "AUTOGUIDING", "AUTOFOCUS")
"""The capabilities the library lets the app command only after shadowing."""

ZONE_TOUCH_DEG = 1e-6
"""Two zones that share less than this many degrees only touch: rounding."""


def _name_key(name: str) -> str:
    """Reduce an equipment name to lowercase letters and digits.

    Parameters
    ----------
    name : `str`
        A camera or telescope name in any spelling.

    Returns
    -------
    key : `str`
        The name without spaces, punctuation or case.
    """
    return "".join(character for character in name.lower() if character.isalnum())


def _has_camera(configuration: Any, camera_name: str) -> bool:
    """Say whether a configuration's main camera has a name.

    Parameters
    ----------
    configuration : `ObservatoryConfiguration`
        A stored configuration.
    camera_name : `str`
        The camera's name in any spelling.

    Returns
    -------
    has_camera : `bool`
        `True` when the camera's name or an alias matches.
    """
    wanted = _name_key(camera_name)
    return any(
        _name_key(name) == wanted for name in (configuration.camera.name, *configuration.camera.aliases)
    )


def _check_horizon_zones(zones: list[HorizonZone]) -> None:
    """Refuse a list of keep-out zones that cannot be saved as it is.

    The library saves whatever it is given, so the list is checked here. A
    zone runs eastward from its start to its end. A zone across north has a
    negative start, such as -5 to 5.

    Parameters
    ----------
    zones : `list` [`HorizonZone`]
        The zones.

    Raises
    ------
    InvalidArgumentError
        If the list is empty, a value is out of range, a zone does not end
        after it starts, or two zones overlap. Zones may touch.
    """
    if not zones:
        raise InvalidArgumentError(
            "Give at least one zone. To remove the saved zones, use observatory:clear_horizon_zones."
        )
    pieces: list[tuple[float, float, int]] = []
    for number, zone in enumerate(zones, start=1):
        start, end = zone.azimuth_start_deg, zone.azimuth_end_deg
        # Written so that a value that is not a number fails too.
        if not (-360.0 <= start < end <= 360.0 and end - start < 360.0):
            raise InvalidArgumentError(
                f"Zone {number} ({start} to {end}): the azimuths must be from -360 to 360 degrees, the "
                "start below the end, and less than a full turn apart."
            )
        if not 0.0 <= zone.min_clear_altitude_deg <= 90.0:
            raise InvalidArgumentError(
                f"Zone {number}: the altitude {zone.min_clear_altitude_deg} is not from 0 to 90 degrees."
            )
        first = start % 360.0
        last = first + (end - start)
        pieces.append((first, min(last, 360.0), number))
        if last > 360.0:
            pieces.append((0.0, last - 360.0, number))
    pieces.sort()
    for (_, end, earlier), (start, _, later) in itertools.pairwise(pieces):
        if start < end - ZONE_TOUCH_DEG:
            raise InvalidArgumentError(f"Zones {earlier} and {later} overlap.")


class EquipmentService:
    """Pass equipment and control-mode calls to the observatory control."""

    def __init__(
        self, observatory_api: Any, configurations: Any, config: AppConfiguration | None = None
    ) -> None:
        """Keep the observatory and the stored configurations.

        Parameters
        ----------
        observatory_api : `Any`
            The Wayfinder's `observatory`.
        configurations : `Equipment`
            ``astrometrics.equipment``, every stored set
            of equipment.
        config : `AppConfiguration`, optional
            The settings, for the folder that replaced keep-out zones are
            kept in. With none, they are only in the reply.
        """
        self._observatory = observatory_api
        self._configurations = configurations
        self._config = config

    def _choose(self, *, camera_name: str | None = None, telescope_id: str | None = None) -> Any:
        """Find the stored configuration for a new camera or telescope choice.

        Exactly one of the two is given. A configuration in use today that
        pairs it with the other half of the active configuration wins;
        otherwise the newest one in use today that has it.

        Parameters
        ----------
        camera_name : `str`, optional
            The chosen camera.
        telescope_id : `str`, optional
            The chosen telescope.

        Returns
        -------
        configuration : `ObservatoryConfiguration` or `None`
            The configuration, or `None` when no stored one has the choice.
        """
        active = self._configurations.get_default()
        candidates = [
            configuration
            for configuration in self._configurations.query(night=date.today())
            if (camera_name is not None and _has_camera(configuration, camera_name))
            or (telescope_id is not None and configuration.telescope.id == telescope_id)
        ]
        if active is not None:
            keep = [
                configuration
                for configuration in candidates
                if (camera_name is not None and configuration.telescope.id == active.telescope.id)
                or (telescope_id is not None and _has_camera(configuration, active.camera.name))
            ]
            candidates = keep or candidates
        if not candidates:
            return None
        return max(
            candidates, key=lambda configuration: (configuration.valid_from or date.min, configuration.id)
        )

    def list_configurations(self) -> ObservatoryConfigurationChoices:
        """List the stored configurations and say which is the default.

        Returns
        -------
        choice : `dict`
            ``default_id`` (the default configuration's id, or `None`) and
            ``configurations``: one entry per stored configuration, with
            ``id``, ``name``, ``camera``, ``telescope`` and
            ``focal_length_mm``, oldest start date first.
        """
        default = self._configurations.get_default()
        return {
            "default_id": default.id if default is not None else None,
            "configurations": [
                {
                    "id": configuration.id,
                    "name": configuration.name,
                    "camera": configuration.camera.name,
                    "telescope": configuration.telescope.name,
                    "focal_length_mm": round(float(configuration.telescope.focal_length_mm)),
                }
                for configuration in self._configurations.query()
            ],
        }

    def set_default_configuration(self, configuration_id: str) -> bool:
        """Make a stored configuration the default one.

        Its equipment is then in use on the telescope too. When the
        settings do not list its equipment (a configuration made from old
        frames), only the default is saved.

        Parameters
        ----------
        configuration_id : `str`
            The configuration's id.

        Returns
        -------
        saved : `bool`
            `True` when the default is saved; `False` when no stored
            configuration has the id.
        """
        configuration = self._configurations.get(configuration_id)
        if configuration is None:
            return False
        self._configurations.set_default(configuration)
        return True

    def list_camera_profiles(self) -> list[EquipmentCameraProfile]:
        """List the camera profiles the configuration knows.

        Returns
        -------
        profiles : `list`
            One profile per camera, with its pixel size and sensor size, and
            in ``aliases`` the other spellings of its name. The library names
            a camera as its image headers do, so a screen needs both.
        """
        other_names: dict[str, set[str]] = {}
        for configuration in self._configurations.query():
            camera = configuration.camera
            other_names.setdefault(_name_key(camera.name), set()).update(
                camera.aliases, camera.profile.name_aliases
            )
        return [
            {**profile, "aliases": sorted(other_names.get(_name_key(profile["name"]), ()))}
            for profile in self._observatory.get_status(parts=["equipment"]).equipment.camera_profiles
        ]

    def get_equipment_configuration(
        self,
    ) -> EquipmentConfigurationResult | None:
        """Report the active telescope and camera and what they can see.

        Returns
        -------
        configuration : `dict` or `None`
            The telescope, the camera, the plate scale and the field of
            view, or `None` when no equipment is set up.
        """
        return self._observatory.get_status(parts=["equipment"]).equipment.configuration

    def set_active_camera(self, camera_name: str) -> bool:
        """Make a camera the active one.

        Parameters
        ----------
        camera_name : `str`
            The name of a camera profile.

        Returns
        -------
        changed : `bool`
            `True` if the camera is now in use; `False` when no stored
            configuration has it.
        """
        configuration = self._choose(camera_name=camera_name)
        if configuration is None:
            return False
        self._configurations.set_default(configuration)
        return True

    def get_active_telescope(self) -> Telescope | None:
        """Read the active telescope with its safety limits.

        Returns
        -------
        telescope : `Telescope` or `None`
            The telescope in use (its altitude and hour angle limits and
            flip threshold are fields of it), or `None` when none is set up.
        """
        # The screens ask for this on a timer, so it reads no device unless
        # no equipment was chosen yet.
        configuration = self._configurations.get_default()
        if configuration is not None:
            telescope = configuration.telescope
        else:
            telescope = self._observatory.get_status(parts=["equipment"]).equipment.telescope
            if telescope is None:
                return None
        settings = self._observatory.equipment.get_settings(configuration)
        return telescope.model_copy(update=settings.model_dump(include=set(Telescope.model_fields)))

    def set_active_telescope(self, telescope_id: str, limits: dict[str, float | bool] | None = None) -> bool:
        """Choose the active telescope, and optionally save its safety limits.

        Parameters
        ----------
        telescope_id : `str`
            The telescope's id in the configuration.
        limits : `dict`, optional
            New safety limits, such as ``min_altitude_deg`` or
            ``max_hour_angle_hours``. The library checks them and writes them
            only to an existing config section: the mount section of the
            telescope's setup, or the telescope's own section.

        Returns
        -------
        saved : `bool`
            Whether the choice was saved; `False` when no stored
            configuration has the telescope.

        Raises
        ------
        ValueError
            If the limits are not valid (not a limit, a minimum above the
            maximum, a value out of range) or have no section to go to.
        """
        active = self._configurations.get_default()
        if active is None or active.telescope.id != telescope_id:
            active = self._choose(telescope_id=telescope_id)
            if active is None:
                return False
            self._configurations.set_default(active)
        if limits:
            try:
                equipment = self._observatory.equipment
                equipment.update_settings(equipment.get_settings(active), **limits)
            except (InvalidArgumentError, NotFoundError, TypeError) as problem:
                raise ValueError(str(problem)) from None
        return True

    def get_horizon_zones(self) -> list[HorizonZoneAnswer]:
        """Read the keep-out zones of the equipment in use.

        Returns
        -------
        zones : `list` [`dict`]
            Each with its start and end azimuth and the altitude an object
            must be above. Empty when none are saved or no equipment is set
            up.
        """
        try:
            zones = self._observatory.equipment.get_settings().horizon_zones
        except ConfigurationError as error:
            logger.info("No keep-out zones are shown: %s", error.message)
            return []
        return [zone.model_dump() for zone in zones]

    def set_horizon_zones(self, zones: list[HorizonZone]) -> HorizonZonesChange:
        """Replace the keep-out zones of the equipment in use.

        Parameters
        ----------
        zones : `list` [`HorizonZone`]
            The new zones, at least one. They may not overlap.

        Returns
        -------
        change : `dict`
            ``zones`` as saved, ``previous`` as they were and ``backup``,
            the file that holds the previous zones (`None` when there were
            none).

        Notes
        -----
        Raises `InvalidArgumentError`, and saves nothing, when the zones are
        not valid or the settings file does not describe the equipment.
        """
        _check_horizon_zones(zones)
        return self._replace_horizon_zones(zones)

    def clear_horizon_zones(self) -> HorizonZonesChange:
        """Remove the keep-out zones of the equipment in use.

        Returns
        -------
        change : `dict`
            As from `set_horizon_zones`, with no ``zones``.
        """
        return self._replace_horizon_zones([])

    def _replace_horizon_zones(self, zones: list[HorizonZone]) -> HorizonZonesChange:
        """Keep the saved zones in a file, then save the new list.

        Returns
        -------
        change : `dict`
            As from `set_horizon_zones`.
        """
        equipment = self._observatory.equipment
        settings = equipment.get_settings()
        previous = [zone.model_dump() for zone in settings.horizon_zones]
        backup = self._keep_horizon_zones(previous)
        # Only the zones are named, so the library writes no other setting.
        saved = equipment.update_settings(settings, horizon_zones=zones)
        return {
            "zones": [zone.model_dump() for zone in saved.horizon_zones],
            "previous": previous,
            "backup": backup,
        }

    def _keep_horizon_zones(self, zones: list[HorizonZoneAnswer]) -> str | None:
        """Write zones that are about to be replaced beside the settings file.

        Each replacement gets its own file, so a second one does not lose the
        first.

        Parameters
        ----------
        zones : `list` [`dict`]
            The zones as they are.

        Returns
        -------
        path : `str` or `None`
            The file, or `None` when there was nothing to keep.
        """
        if not zones or self._config is None or self._config.config_file_path is None:
            return None
        folder = Path(self._config.config_file_path).parent
        path = folder / f"horizon_zones_before_{datetime.now(UTC):%Y%m%d-%H%M%S-%f}.json"
        path.write_text(json.dumps(zones, indent=1), encoding="utf-8")
        return str(path)

    def get_safety_status(
        self,
    ) -> SafetyAnswer:
        """Read who is in control of the equipment.

        Returns
        -------
        status : `SafetyStatus`
            The library's safety status, with the delegation policy.
        """
        return self._observatory.get_status(parts=["safety"]).safety

    def enter_monitoring_mode(self, reason: str = "") -> SafetyModeResult:
        """Hand every capability back to the outside software, to watch only.

        Parameters
        ----------
        reason : `str`, optional
            Why the change was made, kept with the record.

        Returns
        -------
        outcome : `dict`
            ``{"applied": {capability: state}, "rejected": {capability:
            reason}}``.
        """
        return _outcome_as_dict(self._observatory.safety.set_mode("monitor", reason=reason))

    def enter_controller_mode(self, reason: str = "", shadow_first: bool = False) -> SafetyModeResult:
        """Let this app drive every capability it is allowed to drive.

        Parameters
        ----------
        reason : `str`, optional
            Why the change was made, kept with the record.
        shadow_first : `bool`, optional
            Move the capabilities that need it to the shadowed state first,
            so they can reach the authoritative one in the same call. The
            rules for that step still apply. Defaults to `False`.

        Returns
        -------
        outcome : `dict`
            ``{"applied": {capability: state}, "rejected": {capability:
            reason}}``.
        """
        safety = self._observatory.safety
        shadow_problems: dict[str, str] = {}
        if shadow_first:
            policy = self._observatory.get_status(parts=["safety"]).safety.delegation_policy
            states = {entry.capability: str(entry.state) for entry in policy.capability_delegations}
            watched = [name for name in CORRECTIONS if states.get(name, "DELEGATED") == "DELEGATED"]
            if watched:
                shadowed = _outcome_as_dict(safety.set_mode("shadow", capabilities=watched, reason=reason))
                shadow_problems = shadowed["rejected"]
        outcome = _outcome_as_dict(safety.set_mode("control", reason=reason))
        # Why a correction could not be shadowed says more than "not shadowed".
        outcome["rejected"] = {
            name: shadow_problems.get(name, problem) for name, problem in outcome["rejected"].items()
        }
        if outcome["rejected"]:
            # One allowed already is refused a second move; it is not off.
            policy = self._observatory.get_status(parts=["safety"]).safety.delegation_policy
            for entry in policy.capability_delegations:
                name = str(entry.capability)
                if str(entry.state) == "AUTHORITATIVE" and outcome["rejected"].pop(name, None) is not None:
                    outcome["applied"][name] = "AUTHORITATIVE"
        return outcome

    def allow_commands(self) -> None:
        """Let this app command everything, whatever was saved before.

        The app has no switch that turns telescope commands off. A "watch
        only" choice that an earlier version or a script saved is replaced
        when the app starts. The safety checks on every motion (altitude,
        the Sun, keep-out zones, the park position) do not depend on this
        choice.
        """
        try:
            outcome = self.enter_controller_mode("The app commands the telescope.", shadow_first=True)
        except (AstrometricsError, sqlite3.Error) as error:
            logger.warning("Telescope commands could not be allowed: %s", error)
            return
        if outcome["rejected"]:
            logger.warning("Some telescope commands stay off: %s", outcome["rejected"])


def _outcome_as_dict(outcome: Any) -> dict[str, dict[str, str]]:
    """Turn a bulk control-mode change into plain strings for the reply.

    The capability and state values are string enums. They are turned
    into plain strings here, so the reply does not depend on how those
    enums are written.

    Parameters
    ----------
    outcome : `Any`
        A `SafetyModeResult`, the library's record of what changed and what was
        refused.

    Returns
    -------
    serialized : `dict`
        ``{"applied": {capability: state}, "rejected": {capability:
        reason}}``, both keyed by capability name.
    """
    return {
        "applied": {capability.value: state.value for capability, state in outcome.applied.items()},
        "rejected": {capability.value: reason for capability, reason in outcome.rejected.items()},
    }
