"""Purpose: Tests for the spectral focus-sweep script.

Description: The script reads spectral frames of one field taken at several
focuser positions and finds the position with the sharpest spectral lines. The
tests make spectra whose lines blur by a known amount at each position, so the
best position is known. They check the position, the sign of the offset from
the star's focus, the handling of one bad frame, and each reason to refuse. One
test runs the whole script on synthetic FITS frames with the real extractor.
"""

from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from scipy.ndimage import gaussian_filter

from astrometricslib.foundation.errors import ProcessingError
from astrometricslib.pipelines.spectroscopy.pre_processing.optics_physics import calculate_wavelength
from astrometricslib.pipelines.spectroscopy.test.pre_processing.test_measured_line_spread import (
    build_line_spread_pipeline,
)
from astrometricslib.pipelines.spectroscopy.test.test_result_diagnostics import ZERO_ORDER_XY
from astrometricslib.scripts.spectral_focus_sweep import (
    DEFAULT_WAVELENGTH_ANGSTROM,
    RECOMMENDED_POSITIONS,
    StarReading,
    SweepFrame,
    SweepOptics,
    advised_positions,
    analyze_sweep,
    fit_star_focus,
    format_report,
    measure_frames,
    read_focuser_position,
    run_focus_sweep,
    run_script,
)
from astrometricslib.test.synthetic import make_spectral_frame

OPTICS = SweepOptics(
    grating_distance_mm=16.5, grating_lines_per_mm=200.0, pixel_size_um=3.76, focal_ratio=5.4
)
SATURATION_ADU = 65000.0
STAR_FOCUS = 30000.0
# The best focus for H-beta in the synthetic sweeps, as an offset from the
# star's focus, in steps.
TRUE_OFFSET = -120.0
# How far a found position may lie from the true one, in steps: about 3% of the
# line strength is lost at this distance.
TOLERANCE_STEPS = 20.0

HOT_STAR_LINES = ((4340.0, 0.6), (4861.0, 0.6), (6563.0, 0.5))
COOL_STAR_LINES = ((4305.0, 0.5), (4770.0, 0.2), (5175.0, 0.6), (5893.0, 0.5), (6200.0, 0.3), (6880.0, 0.3))


def make_reading(
    position: float,
    lines: tuple[tuple[float, float], ...],
    peak: float,
    random: np.random.Generator,
    is_saturated: bool = False,
) -> StarReading:
    """Make one star's spectrum and dot at a focuser position.

    Parameters
    ----------
    position : `float`
        The focuser position.
    lines : `tuple` [`tuple` [`float`, `float`], ...]
        The wavelength and depth of each line.
    peak : `float`
        The brightness of the spectrum, in electrons per step.
    random : `numpy.random.Generator`
        The source of the noise.
    is_saturated : `bool`, optional
        Whether to mark the spectrum as saturated.

    Returns
    -------
    reading : `StarReading`
        The reading.
    """
    distance = np.arange(0.5, 700.5)
    wavelength = 10.0 * np.asarray(calculate_wavelength(distance, 16.5, 200.0, 3.76))
    spectrum = np.exp(-0.5 * np.square((wavelength - 5500.0) / 1500.0))
    for line, depth in lines:
        center = float(np.interp(line, wavelength, distance))
        best = STAR_FOCUS + TRUE_OFFSET + OPTICS.steps_between(line, DEFAULT_WAVELENGTH_ANGSTROM)
        sigma = np.hypot(2.0, (position - best) / 40.0)
        spectrum *= 1.0 - depth * 2.0 / sigma * np.exp(-0.5 * np.square((distance - center) / sigma))
    error = np.sqrt(peak * spectrum + 300.0)
    dot = np.zeros((49, 49))
    dot[24, 24] = 2e5
    dot = gaussian_filter(dot, np.hypot(1.0, (position - STAR_FOCUS) / 40.0))
    return StarReading(
        wavelength_angstrom=wavelength,
        intensity=peak * spectrum + random.normal(0.0, error),
        error=error,
        sample_correlation=(),
        dot=dot + random.normal(300.0, 5.0, dot.shape),
        is_trail_saturated=is_saturated,
    )


