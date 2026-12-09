"""Purpose: Pin the faster spectroscopy code to the plain code it replaced.

Description: Several steps of the spectroscopy pipeline were rewritten to run
faster without changing a result: the dip measurement of the feature detector
(many centers fitted in one batch), the median and clipping of the sky bands,
the search for neighbors near a star's trail, and the sky level of the trail
estimate. Each test here keeps a short, plain copy of the old arithmetic and
checks that the new code gives the same numbers on random inputs. Where the
old and new arithmetic are the same operations, the match is exact; the
batched dip measurement uses a different (but equivalent) least-squares solver,
so it matches to rounding error.
"""

import math
from types import SimpleNamespace

import numpy as np
import pytest

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.neighbor_masking import clipped_median_and_sigma
from astrometricslib.pipelines.spectroscopy.pipeline import (
    _neighbor_second_order_window,
    _project_onto_dispersion_axis,
    find_neighbor_contamination_windows,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import (
    _clipped_band_statistics,
    _sky_from_band_statistics,
    measure_sky,
    sky_bands,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    CENTER_SEARCH_TOLERANCE_ANGSTROM,
    _candidate_dips,
    _control_significances,
    _dip_settings,
    _DipMeasurement,
    _measure_dips,
    _shoulder_edges,
)
from astrometricslib.utilities.robust_statistics import (
    MAD_TO_SIGMA,
    median_of_finite,
    robust_sigma,
    sigma_clipped_values,
)


def _reference_dip(
    wavelength: np.ndarray, intensity: np.ndarray, center: float, half_window: float, resolution: float
) -> _DipMeasurement | None:
    """Measure one dip the plain way, with `numpy.polyfit`.

    Returns
    -------
    measurement : `_DipMeasurement` or `None`
        What the one-center measurement gave before the batched rewrite.
    """
    settings = _dip_settings()
    inner, outer = _shoulder_edges(half_window, resolution, settings)
    distance = np.abs(wavelength - center)
    in_core = distance <= half_window
    in_shoulder = (distance > inner) & (distance <= outer)
    if in_core.sum() < settings.minimum_core_points or in_shoulder.sum() < settings.minimum_shoulder_points:
        return None
    shoulder_wavelength = wavelength[in_shoulder]
    if not ((shoulder_wavelength < center).any() and (shoulder_wavelength > center).any()):
        return None
    offsets = shoulder_wavelength - center
    coefficients = np.polyfit(offsets, intensity[in_shoulder], settings.polynomial_degree)
    residuals = intensity[in_shoulder] - np.polyval(coefficients, offsets)
    continuum_at_core = np.polyval(coefficients, wavelength[in_core] - center)
    mean_continuum = float(continuum_at_core.mean())
    if mean_continuum <= 0 or float(intensity[in_core].mean()) < 0:
        return _DipMeasurement(center, 0.0, math.nan, 0.0, continuum_measurable=False)
    fitted_numbers = settings.polynomial_degree + 1
    scatter = float(np.sqrt(np.sum(residuals**2) / max(1, residuals.size - fitted_numbers)))
    depth = float(np.mean(continuum_at_core - intensity[in_core])) / mean_continuum
    independent = max(1.0, min(float(in_core.sum()), 2.0 * half_window / resolution))
    uncertainty = scatter / mean_continuum / math.sqrt(independent)
    if uncertainty <= 0:
        return None
    return _DipMeasurement(center, depth, uncertainty, depth / uncertainty)


def _noisy_spectrum(seed: int, sample_count: int = 600) -> tuple[np.ndarray, np.ndarray]:
    """Build a sloping spectrum with a dip, noise, and a dark stretch.

    Returns
    -------
    wavelength, intensity : `tuple` [`numpy.ndarray`, `numpy.ndarray`]
        Sorted wavelengths with uneven spacing, and the brightness there.
    """
    generator = np.random.default_rng(seed)
    wavelength = np.sort(generator.uniform(4000.0, 8000.0, sample_count))
    intensity = 100.0 + 0.01 * (wavelength - 4000.0) + generator.normal(0.0, 2.0, sample_count)
    intensity -= 30.0 * np.exp(-0.5 * ((wavelength - 5600.0) / 40.0) ** 2)
    # A stretch below zero, so some centers are not measurable.
    intensity[(wavelength > 7600.0) & (wavelength < 7800.0)] -= 200.0
    return wavelength, intensity


def _assert_same_dip(new: _DipMeasurement | None, old: _DipMeasurement | None) -> None:
    """Check two dip measurements agree to rounding error."""
    assert (new is None) == (old is None)
    if new is None or old is None:
        return
    assert new.continuum_measurable == old.continuum_measurable
    assert new.center_angstrom == old.center_angstrom
    if not old.continuum_measurable:
        assert math.isnan(new.depth_uncertainty)
        return
    for field in ("depth", "depth_uncertainty", "significance"):
        assert getattr(new, field) == pytest.approx(getattr(old, field), rel=1e-9, abs=1e-12)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_batched_dips_match_the_one_center_measurement(seed: int) -> None:
    """Many centers measured together equal one-by-one results."""
    wavelength, intensity = _noisy_spectrum(seed)
    centers = np.concatenate([np.linspace(3950.0, 8050.0, 300), [wavelength[0], wavelength[-1]]])

    batched = _measure_dips(wavelength, intensity, centers, 20.0, 45.0)

    assert len(batched) == centers.size
    assert any(measurement is None for measurement in batched)
    assert any(measurement is not None and not measurement.continuum_measurable for measurement in batched)
    for center, measurement in zip(centers, batched, strict=True):
        _assert_same_dip(measurement, _reference_dip(wavelength, intensity, float(center), 20.0, 45.0))


def test_a_batch_split_into_pieces_gives_the_same_dips(monkeypatch: pytest.MonkeyPatch) -> None:
    """The memory limit on a batch never changes a result."""
    from astrometricslib.pipelines.spectroscopy.processing import spectral_feature_detector as detector

    wavelength, intensity = _noisy_spectrum(4)
    centers = np.linspace(4200.0, 7800.0, 120)
    whole = _measure_dips(wavelength, intensity, centers, 20.0, 45.0)

    monkeypatch.setattr(detector, "_DIP_BATCH_SAMPLES", 1)
    pieces = _measure_dips(wavelength, intensity, centers, 20.0, 45.0)

    assert repr(pieces) == repr(whole)


def test_control_significances_match_the_one_center_loop() -> None:
    """Controls measured together equal the control-by-control loop."""
    wavelength, intensity = _noisy_spectrum(5, sample_count=900)
    tolerance = resolve(CENTER_SEARCH_TOLERANCE_ANGSTROM).value

    dips, bumps = _control_significances(wavelength, intensity, 20.0, 45.0)

    from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
        _candidate_centers,
        _candidate_step,
        _control_centers,
    )

    step = _candidate_step(wavelength)
    expected_dips, expected_bumps = [], []
    for control in _control_centers(wavelength, 20.0, tolerance, 45.0):
        found = [
            _reference_dip(wavelength, intensity, float(center), 20.0, 45.0)
            for center in _candidate_centers(float(control), tolerance, step)
        ]
        significances = [dip.significance for dip in found if dip is not None and dip.continuum_measurable]
        if significances:
            expected_dips.append(max(significances))
            expected_bumps.append(-min(significances))
    assert len(expected_dips) > 50
    np.testing.assert_allclose(dips, expected_dips, rtol=1e-9, atol=1e-12)
    np.testing.assert_allclose(bumps, expected_bumps, rtol=1e-9, atol=1e-12)
    assert len(_candidate_dips(wavelength, intensity, 5600.0, 20.0, 45.0, tolerance)) > 0


