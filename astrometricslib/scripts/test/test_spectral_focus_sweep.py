"""Purpose: Tests for the spectral focus-sweep script.

Description: The script reads spectral frames of one field taken at several
focuser positions and finds the position with the sharpest spectral lines. The
tests make spectra whose lines blur by a known amount at each position, so the
best position is known. They check the position, the sign of the offset from
the star's focus, one bad frame, and each reason to refuse. One test runs the
whole script on synthetic FITS frames with the real extractor.
"""

from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from scipy.ndimage import shift as shift_image

from astrometricslib.foundation.errors import ProcessingError
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
from astrometricslib.pipelines.spectroscopy.pre_processing.optics_physics import calculate_wavelength
from astrometricslib.pipelines.spectroscopy.test.pre_processing.test_measured_line_spread import (
    build_line_spread_pipeline,
)
from astrometricslib.scripts import spectral_focus_sweep
from astrometricslib.scripts.spectral_focus_sweep import (
    DEFAULT_WAVELENGTH_ANGSTROM,
    RECOMMENDED_POSITIONS,
    SpectrumFocus,
    Sweep,
    advised_positions,
    check_frames,
    describe_night,
    expected_offset,
    find_spectrum_focus,
    format_report,
    read_sweep,
    run_script,
)
from astrometricslib.test.synthetic import make_spectral_frame

STAR_FOCUS = 30000.0
# The best focus for H-beta in the synthetic sweeps, as an offset from the
# star's focus, in steps.
TRUE_OFFSET = -120.0
# How far a found position may lie from the true one, in steps: about 3% of the
# line strength is lost at this distance.
TOLERANCE_STEPS = 20.0
# The offset the script advises for an f/5.4 telescope and 3.76 um pixels.
ADVISED_OFFSET = -100.0
ADVISED_OFFSETS = np.array(advised_positions(0.0, TRUE_OFFSET), dtype=float)

HOT_STAR_LINES = ((4340.0, 0.6), (4861.0, 0.6), (6563.0, 0.5))
COOL_STAR_LINES = ((4305.0, 0.5), (4770.0, 0.2), (5175.0, 0.6), (5893.0, 0.5), (6200.0, 0.3), (6880.0, 0.3))


@pytest.fixture(scope="module")
def pipeline() -> SpectroscopyPipeline:
    """Build a pipeline for a 200 lines/mm grating.

    Returns
    -------
    pipeline : `SpectroscopyPipeline`
        The pipeline.
    """
    return build_line_spread_pipeline()


def make_sweep(
    pipeline: SpectroscopyPipeline,
    offsets: np.ndarray,
    stars: tuple[tuple[tuple[tuple[float, float], ...], float], ...] = ((HOT_STAR_LINES, 1e5),),
    blurred_frame: int | None = None,
) -> Sweep:
    """Make the spectra of a whole sweep.

    Parameters
    ----------
    pipeline : `SpectroscopyPipeline`
        The pipeline, for the focus of each line.
    offsets : `numpy.ndarray`
        The focuser positions, relative to the star's focus.
    stars : `tuple`, optional
        The lines (wavelength and depth) and the brightness of each star.
    blurred_frame : `int`, optional
        A frame to blur as if it were 320 steps from the best focus.

    Returns
    -------
    sweep : `Sweep`
        The spectra.
    """
    random = np.random.default_rng(1)
    distance = np.arange(330.5, 660.5)
    wavelength = 10.0 * np.asarray(calculate_wavelength(distance, 16.5, 200.0, 3.76))
    offsets = np.asarray(offsets, dtype=float)
    intensity = np.zeros((len(stars), offsets.size, distance.size))
    error = np.zeros_like(intensity)
    for star, (lines, peak) in enumerate(stars):
        for frame, offset in enumerate(offsets):
            spectrum = np.exp(-0.5 * np.square((wavelength - 5500.0) / 1500.0))
            for line, depth in lines:
                color_offset = expected_offset(line, pipeline) - expected_offset(
                    DEFAULT_WAVELENGTH_ANGSTROM, pipeline
                )
                miss = 320.0 if frame == blurred_frame else offset - TRUE_OFFSET - color_offset
                sigma = np.hypot(2.0, miss / 40.0)
                center = np.interp(line, wavelength, distance)
                spectrum *= 1.0 - depth * 2.0 / sigma * np.exp(-0.5 * np.square((distance - center) / sigma))
            error[star, frame] = np.sqrt(peak * spectrum + 300.0)
            intensity[star, frame] = peak * spectrum + random.normal(0.0, error[star, frame])
    names = [f"frame_{frame}.fits" for frame in range(offsets.size)]
    return Sweep(names, STAR_FOCUS + offsets, 5.4, wavelength, intensity, error)


