"""Keep the observatory configurations and match each frame to its own.

An observatory configuration is one set of equipment used together over a
range of dates (see `astrometricslib.models.observatory_configuration`). This
module owns the work behind `astrometrics.equipment`:
reading, listing, creating and renaming configurations, and two rules.

Seeding. Libraries made before configurations existed have none. The
settings file and the frames already say which equipment was used, so
`seed_configurations` creates the missing ones:

- one for each setup in the settings (a camera paired with an optic), or,
  with no setups, one for each listed camera on the active telescope;
- one for each group of frames that share a camera and a focal length (the
  key that already groups frames into stacks, such as
  ``ZWO ASI533MM Pro@405mm``) and that no configuration covers yet. It
  starts on the group's first observing night.

A configuration is only ever added, never changed, by seeding, so running it
again does nothing new. Its cost is one pass over the frames already in
memory, plus one header read for each new frame group whose camera the
settings do not describe.

Matching. A frame belongs to the configuration with its camera (any
spelling the camera profiles know) and focal length (to the millimeter) that
was in use on the frame's observing night. When several are, the one that
started last wins. The id of the match is stored on the frame record
(`FrameRecord.configuration_id`).

The default configuration. The settings file names one stored configuration
as the default (``[Observatory.Configuration] default_configuration_id``).
It fills in missing information only: a frame whose header names no camera
or focal length is matched to it, a header that names no camera is read as
the default's camera, and a plate-solve scale hint falls back to its pixel
scale. It also says which stack a screen opens on. It never chooses the
stack of an analysis run. Until one is chosen, `get_configuration_in_use`
answers with the configuration of the setup the settings name as in use, when
exactly one fits.
"""

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from astrometricslib._internal.drivers.default_configuration import (
    CameraIdentity,
    get_default_configuration,
)
from astrometricslib._internal.drivers.default_configuration import (
    camera_identities as _camera_identities,
)
from astrometricslib._internal.drivers.default_configuration import (
    get_configuration_in_use as get_configuration_in_use,
)
from astrometricslib._internal.drivers.default_configuration import (
    memoized_identity as _memoized_identity,
)
from astrometricslib._internal.drivers.default_configuration import (
    set_default_configuration as set_default_configuration,
)
from astrometricslib._internal.drivers.observatory_configuration_store import ObservatoryConfigurationStore
from astrometricslib.foundation.arguments import check_limit
from astrometricslib.foundation.errors import (
    ConfigurationError,
    ConflictError,
    InvalidArgumentError,
    NotFoundError,
)
from astrometricslib.foundation.jobs.runner import registered_job
from astrometricslib.foundation.run_bases import PLATE_SCALE_CONSTANT
from astrometricslib.models.observatory_configuration import (
    Camera,
    FilterWheel,
    Mount,
    ObservatoryConfiguration,
    Telescope,
    configuration_key_for,
)
from astrometricslib.models.page import Page
from astrometricslib.models.reindex_report import ReindexReport
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.pipelines.shared.frame_optics import UNKNOWN_TELESCOPE_NAME, resolve_frame_telescope
from astrometricslib.utilities.observing_night import observing_night_id

logger = logging.getLogger(__name__)

EDITABLE_FIELDS = frozenset({"name", "notes", "filters", "valid_from", "valid_until"})
"""The fields `update_configuration` may change. Any other change is new
equipment, which is a new configuration."""


def _night_of(frame: FrameRecord) -> date | None:
    """Give the observing night a frame was taken on.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame.

    Returns
    -------
    night : `date` or `None`
        The local date on which the night began, or `None` when the frame
        has no start time.
    """
    if frame.capture._started_unix is None:
        return None
    return date.fromisoformat(observing_night_id(frame.capture._started_unix))


def _frame_group(frame: FrameRecord, identity: CameraIdentity) -> tuple[str, int] | None:
    """Give the camera identity and whole focal length of a frame.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame.
    identity : `CameraIdentity`
        Reduces a camera name to its identity.

    Returns
    -------
    group : `tuple` [`str`, `int`] or `None`
        The camera identity and focal length in whole millimeters, or `None`
        when the frame records no focal length or no camera.
    """
    focal_length = frame.capture.focal_length_mm
    camera = (frame.capture.camera or "").strip()
    if not focal_length or focal_length <= 0 or not camera or camera == "Unknown":
        return None
    return identity(camera), round(float(focal_length))


