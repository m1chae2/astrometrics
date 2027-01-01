"""Purpose: Save the app's settings.

Description: The settings page sends the whole configuration back when the
user saves it. This service writes it through the shared configuration
object. The observatory control reads the telescope hostname again on its
next connection, so a changed hostname needs no step here.

A save is refused if it changes a setting the launch locked (the
``locked_keys`` of the ``[Launch]`` section, see
`astrometricslib.foundation.launch_identity`), or the ``[Launch]`` section
itself. A save that sends the same value back is not a change, because the
settings page sends the whole configuration.
"""

import logging
import math
from collections.abc import Callable
from typing import Any

from astrometricslib.drivers import LaunchIdentity, launch_identity_from_settings, read_outside_programs
from astrometricslib.exceptions import (
    ConfigurationError,
    ConflictError,
    InvalidArgumentError,
    LibraryInUseError,
)
from backend.rpc_answers import OutsideProgram, StaticMount
from backend.services.infrastructure.static_mounts import static_mounts

logger = logging.getLogger(__name__)

LOCATION_SECTION = "Observatory.Location"
"""The section that holds the observatory's site."""

_LOCATION_LIMITS = {"latitude": 90.0, "longitude": 180.0, "elevation": math.inf}
"""How far from zero each value of a new site may be."""


def _comparable(value: object) -> str:
    """Turn a setting value into text that compares the way a person would.

    Parameters
    ----------
    value : `object`
        A value from the settings file or from the settings page.

    Returns
    -------
    text : `str`
        The value as stripped text, with ``True`` and ``true`` made equal.
    """
    text = str(value).strip()
    return text.lower() if text.lower() in ("true", "false") else text


