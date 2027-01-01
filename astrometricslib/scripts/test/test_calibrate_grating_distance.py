"""Purpose: Tests for the grating distance calibration script.

Description: Trails are made from a bundled reference spectrum at a known
grating distance and a known position shift, and the script's fit has to find
the distance again. The library, the settings and the image reading are
stand-ins, so nothing is read or written.
"""

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.pre_processing.optics_physics import calculate_wavelength
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import blurred_reference_spectrum
from astrometricslib.scripts import calibrate_grating_distance as script
from astrometricslib.utilities import CameraConfig, SpectroscopyConfig

TRUE_MM = 16.5
GRID = np.arange(16.0, 17.001, 0.05)


def made_up_config(stored_mm: float = TRUE_MM) -> SpectroscopyConfig:
    """Build the settings of a made-up camera and grating.

    Returns
    -------
    config : `SpectroscopyConfig`
        The settings.
    """
    return SpectroscopyConfig(
        camera=CameraConfig(
            name="TestCam",
            pixel_size_um=3.76,
            sensor_width_px=3008,
            sensor_height_px=3008,
            sensor_min_wavelength=350.0,
            sensor_max_wavelength=900.0,
        ),
        grating_lines_per_mm=200.0,
        grating_distance_mm=stored_mm,
        dispersion_start_px=334.5,
    )


def made_up_trail(
    reference_type: str, distance_mm: float, shift_angstrom: float
) -> tuple[np.ndarray, np.ndarray]:
    """Make the trail a star of one type would leave.

    Returns
    -------
    distances_px, counts : `numpy.ndarray`
        The pixel distances and the brightness at each.
    """
    distances_px = np.arange(340.0, 680.0)
    wavelengths = 10.0 * calculate_wavelength(
        pixel_offset_px=distances_px, grating_distance_mm=distance_mm, lines_per_mm=200.0, pixel_size_um=3.76
    )
    reference_wavelengths, flux = blurred_reference_spectrum(reference_type, 45.0)
    return distances_px, 1000.0 * np.interp(wavelengths - shift_angstrom, reference_wavelengths, flux)


@pytest.mark.parametrize("reference_type", ["A0V", "G2V", "K2V"])
def test_the_distance_of_a_made_up_trail_is_found(reference_type: str) -> None:
    """The best trial distance is the one the trail was made with."""
    distances_px, counts = made_up_trail(reference_type, TRUE_MM, 8.0)

    explained = script.explained_by_distance(distances_px, counts, reference_type, made_up_config(), GRID)

    assert GRID[explained.argmax()] == pytest.approx(TRUE_MM, abs=0.08)
    assert explained.max() > 0.8


@pytest.fixture
def library(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace the library, the settings and the fit of each star.

    Each target's name says where its own best distance lies, such as
    ``at16.50``.

    Returns
    -------
    astrometrics : `unittest.mock.MagicMock`
        The stand-in library; its ``config`` records what is saved.
    """
    astrometrics = MagicMock()

    def curve(_distances: Any, own_mm: float, *_rest: Any) -> np.ndarray:
        """Give a peak at the star's own distance.

        Returns
        -------
        explained : `numpy.ndarray`
            A smooth peak over the grid.
        """
        grid = _rest[2]
        return np.exp(-(((grid - own_mm) / 0.3) ** 2))

    monkeypatch.setattr(script, "Astrometrics", lambda: astrometrics)
    monkeypatch.setattr(script, "configure_logging", lambda *args, **kwargs: None)
    monkeypatch.setattr(script, "_camera_config", lambda *_: made_up_config(16.4))
    monkeypatch.setattr(script, "resolve_camera_profile", lambda *_: SimpleNamespace(quantum_efficiency=None))
    monkeypatch.setattr(script, "load_instrument_response", lambda _camera: None)
    monkeypatch.setattr(script, "newest_stack_path", lambda target, spectral: target)
    astrometrics.targets.get.side_effect = lambda name: name
    monkeypatch.setattr(script, "analyzed_camera_name", lambda _path: None)
    monkeypatch.setattr(script, "read_trail", lambda _a, stack, _c: (None, float(stack[2:])))
    monkeypatch.setattr(script, "explained_by_distance", curve)
    monkeypatch.setattr(script, "backup_config_file", lambda _config: "settings.bak")
    return astrometrics


def run(*distances: str, save: bool = False) -> int:
    """Run the script on stand-in stars.

    Returns
    -------
    exit_code : `int`
        What the script answers.
    """
    targets = [f"at{distance}:A0V" for distance in distances]
    return script.main(["--camera", "TestCam", "--target", *targets, *(["--save"] if save else [])])


def test_two_stars_give_no_number(library: MagicMock, capsys: pytest.CaptureFixture[str]) -> None:
    """With fewer than three stars no distance is given."""
    assert run("16.50", "16.52", save=True) == 1
    assert "No distance given" in capsys.readouterr().out
    library.config.update_config.assert_not_called()


def test_without_save_nothing_is_written(library: MagicMock, capsys: pytest.CaptureFixture[str]) -> None:
    """The joint distance is printed and the settings are left alone."""
    assert run("16.46", "16.50", "16.54") == 0
    output = capsys.readouterr().out
    assert "All 3 stars together: 16.50 mm" in output
    assert "differs from the stored value" in output
    library.config.update_config.assert_not_called()


def test_save_writes_the_distance_and_the_start(library: MagicMock) -> None:
    """Stars that agree are saved, with the start that follows."""
    assert run("16.46", "16.50", "16.54", save=True) == 0
    settings = library.config.update_config.call_args.args[0]["Observatory.Camera.TestCam"]
    assert settings["grating_distance_mm"] == "16.50"
    assert float(settings["dispersion_start_px"]) == pytest.approx(334.4, abs=0.3)


def test_stars_that_disagree_are_not_saved(library: MagicMock, capsys: pytest.CaptureFixture[str]) -> None:
    """A large spread between the stars refuses the save."""
    assert run("16.00", "16.40", "16.90", save=True) == 1
    assert "Not saved" in capsys.readouterr().out
    library.config.update_config.assert_not_called()
