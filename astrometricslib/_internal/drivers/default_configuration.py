"""Purpose: Keep the default observatory configuration in the settings file.

Description: The default configuration is one stored `ObservatoryConfiguration`
whose id the settings file keeps as ``[Observatory.Configuration]
default_configuration_id``. It fills in missing information (a frame with no
camera or focal length, a header with no camera, a plate-solve scale) and
says which stack the screens open on. It never chooses the stack of an
analysis run.

It is also the equipment that is on the telescope. The settings file names
the setup in use (or, without setups, the telescope and cameras in use), and
telescope control reads that. Saving a default therefore changes both, so
they cannot disagree.

This module also holds the camera-identity helpers the matching rules in
`astrometricslib.pipelines.shared.equipment` share, so that the settings
layer can read the default without importing the pipelines.
"""

import logging
from collections.abc import Callable
from typing import Any

from astrometricslib._internal.drivers.camera_profile_store import camera_identity
from astrometricslib._internal.drivers.observatory_configuration_store import ObservatoryConfigurationStore
from astrometricslib.foundation.camera_names import normalize_camera_name
from astrometricslib.foundation.errors import ConfigurationError, InvalidArgumentError
from astrometricslib.models.observatory_configuration import ObservatoryConfiguration

logger = logging.getLogger(__name__)

CameraIdentity = Callable[[str], str]
"""Turns a camera name into text that is the same for every spelling."""

DEFAULT_CONFIGURATION_SECTION = "Observatory.Configuration"
"""The settings section that holds the default configuration's id."""

DEFAULT_CONFIGURATION_KEY = "default_configuration_id"
"""The key, in `DEFAULT_CONFIGURATION_SECTION`, that holds the default's id."""


def camera_identities(configuration: ObservatoryConfiguration, identity: CameraIdentity) -> set[str]:
    """Give every identity of a configuration's main camera.

    Parameters
    ----------
    configuration : `ObservatoryConfiguration`
        The configuration.
    identity : `CameraIdentity`
        Reduces a camera name to its identity.

    Returns
    -------
    identities : `set` [`str`]
        The identity of the camera's name and of each alias.
    """
    return {identity(name) for name in (configuration.camera.name, *configuration.camera.aliases) if name}


def memoized_identity(config: Any) -> CameraIdentity:
    """Build a camera-identity function that remembers its answers.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings that hold the camera profiles.

    Returns
    -------
    identity : `CameraIdentity`
        `camera_identity` with a cache, for one pass over many frames.
    """
    known: dict[str, str] = {}

    def identity(camera_name: str) -> str:
        """Give the identity of one camera name.

        Parameters
        ----------
        camera_name : `str`
            The name.

        Returns
        -------
        identity : `str`
            Its identity, from the cache when it was asked before.
        """
        if camera_name not in known:
            try:
                known[camera_name] = camera_identity(camera_name, config)
            except ConfigurationError:
                # Settings without camera profiles still compare names,
                # ignoring case, spaces and punctuation.
                known[camera_name] = normalize_camera_name(camera_name)
        return known[camera_name]

    return identity


def _setting_text(config: Any, section: str, key: str) -> str:
    """Read one setting as text.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.
    section, key : `str`
        Where the setting is.

    Returns
    -------
    text : `str`
        The setting with spaces trimmed, or an empty string when it is
        unset or not text.
    """
    value = config.get_value(section, key)
    return value.strip() if isinstance(value, str) else ""


def get_default_configuration(
    store: ObservatoryConfigurationStore, config: Any
) -> ObservatoryConfiguration | None:
    """Read the default observatory configuration.

    Parameters
    ----------
    store : `ObservatoryConfigurationStore`
        The store.
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    configuration : `ObservatoryConfiguration` or `None`
        The default configuration, or `None` when none is set or the stored
        id names no stored configuration.
    """
    stored_id = _setting_text(config, DEFAULT_CONFIGURATION_SECTION, DEFAULT_CONFIGURATION_KEY)
    return store.get(stored_id) if stored_id else None