def make_sweep(
    offsets: np.ndarray | list[float],
    stars: tuple[tuple[tuple[tuple[float, float], ...], float], ...] = ((HOT_STAR_LINES, 1e5),),
    *,
    temperatures: np.ndarray | None = None,
    is_saturated: bool = False,
    seed: int = 1,
) -> list[SweepFrame]:
    """Make the readings of a whole sweep.

    Parameters
    ----------
    offsets : `numpy.ndarray` or `list` [`float`]
        The focuser positions, relative to the star's focus.
    stars : `tuple`, optional
        The lines and the brightness of each star.
    temperatures : `numpy.ndarray`, optional
        The temperature of each frame.
    is_saturated : `bool`, optional
        Whether to mark every spectrum as saturated.
    seed : `int`, optional
        The seed of the noise.

    Returns
    -------
    frames : `list` [`SweepFrame`]
        One entry per offset.
    """
    random = np.random.default_rng(seed)
    return [
        SweepFrame(
            name=f"frame_{index}.fits",
            position=STAR_FOCUS + offset,
            temperature_c=None if temperatures is None else float(temperatures[index]),
            stars={
                number: make_reading(STAR_FOCUS + offset, lines, peak, random, is_saturated)
                for number, (lines, peak) in enumerate(stars)
            },
        )
        for index, offset in enumerate(offsets)
    ]


ADVISED_OFFSETS = np.array(advised_positions(STAR_FOCUS)) - STAR_FOCUS


@pytest.mark.parametrize("lines", [HOT_STAR_LINES, COOL_STAR_LINES])
def test_the_offset_is_found_for_hot_and_cool_stars(lines: tuple[tuple[float, float], ...]) -> None:
    """The same offset comes out for both star types, below star focus."""
    report = analyze_sweep(make_sweep(ADVISED_OFFSETS, ((lines, 1e5),)), OPTICS, SATURATION_ADU)

    assert report.star_focus == pytest.approx(STAR_FOCUS, abs=5.0)
    assert report.focus.position - report.star_focus == pytest.approx(TRUE_OFFSET, abs=TOLERANCE_STEPS)
    assert report.focus.position_error < TOLERANCE_STEPS
    assert not report.warnings


def test_a_field_of_faint_stars_works_together() -> None:
    """Several stars, too faint for a good fit alone, give the offset."""
    stars = tuple((lines, 4e3) for lines in (COOL_STAR_LINES, HOT_STAR_LINES) * 3)

    report = analyze_sweep(make_sweep(ADVISED_OFFSETS, stars), OPTICS, SATURATION_ADU)

    assert report.focus.position == pytest.approx(STAR_FOCUS + TRUE_OFFSET, abs=TOLERANCE_STEPS)
    assert max(region.star_count for region in report.focus.regions) > 1


def test_one_bad_frame_is_left_out() -> None:
    """A frame with blurred lines at the best position does not move it."""
    frames = make_sweep(ADVISED_OFFSETS)
    blurred = make_reading(STAR_FOCUS + 200.0, HOT_STAR_LINES, 1e5, np.random.default_rng(2))
    frames[5].stars[0] = blurred

    report = analyze_sweep(frames, OPTICS, SATURATION_ADU, star_focus=STAR_FOCUS)

    assert report.focus.left_out_frames == [5]
    assert report.focus.position == pytest.approx(STAR_FOCUS + TRUE_OFFSET, abs=TOLERANCE_STEPS)
    assert any("frame_5.fits" in note for note in report.warnings)


def test_another_wavelength_moves_the_position_by_the_geometry() -> None:
    """H-alpha focuses at a lower position than H-beta."""
    frames = make_sweep(np.linspace(30.0, -330.0, 11))

    report = analyze_sweep(frames, OPTICS, SATURATION_ADU, wavelength_angstrom=6563.0)

    expected = TRUE_OFFSET + OPTICS.steps_between(6563.0, DEFAULT_WAVELENGTH_ANGSTROM)
    assert expected < TRUE_OFFSET - 50.0
    assert report.focus.position - STAR_FOCUS == pytest.approx(expected, abs=1.5 * TOLERANCE_STEPS)


