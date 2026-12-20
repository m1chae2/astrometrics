"""Load, save, and expose access to the application configuration."""

import configparser
import contextlib
import logging
import math
import os
import shutil
import threading
import time
from collections.abc import Callable, Generator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import tomlkit

from astrometricslib.foundation.camera_names import normalize_camera_name
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.launch_identity import (
    LAUNCH_SECTION,
    LaunchIdentity,
    launch_identity_from_settings,
)
from astrometricslib.foundation.observatory_setups import ObservatorySetups, load_observatory_setups
from astrometricslib.foundation.observatory_site import ObservatorySite, load_observatory_site
from astrometricslib.foundation.paths import (
    config_directory,
    data_directory,
    resolve_library_setting,
    resolve_mounted_path,
    state_directory,
)
from astrometricslib.models.observatory_configuration import Camera, GuideScope, Telescope
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

if TYPE_CHECKING:
    from astrometricslib.foundation.config_schema import AppConfigSchema

_instance = None

# The two SIMBAD servers, Strasbourg (CDS) and its Harvard mirror, which hold
# the same database. `[Catalogs] simbad_preferred_server` must be one of them.
SIMBAD_SERVER_CHOICES = ("simbad.cds.unistra.fr", "simbad.harvard.edu")
DEFAULT_SIMBAD_SERVER = "simbad.harvard.edu"

# The two VizieR servers, Strasbourg (CDS) and its Harvard mirror, which hold
# the same catalogs. `[Catalogs] vizier_preferred_server` must be one of them.
# astroquery takes the host name as `Vizier(vizier_server=...)`.
VIZIER_SERVER_CHOICES = ("vizier.cds.unistra.fr", "vizier.cfa.harvard.edu")
DEFAULT_VIZIER_SERVER = "vizier.cfa.harvard.edu"

# Defaults of the processing settings below. Each is a `TunedParameter`
# whose value comes from the config file; the default is used when the
# file has none. The getters of `AppConfiguration` read them.

REJECTION_SIGMA_LOW = TunedParameter(
    name="stacking.rejection_sigma_low",
    default=3.0,
    unit="× standard deviation",
    description="Low pixel rejection limit of a stack in fixed mode.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.PROCESSING_SETTING,
    register_entry="STK-09",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 81", "M 13", "NGC 2403"),
    config_key=("Processing.Siril", "rejection_sigma_low"),
)
REJECTION_SIGMA_HIGH = TunedParameter(
    name="stacking.rejection_sigma_high",
    default=3.0,
    unit="× standard deviation",
    description="High pixel rejection limit of a stack in fixed mode.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.PROCESSING_SETTING,
    register_entry="STK-09",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 81", "M 13", "NGC 2403"),
    config_key=("Processing.Siril", "rejection_sigma_high"),
)
STACK_REJECTION_SIGMA_FLOOR = TunedParameter(
    name="stacking.stack_rejection_sigma_floor",
    default=2.5,
    unit="× standard deviation",
    description="Smallest high rejection limit adaptive mode may use.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.PROCESSING_SETTING,
    register_entry="STK-08",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("unit tests only",),
    config_key=("Processing.Siril", "stack_rejection_sigma_floor"),
)
STACK_REJECTION_LOW_EXTRA_SIGMA = TunedParameter(
    name="stacking.stack_rejection_low_extra_sigma",
    default=0.5,
    unit="× standard deviation",
    description="How much looser the low rejection limit is than the high one in adaptive mode.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.PROCESSING_SETTING,
    register_entry="STK-08",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("unit tests only",),
    config_key=("Processing.Siril", "stack_rejection_low_extra_sigma"),
)
EXPOSURE_GROUP_GAIN_TOLERANCE = TunedParameter(
    name="stacking.exposure_group_gain_tolerance",
    default=0.05,
    unit="fraction of the scale",
    description="How far the faint and bright star ratios of a group may differ from its brightness scale.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.PROCESSING_SETTING,
    equipment=frozenset({EquipmentKind.CAMERA}),
    register_entry="STK-20",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 51", "M 27", "Vega", "Aldebaran", "Mirfak"),
    config_key=("Processing.Siril", "exposure_group_gain_tolerance"),
)
MINIMUM_CALIBRATION_FRAMES = TunedParameter(
    name="stacking.minimum_calibration_frames",
    default=3,
    unit="frames",
    description="Fewest frames in a master calibration frame before the stack is flagged.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.PROCESSING_SETTING,
    equipment=frozenset({EquipmentKind.CAMERA}),
    register_entry="STK-D01",
    config_key=("Processing.Siril", "minimum_calibration_frames"),
)
COSMIC_CLARITY_DENOISE_STRENGTH = TunedParameter(
    name="stacking.cosmic_clarity_denoise_strength",
    default=0.5,
    unit="fraction (0 to 1)",
    description="How strongly Cosmic Clarity removes noise from the stack preview.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.PROCESSING_SETTING,
    register_entry="STK-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("NGC 7331", "M 31", "M 13"),
    config_key=("Processing.CosmicClarity", "denoise_strength"),
)
PREVIEW_COLOR_DENOISE_STRENGTH = TunedParameter(
    name="stacking.preview_color_denoise_strength",
    default=0.3,
    unit="fraction (0 to 1)",
    description="How strongly Cosmic Clarity removes color speckle from a color stack's preview.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.PROCESSING_SETTING,
    register_entry="STK-D81",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 6992",),
    config_key=("Processing.CosmicClarity", "color_denoise_strength"),
)
MAXIMUM_IDENTIFIED_STARS = TunedParameter(
    name="astrometry.maximum_identified_stars",
    default=500,
    unit="stars",
    description="Most detected stars matched against the catalog in one image; 0 means no limit.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.PROCESSING_SETTING,
    register_entry="AST-D08",
    config_key=("Processing.Astrometry", "maximum_identified_stars"),
)

_UNSET = object()
_MISSING = object()

# How often, at most, a config file is checked for changes, in seconds. A
# check is one `stat` call, so this keeps even a tight loop of settings reads
# cheap, while an edit still reaches a running process within a second.
CONFIG_RECHECK_SECONDS = 1.0

# The settings file's name, in ~/.config/astrometrics.
CONFIG_FILE_NAME = "astrometrics.config.toml"

reload_logger = logging.getLogger(__name__)

# Writers of the config file take turns. The thread lock keeps two threads of
# one process apart, and the file lock (a lock file beside the config) keeps
# two processes apart. The thread lock is re-entrant so that a caller can hold
# the lock across a whole read-modify-write (`AppConfiguration.write_lock`)
# and `save_configuration` can take it again inside.
_CONFIG_WRITE_THREAD_LOCK = threading.RLock()
_config_write_depth = 0