class ConfigurationIndex:
    """Find the configuration of a frame quickly.

    Parameters
    ----------
    configurations : `Iterable` [`ObservatoryConfiguration`]
        Every configuration to match against.
    identity : `CameraIdentity`
        Reduces a camera name to its identity.
    """

    def __init__(self, configurations: Iterable[ObservatoryConfiguration], identity: CameraIdentity) -> None:
        self._identity = identity
        self._by_group: dict[tuple[str, int], list[ObservatoryConfiguration]] = {}
        for configuration in configurations:
            self.add(configuration)

    def add(self, configuration: ObservatoryConfiguration) -> None:
        """Make one more configuration findable.

        Parameters
        ----------
        configuration : `ObservatoryConfiguration`
            The configuration.
        """
        focal_length = round(configuration.telescope.focal_length_mm)
        for camera in _camera_identities(configuration, self._identity):
            self._by_group.setdefault((camera, focal_length), []).append(configuration)

    def covers(self, group: tuple[str, int]) -> bool:
        """Say whether any configuration has a camera and focal length.

        Parameters
        ----------
        group : `tuple` [`str`, `int`]
            The camera identity and whole focal length.

        Returns
        -------
        covered : `bool`
            `True` when at least one configuration has them.
        """
        return bool(self._by_group.get(group))

    def candidates(self, group: tuple[str, int]) -> list[ObservatoryConfiguration]:
        """List the configurations that have a camera and focal length.

        Parameters
        ----------
        group : `tuple` [`str`, `int`]
            The camera identity and whole focal length.

        Returns
        -------
        candidates : `list` [`ObservatoryConfiguration`]
            Each configuration once, whatever its dates.
        """
        unique = {configuration.id: configuration for configuration in self._by_group.get(group, [])}
        return list(unique.values())

    def match(self, frame: FrameRecord) -> ObservatoryConfiguration | None:
        """Find the configuration a frame was taken with.

        Parameters
        ----------
        frame : `FrameRecord`
            The frame.

        Returns
        -------
        configuration : `ObservatoryConfiguration` or `None`
            The configuration with the frame's camera and focal length that
            was in use on its night (the one that started last when several
            were), or `None` when there is none.
        """
        group = _frame_group(frame, self._identity)
        if group is None:
            return None
        candidates = self._by_group.get(group, [])
        night = _night_of(frame)
        if night is not None:
            candidates = [candidate for candidate in candidates if candidate.is_valid_on(night)]
        if not candidates:
            return None
        return max(candidates, key=lambda candidate: (candidate.valid_from or date.min, candidate.id))


def find_stack_configuration_id(
    frames: Iterable[Any],
    camera: str,
    focal_length_mm: float | None,
    configurations: Iterable[ObservatoryConfiguration],
    config: Any = None,
) -> tuple[str | None, str]:
    """Find the observatory configuration a stack was made with.

    The stack's frames decide when they all point at one configuration.
    Otherwise the stack's camera (any spelling the camera profiles know)
    and focal length, to the millimeter, are matched against the stored
    configurations, and the match counts only when exactly one fits.

    Parameters
    ----------
    frames : `Iterable` [`Any`]
        The frames of the stack. Each may have a ``configuration_id``.
    camera : `str`
        The stack's camera name.
    focal_length_mm : `float` or `None`
        The stack's focal length.
    configurations : `Iterable` [`ObservatoryConfiguration`]
        The stored configurations.
    config : `AppConfiguration`, optional
        The settings that hold the camera profiles.

    Returns
    -------
    configuration_id : `str` or `None`
        The configuration's id, or `None` when none or several fit.
    reason : `str`
        A short sentence saying how the id was found, or why there is none.
    """
    frame_ids = {frame.configuration_id for frame in frames}
    frame_ids.discard(None)
    if len(frame_ids) == 1:
        return next(iter(frame_ids)), "its frames all point at it"
    if not camera or not focal_length_mm or focal_length_mm <= 0:
        return None, "the stack has no camera or focal length to match"
    identity = _memoized_identity(config)
    group = (identity(camera.strip()), round(float(focal_length_mm)))
    candidates = ConfigurationIndex(configurations, identity).candidates(group)
    if len(candidates) == 1:
        return candidates[0].id, "the only configuration with its camera and focal length"
    if not candidates:
        return None, "no stored configuration has its camera and focal length"
    reason = "several configurations have its camera and focal length"
    if frame_ids:
        reason += " and its frames point at different ones"
    return None, reason


