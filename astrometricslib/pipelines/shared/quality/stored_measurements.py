"""Purpose: Read the quality measurements that earlier runs stored.

Description: `query_measurements` is the owner of
``astrometrics.quality.records.query``. It reads the quality database and
writes nothing. A library with no quality database yet gives an empty answer,
and no database file or table is created by asking.
"""

from astrometricslib._internal.drivers.quality_store import QualityStore, quality_database_path
from astrometricslib.foundation.arguments import check_choice
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.page import Page
from astrometricslib.models.quality.measurement import QualityMeasurement, SubjectLevel
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared.quality.metric_registry import get_metric_registry

__all__ = ["query_measurements"]


def _store(config: AppConfiguration) -> QualityStore:
    """Open the quality store of a library.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings, which give the library folder.

    Returns
    -------
    store : `QualityStore`
        The store. Opening it creates nothing.
    """
    return QualityStore(quality_database_path(config))


def _with_units(rows: list[QualityMeasurement]) -> list[QualityMeasurement]:
    """Fill in each row's unit from the metric declarations.

    Parameters
    ----------
    rows : `list` [`QualityMeasurement`]
        Stored rows.

    Returns
    -------
    rows : `list` [`QualityMeasurement`]
        The same rows, each with ``unit`` set (`None` for a metric that is no
        longer declared).
    """
    registry = get_metric_registry()
    registered = set(registry.row_names())
    for row in rows:
        row.unit = registry.get(row.metric).unit if row.metric in registered else None
    return rows


def query_measurements(
    config: AppConfiguration,
    *,
    metric: str | None = None,
    level: str | None = None,
    target: Target | None = None,
    library_only: bool = False,
) -> Page[QualityMeasurement]:
    """Read the newest stored measurement of each subject and metric.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings, which give the library folder.
    metric : `str`, optional
        Only this metric.
    level : `str`, optional
        Only subjects of this level (a `SubjectLevel` value).
    target : `Target`, optional
        Only this target.
    library_only : `bool`, optional
        Only rows that are not about a subset stack.

    Returns
    -------
    rows : `Page` [`QualityMeasurement`]
        The matching rows, oldest first, each with its metric's unit.

    Raises
    ------
    InvalidArgumentError
        If the metric or the level is unknown.
    """
    if metric is not None:
        check_choice("metric", metric, get_metric_registry().row_names())
    if level is not None:
        check_choice("level", level, tuple(member.value for member in SubjectLevel))
    if target is not None and not isinstance(target, Target):
        raise InvalidArgumentError("Pass the Target itself; turn an id into one with targets.get(id).")
    rows = _store(config).query(
        metric=metric,
        level=None if level is None else SubjectLevel(level),
        target_id=None if target is None else target.id,
        library_only=library_only,
    )
    return Page.of(_with_units(rows))