@pytest.mark.parametrize(
    ("offsets", "direction"),
    [(np.linspace(100.0, -80.0, 9), "below"), (np.linspace(-160.0, -340.0, 9), "above")],
)
def test_a_best_focus_outside_the_sweep_is_refused(offsets: np.ndarray, direction: str) -> None:
    """The refusal says on which side to add positions."""
    with pytest.raises(ProcessingError, match=f"dd positions {direction}"):
        analyze_sweep(make_sweep(offsets), OPTICS, SATURATION_ADU)


def test_too_few_positions_are_refused() -> None:
    """Many frames at few positions do not make a sweep."""
    with pytest.raises(ProcessingError, match="more focuser positions"):
        analyze_sweep(make_sweep([0.0, 0.0, 0.0, -60.0, -60.0, -120.0, -180.0]), OPTICS, SATURATION_ADU)


def test_a_star_too_faint_to_show_lines_is_refused() -> None:
    """The refusal says what kind of star would work."""
    with pytest.raises(ProcessingError, match="No star of this field has lines"):
        analyze_sweep(make_sweep(ADVISED_OFFSETS, ((HOT_STAR_LINES, 20.0),)), OPTICS, SATURATION_ADU)


def test_a_star_without_lines_is_refused() -> None:
    """A smooth spectrum looks the same at every position."""
    with pytest.raises(ProcessingError, match="does not change with the focuser position"):
        analyze_sweep(make_sweep(ADVISED_OFFSETS, (((), 1e4),)), OPTICS, SATURATION_ADU)


def test_a_pattern_that_does_not_follow_the_focus_is_refused() -> None:
    """Equal spectra at all positions give a flat curve."""
    frames = make_sweep(ADVISED_OFFSETS)
    random = np.random.default_rng(3)
    for frame in frames:
        frame.stars[0] = make_reading(STAR_FOCUS, HOT_STAR_LINES, 1e5, random)

    with pytest.raises(ProcessingError, match="does not change with the focuser position"):
        analyze_sweep(frames, OPTICS, SATURATION_ADU)


def test_saturated_spectra_are_refused() -> None:
    """The refusal asks for a shorter exposure."""
    with pytest.raises(ProcessingError, match="shorter exposure"):
        analyze_sweep(make_sweep(ADVISED_OFFSETS, is_saturated=True), OPTICS, SATURATION_ADU)


def test_a_wavelength_outside_the_regions_is_refused() -> None:
    """Only wavelengths that the sweep measures can be asked for."""
    with pytest.raises(ProcessingError, match="wavelength must lie between"):
        analyze_sweep(make_sweep(ADVISED_OFFSETS), OPTICS, SATURATION_ADU, wavelength_angstrom=9000.0)


def test_the_temperature_drift_gives_a_warning_or_is_corrected() -> None:
    """Cooling by 5 degrees is reported unless the user gives the drift."""
    temperatures = np.linspace(20.0, 15.0, ADVISED_OFFSETS.size)
    frames = make_sweep(ADVISED_OFFSETS, temperatures=temperatures)

    warned = analyze_sweep(frames, OPTICS, SATURATION_ADU, star_focus=STAR_FOCUS)
    corrected = analyze_sweep(frames, OPTICS, SATURATION_ADU, star_focus=STAR_FOCUS, steps_per_degree=0.0)

    assert any("temperature changed by 5.0 C" in note for note in warned.warnings)
    assert not corrected.warnings


