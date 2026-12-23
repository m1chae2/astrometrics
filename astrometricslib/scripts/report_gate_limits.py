r"""Show how often each quality limit fires across the whole library.

Every quality gate with a number in it has a limit. A limit that fires on most
stacks is probably set too tight, and one that never fires may be set too
loose or may never have had anything to catch. This read-only script reads the
quality summaries saved on every target's stacks and reports, for each limit,
how many targets have a value, the spread of those values, and the share
beyond the limit. It also shows the spread of numbers that have no limit yet
(such as the astrometric residual), which is what a limit would have to be
derived from.

    python -m astrometricslib.scripts.report_gate_limits

A share beyond a limit is not an error rate: a stack that fires a limit may be
truly poor. It says where the limits sit against the data they judge. The
values are the newest saved on any of a target's stacks, one per target per
pipeline.
"""

import os
import sqlite3
import statistics
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from astrometricslib import Astrometrics
from astrometricslib._internal.drivers.library_tables import TargetStore, open_library_database
from astrometricslib.foundation.parameters import resolve
from astrometricslib.pipelines.shared.quality.saturation import DEFAULT_SATURATION_FLAG_THRESHOLD
from astrometricslib.pipelines.stacking.post_processing.stack_quality import (
    DEFAULT_FWHM_DEGRADATION_RATIO,
    DEFAULT_REJECTED_FRACTION_FLAG_THRESHOLD,
    DEFAULT_ZERO_FRACTION_FLAG_THRESHOLD,
)
from astrometricslib.pipelines.stacking.pre_processing.flat_calibration import MAXIMUM_FLAT_NOISE_FRACTION

Document = dict[str, Any]


def dig(document: Any, *path: str) -> Any:
    """Follow a path of keys into nested dictionaries.

    Parameters
    ----------
    document : `Any`
        A dictionary, or anything else.
    *path : `str`
        The keys to follow.

    Returns
    -------
    value : `Any`
        The value found, or `None` if any step is missing or not a dictionary.
    """
    for key in path:
        if not isinstance(document, dict):
            return None
        document = document.get(key)
    return document


def ratio(numerator: Any, denominator: Any) -> float | None:
    """Divide two stored numbers, tolerating gaps.

    Returns
    -------
    value : `float` or `None`
        The quotient, or `None` if either is missing or the divisor is zero.
    """
    if numerator is None or not denominator:
        return None
    return float(numerator) / float(denominator)


@dataclass(frozen=True)
class Metric:
    """One stored number and the limit that judges it, if any.

    Attributes
    ----------
    pipeline : `str`
        Which pipeline produced it.
    name : `str`
        What it is.
    read : `Callable`
        Reads the number from a target's saved document, or `None`.
    limit : `float` or `None`
        The limit a gate applies, or `None` for a number with no limit yet.
    fires_above : `bool`
        True when a value above the limit fires it (false: below).
    """

    pipeline: str
    name: str
    read: Callable[[Document], float | None]
    limit: float | None = None
    fires_above: bool = True


def _stack_summaries(target: Document, pipeline: str) -> list[Document]:
    """List one pipeline's summaries on a target's stacks, newest first.

    Each run keeps its summary on the stack it ran on
    (``stacks[].runs.<pipeline>``).

    Parameters
    ----------
    target : `dict`
        The target document.
    pipeline : `str`
        The summary's key: ``stacking``, ``astrometry``, ``photometry`` or
        ``spectroscopy``.

    Returns
    -------
    summaries : `list` [`dict`]
        The summaries, the latest ``createdAt`` first.
    """
    stacks = dig(target, "stacks")
    summaries = [dig(stack, "runs", pipeline) for stack in (stacks if isinstance(stacks, list) else [])]
    summaries = [summary for summary in summaries if isinstance(summary, dict)]
    return sorted(summaries, key=lambda summary: str(summary.get("createdAt") or ""), reverse=True)


def _newest(pipeline: str, *path: str) -> Callable[[Document], Any]:
    """Build a reader for a value of the newest stack summary that has it.

    Returns
    -------
    reader : `Callable`
        Reads ``path`` from the newest summary of ``pipeline`` on any of the
        target's stacks that holds a value there.
    """

    def read(target: Document) -> Any:
        """Read the value.

        Returns
        -------
        value : `Any`
            The value, or `None` when no stack summary has one.
        """
        for summary in _stack_summaries(target, pipeline):
            value = dig(summary, *path)
            if value is not None:
                return value
        return None

    return read


