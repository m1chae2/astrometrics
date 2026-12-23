"""Purpose: Work out the cheap data versions that tell a cache to rebuild.

Description: The nights' performance and the sky models keep a built result
until a cheap sign says an input changed. The signs live here: the active
equipment, the configured site, the configuration sections a result reads, and
the versions of the nights.

The wayfinding records use the same write counter as the science library:
each write adds one to a counter in the ``data_versions`` table of
``wayfinding.db`` inside the write's own transaction (see
`astrometricslib.drivers.bump_data_version`). An update in place, a
delete, and a row number used again all change the counter, which row
counts could miss. The science library's own counters are read only as
opaque texts (`whole_library_version`).

The guiding baselines of the nights (`guiding_baseline_data_version`) read
only wayfinding records, so they do not watch the science library. They
watch the counters of the Ekos session records, the guiding runs and the
guide log syncs, and the row number of the newest guide sample. The stored
Ekos session records and guiding runs themselves are kept until their two
counters change (`recorded_sessions_data_version`).

How the equipment did on each night (`night_performance_versions`) has two
versions, so a new frame or guide sample tonight does not work out the
finished nights again. A change of the equipment or the configuration works
out every night again.

Every version of science-library data (all of one kind of data, one target,
the cameras of a target, a group of frames, the stack data) is an opaque
text that the science library's public objects give
(``targets.get_data_version``, ``quality.records.get_camera_data_version``,
``quality.records.get_data_version`` and ``quality.stacks.get_data_version``).
They hold no counts or row numbers, so this library depends on nothing about
how the science library stores its data. `library_data_version` reads one of
them and gives `None` when the library cannot be read. For all the targets or
all the stars, `library_counter` reads how often they were written.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import TYPE_CHECKING, Any, NamedTuple

from astrometricslib.drivers import read_data_versions
from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.analytics.capture_history import PINNED_FRAME_METRICS, frequent_exposure_lengths
from wayfindinglib.analytics.result_quality.focus_drift import FOCUSER_TEMPERATURE_METRIC
from wayfindinglib.analytics.star_definitions import STAR_WIDTH_PIXELS_METRIC
from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog
from wayfindinglib.data_access.site_profile_reader import configured_observer_location
from wayfindinglib.drivers.control_record_store import BULK_GUIDING_SAMPLES_KIND

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable

    from wayfindinglib.analytics.night_index import NightIndex

logger = logging.getLogger(__name__)

NIGHT_LIST_TABLES = ("guiding_runs", "ekos_session_contexts")
"""The ``wayfinding.db`` tables that say which nights are recorded."""


CONFIG_SECTION_PREFIX = "Observatory"
"""Configuration sections that start with this are part of the version.

