"""Purpose: Tests for blanking the samples that lie under another star's dot.

Description: A bright dot of another star on the reading box adds light, and
on a sky strip it is taken off as sky. Both make a spike. These tests put a
dot on the box, on a sky strip and clear of both, on a synthetic trail, and
check which samples are marked, that every brightness column is blank
there, and that the stored spectrum says what was masked and why. One more
test checks the stretches of neighbor contamination.
"""

from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.stellar_spectrum import SpectrumExtraction
from astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_light_share import (
    StarTrace,
    star_trace_from_result,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.other_dot_samples import (
    find_samples_under_other_dots,
    measure_dot_profile,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
    NEIGHBOR_CONTAMINATION_MINIMUM_FLUX_RATIO,
)
from astrometricslib.pipelines.spectroscopy.test.spectrum_helpers import apply_result
from astrometricslib.pipelines.spectroscopy.test.test_result_diagnostics import (
    FRAME_SHAPE,
    ZERO_ORDER_XY,
    _ArrayImage,
    _build_pipeline,
)
from astrometricslib.test.synthetic import make_spectral_frame

_BRIGHTNESS_COLUMNS = ("RAW_FLUX", "RAW_FLUX_ERR", "QE_FLUX")


def _read_trail() -> tuple[Any, _ArrayImage, dict[str, Any], SimpleNamespace]:
    """Read a synthetic horizontal trail.

    Returns
    -------
    pipeline, image, result, star : `tuple`
        The pipeline, the picture, the extraction result and a stand-in star.
    """
    frame = make_spectral_frame(
        zero_order_xy=ZERO_ORDER_XY, angle_deg=0.0, lines=(), shape=FRAME_SHAPE, add_noise=False
    )
    image = _ArrayImage(frame.image, header={})
    pipeline = _build_pipeline()
    result = pipeline._process_single_star(image, ZERO_ORDER_XY, auto_detect_angle=False)
    return pipeline, image, result, SimpleNamespace(star_id="Own")


def _add_dot(image_data: np.ndarray, position: tuple[float, float], peak: float) -> np.ndarray:
    """Add a star-like dot (a small Gaussian) to a copy of the image.

    Returns
    -------
    image_data : `numpy.ndarray`
        The image with the dot added.
    """
    rows, columns = np.indices(image_data.shape)
    dot = peak * np.exp(-0.5 * ((columns - position[0]) ** 2 + (rows - position[1]) ** 2) / 1.2**2)
    return image_data + dot


def _mask_with_dot(
    dot_position: tuple[float, float] | None,
    dot_peak: float = 1.0e6,
    pixel_noise: float = 0.0,
) -> tuple[dict[str, Any], np.ndarray, Any, _ArrayImage]:
    """Read a trail, put one other dot on the frame, and mask the samples.

    Parameters
    ----------
    dot_position : `tuple` or `None`
        Where the other star's dot is, or `None` for no other star.
    dot_peak : `float`
        The dot's peak brightness above the sky, in counts. The default is far
        brighter than the trail.
    pixel_noise : `float`
        The noise added to every pixel after the trail is read, in counts.

    Returns
    -------
    result, raw, pipeline, image : `tuple`
        The result after masking, the intensities as read, the pipeline, and
        the picture.
    """
    pipeline, image, result, star = _read_trail()
    raw = np.asarray(result["intensities"], dtype=float)
    placed = [(id(star), ZERO_ORDER_XY)]
    if dot_position is not None:
        placed.append((id(object()), dot_position))
    image_data = image.data if dot_position is None else _add_dot(image.data, dot_position, dot_peak)
    image_data = image_data + np.random.default_rng(0).normal(0.0, pixel_noise, image_data.shape)
    pipeline._mask_samples_under_other_dots(
        [(star, True, result)], placed, np.asarray(pipeline.instrument.get_dispersion_vector()), image_data
    )
    return result, raw, pipeline, image


def _trace_row_and_reach() -> tuple[float, float, float]:
    """Locate the middle of the trail.

    Returns
    -------
    row, column, reach : `tuple`
        The trail's row, a column in its middle and how far across the sky
        strips reach.
    """
    _, _, result, _ = _read_trail()
    trace = star_trace_from_result(result)
    assert trace is not None
    middle = trace.x_px.size // 2
    return float(trace.y_px[middle]), float(trace.x_px[middle]), float(trace.box_half_width_px[middle]) + 20.0


def test_a_dot_on_the_box_marks_the_samples_it_touches() -> None:
    """A dot on the trail blanks the samples next to it and records why."""
    row, column, _ = _trace_row_and_reach()
    result, raw, _, _ = _mask_with_dot((column, row))

    flags = np.isnan(np.asarray(result["intensities"], dtype=float))
    assert flags.any()
    assert not flags.all()
    assert np.array_equal(np.asarray(result["intensities"], dtype=float)[~flags], raw[~flags])
    record = result["masked_samples"][0]
    assert record["reason"] == "another_star_dot"
    assert record["sample_count"] == int(flags.sum())
    assert record["dots"][0]["x_px"] == pytest.approx(column)


def test_a_dot_on_a_sky_strip_marks_the_samples_beside_it() -> None:
    """A dot a little off the box, on a sky strip, still marks samples."""
    row, column, reach = _trace_row_and_reach()
    result, _, _, _ = _mask_with_dot((column, row + reach - 3.0))

    assert np.isnan(np.asarray(result["intensities"], dtype=float)).any()


def test_a_dot_clear_of_the_box_and_strips_marks_nothing() -> None:
    """A far dot, and no dot at all, leave the result untouched."""
    row, column, reach = _trace_row_and_reach()
    for position in ((column, row + reach + 40.0), None):
        result, raw, _, _ = _mask_with_dot(position)
        assert np.array_equal(np.asarray(result["intensities"], dtype=float), raw)
        assert "masked_samples" not in result


def test_a_faint_dot_in_a_sky_strip_is_recorded_but_not_blanked() -> None:
    """A very faint dot in a sky strip is listed but not blanked.

    The image has noise, as a real one does. Without it the dot's profile has
    no edge and runs on into the trail beside it.
    """
    row, column, reach = _trace_row_and_reach()
    result, raw, _, _ = _mask_with_dot((column, row + reach - 3.0), dot_peak=0.5, pixel_noise=1.0)

    assert np.array_equal(np.asarray(result["intensities"], dtype=float), raw)
    record = result["masked_samples"][0]
    assert record["reason"] == "another_star_dot_below_limit"
    assert record["sample_count"] == 0
    assert record["dots"][0]["largest_share"] < record["share_limit"]


def test_the_share_limit_is_the_neighbor_contamination_ratio() -> None:
    """Blanking uses the one 5 percent limit the contamination windows use."""
    row, column, _ = _trace_row_and_reach()
    result, _, _, _ = _mask_with_dot((column, row))
    limit = resolve(NEIGHBOR_CONTAMINATION_MINIMUM_FLUX_RATIO).value

    assert result["masked_samples"][0]["share_limit"] == pytest.approx(limit)
    assert limit == pytest.approx(0.05)


def _single_sample_trace(own_light: float) -> StarTrace:
    """Build a one-sample horizontal trace at the origin.

    Returns
    -------
    trace : `StarTrace`
        A sample at (0, 0) with a 2-pixel box half-width and the given light.
    """
    return StarTrace(
        x_px=np.array([0.0]),
        y_px=np.array([0.0]),
        distance_px=np.array([0.0]),
        box_flux=np.array([own_light]),
        box_half_width_px=np.array([2.0]),
        zero_order_x_px=0.0,
        zero_order_y_px=0.0,
    )


def test_a_dot_is_blanked_at_the_limit_and_not_just_below_it() -> None:
    """On the box, one slice of a 7 by 7 dot adds a seventh of its light."""
    # A dot centered on the sample puts 1/7 of its light in the one-pixel
    # slice, all of it across the 5-pixel box width only for 5/7 of the dot's
    # width, so the share is flux * (1/7) * (5/7) / own light.
    added_per_flux = (1.0 / 7.0) * (5.0 / 7.0)
    own_light = 1000.0
    limit = 0.05
    at_limit = limit * own_light / added_per_flux
    for flux, expected in ((at_limit * 1.01, True), (at_limit * 0.99, False)):
        found = find_samples_under_other_dots(
            _single_sample_trace(own_light), (1.0, 0.0), [(0.0, 0.0, flux)], limit
        )
        assert bool(found.is_bad[0]) is expected
        assert found.share[0] == pytest.approx(flux * added_per_flux / own_light)
        assert bool(found.dots) is expected
        assert bool(found.dots_below_limit) is not expected


def test_the_stored_spectrum_blanks_every_brightness_column_under_a_dot() -> None:
    """MASK is 1 and the brightness columns are NaN; the record says why."""
    row, column, _ = _trace_row_and_reach()
    result, _, pipeline, image = _mask_with_dot((column, row))
    dot_samples = np.isnan(np.asarray(result["intensities"], dtype=float))
    applied = apply_result(pipeline, result, image)

    spectrum = applied.spectrum
    mask = np.asarray(spectrum.data.mask, dtype=bool)
    assert dot_samples.any()
    assert mask[dot_samples].all()
    mask = dot_samples
    assert np.isnan(np.asarray(spectrum.data.flux.value)[mask]).all()
    assert np.isnan(np.asarray(spectrum.data.uncertainty.array)[mask]).all()
    extras = spectrum.data.meta["extra_arrays"]
    for name in _BRIGHTNESS_COLUMNS:
        if name in extras:
            assert np.isnan(np.asarray(extras[name], dtype=float)[mask]).all()
    for name in ("TRAIL_Y", "TRAIL_WIDTH"):
        if name in extras:
            assert np.isfinite(np.asarray(extras[name], dtype=float)).all()
    record = spectrum.extraction.masked_samples
    assert record is not None
    assert record[0]["reason"] == "another_star_dot"
    reread = SpectrumExtraction.model_validate(spectrum.extraction.model_dump(mode="json"))
    assert reread.masked_samples == record
    assert reread.star_position_px is not None


def test_a_neighbor_contamination_window_is_blank_in_the_stored_arrays() -> None:
    """A contamination window is blank and masked in the stored spectrum."""
    pipeline, image, result, _ = _read_trail()
    wavelengths = np.asarray(result["wavelengths"], dtype=float) * 10.0
    low, high = float(wavelengths[100]), float(wavelengths[120])
    result["possible_neighbor_contamination"] = [
        {"wavelength_low_angstrom": low, "wavelength_high_angstrom": high, "neighbor_flux_ratio": 1.0}
    ]
    spectrum = apply_result(pipeline, result, image).spectrum

    stored_wavelength = np.asarray(spectrum.data.spectral_axis.value)
    in_window = (stored_wavelength >= low) & (stored_wavelength <= high)
    mask = np.asarray(spectrum.data.mask, dtype=bool)
    assert in_window.any()
    assert mask[in_window].all()
    assert np.isnan(np.asarray(spectrum.data.flux.value)[in_window]).all()
    extras = spectrum.data.meta["extra_arrays"]
    for name in _BRIGHTNESS_COLUMNS:
        if name in extras:
            assert np.isnan(np.asarray(extras[name], dtype=float)[in_window]).all()
    for name in ("TRAIL_Y", "TRAIL_WIDTH"):
        if name in extras:
            assert np.isfinite(np.asarray(extras[name], dtype=float)).all()
    reasons = [entry["reason"] for entry in spectrum.extraction.masked_samples or []]
    assert "neighbor_contamination_window" in reasons


def test_the_dot_finder_uses_the_trace_geometry() -> None:
    """A dot on one sample marks it and not the far end of the trail."""
    _, _, result, _ = _read_trail()
    trace = star_trace_from_result(result)
    assert trace is not None
    middle = trace.x_px.size // 2
    found = find_samples_under_other_dots(
        trace, (1.0, 0.0), [(float(trace.x_px[middle]), float(trace.y_px[middle]), 1.0e9)], 0.05
    )
    assert found.is_bad[middle]
    assert not found.is_bad[0]
    assert found.dots[0]["sample_count"] == found.is_bad.sum()
    assert found.dots[0]["largest_share"] >= found.share_limit


# ------------------------------------------------ the dot's measured size


def _noisy_frame_with_dots(dots: list[tuple[float, float, float]], sigma: float = 1.2) -> np.ndarray:
    """Make a noisy frame with Gaussian dots.

    Parameters
    ----------
    dots : `list` [`tuple`]
        The ``(x, y, peak)`` of each dot, above a sky of 100 counts.
    sigma : `float`
        The width of each dot, in pixels.

    Returns
    -------
    image : `numpy.ndarray`
        The frame, with noise of 5 counts per pixel.
    """
    rng = np.random.default_rng(5)
    image = 100.0 + rng.normal(0.0, 5.0, (200, 200))
    rows, columns = np.indices(image.shape)
    for x, y, peak in dots:
        image += peak * np.exp(-0.5 * ((columns - x) ** 2 + (rows - y) ** 2) / sigma**2)
    return image


def test_a_brighter_dot_is_measured_wider_than_a_fainter_one() -> None:
    """A dot is measured out to 3 noise units, so its size follows its peak."""
    image = _noisy_frame_with_dots([(50.0, 100.0, 1.0e5), (150.0, 100.0, 1.0e3)])
    bright = measure_dot_profile(image, 50.0, 100.0, (1.0, 0.0))
    faint = measure_dot_profile(image, 150.0, 100.0, (1.0, 0.0))

    assert bright.is_measured and faint.is_measured
    # A Gaussian of width 1.2 falls to 15 counts (3 noise units) at
    # 1.2 * sqrt(2 * ln(peak / 15)) pixels.
    for profile, peak in ((bright, 1.0e5), (faint, 1.0e3)):
        expected = 1.2 * np.sqrt(2.0 * np.log(peak / 15.0))
        assert profile.along_range[1] == pytest.approx(expected, abs=1.0)
        assert profile.across_range[1] == pytest.approx(expected, abs=1.0)
    assert bright.along_range[1] > faint.along_range[1] + 1.0
    assert bright.box_share < 1.0


def test_the_profile_reads_along_the_trail_direction() -> None:
    """A dot stretched along y is longer along a vertical trail."""
    rng = np.random.default_rng(6)
    image = 100.0 + rng.normal(0.0, 5.0, (200, 200))
    rows, columns = np.indices(image.shape)
    image += 1.0e4 * np.exp(-0.5 * ((columns - 100.0) / 1.2) ** 2 - 0.5 * ((rows - 100.0) / 4.0) ** 2)
    profile = measure_dot_profile(image, 100.0, 100.0, (0.0, 1.0))

    assert profile.along_range[1] > 2.0 * profile.across_range[1]


def test_a_bright_dot_blanks_samples_that_a_small_square_would_miss() -> None:
    """The wings of a bright dot reach a strip the old square missed."""
    # The sample is at (100, 100) with a 2-pixel box half-width, so the sky
    # strips cover 8.5 to 18.5 pixels across. A dot 22.5 pixels across has a
    # square (3.5 each side) that stops at 19, short of the strip, but its
    # wings (about 5 pixels at this brightness) reach into it.
    image = _noisy_frame_with_dots([(100.0, 122.5, 1.0e5)])
    trace = StarTrace(
        x_px=np.array([100.0]),
        y_px=np.array([100.0]),
        distance_px=np.array([0.0]),
        box_flux=np.array([1.0]),
        box_half_width_px=np.array([2.0]),
        zero_order_x_px=100.0,
        zero_order_y_px=100.0,
    )
    dot = [(100.0, 122.5, 9.0e5)]
    square = find_samples_under_other_dots(trace, (1.0, 0.0), dot, 0.05)
    measured = find_samples_under_other_dots(trace, (1.0, 0.0), dot, 0.05, image)

    assert not square.is_bad.any()
    assert square.share[0] == pytest.approx(0.0)
    assert measured.is_bad[0]
    assert measured.dot_radius_px > 3.5


def test_a_dot_with_no_image_noise_falls_back_to_the_square() -> None:
    """With no image noise no edge is measured, so the old square is used."""
    rows, columns = np.indices((200, 200))
    # Whole counts: almost every pixel is exactly zero, so the noise is zero.
    image = np.round(1.0e5 * np.exp(-0.5 * ((columns - 100.0) ** 2 + (rows - 100.0) ** 2) / 1.2**2))
    profile = measure_dot_profile(image, 100.0, 100.0, (1.0, 0.0))

    assert not profile.is_measured
    assert profile.along_range == (-3.5, 3.5)


def test_the_stored_spectrum_notes_each_dots_size() -> None:
    """The masked-sample record carries the measured reach of the dot."""
    row, column, _ = _trace_row_and_reach()
    result, _, _, _ = _mask_with_dot((column, row))
    dot = result["masked_samples"][0]["dots"][0]

    assert dot["along_extent_px"] > 0.0
    assert dot["across_extent_px"] > 0.0
    assert result["masked_samples"][0]["dot_radius_px"] >= max(
        dot["along_extent_px"], dot["across_extent_px"]
    )
