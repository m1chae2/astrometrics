"""Purpose: Unit tests for the three-layer equipment correction (issue #269).

Description: Checks the fixed shape (layer 1) against a known injected
response, the stack tilt (layer 2) and air-band correction (layer 3) with
their leave-one-out and minimum-star rules, the rule that decides when the
shape is built again, the "at least as good" rejection of a worse version, the
A-star drift notice, the setup identity (camera, grating, focal length), the
detection limits measured again on the same triggers and kept only when they
pass the guard, and the library tables (made again on open, versions counted
up, a rejected version never current). The spectra are the bundled
reference spectra times a known response, so the right answer is known.
"""

import json
import logging
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from astrometricslib._internal.drivers.library_tables import (
    forget_checked_databases,
    open_library_database,
)
from astrometricslib.models.stellar_spectrum import InstrumentResponseRecord
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
from astrometricslib.pipelines.spectroscopy.pre_processing import equipment_rebuild
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction import (
    NO_GRATING,
    REFERENCE_AIRMASS,
    EquipmentSetup,
    ShapeFit,
    StackSpectrum,
    TypedSpectrum,
    _agreeing,
    _grid,
    _reference_on,
    _tilt_decision,
    _weighted_band_profile,
    a_star_drift,
    a_star_drift_with_reason,
    build_shape,
    compare_scores,
    is_a_star_check_star,
    is_calibration_star,
    measure_tilt_and_ripple,
    plan_stack_corrections,
    should_rebuild,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction_store import (
    ACCEPTED,
    REJECTED,
    EquipmentCorrectionStore,
    StoredDetectionLimits,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_rebuild import (
    prepare_equipment_response,
    setup_fingerprint,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    apply_instrument_response,
    load_instrument_response,
    response_from_library_shape,
)
from astrometricslib.pipelines.spectroscopy.processing.detection_limit_measurement import MeasuredLimits

_SETUP = EquipmentSetup("ZWO ASI 533MM Pro", "Star Analyzer 200", 405.0)
_WAVELENGTH = np.arange(4000.0, 8200.0, 5.0)
_TYPES = ("B9V", "A0V", "A2V", "A5V", "F0V", "F5V", "G2V", "A3V")


def _tilt(wavelength: np.ndarray, per_1000: float) -> np.ndarray:
    """Give the log of a straight-line tilt.

    Returns
    -------
    log_tilt : `numpy.ndarray`
        ``per_1000`` times the distance from 6000 A, in thousands of A.
    """
    return per_1000 * (wavelength - 6000.0) / 1000.0


def _shape(wavelength: np.ndarray) -> np.ndarray:
    """Give the log of a smooth response with a blue rise and a red fall.

    Returns
    -------
    log_shape : `numpy.ndarray`
        A gentle curve, in natural-log units.
    """
    scaled = (wavelength - 6000.0) / 2000.0
    return 0.4 * scaled - 0.5 * scaled**2


def _air_band(wavelength: np.ndarray, depth: float) -> np.ndarray:
    """Give the log of an oxygen A band dip.

    Returns
    -------
    log_dip : `numpy.ndarray`
        A Gaussian dip near 7610 A, 40 A wide.
    """
    return np.log(1.0 - depth * np.exp(-0.5 * ((wavelength - 7610.0) / 40.0) ** 2))


def _typed(
    label: str,
    log_response: Callable[[np.ndarray], np.ndarray],
    *,
    index: int = 0,
    stack_key: int = 1,
    airmass: float = 1.0,
    snr: float = 300.0,
) -> TypedSpectrum:
    """Make a typed spectrum: a bundled reference times a known response.

    Returns
    -------
    spectrum : `TypedSpectrum`
        The spectrum of a star whose catalog type is `label`.
    """
    flux = _reference_on(_WAVELENGTH, label, None, None) * np.exp(log_response(_WAVELENGTH))
    return TypedSpectrum(
        star_id=f"star-{stack_key}-{index}",
        name=f"Star {stack_key}-{index}",
        stack_key=stack_key,
        night=f"2026-12-{10 + stack_key:02d}",
        catalog_type=label,
        signal_to_noise=snr,
        is_emission=False,
        reddening_ebv=None,
        airmass=airmass,
        wavelength_angstrom=_WAVELENGTH,
        flux=flux,
    )


def _stack(
    labels: tuple[str, ...], log_response: Callable[[np.ndarray], np.ndarray], *, snr: float = 300.0
) -> list[StackSpectrum]:
    """Make the stars of one stack, with the same response on every star.

    Returns
    -------
    stars : `list` [`StackSpectrum`]
        One star for each label, with index 0, 1, 2 and so on.
    """
    return [
        StackSpectrum(
            index=index,
            catalog_type=label,
            signal_to_noise=snr,
            reddening_ebv=None,
            name=f"Star {index}",
            wavelength_angstrom=_WAVELENGTH,
            flux=_reference_on(_WAVELENGTH, label, None, None) * np.exp(log_response(_WAVELENGTH)),
        )
        for index, label in enumerate(labels)
    ]


@pytest.mark.parametrize(
    ("catalog_type", "snr", "emission", "expected"),
    [
        ("A0V", 100.0, False, True),
        ("B7V", 60.0, False, True),
        ("F5V", 80.0, False, True),
        ("B9III", 80.0, False, True),
        ("A0V", 20.0, False, False),
        ("A0V", None, False, False),
        ("A0V", 100.0, True, False),
        ("G8III", 100.0, False, False),
        ("B2Ia", 100.0, False, False),
        ("A2II", 100.0, False, False),
        ("K2V", 100.0, False, False),
        ("A0p", 100.0, False, False),
        ("B8Ve", 100.0, False, False),
        ("M3", 100.0, False, False),
        ("A", 100.0, False, False),
        (None, 100.0, False, False),
        ("A1.5IV", 100.0, False, True),
        ("B8.5Ib-II", 100.0, False, False),
        ("A0Va", 100.0, False, True),
        ("A0V(kn)", 100.0, False, True),
        ("B3:V", 100.0, False, True),
        ("A8/F0III", 100.0, False, False),
        ("G7III + A2m", 100.0, False, False),
    ],
)
def test_calibration_star_rules(
    catalog_type: str | None, snr: float | None, emission: bool, expected: bool
) -> None:
    """A star calibrates with a typed digit, good signal and no oddities."""
    assert is_calibration_star(catalog_type, snr, emission) is expected


def test_vega_never_calibrates() -> None:
    """Vega's saturated spectrum is left out whatever its type says."""
    assert not is_calibration_star("A0V", 5000.0, False, "Vega")


@pytest.mark.parametrize(
    ("catalog_type", "expected"),
    [
        ("A0V", True),
        ("A3IV", True),
        ("A1Va", True),
        ("A1.5IV", True),
        ("A0V(kn)", True),
        ("A4V", False),
        ("A0III", False),
        ("A2", False),
        ("F0V", False),
        ("B8.5Ib-II", False),
        ("B3:V", False),
        ("A8/F0III", False),
        ("G7III + A2m", False),
    ],
)
def test_a_star_check_rules(catalog_type: str, expected: bool) -> None:
    """Only A0 to A3 dwarfs and subgiants with a good spectrum are checked."""
    assert is_a_star_check_star(catalog_type, 100.0, False, "HD 1", 0.05) is expected
    assert not is_a_star_check_star(catalog_type, 20.0, False, "HD 1", 0.05)


def test_vega_is_never_a_check_star() -> None:
    """A name on the exclusion list is never a check star."""
    assert not is_a_star_check_star("A0Va", 3000.0, False, "Vega", 0.0)
    assert not is_a_star_check_star("A0Va", 3000.0, False, "HD 172167", 0.0)


def test_a_star_with_unknown_reddening_is_not_a_check_star() -> None:
    """With no catalog E(B-V), dust would read as tilt, so skip."""
    assert not is_a_star_check_star("A0V", 100.0, False, "HD 1", None)
    assert not is_a_star_check_star("A0V", 100.0, False, "HD 1", float("nan"))
    assert is_a_star_check_star("A0V", 100.0, False, "HD 1", 0.0)


def test_the_check_reference_is_reddened_by_the_catalog_value() -> None:
    """A known E(B-V) reddens the reference the star is compared to."""
    wavelength = _WAVELENGTH
    reddened = _reference_on(wavelength, "A0V", 0.1, None)
    tilt, _ = measure_tilt_and_ripple(wavelength, reddened, "A0V", 0.1, None) or (None, None)
    assert tilt is not None
    assert abs(tilt) < 0.005
    bare, _ = measure_tilt_and_ripple(wavelength, reddened, "A0V", None, None) or (None, None)
    assert bare is not None
    assert bare > 0.04


def test_shape_recovers_a_known_response() -> None:
    """Layer 1 gives back the response the spectra were made with."""
    spectra = [_typed(label, _shape, index=index) for index, label in enumerate(_TYPES)]
    shape = build_shape(spectra, None)
    assert shape is not None
    assert len(shape.star_ids) == len(_TYPES)
    assert shape.night_count == 1
    true = _shape(shape.wavelength_angstrom)
    difference = shape.log_shape - true
    difference -= np.median(difference)
    clear = (shape.wavelength_angstrom > 4400) & (shape.wavelength_angstrom < 7400)
    away_from_lines = clear & (np.abs(shape.wavelength_angstrom - 4861) > 250)
    assert np.sqrt(np.mean(difference[away_from_lines] ** 2)) < 0.03


def test_shape_ignores_a_star_that_does_not_match() -> None:
    """One misidentified star among many does not move the shape."""
    spectra = [_typed(label, _shape, index=index) for index, label in enumerate(_TYPES)]
    wrong = _typed("A0V", lambda w: _shape(w) + _tilt(w, 0.8), index=99)
    clean = build_shape(spectra, None)
    mixed = build_shape([*spectra, wrong], None)
    assert clean is not None
    assert mixed is not None
    assert np.max(np.abs(mixed.log_shape - clean.log_shape)) < 0.05


def test_shape_needs_enough_stars() -> None:
    """With fewer stars than the minimum no shape is built."""
    assert build_shape([_typed("A0V", _shape, index=index) for index in range(3)], None) is None


@pytest.mark.parametrize(
    ("last_count", "count", "last_print", "print_now", "expected"),
    [
        (None, 50, None, "a", "no version"),
        (50, 50, "a", "b", "changed"),
        (50, 61, "a", "a", "grew"),
        (50, 59, "a", "a", None),
        (50, 50, "a", "a", None),
        (50, 40, "a", "a", None),
    ],
)
def test_rebuild_triggers(
    last_count: int | None, count: int, last_print: str | None, print_now: str, expected: str | None
) -> None:
    """The shape is built with no version, a changed setup or 20% growth."""
    reason = should_rebuild(last_count, count, last_print, print_now)
    if expected is None:
        assert reason is None
    else:
        assert reason is not None
        assert expected in reason


def _corrected(star: StackSpectrum, correction: Any) -> np.ndarray:
    """Apply a stack correction to a star's flux.

    Returns
    -------
    flux : `numpy.ndarray`
        The star's brightness after layers 2 and 3.
    """
    return star.flux * correction.factor_at(star.wavelength_angstrom)


def test_stack_tilt_is_removed_from_every_star() -> None:
    """Layer 2 takes the stack's tilt out of each star, from other stars."""
    labels = ("A0V", "A2V", "A5V", "F0V", "F5V", "G2V")
    stars = _stack(labels, lambda w: _tilt(w, 0.12))
    corrections, notes = plan_stack_corrections(stars, None)
    assert notes == []
    for star in stars:
        assert corrections[star.index].is_tilt_applied
        scores = measure_tilt_and_ripple(
            star.wavelength_angstrom, _corrected(star, corrections[star.index]), star.catalog_type, None, None
        )
        before = measure_tilt_and_ripple(star.wavelength_angstrom, star.flux, star.catalog_type, None, None)
        assert before is not None
        assert scores is not None
        assert abs(scores[0]) < 0.03 < abs(before[0])


def test_a_stars_own_spectrum_never_sets_its_own_correction() -> None:
    """One star's spectrum changes the others' corrections, not its own."""
    labels = ("A0V", "A2V", "A5V", "F0V", "F5V", "G2V")
    # Each star leans a little differently, so the median of the others moves
    # when one of them changes.
    stars = [
        StackSpectrum(**{
            **star.__dict__,
            "flux": star.flux * np.exp(_tilt(_WAVELENGTH, 0.02 + 0.02 * star.index)),
        })
        for star in _stack(labels, lambda w: np.zeros_like(w))
    ]
    corrections, _ = plan_stack_corrections(stars, None)
    changed = list(stars)
    changed[0] = StackSpectrum(**{
        **stars[0].__dict__,
        "flux": stars[0].flux * np.exp(_tilt(_WAVELENGTH, 0.3)),
    })
    after, _ = plan_stack_corrections(changed, None)
    assert np.array_equal(corrections[0].log_divisor, after[0].log_divisor)
    assert not np.allclose(corrections[1].log_divisor, after[1].log_divisor)


@pytest.mark.parametrize("count", [1, 2])
def test_a_stack_with_too_few_typed_stars_is_left_alone(count: int) -> None:
    """Under five typed stars the stack keeps layer 1 and says why."""
    stars = _stack(("A0V", "F5V")[:count], lambda w: _tilt(w, 0.1))
    corrections, notes = plan_stack_corrections(stars, None)
    assert corrections == {}
    assert any("stack tilt not applied" in note for note in notes)


@pytest.mark.parametrize("count", [3, 4])
def test_three_or_four_calibrators_give_no_tilt_and_say_why(count: int) -> None:
    """Three or four calibrators are too few to screen, so no tilt."""
    stars = _stack(("A0V", "A2V", "A5V", "F0V")[:count], lambda w: _tilt(w, 0.1))
    corrections, notes = plan_stack_corrections(stars, None)
    assert not any(correction.is_tilt_applied for correction in corrections.values())
    assert (
        f"stack tilt not applied: {count} calibrator(s), 5 needed to screen them against each other" in notes
    )


def test_five_calibrators_leave_each_calibrator_four_others_and_no_tilt() -> None:
    """In a stack of exactly five, each calibrator has four others: no tilt."""
    stars = _stack(("A0V", "A2V", "A5V", "F0V", "F5V"), lambda w: _tilt(w, 0.1))
    corrections, _ = plan_stack_corrections(stars, None)
    assert not any(correction.is_tilt_applied for correction in corrections.values())


def _stack_with_tilts(tilts: tuple[float, ...]) -> list[StackSpectrum]:
    """Make a stack of typed stars, each with its own tilt per 1000 A.

    Returns
    -------
    stars : `list` [`StackSpectrum`]
        One star for each tilt, of types A0V, A2V, A5V and so on.
    """
    types = ("A0V", "A2V", "A5V", "F0V", "F5V", "G2V", "A3V", "F2V")
    stars = []
    for index, tilt in enumerate(tilts):
        star = _stack((types[index],), lambda w, tilt=tilt: _tilt(w, tilt))[0]
        stars.append(StackSpectrum(**{**star.__dict__, "index": index, "name": f"Star {index}"}))
    return stars


def _rows_with_tilts(tilts: tuple[float, ...]) -> np.ndarray:
    """Give the calibrators' log ratios for stars of the given tilts.

    Returns
    -------
    rows : `numpy.ndarray`
        One row per tilt: a line through zero at 6000 A, on the grid.
    """
    grid = _grid()
    return np.array([_tilt(grid, tilt) for tilt in tilts])


def test_the_tilt_screen_rejects_one_wild_star_among_five() -> None:
    """With five calibrators the star far from the other four is left out."""
    masked = np.zeros(_grid().size, dtype=bool)
    keep = _agreeing(_rows_with_tilts((0.10, 0.12, 0.14, 0.11, 1.2)), masked)
    assert keep.tolist() == [True, True, True, True, False]


def test_the_tilt_screen_keeps_five_agreeing_stars() -> None:
    """Five calibrators with ordinary scatter all stay."""
    masked = np.zeros(_grid().size, dtype=bool)
    keep = _agreeing(_rows_with_tilts((0.08, 0.10, 0.13, 0.11, 0.09)), masked)
    assert keep.all()


def test_the_tilt_screen_keeps_four_stars_even_with_a_wild_one() -> None:
    """With under five rows the screen keeps every row."""
    masked = np.zeros(_grid().size, dtype=bool)
    keep = _agreeing(_rows_with_tilts((0.10, 0.12, 0.14, 1.2)), masked)
    assert keep.all()


def test_a_tilt_within_its_noise_is_not_applied_and_says_why() -> None:
    """Five calibrators that scatter around zero give no tilt."""
    masked = np.zeros(_grid().size, dtype=bool)
    curve, keep, reason = _tilt_decision(_rows_with_tilts((-0.04, 0.03, 0.05, -0.02, 0.0)), masked)
    assert curve is None
    assert keep.all()
    assert reason is not None
    assert "within its noise allowance" in reason


def test_a_clearly_nonzero_tilt_is_applied() -> None:
    """Five calibrators that agree on a tilt well above scatter give it."""
    masked = np.zeros(_grid().size, dtype=bool)
    curve, _keep, reason = _tilt_decision(_rows_with_tilts((0.11, 0.12, 0.13, 0.12, 0.11)), masked)
    assert reason is None
    assert curve is not None
    assert curve[-1] > curve[0]


def test_five_calibrators_with_one_outlier_give_the_tilt_of_the_other_four() -> None:
    """The outlier is screened out and the four that agree give the tilt."""
    masked = np.zeros(_grid().size, dtype=bool)
    curve, keep, reason = _tilt_decision(_rows_with_tilts((0.11, 0.12, 0.13, 0.12, 1.5)), masked)
    assert keep.tolist() == [True, True, True, True, False]
    assert reason is None
    assert curve is not None


def test_four_calibrators_give_no_tilt_and_say_why() -> None:
    """Under five calibrators the reason names the count."""
    masked = np.zeros(_grid().size, dtype=bool)
    curve, keep, reason = _tilt_decision(_rows_with_tilts((0.1, 0.11, 0.12, 1.5)), masked)
    assert curve is None
    assert keep.all()
    assert reason == "4 calibrator(s), 5 needed to screen them against each other"


def test_a_stack_names_the_wild_calibrator_and_applies_the_tilt_of_the_rest() -> None:
    """The plan leaves a disagreeing star out, says so, and tilts the rest."""
    stars = _stack_with_tilts((0.10, 0.12, 0.14, 0.11, 0.13, 0.12, 1.2))
    corrections, notes = plan_stack_corrections(stars, None)
    assert any("Star 6" in note and "disagree" in note for note in notes)
    assert corrections[0].is_tilt_applied


def test_a_stack_with_a_tilt_inside_its_noise_records_no_tilt() -> None:
    """The per-star flag is false and the log says the tilt is within noise."""
    stars = _stack_with_tilts((-0.02, 0.03, 0.0, -0.03, 0.02))
    corrections, notes = plan_stack_corrections(stars, None)
    assert not any(correction.is_tilt_applied for correction in corrections.values())
    assert any("stack tilt not applied" in note for note in notes)


def test_untyped_stars_get_the_stacks_tilt() -> None:
    """A field star with no catalog type is corrected by the typed stars."""
    typed = _stack(("A0V", "A2V", "A5V", "F0V", "G2V"), lambda w: _tilt(w, 0.1))
    untyped = StackSpectrum(
        index=10,
        catalog_type=None,
        signal_to_noise=None,
        reddening_ebv=None,
        name="",
        wavelength_angstrom=_WAVELENGTH,
        flux=_reference_on(_WAVELENGTH, "F5V", None, None) * np.exp(_tilt(_WAVELENGTH, 0.1)),
    )
    corrections, _ = plan_stack_corrections([*typed, untyped], None)
    scores = measure_tilt_and_ripple(_WAVELENGTH, _corrected(untyped, corrections[10]), "F5V", None, None)
    assert scores is not None
    assert abs(scores[0]) < 0.03


def _a_band_depth(star: StackSpectrum, correction: Any) -> float:
    """Measure how deep the oxygen A band is in a star's flux.

    Returns
    -------
    depth : `float`
        One minus the lowest value near 7610 A against the flanks.
    """
    flux = star.flux if correction is None else _corrected(star, correction)
    reference = _reference_on(_WAVELENGTH, star.catalog_type, None, None)
    ratio = flux / reference
    flank = ((_WAVELENGTH > 7400) & (_WAVELENGTH < 7480)) | ((_WAVELENGTH > 7740) & (_WAVELENGTH < 7820))
    line = np.polyfit(_WAVELENGTH[flank], ratio[flank], 1)
    inside = np.abs(_WAVELENGTH - 7610) < 60
    return float(1.0 - np.min(ratio[inside] / np.polyval(line, _WAVELENGTH[inside])))


def test_air_bands_are_removed_with_enough_hot_stars() -> None:
    """Layer 3 removes the air band when enough A or B stars share it."""
    labels = ("B9V", "A0V", "A2V", "A5V", "A3V", "F5V")
    stars = _stack(labels, lambda w: _air_band(w, 0.2))
    corrections, notes = plan_stack_corrections(stars, None)
    assert not any("air-band" in note for note in notes)
    for star in stars:
        assert corrections[star.index].is_telluric_applied
        assert _a_band_depth(star, None) > 0.15
        assert _a_band_depth(star, corrections[star.index]) < 0.05


def _noisy(star: StackSpectrum, scatter: float, dip: float) -> StackSpectrum:
    """Make a copy of a star with random scatter and a fake deep air band.

    Returns
    -------
    star : `StackSpectrum`
        The star with log flux scatter of `scatter` and an extra A-band dip
        of depth `dip`.
    """
    noise = np.random.default_rng(star.index).normal(0.0, scatter, _WAVELENGTH.size)
    return StackSpectrum(**{**star.__dict__, "flux": star.flux * np.exp(noise + _air_band(_WAVELENGTH, dip))})


def test_noisy_hot_stars_are_left_out_of_the_air_band_profile() -> None:
    """Faint stars with fake deep bands do not deepen the correction."""
    labels = ("B9V", "A0V", "A2V", "A5V", "A3V", "B9V", "F5V", "G2V")
    stars = _stack(labels, lambda w: _air_band(w, 0.2))
    mixed = [_noisy(star, 0.4, 0.8) if star.index in (4, 5) else star for star in stars]
    clean, _ = plan_stack_corrections(stars, None)
    corrections, _ = plan_stack_corrections(mixed, None)
    assert corrections[7].is_telluric_applied
    assert np.allclose(corrections[7].log_divisor, clean[7].log_divisor, atol=0.02)
    assert _a_band_depth(stars[7], corrections[7]) < 0.05


def test_too_few_quiet_hot_stars_skip_the_air_band_layer_with_a_note() -> None:
    """With under three quiet A or B stars layer 3 is skipped and says so."""
    labels = ("B9V", "A0V", "A2V", "A5V", "A3V", "F5V", "G2V")
    stars = _stack(labels, lambda w: _air_band(w, 0.2))
    mixed = [_noisy(star, 0.4, 0.8) if star.index in (2, 3, 4) else star for star in stars]
    corrections, notes = plan_stack_corrections(mixed, None)
    assert any("2 A or B star(s) quiet enough at the A band, 3 needed" in note for note in notes)
    assert all(not correction.is_telluric_applied for correction in corrections.values())


def test_the_weighted_air_band_profile_is_a_weighted_median() -> None:
    """A star over half the weight decides; equal weights give the median."""
    grid = _grid()
    grid_size = grid.size
    profiles = np.array([np.full(grid_size, -0.2), np.full(grid_size, -0.4), np.full(grid_size, -0.1)])
    # Weights 400, 25 and 25: the first star holds most of the weight.
    quiet = _weighted_band_profile(profiles, np.tile([[0.05], [0.2], [0.2]], (1, 3)), None, float("inf"))
    equal = _weighted_band_profile(profiles, np.full((3, 3), 0.1), None, float("inf"))
    in_band = (grid >= 7500.0) & (grid <= 7700.0)
    assert np.allclose(quiet[in_band], -0.2)
    assert np.allclose(equal[in_band], -0.2)
    assert np.allclose(equal[(grid < 6000.0)], 0.0)


def test_one_stars_fake_dip_in_one_band_does_not_pull_the_profile() -> None:
    """One quiet star's fake water dip does not pull the band."""
    grid = _grid()
    grid_size = grid.size
    water = (grid >= 7160.0) & (grid <= 7340.0)
    honest = np.zeros(grid_size)
    honest[water] = -0.06
    fake = honest.copy()
    fake[water] = -0.9
    profiles = np.array([honest, honest * 1.1, fake])
    # The fake star is the quietest at the A band, so a mean would lean to it.
    noises = np.array([[0.05, 0.08, 0.10], [0.05, 0.08, 0.10], [0.05, 0.07, 0.02]])
    result = _weighted_band_profile(profiles, noises, None, float("inf"))
    assert np.allclose(result[water], -0.06, atol=0.02)


def test_air_bands_are_left_alone_with_two_hot_stars() -> None:
    """With two A or B stars the air bands are left alone, with a note."""
    stars = _stack(("A0V", "A2V", "F0V", "F5V", "G2V", "F2V"), lambda w: _air_band(w, 0.2))
    corrections, notes = plan_stack_corrections(stars, None)
    assert any("air-band" in note for note in notes)
    assert all(not correction.is_telluric_applied for correction in corrections.values())


def test_a_stars_air_bands_come_from_other_stars_only() -> None:
    """A hot star's own band never sets its own correction."""
    labels = ("B9V", "A0V", "A2V", "A5V", "A3V", "F5V")
    stars = _stack(labels, lambda w: _air_band(w, 0.2))
    base, _ = plan_stack_corrections(stars, None)
    changed = list(stars)
    changed[1] = StackSpectrum(**{
        **stars[1].__dict__,
        "flux": stars[1].flux * np.exp(_air_band(_WAVELENGTH, 0.5)),
    })
    after, _ = plan_stack_corrections(changed, None)
    # The star's own band may move the profile by one grid step (its position),
    # never by its depth: 0.5 deeper would show as a change of about 0.3.
    assert np.allclose(base[1].log_divisor, after[1].log_divisor, atol=0.03)


def test_one_odd_a_star_gives_no_drift_notice() -> None:
    """One star far from the rest never raises the notice."""
    assert a_star_drift([(0.4, 0.02), (0.0, 0.02), (0.01, 0.02), (-0.01, 0.02), (0.0, 0.03)]) is None


def test_several_a_stars_leaning_the_same_way_give_a_notice() -> None:
    """Six A stars leaning the same way, interval above zero, give a notice."""
    notice = a_star_drift([
        (0.06, 0.02),
        (0.05, 0.02),
        (0.07, 0.02),
        (0.08, 0.02),
        (0.05, 0.02),
        (0.04, 0.02),
    ])
    assert notice is not None
    assert "red" in notice


def test_stars_leaning_blue_give_a_blue_notice() -> None:
    """The same rule works for a tilt toward the blue."""
    notice = a_star_drift([(-0.06, 0.02), (-0.05, 0.02), (-0.07, 0.02), (-0.08, 0.02), (-0.05, 0.02)])
    assert notice is not None
    assert "blue" in notice


def test_a_median_beyond_the_limit_whose_interval_reaches_zero_gives_no_notice() -> None:
    """A median over the limit with an interval reaching zero is no drift."""
    assert a_star_drift([(0.06, 0.02), (0.05, 0.02), (0.07, 0.02), (-0.2, 0.02), (-0.15, 0.02)]) is None


def test_fewer_than_the_minimum_stars_give_no_notice(caplog: pytest.LogCaptureFixture) -> None:
    """Four stars leaning red are too few; the check logs it at info."""
    with caplog.at_level(logging.INFO):
        assert a_star_drift([(0.08, 0.02), (0.07, 0.02), (0.09, 0.02), (0.1, 0.02)]) is None
    assert "skipped" in caplog.text


def test_the_eight_stored_checks_of_the_real_library_give_no_notice() -> None:
    """The eight stored tilts never raise the notice."""
    tilts = [-0.086, 0.108, 0.011, 0.472, 0.140, -0.091, -0.031, 0.183]
    assert a_star_drift([(tilt, 0.03) for tilt in tilts]) is None


def test_a_stars_leaning_opposite_ways_give_no_notice() -> None:
    """Large tilts of both signs are scatter, not a drift."""
    assert a_star_drift([(0.08, 0.02), (-0.08, 0.02), (0.07, 0.02), (-0.07, 0.02), (0.0, 0.02)]) is None


def test_a_high_ripple_in_most_recent_a_stars_gives_a_notice() -> None:
    """Most recent A stars with a ripple over the limit raise a notice."""
    assert (
        a_star_drift([(0.0, 0.09), (0.0, 0.08), (0.0, 0.1), (0.0, 0.09), (0.0, 0.08), (0.0, 0.02)])
        is not None
    )


def test_a_response_built_from_the_library_table_is_applied_like_the_json_one() -> None:
    """A table response divides by the exp of its table and is NaN outside."""
    wavelength = np.arange(4200.0, 8004.0, 4.0)
    response = response_from_library_shape(
        "Cam", wavelength, np.full(wavelength.size, np.log(2.0)), 3, 55, 1.0
    )
    result = apply_instrument_response(
        np.array([4100.0, 5000.0, 7000.0]), np.array([2.0, 2.0, 2.0]), response
    )
    assert np.isnan(result[0])
    assert result[1:] == pytest.approx([1.0, 1.0])
    assert response.version == 3
    assert response.reference_airmass == REFERENCE_AIRMASS


def test_a_spectrum_record_made_before_the_versions_reads_with_no_version() -> None:
    """An older stored record has no version or stack flags and still reads."""
    record = InstrumentResponseRecord.model_validate({"is_applied": True, "camera_name": "Cam"})
    assert record.version is None
    assert record.is_stack_tilt_applied is None
    assert record.is_stack_telluric_applied is None


@pytest.fixture
def store(tmp_path: Path) -> EquipmentCorrectionStore:
    """Give a store on a new library database.

    Returns
    -------
    store : `EquipmentCorrectionStore`
        A store whose tables are made on the first open.
    """
    forget_checked_databases()
    database = str(tmp_path / "library" / "astrometrics.db")
    open_library_database(database).close()
    return EquipmentCorrectionStore(database, None)


def _fit(star_count: int = 6) -> ShapeFit:
    """Make a small shape to store.

    Returns
    -------
    shape : `ShapeFit`
        A flat shape built from `star_count` stars on two nights.
    """
    grid = np.arange(4200.0, 8004.0, 4.0)
    return ShapeFit(grid, np.zeros(grid.size), tuple(f"s{n}" for n in range(star_count)), 2)


def _save(store: EquipmentCorrectionStore, status: str, count: int = 60) -> int:
    """Save one attempt for the setup ``cam``.

    Returns
    -------
    version : `int`
        The version number given.
    """
    return store.save_attempt(
        "cam",
        status=status,
        fingerprint="print",
        typed_spectrum_count=count,
        shape=_fit(),
        code_version="test",
        detail={},
    )


def test_the_tables_are_made_on_open_and_opening_again_changes_nothing(tmp_path: Path) -> None:
    """An older library gets the empty tables; opening again is harmless."""
    forget_checked_databases()
    database = str(tmp_path / "astrometrics.db")
    connection = open_library_database(database)
    for table in ("equipment_corrections", "equipment_a_star_checks", "equipment_detection_limits"):
        connection.execute(f"DROP TABLE {table}")
    connection.commit()
    connection.close()
    forget_checked_databases()
    connection = open_library_database(database)
    connection.execute("INSERT INTO equipment_detection_limits VALUES ('cam', 1, 'now', '{}')")
    connection.commit()
    connection.close()
    forget_checked_databases()
    connection = open_library_database(database)
    names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    rows = connection.execute("SELECT COUNT(*) FROM equipment_detection_limits").fetchone()[0]
    connection.close()
    assert {"equipment_corrections", "equipment_a_star_checks", "equipment_detection_limits"} <= names
    assert rows == 1


def test_versions_count_up_and_a_rejected_one_is_never_current(store: EquipmentCorrectionStore) -> None:
    """Each attempt gets the next version; only an accepted one is current."""
    assert store.current_shape("cam") is None
    assert store.latest_attempt("cam") is None
    assert _save(store, ACCEPTED) == 1
    assert _save(store, REJECTED, count=80) == 2
    current = store.current_shape("cam")
    assert current is not None
    assert current.version == 1
    assert current.star_count == 6
    assert current.night_count == 2
    attempt = store.latest_attempt("cam")
    assert attempt is not None
    assert (attempt.version, attempt.status, attempt.typed_spectrum_count) == (2, REJECTED, 80)


def _add_star(store: EquipmentCorrectionStore, star_key: int, star_id: str, name: str, catalog: dict) -> None:
    """Put a star's library record into the store's database."""
    connection = sqlite3.connect(store.database_path)
    connection.execute(
        "INSERT INTO stellar_objects (star_key, id, name, has_spectra, has_photometry, data_json) "
        "VALUES (?, ?, ?, 1, 0, ?)",
        (star_key, star_id, name, json.dumps({"catalog": catalog})),
    )
    connection.commit()
    connection.close()


def test_a_star_checks_keep_one_row_for_a_star_and_stack_and_read_newest_first(
    store: EquipmentCorrectionStore,
) -> None:
    """A second check of the same star and stack replaces the first."""
    _add_star(store, 1, "a", "HD 1", {"spectral_type": "A0V", "reddening_ebv": 0.1})
    _add_star(store, 2, "b", "HD 2", {"spectral_type": "A1V", "reddening_ebv": 0.0})
    first = {
        "star_id": "a",
        "stack_id": "t/c/f",
        "response_version": 1,
        "signal_to_noise": 100.0,
        "tilt_per_1000_angstrom": 0.01,
        "ripple": 0.02,
    }
    store.record_a_star_checks("cam", [first])
    store.record_a_star_checks("cam", [{**first, "tilt_per_1000_angstrom": 0.05}])
    store.record_a_star_checks("cam", [{**first, "star_id": "b"}])
    checks = store.recent_a_star_checks("cam", 10)
    assert len(checks) == 2
    assert (0.05, 0.02) in checks


def test_stored_checks_that_no_longer_qualify_are_not_read(store: EquipmentCorrectionStore) -> None:
    """Vega, no E(B-V) and a missing star never feed the decision."""
    _add_star(store, 1, "ok", "HD 1", {"spectral_type": "A0V", "reddening_ebv": 0.1})
    _add_star(store, 2, "vega", "Vega", {"spectral_type": "A0Va", "reddening_ebv": 0.0})
    _add_star(store, 3, "dusty", "HD 3", {"spectral_type": "A0V", "reddening_ebv": None})
    base = {
        "stack_id": "t/c/f",
        "response_version": 1,
        "signal_to_noise": 100.0,
        "tilt_per_1000_angstrom": 0.2,
        "ripple": 0.02,
    }
    store.record_a_star_checks("cam", [{**base, "star_id": name} for name in ("ok", "vega", "dusty", "gone")])
    assert store.recent_a_star_checks("cam", 10) == [(0.2, 0.02)]


class _FakeStore:
    """A store in memory that gives typed spectra and keeps what is saved."""

    def __init__(self, spectra: list[TypedSpectrum]) -> None:
        """Hold the spectra and an empty list of attempts."""
        self.spectra = spectra
        self.attempts: list[dict] = []
        self.limits: list[dict] = []

    def count_calibration_spectra(self, setup: EquipmentSetup) -> int:
        """Count the spectra.

        Returns
        -------
        count : `int`
            How many spectra there are.
        """
        return len(self.spectra)

    def typed_spectra(self, setup: EquipmentSetup) -> list[TypedSpectrum]:
        """Give the spectra.

        Returns
        -------
        spectra : `list` [`TypedSpectrum`]
            The spectra.
        """
        return self.spectra

    def latest_attempt(self, setup_key: str) -> Any:
        """Give the newest attempt.

        Returns
        -------
        attempt : `EquipmentAttempt` or `None`
            The newest attempt, or `None` when there is none.
        """
        if not self.attempts:
            return None
        from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction_store import (
            EquipmentAttempt,
        )

        last = self.attempts[-1]
        return EquipmentAttempt(last["version"], last["status"], last["fingerprint"], last["count"])

    def current_shape(self, setup_key: str) -> Any:
        """Give the newest accepted shape.

        Returns
        -------
        shape : `StoredShape` or `None`
            The shape, or `None` when none was accepted.
        """
        from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction_store import (
            StoredShape,
        )

        accepted = [attempt for attempt in self.attempts if attempt["status"] == ACCEPTED]
        if not accepted:
            return None
        shape = accepted[-1]["shape"]
        return StoredShape(
            accepted[-1]["version"],
            shape.wavelength_angstrom,
            shape.log_shape,
            len(shape.star_ids),
            shape.night_count,
        )

    def save_attempt(
        self,
        setup_key: str,
        *,
        status: str,
        fingerprint: str,
        typed_spectrum_count: int,
        shape: ShapeFit,
        code_version: str,
        detail: dict[str, Any],
    ) -> int:
        """Keep an attempt.

        Returns
        -------
        version : `int`
            The version given.
        """
        version = len(self.attempts) + 1
        self.attempts.append({
            "version": version,
            "status": status,
            "fingerprint": fingerprint,
            "count": typed_spectrum_count,
            "shape": shape,
            "detail": detail,
        })
        return version

    def save_detection_limits(self, setup_key: str, status: str, limits: dict[str, Any]) -> int:
        """Keep a detection-limit measurement.

        Returns
        -------
        version : `int`
            The version given.
        """
        self.limits.append({"version": len(self.limits) + 1, "status": status, **limits})
        return len(self.limits)

    def detection_limit_history(self, setup_key: str) -> list[StoredDetectionLimits]:
        """Give the measurements, newest first.

        Returns
        -------
        history : `list` [`StoredDetectionLimits`]
            The stored measurements.
        """
        return [
            StoredDetectionLimits(
                row["version"],
                row["status"],
                row["detected_significance"],
                row["possible_significance"],
                row["position_count"],
                row["spectrum_count"],
                "now",
            )
            for row in reversed(self.limits)
        ]

    def current_detection_limits(self, setup_key: str) -> StoredDetectionLimits | None:
        """Give the newest accepted measurement.

        Returns
        -------
        limits : `StoredDetectionLimits` or `None`
            The measurement, or `None` when none was accepted.
        """
        return next((row for row in self.detection_limit_history(setup_key) if row.status == ACCEPTED), None)


def _spectra_with(log_response: Callable[[np.ndarray], np.ndarray]) -> list[TypedSpectrum]:
    """Make typed A and B star spectra with a known response.

    Returns
    -------
    spectra : `list` [`TypedSpectrum`]
        Eight spectra.
    """
    return [_typed(label, log_response, index=index) for index, label in enumerate(_TYPES)]


def test_the_first_job_builds_a_version_and_the_next_job_keeps_it() -> None:
    """A job builds the first version; the same spectra build no second."""
    json_response = load_instrument_response("ZWO ASI 533MM Pro")
    fake = _FakeStore(_spectra_with(lambda w: _tilt(w, 0.3)))
    first = prepare_equipment_response(fake, _SETUP, json_response, None)
    assert [attempt["status"] for attempt in fake.attempts] == [ACCEPTED]
    assert first.response is not None
    assert first.response.version == 1
    assert any("rebuilt from" in text and "version 1" in text for _, text in first.notices)
    second = prepare_equipment_response(fake, _SETUP, json_response, None)
    assert len(fake.attempts) == 1
    assert second.response is not None
    assert second.response.version == 1
    assert second.notices == []


def test_growth_of_the_typed_spectra_builds_a_new_version() -> None:
    """Twenty percent more typed spectra give a new version."""
    json_response = load_instrument_response("ZWO ASI 533MM Pro")
    spectra = _spectra_with(lambda w: _tilt(w, 0.3))
    fake = _FakeStore(spectra)
    prepare_equipment_response(fake, _SETUP, json_response, None)
    fake.spectra = spectra + [_typed("A0V", lambda w: _tilt(w, 0.3), index=50 + n) for n in range(3)]
    choice = prepare_equipment_response(fake, _SETUP, json_response, None)
    assert len(fake.attempts) == 2
    assert choice.response is not None
    assert choice.response.version in (1, 2)


def test_a_version_that_fits_the_a_and_b_stars_worse_is_rejected_with_a_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A worse shape is stored as rejected with a warning; the old stays."""
    json_response = load_instrument_response("ZWO ASI 533MM Pro")
    wavelength = np.arange(4200.0, 8004.0, 4.0)
    # Spectra the stored JSON response fits perfectly: nothing can beat it.
    spectra = [
        _typed(label, lambda w: np.log(json_response.value_at(w)), index=index)
        for index, label in enumerate(_TYPES)
    ]
    bad = ShapeFit(
        wavelength, 0.5 * _tilt(wavelength, 1.0) + np.log(json_response.value_at(wavelength)), ("a",) * 8, 1
    )
    monkeypatch.setattr(equipment_rebuild, "build_shape", lambda *_args, **_kwargs: bad)
    fake = _FakeStore(spectra)
    choice = prepare_equipment_response(fake, _SETUP, json_response, None)
    assert [attempt["status"] for attempt in fake.attempts] == [REJECTED]
    assert any(level == "warning" and "rejected" in text for level, text in choice.notices)
    assert choice.response is json_response


def _paired_scores(
    tilt_shift: float, ripple_shift: float
) -> tuple[list[tuple[float, float] | None], list[tuple[float, float] | None]]:
    """Make candidate and in-use scores of 40 stars with a known shift.

    Parameters
    ----------
    tilt_shift : `float`
        Added to each in-use tilt to give the candidate's tilt.
    ripple_shift : `float`
        Added to each in-use ripple to give the candidate's ripple.

    Returns
    -------
    scores : `tuple` [`list`, `list`]
        The candidate's and the in-use scores; one star is `None`.
    """
    rng = np.random.default_rng(1)
    tilt = 0.05 + 0.02 * rng.standard_normal(40)
    ripple = 0.035 + 0.01 * rng.standard_normal(40)
    # A candidate score follows its in-use score, plus a little noise.
    wiggle = 0.002 * rng.standard_normal((40, 2))
    old: list[tuple[float, float] | None] = [(float(t), float(r)) for t, r in zip(tilt, ripple, strict=True)]
    new: list[tuple[float, float] | None] = [
        (float(t + tilt_shift + w[0]), float(r + ripple_shift + w[1]))
        for t, r, w in zip(tilt, ripple, wiggle, strict=True)
    ]
    old[3] = None
    return new, old


def test_a_tiny_worse_ripple_within_noise_with_a_better_tilt_is_accepted() -> None:
    """A tilt gain is kept despite a ripple change smaller than its noise."""
    new, old = _paired_scores(-0.008, 0.0002)
    comparison = compare_scores(new, old)
    assert comparison is not None
    assert comparison.spectrum_count == 39
    assert comparison.differences[1] > 0
    assert comparison.differences[1] <= comparison.allowances[1]
    assert comparison.is_better
    assert "tilt" in comparison.describe() and "noise allowance" in comparison.describe()


def test_a_clearly_worse_ripple_is_rejected_even_with_a_better_tilt() -> None:
    """A ripple loss beyond its noise allowance refuses the candidate."""
    new, old = _paired_scores(-0.008, 0.02)
    comparison = compare_scores(new, old)
    assert comparison is not None
    assert comparison.differences[1] > comparison.allowances[1]
    assert not comparison.is_better


def test_a_candidate_better_on_both_scores_is_accepted() -> None:
    """Better tilt and better ripple are accepted."""
    new, old = _paired_scores(-0.01, -0.005)
    comparison = compare_scores(new, old)
    assert comparison is not None
    assert comparison.differences[0] < 0 and comparison.differences[1] < 0
    assert comparison.is_better


def test_a_candidate_with_no_score_better_is_not_accepted() -> None:
    """Equal scores are not a gain, so the version in use stays."""
    _, old = _paired_scores(0.0, 0.0)
    comparison = compare_scores(old, old)
    assert comparison is not None
    assert not comparison.is_better


def test_the_comparison_is_the_same_every_time_and_empty_scores_give_none() -> None:
    """The fixed seed makes the verdict repeatable."""
    new, old = _paired_scores(-0.008, 0.0002)
    assert compare_scores(new, old) == compare_scores(new, old)
    assert compare_scores([None], [None]) is None


def test_without_a_library_the_json_response_is_used() -> None:
    """No library means no version and no rebuild."""
    json_response = load_instrument_response("ZWO ASI 533MM Pro")
    choice = prepare_equipment_response(None, _SETUP, json_response, None)
    assert choice.response is json_response
    assert choice.notices == []


# ---- Setup identity: camera, grating and focal length --------------------


def test_the_setup_key_names_the_camera_the_grating_and_the_focal_length() -> None:
    """A change in the grating or the focal length is a different setup."""
    base = EquipmentSetup("ZWO ASI 533MM Pro", "Star Analyzer 200", 405.0)
    assert base.key == EquipmentSetup("zwo asi 533mm pro", "  star analyzer  200 ", 405.04).key
    assert base.key != EquipmentSetup("ZWO ASI 533MM Pro", "Star Analyzer 100", 405.0).key
    assert base.key != EquipmentSetup("ZWO ASI 533MM Pro", "Star Analyzer 200", 300.0).key
    assert base.key != EquipmentSetup("Nikon DSLR DSC D5300", "Star Analyzer 200", 405.0).key
    assert setup_fingerprint(base, None, None) != setup_fingerprint(
        EquipmentSetup("ZWO ASI 533MM Pro", "Star Analyzer 100", 405.0), None, None
    )
    assert setup_fingerprint(base, None, None) != setup_fingerprint(
        EquipmentSetup("ZWO ASI 533MM Pro", "Star Analyzer 200", 300.0), None, None
    )


def test_no_grating_and_an_unknown_focal_length_have_their_own_names() -> None:
    """No grating and no focal length each have their own wording."""
    assert EquipmentSetup("Cam", "None", None).grating_key == NO_GRATING
    assert EquipmentSetup("Cam", "", 0.0).key == EquipmentSetup("Cam", "none", None).key
    assert "unknown focal length" in EquipmentSetup("Cam", "", None).key
    assert EquipmentSetup("Cam", "SA200", 405.0).matches("Cam", "SA200", 405.0)
    assert not EquipmentSetup("Cam", "SA200", 405.0).matches("Cam", "SA200", 300.0)


def test_a_key_from_the_camera_alone_is_no_setup_of_today(store: EquipmentCorrectionStore) -> None:
    """A camera-only key names no setup of today, so the setup builds once."""
    camera_only = "zwo asi 533mm pro"
    _save_under(store, camera_only, ACCEPTED)
    assert store.latest_attempt(_SETUP.key) is None
    assert store.current_shape(_SETUP.key) is None
    assert store.latest_attempt(camera_only) is not None


def _save_under(store: EquipmentCorrectionStore, setup_key: str, status: str) -> int:
    """Save one attempt under a given setup key.

    Returns
    -------
    version : `int`
        The version number given.
    """
    return store.save_attempt(
        setup_key,
        status=status,
        fingerprint="print",
        typed_spectrum_count=60,
        shape=_fit(),
        code_version="test",
        detail={},
    )


def test_the_store_counts_only_the_spectra_of_the_same_setup(store: EquipmentCorrectionStore) -> None:
    """Other gratings, focal lengths and old error bars are not counted."""
    connection = open_library_database(store.database_path)
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute("CREATE TABLE observatory_configurations (id TEXT PRIMARY KEY, data_json TEXT)")
    stacks = [
        (1, "ZWO ASI 533MM Pro", "Star Analyzer 200", 405.0),
        (2, "ZWO ASI 533MM Pro", "Star Analyzer 200", 300.0),
        (3, "ZWO ASI 533MM Pro", "Star Analyzer 100", 405.0),
        (4, "Nikon DSLR DSC D5300", "None", 405.0),
    ]
    for stack_key, camera, grating, focal_length in stacks:
        connection.execute(
            "INSERT INTO stacks (stack_key, target_key, position, configuration_id, filter, stacked_image, "
            "quality_json) VALUES (?, ?, 0, ?, ?, 'x', '{}')",
            (stack_key, stack_key, f"setup-{stack_key}", grating),
        )
        equipment = {"camera": {"name": camera}, "telescope": {"focal_length_mm": focal_length}}
        connection.execute(
            "INSERT INTO observatory_configurations VALUES (?, ?)",
            (f"setup-{stack_key}", json.dumps(equipment)),
        )
        connection.execute(
            "INSERT INTO stellar_objects (star_key, id, name, has_spectra, has_photometry, data_json) "
            "VALUES (?, ?, 'Star', 1, 0, ?)",
            (stack_key, f"star-{stack_key}", '{"catalog": {"spectral_type": "A0V"}}'),
        )
        connection.execute(
            "INSERT INTO spectra (star_key, stack_key, file_path, point_count, signal_to_noise, result_json, "
            "updated_at) VALUES (?, ?, 'a.fits', 10, 120.0, ?, 'now')",
            (stack_key, stack_key, '{"extraction": {"sample_correlation": [0.5]}}'),
        )
    # A spectrum of the first stack from before the error bars were corrected
    # (issue #297): its signal-to-noise is on the old scale, so it waits.
    connection.execute(
        "INSERT INTO stellar_objects (star_key, id, name, has_spectra, has_photometry, data_json) "
        "VALUES (9, 'star-9', 'Star', 1, 0, '{\"catalog\": {\"spectral_type\": \"A0V\"}}')"
    )
    connection.execute(
        "INSERT INTO spectra (star_key, stack_key, file_path, point_count, signal_to_noise, result_json, "
        "updated_at) VALUES (9, 1, 'a.fits', 10, 120.0, '{\"extraction\": {}}', 'now')"
    )
    connection.commit()
    connection.close()
    assert store.count_calibration_spectra(_SETUP) == 1
    assert (
        store.count_calibration_spectra(EquipmentSetup("ZWO ASI 533MM Pro", "Star Analyzer 200", 300.0)) == 1
    )
    assert store.count_calibration_spectra(EquipmentSetup("Nikon DSLR DSC D5300", "", 405.0)) == 1
    assert store.count_calibration_spectra(EquipmentSetup("ZWO ASI 533MM Pro", "", 405.0)) == 0


# ---- Detection limits measured again on the same triggers ----------------


def _limits_row(detected: float = 3.0, possible: float = 2.4, **extra: Any) -> dict[str, Any]:
    """Make the numbers of one stored measurement.

    Returns
    -------
    row : `dict`
        The measurement's fields.
    """
    return {
        "detected_significance": detected,
        "possible_significance": possible,
        "position_count": 30000,
        "spectrum_count": 80,
        **extra,
    }


def test_detection_limit_versions_count_up_and_a_rejected_one_is_never_current(
    store: EquipmentCorrectionStore,
) -> None:
    """Each measurement gets the next version; only accepted ones are read."""
    assert store.current_detection_limits("cam") is None
    assert store.save_detection_limits("cam", ACCEPTED, _limits_row(3.0, 2.4)) == 1
    assert store.save_detection_limits("cam", REJECTED, _limits_row(9.0, 8.0)) == 2
    current = store.current_detection_limits("cam")
    assert current is not None
    assert (current.version, current.detected_significance, current.position_count) == (1, 3.0, 30000)
    assert [row.status for row in store.detection_limit_history("cam")] == [REJECTED, ACCEPTED]
    assert store.current_detection_limits("other setup") is None


def _stub_measurement(monkeypatch: pytest.MonkeyPatch, measured: MeasuredLimits | None) -> list[int]:
    """Make the rebuild measure `measured`, whatever the spectra.

    Returns
    -------
    calls : `list` [`int`]
        One entry for every time the measurement ran.
    """
    calls: list[int] = []

    def fake_measure(_spectra: Any) -> MeasuredLimits | None:
        """Give the stub's measurement.

        Returns
        -------
        measured : `MeasuredLimits` or `None`
            The measurement.
        """
        calls.append(1)
        return measured

    monkeypatch.setattr(equipment_rebuild, "measure_detection_limits", fake_measure)
    return calls


def test_the_first_job_measures_the_limits_and_the_next_job_keeps_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sound limits are stored, used and not measured again unprompted."""
    calls = _stub_measurement(monkeypatch, MeasuredLimits(3.3, 2.6, 30000, 80))
    fake = _FakeStore(_spectra_with(lambda w: _tilt(w, 0.3)))
    json_response = load_instrument_response("ZWO ASI 533MM Pro")
    first = prepare_equipment_response(fake, _SETUP, json_response, None)
    assert first.detection_limits is not None
    assert (first.detection_limits.version, first.detection_limits.detected_significance) == (1, 3.3)
    assert first.rejections == []
    assert any("Detection limits measured again" in text for _, text in first.notices)
    second = prepare_equipment_response(fake, _SETUP, json_response, None)
    assert calls == [1]
    assert second.detection_limits == first.detection_limits
    assert second.notices == []


def test_limits_resting_on_too_few_positions_are_refused_and_the_defaults_stay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A measurement from too few positions is stored as rejected."""
    _stub_measurement(monkeypatch, MeasuredLimits(3.2, 2.5, 300, 40))
    fake = _FakeStore(_spectra_with(lambda w: _tilt(w, 0.3)))
    choice = prepare_equipment_response(fake, _SETUP, load_instrument_response("ZWO ASI 533MM Pro"), None)
    assert choice.detection_limits is None
    assert [row["status"] for row in fake.limits] == [REJECTED]
    assert any("standard detection limits stay" in text for text in choice.rejections)
    assert any(level == "warning" and "not used" in text for level, text in choice.notices)


def test_new_limits_far_from_the_defaults_are_refused_and_the_earlier_ones_stay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An implausible measurement keeps the earlier accepted limits."""
    spectra = _spectra_with(lambda w: _tilt(w, 0.3))
    fake = _FakeStore(spectra)
    json_response = load_instrument_response("ZWO ASI 533MM Pro")
    _stub_measurement(monkeypatch, MeasuredLimits(3.3, 2.6, 30000, 80))
    first = prepare_equipment_response(fake, _SETUP, json_response, None)
    _stub_measurement(monkeypatch, MeasuredLimits(6.0, 4.0, 30000, 80))
    fake.spectra = spectra + [_typed("A0V", lambda w: _tilt(w, 0.3), index=50 + n) for n in range(3)]
    second = prepare_equipment_response(fake, _SETUP, json_response, None)
    assert second.detection_limits == first.detection_limits
    assert [row["status"] for row in fake.limits] == [ACCEPTED, REJECTED]
    assert any("earlier detection limits stay" in text for text in second.rejections)


def test_the_drift_notice_has_a_plain_sentence_for_the_run() -> None:
    """The drift result carries the log line and a plain sentence."""
    drift = a_star_drift_with_reason([(0.06, 0.02), (0.05, 0.02), (0.07, 0.02), (0.08, 0.02), (0.05, 0.02)])
    assert drift is not None
    log_line, plain = drift
    assert "lean red" in log_line
    assert plain.startswith("Several A-type stars now look tilted")
    assert "may be out of date" in plain
    ripple = a_star_drift_with_reason([(0.0, 0.09), (0.0, 0.08), (0.0, 0.1), (0.0, 0.09), (0.0, 0.08)])
    assert ripple is not None
    assert "ripple" in ripple[1]
    assert a_star_drift_with_reason([(0.4, 0.02), (0.0, 0.02), (0.01, 0.02)]) is None


def _record_check(**overrides: Any) -> list[dict[str, Any]]:
    """Run the pipeline's A-star check on a reddened A0 spectrum.

    Parameters
    ----------
    **overrides : `Any`
        Arguments that replace the defaults of `_record_a_star_check`.

    Returns
    -------
    checks : `list` [`dict`]
        What the pipeline recorded.
    """
    pipeline = object.__new__(SpectroscopyPipeline)
    pipeline.last_run_a_star_checks = []
    pipeline.line_spread_profile = None
    pipeline.spectrum_source = None
    pipeline.instrument_response = None
    flux = _reference_on(_WAVELENGTH, "A0V", 0.1, None)
    arguments: dict[str, Any] = {
        "star_id": "s",
        "catalog_spectral_type": "A0V",
        "signal_to_noise": 100.0,
        "wavelengths_angstrom": _WAVELENGTH,
        "flux": flux,
        "is_emission_source": False,
        "reddening_ebv": 0.1,
    }
    arguments.update(overrides)
    pipeline._record_a_star_check(**arguments)
    return pipeline.last_run_a_star_checks


def test_the_pipeline_records_a_good_a_star_check() -> None:
    """A well measured A0 dwarf with a known E(B-V) is recorded."""
    assert len(_record_check()) == 1


def test_the_pipeline_skips_vega_a_saturated_zero_order_and_unknown_reddening() -> None:
    """Vega, a saturated zero order and no E(B-V) each leave no check."""
    assert _record_check(star_name="Vega") == []
    assert _record_check(is_zero_order_saturated=True) == []
    assert _record_check(reddening_ebv=None) == []