They hold the camera profiles (gain, read noise), the equipment items and
the site."""


def library_data_version(read: Callable[[], str], what: str) -> str | None:
    """Read one opaque data version of the science library.

    Parameters
    ----------
    read : `~collections.abc.Callable`
        Calls the science library, for example
        ``lambda: astrometrics.targets.get_data_version(target)``.
    what : `str`
        What the version is of, for the log message.

    Returns
    -------
    version : `str` or `None`
        The science library's opaque text, or `None` when the library could
        not be read; the caller must not keep a result then.
    """
    try:
        return read()
    except AstrometricsError as error:
        logger.warning("Could not read the data version of %s: %s", what, error)
        return None


def library_counter(astrometrics: Any, kind: str) -> str | None:
    """Read how often one kind of the science library's data was written.

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``).
    kind : `str`
        ``"targets"`` or ``"stars"``.

    Returns
    -------
    counter : `str` or `None`
        A text that changes with every write of that kind, by any program, or
        `None` when the library could not be read.
    """
    database = os.path.join(str(astrometrics.config.get_library_path()), "astrometrics.db")
    versions = read_data_versions(database)
    return None if versions is None else str(versions.get(kind, 0))


def whole_library_version(astrometrics: Any) -> tuple[str, str, str] | None:
    """Read the science library's opaque versions of all of its data.

    A result that reads the targets, the quality records and the stars can
    keep its answer while these three texts stay the same: the library's
    write counters of its targets and stars (`library_counter`), and
    ``quality.records.get_data_version()`` with no filter. Any write of any
    of them changes one.

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``).

    Returns
    -------
    version : `tuple` [`str`, `str`, `str`] or `None`
        The three texts, or `None` when the library could not be read.
    """
    parts = (
        library_counter(astrometrics, "targets"),
        library_data_version(lambda: astrometrics.quality.records.get_data_version(), "the quality records"),
        library_counter(astrometrics, "stars"),
    )
    targets, quality, stars = parts
    if targets is None or quality is None or stars is None:
        return None
    return (targets, quality, stars)


def config_signs(config: Any) -> str:
    """Make a stable fingerprint of the configuration a result reads.

    The equipment items, the camera profiles and the site are in the
    ``[Observatory.*]`` sections. Changing one of them changes the answer, so
    the fingerprint is part of the version.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.

    Returns
    -------
    fingerprint : `str`
        A hash of the text of every section whose name starts with
        `CONFIG_SECTION_PREFIX`. Empty when the sections cannot be read.
    """
    try:
        source = getattr(config, "app_config", config)
        sections = {}
        for name in sorted(source.sections()):
            if str(name).startswith(CONFIG_SECTION_PREFIX):
                table = source[name]
                unwrap = getattr(table, "unwrap", None)
                sections[str(name)] = unwrap() if callable(unwrap) else dict(table)
        text = json.dumps(sections, sort_keys=True, default=str)
    except Exception:
        # A setting that cannot be read leaves the fingerprint empty.
        logger.warning("Could not read the configuration sections for the data version.", exc_info=True)
        return ""
    return hashlib.sha256(text.encode()).hexdigest()


def equipment_signs(config: Any) -> tuple[str, ...]:
    """Describe the active equipment and configured site as text.

    Returns
    -------
    signs : `tuple` [`str`, ...]
        The active telescope, camera, guide scope and guide camera, and the
        configured observer location. Each is empty when there is none.
    """
    catalog = get_equipment_catalog(config)
    items = (
        catalog.active_telescope(),
        catalog.active_camera(),
        catalog.active_guide_scope(),
        catalog.active_guide_camera(),
    )
    return (*(repr(item) for item in items), repr(configured_observer_location(config)))


def nights_context_signs(config: Any) -> Hashable:
    """Describe the equipment and configuration the nights are judged for.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.

    Returns
    -------
    signs : `~collections.abc.Hashable`
        The active equipment and site, then the fingerprint of the
        configuration sections. Changing either changes the list.
    """
    return (equipment_signs(config), config_signs(config))


NIGHT_PERFORMANCE_TABLES = (*NIGHT_LIST_TABLES, "site_profiles", BULK_GUIDING_SAMPLES_KIND)
"""The ``wayfinding.db`` counters that the performance of every night watches.

A guide log sync may replace the samples of any night, so it counts for every
night. Live samples belong to the night in progress; they are followed by the
newest sample row (`night_performance_versions`).
"""


def night_performance_versions(
    context: Any, index: NightIndex, signs: Hashable
) -> tuple[Hashable, Hashable] | None:
    """Work out the data versions that a night's performance is kept with.

    How the equipment did on a night is worked out from that night's guiding,
    Ekos records and frames, and is judged against earlier nights. So a frame
    or guide sample added tonight leaves the finished nights as they are, and
    each part has its own version:

    - The finished nights: their frames and sessions
      (`NightIndex.finished_digest`) and the stored measurements of those
      frames.
    - The night in progress: the same for every night, and the newest guide
      sample.

    Both include the counters in `NIGHT_PERFORMANCE_TABLES`, the exposure
    lengths in use, the equipment, the site and the configuration.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the record store (``records``) and the science library
        (``astrometrics``).
    index : `NightIndex`
        The nights' frames and sessions.
    signs : `~collections.abc.Hashable`
        The equipment and configuration signs (`nights_context_signs`).

    Returns
    -------
    versions : `tuple` or `None`
        Two `~collections.abc.Hashable` values: the finished nights'
        version, then the night in progress's. `None` when they cannot be
        worked out, in which case the caller must not keep a result.
    """
    metrics = (*sorted(PINNED_FRAME_METRICS), STAR_WIDTH_PIXELS_METRIC, FOCUSER_TEMPERATURE_METRIC)
    try:
        wayfinding = context.records.data_versions(NIGHT_PERFORMANCE_TABLES)
        newest_sample = context.records.newest_guiding_sample_id()
        if wayfinding is None or newest_sample is None:
            return None
        quality = context.astrometrics.quality.records
        finished_rows, all_rows = (
            tuple(quality.get_data_version(metric=metric, **chosen) for metric in metrics)
            for chosen in ({"subject_ids": index.finished_subject_ids}, {"level": "frame"})
        )
        shared = (
            tuple(sorted(wayfinding.items())),
            tuple(sorted(frequent_exposure_lengths(index.frames))),
            signs,
        )
        return (
            (shared, index.finished_digest, finished_rows),
            (shared, index.finished_digest, index.tonight_signature, all_rows, newest_sample),
        )
    except Exception:
        # A version that cannot be worked out only means no result is kept.
        logger.warning("Could not work out the data versions of the nights.", exc_info=True)
        return None


GUIDING_BASELINE_TABLES = ("ekos_session_contexts", "guiding_runs", BULK_GUIDING_SAMPLES_KIND)
"""The ``wayfinding.db`` counters the nights' guiding baselines watch.

