"""Purpose: Test the signal-to-noise read around the classifying lines.

Description: `line_window_signal_to_noise` reads the scatter-scale
signal-to-noise in a short stretch around six lines and bands and returns the
median. These tests check the lines and their cores, that the reading follows
the spectrum's own scatter and not the reported errors, and that a spectrum
with nothing to measure gives `None`.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.processing.line_signal_to_noise import (
    CLASSIFYING_LINES,
    line_core_window,
    line_window_signal_to_noise,
)


def test_the_lines_and_their_windows_are_the_documented_ones() -> None:
    """Verify the six lines sit at the wavelengths the module documents."""
    windows = {line.name: (line.center_angstrom, line.half_width_angstrom) for line in CLASSIFYING_LINES}
    assert windows == {
        "h_beta": (4861.0, 25.0),
        "h_alpha": (6563.0, 25.0),
        "mg_b": (5175.0, 20.0),
        "na_d": (5893.0, 20.0),
        "tio_6200": (6200.0, 50.0),
        "tio_7100": (7100.0, 50.0),
    }


def test_a_line_core_widens_with_the_resolution_and_a_band_core_does_not() -> None:
    """Verify a line core widens with the resolution; a band core does not."""
    lines = {line.name: line for line in CLASSIFYING_LINES}

    assert line_core_window(lines["h_alpha"], 100.0) == pytest.approx((6513.0, 6613.0))
    assert line_core_window(lines["h_alpha"], 20.0) == pytest.approx((6538.0, 6588.0))
    assert line_core_window(lines["tio_6200"], 300.0) == pytest.approx((6150.0, 6250.0))


def test_the_line_signal_to_noise_is_read_from_the_scatter_not_the_reported_errors() -> None:
    """Verify the line signal-to-noise follows the spectrum's own scatter.

    A flat continuum of 1000 with white noise of 100 per 10 A sample, in
    50 A resolution elements of five samples, scatters by 100 / sqrt(5) per
    element, so the signal-to-noise per element is about 22. The reported
    errors are set five times too small; a reading from them would be five
    times too high (about 112), a reading from the scatter stays near 22.
    """
    rng = np.random.default_rng(7)
    wavelength = np.arange(4000.0, 7500.0, 10.0)
    intensity = 1000.0 + rng.normal(0.0, 100.0, wavelength.size)
    errors = np.full(wavelength.size, 20.0)

    reading = line_window_signal_to_noise(wavelength, intensity, errors, resolution_element_angstrom=50.0)

    assert reading is not None
    assert reading == pytest.approx(1000.0 / (100.0 / np.sqrt(5.0)), rel=0.35)


def test_the_line_signal_to_noise_is_none_when_no_line_has_a_stretch_to_measure() -> None:
    """Verify a spectrum with no usable samples near the lines gives None."""
    wavelength = np.arange(4000.0, 7500.0, 10.0)

    reading = line_window_signal_to_noise(
        wavelength, np.full(wavelength.size, np.nan), np.full(wavelength.size, 1.0), 50.0
    )

    assert reading is None
