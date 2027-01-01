"""Tests for the background gradient measured from the stack's own sky bins.

GraXpert is never started. Synthetic skies (a flat sheet, a tilted plane, a
round bowl) have known answers, so the fit can be checked against them. The
preview tests use stand-ins for GraXpert and Siril, and check that the stored
numbers and the side file come from the stack's own sky, in the stack's units,
whichever background method runs, and the reasons a stack is not measured.
"""

import math
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib.pipelines.shared.stack_preview_path import (
    background_sky_map_path_for,
    preview_path_for,
)
from astrometricslib.pipelines.stacking.post_processing import (
    preview_graxpert,
    stack_preview,
)
from astrometricslib.pipelines.stacking.post_processing.background_gradient import (
    BACKGROUND_BIN_COUNT,
    BackgroundGradientOutcome,
    measure_sky_background,
    not_measured_outcome,
    write_binned_sky,
)
from astrometricslib.pipelines.stacking.post_processing.previous_stack import STACK_COMPANION_SUFFIXES
from astrometricslib.pipelines.stacking.post_processing.stack_preview import write_stack_preview

LEVEL = 0.015
ROWS, COLUMNS = 200, 300
MEASURED_AT = datetime(2026, 11, 22, tzinfo=UTC)


def _coordinates() -> tuple[np.ndarray, np.ndarray]:
    """Give each pixel's position, running from -1 to +1 across each side.

    Returns
    -------
    x : `numpy.ndarray`
        The column coordinate of every pixel.
    y : `numpy.ndarray`
        The row coordinate of every pixel.
    """
    y, x = np.mgrid[0:ROWS, 0:COLUMNS]
    return (x + 0.5) / COLUMNS * 2.0 - 1.0, (y + 0.5) / ROWS * 2.0 - 1.0


def _sky_header(angle_deg: float = 0.0) -> fits.Header:
    """Make a header with a simple sky coordinate system.

    Parameters
    ----------
    angle_deg : `float`, optional
        How far the picture's columns axis is turned from east, in degrees.

    Returns
    -------
    header : `astropy.io.fits.Header`
        A tangent-plane header with north up and east to the left when the
        angle is zero, as for an ordinary picture of the sky.
    """
    header = fits.Header()
    turn = math.radians(angle_deg)
    scale = 1.0 / 3600.0
    header["CTYPE1"], header["CTYPE2"] = "RA---TAN", "DEC--TAN"
    header["CRPIX1"], header["CRPIX2"] = COLUMNS / 2.0, ROWS / 2.0
    header["CRVAL1"], header["CRVAL2"] = 150.0, 20.0
    header["CD1_1"], header["CD1_2"] = -scale * math.cos(turn), scale * math.sin(turn)
    header["CD2_1"], header["CD2_2"] = scale * math.sin(turn), scale * math.cos(turn)
    header["CUNIT1"], header["CUNIT2"] = "deg", "deg"
    return header


def test_a_flat_model_has_no_gradient() -> None:
    """A model with one value everywhere has no tilt."""
    outcome = measure_sky_background(np.full((ROWS, COLUMNS), LEVEL))

    gradient = outcome.gradient
    assert gradient is not None
    assert gradient.level == pytest.approx(LEVEL)
    assert gradient.tilt_fraction == pytest.approx(0.0, abs=1e-9)
    assert outcome.binned_sky is not None
    assert outcome.binned_sky.shape == (BACKGROUND_BIN_COUNT, BACKGROUND_BIN_COUNT)


def test_a_pure_plane_gives_its_tilt() -> None:
    """A plane rising 1% across the columns gives that tilt."""
    x, _ = _coordinates()
    model = LEVEL * (1.0 + 0.005 * x)  # plus and minus 0.5% at the edges: 1% across

    gradient = measure_sky_background(model).gradient

    assert gradient is not None
    assert gradient.tilt_fraction == pytest.approx(0.01, rel=0.02)