@pytest.mark.parametrize(
    "stars",
    [
        ((HOT_STAR_LINES, 1e5),),
        ((COOL_STAR_LINES, 1e5),),
        tuple((lines, 4e3) for lines in (COOL_STAR_LINES, HOT_STAR_LINES) * 3),
    ],
    ids=["hot star", "cool star", "faint field"],
)
def test_the_offset_is_found_on_any_field(pipeline: SpectroscopyPipeline, stars: tuple) -> None:
    """The same offset comes out for all stars, below the star's focus."""
    focus = find_spectrum_focus(make_sweep(pipeline, ADVISED_OFFSETS, stars), pipeline, STAR_FOCUS)

    assert focus.position - STAR_FOCUS == pytest.approx(TRUE_OFFSET, abs=TOLERANCE_STEPS)
    assert focus.position_error < TOLERANCE_STEPS
    assert not focus.left_out_positions


def test_one_bad_frame_is_left_out(pipeline: SpectroscopyPipeline) -> None:
    """A frame with blurred lines near the best position does not move it."""
    sweep = make_sweep(pipeline, ADVISED_OFFSETS, blurred_frame=5)

    focus = find_spectrum_focus(sweep, pipeline, STAR_FOCUS)

    assert focus.left_out_positions == [sweep.positions[5]]
    assert focus.position == pytest.approx(STAR_FOCUS + TRUE_OFFSET, abs=TOLERANCE_STEPS)
    assert "left out frame_5.fits" in format_report(
        sweep, focus, pipeline, STAR_FOCUS, DEFAULT_WAVELENGTH_ANGSTROM
    )


def test_h_alpha_focuses_lower_than_h_beta(pipeline: SpectroscopyPipeline) -> None:
    """The position follows the wavelength that is asked for."""
    expected = TRUE_OFFSET + expected_offset(6563.0, pipeline) - expected_offset(4861.0, pipeline)

    focus = find_spectrum_focus(
        make_sweep(pipeline, np.linspace(30.0, -450.0, 13)), pipeline, STAR_FOCUS, 6563.0
    )

    assert expected < TRUE_OFFSET - 50.0
    assert focus.position - STAR_FOCUS == pytest.approx(expected, abs=TOLERANCE_STEPS)


@pytest.mark.parametrize(
    ("offsets", "direction"),
    [(np.linspace(100.0, -80.0, 9), "below"), (np.linspace(-160.0, -340.0, 9), "above")],
)
def test_a_best_focus_outside_the_sweep_is_refused(
    pipeline: SpectroscopyPipeline, offsets: np.ndarray, direction: str
) -> None:
    """The refusal says on which side to add positions."""
    with pytest.raises(ProcessingError, match=f"Add positions {direction}"):
        find_spectrum_focus(make_sweep(pipeline, offsets), pipeline, STAR_FOCUS)


def test_lines_that_do_not_follow_the_focus_are_refused(pipeline: SpectroscopyPipeline) -> None:
    """Equal spectra at all positions give a flat curve."""
    sweep = make_sweep(pipeline, np.full(9, TRUE_OFFSET))
    sweep.positions[:] = STAR_FOCUS + ADVISED_OFFSETS

    with pytest.raises(ProcessingError, match="does not change"):
        find_spectrum_focus(sweep, pipeline, STAR_FOCUS)


@pytest.mark.parametrize("star", [(HOT_STAR_LINES, 20.0), ((), 1e4)], ids=["faint", "no lines"])
def test_a_star_that_shows_no_lines_is_refused(pipeline: SpectroscopyPipeline, star: tuple) -> None:
    """The refusal asks for more light."""
    with pytest.raises(ProcessingError, match="brighter star or a longer exposure"):
        find_spectrum_focus(make_sweep(pipeline, ADVISED_OFFSETS, (star,)), pipeline, STAR_FOCUS)


def test_too_few_usable_frames_are_refused(pipeline: SpectroscopyPipeline) -> None:
    """The refusal names what spoiled the spectra, here saturation."""
    sweep = make_sweep(pipeline, ADVISED_OFFSETS)
    sweep.intensity[:, :4] = np.nan
    sweep.warnings.append("1 star(s) have saturated spectra. Take a shorter exposure.")

    with pytest.raises(ProcessingError, match="shorter exposure"):
        find_spectrum_focus(sweep, pipeline, STAR_FOCUS)


def test_an_offset_against_the_geometry_is_refused(pipeline: SpectroscopyPipeline) -> None:
    """A spectrum focus above the star's focus cannot be right."""
    with pytest.raises(ProcessingError, match="unexpected"):
        find_spectrum_focus(
            make_sweep(pipeline, ADVISED_OFFSETS), pipeline, star_focus=STAR_FOCUS + 2 * TRUE_OFFSET
        )


