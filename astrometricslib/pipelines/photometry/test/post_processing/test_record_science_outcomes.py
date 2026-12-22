"""Tests that the target's catalog amplitude is found and stored right.

The row says where the value comes from, and when there is none it says why.
The target star is chosen by its catalog name, and its distance from the
target's position is a cross-check.
"""

from datetime import UTC, datetime

import pytest

from astrometricslib.models.catalog_values import VsxEntry
from astrometricslib.models.quality.measurement import QualityMeasurement
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import Target
from astrometricslib.pipelines.photometry.metrics import PHOTOMETRY_TARGET_CATALOG_AMPLITUDE_MAG
from astrometricslib.pipelines.photometry.post_processing.record_target_amplitude import (
    target_amplitude_inputs,
    target_amplitude_measurements,
)
from astrometricslib.pipelines.photometry.test.state_helpers import make_catalog_values, make_state
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.shared.quality.record_measurements import check_measurement_against_registry

CONTEXT = PipelineRunContext(
    "M 99", "photometry", "1.3.0", "job-7", "job-7", datetime(2026, 10, 23, tzinfo=UTC)
)

_CENTER_RA = 47.0422
_CENTER_DEC = 40.9556
_TARGET = Target(id="Algol")


def _named_star(star_id: str = "Algol", offset_arcsec: float = 2.0) -> StarRunState:
    """Build a catalog-identified star near the target.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    offset_arcsec : `float`
        How far north of the target's position the star lies.

    Returns
    -------
    star : `StarRunState`
        The star.
    """
    return make_state(star_id, ra_deg=_CENTER_RA, dec_deg=_CENTER_DEC + offset_arcsec / 3600.0)


def one(measurements: list[QualityMeasurement], metric: str) -> QualityMeasurement:
    """Pick the one measurement of a metric.

    Parameters
    ----------
    measurements : `list` [`QualityMeasurement`]
        The measurements.
    metric : `str`
        The metric name.

    Returns
    -------
    measurement : `QualityMeasurement`
        The only row of that metric.
    """
    found = [measurement for measurement in measurements if measurement.metric == metric]
    assert len(found) == 1, metric
    return found[0]


def _saved_row(star_id: str, **catalog_fields: object) -> StellarObject:
    """Build a saved star whose catalog values carry the given VSX answers.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    **catalog_fields : `object`
        Passed to `make_catalog_values`.

    Returns
    -------
    row : `StellarObject`
        The saved row, with its catalog values.
    """
    return StellarObject(id=star_id, name=star_id, catalog=make_catalog_values(**catalog_fields))


class _Catalog:
    """A catalog stand-in that returns saved rows by id."""

    def __init__(self, rows: list[StellarObject]) -> None:
        self.rows = rows

    def get_by_ids(self, table: str, identifiers: list[str]) -> list[StellarObject]:
        """Give the saved rows for the ids.

        Returns
        -------
        rows : `list` [`StellarObject`]
            The rows whose ids were asked for.
        """
        assert table == "stellar_catalog"
        return [row for row in self.rows if row.id in identifiers]


def test_the_catalog_amplitude_is_stored_with_its_source() -> None:
    """The VSX range is one row, labeled as a catalog value."""
    star = _named_star()
    saved = _saved_row(
        star.star_id,
        vsx=VsxEntry(type="EA/SD", amplitude_mag=1.21, period_days=2.867, band="V", range_checked=True),
        vsx_variability_type="EA/SD",
    )
    rows = target_amplitude_measurements(
        target_amplitude_inputs([star], _TARGET, _CENTER_RA, _CENTER_DEC, _Catalog([saved])), CONTEXT
    )
    catalog = one(rows, PHOTOMETRY_TARGET_CATALOG_AMPLITUDE_MAG)
    assert catalog.value == pytest.approx(1.21)
    assert "VSX" in catalog.reason
    for row in rows:
        check_measurement_against_registry(row)


def test_a_named_star_far_from_the_target_position_fails_the_cross_check() -> None:
    """The star that carries the name must also lie within 30 arcseconds."""
    star = _named_star(offset_arcsec=120.0)
    inputs = target_amplitude_inputs([star], _TARGET, _CENTER_RA, _CENTER_DEC, _Catalog([]))
    assert inputs.star_id == ""
    assert "farther than 30" in inputs.catalog_reason


def test_a_neighbor_nearer_than_the_named_star_is_not_taken_for_the_target() -> None:
    """The match is by catalog name, so a nearer neighbor never stands in."""
    named = _named_star(offset_arcsec=5.0)
    neighbor = _named_star(star_id="HD 19356B", offset_arcsec=1.0)
    inputs = target_amplitude_inputs([neighbor, named], _TARGET, _CENTER_RA, _CENTER_DEC, _Catalog([]))
    assert inputs.star_id == "Algol"
    assert inputs.separation_arcsec == pytest.approx(5.0, abs=0.1)


@pytest.mark.parametrize("name", ["M 13", "NGC 7000", "IC 434", "Moon"])
def test_a_target_that_is_not_a_star_gets_no_amplitude_rows(name: str) -> None:
    """A cluster, galaxy, nebula or planet has no single amplitude."""
    inputs = target_amplitude_inputs(
        [_named_star(star_id=name)], Target(id=name), _CENTER_RA, _CENTER_DEC, _Catalog([])
    )
    assert inputs.star_id == ""
    rows = target_amplitude_measurements(inputs, CONTEXT)
    assert all(row.value is None and "not a single star" in row.reason for row in rows)


@pytest.mark.parametrize("name", ["M 13", "NGC 7000", "IC 434", "Moon"])
def test_a_target_that_is_not_a_star_gets_no_amplitude(name: str) -> None:
    """A cluster, galaxy, nebula or planet has no single amplitude."""
    inputs = target_amplitude_inputs(
        [_named_star(star_id=name)], Target(id=name), _CENTER_RA, _CENTER_DEC, _Catalog([])
    )
    assert inputs.star_id == ""
    rows = target_amplitude_measurements(inputs, CONTEXT)
    assert all(row.value is None and "not a single star" in row.reason for row in rows)


def test_no_star_of_the_targets_name_is_reported() -> None:
    """Without a star of the target's name, the row says why."""
    assert (
        "carries the target's name"
        in target_amplitude_inputs([], _TARGET, _CENTER_RA, _CENTER_DEC, None).catalog_reason
    )


def test_vsx_never_asked_is_told_apart_from_vsx_with_no_range() -> None:
    """The catalog row's reason says whether VSX was asked at all."""
    star = _named_star()
    never = _saved_row(star.star_id)
    no_range = _saved_row(
        star.star_id, vsx_variability_type="LPV", vsx=VsxEntry(type="LPV", range_checked=True)
    )
    legacy = _saved_row(star.star_id, vsx_variability_type="LPV")
    assert (
        "never asked"
        in target_amplitude_inputs([star], _TARGET, _CENTER_RA, _CENTER_DEC, _Catalog([never])).catalog_reason
    )
    assert (
        "no brightness range"
        in target_amplitude_inputs(
            [star], _TARGET, _CENTER_RA, _CENTER_DEC, _Catalog([no_range])
        ).catalog_reason
    )
    assert (
        "saved before VSX ranges were kept; run backfill with --refresh-vsx-ranges"
        in target_amplitude_inputs(
            [star], _TARGET, _CENTER_RA, _CENTER_DEC, _Catalog([legacy])
        ).catalog_reason
    )
    assert (
        "could not be loaded"
        in target_amplitude_inputs([star], _TARGET, _CENTER_RA, _CENTER_DEC, _Catalog([])).catalog_reason
    )
