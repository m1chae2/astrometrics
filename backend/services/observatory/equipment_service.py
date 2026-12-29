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
"""

from datetime import date
from typing import Any

from astrometricslib import Telescope
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from backend.rpc_answers import (
    EquipmentCameraProfile,
    EquipmentConfigurationResult,
    ObservatoryConfigurationChoices,
    SafetyAnswer,
    SafetyModeResult,
)

CORRECTIONS = ("PLATE_SOLVE_ALIGNMENT", "AUTOGUIDING", "AUTOFOCUS")
"""The capabilities the library lets the app command only after shadowing."""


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


class EquipmentService:
    """Pass equipment and control-mode calls to the observatory control."""

    def __init__(self, observatory_api: Any, configurations: Any) -> None:
        """Keep the observatory and the stored configurations.

        Parameters
        ----------
        observatory_api : `Any`
            The Wayfinder's `observatory`.
        configurations : `Equipment`
            ``astrometrics.equipment``, every stored set
            of equipment.
        """
        self._observatory = observatory_api
        self._configurations = configurations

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
        return outcome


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