def test_the_drift_correction_undoes_a_drift() -> None:
    """Frames labeled with drifted positions give the undrifted answer."""
    temperatures = np.linspace(20.0, 15.0, ADVISED_OFFSETS.size)
    frames = [
        SweepFrame(frame.name, frame.position + 8.0 * (temperature - 17.5), float(temperature), frame.stars)
        for frame, temperature in zip(make_sweep(ADVISED_OFFSETS), temperatures, strict=True)
    ]

    drifted = analyze_sweep(frames, OPTICS, SATURATION_ADU, star_focus=STAR_FOCUS, steps_per_degree=8.0)
    steady = analyze_sweep(make_sweep(ADVISED_OFFSETS), OPTICS, SATURATION_ADU, star_focus=STAR_FOCUS)

    assert drifted.focus.position == pytest.approx(steady.focus.position, abs=0.5)


def test_star_focus_ignores_one_bad_frame_and_needs_a_lowest_point() -> None:
    """A single wide dot does not move the star's focus far."""
    positions = STAR_FOCUS + ADVISED_OFFSETS
    sizes = np.hypot(2.5, (positions - STAR_FOCUS + 20.0) / 12.0)
    sizes[4] *= 1.5

    focus = fit_star_focus(positions, [sizes])

    assert focus is not None
    assert focus[0] == pytest.approx(STAR_FOCUS - 20.0, abs=10.0)
    assert fit_star_focus(positions, [positions - positions.min() + 3.0]) is None


def test_an_offset_against_the_geometry_is_refused() -> None:
    """A spectrum focus above the star's focus cannot be right."""
    with pytest.raises(ProcessingError, match="unexpected"):
        analyze_sweep(
            make_sweep(ADVISED_OFFSETS), OPTICS, SATURATION_ADU, star_focus=STAR_FOCUS + 2 * TRUE_OFFSET
        )


def test_the_advised_sweep_goes_down_from_above_the_star_focus() -> None:
    """The list starts above the star's focus and brackets the offset."""
    positions = advised_positions(STAR_FOCUS)

    assert len(positions) == RECOMMENDED_POSITIONS
    assert positions == sorted(positions, reverse=True)
    assert positions[0] > STAR_FOCUS > STAR_FOCUS + TRUE_OFFSET > positions[-1]


def test_the_report_names_the_offset() -> None:
    """The text holds the position, the offset with its sign and the gain."""
    frames = make_sweep(ADVISED_OFFSETS)
    report = analyze_sweep(frames, OPTICS, SATURATION_ADU, star_focus=STAR_FOCUS)

    text = format_report(frames, report)

    assert f"FOCUSPOS {report.focus.position:.0f} +-" in text
    assert f"OFFSET FROM STAR FOCUS: {report.focus.position - STAR_FOCUS:+.0f}" in text
    assert "deeper than at star focus" in text


def write_frames(directory: Path, offsets: np.ndarray) -> list[str]:
    """Write synthetic frames whose line depths peak at the true offset.

    Parameters
    ----------
    directory : `pathlib.Path`
        The folder to write into.
    offsets : `numpy.ndarray`
        The focuser positions, relative to the star's focus.

    Returns
    -------
    paths : `list` [`str`]
        The frames' paths.
    """
    paths = []
    for index, offset in enumerate(offsets):
        lines = tuple(
            (
                line,
                0.6
                / (
                    1.0
                    + (
                        (offset - TRUE_OFFSET - OPTICS.steps_between(line, DEFAULT_WAVELENGTH_ANGSTROM))
                        / 160.0
                    )
                    ** 2
                ),
            )
            for line in (4340.0, 4861.0, 5175.0, 5893.0, 6563.0)
        )
        frame = make_spectral_frame(
            zero_order_xy=ZERO_ORDER_XY, lines=lines, continuum_adu=2e4, zero_order_flux_adu=2e5, seed=index
        )
        header = fits.Header({"FOCUSPOS": int(STAR_FOCUS + offset), "FOCALLEN": 405.0, "APTDIA": 75.0})
        path = directory / f"sweep_{index}.fits"
        fits.PrimaryHDU(frame.image.astype(np.float32), header=header).writeto(path)
        paths.append(str(path))
    return paths


