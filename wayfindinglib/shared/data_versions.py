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
counts could miss. For all the targets of the science library,
`library_counter` reads how often they were written.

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
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, NamedTuple

from astrometricslib.drivers import read_data_versions
from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog
from wayfindinglib.data_access.site_profile_reader import configured_observer_location
from wayfindinglib.drivers.control_record_store import BULK_GUIDING_SAMPLES_KIND
from wayfindinglib.shared.capture_history import frequent_exposure_lengths

if TYPE_CHECKING:
    from collections.abc import Hashable

    from wayfindinglib.shared.night_index import NightIndex

logger = logging.getLogger(__name__)

NIGHT_LIST_TABLES = ("guiding_runs", "ekos_session_contexts")
"""The ``wayfinding.db`` tables that say which nights are recorded."""


CONFIG_SECTION_PREFIXES = ("Observatory", "Wayfinding.")
"""Configuration sections that start with one of these are part of the version.

They hold the camera profiles (gain, read noise), the equipment items and
the site, and the settings of the analyses."""


SETTINGS_WITHOUT_EFFECT = {
    "Observatory.Telescope": frozenset({"hostname", "indi_port", "remote_pictures_path"}),
    "Observatory.Guiding": frozenset({"phd2_location", "phd2_port"}),
    "Observatory.RemoteTransfer": frozenset({"auto_download"}),
}
"""Settings of those sections that say how the telescope is reached or when
files are copied. No result rests on them, so they are left out of the
version: another host name or the simulator then keeps every stored night."""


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


def target_record_versions(astrometrics: Any) -> dict[str, str] | None:
    """Read a text for each target that changes when what is stored of it does.

    A result kept by target is read again only when that target's text
    changed (``targets.get_record_versions``).

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``).

    Returns
    -------
    versions : `dict` [`str`, `str`] or `None`
        The texts by target id. `None` when they are not known; everything is
        read again then.
    """
    try:
        return dict(astrometrics.targets.get_record_versions().versions)
    except (AttributeError, AstrometricsError, OSError) as error:
        logger.warning("Could not read the versions of the target records: %s", error)
        return None


def config_signs(config: Any) -> str:
    """Make a stable fingerprint of the configuration a result reads.

    The equipment items, the camera profiles and the site are in the
    ``[Observatory.*]`` sections, and the settings of the analyses in the
    ``[Wayfinding.*]`` ones. Changing one of them changes the answer, so the
    fingerprint is part of the version.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.

    Returns
    -------
    fingerprint : `str`
        A hash of the text of every section whose name starts with one of
        `CONFIG_SECTION_PREFIXES`, without `SETTINGS_WITHOUT_EFFECT`. Empty
        when the sections cannot be read.
    """
    try:
        source = getattr(config, "app_config", config)
        sections = {}
        for name in sorted(source.sections()):
            if str(name).startswith(CONFIG_SECTION_PREFIXES):
                table = source[name]
                unwrap = getattr(table, "unwrap", None)
                values = unwrap() if callable(unwrap) else dict(table)
                left_out = SETTINGS_WITHOUT_EFFECT.get(str(name), frozenset())
                kept = {key: value for key, value in values.items() if key not in left_out}
                if kept:
                    sections[str(name)] = kept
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

    - The finished nights: their frames, with what was measured on them, and
      their sessions (`NightIndex.finished_digest`).
    - The night in progress: the same for every night, and the newest guide
      sample.

    Both include the counters in `NIGHT_PERFORMANCE_TABLES`, the exposure
    lengths in use, the equipment, the site and the configuration.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the record store (``records``).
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
    try:
        wayfinding = context.records.data_versions(NIGHT_PERFORMANCE_TABLES)
        newest_sample = context.records.newest_guiding_sample_id()
        if wayfinding is None or newest_sample is None:
            return None
        shared = (
            tuple(sorted(wayfinding.items())),
            tuple(sorted(frequent_exposure_lengths(index.frames))),
            signs,
        )
        return (
            (shared, index.finished_digest),
            (shared, index.finished_digest, index.tonight_signature, newest_sample),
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


_READING: ContextVar[dict[str, Any] | None] = ContextVar("one_reading", default=None)
"""What was read once for the query under way."""


@contextmanager
def one_reading() -> Generator[None]:
    """Read shared sources once for everything inside.

    A query over hundreds of observations would otherwise read the versions
    and the equipment again for each one.

    Yields
    ------
    nothing : `None`
        While the query runs.
    """
    if _READING.get() is not None:
        yield
        return
    token = _READING.set({})
    try:
        yield
    finally:
        _READING.reset(token)


def read_once[Value](key: str, build: Callable[[], Value]) -> Value:
    """Give what `build` reads, once within `one_reading`.

    Parameters
    ----------
    key : `str`
        What is read.
    build : `~collections.abc.Callable`
        Reads it.

    Returns
    -------
    value : `object`
        What was read, now or earlier in the same query.
    """
    kept = _READING.get()
    if kept is None:
        return build()
    if key not in kept:
        kept[key] = build()
    return kept[key]