class _TomlSectionedConfig:
    """A configparser-compatible view over a flat-sectioned TOML document.

    Every section is stored as a single top-level TOML table keyed by its
    full historical dotted name (e.g. ``"Observatory.Camera.Nikon D5300"``)
    rather than as real nested TOML tables, so every accessor on
    `AppConfiguration` written against `configparser`'s flat-section model
    keeps working unchanged -- this class only swaps what parses/writes the
    file on disk. Plain values are stored and returned as strings, matching
    `configparser`'s own everything-is-a-string behavior, so existing
    `float()`/`int()`/`.lower()` conversions elsewhere keep working. Inline
    tables (used by camera profile fields such as `clip_ceiling_adu`) are
    the one exception: they come back as `tomlkit`'s own dict-like objects
    with real, native types, since those are read by a purpose-built loader
    (`camera_profile_store.py`), not by these generic string-based getters.
    """

    def __init__(self, after_reload: Callable[[], None] | None = None) -> None:
        """Start with an empty TOML document.

        Parameters
        ----------
        after_reload : `Callable`, optional
            Called after the file was read again because it changed on disk,
            so the owner can put back anything the file does not hold, such
            as default values.
        """
        self._document: tomlkit.TOMLDocument = tomlkit.document()
        self._after_reload = after_reload
        self._watched_path: str | None = None
        self._watched_encoding = "utf-8"
        self._watching = False
        self._seen_modified_time: int | None = None
        self._next_check_time = 0.0
        self._reload_lock = threading.Lock()
        # Items already looked up, by (section, key). Looking one up in the
        # TOML document is slow (the document turns each section name into a
        # key object every time), and tuned parameters are read millions of
        # times in a run. The cache is emptied whenever the document changes.
        self._item_cache: dict[tuple[str, str], object] = {}
        self._item_cache_lock = threading.Lock()

    def _clear_item_cache(self) -> None:
        """Forget the looked-up items; call it after the document changes."""
        with self._item_cache_lock:
            self._item_cache.clear()

    def _item(self, section: str, key: str) -> object:
        """Return the stored item of `section`'s `key`, looked up once.

        Parameters
        ----------
        section : `str`
            The section's full flat name.
        key : `str`
            The key.

        Returns
        -------
        item : `object`
            The stored TOML item.

        Raises
        ------
        KeyError
            If `section` or `key` does not exist.
        """
        cache_key = (section, key)
        item = self._item_cache.get(cache_key, _UNSET)
        if item is _UNSET:
            with self._item_cache_lock:
                try:
                    item = self._document[section][key]
                except KeyError:
                    item = _MISSING
                self._item_cache[cache_key] = item
        if item is _MISSING:
            raise KeyError(key)
        return item

    def raw_value(self, section: str, key: str) -> object:
        """Return `section`'s `key` as stored (not as text), or `None`.

        Parameters
        ----------
        section : `str`
            The section's full flat name.
        key : `str`
            The key.

        Returns
        -------
        item : `object` or `None`
            The stored TOML item, or `None` when the section or key is
            missing.
        """
        self._reload_if_file_changed()
        try:
            return self._item(section, key)
        except KeyError:
            return None

    def read(self, path: str, encoding: str = "utf-8") -> list[str]:
        """Parse a TOML file into this config, `configparser.read`-style.

        The file is remembered, and once `watch_for_changes` has been called,
        later reads of this config re-read it if it changes on disk (see
        `_reload_if_file_changed`).

        Returns
        -------
        read_paths : `list` [`str`]
            `[path]` if the file was read successfully, `[]` otherwise.
        """
        try:
            text = Path(path).read_text(encoding=encoding)
        except OSError:
            return []
        self._document = tomlkit.parse(text)
        self._clear_item_cache()
        self._watched_path = path
        self._watched_encoding = encoding
        self.note_file_written()
        return [path]

    def watch_for_changes(self) -> None:
        """Start re-reading the file whenever it changes on disk.

        Off by default, so a config object only follows its file when it is
        told to. The backend and the MCP server turn it on, so an edit
        reaches them without a restart. Tests leave it off, so a settings
        file changed by one test cannot reach another.
        """
        self._watching = True
        self.note_file_written()

    def note_file_written(self) -> None:
        """Record the file's current modification time as already loaded.

        Called after this config reads or writes the file itself, so its own
        save is not mistaken for an edit made by someone else.
        """
        if self._watched_path is None:
            return
        try:
            self._seen_modified_time = os.stat(self._watched_path).st_mtime_ns
        except OSError:
            self._seen_modified_time = None

    def _reload_if_file_changed(self) -> None:
        """Read the file again if it changed since it was last read.

        Lets a running process pick up a settings edit without a restart, once
        `watch_for_changes` has been called. It checks at most once per
        `CONFIG_RECHECK_SECONDS`. A file that cannot
        be read or parsed, such as one caught half written, is skipped with a
        warning and the settings already loaded stay in use; the change is
        tried again when the file changes next. The edit replaces the values
        in place, so every holder of this config sees it.
        """
        if not self._watching or self._watched_path is None:
            return
        now = time.perf_counter()
        if now < self._next_check_time:
            return
        self._next_check_time = now + CONFIG_RECHECK_SECONDS
        try:
            modified_time = os.stat(self._watched_path).st_mtime_ns
        except OSError:
            return
        if modified_time == self._seen_modified_time:
            return
        with self._reload_lock:
            if modified_time == self._seen_modified_time:
                return
            self._seen_modified_time = modified_time
            try:
                text = Path(self._watched_path).read_text(encoding=self._watched_encoding)
                document = tomlkit.parse(text)
            except (OSError, ValueError) as error:
                reload_logger.warning(
                    "The configuration file '%s' changed but could not be read (%s). "
                    "The settings already loaded stay in use.",
                    self._watched_path,
                    error,
                )
                return
            self._document = document
            self._clear_item_cache()
            reload_logger.info("Reloaded the configuration from '%s' after it changed.", self._watched_path)
        if self._after_reload is not None:
            self._after_reload()

    def write(self, fileobj) -> None:  # ruff: ignore[missing-type-function-argument]
        """Serialize this config to `fileobj`, keeping comments/formatting."""
        fileobj.write(tomlkit.dumps(self._document))

    def read_string(self, text: str) -> None:
        """Parse TOML text into this config, `configparser`-style."""
        self._document = tomlkit.parse(text)
        self._clear_item_cache()

    def sections(self) -> list[str]:
        """Return every section's full flat name.

        Returns
        -------
        section_names : `list` [`str`]
            Every top-level section name, in document order.
        """
        self._reload_if_file_changed()
        return list(self._document.keys())

    def has_section(self, section: str) -> bool:
        """Return whether `section` exists.

        Returns
        -------
        exists : `bool`
            `True` if `section` is present.
        """
        self._reload_if_file_changed()
        return section in self._document

    def add_section(self, section: str) -> None:
        """Add an empty section named `section`."""
        self._document[section] = tomlkit.table()
        self._clear_item_cache()

    def set(self, section: str, key: str, value: object) -> None:
        """Set `key` within `section` to `str(value)`."""
        self._document[section][key] = str(value)
        self._clear_item_cache()

    def set_item(self, section: str, key: str, item: object) -> None:
        """Set `key` within `section` to a native TOML item, not text.

        `set` always stores text. Some settings are real TOML structures,
        such as the array of inline tables a camera profile keeps its
        per-setting gain and read noise in. This stores such an item as given.

        Parameters
        ----------
        section : `str`
            The section's full flat name. It must exist.
        key : `str`
            The key to set. An existing key keeps its place in the file.
        item : `object`
            A `tomlkit` item, or a plain value `tomlkit` can convert.
        """
        self._document[section][key] = item
        self._clear_item_cache()

    def remove_key(self, section: str, key: str) -> None:
        """Delete `key` from `section`, doing nothing if it is not there.

        Parameters
        ----------
        section : `str`
            The section's full flat name. It must exist.
        key : `str`
            The key to delete.
        """
        table = self._document[section]
        if key in table:
            del table[key]
        self._clear_item_cache()

    def get(self, section: str, key: str, fallback: object = _UNSET) -> object:
        """Return `section`'s `key`, `configparser.get`-style.

        Returns
        -------
        value : `Any`
            The stored value, stringified, or `fallback` if `section`/`key`
            does not exist and `fallback` was given.

        Raises
        ------
        KeyError
            If `section`/`key` does not exist and no `fallback` was given.
        """
        self._reload_if_file_changed()
        try:
            return str(self._item(section, key))
        except KeyError:
            if fallback is _UNSET:
                raise
            return fallback

    def getboolean(self, section: str, key: str, fallback: object = _UNSET) -> object:
        """Return `section`'s `key` as a bool, `configparser.getboolean`-style.

        Returns
        -------
        value : `bool` or `Any`
            The stored value interpreted as a bool, or `fallback` if
            `section`/`key` does not exist and `fallback` was given.

        Raises
        ------
        KeyError
            If `section`/`key` does not exist and no `fallback` was given.
        """
        self._reload_if_file_changed()
        try:
            raw = self._item(section, key)
        except KeyError:
            if fallback is _UNSET:
                raise
            return fallback
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("true", "1", "yes", "on")

    def __contains__(self, section: str) -> bool:
        """Return whether `section` exists.

        Returns
        -------
        exists : `bool`
            `True` if `section` is present.
        """
        self._reload_if_file_changed()
        return section in self._document

    def __getitem__(self, section: str) -> object:
        """Return `section`'s table.

        Returns
        -------
        table : `Any`
            The section's underlying TOML table.
        """
        self._reload_if_file_changed()
        # The caller may change the table it gets, so forget looked-up items.
        self._clear_item_cache()
        return self._document[section]


def get_configuration() -> AppConfiguration:
    """Return a singleton instance of the AppConfiguration.

    Ensures the config is only loaded from disk once.

    Returns
    -------
    configuration : `AppConfiguration`
        The process-wide singleton configuration instance.
    """
    global _instance
    if _instance is None:
        _instance = AppConfiguration()
    return _instance


def find_config_file() -> Path:
    """Find the settings file, ``astrometrics.config.toml``.

    It is the path in ``ASTROMETRICS_CONFIG_PATH`` (or
    ``ASTROMETRICS_CONFIG``) when one is set, whether or not the file exists
    yet, and otherwise the file in the user's settings folder,
    ``~/.config/astrometrics``. When that file does not exist yet, the first
    save creates it there.

    Returns
    -------
    config_path : `Path`
        The settings file, existing or not.
    """
    env_path = os.getenv("ASTROMETRICS_CONFIG_PATH") or os.getenv("ASTROMETRICS_CONFIG")
    if env_path:
        # Used even if it does not exist yet, so a save creates it there.
        return Path(env_path)

    return Path(config_directory()) / CONFIG_FILE_NAME