class SettingsService:
    """Save the configuration and keep the hardware in step."""

    def __init__(
        self,
        config: Any,
        launch_reader: Callable[[], LaunchIdentity | None] | None = None,
        configurations: Any = None,
        is_session_locked: Callable[[], bool] = lambda: False,
        on_site_changed: Callable[[], None] = lambda: None,
    ) -> None:
        """Keep the configuration and the stored configurations.

        Parameters
        ----------
        config : `AstrometricsConfiguration`
            The shared configuration object.
        launch_reader : `~collections.abc.Callable`, optional
            Gives the launch identity. Default: the configuration's own
            ``get_launch_identity``, or no identity if it has none.
        configurations : `Equipment`, optional
            ``astrometrics.equipment``. A save that changes the
            equipment reindexes it, so new equipment gets a stored
            configuration.
        is_session_locked : `~collections.abc.Callable`, optional
            Says whether a session runs or is paused. The site cannot
            change then.
        on_site_changed : `~collections.abc.Callable`, optional
            Drops the answers that were worked out for the old site.
        """
        self._is_session_locked = is_session_locked
        self._on_site_changed = on_site_changed
        reader = launch_reader or getattr(config, "get_launch_identity", None)
        self._launch_reader: Callable[[], LaunchIdentity | None] = reader or (lambda: None)
        self._config = config
        self._configurations = configurations

    def save_config(self, config: dict[str, Any]) -> bool:
        """Save new settings.

        Parameters
        ----------
        config : `dict` [`str`, `dict`]
            The settings, one dictionary per configuration section.

        Returns
        -------
        saved : `bool`
            Always `True`. A failed save raises instead.
        """
        self._refuse_locked_changes(config)
        is_site_change = self._check_site_change(config)
        equipment_before = self._equipment()
        self._config.update_config(config)
        if self._configurations is not None and self._equipment() != equipment_before:
            # New equipment in the settings gets its stored configuration
            # now, so the screens can choose it at once. This records a job,
            # so it runs only when the equipment changed.
            try:
                self._configurations.reindex()
            except LibraryInUseError as in_use:
                # A setting is a file, so it is saved all the same. The program
                # that holds the library adds the equipment when it starts.
                logger.info("New equipment was not stored: %s", in_use)
        if is_site_change:
            self._on_site_changed()
        return True

    def _check_site_change(self, update: dict[str, Any]) -> bool:
        """Check a change of the observatory's site before it is written.

        No message names a value: they say where the observatory is, and
        errors are logged.

        Parameters
        ----------
        update : `dict` [`str`, `dict`]
            The settings being saved.

        Returns
        -------
        is_change : `bool`
            Whether a value of the site changes.

        Raises
        ------
        ConflictError
            If the site changes while a session runs or is paused.
        InvalidArgumentError
            If a new value is out of range, or only one of latitude and
            longitude would be set.
        """
        new = update.get(LOCATION_SECTION)
        if not isinstance(new, dict):
            return False
        read_value = getattr(self._config, "get_value", None)

        def stored(key: str) -> str:
            """Read one stored value as text.

            Returns
            -------
            text : `str`
                The value, or ``""``.
            """
            value = None if read_value is None else read_value(LOCATION_SECTION, key, None)
            return "" if value is None else str(value).strip()

        changed = {
            key: str(new[key]).strip()
            for key in _LOCATION_LIMITS
            if key in new and str(new[key]).strip() != stored(key)
        }
        if not changed:
            return False
        if self._is_session_locked():
            raise ConflictError(
                "A session is running or paused, so the observatory's location cannot change.",
                details={"session_locked": True},
            )
        for key, text in changed.items():
            if text == "":
                continue
            try:
                number = float(text)
            except ValueError:
                number = math.nan
            if not (math.isfinite(number) and abs(number) <= _LOCATION_LIMITS[key]):
                raise InvalidArgumentError(f"The {key} is not valid.", details={"key": key})
        latitude, longitude = (changed.get(key, stored(key)) for key in ("latitude", "longitude"))
        if bool(latitude) != bool(longitude):
            raise InvalidArgumentError("Latitude and longitude are set together or not at all.")
        return True

    def _equipment(self) -> tuple[Any, ...]:
        """Read the equipment that the settings describe.

        Returns
        -------
        equipment : `tuple`
            The telescopes, the cameras, the setups and the active telescope.
        """
        if self._configurations is None:
            return ()
        return (
            self._config.get_telescopes(),
            self._config.get_cameras(),
            self._config.get_observatory_setups(),
            self._config.get_value("Observatory.Telescope", "active_telescope"),
        )

    def _refuse_locked_changes(self, update: dict[str, Any]) -> None:
        """Refuse a save that changes a locked setting or the launch identity.

        Parameters
        ----------
        update : `dict` [`str`, `dict`]
            The settings being saved, one dictionary per section.

        Raises
        ------
        ConfigurationError
            If a key in the launch's ``locked_keys`` gets a new value, or the
            ``[Launch]`` section changes.
        """
        identity = self._launch_reader()
        if identity is None:
            return
        read_value = getattr(self._config, "get_value", None)
        changed: list[str] = []
        for section, parameters in update.items():
            if not isinstance(parameters, dict):
                continue
            if section == "Launch":
                if (
                    launch_identity_from_settings({"Launch": {**identity.as_dict(), **parameters}})
                    != identity
                ):
                    changed.append("Launch")
                continue
            for key, value in parameters.items():
                if not identity.is_locked(section, key):
                    continue
                current = read_value(section, key, None) if read_value is not None else None
                if _comparable(value if value is not None else "") != _comparable(
                    current if current is not None else ""
                ):
                    changed.append(f"{section}.{key}")
        if changed:
            raise ConfigurationError(
                "These settings are locked by how the app was started and cannot be changed here: "
                + ", ".join(changed)
                + ".",
                details={"locked_keys": changed},
            )

    def get_programs(self) -> list[OutsideProgram]:
        """Tell a client which image programs are on this computer.

        A missing program is a status, not an error.

        Returns
        -------
        programs : `list` [`dict`]
            Siril, GraXpert and StarNet, each with its download page.
        """
        return [
            {
                "name": program.name,
                "path": program.path,
                "is_found": program.is_found,
                "purpose": program.purpose,
                "download_url": program.download_url,
            }
            for program in read_outside_programs(self._config)
        ]

    def get_static_mounts(self) -> list[StaticMount]:
        """Tell a client which folders the backend serves and at which URL.

        Returns
        -------
        mounts : `list` [`dict`]
            ``{"root", "url_prefix"}`` items from `static_mounts`.
        """
        return static_mounts(self._config)