def _newest_ratio(
    pipeline: str, numerator: Callable[[Document], Any], denominator: Callable[[Document], Any]
) -> Callable[[Document], float | None]:
    """Build a reader for a ratio of two values of one stack summary.

    Returns
    -------
    reader : `Callable`
        The ratio from the newest summary of ``pipeline`` for which it can
        be worked out.
    """

    def read(target: Document) -> float | None:
        """Read the ratio.

        Returns
        -------
        value : `float` or `None`
            The ratio, or `None` when no stack summary gives one.
        """
        for summary in _stack_summaries(target, pipeline):
            value = ratio(numerator(summary), denominator(summary))
            if value is not None:
                return value
        return None

    return read


METRICS: tuple[Metric, ...] = (
    Metric(
        "stacking",
        "rejected pixel fraction",
        _newest("stacking", "stackingMetrics", "rejectedPixelFraction"),
        resolve(DEFAULT_REJECTED_FRACTION_FLAG_THRESHOLD).value,
    ),
    Metric(
        "stacking",
        "stacked FWHM / expected FWHM",
        _newest_ratio(
            "stacking",
            lambda summary: dig(summary, "stackingMetrics", "stackedFwhmPx"),
            lambda summary: dig(summary, "stackingMetrics", "expectedStackFwhmPx"),
        ),
        resolve(DEFAULT_FWHM_DEGRADATION_RATIO).value,
    ),
    Metric(
        "stacking",
        "saturated pixel fraction",
        _newest("stacking", "stackingMetrics", "saturatedPixelFraction"),
        resolve(DEFAULT_SATURATION_FLAG_THRESHOLD).value,
    ),
    Metric(
        "stacking",
        "zero pixel fraction",
        _newest("stacking", "stackingMetrics", "zeroPixelFraction"),
        resolve(DEFAULT_ZERO_FRACTION_FLAG_THRESHOLD).value,
    ),
    Metric(
        "stacking",
        "master flat noise fraction",
        _newest("stacking", "stackingMetrics", "flatNoiseFraction"),
        resolve(MAXIMUM_FLAT_NOISE_FRACTION).value,
    ),
    Metric(
        "stacking",
        "frames set aside / frames submitted",
        _newest_ratio(
            "stacking",
            lambda summary: (
                (dig(summary, "stackingMetrics", "framesSubmitted") or 0)
                - (dig(summary, "stackingMetrics", "framesStacked") or 0)
            ),
            lambda summary: dig(summary, "stackingMetrics", "framesSubmitted"),
        ),
    ),
    Metric(
        "astrometry",
        "plate-solve fit residual RMS (arcsec)",
        _newest("astrometry", "astrometryMetrics", "plateSolveFitResidualRmsArcsec"),
    ),
    Metric(
        "astrometry",
        "catalog match separation RMS (arcsec)",
        _newest("astrometry", "astrometryMetrics", "catalogMatchSeparationRmsArcsec"),
    ),
    Metric("astrometry", "sources detected", _newest("astrometry", "astrometryMetrics", "sourcesDetected")),
    Metric(
        "astrometry",
        "catalog-matched stars",
        _newest("astrometry", "astrometryMetrics", "catalogMatchedStarCount"),
        20.0,
        fires_above=False,
    ),
    Metric(
        "astrometry",
        "catalog lookups failed / attempted",
        _newest_ratio(
            "astrometry",
            lambda summary: dig(summary, "astrometryMetrics", "remoteCatalogQueriesFailed"),
            lambda summary: dig(summary, "astrometryMetrics", "remoteCatalogQueriesAttempted"),
        ),
        0.5,
    ),
    Metric(
        "photometry",
        "median light-curve scatter (mag)",
        _newest("photometry", "photometryMetrics", "lightCurveScatterRmsMag"),
    ),
    Metric(
        "photometry",
        "frames rejected as outliers / frames",
        _newest_ratio(
            "photometry",
            lambda summary: len(dig(summary, "photometryMetrics", "rejectedFrames") or []),
            lambda summary: dig(summary, "photometryMetrics", "framesProcessed"),
        ),
        0.25,
    ),
    Metric(
        "spectroscopy",
        "zero-order saturated fraction",
        _newest("spectroscopy", "spectroscopyMetrics", "zeroOrderSaturatedPixelFraction"),
        resolve(DEFAULT_SATURATION_FLAG_THRESHOLD).value,
    ),
)


