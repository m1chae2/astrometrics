"""Purpose: Tests for the zero point borrowed from a star's neighbors.

Description: When a star's own zero-point shift is refused (emission lines,
disagreeing lines, nothing measured), the pipeline gives it the shift of the
other stars in the same stack. These tests check the rule on made-up records:
an emission-line star gets the neighbors' median, with the error that
combines the neighbors' scatter and its own zero-order error; too few
neighbors give no shift and say why; neighbors that show emission lines, or
are extended sources, or borrowed their own shift, are not used; a star whose
own shift was applied is unchanged; many neighbors give a straight line in y.
The last tests run the pipeline step on made-up corrected spectra and check
that the wavelengths move and that the run-level summary ignores the star.
"""

import numpy as np
import pytest

from astrometricslib.models.wavelength_scale import WavelengthZeroPointLine, WavelengthZeroPointRecord
from astrometricslib.pipelines.spectroscopy import pipeline as pipeline_module
from astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_zero_point import (
    MINIMUM_NEIGHBOR_STARS,
    NEIGHBOR_METHOD,
    NeighborStar,
    borrow_neighbor_shifts,
    measure_neighbor_shift,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point import (
    shift_wavelengths,
    zero_point_metrics,
)
from astrometricslib.pipelines.spectroscopy.test.test_result_diagnostics import _build_pipeline

ZERO_ORDER_ERROR_ANGSTROM = 17.0
EMISSION_REASON = (
    "the hydrogen lines are in emission, which the absorption-line references do not model; "
    "the template offset was not used"
)


def _applied(offset: float) -> WavelengthZeroPointRecord:
    """Build the record of a star whose own shift was applied.

    Parameters
    ----------
    offset : `float`
        Its offset, in Angstroms.

    Returns
    -------
    record : `WavelengthZeroPointRecord`
        An applied template-shift record.
    """
    return WavelengthZeroPointRecord(
        offset_angstrom=offset, uncertainty_angstrom=2.0, is_applied=True, method="template_shift"
    )


def _emission_star_record() -> WavelengthZeroPointRecord:
    """Build the record of an emission-line star whose own shift was refused.

    Returns
    -------
    record : `WavelengthZeroPointRecord`
        The gamma Cassiopeiae record of 2026-12-17: template offset -22 A,
        not applied, with the emission reason.
    """
    return WavelengthZeroPointRecord(
        offset_angstrom=-22.4,
        uncertainty_angstrom=2.7,
        is_applied=False,
        method="template_shift",
        reason=EMISSION_REASON,
    )


def _stack(
    neighbor_offsets: list[float], target: WavelengthZeroPointRecord, *, y_step: float = 0.0
) -> list[NeighborStar]:
    """Build the stars of one stack: the neighbors, then the star to correct.

    Parameters
    ----------
    neighbor_offsets : `list` [`float`]
        The offsets of the trusted neighbors, in Angstroms.
    target : `WavelengthZeroPointRecord`
        The record of the last star.
    y_step : `float`, optional
        The y pixel step between neighbors; the target sits at y = 1000.

    Returns
    -------
    stars : `list` [`NeighborStar`]
        The neighbors, then the target.
    """
    stars = [
        NeighborStar(500.0 + y_step * index, _applied(offset), False, ZERO_ORDER_ERROR_ANGSTROM)
        for index, offset in enumerate(neighbor_offsets)
    ]
    stars.append(NeighborStar(1000.0, target, False, ZERO_ORDER_ERROR_ANGSTROM))
    return stars


def test_emission_star_gets_the_neighbors_median() -> None:
    """An emission-line star borrows the median of five neighbors."""
    offsets = [-16.0, -7.0, 1.0, -18.0, -6.0]
    records = borrow_neighbor_shifts(_stack(offsets, _emission_star_record()))
    record = records[-1]
    assert record is not None
    assert record.is_applied
    assert record.method == NEIGHBOR_METHOD
    assert record.offset_angstrom == pytest.approx(float(np.median(offsets)))
    assert record.neighbor_star_count == 5
    assert record.neighbor_model == "median"
    scatter = float(np.std(offsets, ddof=1))
    stack_error = 1.2533 * scatter / np.sqrt(5)
    assert record.neighbor_scatter_angstrom == pytest.approx(scatter)
    assert record.uncertainty_angstrom == pytest.approx(
        float(np.hypot(stack_error, ZERO_ORDER_ERROR_ANGSTROM))
    )
    assert record.zero_order_position_err_angstrom == ZERO_ORDER_ERROR_ANGSTROM
    # The star's own refused measurement and its reason stay in the record.
    assert record.template_offset_angstrom is None
    assert "emission" in (record.reason or "")
    assert "5 other stars" in (record.reason or "")
    # The neighbors themselves are not changed.
    assert all(entry is None for entry in records[:-1])


def test_too_few_neighbors_give_no_shift_and_a_reason() -> None:
    """Too few neighbors leave the star unshifted, with the reason."""
    minimum = int(MINIMUM_NEIGHBOR_STARS.default)
    records = borrow_neighbor_shifts(_stack([-10.0] * (minimum - 1), _emission_star_record()))
    record = records[-1]
    assert record is not None
    assert not record.is_applied
    assert record.offset_angstrom == pytest.approx(-22.4)
    assert record.method == "template_shift"
    assert "no neighbor shift" in (record.reason or "")
    assert f"{minimum - 1} other stars" in (record.reason or "")
    assert "emission" in (record.reason or "")


def test_emission_extended_and_borrowed_neighbors_are_left_out() -> None:
    """Emission, extended and borrowed neighbors do not count."""
    emission_line = WavelengthZeroPointLine(
        name="Hydrogen lines together (emission)",
        rest_wavelength_angstrom=6562.8,
        measured_wavelength_angstrom=6549.0,
        offset_angstrom=-13.8,
        uncertainty_angstrom=2.0,
        depth=0.3,
        significance=20.0,
    )
    emission_neighbor = _applied(-100.0).model_copy(update={"lines": [emission_line]})
    borrowed_neighbor = _applied(-100.0).model_copy(update={"method": NEIGHBOR_METHOD})
    stars = _stack([-10.0, -12.0, -14.0], _emission_star_record())
    stars[:0] = [
        NeighborStar(600.0, emission_neighbor, False, ZERO_ORDER_ERROR_ANGSTROM),
        NeighborStar(700.0, _applied(-100.0), True, ZERO_ORDER_ERROR_ANGSTROM),
        NeighborStar(800.0, borrowed_neighbor, False, ZERO_ORDER_ERROR_ANGSTROM),
    ]
    record = borrow_neighbor_shifts(stars)[-1]
    assert record is not None
    assert record.neighbor_star_count == 3
    assert record.offset_angstrom == pytest.approx(-12.0)


def test_star_with_its_own_shift_is_unchanged() -> None:
    """A star whose own shift was applied is not touched."""
    stars = _stack([-10.0, -12.0, -14.0], _emission_star_record())
    stars.append(NeighborStar(900.0, _applied(-16.3), False, ZERO_ORDER_ERROR_ANGSTROM))
    records = borrow_neighbor_shifts(stars)
    assert records[-1] is None


def test_many_neighbors_give_a_line_in_y() -> None:
    """Eight or more neighbors give a straight line in y."""
    y_values = 100.0 * np.arange(10)
    offsets = -20.0 + 0.012 * y_values
    shift = measure_neighbor_shift(offsets.tolist(), y_values.tolist(), 1200.0)
    assert shift is not None
    assert shift.model == "linear in y"
    assert shift.offset_angstrom == pytest.approx(-20.0 + 0.012 * 1200.0)
    assert shift.scatter_angstrom == pytest.approx(0.0, abs=1e-9)
    # Fewer than eight stars use the median, whatever the slope.
    few = measure_neighbor_shift(offsets[:5].tolist(), y_values[:5].tolist(), 1200.0)
    assert few is not None
    assert few.model == "median"


def test_pipeline_step_moves_the_wavelengths_and_the_summary_ignores_it() -> None:
    """The pipeline step shifts a refused star and flags it."""
    pipeline = _build_pipeline("traced")
    pipeline.quantum_efficiency_curve = None
    wavelengths = np.linspace(4000.0, 7000.0, 300)

    def corrected_for(record: WavelengthZeroPointRecord) -> pipeline_module._CorrectedSpectrum:
        """Build a corrected spectrum with the given zero-point record.

        Parameters
        ----------
        record : `WavelengthZeroPointRecord`
            Its zero-point record.

        Returns
        -------
        corrected : `_CorrectedSpectrum`
            Wavelengths on a 10 A grid, shifted by the record when applied.
        """
        return pipeline_module._CorrectedSpectrum(
            rectangle=None,
            dispersion_angle=0.0,
            differential_refraction=None,
            zero_point=record,
            corrected_wavelengths=shift_wavelengths(wavelengths, record),
            quantum_efficiency_corrected_intensities=None,
        )

    class _Star:
        """A placement stand-in that names its star."""

        def __init__(self, star_id: str) -> None:
            """Name the star.

            Parameters
            ----------
            star_id : `str`
                Its id.
            """
            self.star_id = star_id

    offsets = [-16.0, -7.0, 1.0, -18.0, -6.0]
    extracted = [
        (_Star(f"n{index}"), True, {"target_pos": (100.0 * index, 500.0 + 10.0 * index)})
        for index in range(len(offsets) + 1)
    ]
    records = [_applied(offset) for offset in offsets] + [_emission_star_record()]
    corrected_by_index = {index: corrected_for(record) for index, record in enumerate(records)}
    corrected_by_index[len(records)] = None  # dropped below the feature limit
    extracted.append((_Star("dropped"), True, {"target_pos": (0.0, 0.0)}))
    updated = pipeline._apply_neighbor_zero_points(extracted, corrected_by_index)
    target = updated[len(offsets)]
    assert target.zero_point.method == NEIGHBOR_METHOD
    median = float(np.median(offsets))
    assert np.allclose(target.corrected_wavelengths, wavelengths - median)
    assert updated[len(records)] is None
    # The neighbors keep their own corrections.
    assert updated[0] is corrected_by_index[0]
    names = [metric.name for metric in zero_point_metrics(target.zero_point)[0]]
    assert "wavelength_zero_point_from_neighbors" in names