The baselines read the Ekos session records (their time windows), the
guiding runs (their lost frames) and the guide samples. Live guiding only
adds samples; those are followed by the newest sample row instead
(`guiding_baseline_data_version`). A guide log sync replaces samples, so it
is followed by its own counter.
"""


class GuidingBaselineVersion(NamedTuple):
    """The parts of the version of the nights' guiding baselines.

    Attributes
    ----------
    records : `tuple` [`tuple` [`str`, `int`], ...]
        The counter of each table in `GUIDING_BASELINE_TABLES`, sorted.
    newest_sample_id : `int`
        The row number of the newest guide sample
        (`ControlRecordStore.newest_guiding_sample_id`).
    configuration : `str`
        The configuration fingerprint (`config_signs`).
    """

    records: tuple[tuple[str, int], ...]
    newest_sample_id: int
    configuration: str


def guiding_baseline_data_version(context: Any) -> GuidingBaselineVersion | None:
    """Work out the version of the inputs of the nights' guiding baselines.

    The baselines (`collect_night_baselines`) read only wayfinding records:
    the Ekos session records, the guiding runs and the guide samples. This
    does not watch the science library, so a new frame does not change it. It
    watches the counters of the session records, the guiding runs and the
    guide log syncs exactly, and the newest guide sample, so every new live
    sample changes it. A cache that keeps the baselines can then work out
    again only the nights that changed
    (`update_night_baseline_table`).

    Parameters
    ----------
    context : `ControlContext`
        Supplies the configuration (``config``) and the record store
        (``records``).

    Returns
    -------
    version : `GuidingBaselineVersion` or `None`
        A value that is equal for two calls only when none of those inputs
        changed between them. `None` when it cannot be worked out, in which
        case the caller must not keep a result.
    """
    try:
        wayfinding = context.records.data_versions(GUIDING_BASELINE_TABLES)
        newest = context.records.newest_guiding_sample_id()
        if wayfinding is None or newest is None:
            return None
        return GuidingBaselineVersion(tuple(sorted(wayfinding.items())), newest, config_signs(context.config))
    except Exception:
        # A version that cannot be worked out only means no result is kept.
        logger.warning("Could not work out the data version of the guiding baselines.", exc_info=True)
        return None


RECORDED_SESSION_TABLES = ("ekos_session_contexts", "guiding_runs")
"""The ``wayfinding.db`` tables `recorded_sessions_data_version` watches."""


def recorded_sessions_data_version(context: Any) -> Hashable | None:
    """Work out the version of the stored Ekos sessions and guiding runs.

    Every write of either table through the butler adds one to its counter,
    so the two counters change exactly when the records do.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the record store (``records``).

    Returns
    -------
    version : `~collections.abc.Hashable` or `None`
        The two counters, or `None` when they cannot be read, in which case
        the caller must not keep a result.
    """
    try:
        versions = context.records.data_versions(RECORDED_SESSION_TABLES)
    except Exception:
        # A version that cannot be worked out only means no result is kept.
        logger.warning("Could not work out the data version of the recorded sessions.", exc_info=True)
        return None
    return None if versions is None else tuple(sorted(versions.items()))
