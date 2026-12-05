"""Tests for the report of how often each quality limit fires.

Artificial target documents with known values check the reading of nested
summaries, the share beyond a limit, tolerance of missing data, and the
combined ratios.
"""

from pathlib import Path

import pytest

from astrometricslib._internal.drivers.library_tables import TargetStore, open_library_database
from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.scripts import report_gate_limits as report


def stack(rejected: float, stacked_fwhm: float = 3.0, expected: float = 3.0) -> dict:
    """Build a target document with a stack summary.

    Returns
    -------
    document : `dict`
        A target with the given stacking metrics.
    """
    return {
        "stacks": [
            {
                "quality": {
                    "stacking": {
                        "stackingMetrics": {
                            "rejectedPixelFraction": rejected,
                            "stackedFwhmPx": stacked_fwhm,
                            "expectedStackFwhmPx": expected,
                            "framesSubmitted": 10,
                            "framesStacked": 8,
                        }
                    }
                }
            }
        ]
    }


def astrometry(**metrics: float) -> dict:
    """Build a target document with one stack astrometry summary.

    Returns
    -------
    document : `dict`
        A target with the given astrometry metrics.
    """
    return {"stacks": [{"quality": {"astrometry": {"astrometryMetrics": metrics}}}]}


def metric_named(name: str) -> report.Metric:
    """Find a metric by name.

    Returns
    -------
    metric : `report.Metric`
        The metric with that name.
    """
    return next(metric for metric in report.METRICS if metric.name == name)


def test_the_share_beyond_a_limit_is_counted_over_the_targets_that_have_a_value() -> None:
    """Two of four rejected fractions are at or above 0.15; gaps skipped."""
    targets = [stack(0.01), stack(0.15), stack(0.30), stack(0.05), {"stacks": [{"quality": {}}]}]

    summary = report.summarize(metric_named("rejected pixel fraction"), targets)

    assert summary.count == 4
    assert summary.beyond_limit == 2
    assert summary.minimum == pytest.approx(0.01)
    assert summary.maximum == pytest.approx(0.30)
    assert summary.median == pytest.approx(0.10)


def test_a_ratio_metric_combines_two_stored_numbers_and_tolerates_gaps() -> None:
    """FWHM is judged as stacked over expected; a zero divisor is skipped."""
    targets = [stack(0.0, 3.9, 3.0), stack(0.0, 3.0, 3.0), stack(0.0, 3.0, 0.0)]

    summary = report.summarize(metric_named("stacked FWHM / expected FWHM"), targets)

    assert summary.count == 2
    assert summary.beyond_limit == 1  # 1.3 is above 1.2


def test_a_metric_with_no_limit_reports_only_its_spread() -> None:
    """The plate-solve fit residual has no limit here, so nothing can fire."""
    targets = [astrometry(plateSolveFitResidualRmsArcsec=value) for value in (1.0, 2.0, 9.0)]

    summary = report.summarize(metric_named("plate-solve fit residual RMS (arcsec)"), targets)

    assert summary.beyond_limit == 0
    assert summary.metric.limit is None
    assert summary.maximum == pytest.approx(9.0)


def test_the_catalog_separation_is_read_from_the_stack_summary() -> None:
    """The catalog match separation comes from the stack astrometry summary."""
    targets = [
        astrometry(catalogMatchSeparationRmsArcsec=2.0),
        astrometry(catalogMatchSeparationRmsArcsec=4.0),
    ]

    summary = report.summarize(metric_named("catalog match separation RMS (arcsec)"), targets)

    assert summary.count == 2
    assert summary.maximum == pytest.approx(4.0)


def test_a_library_with_no_values_gives_an_empty_summary() -> None:
    """No data is a count of zero, not an error."""
    summary = report.summarize(metric_named("zero pixel fraction"), [{}, {"stacks": [{"quality": {}}]}])

    assert summary.count == 0
    assert summary.median is None


def test_the_report_names_each_limit_and_how_often_it_fires() -> None:
    """The table shows the count over the targets that have the value."""
    summaries = [report.summarize(metric_named("rejected pixel fraction"), [stack(0.01), stack(0.3)])]

    text = report.format_report(summaries, target_count=2)

    assert "2 targets read." in text
    assert "rejected pixel fraction" in text
    assert "1/2" in text


def test_targets_are_read_from_the_library_tables(tmp_path: Path) -> None:
    """Targets saved through the target store come back as documents."""
    database = str(tmp_path / "astrometrics.db")
    TargetStore(database).save([
        Target(
            id="M 27",
            stacks=[
                StackConfigurationResult(configuration_key="cam@405mm", filter="L", stacked_image="/s/a.fits")
            ],
        ),
        Target(id="M 57"),
    ])

    connection = open_library_database(database, read_only=True)
    try:
        documents = report.load_targets(connection)
    finally:
        connection.close()

    assert [document["id"] for document in documents] == ["M 27", "M 57"]
    assert documents[0]["stacks"][0]["stackedImage"] == "/s/a.fits"


def test_photometry_metrics_are_read_from_the_newest_stack_summary() -> None:
    """The photometry readers take the newest stack photometry summary."""
    older = {"createdAt": "2026-01-01T00:00:00Z", "photometryMetrics": {"lightCurveScatterRmsMag": 0.5}}
    newer = {
        "createdAt": "2026-02-01T00:00:00Z",
        "photometryMetrics": {"lightCurveScatterRmsMag": 0.02, "rejectedFrames": [1], "framesProcessed": 4},
    }
    target = {"stacks": [{"quality": {"photometry": older}}, {"quality": {"photometry": newer}}, {}]}

    assert metric_named("median light-curve scatter (mag)").read(target) == pytest.approx(0.02)
    assert metric_named("frames rejected as outliers / frames").read(target) == pytest.approx(0.25)
    assert metric_named("median light-curve scatter (mag)").read({"stacks": []}) is None