def test_a_wavelength_outside_the_spectrum_is_refused(pipeline: SpectroscopyPipeline) -> None:
    """Only wavelengths that the sweep measures can be asked for."""
    with pytest.raises(ProcessingError, match="wavelength must lie between"):
        find_spectrum_focus(make_sweep(pipeline, ADVISED_OFFSETS), pipeline, STAR_FOCUS, 9000.0)


def test_the_advised_sweep_goes_down_from_above_the_star_focus(
    pipeline: SpectroscopyPipeline, capsys: pytest.CaptureFixture[str]
) -> None:
    """The list starts above the star's focus and brackets the offset."""
    positions = advised_positions(STAR_FOCUS, expected_offset(DEFAULT_WAVELENGTH_ANGSTROM, pipeline))

    assert len(positions) == RECOMMENDED_POSITIONS
    assert positions == sorted(positions, reverse=True)
    assert positions[0] > STAR_FOCUS > STAR_FOCUS + TRUE_OFFSET > positions[-1]
    assert run_script(["--advice", "30000"]) == 0
    assert "take these focuser positions in this order: 30" in capsys.readouterr().out


def write_frames(directory: Path, pipeline: SpectroscopyPipeline, **header_changes: float) -> list[str]:
    """Write frames whose line depths peak at the true offset.

    The field moves by a few pixels between the frames.

    Parameters
    ----------
    directory : `pathlib.Path`
        The folder to write into.
    pipeline : `SpectroscopyPipeline`
        The pipeline, for the focus of each line.
    **header_changes : `float`
        Header cards to change in every frame.

    Returns
    -------
    paths : `list` [`str`]
        The frames' paths.
    """
    paths = []
    for index, offset in enumerate(ADVISED_OFFSETS):
        lines = []
        for line in (4340.0, 4861.0, 5175.0, 5893.0, 6563.0):
            best = TRUE_OFFSET + expected_offset(line, pipeline) - expected_offset(4861.0, pipeline)
            lines.append((line, 0.6 / (1.0 + ((offset - best) / 160.0) ** 2)))
        frame = make_spectral_frame(
            lines=tuple(lines), continuum_adu=2e4, zero_order_flux_adu=2e5, seed=index
        )
        cards = {"FOCUSPOS": int(STAR_FOCUS + offset), "FOCALLEN": 405.0, "APTDIA": 75.0, "FOCUSTEM": 10.0}
        header = fits.Header(cards | header_changes)
        paths.append(str(directory / f"sweep_{index}.fits"))
        moved = shift_image(frame.image, (index % 3, index % 4), order=1, mode="nearest")
        fits.PrimaryHDU(moved.astype(np.float32), header=header).writeto(paths[-1])
    return paths