def test_color_planes_are_averaged() -> None:
    """A model with three planes is measured as the mean of the planes."""
    x, _ = _coordinates()
    planes = np.stack([LEVEL * (1.0 + 0.005 * x)] * 3)

    gradient = measure_sky_background(planes).gradient

    assert gradient is not None
    assert gradient.tilt_fraction == pytest.approx(0.01, rel=0.02)


def test_a_model_that_is_mostly_not_a_number_is_not_measured() -> None:
    """A model with too few finite bins gives a reason and no numbers."""
    model = np.full((ROWS, COLUMNS), np.nan)
    model[:, : COLUMNS // 4] = LEVEL

    outcome = measure_sky_background(model)

    assert outcome.gradient is None
    assert "hold numbers" in outcome.reason


def test_a_model_with_a_nonpositive_level_is_not_measured() -> None:
    """A fraction of a level at or below zero has no meaning."""
    outcome = measure_sky_background(np.zeros((ROWS, COLUMNS)))

    assert outcome.gradient is None
    assert "above zero" in outcome.reason


def test_a_model_of_the_wrong_shape_is_not_measured() -> None:
    """A one-dimensional array is reported, not raised."""
    outcome = measure_sky_background(np.ones(50))

    assert outcome.gradient is None
    assert "could not be read" in outcome.reason


def test_the_binned_map_is_saved_with_its_crop_cards_and_the_sky_level(tmp_path: Path) -> None:
    """The side file holds the map, the crop cards and the sky level."""
    x, _ = _coordinates()
    outcome = measure_sky_background(LEVEL * (1.0 + 0.005 * x))
    outcome = BackgroundGradientOutcome(
        outcome.gradient, outcome.reason, outcome.binned_sky, {"CROPX0": 10, "CROPY0": 8}
    )
    side_path = tmp_path / "stack_background_sky_map.fits"

    assert write_binned_sky(outcome, str(side_path))
    with fits.open(side_path, memmap=False) as hdul:
        assert hdul[0].data.shape == (BACKGROUND_BIN_COUNT, BACKGROUND_BIN_COUNT)
        assert hdul[0].header["CROPX0"] == 10
        assert hdul[0].header["BINCOUNT"] == BACKGROUND_BIN_COUNT
        assert hdul[0].header["BGLEVEL"] == pytest.approx(LEVEL, rel=0.01)
    assert outcome.gradient is not None


def test_the_level_is_the_sky_level_not_a_fraction_of_a_near_zero_model() -> None:
    """A sky of level 0.05 reads 0.05, and its fractions are of that level."""
    x, _ = _coordinates()
    sky = 0.05 * (1.0 + 0.004 * x)

    gradient = measure_sky_background(sky).gradient

    assert gradient is not None
    assert gradient.level == pytest.approx(0.05, rel=0.01)
    assert gradient.tilt_fraction == pytest.approx(0.008, rel=0.02)


def test_empty_bins_are_left_out() -> None:
    """A binned sky with empty bins still gives its tilt."""
    x, y = _coordinates()
    sky = LEVEL * (1.0 + 0.004 * x + 0.004 * y)
    binned = measure_sky_background(sky).binned_sky
    assert binned is not None
    binned = binned.copy()
    binned[:8, :8] = np.nan

    from_picture = measure_sky_background(sky).gradient
    from_bins = measure_sky_background(binned).gradient

    assert from_bins is not None and from_picture is not None
    assert from_bins.tilt_fraction == pytest.approx(from_picture.tilt_fraction, rel=0.02)


def test_nothing_is_saved_for_a_stack_that_was_not_measured(tmp_path: Path) -> None:
    """No map means no side file."""
    assert not write_binned_sky(not_measured_outcome("GraXpert is not configured"), str(tmp_path / "a.fits"))
    assert list(tmp_path.iterdir()) == []


def test_the_side_file_is_named_after_the_stack_and_moves_with_it() -> None:
    """The side file is named after the stack and is a stack companion."""
    assert (
        background_sky_map_path_for("/lib/M 52/M_52_L_Stacked.fits")
        == "/lib/M 52/M_52_L_Stacked_background_sky_map.fits"
    )
    assert "_background_sky_map.fits" in STACK_COMPANION_SUFFIXES


# The preview tests below use stand-ins for GraXpert and Siril.


def _configure(monkeypatch: pytest.MonkeyPatch, graxpert: str | None) -> None:
    """Give the preview module a Siril and, if asked, a GraXpert command.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        The fixture that undoes the change.
    graxpert : `str` or `None`
        The GraXpert command, or `None` for a machine without it.
    """
    monkeypatch.setattr(
        stack_preview,
        "get_configuration",
        lambda: SimpleNamespace(
            get_siril_executable=lambda: "siril-cli",
            get_graxpert_executable=lambda: graxpert,
            get_cosmic_clarity_denoise_executable=lambda: None,
            get_cosmic_clarity_denoise_path=lambda: None,
            get_cosmic_clarity_denoise_strength=lambda: 1.0,
            get_preview_star_tone_enabled=lambda: False,
            get_preview_remove_green_noise_enabled=lambda: False,
            get_preview_colour_calibration_enabled=lambda: False,
            get_preview_star_width_match_enabled=lambda: False,
            get_preview_colour_calibration_method=lambda: "stars",
            get_value=lambda section, key, fallback=None: fallback,
        ),
    )


def _write_stack(path: Path, tilt_across_frame: float, level: float = 0.05) -> None:
    """Write a stack whose sky tilts from left to right.

    Parameters
    ----------
    path : `pathlib.Path`
        The file to write.
    tilt_across_frame : `float`
        The change of the sky across the frame, as a fraction of the level.
    level : `float`, optional
        The sky level.
    """
    x, _ = _coordinates()
    sky = level * (1.0 + tilt_across_frame * x / 2.0)
    noise = np.random.default_rng(3).normal(0.0, 0.0002, (ROWS, COLUMNS))
    fits.writeto(path, (sky + noise).astype(np.float32), _sky_header(), overwrite=True)


@pytest.fixture
def stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make a small flat-sky stack with a sky solution and a scratch folder.

    Returns
    -------
    stack_path : `pathlib.Path`
        A stack file named like a real one.
    """
    monkeypatch.setattr(stack_preview, "_SCRATCH_ROOT", str(tmp_path / "scratch"))
    folder = tmp_path / "M 52"
    folder.mkdir()
    path = folder / "M_52_L_Stacked.fits"
    _write_stack(path, 0.01)
    return path


class _Programs:
    """Stand-ins for GraXpert and Siril that write what the real ones would."""

    def __init__(self, flatten_result: bool = True) -> None:
        """Choose whether GraXpert succeeds."""
        self.flatten_result = flatten_result
        self.flatten_calls = 0

    def flatten(self, graxpert_executable: str, input_path: str, output_stem: str) -> bool:
        """Act like GraXpert.

        Returns
        -------
        succeeded : `bool`
            Whether this stand-in was told to succeed.
        """
        self.flatten_calls += 1
        if not self.flatten_result:
            return False
        flat = np.random.default_rng(0).normal(0.001, 0.0001, (ROWS, COLUMNS))
        fits.writeto(f"{output_stem}.fits", flat.astype(np.float32))
        return True

    def siril(self, directory: str, commands: list[str], siril_executable: str) -> bool:
        """Act like Siril, writing the picture.

        Returns
        -------
        succeeded : `bool`
            Always `True`.
        """
        if any(command.startswith("savejpg") for command in commands):
            (Path(directory) / "preview.jpg").write_bytes(b"jpeg")
        return True

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Put the stand-ins in place of the real runners."""
        monkeypatch.setattr(preview_graxpert, "flatten_background", self.flatten)
        monkeypatch.setattr(stack_preview, "run_siril_script", self.siril)


def test_the_plane_path_measures_the_stacks_own_sky_in_its_units(
    stack: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GraXpert does not run; the stored level and tilt are the stack's."""
    _configure(monkeypatch, "graxpert-cli")
    programs = _Programs()
    programs.install(monkeypatch)
    outcomes: list[BackgroundGradientOutcome] = []

    picture = write_stack_preview(str(stack), background_outcomes=outcomes)

    assert picture == preview_path_for(str(stack))
    assert programs.flatten_calls == 0
    assert len(outcomes) == 1
    assert outcomes[0].gradient is not None
    assert outcomes[0].gradient.level == pytest.approx(0.05, rel=0.02)
    assert outcomes[0].gradient.tilt_fraction == pytest.approx(0.01, rel=0.1)
    with fits.open(background_sky_map_path_for(str(stack)), memmap=False) as hdul:
        assert hdul[0].data.shape == (BACKGROUND_BIN_COUNT, BACKGROUND_BIN_COUNT)
        assert hdul[0].header["BGLEVEL"] == pytest.approx(0.05, rel=0.02)


def test_the_graxpert_path_stores_the_same_kind_of_measurement(
    stack: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stack that needs GraXpert is measured on its own sky bins."""
    _write_stack(stack, 0.2)
    _configure(monkeypatch, "graxpert-cli")
    programs = _Programs()
    programs.install(monkeypatch)
    outcomes: list[BackgroundGradientOutcome] = []

    assert write_stack_preview(str(stack), background_outcomes=outcomes) is not None

    assert programs.flatten_calls == 1
    assert len(outcomes) == 1
    assert outcomes[0].gradient is not None
    assert outcomes[0].gradient.level == pytest.approx(0.05, rel=0.02)
    assert outcomes[0].gradient.tilt_fraction == pytest.approx(0.2, rel=0.1)


def test_a_failed_graxpert_still_has_the_sky_measurement(
    stack: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GraXpert failing does not take the sky measurement away."""
    _write_stack(stack, 0.2)
    _configure(monkeypatch, "graxpert-cli")
    _Programs(flatten_result=False).install(monkeypatch)
    outcomes: list[BackgroundGradientOutcome] = []

    picture = write_stack_preview(str(stack), skipped_steps=[], background_outcomes=outcomes)

    assert picture is not None
    assert outcomes[0].gradient is not None


def test_without_graxpert_the_sky_is_still_measured(stack: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No GraXpert command: the sky bins are measured all the same."""
    _configure(monkeypatch, None)
    _Programs().install(monkeypatch)
    outcomes: list[BackgroundGradientOutcome] = []

    assert write_stack_preview(str(stack), background_outcomes=outcomes) is not None

    assert outcomes[0].gradient is not None
    assert Path(background_sky_map_path_for(str(stack))).exists()


def test_an_old_side_file_is_removed_when_the_new_sky_is_not_measured(
    stack: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stack with no sky bins never leaves an older stack's map."""
    side_path = Path(background_sky_map_path_for(str(stack)))
    side_path.write_bytes(b"old map")
    fits.writeto(stack, np.zeros((ROWS, COLUMNS), dtype=np.float32), overwrite=True)
    _configure(monkeypatch, None)
    _Programs().install(monkeypatch)
    outcomes: list[BackgroundGradientOutcome] = []

    assert write_stack_preview(str(stack), background_outcomes=outcomes) is not None

    assert not side_path.exists()
    assert outcomes[0].gradient is None
    assert outcomes[0].reason


def test_a_bright_object_skips_the_background_step_and_says_so(
    stack: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bright-object route gives its own reason."""
    from astrometricslib.pipelines.stacking.post_processing.bright_object import BrightObjectStretch

    _configure(monkeypatch, "graxpert-cli")
    programs = _Programs()
    programs.install(monkeypatch)
    monkeypatch.setattr(
        stack_preview,
        "choose_bright_object_stretch_for_file",
        lambda path: BrightObjectStretch(1.0, 0.0002, 0.361, 0.509, 0.044),
    )
    outcomes: list[BackgroundGradientOutcome] = []

    write_stack_preview(str(stack), background_outcomes=outcomes)

    assert "bright object" in outcomes[0].reason
    assert outcomes[0].gradient is None
    assert programs.flatten_calls == 0


def test_without_a_request_the_sky_is_not_measured(stack: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no list given (a spectral stack) no map is saved."""
    _configure(monkeypatch, "graxpert-cli")
    _Programs().install(monkeypatch)

    assert write_stack_preview(str(stack)) is not None

    assert not Path(background_sky_map_path_for(str(stack))).exists()