def get_configuration_in_use(
    store: ObservatoryConfigurationStore, config: Any
) -> ObservatoryConfiguration | None:
    """Read the default configuration, or the one with the equipment in use.

    A settings file names the setup in use from the start, but no default
    until one is chosen. Until then the stored configuration of that setup
    stands in for it, when exactly one fits.

    Parameters
    ----------
    store : `ObservatoryConfigurationStore`
        The store.
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    configuration : `ObservatoryConfiguration` or `None`
        The configuration, or `None` when none is set and none, or more
        than one, fits.
    """
    if _setting_text(config, DEFAULT_CONFIGURATION_SECTION, DEFAULT_CONFIGURATION_KEY):
        return get_default_configuration(store, config)
    setup = config.get_observatory_setups().active_setup()
    if setup is not None:
        camera_name, telescope_name = setup.camera_name, setup.optic_name
    else:
        camera_name = _setting_text(config, "Observatory.Camera", "default_primary_camera")
        telescope_name = _setting_text(config, "Observatory.Telescope", "active_telescope")
    wanted = normalize_camera_name(camera_name)
    fitting = [
        configuration
        for configuration in store.all()
        if configuration.telescope.name == telescope_name
        and wanted in camera_identities(configuration, normalize_camera_name)
    ]
    return fitting[0] if len(fitting) == 1 else None


def _equipment_in_use(config: Any, configuration: ObservatoryConfiguration) -> dict[str, dict[str, str]]:
    """Give the settings that put a configuration's equipment in use.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.
    configuration : `ObservatoryConfiguration`
        The configuration.

    Returns
    -------
    update : `dict` [`str`, `dict` [`str`, `str`]]
        Settings by section. Empty when the settings file does not list the
        equipment, such as a configuration made from old frames: the
        equipment in use then stays as it is.
    """
    known_cameras = {normalize_camera_name(camera.name): camera.id for camera in config.get_cameras()}
    camera_id = known_cameras.get(normalize_camera_name(configuration.camera.name))
    telescope = configuration.telescope
    if camera_id is None or telescope.id not in {known.id for known in config.get_telescopes()}:
        return {}
    guide_camera, guide_scope = configuration.guide_camera, configuration.guide_scope
    update = {
        "Observatory.Camera": {
            "default_primary_camera": camera_id,
            "default_guide_camera": (
                known_cameras.get(normalize_camera_name(guide_camera.name), guide_camera.name)
                if guide_camera is not None
                else ""
            ),
        },
        "Observatory.GuideScope": {"active_guide_scope": guide_scope.id if guide_scope is not None else ""},
    }
    setups = config.get_observatory_setups()
    if not setups.setups:
        return {**update, "Observatory.Telescope": {"active_telescope": telescope.id}}
    setup = setups.setup_for(configuration.camera.name, telescope.name, normalize_camera_name)
    return {**update, "Observatory.Setups": {"active": setup.name}} if setup is not None else {}


def set_default_configuration(
    store: ObservatoryConfigurationStore, config: Any, configuration: ObservatoryConfiguration
) -> None:
    """Record a stored configuration as the default and save the settings.

    Parameters
    ----------
    store : `ObservatoryConfigurationStore`
        The store.
    config : `AppConfiguration`
        The settings.
    configuration : `ObservatoryConfiguration`
        The configuration to make the default.

    Raises
    ------
    InvalidArgumentError
        If the configuration is not stored. Nothing is saved then.
    """
    if not configuration.id or store.get(configuration.id) is None:
        raise InvalidArgumentError(
            "Store the observatory configuration before making it the default.",
            details={"configuration_id": configuration.id},
        )
    config.update_config({
        DEFAULT_CONFIGURATION_SECTION: {DEFAULT_CONFIGURATION_KEY: configuration.id},
        **_equipment_in_use(config, configuration),
    })
    logger.info("Default observatory configuration set to %r (%s).", configuration.name, configuration.id)


def default_configuration(config: Any) -> ObservatoryConfiguration | None:
    """Read the default configuration from the settings alone.

    For code that has the settings but not the `Astrometrics` object.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    configuration : `ObservatoryConfiguration` or `None`
        The default configuration, or `None` when there is none.
    """
    if not _setting_text(config, DEFAULT_CONFIGURATION_SECTION, DEFAULT_CONFIGURATION_KEY):
        # Nothing names a default, so there is no need to open the store.
        return None
    return get_default_configuration(ObservatoryConfigurationStore(config), config)


def default_camera_name(config: Any) -> str | None:
    """Give the camera of the default configuration.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    camera_name : `str` or `None`
        The camera's name, or `None` when there is no default configuration.
    """
    configuration = default_configuration(config)
    return configuration.camera.name if configuration is not None else None
