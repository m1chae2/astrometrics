"""Purpose: Test how the telescope of a frame is found.

Description: A frame does not name its telescope. Its observatory
configuration does, and the flats of a batch are chosen by that name. The
tests store two configurations and check the name, the flats chosen by it, and
what happens when a frame says nothing.
"""

import logging
from pathlib import Path

import pytest

from astrometricslib._internal.drivers.batch_calibration import (
    UNKNOWN_GAIN,
    UNKNOWN_NAME,
    choose_batch_calibration,
)
from astrometricslib._internal.drivers.calibration_library import CalibrationSelection
from astrometricslib._internal.drivers.observatory_configuration_store import (
    ObservatoryConfigurationStore,
    TelescopeNames,
    frame_telescope_name,
)
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.observatory_configuration import Camera, ObservatoryConfiguration, Telescope
from astrometricslib.models.test.frame_support import make_frame


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppConfiguration:
    """Store a refractor and a camera lens in a library of their own.

    Returns
    -------
    config : `AppConfiguration`
        Settings that name the library.
    """
    monkeypatch.setattr(AppConfiguration, "get_library_path", lambda self: tmp_path)
    config = AppConfiguration()
    store = ObservatoryConfigurationStore(config)
    camera = Camera(id="cam", name="cam", pixel_size_um=3.9, sensor_width_px=60, sensor_height_px=40)
    for name, focal_length_mm in (("Refractor", 405.0), ("Lens", 300.0)):
        store.insert(
            ObservatoryConfiguration(
                id=name.lower(),
                name=name,
                camera=camera,
                telescope=Telescope(id=name, name=name, focal_length_mm=focal_length_mm),
            )
        )
    return config


class _Library:
    """A calibration library that keeps what it was asked for."""

    def __init__(self, config: AppConfiguration) -> None:
        self.app_config = config
        self.asked: dict[str, dict[str, object]] = {}

    def _select(self, kind: str, **settings: object) -> CalibrationSelection:
        """Remember one question.

        Returns
        -------
        selection : `CalibrationSelection`
            An empty choice.
        """
        self.asked[kind] = settings
        return CalibrationSelection([], [], [])

    def select_dark_frames(self, **settings: object) -> CalibrationSelection:
        """Remember the question for darks.

        Returns
        -------
        selection : `CalibrationSelection`
            An empty choice.
        """
        return self._select("dark", **settings)

    def select_bias_frames(self, **settings: object) -> CalibrationSelection:
        """Remember the question for bias frames.

        Returns
        -------
        selection : `CalibrationSelection`
            An empty choice.
        """
        return self._select("bias", **settings)

    def select_flat_frames(self, **settings: object) -> CalibrationSelection:
        """Remember the question for flats.

        Returns
        -------
        selection : `CalibrationSelection`
            An empty choice.
        """
        return self._select("flat", **settings)

    def apply_dark_defect_verdicts(self, selection: CalibrationSelection) -> CalibrationSelection:
        """Leave the darks as they are.

        Returns
        -------
        selection : `CalibrationSelection`
            The same choice.
        """
        return selection


def test_the_configuration_names_the_telescope(config: AppConfiguration) -> None:
    """The name follows the configuration, or is not known."""
    assert frame_telescope_name(make_frame(configuration_id="lens"), config) == "Lens"
    assert frame_telescope_name(make_frame(configuration_id="gone"), config) is None
    assert frame_telescope_name(make_frame(), config) is None


def test_many_frames_read_each_configuration_once(
    config: AppConfiguration, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pass over a target's frames is one read for each setup."""
    reads: list[str] = []
    read = ObservatoryConfigurationStore.get
    monkeypatch.setattr(
        ObservatoryConfigurationStore, "get", lambda self, name: reads.append(name) or read(self, name)
    )
    names = TelescopeNames(config)
    frames = [make_frame(configuration_id=name) for name in ("lens", "refractor", "lens", "lens")]
    assert [names.of(frame) for frame in frames] == ["Lens", "Refractor", "Lens", "Lens"]
    assert reads == ["lens", "refractor"]


def test_the_flats_are_those_of_the_configurations_telescope(config: AppConfiguration) -> None:
    """A 300 mm frame gets the lens's flats, whatever folder it lies in."""
    library = _Library(config)
    frame = make_frame("/lights/M 31/Refractor/a.fits", configuration_id="lens", gain=800, camera="cam")

    choice = choose_batch_calibration(library, [frame], [], flag_log_level=logging.DEBUG)

    assert library.asked["flat"]["telescope"] == "Lens"
    assert choice.telescope == "Lens"


def test_an_unknown_setting_is_asked_for_as_unknown_not_as_anything(config: AppConfiguration) -> None:
    """The library would take a gain of `None` as "any gain, no flag"."""
    library = _Library(config)

    choose_batch_calibration(library, [make_frame()], [], flag_log_level=logging.DEBUG)

    assert library.asked["dark"]["iso"] == UNKNOWN_GAIN
    assert library.asked["dark"]["exposure"] == pytest.approx(0.0)
    assert library.asked["flat"]["offset"] == 0
    assert (library.asked["flat"]["telescope"], library.asked["flat"]["camera"]) == (UNKNOWN_NAME,) * 2