def _reference_clip(
    values: np.ndarray, minimum_count: int, maximum_passes: int, clip_sigma: float
) -> np.ndarray | None:
    """Clip the plain way, with `numpy.median` and `robust_sigma`.

    Returns
    -------
    kept : `numpy.ndarray` or `None`
        What `sigma_clipped_values` gave before the faster medians.
    """
    kept = np.asarray(values, dtype=np.float64).ravel()
    kept = kept[np.isfinite(kept)]
    if kept.size < minimum_count:
        return None
    for _ in range(maximum_passes):
        median = float(np.median(kept))
        spread = robust_sigma(kept)
        if not spread > 0.0:
            break
        clipped = kept[np.abs(kept - median) <= clip_sigma * spread]
        if clipped.size == kept.size or clipped.size < minimum_count:
            break
        kept = clipped
    return kept


def test_median_of_finite_is_numpys_median_to_the_last_bit() -> None:
    """The quick median equals `numpy.median` to the last bit."""
    generator = np.random.default_rng(11)
    for size in [*range(1, 30), 101, 1000]:
        for _ in range(40):
            values = generator.normal(100.0, 5.0, size)
            if generator.random() < 0.3:
                values = np.round(values / 4.0) * 4.0
            np.testing.assert_array_equal(median_of_finite(values), np.median(values))
    assert math.isnan(median_of_finite(np.array([])))