class AppConfiguration:
    """Load and save the configuration of the app.

    Uses pathlib for robust cross-platform path management.
    """

    def __init__(self) -> None:
        # Get the directory of the current script
        self.base_dir = Path(__file__).parent.absolute()
        self.app_config = _TomlSectionedConfig(after_reload=self._populate_defaults)
        self.config_file_path: Path | None = None
        self.load_configuration()

    def _find_config_file(self) -> Path:
        """Find the settings file; see `find_config_file`.

        Returns
        -------
        config_path : `Path`
            The resolved configuration file path, existing or not.
        """
        return find_config_file()

    def watch_for_changes(self) -> None:
        """Pick up edits to the config file without a restart.

        Settings are then re-read from the file when it changes, at most once
        a second, in place, so everything holding this configuration sees the
        new values. Off by default: the backend and the MCP server turn it
        on, and tests do not.
        """
        self.app_config.watch_for_changes()

    @contextlib.contextmanager
    def write_lock(self) -> Generator[None]:
        """Hold the config file's write lock, in this thread and process.

        Take it around a whole read-modify-write of the file, such as adding
        a camera profile entry: other writers wait, so none of them can save
        a version made before this one finished. `save_configuration` takes
        the same lock and may be called inside the block.

        Yields
        ------
        None
            Control, while the lock is held.
        """
        global _config_write_depth
        # Imported here: the storage package imports this module.
        from astrometricslib.foundation.storage.process_locks import file_lock

        path = Path(self.config_file_path or self._find_config_file())
        with _CONFIG_WRITE_THREAD_LOCK:
            if _config_write_depth > 0:
                _config_write_depth += 1
                try:
                    yield
                finally:
                    _config_write_depth -= 1
                return
            with file_lock(str(path.with_name(f"{path.name}.lock")), blocking=True):
                _config_write_depth = 1
                try:
                    yield
                finally:
                    _config_write_depth = 0

    def save_configuration(self) -> None:
        """Save the current config to the resolved astrometrics config file.

        The text is written to a temporary file beside the config, flushed to
        disk, and moved over the config with `os.replace`. The move is atomic,
        so a crash or a second reader never sees a half-written file, and the
        old file stays whole until the new one is complete. The write holds
        `write_lock`.
        """
        path = self.config_file_path or self._find_config_file()
        if os.getenv("ASTROMETRICS_TESTING") == "1" and not (
            os.getenv("ASTROMETRICS_CONFIG_PATH") or os.getenv("ASTROMETRICS_CONFIG")
        ):
            # Guard against writing to repository production config
            # during testing.
            return
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        temporary_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with self.write_lock():
            try:
                with open(temporary_path, "w", encoding="utf-8") as configfile:
                    self.app_config.write(configfile)
                    configfile.flush()
                    os.fsync(configfile.fileno())
                if Path(path).is_file():
                    shutil.copymode(path, temporary_path)
                os.replace(temporary_path, path)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(temporary_path)
        self.app_config.note_file_written()

    def _populate_defaults(self) -> None:
        """Populate the config with sensible defaults if it's empty."""
        defaults = {
            "Image Library": {
                # Empty means the user's data folder:
                # ~/.local/share/astrometrics on Linux,
                # %LOCALAPPDATA%\astrometrics on Windows.
                "path": "",
            },
            "Observatory.Telescope": {
                "hostname": "localhost",
                "indi_port": "7624",
                "focal_length_mm": "0.0",
                "focal_ratio": "0.0",
                "remote_pictures_path": "/home/stellarmate/Pictures",
            },
            "Observatory.Camera": {"models": "Unknown"},
            "Observatory.Constraints": {"min_altitude": "0.0", "max_altitude": "90.0"},
            "Processing.Siril": {
                # The -cli entry point, matching the config template.
                # Plain "siril" is the GUI build: it needs a display
                # connection and so fails in headless pipe mode, which is how
                # every stack runs. This default is what a configuration
                # written before [Processing.Siril] existed falls back to, so
                # it has to be the working value, not the historical one.
                "siril_executable": "siril-cli",
                "rejection_sigma_mode": "adaptive",
                "rejection_sigma_low": str(REJECTION_SIGMA_LOW.default),
                "rejection_sigma_high": str(REJECTION_SIGMA_HIGH.default),
                "stack_rejection_sigma_floor": str(STACK_REJECTION_SIGMA_FLOOR.default),
                "stack_rejection_low_extra_sigma": str(STACK_REJECTION_LOW_EXTRA_SIGMA.default),
                "filter_wfwhm_percentile": "",
                "filter_round_percentile": "",
                # Blank, matching the config template: -weight= needs
                # a newer Siril than the default apt install provides, and a
                # default that breaks the default install is not a default.
                "stack_weight": "",
                "generate_rejmap": "true",
                "exposure_group_gain_tolerance": str(EXPOSURE_GROUP_GAIN_TOLERANCE.default),
                "minimum_calibration_frames": str(MINIMUM_CALIBRATION_FRAMES.default),
                "background_homogeneity_check_enabled": "true",
                "set_aside_bad_frames_enabled": "true",
                "preview_star_tone_enabled": "true",
                "preview_remove_green_noise_enabled": "true",
                "preview_color_from_other_stack_enabled": "true",
                "preview_star_width_match_enabled": "true",
                "preview_colour_calibration_enabled": "true",
                "preview_colour_calibration_method": "pcc",
                "keep_previous_stack_enabled": "true",
                "trim_noisy_stack_edges_enabled": "true",
                "skip_unchanged_stacks_enabled": "true",
                # Five minutes: the flat-to-light match read 16 flats and 24
                # lights in 6 to 30 s from local disk, so this is
                # ten times the slowest local run, for a slow network mount.
                "flat_match_time_limit_seconds": "300",
                "auto_open_gui": "false",
            },
            # Harvard first: the Strasbourg server was down for days and each
            # start waited out a 30 s timeout before trying the mirror.
            "Catalogs": {
                # Off: with the offline catalogs on the disk, an analysis names
                # stars and objects from them and from stored SIMBAD answers.
                "ask_simbad_online": "false",
                "simbad_preferred_server": DEFAULT_SIMBAD_SERVER,
                "vizier_preferred_server": DEFAULT_VIZIER_SERVER,
            },
            # Days to keep log lines in the logs database; 0 keeps them
            # forever. Warnings and errors are kept longer, since they are
            # the lines a later look back at a night needs.
            "Logs": {"retention_days": "30", "warning_retention_days": "180"},
            "Processing": {
                # Off: the user wants nothing to download until they allow it.
                "prefetch_frames": "false",
                # Matches the rclone mount's --transfers 4. Not tuned.
                "prefetch_workers": "4",
            },
            # Blank: no gradient removal. Stack previews are then stretched
            # without it. See get_graxpert_executable.
            "Processing.GraXpert": {"graxpert_executable": ""},
            # Blank: no denoising. See get_cosmic_clarity_denoise_executable.
            "Processing.CosmicClarity": {
                "denoise_executable": "",
                "denoise_enabled": "true",
                "denoise_strength": str(COSMIC_CLARITY_DENOISE_STRENGTH.default),
                "color_denoise_strength": str(PREVIEW_COLOR_DENOISE_STRENGTH.default),
            },
            # 500; see get_maximum_identified_stars for why this isn't 0
            # (unlimited) despite that having been this setting's first
            # default.
            "Processing.Astrometry": {"maximum_identified_stars": str(MAXIMUM_IDENTIFIED_STARS.default)},
        }
        for section, values in defaults.items():
            if section not in self.app_config:
                self.app_config.add_section(section)
            for key, value in values.items():
                if key not in self.app_config[section]:
                    self.app_config.set(section, key, value)

    def load_configuration(self) -> None:
        """Load the configuration from the best available candidate.

        Creates one with defaults if missing.
        """
        path = self._find_config_file()
        self.config_file_path = path

        import logging

        logger = logging.getLogger(__name__)

        if path.is_file():
            if self.app_config.read(str(path), encoding="utf-8"):
                logger.info("Loaded configuration from: %s", path)
                self._populate_defaults()
            else:
                logger.warning("Failed to read configuration from: %s. Using defaults.", path)
                self._populate_defaults()
                self.save_configuration()
        else:
            logger.warning("Configuration file not found at %s. Creating with defaults.", path)
            self._populate_defaults()
            self.save_configuration()

    def get_siril_executable(self) -> str | None:
        """Retrieve the Siril executable path from the configuration.

        Returns
        -------
        executable_path : `str` or `None`
            Path or command name for the Siril executable.
        """
        # Special case: check Processing.Siril first, then Image Library
        val = self.app_config.get("Processing.Siril", "siril_executable", fallback=None)
        if val is not None:
            return val
        return self.app_config.get("Image Library", "siril_executable", fallback=None)

    def get_graxpert_executable(self) -> str | None:
        """Retrieve the command that starts GraXpert, if one is set.

        GraXpert removes the sky gradient from a stack before its preview
        picture is stretched. A blank setting turns that step off.

        Returns
        -------
        executable : `str` or `None`
            The command (a path, or a command with arguments), or `None` if
            the setting is blank or missing.
        """
        return self.get_value("Processing.GraXpert", "graxpert_executable", fallback="") or None

    def get_cosmic_clarity_denoise_executable(self) -> str | None:
        """Retrieve the path of Cosmic Clarity's denoise program, if set.

        Cosmic Clarity (SetiAstro) removes noise with an AI model. It runs on
        the stretched copy of a stack, after the sky gradient is removed and
        the stretch is applied, and before that copy is saved as the preview
        picture. A blank setting turns the step off.

        Returns
        -------
        executable : `str` or `None`
            The path of ``SetiAstroCosmicClarity_denoise``, or `None` if the
            setting is blank or missing. The program works in the ``input``
            and ``output`` folders next to it.
        """
        if not self.get_cosmic_clarity_denoise_enabled():
            return None
        return self.get_cosmic_clarity_denoise_path()

    def get_cosmic_clarity_denoise_path(self) -> str | None:
        """Retrieve the path of Cosmic Clarity's denoise program, on or off.

        The path is kept apart from the on/off switch so the denoise can be
        switched off in the settings and still be turned on for a single
        preview run (see `get_cosmic_clarity_denoise_enabled`).

        Returns
        -------
        path : `str` or `None`
            The path of ``SetiAstroCosmicClarity_denoise``, or `None` if the
            setting is blank or missing.
        """
        return self.get_value("Processing.CosmicClarity", "denoise_executable", fallback="") or None

    def get_cosmic_clarity_denoise_enabled(self) -> bool:
        """Return whether previews are denoised by default.

        A single preview run can still turn the denoise on or off, whatever
        this says (see `PreviewSettings`).

        Returns
        -------
        enabled : `bool`
            `True` (the default) if Cosmic Clarity runs on previews whenever
            its path is set.
        """
        raw = self.get_value("Processing.CosmicClarity", "denoise_enabled", fallback="true")
        return str(raw).strip().lower() in ("true", "1", "yes", "on")

    def get_cosmic_clarity_denoise_strength(self) -> float:
        """Return how strongly Cosmic Clarity removes noise, from 0 to 1.

        Returns
        -------
        strength : `float`
            The configured strength, kept between 0 and 1. A missing or
            unreadable setting gives 0.5. On the NGC 7331 and M 31 stacks,
            0.5 halved the sky noise without widening stars; 0.7 smeared
            the diffuse galaxy NGC 7320 more. Strength 0.9 smeared Stephan's
            Quintet. The denoise runs after the stretch.
        """
        raw = self.get_value(
            "Processing.CosmicClarity",
            "denoise_strength",
            fallback=str(COSMIC_CLARITY_DENOISE_STRENGTH.default),
        )
        try:
            return min(1.0, max(0.0, float(raw)))
        except TypeError, ValueError:
            return float(COSMIC_CLARITY_DENOISE_STRENGTH.default)

    def get_preview_color_denoise_strength(self) -> float:
        """Return how strongly Cosmic Clarity smooths color speckle (0 to 1).

        Only a color stack, such as one from the Nikon DSLR, uses it. A
        single-channel stack has no color to smooth.

        Returns
        -------
        strength : `float`
            The configured strength, kept between 0 and 1. A missing or
            unreadable setting gives 0.3. On one Nikon stack, 0.3 more than
            halved the red-minus-blue speckle in the sky and kept about 85
            percent of the stars' color; 0.5 turned the stars gray.
        """
        raw = self.get_value(
            "Processing.CosmicClarity",
            "color_denoise_strength",
            fallback=str(PREVIEW_COLOR_DENOISE_STRENGTH.default),
        )
        try:
            return min(1.0, max(0.0, float(raw)))
        except TypeError, ValueError:
            return float(PREVIEW_COLOR_DENOISE_STRENGTH.default)

    def get_stack_rejection_sigma_mode(self) -> str:
        """Return the configured stack-time pixel rejection sigma mode.

        Either "adaptive" (Chauvenet's criterion, scaled to frame count)
        or "fixed". Adaptive is the default. rejection_threshold_analysis.py
        sweeps against M 81, M 13, and NGC 2403 (40 or more frames each)
        measured no difference in stacked-image FWHM between sigma=2.5 and
        sigma=3.0, so a lower, frame-count-derived Chauvenet sigma (see
        utilities/rejection_thresholds.py) costs no measurable sharpness
        at those frame counts. Those sweeps did not include stacks of 5 to 15
        frames. For those, the floor and the looser low bound
        (get_stack_rejection_sigma_floor() and
        get_stack_rejection_low_extra_sigma()) rest on the simulation in
        scripts/rejection_small_n_check.py, not on a sharpness measurement.
        "fixed" falls back to get_stack_rejection_sigma()'s configured
        constant for callers that want the old fixed-sigma behavior.

        Returns
        -------
        mode : `str`
            Either ``"adaptive"`` or ``"fixed"``.
        """
        val = self.get_value("Processing.Siril", "rejection_sigma_mode", fallback="adaptive")
        return str(val).lower()

    def get_stack_rejection_sigma(self) -> tuple[float, float]:
        """Return the configured (sigma_low, sigma_high) rejection pair.

        This fixed pair is only used when get_stack_rejection_sigma_mode()
        is "fixed", or as an explicit rejection_override passed by a
        caller -- adaptive mode computes its own sigma from frame count
        instead of reading this value.

        Returns
        -------
        sigma_pair : `tuple` [`float`, `float`]
            The configured ``(sigma_low, sigma_high)`` pair.
        """
        low = self.get_value(
            "Processing.Siril", "rejection_sigma_low", fallback=str(REJECTION_SIGMA_LOW.default)
        )
        high = self.get_value(
            "Processing.Siril", "rejection_sigma_high", fallback=str(REJECTION_SIGMA_HIGH.default)
        )
        return (float(low), float(high))

    def get_stack_rejection_sigma_floor(self) -> float:
        """Return the smallest high rejection limit adaptive mode may use.

        Adaptive mode (Chauvenet's criterion) gives 1.64 standard deviations
        for 5 frames and 1.86 for 8. The stacker estimates the spread of each
        pixel from those few values, and the estimate is noisy, so limits that
        tight throw out good values. In a simulation of pure noise
        (scripts/rejection_small_n_check.py), 7.4% of the samples of 5-frame
        pixels were rejected at 1.64 and 3.0% at 2.5. The floor stops the
        limit from dropping below this value. For 40 frames the Chauvenet
        limit is already 2.5, so the floor changes nothing there.

        Returns
        -------
        floor : `float`
            The configured floor, in standard deviations. An entry that is not
            a number above zero gives the default, 2.5.
        """
        raw = self.get_value(
            "Processing.Siril",
            "stack_rejection_sigma_floor",
            fallback=str(STACK_REJECTION_SIGMA_FLOOR.default),
        )
        try:
            floor = float(str(raw).strip())
        except TypeError, ValueError:
            return float(STACK_REJECTION_SIGMA_FLOOR.default)
        return floor if math.isfinite(floor) and floor > 0 else float(STACK_REJECTION_SIGMA_FLOOR.default)

    def get_stack_rejection_low_extra_sigma(self) -> float:
        """Return how much looser the low rejection limit is than the high one.

        Adaptive mode sets the low limit to the high limit plus this amount.
        Satellite trails, cosmic ray hits and hot pixels are brighter than the
        true value, so they fall above the middle value and the high limit
        has to catch them. Values far below the middle value are rare, so a
        looser low limit removes fewer good values at no cost to that
        cleanup. Use 0 for equal limits.

        Returns
        -------
        extra : `float`
            The configured amount, in standard deviations, at least 0. An
            entry that is not a number gives the default, 0.5.
        """
        raw = self.get_value(
            "Processing.Siril",
            "stack_rejection_low_extra_sigma",
            fallback=str(STACK_REJECTION_LOW_EXTRA_SIGMA.default),
        )
        try:
            extra = float(str(raw).strip())
        except TypeError, ValueError:
            return float(STACK_REJECTION_LOW_EXTRA_SIGMA.default)
        return max(0.0, extra) if math.isfinite(extra) else float(STACK_REJECTION_LOW_EXTRA_SIGMA.default)

    def get_stack_filter_wfwhm_percentile(self) -> str | None:
        """Return the configured -filter-wfwhm value, or None if disabled.

        Returns
        -------
        percentile : `str` or `None`
            The configured percentile, or `None` if disabled.
        """
        return self.get_value("Processing.Siril", "filter_wfwhm_percentile", fallback="") or None

    def get_stack_filter_round_percentile(self) -> str | None:
        """Return the configured -filter-round value, or None if disabled.

        Returns
        -------
        percentile : `str` or `None`
            The configured percentile, or `None` if disabled.
        """
        return self.get_value("Processing.Siril", "filter_round_percentile", fallback="") or None

    def get_stack_weight(self) -> str | None:
        """Return the configured Siril -weight= mode, or None if disabled.

        Returns
        -------
        weight_mode : `str` or `None`
            The configured weight mode, or `None` if disabled.
        """
        return self.get_value("Processing.Siril", "stack_weight", fallback="") or None

    def get_minimum_calibration_frames(self) -> int:
        """Return the fewest frames a master calibration frame needs.

        A master bias, dark or flat is the combination of several frames. The
        combination averages out each frame's random noise, and the stacker
        throws out pixel values that sit far from the rest (outliers, such as
        cosmic ray hits). Both need several frames. With one frame, the master
        keeps that frame's noise and its cosmic ray hits. With two, an outlier
        cannot be told from a good value. Three is the smallest count where
        the middle value can outvote one bad frame.

        A master built from fewer frames is still built, and the stack is
        flagged (see `calibration_count_flags` in
        `siril/stacking/script_builders.py`).

        Returns
        -------
        minimum : `int`
            The configured count, at least 1. An entry that is not a whole
            number gives the default, 3.
        """
        raw = self.get_value(
            "Processing.Siril", "minimum_calibration_frames", fallback=str(MINIMUM_CALIBRATION_FRAMES.default)
        )
        try:
            return max(1, int(str(raw).strip()))
        except TypeError, ValueError:
            return int(MINIMUM_CALIBRATION_FRAMES.default)

    def get_exposure_group_gain_tolerance(self) -> float:
        """Return how far two brightness ratios may differ.

        A group is dropped from the combined image when they differ by more
        than this.

        When a stack is made from several exposure lengths, each group is put
        on the brightness scale of a reference group. The scale is the median
        flux ratio of isolated stars (the median pixel ratio when the field
        has too few stars). The ratio is also taken over the faintest and over
        the brightest quarter of the stars (a check). All three agree when the
        camera is linear. When the bright end of a group is compressed (near
        full well) or clipped, they differ. If either quarter's ratio is
        farther from the scale than this setting, as a fraction of the scale,
        the group is left out of the combined image and the
        "exposure_group_linearity" gate fails.

        Returns
        -------
        tolerance : `float`
            The allowed fractional difference, for example 0.05 for 5%. An
            entry that is not a number, or is not above zero, gives the
            default, 0.05.
        """
        raw = self.get_value(
            "Processing.Siril",
            "exposure_group_gain_tolerance",
            fallback=str(EXPOSURE_GROUP_GAIN_TOLERANCE.default),
        )
        try:
            tolerance = float(raw)
        except TypeError, ValueError:
            return float(EXPOSURE_GROUP_GAIN_TOLERANCE.default)
        return (
            tolerance
            if math.isfinite(tolerance) and tolerance > 0
            else float(EXPOSURE_GROUP_GAIN_TOLERANCE.default)
        )

    def get_stack_generate_rejmap(self) -> bool:
        """Return whether Siril should generate a rejection map (-rejmap).

        Returns
        -------
        generate_rejmap : `bool`
            `True` if a rejection map should be generated.
        """
        val = self.get_value("Processing.Siril", "generate_rejmap", fallback="true")
        return str(val).lower() == "true"

    def get_background_homogeneity_check_enabled(self) -> bool:
        """Return whether the per-frame background-homogeneity check runs.

        Reads and computes sigma-clipped background stats for every input
        frame (~1.4s/frame measured against real ZWO ASI 533MM Pro FITS
        data), so this adds real, bounded overhead per stack (e.g. ~100s
        for a 70-frame session) on top of the stacking job itself.
        Defaults on since it's what caught the real NGC 2403 cloud event
        that rejection-fraction and gain/calibration checks all missed,
        but exposed as a toggle for cases where that per-stack cost isn't
        acceptable.

        Returns
        -------
        enabled : `bool`
            `True` if the background-homogeneity check should run.
        """
        val = self.get_value("Processing.Siril", "background_homogeneity_check_enabled", fallback="true")
        return str(val).lower() == "true"

    def get_set_aside_bad_frames_enabled(self) -> bool:
        """Return whether stacking moves cloudy or trailed frames aside.

        When on, each stack measures its light frames and moves the ones with
        clouds or trailed stars into an ``_excluded`` folder beside them (see
        `pipelines/stacking/pre_processing/frame_set_aside.py`). The frames
        are never deleted and `restore_excluded_frames.py` moves them back.
        Measuring takes about a second per frame.

        Returns
        -------
        enabled : `bool`
            `True` if the set-aside step should run.
        """
        val = self.get_value("Processing.Siril", "set_aside_bad_frames_enabled", fallback="true")
        return str(val).lower() == "true"

    def get_trim_noisy_stack_edges_enabled(self) -> bool:
        """Return whether a finished imaging stack has its noisy edges trimmed.

        When on, each imaging stack (and its rejection map) is cut back to
        where the edge noise falls within 15% of the interior's (see
        `pipelines/stacking/post_processing/stack_crop.py`). A stack with
        clean edges is not changed.

        Returns
        -------
        enabled : `bool`
            `True` if the trim should run.
        """
        val = self.get_value("Processing.Siril", "trim_noisy_stack_edges_enabled", fallback="true")
        return str(val).lower() == "true"

    def get_skip_unchanged_stacks_enabled(self) -> bool:
        """Return whether stacking skips a stack that would come out the same.

        When on, a stack is not rebuilt if the frames to stack, the
        calibration frames chosen for them, the stacking settings and the
        stacking code are all the same as when the stack on disk was made (see
        `pipelines/stacking/pre_processing/stack_inputs.py`). A restack can
        always be forced, with ``force=True`` in the API or
        ``--force-restack`` in the batch script.

        Returns
        -------
        enabled : `bool`
            `True` if an unchanged stack should be skipped.
        """
        val = self.get_value("Processing.Siril", "skip_unchanged_stacks_enabled", fallback="true")
        return str(val).lower() == "true"

    def get_flat_match_time_limit_seconds(self) -> float:
        """Return how long the flat-to-light match may spend reading frames.

        The match reads up to 16 flat and 24 light frames after a stack is
        made (see ``pipelines/stacking/post_processing/flat_match.py``). The
        limit is checked before each frame is read. When it is reached the
        match is stored as not measured, with the number of frames read, and
        the stack is not affected.

        Returns
        -------
        seconds : `float`
            The limit in seconds. 300 if the setting is missing or is not a
            positive number.
        """
        raw = self.get_value("Processing.Siril", "flat_match_time_limit_seconds", fallback="300")
        try:
            seconds = float(raw)
        except TypeError, ValueError:
            return 300.0
        return seconds if seconds > 0 else 300.0

    def get_prefetch_frames(self) -> bool:
        """Return whether frames are read into the mount's cache before Siril.

        Off by default, because it downloads files (see
        `drivers/frame_prefetch.py`). A missing
        setting means off.

        Returns
        -------
        enabled : `bool`
            `True` if the pre-fetch step should run.
        """
        val = self.get_value("Processing", "prefetch_frames", fallback="false")
        return str(val).lower() == "true"

    def get_prefetch_workers(self) -> int:
        """Return how many files the pre-fetch step reads at once.

        The default, 4, matches the rclone mount's ``--transfers 4``. It has
        not been tuned.

        Returns
        -------
        worker_count : `int`
            Number of parallel readers. An entry that is not a whole number
            above zero gives the default, 4.
        """
        raw = self.get_value("Processing", "prefetch_workers", fallback="4")
        try:
            worker_count = int(raw)
        except TypeError, ValueError:
            return 4
        return worker_count if worker_count > 0 else 4

    def get_keep_previous_stack_enabled(self) -> bool:
        """Return whether a restack keeps the stack it replaces.

        When on, a restack first moves the current stack and its pictures into
        a ``_previous`` folder beside it (see
        `pipelines/stacking/post_processing/previous_stack.py`). Only one
        previous version is kept; the next restack replaces it.

        Returns
        -------
        enabled : `bool`
            `True` if the previous stack should be kept.
        """
        val = self.get_value("Processing.Siril", "keep_previous_stack_enabled", fallback="true")
        return str(val).lower() == "true"

    def get_preview_star_tone_enabled(self) -> bool:
        """Return whether the stack preview tones down its stars.

        When on, the preview dims stars in proportion to their brightness and
        compresses the brightest values below pure white (see
        `pipelines/stacking/post_processing/star_tone.py`). The stack itself
        is never changed.

        Returns
        -------
        enabled : `bool`
            `True` if the star toning step should run.
        """
        val = self.get_value("Processing.Siril", "preview_star_tone_enabled", fallback="true")
        return str(val).lower() == "true"

    def get_preview_color_from_other_stack_enabled(self) -> bool:
        """Return whether a monochrome stack also gets a color picture.

        When on, and the target also has a color stack (from another camera
        or optic), the preview step makes a second picture beside the
        monochrome one: its brightness comes from the monochrome stack and
        its color from the color stack (see
        `pipelines/stacking/post_processing/color_from_other_stack.py`). The
        monochrome picture and both stacks are never changed.

        Returns
        -------
        enabled : `bool`
            `True` if the color picture should be made.
        """
        val = self.get_value("Processing.Siril", "preview_color_from_other_stack_enabled", fallback="true")
        return str(val).lower() == "true"

    def get_preview_star_width_match_enabled(self) -> bool:
        """Return whether a color preview matches its channels' star widths.

        When on, the preview of a color stack measures the star width of each
        color channel on the linear data and sharpens a channel whose stars
        are clearly wider than the green channel's, so stars do not get a
        colored ring (see
        `pipelines/stacking/post_processing/star_width_match.py`). The stack
        itself is never changed.

        Returns
        -------
        enabled : `bool`
            `True` if the star width matching step should run.
        """
        val = self.get_value("Processing.Siril", "preview_star_width_match_enabled", fallback="true")
        return str(val).lower() == "true"

    def get_preview_colour_calibration_enabled(self) -> bool:
        """Return whether the stack preview balances a colour stack's colours.

        When on, the preview of a colour stack subtracts each channel's sky
        level and scales red and blue so that the median star is neutral
        (see `pipelines/stacking/post_processing/colour_calibration.py`).
        A single-channel stack is never touched, and the stack itself is
        never changed.

        Returns
        -------
        enabled : `bool`
            `True` if the colour calibration step should run.
        """
        val = self.get_value("Processing.Siril", "preview_colour_calibration_enabled", fallback="true")
        return str(val).lower() == "true"

    def get_preview_colour_calibration_method(self) -> str:
        """Return how the preview calibrates the colours of a colour stack.

        ``"pcc"`` runs Siril's photometric colour calibration, which solves
        the field, matches the stars to the Gaia catalogue over the network
        and falls back to the stars like the Sun if that fails. ``"stars"``
        uses only the stars like the Sun: the stars whose Gaia colours match
        the Sun's are made white (without Gaia colours the colours are left
        uncalibrated).

        Returns
        -------
        method : `str`
            ``"pcc"`` or ``"stars"``. Any other value gives ``"pcc"``.
        """
        val = str(self.get_value("Processing.Siril", "preview_colour_calibration_method", fallback="pcc"))
        return val.strip().lower() if val.strip().lower() in ("pcc", "stars") else "pcc"

    def get_ask_simbad_online(self) -> bool:
        """Return whether an analysis may ask SIMBAD over the network.

        The offline catalogs (the star-name catalogs and OpenNGC) and the
        stored SIMBAD answers name most stars and objects. With this off, the
        automatic lookups of the pipelines read only the stored answers and
        never wait on the network, as long as those offline catalogs are on
        the disk (see `_internal/drivers/live_simbad.py`). Looking up a name
        the user types, for example when adding a target, always asks live.

        Returns
        -------
        enabled : `bool`
            `True` if the pipelines may ask SIMBAD live. Default `False`.
        """
        val = self.get_value("Catalogs", "ask_simbad_online", fallback="false")
        return str(val).strip().lower() == "true"

    def get_simbad_preferred_server(self) -> str:
        """Return the SIMBAD server to ask first.

        SIMBAD has two servers with the same data. The driver asks this one
        first and falls back to the other if it cannot be reached.

        Returns
        -------
        server : `str`
            ``"simbad.harvard.edu"`` or ``"simbad.cds.unistra.fr"``. A missing
            setting, or any other value, gives ``"simbad.harvard.edu"`` with a
            warning.
        """
        raw = str(self.get_value("Catalogs", "simbad_preferred_server", fallback=DEFAULT_SIMBAD_SERVER))
        server = raw.strip().lower()
        if server in SIMBAD_SERVER_CHOICES:
            return server
        logging.getLogger(__name__).warning(
            "[Catalogs] simbad_preferred_server is %r; it must be one of %s. Using %s.",
            raw,
            ", ".join(SIMBAD_SERVER_CHOICES),
            DEFAULT_SIMBAD_SERVER,
        )
        return DEFAULT_SIMBAD_SERVER

    def get_vizier_preferred_server(self) -> str:
        """Return the VizieR server to ask first.

        VizieR has two servers with the same catalogs. The Gaia tile download
        asks this one first and falls back to the other if it cannot be
        reached.

        Returns
        -------
        server : `str`
            ``"vizier.cfa.harvard.edu"`` or ``"vizier.cds.unistra.fr"``. A
            missing setting, or any other value, gives
            ``"vizier.cfa.harvard.edu"`` with a warning.
        """
        raw = str(self.get_value("Catalogs", "vizier_preferred_server", fallback=DEFAULT_VIZIER_SERVER))
        server = raw.strip().lower()
        if server in VIZIER_SERVER_CHOICES:
            return server
        logging.getLogger(__name__).warning(
            "[Catalogs] vizier_preferred_server is %r; it must be one of %s. Using %s.",
            raw,
            ", ".join(VIZIER_SERVER_CHOICES),
            DEFAULT_VIZIER_SERVER,
        )
        return DEFAULT_VIZIER_SERVER

    def get_preview_remove_green_noise_enabled(self) -> bool:
        """Return whether the stack preview removes excess green.

        A colour camera's sensor has twice as many green pixels as red or
        blue, and a night sky's glow is often green too, so a colour stack
        tends to look green. When on, the preview of a colour stack runs
        Siril's ``rmgreen`` (Remove Green Noise) before the stretch. A
        single-channel stack is never touched. The stack itself is never
        changed.

        Returns
        -------
        enabled : `bool`
            `True` if the green removal step should run.
        """
        val = self.get_value("Processing.Siril", "preview_remove_green_noise_enabled", fallback="true")
        return str(val).lower() == "true"

    def get_maximum_identified_stars(self) -> int | None:
        """Return the maximum number of stars to identify in an image.

        Defaults to 500. This limits how many detected stars are matched
        against a database. Identifying every single star in a dense area
        takes a lot of time and uses too much memory (RAM), which can crash
        the computer.

        Limiting it to the 500 brightest stars gives us plenty of data for
        tracking and analysis without overloading the system. A user who
        has enough memory and wants to find every single star can change
        this setting to 0 (unlimited).

        Returns
        -------
        limit : int or None
            The maximum number of stars to identify. 0 means unlimited.
        """
        val = self.get_value(
            "Processing.Astrometry",
            "maximum_identified_stars",
            fallback=str(MAXIMUM_IDENTIFIED_STARS.default),
        )
        try:
            maximum = int(str(val).strip())
        except TypeError, ValueError:
            return None
        return maximum if maximum > 0 else None

    def get_auto_open_siril_gui(self) -> bool:
        """Return whether Siril GUI should be opened when stacking finishes.

        Returns
        -------
        auto_open : `bool`
            `True` if Siril GUI should automatically open post-stacking.
        """
        val = self.get_value("Processing.Siril", "auto_open_gui", fallback="false")
        return str(val).lower() == "true"

    def get_telescope_hostname(self) -> str:
        """Retrieve the telescope hostname from the configuration.

        Returns
        -------
        hostname : `str`
            The configured telescope hostname, defaulting to
            ``"localhost"``.
        """
        return self.app_config.get("Observatory.Telescope", "hostname", fallback="localhost")

    def get_indi_host(self) -> str:
        """Return the INDI server host, i.e. the telescope hostname.

        Returns
        -------
        hostname : `str`
            The configured telescope hostname.
        """
        return self.get_telescope_hostname()

    def get_indi_port(self) -> int:
        """Return the INDI server port, falling back to 7624.

        Returns
        -------
        port : `int`
            The configured INDI server port.
        """
        val = self.app_config.get("Observatory.Telescope", "indi_port", fallback="7624")
        return int(val)

    def get_camera_config(self, camera_name: str | None = None) -> dict[str, Any]:
        """Return the configuration section for a named camera.

        Parameters
        ----------
        camera_name : `str`, optional
            The camera to look up. If `None` (default), the camera of the
            default observatory configuration is used instead.

        Returns
        -------
        config : `dict`
            The matching section's key/value pairs, checked in order of
            ``Observatory.Camera.<camera_name>`` (exact, then matched
            ignoring spaces/case), then ``Observatory.Camera``. Returns
            an empty dict if no camera name is resolved or no section
            matches.
        """
        if not camera_name:
            # Fall back to the default configuration's camera.
            camera_name = self.get_primary_camera_name()
            if not camera_name:
                return {}

        exact_section = f"Observatory.Camera.{camera_name}"
        if exact_section in self.app_config:
            return dict(self.app_config[exact_section])

        # Camera names in settings and image files often differ slightly
        # in spacing/capitalization (e.g. "ZWO ASI533MM Pro" in a config
        # file typed by hand vs. "ZWO ASI 533MM Pro" as the camera's own
        # FITS header spells it). Matching loosely here, with the same
        # `normalize_camera_name` the rest of the library uses, keeps a
        # real per-camera section (dispersion geometry, grating spacing,
        # etc.) from being
        # silently skipped over a formatting difference -- which
        # otherwise falls through to the generic `[Observatory.Camera]`
        # section's bare model list and produces nonsensical spectroscopy
        # defaults (e.g. a zero-length extraction) with no error at all.
        camera_prefix = "Observatory.Camera."
        for section in self.app_config.sections():
            if not section.startswith(camera_prefix):
                continue
            section_camera_name = section[len(camera_prefix) :]
            if normalize_camera_name(section_camera_name) == normalize_camera_name(camera_name):
                return dict(self.app_config[section])

        if "Observatory.Camera" in self.app_config:
            return dict(self.app_config["Observatory.Camera"])

        return {}

    def get_available_cameras(self) -> list[str]:
        """Return a list of available camera names from configuration.

        Returns
        -------
        camera_names : `list` [`str`]
            Configured camera model names.
        """
        models_str = self.app_config.get("Observatory.Camera", "models", fallback=None)
        return [m.strip() for m in models_str.split(",")] if models_str else []

    def get_available_filters(self) -> list[FilterType]:
        """Return the optical filters installed at this observatory.

        This is the static inventory of filters the filter wheel is
        loaded with -- not its live position, which is queried directly
        from the INDI device (see wayfindinglib's ``FilterWheelController``).

        Returns
        -------
        filters : `list` [`FilterType`]
            Configured filters, in the order listed under
            ``[Observatory.Filters] available``. Each name may be a
            `FilterType` member name (``L``, ``Ha``, ``SPEC``) or value
            (``Luminance``), in any case. A name that matches no filter is
            left out and logged.
        """
        filters_str = self.app_config.get("Observatory.Filters", "available", fallback="")
        filters: list[FilterType] = []
        for raw_name in filters_str.split(","):
            wanted = raw_name.strip().lower()
            if not wanted:
                continue
            match = next(
                (
                    member
                    for member_name, member in FilterType.__members__.items()
                    if wanted in (member_name.lower(), member.value.lower())
                ),
                None,
            )
            if match is None:
                logging.getLogger(__name__).warning(
                    "Ignoring unknown filter %r in [Observatory.Filters] available.", raw_name.strip()
                )
            elif match not in filters:
                filters.append(match)
        return filters

    def get_all_config(self) -> dict[str, Any]:
        """Return the entire configuration as a dictionary of sections.

        Returns
        -------
        config_dict : `dict`
            Mapping of section name to its key/value pairs.
        """
        config_dict = {}
        for section in self.app_config.sections():
            config_dict[section] = dict(self.app_config[section])
        return config_dict

    def get_value(self, section, key, fallback=None) -> Any:  # ruff: ignore[missing-type-function-argument]
        """Safe wrapper for getting a config value.

        Returns
        -------
        value : `Any`
            The resolved config value, or `fallback` if not found.
        """
        try:
            return self.app_config.get(section, key, fallback=fallback)
        except configparser.NoSectionError, configparser.NoOptionError, KeyError:
            return fallback

    def raw_value(self, section: str, key: str) -> Any:
        """Return a config item as stored, not as text.

        Tuned parameters are stored as TOML inline tables; this gives the
        stored item. The lookup is cached until the config changes.

        Returns
        -------
        item : `Any`
            The stored item, or `None` when the section or key is missing.
        """
        return self.app_config.raw_value(section, key)

    def get_focal_length_mm(self) -> float:
        """Return the telescope focal length in mm from the configuration.

        Returns
        -------
        focal_length_mm : `float`
            The configured focal length, in millimeters.
        """
        val = self.app_config.get("Observatory.Telescope", "focal_length_mm", fallback="0.0")
        return float(val)

    def get_primary_focal_length_mm(self) -> float | None:
        """Return the focal length of the observer's primary optic, in mm.

        A library may hold frames from several optics -- this one holds
        1,596 at 300mm and 1,055 at 405mm -- and each needs its own
        stack, since blending scales that differ by 1.35x produces an
        image with no single pixel scale. This value decides which of
        those stacks a target's `stacked_image` points at by default.

        Reads ``[Observatory.Telescope] focal_length_mm``, i.e. the optic
        already described as the observatory's own.

        Returns
        -------
        focal_length_mm : `float` or `None`
            The configured primary focal length, or `None` when it is
            unset or zero, in which case callers fall back to whichever
            configuration has the most frames.
        """
        focal_length = self.get_focal_length_mm()
        return focal_length if focal_length and focal_length > 0 else None

    def get_primary_camera_name(self) -> str | None:
        """Return the camera of the default observatory configuration.

        Used where a frame's header names no camera. The default
        configuration is stored as ``[Observatory.Configuration]
        default_configuration_id`` (see
        `astrometricslib._internal.drivers.default_configuration`).

        Returns
        -------
        camera_name : `str` or `None`
            The default configuration's camera, or `None` when there is no
            default configuration.
        """
        # Imported here: that module imports this one.
        from astrometricslib._internal.drivers.default_configuration import default_camera_name

        return default_camera_name(self)

    def get_observatory_setups(self) -> ObservatorySetups:
        """Return the optics and the camera-and-optic pairings in the config.

        The pairings say which cameras are really used with which optics.
        They are read from the ``[Observatory.Optics]``,
        ``[Observatory.Optic.<name>]``, ``[Observatory.Setups]`` and
        ``[Observatory.Setup.<name>]`` sections (see
        `astrometricslib.foundation.observatory_setups`).

        Returns
        -------
        observatory_setups : `ObservatorySetups`
            The optics and setups. Both are empty when the config has none.
        """
        return load_observatory_setups(self)

    def get_telescopes(self) -> list[Telescope]:
        """Return every telescope the settings list, with its safety limits.

        See `astrometricslib.foundation.equipment_settings` for the sections
        read.

        Returns
        -------
        telescopes : `list` [`Telescope`]
            Every telescope with a readable focal length.
        """
        from astrometricslib.foundation.equipment_settings import read_telescopes

        return read_telescopes(self)

    def get_cameras(self) -> list[Camera]:
        """Return every camera the settings list, with its sensor size.

        Returns
        -------
        cameras : `list` [`Camera`]
            Every camera with a readable pixel size and sensor size.
        """
        from astrometricslib.foundation.equipment_settings import read_cameras

        return read_cameras(self)

    def get_guide_scopes(self) -> list[GuideScope]:
        """Return every guide scope the settings list.

        Returns
        -------
        guide_scopes : `list` [`GuideScope`]
            Every guide scope with a readable focal length. Empty when
            guiding goes through the main telescope.
        """
        from astrometricslib.foundation.equipment_settings import read_guide_scopes

        return read_guide_scopes(self)

    def get_telescope_limits_section(self, telescope_name: str) -> str | None:
        """Return the settings section that holds a telescope's safety limits.

        A writer that saves new limits there changes exactly what
        `get_telescopes` reads back.

        Parameters
        ----------
        telescope_name : `str`
            The telescope's name.

        Returns
        -------
        section_name : `str` or `None`
            The mount section of the telescope's setup when there is one,
            else the telescope's own section, else `None`.
        """
        from astrometricslib.foundation.equipment_settings import limits_section_name_for

        return limits_section_name_for(self, telescope_name)

    def get_observatory_site(self) -> ObservatorySite | None:
        """Return the observatory's position on Earth, if the config gives one.

        Read from ``latitude``, ``longitude`` and ``elevation`` in the
        ``[Observatory.Location]`` section (see
        `astrometricslib.foundation.observatory_site`).

        Returns
        -------
        site : `ObservatorySite` or `None`
            The site, or `None` when the section has no usable latitude and
            longitude. No default site is substituted.
        """
        return load_observatory_site(self)

    def get_launch_identity(self) -> LaunchIdentity | None:
        """Return what the launcher says about this run, if it says anything.

        Read from the ``[Launch]`` section (see
        `astrometricslib.foundation.launch_identity`).

        Returns
        -------
        identity : `LaunchIdentity` or `None`
            The identity, or `None` when the config has no ``[Launch]``
            section (an ordinary run). A section that is there but cannot be
            read gives an identity with ``offline`` true.
        """
        if not self.app_config.has_section(LAUNCH_SECTION):
            return None
        try:
            section = dict(self.app_config[LAUNCH_SECTION])
        except KeyError, TypeError, ValueError:
            section = None
        return launch_identity_from_settings({LAUNCH_SECTION: section})

    def get_camera_default_iso(self, camera_name: str | None) -> str | None:
        """Return the ISO or gain to assume for a camera whose header has none.

        Read from the ``default_iso`` key of the camera's section. It is used
        only when an image's header records neither ``ISOSPEED`` nor ``GAIN``.

        Parameters
        ----------
        camera_name : `str` or `None`
            The camera, written in any spelling that matches its section.

        Returns
        -------
        default_iso : `str` or `None`
            The configured value, or `None` when the camera's section does
            not give one.
        """
        if not camera_name:
            return None
        value = self.get_camera_config(camera_name).get("default_iso")
        value = (value or "").strip()
        return value or None

    def get_focal_ratio(self) -> float:
        """Return the telescope focal ratio from the configuration.

        Returns
        -------
        focal_ratio : `float`
            The configured focal ratio.
        """
        val = self.app_config.get("Observatory.Telescope", "focal_ratio", fallback="0.0")
        return float(val)

    def get(self, *args, **kwargs) -> Any:  # ruff: ignore[missing-type-args, missing-type-kwargs]
        """Proxy to internal ConfigParser get method.

        Returns
        -------
        value : `Any`
            The value returned by the underlying `ConfigParser.get`
            call.
        """
        return self.app_config.get(*args, **kwargs)

    def update_config(self, new_config_dict) -> None:  # ruff: ignore[missing-type-function-argument]
        """Update the configuration with the provided dictionary and saves it.

        Args: new_config_dict: Dictionary { "SectionName": { "Key": "Value" } }
        """
        for section, params in new_config_dict.items():
            if not self.app_config.has_section(section):
                self.app_config.add_section(section)
            for key, value in params.items():
                self.app_config.set(section, key, str(value))
        self.save_configuration()

    def get_project_root(self) -> Path:
        """Return the absolute path to the project root.

        Returns
        -------
        project_root : `Path`
            Absolute path to the project root directory.
        """
        # self.base_dir = <repo root>/astrometricslib/utilities/
        return self.base_dir.parent.parent.absolute()

    def get_library_path(self) -> Path:
        """Return the absolute path to the image library's `library` path.

        Returns
        -------
        library_path : `Path`
            Absolute path to the resolved library directory.
        """
        try:
            path_str = self.app_config.get("Image Library", "path")
            if not path_str:
                return Path(data_directory()).absolute()
            # A relative path starts at the project root, or inside
            # astrometricslib/ where an older install kept the library.
            return resolve_library_setting(path_str, self.get_project_root(), search_package=True)
        except configparser.NoSectionError, configparser.NoOptionError, KeyError:
            return Path(data_directory()).absolute()

    def get_frames_path(self) -> Path:
        """Return the absolute path to the frames directory.

        Reads the ``"frames_path"`` entry from the ``[Image Library]`` section.
        If omitted or empty, defaults to a `"frames"` subfolder of the library
        path. Handles mount path resolution between ``/run/media`` and
        ``/media`` if one is configured but the other is currently mounted.

        Returns
        -------
        frames_path : `Path`
            Absolute path to the resolved frames directory.
        """
        try:
            path_str = self.app_config.get("Image Library", "frames_path")
            if path_str:
                path = resolve_library_setting(path_str, self.get_project_root(), search_package=True)
                if not path.exists():
                    path = Path(resolve_mounted_path(str(path)))
                return path
        except configparser.NoSectionError, configparser.NoOptionError, KeyError:
            pass
        return self.get_library_path() / "frames"

    def get_frames_mount_point(self) -> Path | None:
        """Return the folder where the raw frames' drive must be mounted.

        Reads the optional ``"frames_mount_point"`` entry from the
        ``[Image Library]`` section. Set it when the frames live on a drive
        that is not always attached, such as a USB disk or a network share.
        Downloads and file sorting then refuse to write below it unless
        something is mounted there (see
        `astrometricslib.foundation.storage.mount`). It is usually the frames
        path or a folder above it.

        Returns
        -------
        mount_point : `Path` or `None`
            The absolute mount point, or `None` if the entry is missing or
            empty, which turns the check off.
        """
        try:
            path_str = self.app_config.get("Image Library", "frames_mount_point")
        except configparser.NoSectionError, configparser.NoOptionError, KeyError:
            return None
        if not path_str:
            return None
        return Path(path_str).absolute()

    def get_stacks_path(self) -> Path:
        """Return the absolute path where stacks and other derived files go.

        Reads the optional ``"stacks_path"`` entry from the ``[Image Library]``
        section. Stacks, group stacks, rejection maps, previews and processed
        pictures are written under ``<stacks_path>/lights/<target>/``. This
        lets the large raw frames stay on one disk while the files the
        pipeline makes go to another. If the entry is omitted or empty, the
        files go beside the raw frames, in the frames path.

        Returns
        -------
        stacks_path : `Path`
            Absolute path of the folder that holds the ``lights`` folder for
            derived files. The folder is not created here.
        """
        try:
            path_str = self.app_config.get("Image Library", "stacks_path")
        except configparser.NoSectionError, configparser.NoOptionError, KeyError:
            path_str = None
        if not path_str:
            return self.get_frames_path()
        return resolve_library_setting(path_str, self.get_project_root())

    def get_backup_path(self) -> Path | None:
        """Return the folder that receives copies of the library databases.

        Reads the optional ``"backup_path"`` entry from the ``[Image Library]``
        section. It is meant for a folder that a sync program copies off the
        computer, such as a Google Drive folder. The databases themselves stay
        on the local disk, because SQLite cannot safely be used on a synced or
        network drive; each copy is made locally and then moved here.

        Returns
        -------
        backup_path : `Path` or `None`
            Absolute path of the folder, or `None` when the entry is omitted
            or empty (copies then stay in the local backup folder only). The
            folder is not created here.
        """
        try:
            path_str = self.app_config.get("Image Library", "backup_path")
        except configparser.NoSectionError, configparser.NoOptionError, KeyError:
            path_str = None
        if not path_str:
            return None
        return resolve_library_setting(path_str, self.get_project_root())

    def get_library_file_path(self, filename: str) -> Path:
        """Return the absolute path to a file within `library`.

        Returns
        -------
        file_path : `Path`
            Absolute path to `filename` within the library directory.
        """
        return self.get_library_path() / filename

    def get_logs_db_path(self) -> str:
        """Return the absolute path to the logs database (astrometrics_log.

        db).

        Returns
        -------
        logs_db_path : `str`
            Absolute path to the logs database file.
        """
        return str(self.get_library_file_path("astrometrics_log.db"))

    def get_data_path(self) -> Path:
        r"""Return the user's data folder, for files that must be kept.

        This is ``$XDG_DATA_HOME/astrometrics``. If ``XDG_DATA_HOME`` is
        unset, it is ``~/.local/share/astrometrics`` on Linux and
        ``%LOCALAPPDATA%\astrometrics`` on Windows. The databases live
        here unless the configuration names another place.

        Returns
        -------
        data_path : `Path`
            Absolute path to the folder, created if it did not exist.
        """
        return Path(data_directory()).absolute()

    def get_state_path(self) -> Path:
        r"""Return the user's state folder, for files the app rewrites.

        This is ``$XDG_STATE_HOME/astrometrics``. If ``XDG_STATE_HOME`` is
        unset, it is ``~/.local/state/astrometrics`` on Linux and
        ``%LOCALAPPDATA%\astrometrics`` on Windows. The logs and the
        notification queue live here.

        Returns
        -------
        state_path : `Path`
            Absolute path to the folder, created if it did not exist.
        """
        return Path(state_directory()).absolute()

    def get_logs_path(self) -> Path:
        r"""Return the absolute path to the logs directory.

        The logs live in the user's state folder, not in the project folder:
        ``$XDG_STATE_HOME/astrometrics/logs``. If ``XDG_STATE_HOME`` is unset,
        ``~/.local/state/astrometrics/logs`` on Linux and
        ``%LOCALAPPDATA%\astrometrics\logs`` on Windows.

        Returns
        -------
        logs_path : `Path`
            Absolute path to the logs directory, created if it did
            not already exist.
        """
        path = Path(state_directory()) / "logs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def get_frames_file_path(self, filename: str) -> Path:
        """Return the absolute path to a file within the frames directory.

        Returns
        -------
        file_path : `Path`
            Absolute path to `filename` within the frames directory.
        """
        return self.get_frames_path() / filename

    def get_remote_pictures_path(self) -> str:
        """Return the remote path for pictures on the telescope controller.

        Returns
        -------
        remote_pictures_path : `str`
            Configured remote pictures path on the telescope host.
        """
        return self.app_config.get(
            "Observatory.Telescope", "remote_pictures_path", fallback="/home/stellarmate/Pictures"
        )

    def get_remote_transfer_driver_name(self) -> str:
        """Return the configured remote file-transfer protocol name.

        Selects which `RemoteTransferDriver` implementation
        `ObservatoryControl._remote_transfer_driver` builds
        (`wayfindinglib/drivers/interfaces/remote_transfer_driver.py`) --
        a separate, pluggable choice from the hardware-control protocol,
        since pulling files off a telescope host is not part of INDI or
        ASCOM.

        Returns
        -------
        driver_name : `str`
            The configured remote-transfer driver name, defaulting to
            ``"stellarmate"``.
        """
        return self.app_config.get("Observatory.RemoteTransfer", "driver", fallback="stellarmate")

    def get_auto_download_frames(self) -> bool:
        """Return whether finished frames and guide logs copy by themselves.

        The key is ``auto_download`` in ``Observatory.RemoteTransfer``. When
        it is not set, the answer is `True` if the remote-transfer driver is
        ``"stellarmate"`` (the camera runs on the observatory computer) and
        `False` otherwise. The value is read on every call, so a change in
        the settings file applies without a restart.

        Returns
        -------
        enabled : `bool`
            `True` when a finished frame should start a download, and guide
            logs should download every few minutes while imaging and once
            after imaging stops.
        """
        default = self.get_remote_transfer_driver_name() == "stellarmate"
        return bool(
            self.app_config.getboolean("Observatory.RemoteTransfer", "auto_download", fallback=default)
        )

    def get_phd2_location(self) -> str:
        """Return where PHD2 runs: ``"observatory"`` or ``"local"``.

        ``"observatory"`` means PHD2 runs on the telescope computer, and
        the app reaches its event server through an SSH port forward.
        ``"local"`` means PHD2 runs on this computer. When the key
        ``phd2_location`` in ``Observatory.Guiding`` is not set, the answer
        is ``"observatory"`` if the remote-transfer driver is
        ``"stellarmate"`` and ``"local"`` otherwise.

        Returns
        -------
        location : `str`
            ``"observatory"`` or ``"local"``.

        Raises
        ------
        ValueError
            If the configured value is neither.
        """
        default = "observatory" if self.get_remote_transfer_driver_name() == "stellarmate" else "local"
        value = (
            str(self.app_config.get("Observatory.Guiding", "phd2_location", fallback=default)).strip().lower()
        )
        if value not in ("observatory", "local"):
            raise ValueError(f"phd2_location must be 'observatory' or 'local', not '{value}'.")
        return value

    def get_phd2_remote_port(self) -> int:
        """Return the port PHD2's event server listens on, default 4400.

        The port is on the observatory computer for ``"observatory"`` and on
        this computer for ``"local"``.

        Returns
        -------
        port : `int`
            The configured port.
        """
        return int(self.app_config.get("Observatory.Guiding", "phd2_port", fallback="4400"))

    def get_min_altitude(self) -> float:
        """Return the minimum allowed altitude for telescope slews.

        Returns
        -------
        min_altitude : `float`
            Minimum allowed altitude, in degrees.
        """
        try:
            return float(self.app_config.get("Observatory.Constraints", "min_altitude", fallback="0.0"))
        except ValueError, configparser.Error:
            return 0.0

    def get_max_altitude(self) -> float:
        """Return the maximum allowed altitude for telescope slews.

        Returns
        -------
        max_altitude : `float`
            Maximum allowed altitude, in degrees.
        """
        try:
            return float(self.app_config.get("Observatory.Constraints", "max_altitude", fallback="90.0"))
        except ValueError, configparser.Error:
            return 90.0

    def get_max_concurrent_jobs(self) -> int:
        """Return the max concurrent heavy jobs allowed, system-wide.

        Covers both Siril stacking and photometry/spectroscopy analysis
        sessions, sharing one slot pool: they answer the same question
        ("how many heavy background jobs at once") for a single-machine
        deployment, so one setting throttles both rather than requiring
        two independently-tuned resource pools.

        Returns
        -------
        max_concurrent_jobs : `int`
            Maximum number of concurrent heavy jobs.
        """
        # An environment override is honoured first so a value can reach
        # worker processes. Batch work runs across a ProcessPoolExecutor,
        # and those workers re-import and re-read configuration, so
        # patching this accessor in the parent reaches none of them --
        # which silently made a concurrency benchmark measure the
        # configured value at every setting: two Siril processes were
        # running during its "1 slot" measurement. The environment is
        # inherited by workers, so it does cross.
        environment_override = os.environ.get("ASTROMETRICS_MAX_CONCURRENT_JOBS")
        if environment_override:
            try:
                return max(1, int(environment_override))
            except ValueError:
                logging.getLogger(__name__).warning(
                    "Ignoring non-numeric ASTROMETRICS_MAX_CONCURRENT_JOBS=%r", environment_override
                )
        return int(self.get_value("Processing.Parallelism", "max_concurrent_jobs", fallback="2"))

    def get_workers_per_job(self) -> str:
        """Return how many processes one pipeline run may use, or "auto".

        ``"auto"`` lets `resolve_worker_counts` choose from the processor
        cores and the free memory. A number is still held within the free
        memory.

        Returns
        -------
        workers_per_job : `str`
            Configured worker count, or ``"auto"``.
        """
        return self.get_value("Processing.Parallelism", "workers_per_job", fallback="auto")

    def get_worker_niceness(self) -> int:
        """Return the OS niceness value applied to batch worker processes.

        Returns
        -------
        worker_niceness : `int`
            OS niceness value for batch worker processes.
        """
        return int(self.get_value("Processing.Parallelism", "worker_niceness", fallback="10"))

    def get_schema(self) -> AppConfigSchema:
        """Return a validated AppConfigSchema for the current configuration.

        The equipment is not part of it: `get_telescopes`, `get_cameras` and
        `get_guide_scopes` give the equipment models.

        Returns
        -------
        schema : `AppConfigSchema`
            Validated configuration schema built from current values.
        """
        from astrometricslib.foundation.config_schema import (
            AppConfigSchema,
            ParallelismConfig,
            ProcessingConfig,
        )

        # Build processing config
        rejection_sigma_low, rejection_sigma_high = self.get_stack_rejection_sigma()
        processing = ProcessingConfig(
            siril_executable=self.get_siril_executable(),
            path=str(self.get_library_path()),
            frames_path=str(self.get_frames_path()),
            rejection_sigma_mode=self.get_stack_rejection_sigma_mode(),
            rejection_sigma_low=rejection_sigma_low,
            rejection_sigma_high=rejection_sigma_high,
            filter_wfwhm_percentile=self.get_stack_filter_wfwhm_percentile(),
            filter_round_percentile=self.get_stack_filter_round_percentile(),
            stack_weight=self.get_stack_weight(),
            generate_rejmap=self.get_stack_generate_rejmap(),
            background_homogeneity_check_enabled=self.get_background_homogeneity_check_enabled(),
            set_aside_bad_frames_enabled=self.get_set_aside_bad_frames_enabled(),
        )

        # Build parallelism config
        parallelism = ParallelismConfig(
            workers_per_job=str(self.get_workers_per_job()),
            max_concurrent_jobs=self.get_max_concurrent_jobs(),
            worker_niceness=self.get_worker_niceness(),
        )

        return AppConfigSchema(processing=processing, parallelism=parallelism)