def test_the_whole_script_finds_the_offset_on_synthetic_frames(
    tmp_path: Path,
    pipeline: SpectroscopyPipeline,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """FITS frames go through the real extractor and give the offset."""
    monkeypatch.setattr(spectral_focus_sweep, "SpectroscopyPipeline", lambda: pipeline)
    # The synthetic trail starts at the star, so its near end looks like a
    # second star.
    monkeypatch.setattr(spectral_focus_sweep, "MAXIMUM_STARS", 1)

    assert run_script(["--star-focus", str(STAR_FOCUS), *write_frames(tmp_path, pipeline)]) == 0

    text = capsys.readouterr().out
    sharpest = float(text.split("FOCUSPOS ")[1].split()[0]) - STAR_FOCUS
    assert sharpest == pytest.approx(TRUE_OFFSET, abs=TOLERANCE_STEPS)
    offset = float(text.split("OFFSET FROM STAR FOCUS: ")[1].split()[0])
    assert offset == pytest.approx(max(sharpest, ADVISED_OFFSET), abs=1.0)
    assert "deeper than at star focus" in text


def test_frames_that_cannot_make_a_sweep_are_refused(tmp_path: Path, pipeline: SpectroscopyPipeline) -> None:
    """Too few positions and a missing header card each give their reason."""
    paths = write_frames(tmp_path, pipeline)
    fits.PrimaryHDU(np.zeros((8, 8))).writeto(tmp_path / "bare.fits")

    with pytest.raises(ProcessingError, match="more focuser positions; got 5"):
        read_sweep(paths[:5] * 2, pipeline, STAR_FOCUS)
    with pytest.raises(ProcessingError, match="FOCUSPOS"):
        read_sweep([*paths, str(tmp_path / "bare.fits")], pipeline, STAR_FOCUS)


@pytest.mark.parametrize(("sharpest", "advised"), [(-60.0, -60.0), (-130.0, ADVISED_OFFSET)])
def test_the_report_never_advises_more_blur_than_the_app_can_use(
    pipeline: SpectroscopyPipeline, sharpest: float, advised: float
) -> None:
    """A near position is advised as it is, a far one is held back."""
    focus = SpectrumFocus(STAR_FOCUS + sharpest, 9.0, 170.0, [])

    text = format_report(make_sweep(pipeline, ADVISED_OFFSETS), focus, pipeline, STAR_FOCUS, 4861.0)

    assert f"TAKE SPECTRA AT: FOCUSPOS {STAR_FOCUS + advised:.0f}" in text
    assert ("less than the sharpest position" in text) == (advised != sharpest)


def test_the_advice_names_the_position_and_the_rules(pipeline: SpectroscopyPipeline) -> None:
    """The text gives the position, its limit and what to do that night."""
    text = describe_night(STAR_FOCUS, 5.4, pipeline)

    assert "FOCUSPOS 29900, 100 steps below" in text
    assert "Do not go below 29865" in text
    for rule in (
        "without the grating",
        "center the target",
        "20 stars or more",
        "Do not stack",
        "changed by 2.8 C",
    ):
        assert rule in text


def write_test_frame(
    directory: Path, name: str, offset: float, exposure_s: float = 30.0, temperature_c: float = 10.0
) -> str:
    """Write an empty frame with the header cards of a test frame.

    Returns
    -------
    path : `str`
        The frame's path.
    """
    cards = {
        "FOCUSPOS": int(STAR_FOCUS + offset),
        "FOCALLEN": 405.0,
        "APTDIA": 75.0,
        "EXPTIME": exposure_s,
        "FOCUSTEM": temperature_c,
    }
    fits.PrimaryHDU(np.zeros((8, 8), np.float32), header=fits.Header(cards)).writeto(directory / name)
    return str(directory / name)


@pytest.mark.parametrize(
    ("offset", "exposure_s", "stars", "expected"),
    [
        (-100.0, 30.0, 134, None),
        (-120.0, 10.0, 20, None),
        (-170.0, 30.0, 39, "too low"),
        (0.0, 30.0, 423, "sharper lower down. Move to 29900"),
        (-100.0, 3.0, 9, "Expose 10 seconds or more"),
        (-100.0, 30.0, 9, "Expose 60 seconds or more"),
        (-100.0, 3.0, 40, "for 10 seconds or more"),
    ],
)
def test_a_test_frame_is_checked(
    tmp_path: Path,
    pipeline: SpectroscopyPipeline,
    monkeypatch: pytest.MonkeyPatch,
    offset: float,
    exposure_s: float,
    stars: int,
    expected: str | None,
) -> None:
    """Focus, number of stars and exposure each give their own advice."""
    monkeypatch.setattr(spectral_focus_sweep, "count_stars", lambda paths, siril: [stars] * len(paths))
    path = write_test_frame(tmp_path, "test.fits", offset, exposure_s)

    problems = check_frames([path], pipeline, STAR_FOCUS)

    if expected is None:
        assert problems == []
    else:
        (problem,) = problems
        assert expected in problem


def test_sharp_and_blurred_frames_are_not_to_be_mixed(
    tmp_path: Path,
    pipeline: SpectroscopyPipeline,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The check warns about frames of two focuser positions."""
    monkeypatch.setattr(spectral_focus_sweep, "SpectroscopyPipeline", lambda: pipeline)
    monkeypatch.setattr(spectral_focus_sweep, "count_stars", lambda paths, siril: [50] * len(paths))
    low, near, sharp = (
        write_test_frame(tmp_path, f"{index}.fits", offset)
        for index, offset in enumerate((-105.0, -90.0, 0.0))
    )

    assert run_script(["--star-focus", str(STAR_FOCUS), "--check", low, near]) == 0
    assert "good for spectra" in capsys.readouterr().out
    assert run_script(["--star-focus", str(STAR_FOCUS), "--check", low, sharp]) == 1
    assert "Do not stack them together" in capsys.readouterr().out
    assert run_script(["--star-focus", str(STAR_FOCUS), "--check"]) == 1


@pytest.mark.parametrize(
    ("focus_temperature_c", "needs_autofocus"), [(None, False), (12.7, False), (12.9, True), (7.1, True)]
)
def test_a_change_in_temperature_asks_for_autofocus(
    tmp_path: Path,
    pipeline: SpectroscopyPipeline,
    monkeypatch: pytest.MonkeyPatch,
    focus_temperature_c: float | None,
    needs_autofocus: bool,
) -> None:
    """Warmer or colder by 2.8 C since the autofocus asks for a new one."""
    monkeypatch.setattr(spectral_focus_sweep, "count_stars", lambda paths, siril: [50] * len(paths))
    path = write_test_frame(tmp_path, "test.fits", -100.0, temperature_c=10.0)

    problems = check_frames([path], pipeline, STAR_FOCUS, focus_temperature_c)

    assert any("Run the autofocus again" in problem for problem in problems) == needs_autofocus