def frame_matches(frame: FrameRecord, configuration: ObservatoryConfiguration, config: Any = None) -> bool:
    """Say whether a frame was taken with a configuration.

    A frame that has a stored configuration id is compared by id. A frame
    without one (its library was not seeded yet) is compared by camera,
    focal length and night.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame.
    configuration : `ObservatoryConfiguration`
        The configuration.
    config : `AppConfiguration`, optional
        The settings that hold the camera profiles.

    Returns
    -------
    matches : `bool`
        `True` when the frame belongs to the configuration.
    """
    if frame.configuration_id is not None:
        return frame.configuration_id == configuration.id
    index = ConfigurationIndex([configuration], _memoized_identity(config))
    return index.match(frame) is not None


def get_configuration(
    store: ObservatoryConfigurationStore, configuration_id: str
) -> ObservatoryConfiguration | None:
    """Read one stored configuration.

    Parameters
    ----------
    store : `ObservatoryConfigurationStore`
        The store.
    configuration_id : `str`
        The configuration's id.

    Returns
    -------
    configuration : `ObservatoryConfiguration` or `None`
        The configuration, or `None` when no configuration has that id.
    """
    return store.get(configuration_id)


def _as_date(value: date | str | None) -> date | None:
    """Turn a time into a date.

    Parameters
    ----------
    value : `date`, `str` or `None`
        A date, a time, or an ISO 8601 text such as ``"2026-10-03"``.

    Returns
    -------
    day : `date` or `None`
        The date, or `None` for `None`.

    Raises
    ------
    InvalidArgumentError
        If a text cannot be read as a date.
    """
    if value is None or (isinstance(value, date) and not isinstance(value, datetime)):
        return value
    if isinstance(value, datetime):
        return value.date()
    try:
        return datetime.fromisoformat(str(value)).date()
    except ValueError:
        raise InvalidArgumentError(f"{value!r} is not a date such as 2026-10-03.") from None