@dataclass(frozen=True)
class MetricSummary:
    """How one metric is spread across the library.

    Attributes
    ----------
    metric : `Metric`
        The metric.
    count : `int`
        How many targets have a value.
    minimum, median, ninetieth_percentile, maximum : `float` or `None`
        The spread of the values.
    beyond_limit : `int`
        How many values fire the limit (zero when there is none).
    """

    metric: Metric
    count: int
    minimum: float | None
    median: float | None
    ninetieth_percentile: float | None
    maximum: float | None
    beyond_limit: int


def summarize(metric: Metric, targets: Iterable[Document]) -> MetricSummary:
    """Summarize one metric over the targets that have it.

    Parameters
    ----------
    metric : `Metric`
        The metric to read.
    targets : `Iterable` [`dict`]
        The saved target documents.

    Returns
    -------
    summary : `MetricSummary`
        The count, spread and number beyond the limit.
    """
    values = []
    for target in targets:
        value = metric.read(target)
        try:
            if value is not None:
                values.append(float(value))
        except TypeError, ValueError:
            continue
    if not values:
        return MetricSummary(metric, 0, None, None, None, None, 0)
    ordered = sorted(values)
    beyond = 0
    if metric.limit is not None:
        beyond = sum(
            1 for value in values if (value >= metric.limit if metric.fires_above else value <= metric.limit)
        )
    ninetieth = ordered[min(len(ordered) - 1, int(0.9 * len(ordered)))]
    return MetricSummary(
        metric, len(values), ordered[0], statistics.median(ordered), ninetieth, ordered[-1], beyond
    )


def format_report(summaries: Sequence[MetricSummary], target_count: int) -> str:
    """Write the summaries as a table.

    Parameters
    ----------
    summaries : `Sequence` [`MetricSummary`]
        From `summarize`.
    target_count : `int`
        How many targets were read.

    Returns
    -------
    text : `str`
        The report.
    """

    def number(value: float | None) -> str:
        """Write a number compactly.

        Returns
        -------
        text : `str`
            ``--`` for `None`.
        """
        return "--" if value is None else f"{value:.4g}"

    lines = [
        f"{target_count} targets read.",
        "",
        f"{'pipeline':13s}{'metric':40s}{'n':>4s}"
        f"{'min':>11s}{'median':>11s}{'p90':>11s}{'max':>11s}{'limit':>11s}  fires",
    ]
    for summary in summaries:
        metric = summary.metric
        fires = "" if metric.limit is None else f"{summary.beyond_limit}/{summary.count}"
        lines.append(
            f"{metric.pipeline:13s}{metric.name:40s}{summary.count:4d}"
            f"{number(summary.minimum):>11s}{number(summary.median):>11s}"
            f"{number(summary.ninetieth_percentile):>11s}{number(summary.maximum):>11s}"
            f"{number(metric.limit):>11s}  {fires}"
        )
    lines += [
        "",
        "'fires' counts targets whose latest saved value is beyond the limit. Metrics with no limit",
        "show the spread a limit would have to be derived from.",
    ]
    return "\n".join(lines)


def load_targets(connection: sqlite3.Connection) -> list[Document]:
    """Read every saved target as a document.

    Each target is read through the library's target store and dumped with
    its stored (camelCase) field names, the shape the metric readers expect.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the catalog database, from
        `open_library_database`.

    Returns
    -------
    targets : `list` [`dict`]
        One document per target.
    """
    documents = []
    for target in TargetStore.load_with(connection):
        document = target.model_dump(by_alias=True, mode="json")
        for stored, stack in zip(document["stacks"], target.stacks, strict=True):
            # The summaries of the runs are the library's own record.
            stored["runs"] = stack._runs.model_dump(by_alias=True, mode="json")
        documents.append(document)
    return documents


def main() -> int:
    """Run the report from the command line.

    Returns
    -------
    exit_code : `int`
        ``0`` on success, ``1`` if the catalog database cannot be found.
    """
    database = os.path.join(str(Astrometrics().config.get_library_path()), "astrometrics.db")
    if not os.path.exists(database):
        print(f"No catalog database at {database}.")
        return 1
    connection = open_library_database(database, read_only=True)
    try:
        targets = load_targets(connection)
    finally:
        connection.close()
    print(format_report([summarize(metric, targets) for metric in METRICS], len(targets)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