def test_sigma_clipping_keeps_exactly_the_old_pixels() -> None:
    """The clipped pixels and band statistics equal the plain loop's."""
    generator = np.random.default_rng(12)
    for _ in range(2000):
        size = int(generator.integers(3, 30))
        band = generator.normal(500.0, 20.0, size)
        if generator.random() < 0.4:
            band[generator.integers(size)] += generator.normal(0.0, 300.0)
        if generator.random() < 0.3:
            band = np.round(band / 4.0) * 4.0
        if generator.random() < 0.1:
            band[0] = np.nan

        new = sigma_clipped_values(band, minimum_count=4, maximum_passes=5, clip_sigma=3.0)
        old = _reference_clip(band, 4, 5, 3.0)
        assert (new is None) == (old is None)
        if old is None:
            assert clipped_median_and_sigma(band, minimum_count=4, maximum_passes=5, clip_sigma=3.0) is None
            continue
        np.testing.assert_array_equal(new, old)
        statistics = clipped_median_and_sigma(band, minimum_count=4, maximum_passes=5, clip_sigma=3.0)
        assert statistics == (
            float(np.median(old)),
            float(np.std(old, ddof=1)),
            int(old.size),
        )
    assert MAD_TO_SIGMA > 0


def test_sky_from_band_statistics_is_the_sky_of_measure_sky() -> None:
    """Combining the bands' statistics gives what `measure_sky` gives."""
    generator = np.random.default_rng(13)
    for _ in range(300):
        line = generator.normal(300.0, 10.0, 120)
        if generator.random() < 0.3:
            line[40:60] += 400.0
        center = float(generator.uniform(-5.0, 125.0))
        half_width = float(generator.uniform(2.0, 9.0))

        lower, upper = (_clipped_band_statistics(band) for band in sky_bands(line, center, half_width))

        assert _sky_from_band_statistics(lower, upper) == measure_sky(line, center, half_width)


def _neighbor(x: float | None, y: float | None, flux: float | None = None) -> StellarObject:
    """Build a `StellarObject` neighbor at a position, which may be missing.

    Returns
    -------
    star : `StellarObject`
        A stand-in for a detected neighbor.
    """
    star = StellarObject()
    star.star_data = {"xcentroid": x, "ycentroid": y}
    if flux is not None:
        star.star_data["flux"] = flux
    return star


def test_neighbor_windows_equal_a_check_of_every_neighbor() -> None:
    """Setting aside far neighbors in one pass changes no window."""
    generator = np.random.default_rng(14)
    angle = 0.37
    vector = np.array([math.cos(angle), math.sin(angle)])
    instrument = SimpleNamespace(wavelength_at_pixel_offset=lambda px_offset: 500.0 + 0.5 * px_offset)
    star_pos = (1000.0, 1000.0)
    tolerance = 12.0
    neighbors = []
    for _ in range(400):
        along = generator.uniform(-100.0, 900.0)
        across = generator.uniform(-60.0, 60.0)
        position = (
            star_pos[0] + along * vector[0] - across * vector[1],
            star_pos[1] + along * vector[1] + across * vector[0],
        )
        neighbors.append(_neighbor(position[0], position[1], flux=float(generator.uniform(5.0, 500.0))))
    # One neighbor on the edge of the box, one with no position, and one
    # whose position is not a number.
    edge = (
        star_pos[0] + 300.0 * vector[0] - tolerance * vector[1],
        star_pos[1] + 300.0 * vector[1] + tolerance * vector[0],
    )
    neighbors += [_neighbor(*edge, flux=50.0), _neighbor(None, 5.0), _neighbor(math.nan, math.nan, flux=9.0)]

    windows = find_neighbor_contamination_windows(
        star_pos, 200.0, neighbors, vector, 120.0, 630.0, tolerance, instrument
    )

    expected = []
    for neighbor in neighbors:
        x, y = neighbor.star_data["xcentroid"], neighbor.star_data["ycentroid"]
        if x is None or y is None:
            continue
        along, across = _project_onto_dispersion_axis((float(x), float(y)), star_pos, vector)
        if across > tolerance:
            continue
        flux = neighbor.star_data.get("flux")
        ratio = flux / 200.0 if flux is not None else None
        second_order = _neighbor_second_order_window(along, ratio, 120.0, 630.0, instrument)
        if second_order is not None:
            expected.append(second_order)
        if not 120.0 <= along <= 120.0 + 630.0:
            continue
        low = instrument.wavelength_at_pixel_offset(along - tolerance)
        high = instrument.wavelength_at_pixel_offset(along + tolerance)
        expected.append({
            "wavelength_low_angstrom": min(low, high) * 10.0,
            "wavelength_high_angstrom": max(low, high) * 10.0,
            "neighbor_flux_ratio": ratio,
        })
    assert len(expected) > 5
    assert windows == expected