def test_the_whole_script_finds_the_offset_on_synthetic_frames(tmp_path: Path) -> None:
    """FITS frames go through the real extractor and give the offset."""
    paths = write_frames(tmp_path, ADVISED_OFFSETS)

    frames, report = run_focus_sweep(
        paths, build_line_spread_pipeline(), star_position=ZERO_ORDER_XY, star_focus=STAR_FOCUS
    )

    assert [frame.position for frame in frames] == [STAR_FOCUS + offset for offset in ADVISED_OFFSETS]
    assert report.focus.position == pytest.approx(STAR_FOCUS + TRUE_OFFSET, abs=TOLERANCE_STEPS)


def test_stars_are_matched_when_the_field_moves(tmp_path: Path) -> None:
    """A frame moved by a few pixels gives the same star's spectrum."""
    paths = []
    for index, (x, y) in enumerate(((60.0, 128.0), (69.0, 123.0))):
        frame = make_spectral_frame(zero_order_xy=(x, y), continuum_adu=2e4, seed=index)
        header = fits.Header({"FOCUSPOS": 30000 + index, "FOCALLEN": 405.0, "APTDIA": 75.0})
        paths.append(str(tmp_path / f"moved_{index}.fits"))
        fits.PrimaryHDU(frame.image.astype(np.float32), header=header).writeto(paths[-1])

    first, second = measure_frames(paths, build_line_spread_pipeline(), star_position=(60.0, 128.0))

    in_range = (first.stars[0].wavelength_angstrom > 4500) & (first.stars[0].wavelength_angstrom < 6500)
    ratio = second.stars[0].intensity[in_range] / first.stars[0].intensity[in_range]
    assert np.nanmedian(np.abs(ratio - 1.0)) < 0.05


def test_another_star_on_the_spectrum_is_left_out(tmp_path: Path) -> None:
    """The steps under another star's dot are blank in every frame."""
    dot_x, dot_y = 500, round(ZERO_ORDER_XY[1] - np.tan(np.radians(2.0)) * (500 - ZERO_ORDER_XY[0]))
    paths = []
    for index, blur in enumerate((1.2, 5.0)):
        frame = make_spectral_frame(zero_order_xy=ZERO_ORDER_XY, continuum_adu=2e4, lines=(), seed=index)
        dot = np.zeros(frame.image.shape)
        dot[dot_y, dot_x] = 3e5
        header = fits.Header({"FOCUSPOS": 30000 - index, "FOCALLEN": 405.0, "APTDIA": 75.0})
        paths.append(str(tmp_path / f"dot_{index}.fits"))
        fits.PrimaryHDU((frame.image + gaussian_filter(dot, blur)).astype(np.float32), header=header).writeto(
            paths[-1]
        )

    frames = measure_frames(paths, build_line_spread_pipeline(), star_position=ZERO_ORDER_XY)

    distance = dot_x - ZERO_ORDER_XY[0]
    for frame in frames:
        intensity = frame.stars[0].intensity
        assert np.isnan(intensity[round(distance) - 8 : round(distance) + 8]).all()
        assert np.isfinite(intensity[round(distance) - 60 : round(distance) - 30]).all()


def test_the_focuser_position_is_read_from_the_focuspos_card(tmp_path: Path) -> None:
    """The header card is read as a number, and a missing card is an error."""
    with_card, without_card = tmp_path / "with.fits", tmp_path / "without.fits"
    fits.PrimaryHDU(np.zeros((8, 8)), header=fits.Header({"FOCUSPOS": 29936})).writeto(with_card)
    fits.PrimaryHDU(np.zeros((8, 8))).writeto(without_card)

    assert read_focuser_position(str(with_card)) == pytest.approx(29936.0)
    with pytest.raises(ProcessingError, match="FOCUSPOS"):
        read_focuser_position(str(without_card))


def test_the_command_line_gives_the_advised_positions(capsys: pytest.CaptureFixture[str]) -> None:
    """``--advice`` prints the list and reads no frame."""
    assert run_script(["--advice", "30000"]) == 0
    assert str(advised_positions(STAR_FOCUS)[0]) in capsys.readouterr().out