def query_configurations(
    store: ObservatoryConfigurationStore,
    *,
    text: str | None = None,
    night: str | date | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> Page[ObservatoryConfiguration]:
    """List stored configurations.

    Parameters
    ----------
    store : `ObservatoryConfigurationStore`
        The store.
    text : `str`, optional
        Only configurations whose name, key or notes contain this text,
        ignoring case.
    night : `str` or `date`, optional
        Only configurations in use on this night.
    limit : `int` or `None`, optional
        Most configurations to return. `None` (the default) returns every
        match, and 0 none, only the ``total``.
    offset : `int`, optional
        How many matches to skip first. Defaults to 0.

    Returns
    -------
    page : `Page` [`ObservatoryConfiguration`]
        The matches, oldest start date first.

    Notes
    -----
    Raises `InvalidArgumentError` if `limit` or `offset` is below 0 or
    `night` is not a date.
    """
    check_limit(limit, 0, None)
    check_limit(offset, 0, None, name="offset", allow_none=False)
    day = _as_date(night)
    needle = text.lower() if text else None
    matches = []
    for configuration in store.all():
        if day is not None and not configuration.is_valid_on(day):
            continue
        if needle is not None:
            haystack = (
                f"{configuration.name}\n{configuration.configuration_key}\n{configuration.notes}".lower()
            )
            if needle not in haystack:
                continue
        matches.append(configuration)
    return Page.of(matches, offset=offset, limit=limit)


def create_configuration(
    store: ObservatoryConfigurationStore, configuration: ObservatoryConfiguration
) -> ObservatoryConfiguration:
    """Store a new configuration.

    Parameters
    ----------
    store : `ObservatoryConfigurationStore`
        The store.
    configuration : `ObservatoryConfiguration`
        The configuration. An empty id gets a new one; an empty name gets
        the camera-and-focal-length key.

    Returns
    -------
    created : `ObservatoryConfiguration`
        The stored configuration, with its id and revision 1.

    Notes
    -----
    Raises `ConflictError` if a configuration with that id is already
    stored.
    """
    created = configuration.model_copy(
        update={
            "id": configuration.id or uuid.uuid4().hex,
            "name": configuration.name or configuration.configuration_key,
            "revision": 1,
        }
    )
    store.insert(created)
    logger.info("Stored observatory configuration %r (%s).", created.name, created.configuration_key)
    return created


def update_configuration(
    store: ObservatoryConfigurationStore, configuration: ObservatoryConfiguration, **changes: Any
) -> ObservatoryConfiguration:
    """Change a stored configuration's name, notes, filters or dates.

    The revision of `configuration` must be the stored one, so a change based
    on an old copy is refused.

    Parameters
    ----------
    store : `ObservatoryConfigurationStore`
        The store.
    configuration : `ObservatoryConfiguration`
        The configuration as read.
    **changes
        New values for any of ``name``, ``notes``, ``filters``,
        ``valid_from`` and ``valid_until``.

    Returns
    -------
    updated : `ObservatoryConfiguration`
        The saved configuration, with its revision one higher.

    Raises
    ------
    InvalidArgumentError
        If a change names another field (new equipment is a new
        configuration: use `create_configuration`), or the new values are not
        valid (an end before the start).
    NotFoundError
        If the configuration is not stored.

    Notes
    -----
    Raises `ConflictError` if it was changed since it was read.
    """
    other_fields = sorted(set(changes) - EDITABLE_FIELDS)
    if other_fields:
        raise InvalidArgumentError(
            f"An observatory configuration's {', '.join(other_fields)} cannot change: a change of equipment "
            "is a new configuration. Create one instead, and set valid_until on this one.",
            details={"fields": other_fields},
        )
    if not configuration.id:
        raise NotFoundError("This observatory configuration is not stored yet; create it first.")
    try:
        updated = ObservatoryConfiguration.model_validate({
            **configuration.model_dump(),
            **changes,
            "revision": configuration.revision + 1,
        })
    except ValueError as problem:
        raise InvalidArgumentError(f"The change is not valid: {problem}") from None
    store.replace(updated, expected_revision=configuration.revision)
    return updated


@dataclass
class SeedResult:
    """What one seeding pass did.

    Attributes
    ----------
    created : `list` [`ObservatoryConfiguration`]
        The configurations it created.
    changed_targets : `list` [`Target`]
        The targets whose frames got a new configuration id; the caller
        saves them.
    """

    created: list[ObservatoryConfiguration] = field(default_factory=list)
    changed_targets: list[Target] = field(default_factory=list)


def active_telescope_name(config: Any) -> str | None:
    """Give the name of the telescope in use, from the settings.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    name : `str` or `None`
        The optic of the active setup. Settings without setups name the
        telescope itself. `None` when they name none.
    """
    setup = config.get_observatory_setups().active_setup()
    return setup.optic_name if setup else config.get_value("Observatory.Telescope", "active_telescope")


def _settings_configurations(config: Any) -> list[ObservatoryConfiguration]:
    """Describe the equipment pairings the settings file lists.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    configurations : `list` [`ObservatoryConfiguration`]
        One unstored configuration per setup; with no setups, one for each
        listed camera on the active telescope (the settings then allow any
        camera with it). A pairing whose camera or telescope the settings do
        not fully describe is left out.
    """
    telescopes = {telescope.name: telescope for telescope in config.get_telescopes()}
    cameras = config.get_cameras()
    identity = _memoized_identity(config)

    def camera_named(name: str | None) -> Camera | None:
        """Find a listed camera by any spelling of its name.

        Parameters
        ----------
        name : `str` or `None`
            The camera's name.

        Returns
        -------
        camera : `Camera` or `None`
            The listed camera, or `None` when none has that name.
        """
        if not name:
            return None
        wanted = identity(name)
        return next((camera for camera in cameras if identity(camera.name) == wanted), None)

    pairings = []
    setups = config.get_observatory_setups()
    if setups.optics and setups.setups:
        for setup in setups.setups:
            telescope = telescopes.get(setup.optic_name)
            camera = camera_named(setup.camera_name)
            if telescope is None or camera is None:
                continue
            pairings.append(
                ObservatoryConfiguration(
                    name=setup.name,
                    telescope=telescope,
                    camera=camera,
                    mount=Mount(name=setup.mount_name) if setup.mount_name else None,
                    filter_wheel=(
                        FilterWheel(name=setup.name, filter_names=setup.filter_names)
                        if setup.filter_names
                        else None
                    ),
                )
            )
        return pairings
    active_name = active_telescope_name(config)
    telescope = telescopes.get(active_name or "") or next(iter(telescopes.values()), None)
    if telescope is not None:
        pairings.extend(ObservatoryConfiguration(telescope=telescope, camera=camera) for camera in cameras)
    return pairings


def _camera_from_frames(frames: list[FrameRecord], config: Any) -> Camera | None:
    """Describe a camera from the settings or from one of its frames.

    Parameters
    ----------
    frames : `list` [`FrameRecord`]
        Frames of one camera and focal length, oldest first.
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    camera : `Camera` or `None`
        The camera from the settings when they list it; otherwise built from
        the first readable frame header (pixel size from ``XPIXSZ``, or from
        the recorded pixel scale and focal length; sensor size from
        ``NAXIS1`` and ``NAXIS2``; a binned frame's values are turned back
        into unbinned ones). `None` when neither says enough.
    """
    name = (frames[0].capture.camera or "").strip()
    identity = _memoized_identity(config)
    listed = next(
        (camera for camera in config.get_cameras() if identity(camera.name) == identity(name)), None
    )
    if listed is not None:
        return listed
    from astrometricslib._internal.drivers.fits_access import read_header

    for frame in frames[:3]:
        try:
            header = read_header(frame.path)
        except OSError, ValueError:
            continue
        pixel_size_um = header.get("XPIXSZ")
        if not pixel_size_um and frame.capture.pixel_scale_arcsec and frame.capture.focal_length_mm:
            pixel_size_um = (
                frame.capture.pixel_scale_arcsec * frame.capture.focal_length_mm / PLATE_SCALE_CONSTANT
            )
        width, height = header.get("NAXIS1"), header.get("NAXIS2")
        binning = frame.capture.binning or 1
        try:
            return Camera(
                id=name,
                name=name,
                pixel_size_um=float(pixel_size_um) / binning,
                sensor_width_px=int(width) * binning,
                sensor_height_px=int(height) * binning,
            )
        except TypeError, ValueError:
            continue
    logger.debug(
        "No configuration for camera %r: neither the settings nor a frame header give its size.", name
    )
    return None


def seed_configurations(
    store: ObservatoryConfigurationStore, config: Any, targets: Iterable[Target]
) -> SeedResult:
    """Create the configurations the settings and frames imply; match frames.

    See the module description for the rule. Running it again changes
    nothing unless new frames or settings appeared.

    Parameters
    ----------
    store : `ObservatoryConfigurationStore`
        The store.
    config : `AppConfiguration`
        The settings.
    targets : `Iterable` [`Target`]
        The targets whose frames to match; each frame's
        `FrameRecord.configuration_id` is set in place.

    Returns
    -------
    result : `SeedResult`
        The configurations created and the targets whose frames changed.
    """
    identity = _memoized_identity(config)
    index = ConfigurationIndex(store.all(), identity)
    result = SeedResult()

    def add(configuration: ObservatoryConfiguration) -> None:
        """Store a new configuration and make it findable.

        Parameters
        ----------
        configuration : `ObservatoryConfiguration`
            The configuration to store. One that another program stored
            first under the same id is skipped.
        """
        try:
            created = create_configuration(store, configuration)
        except ConflictError:
            return
        index.add(created)
        result.created.append(created)

    for pairing in _settings_configurations(config):
        group = (identity(pairing.camera.name), round(pairing.telescope.focal_length_mm))
        if not index.covers(group):
            add(pairing)

    default = get_default_configuration(store, config)
    target_list = list(targets)
    groups: dict[tuple[str, int], list[FrameRecord]] = {}
    for target in target_list:
        for frame in target.frames:
            group = _frame_group(frame, identity)
            if group is not None and not index.covers(group):
                groups.setdefault(group, []).append(frame)
    for frames in groups.values():
        frames.sort(key=lambda frame: frame.capture._started_unix or 0.0)
        camera = _camera_from_frames(frames, config)
        if camera is None:
            continue
        oldest = frames[0]
        focal_length_mm = float(oldest.capture.focal_length_mm or 0.0)
        try:
            telescope_name = resolve_frame_telescope(
                oldest.capture.camera, focal_length_mm, oldest.path, config.get_observatory_setups(), config
            ).telescope_name
        except ConfigurationError:
            # Settings without camera profiles cannot say.
            telescope_name = UNKNOWN_TELESCOPE_NAME
        if telescope_name == UNKNOWN_TELESCOPE_NAME:
            telescope_name = f"{round(focal_length_mm)} mm optic"
        first_night = next((night for night in map(_night_of, frames) if night is not None), None)
        add(
            ObservatoryConfiguration(
                name=configuration_key_for(camera.name, focal_length_mm),
                telescope=Telescope(id=telescope_name, name=telescope_name, focal_length_mm=focal_length_mm),
                camera=camera,
                valid_from=first_night,
                notes="Created from the frames already in the library.",
            )
        )

    for target in target_list:
        changed = False
        for frame in target.frames:
            match = index.match(frame)
            match_id = match.id if match is not None else None
            if match_id is None and default is not None and _frame_group(frame, identity) is None:
                # The header names no camera or focal length, so nothing
                # says which equipment took the frame: the default is the
                # best guess.
                match_id = default.id
            if frame.configuration_id != match_id:
                frame.configuration_id = match_id
                changed = True
        if changed:
            result.changed_targets.append(target)
    return result


def seed_from_library(
    store: ObservatoryConfigurationStore, config: Any, catalog: Any
) -> Page[ObservatoryConfiguration]:
    """Seed the configurations of every target's frames, and save the frames.

    Runs `seed_configurations` over every target of the catalog and saves
    the targets whose frames got a new configuration id.

    Parameters
    ----------
    store : `ObservatoryConfigurationStore`
        The store.
    config : `AppConfiguration`
        The settings.
    catalog : `TargetCatalog`
        The target catalog whose targets are matched and saved.

    Returns
    -------
    created : `Page` [`ObservatoryConfiguration`]
        The configurations this scan created; empty when it found nothing
        new.
    """
    from astrometricslib.pipelines.shared import target_records

    targets = catalog._look_at_every_target()
    with target_records.editing(catalog, *(target.id for target in targets)):
        result = seed_configurations(store, config, targets)
        if result.changed_targets:
            catalog._touched_target_ids.update(target.id for target in result.changed_targets)
            target_records.save_targets(catalog)
    return Page.of(result.created)


def reindex_configurations(store: ObservatoryConfigurationStore, config: Any, catalog: Any) -> ReindexReport:
    """Seed the configurations of every target's frames, as a recorded job.

    Parameters
    ----------
    store : `ObservatoryConfigurationStore`
        The store.
    config : `AppConfiguration`
        The settings.
    catalog : `TargetCatalog`
        The target catalog whose targets are matched and saved.

    Returns
    -------
    report : `ReindexReport`
        The ids of the configurations it created, and its job.
    """
    # `get_configuration` of this module reads one stored configuration.
    from astrometricslib.foundation.config import get_configuration as process_settings
    from astrometricslib.pipelines.shared.job_history import summarize_handle

    with registered_job(job_type="equipment", target_id="equipment") as job:
        created = seed_from_library(store, config, catalog)
    return ReindexReport(
        added=[configuration.id for configuration in created],
        job=summarize_handle(process_settings(), job, "equipment", "equipment"),
    )
